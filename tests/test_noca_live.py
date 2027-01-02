"""Optional NOCA Live Mode experiment stays off and degrades without a sandbox."""

from __future__ import annotations

import json
import os
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from tchiko.noca_live import (
    _task_state,
    noca_experiment_enabled,
    probe_noca_runtime,
    try_noca_live_command,
)


def _proc(returncode: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=["noca"], returncode=returncode, stdout=stdout, stderr=stderr)


def _ready_probe() -> dict:
    return {"missing": [], "ready": True}


class TestNocaLiveExperiment(unittest.TestCase):
    def test_flag_defaults_off(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TCHIKO_LIVE_NOCA", None)
            with patch("tchiko.noca_live._settings_command_path", return_value="current"):
                self.assertFalse(noca_experiment_enabled())
                outcome = try_noca_live_command("open firefox")
                self.assertFalse(outcome.handled)
                self.assertIn("off", outcome.reason)

    def test_settings_command_path_enables_noca(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TCHIKO_LIVE_NOCA", None)
            with patch("tchiko.noca_live._settings_command_path", return_value="noca"):
                self.assertTrue(noca_experiment_enabled())

    def test_enabled_without_runtime_falls_back(self) -> None:
        env = {
            "TCHIKO_LIVE_NOCA": "1",
            "TCHIKO_NOCA_BIN": "/tmp/tchiko-missing-noca-bin",
        }
        with patch.dict(os.environ, env, clear=False):
            os.environ.pop("TCHIKO_NOCA_SANDBOX", None)
            self.assertTrue(noca_experiment_enabled())
            probe = probe_noca_runtime()
            self.assertFalse(probe["ready"])
            self.assertTrue(probe["missing"])
            outcome = try_noca_live_command("check disk space")
            self.assertFalse(outcome.handled)
            self.assertTrue(outcome.missing)

    def test_probe_lists_documented_commands_only(self) -> None:
        probe = probe_noca_runtime()
        joined = " ".join(probe["documented_commands"])
        self.assertIn("noca task start", joined)
        self.assertIn("noca version", joined)
        self.assertNotIn("noca speak", joined)
        self.assertEqual(probe["speech"], "NOCA has no STT or TTS API")
        self.assertIn("noca task stop", joined)

    def test_awaiting_feedback_is_the_documented_approval_state(self) -> None:
        payload = {"status": "awaiting_input", "state": "awaiting_feedback"}
        self.assertEqual(_task_state(payload, json.dumps(payload)), "awaiting_feedback")

    def test_started_task_status_error_does_not_fall_back(self) -> None:
        calls: list[list[str]] = []

        def fake_run(args, timeout=20.0, should_continue=None):
            calls.append(list(args))
            if args[:2] == ["task", "start"]:
                return _proc(stdout="started")
            if args[:4] == ["-o", "json", "task", "status"]:
                return _proc(returncode=1, stderr="status failed")
            return _proc()

        with patch.dict(os.environ, {"TCHIKO_LIVE_NOCA": "1", "TCHIKO_NOCA_SANDBOX": "cua-1"}, clear=False):
            with patch("tchiko.noca_live.probe_noca_runtime", return_value=_ready_probe()):
                with patch("tchiko.noca_live._run_noca", side_effect=fake_run):
                    outcome = try_noca_live_command("open firefox")
        self.assertTrue(outcome.handled)
        self.assertIn("status exited", outcome.reason)
        self.assertTrue(any(call[:2] == ["task", "stop"] for call in calls))
        self.assertFalse(any(call[:3] == ["-o", "json", "task"] and "result" in call for call in calls))

    def test_failed_status_text_is_not_treated_as_completion(self) -> None:
        def fake_run(args, timeout=20.0, should_continue=None):
            if args[:2] == ["task", "start"]:
                return _proc(stdout="started")
            if "status" in args:
                return _proc(returncode=2, stdout="", stderr="task failed while talking to the gateway")
            if "result" in args:
                return _proc(stdout='{"result": "should not be read"}')
            return _proc()

        with patch.dict(os.environ, {"TCHIKO_LIVE_NOCA": "1", "TCHIKO_NOCA_SANDBOX": "cua-1"}, clear=False):
            with patch("tchiko.noca_live.probe_noca_runtime", return_value=_ready_probe()):
                with patch("tchiko.noca_live._run_noca", side_effect=fake_run):
                    outcome = try_noca_live_command("check disk space")
        self.assertTrue(outcome.handled)
        self.assertNotEqual(outcome.reason, "completed")
        self.assertNotIn("should not be read", outcome.output)
        self.assertFalse(outcome.output.strip().startswith("{"))

    def test_failed_result_is_not_spoken_as_completion(self) -> None:
        def fake_run(args, timeout=20.0, should_continue=None):
            if args[:2] == ["task", "start"]:
                return _proc(stdout="started")
            if "status" in args:
                return _proc(stdout='{"state": "completed"}')
            if "result" in args:
                return _proc(returncode=1, stderr="result failed")
            return _proc()

        with patch.dict(os.environ, {"TCHIKO_LIVE_NOCA": "1", "TCHIKO_NOCA_SANDBOX": "cua-1"}, clear=False):
            with patch("tchiko.noca_live.probe_noca_runtime", return_value=_ready_probe()):
                with patch("tchiko.noca_live._run_noca", side_effect=fake_run):
                    outcome = try_noca_live_command("list files")
        self.assertTrue(outcome.handled)
        self.assertIn("result exited", outcome.reason)
        self.assertNotIn("result failed", outcome.output)
        self.assertFalse(outcome.output.strip().startswith("{"))

    def test_cancel_interrupts_a_blocking_cli_call(self) -> None:
        import stat
        import tempfile
        import time
        from pathlib import Path

        from tchiko.noca_live import _NocaCallCancelled, _run_noca

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        script = Path(tmp.name) / "noca"
        script.write_text("#!/bin/sh\nsleep 8\necho late\n", encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
        alive = {"ok": True}

        def should_continue() -> bool:
            return alive["ok"]

        started = time.monotonic()

        def flip() -> None:
            time.sleep(0.3)
            alive["ok"] = False

        import threading

        threading.Thread(target=flip, daemon=True).start()
        with patch.dict(os.environ, {"TCHIKO_NOCA_BIN": str(script)}, clear=False):
            with self.assertRaises(_NocaCallCancelled):
                _run_noca(["task", "start"], timeout=8.0, should_continue=should_continue)
        self.assertLess(time.monotonic() - started, 3.0)

    def test_awaiting_feedback_stops_the_task_and_stays_handled(self) -> None:
        calls: list[list[str]] = []

        def fake_run(args, timeout=20.0, should_continue=None):
            calls.append(list(args))
            if args[:2] == ["task", "start"]:
                return _proc(stdout="started")
            if "status" in args:
                return _proc(stdout='{"status": "awaiting_input", "state": "awaiting_feedback"}')
            return _proc()

        with patch.dict(os.environ, {"TCHIKO_LIVE_NOCA": "1", "TCHIKO_NOCA_SANDBOX": "cua-1"}, clear=False):
            with patch("tchiko.noca_live.probe_noca_runtime", return_value=_ready_probe()):
                with patch("tchiko.noca_live._run_noca", side_effect=fake_run):
                    outcome = try_noca_live_command("write a report")
        self.assertTrue(outcome.handled)
        self.assertEqual(outcome.reason, "awaiting_feedback")
        self.assertTrue(any(call[:2] == ["task", "stop"] for call in calls))

    def test_timeout_after_start_stays_handled(self) -> None:
        def fake_run(args, timeout=20.0, should_continue=None):
            if args[:2] == ["task", "start"]:
                return _proc(stdout="started")
            if "status" in args:
                return _proc(stdout='{"state": "running"}')
            return _proc()

        with patch.dict(os.environ, {"TCHIKO_LIVE_NOCA": "1", "TCHIKO_NOCA_SANDBOX": "cua-1"}, clear=False):
            with patch("tchiko.noca_live.probe_noca_runtime", return_value=_ready_probe()):
                with patch("tchiko.noca_live._task_timeout_seconds", return_value=0.01):
                    with patch("tchiko.noca_live.time.sleep", return_value=None):
                        with patch("tchiko.noca_live._run_noca", side_effect=fake_run):
                            outcome = try_noca_live_command("keep going")
        self.assertTrue(outcome.handled)
        self.assertIn("timed out", outcome.reason)

    def test_superseded_turn_stops_a_started_task(self) -> None:
        calls: list[list[str]] = []
        alive = {"ok": True}

        def fake_run(args, timeout=20.0, should_continue=None):
            calls.append(list(args))
            if args[:2] == ["task", "start"]:
                alive["ok"] = False
                return _proc(stdout="started")
            return _proc(stdout='{"state": "running"}')

        with patch.dict(os.environ, {"TCHIKO_LIVE_NOCA": "1", "TCHIKO_NOCA_SANDBOX": "cua-1"}, clear=False):
            with patch("tchiko.noca_live.probe_noca_runtime", return_value=_ready_probe()):
                with patch("tchiko.noca_live._run_noca", side_effect=fake_run):
                    outcome = try_noca_live_command("open the browser", should_continue=lambda: alive["ok"])
        self.assertTrue(outcome.handled)
        self.assertEqual(outcome.reason, "live turn superseded")
        self.assertTrue(any(call[:2] == ["task", "stop"] for call in calls))


class TestDesktopNocaRouting(unittest.TestCase):
    def _app(self):
        from main import TchikoApplication

        app = TchikoApplication.__new__(TchikoApplication)
        app._live_voice_turn = 0
        app._last_voice_utterance_gen = 0
        app._active_voice_stream = None
        app.assistant_win = SimpleNamespace(record_live_log=lambda *_a, **_k: None, submit_inline_prompt=lambda *_a, **_k: None)
        app.ghost_win = SimpleNamespace(show_speech_bubble=lambda *_a, **_k: None)
        app.live_mode = SimpleNamespace(is_active=False, upgrade=None)
        app.config = SimpleNamespace(data={"voice": {"speak_completions": True, "stream_tts": False}})
        spoken: list[str] = []
        recorded: list[tuple[str, str]] = []
        app.engine = SimpleNamespace(
            memory={"history": []},
            record_turn=lambda role, text: recorded.append((role, text)),
            stop_desktop_control=lambda: None,
            desktop_agent=SimpleNamespace(_cancel_seq=1),
        )
        app.voice_engine = SimpleNamespace(
            classify_voice_turn=lambda text, history=None: "talk" if "how are you" in text else "task",
            stop_speaking=lambda: None,
            speak=lambda text, **_k: spoken.append(text),
            is_active=True,
            last_spoken_text="",
            set_agent_busy=lambda *_a, **_k: None,
            stream_casual_reply=lambda *_a, **_k: "I'm here.",
            start_stream_session=lambda **_k: None,
        )
        app._spoken = spoken
        app._recorded = recorded
        return app

    def test_casual_speech_does_not_start_noca(self) -> None:
        import threading
        import time

        app = self._app()
        calls: list[str] = []

        def fake_noca(query, should_continue=None):
            calls.append(query)
            return SimpleNamespace(handled=True, output="should not run", reason="completed")

        with patch("tchiko.noca_live.noca_experiment_enabled", return_value=True):
            with patch("tchiko.noca_live.try_noca_live_command", side_effect=fake_noca):
                app._route_voice_transcript("how are you today")
                deadline = time.time() + 2.0
                while time.time() < deadline and not app._recorded:
                    time.sleep(0.05)
        self.assertEqual(calls, [])
        self.assertTrue(any(role == "assistant" for role, _text in app._recorded))
        self.assertIsInstance(threading.current_thread(), threading.Thread)

    def test_started_noca_task_does_not_fall_through(self) -> None:
        import time

        app = self._app()
        routed: list[str] = []
        original = app.voice_engine.classify_voice_turn

        def classify(text, history=None):
            routed.append(text)
            return original(text, history)

        app.voice_engine.classify_voice_turn = classify

        with patch("tchiko.noca_live.noca_experiment_enabled", return_value=True):
            with patch(
                "tchiko.noca_live.try_noca_live_command",
                return_value=SimpleNamespace(handled=True, output="NOCA finished the check", reason="completed"),
            ):
                app._route_voice_transcript("check disk space please")
                deadline = time.time() + 2.0
                while time.time() < deadline and not any(role == "assistant" for role, _ in app._recorded):
                    time.sleep(0.05)
        self.assertEqual(app._recorded[-1], ("assistant", "NOCA finished the check"))
        self.assertEqual(routed, ["check disk space please"])

    def test_superseded_noca_result_is_not_spoken(self) -> None:
        import time

        app = self._app()

        def fake_noca(query, should_continue=None):
            app._bump_live_voice_turn()
            return SimpleNamespace(handled=True, output="stale result", reason="completed")

        with patch("tchiko.noca_live.noca_experiment_enabled", return_value=True):
            with patch("tchiko.noca_live.try_noca_live_command", side_effect=fake_noca):
                app._route_voice_transcript("open the browser and search")
                time.sleep(0.4)
        self.assertFalse(any("stale result" in text for _role, text in app._recorded))
        self.assertNotIn("stale result", app._spoken)


class TestRcNocaRouting(unittest.TestCase):
    def test_rc_live_task_uses_noca_when_enabled(self) -> None:
        import asyncio
        import tempfile
        from pathlib import Path

        from tchiko.agent_engine import TchikoAgentEngine
        from tchiko.config_manager import ConfigManager
        from tchiko.noca_live import NocaTaskOutcome
        from tchiko.remote.service import RemoteControlService
        from tchiko.system_tools import LinuxSystemToolkit

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        config = ConfigManager(config_path=root / "settings.json")
        toolkit = LinuxSystemToolkit(config)
        engine = TchikoAgentEngine(config, toolkit, experiences_dir=root / "experiences")
        service = RemoteControlService(
            config=config,
            toolkit=toolkit,
            engine=engine,
            host="127.0.0.1",
            port=0,
            use_tls=False,
            pair_store_path=root / "rc_pair.json",
            cert_dir=root / "certs",
        )
        sent: list[dict] = []

        async def _capture(_client, msg):
            sent.append(msg)

        service._send_encrypted = _capture  # type: ignore[method-assign]
        service._stream_rc_tts_async = lambda *_a, **_k: asyncio.sleep(0)  # type: ignore[method-assign]
        prompts: list[str] = []

        async def _no_prompt(*_a, **_k):
            prompts.append("agent")

        service._handle_remote_prompt = _no_prompt  # type: ignore[method-assign]
        ve = SimpleNamespace(
            classify_voice_turn=lambda text, history=None: "talk" if "how are you" in text else "task",
            stream_casual_reply=lambda *_a, **_k: "I'm here.",
            stop_speaking=lambda: None,
            last_spoken_text="",
        )
        service._ensure_voice_and_live = lambda: (ve, None)  # type: ignore[method-assign]
        client = SimpleNamespace(ws=SimpleNamespace(closed=False))

        async def _run() -> None:
            with patch("tchiko.noca_live.noca_experiment_enabled", return_value=True):
                with patch(
                    "tchiko.noca_live.try_noca_live_command",
                    return_value=NocaTaskOutcome(handled=True, output="NOCA checked disk", reason="completed"),
                ) as mocked:
                    await service._process_live_voice_utterance(
                        client,  # type: ignore[arg-type]
                        {"utterance_id": "u1", "client_transcript": "check disk space please"},
                    )
                    self.assertEqual(mocked.call_count, 1)
            await service._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "u2", "client_transcript": "how are you"},
            )

        asyncio.run(_run())
        self.assertEqual(prompts, [])
        self.assertTrue(any(msg.get("text") == "NOCA checked disk" for msg in sent))
        self.assertTrue(any(msg.get("text") == "I'm here." for msg in sent))

    def _service(self):
        import tempfile
        from pathlib import Path

        from tchiko.agent_engine import TchikoAgentEngine
        from tchiko.config_manager import ConfigManager
        from tchiko.remote.service import RemoteControlService
        from tchiko.system_tools import LinuxSystemToolkit

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        config = ConfigManager(config_path=root / "settings.json")
        toolkit = LinuxSystemToolkit(config)
        engine = TchikoAgentEngine(config, toolkit, experiences_dir=root / "experiences")
        service = RemoteControlService(
            config=config,
            toolkit=toolkit,
            engine=engine,
            host="127.0.0.1",
            port=0,
            use_tls=False,
            pair_store_path=root / "rc_pair.json",
            cert_dir=root / "certs",
        )
        sent: list[dict] = []

        async def _capture(_client, msg):
            sent.append(msg)

        service._send_encrypted = _capture  # type: ignore[method-assign]
        service._stream_rc_tts_async = lambda *_a, **_k: __import__("asyncio").sleep(0)  # type: ignore[method-assign]
        return service, sent

    def test_rc_matched_command_and_empty_talk_skip_noca(self) -> None:
        import asyncio

        service, _sent = self._service()
        prompts: list[str] = []

        async def _prompt(_client, prompt, **_k):
            prompts.append(prompt)

        service._handle_remote_prompt = _prompt  # type: ignore[method-assign]
        ve = SimpleNamespace(
            classify_voice_turn=lambda text, history=None: "talk" if "how are you" in text else "task",
            stream_casual_reply=lambda *_a, **_k: "",
            stop_speaking=lambda: None,
            last_spoken_text="",
        )
        service._ensure_voice_and_live = lambda: (ve, None)  # type: ignore[method-assign]
        client = SimpleNamespace(ws=SimpleNamespace(closed=False))

        async def _run() -> None:
            with patch("tchiko.noca_live.noca_experiment_enabled", return_value=True):
                with patch("tchiko.noca_live.try_noca_live_command") as mocked:
                    with patch("tchiko.desktop_agent.shutil.which", side_effect=lambda name: f"/usr/bin/{name}" if name in ("firefox", "xdg-open") else None):
                        await service._process_live_voice_utterance(
                            client,  # type: ignore[arg-type]
                            {"utterance_id": "m1", "client_transcript": "open firefox"},
                        )
                    await service._process_live_voice_utterance(
                        client,  # type: ignore[arg-type]
                        {"utterance_id": "t1", "client_transcript": "how are you"},
                    )
                    self.assertEqual(mocked.call_count, 0)

        asyncio.run(_run())
        self.assertEqual(prompts, ["open firefox", "how are you"])

    def test_rc_busy_and_handled_reply_failure_do_not_rerun(self) -> None:
        import asyncio

        from tchiko.noca_live import NocaTaskOutcome

        service, _sent = self._service()
        prompts: list[str] = []

        async def _prompt(*_a, **_k):
            prompts.append("agent")

        service._handle_remote_prompt = _prompt  # type: ignore[method-assign]
        ve = SimpleNamespace(
            classify_voice_turn=lambda text, history=None: "task",
            stop_speaking=lambda: None,
            last_spoken_text="",
        )
        service._ensure_voice_and_live = lambda: (ve, None)  # type: ignore[method-assign]
        client = SimpleNamespace(ws=SimpleNamespace(closed=False))
        service._busy = True

        async def _run() -> None:
            with patch("tchiko.noca_live.noca_experiment_enabled", return_value=True):
                with patch("tchiko.noca_live.try_noca_live_command") as mocked:
                    await service._process_live_voice_utterance(
                        client,  # type: ignore[arg-type]
                        {"utterance_id": "b1", "client_transcript": "check disk space please"},
                    )
                    self.assertEqual(mocked.call_count, 0)
            service._busy = False

            def boom(*_a, **_k):
                raise RuntimeError("record failed")

            service.engine.record_turn = boom  # type: ignore[method-assign]
            with patch("tchiko.noca_live.noca_experiment_enabled", return_value=True):
                with patch(
                    "tchiko.noca_live.try_noca_live_command",
                    return_value=NocaTaskOutcome(handled=True, output="NOCA done", reason="completed"),
                ):
                    await service._process_live_voice_utterance(
                        client,  # type: ignore[arg-type]
                        {"utterance_id": "h1", "client_transcript": "check disk space please"},
                    )

        asyncio.run(_run())
        self.assertEqual(prompts, [])

    def test_rc_stop_desktop_speaks_with_the_new_epoch(self) -> None:
        import asyncio

        service, _sent = self._service()
        spoken: list[tuple] = []

        async def _speak(_client, text, uid, epoch, speak_on_host=False):
            spoken.append((text, epoch, service._live_tts_epoch))

        service._stream_rc_tts_async = _speak  # type: ignore[method-assign]
        ve = SimpleNamespace(stop_speaking=lambda: None, last_spoken_text="")
        service._ensure_voice_and_live = lambda: (ve, None)  # type: ignore[method-assign]
        service.engine.stop_desktop_control = lambda: None  # type: ignore[method-assign]
        client = SimpleNamespace(ws=SimpleNamespace(closed=False))

        from tchiko.voice_engine import detect_instant_voice_control

        self.assertEqual(detect_instant_voice_control("stop desktop control"), "stop_desktop")
        asyncio.run(
            service._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "s1", "client_transcript": "stop desktop control"},
            )
        )
        self.assertEqual(len(spoken), 1)
        self.assertEqual(spoken[0][0], "Stopped desktop control.")
        self.assertEqual(spoken[0][1], spoken[0][2])

    def test_rc_stop_desktop_still_stops_after_tts_interrupt(self) -> None:
        import asyncio

        service, _sent = self._service()
        stopped = {"ok": False}
        service.engine.stop_desktop_control = lambda: stopped.__setitem__("ok", True)  # type: ignore[method-assign]
        ve = SimpleNamespace(stop_speaking=lambda: None, last_spoken_text="")
        service._ensure_voice_and_live = lambda: (ve, None)  # type: ignore[method-assign]
        client = SimpleNamespace(ws=SimpleNamespace(closed=False))

        async def _capture(_client, msg):
            if msg.get("stage") == "transcribing":
                # live_tts_interrupt bumps the epoch without stopping desktop control.
                service._live_tts_epoch += 1

        service._send_encrypted = _capture  # type: ignore[method-assign]
        asyncio.run(
            service._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "s3", "client_transcript": "stop desktop control"},
            )
        )
        self.assertTrue(stopped["ok"])

    def test_rc_newer_utterance_waits_for_superseded_noca_busy(self) -> None:
        import asyncio
        import threading

        from tchiko.noca_live import NocaTaskOutcome

        service, sent = self._service()
        prompts: list[str] = []
        started = threading.Event()
        release = threading.Event()

        async def _prompt(_client, prompt, **_k):
            prompts.append(prompt)

        service._handle_remote_prompt = _prompt  # type: ignore[method-assign]
        ve = SimpleNamespace(
            classify_voice_turn=lambda text, history=None: "task",
            stop_speaking=lambda: None,
            last_spoken_text="",
        )
        service._ensure_voice_and_live = lambda: (ve, None)  # type: ignore[method-assign]
        client = SimpleNamespace(ws=SimpleNamespace(closed=False))
        calls: list[str] = []

        def fake_noca(query, should_continue=None):
            calls.append(query)
            if query == "first unmatched task":
                started.set()
                release.wait(2.0)
                return NocaTaskOutcome(handled=True, output="first done", reason="live turn superseded")
            return NocaTaskOutcome(handled=True, output="second done", reason="completed")

        async def _run() -> None:
            with patch("tchiko.noca_live.noca_experiment_enabled", return_value=True):
                with patch("tchiko.noca_live.try_noca_live_command", side_effect=fake_noca):
                    first = asyncio.create_task(
                        service._process_live_voice_utterance(
                            client,  # type: ignore[arg-type]
                            {"utterance_id": "n1", "client_transcript": "first unmatched task"},
                        )
                    )
                    await asyncio.to_thread(started.wait, 2.0)
                    second = asyncio.create_task(
                        service._process_live_voice_utterance(
                            client,  # type: ignore[arg-type]
                            {"utterance_id": "n2", "client_transcript": "second unmatched task"},
                        )
                    )
                    await asyncio.sleep(0.1)
                    release.set()
                    await asyncio.gather(first, second)

        asyncio.run(_run())
        self.assertEqual(calls, ["first unmatched task", "second unmatched task"])
        self.assertEqual(prompts, [])
        self.assertTrue(any(msg.get("text") == "second done" for msg in sent))
        self.assertFalse(service._busy)


if __name__ == "__main__":
    unittest.main()
