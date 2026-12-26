"""Tier 5 adversarial E2E regression tests for Desktop & RC Live Mode, guardrails, VirtualRedCursor, and isolation."""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

from tchiko.assistant_window import TchikoAssistantWindow
from tchiko.experiences import ExperienceRegistry
from tchiko.remote.service import RemoteControlService
from tchiko.virtual_cursor import VirtualRedCursor


def test_t5_early_start_diverging_final_transcript_cancels_process(desktop_live_harness: Any) -> None:
    dh = desktop_live_harness
    dh.live_mode.start()
    up = dh.live_mode.upgrade
    fake_proc = SimpleNamespace(pid=0, terminate=MagicMock())
    up.early._launcher = lambda _argv: fake_proc

    done_ev = threading.Event()
    dh.app.assistant_win.submit_live_prompt_off_gtk = (
        lambda p, **kw: (kw["on_response_done"](p, "OK", True), done_ev.set(), 1)[2]
    )
    with patch("tchiko.desktop_agent.shutil.which", side_effect=lambda n: "/usr/bin/firefox" if n == "firefox" else None):
        gen = up.begin_utterance()
        up.on_partial_transcript("open firefox", generation=gen)
        up.on_partial_transcript("open firefox", generation=gen)
        assert up.early._fired_plan is not None
        dh.app._on_voice_transcript(
            "open firefox and check why nginx failed",
            utterance_gen=gen,
            session=dh.voice_engine._live_session,
        )
        assert done_ev.wait(timeout=3.0)
    assert fake_proc.terminate.called is True


def test_t5_in_flight_early_start_diverging_final_transcript_cancels_process(desktop_live_harness: Any) -> None:
    dh = desktop_live_harness
    dh.live_mode.start()
    up = dh.live_mode.upgrade
    fake_proc = SimpleNamespace(pid=0, terminate=MagicMock())
    launcher_started = threading.Event()
    release_launcher = threading.Event()
    wait_entered = threading.Event()

    def _slow_launcher(_argv: Any) -> Any:
        launcher_started.set()
        assert release_launcher.wait(timeout=3.0)
        return fake_proc

    orig_wait = up.early.wait_for_runner

    def _wrapped_wait(timeout: float = 30.0) -> bool:
        wait_entered.set()
        return orig_wait(timeout=timeout)

    up.early._launcher = _slow_launcher
    up.early.wait_for_runner = _wrapped_wait  # type: ignore[method-assign]

    done_ev = threading.Event()
    dh.app.assistant_win.submit_live_prompt_off_gtk = (
        lambda p, **kw: (kw["on_response_done"](p, "OK", True), done_ev.set(), 1)[2]
    )
    with patch("tchiko.desktop_agent.shutil.which", side_effect=lambda n: "/usr/bin/firefox" if n == "firefox" else None):
        gen = up.begin_utterance()
        up.on_partial_transcript("open firefox", generation=gen)
        partial_thread = threading.Thread(
            target=up.on_partial_transcript,
            args=("open firefox",),
            kwargs={"generation": gen},
            daemon=True,
        )
        partial_thread.start()
        try:
            assert launcher_started.wait(timeout=2.0)
            assert up.early._in_flight_key
            assert up.early._proc is None
            dh.app._on_voice_transcript(
                "open firefox and check why nginx failed",
                utterance_gen=gen,
                session=dh.voice_engine._live_session,
            )
            assert wait_entered.wait(timeout=2.0)
        finally:
            release_launcher.set()
            partial_thread.join(timeout=2.0)
        assert done_ev.wait(timeout=3.0)
    assert fake_proc.terminate.called is True


def test_t5_rc_live_screen_input_blocked_by_kill_switch(remote_live_harness: Any) -> None:
    rh = remote_live_harness
    _c, kill, _up = rh.service._live_guardrails()
    kill.trip("hotkey")

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())
        await cli.send_json({"type": "live_screen_input", "action": "click", "x": 500, "y": 500})
        ack = await cli.recv_until(lambda m: m.get("type") == "live_input_ack", timeout=3.0)
        assert ack["ok"] is False
        assert "kill-switch" in ack["detail"].lower()
        await cli.close()

    try:
        asyncio.run(_run())
    finally:
        kill.reset()


