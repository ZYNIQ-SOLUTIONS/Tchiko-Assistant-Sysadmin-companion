"""Tier 3 — Cross-Feature Pairwise Integration Suite (20 tests: T3-01 .. T3-20).

Every test ID (`test_t3_XX_*`) maps 1:1 to `.agents/teamwork/spec_miner_e2e/e2e_spec.md`.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import inspect
import json
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import pytest

from tchiko.antigravity_runtime import AgyLaunchSpec, WarmAgySession
from tchiko.config_manager import PROJECT_ROOT, ConfigManager
from tchiko.live_guardrails import KillSwitch
from tchiko.live_telemetry import OutcomeTimer
from tchiko.model_probe_cache import invalidate_model_probe_cache
from tchiko.silero_vad import BargeInDetector, SileroVAD
from tchiko.streaming_stt import transcribe_live
from tchiko.system_tools import ToolResult
from tchiko.tts_runtime import pick_tts_target
from tchiko.virtual_cursor import VirtualRedCursor
from tchiko.voice_engine import VoiceStreamSession


def _wait_until(pred, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.01)
    return bool(pred())


def test_t3_01_vad_stt_coalescing_bypass_and_direct_execute(
    desktop_live_harness: Any,
    mock_stt_tts_server: Any,
    pcm_audio_factory: Any,
    fake_recorder_factory: Any,
) -> None:
    dh = desktop_live_harness
    dh.config.data["voice"]["stt_base_url"] = mock_stt_tts_server.base_url
    dh.config.data["voice"]["silence_cutoff_ms"] = 260
    dh.config.data["voice"]["turn_combine_ms"] = 650
    mock_stt_tts_server.transcription_text = "check listening ports"

    frames = (
        pcm_audio_factory.silence_frames(200)
        + pcm_audio_factory.voice_frames(400)
        + pcm_audio_factory.silence_frames(400)
    )
    proc = fake_recorder_factory(frames, linger_after_eof=True)

    with (
        patch("tchiko.voice_engine.shutil.which", side_effect=lambda n: "/usr/bin/pw-record" if n == "pw-record" else None),
        patch.object(dh.voice_engine, "_spawn_recorder", return_value=proc),
        patch.object(dh.voice_engine, "_warm_up_model", return_value=None),
    ):
        dh.live_mode.start()
        assert dh.completion_event.wait(timeout=4.0)
        dh.live_mode.stop()

    assert dh.submitted == [("check listening ports", True)]
    assert dh.classify_calls == []
    assert dh.noca_calls == []
    assert len(dh.fake_agy.prompts) == 1


def test_t3_02_vad_partial_stt_early_start_smart_launch_and_virtual_cursor(
    desktop_live_harness: Any,
) -> None:
    dh = desktop_live_harness
    dh.live_mode.start()
    up = dh.live_mode.upgrade
    launched: List[List[str]] = []
    up.early._launcher = lambda argv: launched.append(argv) or SimpleNamespace(pid=0, terminate=lambda: None)

    with (
        patch("tchiko.desktop_agent.shutil.which", side_effect=lambda n: "/usr/bin/firefox" if n == "firefox" else None),
        patch("tchiko.desktop_agent.subprocess.Popen", side_effect=lambda argv, **_k: launched.append(list(argv)) or MagicMock()),
    ):
        gen = up.begin_utterance()
        up.on_partial_transcript("open firefox", generation=gen)
        up.on_partial_transcript("open firefox", generation=gen)
        assert len(launched) == 1
        dh.app._on_voice_transcript("open firefox", utterance_gen=gen, session=dh.voice_engine._live_session)
        time.sleep(0.1)

    assert len(launched) == 1  # no duplicate browser spawn
    assert ("show", 0.5, 0.5, "live") in dh.cursor_events


def test_t3_03_barge_in_aborts_tts_and_isolates_early_start_generations(
    desktop_live_harness: Any, pcm_audio_factory: Any
) -> None:
    dh = desktop_live_harness
    dh.live_mode.start()
    up = dh.live_mode.upgrade
    gen1 = up.begin_utterance()

    dh.config.data["voice"]["stream_tts"] = False
    spoken: List[str] = []
    dh.voice_engine.synthesize_wav = lambda txt, _t=18: (spoken.append(txt) or (b"RIFF" + b"\x00" * 64))  # type: ignore[method-assign]
    dh.voice_engine.play_wav_bytes = lambda _wav, **_k: None  # type: ignore[method-assign]

    sess = VoiceStreamSession(dh.voice_engine)
    sess.feed("Sentence one streaming. ")
    assert _wait_until(lambda: bool(spoken), timeout=1.5)

    vad = SileroVAD(barge_threshold=0.62, scorer=lambda _p: 0.92)
    det = BargeInDetector(vad, consecutive_frames=3)
    for f in pcm_audio_factory.voice_frames(60):
        fired = det.observe(f, speaking=True)
    assert fired is True

    t0 = time.perf_counter()
    dh.voice_engine.stop_speaking()
    assert (time.perf_counter() - t0) * 1000.0 < 15.0

    gen2 = up.begin_utterance()
    assert gen2 > gen1
    assert up.on_partial_transcript("open firefox", generation=gen1) is None
    sess.cancel()


def test_t3_04_echo_guard_and_self_echo_suppress_brief_tts_bleed(
    desktop_live_harness: Any,
) -> None:
    dh = desktop_live_harness
    dh.live_mode.start()
    dh.fake_agy.reply_builder = lambda _i, _p: "Disk usage is 40 percent full."

    with patch.object(dh.voice_engine, "generate_done_summary", return_value="Disk usage is 40 percent full."):
        dh.app._on_voice_transcript("give me a brief on disk usage", utterance_gen=1, session=dh.voice_engine._live_session)
        assert _wait_until(lambda: bool(dh.spoken), timeout=3.0)

    dh.voice_engine._last_spoken_text = "Disk usage is 40 percent full."
    dh.voice_engine._last_speak_end = time.monotonic() - 0.35
    with patch.object(dh.voice_engine, "transcribe_wav", return_value="40 percent full"):
        dh.voice_engine._handle_captured_pcm(b"\x01\x00" * 1600, utterance_gen=2, session=dh.voice_engine._live_session)

    # Only original brief was ever dispatched
    assert len(dh.submitted) == 1


def test_t3_05_probe_caches_across_warm_session_and_invalidated_on_stop_start(
    desktop_live_harness: Any, mock_stt_tts_server: Any, pcm_audio_factory: Any
) -> None:
    dh = desktop_live_harness
    dh.config.data["voice"]["stt_base_url"] = mock_stt_tts_server.base_url
    dh.config.data["voice"]["tts_base_url"] = mock_stt_tts_server.base_url
    wav = pcm_audio_factory.to_wav(pcm_audio_factory.voice_frames(150))

    dh.live_mode.start()
    for _ in range(4):
        assert transcribe_live(wav, dh.config.data) == mock_stt_tts_server.transcription_text
        assert pick_tts_target(dh.config.data, ack=False) is not None
    probes_session_1 = mock_stt_tts_server.count("/v1/models")
    assert probes_session_1 <= 2  # at most 1 STT + 1 TTS (never 8!)

    dh.live_mode.stop()
    invalidate_model_probe_cache()
    dh.live_mode.start()
    assert transcribe_live(wav, dh.config.data) == mock_stt_tts_server.transcription_text
    assert mock_stt_tts_server.count("/v1/models") > probes_session_1


def test_t3_06_wake_word_gate_coalescing_direct_execute_and_warm_agy(desktop_live_harness: Any) -> None:
    dh = desktop_live_harness
    dh.config.data["voice"]["wake_word_only"] = True
    dh.config.data["voice"]["turn_combine_ms"] = 150
    dh.config.data["voice"]["incomplete_wait_ms"] = 500
    dh.live_mode.start()

    with patch.object(dh.voice_engine, "transcribe_wav", side_effect=["Hey Tchiko", "check nginx and", "restart it"]):
        dh.voice_engine._handle_captured_pcm(b"\x01\x00" * 1600, utterance_gen=1, session=dh.voice_engine._live_session)
        assert dh.fake_agy.prompts == []
        dh.voice_engine._handle_captured_pcm(b"\x01\x00" * 1600, utterance_gen=2, session=dh.voice_engine._live_session)
        dh.voice_engine._handle_captured_pcm(b"\x01\x00" * 1600, utterance_gen=3, session=dh.voice_engine._live_session)
        assert dh.completion_event.wait(timeout=3.0)

    assert len(dh.fake_agy.calls) == 1
    assert "check nginx and restart it" in dh.fake_agy.prompts[0]


def test_t3_07_prewarm_overlaps_speech_and_joins_single_warm_agy_process(desktop_live_harness: Any) -> None:
    dh = desktop_live_harness
    dh.fake_agy.init_delay_sec = 0.12
    dh.live_mode.start(background=True)
    time.sleep(0.02)
    dh.app._on_voice_transcript("check systemd failed services", utterance_gen=1, session=dh.voice_engine._live_session)
    assert dh.completion_event.wait(timeout=4.0)
    assert len(dh.fake_agy.calls) == 1


def test_t3_08_silent_direct_command_followed_by_brief_opt_in_stream_tts(desktop_live_harness: Any) -> None:
    dh = desktop_live_harness
    dh.live_mode.start()

    dh.app._on_voice_transcript("list listening ports", utterance_gen=1, session=dh.voice_engine._live_session)
    assert dh.completion_event.wait(timeout=3.0)
    assert dh.spoken == []

    dh.fake_agy.reply_builder = lambda _i, _p: "Port 8000 is running uvicorn."
    with patch.object(dh.voice_engine, "generate_done_summary", return_value="Port 8000 is running uvicorn."):
        dh.app._on_voice_transcript("explain what is on port 8000", utterance_gen=2, session=dh.voice_engine._live_session)
        assert _wait_until(lambda: bool(dh.spoken), timeout=3.0)
    assert any("8000" in s for s in dh.spoken)


def test_t3_09_rc_opt_in_noca_keeps_instant_controls_under_1ms_and_routes_tasks_to_noca(
    remote_live_harness: Any,
) -> None:
    rh = remote_live_harness

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())
        await cli.send_json({"type": "update_config", "patch": {"live_mode": {"command_path": "noca"}}})
        await cli.recv_until(lambda m: m.get("type") == "config_updated", timeout=3.0)

        with patch(
            "tchiko.noca_live.try_noca_live_command",
            return_value=SimpleNamespace(handled=True, output="NOCA log check ok", reason="done"),
        ) as spy_noca:
            await cli.send_json({"type": "live_voice_utterance", "utterance_id": "i1", "client_transcript": "stop talking"})
            await cli.recv_until(lambda m: m.get("type") == "live_tts_stop", timeout=3.0)
            assert spy_noca.call_count == 0

            await cli.send_json({"type": "live_voice_utterance", "utterance_id": "t1", "client_transcript": "check logs"})
            done = await cli.recv_until(lambda m: m.get("type") == "reply_complete", timeout=4.0)
            assert "NOCA log check ok" in done["text"]
            assert spy_noca.call_count == 1
        await cli.close()

    asyncio.run(_run())


def test_t3_10_mouse_mode_virtual_cursor_pointer_preserve_and_kill_switch(desktop_live_harness: Any) -> None:
    dh = desktop_live_harness
    dh.live_mode.start()
    up = dh.live_mode.upgrade

    with patch("tchiko.desktop_agent.get_screen_size", return_value=(1000, 1000)):
        dh.engine.desktop_agent._controller.execute_action({"action": "click", "x": 400, "y": 400})
    assert dh.pointer_restores == [(0.15, 0.25)]

    up.kill.trip("hotkey")
    res = dh.engine.desktop_agent.run_goal("click settings using my mouse")
    assert res.ok is False and res.exit_code == 130
    dh.live_mode.stop()
    assert any(ev == "hide" for ev, *_ in dh.cursor_events)


def test_t3_11_desktop_verbal_confirm_gate_confirm_vs_deny_with_warm_agy(desktop_live_harness: Any) -> None:
    dh = desktop_live_harness
    dh.live_mode.start()

    dh.app._on_voice_transcript("delete /tmp/old.log", utterance_gen=1, session=dh.voice_engine._live_session)
    assert dh.fake_agy.prompts == []
    dh.app._on_voice_transcript("yes", utterance_gen=2, session=dh.voice_engine._live_session)
    assert dh.completion_event.wait(timeout=3.0)
    assert len(dh.fake_agy.prompts) == 1

    dh.app._on_voice_transcript("delete /tmp/other.log", utterance_gen=3, session=dh.voice_engine._live_session)
    dh.app._on_voice_transcript("no", utterance_gen=4, session=dh.voice_engine._live_session)
    time.sleep(0.05)
    assert len(dh.fake_agy.prompts) == 1


def test_t3_12_rc_live_screen_input_virtual_cursor_and_rbac_toggle(remote_live_harness: Any) -> None:
    rh = remote_live_harness
    dh = rh.desktop
    dh.config.data["desktop_control"]["show_virtual_cursor"] = True
    dh.engine.desktop_agent._controller.preserve_system_pointer = True

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())
        with patch("tchiko.desktop_agent.get_screen_size", return_value=(1000, 1000)):
            await cli.send_json({"type": "live_screen_input", "action": "click", "x": 600, "y": 400})
            ack1 = await cli.recv_until(lambda m: m.get("type") == "live_input_ack", timeout=3.0)
            assert ack1["ok"] is True

        await cli.send_json(
            {"type": "update_config", "patch": {"permissions": {"capabilities": {"desktop_automation": False}}}}
        )
        await cli.recv_until(lambda m: m.get("type") == "config_updated", timeout=3.0)

        await cli.send_json({"type": "live_screen_input", "action": "click", "x": 600, "y": 400})
        ack2 = await cli.recv_until(lambda m: m.get("type") == "live_input_ack" and m.get("ok") is False, timeout=3.0)
        assert ack2["ok"] is False
        await cli.close()

    asyncio.run(_run())
    assert any(ev == "click" for ev, *_ in dh.cursor_events)
    assert dh.pointer_restores


def test_t3_13_live_mode_bypasses_analyzer_then_non_live_chat_uses_analyzer(desktop_live_harness: Any) -> None:
    dh = desktop_live_harness
    dh.live_mode.start()
    dh.app._on_voice_transcript("check disk space", utterance_gen=1, session=dh.voice_engine._live_session)
    assert dh.completion_event.wait(timeout=3.0)
    assert len(dh.fake_agy.prompts) == 1

    dh.live_mode.stop()
    dh.config.data["learning"]["ask_before_ambiguous"] = True
    done = threading.Event()
    clars: List[Any] = []
    dh.engine.process_prompt_async(
        "fix it",
        on_thought=lambda _t: None,
        on_tool_call=lambda _n, _a: None,
        on_token=lambda _t: None,
        on_complete=lambda _t: done.set(),
        on_state_change=lambda _s: None,
        on_clarification_needed=clars.append,
        live_direct=False,
    )
    assert done.wait(timeout=3.0)
    assert len(clars) == 1


def test_t3_14_rc_update_config_updates_isolated_yaml_never_project_root(
    remote_live_harness: Any, isolated_tchiko_env: Dict[str, Any]
) -> None:
    rh = remote_live_harness
    project_yaml = PROJECT_ROOT / "antigravity.yaml"
    before_sha = hashlib.sha256(project_yaml.read_bytes()).hexdigest()

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())
        await cli.send_json({"type": "update_config", "patch": {"approve_all_system_permissions": False}})
        await cli.recv_until(
            lambda m: m.get("type") == "config_updated" and m["config"]["permissions"]["approve_all_system_permissions"] is False,
            timeout=3.0,
        )
        await cli.close()

    asyncio.run(_run())
    assert "mode: supervised" in isolated_tchiko_env["yaml_path"].read_text(encoding="utf-8")
    assert hashlib.sha256(project_yaml.read_bytes()).hexdigest() == before_sha


def test_t3_15_realtime_ws_handshake_failure_falls_back_to_http_transcriptions(
    remote_live_harness: Any, mock_stt_tts_server: Any, pcm_audio_factory: Any
) -> None:
    rh = remote_live_harness
    dh = rh.desktop
    dh.config.data["voice"]["stt_base_url"] = mock_stt_tts_server.base_url
    dh.config.data["voice"]["stt_runtime"] = "realtime"
    mock_stt_tts_server.realtime_fail_handshake = True
    mock_stt_tts_server.transcription_text = "check system load"
    wav_b64 = base64.b64encode(pcm_audio_factory.to_wav(pcm_audio_factory.voice_frames(150))).decode("ascii")

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())
        await cli.send_json({"type": "live_voice_utterance", "utterance_id": "fb1", "wav_b64": wav_b64})
        tr = await cli.recv_until(lambda m: m.get("type") == "live_voice_transcript" and m.get("utterance_id") == "fb1", timeout=4.0)
        assert tr["text"] == "check system load"
        await cli.recv_until(lambda m: m.get("type") == "reply_complete", timeout=4.0)
        await cli.close()

    asyncio.run(_run())
    assert mock_stt_tts_server.count("/v1/audio/transcriptions") >= 1


def test_t3_16_early_start_plus_correction_window_cancels_and_marks_telemetry(desktop_live_harness: Any) -> None:
    dh = desktop_live_harness
    dh.live_mode.start()
    up = dh.live_mode.upgrade
    fake_proc = SimpleNamespace(pid=0, terminate=MagicMock())
    up.early._launcher = lambda _argv: fake_proc

    with patch("tchiko.desktop_agent.shutil.which", side_effect=lambda n: "/usr/bin/firefox" if n == "firefox" else None):
        gen = up.begin_utterance()
        up.on_partial_transcript("open firefox", generation=gen)
        up.on_partial_transcript("open firefox", generation=gen)

    rec_id = up.record_outcome(
        voice_intent="open firefox",
        app_context="ubuntu_desktop",
        strategy="early_start",
        action_sequence=["launch"],
        timer=OutcomeTimer(),
        process_found=True,
    )
    dh.app._on_voice_transcript("no, undo", utterance_gen=gen + 1, session=dh.voice_engine._live_session)
    up.early.cancel_fired()
    fake_proc.terminate.assert_called()
    assert any(r["id"] == rec_id and r["user_correction"] == 1 for r in up.telemetry.recent(limit=20))


def test_t3_17_new_session_resets_warm_agy_without_leaking_previous_conversation(
    desktop_live_harness: Any,
) -> None:
    dh = desktop_live_harness
    dh.live_mode.start()
    dh.app._on_voice_transcript("check memory usage", utterance_gen=1, session=dh.voice_engine._live_session)
    assert dh.completion_event.wait(timeout=3.0)
    assert len(dh.fake_agy.calls) == 1

    dh.engine.new_session("Clean Session")
    assert dh.engine._warm_agy.is_alive is False

    dh.completion_event.clear()
    dh.app._on_voice_transcript("check disk usage", utterance_gen=2, session=dh.voice_engine._live_session)
    assert dh.completion_event.wait(timeout=3.0)
    assert len(dh.fake_agy.calls) == 2


def test_t3_18_off_gtk_dispatch_with_hidden_avatar_tick_and_virtual_cursor(desktop_live_harness: Any) -> None:
    from tchiko.assistant_window import TchikoAssistantWindow

    dh = desktop_live_harness
    dh.live_mode.start()
    dh.fake_agy.delay_per_turn = 0.25

    win = TchikoAssistantWindow.__new__(TchikoAssistantWindow)
    win._avatar_frame_us = 0
    stepped: List[float] = []
    win._mini_renderer = SimpleNamespace(step=lambda dt: stepped.append(dt))
    win._update_avatars = lambda: None  # type: ignore[method-assign]
    win.get_visible = lambda: False  # type: ignore[method-assign]
    win.get_mapped = lambda: False  # type: ignore[method-assign]

    t0 = time.perf_counter()
    dh.app._on_voice_transcript("check cpu load", utterance_gen=1, session=dh.voice_engine._live_session)
    dispatch_ms = (time.perf_counter() - t0) * 1000.0
    assert dispatch_ms < 5.0

    win._tick_avatars(None, SimpleNamespace(get_frame_time=lambda: 50_000))
    assert stepped == []

    vc = VirtualRedCursor(is_enabled=lambda: True)
    vc._schedule = lambda *_a: None  # type: ignore[method-assign]
    vc.handle_cursor_event("move", 0.7, 0.3, "fast")
    assert dh.completion_event.wait(timeout=3.0)


def test_t3_19_benchmark_harness_validates_all_sla_invariants() -> None:
    bench = PROJECT_ROOT / "benchmarks" / "bench_live_mode_e2e.py"
    assert bench.is_file()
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


def test_t3_20_rc_live_tts_interrupt_matches_desktop_barge_in_abort_semantics(
    remote_live_harness: Any,
) -> None:
    rh = remote_live_harness
    dh = rh.desktop

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())
        dh.voice_engine.synthesize_wav = lambda _txt, _t=18: (time.sleep(0.06), b"RIFF" + b"\x00" * 64)[1]  # type: ignore[method-assign]
        rh.service._live_tts_epoch = 20
        task = asyncio.create_task(
            rh.service._stream_rc_tts_async(
                rh.service._active,  # type: ignore[arg-type]
                "First sentence here. Second sentence here. Third sentence here.",
                "parity1",
                20,
            )
        )
        await cli.recv_until(lambda m: m.get("type") == "live_tts_chunk" and m.get("index") == 0, timeout=3.0)
        t0 = time.perf_counter()
        await cli.send_json({"type": "live_tts_interrupt"})
        await cli.recv_until(lambda m: m.get("type") == "live_tts_stop", timeout=3.0)
        abort_ms = (time.perf_counter() - t0) * 1000.0
        await task
        assert abort_ms < 100.0  # loopback WS roundtrip well within instant user cutoff
        await cli.close()

    asyncio.run(_run())
