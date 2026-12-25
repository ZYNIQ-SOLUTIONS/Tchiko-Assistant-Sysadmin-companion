"""Tests for unified Live Mode (`tchiko/live_mode.py`) and fast Antigravity SDK routing."""

from __future__ import annotations

import asyncio
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tchiko.agent_engine import TchikoAgentEngine
from tchiko.config_manager import ConfigManager
from tchiko.desktop_agent import try_smart_app_or_url_launch
from tchiko.live_mode import LiveModeController, detect_execution_mode, strip_execution_mode_hint
from tchiko.system_tools import LinuxSystemToolkit, ToolResult


class TestExecutionModeDetection(unittest.TestCase):
    def test_auto_for_unconstrained_goal(self) -> None:
        self.assertEqual(detect_execution_mode("Hey Tchiko open firefox and navigate to facebook"), "auto")
        self.assertEqual(detect_execution_mode("open firefox and navigate to facebook"), "auto")

    def test_explicit_mouse_cursor_override(self) -> None:
        self.assertEqual(
            detect_execution_mode("open firefox and navigate to facebook using the mouse cursor"),
            "mouse",
        )
        self.assertEqual(detect_execution_mode("click on the settings icon"), "mouse")
        self.assertEqual(detect_execution_mode("visually open firefox"), "mouse")

    def test_explicit_cli_override(self) -> None:
        self.assertEqual(detect_execution_mode("open firefox via command line"), "cli")
        self.assertEqual(detect_execution_mode("check disk space using terminal"), "cli")

    def test_look_at_screen_detection(self) -> None:
        self.assertEqual(detect_execution_mode("look at my screen"), "screen")
        self.assertEqual(detect_execution_mode("what's on my screen right now?"), "screen")

    def test_strip_execution_mode_hint(self) -> None:
        self.assertEqual(
            strip_execution_mode_hint("open firefox and navigate to facebook using the mouse cursor"),
            "open firefox and navigate to facebook",
        )
        self.assertEqual(
            strip_execution_mode_hint("open firefox via command line"),
            "open firefox",
        )

    def test_smart_launcher_respects_mouse_override(self) -> None:
        self.assertIsNone(
            try_smart_app_or_url_launch("open firefox and navigate to facebook using the mouse cursor")
        )
        res = try_smart_app_or_url_launch("open firefox and navigate to facebook")
        if res is not None:
            _narr, argv = res
            self.assertIn("facebook.com", " ".join(argv))


