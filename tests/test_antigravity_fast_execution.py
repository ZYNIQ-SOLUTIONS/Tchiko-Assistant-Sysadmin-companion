"""Tests for fast persistent Antigravity execution (SDK & agy CLI) and Live Mode pre-warming."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from tchiko import config_manager
from tchiko.agent_engine import TchikoAgentEngine
from tchiko.antigravity_runtime import (
    AgyLaunchSpec,
    WarmAgySession,
    WarmSdkAgent,
    build_sdk_config,
    resolve_agy_model,
    resolve_cli_effort,
    resolve_sdk_thinking_enum,
    resolve_thinking_level,
)
from tchiko.config_manager import DEFAULT_SETTINGS, REPO_ANTIGRAVITY_YAML_PATH, ConfigManager
from tchiko.live_mode import LiveModeController
from tchiko.noca_live import invalidate_noca_probe_cache, probe_noca_runtime
from tchiko.system_tools import LinuxSystemToolkit
from tchiko.voice_engine import TchikoVoiceEngine


class _FakePipe:
    def __init__(self, chunks=None):
        self._items = list(chunks or [])
        self._cond = threading.Condition()
        self.closed = False
        self.written: list[str] = []

    def push(self, line: str) -> None:
        with self._cond:
            self._items.append(line)
            self._cond.notify_all()

    def close_eof(self) -> None:
        with self._cond:
            self.closed = True
            self._cond.notify_all()

    def __iter__(self):
        while True:
            with self._cond:
                while not self._items and not self.closed:
                    self._cond.wait(timeout=0.05)
                if not self._items:
                    return
                item = self._items.pop(0)
            yield item

    def write(self, data: str) -> int:
        self.written.append(data)
        return len(data)

    def flush(self) -> None:
        pass


class _FakeAgyProc:
    def __init__(
        self,
        cmd,
        *,
        conv_id="conv-1",
        reject_effort=None,
        reply_prefix="OK",
        delay_init_sec: float = 0.0,
        turn_gate: threading.Event | None = None,
        on_user_write: threading.Event | None = None,
    ):
        self.cmd = list(cmd)
        self.pid = 99999
        self.conv_id = conv_id
        self.returncode = None
        self.stdin = _FakePipe()
        self.stdout = _FakePipe()
        self.stderr = _FakePipe()
        self._reject_effort = reject_effort
        self._reply_prefix = reply_prefix
        self._turn_count = 0

        if reject_effort and f"--effort" in self.cmd:
            idx = self.cmd.index("--effort")
            if idx + 1 < len(self.cmd) and self.cmd[idx + 1] == reject_effort:
                self.stderr.push(
                    f'error: invalid model selection: model has no "{reject_effort}" effort (available: low, medium, high)\n'
                )
                self.stderr.close_eof()
                self.stdout.close_eof()
                self.returncode = 1
                return

        init_line = json.dumps({"event": "init", "conversation_id": conv_id}) + "\n"
        if delay_init_sec > 0.0:
            def _delayed_init() -> None:
                time.sleep(delay_init_sec)
                self.stdout.push(init_line)

            threading.Thread(target=_delayed_init, daemon=True).start()
        else:
            self.stdout.push(init_line)

        original_write = self.stdin.write

        def _write_and_respond(data: str) -> int:
            original_write(data)
            msg = json.loads(data)
            if msg.get("event") == "user":
                if on_user_write is not None:
                    on_user_write.set()
                self._turn_count += 1
                turn_no = self._turn_count
                reply = f"{self._reply_prefix}-{turn_no}"

                def _emit_turn() -> None:
                    if turn_gate is not None:
                        turn_gate.wait(timeout=5.0)
                    self.stdout.push(
                        json.dumps(
                            {
                                "event": "step_update",
                                "step_update": {
                                    "step_type": "agent_response",
                                    "step_index": turn_no,
                                    "state": "DONE",
                                    "text_delta": reply,
                                },
                            }
                        )
                        + "\n"
                    )
                    self.stdout.push(
                        json.dumps(
                            {
                                "event": "result",
                                "result": {"status": "SUCCESS", "response": reply, "denied_actions": []},
                            }
                        )
                        + "\n"
                    )

                if turn_gate is not None:
                    threading.Thread(target=_emit_turn, daemon=True).start()
                else:
                    _emit_turn()
            return len(data)

        self.stdin.write = _write_and_respond  # type: ignore[method-assign]

    def poll(self):
        return self.returncode

    def terminate(self):
        self.returncode = 0
        self.stdout.close_eof()
        self.stderr.close_eof()

    def kill(self):
        self.returncode = -9
        self.stdout.close_eof()
        self.stderr.close_eof()

    def wait(self, timeout=None):
        return 0 if self.returncode is None else self.returncode


class TestConfigAndResolution(unittest.TestCase):
    def test_default_settings_include_low_latency_agent_options(self) -> None:
        agent = DEFAULT_SETTINGS["agent"]
        self.assertEqual(agent["thinking_level"], "low")
        self.assertEqual(agent["live_thinking_level"], "low")
        self.assertTrue(agent["warm_session"])
        self.assertEqual(agent["agy_model"], "")

    def test_resolve_thinking_and_cli_effort(self) -> None:
        cfg = {"agent": {"thinking_level": "medium", "live_thinking_level": "minimal", "agy_model": "gemini-4-hydrogen-low"}}
        self.assertEqual(resolve_thinking_level(cfg, live_mode=False), "medium")
        self.assertEqual(resolve_thinking_level(cfg, live_mode=True), "minimal")
        self.assertEqual(resolve_cli_effort("minimal"), "low")
        self.assertEqual(resolve_cli_effort("medium"), "medium")
        self.assertEqual(resolve_cli_effort("bogus"), "low")
        self.assertEqual(resolve_agy_model(cfg), "gemini-4-hydrogen-low")

    def test_sdk_thinking_enum_falls_back_from_minimal_to_low(self) -> None:
        enum_no_minimal = SimpleNamespace(LOW="TL_LOW", MEDIUM="TL_MED", HIGH="TL_HIGH")
        self.assertEqual(resolve_sdk_thinking_enum("minimal", enum_no_minimal), "TL_LOW")
        self.assertEqual(resolve_sdk_thinking_enum("low", enum_no_minimal), "TL_LOW")
        self.assertEqual(resolve_sdk_thinking_enum("high", enum_no_minimal), "TL_HIGH")

        enum_with_minimal = SimpleNamespace(MINIMAL="TL_MIN", LOW="TL_LOW")
        self.assertEqual(resolve_sdk_thinking_enum("minimal", enum_with_minimal), "TL_MIN")

    def test_build_sdk_config_wires_thinking_level_and_capabilities(self) -> None:
        captured: dict = {}

        class _FakeLocalAgentConfig:
            def __init__(self, **kwargs):
                captured.update(kwargs)

        class _FakeCaps:
            pass

        class _FakeOpts:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

        class _FakeEndpoint:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

        class _FakeTarget:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

        fake_tl = SimpleNamespace(LOW="LOW_ENUM", HIGH="HIGH_ENUM")
        fake_mt = SimpleNamespace(TEXT="TEXT_TYPE")

        with (
            patch("tchiko.antigravity_runtime.LocalAgentConfig", _FakeLocalAgentConfig),
            patch("tchiko.antigravity_runtime.CapabilitiesConfig", _FakeCaps),
            patch("tchiko.antigravity_runtime.GeminiModelOptions", _FakeOpts),
            patch("tchiko.antigravity_runtime.GeminiAPIEndpoint", _FakeEndpoint),
            patch("tchiko.antigravity_runtime.ModelTarget", _FakeTarget),
            patch("tchiko.antigravity_runtime.ThinkingLevel", fake_tl),
            patch("tchiko.antigravity_runtime.ModelType", fake_mt),
        ):
            build_sdk_config(
                system_instructions="be fast",
                caps_enabled=True,
                thinking_level="minimal",
                model_name="gemini-4-hydrogen",
            )

        self.assertEqual(captured["system_instructions"], "be fast")
        self.assertIsInstance(captured["capabilities"], _FakeCaps)
        self.assertEqual(len(captured["models"]), 1)
        target = captured["models"][0]
        self.assertEqual(target.kwargs["name"], "gemini-4-hydrogen")
        self.assertEqual(target.kwargs["endpoint"].kwargs["options"].kwargs["thinking_level"], "LOW_ENUM")
        self.assertEqual(target.kwargs["types"], ["TEXT_TYPE"])

        captured.clear()
        with (
            patch("tchiko.antigravity_runtime.LocalAgentConfig", _FakeLocalAgentConfig),
            patch("tchiko.antigravity_runtime.CapabilitiesConfig", _FakeCaps),
        ):
            build_sdk_config(system_instructions="read only", caps_enabled=False, thinking_level="low", model_name="")
        self.assertIsNone(captured["capabilities"])
        self.assertNotIn("models", captured)

    def test_default_live_mode_direct_execute_and_current_command_path(self) -> None:
        live = DEFAULT_SETTINGS["live_mode"]
        self.assertEqual(live["command_path"], "current")
        self.assertTrue(live["direct_execute"])

    def test_config_manager_isolates_repo_antigravity_yaml_and_honors_patch(self) -> None:
        before_yaml = REPO_ANTIGRAVITY_YAML_PATH.read_bytes() if REPO_ANTIGRAVITY_YAML_PATH.exists() else None
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = ConfigManager(root / "settings.json")
            cfg.set_all_permissions(False)
            cfg.save(notify=False)

            sibling_yaml = root / "antigravity.yaml"
            self.assertTrue(sibling_yaml.exists())
            self.assertIn("mode: supervised", sibling_yaml.read_text(encoding="utf-8"))
            if before_yaml is not None:
                self.assertEqual(REPO_ANTIGRAVITY_YAML_PATH.read_bytes(), before_yaml)

            custom_yaml = root / "custom.yaml"
            with patch.object(config_manager, "ANTIGRAVITY_YAML_PATH", custom_yaml):
                cfg.set_all_permissions(True)
                cfg.save(notify=False)
            self.assertTrue(custom_yaml.exists())
            self.assertIn("mode: autonomous", custom_yaml.read_text(encoding="utf-8"))
            if before_yaml is not None:
                self.assertEqual(REPO_ANTIGRAVITY_YAML_PATH.read_bytes(), before_yaml)


class TestWarmAgySession(unittest.TestCase):
    def test_reuses_single_process_and_skips_briefing_on_turn_two(self) -> None:
        spawned: list[_FakeAgyProc] = []

        def _factory(cmd, **_kw):
            proc = _FakeAgyProc(cmd, conv_id="warm-conv-1")
            spawned.append(proc)
            return proc

        sess = WarmAgySession(popen_factory=_factory)
        spec = AgyLaunchSpec(agy_bin="/usr/bin/agy", cwd="/tmp", skip_permissions=True, effort="low")
        try:
            briefs: list[bool] = []
            events_1: list[dict] = []
            inits: list[str] = []
            outcome1, err1, emitted1 = sess.try_run_turn(
                spec=spec,
                prompt_builder=lambda briefed: (briefs.append(briefed) or ("PLAIN" if briefed else "BRIEFED")),
                on_init=inits.append,
                on_event=events_1.append,
            )
            self.assertEqual((outcome1, err1, emitted1), ("done", "", 1))
            self.assertEqual(len(spawned), 1)
            self.assertEqual(inits, ["warm-conv-1"])
            self.assertIn("--input-format", spawned[0].cmd)
            self.assertIn("--disable-slash-commands", spawned[0].cmd)
            self.assertIn("--dangerously-skip-permissions", spawned[0].cmd)
            self.assertIn("--effort", spawned[0].cmd)

            events_2: list[dict] = []
            outcome2, err2, emitted2 = sess.try_run_turn(
                spec=spec,
                prompt_builder=lambda briefed: (briefs.append(briefed) or ("PLAIN" if briefed else "BRIEFED")),
                on_init=inits.append,
                on_event=events_2.append,
            )
            self.assertEqual((outcome2, err2, emitted2), ("done", "", 1))
            self.assertEqual(len(spawned), 1)  # NO second spawn!
            self.assertEqual(briefs, [False, True])
            sent_1 = json.loads(spawned[0].stdin.written[0])
            sent_2 = json.loads(spawned[0].stdin.written[1])
            self.assertEqual(sent_1["event"], "user")
            self.assertEqual(sent_1["message"]["content"], "BRIEFED")
            self.assertEqual(sent_2["message"]["content"], "PLAIN")
        finally:
            sess.shutdown()

    def test_auto_downgrades_unsupported_none_effort_to_low(self) -> None:
        spawned: list[_FakeAgyProc] = []

        def _factory(cmd, **_kw):
            proc = _FakeAgyProc(cmd, conv_id="downgraded", reject_effort="none")
            spawned.append(proc)
            return proc

        sess = WarmAgySession(popen_factory=_factory)
        spec = AgyLaunchSpec(agy_bin="/usr/bin/agy", cwd="/tmp", skip_permissions=True, effort="none")
        try:
            outcome, err, _ = sess.try_run_turn(
                spec=spec,
                prompt_builder=lambda _b: "hi",
                on_init=lambda _cid: None,
                on_event=lambda _ev: None,
            )
            self.assertEqual((outcome, err), ("done", ""))
            self.assertEqual(len(spawned), 2)
            idx = spawned[1].cmd.index("--effort")
            self.assertEqual(spawned[1].cmd[idx + 1], "low")
        finally:
            sess.shutdown()

    def test_restarts_when_permissions_or_cwd_change(self) -> None:
        spawned: list[_FakeAgyProc] = []

        def _factory(cmd, **_kw):
            proc = _FakeAgyProc(cmd, conv_id=f"c-{len(spawned)}")
            spawned.append(proc)
            return proc

        sess = WarmAgySession(popen_factory=_factory)
        try:
            s1 = AgyLaunchSpec(agy_bin="/usr/bin/agy", cwd="/tmp", skip_permissions=True, effort="low")
            s2 = AgyLaunchSpec(agy_bin="/usr/bin/agy", cwd="/tmp", skip_permissions=False, effort="low")
            sess.try_run_turn(spec=s1, prompt_builder=lambda _b: "a", on_init=lambda _c: None, on_event=lambda _e: None)
            sess.try_run_turn(spec=s2, prompt_builder=lambda _b: "b", on_init=lambda _c: None, on_event=lambda _e: None)
            self.assertEqual(len(spawned), 2)
            self.assertIn("--dangerously-skip-permissions", spawned[0].cmd)
            self.assertNotIn("--dangerously-skip-permissions", spawned[1].cmd)
        finally:
            sess.shutdown()

    def test_prewarm_async_initializes_before_first_turn(self) -> None:
        spawned: list[_FakeAgyProc] = []

        def _factory(cmd, **_kw):
            proc = _FakeAgyProc(cmd, conv_id="prewarmed")
            spawned.append(proc)
            return proc

        sess = WarmAgySession(popen_factory=_factory)
        spec = AgyLaunchSpec(agy_bin="/usr/bin/agy", cwd="/tmp", skip_permissions=True, effort="low")
        try:
            self.assertTrue(sess.prewarm_async(spec))
            deadline = time.time() + 2.0
            while time.time() < deadline and not sess.is_alive:
                time.sleep(0.01)
            self.assertTrue(sess.is_alive)
            self.assertEqual(len(spawned), 1)
            self.assertFalse(sess.prewarm_async(spec))  # already warm
        finally:
            sess.shutdown()

    def test_prewarm_async_plus_immediate_try_run_turn_waits_without_busy(self) -> None:
        spawned: list[_FakeAgyProc] = []

        def _factory(cmd, **_kw):
            proc = _FakeAgyProc(cmd, conv_id="delayed-prewarm", delay_init_sec=0.12)
            spawned.append(proc)
            return proc

        sess = WarmAgySession(popen_factory=_factory, init_timeout_sec=3.0)
        spec = AgyLaunchSpec(agy_bin="/usr/bin/agy", cwd="/tmp", skip_permissions=True, effort="low")
        try:
            self.assertTrue(sess.prewarm_async(spec))
            time.sleep(0.02)
            events: list[dict] = []
            inits: list[str] = []
            outcome, err, emitted = sess.try_run_turn(
                spec=spec,
                prompt_builder=lambda briefed: "PLAIN" if briefed else "BRIEFED",
                on_init=inits.append,
                on_event=events.append,
            )
            self.assertEqual((outcome, err, emitted), ("done", "", 1))
            self.assertEqual(len(spawned), 1)
            self.assertEqual(inits, ["delayed-prewarm"])
        finally:
            sess.shutdown()

    def test_concurrent_try_run_turn_during_active_turn_returns_busy(self) -> None:
        spawned: list[_FakeAgyProc] = []
        turn_gate = threading.Event()
        on_user_write = threading.Event()

        def _factory(cmd, **_kw):
            proc = _FakeAgyProc(
                cmd,
                conv_id="busy-test",
                turn_gate=turn_gate,
                on_user_write=on_user_write,
            )
            spawned.append(proc)
            return proc

        sess = WarmAgySession(popen_factory=_factory, init_timeout_sec=3.0)
        spec = AgyLaunchSpec(agy_bin="/usr/bin/agy", cwd="/tmp", skip_permissions=True, effort="low")
        results: list[tuple[str, str, int]] = []

        def _run_first() -> None:
            results.append(
                sess.try_run_turn(
                    spec=spec,
                    prompt_builder=lambda _b: "first",
                    on_init=lambda _cid: None,
                    on_event=lambda _ev: None,
                )
            )

        t = threading.Thread(target=_run_first, daemon=True)
        try:
            t.start()
            self.assertTrue(on_user_write.wait(timeout=2.0))
            outcome2, err2, emitted2 = sess.try_run_turn(
                spec=spec,
                prompt_builder=lambda _b: "second",
                on_init=lambda _cid: None,
                on_event=lambda _ev: None,
            )
            self.assertEqual((outcome2, err2, emitted2), ("busy", "warm session busy", 0))
            turn_gate.set()
            t.join(timeout=3.0)
            self.assertEqual(results, [("done", "", 1)])
            self.assertEqual(len(spawned), 1)
        finally:
            turn_gate.set()
            sess.shutdown()

    def test_prewarm_async_shutdown_before_start_does_not_spawn(self) -> None:
        spawned: list[_FakeAgyProc] = []

        def _factory(cmd, **_kw):
            proc = _FakeAgyProc(cmd, conv_id="should-not-spawn")
            spawned.append(proc)
            return proc

        sess = WarmAgySession(popen_factory=_factory, init_timeout_sec=2.0)
        spec = AgyLaunchSpec(agy_bin="/usr/bin/agy", cwd="/tmp", skip_permissions=True, effort="low")
        entered = threading.Event()
        proceed = threading.Event()
        orig_ensure = sess._ensure_started_under_init_lock

        def _gated_ensure(s: AgyLaunchSpec, *, expected_gen=None):
            entered.set()
            proceed.wait(timeout=2.0)
            return orig_ensure(s, expected_gen=expected_gen)

        sess._ensure_started_under_init_lock = _gated_ensure  # type: ignore[method-assign]
        try:
            self.assertTrue(sess.prewarm_async(spec))
            self.assertTrue(entered.wait(timeout=2.0))
            sess.shutdown()
            proceed.set()
            deadline = time.time() + 2.0
            while time.time() < deadline and sess._warming:
                time.sleep(0.01)
            self.assertFalse(sess._warming)
            self.assertEqual(spawned, [])
            self.assertFalse(sess.is_alive)
        finally:
            proceed.set()
            sess._ensure_started_under_init_lock = orig_ensure  # type: ignore[method-assign]
            sess.shutdown()


class TestWarmSdkAgent(unittest.TestCase):
    def test_reuses_agent_across_turns_and_rebuilds_on_fingerprint_change(self) -> None:
        created: list[int] = []

        class _FakeResp:
            def __init__(self, text: str):
                self._text = text

            def __aiter__(self):
                async def _gen():
                    yield self._text
                return _gen()

            @property
            def thoughts(self):
                async def _gen():
                    yield "thinking"
                return _gen()

            @property
            def tool_calls(self):
                async def _gen():
                    if False:
                        yield None
                return _gen()

        class _FakeAgentCM:
            def __init__(self, idx: int):
                self.idx = idx

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_a):
                return None

            async def chat(self, prompt: str):
                return _FakeResp(f"agent{self.idx}:{prompt}")

        def _factory(_cfg):
            created.append(len(created) + 1)
            return _FakeAgentCM(len(created))

        warm = WarmSdkAgent(agent_factory=_factory)
        try:
            toks: list[str] = []
            ran1, text1, err1 = warm.try_run_turn(
                fingerprint=("s1", "/tmp", True, True, "low", "", "auto"),
                sdk_config=object(),
                prompt="one",
                on_thought=lambda _t: None,
                on_tool_call=lambda _n, _a: None,
                on_token_raw=toks.append,
                on_state_change=lambda _s: None,
            )
            ran2, text2, err2 = warm.try_run_turn(
                fingerprint=("s1", "/tmp", True, True, "low", "", "auto"),
                sdk_config=object(),
                prompt="two",
                on_thought=lambda _t: None,
                on_tool_call=lambda _n, _a: None,
                on_token_raw=toks.append,
                on_state_change=lambda _s: None,
            )
            self.assertEqual((ran1, text1, err1), (True, "agent1:one", None))
            self.assertEqual((ran2, text2, err2), (True, "agent1:two", None))
            self.assertEqual(created, [1])

            ran3, text3, err3 = warm.try_run_turn(
                fingerprint=("s2", "/tmp", True, True, "low", "", "auto"),
                sdk_config=object(),
                prompt="three",
                on_thought=lambda _t: None,
                on_tool_call=lambda _n, _a: None,
                on_token_raw=toks.append,
                on_state_change=lambda _s: None,
            )
            self.assertEqual((ran3, text3, err3), (True, "agent2:three", None))
            self.assertEqual(created, [1, 2])
        finally:
            warm.shutdown()


class TestLiveModeWarmAndFastClassify(unittest.TestCase):
    def test_live_mode_prewarms_agent_on_start_and_onset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(config_path=Path(tmp) / "settings.json")
            warm_calls: list[str] = []
            ve = SimpleNamespace(
                is_active=True,
                start_live=lambda: True,
                stop_live=lambda: None,
                invalidate_live_session=lambda: None,
            )
            da = SimpleNamespace(
                is_live_vision_running=False,
                is_active=False,
                arm_live_vision=lambda: (False, "off"),
                disarm_live_vision=lambda: None,
                cancel=lambda: None,
                _controller=SimpleNamespace(preserve_system_pointer=False, _emit_cursor=lambda *_a: None),
            )
            lm = LiveModeController(
                config=cfg,
                voice_engine=ve,  # type: ignore[arg-type]
                desktop_agent=da,  # type: ignore[arg-type]
                on_warm_agent=lambda: warm_calls.append("warm"),
            )
            lm.upgrade = None
            ok, _ = lm.start()
            self.assertTrue(ok)
            self.assertEqual(warm_calls, ["warm"])
            lm._on_speech_onset()
            self.assertEqual(warm_calls, ["warm", "warm"])
            lm.stop()

    def test_common_spoken_sysadmin_commands_skip_llm_classifier(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(config_path=Path(tmp) / "settings.json")
            ve = TchikoVoiceEngine(cfg)
            with patch.object(ve, "_quick_llm_humanize", side_effect=AssertionError("must not call LLM")):
                for phrase in (
                    "show me the docker containers",
                    "list all files",
                    "what's my ip",
                    "how much ram is free",
                    "fix my nginx config",
                    "stop the docker service",
                    "run the tests",
                ):
                    self.assertEqual(ve.classify_voice_turn(phrase), "task", msg=phrase)

    def test_noca_probe_cache_avoids_repeat_subprocess_calls(self) -> None:
        invalidate_noca_probe_cache()
        try:
            with patch.dict(os.environ, {"TCHIKO_LIVE_NOCA": "1", "TCHIKO_NOCA_BIN": "/bin/true", "TCHIKO_NOCA_SANDBOX": ""}, clear=False):
                with patch("tchiko.noca_live._run_noca", return_value=SimpleNamespace(returncode=0, stdout="1.0", stderr="")) as mock_run:
                    first = probe_noca_runtime()
                    second = probe_noca_runtime()
                    self.assertEqual(first["missing"], second["missing"])
                    self.assertEqual(mock_run.call_count, 2)  # version + gateway status once!
                    invalidate_noca_probe_cache()
                    probe_noca_runtime()
                    self.assertEqual(mock_run.call_count, 4)
        finally:
            invalidate_noca_probe_cache()


class TestAgentEngineLiveDirectFastPath(unittest.TestCase):
    def _make_engine(self, root: Path):
        cfg = ConfigManager(root / "settings.json")
        cfg.set_all_permissions(True)
        cfg.data["live_mode"]["enabled"] = True
        cfg.data["live_mode"]["silent_actions"] = True
        tk = LinuxSystemToolkit(cfg)
        with (
            patch("tchiko.agent_engine.MEMORY_FILE", root / "agent_memory.json"),
            patch("tchiko.agent_engine.CHAT_DB_PATH", root / "chat_sessions.db"),
        ):
            engine = TchikoAgentEngine(cfg, tk, experiences_dir=root / "experiences")
        engine.agy_bin = "/bin/true"
        engine.sessions.add_turn_memory = lambda *_a, **_kw: None  # type: ignore[method-assign]
        return engine, cfg

    def _run_async(self, engine: TchikoAgentEngine, prompt: str, *, live_direct: bool) -> tuple[str, list[dict]]:
        done = threading.Event()
        completed: list[str] = []
        clarifications: list[dict] = []
        engine.process_prompt_async(
            prompt,
            on_thought=lambda _t: None,
            on_tool_call=lambda _n, _a: None,
            on_token=lambda _tok: None,
            on_complete=lambda text: (completed.append(text), done.set()),
            on_state_change=lambda _st: None,
            on_clarification_needed=clarifications.append,
            live_direct=live_direct,
        )
        self.assertTrue(done.wait(timeout=5.0), f"Timed out waiting for prompt {prompt!r}")
        return completed[0], clarifications

    def test_live_direct_skips_conversation_analyzer_and_uses_lean_brief(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("tchiko.agent_engine.MEMORY_FILE", root / "agent_memory.json"),
                patch("tchiko.agent_engine.CHAT_DB_PATH", root / "chat_sessions.db"),
                patch("tchiko.agent_engine.HAS_ANTIGRAVITY_SDK", False),
            ):
                engine, _cfg = self._make_engine(root)
                spawned: list[_FakeAgyProc] = []

                def _factory(cmd, **_kw):
                    proc = _FakeAgyProc(cmd, conv_id="live-direct-conv", reply_prefix="FAST")
                    spawned.append(proc)
                    return proc

                engine._warm_agy = WarmAgySession(popen_factory=_factory)
                try:
                    with (
                        patch.object(
                            engine.conversation,
                            "analyze",
                            side_effect=AssertionError("live_direct=True must skip ConversationAnalyzer"),
                        ),
                        patch(
                            "tchiko.voice_engine.TchikoVoiceEngine",
                            side_effect=AssertionError("live_direct=True must not spawn TchikoVoiceEngine"),
                        ),
                    ):
                        reply_hi, clar_hi = self._run_async(engine, "hi", live_direct=True)
                        reply_clean, clar_clean = self._run_async(engine, "clean up", live_direct=True)

                    self.assertEqual(clar_hi, [])
                    self.assertEqual(clar_clean, [])
                    self.assertEqual(reply_hi, "FAST-1")
                    self.assertEqual(reply_clean, "FAST-2")
                    self.assertEqual(len(spawned), 1)

                    sent_1 = json.loads(spawned[0].stdin.written[0])["message"]["content"]
                    sent_2 = json.loads(spawned[0].stdin.written[1])["message"]["content"]
                    self.assertLess(len(sent_1), 1200)
                    self.assertIn("[LIVE MODE FAST EXECUTION]", sent_1)
                    self.assertNotIn("How to work:", sent_1)
                    self.assertEqual(sent_2, "clean up")
                finally:
                    engine.shutdown()

    def test_live_direct_preserves_slash_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("tchiko.agent_engine.MEMORY_FILE", root / "agent_memory.json"),
                patch("tchiko.agent_engine.CHAT_DB_PATH", root / "chat_sessions.db"),
                patch("tchiko.agent_engine.HAS_ANTIGRAVITY_SDK", False),
            ):
                engine, _cfg = self._make_engine(root)
                engine._warm_agy = WarmAgySession(
                    popen_factory=lambda *_a, **_kw: (_ for _ in ()).throw(
                        AssertionError("slash commands must not invoke agy")
                    )
                )
                try:
                    reply, _ = self._run_async(engine, "/sysinfo", live_direct=True)
                    self.assertTrue(len(reply) > 0)
                finally:
                    engine.shutdown()

    def test_live_direct_false_preserves_conversation_analyzer_and_full_brief(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("tchiko.agent_engine.MEMORY_FILE", root / "agent_memory.json"),
                patch("tchiko.agent_engine.CHAT_DB_PATH", root / "chat_sessions.db"),
                patch("tchiko.agent_engine.HAS_ANTIGRAVITY_SDK", False),
            ):
                engine, cfg = self._make_engine(root)
                cfg.data["learning"]["ask_before_ambiguous"] = True
                engine._warm_agy = WarmAgySession(
                    popen_factory=lambda *_a, **_kw: (_ for _ in ()).throw(
                        AssertionError("clarification turn must not invoke agy")
                    )
                )
                try:
                    reply, clars = self._run_async(engine, "clean up", live_direct=False)
                    self.assertEqual(len(clars), 1)
                    self.assertIn("?", reply)

                    full_brief = engine._build_context_brief(prompt_hint="check disk", live_direct=False)
                    lean_brief = engine._build_context_brief(prompt_hint="check disk", live_direct=True)
                    self.assertIn("How to work:", full_brief)
                    self.assertGreater(len(full_brief), 2000)
                    self.assertNotIn("How to work:", lean_brief)
                    self.assertLess(len(lean_brief), 1200)
                finally:
                    engine.shutdown()

    def test_empty_or_whitespace_prompt_guards_without_agy_or_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("tchiko.agent_engine.MEMORY_FILE", root / "agent_memory.json"),
                patch("tchiko.agent_engine.CHAT_DB_PATH", root / "chat_sessions.db"),
                patch("tchiko.agent_engine.HAS_ANTIGRAVITY_SDK", False),
            ):
                engine, _cfg = self._make_engine(root)
                engine._warm_agy = WarmAgySession(
                    popen_factory=lambda *_a, **_kw: (_ for _ in ()).throw(
                        AssertionError("empty prompt must not invoke agy")
                    )
                )
                try:
                    for blank in ("", "   ", "\n\t  "):
                        for live_flag in (True, False):
                            states: list[str] = []
                            replies: list[str] = []
                            done = threading.Event()
                            engine.process_prompt_async(
                                blank,
                                on_thought=lambda _t: None,
                                on_tool_call=lambda _n, _a: None,
                                on_token=lambda _tok: None,
                                on_complete=lambda txt: (replies.append(txt), done.set()),
                                on_state_change=states.append,
                                live_direct=live_flag,
                            )
                            self.assertTrue(done.wait(timeout=2.0))
                            self.assertEqual(states, ["idle"])
                            self.assertEqual(replies, [""])
                    self.assertEqual(engine.memory.get("history", []), [])
                    self.assertEqual(engine.sessions.get_messages(engine.active_session_id), [])
                finally:
                    engine.shutdown()

    def test_live_direct_cli_mode_includes_execution_directive_and_omits_pointer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("tchiko.agent_engine.MEMORY_FILE", root / "agent_memory.json"),
                patch("tchiko.agent_engine.CHAT_DB_PATH", root / "chat_sessions.db"),
                patch("tchiko.agent_engine.HAS_ANTIGRAVITY_SDK", False),
            ):
                engine, _cfg = self._make_engine(root)
                spawned: list[_FakeAgyProc] = []

                def _factory(cmd, **_kw):
                    proc = _FakeAgyProc(cmd, conv_id="cli-dir-conv", reply_prefix="CLI")
                    spawned.append(proc)
                    return proc

                engine._warm_agy = WarmAgySession(popen_factory=_factory)
                try:
                    reply_1, _ = self._run_async(engine, "check memory via command line", live_direct=True)
                    reply_2, _ = self._run_async(engine, "check disk via terminal", live_direct=True)
                    self.assertEqual(reply_1, "CLI-1")
                    self.assertEqual(reply_2, "CLI-2")
                    self.assertEqual(len(spawned), 1)

                    sent_1 = json.loads(spawned[0].stdin.written[0])["message"]["content"]
                    sent_2 = json.loads(spawned[0].stdin.written[1])["message"]["content"]
                    self.assertIn("[LIVE MODE FAST EXECUTION]", sent_1)
                    self.assertIn("[LIVE MODE EXECUTION DIRECTIVE]", sent_1)
                    self.assertNotIn("[LIVE DESKTOP POINTER]", sent_1)
                    self.assertIn("[LIVE MODE EXECUTION DIRECTIVE]", sent_2)

                    mouse_brief = engine._build_context_brief(
                        prompt_hint="click on settings using my mouse",
                        live_direct=True,
                    )
                    self.assertIn("[LIVE DESKTOP POINTER]", mouse_brief)
                    self.assertNotIn("[LIVE MODE EXECUTION DIRECTIVE]", mouse_brief)
                finally:
                    engine.shutdown()


if __name__ == "__main__":
    unittest.main()
