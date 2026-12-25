"""Live Mode speech-to-action speed path tests (no live GPU servers required)."""

from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, List
from unittest.mock import patch

from tchiko.config_manager import ConfigManager
from tchiko.desktop_agent import DesktopActionRecorder, DesktopVisionAgent
from tchiko.early_start import EarlyStartController, classify_early_start
from tchiko.live_action_timer import SpeechToActionTimer
from tchiko.live_guardrails import KillSwitch, VerbalConfirmGate
from tchiko.live_upgrade import LiveUpgradeRuntime
from tchiko.model_probe_cache import invalidate_model_probe_cache
from tchiko.streaming_stt import pick_stt_target, probe_models, should_probe_partial
from tchiko.system_tools import LinuxSystemToolkit
from tchiko.vlm_runtime import pick_vlm_target
from tchiko.voice_engine import (
    TchikoVoiceEngine,
    is_complete_actionable_live_transcript,
    is_utterance_incomplete,
    matched_live_desktop_command,
)


class TestMatchedVoiceRoutingHelpers(unittest.TestCase):
    def test_scroll_and_type_match_deterministic_executors(self) -> None:
        self.assertTrue(matched_live_desktop_command("scroll down"))
        self.assertTrue(matched_live_desktop_command("type hello"))
        self.assertTrue(matched_live_desktop_command("click on the settings icon"))
        self.assertFalse(matched_live_desktop_command("check my disk space"))
        self.assertFalse(matched_live_desktop_command("delete the log file"))

    def test_complete_actionable_skips_grace_incomplete_does_not(self) -> None:
        self.assertTrue(is_complete_actionable_live_transcript("scroll down"))
        self.assertTrue(is_complete_actionable_live_transcript("check my disk space"))
        self.assertTrue(is_utterance_incomplete("open firefox and"))
        self.assertFalse(is_complete_actionable_live_transcript("open firefox and"))
        self.assertFalse(is_complete_actionable_live_transcript("how are you"))


class TestSpeechToActionTimer(unittest.TestCase):
    def test_stage_splits_are_recorded_without_using_run_goal_latency(self) -> None:
        timer = SpeechToActionTimer()
        timer.mark_speech_onset()
        time.sleep(0.01)
        timer.mark_end_of_speech()
        timer.mark_final_stt()
        timer.mark_coalescer()
        timer.mark_classify()
        timer.mark_run_goal()
        timer.mark_first_action()
        snap = timer.snapshot()
        self.assertTrue(snap["complete"])
        self.assertIsNotNone(snap["splits"]["speech_to_action_ms"])
        self.assertIsNotNone(snap["splits"]["end_of_speech_to_action_ms"])
        self.assertGreaterEqual(snap["splits"]["speech_to_action_ms"], snap["splits"]["end_of_speech_to_action_ms"])
        self.assertIn("silence_wait_ms", snap["splits"])
        self.assertIn("final_stt_ms", snap["splits"])
        self.assertIn("coalescer_ms", snap["splits"])
        self.assertIn("classify_ms", snap["splits"])
        self.assertIn("planner_ms", snap["splits"])
        self.assertIn("run_goal_ms", snap["splits"])


class TestModelProbeCache(unittest.TestCase):
    def setUp(self) -> None:
        invalidate_model_probe_cache()

    def tearDown(self) -> None:
        invalidate_model_probe_cache()

    def test_stt_probe_is_reused_until_invalidated(self) -> None:
        from tests.test_live_upgrade import _MockLiveServer
        from tchiko.live_models import DEFAULT_STT_MODEL

        with _MockLiveServer([DEFAULT_STT_MODEL]) as srv:
            cfg = {"voice": {"stt_base_url": srv.url, "stt_model": DEFAULT_STT_MODEL}}
            first = probe_models(srv.url, cfg)
            self.assertIn(DEFAULT_STT_MODEL, first)
            with patch("tchiko.streaming_stt.urllib.request.urlopen", side_effect=AssertionError("probe")):
                second = probe_models(srv.url, cfg)
            self.assertEqual(second, first)
            picked = pick_stt_target(cfg)
            self.assertIsNotNone(picked)
            invalidate_model_probe_cache("stt")
            third = probe_models(srv.url, cfg)
            self.assertEqual(third, first)

    def test_vision_probe_is_reused_until_invalidated(self) -> None:
        from tests.test_live_upgrade import _MockLiveServer

        with _MockLiveServer(["LiquidAI/LFM2.5-VL-3B"]) as srv:
            cfg = {"desktop_control": {"vlm_base_url": srv.url, "vision_model": "LiquidAI/LFM2.5-VL-3B"}}
            first = pick_vlm_target(cfg, role="ground")
            self.assertIsNotNone(first)
            with patch("tchiko.vlm_runtime.urllib.request.urlopen", side_effect=AssertionError("probe")):
                second = pick_vlm_target(cfg, role="ground")
            self.assertEqual(second, first)