def test_t5_rc_matched_desktop_bypasses_analyzer_when_direct_execute_disabled(remote_live_harness: Any) -> None:
    rh = remote_live_harness
    dh = rh.desktop
    analyzer_calls: List[str] = []
    orig_analyze = dh.engine.conversation.analyze
    dh.engine.conversation.analyze = (  # type: ignore[method-assign]
        lambda p, *a, **k: (analyzer_calls.append(p), orig_analyze(p, *a, **k))[1]
    )

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())
        with (
            patch(
                "tchiko.desktop_agent.shutil.which",
                side_effect=lambda n: f"/usr/bin/{n}" if n == "gnome-calculator" else None,
            ),
            patch("tchiko.desktop_agent.subprocess.Popen", return_value=MagicMock()),
        ):
            dh.config.data["live_mode"]["direct_execute"] = False
            cli.messages.clear()
            await cli.send_json({"type": "live_voice_utterance", "utterance_id": "m1", "client_transcript": "open calculator"})
            await cli.recv_until(lambda m: m.get("type") == "reply_complete", timeout=4.0)
            cli.messages.clear()
            await cli.send_json({"type": "live_voice_utterance", "utterance_id": "m2", "client_transcript": "scroll down"})
            await cli.recv_until(lambda m: m.get("type") == "reply_complete", timeout=4.0)

            dh.config.data["live_mode"]["command_path"] = "noca"
            cli.messages.clear()
            await cli.send_json({"type": "live_voice_utterance", "utterance_id": "m3", "client_transcript": "open calculator"})
            await cli.recv_until(lambda m: m.get("type") == "reply_complete", timeout=4.0)
        await cli.close()

    asyncio.run(_run())
    assert analyzer_calls == []
    assert dh.fake_agy.prompts == []


def test_t5_rc_utterance_gen_resets_across_live_mode_toggle(remote_live_harness: Any) -> None:
    rh = remote_live_harness
    dh = rh.desktop

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())
        cli.messages.clear()
        await cli.send_json(
            {"type": "live_voice_utterance", "utterance_id": "u1", "utterance_gen": 5, "client_transcript": "check cpu"}
        )
        await cli.recv_until(lambda m: m.get("type") == "reply_complete", timeout=4.0)
        cli.messages.clear()
        await cli.send_json({"type": "live_mode_toggle", "enabled": False})
        await cli.recv_until(lambda m: m.get("type") == "live_state" and m["live"]["active"] is False, timeout=3.0)
        cli.messages.clear()
        await cli.send_json({"type": "live_mode_toggle", "enabled": True})
        await cli.recv_until(lambda m: m.get("type") == "live_state" and m["live"]["active"] is True, timeout=3.0)
        cli.messages.clear()
        await cli.send_json(
            {"type": "live_voice_utterance", "utterance_id": "u2", "utterance_gen": 1, "client_transcript": "check ram"}
        )
        await cli.recv_until(lambda m: m.get("type") == "reply_complete", timeout=4.0)
        await cli.close()

    asyncio.run(_run())
    assert len(dh.fake_agy.prompts) == 2


def test_t5_virtual_red_cursor_ignores_or_sanitizes_nan_coords() -> None:
    vc = VirtualRedCursor(is_enabled=lambda: True)
    seen: List[tuple[Any, ...]] = []
    vc._schedule = lambda fn, *args: seen.append((fn.__name__, *args))  # type: ignore[method-assign]
    vc.handle_cursor_event("move", float("nan"), 0.5, "nan")
    vc.handle_cursor_event("reticle", float("inf"), 0.5, "inf")
    vc.handle_cursor_event("click", "bad-coord", 0.5, "str")  # type: ignore[arg-type]
    assert seen == []
    vc.handle_cursor_event("hide", float("nan"), float("nan"))
    assert len(seen) == 1 and seen[0][0] == "_hide_on_main"


def test_t5_isolated_tchiko_env_protects_experiences_and_rc_pair_store(isolated_tchiko_env: Dict[str, Any]) -> None:
    tmp_path: Path = isolated_tchiko_env["tmp_path"]
    reg = ExperienceRegistry(seed_starters=False)
    assert tmp_path in reg.experiences_dir.parents or reg.experiences_dir == tmp_path / "experiences"
    assert tmp_path in RemoteControlService.DEFAULT_PAIR_STORE_PATH.parents


