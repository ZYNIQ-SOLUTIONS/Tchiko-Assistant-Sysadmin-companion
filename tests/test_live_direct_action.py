"""Tests for silent direct-action Live Mode and endpoint hardening."""

from __future__ import annotations

import asyncio
import contextlib
import json
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tchiko.config_manager import DEFAULT_SETTINGS, ConfigManager
from tchiko.gemini_speech import (
    _settings_speech_path,
    is_gemini_speech_in_backoff,
    reset_gemini_speech_backoff,
    transcribe_wav,
)
from tchiko.live_config import (
    should_speak_casual_talk,
    should_speak_live_action,
    silent_actions_enabled,
)
from tchiko.model_probe_cache import (
    clear_probe_failure,
    get_cached_models,
    invalidate_model_probe_cache,
    is_probe_in_backoff,
    store_cached_models,
    store_probe_failure,
)
from tchiko.streaming_stt import has_live_stt_candidate, probe_models
from tchiko.voice_engine import TchikoVoiceEngine


class TestLiveSilentConfig(unittest.TestCase):
    def test_defaults_enable_silent_actions_and_disable_action_speech(self) -> None:
        self.assertTrue(DEFAULT_SETTINGS["live_mode"]["silent_actions"])
        self.assertFalse(DEFAULT_SETTINGS["voice"]["speak_acknowledgements"])
        self.assertFalse(DEFAULT_SETTINGS["voice"]["speak_progress"])
        self.assertFalse(DEFAULT_SETTINGS["voice"]["speak_completions"])

    def test_silent_actions_overrides_legacy_voice_switches(self) -> None:
        data = {
            "live_mode": {"silent_actions": True},
            "voice": {
                "speak_acknowledgements": True,
                "speak_progress": True,
                "speak_completions": True,
            },
        }
        self.assertTrue(silent_actions_enabled(data))
        self.assertFalse(should_speak_live_action(data, "speak_acknowledgements"))
        self.assertFalse(should_speak_live_action(data, "speak_progress"))
        self.assertFalse(should_speak_live_action(data, "speak_completions"))
        self.assertTrue(should_speak_casual_talk(data))

    def test_silent_actions_off_restores_voice_switches(self) -> None:
        data = {
            "live_mode": {"silent_actions": False},
            "voice": {
                "speak_acknowledgements": True,
                "speak_progress": False,
                "speak_completions": True,
            },
        }
        self.assertFalse(silent_actions_enabled(data))
        self.assertTrue(should_speak_live_action(data, "speak_acknowledgements"))
        self.assertFalse(should_speak_live_action(data, "speak_progress"))
        self.assertTrue(should_speak_live_action(data, "speak_completions"))
        self.assertTrue(should_speak_casual_talk(data))


class TestProbeAndSpeechBackoff(unittest.TestCase):
    def setUp(self) -> None:
        invalidate_model_probe_cache()
        reset_gemini_speech_backoff()

    def tearDown(self) -> None:
        invalidate_model_probe_cache()
        reset_gemini_speech_backoff()

    def test_negative_backoff_clears_on_success_and_invalidate(self) -> None:
        url = "http://127.0.0.1:18002"
        self.assertFalse(is_probe_in_backoff("stt", url))
        store_probe_failure("stt", url, cooldown_sec=10.0)
        self.assertTrue(is_probe_in_backoff("stt", url))
        store_cached_models("stt", url, ["model-a"])
        self.assertFalse(is_probe_in_backoff("stt", url))
        self.assertEqual(get_cached_models("stt", url), ["model-a"])
        store_probe_failure("llm", url, cooldown_sec=10.0)
        clear_probe_failure("llm", url)
        self.assertFalse(is_probe_in_backoff("llm", url))
        store_probe_failure("stt", url, cooldown_sec=10.0)
        invalidate_model_probe_cache("stt")
        self.assertFalse(is_probe_in_backoff("stt", url))

    def test_probe_models_enters_backoff_and_skips_repeat_http(self) -> None:
        url = "http://127.0.0.1:18999"
        cfg = {"voice": {"stt_base_url": url, "speaches_url": "", "sherpa_model_dir": ""}}
        with patch("tchiko.streaming_stt.urllib.request.urlopen", side_effect=OSError("refused")) as mocked:
            self.assertEqual(probe_models(url, cfg), [])
            self.assertEqual(probe_models(url, cfg), [])
            self.assertEqual(mocked.call_count, 1)
        with patch("tchiko.streaming_stt.stt_base_urls", return_value=[url]):
            self.assertFalse(has_live_stt_candidate(cfg))

    def test_gemini_speech_caches_settings_and_circuit_breaks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "settings.json"
            cfg_path.write_text(json.dumps({"voice": {"speech_path": "gemini"}}), encoding="utf-8")
            with patch("tchiko.config_manager.CONFIG_PATH", cfg_path):
                with patch.object(Path, "read_text", wraps=cfg_path.read_text) as mock_read:
                    self.assertEqual(_settings_speech_path(), "gemini")
                    self.assertEqual(_settings_speech_path(), "gemini")
                    self.assertEqual(mock_read.call_count, 1)

        env = {"TCHIKO_LIVE_GEMINI_SPEECH": "1", "GEMINI_API_KEY": "test-key"}
        with patch.dict("os.environ", env, clear=False):
            with patch(
                "tchiko.gemini_speech.urllib.request.urlopen",
                side_effect=urllib.error.URLError("offline"),
            ) as mocked:
                self.assertIsNone(transcribe_wav(b"RIFFDATA"))
                self.assertTrue(is_gemini_speech_in_backoff())
                self.assertIsNone(transcribe_wav(b"RIFFDATA"))
                self.assertEqual(mocked.call_count, 1)


class TestVoiceEngineHardening(unittest.TestCase):
    def setUp(self) -> None:
        invalidate_model_probe_cache()
        self._tmp = tempfile.TemporaryDirectory()
        self.cfg = ConfigManager(config_path=Path(self._tmp.name) / "settings.json")
        self.ve = TchikoVoiceEngine(self.cfg)

    def tearDown(self) -> None:
        invalidate_model_probe_cache()
        self._tmp.cleanup()

    def test_classify_voice_turn_uses_tight_timeout_and_defaults_to_task(self) -> None:
        seen_timeouts: list[float] = []

        def _fake_humanize(_sys, _user, timeout=4.0, **_kw):
            seen_timeouts.append(float(timeout))
            return None

        with patch.object(self.ve, "_quick_llm_humanize", side_effect=_fake_humanize):
            verdict = self.ve.classify_voice_turn("my nginx service seems weirdly sluggish right now")
        self.assertEqual(verdict, "task")
        self.assertTrue(seen_timeouts)
        self.assertLessEqual(seen_timeouts[0], 0.5)

    def test_quick_llm_humanize_skips_endpoint_in_backoff(self) -> None:
        store_probe_failure("llm", "http://127.0.0.1:8000", cooldown_sec=10.0)
        with patch.object(self.ve, "_pick_vllm_chat_target", return_value=("http://127.0.0.1:8000", "m")):
            with patch("tchiko.voice_engine.urllib.request.urlopen") as mocked:
                self.cfg.data.setdefault("voice", {})["backend"] = "vllm"
                self.assertIsNone(self.ve._quick_llm_humanize("sys", "hi", timeout=0.45))
                mocked.assert_not_called()

    def test_adaptive_silence_chunks_allows_250ms(self) -> None:
        self.cfg.data.setdefault("voice", {})["silence_cutoff_ms"] = 250
        self.assertEqual(self.ve._adaptive_silence_chunks(40), 12)

    def test_schedule_partial_skips_thread_when_no_stt_candidate(self) -> None:
        self.ve.on_partial_transcript = lambda *_a: None
        pcm = b"\x00\x00" * self.ve.SAMPLE_RATE
        with patch("tchiko.streaming_stt.has_live_stt_candidate", return_value=False):
            with patch("tchiko.voice_engine.threading.Thread") as mock_thread:
                self.ve._schedule_partial_transcript(pcm, utterance_gen=1, session=1)
                mock_thread.assert_not_called()