class TestPartialWindow(unittest.TestCase):
    def test_first_partial_waits_for_about_half_a_second(self) -> None:
        self.assertFalse(should_probe_partial(499, 0, 499))
        self.assertTrue(should_probe_partial(500, 0, 500))


class TestEarlyStartAgreementAndCancel(unittest.TestCase):
    def test_two_partials_must_agree_and_correction_cancels_launch(self) -> None:
        launched: List[List[str]] = []
        stopped: List[str] = []

        class _Proc:
            pid = 4242

            def terminate(self) -> None:
                stopped.append("term")

        ctl = EarlyStartController(launcher=lambda argv: launched.append(list(argv)) or _Proc())
        with (
            patch("tchiko.early_start.shutil.which", return_value="/usr/bin/firefox"),
            patch("tchiko.desktop_agent.shutil.which", return_value="/usr/bin/firefox"),
        ):
            self.assertIsNone(ctl.consider("Open Firefox"))
            plan = ctl.consider("Open Firefox")
        self.assertIsNotNone(plan)
        self.assertEqual(len(launched), 1)
        self.assertTrue(ctl.covers("Open Firefox"))
        with (
            patch("tchiko.early_start.os.killpg", side_effect=lambda *_a, **_k: stopped.append("pg")),
            patch("tchiko.early_start.shutil.which", return_value="/usr/bin/google-chrome"),
            patch("tchiko.desktop_agent.shutil.which", return_value="/usr/bin/google-chrome"),
        ):
            self.assertIsNone(ctl.consider("Open Chrome"))
        self.assertTrue(stopped)
        self.assertFalse(ctl.covers("Open Firefox"))

    def test_destructive_partials_never_early_start(self) -> None:
        self.assertIsNone(classify_early_start("delete the file"))
        self.assertIsNone(classify_early_start("sudo rm -rf /tmp/x"))

    def test_mouse_partials_do_not_early_start_vision_clicks(self) -> None:
        self.assertIsNone(classify_early_start("click on the"))
        self.assertIsNone(classify_early_start("click on the settings"))
        self.assertIsNone(classify_early_start("click on the settings icon"))
        self.assertIsNone(classify_early_start("click open firefox"))
        ran: list[str] = []
        ctl = EarlyStartController(action_runner=lambda goal: ran.append(goal))
        self.assertIsNone(ctl.consider("click on the settings icon"))
        self.assertIsNone(ctl.consider("click on the settings icon"))
        self.assertEqual(ran, [])
        self.assertFalse(ctl.covers("click on the settings icon"))

    def test_agreed_instant_covers_final_transcript(self) -> None:
        ran: list[str] = []
        ctl = EarlyStartController(action_runner=lambda goal: ran.append(goal))
        self.assertIsNone(ctl.consider("scroll down"))
        fired = ctl.consider("scroll down")
        self.assertIsNotNone(fired)
        self.assertEqual(ran, ["scroll down"])
        self.assertTrue(ctl.covers("scroll down"))
        self.assertGreater(ctl.fired_seq, 0)
        ctl.reset()
        self.assertEqual(ctl.fired_seq, 0)
        self.assertFalse(ctl.covers("scroll down"))
        self.assertIsNone(ctl.consider("scroll down"))
        fired_again = ctl.consider("scroll down")
        self.assertIsNotNone(fired_again)
        self.assertEqual(ran, ["scroll down", "scroll down"])

    def test_failed_early_action_does_not_cover_final_transcript(self) -> None:
        failed = type("R", (), {"ok": False, "exit_code": 1, "output": "nope"})()
        ctl = EarlyStartController(action_runner=lambda _goal: failed)
        self.assertIsNone(ctl.consider("scroll down"))
        self.assertIsNone(ctl.consider("scroll down"))
        self.assertFalse(ctl.covers("scroll down"))

    def test_in_flight_early_action_covers_final_transcript(self) -> None:
        started = threading.Event()
        release = threading.Event()

        def _slow(_goal: str) -> None:
            started.set()
            release.wait(2)

        ctl = EarlyStartController(action_runner=_slow)
        self.assertIsNone(ctl.consider("scroll down"))
        worker = threading.Thread(target=lambda: ctl.consider("scroll down"))
        worker.start()
        self.assertTrue(started.wait(1))
        self.assertTrue(ctl.covers("scroll down"))
        release.set()
        worker.join(2)
        self.assertTrue(ctl.covers("scroll down"))

    def test_smart_launcher_phrase_is_eligible_after_agreement(self) -> None:
        launched: List[List[str]] = []
        ctl = EarlyStartController(launcher=lambda argv: launched.append(list(argv)))
        with (
            patch("tchiko.desktop_agent.shutil.which", return_value="/usr/bin/firefox"),
            patch("tchiko.early_start.shutil.which", return_value="/usr/bin/firefox"),
        ):
            self.assertIsNone(ctl.consider("open mozilla"))
            plan = ctl.consider("open mozilla")
        self.assertIsNotNone(plan)
        self.assertTrue(launched)