class TestLiveModeController(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.cfg = ConfigManager(config_path=Path(self._tmp.name) / "settings.json")
        self.voice = MagicMock()
        self.voice.is_active = False
        self.voice.start_live.return_value = True
        self.desktop = MagicMock()
        self.desktop.is_live_vision_running = False
        self.desktop.is_active = False
        self.desktop.arm_live_vision.return_value = (True, "Live PipeWire vision active")
        self.states: list[tuple[str, str]] = []
        self.ctrl = LiveModeController(
            config=self.cfg,
            voice_engine=self.voice,
            desktop_agent=self.desktop,
            on_state_change=lambda s, d: self.states.append((s, d)),
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_start_stop_toggle_unifies_voice_and_vision(self) -> None:
        ok, _msg = self.ctrl.start()
        self.assertTrue(ok)
        self.assertTrue(self.ctrl.is_active)
        self.voice.start_live.assert_called_once()
        # Background thread arms live vision
        time.sleep(0.05)
        self.desktop.arm_live_vision.assert_called_once()
        self.assertTrue(self.cfg.data["live_mode"]["enabled"])
        self.assertTrue(self.cfg.data["voice"]["enabled"])

        # Controlling state overrides listening display
        self.ctrl.on_desktop_control_update(True, "Clicking Firefox")
        self.assertEqual(self.states[-1], ("controlling", "Clicking Firefox"))
        self.ctrl.on_desktop_control_update(False, "")
        self.assertEqual(self.states[-1][0], "listening")

        # Stop turns everything off cleanly
        self.ctrl.stop()
        self.assertFalse(self.ctrl.is_active)
        self.desktop.cancel.assert_called_once()
        self.desktop.disarm_live_vision.assert_called_once()
        self.voice.stop_live.assert_called_once()
        self.assertEqual(self.states[-1], ("off", "Live Mode off"))

    def test_upgrade_starts_before_the_microphone(self) -> None:
        order: list[str] = []
        assert self.ctrl.upgrade is not None
        real_start = self.ctrl.upgrade.start

        def _upgrade_start() -> None:
            order.append("upgrade")
            real_start()

        def _voice_start() -> bool:
            order.append("voice")
            self.assertTrue(self.ctrl.upgrade._started)
            bound = self.ctrl.upgrade.begin_utterance()
            self.assertEqual(bound, self.ctrl.upgrade.utterance_gen)
            self.assertGreater(bound, 0)
            return True

        self.ctrl.upgrade.start = _upgrade_start  # type: ignore[method-assign]
        self.voice.start_live.side_effect = _voice_start
        ok, _msg = self.ctrl.start()
        self.assertTrue(ok)
        self.assertEqual(order, ["upgrade", "voice"])
        self.ctrl.stop()

    def test_live_mode_wires_upgrade_partials_and_early_start(self) -> None:
        self.assertIsNotNone(self.ctrl.upgrade)
        self.assertEqual(self.voice.on_partial_transcript, self.ctrl._on_partial_transcript)
        launched: list[list[str]] = []
        assert self.ctrl.upgrade is not None
        self.ctrl.upgrade.early._launcher = launched.append
        ok, _msg = self.ctrl.start()
        self.assertTrue(ok)
        self.assertTrue(self.ctrl.upgrade.ring.is_running)
        with patch("tchiko.early_start.shutil.which", return_value="/usr/bin/firefox"):
            self.ctrl._on_partial_transcript("Open Firefox")
            self.assertFalse(launched)
            self.ctrl._on_partial_transcript("Open Firefox")
        self.assertTrue(launched)
        launched.clear()
        self.ctrl.stop()
        assert self.ctrl.upgrade is not None
        self.ctrl.upgrade.kill.reset()
        self.ctrl.upgrade._started = True
        with patch("tchiko.early_start.shutil.which", return_value="/usr/bin/firefox"):
            self.ctrl._on_partial_transcript("Open Firefox")
            self.ctrl._on_partial_transcript("Open Firefox")
        self.assertFalse(launched)
        self.assertFalse(self.ctrl.upgrade.ring.is_running)

    def test_stop_during_arm_disarms_late_screen_stream(self) -> None:
        started = threading.Event()
        release = threading.Event()

        def _slow_arm() -> tuple[bool, str]:
            started.set()
            release.wait(2.0)
            self.desktop.is_live_vision_running = True
            return True, "armed"

        def _disarm() -> None:
            self.desktop.is_live_vision_running = False

        finished = threading.Event()

        def _slow_arm_and_finish() -> tuple[bool, str]:
            try:
                return _slow_arm()
            finally:
                finished.set()

        self.desktop.arm_live_vision.side_effect = _slow_arm_and_finish
        self.desktop.disarm_live_vision.side_effect = _disarm
        ok, _msg = self.ctrl.start()
        self.assertTrue(ok)
        self.assertTrue(started.wait(1.0))
        self.ctrl.stop()
        release.set()
        self.assertTrue(finished.wait(1.0))
        deadline = time.monotonic() + 1.0
        while self.desktop.disarm_live_vision.call_count < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertFalse(self.ctrl.is_active)
        self.assertFalse(self.desktop.is_live_vision_running)
        self.assertFalse(self.ctrl.is_vision_active)
        self.assertGreaterEqual(self.desktop.disarm_live_vision.call_count, 2)

    def test_stale_arm_does_not_stop_newer_live_session(self) -> None:
        first_started = threading.Event()
        release_first = threading.Event()
        first_finished = threading.Event()
        arm_calls = {"n": 0}

        def _arm() -> tuple[bool, str]:
            arm_calls["n"] += 1
            if arm_calls["n"] == 1:
                first_started.set()
                release_first.wait(2.0)
                first_finished.set()
            self.desktop.is_live_vision_running = True
            return True, "armed"

        def _disarm() -> None:
            self.desktop.is_live_vision_running = False

        self.desktop.arm_live_vision.side_effect = _arm
        self.desktop.disarm_live_vision.side_effect = _disarm
        ok, _msg = self.ctrl.start()
        self.assertTrue(ok)
        self.assertTrue(first_started.wait(1.0))
        self.ctrl.stop()
        ok, _msg = self.ctrl.start()
        self.assertTrue(ok)
        release_first.set()
        self.assertTrue(first_finished.wait(1.0))
        time.sleep(0.05)
        self.assertTrue(self.ctrl.is_active)
        self.assertTrue(self.desktop.is_live_vision_running)
        self.ctrl.stop()

    def test_arm_live_vision_accepts_bool_and_logs_failures(self) -> None:
        armed = threading.Event()

        def _bool_arm() -> bool:
            self.desktop.is_live_vision_running = True
            armed.set()
            return True

        self.desktop.arm_live_vision.side_effect = _bool_arm
        ok, _msg = self.ctrl.start()
        self.assertTrue(ok)
        self.assertTrue(armed.wait(1.0))
        deadline = time.monotonic() + 1.0
        while not self.ctrl.is_vision_active and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(self.ctrl.is_vision_active)
        self.ctrl.stop()

        logged = threading.Event()

        def _fail_arm() -> tuple[bool, str]:
            logged.set()
            raise RuntimeError("portal hung")

        self.desktop.arm_live_vision.side_effect = _fail_arm
        with self.assertLogs("tchiko.live_mode", level="WARNING") as captured:
            ok, _msg = self.ctrl.start()
            self.assertTrue(ok)
            self.assertTrue(logged.wait(1.0))
            deadline = time.monotonic() + 1.0
            while not captured.records and time.monotonic() < deadline:
                time.sleep(0.01)
        self.assertTrue(any("live vision arm failed" in rec.getMessage() for rec in captured.records))
        self.assertTrue(self.ctrl.is_active)
        self.ctrl.stop()

    def test_stop_during_start_does_not_restart_voice(self) -> None:
        entered = threading.Event()
        release = threading.Event()

        def _save(*_a: object, **_k: object) -> None:
            entered.set()
            release.wait(2.0)

        self.cfg.save = _save  # type: ignore[method-assign]
        result: list[tuple[bool, str]] = []

        def _start() -> None:
            result.append(self.ctrl.start())

        worker = threading.Thread(target=_start)
        worker.start()
        self.assertTrue(entered.wait(1.0))
        stopper = threading.Thread(target=self.ctrl.stop)
        stopper.start()
        deadline = time.monotonic() + 1.0
        while self.ctrl.is_active and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertFalse(self.ctrl.is_active)
        release.set()
        stopper.join(timeout=2.0)
        worker.join(timeout=2.0)
        self.assertFalse(stopper.is_alive())
        self.assertFalse(worker.is_alive())
        self.assertFalse(self.ctrl.is_active)
        self.assertEqual(result[0][0], False)
        self.voice.start_live.assert_not_called()

    def test_voice_notify_during_interrupted_start_does_not_deadlock(self) -> None:
        entered = threading.Event()
        release = threading.Event()
        real_save = self.cfg.save

        def _save(*args: object, **kwargs: object) -> None:
            if not entered.is_set():
                entered.set()
                release.wait(2.0)
            real_save(*args, **kwargs)

        def _stop_live() -> None:
            voice_cfg = self.cfg.data.setdefault("voice", {})
            voice_cfg["enabled"] = False
            self.cfg.save(notify=True)

        def _sync(data: dict) -> None:
            live_on = bool((data.get("live_mode") or {}).get("enabled"))
            voice_on = bool((data.get("voice") or {}).get("enabled"))
            if (live_on or voice_on) and not self.ctrl.is_active:
                self.ctrl.start()
            elif not live_on and not voice_on and self.ctrl.is_active:
                self.ctrl.stop()

        self.cfg.save = _save  # type: ignore[method-assign]
        self.voice.stop_live.side_effect = _stop_live
        self.cfg.subscribe(_sync)
        result: list[tuple[bool, str]] = []

        worker = threading.Thread(target=lambda: result.append(self.ctrl.start()))
        worker.start()
        self.assertTrue(entered.wait(1.0))
        stopper = threading.Thread(target=self.ctrl.stop)
        stopper.start()
        deadline = time.monotonic() + 1.0
        while self.ctrl.is_active and time.monotonic() < deadline:
            time.sleep(0.01)
        release.set()
        worker.join(timeout=2.0)
        stopper.join(timeout=2.0)
        self.assertFalse(worker.is_alive())
        self.assertFalse(stopper.is_alive())
        self.assertFalse(self.ctrl.is_active)
        self.assertEqual(result[0][0], False)

    def test_late_vision_callback_stays_off_after_stop(self) -> None:
        ok, _msg = self.ctrl.start()
        self.assertTrue(ok)
        self.ctrl.stop()
        self.ctrl.on_vision_state_update(True, "watching")
        self.assertFalse(self.ctrl.is_vision_active)
        self.assertEqual(self.states[-1], ("off", "Live Mode off"))


class TestLiveModeAgentRouting(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.cfg = ConfigManager(config_path=Path(self._tmp.name) / "settings.json")
        self.cfg.set_all_permissions(True)
        self.toolkit = LinuxSystemToolkit(self.cfg)
        self.engine = TchikoAgentEngine(self.cfg, self.toolkit)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_explicit_mouse_routes_to_desktop_agent_force_visual(self) -> None:
        fake_res = ToolResult(ok=True, title="Visual", output="Clicked Firefox")
        self.engine.memory.pop("pending_task", None)
        with (
            patch("tchiko.agent_engine.try_instant_desktop_action", return_value=None),
            patch.object(self.engine.desktop_agent, "run_goal", return_value=fake_res) as mock_run,
        ):
            completed: list[str] = []
            asyncio.run(
                self.engine._handle_prompt(
                    "open firefox and navigate to facebook using the mouse cursor",
                    on_thought=lambda _t: None,
                    on_tool_call=lambda _n, _a: None,
                    on_token=lambda _tok: None,
                    on_complete=lambda txt: completed.append(txt),
                    on_state_change=lambda _s: None,
                    on_approval_needed=None,
                )
            )
            mock_run.assert_called_once()
            args, _kwargs = mock_run.call_args
            self.assertEqual(args[0], "open firefox and navigate to facebook")
            self.assertTrue(args[4])  # force_visual=True
            self.assertEqual(completed, ["Clicked Firefox"])

    def test_unconstrained_goal_uses_antigravity_sdk_when_available(self) -> None:
        captured_configs: list[object] = []

        class _FakeResponse:
            def __aiter__(self):
                async def _gen():
                    yield "Opening Firefox to Facebook via CLI."
                return _gen()

        class _FakeAgent:
            def __init__(self, cfg):
                captured_configs.append(cfg)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def chat(self, _prompt: str):
                return _FakeResponse()

        class _FakeLocalCfg:
            def __init__(self, system_instructions: str = "", capabilities=None):
                self.system_instructions = system_instructions
                self.capabilities = capabilities

        completed: list[str] = []
        with (
            patch("tchiko.agent_engine.HAS_ANTIGRAVITY_SDK", True),
            patch("tchiko.agent_engine.Agent", _FakeAgent, create=True),
            patch("tchiko.agent_engine.LocalAgentConfig", _FakeLocalCfg, create=True),
            patch("tchiko.agent_engine.CapabilitiesConfig", lambda: object(), create=True),
        ):
            asyncio.run(
                self.engine._handle_prompt(
                    "open firefox and navigate to facebook",
                    on_thought=lambda _t: None,
                    on_tool_call=lambda _n, _a: None,
                    on_token=lambda _tok: None,
                    on_complete=lambda txt: completed.append(txt),
                    on_state_change=lambda _s: None,
                    on_approval_needed=None,
                )
            )

        self.assertEqual(len(captured_configs), 1)
        sys_inst = getattr(captured_configs[0], "system_instructions", "")
        self.assertIn("LIVE MODE FAST-ACTION ROUTING", sys_inst)
        self.assertEqual(completed, ["Opening Firefox to Facebook via CLI."])


if __name__ == "__main__":
    unittest.main()