class TestDesktopDirectActionSilentMode(unittest.TestCase):
    def _make_app(self, *, silent: bool = True, speak_flags: bool = True):
        from main import TchikoApplication

        app = TchikoApplication.__new__(TchikoApplication)
        app._live_voice_turn = 0
        app._last_voice_utterance_gen = 0
        app._active_voice_stream = None
        app._tchiko_response_spoken = False
        app._ack_cancel_event = None
        app.config = SimpleNamespace(
            data={
                "live_mode": {"silent_actions": silent},
                "voice": {
                    "speak_acknowledgements": speak_flags,
                    "speak_progress": speak_flags,
                    "speak_completions": speak_flags,
                    "stream_tts": False,
                },
            }
        )
        spoken: list[str] = []
        acks: list[str] = []
        submitted: list[tuple[str, bool]] = []
        bubbles: list[str] = []
        recorded: list[tuple[str, str]] = []
        done_summaries: list[str] = []
        classified: list[str] = []
        stream_started: list[bool] = []
        app.GLib = SimpleNamespace(idle_add=lambda fn, *args: fn(*args))
        app.assistant_win = SimpleNamespace(
            record_live_log=lambda *_a, **_k: None,
            submit_inline_prompt=lambda text, from_voice=False: submitted.append((text, from_voice)),
        )
        app.ghost_win = SimpleNamespace(show_speech_bubble=lambda text, **_k: bubbles.append(text))
        app.live_mode = SimpleNamespace(is_active=True, upgrade=None)
        app.engine = SimpleNamespace(
            memory={"history": []},
            last_tchiko_response=None,
            record_turn=lambda role, text: recorded.append((role, text)),
            stop_desktop_control=lambda: None,
            desktop_agent=SimpleNamespace(
                _cancel_seq=1,
                run_goal=lambda *_a, **_k: SimpleNamespace(exit_code=0, output="Opened ok"),
            ),
        )
        app.voice_engine = SimpleNamespace(
            is_active=True,
            is_speaking=False,
            last_spoken_text="",
            stop_speaking=lambda: None,
            speak=lambda text, **_k: spoken.append(text),
            speak_ack=lambda text: acks.append(text),
            should_speak_ack=lambda _p: True,
            generate_start_ack=lambda _p: "On it!",
            narrate_action=lambda *_a, **_k: spoken.append("narrated"),
            set_agent_busy=lambda *_a, **_k: None,
            classify_voice_turn=lambda text, history=None: (
                classified.append(text) or ("talk" if "how are you" in text else "task")
            ),
            stream_casual_reply=lambda *_a, **_k: "Doing great!",
            start_stream_session=lambda **_k: (stream_started.append(True) or None),
            generate_done_summary=lambda prompt, _reply: (done_summaries.append(prompt) or "All done!"),
        )
        app._spoken = spoken
        app._acks = acks
        app._submitted = submitted
        app._bubbles = bubbles
        app._recorded = recorded
        app._done_summaries = done_summaries
        app._classified = classified
        app._stream_started = stream_started
        return app

    def test_greeting_progress_ack_and_done_stay_silent_when_silent_actions_on(self) -> None:
        app = self._make_app(silent=True, speak_flags=True)
        app._greet_live()
        app._on_agent_tool_progress("run_bash", "ls")
        app._on_desktop_step_narrate("Clicked Submit")
        app._on_tchiko_response_ready(SimpleNamespace(text="Finished task", tone="warm"))
        app._on_agent_response_done("check disk", "Disk is 40% full", True)
        self.assertEqual(app._spoken, [])
        self.assertEqual(app._acks, [])
        self.assertEqual(app._done_summaries, [])
        self.assertTrue(app._bubbles)

    def test_action_command_goes_direct_with_no_ack_and_single_classify(self) -> None:
        app = self._make_app(silent=True, speak_flags=True)
        with patch("tchiko.noca_live.noca_experiment_enabled", return_value=True):
            with patch(
                "tchiko.noca_live.try_noca_live_command",
                return_value=SimpleNamespace(handled=False, output="", reason="unavailable"),
            ):
                t0 = time.monotonic()
                app._route_voice_transcript("check disk usage across partitions")
                deadline = time.time() + 2.0
                while time.time() < deadline and not app._submitted:
                    time.sleep(0.01)
                elapsed = time.monotonic() - t0
        self.assertEqual(app._submitted, [("check disk usage across partitions", True)])
        self.assertEqual(app._classified, ["check disk usage across partitions"])
        self.assertEqual(app._acks, [])
        self.assertEqual(app._spoken, [])
        self.assertEqual(app._stream_started, [])
        self.assertLess(elapsed, 0.5)

    def test_casual_talk_still_speaks_when_silent_actions_on(self) -> None:
        app = self._make_app(silent=True, speak_flags=False)
        app._route_voice_transcript("how are you today")
        deadline = time.time() + 2.0
        while time.time() < deadline and not app._spoken:
            time.sleep(0.01)
        self.assertEqual(app._spoken, ["Doing great!"])

    def test_destructive_confirmation_still_speaks(self) -> None:
        app = self._make_app(silent=True, speak_flags=False)
        app.live_mode.upgrade = SimpleNamespace(
            observe_correction=lambda _t: None,
            confirm=SimpleNamespace(
                resolve=lambda _t: None,
                request=lambda _t: "Delete all files? Say confirm.",
            ),
            check_guard=lambda _t: "confirm",
            on_final_turn=lambda _g: None,
            flash_reticle=lambda _l: None,
            speech_timer=SimpleNamespace(mark_classify=lambda: None),
        )
        app._route_voice_transcript("delete everything")
        self.assertEqual(app._spoken, ["Delete all files? Say confirm."])

    def test_matched_desktop_stays_silent_except_409_conflict(self) -> None:
        app = self._make_app(silent=True, speak_flags=True)
        app._run_matched_live_desktop("scroll down", cancel_seq=1, turn_id=0, turn_gen=0)
        self.assertEqual(app._spoken, [])
        self.assertEqual(app._recorded[-1], ("assistant", "Opened ok"))

        app.engine.desktop_agent.run_goal = lambda *_a, **_k: SimpleNamespace(
            exit_code=409, output="Confirm destructive action"
        )
        app._run_matched_live_desktop("scroll down", cancel_seq=1, turn_id=0, turn_gen=0)
        self.assertEqual(app._spoken, ["Confirm destructive action"])

    def test_silent_actions_off_restores_done_summary_speech(self) -> None:
        app = self._make_app(silent=False, speak_flags=True)
        app._on_agent_response_done("check disk", "Disk is 40% full", True)
        deadline = time.time() + 2.0
        while time.time() < deadline and not app._spoken:
            time.sleep(0.01)
        self.assertEqual(app._done_summaries, ["check disk"])
        self.assertEqual(app._spoken, ["All done!"])

    def test_default_direct_fast_path_skips_classify_and_noca_and_dispatches_under_5ms(self) -> None:
        app = self._make_app(silent=True, speak_flags=True)
        noca_calls: list[str] = []
        with (
            patch("tchiko.noca_live.noca_experiment_enabled", return_value=False),
            patch("tchiko.noca_live.try_noca_live_command", side_effect=lambda q, **_k: noca_calls.append(q)),
        ):
            t0 = time.perf_counter()
            app._route_voice_transcript("check why nginx failed")
            deadline = time.time() + 2.0
            while time.time() < deadline and not app._submitted:
                time.sleep(0.002)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(app._classified, [])
        self.assertEqual(noca_calls, [])
        self.assertEqual(app._submitted, [("check why nginx failed", True)])
        self.assertEqual(app._acks, [])
        self.assertEqual(app._spoken, [])
        self.assertLess(elapsed_ms, 5.0)

    def test_explicit_brief_request_routes_to_agent_and_speaks_summary_when_silent_actions_on(self) -> None:
        app = self._make_app(silent=True, speak_flags=True)
        with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
            app._route_voice_transcript("give me a brief on disk usage")
            deadline = time.time() + 2.0
            while time.time() < deadline and not app._submitted:
                time.sleep(0.01)
        self.assertEqual(app._classified, [])
        self.assertEqual(app._submitted, [("give me a brief on disk usage", True)])
        self.assertTrue(getattr(app, "_live_brief_requested", False))

        app._on_agent_response_done("give me a brief on disk usage", "Root disk is 42% full.", True)
        deadline = time.time() + 2.0
        while time.time() < deadline and not app._spoken:
            time.sleep(0.01)
        self.assertEqual(app._done_summaries, ["give me a brief on disk usage"])
        self.assertEqual(app._spoken, ["All done!"])

        # Also check tagged <tchiko_response> path speaks when brief requested
        app._spoken.clear()
        app._on_agent_response_done(
            "give me a brief on disk usage",
            "<tchiko_response tone='warm'>Root disk is 42 percent.</tchiko_response>",
            True,
        )
        self.assertEqual(app._spoken, ["Root disk is 42 percent."])

    def test_verbal_confirmation_executes_pending_destructive_command_once_and_respects_kill_switch(self) -> None:
        from tchiko.live_guardrails import KillSwitch, VerbalConfirmGate, guard_action

        app = self._make_app(silent=True, speak_flags=False)
        confirm = VerbalConfirmGate()
        kill = KillSwitch()
        app.live_mode.upgrade = SimpleNamespace(
            observe_correction=lambda _t: None,
            confirm=confirm,
            kill=kill,
            check_guard=lambda intent, confirmed=False: guard_action(intent, confirmed=confirmed, kill=kill),
            on_final_turn=lambda _g: None,
            flash_reticle=lambda _l: None,
            speech_timer=SimpleNamespace(mark_classify=lambda: None, mark_planner=lambda: None),
            early=SimpleNamespace(_fired_plan=None, _in_flight_key="", covers=lambda _t: False, cancel_fired=lambda: None, reset=lambda: None),
        )
        with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
            app._route_voice_transcript("delete /tmp/foo.log")
            self.assertEqual(confirm.pending, "delete /tmp/foo.log")
            self.assertEqual(app._submitted, [])

            app._route_voice_transcript("yes")
            deadline = time.time() + 2.0
            while time.time() < deadline and not app._submitted:
                time.sleep(0.01)
            self.assertIsNone(confirm.pending)
            self.assertEqual(app._submitted, [("delete /tmp/foo.log", True)])

            # KillSwitch must still abort even after verbal confirmation
            app._submitted.clear()
            app._spoken.clear()
            app._route_voice_transcript("delete /tmp/bar.log")
            self.assertEqual(confirm.pending, "delete /tmp/bar.log")
            kill.trip("hotkey")
            app._route_voice_transcript("yes")
            time.sleep(0.05)
            self.assertEqual(app._submitted, [])
            self.assertEqual(app._spoken[-1], "Stopped.")

    def test_off_gtk_submit_method_used_when_available(self) -> None:
        app = self._make_app(silent=True, speak_flags=True)
        off_gtk_calls: list[tuple[str, bool, bool]] = []
        app.assistant_win.submit_live_prompt_off_gtk = (
            lambda prompt, from_voice=True, live_direct=True: off_gtk_calls.append(
                (prompt, from_voice, live_direct)
            )
        )
        with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
            app._route_voice_transcript("inspect nginx error logs")
            deadline = time.time() + 2.0
            while time.time() < deadline and not off_gtk_calls:
                time.sleep(0.01)
            self.assertEqual(off_gtk_calls, [("inspect nginx error logs", True, True)])
            self.assertEqual(app._submitted, [])

            off_gtk_calls.clear()
            app._route_voice_transcript("explain what is on port 8000")
            deadline = time.time() + 2.0
            while time.time() < deadline and not off_gtk_calls:
                time.sleep(0.01)
            self.assertEqual(off_gtk_calls, [("explain what is on port 8000", True, False)])

    def test_direct_execute_disabled_falls_back_to_classifier(self) -> None:
        app = self._make_app(silent=True, speak_flags=True)
        app.config.data["live_mode"]["direct_execute"] = False
        with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
            app._route_voice_transcript("check memory usage")
            deadline = time.time() + 2.0
            while time.time() < deadline and not app._submitted:
                time.sleep(0.01)
        self.assertEqual(app._classified, ["check memory usage"])
        self.assertEqual(app._submitted, [("check memory usage", True)])

    def test_superseded_confirmed_matched_desktop_turn_does_not_leak_confirm_destructive(self) -> None:
        from tchiko.desktop_agent import DesktopVisionAgent
        from tchiko.live_guardrails import KillSwitch, VerbalConfirmGate, guard_action
        from tchiko.system_tools import LinuxSystemToolkit

        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(config_path=Path(tmp) / "settings.json")
            cfg.set_all_permissions(True)
            cfg.data.setdefault("live_mode", {})["enabled"] = True
            toolkit = LinuxSystemToolkit(cfg)
            da = DesktopVisionAgent(cfg, toolkit)
            confirm = VerbalConfirmGate()
            kill = KillSwitch()
            upgrade = SimpleNamespace(
                observe_correction=lambda _t: None,
                confirm=confirm,
                kill=kill,
                check_guard=lambda intent, confirmed=False: guard_action(intent, confirmed=confirmed, kill=kill),
                on_final_turn=lambda _g: None,
                flash_reticle=lambda _l: None,
                speech_timer=SimpleNamespace(mark_classify=lambda: None, mark_planner=lambda: None, finish=lambda: None),
                early=SimpleNamespace(
                    _fired_plan=None,
                    _in_flight_key="",
                    fired_gen=0,
                    covers=lambda _t: False,
                    cancel_fired=lambda: None,
                    reset=lambda: None,
                ),
                finish_speech_timer=lambda: None,
            )
            da.live_upgrade = upgrade

            app = self._make_app(silent=True, speak_flags=False)
            app.config = cfg
            app.live_mode.upgrade = upgrade
            app.engine.desktop_agent = da

            # 1. Destructive matched desktop command queues verbal confirmation
            app._route_voice_transcript("click delete file using my mouse", utterance_gen=1)
            self.assertEqual(confirm.pending, "click delete file using my mouse")
            self.assertFalse(da._confirmed_destructive)

            # 2. User says "yes", but turn is superseded before _run_matched_live_desktop runs
            orig_thread = threading.Thread
            ran = threading.Event()

            class SupersedingThread(orig_thread):
                def start(self_th) -> None:
                    if self_th._target == app._run_matched_live_desktop:
                        app._bump_live_voice_turn()
                        orig_run = self_th._target

                        def _wrapped(*a, **kw):
                            try:
                                return orig_run(*a, **kw)
                            finally:
                                ran.set()

                        self_th._target = _wrapped
                    super().start()

            with patch("threading.Thread", SupersedingThread):
                app._route_voice_transcript("yes", utterance_gen=2)
            self.assertTrue(ran.wait(timeout=2.0))

            # Confirmation must NOT leak onto desktop_agent; subsequent unconfirmed goal must get 409
            self.assertFalse(da._confirmed_destructive)
            with patch.object(da._controller, "ensure_ready", return_value=(True, "mock")):
                res = da.run_goal("delete /tmp/other_important_file")
            self.assertEqual(res.exit_code, 409)

    def test_current_confirmed_matched_desktop_turn_confirms_and_resets_on_abort(self) -> None:
        app = self._make_app(silent=True, speak_flags=False)
        confirm_calls: list[bool] = []
        app.engine.desktop_agent._confirmed_destructive = False

        def _confirm() -> None:
            confirm_calls.append(True)
            app.engine.desktop_agent._confirmed_destructive = True

        def _abort_goal(*_a, **_k):
            # Simulate early abort (e.g. kill-switch) returning before DesktopVisionAgent resets flag
            return SimpleNamespace(exit_code=130, output="Stopped.")

        app.engine.desktop_agent.confirm_destructive = _confirm
        app.engine.desktop_agent.run_goal = _abort_goal
        turn_id = app._bump_live_voice_turn()
        app._run_matched_live_desktop(
            "click delete file using my mouse",
            cancel_seq=1,
            turn_id=turn_id,
            turn_gen=1,
            confirmed_destructive=True,
        )
        self.assertEqual(confirm_calls, [True])
        self.assertFalse(app.engine.desktop_agent._confirmed_destructive)

    def test_overlapping_brief_and_silent_turns_preserve_brief_speech_state(self) -> None:
        app = self._make_app(silent=True, speak_flags=True)
        with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
            app._route_voice_transcript("give me a brief on disk usage", utterance_gen=1)
            deadline = time.time() + 2.0
            while time.time() < deadline and not app._submitted:
                time.sleep(0.01)
            self.assertTrue(app._live_brief_requested)

            # An unrelated non-voice or silent completion must NOT clear the active brief flag
            app._on_agent_response_done("unrelated ui chat", "ok", False)
            self.assertTrue(app._live_brief_requested)

            # `<tchiko_response>` for the in-flight brief turn still speaks
            app._on_tchiko_response_ready(SimpleNamespace(text="Disk is 42 percent full.", tone="warm"))
            self.assertEqual(app._spoken, ["Disk is 42 percent full."])

            # Completing the brief prompt clears the flag
            app._on_agent_response_done("give me a brief on disk usage", "Disk is 42% full.", True)
            self.assertFalse(app._live_brief_requested)

    def test_concurrent_silent_turn_does_not_leak_drop_or_double_speak_brief(self) -> None:
        app = self._make_app(silent=True, speak_flags=True)
        try:
            with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
                # Case A: Brief Turn 1 + Silent Turn 2 -> Turn 2 <tchiko_response> must stay silent and NOT drop Turn 1 brief
                app._route_voice_transcript("give me a brief on disk usage", utterance_gen=1)
                deadline = time.time() + 2.0
                while time.time() < deadline and len(app._submitted) < 1:
                    time.sleep(0.005)
                app._route_voice_transcript("restart nginx service", utterance_gen=2)
                deadline = time.time() + 2.0
                while time.time() < deadline and len(app._submitted) < 2:
                    time.sleep(0.005)

                app._on_tchiko_response_ready(SimpleNamespace(text="Nginx restarted silently.", tone="warm"))
                self.assertEqual(app._spoken, [])

                # Turn 1 completes BEFORE Turn 2: brief MUST still be spoken once
                app._on_agent_response_done("give me a brief on disk usage", "Root disk is 42% full.", True)
                deadline = time.time() + 2.0
                while time.time() < deadline and not app._spoken:
                    time.sleep(0.005)
                self.assertEqual(app._spoken, ["All done!"])
                app._on_agent_response_done(
                    "restart nginx service",
                    "<tchiko_response>Nginx restarted silently.</tchiko_response>",
                    True,
                )
                self.assertFalse(app._live_brief_requested)

                # Case B: Brief Turn 3 emits <tchiko_response>, then Silent Turn 4 dispatches -> Turn 3 must NOT double-speak
                app._spoken.clear()
                app._submitted.clear()
                app._route_voice_transcript("give me a brief on disk usage", utterance_gen=3)
                deadline = time.time() + 2.0
                while time.time() < deadline and len(app._submitted) < 1:
                    time.sleep(0.005)
                app._on_tchiko_response_ready(SimpleNamespace(text="Disk is 42% full.", tone="warm"))
                self.assertEqual(app._spoken, ["Disk is 42% full."])

                app._route_voice_transcript("check memory", utterance_gen=4)
                deadline = time.time() + 2.0
                while time.time() < deadline and len(app._submitted) < 2:
                    time.sleep(0.005)
                app._on_agent_response_done("give me a brief on disk usage", "Root disk is 42% full.", True)
                time.sleep(0.02)
                self.assertEqual(app._spoken, ["Disk is 42% full."])
                app._on_agent_response_done("check memory", "Memory ok.", True)
                self.assertFalse(app._live_brief_requested)
        finally:
            pool = getattr(app, "_direct_dispatch_pool", None)
            if pool is not None:
                pool.shutdown()

    def test_brief_state_rolls_back_on_submit_error_or_destroyed_window_and_is_bounded(self) -> None:
        busy_events: list[bool] = []
        app = self._make_app(silent=True, speak_flags=True)
        app.voice_engine.set_agent_busy = lambda b: busy_events.append(bool(b))
        try:
            with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
                # 1. Exception during submit_live_prompt_off_gtk rolls back brief state and busy flag
                app.assistant_win.submit_live_prompt_off_gtk = (
                    lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("dispatch boom"))
                )
                tid1 = app._bump_live_voice_turn()
                app._dispatch_live_prompt_to_agent(
                    "give me a brief on cpu", tid1, 1, live_direct=False, speak_done_override=True
                )
                self.assertEqual(getattr(app, "_pending_brief_prompts", None), [])
                self.assertFalse(app._live_brief_requested)
                self.assertEqual(busy_events[-1], False)

                # 2. Destroyed assistant_win skips dispatch and leaves brief state clean
                app.assistant_win._destroyed = True
                app.assistant_win.submit_live_prompt_off_gtk = lambda *_a, **_k: None
                tid2 = app._bump_live_voice_turn()
                app._dispatch_live_prompt_to_agent(
                    "give me a brief on disk", tid2, 2, live_direct=False, speak_done_override=True
                )
                self.assertEqual(getattr(app, "_pending_brief_prompts", None), [])
                self.assertFalse(app._live_brief_requested)

                # 3. Dropped completions cannot grow _pending_brief_prompts unboundedly
                app.assistant_win._destroyed = False
                for i in range(30):
                    tid = app._bump_live_voice_turn()
                    app._dispatch_live_prompt_to_agent(
                        f"give me a brief {i}", tid, i + 3, live_direct=False, speak_done_override=True
                    )
                self.assertLessEqual(len(app._pending_brief_prompts), 8)
        finally:
            pool = getattr(app, "_direct_dispatch_pool", None)
            if pool is not None:
                pool.shutdown()

    def test_standby_dispatch_pool_shutdown_race_and_handover_under_pre_submit_jitter(self) -> None:
        from main import _StandbyDispatchPool

        # 1. Concurrent submit() vs shutdown(): no task executes after shutdown() returns
        def _run_one_race() -> None:
            pool = _StandbyDispatchPool(prewarm=2, max_idle=4)
            gate = threading.Event()
            ran_after_shutdown: list[bool] = []
            shutdown_done = threading.Event()

            def _task() -> None:
                if shutdown_done.is_set():
                    ran_after_shutdown.append(True)

            def _sub() -> None:
                gate.wait()
                pool.submit(_task, handover_sec=0.0)

            def _shut() -> None:
                gate.wait()
                pool.shutdown()
                shutdown_done.set()

            t1 = threading.Thread(target=_sub)
            t2 = threading.Thread(target=_shut)
            t1.start()
            t2.start()
            gate.set()
            t1.join(timeout=1.0)
            t2.join(timeout=1.0)
            time.sleep(0.005)
            pool.shutdown()
            self.assertEqual(ran_after_shutdown, [])

        for _ in range(25):
            _run_one_race()

        # 2. Pre-submit jitter (3ms in set_agent_busy) must not race completion_event.clear()
        app = self._make_app(silent=True, speak_flags=False)
        try:
            completion_event = threading.Event()
            prompts_seen: list[str] = []

            def _submit_inline(prompt: str, _from_voice: bool = False) -> None:
                completion_event.clear()

                def _bg() -> None:
                    time.sleep(0.004)
                    prompts_seen.append(prompt)
                    completion_event.set()

                threading.Thread(target=_bg, daemon=True).start()

            app.assistant_win.submit_inline_prompt = _submit_inline
            app.voice_engine.set_agent_busy = lambda _b: time.sleep(0.003)

            with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
                for idx, cmd in enumerate(("check kernel logs", "check memory pressure"), start=1):
                    app._on_voice_transcript(cmd, utterance_gen=idx)
                    self.assertTrue(completion_event.wait(timeout=2.0))
            self.assertEqual(prompts_seen, ["check kernel logs", "check memory pressure"])
        finally:
            pool = getattr(app, "_direct_dispatch_pool", None)
            if pool is not None:
                pool.shutdown()

    def test_suppressed_brief_tchiko_response_recovered_after_real_engine_tag_strip(self) -> None:
        from tchiko.conversation import parse_tchiko_response_tag, strip_tchiko_response_tags

        app = self._make_app(silent=True, speak_flags=True)
        try:
            with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
                # Case 1: Tag-only brief reply suppressed during overlapping silent turn, then stripped
                app._route_voice_transcript("give me a brief on disk usage", utterance_gen=1)
                deadline = time.time() + 2.0
                while time.time() < deadline and len(app._submitted) < 1:
                    time.sleep(0.005)
                app._route_voice_transcript("restart nginx service", utterance_gen=2)
                deadline = time.time() + 2.0
                while time.time() < deadline and len(app._submitted) < 2:
                    time.sleep(0.005)

                raw1 = "<tchiko_response>Disk is 42% full.</tchiko_response>"
                resp1 = parse_tchiko_response_tag(raw1)
                app.engine.last_tchiko_response = resp1
                app._on_tchiko_response_ready(resp1)
                self.assertEqual(app._spoken, [])  # suppressed while silent turn is latest

                app._on_agent_response_done("give me a brief on disk usage", strip_tchiko_response_tags(raw1), True)
                self.assertEqual(app._spoken, ["Disk is 42% full."])

                # Silent turn emits its own tag and completes silently without speaking
                raw_s = "<tchiko_response>Nginx restarted.</tchiko_response>"
                resp_s = parse_tchiko_response_tag(raw_s)
                app.engine.last_tchiko_response = resp_s
                app._on_tchiko_response_ready(resp_s)
                app._on_agent_response_done("restart nginx service", strip_tchiko_response_tags(raw_s), True)
                self.assertEqual(app._spoken, ["Disk is 42% full."])

                # Case 2: Tag + body brief reply suppressed during overlap, then tag stripped before done
                app._spoken.clear()
                app._route_voice_transcript("give me a brief on cpu usage", utterance_gen=3)
                deadline = time.time() + 2.0
                while time.time() < deadline and len(app._submitted) < 3:
                    time.sleep(0.005)
                app._route_voice_transcript("check memory", utterance_gen=4)
                deadline = time.time() + 2.0
                while time.time() < deadline and len(app._submitted) < 4:
                    time.sleep(0.005)

                raw2 = "<tchiko_response>CPU is at 12%.</tchiko_response>\nLoad average is 0.42."
                resp2 = parse_tchiko_response_tag(raw2)
                app.engine.last_tchiko_response = resp2
                app._on_tchiko_response_ready(resp2)
                app._on_agent_response_done("give me a brief on cpu usage", strip_tchiko_response_tags(raw2), True)
                self.assertEqual(app._spoken, ["CPU is at 12%."])
                app._on_agent_response_done("check memory", "Memory ok.", True)
        finally:
            pool = getattr(app, "_direct_dispatch_pool", None)
            if pool is not None:
                pool.shutdown()

    def test_active_voice_stream_preserved_across_concurrent_silent_turn(self) -> None:
        app = self._make_app(silent=True, speak_flags=True)
        app.config.data["voice"]["stream_tts"] = True
        app.config.data["voice"]["prefer_tchiko_response_tag"] = False
        fed: list[str] = []
        cancelled: list[bool] = []
        finished: list[bool] = []

        class _FakeStream:
            def feed(self, tok: str) -> None:
                fed.append(tok)

            def cancel(self) -> None:
                cancelled.append(True)

            def finish(self) -> bool:
                finished.append(True)
                return True

        app.voice_engine.start_stream_session = lambda **_k: _FakeStream()
        try:
            with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
                tid1 = app._bump_live_voice_turn()
                app._dispatch_live_prompt_to_agent(
                    "give me a brief on disk usage", tid1, 1, live_direct=False, speak_done_override=True
                )
                stream = app._active_voice_stream
                self.assertIsNotNone(stream)
                app._on_agent_response_token(1, "Disk is ", True)

                # Concurrent silent turn dispatches and completes while brief turn is still streaming
                tid2 = app._bump_live_voice_turn()
                app._dispatch_live_prompt_to_agent(
                    "restart nginx", tid2, 2, live_direct=True, speak_done_override=False
                )
                self.assertIs(app._active_voice_stream, stream)
                app._on_agent_response_done("restart nginx", "ok", True)
                self.assertIs(app._active_voice_stream, stream)
                self.assertEqual(finished, [])

                app._on_agent_response_token(1, "42% full.", True)
                app._on_agent_response_done("give me a brief on disk usage", "Disk is 42% full.", True)
                self.assertIsNone(app._active_voice_stream)
                self.assertEqual(fed, ["Disk is ", "42% full."])
                self.assertEqual(cancelled, [])
                self.assertEqual(finished, [True])
        finally:
            pool = getattr(app, "_direct_dispatch_pool", None)
            if pool is not None:
                pool.shutdown()

    def test_duplicate_brief_prompts_complete_in_reverse_order_without_swap(self) -> None:
        app = self._make_app(silent=True, speak_flags=True)
        try:
            with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
                app._route_voice_transcript("give me a brief on disk usage", utterance_gen=1)
                deadline = time.time() + 2.0
                while time.time() < deadline and len(app._submitted) < 1:
                    time.sleep(0.005)
                app._route_voice_transcript("give me a brief on disk usage", utterance_gen=2)
                deadline = time.time() + 2.0
                while time.time() < deadline and len(app._submitted) < 2:
                    time.sleep(0.005)

                app._on_tchiko_response_ready(SimpleNamespace(text="Disk is 42% full (turn 2).", tone="warm"))
                self.assertEqual(app._spoken, ["Disk is 42% full (turn 2)."])

                app._on_agent_response_done(
                    "give me a brief on disk usage",
                    "<tchiko_response>Disk is 42% full (turn 2).</tchiko_response>",
                    True,
                )
                self.assertEqual(app._spoken, ["Disk is 42% full (turn 2)."])

                app._on_agent_response_done(
                    "give me a brief on disk usage",
                    "<tchiko_response>Disk is 41% full (turn 1).</tchiko_response>",
                    True,
                )
                self.assertEqual(
                    app._spoken,
                    ["Disk is 42% full (turn 2).", "Disk is 41% full (turn 1)."],
                )
        finally:
            pool = getattr(app, "_direct_dispatch_pool", None)
            if pool is not None:
                pool.shutdown()

    def test_pending_voice_turns_eviction_preserves_active_brief_turn(self) -> None:
        app = self._make_app(silent=True, speak_flags=True)
        try:
            with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
                tid0 = app._bump_live_voice_turn()
                app._dispatch_live_prompt_to_agent(
                    "give me a brief on disk usage", tid0, 1, live_direct=False, speak_done_override=True
                )
                app._on_tchiko_response_ready(SimpleNamespace(text="Disk is 42% full.", tone="warm"))
                self.assertEqual(app._spoken, ["Disk is 42% full."])

                for i in range(1, 9):
                    tid = app._bump_live_voice_turn()
                    app._dispatch_live_prompt_to_agent(
                        f"silent cmd {i}", tid, i + 1, live_direct=True, speak_done_override=False
                    )
                self.assertEqual(len(app._voice_turns), 8)
                self.assertIn("give me a brief on disk usage", app._pending_brief_prompts)

                app._on_agent_response_done(
                    "give me a brief on disk usage",
                    "<tchiko_response>Disk is 42% full.</tchiko_response>",
                    True,
                )
                self.assertEqual(app._spoken, ["Disk is 42% full."])
        finally:
            pool = getattr(app, "_direct_dispatch_pool", None)
            if pool is not None:
                pool.shutdown()