class TestMatchedRunGoalGuards(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = ConfigManager(config_path=Path(self.tmp.name) / "settings.json")
        self.cfg.set_all_permissions(True)
        self.agent = DesktopVisionAgent(
            self.cfg, LinuxSystemToolkit(self.cfg, audit_log_path=Path(self.tmp.name) / "audit.jsonl")
        )
        self.agent.recorder = DesktopActionRecorder(path=Path(self.tmp.name) / "macros.json")
        fake_ctrl = type("C", (), {})()
        fake_ctrl.backend = "xdotool"
        fake_ctrl.ensure_ready = lambda: (True, "mock")
        fake_ctrl.execute_action = lambda _a: "scrolled"
        fake_ctrl._emit_cursor = lambda *_a, **_k: None
        self.agent._controller = fake_ctrl
        self.agent._controller_ready = True

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_run_goal_keeps_kill_switch_and_desktop_automation_checks(self) -> None:
        runtime = LiveUpgradeRuntime(
            self.cfg,
            telemetry_path=Path(self.tmp.name) / "tel.sqlite",
            memory_path=Path(self.tmp.name) / "mem.sqlite",
        )
        self.addCleanup(runtime.stop)
        runtime.start()
        self.agent.live_upgrade = runtime
        runtime.kill.trip("test")
        blocked = self.agent.run_goal("scroll down")
        self.assertFalse(blocked.ok)
        runtime.kill.reset()
        self.cfg.data["permissions"]["capabilities"]["desktop_automation"] = False
        self.cfg.data["permissions"]["approve_all_system_permissions"] = False
        denied = self.agent.run_goal("scroll down")
        self.assertFalse(denied.ok)
        self.assertEqual(denied.exit_code, 126)

    def test_cancel_during_setup_aborts_before_vision_loop(self) -> None:
        def _ready() -> tuple[bool, str]:
            self.agent.cancel()
            return True, "mock"

        self.agent._ensure_persistent_controller = _ready  # type: ignore[method-assign]
        with (
            patch("tchiko.desktop_agent.try_instant_desktop_action", return_value=None),
            patch("tchiko.desktop_agent.try_smart_app_or_url_launch", return_value=None),
            patch.object(self.agent.ui_tree, "snapshot_active_window", return_value=("App", [])),
            patch.object(self.agent, "_capture_frame", return_value=b"jpeg"),
            patch.object(self.agent, "_query_vision_step", return_value={"action": "done", "done": True}),
        ):
            res = self.agent.run_goal("click the mystery widget")
        self.assertFalse(res.ok)
        self.assertEqual(res.exit_code, 130)

    def test_macro_replay_stops_between_actions(self) -> None:
        calls: list[object] = []

        def _exec(action: object) -> str:
            calls.append(action)
            if len(calls) == 1:
                self.agent.cancel()
            return "clicked"

        self.agent._controller.execute_action = _exec  # type: ignore[method-assign]
        self.agent.recorder.record(
            "click the mystery widget",
            [{"action": "click", "x": 0.1, "y": 0.1}, {"action": "click", "x": 0.2, "y": 0.2}],
        )
        with (
            patch("tchiko.desktop_agent.try_instant_desktop_action", return_value=None),
            patch("tchiko.desktop_agent.try_smart_app_or_url_launch", return_value=None),
        ):
            res = self.agent.run_goal("click the mystery widget")
        self.assertFalse(res.ok)
        self.assertEqual(res.exit_code, 130)
        self.assertEqual(len(calls), 1)

    def test_atspi_invoke_stops_when_cancelled(self) -> None:
        self.cfg.data.setdefault("desktop_control", {})["use_atspi_invoke"] = True
        invoked: list[str] = []
        element = type("El", (), {"name": "Save", "element_id": "save-1", "role": "button"})()

        def _snapshot(*_a: object, **_k: object) -> tuple[str, list[object]]:
            self.agent.cancel()
            return "App", [element]

        self.agent.ui_tree.snapshot_active_window = _snapshot  # type: ignore[method-assign]
        self.agent.ui_tree.invoke_element_action = lambda element_id: invoked.append(str(element_id)) or True  # type: ignore[method-assign]
        with (
            patch("tchiko.desktop_agent.try_instant_desktop_action", return_value=None),
            patch("tchiko.desktop_agent.try_smart_app_or_url_launch", return_value=None),
            patch("tchiko.desktop_agent.get_screen_size", return_value=(1920, 1080)),
            patch.object(self.agent, "_is_remote_mcp_active", return_value=False),
        ):
            res = self.agent.run_goal("click Save")
        self.assertFalse(res.ok)
        self.assertEqual(res.exit_code, 130)
        self.assertEqual(invoked, [])

    def test_stop_after_accept_aborts_queued_goal(self) -> None:
        calls: list[object] = []
        self.agent._controller.execute_action = lambda action: calls.append(action) or "scrolled"  # type: ignore[method-assign]
        accepted = self.agent._cancel_seq
        self.agent.cancel()
        with (
            patch("tchiko.desktop_agent.try_instant_desktop_action", return_value=("scroll", [{"action": "scroll", "clicks": -3}])),
            patch("tchiko.desktop_agent.try_smart_app_or_url_launch", return_value=None),
        ):
            res = self.agent.run_goal("scroll down", cancel_seq=accepted)
        self.assertFalse(res.ok)
        self.assertEqual(res.exit_code, 130)
        self.assertEqual(calls, [])

    def test_prior_cancel_does_not_block_later_goal(self) -> None:
        self.agent.cancel()
        self.assertTrue(self.agent._cancel_event.is_set())
        with (
            patch("tchiko.desktop_agent.try_instant_desktop_action", return_value=None),
            patch("tchiko.desktop_agent.try_smart_app_or_url_launch", return_value=None),
            patch.object(self.agent.ui_tree, "snapshot_active_window", return_value=("App", [])),
            patch.object(self.agent, "_capture_frame", return_value=b"jpeg"),
            patch.object(self.agent, "_query_vision_step", return_value={"action": "done", "done": True}),
        ):
            res = self.agent.run_goal("click the mystery widget")
        self.assertTrue(res.ok)
        self.assertNotEqual(res.exit_code, 130)

    def test_verbal_confirmation_still_required_for_destructive_goal(self) -> None:
        runtime = LiveUpgradeRuntime(
            self.cfg,
            telemetry_path=Path(self.tmp.name) / "tel2.sqlite",
            memory_path=Path(self.tmp.name) / "mem2.sqlite",
        )
        self.addCleanup(runtime.stop)
        runtime.start()
        runtime.confirm = VerbalConfirmGate()
        runtime.kill = KillSwitch()
        self.agent.live_upgrade = runtime
        res = self.agent.run_goal("delete the log file")
        self.assertFalse(res.ok)
        self.assertEqual(res.exit_code, 409)

    def test_vision_step_skips_settle_when_ring_hash_already_changed(self) -> None:
        hashes = {"n": 0}

        class _Slot:
            def __init__(self, phash: int) -> None:
                self.phash = phash
                self.jpeg = b"jpeg-frame"

        class _Ring:
            def latest(self) -> Any:
                hashes["n"] += 1
                return _Slot(hashes["n"])

        class _Upgrade:
            kill = KillSwitch()
            confirm = VerbalConfirmGate()
            ring = _Ring()
            speech_timer = SpeechToActionTimer()
            early = EarlyStartController(launcher=lambda _a: None)

            def flash_reticle(self, label: str = "target") -> None:
                return None

            def check_guard(self, _intent: str, confirmed: bool = False) -> str:
                return "allow"

            def route_intent(self, _intent: str, app_context: str = "ubuntu_desktop", ui_changed: bool = False):
                return type("D", (), {"tier": 3})()

            def prompt_hints(self, _intent: str, app_context: str = "ubuntu_desktop") -> str:
                return ""

            def record_outcome(self, **_kwargs: Any) -> str:
                return "rec"

            def finish_speech_timer(self) -> None:
                return None

        self.agent.live_upgrade = _Upgrade()
        replies = [
            {"action": "click", "x": 10, "y": 10, "narration": "Clicking."},
            {"action": "done", "done": True, "summary": "Clicked."},
        ]
        slept: List[float] = []
        with (
            patch.object(self.agent.ui_tree, "snapshot_active_window", return_value=("App", [])),
            patch.object(self.agent, "_capture_frame", return_value=b"jpeg-frame"),
            patch.object(self.agent, "_query_vision_step", side_effect=replies),
            patch.object(self.agent, "_pick_vision_model", return_value="vllm:mock"),
            patch("tchiko.desktop_agent.time.sleep", side_effect=lambda sec: slept.append(sec)),
        ):
            res = self.agent.run_goal("click the mystery widget")
        self.assertTrue(res.ok)
        self.assertNotIn(0.20, slept)


class TestVoiceEngineActionableFlush(unittest.TestCase):
    def test_complete_scroll_flushes_without_waiting_for_combine_grace(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        flushed: List[str] = []
        engine = TchikoVoiceEngine(cfg, on_transcript=flushed.append)
        engine._active = True
        with patch.object(engine, "transcribe_wav", return_value="scroll down"):
            engine._handle_captured_pcm(b"\x00\x00" * 1600)
        self.assertEqual(flushed, ["scroll down"])

    def test_incomplete_fragment_still_waits(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        flushed: List[str] = []
        engine = TchikoVoiceEngine(cfg, on_transcript=flushed.append)
        engine._active = True
        with patch.object(engine, "transcribe_wav", return_value="open firefox and"):
            engine._handle_captured_pcm(b"\x00\x00" * 1600)
        self.assertEqual(flushed, [])
        self.assertTrue(engine._turn_coalescer.pending_text)


class TestSupersededEarlyStartSettle(unittest.TestCase):
    def _app(self) -> Any:
        from types import SimpleNamespace

        from main import TchikoApplication

        app = TchikoApplication.__new__(TchikoApplication)
        app._live_voice_turn = 4
        app._early_owner_turn = 4
        app._early_owner_seq = 0
        app._early_owner_gen = 0
        app.engine = SimpleNamespace(desktop_agent=SimpleNamespace(_cancel_seq=7))
        app.live_mode = SimpleNamespace(upgrade=None)
        app.voice_engine = SimpleNamespace(set_agent_busy=lambda *_a, **_k: None)
        return app

    def test_settle_does_not_retry_after_newer_turn(self) -> None:
        from types import SimpleNamespace

        app = self._app()
        retries: list[str] = []
        resets: list[str] = []

        early = SimpleNamespace(
            wait_for_runner=lambda: setattr(app, "_live_voice_turn", 5),
            covers=lambda _transcript: False,
            reset=lambda: resets.append("reset"),
            last_result=None,
            last_narration="",
            cancel_fired=lambda: None,
        )
        upgrade = SimpleNamespace(early=early, finish_speech_timer=lambda: None)
        app._run_matched_live_desktop = lambda transcript, *_a, **_k: retries.append(transcript)

        settled = app._settle_covered_early_start("scroll down", upgrade, 7, True, 4)
        self.assertFalse(settled)
        self.assertEqual(retries, [])
        self.assertEqual(resets, ["reset"])

    def test_superseded_settle_keeps_plan_owned_by_newer_desktop_turn(self) -> None:
        from types import SimpleNamespace

        app = self._app()
        resets: list[str] = []

        def _wait() -> None:
            app._live_voice_turn = 5
            app._early_owner_turn = 5

        early = SimpleNamespace(
            wait_for_runner=_wait,
            covers=lambda _transcript: False,
            reset=lambda: resets.append("reset"),
            last_result=None,
            last_narration="",
            cancel_fired=lambda: None,
        )
        upgrade = SimpleNamespace(early=early, finish_speech_timer=lambda: None)
        app._run_matched_live_desktop = lambda *_a, **_k: None

        settled = app._settle_covered_early_start("scroll down", upgrade, 7, True, 4)
        self.assertFalse(settled)
        self.assertEqual(resets, [])

    def test_talk_after_superseded_run_clears_fired_plan(self) -> None:
        from types import SimpleNamespace

        from tchiko.early_start import EarlyStartController

        early = EarlyStartController()
        early._fired_plan = {
            "kind": "desktop_goal",
            "goal": "scroll down",
            "app": "",
            "url": "",
            "argv": [],
        }
        early._fired_seq = 1
        app = self._app()
        app._early_owner_seq = 1
        app._live_voice_turn = 5
        upgrade = SimpleNamespace(early=early, finish_speech_timer=lambda: None)
        app.live_mode = SimpleNamespace(upgrade=upgrade)

        app._run_matched_live_desktop("scroll down", 7, 4)
        self.assertFalse(early.covers("scroll down"))

    def test_newer_desktop_turn_keeps_its_fired_plan(self) -> None:
        from types import SimpleNamespace

        from tchiko.early_start import EarlyStartController

        early = EarlyStartController()
        early._fired_plan = {
            "kind": "desktop_goal",
            "goal": "scroll down",
            "app": "",
            "url": "",
            "argv": [],
        }
        early._fired_seq = 1
        app = self._app()
        app._live_voice_turn = 5
        app._early_owner_turn = 5
        app._early_owner_seq = 1
        upgrade = SimpleNamespace(early=early, finish_speech_timer=lambda: None)
        app.live_mode = SimpleNamespace(upgrade=upgrade)

        app._run_matched_live_desktop("scroll down", 7, 4)
        self.assertTrue(early.covers("scroll down"))

    def test_abandoned_planner_claim_releases_leftover_plan(self) -> None:
        from types import SimpleNamespace

        from tchiko.early_start import EarlyStartController

        early = EarlyStartController()
        early._fired_plan = {
            "kind": "desktop_goal",
            "goal": "scroll down",
            "app": "",
            "url": "",
            "argv": [],
        }
        early._fired_seq = 3
        app = self._app()
        app._early_owner_seq = 3
        upgrade = SimpleNamespace(
            early=early,
            finish_speech_timer=lambda: None,
            speech_timer=SimpleNamespace(mark_planner=lambda: None),
        )
        app.live_mode = SimpleNamespace(upgrade=upgrade)
        app._live_voice_turn = 5

        app._claim_early_owner(5, upgrade)
        app._live_voice_turn = 6
        app._release_unowned_early_start(upgrade, 5)
        self.assertFalse(early.covers("scroll down"))
        self.assertIsNone(app._early_owner_turn)

    def test_superseded_cleanup_keeps_newer_partial_plan(self) -> None:
        from types import SimpleNamespace

        from tchiko.early_start import EarlyStartController

        early = EarlyStartController(action_runner=lambda _goal: None)
        early._fired_plan = {
            "kind": "desktop_goal",
            "goal": "scroll down",
            "app": "",
            "url": "",
            "argv": [],
        }
        early._fired_seq = 1
        early._fired_gen = 1
        early._plan_seq = 1
        app = self._app()
        app._early_owner_seq = 1
        app._early_owner_gen = 1
        upgrade = SimpleNamespace(early=early, utterance_gen=1, finish_speech_timer=lambda: None)
        app.live_mode = SimpleNamespace(upgrade=upgrade)

        early._fired_plan = {
            "kind": "desktop_goal",
            "goal": "open firefox",
            "app": "firefox",
            "url": "",
            "argv": [],
        }
        early._fired_seq = 2
        early._fired_gen = 2
        app._live_voice_turn = 5

        app._run_matched_live_desktop("scroll down", 7, 4)
        self.assertTrue(early.covers("open firefox"))
        self.assertEqual(early.fired_seq, 2)
        self.assertEqual(early.fired_gen, 2)

    def test_late_same_utterance_partial_is_cleared_on_cleanup(self) -> None:
        from types import SimpleNamespace

        from tchiko.early_start import EarlyStartController

        early = EarlyStartController(action_runner=lambda _goal: None)
        early._fired_plan = {
            "kind": "desktop_goal",
            "goal": "scroll down",
            "app": "",
            "url": "",
            "argv": [],
        }
        early._fired_seq = 1
        early._fired_gen = 1
        early._plan_seq = 1
        app = self._app()
        app._early_owner_seq = 1
        app._early_owner_gen = 1
        upgrade = SimpleNamespace(early=early, utterance_gen=1, finish_speech_timer=lambda: None)
        app.live_mode = SimpleNamespace(upgrade=upgrade)

        # A late partial of the same utterance fires after the claim snapshot.
        early._fired_seq = 2
        early._fired_gen = 1
        app._live_voice_turn = 4

        app._release_unowned_early_start(upgrade, 4)
        self.assertFalse(early.covers("scroll down"))
        self.assertEqual(early.fired_seq, 0)

    def test_late_claim_does_not_adopt_next_utterance_generation(self) -> None:
        from types import SimpleNamespace

        from tchiko.early_start import EarlyStartController

        early = EarlyStartController(action_runner=lambda _goal: None)
        early._fired_plan = {
            "kind": "desktop_goal",
            "goal": "open firefox",
            "app": "firefox",
            "url": "",
            "argv": [],
        }
        early._fired_seq = 2
        early._fired_gen = 2
        app = self._app()
        upgrade = SimpleNamespace(early=early, utterance_gen=2, finish_speech_timer=lambda: None)
        app.live_mode = SimpleNamespace(upgrade=upgrade)
        app._live_voice_turn = 5

        app._claim_early_owner(4, upgrade, 1)
        self.assertEqual(app._early_owner_gen, 1)
        app._release_unowned_early_start(upgrade, 4)
        self.assertTrue(early.covers("open firefox"))
        self.assertEqual(early.fired_gen, 2)

    def test_matched_run_stops_when_settle_is_superseded(self) -> None:
        from types import SimpleNamespace

        app = self._app()
        ran: list[str] = []
        cancelled: list[str] = []

        def _settle(*_a: Any, **_k: Any) -> bool:
            app._live_voice_turn = 5
            return False

        early = SimpleNamespace(
            covers=lambda _transcript: True,
            cancel_fired=lambda: cancelled.append("cancel"),
            reset=lambda: None,
        )
        app.live_mode = SimpleNamespace(upgrade=SimpleNamespace(early=early, finish_speech_timer=lambda: None))
        app._settle_covered_early_start = _settle  # type: ignore[method-assign]
        app.engine.desktop_agent.run_goal = lambda transcript, *_a, **_k: ran.append(transcript)

        app._run_matched_live_desktop("scroll down", 7, 4)
        self.assertEqual(ran, [])
        self.assertEqual(cancelled, [])

    def test_delayed_older_transcript_does_not_supersede_newer_turn(self) -> None:
        from types import SimpleNamespace

        from main import TchikoApplication

        app = TchikoApplication.__new__(TchikoApplication)
        app._live_voice_turn = 4
        app._last_voice_utterance_gen = 5
        app.live_mode = SimpleNamespace(upgrade=SimpleNamespace(utterance_gen=6))
        app.assistant_win = None
        seen: list[str] = []
        app._bump_live_voice_turn = lambda: seen.append("bump") or 5  # type: ignore[method-assign]

        app._on_voice_transcript("open firefox", 4)
        self.assertEqual(seen, [])
        self.assertEqual(app._live_voice_turn, 4)
        self.assertEqual(app._last_voice_utterance_gen, 5)

    def test_finished_transcript_survives_next_utterance_onset(self) -> None:
        from types import SimpleNamespace

        from main import TchikoApplication

        app = TchikoApplication.__new__(TchikoApplication)
        app._live_voice_turn = 4
        app._last_voice_utterance_gen = 4
        app._active_voice_stream = None
        app.live_mode = SimpleNamespace(upgrade=SimpleNamespace(utterance_gen=6), is_active=True)
        app.assistant_win = SimpleNamespace(record_live_log=lambda *_args, **_kwargs: None)
        stopped: list[str] = []
        spoken: list[str] = []
        app.voice_engine = SimpleNamespace(
            stop_speaking=lambda: stopped.append("stop"),
            speak=lambda text, **_kwargs: spoken.append(text),
            is_active=False,
        )
        app.engine = SimpleNamespace(stop_desktop_control=lambda: stopped.append("desktop"))
        app._bump_live_voice_turn = lambda: 6  # type: ignore[method-assign]

        app._on_voice_transcript("stop talking", 5)
        self.assertEqual(stopped, ["stop"])
        self.assertEqual(app._last_voice_utterance_gen, 5)

        app.live_mode.upgrade.utterance_gen = 7
        app._on_voice_transcript("stop desktop control", 6)
        self.assertEqual(stopped, ["stop", "desktop"])
        self.assertEqual(spoken, ["Stopped."])
        self.assertEqual(app._last_voice_utterance_gen, 6)

    def test_buffered_command_survives_empty_follow_up_burst(self) -> None:
        from types import SimpleNamespace

        from main import TchikoApplication

        app = TchikoApplication.__new__(TchikoApplication)
        app._live_voice_turn = 4
        app._last_voice_utterance_gen = 3
        app.live_mode = SimpleNamespace(upgrade=SimpleNamespace(utterance_gen=5))
        app.assistant_win = None

        # The later burst advanced the live generation, but no newer transcript
        # was accepted, so the buffered command is still eligible.
        self.assertFalse(app._voice_transcript_is_stale(4))
        self.assertEqual(app._last_voice_utterance_gen, 3)

    def test_repeated_transcript_generation_is_rejected(self) -> None:
        from types import SimpleNamespace

        from main import TchikoApplication

        app = TchikoApplication.__new__(TchikoApplication)
        app._live_voice_turn = 4
        app._last_voice_utterance_gen = 4
        app._active_voice_stream = None
        app.live_mode = SimpleNamespace(upgrade=SimpleNamespace(utterance_gen=6), is_active=True)
        app.assistant_win = SimpleNamespace(record_live_log=lambda *_args, **_kwargs: None)
        stopped: list[str] = []
        app.voice_engine = SimpleNamespace(
            stop_speaking=lambda: stopped.append("stop"),
            is_active=False,
        )

        app._on_voice_transcript("stop talking", 5)
        app._on_voice_transcript("stop talking", 5)
        self.assertEqual(stopped, ["stop"])
        self.assertEqual(app._last_voice_utterance_gen, 5)

    def test_older_transcript_cannot_overwrite_newer_turn(self) -> None:
        import threading
        from types import SimpleNamespace

        from main import TchikoApplication

        app = TchikoApplication.__new__(TchikoApplication)
        app._live_voice_turn = 0
        app._last_voice_utterance_gen = 3
        app._voice_transcript_lock = threading.Lock()
        app._active_voice_stream = None
        app.live_mode = SimpleNamespace(upgrade=None, is_active=True)
        entered = threading.Event()
        release = threading.Event()
        seen: list[str] = []

        def _log(_kind: str, transcript: str) -> None:
            seen.append(transcript)
            if transcript == "stop talking":
                entered.set()
                self.assertTrue(release.wait(2.0))

        app.assistant_win = SimpleNamespace(record_live_log=_log)
        app.voice_engine = SimpleNamespace(stop_speaking=lambda: None, is_active=False)

        older = threading.Thread(target=app._on_voice_transcript, args=("stop talking", 4))
        older.start()
        self.assertTrue(entered.wait(2.0))
        newer = threading.Thread(target=app._on_voice_transcript, args=("stop talking", 5))
        newer.start()
        newer.join(0.2)
        self.assertEqual(app._last_voice_utterance_gen, 4)
        release.set()
        older.join(2.0)
        newer.join(2.0)
        self.assertFalse(older.is_alive())
        self.assertFalse(newer.is_alive())
        self.assertEqual(seen, ["stop talking", "stop talking"])
        self.assertEqual(app._last_voice_utterance_gen, 5)

    def test_prior_session_callback_is_dropped_after_restart(self) -> None:
        import threading
        from types import SimpleNamespace

        from main import TchikoApplication

        app = TchikoApplication.__new__(TchikoApplication)
        app._live_voice_turn = 0
        app._last_voice_utterance_gen = 0
        app._voice_transcript_lock = threading.Lock()
        app._active_voice_stream = None
        app.live_mode = SimpleNamespace(upgrade=None, is_active=True)
        seen: list[str] = []
        app.assistant_win = SimpleNamespace(record_live_log=lambda _kind, transcript: seen.append(transcript))
        app.voice_engine = SimpleNamespace(
            stop_speaking=lambda: None,
            is_active=True,
            _live_session=7,
        )

        class _HandshakeLock:
            def __init__(self) -> None:
                self._lock = threading.Lock()
                self.waiting = threading.Event()

            def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
                if self._lock.acquire(blocking=False):
                    return True
                self.waiting.set()
                return self._lock.acquire(blocking, timeout)

            def release(self) -> None:
                self._lock.release()

            def __enter__(self) -> "_HandshakeLock":
                self.acquire()
                return self

            def __exit__(self, *_exc: object) -> None:
                self.release()

        handshake = _HandshakeLock()
        app._voice_transcript_lock = handshake
        handshake.acquire()
        worker = threading.Thread(
            target=app._on_voice_transcript,
            args=("scroll down", 4, 7),
        )
        worker.start()
        self.assertTrue(handshake.waiting.wait(2.0))
        app.voice_engine._live_session = 9
        handshake.release()
        worker.join(2.0)
        self.assertFalse(worker.is_alive())
        self.assertEqual(seen, [])
        self.assertEqual(app._last_voice_utterance_gen, 0)

    def test_session_invalidate_waits_for_in_flight_transcript(self) -> None:
        import tempfile
        import threading
        from pathlib import Path
        from types import SimpleNamespace

        from main import TchikoApplication
        from tchiko.config_manager import ConfigManager
        from tchiko.voice_engine import TchikoVoiceEngine

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        app = TchikoApplication.__new__(TchikoApplication)
        app._live_voice_turn = 0
        app._last_voice_utterance_gen = 0
        app._voice_transcript_lock = threading.Lock()
        app._active_voice_stream = None
        app.live_mode = SimpleNamespace(upgrade=None, is_active=True)
        entered = threading.Event()
        release = threading.Event()
        seen: list[str] = []

        def _log(_kind: str, transcript: str) -> None:
            seen.append(transcript)
            entered.set()
            self.assertTrue(release.wait(2.0))

        app.assistant_win = SimpleNamespace(record_live_log=_log)
        engine = TchikoVoiceEngine(cfg, on_transcript=app._on_voice_transcript)
        engine._active = True
        engine._live_session = 7
        app.voice_engine = engine

        worker = threading.Thread(target=app._on_voice_transcript, args=("stop talking", 4, 7))
        worker.start()
        self.assertTrue(entered.wait(2.0))
        invalidated = threading.Event()

        def _invalidate() -> None:
            engine.invalidate_live_session()
            invalidated.set()

        stopper = threading.Thread(target=_invalidate)
        stopper.start()
        self.assertFalse(invalidated.wait(0.2))
        release.set()
        worker.join(2.0)
        stopper.join(2.0)
        self.assertFalse(worker.is_alive())
        self.assertFalse(stopper.is_alive())
        self.assertEqual(seen, ["stop talking"])
        self.assertTrue(invalidated.is_set())
        self.assertNotEqual(engine._live_session, 7)


if __name__ == "__main__":
    unittest.main()
