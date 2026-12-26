"""Exercise the GTK callbacks with temporary settings and no external services."""

import subprocess
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from tchiko import config_manager, env_store
from tchiko.live_mode import LiveModeController
from tchiko.remote.service import RemoteControlService

try:
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, GLib, Gtk

    HAS_GTK = Gtk.init_check()[0]
except (ImportError, ValueError):
    HAS_GTK = False


class TestStartup(unittest.TestCase):
    def make_service(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return RemoteControlService(
            Mock(), Mock(), Mock(), tunnel_enabled=False, tunnel_manager=Mock(),
            pair_store_path=Path(directory.name) / "pair.json", use_tls=False,
        )

    def test_remote_start_returns_before_server_ready(self):
        service = self.make_service()
        release = threading.Event()
        waiting = threading.Event()
        ready = threading.Event()

        def server():
            waiting.set()
            release.wait(2)
            service._ready_event.set()
            ready.wait(2)

        service._run_loop = server
        service._should_auto_start_tunnel = lambda: ready.set() or False
        try:
            service.start(background=True)
            self.assertTrue(waiting.wait(1))
            self.assertFalse(service._ready_event.is_set())
            release.set()
            self.assertTrue(ready.wait(1))
        finally:
            release.set()
            ready.set()
            service.stop()

    def test_slow_interface_discovery_does_not_lock_listeners(self):
        service = self.make_service()
        service.tunnel.public_url = ""
        entered, release = threading.Event(), threading.Event()

        def discover():
            entered.set()
            release.wait(2)
            return ["http://localhost"]

        service.local_urls = Mock(side_effect=discover)
        worker = threading.Thread(target=service.status_snapshot)
        worker.start()
        try:
            self.assertTrue(entered.wait(1))
            self.assertTrue(service._lock.acquire(blocking=False))
            service._lock.release()
        finally:
            release.set()
            worker.join(2)
        service.local_urls.assert_called_once()

    def test_cached_services_respect_available_gpu_memory(self):
        launcher = (Path(__file__).resolve().parents[1] / "run_tchiko.sh").read_text()
        functions = launcher[launcher.index("ensure_local_services()"):launcher.index("CHECK_ONLY=0")]
        stubs = """
            set -eu
            SCRIPT_DIR=/nonexistent
            port_open() { [[ $2 == 11434 || $2 == 8002 ]]; }
            hf_model_cached() { return 0; }
            vllm() { return 1; }
            cosyvoice-server() { return 1; }
            nvidia-smi() { return 1; }
            timeout() { echo "$MEMORY"; }
            start_logged() { echo "launch $1"; }
            ensure_local_services 1
        """
        for memory, expected in [
            ("700, 16000", []),
            ("4500, 16000", ["live-tts", "live-verify"]),
            ("unknown", ["live-tts", "live-vlm", "live-verify"]),
        ]:
            with self.subTest(memory=memory):
                result = subprocess.run(
                    ["bash", "-c", functions + stubs], check=True, capture_output=True,
                    text=True, env={"HOME": "/nonexistent", "MEMORY": memory},
                )
                self.assertEqual([line.split()[1] for line in result.stdout.splitlines()
                                  if line.startswith("launch ")], expected)


@unittest.skipUnless(HAS_GTK, "GTK display is required")
class TestGtkResponsiveness(unittest.TestCase):
    def setUp(self):
        from main import TchikoApplication
        from tchiko.settings_window import TchikoSettingsWindow

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.addCleanup(env_store.bind_store_dir, env_store.active_store_dir())
        root = Path(directory.name)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(config_manager, "ANTIGRAVITY_YAML_PATH", root / "test.yaml"))
        self.stack.enter_context(patch("tchiko.live_upgrade.LiveUpgradeRuntime"))
        self.binary_probe = self.stack.enter_context(patch("tchiko.settings_window.find_cloudflared", return_value=None))
        self.app = app = TchikoApplication.__new__(TchikoApplication)
        app.Gtk, app.GLib = Gtk, GLib
        app.ghost_win = Mock()
        app.ghost_win.get_position.return_value = (50, 50)
        app.config = config_manager.ConfigManager(root / "settings.json")
        app.voice_engine = Mock(is_active=True)
        app.live_mode = LiveModeController(app.config, app.voice_engine, Mock(), app._on_live_mode_state)
        app.settings_win = self.window = TchikoSettingsWindow(app.config)
        self.addCleanup(self.window.destroy)
        app.config.subscribe(app._on_voice_config_sync)
        self.addCleanup(app.live_mode.stop)

    def pump_until(self, condition):
        deadline = time.monotonic() + 2
        while not condition() and time.monotonic() < deadline:
            Gtk.main_iteration_do(False)
            threading.Event().wait(0.001)
        self.assertTrue(condition())

    def test_direct_open_reopen_and_pages_do_not_probe_services(self):
        self.app.show_settings()
        self.assertTrue(self.window.get_visible())
        self.assertFalse(self.window.stack.get_child_by_name("live").get_visible())
        self.window.open_page("live")
        self.window.hide()
        self.app.show_settings()
        self.assertEqual(self.window.stack.get_visible_child_name(), "live")
        self.binary_probe.assert_not_called()
        self.window.open_page("remote")
        self.pump_until(lambda: not self.window._cf_probe_pending)
        self.binary_probe.assert_called_once()

    def test_double_click_never_toggles_chat(self):
        from tchiko.ghost_widget import FloatingGhostWidget

        chat = Mock()
        ghost = FloatingGhostWidget(self.app.config, chat, self.app.show_settings, Mock(), Mock(), Mock())
        self.addCleanup(ghost.destroy)
        self.addCleanup(ghost.remove_tick_callback, ghost._anim_tick_id)
        event = SimpleNamespace(button=1, x_root=0, y_root=0, type=Gdk.EventType.BUTTON_PRESS)
        ghost._on_button_press(None, event)
        ghost._on_button_release(None, event)
        ghost._on_button_press(None, event)
        event.type = Gdk.EventType._2BUTTON_PRESS
        ghost._on_button_press(None, event)
        ghost._on_button_release(None, event)
        self.assertTrue(self.window.get_visible())
        self.assertFalse(ghost._chat_click_timer)
        chat.assert_not_called()
        event.type = Gdk.EventType.BUTTON_PRESS
        ghost._on_button_press(None, event)
        ghost._on_button_release(None, event)
        self.pump_until(lambda: chat.called)
        chat.assert_called_once()

    def test_live_switch_and_direct_toggle_allow_gtk_heartbeat_during_io(self):
        self.app.show_settings()
        self.window.open_page("live")
        switch = self.window.voice_enabled_switch
        for action, enabled in [(lambda: switch.set_active(True), True),
                                (lambda: switch.set_active(False), False),
                                (self.app.toggle_live_mode, True)]:
            with self.subTest(enabled=enabled):
                entered, release = threading.Event(), threading.Event()
                calls = []

                def slow_service(calls=calls, entered=entered, release=release):
                    calls.append(threading.current_thread())
                    entered.set()
                    release.wait(2)
                    return True

                voice = self.app.voice_engine
                method = voice.start_live if enabled else voice.stop_live
                method.side_effect = slow_service
                try:
                    action()
                    self.assertEqual(switch.get_active(), enabled)
                    self.assertTrue(entered.wait(1))
                    self.assertNotIn(threading.main_thread(), calls)
                    heartbeat = threading.Event()
                    GLib.idle_add(heartbeat.set)
                    self.pump_until(heartbeat.is_set)
                    self.assertTrue(self.app.live_mode._startup_lock.locked())
                finally:
                    release.set()
                    self.pump_until(lambda: not self.app.live_mode._startup_lock.locked())
                    method.side_effect = None
        voice.speak.assert_not_called()

    def test_off_during_slow_start_invalidates_session_and_suppresses_greeting(self):
        entered, release = threading.Event(), threading.Event()
        voice = self.app.voice_engine
        voice.start_live.side_effect = lambda: entered.set() or release.wait(2)
        try:
            self.app.toggle_live_mode()
            self.assertTrue(entered.wait(1))
            self.app.toggle_live_mode()
            self.assertFalse(self.app.live_mode.is_active)
            voice.invalidate_live_session.assert_called_once()
            self.app.live_mode.upgrade.kill.trip.assert_called_once()
        finally:
            release.set()
        self.pump_until(lambda: voice.stop_live.called and not self.app.live_mode._startup_lock.locked())
        voice.speak.assert_not_called()
        self.assertFalse(self.app.config.data["voice"]["enabled"])

    def test_hidden_activity_is_deferred_and_rollover_keeps_widgets(self):
        from tchiko import assistant_window
        from tchiko.live_monitor import LiveModeLog

        log = self.stack.enter_context(patch.object(assistant_window, "LIVE_LOG", LiveModeLog(maxlen=3)))
        probe = self.stack.enter_context(patch.object(assistant_window, "probe_live_requirements", return_value=[]))
        brain = Gtk.Box()
        brain.experiences_view = None
        self.stack.enter_context(patch.object(assistant_window, "BrainView", return_value=brain))
        toolkit = Mock()
        with patch.object(GLib, "timeout_add"), patch.object(GLib, "timeout_add_seconds"):
            chat = assistant_window.TchikoAssistantWindow(self.app.config, toolkit, MagicMock(), Mock(), Mock())
        self.addCleanup(chat.destroy)
        chat.attach_live_mode(self.app.live_mode)
        chat._refresh_telemetry()
        toolkit.get_system_telemetry.assert_not_called()
        for text in ("one", "two", "three"):
            log.append("TEST", text)
        self.pump_until(lambda: not chat._log_sync_pending)
        self.assertEqual(chat.live_log_texts(), [])
        chat.show_all()
        second = chat.live_log_list.get_children()[1]
        log.append("TEST", "four")
        self.pump_until(lambda: not chat._log_sync_pending and not chat._live_probe_busy)
        self.assertIs(chat.live_log_list.get_children()[0], second)
        self.assertEqual(chat._shown_live_log_seqs(), [2, 3, 4])
        for _ in range(5):
            chat.set_voice_active(False)
            chat._on_live_mode_monitor_state("off", "")
        self.pump_until(lambda: not Gtk.events_pending())
        probe.assert_called_once()
        entered, release = threading.Event(), threading.Event()
        worker_threads = []

        def slow_poll():
            worker_threads.append(threading.current_thread())
            entered.set()
            release.wait(2)

        toolkit.get_system_telemetry.side_effect = slow_poll
        try:
            chat.stack.set_visible_child_name("system")
            self.assertTrue(entered.wait(1))
            self.assertNotIn(threading.main_thread(), worker_threads)
            chat._refresh_telemetry()
            toolkit.get_system_telemetry.assert_called_once()
        finally:
            release.set()
        self.pump_until(lambda: not chat._telemetry_busy)

    def test_tick_avatars_visibility_guard_sleepy_throttle_and_off_gtk_submit(self):
        from tchiko import assistant_window

        brain = Gtk.Box()
        brain.experiences_view = None
        self.stack.enter_context(patch.object(assistant_window, "BrainView", return_value=brain))
        self.stack.enter_context(patch.object(assistant_window, "probe_live_requirements", return_value=[]))
        engine = MagicMock()
        with patch.object(GLib, "timeout_add_seconds", side_effect=[101, 202]):
            chat = assistant_window.TchikoAssistantWindow(self.app.config, Mock(), engine, Mock(), Mock())
        self.assertEqual(chat._telemetry_timer_id, 101)
        self.assertEqual(chat._live_monitor_timer_id, 202)

        # Hidden window skips _mini_renderer.step
        stepped = []
        chat._mini_renderer = SimpleNamespace(state="sleepy", step=lambda dt: stepped.append(dt))
        chat._update_avatars = lambda: None
        chat.hide()
        self.assertTrue(chat._tick_avatars(chat, SimpleNamespace(get_frame_time=lambda: 50_000)))
        self.assertEqual(stepped, [])

        # Visible + mapped sleepy avatar throttles under 33ms and steps >=33ms
        chat.get_visible = lambda: True
        chat.get_mapped = lambda: True
        chat._avatar_frame_us = 10_000
        self.assertTrue(chat._tick_avatars(chat, SimpleNamespace(get_frame_time=lambda: 30_000)))
        self.assertEqual(stepped, [])
        self.assertTrue(chat._tick_avatars(chat, SimpleNamespace(get_frame_time=lambda: 45_000)))
        self.assertEqual(len(stepped), 1)

        # submit_live_prompt_off_gtk invokes engine.process_prompt_async directly with live_direct=True
        chat.submit_live_prompt_off_gtk("check disk space", from_voice=True, live_direct=True)
        engine.process_prompt_async.assert_called_once()
        self.assertTrue(engine.process_prompt_async.call_args.kwargs["live_direct"])
        self.assertEqual(engine.process_prompt_async.call_args.kwargs["prompt"], "check disk space")

        with patch.object(GLib, "source_remove") as mock_rm:
            chat.destroy()
            removed_ids = [c.args[0] for c in mock_rm.call_args_list]
            self.assertIn(101, removed_ids)
            self.assertIn(202, removed_ids)

    def test_submit_live_prompt_off_gtk_fifo_ordering_under_concurrency(self):
        from tchiko import assistant_window

        brain = Gtk.Box()
        brain.experiences_view = None
        self.stack.enter_context(patch.object(assistant_window, "BrainView", return_value=brain))
        self.stack.enter_context(patch.object(assistant_window, "probe_live_requirements", return_value=[]))
        engine = MagicMock()
        attached_order = []

        def fast_process(**kwargs):
            kwargs["on_token"]("ok ")
            kwargs["on_complete"](f"done:{kwargs['prompt']}")

        engine.process_prompt_async.side_effect = fast_process
        with patch.object(GLib, "timeout_add_seconds", return_value=0):
            chat = assistant_window.TchikoAssistantWindow(self.app.config, Mock(), engine, Mock(), Mock())
        self.addCleanup(chat.destroy)

        orig_attach = chat._attach_live_task_ui

        def spy_attach(tid, prompt, fv, ts):
            attached_order.append((tid, prompt))
            return orig_attach(tid, prompt, fv, ts)

        chat._attach_live_task_ui = spy_attach

        orig_idle_add = assistant_window.GLib.idle_add

        def jittery_idle_add(fn, *args, **kwargs):
            if fn == chat._attach_live_task_ui and args and args[0] % 2 == 1:
                time.sleep(0.01)
            return orig_idle_add(fn, *args, **kwargs)

        with patch.object(assistant_window.GLib, "idle_add", side_effect=jittery_idle_add):
            threads = [
                threading.Thread(
                    target=chat.submit_live_prompt_off_gtk,
                    args=(f"cmd-{i}",),
                    kwargs={"from_voice": True, "live_direct": True},
                )
                for i in range(1, 7)
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

        self.pump_until(lambda: len(attached_order) == 6 and not chat._active_tasks)
        tids = [tid for tid, _ in attached_order]
        self.assertEqual(tids, sorted(tids))
        self.assertEqual(tids, [1, 2, 3, 4, 5, 6])

    def test_assistant_window_post_destroy_callbacks_do_not_emit_gtk_critical(self):
        from tchiko import assistant_window

        brain = Gtk.Box()
        brain.experiences_view = None
        self.stack.enter_context(patch.object(assistant_window, "BrainView", return_value=brain))
        self.stack.enter_context(patch.object(assistant_window, "probe_live_requirements", return_value=[]))
        engine = MagicMock()
        captured = {}

        def deferred_process(**kwargs):
            captured["on_token"] = kwargs["on_token"]
            captured["on_complete"] = kwargs["on_complete"]

        engine.process_prompt_async.side_effect = deferred_process
        with patch.object(GLib, "timeout_add_seconds", return_value=0):
            chat = assistant_window.TchikoAssistantWindow(self.app.config, Mock(), engine, Mock(), Mock())

        chat.submit_live_prompt_off_gtk("check disk", from_voice=True, live_direct=True)
        self.pump_until(lambda: len(chat._active_tasks) == 1)

        criticals = []
        handler_id = GLib.log_set_handler(
            "Gtk",
            GLib.LogLevelFlags.LEVEL_CRITICAL,
            lambda _domain, _level, msg, _data=None: criticals.append(msg),
            None,
        )
        try:
            chat.destroy()
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            self.assertTrue(chat._destroyed)

            captured["on_token"]("hello")
            captured["on_complete"]("hello world")
            # Also exercise late _attach_live_task_ui and _scroll_feed_to_bottom after destroy
            self.assertFalse(chat._attach_live_task_ui(99, "late", True, "00:00"))
            chat._scroll_feed_to_bottom(force=True)
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
        finally:
            GLib.log_remove_handler("Gtk", handler_id)

        self.assertEqual(criticals, [])