class TestRcDirectActionSilentMode(unittest.TestCase):
    def _make_service(self, *, silent: bool = True, speak_flags: bool = True):
        from tchiko.remote.service import RemoteControlService

        svc = RemoteControlService.__new__(RemoteControlService)
        sent: list[dict] = []
        spoken: list[str] = []
        classified: list[str] = []
        prompts: list[str] = []
        svc._busy = False
        svc._noca_busy_epoch = None
        svc._live_tts_epoch = 0
        svc._last_rc_spoken_text = ""
        svc._live_mode = None
        svc._loop = None
        svc.config = SimpleNamespace(
            data={
                "live_mode": {"silent_actions": silent},
                "voice": {
                    "speak_acknowledgements": speak_flags,
                    "speak_progress": speak_flags,
                    "speak_completions": speak_flags,
                },
            }
        )
        svc.engine = SimpleNamespace(
            memory={"history": []},
            record_turn=lambda *_a, **_k: None,
            stop_desktop_control=lambda: None,
        )
        svc._display_cwd = lambda: "~"  # type: ignore[method-assign]

        async def _send(_client, payload):
            sent.append(payload)

        async def _speak(_client, text, _uid, _epoch, speak_on_host=False):
            spoken.append(text)

        async def _prompt(_client, text, **_k):
            prompts.append(text)

        svc._send_encrypted = _send  # type: ignore[method-assign]
        svc._stream_rc_tts_async = _speak  # type: ignore[method-assign]
        svc._handle_remote_prompt = _prompt  # type: ignore[method-assign]
        ve = SimpleNamespace(
            stop_speaking=lambda: None,
            last_spoken_text="",
            classify_voice_turn=lambda text, history=None: (
                classified.append(text) or ("talk" if "how are you" in text else "task")
            ),
            stream_casual_reply=lambda *_a, **_k: "I'm good!",
        )
        svc._ensure_voice_and_live = lambda: (ve, None)  # type: ignore[method-assign]
        return svc, sent, spoken, classified, prompts

    def test_rc_matched_desktop_skips_classify(self) -> None:
        svc, _sent, _spoken, classified, prompts = self._make_service()
        client = SimpleNamespace(ws=SimpleNamespace(closed=False))
        asyncio.run(
            svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "m1", "client_transcript": "open firefox"},
            )
        )
        self.assertEqual(classified, [])
        self.assertEqual(prompts, ["open firefox"])

    def test_rc_noca_action_silent_and_casual_talk_speaks(self) -> None:
        svc, sent, spoken, _classified, _prompts = self._make_service(silent=True, speak_flags=True)
        client = SimpleNamespace(ws=SimpleNamespace(closed=False))
        with patch("tchiko.noca_live.noca_experiment_enabled", return_value=True):
            with patch(
                "tchiko.noca_live.try_noca_live_command",
                return_value=SimpleNamespace(handled=True, output="Checked disks", reason="completed"),
            ):
                asyncio.run(
                    svc._process_live_voice_utterance(
                        client,  # type: ignore[arg-type]
                        {"utterance_id": "n1", "client_transcript": "check disk space please"},
                    )
                )
        self.assertEqual(spoken, [])
        self.assertTrue(any(m.get("type") == "live_voice_stage" and m.get("stage") == "idle" for m in sent))

        asyncio.run(
            svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "t1", "client_transcript": "how are you today"},
            )
        )
        self.assertEqual(spoken, ["I'm good!"])

    def test_rc_public_config_exposes_silent_actions_default_true(self) -> None:
        from tchiko.remote.service import RemoteControlService

        pub = RemoteControlService._public_config({})
        self.assertTrue(pub["live_mode"]["silent_actions"])
        self.assertFalse(pub["voice"]["speak_acknowledgements"])
        self.assertFalse(pub["voice"]["speak_progress"])
        self.assertFalse(pub["voice"]["speak_completions"])


class TestPerTurnAttributionAndPool(unittest.TestCase):
    def _build_real_app(self, root: Path, *, stream_tts: bool = False, prefer_tag: bool = True):
        from collections import deque
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import GLib, Gtk

        from main import TchikoApplication, _StandbyDispatchPool
        from tchiko import agent_engine, assistant_window, brain as brain_mod, config_manager
        from tchiko.system_tools import LinuxSystemToolkit

        stack = contextlib.ExitStack()
        try:
            stack.enter_context(patch.object(config_manager, "ANTIGRAVITY_YAML_PATH", root / "test.yaml"))
            stack.enter_context(patch.object(agent_engine, "MEMORY_FILE", root / "memory.json"))
            stack.enter_context(patch.object(agent_engine, "CHAT_DB_PATH", root / "chat.db"))
            stack.enter_context(patch.object(agent_engine, "EXPERIENCES_DIR", root / "experiences"))
            stack.enter_context(patch.object(assistant_window, "probe_live_requirements", return_value=[]))
            stack.enter_context(patch("tchiko.noca_live.noca_experiment_enabled", return_value=False))
            stack.enter_context(patch.object(brain_mod, "BRAIN_KNOWLEDGE_PATH", root / "brain_knowledge.json"))
            stack.enter_context(patch.object(brain_mod, "BRAIN_HISTORY_PATH", root / "brain_history.jsonl"))
            stack.enter_context(patch.object(brain_mod, "DEFAULT_AUDIT_LOG_PATH", root / "audit_log.jsonl"))
            stack.enter_context(patch.object(brain_mod, "DEFAULT_MEMORY_PATH", root / "memory.json"))
            stack.enter_context(patch.object(brain_mod, "DEFAULT_CHAT_DB_PATH", root / "chat.db"))
            stack.enter_context(patch.object(brain_mod, "DEFAULT_MACROS_PATH", root / "desktop_macros.json"))

            cfg = ConfigManager(root / "settings.json")
            cfg.data["live_mode"]["silent_actions"] = True
            cfg.data["live_mode"]["direct_execute"] = True
            cfg.data["voice"]["speak_completions"] = True
            cfg.data["voice"]["stream_tts"] = stream_tts
            cfg.data["voice"]["prefer_tchiko_response_tag"] = prefer_tag
            cfg.data.setdefault("learning", {})["brain_auto_consolidate"] = False

            toolkit = LinuxSystemToolkit(cfg)
            engine = agent_engine.TchikoAgentEngine(cfg, toolkit, experiences_dir=root / "experiences")
            engine.brain.stop_scheduler()
            engine.brain = brain_mod.AdaptiveBrain(
                config=cfg,
                experiences=engine.experiences,
                skills=engine.skills,
                toolkit=toolkit,
                knowledge_path=root / "brain_knowledge.json",
                history_path=root / "brain_history.jsonl",
                chat_db_path=root / "chat.db",
                audit_log_path=root / "audit_log.jsonl",
                memory_path=root / "memory.json",
                macros_path=root / "desktop_macros.json",
            )

            app = TchikoApplication.__new__(TchikoApplication)
            app.Gtk, app.GLib = Gtk, GLib
            app.config = cfg
            app.toolkit = toolkit
            app.engine = engine
            app._test_cleanup_stack = stack
            app._live_voice_turn = 0
            app._last_voice_utterance_gen = 0
            app._voice_transcript_lock = threading.Lock()
            app._early_owner_turn = None
            app._early_owner_seq = 0
            app._early_owner_gen = 0
            app._active_voice_stream = None
            app._active_voice_stream_turn_id = None
            app._tchiko_response_spoken = False
            app._live_brief_requested = False
            app._pending_brief_prompts = []
            app._brief_state_lock = threading.Lock()
            app._voice_turns = []
            app._suppressed_tchiko_resp_refs = deque(maxlen=16)
            app._retired_tchiko_resp_refs = deque(maxlen=16)
            app._ack_cancel_event = None
            app._direct_dispatch_pool = _StandbyDispatchPool(prewarm=4, max_idle=12)

            spoken: list[str] = []
            app.ghost_win = SimpleNamespace(
                show_speech_bubble=lambda *_a, **_k: None,
                set_voice_state=lambda *_a: None,
            )
            app.live_mode = SimpleNamespace(is_active=True, upgrade=None, stop=lambda: None)
            app.voice_engine = SimpleNamespace(
                is_active=True,
                is_speaking=False,
                last_spoken_text="",
                _live_session=1,
                stop_speaking=lambda: None,
                speak=lambda text, **_k: spoken.append(text),
                speak_ack=lambda *_a: None,
                should_speak_ack=lambda _p: False,
                generate_start_ack=lambda _p: "On it!",
                narrate_action=lambda *_a, **_k: None,
                set_agent_busy=lambda *_a: None,
                classify_voice_turn=lambda *_a, **_k: "task",
                stream_casual_reply=lambda *_a, **_k: "ok",
                start_stream_session=lambda **_k: None,
                generate_done_summary=lambda prompt, _reply: f"Summary: {prompt}",
            )

            brain = Gtk.Box()
            brain.experiences_view = None
            with patch.object(assistant_window, "BrainView", return_value=brain):
                app.assistant_win = assistant_window.TchikoAssistantWindow(
                    cfg,
                    toolkit,
                    engine,
                    on_open_settings=lambda: None,
                    on_ghost_state=lambda *_a: None,
                    on_response_done=app._on_agent_response_done,
                    on_tool_progress=app._on_agent_tool_progress,
                    on_response_token=app._on_agent_response_token,
                )
            engine.set_tchiko_response_callback(app._on_tchiko_response_ready)
            engine.sessions.add_turn_memory = lambda *_a, **_k: None  # type: ignore[method-assign]
            return app, engine, spoken, Gtk
        except BaseException:
            stack.close()
            raise

    def test_real_engine_interleaved_brief_and_silent_both_orders(self) -> None:
        from tchiko import agent_engine, config_manager, env_store
        from tchiko.conversation import TchikoResponseStreamFilter

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_env_dir = env_store.active_store_dir()
            env_store.bind_store_dir(root / "env")
            try:
                app, engine, spoken, Gtk = self._build_real_app(root)
                done_prompts: list[str] = []
                orig_done = app._on_agent_response_done

                def _spy_done(prompt: str, full_reply: str, from_voice: bool) -> None:
                    orig_done(prompt, full_reply, from_voice)
                    done_prompts.append(prompt)

                app._on_agent_response_done = _spy_done  # type: ignore[method-assign]
                app.assistant_win.on_response_done = _spy_done

                def _pump_until(count: int) -> None:
                    deadline = time.monotonic() + 3.0
                    while len(done_prompts) < count and time.monotonic() < deadline:
                        while Gtk.events_pending():
                            Gtk.main_iteration_do(False)
                        time.sleep(0.005)
                    self.assertGreaterEqual(len(done_prompts), count)

                try:
                    with (
                        patch.object(config_manager, "ANTIGRAVITY_YAML_PATH", root / "test.yaml"),
                        patch.object(agent_engine, "MEMORY_FILE", root / "memory.json"),
                        patch.object(agent_engine, "CHAT_DB_PATH", root / "chat.db"),
                        patch.object(agent_engine, "EXPERIENCES_DIR", root / "experiences"),
                        patch("tchiko.noca_live.noca_experiment_enabled", return_value=False),
                    ):
                        for use_stream_filter, order, gen_base in (
                            (False, ("t2", "t3", "t4", "t1"), 1),
                            (True, ("t1", "t3", "t2", "t4"), 10),
                            (True, ("t2", "t3", "t4", "t1"), 20),
                        ):
                            spoken.clear()
                            done_prompts.clear()
                            dispatched = {k: threading.Event() for k in ("t1", "t2", "t3", "t4")}
                            gates = {k: threading.Event() for k in ("t1", "t2", "t3", "t4")}

                            async def _fake_handle(
                                prompt,
                                on_thought,
                                on_tool_call,
                                on_token,
                                on_complete,
                                on_state_change,
                                on_approval_needed=None,
                                on_clarification_needed=None,
                                on_experience_event=None,
                                on_phase=None,
                                *,
                                live_direct=False,
                                _dispatched=dispatched,
                                _gates=gates,
                                _use_stream=use_stream_filter,
                            ):
                                if "disk" in prompt:
                                    _dispatched["t1"].set()
                                    _gates["t1"].wait(timeout=2.0)
                                    raw = "<tchiko_response>Disk is 42% full.</tchiko_response>"
                                elif "nginx" in prompt:
                                    _dispatched["t2"].set()
                                    _gates["t2"].wait(timeout=2.0)
                                    raw = "<tchiko_response>Nginx restarted.</tchiko_response>"
                                elif "cpu" in prompt:
                                    _dispatched["t3"].set()
                                    _gates["t3"].wait(timeout=2.0)
                                    raw = "<tchiko_response>CPU is at 12%.</tchiko_response>"
                                else:
                                    _dispatched["t4"].set()
                                    _gates["t4"].wait(timeout=2.0)
                                    raw = "<tchiko_response>Memory ok.</tchiko_response>"
                                if _use_stream:
                                    rf = TchikoResponseStreamFilter(on_response=engine._capture_tchiko_response)
                                    vis = rf.feed(raw) + rf.flush()
                                    if vis:
                                        on_token(vis)
                                on_complete(raw)

                            engine._handle_prompt = _fake_handle  # type: ignore[method-assign]
                            app._on_voice_transcript("give me a brief on disk usage", utterance_gen=gen_base, session=1)
                            self.assertTrue(dispatched["t1"].wait(timeout=2.0))
                            app._on_voice_transcript("restart nginx", utterance_gen=gen_base + 1, session=1)
                            self.assertTrue(dispatched["t2"].wait(timeout=2.0))
                            app._on_voice_transcript("give me a brief on cpu usage", utterance_gen=gen_base + 2, session=1)
                            self.assertTrue(dispatched["t3"].wait(timeout=2.0))
                            app._on_voice_transcript("check memory", utterance_gen=gen_base + 3, session=1)
                            self.assertTrue(dispatched["t4"].wait(timeout=2.0))

                            for idx, key in enumerate(order, start=1):
                                gates[key].set()
                                _pump_until(idx)

                            self.assertEqual(sorted(spoken), ["CPU is at 12%.", "Disk is 42% full."])
                finally:
                    TestLiveStreamCancellationAndIsolation._cleanup_real_app(app, engine, Gtk)
            finally:
                env_store.bind_store_dir(old_env_dir)

    def test_voice_stream_isolation_against_silent_and_superseded_brief(self) -> None:
        app = TestDesktopDirectActionSilentMode()._make_app(silent=True, speak_flags=True)
        app.config.data["voice"]["stream_tts"] = True
        app.config.data["voice"]["prefer_tchiko_response_tag"] = False

        class _FakeStream:
            def __init__(self) -> None:
                self.fed: list[str] = []
                self.cancelled = False
                self.finished = False

            def feed(self, tok: str) -> None:
                self.fed.append(tok)

            def cancel(self) -> None:
                self.cancelled = True

            def finish(self) -> bool:
                self.finished = True
                return True

        streams: list[_FakeStream] = []
        app.voice_engine.start_stream_session = lambda **_k: streams.append(_FakeStream()) or streams[-1]
        try:
            with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
                tid1 = app._bump_live_voice_turn()
                app._dispatch_live_prompt_to_agent(
                    "give me a brief on disk", tid1, 1, live_direct=False, speak_done_override=True
                )
                s1 = streams[0]
                app._on_agent_response_token(tid1, "Disk ", True)

                tid2 = app._bump_live_voice_turn()
                app._dispatch_live_prompt_to_agent(
                    "restart nginx", tid2, 2, live_direct=True, speak_done_override=False
                )
                app._on_agent_response_token(tid2, "[SILENT]", True)
                app._on_agent_response_done("restart nginx", "[SILENT]", True)
                self.assertEqual(s1.fed, ["Disk "])
                self.assertFalse(s1.cancelled)

                tid3 = app._bump_live_voice_turn()
                app._dispatch_live_prompt_to_agent(
                    "give me a brief on cpu", tid3, 3, live_direct=False, speak_done_override=True
                )
                s2 = streams[1]
                self.assertTrue(s1.cancelled)

                # Late tokens/completion from superseded Brief T1 must not feed or finish s2
                app._on_agent_response_token(tid1, "[OLD_BRIEF]", True)
                app._on_agent_response_done("give me a brief on disk", "Disk 42%.", True)
                self.assertIs(app._active_voice_stream, s2)
                self.assertFalse(s2.cancelled)
                self.assertFalse(s2.finished)

                app._on_agent_response_token(tid3, "CPU 12%.", True)
                app._on_agent_response_done("give me a brief on cpu", "CPU 12%.", True)
                self.assertEqual(s2.fed, ["CPU 12%."])
                self.assertTrue(s2.finished)
                self.assertIsNone(app._active_voice_stream)
        finally:
            pool = getattr(app, "_direct_dispatch_pool", None)
            if pool is not None:
                pool.shutdown()

    def test_duplicate_identical_brief_prompts_mixed_tagged_and_untagged(self) -> None:
        from tchiko.conversation import parse_tchiko_response_tag, strip_tchiko_response_tags

        app = TestDesktopDirectActionSilentMode()._make_app(silent=True, speak_flags=True)
        try:
            with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
                app._route_voice_transcript("give me a brief on disk usage", utterance_gen=1)
                deadline = time.monotonic() + 2.0
                while len(app._submitted) < 1 and time.monotonic() < deadline:
                    time.sleep(0.002)
                app._route_voice_transcript("give me a brief on disk usage", utterance_gen=2)
                deadline = time.monotonic() + 2.0
                while len(app._submitted) < 2 and time.monotonic() < deadline:
                    time.sleep(0.002)

                raw2 = "<tchiko_response>Disk 42% (T2).</tchiko_response>"
                resp2 = parse_tchiko_response_tag(raw2)
                app.engine.last_tchiko_response = resp2
                app._on_tchiko_response_ready(resp2)

                # Turn 1 completes first with plain untagged text
                app._on_agent_response_done("give me a brief on disk usage", "Disk 41% details (T1).", True)
                app._on_agent_response_done("give me a brief on disk usage", strip_tchiko_response_tags(raw2), True)
                deadline = time.monotonic() + 1.0
                while len(app._spoken) < 2 and time.monotonic() < deadline:
                    time.sleep(0.005)
                self.assertEqual(len(app._spoken), 2)
                self.assertEqual(app._spoken[0], "Disk 42% (T2).")
                self.assertEqual(app._voice_turns, [])
        finally:
            pool = getattr(app, "_direct_dispatch_pool", None)
            if pool is not None:
                pool.shutdown()

    def test_standby_dispatch_pool_prewarm_ready(self) -> None:
        from main import _StandbyDispatchPool

        pool = _StandbyDispatchPool()
        try:
            self.assertEqual(len(pool._idle), 4)
            self.assertEqual(pool._max_idle, 12)
            self.assertTrue(all(w.ready.is_set() for w in pool._idle))
            seen: list[int] = []
            done = threading.Event()

            def _job(idx: int) -> None:
                seen.append(idx)
                if len(seen) == 4:
                    done.set()

            for i in range(4):
                pool.submit(_job, i, handover_sec=0.01)
            self.assertTrue(done.wait(timeout=1.0))
            self.assertEqual(sorted(seen), [0, 1, 2, 3])
        finally:
            pool.shutdown()

    def test_agent_engine_per_turn_on_tchiko_response_payload(self) -> None:
        from tchiko import agent_engine, brain as brain_mod, config_manager, env_store
        from tchiko.conversation import TchikoResponse, TchikoResponseStreamFilter
        from tchiko.system_tools import LinuxSystemToolkit

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_env_dir = env_store.active_store_dir()
            env_store.bind_store_dir(root / "env")
            try:
                with (
                    patch.object(config_manager, "ANTIGRAVITY_YAML_PATH", root / "test.yaml"),
                    patch.object(agent_engine, "MEMORY_FILE", root / "memory.json"),
                    patch.object(agent_engine, "CHAT_DB_PATH", root / "chat.db"),
                    patch.object(agent_engine, "EXPERIENCES_DIR", root / "experiences"),
                    patch.object(brain_mod, "BRAIN_KNOWLEDGE_PATH", root / "brain_knowledge.json"),
                    patch.object(brain_mod, "BRAIN_HISTORY_PATH", root / "brain_history.jsonl"),
                    patch.object(brain_mod, "DEFAULT_AUDIT_LOG_PATH", root / "audit_log.jsonl"),
                    patch.object(brain_mod, "DEFAULT_MEMORY_PATH", root / "memory.json"),
                    patch.object(brain_mod, "DEFAULT_CHAT_DB_PATH", root / "chat.db"),
                    patch.object(brain_mod, "DEFAULT_MACROS_PATH", root / "desktop_macros.json"),
                ):
                    cfg = ConfigManager(root / "settings.json")
                    cfg.data.setdefault("learning", {})["brain_auto_consolidate"] = False
                    toolkit = LinuxSystemToolkit(cfg)
                    engine = agent_engine.TchikoAgentEngine(cfg, toolkit, experiences_dir=root / "experiences")
                    engine.brain.stop_scheduler()
                    engine.brain = brain_mod.AdaptiveBrain(
                        config=cfg,
                        experiences=engine.experiences,
                        skills=engine.skills,
                        toolkit=toolkit,
                        knowledge_path=root / "brain_knowledge.json",
                        history_path=root / "brain_history.jsonl",
                        chat_db_path=root / "chat.db",
                        audit_log_path=root / "audit_log.jsonl",
                        memory_path=root / "memory.json",
                        macros_path=root / "desktop_macros.json",
                    )
                    engine.sessions.add_turn_memory = lambda *_a, **_k: None  # type: ignore[method-assign]
                    try:
                        barrier = threading.Barrier(2)
                        resps_a: list[TchikoResponse] = []
                        resps_b: list[TchikoResponse] = []
                        done_a = threading.Event()
                        done_b = threading.Event()

                        async def _fake_handle(
                            prompt,
                            on_thought,
                            on_tool_call,
                            on_token,
                            on_complete,
                            on_state_change,
                            on_approval_needed=None,
                            on_clarification_needed=None,
                            on_experience_event=None,
                            on_phase=None,
                            *,
                            live_direct=False,
                        ):
                            barrier.wait(timeout=2.0)
                            if "alpha" in prompt:
                                rf = TchikoResponseStreamFilter(on_response=engine._capture_tchiko_response)
                                raw = "<tchiko_response tone='calm'>Alpha done.</tchiko_response>"
                                rf.feed(raw)
                                rf.flush()
                                on_complete(raw)
                            else:
                                on_complete("<tchiko_response tone='warm'>Beta done.</tchiko_response>")

                        engine._handle_prompt = _fake_handle  # type: ignore[method-assign]
                        engine.process_prompt_async(
                            "alpha task",
                            on_thought=lambda _t: None,
                            on_tool_call=lambda _n, _a: None,
                            on_token=lambda _t: None,
                            on_complete=lambda _f: done_a.set(),
                            on_state_change=lambda _s: None,
                            live_direct=True,
                            on_tchiko_response=lambda r: resps_a.append(r),
                        )
                        engine.process_prompt_async(
                            "beta task",
                            on_thought=lambda _t: None,
                            on_tool_call=lambda _n, _a: None,
                            on_token=lambda _t: None,
                            on_complete=lambda _f: done_b.set(),
                            on_state_change=lambda _s: None,
                            live_direct=True,
                            on_tchiko_response=lambda r: resps_b.append(r),
                        )
                        self.assertTrue(done_a.wait(timeout=3.0))
                        self.assertTrue(done_b.wait(timeout=3.0))
                        self.assertEqual(len(resps_a), 1)
                        self.assertEqual(len(resps_b), 1)
                        self.assertIsInstance(resps_a[0], TchikoResponse)
                        self.assertIsInstance(resps_b[0], TchikoResponse)
                        self.assertEqual((resps_a[0].text, resps_a[0].tone), ("Alpha done.", "calm"))
                        self.assertEqual((resps_b[0].text, resps_b[0].tone), ("Beta done.", "warm"))
                    finally:
                        deadline = time.monotonic() + 2.0
                        while engine.active_task_count() > 0 and time.monotonic() < deadline:
                            time.sleep(0.005)
                        engine.brain.stop_scheduler()
                        engine.shutdown()
            finally:
                env_store.bind_store_dir(old_env_dir)


