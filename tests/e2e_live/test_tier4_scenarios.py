"""Tier 4 — Real-World End-to-End Application Scenarios (10 tests: T4-01 .. T4-10).

Every test ID (`test_t4_XX_*`) maps 1:1 to `.agents/teamwork/spec_miner_e2e/e2e_spec.md`.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import pytest

from tchiko.config_manager import PROJECT_ROOT
from tchiko.live_telemetry import OutcomeTimer
from tchiko.system_tools import ToolResult


def _wait_until(pred, timeout: float = 4.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.01)
    return bool(pred())


def test_t4_01_hands_free_sysadmin_investigation_audio_to_warm_agy_under_5ms_silent(
    desktop_live_harness: Any,
    mock_stt_tts_server: Any,
    pcm_audio_factory: Any,
    fake_recorder_factory: Any,
) -> None:
    dh = desktop_live_harness
    dh.config.data["voice"]["stt_base_url"] = mock_stt_tts_server.base_url
    dh.config.data["voice"]["silence_cutoff_ms"] = 260
    mock_stt_tts_server.transcription_text = "check why docker failed and restart it"

    frames = (
        pcm_audio_factory.silence_frames(400)
        + pcm_audio_factory.voice_frames(450)
        + pcm_audio_factory.silence_frames(550)
    )
    proc = fake_recorder_factory(frames, linger_after_eof=True)

    dispatch_times_ms: List[float] = []
    orig_submit = dh.assistant_win.submit_inline_prompt

    def _timed_submit(prompt: str, from_voice: bool = False) -> None:
        t_s = time.perf_counter()
        orig_submit(prompt, from_voice)
        dispatch_times_ms.append((time.perf_counter() - t_s) * 1000.0)

    dh.assistant_win.submit_inline_prompt = _timed_submit
    with (
        patch("tchiko.voice_engine.shutil.which", side_effect=lambda n: "/usr/bin/pw-record" if n == "pw-record" else None),
        patch.object(dh.voice_engine, "_spawn_recorder", return_value=proc),
    ):
        dh.live_mode.start()
        assert dh.completion_event.wait(timeout=5.0)
        dh.live_mode.stop()

    assert dh.classify_calls == []
    assert dh.noca_calls == []
    assert mock_stt_tts_server.count("/v1/models") <= 1
    assert dh.acks == [] and dh.spoken == []
    assert len(dh.fake_agy.calls) == 1
    assert "[LIVE MODE FAST EXECUTION]" in dh.fake_agy.prompts[0]
    assert dispatch_times_ms and dispatch_times_ms[0] < 5.0


def test_t4_02_multi_turn_warm_session_sysadmin_workflow_with_explicit_brief(
    desktop_live_harness: Any,
) -> None:
    dh = desktop_live_harness
    dh.live_mode.start()
    dh.fake_agy.reply_builder = lambda idx, _p: f"Turn-{idx} completed: root disk 42%, ports 22 and 8000 open."

    # Turn 1: silent fast path
    dh.app._on_voice_transcript("check disk space on root", utterance_gen=1, session=dh.voice_engine._live_session)
    assert dh.completion_event.wait(timeout=3.0)
    assert dh.spoken == []

    # Turn 2: reuses same warm agy PID, silent
    dh.completion_event.clear()
    dh.app._on_voice_transcript("check listening ports", utterance_gen=2, session=dh.voice_engine._live_session)
    assert dh.completion_event.wait(timeout=3.0)
    assert dh.spoken == []
    assert len(dh.fake_agy.calls) == 1

    # Turn 3: explicit brief on demand -> spoken aloud on same warm conversation
    dh.completion_event.clear()
    with patch.object(dh.voice_engine, "generate_done_summary", return_value="Root disk is 42 percent and ports 22 and 8000 are listening."):
        dh.app._on_voice_transcript("give me a brief on what you found", utterance_gen=3, session=dh.voice_engine._live_session)
        assert dh.completion_event.wait(timeout=3.0)
        assert _wait_until(lambda: bool(dh.spoken), timeout=3.0)

    assert len(dh.fake_agy.calls) == 1
    assert len(dh.fake_agy.prompts) == 3
    assert "42 percent" in dh.spoken[-1]


def test_t4_03_destructive_voice_command_verbal_confirm_gate_cancel_and_confirm(
    desktop_live_harness: Any,
) -> None:
    dh = desktop_live_harness
    dh.live_mode.start()
    cmd = "delete the backup file in /tmp/old.tar.gz"

    # Sub-flow A: cancel
    dh.app._on_voice_transcript(cmd, utterance_gen=1, session=dh.voice_engine._live_session)
    assert dh.live_mode.upgrade.confirm.pending == cmd
    assert dh.fake_agy.prompts == []
    dh.app._on_voice_transcript("cancel", utterance_gen=2, session=dh.voice_engine._live_session)
    time.sleep(0.05)
    assert dh.live_mode.upgrade.confirm.pending is None
    assert dh.fake_agy.prompts == []

    # Sub-flow B: confirm
    dh.app._on_voice_transcript(cmd, utterance_gen=3, session=dh.voice_engine._live_session)
    assert dh.live_mode.upgrade.confirm.pending == cmd
    dh.app._on_voice_transcript("go ahead", utterance_gen=4, session=dh.voice_engine._live_session)
    assert dh.completion_event.wait(timeout=3.0)
    assert dh.live_mode.upgrade.confirm.pending is None
    assert len(dh.fake_agy.prompts) == 1


def test_t4_04_early_start_browser_launch_plus_barge_in_no_undo(desktop_live_harness: Any) -> None:
    dh = desktop_live_harness
    dh.live_mode.start()
    up = dh.live_mode.upgrade
    launched: List[List[str]] = []
    reticles: List[str] = []
    up.early._launcher = lambda argv: launched.append(argv) or SimpleNamespace(pid=0, terminate=lambda: None)
    up.early._on_reticle = reticles.append

    with patch("tchiko.desktop_agent.shutil.which", side_effect=lambda n: "/usr/bin/firefox" if n == "firefox" else None):
        gen = up.begin_utterance()
        up.on_partial_transcript("open firefox", generation=gen)
        assert launched == []
        up.on_partial_transcript("open firefox", generation=gen)
        assert len(launched) == 1
        assert reticles

    rec_id = up.record_outcome(
        voice_intent="open firefox",
        app_context="ubuntu_desktop",
        strategy="early_start",
        action_sequence=["launch"],
        timer=OutcomeTimer(),
        process_found=True,
    )
    seq_before = dh.engine.desktop_agent._cancel_seq
    dh.app._on_voice_transcript("no, undo", utterance_gen=gen + 1, session=dh.voice_engine._live_session)
    up.early.cancel_fired()

    assert dh.engine.desktop_agent._cancel_seq > seq_before
    assert any(r["id"] == rec_id and r["user_correction"] == 1 for r in up.telemetry.recent(limit=20))
    assert len(launched) == 1


def test_t4_05_visual_desktop_control_virtual_cursor_pointer_restore_and_stop(desktop_live_harness: Any) -> None:
    dh = desktop_live_harness
    dh.live_mode.start()

    with patch("tchiko.desktop_agent.get_screen_size", return_value=(1000, 1000)):
        with patch.object(
            dh.engine.desktop_agent,
            "run_goal",
            side_effect=lambda _g, *_a, **_k: (
                dh.engine.desktop_agent._controller.execute_action({"action": "click", "x": 750, "y": 520}),
                ToolResult(ok=True, title="Clicked Save", exit_code=0, output="Clicked Save"),
            )[1],
        ):
            dh.app._on_voice_transcript("click on Save using my mouse", utterance_gen=1, session=dh.voice_engine._live_session)
            assert _wait_until(lambda: bool(dh.pointer_restores), timeout=3.0)

    assert any(ev == "click" and abs(nx - 0.75) < 1e-4 and abs(ny - 0.52) < 1e-4 for ev, nx, ny, _ in dh.cursor_events)
    assert all(dur == 0.0 for _, _, dur in dh.fake_uinput.moves)
    assert dh.pointer_restores[-1] == (0.15, 0.25)
    assert dh.fake_agy.prompts == []

    seq_before = dh.engine.desktop_agent._cancel_seq
    dh.app._on_voice_transcript("stop desktop control", utterance_gen=2, session=dh.voice_engine._live_session)
    assert dh.engine.desktop_agent._cancel_seq > seq_before
    assert dh.fake_agy.prompts == []


def test_t4_06_rc_e2ee_live_voice_session_with_parity_and_barge_in(
    remote_live_harness: Any, mock_stt_tts_server: Any, pcm_audio_factory: Any
) -> None:
    rh = remote_live_harness
    dh = rh.desktop
    dh.config.data["voice"]["stt_base_url"] = mock_stt_tts_server.base_url
    mock_stt_tts_server.transcription_text = "check memory usage"
    wav_b64 = base64.b64encode(pcm_audio_factory.to_wav(pcm_audio_factory.voice_frames(180))).decode("ascii")

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())
        await cli.send_json({"type": "live_mode_toggle", "enabled": True})
        await cli.recv_until(lambda m: m.get("type") == "live_state" and m["live"]["active"] is True, timeout=3.0)

        await cli.send_json({"type": "live_voice_utterance", "utterance_id": "rc1", "wav_b64": wav_b64})
        tr = await cli.recv_until(lambda m: m.get("type") == "live_voice_transcript" and m.get("utterance_id") == "rc1", timeout=4.0)
        assert tr["text"] == "check memory usage"
        await cli.recv_until(lambda m: m.get("type") == "reply_complete", timeout=4.0)

        # Follow-up brief with barge-in interrupt
        dh.voice_engine.synthesize_wav = lambda _txt, _t=18: (time.sleep(0.06), b"RIFF" + b"\x00" * 64)[1]  # type: ignore[method-assign]
        with patch.object(dh.voice_engine, "generate_done_summary", return_value="Memory is 40 percent. Swap is empty. Cache is healthy."):
            await cli.send_json({"type": "live_voice_utterance", "utterance_id": "rc2", "client_transcript": "explain that in brief"})
            await cli.recv_until(lambda m: m.get("type") == "live_tts_chunk" and m.get("utterance_id") == "rc2", timeout=4.0)
            await cli.send_json({"type": "live_tts_interrupt"})
            await cli.recv_until(lambda m: m.get("type") == "live_tts_stop", timeout=3.0)
        await cli.close()

    asyncio.run(_run())
    assert dh.classify_calls == []
    assert dh.noca_calls == []


def test_t4_07_rc_screen_input_rbac_enforcement_and_virtual_cursor(
    remote_live_harness: Any,
) -> None:
    rh = remote_live_harness
    dh = rh.desktop
    project_yaml = PROJECT_ROOT / "antigravity.yaml"
    before_sha = hashlib.sha256(project_yaml.read_bytes()).hexdigest()

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())
        with patch("tchiko.desktop_agent.get_screen_size", return_value=(1000, 1000)):
            await cli.send_json({"type": "live_screen_input", "action": "click", "x": 500, "y": 300})
            ack = await cli.recv_until(lambda m: m.get("type") == "live_input_ack", timeout=3.0)
            assert ack["ok"] is True

        await cli.send_json(
            {"type": "update_config", "patch": {"permissions": {"capabilities": {"desktop_automation": False}}}}
        )
        await cli.recv_until(lambda m: m.get("type") == "config_updated", timeout=3.0)
        await cli.send_json({"type": "live_screen_input", "action": "click", "x": 500, "y": 300})
        ack_denied = await cli.recv_until(lambda m: m.get("type") == "live_input_ack" and m.get("ok") is False, timeout=3.0)
        assert ack_denied["ok"] is False
        await cli.close()

    asyncio.run(_run())
    assert any(ev == "click" and abs(nx - 0.5) < 1e-4 and abs(ny - 0.3) < 1e-4 for ev, nx, ny, _ in dh.cursor_events)
    assert hashlib.sha256(project_yaml.read_bytes()).hexdigest() == before_sha


def test_t4_08_opt_in_noca_toggle_and_clean_rollback_to_direct_fast_path(
    remote_live_harness: Any,
) -> None:
    rh = remote_live_harness
    dh = rh.desktop

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())

        # Default: direct fast path, 0 NOCA calls
        await cli.send_json({"type": "live_voice_utterance", "utterance_id": "d1", "client_transcript": "check nginx"})
        await cli.recv_until(lambda m: m.get("type") == "reply_complete", timeout=4.0)
        assert dh.noca_calls == []

        # Enable NOCA
        await cli.send_json({"type": "update_config", "patch": {"live_mode": {"command_path": "noca"}}})
        await cli.recv_until(lambda m: m.get("type") == "config_updated", timeout=3.0)
        with patch(
            "tchiko.noca_live.try_noca_live_command",
            return_value=SimpleNamespace(handled=True, output="NOCA nginx healthy", reason="done"),
        ) as spy_noca:
            await cli.send_json({"type": "live_voice_utterance", "utterance_id": "i1", "client_transcript": "stop talking"})
            await cli.recv_until(lambda m: m.get("type") == "live_tts_stop", timeout=3.0)
            assert spy_noca.call_count == 0

            await cli.send_json({"type": "live_voice_utterance", "utterance_id": "n1", "client_transcript": "check nginx"})
            done_n = await cli.recv_until(lambda m: m.get("type") == "reply_complete" and "NOCA" in m.get("text", ""), timeout=4.0)
            assert "NOCA nginx healthy" in done_n["text"]
            assert spy_noca.call_count == 1

        # Rollback to current -> direct fast path restored
        await cli.send_json({"type": "update_config", "patch": {"live_mode": {"command_path": "current"}}})
        await cli.recv_until(lambda m: m.get("type") == "config_updated", timeout=3.0)
        dh.noca_calls.clear()
        await cli.send_json({"type": "live_voice_utterance", "utterance_id": "d2", "client_transcript": "check nginx"})
        await cli.recv_until(lambda m: m.get("type") == "reply_complete" and "OK-" in m.get("text", ""), timeout=4.0)
        assert dh.noca_calls == []
        await cli.close()

    asyncio.run(_run())


def test_t4_09_live_mode_and_non_live_chat_coexistence_with_session_isolation(
    desktop_live_harness: Any,
) -> None:
    dh = desktop_live_harness
    dh.live_mode.start()

    for idx, cmd in enumerate(("check kernel logs", "check memory pressure"), start=1):
        dh.app._on_voice_transcript(cmd, utterance_gen=idx, session=dh.voice_engine._live_session)
        assert dh.completion_event.wait(timeout=3.0)
    assert len(dh.fake_agy.prompts) == 2

    dh.live_mode.stop()
    dh.config.data["learning"]["ask_before_ambiguous"] = True

    d1 = threading.Event()
    r1: List[str] = []
    dh.engine.process_prompt_async(
        "hey there",
        on_thought=lambda _t: None,
        on_tool_call=lambda _n, _a: None,
        on_token=lambda _t: None,
        on_complete=lambda txt: (r1.append(txt), d1.set()),
        on_state_change=lambda _s: None,
    )
    assert d1.wait(timeout=3.0)
    assert r1[0]

    d2 = threading.Event()
    clars: List[Any] = []
    dh.engine.process_prompt_async(
        "fix it",
        on_thought=lambda _t: None,
        on_tool_call=lambda _n, _a: None,
        on_token=lambda _t: None,
        on_complete=lambda _t: d2.set(),
        on_state_change=lambda _s: None,
        on_clarification_needed=clars.append,
    )
    assert d2.wait(timeout=3.0)
    assert len(clars) == 1
    assert dh.engine.memory.get("pending_task") is not None

    dh.engine.new_session("Fresh")
    assert dh.engine._warm_agy.is_alive is False
    assert dh.engine.memory["history"] == []


def test_t4_10_full_offline_benchmark_audit_and_antigravity_yaml_integrity(
    isolated_tchiko_env: Dict[str, Any],
) -> None:
    import main as main_mod

    project_yaml = PROJECT_ROOT / "antigravity.yaml"
    before_sha = hashlib.sha256(project_yaml.read_bytes()).hexdigest()

    bench = PROJECT_ROOT / "benchmarks" / "bench_live_mode_e2e.py"
    audit = PROJECT_ROOT / "docs" / "LIVE_MODE_LATENCY_AUDIT.md"
    assert bench.is_file()
    assert audit.is_file()

    proc = subprocess.run(
        [sys.executable, str(bench), "--json"],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["dispatch_p95_ms"] < 5.0
    assert data["classifier_calls"] == 0
    assert data["noca_probe_calls"] == 0
    assert data["warm_models_probes"] == 0

    with patch.object(sys, "argv", ["main.py", "--validate-config"]):
        assert main_mod.main() == 0

    assert hashlib.sha256(project_yaml.read_bytes()).hexdigest() == before_sha