def test_t5_standby_dispatch_pool_integrates_with_submit_live_prompt_off_gtk(desktop_live_harness: Any) -> None:
    """Exercise real _StandbyDispatchPool -> TchikoAssistantWindow.submit_live_prompt_off_gtk -> TchikoAgentEngine."""
    dh = desktop_live_harness
    dh.live_mode.start()

    done_lock = threading.Lock()
    done_results: List[tuple[str, str, bool]] = []
    two_done = threading.Event()
    idle_calls: List[str] = []

    class _HeadlessLiveWin:
        def __init__(self) -> None:
            self.engine = dh.engine
            self.on_response_token = None
            self._destroyed = False
            self._task_seq = 0
            self._task_seq_lock = threading.Lock()
            self._task_done_callbacks: Dict[int, Any] = {}
            self._task_tool_callbacks: Dict[int, Any] = {}
            self._live_submitted_tids: Dict[int, bool] = {}
            self._live_bound_tids: set[int] = set()
            self._aborted_live_tids: set[int] = set()
            self._active_tasks: Dict[int, Any] = {}

        def _get_task_seq_lock(self) -> threading.Lock:
            return self._task_seq_lock

        def _mark_live_submitted_tid_locked(self, tid: int) -> None:
            self._live_submitted_tids[tid] = True

        def _mark_live_bound_tid_locked(self, tid: int) -> None:
            self._live_bound_tids.add(tid)

        def record_live_log(self, tag: str, text: str) -> None:
            dh.logs.append((tag, text))

        def _attach_live_task_ui(self, tid: int, cmd: str, from_voice: bool, ts: str) -> bool:
            idle_calls.append(f"attach:{tid}:{cmd}")
            return False

        def _append_token(self, tid: int, tok: str) -> bool:
            return False

        def _on_thought_update(self, tid: int, thought: str) -> bool:
            return False

        def _on_tool_update(self, tid: int, name: str, args: str) -> bool:
            return False

        def _on_engine_state(self, tid: int, state: str) -> bool:
            return False

        def _prompt_inline_approval(self, cmd: str, yes: Any, no: Any) -> bool:
            return False

        def _on_clarification_needed(self, tid: int, payload: Any) -> bool:
            return False

        def _on_experience_event(self, tid: int, payload: Any) -> bool:
            return False

        def _on_phase_update(self, tid: int, phase: str, text: str) -> bool:
            return False

        def _on_response_complete(self, tid: int, full_text: str) -> bool:
            with self._task_seq_lock:
                cb = self._task_done_callbacks.pop(tid, None)
                self._task_tool_callbacks.pop(tid, None)
                self._live_submitted_tids.pop(tid, None)
            if cb is not None:
                cb("", full_text, True)
            with done_lock:
                done_results.append((str(tid), full_text, True))
                if len(done_results) >= 2:
                    two_done.set()
            return False

        def _cleanup_failed_live_task(self, tid: int) -> bool:
            with self._task_seq_lock:
                self._task_done_callbacks.pop(tid, None)
                self._task_tool_callbacks.pop(tid, None)
            return False

        def submit_live_prompt_off_gtk(self, prompt: str, **kwargs: Any) -> Any:
            return TchikoAssistantWindow.submit_live_prompt_off_gtk(self, prompt, **kwargs)  # type: ignore[arg-type]

    dh.app.assistant_win = _HeadlessLiveWin()

    with patch(
        "tchiko.assistant_window.GLib.idle_add",
        side_effect=lambda fn, *a: (fn(*a), 1)[1],
    ):
        # 1. Default silent direct-execute turn through _StandbyDispatchPool + submit_live_prompt_off_gtk
        dh.app._on_voice_transcript(
            "check systemd failed units",
            utterance_gen=dh.live_mode.upgrade.begin_utterance(),
            session=dh.voice_engine._live_session,
        )
        deadline = time.monotonic() + 3.0
        while len(done_results) < 1 and time.monotonic() < deadline:
            time.sleep(0.01)

        # 2. Explicit brief turn through _StandbyDispatchPool + submit_live_prompt_off_gtk
        dh.app._on_voice_transcript(
            "give me a brief on why nginx workers restarted today",
            utterance_gen=dh.live_mode.upgrade.begin_utterance(),
            session=dh.voice_engine._live_session,
        )
        assert two_done.wait(timeout=4.0)

    assert len(dh.fake_agy.prompts) == 2
    assert "[LIVE MODE FAST EXECUTION]" in dh.fake_agy.prompts[0]
    assert "why nginx workers restarted today" in dh.fake_agy.prompts[1]
    assert dh.classify_calls == []
    assert dh.noca_calls == []
    assert len(idle_calls) == 2
    assert dh.app.assistant_win._task_done_callbacks == {}