class TestLiveStreamCancellationAndIsolation(unittest.TestCase):
    @staticmethod
    def _pump_until(Gtk, condition, timeout: float = 3.0) -> None:
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            time.sleep(0.002)
        if not condition():
            raise AssertionError("Timed out waiting for condition")

    @staticmethod
    def _cleanup_real_app(app, engine, Gtk) -> None:
        try:
            app.assistant_win.destroy()
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
        except Exception:
            pass
        deadline = time.monotonic() + 2.0
        while getattr(engine, "active_task_count", None) and engine.active_task_count() > 0 and time.monotonic() < deadline:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            time.sleep(0.002)
        brain = getattr(engine, "brain", None)
        if brain is not None and hasattr(brain, "stop_scheduler"):
            try:
                brain.stop_scheduler()
            except Exception:
                pass
        engine.shutdown()
        pool = getattr(app, "_direct_dispatch_pool", None)
        if pool is not None:
            pool.shutdown()
        stack = getattr(app, "_test_cleanup_stack", None)
        if stack is not None:
            stack.close()

    def test_2a_barge_in_stop_talking_suppresses_late_stream_tokens_and_summary(self) -> None:
        from tchiko import env_store

        class _FakeStream:
            def __init__(self) -> None:
                self.fed: list[str] = []
                self.cancelled = False
                self.finished = False
                self.spoken_any = False

            def feed(self, tok: str) -> None:
                if not self.cancelled:
                    self.fed.append(tok)
                    self.spoken_any = True

            def cancel(self) -> None:
                self.cancelled = True

            def finish(self) -> bool:
                self.finished = True
                return self.spoken_any and not self.cancelled

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_env = env_store.active_store_dir()
            env_store.bind_store_dir(root / "env")
            try:
                app, engine, spoken, Gtk = TestPerTurnAttributionAndPool()._build_real_app(
                    root, stream_tts=True, prefer_tag=False
                )
                try:
                    streams: list[_FakeStream] = []
                    app.voice_engine.start_stream_session = lambda **_k: streams.append(_FakeStream()) or streams[-1]
                    done_prompts: list[str] = []
                    orig_done = app._on_agent_response_done
                    app._on_agent_response_done = lambda p, r, f: (orig_done(p, r, f), done_prompts.append(p))
                    app.assistant_win.on_response_done = app._on_agent_response_done

                    started = threading.Event()
                    allow_late = threading.Event()

                    async def _handle(prompt, on_thought, on_tool_call, on_token, on_complete, *_a, **_k):
                        started.set()
                        on_token("Disk usage is 42 percent. ")
                        allow_late.wait(timeout=3.0)
                        on_token("Late token after barge-in.")
                        on_complete("Disk usage is 42 percent. Late token after barge-in.")

                    engine._handle_prompt = _handle  # type: ignore[method-assign]
                    with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
                        app._on_voice_transcript("give me a brief on disk usage", utterance_gen=1, session=1)
                        self.assertTrue(started.wait(timeout=2.0))
                        self._pump_until(Gtk, lambda: len(streams) == 1 and streams[0].spoken_any)
                        app._on_voice_transcript("stop talking", utterance_gen=2, session=1)
                        self.assertTrue(streams[0].cancelled)
                        allow_late.set()
                        self._pump_until(Gtk, lambda: len(done_prompts) == 1)
                    time.sleep(0.03)
                    self.assertEqual(streams[0].fed, ["Disk usage is 42 percent. "])
                    self.assertEqual(spoken, [])
                    self.assertEqual(app._voice_turns, [])
                finally:
                    self._cleanup_real_app(app, engine, Gtk)
            finally:
                env_store.bind_store_dir(old_env)

    def test_2b_stream_supersede_does_not_interrupt_new_stream(self) -> None:
        from tchiko import env_store

        class _FakeStream:
            def __init__(self) -> None:
                self.fed: list[str] = []
                self.cancelled = False
                self.finished = False
                self.spoken_any = False

            def feed(self, tok: str) -> None:
                if not self.cancelled:
                    self.fed.append(tok)
                    self.spoken_any = True

            def cancel(self) -> None:
                self.cancelled = True

            def finish(self) -> bool:
                self.finished = True
                return self.spoken_any and not self.cancelled

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_env = env_store.active_store_dir()
            env_store.bind_store_dir(root / "env")
            try:
                app, engine, spoken, Gtk = TestPerTurnAttributionAndPool()._build_real_app(
                    root, stream_tts=True, prefer_tag=False
                )
                try:
                    streams: list[_FakeStream] = []
                    app.voice_engine.start_stream_session = lambda **_k: streams.append(_FakeStream()) or streams[-1]
                    done_prompts: list[str] = []
                    orig_done = app._on_agent_response_done
                    app._on_agent_response_done = lambda p, r, f: (orig_done(p, r, f), done_prompts.append(p))
                    app.assistant_win.on_response_done = app._on_agent_response_done

                    t1_started = threading.Event()
                    t1_late = threading.Event()
                    t2_started = threading.Event()
                    t2_done = threading.Event()

                    async def _handle(prompt, on_thought, on_tool_call, on_token, on_complete, *_a, **_k):
                        if "disk" in prompt:
                            t1_started.set()
                            on_token("Disk is 42 percent. ")
                            t1_late.wait(timeout=3.0)
                            on_token("[LATE_T1]")
                            on_complete("Disk is 42 percent. [LATE_T1]")
                        else:
                            t2_started.set()
                            on_token("CPU is ")
                            t2_done.wait(timeout=3.0)
                            on_token("12 percent.")
                            on_complete("CPU is 12 percent.")

                    engine._handle_prompt = _handle  # type: ignore[method-assign]
                    with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
                        app._on_voice_transcript("give me a brief on disk usage", utterance_gen=1, session=1)
                        self.assertTrue(t1_started.wait(timeout=2.0))
                        self._pump_until(Gtk, lambda: len(streams) == 1 and streams[0].spoken_any)
                        app.voice_engine.is_speaking = True
                        app._on_voice_transcript("give me a brief on cpu usage", utterance_gen=2, session=1)
                        self.assertTrue(t2_started.wait(timeout=2.0))
                        self._pump_until(Gtk, lambda: len(streams) == 2 and "CPU is " in streams[1].fed)
                        self.assertTrue(streams[0].cancelled)

                        t1_late.set()
                        self._pump_until(Gtk, lambda: len(done_prompts) == 1)
                        time.sleep(0.03)
                        self.assertEqual(spoken, [])
                        self.assertNotIn("[LATE_T1]", streams[1].fed)

                        t2_done.set()
                        self._pump_until(Gtk, lambda: len(done_prompts) == 2)
                    self.assertEqual(streams[1].fed, ["CPU is ", "12 percent."])
                    self.assertTrue(streams[1].finished)
                    self.assertEqual(spoken, [])
                finally:
                    self._cleanup_real_app(app, engine, Gtk)
            finally:
                env_store.bind_store_dir(old_env)

    def _run_6b_case(self, silent_mode: bool) -> None:
        from tchiko import env_store
        from tchiko.conversation import TchikoResponseStreamFilter

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_env = env_store.active_store_dir()
            env_store.bind_store_dir(root / "env")
            try:
                app, engine, spoken, Gtk = TestPerTurnAttributionAndPool()._build_real_app(root)
                app.config.data["live_mode"]["silent_actions"] = silent_mode
                app.config.data["voice"]["speak_completions"] = True
                try:
                    voice_done = threading.Event()
                    typed_done = threading.Event()
                    orig_done = app._on_agent_response_done

                    def _spy_done(p: str, r: str, fv: bool) -> None:
                        orig_done(p, r, fv)
                        if fv:
                            voice_done.set()
                        else:
                            typed_done.set()

                    app._on_agent_response_done = _spy_done  # type: ignore[method-assign]
                    app.assistant_win.on_response_done = _spy_done

                    t1_in = threading.Event()
                    t1_go = threading.Event()
                    t2_in = threading.Event()
                    t2_go = threading.Event()

                    async def _handle(prompt, on_thought, on_tool_call, on_token, on_complete, *_a, **_k):
                        if "disk" in prompt:
                            t1_in.set()
                            t1_go.wait(timeout=3.0)
                            rf = TchikoResponseStreamFilter(on_response=engine._capture_tchiko_response)
                            raw = "<tchiko_response>Voice Disk 42%.</tchiko_response>"
                            rf.feed(raw)
                            rf.flush()
                            on_complete(raw)
                        else:
                            t2_in.set()
                            t2_go.wait(timeout=3.0)
                            rf = TchikoResponseStreamFilter(on_response=engine._capture_tchiko_response)
                            raw = "<tchiko_response>TYPED CHAT RESPONSE.</tchiko_response>"
                            rf.feed(raw)
                            rf.flush()
                            on_complete(raw)

                    engine._handle_prompt = _handle  # type: ignore[method-assign]
                    with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
                        app._on_voice_transcript("give me a brief on disk usage", utterance_gen=1, session=1)
                        self.assertTrue(t1_in.wait(timeout=2.0))
                        app.assistant_win._dispatch_prompt("explain python gil", from_voice=False)
                        self.assertTrue(t2_in.wait(timeout=2.0))

                        # Even if a non-voice token arrives with tid == voice turn_id, it must not stream.
                        talk_fed: list[str] = []
                        talk_state = {"finished": False}
                        talk_stream = SimpleNamespace(
                            fed=talk_fed,
                            feed=lambda t: talk_fed.append(t),
                            finish=lambda: talk_state.__setitem__("finished", True) or True,
                            cancel=lambda: None,
                        )
                        app._active_voice_stream = talk_stream
                        app._on_agent_response_token(app._live_voice_turn, "TYPED_TOK", False)
                        self.assertEqual(talk_fed, [])

                        t2_go.set()
                        self._pump_until(Gtk, typed_done.is_set)
                        # Active talk stream must NOT be finished by unrelated from_voice=False completion
                        self.assertFalse(talk_state["finished"])
                        self.assertEqual(spoken, [])

                        t1_go.set()
                        self._pump_until(Gtk, voice_done.is_set)
                    self.assertEqual(spoken, ["Voice Disk 42%."])
                finally:
                    self._cleanup_real_app(app, engine, Gtk)
            finally:
                env_store.bind_store_dir(old_env)

    def test_6b_typed_chat_isolated_in_silent_non_silent_and_talk_stream_modes(self) -> None:
        for silent_mode in (True, False):
            with self.subTest(silent_actions=silent_mode):
                self._run_6b_case(silent_mode)

        # Also check from_voice=False completion with empty _voice_turns does not finish an active talk stream
        from main import TchikoApplication

        bare_app = TchikoApplication.__new__(TchikoApplication)
        bare_app.config = SimpleNamespace(data={"live_mode": {"silent_actions": True}, "voice": {"speak_completions": False}})
        bare_app._brief_state_lock = threading.Lock()
        bare_app._voice_turns = []
        bare_app._suppressed_tchiko_resp_refs = []
        bare_app._retired_tchiko_resp_refs = []
        talk_state = {"finished": False}
        talk_stream = SimpleNamespace(finish=lambda: talk_state.__setitem__("finished", True) or True)
        bare_app._active_voice_stream = talk_stream
        bare_app.voice_engine = SimpleNamespace(is_active=True, set_agent_busy=lambda *_a: None)
        bare_app._on_agent_response_done("typed prompt", "reply", False)
        self.assertFalse(talk_state["finished"])
        self.assertIs(bare_app._active_voice_stream, talk_stream)

    def test_remote_service_prompt_does_not_leak_tchiko_response_to_desktop(self) -> None:
        from tchiko import agent_engine, brain as brain_mod, config_manager, env_store
        from tchiko.conversation import TchikoResponseStreamFilter
        from tchiko.remote.service import RemoteControlService
        from tchiko.system_tools import LinuxSystemToolkit

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_env = env_store.active_store_dir()
            env_store.bind_store_dir(root / "env")
            try:
                with (
                    patch.object(config_manager, "ANTIGRAVITY_YAML_PATH", root / "test.yaml"),
                    patch.object(agent_engine, "MEMORY_FILE", root / "memory.json"),
                    patch.object(agent_engine, "CHAT_DB_PATH", root / "chat.db"),
                    patch.object(agent_engine, "EXPERIENCES_DIR", root / "experiences"),
                    patch.object(brain_mod, "BRAIN_KNOWLEDGE_PATH", root / "brain_knowledge.json"),
                    patch.object(brain_mod, "BRAIN_HISTORY_PATH", root / "brain_history.jsonl"),
                    patch.object(brain_mod, "DEFAULT_AUDIT_LOG_PATH", root / "audit_log.jsonl"),
                    patch.object(brain_mod, "DEFAULT_MEMORY_PATH", root / "memory.json"),
                    patch.object(brain_mod, "DEFAULT_CHAT_DB_PATH", root / "chat.db"),
                    patch.object(brain_mod, "DEFAULT_MACROS_PATH", root / "desktop_macros.json"),
                ):
                    cfg = ConfigManager(root / "settings.json")
                    cfg.data.setdefault("learning", {})["brain_auto_consolidate"] = False
                    toolkit = LinuxSystemToolkit(cfg)
                    engine = agent_engine.TchikoAgentEngine(cfg, toolkit, experiences_dir=root / "experiences")
                    engine.brain.stop_scheduler()
                    engine.brain = brain_mod.AdaptiveBrain(
                        config=cfg,
                        experiences=engine.experiences,
                        skills=engine.skills,
                        toolkit=toolkit,
                        knowledge_path=root / "brain_knowledge.json",
                        history_path=root / "brain_history.jsonl",
                        chat_db_path=root / "chat.db",
                        audit_log_path=root / "audit_log.jsonl",
                        memory_path=root / "memory.json",
                        macros_path=root / "desktop_macros.json",
                    )
                    engine.sessions.add_turn_memory = lambda *_a, **_k: None  # type: ignore[method-assign]
                    desktop_resps: list[str] = []
                    engine.set_tchiko_response_callback(lambda r: desktop_resps.append(r.text))
                    svc = RemoteControlService(
                        config=cfg,
                        toolkit=toolkit,
                        engine=engine,
                        port=0,
                        use_tls=False,
                        pair_store_path=root / "rc_pair.json",
                    )
                    done_ev = threading.Event()
                    sent_frames: list[dict] = []

                    async def _fake_send(_client, payload):
                        sent_frames.append(payload)
                        if isinstance(payload, dict) and payload.get("type") == "reply_complete":
                            done_ev.set()

                    svc._send_encrypted = _fake_send  # type: ignore[method-assign]
                    svc._schedule_send = lambda payload: (
                        sent_frames.append(payload),
                        done_ev.set() if isinstance(payload, dict) and payload.get("type") == "reply_complete" else None,
                    )

                    async def _fake_handle(prompt, on_thought, on_tool_call, on_token, on_complete, *_a, **_k):
                        rf = TchikoResponseStreamFilter(on_response=engine._capture_tchiko_response)
                        raw = "<tchiko_response>RC ONLY RESPONSE.</tchiko_response>Visible RC text."
                        rf.feed(raw)
                        rf.flush()
                        on_complete(raw)

                    engine._handle_prompt = _fake_handle  # type: ignore[method-assign]
                    try:
                        asyncio.run(svc._handle_remote_prompt(SimpleNamespace(), "check uptime", from_live_voice=False))
                        self.assertTrue(done_ev.wait(timeout=3.0))
                        self.assertEqual(desktop_resps, [])
                        completed_frames = [f for f in sent_frames if f.get("type") == "reply_complete"]
                        self.assertEqual(len(completed_frames), 1)
                        self.assertEqual(completed_frames[0]["text"], "Visible RC text.")
                    finally:
                        deadline = time.monotonic() + 2.0
                        while engine.active_task_count() > 0 and time.monotonic() < deadline:
                            time.sleep(0.005)
                        engine.brain.stop_scheduler()
                        engine.shutdown()
            finally:
                env_store.bind_store_dir(old_env)

    def test_live_mode_off_cancels_stream_and_clears_inflight_brief_turns(self) -> None:
        from main import TchikoApplication
        from tchiko import env_store

        class _FakeStream:
            def __init__(self) -> None:
                self.cancelled = False
                self.finished = False

            def feed(self, _tok: str) -> None:
                pass

            def cancel(self) -> None:
                self.cancelled = True

            def finish(self) -> bool:
                self.finished = True
                return not self.cancelled

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_env = env_store.active_store_dir()
            env_store.bind_store_dir(root / "env")
            try:
                app, engine, spoken, Gtk = TestPerTurnAttributionAndPool()._build_real_app(
                    root, stream_tts=True, prefer_tag=False
                )
                try:
                    busy_calls: list[bool] = []
                    app.voice_engine.set_agent_busy = lambda flag: busy_calls.append(bool(flag))
                    streams: list[_FakeStream] = []
                    app.voice_engine.start_stream_session = lambda **_k: streams.append(_FakeStream()) or streams[-1]

                    started = threading.Event()
                    allow_done = threading.Event()
                    done_ev = threading.Event()
                    orig_done = app._on_agent_response_done
                    app._on_agent_response_done = lambda p, r, f: (orig_done(p, r, f), done_ev.set())
                    app.assistant_win.on_response_done = app._on_agent_response_done

                    async def _handle(prompt, on_thought, on_tool_call, on_token, on_complete, *_a, **_k):
                        started.set()
                        allow_done.wait(timeout=3.0)
                        on_complete("<tchiko_response>Should never speak after off.</tchiko_response>")

                    engine._handle_prompt = _handle  # type: ignore[method-assign]
                    with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
                        app._on_voice_transcript("give me a brief on disk usage", utterance_gen=1, session=1)
                        self.assertTrue(started.wait(timeout=2.0))
                        self._pump_until(Gtk, lambda: len(streams) == 1)

                        app.voice_engine.is_active = False
                        app._on_live_mode_state("off", "Stopped")
                        self.assertTrue(streams[0].cancelled)
                        self.assertEqual(app._voice_turns, [])
                        self.assertFalse(app._live_brief_requested)
                        self.assertFalse(busy_calls[-1])

                        allow_done.set()
                        self._pump_until(Gtk, done_ev.is_set)
                    time.sleep(0.03)
                    self.assertEqual(spoken, [])
                finally:
                    self._cleanup_real_app(app, engine, Gtk)
            finally:
                env_store.bind_store_dir(old_env)

        # Verify bare TchikoApplication.__new__ instance tolerates _on_live_mode_state("off", "")
        bare = TchikoApplication.__new__(TchikoApplication)
        bare._on_live_mode_state("off", "Stopped")
        self.assertEqual(bare._voice_turns, [])
        self.assertFalse(bare._live_brief_requested)

    def test_submit_live_prompt_off_gtk_cleans_up_when_engine_raises_and_destroyed(self) -> None:
        from tchiko import env_store

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_env = env_store.active_store_dir()
            env_store.bind_store_dir(root / "env")
            try:
                app, engine, _spoken, Gtk = TestPerTurnAttributionAndPool()._build_real_app(root)
                try:
                    def _boom(**_kwargs):
                        raise RuntimeError("engine boom")

                    engine.process_prompt_async = _boom  # type: ignore[method-assign]
                    with self.assertRaisesRegex(RuntimeError, "engine boom"):
                        app.assistant_win.submit_live_prompt_off_gtk(
                            "check disk",
                            from_voice=True,
                            live_direct=True,
                            on_response_done=lambda *_a: None,
                        )
                    self._pump_until(Gtk, lambda: not app.assistant_win._active_tasks and not app.assistant_win._aborted_live_tids)
                    self.assertEqual(app.assistant_win._active_tasks, {})
                    self.assertEqual(app.assistant_win._task_done_callbacks, {})

                    # Destroyed window rejects submission cleanly
                    app.assistant_win._destroyed = True
                    res = app.assistant_win.submit_live_prompt_off_gtk("check cpu", from_voice=True, live_direct=True)
                    self.assertIsNone(res)
                finally:
                    self._cleanup_real_app(app, engine, Gtk)
            finally:
                env_store.bind_store_dir(old_env)

    def test_agent_engine_does_not_double_invoke_on_complete_when_callback_raises(self) -> None:
        from tchiko import agent_engine, brain as brain_mod, config_manager, env_store
        from tchiko.system_tools import LinuxSystemToolkit

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_env = env_store.active_store_dir()
            env_store.bind_store_dir(root / "env")
            try:
                with (
                    patch.object(config_manager, "ANTIGRAVITY_YAML_PATH", root / "test.yaml"),
                    patch.object(agent_engine, "MEMORY_FILE", root / "memory.json"),
                    patch.object(agent_engine, "CHAT_DB_PATH", root / "chat.db"),
                    patch.object(agent_engine, "EXPERIENCES_DIR", root / "experiences"),
                    patch.object(brain_mod, "BRAIN_KNOWLEDGE_PATH", root / "brain_knowledge.json"),
                    patch.object(brain_mod, "BRAIN_HISTORY_PATH", root / "brain_history.jsonl"),
                    patch.object(brain_mod, "DEFAULT_AUDIT_LOG_PATH", root / "audit_log.jsonl"),
                    patch.object(brain_mod, "DEFAULT_MEMORY_PATH", root / "memory.json"),
                    patch.object(brain_mod, "DEFAULT_CHAT_DB_PATH", root / "chat.db"),
                    patch.object(brain_mod, "DEFAULT_MACROS_PATH", root / "desktop_macros.json"),
                ):
                    cfg = ConfigManager(root / "settings.json")
                    cfg.data.setdefault("learning", {})["brain_auto_consolidate"] = False
                    toolkit = LinuxSystemToolkit(cfg)
                    engine = agent_engine.TchikoAgentEngine(cfg, toolkit, experiences_dir=root / "experiences")
                    engine.brain.stop_scheduler()
                    engine.brain = brain_mod.AdaptiveBrain(
                        config=cfg,
                        experiences=engine.experiences,
                        skills=engine.skills,
                        toolkit=toolkit,
                        knowledge_path=root / "brain_knowledge.json",
                        history_path=root / "brain_history.jsonl",
                        chat_db_path=root / "chat.db",
                        audit_log_path=root / "audit_log.jsonl",
                        memory_path=root / "memory.json",
                        macros_path=root / "desktop_macros.json",
                    )
                    engine.sessions.add_turn_memory = lambda *_a, **_k: None  # type: ignore[method-assign]
                    calls: list[str] = []
                    done_ev = threading.Event()

                    def _on_complete(text: str) -> None:
                        calls.append(text)
                        done_ev.set()
                        raise RuntimeError("caller callback failure")

                    async def _fake_handle(prompt, on_thought, on_tool_call, on_token, on_complete, *_a, **_k):
                        on_complete("ok")

                    engine._handle_prompt = _fake_handle  # type: ignore[method-assign]
                    try:
                        engine.process_prompt_async(
                            "check status",
                            on_thought=lambda _t: None,
                            on_tool_call=lambda _n, _a: None,
                            on_token=lambda _t: None,
                            on_complete=_on_complete,
                            on_state_change=lambda _s: None,
                            live_direct=True,
                        )
                        self.assertTrue(done_ev.wait(timeout=3.0))
                        time.sleep(0.05)
                        self.assertEqual(calls, ["ok"])
                    finally:
                        deadline = time.monotonic() + 2.0
                        while engine.active_task_count() > 0 and time.monotonic() < deadline:
                            time.sleep(0.005)
                        engine.brain.stop_scheduler()
                        engine.shutdown()
            finally:
                env_store.bind_store_dir(old_env)

    def test_pre_registration_stop_talking_mutes_in_flight_classify_and_brief_turns(self) -> None:
        import main as tchiko_main
        from tchiko import env_store
        from tchiko.conversation import TchikoResponseStreamFilter

        class _FakeStream:
            def __init__(self) -> None:
                self.fed: list[str] = []
                self.cancelled = False
                self.finished = False

            def feed(self, tok: str) -> None:
                if not self.cancelled:
                    self.fed.append(tok)

            def cancel(self) -> None:
                self.cancelled = True

            def finish(self) -> bool:
                self.finished = True
                return not self.cancelled and bool(self.fed)

        # 1D (direct_execute=False in classify_voice_turn) + follow-up T2 unmuted + turn_id=0 unmuted
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_env = env_store.active_store_dir()
            env_store.bind_store_dir(root / "env")
            try:
                app, engine, spoken, Gtk = TestPerTurnAttributionAndPool()._build_real_app(
                    root, stream_tts=False, prefer_tag=True
                )
                app.config.data["live_mode"]["direct_execute"] = False
                app.config.data["live_mode"]["silent_actions"] = False
                app.config.data["voice"]["speak_completions"] = True
                try:
                    self.assertFalse(app._is_voice_turn_muted(0))
                    self.assertFalse(app._is_voice_turn_muted(None))

                    in_classify = threading.Event()
                    release_classify = threading.Event()
                    done_prompts: list[str] = []
                    orig_done = app._on_agent_response_done
                    app._on_agent_response_done = lambda p, r, f: (orig_done(p, r, f), done_prompts.append(p))
                    app.assistant_win.on_response_done = app._on_agent_response_done

                    def _slow_classify(text, history=None):
                        if "disk" in text:
                            in_classify.set()
                            release_classify.wait(timeout=3.0)
                        return "task"

                    app.voice_engine.classify_voice_turn = _slow_classify

                    async def _handle(prompt, on_thought, on_tool_call, on_token, on_complete, *_a, **_k):
                        rf = TchikoResponseStreamFilter(on_response=engine._capture_tchiko_response)
                        if "disk" in prompt:
                            raw = "<tchiko_response>T1 muted disk.</tchiko_response>"
                        else:
                            raw = "<tchiko_response>T2 unmuted cpu.</tchiko_response>"
                        rf.feed(raw)
                        rf.flush()
                        on_complete(raw)

                    engine._handle_prompt = _handle  # type: ignore[method-assign]
                    with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
                        app._on_voice_transcript("check disk usage", utterance_gen=1, session=1)
                        self.assertTrue(in_classify.wait(timeout=2.0))
                        app._on_voice_transcript("stop talking", utterance_gen=2, session=1)
                        release_classify.set()
                        self._pump_until(Gtk, lambda: len(done_prompts) == 1)
                        time.sleep(0.03)
                        self.assertEqual(spoken, [])
                        self.assertEqual(app._voice_turns, [])

                        # Follow-up T2 gets turn_id > _voice_speech_mute_turn and MUST speak normally
                        app._on_voice_transcript("give me a brief on cpu usage", utterance_gen=3, session=1)
                        self._pump_until(Gtk, lambda: len(done_prompts) == 2)
                    time.sleep(0.03)
                    self.assertEqual(spoken, ["T2 unmuted cpu."])
                    self.assertEqual(app._voice_turns, [])
                finally:
                    self._cleanup_real_app(app, engine, Gtk)
            finally:
                env_store.bind_store_dir(old_env)

        # 1D-bis (direct_execute=True in tchiko-voice-router) across both (prefer_tag=True and stream_tts=True)
        for stream_tts, prefer_tag in ((False, True), (True, False)):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                old_env = env_store.active_store_dir()
                env_store.bind_store_dir(root / "env")
                try:
                    app, engine, spoken, Gtk = TestPerTurnAttributionAndPool()._build_real_app(
                        root, stream_tts=stream_tts, prefer_tag=prefer_tag
                    )
                    try:
                        streams: list[_FakeStream] = []
                        app.voice_engine.start_stream_session = (
                            lambda streams=streams, **_k: streams.append(_FakeStream()) or streams[-1]
                        )

                        in_router = threading.Event()
                        release_router = threading.Event()
                        orig_wants = tchiko_main.wants_live_brief_or_followup

                        def _slow_wants(t, orig_wants=orig_wants, in_router=in_router, release_router=release_router):
                            res = orig_wants(t)
                            if threading.current_thread().name == "tchiko-voice-router" and "disk" in t:
                                in_router.set()
                                release_router.wait(timeout=3.0)
                            return res

                        done_prompts: list[str] = []
                        orig_done = app._on_agent_response_done
                        app._on_agent_response_done = (
                            lambda p, r, f, orig_done=orig_done, done_prompts=done_prompts: (
                                orig_done(p, r, f),
                                done_prompts.append(p),
                            )
                        )
                        app.assistant_win.on_response_done = app._on_agent_response_done

                        async def _handle(
                            prompt,
                            on_thought,
                            on_tool_call,
                            on_token,
                            on_complete,
                            *_a,
                            stream_tts=stream_tts,
                            prefer_tag=prefer_tag,
                            engine=engine,
                            **_k,
                        ):
                            if "disk" in prompt:
                                if stream_tts and not prefer_tag:
                                    on_token("T1 muted stream.")
                                    on_complete("T1 muted stream.")
                                else:
                                    rf = TchikoResponseStreamFilter(on_response=engine._capture_tchiko_response)
                                    raw = "<tchiko_response>T1 muted brief.</tchiko_response>"
                                    rf.feed(raw)
                                    rf.flush()
                                    on_complete(raw)
                            else:
                                if stream_tts and not prefer_tag:
                                    on_token("T2 unmuted stream.")
                                    on_complete("T2 unmuted stream.")
                                else:
                                    rf = TchikoResponseStreamFilter(on_response=engine._capture_tchiko_response)
                                    raw = "<tchiko_response>T2 unmuted brief.</tchiko_response>"
                                    rf.feed(raw)
                                    rf.flush()
                                    on_complete(raw)

                        engine._handle_prompt = _handle  # type: ignore[method-assign]
                        with (
                            patch("tchiko.noca_live.noca_experiment_enabled", return_value=False),
                            patch.object(tchiko_main, "wants_live_brief_or_followup", side_effect=_slow_wants),
                        ):
                            app._on_voice_transcript("give me a brief on disk usage", utterance_gen=1, session=1)
                            self.assertTrue(in_router.wait(timeout=2.0))
                            app._on_voice_transcript("stop talking", utterance_gen=2, session=1)
                            release_router.set()
                            self._pump_until(Gtk, lambda done_prompts=done_prompts: len(done_prompts) == 1)
                            time.sleep(0.03)
                            self.assertEqual(spoken, [])
                            self.assertEqual(streams, [])
                            self.assertEqual(app._voice_turns, [])

                            app._on_voice_transcript("give me a brief on cpu usage", utterance_gen=3, session=1)
                            self._pump_until(Gtk, lambda done_prompts=done_prompts: len(done_prompts) == 2)
                        time.sleep(0.03)
                        if stream_tts and not prefer_tag:
                            self.assertEqual(len(streams), 1)
                            self.assertEqual(streams[0].fed, ["T2 unmuted stream."])
                            self.assertTrue(streams[0].finished)
                        else:
                            self.assertEqual(spoken, ["T2 unmuted brief."])
                    finally:
                        self._cleanup_real_app(app, engine, Gtk)
                finally:
                    env_store.bind_store_dir(old_env)

        # intent == "talk" pre-registration mute + follow-up talk unmuted
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_env = env_store.active_store_dir()
            env_store.bind_store_dir(root / "env")
            try:
                app, engine, spoken, Gtk = TestPerTurnAttributionAndPool()._build_real_app(
                    root, stream_tts=False, prefer_tag=False
                )
                app.config.data["live_mode"]["direct_execute"] = False
                app.config.data["voice"]["speak_casual_talk"] = True
                try:
                    in_talk_classify = threading.Event()
                    release_talk_classify = threading.Event()
                    talk_replies: list[str] = []

                    def _classify_talk(text, history=None):
                        if "first" in text:
                            in_talk_classify.set()
                            release_talk_classify.wait(timeout=3.0)
                        return "talk"

                    app.voice_engine.classify_voice_turn = _classify_talk
                    app.voice_engine.stream_casual_reply = lambda text, **_k: (
                        talk_replies.append(text) or f"Reply to {text}"
                    )

                    with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
                        app._on_voice_transcript("first casual greeting", utterance_gen=1, session=1)
                        self.assertTrue(in_talk_classify.wait(timeout=2.0))
                        app._on_voice_transcript("stop talking", utterance_gen=2, session=1)
                        release_talk_classify.set()
                        time.sleep(0.06)
                        self.assertEqual(spoken, [])
                        self.assertEqual(talk_replies, [])

                        app._on_voice_transcript("second casual greeting", utterance_gen=3, session=1)
                        self._pump_until(Gtk, lambda: len(spoken) == 1)
                    self.assertEqual(spoken, ["Reply to second casual greeting"])
                finally:
                    self._cleanup_real_app(app, engine, Gtk)
            finally:
                env_store.bind_store_dir(old_env)

    def test_pre_registration_live_mode_off_aborts_in_flight_classify_and_brief_turns(self) -> None:
        import main as tchiko_main
        from tchiko import env_store
        from tchiko.conversation import TchikoResponseStreamFilter

        class _FakeStream:
            def __init__(self) -> None:
                self.cancelled = False
                self.finished = False

            def feed(self, _tok: str) -> None:
                pass

            def cancel(self) -> None:
                self.cancelled = True

            def finish(self) -> bool:
                self.finished = True
                return not self.cancelled

        # 3A: direct_execute=False blocked in classify_voice_turn, then Live Mode OFF -> ON restart T2 speaks
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_env = env_store.active_store_dir()
            env_store.bind_store_dir(root / "env")
            try:
                app, engine, spoken, Gtk = TestPerTurnAttributionAndPool()._build_real_app(
                    root, stream_tts=True, prefer_tag=False
                )
                app.config.data["live_mode"]["direct_execute"] = False
                app.config.data["live_mode"]["silent_actions"] = False
                app.config.data["voice"]["speak_completions"] = True
                try:
                    streams: list[_FakeStream] = []
                    app.voice_engine.start_stream_session = lambda **_k: streams.append(_FakeStream()) or streams[-1]
                    busy_calls: list[bool] = []
                    app.voice_engine.set_agent_busy = lambda flag: busy_calls.append(bool(flag))

                    in_classify = threading.Event()
                    release_classify = threading.Event()
                    handled_prompts: list[str] = []
                    done_prompts: list[str] = []
                    orig_done = app._on_agent_response_done
                    app._on_agent_response_done = lambda p, r, f: (orig_done(p, r, f), done_prompts.append(p))
                    app.assistant_win.on_response_done = app._on_agent_response_done

                    def _slow_classify(text, history=None):
                        if "disk" in text:
                            in_classify.set()
                            release_classify.wait(timeout=3.0)
                        return "task"

                    app.voice_engine.classify_voice_turn = _slow_classify

                    async def _handle(prompt, on_thought, on_tool_call, on_token, on_complete, *_a, **_k):
                        handled_prompts.append(prompt)
                        on_token("Restarted reply.")
                        on_complete("Restarted reply.")

                    engine._handle_prompt = _handle  # type: ignore[method-assign]
                    with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
                        app._on_voice_transcript("check disk usage", utterance_gen=1, session=1)
                        self.assertTrue(in_classify.wait(timeout=2.0))
                        app.live_mode.is_active = False
                        app.voice_engine.is_active = False
                        app._on_live_mode_state("off", "Stopped")
                        release_classify.set()
                        time.sleep(0.08)
                        self.assertEqual(handled_prompts, [])
                        self.assertEqual(streams, [])
                        self.assertEqual(app._voice_turns, [])
                        self.assertEqual(spoken, [])
                        self.assertFalse(busy_calls[-1])

                        # Restart Live Mode ("on"): T2 gets higher turn_id and completes + speaks normally
                        app.live_mode.is_active = True
                        app.voice_engine.is_active = True
                        app._on_live_mode_state("listening", "Listening")
                        app._on_voice_transcript("check cpu usage", utterance_gen=2, session=1)
                        self._pump_until(Gtk, lambda: len(done_prompts) == 1)
                    self.assertEqual(handled_prompts, ["check cpu usage"])
                    self.assertEqual(len(streams), 1)
                    self.assertTrue(streams[0].finished)
                finally:
                    self._cleanup_real_app(app, engine, Gtk)
            finally:
                env_store.bind_store_dir(old_env)

        # 3A-bis + monotonic _voice_speech_mute_turn across off -> on + quit() reset
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_env = env_store.active_store_dir()
            env_store.bind_store_dir(root / "env")
            try:
                app, engine, spoken, Gtk = TestPerTurnAttributionAndPool()._build_real_app(
                    root, stream_tts=False, prefer_tag=True
                )
                try:
                    in_router = threading.Event()
                    release_router = threading.Event()
                    orig_wants = tchiko_main.wants_live_brief_or_followup

                    def _slow_wants(t):
                        res = orig_wants(t)
                        if threading.current_thread().name == "tchiko-voice-router" and "disk" in t:
                            in_router.set()
                            release_router.wait(timeout=3.0)
                        return res

                    handled_prompts: list[str] = []
                    done_prompts: list[str] = []
                    orig_done = app._on_agent_response_done
                    app._on_agent_response_done = lambda p, r, f: (orig_done(p, r, f), done_prompts.append(p))
                    app.assistant_win.on_response_done = app._on_agent_response_done

                    async def _handle(prompt, on_thought, on_tool_call, on_token, on_complete, *_a, **_k):
                        handled_prompts.append(prompt)
                        rf = TchikoResponseStreamFilter(on_response=engine._capture_tchiko_response)
                        raw = "<tchiko_response>Post-restart brief.</tchiko_response>"
                        rf.feed(raw)
                        rf.flush()
                        on_complete(raw)

                    engine._handle_prompt = _handle  # type: ignore[method-assign]
                    with (
                        patch("tchiko.noca_live.noca_experiment_enabled", return_value=False),
                        patch.object(tchiko_main, "wants_live_brief_or_followup", side_effect=_slow_wants),
                    ):
                        app._on_voice_transcript("give me a brief on disk usage", utterance_gen=1, session=1)
                        self.assertTrue(in_router.wait(timeout=2.0))
                        t1_id = int(app._live_voice_turn)
                        app._on_voice_transcript("stop talking", utterance_gen=2, session=1)
                        mute_watermark = int(app._voice_speech_mute_turn)
                        self.assertGreaterEqual(mute_watermark, t1_id)

                        # Toggling off -> on MUST keep _voice_speech_mute_turn monotonic (not reset to 0)
                        app.live_mode.is_active = False
                        app.voice_engine.is_active = False
                        app._on_live_mode_state("off", "Stopped")
                        self.assertEqual(app._voice_speech_mute_turn, mute_watermark)
                        self.assertTrue(app._is_voice_turn_muted(t1_id))

                        app.live_mode.is_active = True
                        app.voice_engine.is_active = True
                        app._on_live_mode_state("listening", "Listening")
                        release_router.set()
                        time.sleep(0.08)
                        self.assertEqual(handled_prompts, [])
                        self.assertEqual(spoken, [])
                        self.assertEqual(app._voice_turns, [])

                        # Post-restart T2 gets turn_id > mute_watermark and speaks normally
                        app._on_voice_transcript("give me a brief on cpu usage", utterance_gen=3, session=1)
                        self._pump_until(Gtk, lambda: len(done_prompts) == 1)
                    self.assertEqual(handled_prompts, ["give me a brief on cpu usage"])
                    self.assertEqual(spoken, ["Post-restart brief."])

                    # quit() resets _voice_speech_mute_turn = 0 and bumps _live_voice_turn / cancel epoch
                    prev_turn = app._live_voice_turn
                    prev_epoch = app._voice_stream_cancel_epoch
                    with patch.object(app.Gtk, "main_quit", lambda: None):
                        app.quit()
                    self.assertEqual(app._voice_speech_mute_turn, 0)
                    self.assertGreater(app._live_voice_turn, prev_turn)
                    self.assertGreater(app._voice_stream_cancel_epoch, prev_epoch)
                finally:
                    self._cleanup_real_app(app, engine, Gtk)
            finally:
                env_store.bind_store_dir(old_env)

    def test_speak_done_thread_aborts_on_stop_talking_live_off_supersede_and_quit(self) -> None:
        from tchiko import env_store
        from tchiko.conversation import parse_tchiko_response_tag

        for ctrl_action in ("stop_talking", "live_off", "supersede_2b", "quit"):
            with self.subTest(ctrl_action=ctrl_action):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    old_env = env_store.active_store_dir()
                    env_store.bind_store_dir(root / "env")
                    try:
                        app, engine, spoken, Gtk = TestPerTurnAttributionAndPool()._build_real_app(
                            root, stream_tts=False, prefer_tag=False
                        )
                        try:
                            in_summary = threading.Event()
                            release_summary = threading.Event()

                            def _slow_summary(
                                prompt: str,
                                _reply: str,
                                in_summary=in_summary,
                                release_summary=release_summary,
                            ) -> str:
                                if "disk" in prompt:
                                    in_summary.set()
                                    release_summary.wait(timeout=3.0)
                                    return "Delayed T1 summary!"
                                return "T2 cpu summary!"

                            app.voice_engine.generate_done_summary = _slow_summary

                            async def _handle(prompt, on_thought, on_tool_call, on_token, on_complete, *_a, **_k):
                                on_complete("Line 1\nLine 2\nPlain untagged reply.")

                            engine._handle_prompt = _handle  # type: ignore[method-assign]
                            with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
                                app._on_voice_transcript("give me a brief on disk usage", utterance_gen=1, session=1)
                                self._pump_until(Gtk, in_summary.is_set)
                                if ctrl_action == "stop_talking":
                                    app._on_voice_transcript("stop talking", utterance_gen=2, session=1)
                                elif ctrl_action == "live_off":
                                    app.live_mode.is_active = False
                                    app.voice_engine.is_active = False
                                    app._on_live_mode_state("off", "Stopped")
                                elif ctrl_action == "supersede_2b":
                                    app._on_voice_transcript("give me a brief on cpu usage", utterance_gen=2, session=1)
                                    self._pump_until(Gtk, lambda spoken=spoken: spoken == ["T2 cpu summary!"])
                                elif ctrl_action == "quit":
                                    with patch.object(app.Gtk, "main_quit", lambda: None):
                                        app.quit()
                                release_summary.set()
                                time.sleep(0.08)

                            if ctrl_action == "supersede_2b":
                                self.assertEqual(spoken, ["T2 cpu summary!"])
                            else:
                                self.assertEqual(spoken, [])
                        finally:
                            if ctrl_action == "quit":
                                if getattr(app, "assistant_win", None) is not None:
                                    app.assistant_win.destroy()
                                    while Gtk.events_pending():
                                        Gtk.main_iteration_do(False)
                                self._pump_until(Gtk, lambda engine=engine: engine.active_task_count() == 0, timeout=2.0)
                                engine.brain.stop_scheduler()
                                stack = getattr(app, "_test_cleanup_stack", None)
                                if stack is not None:
                                    stack.close()
                            else:
                                self._cleanup_real_app(app, engine, Gtk)
                    finally:
                        env_store.bind_store_dir(old_env)

        # Direct matched_entry is None: "stop talking" blocks delayed _speak_done and force_speak=True
        with self.subTest(ctrl_action="direct_matched_entry_none_stop_talking"):
            app = TestDesktopDirectActionSilentMode()._make_app(silent=False, speak_flags=True)
            in_summary = threading.Event()
            release_summary = threading.Event()
            done_finish = threading.Event()
            orig_speak = app.voice_engine.speak

            def _slow_bare_summary(_p: str, _r: str) -> str:
                in_summary.set()
                release_summary.wait(timeout=3.0)
                return "Should not speak!"

            app.voice_engine.generate_done_summary = _slow_bare_summary
            app.voice_engine.speak = lambda text, **kw: (orig_speak(text, **kw), done_finish.set())
            app._on_agent_response_done("check disk", "Line 1\nLine 2.", True)
            self.assertTrue(in_summary.wait(timeout=2.0))
            app._on_voice_transcript("stop talking", utterance_gen=1)
            release_summary.set()
            time.sleep(0.06)
            self.assertFalse(done_finish.is_set())
            self.assertEqual(app._spoken, [])

            # Sibling force_speak=True / matched_entry is None after "stop talking", "off", quit()
            resp = parse_tchiko_response_tag("<tchiko_response>Tagged secret.</tchiko_response>")
            app._on_agent_response_done("check disk", "<tchiko_response>Tagged secret.</tchiko_response>", True)
            app._on_tchiko_response_ready(resp, force_speak=True)
            self.assertEqual(app._spoken, [])

            bare_off = TestDesktopDirectActionSilentMode()._make_app(silent=False, speak_flags=True)
            bare_off.live_mode.is_active = False
            bare_off._on_agent_response_done("check disk", "<tchiko_response>Off secret.</tchiko_response>", True)
            bare_off._on_tchiko_response_ready(resp, force_speak=True)
            self.assertEqual(bare_off._spoken, [])

            bare_quit = TestDesktopDirectActionSilentMode()._make_app(silent=False, speak_flags=True)
            bare_quit.Gtk = SimpleNamespace(main_quit=lambda: None)
            bare_quit.live_mode.stop = lambda **_k: None
            bare_quit.engine.desktop_agent.shutdown = lambda: None
            bare_quit.quit()
            bare_quit._on_agent_response_done("check disk", "<tchiko_response>Quit secret.</tchiko_response>", True)
            bare_quit._on_tchiko_response_ready(resp, force_speak=True)
            self.assertEqual(bare_quit._spoken, [])

    def test_pre_submit_toctou_aborts_and_preserves_none_mock_compat(self) -> None:
        from main import TchikoApplication
        from tchiko import env_store

        class _FakeStream:
            def __init__(self) -> None:
                self.cancelled = False

            def feed(self, _tok: str) -> None:
                pass

            def cancel(self) -> None:
                self.cancelled = True

            def finish(self) -> bool:
                return False

        # 1. Pre-off_gtk_submit & mid-submit_live_prompt_off_gtk (entry + pre-process_prompt_async) aborts
        for mode in ("pre_off_gtk_hook", "mid_submit_before_process"):
            with self.subTest(mode=mode):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    old_env = env_store.active_store_dir()
                    env_store.bind_store_dir(root / "env")
                    try:
                        app, engine, spoken, Gtk = TestPerTurnAttributionAndPool()._build_real_app(
                            root, stream_tts=True, prefer_tag=False
                        )
                        try:
                            busy_calls: list[bool] = []
                            streams: list[_FakeStream] = []
                            handled: list[str] = []
                            app.voice_engine.set_agent_busy = lambda flag, busy_calls=busy_calls: busy_calls.append(bool(flag))
                            app.voice_engine.start_stream_session = (
                                lambda streams=streams, **_k: streams.append(_FakeStream()) or streams[-1]
                            )

                            async def _handle(prompt, *_a, handled=handled, **_k):
                                handled.append(prompt)

                            engine._handle_prompt = _handle  # type: ignore[method-assign]

                            entered = threading.Event()
                            release = threading.Event()
                            if mode == "pre_off_gtk_hook":
                                orig_submit = app.assistant_win.submit_live_prompt_off_gtk

                                def _blocked_submit(*a, entered=entered, release=release, orig_submit=orig_submit, **kw):
                                    entered.set()
                                    release.wait(timeout=3.0)
                                    return orig_submit(*a, **kw)

                                app.assistant_win.submit_live_prompt_off_gtk = _blocked_submit  # type: ignore[method-assign]
                            else:
                                import tchiko.assistant_window as aw_mod

                                orig_sig = aw_mod.inspect.signature

                                def _blocked_sig(
                                    target,
                                    orig_sig=orig_sig,
                                    engine=engine,
                                    entered=entered,
                                    release=release,
                                ):
                                    res = orig_sig(target)
                                    if target == engine.process_prompt_async:
                                        entered.set()
                                        release.wait(timeout=3.0)
                                    return res

                            app._live_voice_turn = 1
                            done_ev = threading.Event()
                            ctx = (
                                patch("tchiko.assistant_window.inspect.signature", side_effect=_blocked_sig)
                                if mode == "mid_submit_before_process"
                                else patch("tchiko.noca_live.noca_experiment_enabled", return_value=False)
                            )
                            with ctx:
                                threading.Thread(
                                    target=lambda app=app, done_ev=done_ev: (
                                        app._dispatch_live_prompt_to_agent(
                                            "give me a brief on disk usage",
                                            turn_id=1,
                                            turn_gen=1,
                                            live_direct=False,
                                            speak_done_override=True,
                                        ),
                                        done_ev.set(),
                                    ),
                                    daemon=True,
                                ).start()
                                self.assertTrue(entered.wait(timeout=2.0))
                                app.live_mode.is_active = False
                                app.voice_engine.is_active = False
                                app._on_live_mode_state("off", "Stopped")
                                release.set()
                                self.assertTrue(done_ev.wait(timeout=2.0))
                                self._pump_until(
                                    Gtk,
                                    lambda app=app: not app.assistant_win._active_tasks
                                    and not app.assistant_win._aborted_live_tids,
                                )

                            self.assertEqual(handled, [])
                            self.assertEqual(spoken, [])
                            self.assertEqual(app._voice_turns, [])
                            self.assertTrue(all(s.cancelled for s in streams))
                            self.assertIsNone(app._active_voice_stream)
                            self.assertFalse(busy_calls[-1])
                            self.assertEqual(app.assistant_win._active_tasks, {})
                            self.assertEqual(app.assistant_win._task_done_callbacks, {})
                            self.assertEqual(getattr(app.assistant_win, "_task_tool_callbacks", {}), {})
                            self.assertEqual(app.assistant_win._aborted_live_tids, set())
                        finally:
                            self._cleanup_real_app(app, engine, Gtk)
                    finally:
                        env_store.bind_store_dir(old_env)

        # 2. assistant_win is None (else: branch) pre-process_prompt_async abort
        with self.subTest(mode="else_branch_pre_process"):
            app = TestDesktopDirectActionSilentMode()._make_app(silent=False, speak_flags=True)
            app.ghost_win.set_voice_state = lambda *_a: None
            app.assistant_win = None
            processed: list[str] = []
            busy_calls: list[bool] = []
            app.voice_engine.set_agent_busy = lambda flag: busy_calls.append(bool(flag))

            def _process(**kw):
                processed.append(kw["prompt"])

            app.engine.process_prompt_async = _process
            import main as tchiko_main

            orig_accepts = tchiko_main._callable_accepts_kwargs
            entered = threading.Event()
            release = threading.Event()

            def _slow_accepts(fn, *names):
                if fn is app.engine.process_prompt_async:
                    entered.set()
                    release.wait(timeout=3.0)
                return orig_accepts(fn, *names)

            app._live_voice_turn = 1
            done_ev = threading.Event()
            with patch.object(tchiko_main, "_callable_accepts_kwargs", side_effect=_slow_accepts):
                threading.Thread(
                    target=lambda: (
                        app._dispatch_live_prompt_to_agent(
                            "check disk", turn_id=1, turn_gen=1, live_direct=True, speak_done_override=False
                        ),
                        done_ev.set(),
                    ),
                    daemon=True,
                ).start()
                self.assertTrue(entered.wait(timeout=2.0))
                app.live_mode.is_active = False
                app._on_live_mode_state("off", "Stopped")
                release.set()
                self.assertTrue(done_ev.wait(timeout=2.0))
            self.assertEqual(processed, [])
            self.assertEqual(app._voice_turns, [])
            self.assertFalse(busy_calls[-1])

        # 3. submit_inline_prompt GLib.idle_add deferred fallback aborts when "off" / quit() fires before idle runs
        with self.subTest(mode="submit_inline_idle_abort"):
            app = TestDesktopDirectActionSilentMode()._make_app(silent=False, speak_flags=True)
            queued_idle: list[object] = []
            app.GLib = SimpleNamespace(idle_add=lambda fn, *args: queued_idle.append((fn, args)))
            busy_calls: list[bool] = []
            app.voice_engine.set_agent_busy = lambda flag: busy_calls.append(bool(flag))
            app._live_voice_turn = 1
            app._dispatch_live_prompt_to_agent(
                "check disk", turn_id=1, turn_gen=1, live_direct=True, speak_done_override=False
            )
            self.assertEqual(len(queued_idle), 1)
            app.live_mode.is_active = False
            fn, args = queued_idle[0]  # type: ignore[misc]
            res = fn(*args)
            self.assertFalse(res)
            self.assertEqual(app._submitted, [])
            self.assertEqual(app._voice_turns, [])
            self.assertFalse(busy_calls[-1])

        # 4. None-returning submit_live_prompt_off_gtk mock keeps dispatched=True when Live Mode is active
        with self.subTest(mode="none_returning_mock_compat"):
            app = TestDesktopDirectActionSilentMode()._make_app(silent=True, speak_flags=False)
            mock_calls: list[str] = []
            app.assistant_win.submit_live_prompt_off_gtk = lambda prompt, **_k: (mock_calls.append(prompt) and None)
            app._live_voice_turn = 1
            app._dispatch_live_prompt_to_agent(
                "give me a brief on disk usage", turn_id=1, turn_gen=1, live_direct=False, speak_done_override=True
            )
            self.assertEqual(mock_calls, ["give me a brief on disk usage"])
            self.assertEqual(len(app._voice_turns), 1)
            self.assertTrue(app._live_brief_requested)

        # 5. _on_live_mode_state("off") cancels any extra_stream assigned after _cancel_active_voice_stream returns
        with self.subTest(mode="live_off_extra_stream_cancel"):
            bare = TchikoApplication.__new__(TchikoApplication)
            late_stream = _FakeStream()
            orig_cancel = bare._cancel_active_voice_stream

            def _inject_late_stream(*, mute_pending: bool = False) -> None:
                orig_cancel(mute_pending=mute_pending)
                bare._active_voice_stream = late_stream

            bare._cancel_active_voice_stream = _inject_late_stream  # type: ignore[method-assign]
            bare._on_live_mode_state("off", "Stopped")
            self.assertTrue(late_stream.cancelled)
            self.assertIsNone(bare._active_voice_stream)

    def test_delayed_tool_progress_desktop_narrate_speak_ack_and_quit_lifecycle(self) -> None:
        from tchiko import env_store

        # 1. _on_agent_tool_progress & _on_desktop_step_narrate suppressed on stop talking / off / 2B / quit
        with self.subTest(area="tool_progress_and_desktop_narrate"):
            for action in ("stop_talking", "live_off", "supersede_2b", "quit"):
                app = TestDesktopDirectActionSilentMode()._make_app(silent=False, speak_flags=True)
                app.ghost_win.set_voice_state = lambda *_a: None
                app.assistant_win.set_voice_active = lambda *_a: None
                app.live_mode.stop = lambda **_k: None
                app.engine.desktop_agent.shutdown = lambda: None
                app.Gtk = SimpleNamespace(main_quit=lambda: None)
                app.config.data["voice"]["speak_progress"] = True
                app.remote_service = SimpleNamespace(
                    notify_live_narration=lambda *_a: None,
                    stop=lambda: None,
                )
                t1_id = app._bump_live_voice_turn()
                entry1 = app._register_voice_turn_brief_state(
                    turn_id=t1_id, prompt="check disk", brief_requested=False
                )
                self.assertIsNotNone(entry1)
                if action == "stop_talking":
                    app._on_voice_transcript("stop talking", utterance_gen=2)
                elif action == "live_off":
                    app.live_mode.is_active = False
                    app._on_live_mode_state("off", "Stopped")
                elif action == "supersede_2b":
                    app._bump_live_voice_turn()
                elif action == "quit":
                    app.quit()

                app._on_agent_tool_progress("run_bash", "df -h", turn_entry=entry1, turn_id=t1_id)
                app._on_desktop_step_narrate("Clicked terminal", turn_id=t1_id)
                if action != "supersede_2b":
                    app._on_agent_tool_progress("run_bash", "df -h")
                    app._on_desktop_step_narrate("Clicked terminal")
                self.assertEqual(app._spoken, [], f"{action} leaked narration: {app._spoken}")

        # 2. Per-turn on_tool_progress attribution in TchikoAssistantWindow.submit_live_prompt_off_gtk
        with self.subTest(area="assistant_window_per_turn_tool_progress"):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                old_env = env_store.active_store_dir()
                env_store.bind_store_dir(root / "env")
                try:
                    app, engine, spoken, Gtk = TestPerTurnAttributionAndPool()._build_real_app(
                        root, stream_tts=False, prefer_tag=True
                    )
                    try:
                        app.config.data["live_mode"]["silent_actions"] = False
                        app.config.data["voice"]["speak_progress"] = True
                        narrated: list[str] = []
                        app.voice_engine.narrate_action = lambda name, _args: narrated.append(name)

                        gate = threading.Event()
                        started = threading.Event()

                        async def _handle(prompt, on_thought, on_tool_call, on_token, on_complete, *_a, **_k):
                            started.set()
                            gate.wait(timeout=2.0)
                            on_tool_call("run_bash", "ls")
                            on_complete("ok")

                        engine._handle_prompt = _handle  # type: ignore[method-assign]
                        with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
                            app._on_voice_transcript("check disk", utterance_gen=1, session=1)
                            self.assertTrue(started.wait(timeout=2.0))
                            app._on_voice_transcript("stop talking", utterance_gen=2, session=1)
                            gate.set()
                            self._pump_until(Gtk, lambda: not app.assistant_win._active_tasks and not app._voice_turns)
                        self.assertEqual(narrated, [])
                        self.assertEqual(spoken, [])
                    finally:
                        self._cleanup_real_app(app, engine, Gtk)
                finally:
                    env_store.bind_store_dir(old_env)

        # 3. speak_ack suppressed during 0.18s ack_cancel.wait on 2B supersede / off / stop talking / quit
        for ack_action in ("supersede_2b", "stop_talking", "live_off", "quit"):
            with self.subTest(area="speak_ack", ack_action=ack_action):
                app = TestDesktopDirectActionSilentMode()._make_app(silent=False, speak_flags=True)
                app.ghost_win.set_voice_state = lambda *_a: None
                app.assistant_win.set_voice_active = lambda *_a: None
                app.live_mode.stop = lambda **_k: None
                app.engine.desktop_agent.shutdown = lambda: None
                app.Gtk = SimpleNamespace(main_quit=lambda: None)
                app.config.data["voice"]["prefer_tchiko_response_tag"] = True
                app.config.data["voice"]["stream_tts"] = False
                in_ack_bubble = threading.Event()
                orig_bubble = app.ghost_win.show_speech_bubble

                def _spy_bubble(text: str, orig_bubble=orig_bubble, in_ack_bubble=in_ack_bubble, **kw) -> None:
                    orig_bubble(text, **kw)
                    if "On it!" in text:
                        in_ack_bubble.set()

                app.ghost_win.show_speech_bubble = _spy_bubble
                app._live_voice_turn = 1
                done_ev = threading.Event()
                threading.Thread(
                    target=lambda app=app, done_ev=done_ev: (
                        app._dispatch_live_prompt_to_agent(
                            "install htop", turn_id=1, turn_gen=1, live_direct=True, speak_done_override=False
                        ),
                        done_ev.set(),
                    ),
                    daemon=True,
                ).start()
                self.assertTrue(in_ack_bubble.wait(timeout=2.0))
                if ack_action == "supersede_2b":
                    app._cancel_active_voice_stream(mute_pending=False)
                    app._bump_live_voice_turn()
                elif ack_action == "stop_talking":
                    app._on_voice_transcript("stop talking", utterance_gen=2)
                elif ack_action == "live_off":
                    app.live_mode.is_active = False
                    app._on_live_mode_state("off", "Stopped")
                elif ack_action == "quit":
                    app.quit()
                self.assertTrue(done_ev.wait(timeout=2.0))
                self.assertEqual(app._acks, [])

        # 4. quit() unsubscribes _on_voice_config_sync and blocks _greet_live & _deliver_watchdog_alert
        with self.subTest(area="quit_unsubscribe_and_greet_watchdog"):
            app = TestDesktopDirectActionSilentMode()._make_app(silent=False, speak_flags=True)
            app.Gtk = SimpleNamespace(main_quit=lambda: None)
            unsub_calls: list[object] = []
            start_calls: list[bool] = []
            watchdog_calls: list[str] = []
            app.config.unsubscribe = lambda cb: unsub_calls.append(cb)
            app.live_mode.start = lambda **_k: start_calls.append(True)
            app.live_mode.stop = lambda **_k: None
            app.engine.desktop_agent.shutdown = lambda: None
            app.watchdog = SimpleNamespace(last_trace="trace", stop=lambda: None)
            app.ghost_win.show_watchdog_alert = lambda msg, _t: watchdog_calls.append(msg)
            app.quit()
            self.assertEqual(unsub_calls, [app._on_voice_config_sync])
            self.assertTrue(app._quitting)
            app._on_voice_config_sync({"live_mode": {"enabled": True}, "voice": {"enabled": True}})
            app._greet_live()
            self.assertFalse(app._deliver_watchdog_alert("disk full"))
            self.assertEqual(start_calls, [])
            self.assertEqual(app._spoken, [])
            self.assertEqual(watchdog_calls, [])

    def test_probe_6a_stop_talking_during_stream_cancel_suppresses_bubble_and_speech(self) -> None:
        from tchiko.conversation import parse_tchiko_response_tag

        class _SlowCancelStream:
            def __init__(self, in_cancel: threading.Event, release_cancel: threading.Event) -> None:
                self._in_cancel = in_cancel
                self._release_cancel = release_cancel
                self.cancelled = False

            def feed(self, _tok: str) -> None:
                pass

            def cancel(self) -> None:
                self.cancelled = True
                self._in_cancel.set()
                self._release_cancel.wait(timeout=3.0)

            def finish(self) -> bool:
                return False

        # 1. bound_mode (turn_stream.cancel()) + unbound active_turn is None (stream.cancel(), incl. T2 bump)
        for case in ("bound_turn_stream", "unbound_stream_with_t2_bump"):
            with self.subTest(case=case):
                app = TestDesktopDirectActionSilentMode()._make_app(silent=False, speak_flags=True)
                bubbles: list[str] = []
                app.ghost_win.show_speech_bubble = lambda text, bubbles=bubbles, **_kw: bubbles.append(text)
                in_cancel = threading.Event()
                release_cancel = threading.Event()
                stream = _SlowCancelStream(in_cancel, release_cancel)
                t1 = app._bump_live_voice_turn()
                app._active_voice_stream = stream
                app._active_voice_stream_turn_id = t1

                entry = None
                if case == "bound_turn_stream":
                    entry = app._register_voice_turn_brief_state(
                        turn_id=t1, prompt="brief disk", brief_requested=True
                    )
                    self.assertIsNotNone(entry)
                    entry["stream"] = stream

                resp = parse_tchiko_response_tag("<tchiko_response>Should be muted!</tchiko_response>")
                done_ev = threading.Event()
                threading.Thread(
                    target=lambda app=app, resp=resp, entry=entry, done_ev=done_ev: (
                        app._on_tchiko_response_ready(resp, turn_entry=entry),
                        done_ev.set(),
                    ),
                    daemon=True,
                ).start()
                self.assertTrue(in_cancel.wait(timeout=2.0))
                app._on_voice_transcript("stop talking", utterance_gen=2)
                if case == "unbound_stream_with_t2_bump":
                    app._bump_live_voice_turn()
                release_cancel.set()
                self.assertTrue(done_ev.wait(timeout=2.0))
                self.assertTrue(stream.cancelled)
                self.assertEqual(bubbles, [])
                self.assertEqual(app._spoken, [])

        # 2. Benign concurrent completion (completed=True without mute/cancel) during turn_stream.cancel() STILL speaks
        with self.subTest(case="benign_completed_overlap_still_speaks"):
            app = TestDesktopDirectActionSilentMode()._make_app(silent=False, speak_flags=True)
            bubbles: list[str] = []
            app.ghost_win.show_speech_bubble = lambda text, **_kw: bubbles.append(text)
            in_cancel = threading.Event()
            release_cancel = threading.Event()
            stream = _SlowCancelStream(in_cancel, release_cancel)
            t1 = app._bump_live_voice_turn()
            entry = app._register_voice_turn_brief_state(turn_id=t1, prompt="brief disk", brief_requested=True)
            self.assertIsNotNone(entry)
            entry["stream"] = stream
            app._active_voice_stream = stream
            app._active_voice_stream_turn_id = t1

            resp = parse_tchiko_response_tag("<tchiko_response>Benign overlap speaks.</tchiko_response>")
            done_ev = threading.Event()
            threading.Thread(
                target=lambda: (app._on_tchiko_response_ready(resp, turn_entry=entry), done_ev.set()),
                daemon=True,
            ).start()
            self.assertTrue(in_cancel.wait(timeout=2.0))
            entry["completed"] = True
            release_cancel.set()
            self.assertTrue(done_ev.wait(timeout=2.0))
            self.assertEqual(bubbles, ["Benign overlap speaks."])
            self.assertEqual(app._spoken, ["Benign overlap speaks."])

    def test_probe_6b_chosen_tagged_force_speak_aborts_on_supersede_and_stop_talking(self) -> None:
        from main import _BOUND_VOICE_TURN

        for race_kind in ("supersede_2b", "stop_talking_cancel_epoch"):
            with self.subTest(race_kind=race_kind):
                app = TestDesktopDirectActionSilentMode()._make_app(silent=False, speak_flags=True)
                app.config.data["voice"]["prefer_tchiko_response_tag"] = True
                app.config.data["voice"]["stream_tts"] = False
                bubbles: list[str] = []
                app.ghost_win.show_speech_bubble = lambda text, bubbles=bubbles, **_kw: bubbles.append(text)
                t1 = app._bump_live_voice_turn()
                entry = app._register_voice_turn_brief_state(turn_id=t1, prompt="brief disk", brief_requested=True)
                self.assertIsNotNone(entry)

                orig_ready = app._on_tchiko_response_ready

                def _intercept_ready(resp_obj, race_kind=race_kind, app=app, orig_ready=orig_ready, **kw):
                    if kw.get("force_speak") and "T1" in getattr(resp_obj, "text", ""):
                        if race_kind == "supersede_2b":
                            app._cancel_active_voice_stream(mute_pending=False)
                            app._bump_live_voice_turn()
                        else:
                            app._cancel_active_voice_stream(mute_pending=True)
                    return orig_ready(resp_obj, **kw)

                app._on_tchiko_response_ready = _intercept_ready  # type: ignore[method-assign]
                tok = _BOUND_VOICE_TURN.set(entry)
                try:
                    app._on_agent_response_done("brief disk", "<tchiko_response>T1 stale brief.</tchiko_response>", True)
                finally:
                    _BOUND_VOICE_TURN.reset(tok)
                self.assertEqual(bubbles, [])
                self.assertEqual(app._spoken, [])

    def test_probe_6c_late_tool_update_and_bounded_tid_tracking_preserve_non_live_and_new(self) -> None:
        from tchiko import env_store
        from tchiko.assistant_window import _MAX_TRACKED_LIVE_TIDS, TchikoAssistantWindow

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_env = env_store.active_store_dir()
            env_store.bind_store_dir(root / "env")
            try:
                app, engine, spoken, Gtk = TestPerTurnAttributionAndPool()._build_real_app(
                    root, stream_tts=False, prefer_tag=True
                )
                try:
                    app.config.data["live_mode"]["silent_actions"] = False
                    app.config.data["voice"]["speak_progress"] = True
                    narrated: list[tuple[str, str]] = []
                    app.voice_engine.narrate_action = lambda name, args: narrated.append((name, args))

                    engine.process_prompt_async = lambda **_kw: None  # type: ignore[method-assign]

                    # 1. Late _on_tool_update after _on_response_complete (with explicit on_tool_progress AND with None)
                    for pass_cb in (True, False):
                        with self.subTest(case="after_complete", pass_cb=pass_cb):
                            narrated.clear()
                            t1 = app._bump_live_voice_turn()
                            e1 = app._register_voice_turn_brief_state(
                                turn_id=t1, prompt="check disk", brief_requested=False
                            )
                            tid1 = app.assistant_win.submit_live_prompt_off_gtk(
                                "check disk",
                                from_voice=True,
                                live_direct=True,
                                on_tool_progress=(
                                    (lambda n, a, _e=e1, _t=t1: app._on_agent_tool_progress(n, a, turn_entry=_e, turn_id=_t))
                                    if pass_cb
                                    else None
                                ),
                            )
                            self.assertIsNotNone(tid1)
                            self._pump_until(Gtk, lambda tid1=tid1, app=app: tid1 in app.assistant_win._active_tasks)
                            app._on_voice_transcript("stop talking", utterance_gen=2, session=1)
                            app.assistant_win._on_response_complete(tid1, "done")
                            t2 = app._bump_live_voice_turn()
                            self.assertGreater(t2, t1)
                            app.assistant_win._on_tool_update(tid1, "run_bash", "rm -rf /tmp/x")
                            self.assertEqual(narrated, [])

                    # 2. Late _on_tool_update after _abort_queued_task + _cleanup_failed_live_task
                    with self.subTest(case="after_abort_and_cleanup"):
                        narrated.clear()
                        t3 = app._bump_live_voice_turn()
                        e3 = app._register_voice_turn_brief_state(
                            turn_id=t3, prompt="check disk", brief_requested=False
                        )
                        abort_checks = [0]

                        def _flip_abort() -> bool:
                            abort_checks[0] += 1
                            return abort_checks[0] >= 2

                        tid_abort = app.assistant_win.submit_live_prompt_off_gtk(
                            "check disk",
                            from_voice=True,
                            live_direct=True,
                            should_abort=_flip_abort,
                            on_tool_progress=lambda n, a: app._on_agent_tool_progress(n, a, turn_entry=e3, turn_id=t3),
                        )
                        self.assertIsNone(tid_abort)
                        aborted_tid = app.assistant_win._task_seq
                        self.assertIn(aborted_tid, app.assistant_win._aborted_live_tids)
                        self._pump_until(Gtk, lambda: aborted_tid not in app.assistant_win._aborted_live_tids)
                        self.assertEqual(app.assistant_win._aborted_live_tids, set())

                        # Trigger abort via process_prompt_async raising right after should_abort=False
                        orig_proc = engine.process_prompt_async
                        engine.process_prompt_async = lambda **_kw: (_ for _ in ()).throw(RuntimeError("boom"))  # type: ignore[method-assign]
                        try:
                            with self.assertRaises(RuntimeError):
                                app.assistant_win.submit_live_prompt_off_gtk(
                                    "check disk",
                                    from_voice=True,
                                    live_direct=True,
                                    on_tool_progress=lambda n, a: app._on_agent_tool_progress(
                                        n, a, turn_entry=e3, turn_id=t3
                                    ),
                                )
                        finally:
                            engine.process_prompt_async = orig_proc  # type: ignore[method-assign]
                        failed_tid = app.assistant_win._task_seq
                        self._pump_until(Gtk, lambda: failed_tid not in app.assistant_win._aborted_live_tids)
                        self.assertEqual(app.assistant_win._aborted_live_tids, set())
                        t4 = app._bump_live_voice_turn()
                        self.assertGreater(t4, t3)
                        app.assistant_win._on_tool_update(aborted_tid, "run_bash", "echo stale_abort")
                        app.assistant_win._on_tool_update(failed_tid, "run_bash", "echo stale_err")
                        self.assertEqual(narrated, [])

                    # 3. Non-live _dispatch_prompt and direct fake-tid _on_tool_update(999, ...) still call on_tool_progress
                    with self.subTest(case="non_live_and_fake_tid"):
                        narrated.clear()
                        app._bump_live_voice_turn()
                        app.assistant_win._on_tool_update(999, "run_bash", "echo fake")
                        self.assertEqual(narrated, [("run_bash", "echo fake")])

                        narrated.clear()
                        dispatched_args: list[dict[str, object]] = []
                        orig_proc = engine.process_prompt_async
                        engine.process_prompt_async = lambda **kw: dispatched_args.append(kw)  # type: ignore[method-assign]
                        try:
                            app.assistant_win._dispatch_prompt("check uptime", from_voice=False)
                        finally:
                            engine.process_prompt_async = orig_proc  # type: ignore[method-assign]
                        non_live_tid = app.assistant_win._task_seq
                        self.assertEqual(len(dispatched_args), 1)
                        app.assistant_win._on_tool_update(non_live_tid, "run_bash", "uptime")
                        self.assertEqual(narrated, [("run_bash", "uptime")])
                        app.assistant_win._on_response_complete(non_live_tid, "up")

                    # 4. Bounded eviction keeps <= 512 tracked tids
                    with self.subTest(case="bounded_eviction"):
                        for idx in range(_MAX_TRACKED_LIVE_TIDS + 40):
                            tid_i = app.assistant_win.submit_live_prompt_off_gtk(
                                f"task {idx}",
                                from_voice=True,
                                live_direct=True,
                                on_tool_progress=(lambda _n, _a: None) if idx % 2 == 0 else None,
                            )
                            self.assertIsNotNone(tid_i)
                            app.assistant_win._on_response_complete(tid_i, "ok")
                        self._pump_until(Gtk, lambda: not app.assistant_win._active_tasks)
                        self.assertLessEqual(len(app.assistant_win._live_bound_tids), _MAX_TRACKED_LIVE_TIDS)
                        self.assertLessEqual(len(app.assistant_win._live_submitted_tids), _MAX_TRACKED_LIVE_TIDS)
                finally:
                    self._cleanup_real_app(app, engine, Gtk)
            finally:
                env_store.bind_store_dir(old_env)

        # 5. __new__ instance without __init__ works cleanly across _on_tool_update / _on_response_complete / cleanup
        with self.subTest(case="new_without_init"):
            win = TchikoAssistantWindow.__new__(TchikoAssistantWindow)
            win._destroyed = False
            win._append_activity = lambda *_a: None
            win._set_task_chip = lambda *_a, **_kw: None
            win._refresh_multi_status = lambda *_a: None
            win._sync_send_state = lambda *_a: None
            win._mirror_to_bubble = lambda *_a: None
            unbound_calls: list[tuple[str, str]] = []
            bound_calls: list[tuple[str, str]] = []
            win.on_tool_progress = lambda n, a: unbound_calls.append((n, a))
            win._task_tool_callbacks = {1: lambda n, a: bound_calls.append((n, a))}

            win._on_tool_update(1, "run_bash", "active")
            self.assertEqual(bound_calls, [("run_bash", "active")])
            self.assertEqual(unbound_calls, [])

            win._on_response_complete(1, "done")
            win._on_tool_update(1, "run_bash", "stale")
            self.assertEqual(unbound_calls, [])

            win._on_tool_update(999, "run_bash", "fake")
            self.assertEqual(unbound_calls, [("run_bash", "fake")])

            win._task_tool_callbacks = {2: lambda n, a: bound_calls.append((n, a))}
            win._cleanup_failed_live_task(2)
            win._on_tool_update(2, "run_bash", "stale2")
            self.assertEqual(unbound_calls, [("run_bash", "fake")])

    def test_pending_task_ignored_under_live_direct_but_preserved_for_non_live_chat(self) -> None:
        from tchiko import agent_engine, brain as brain_mod, config_manager, env_store
        from tchiko.system_tools import LinuxSystemToolkit, ToolResult

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_env = env_store.active_store_dir()
            env_store.bind_store_dir(root / "env")
            try:
                with (
                    patch.object(config_manager, "ANTIGRAVITY_YAML_PATH", root / "test.yaml"),
                    patch.object(agent_engine, "MEMORY_FILE", root / "memory.json"),
                    patch.object(agent_engine, "CHAT_DB_PATH", root / "chat.db"),
                    patch.object(agent_engine, "EXPERIENCES_DIR", root / "experiences"),
                    patch.object(brain_mod, "BRAIN_KNOWLEDGE_PATH", root / "brain_knowledge.json"),
                    patch.object(brain_mod, "BRAIN_HISTORY_PATH", root / "brain_history.jsonl"),
                    patch.object(brain_mod, "DEFAULT_AUDIT_LOG_PATH", root / "audit_log.jsonl"),
                    patch.object(brain_mod, "DEFAULT_MEMORY_PATH", root / "memory.json"),
                    patch.object(brain_mod, "DEFAULT_CHAT_DB_PATH", root / "chat.db"),
                    patch.object(brain_mod, "DEFAULT_MACROS_PATH", root / "desktop_macros.json"),
                ):
                    cfg = ConfigManager(root / "settings.json")
                    cfg.data.setdefault("live_mode", {})["enabled"] = True
                    cfg.data.setdefault("learning", {})["brain_auto_consolidate"] = False
                    toolkit = LinuxSystemToolkit(cfg)
                    engine = agent_engine.TchikoAgentEngine(cfg, toolkit, experiences_dir=root / "experiences")
                    engine.brain.stop_scheduler()
                    engine.brain = brain_mod.AdaptiveBrain(
                        config=cfg,
                        experiences=engine.experiences,
                        skills=engine.skills,
                        toolkit=toolkit,
                        knowledge_path=root / "brain_knowledge.json",
                        history_path=root / "brain_history.jsonl",
                        chat_db_path=root / "chat.db",
                        audit_log_path=root / "audit_log.jsonl",
                        memory_path=root / "memory.json",
                        macros_path=root / "desktop_macros.json",
                    )
                    engine.sessions.add_turn_memory = lambda *_a, **_k: None  # type: ignore[method-assign]

                    agy_calls: list[str] = []
                    desktop_goals: list[str] = []

                    async def _spy_agy(prompt, _on_thought, _on_tool, _on_tok, on_complete, on_state, **_kw):
                        agy_calls.append(prompt)
                        on_state("idle")
                        on_complete("AGY_OK")
                        return True

                    def _fake_run_goal(goal, *_a, **_k):
                        desktop_goals.append(goal)
                        return ToolResult(ok=True, title="Instant", output="Scrolled down.", exit_code=0)

                    engine._run_agy_cli_stream_json = _spy_agy  # type: ignore[method-assign]
                    engine.agy_bin = engine.agy_bin or "/usr/bin/agy"
                    engine.desktop_agent.run_goal = _fake_run_goal  # type: ignore[method-assign]

                    try:
                        engine.memory["pending_task"] = {
                            "id": "p1",
                            "original_prompt": "clean up",
                            "question": "Which directory?",
                            "options": ["1. /tmp"],
                            "context": "",
                            "created_at": time.time(),
                        }

                        done_live = threading.Event()
                        out_live: list[str] = []
                        engine.process_prompt_async(
                            "scroll down",
                            on_thought=lambda _t: None,
                            on_tool_call=lambda _n, _a: None,
                            on_token=lambda _t: None,
                            on_complete=lambda txt: (out_live.append(txt), done_live.set()),
                            on_state_change=lambda _s: None,
                            live_direct=True,
                        )
                        self.assertTrue(done_live.wait(timeout=3.0))
                        self.assertEqual(desktop_goals, ["scroll down"])
                        self.assertEqual(agy_calls, [])
                        self.assertEqual(out_live, ["Scrolled down."])
                        self.assertIsNotNone(engine.memory.get("pending_task"))

                        done_chat = threading.Event()
                        out_chat: list[str] = []
                        engine.process_prompt_async(
                            "scroll down",
                            on_thought=lambda _t: None,
                            on_tool_call=lambda _n, _a: None,
                            on_token=lambda _t: None,
                            on_complete=lambda txt: (out_chat.append(txt), done_chat.set()),
                            on_state_change=lambda _s: None,
                            live_direct=False,
                        )
                        self.assertTrue(done_chat.wait(timeout=3.0))
                        self.assertEqual(desktop_goals, ["scroll down"])
                        self.assertEqual(len(agy_calls), 1)
                        self.assertIn("clean up", agy_calls[0])
                        self.assertIn("User answer: scroll down", agy_calls[0])
                        self.assertIsNone(engine.memory.get("pending_task"))
                    finally:
                        deadline = time.monotonic() + 2.0
                        while engine.active_task_count() > 0 and time.monotonic() < deadline:
                            time.sleep(0.005)
                        engine.brain.stop_scheduler()
                        engine.shutdown()
            finally:
                env_store.bind_store_dir(old_env)

    def test_active_turn_none_does_not_hijack_newer_turn_stream(self) -> None:
        from tchiko.conversation import parse_tchiko_response_tag

        class _FakeStream:
            def __init__(self) -> None:
                self.cancelled = False

            def cancel(self) -> None:
                self.cancelled = True

        app = TestDesktopDirectActionSilentMode()._make_app(silent=False, speak_flags=True)
        bubbles: list[str] = []
        app.ghost_win.show_speech_bubble = lambda text, **_kw: bubbles.append(text)
        t1 = app._bump_live_voice_turn()
        s2 = _FakeStream()
        t2_holder: list[int] = []

        def _install_t2_between_locks() -> None:
            t2 = app._bump_live_voice_turn()
            t2_holder.append(t2)
            app._active_voice_stream = s2
            app._active_voice_stream_turn_id = t2

        app._ack_cancel_event = SimpleNamespace(set=_install_t2_between_locks)
        resp = parse_tchiko_response_tag("<tchiko_response>Stale T1 summary.</tchiko_response>")
        app._on_tchiko_response_ready(resp)

        self.assertEqual(len(t2_holder), 1)
        self.assertGreater(t2_holder[0], t1)
        self.assertFalse(s2.cancelled)
        self.assertIs(app._active_voice_stream, s2)
        self.assertEqual(app._active_voice_stream_turn_id, t2_holder[0])
        self.assertEqual(app._spoken, [])
        self.assertEqual(bubbles, [])


if __name__ == "__main__":
    unittest.main()
