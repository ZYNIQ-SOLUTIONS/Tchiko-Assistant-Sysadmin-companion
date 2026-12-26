"""Tier 1 — Opaque-Box Feature Coverage Suite (96 tests: 6 per Feature F1–F16).

Every test ID (`test_t1_fXX_YY_*`) maps 1:1 to `.agents/teamwork/spec_miner_e2e/e2e_spec.md`.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import inspect
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch

import pytest

from tchiko.antigravity_runtime import (
    AgyLaunchSpec,
    WarmAgySession,
    WarmSdkAgent,
    resolve_cli_effort,
    resolve_thinking_level,
)
from tchiko.config_manager import DEFAULT_SETTINGS, PROJECT_ROOT, ConfigManager
from tchiko.desktop_agent import (
    DesktopInputController,
    DesktopVisionAgent,
    try_smart_app_or_url_launch,
    unpack_gdk_pointer_xy,
)
from tchiko.early_start import EarlyStartController, classify_early_start
from tchiko.gemini_speech import (
    gemini_speech_enabled,
    is_gemini_speech_in_backoff,
    reset_gemini_speech_backoff,
    transcribe_wav as gemini_transcribe_wav,
)
from tchiko.live_config import (
    apply_voice_enabled,
    should_speak_live_action,
    should_use_virtual_red_cursor,
    silent_actions_enabled,
    want_live_runtime,
)
from tchiko.live_guardrails import KillSwitch, VerbalConfirmGate, guard_action
from tchiko.live_mode import LiveModeController, detect_execution_mode
from tchiko.live_upgrade import LiveUpgradeRuntime
from tchiko.live_verify import CorrectionWindow
from tchiko.model_probe_cache import (
    get_cached_models,
    invalidate_model_probe_cache,
    is_probe_in_backoff,
    store_probe_failure,
)
from tchiko.noca_live import invalidate_noca_probe_cache, noca_experiment_enabled, probe_noca_runtime
from tchiko.silero_vad import BargeInDetector, SileroVAD
from tchiko.streaming_stt import (
    probe_models,
    should_probe_partial,
    transcribe_live,
    transcribe_realtime,
)
from tchiko.system_tools import LinuxSystemToolkit, ToolResult
from tchiko.tts_runtime import pick_tts_target, synthesize_clone_wav
from tchiko.virtual_cursor import VirtualRedCursor
from tchiko.voice_engine import (
    TchikoVoiceEngine,
    VoiceStreamSession,
    compute_pcm16_rms,
    is_stt_hallucination,
    matched_live_desktop_command,
    normalize_transcript,
    prepare_speech_text,
    trim_pcm16_silence,
)


def _wait_until(pred, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.01)
    return bool(pred())


# ═════════════════════════════════════════════════════════════════════════════
# F1 — Hands-Free Mic Capture & Adaptive VAD (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t1_f01_01_speech_onset_and_pre_speech_ring_buffer(
    isolated_tchiko_env: Dict[str, Any],
    pcm_audio_factory: Any,
    fake_recorder_factory: Any,
    mock_stt_tts_server: Any,
) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.data["voice"]["stt_base_url"] = mock_stt_tts_server.base_url
    cfg.data["voice"]["silence_cutoff_ms"] = 300
    mock_stt_tts_server.transcription_text = "check system uptime"

    states: List[str] = []
    transcripts: List[str] = []
    onset_calls: List[bool] = []

    ve = TchikoVoiceEngine(
        cfg,
        on_transcript=lambda txt, *_a: transcripts.append(txt),
        on_voice_state=lambda st, _d: states.append(st),
    )
    ve.on_speech_onset = lambda: onset_calls.append(True)

    frames = (
        pcm_audio_factory.silence_frames(400)
        + pcm_audio_factory.voice_frames(500)
        + pcm_audio_factory.silence_frames(600)
    )
    proc = fake_recorder_factory(frames, linger_after_eof=True)

    with (
        patch("tchiko.voice_engine.shutil.which", side_effect=lambda n: "/usr/bin/pw-record" if n == "pw-record" else None),
        patch.object(ve, "_spawn_recorder", return_value=proc),
        patch.object(ve, "_warm_up_model", return_value=None),
    ):
        assert ve.start_live() is True
        assert _wait_until(lambda: bool(transcripts), timeout=4.0)
        ve.stop_live()

    assert "listening" in states
    assert "hearing" in states
    assert "transcribing" in states
    assert len(onset_calls) >= 1
    assert transcripts == ["check system uptime"]
    assert mock_stt_tts_server.count("/v1/audio/transcriptions") >= 1


def test_t1_f01_02_silero_onnx_single_thread_non_spinning_init(tmp_path: Path) -> None:
    fake_onnx = tmp_path / "silero_vad.onnx"
    fake_onnx.write_bytes(b"fake-onnx-model")

    created_opts: List[Any] = []

    class _FakeSessionOpts:
        def __init__(self) -> None:
            self.intra_op_num_threads = 0
            self.inter_op_num_threads = 0
            self.entries: Dict[str, str] = {}
            created_opts.append(self)

        def add_session_config_entry(self, k: str, v: str) -> None:
            self.entries[k] = v

    class _FakeOrt:
        SessionOptions = _FakeSessionOpts

        @staticmethod
        def InferenceSession(_path: str, sess_options: Any = None, providers: Any = None) -> Any:
            return SimpleNamespace(get_inputs=lambda: [], run=lambda *_: [[0.8]])

    with patch.dict(sys.modules, {"onnxruntime": _FakeOrt}):
        vad = SileroVAD(onnx_path=fake_onnx)

    assert vad.backend == "silero-onnx"
    assert len(created_opts) == 1
    assert created_opts[0].intra_op_num_threads == 1
    assert created_opts[0].inter_op_num_threads == 1
    assert created_opts[0].entries.get("session.intra_op.allow_spinning") == "0"


def test_t1_f01_03_adaptive_silence_cutoff_scales_with_duration(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.data["voice"]["silence_cutoff_ms"] = 520
    ve = TchikoVoiceEngine(cfg)

    short_chunks = ve._adaptive_silence_chunks(30)   # 600ms speech
    med_chunks = ve._adaptive_silence_chunks(125)    # 2500ms speech
    long_chunks = ve._adaptive_silence_chunks(250)   # 5000ms speech

    assert short_chunks * ve.CHUNK_MS <= 520
    assert med_chunks == int(520 / ve.CHUNK_MS)
    assert long_chunks > med_chunks
    assert long_chunks * ve.CHUNK_MS <= 1800


def test_t1_f01_04_silero_end_of_turn_accelerates_cutoff() -> None:
    vad = SileroVAD(min_silence_ms=360, scorer=lambda _pcm: 0.9)
    assert vad.end_of_turn(200) is False
    assert vad.end_of_turn(360) is True
    assert vad.end_of_turn(380) is True


def test_t1_f01_05_recorder_fallback_pw_record_to_arecord(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    ve = TchikoVoiceEngine(cfg)
    spawned_cmds: List[List[str]] = []

    fake_proc = SimpleNamespace(stdout=None, poll=lambda: 0, terminate=lambda: None, kill=lambda: None, wait=lambda timeout=None: 0)

    def _fake_popen(argv, **_kwargs):
        spawned_cmds.append(list(argv))
        return fake_proc

    with (
        patch("tchiko.voice_engine.shutil.which", side_effect=lambda n: "/usr/bin/arecord" if n == "arecord" else None),
        patch("tchiko.voice_engine.subprocess.Popen", side_effect=_fake_popen),
    ):
        proc = ve._spawn_recorder()

    assert proc is fake_proc
    assert len(spawned_cmds) == 1
    assert spawned_cmds[0][0] == "arecord"
    assert "-f" in spawned_cmds[0] and "S16_LE" in spawned_cmds[0]


def test_t1_f01_06_silence_trimming_preserves_margin(pcm_audio_factory: Any) -> None:
    pcm = b"".join(
        pcm_audio_factory.silence_frames(1000)
        + pcm_audio_factory.voice_frames(400)
        + pcm_audio_factory.silence_frames(1000)
    )
    trimmed = trim_pcm16_silence(pcm, sample_rate=16000, threshold=220.0, pad_ms=120)
    assert len(trimmed) < len(pcm) * 0.5
    # 400ms speech + 2 * 120ms padding = ~640ms (~20480 bytes)
    assert len(trimmed) >= int(16000 * 2 * 0.40)


# ═════════════════════════════════════════════════════════════════════════════
# F2 — Barge-In & Self-Echo Suppression (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t1_f02_01_barge_in_detector_fires_after_consecutive_frames(pcm_audio_factory: Any) -> None:
    vad = SileroVAD(barge_threshold=0.62, scorer=lambda _p: 0.85)
    det = BargeInDetector(vad, consecutive_frames=3)
    frame = pcm_audio_factory.voice_frames(20)[0]

    assert det.observe(frame, speaking=True) is False
    assert det.observe(frame, speaking=True) is False
    assert det.observe(frame, speaking=True) is True
    assert det._hits == 0


def test_t1_f02_02_stop_speaking_halts_playback_under_15ms(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    ve = TchikoVoiceEngine(cfg)
    aborted: List[bool] = []
    closed_http: List[bool] = []
    ve._active_player = SimpleNamespace(abort=lambda: aborted.append(True))  # type: ignore[assignment]
    ve._active_http_conn = SimpleNamespace(close=lambda: closed_http.append(True))  # type: ignore[assignment]
    ve._is_speaking = True
    ve._playback_rms = 3200.0
    epoch_before = ve._speak_epoch

    t0 = time.perf_counter()
    ve.stop_speaking()
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert ve._speak_epoch == epoch_before + 1
    assert ve.is_speaking is False
    assert ve._playback_rms == 0.0
    assert aborted == [True]
    assert closed_http == [True]
    assert elapsed_ms < 15.0


def test_t1_f02_03_live_listen_loop_triggers_barge_in_during_tts(
    isolated_tchiko_env: Dict[str, Any],
    pcm_audio_factory: Any,
    fake_recorder_factory: Any,
    mock_stt_tts_server: Any,
) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.data["voice"]["barge_in"] = True
    cfg.data["voice"]["stt_base_url"] = mock_stt_tts_server.base_url
    cfg.data["voice"]["silence_cutoff_ms"] = 260
    cfg.data["voice"]["turn_combine_ms"] = 120
    mock_stt_tts_server.transcription_text = "stop right there"

    states: List[Tuple[str, str]] = []
    transcripts: List[str] = []
    ve = TchikoVoiceEngine(
        cfg,
        on_transcript=lambda txt, *_a: transcripts.append(txt),
        on_voice_state=lambda s, d: states.append((s, d)),
    )
    ve._is_speaking = True
    ve._silero = SileroVAD(
        barge_threshold=0.62,
        scorer=lambda p: 0.90 if compute_pcm16_rms(p) > 500 else 0.05,
    )
    ve._barge_detector = BargeInDetector(ve._silero, consecutive_frames=3)

    frames = pcm_audio_factory.voice_frames(360) + pcm_audio_factory.silence_frames(400)
    proc = fake_recorder_factory(frames, linger_after_eof=True)

    with (
        patch("tchiko.voice_engine.shutil.which", side_effect=lambda n: "/usr/bin/pw-record" if n == "pw-record" else None),
        patch.object(ve, "_spawn_recorder", return_value=proc),
        patch.object(ve, "_warm_up_model", return_value=None),
    ):
        assert ve.start_live() is True
        assert _wait_until(lambda: bool(transcripts), timeout=4.0)
        ve.stop_live()

    assert any(s == "hearing" and "interrupted" in d.lower() for s, d in states)
    assert transcripts == ["stop right there"]


def test_t1_f02_04_post_speak_echo_guard_suppresses_immediate_bleed(
    isolated_tchiko_env: Dict[str, Any],
    pcm_audio_factory: Any,
    fake_recorder_factory: Any,
    mock_stt_tts_server: Any,
) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.data["voice"]["echo_guard_ms"] = 280
    cfg.data["voice"]["stt_base_url"] = mock_stt_tts_server.base_url
    cfg.data["voice"]["silence_cutoff_ms"] = 260
    mock_stt_tts_server.transcription_text = "open terminal"

    transcripts: List[str] = []
    ve = TchikoVoiceEngine(cfg, on_transcript=lambda txt, *_a: transcripts.append(txt))
    ve._last_speak_end = time.monotonic()

    # First 100ms loud voice (5 frames * 25ms = 125ms) discarded by 280ms echo guard;
    # 300ms silence advances wall clock past 280ms before the real utterance arrives.
    frames = (
        pcm_audio_factory.voice_frames(100)
        + pcm_audio_factory.silence_frames(300)
        + pcm_audio_factory.voice_frames(360)
        + pcm_audio_factory.silence_frames(400)
    )
    proc = fake_recorder_factory(frames, linger_after_eof=True, chunk_delay=0.025)
    with (
        patch("tchiko.voice_engine.shutil.which", side_effect=lambda n: "/usr/bin/pw-record" if n == "pw-record" else None),
        patch.object(ve, "_spawn_recorder", return_value=proc),
        patch.object(ve, "_warm_up_model", return_value=None),
    ):
        ve.start_live()
        assert _wait_until(lambda: bool(transcripts), timeout=4.0)
        ve.stop_live()

    assert transcripts == ["open terminal"]


def test_t1_f02_05_self_echo_drops_short_transcript_matching_tts_tail(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    delivered: List[str] = []
    ve = TchikoVoiceEngine(cfg, on_transcript=lambda txt, *_a: delivered.append(txt))
    ve._active = True
    ve._last_spoken_text = "I checked your disk usage and it is forty percent full."
    ve._last_speak_end = time.monotonic() - 0.5

    with patch.object(ve, "transcribe_wav", return_value="forty percent full"):
        ve._handle_captured_pcm(b"\x01\x00" * 1600, utterance_gen=1, session=0)

    assert delivered == []


def test_t1_f02_06_barge_in_disabled_does_not_interrupt_playback(
    isolated_tchiko_env: Dict[str, Any],
    pcm_audio_factory: Any,
    fake_recorder_factory: Any,
) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.data["voice"]["barge_in"] = False
    ve = TchikoVoiceEngine(cfg)
    ve._is_speaking = True
    ve._silero = SileroVAD(barge_threshold=0.5, scorer=lambda _p: 0.99)
    ve._barge_detector = BargeInDetector(ve._silero, consecutive_frames=2)

    stop_calls: List[bool] = []
    orig_stop = ve.stop_speaking

    def _spy_stop() -> None:
        stop_calls.append(True)
        orig_stop()

    ve.stop_speaking = _spy_stop  # type: ignore[method-assign]

    frames = pcm_audio_factory.voice_frames(200)
    proc = fake_recorder_factory(frames, linger_after_eof=True)
    with (
        patch("tchiko.voice_engine.shutil.which", side_effect=lambda n: "/usr/bin/pw-record" if n == "pw-record" else None),
        patch.object(ve, "_spawn_recorder", return_value=proc),
        patch.object(ve, "_warm_up_model", return_value=None),
    ):
        ve.start_live()
        time.sleep(0.18)
        assert stop_calls == []
        ve.stop_live()


# ═════════════════════════════════════════════════════════════════════════════
# F3 — Streaming & Fallback STT Pipeline (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t1_f03_01_sherpa_onnx_takes_priority_with_zero_http_calls(
    tmp_path: Path, mock_stt_tts_server: Any, pcm_audio_factory: Any
) -> None:
    model_dir = tmp_path / "sherpa_model"
    model_dir.mkdir()
    fake_sherpa = SimpleNamespace(transcribe_wav_bytes=lambda _wav, _dir: "check disk space")
    cfg = {
        "voice": {
            "sherpa_model_dir": str(model_dir),
            "stt_base_url": mock_stt_tts_server.base_url,
        }
    }
    wav = pcm_audio_factory.to_wav(pcm_audio_factory.voice_frames(200))
    with patch.dict(sys.modules, {"sherpa_onnx": fake_sherpa}):
        text = transcribe_live(wav, cfg)

    assert text == "check disk space"
    assert mock_stt_tts_server.count("/v1/models") == 0
    assert mock_stt_tts_server.count("/v1/audio/transcriptions") == 0


def test_t1_f03_02_vllm_audio_transcriptions_sends_prefix_caching(
    mock_stt_tts_server: Any, pcm_audio_factory: Any
) -> None:
    mock_stt_tts_server.transcription_text = "restart nginx service"
    cfg = {
        "voice": {
            "stt_base_url": mock_stt_tts_server.base_url,
            "stt_runtime": "transcriptions",
            "stt_model": "ibm-granite/granite-speech-5.0-470m-turboctc",
        }
    }
    wav = pcm_audio_factory.to_wav(pcm_audio_factory.voice_frames(200))
    text = transcribe_live(wav, cfg)

    assert text == "restart nginx service"
    posts = mock_stt_tts_server.matching("/v1/audio/transcriptions")
    assert len(posts) == 1
    fields = posts[0]["meta"]["fields"]
    assert fields.get("enable_prefix_caching") == "true"
    assert fields.get("model") == "ibm-granite/granite-speech-5.0-470m-turboctc"


def test_t1_f03_03_realtime_ws_emits_partials_and_returns_on_completed(
    mock_stt_tts_server: Any, pcm_audio_factory: Any
) -> None:
    mock_stt_tts_server.realtime_partials = ["open", "open fire"]
    mock_stt_tts_server.realtime_final = "open firefox"
    partials: List[str] = []
    wav = pcm_audio_factory.to_wav(pcm_audio_factory.voice_frames(200))

    t0 = time.monotonic()
    final = transcribe_realtime(
        wav,
        base_url=mock_stt_tts_server.base_url,
        model="ibm-granite/granite-speech-5.0-470m-turboctc",
        on_partial=partials.append,
        timeout=5.0,
    )
    elapsed = time.monotonic() - t0

    assert partials == ["open", "open fire"]
    assert final == "open firefox"
    assert elapsed < 1.5


def test_t1_f03_04_warm_session_probe_cache_avoids_redundant_models_calls(
    mock_stt_tts_server: Any, pcm_audio_factory: Any
) -> None:
    cfg = {
        "voice": {
            "stt_base_url": mock_stt_tts_server.base_url,
            "stt_runtime": "transcriptions",
        }
    }
    wav = pcm_audio_factory.to_wav(pcm_audio_factory.voice_frames(200))
    for _ in range(5):
        assert transcribe_live(wav, cfg) == mock_stt_tts_server.transcription_text

    assert mock_stt_tts_server.count("/v1/models") == 1
    assert mock_stt_tts_server.count("/v1/audio/transcriptions") == 5


def test_t1_f03_05_targeted_probe_backoff_skips_dead_endpoint_fast(
    mock_stt_tts_server: Any, pcm_audio_factory: Any
) -> None:
    dead_url = "http://127.0.0.1:18998"
    live_url = mock_stt_tts_server.base_url
    cfg = {"voice": {"stt_base_url": dead_url, "speaches_url": live_url}}

    assert probe_models(dead_url, cfg, timeout=0.2) == []
    assert is_probe_in_backoff("stt", dead_url) is True

    wav = pcm_audio_factory.to_wav(pcm_audio_factory.voice_frames(150))
    t0 = time.perf_counter()
    txt = transcribe_live(wav, cfg)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert txt == mock_stt_tts_server.transcription_text
    assert is_probe_in_backoff("stt", dead_url) is True
    assert get_cached_models("stt", live_url) is not None
    assert elapsed_ms < 250.0


def test_t1_f03_06_gemini_speech_off_by_default_and_degrades_cleanly_without_key(
    monkeypatch: pytest.MonkeyPatch, pcm_audio_factory: Any
) -> None:
    assert gemini_speech_enabled() is False
    monkeypatch.setenv("TCHIKO_LIVE_GEMINI_SPEECH", "1")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    wav = pcm_audio_factory.to_wav(pcm_audio_factory.voice_frames(100))

    with patch("tchiko.gemini_speech.urllib.request.urlopen") as mock_open:
        assert gemini_transcribe_wav(wav) is None
        mock_open.assert_not_called()

    reset_gemini_speech_backoff()
    assert is_gemini_speech_in_backoff() is False


# ═════════════════════════════════════════════════════════════════════════════
# F4 — Mid-Utterance Partial STT & Early-Start (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t1_f04_01_should_probe_partial_cadence() -> None:
    assert should_probe_partial(400, 0, 400) is False
    assert should_probe_partial(520, 1, 100) is True
    assert should_probe_partial(1000, 0, 479) is False
    assert should_probe_partial(1000, 0, 480) is True


def test_t1_f04_02_early_start_requires_two_agreeing_partials() -> None:
    launched: List[List[str]] = []
    reticles: List[str] = []
    ctrl = EarlyStartController(
        launcher=lambda argv: launched.append(argv) or SimpleNamespace(pid=1234, terminate=lambda: None),
        on_reticle=reticles.append,
    )
    with patch("tchiko.desktop_agent.shutil.which", side_effect=lambda n: f"/usr/bin/{n}" if "firefox" in n else None):
        first = ctrl.consider("open firefox")
        assert first is None
        assert launched == []
        second = ctrl.consider("open firefox")
        assert second is not None
        assert len(launched) == 1
        assert "firefox" in launched[0][0]
        assert len(reticles) == 1


def test_t1_f04_03_early_start_covers_matching_final_skips_duplicate_launch() -> None:
    launched: List[List[str]] = []
    ctrl = EarlyStartController(
        launcher=lambda argv: launched.append(argv) or SimpleNamespace(pid=1235, terminate=lambda: None)
    )
    with patch("tchiko.desktop_agent.shutil.which", side_effect=lambda n: f"/usr/bin/{n}" if "firefox" in n else None):
        ctrl.consider("open firefox")
        ctrl.consider("open firefox")
        assert ctrl.covers("open firefox") is True
        assert ctrl.consider("open firefox") is None
        assert len(launched) == 1


def test_t1_f04_04_non_matching_final_cancels_fired_early_start() -> None:
    procs: List[Any] = []

    def _launch(argv: List[str]) -> Any:
        p = SimpleNamespace(pid=0, terminate=MagicMock())
        procs.append((argv, p))
        return p

    ctrl = EarlyStartController(launcher=_launch)
    with patch("tchiko.desktop_agent.shutil.which", side_effect=lambda n: f"/usr/bin/{n}"):
        ctrl.consider("open firefox")
        ctrl.consider("open firefox")
        assert ctrl.covers("open calculator") is False
        ctrl.cancel_fired()
        procs[0][1].terminate.assert_called_once()


def test_t1_f04_05_destructive_partials_never_early_start() -> None:
    launched: List[List[str]] = []
    actions: List[str] = []
    ctrl = EarlyStartController(
        launcher=lambda argv: launched.append(argv) or MagicMock(),
        action_runner=lambda g: actions.append(g),
    )
    for phrase in ("rm -rf /tmp/foo", "sudo reboot"):
        assert classify_early_start(phrase) is None
        assert ctrl.consider(phrase) is None
        assert ctrl.consider(phrase) is None
    assert launched == []
    assert actions == []


def test_t1_f04_06_early_start_disabled_or_no_rbac_blocks_partials(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.set_all_permissions(True)
    cfg.data["live_mode"]["early_start"] = False

    rt = LiveUpgradeRuntime(cfg, telemetry_path=isolated_tchiko_env["tmp_path"] / "t.jsonl")
    rt.start()
    try:
        assert rt.on_partial_transcript("open firefox") is None
        assert rt.on_partial_transcript("open firefox") is None

        cfg.data["live_mode"]["early_start"] = True
        cfg.data["permissions"]["approve_all_system_permissions"] = False
        cfg.data["permissions"]["capabilities"]["desktop_automation"] = False
        assert rt.on_partial_transcript("open firefox") is None
        assert rt.on_partial_transcript("open firefox") is None
    finally:
        rt.stop()


# ═════════════════════════════════════════════════════════════════════════════
# F5 — Wake-Word & Utterance Turn Coalescing (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t1_f05_01_bare_wake_phrase_stays_awake_without_firing_command(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.data["voice"]["wake_word_only"] = True
    delivered: List[str] = []
    states: List[Tuple[str, str]] = []
    ve = TchikoVoiceEngine(
        cfg,
        on_transcript=lambda txt, *_a: delivered.append(txt),
        on_voice_state=lambda s, d: states.append((s, d)),
    )
    ve._active = True

    with patch.object(ve, "transcribe_wav", side_effect=["Hey Tchiko", "check disk space"]):
        ve._handle_captured_pcm(b"\x01\x00" * 1600, utterance_gen=1, session=0)
        assert delivered == []
        assert ve._awake_until > time.monotonic()
        assert any(s == "hearing" and "command" in d.lower() for s, d in states)

        ve._handle_captured_pcm(b"\x01\x00" * 1600, utterance_gen=2, session=0)
        assert _wait_until(lambda: bool(delivered), timeout=1.5)
        assert delivered == ["check disk space"]


def test_t1_f05_02_wake_word_only_drops_expired_speech_without_wake_word(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.data["voice"]["wake_word_only"] = True
    delivered: List[str] = []
    ve = TchikoVoiceEngine(cfg, on_transcript=lambda txt, *_a: delivered.append(txt))
    ve._active = True
    ve._awake_until = time.monotonic() - 10.0

    with patch.object(ve, "transcribe_wav", return_value="check disk space"):
        ve._handle_captured_pcm(b"\x01\x00" * 1600, utterance_gen=1, session=0)

    time.sleep(0.05)
    assert delivered == []


def test_t1_f05_03_complete_actionable_transcript_bypasses_coalescer_grace(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.data["voice"]["turn_combine_ms"] = 650
    delivered: List[str] = []
    ve = TchikoVoiceEngine(cfg, on_transcript=lambda txt, *_a: delivered.append(txt))
    ve._active = True
    if hasattr(ve, "set_direct_execute_mode"):
        ve.set_direct_execute_mode(True)

    t0 = time.perf_counter()
    with patch.object(ve, "transcribe_wav", return_value="check my disk space"):
        ve._handle_captured_pcm(b"\x01\x00" * 1600, utterance_gen=1, session=0)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert delivered == ["check my disk space"]
    assert elapsed_ms < 50.0


def test_t1_f05_04_incomplete_trailing_clause_waits_and_merges(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.data["voice"]["turn_combine_ms"] = 180
    cfg.data["voice"]["incomplete_wait_ms"] = 600
    delivered: List[str] = []
    ve = TchikoVoiceEngine(cfg, on_transcript=lambda txt, *_a: delivered.append(txt))
    ve._active = True

    with patch.object(ve, "transcribe_wav", side_effect=["open firefox and", "go to github"]):
        ve._handle_captured_pcm(b"\x01\x00" * 1600, utterance_gen=1, session=0)
        assert delivered == []
        time.sleep(0.15)
        ve._handle_captured_pcm(b"\x01\x00" * 1600, utterance_gen=2, session=0)
        assert _wait_until(lambda: bool(delivered), timeout=1.5)

    assert delivered == ["open firefox and go to github"]


def test_t1_f05_05_phonetic_wake_word_normalization() -> None:
    assert normalize_transcript("Hey Chico, check port 8000") == "check port 8000"
    assert normalize_transcript("Hey Tiko, list docker containers") == "list docker containers"


def test_t1_f05_06_stt_hallucination_filter_rejects_noise() -> None:
    for noise in ("[BLANK_AUDIO]", "(silence)", "Thank you.", "Subtitles by XYZ"):
        assert is_stt_hallucination(noise) is True


# ═════════════════════════════════════════════════════════════════════════════
# F6 — Streaming PCM TTS & Probe Caching (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t1_f06_01_voice_stream_session_speaks_sentence_1_immediately_and_skips_code_blocks(
    isolated_tchiko_env: Dict[str, Any],
) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.data["voice"]["stream_tts"] = False
    ve = TchikoVoiceEngine(cfg)
    spoken: List[str] = []
    ve.synthesize_wav = lambda txt, _t=18: (spoken.append(txt) or (b"RIFF" + b"\x00" * 64))  # type: ignore[method-assign]
    ve.play_wav_bytes = lambda _wav, **_k: None  # type: ignore[method-assign]

    sess = VoiceStreamSession(ve)
    sess.feed("Checking your disk now. ")
    assert _wait_until(lambda: len(spoken) == 1, timeout=1.5)
    assert "Checking your disk now." in spoken[0]

    sess.feed("```bash\nrm -rf /tmp/bad\n```\n<bash>ls</bash>\nEverything looks healthy.")
    assert sess.finish() is True
    assert _wait_until(lambda: any("Everything looks healthy" in s for s in spoken), timeout=2.0)
    joined = " ".join(spoken)
    assert "Everything looks healthy" in joined
    assert "rm -rf" not in joined


def test_t1_f06_02_prepare_speech_text_normalizes_markdown_urls_paths_and_units() -> None:
    raw = "### Status\n- **CPU:** `12 ms` on `/var/log/syslog` -> 16 GB RAM https://example.com"
    clean = prepare_speech_text(raw)
    assert "###" not in clean
    assert "**" not in clean
    assert "https://example.com" not in clean
    assert "syslog" in clean and "/var/log/" not in clean
    assert "12 milliseconds" in clean
    assert "16 gigabytes" in clean


def test_t1_f06_03_tts_runtime_caches_probes_and_respects_backoff(mock_stt_tts_server: Any) -> None:
    dead_url = "http://127.0.0.1:18997"
    cfg = {"voice": {"tts_base_url": dead_url, "vllm_tts_base_url": mock_stt_tts_server.base_url}}
    for _ in range(5):
        target = pick_tts_target(cfg, ack=False)
        assert target is not None
        assert target[0] == mock_stt_tts_server.base_url

    # Must NOT re-probe /v1/models on every warm turn (<= 1 call per session)
    assert mock_stt_tts_server.count("/v1/models") == 1


def test_t1_f06_04_synthesize_clone_wav_sends_prompt_wav_and_reference_audio(
    tmp_path: Path, mock_stt_tts_server: Any
) -> None:
    sample = tmp_path / "voice_sample.wav"
    sample.write_bytes(b"RIFF" + b"\x00" * 64)
    cfg = {
        "voice": {
            "tts_base_url": mock_stt_tts_server.base_url,
            "clone_sample_wav": str(sample),
        }
    }
    wav = synthesize_clone_wav("Hello there", cfg)
    assert wav is not None and wav[:4] == b"RIFF"
    posts = mock_stt_tts_server.matching("/v1/audio/speech")
    assert len(posts) == 1
    payload = posts[0]["meta"]["json"]
    assert payload["prompt_wav"] == str(sample)
    assert payload["reference_audio"] == str(sample)


def test_t1_f06_05_tts_runtime_ack_vs_normal_model_selection(mock_stt_tts_server: Any) -> None:
    cfg = {"voice": {"tts_base_url": mock_stt_tts_server.base_url}}
    ack_target = pick_tts_target(cfg, ack=True)
    main_target = pick_tts_target(cfg, ack=False)
    assert ack_target is not None and "Kokoro-82M" in ack_target[1]
    assert main_target is not None and "CosyVoice3" in main_target[1]


def test_t1_f06_06_voice_stream_session_cancel_aborts_worker_immediately(
    isolated_tchiko_env: Dict[str, Any],
) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.data["voice"]["stream_tts"] = False
    ve = TchikoVoiceEngine(cfg)
    spoken: List[str] = []
    started = threading.Event()
    release = threading.Event()

    def _slow_synth(txt: str, _t: int = 18) -> bytes:
        spoken.append(txt)
        started.set()
        release.wait(1.0)
        return b"RIFF" + b"\x00" * 64

    ve.synthesize_wav = _slow_synth  # type: ignore[method-assign]
    ve.play_wav_bytes = lambda _wav, **_k: None  # type: ignore[method-assign]

    sess = VoiceStreamSession(ve)
    sess.feed("Sentence one. ")
    assert started.wait(timeout=1.5)
    sess.cancel()
    release.set()
    sess.feed("Sentence two should be ignored. ")
    time.sleep(0.05)

    assert spoken == ["Sentence one."]
    assert sess.spoken_any is True


# ═════════════════════════════════════════════════════════════════════════════
# F7 — Persistent Warm Antigravity Execution (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t1_f07_01_warm_agy_reuses_single_process_across_turns(fake_agy_factory: Any) -> None:
    sess = WarmAgySession(popen_factory=fake_agy_factory)
    spec = AgyLaunchSpec(agy_bin="/fake/agy", cwd="/tmp", skip_permissions=True, effort="low")
    briefs: List[bool] = []
    try:
        for idx in range(3):
            out, err, _em = sess.try_run_turn(
                spec=spec,
                prompt_builder=lambda briefed, i=idx: (briefs.append(briefed) or f"turn-{i}"),
                on_init=lambda _cid: None,
                on_event=lambda _ev: None,
            )
            assert (out, err) == ("done", "")
        assert len(fake_agy_factory.calls) == 1
        assert briefs == [False, True, True]
    finally:
        sess.shutdown()


def test_t1_f07_02_prewarm_followed_immediately_by_turn_does_not_duplicate_or_fail_busy(
    fake_agy_factory: Any,
) -> None:
    fake_agy_factory.init_delay_sec = 0.15
    sess = WarmAgySession(popen_factory=fake_agy_factory)
    spec = AgyLaunchSpec(agy_bin="/fake/agy", cwd="/tmp", skip_permissions=True, effort="low")
    try:
        assert sess.prewarm_async(spec) is True
        time.sleep(0.015)
        out, err, _em = sess.try_run_turn(
            spec=spec,
            prompt_builder=lambda _b: "check uptime",
            on_init=lambda _cid: None,
            on_event=lambda _ev: None,
        )
        assert (out, err) == ("done", "")
        assert len(fake_agy_factory.calls) == 1
    finally:
        sess.shutdown()


def test_t1_f07_03_agy_launch_spec_emits_required_stream_json_flags(
    isolated_tchiko_env: Dict[str, Any],
) -> None:
    from tchiko.agent_engine import TchikoAgentEngine

    fake_bin = isolated_tchiko_env["tmp_path"] / "agy"
    fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_bin.chmod(0o755)
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.set_all_permissions(True)
    cfg.data["live_mode"]["enabled"] = True
    cfg.data["agent"]["live_thinking_level"] = "low"
    engine = TchikoAgentEngine(cfg, LinuxSystemToolkit(cfg))
    engine.agy_bin = str(fake_bin)
    try:
        spec = engine._build_agy_launch_spec()
        assert spec is not None
        cmd = spec.to_cmd()
        assert "--input-format" in cmd and cmd[cmd.index("--input-format") + 1] == "stream-json"
        assert "--output-format" in cmd and cmd[cmd.index("--output-format") + 1] == "stream-json"
        assert "--disable-slash-commands" in cmd
        assert "--effort" in cmd and cmd[cmd.index("--effort") + 1] == "low"
        assert "--dangerously-skip-permissions" in cmd
    finally:
        engine.shutdown()


def test_t1_f07_04_unsupported_effort_minimal_auto_downgrades_to_low(fake_agy_factory: Any) -> None:
    fake_agy_factory.reject_effort = "minimal"
    sess = WarmAgySession(popen_factory=fake_agy_factory)
    spec = AgyLaunchSpec(agy_bin="/fake/agy", cwd="/tmp", skip_permissions=True, effort="minimal")
    try:
        out, err, _ = sess.try_run_turn(
            spec=spec,
            prompt_builder=lambda _b: "hi",
            on_init=lambda _cid: None,
            on_event=lambda _ev: None,
        )
        assert (out, err) == ("done", "")
        assert len(fake_agy_factory.calls) == 2
        idx = fake_agy_factory.calls[1].index("--effort")
        assert fake_agy_factory.calls[1][idx + 1] == "low"
    finally:
        sess.shutdown()


def test_t1_f07_05_resolve_thinking_level_and_cli_effort() -> None:
    cfg = {"agent": {"thinking_level": "high", "live_thinking_level": "low"}}
    assert resolve_thinking_level(cfg, live_mode=True) == "low"
    assert resolve_thinking_level(cfg, live_mode=False) == "high"
    assert resolve_cli_effort("minimal") == "low"


def test_t1_f07_06_warm_sdk_agent_reuses_and_rebuilds_on_fingerprint_change() -> None:
    created: List[int] = []

    class _FakeResp:
        def __init__(self, text: str) -> None:
            self._text = text

        def __aiter__(self):
            async def _g():
                yield self._text

            return _g()

    class _FakeAgentCM:
        def __init__(self, idx: int) -> None:
            self.idx = idx

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return None

        async def chat(self, prompt: str):
            return _FakeResp(f"a{self.idx}:{prompt}")

    warm = WarmSdkAgent(agent_factory=lambda _c: (created.append(len(created) + 1) or _FakeAgentCM(len(created))))
    try:
        r1 = warm.try_run_turn(
            fingerprint=("s1", "/tmp/a", True, True, "low", "", "auto"),
            sdk_config=object(),
            prompt="one",
            on_thought=lambda _t: None,
            on_tool_call=lambda _n, _a: None,
            on_token_raw=lambda _t: None,
            on_state_change=lambda _s: None,
        )
        r2 = warm.try_run_turn(
            fingerprint=("s1", "/tmp/a", True, True, "low", "", "auto"),
            sdk_config=object(),
            prompt="two",
            on_thought=lambda _t: None,
            on_tool_call=lambda _n, _a: None,
            on_token_raw=lambda _t: None,
            on_state_change=lambda _s: None,
        )
        r3 = warm.try_run_turn(
            fingerprint=("s1", "/tmp/b", True, True, "low", "", "auto"),
            sdk_config=object(),
            prompt="three",
            on_thought=lambda _t: None,
            on_tool_call=lambda _n, _a: None,
            on_token_raw=lambda _t: None,
            on_state_change=lambda _s: None,
        )
        assert r1[1] == "a1:one" and r2[1] == "a1:two" and r3[1] == "a2:three"
        assert created == [1, 2]
    finally:
        warm.shutdown()


# ═════════════════════════════════════════════════════════════════════════════
# F8 — Live Mode Direct-Execute Agent Path (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t1_f08_01_live_direct_bypasses_conversation_analyzer(desktop_live_harness: Any) -> None:
    engine = desktop_live_harness.engine
    engine.config.data["learning"]["ask_before_ambiguous"] = True
    done = threading.Event()
    clarifications: List[Any] = []
    replies: List[str] = []

    with patch.object(engine.conversation, "analyze", side_effect=AssertionError("must bypass ConversationAnalyzer")):
        sig = inspect.signature(engine.process_prompt_async)
        assert "live_direct" in sig.parameters
        engine.process_prompt_async(
            "check that service",
            on_thought=lambda _t: None,
            on_tool_call=lambda _n, _a: None,
            on_token=lambda _tok: None,
            on_complete=lambda txt: (replies.append(txt), done.set()),
            on_state_change=lambda _s: None,
            on_clarification_needed=clarifications.append,
            live_direct=True,
        )
        assert done.wait(timeout=3.0)

    assert clarifications == []
    assert replies and len(desktop_live_harness.fake_agy.prompts) == 1


def test_t1_f08_02_should_use_direct_live_fast_path_defaults_true(isolated_tchiko_env: Dict[str, Any]) -> None:
    from tchiko.live_config import should_use_direct_live_fast_path

    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    assert should_use_direct_live_fast_path(cfg.data, "restart nginx and check logs") is True


def test_t1_f08_03_wants_live_brief_or_followup_opts_out_of_fast_path(
    isolated_tchiko_env: Dict[str, Any],
) -> None:
    from tchiko.live_config import (
        is_live_casual_talk,
        should_use_direct_live_fast_path,
        wants_live_brief_or_followup,
    )

    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    for phrase in ("give me a brief on nginx", "explain what happened", "status update", "follow up"):
        assert wants_live_brief_or_followup(phrase) is True, phrase
        assert should_use_direct_live_fast_path(cfg.data, phrase) is False, phrase

    for cmd in ("restart nginx and check logs", "check disk usage"):
        assert wants_live_brief_or_followup(cmd) is False, cmd
        assert is_live_casual_talk(cmd) is False, cmd
        assert should_use_direct_live_fast_path(cfg.data, cmd) is True, cmd

    for casual in ("let's chat", "talk to me"):
        assert wants_live_brief_or_followup(casual) is False, casual
        assert is_live_casual_talk(casual) is True, casual
        assert should_use_direct_live_fast_path(cfg.data, casual) is False, casual


def test_t1_f08_04_live_direct_turn1_prompt_is_lean_with_silent_and_pointer_directives(
    desktop_live_harness: Any,
) -> None:
    engine = desktop_live_harness.engine
    done = threading.Event()
    sig = inspect.signature(engine.process_prompt_async)
    assert "live_direct" in sig.parameters

    engine.process_prompt_async(
        "check systemd failed units",
        on_thought=lambda _t: None,
        on_tool_call=lambda _n, _a: None,
        on_token=lambda _tok: None,
        on_complete=lambda _txt: done.set(),
        on_state_change=lambda _s: None,
        live_direct=True,
    )
    assert done.wait(timeout=3.0)
    sent_prompt = desktop_live_harness.fake_agy.prompts[0]
    assert "[LIVE MODE FAST EXECUTION]" in sent_prompt
    assert "[LIVE DESKTOP POINTER]" in sent_prompt
    assert "<tchiko_response" not in sent_prompt


def test_t1_f08_05_live_direct_false_preserves_casual_chat_behavior(desktop_live_harness: Any) -> None:
    engine = desktop_live_harness.engine
    done = threading.Event()
    replies: List[str] = []

    with patch.object(engine.conversation, "analyze", wraps=engine.conversation.analyze) as spy_analyze:
        engine.process_prompt_async(
            "hi",
            on_thought=lambda _t: None,
            on_tool_call=lambda _n, _a: None,
            on_token=lambda _tok: None,
            on_complete=lambda txt: (replies.append(txt), done.set()),
            on_state_change=lambda _s: None,
        )
        assert done.wait(timeout=3.0)
        assert spy_analyze.call_count == 1
    assert replies
    assert len(desktop_live_harness.fake_agy.calls) == 0


def test_t1_f08_06_live_direct_respects_cli_vs_mouse_execution_mode(desktop_live_harness: Any) -> None:
    engine = desktop_live_harness.engine
    sig = inspect.signature(engine.process_prompt_async)
    assert "live_direct" in sig.parameters

    done_cli = threading.Event()
    engine.process_prompt_async(
        "check memory via command line",
        on_thought=lambda _t: None,
        on_tool_call=lambda _n, _a: None,
        on_token=lambda _tok: None,
        on_complete=lambda _t: done_cli.set(),
        on_state_change=lambda _s: None,
        live_direct=True,
    )
    assert done_cli.wait(timeout=3.0)
    assert "[LIVE MODE EXECUTION DIRECTIVE]" in desktop_live_harness.fake_agy.prompts[0]

    done_mouse = threading.Event()
    mouse_goals: List[str] = []
    with patch.object(
        engine.desktop_agent,
        "run_goal",
        side_effect=lambda goal, *_a, **_k: (mouse_goals.append(goal) or ToolResult(ok=True, title="Clicked", exit_code=0, output="Clicked")),
    ):
        engine.process_prompt_async(
            "click on the settings icon using my mouse",
            on_thought=lambda _t: None,
            on_tool_call=lambda _n, _a: None,
            on_token=lambda _tok: None,
            on_complete=lambda _t: done_mouse.set(),
            on_state_change=lambda _s: None,
            live_direct=True,
        )
        assert done_mouse.wait(timeout=3.0)
    assert len(mouse_goals) == 1


# ═════════════════════════════════════════════════════════════════════════════
# F9 — Config Defaults, Opt-In NOCA & YAML Isolation (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t1_f09_01_default_command_path_is_current_and_silent_actions_true(
    isolated_tchiko_env: Dict[str, Any],
) -> None:
    assert DEFAULT_SETTINGS["live_mode"]["command_path"] == "current"
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    assert cfg.data["live_mode"]["command_path"] == "current"
    assert noca_experiment_enabled() is False
    assert silent_actions_enabled(cfg.data) is True


def test_t1_f09_02_noca_activates_only_via_explicit_setting_or_env(
    isolated_tchiko_env: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    assert noca_experiment_enabled() is False

    cfg.data["live_mode"]["command_path"] = "noca"
    cfg.save(notify=False)
    invalidate_noca_probe_cache()
    assert noca_experiment_enabled() is True

    cfg.data["live_mode"]["command_path"] = "current"
    cfg.save(notify=False)
    invalidate_noca_probe_cache()
    assert noca_experiment_enabled() is False

    monkeypatch.setenv("TCHIKO_LIVE_NOCA", "1")
    assert noca_experiment_enabled() is True


def test_t1_f09_03_non_default_config_manager_never_writes_project_antigravity_yaml(
    tmp_path: Path, antigravity_yaml_integrity_guard: Dict[str, Any]
) -> None:
    agy_path = PROJECT_ROOT / "antigravity.yaml"
    before = agy_path.read_bytes() if agy_path.exists() else b""
    before_sha = hashlib.sha256(before).hexdigest()

    custom_dir = tmp_path / "custom_cfg"
    custom_dir.mkdir()
    # Even if ANTIGRAVITY_YAML_PATH were NOT patched, non-default config_path must never touch PROJECT_ROOT/antigravity.yaml
    cfg = ConfigManager(config_path=custom_dir / "settings.json")
    cfg.set_all_permissions(False)
    cfg.save(notify=False)

    after = agy_path.read_bytes() if agy_path.exists() else b""
    assert hashlib.sha256(after).hexdigest() == before_sha


def test_t1_f09_04_probe_noca_runtime_caches_subprocess_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TCHIKO_LIVE_NOCA", "1")
    monkeypatch.setenv("TCHIKO_NOCA_BIN", "/bin/true")
    invalidate_noca_probe_cache()
    with patch("tchiko.noca_live._run_noca", return_value=SimpleNamespace(returncode=0, stdout="1.0", stderr="")) as mocked:
        first = probe_noca_runtime()
        second = probe_noca_runtime()
        assert first["missing"] == second["missing"]
        assert mocked.call_count == 2


def test_t1_f09_05_apply_voice_enabled_and_want_live_runtime_sync() -> None:
    data: Dict[str, Any] = {"live_mode": {"enabled": False}, "voice": {"enabled": False}}
    assert want_live_runtime(data) is False
    apply_voice_enabled(data, True)
    assert data["voice"]["enabled"] is True and data["live_mode"]["enabled"] is True
    assert want_live_runtime(data) is True
    apply_voice_enabled(data, False)
    assert data["voice"]["enabled"] is False and data["live_mode"]["enabled"] is False
    assert want_live_runtime(data) is False


def test_t1_f09_06_validate_config_and_cli_entry_point(isolated_tchiko_env: Dict[str, Any]) -> None:
    import main as main_mod

    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    assert cfg.validate_config() == []

    with patch.object(sys, "argv", ["main.py", "--validate-config"]):
        assert main_mod.main() == 0

    cfg.data["permissions"]["tool_execution_policy"] = "invalid_policy"
    errs = cfg.validate_config()
    assert errs and any("tool_execution_policy" in e for e in errs)


# ═════════════════════════════════════════════════════════════════════════════
# F10 — Instant Voice Controls & Deterministic Desktop Match (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t1_f10_01_instant_stop_talking_cancels_under_1ms_without_agent(desktop_live_harness: Any) -> None:
    h = desktop_live_harness
    cancelled: List[bool] = []
    h.app._active_voice_stream = SimpleNamespace(cancel=lambda: cancelled.append(True))

    t0 = time.perf_counter()
    h.app._on_voice_transcript("stop talking", utterance_gen=1, session=h.voice_engine._live_session)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert cancelled == [True]
    assert h.app._active_voice_stream is None
    assert elapsed_ms < 2.0
    assert h.classify_calls == []
    assert h.fake_agy.prompts == []


def test_t1_f10_02_instant_stop_desktop_control_cancels_without_agent(desktop_live_harness: Any) -> None:
    h = desktop_live_harness
    seq_before = h.engine.desktop_agent._cancel_seq
    h.app._on_voice_transcript("stop desktop control", utterance_gen=1, session=h.voice_engine._live_session)

    assert h.engine.desktop_agent._cancel_seq > seq_before
    assert h.classify_calls == []
    assert h.fake_agy.prompts == []


def test_t1_f10_03_instant_repeat_that_replays_last_spoken_without_agent(desktop_live_harness: Any) -> None:
    h = desktop_live_harness
    h.voice_engine._last_spoken_text = "Disk is 40% used."
    h.app._on_voice_transcript("repeat that", utterance_gen=1, session=h.voice_engine._live_session)

    assert h.spoken == ["Disk is 40% used."]
    assert h.classify_calls == []
    assert h.fake_agy.prompts == []


def test_t1_f10_04_deterministic_instant_desktop_commands_execute_without_agy(desktop_live_harness: Any) -> None:
    h = desktop_live_harness
    h.live_mode.start()
    assert matched_live_desktop_command("scroll down") is True

    h.app._on_voice_transcript("scroll down", utterance_gen=1, session=h.voice_engine._live_session)
    assert _wait_until(lambda: bool(h.fake_uinput.scrolls), timeout=2.0)
    assert h.classify_calls == []
    assert h.fake_agy.prompts == []


def test_t1_f10_05_deterministic_smart_app_url_launch_without_agy(desktop_live_harness: Any) -> None:
    h = desktop_live_harness
    h.live_mode.start()
    spawned: List[List[str]] = []

    with (
        patch("tchiko.desktop_agent.shutil.which", side_effect=lambda n: "/usr/bin/firefox" if n == "firefox" else None),
        patch("tchiko.desktop_agent.subprocess.Popen", side_effect=lambda argv, **_k: spawned.append(list(argv)) or MagicMock()),
    ):
        assert try_smart_app_or_url_launch("open firefox and navigate to github") is not None
        h.app._on_voice_transcript("open firefox and navigate to github", utterance_gen=1, session=h.voice_engine._live_session)
        assert _wait_until(lambda: bool(spawned), timeout=2.0)

    assert spawned[0] == ["/usr/bin/firefox", "https://github.com"]
    assert h.classify_calls == []
    assert h.fake_agy.prompts == []


def test_t1_f10_06_explicit_mouse_phrasing_bypasses_cli_launch_and_routes_visual(desktop_live_harness: Any) -> None:
    h = desktop_live_harness
    h.live_mode.start()
    phrase = "click on Submit using my mouse"
    assert detect_execution_mode(phrase) == "mouse"
    assert try_smart_app_or_url_launch(phrase) is None

    goals: List[str] = []
    with patch.object(
        h.engine.desktop_agent,
        "run_goal",
        side_effect=lambda goal, *_a, **_k: (goals.append(goal) or ToolResult(ok=True, title="Clicked", exit_code=0, output="Clicked")),
    ):
        h.app._on_voice_transcript(phrase, utterance_gen=1, session=h.voice_engine._live_session)
        assert _wait_until(lambda: bool(goals), timeout=2.0)

    assert goals == [phrase]
    assert h.fake_agy.prompts == []


# ═════════════════════════════════════════════════════════════════════════════
# F11 — Desktop Live Mode Direct-Execute & Off-GTK Dispatch (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t1_f11_01_unmatched_command_bypasses_classifier_and_noca_by_default(desktop_live_harness: Any) -> None:
    h = desktop_live_harness
    h.live_mode.start()
    h.app._on_voice_transcript("check why nginx failed", utterance_gen=1, session=h.voice_engine._live_session)
    assert h.completion_event.wait(timeout=3.0)

    assert h.submitted == [("check why nginx failed", True)]
    assert h.classify_calls == []
    assert h.noca_calls == []
    assert len(h.fake_agy.prompts) == 1


def test_t1_f11_02_dispatch_latency_under_5ms_p95(desktop_live_harness: Any) -> None:
    h = desktop_live_harness
    h.live_mode.start()
    latencies_ms: List[float] = []
    dispatched = threading.Event()

    orig_submit = h.assistant_win.submit_inline_prompt

    def _timed_submit(prompt: str, from_voice: bool = False) -> None:
        dispatched.set()

    h.assistant_win.submit_inline_prompt = _timed_submit
    try:
        for i in range(40):
            dispatched.clear()
            t0 = time.perf_counter()
            h.app._on_voice_transcript(f"check service status {i}", utterance_gen=i + 1, session=h.voice_engine._live_session)
            assert dispatched.wait(timeout=1.0)
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)
    finally:
        h.assistant_win.submit_inline_prompt = orig_submit

    latencies_ms.sort()
    p95 = latencies_ms[int(0.95 * (len(latencies_ms) - 1))]
    assert p95 < 5.0, f"Dispatch p95 too high: {p95:.3f}ms"
    assert h.classify_calls == []
    assert h.noca_calls == []


def test_t1_f11_03_silent_actions_suppresses_acks_progress_and_completion_speech(
    desktop_live_harness: Any,
) -> None:
    h = desktop_live_harness
    h.live_mode.start()
    h.app._on_voice_transcript("list running docker containers", utterance_gen=1, session=h.voice_engine._live_session)
    assert h.completion_event.wait(timeout=3.0)

    assert h.acks == []
    assert h.spoken == []
    assert len(h.completions) == 1
    assert h.bubbles


def test_t1_f11_04_explicit_brief_request_speaks_summary_even_when_silent_actions_on(
    desktop_live_harness: Any,
) -> None:
    from tchiko.live_config import wants_live_brief_or_followup

    h = desktop_live_harness
    h.live_mode.start()
    h.fake_agy.reply_builder = lambda _i, _p: "Root disk is at 42% capacity."
    phrase = "give me a brief on disk usage"
    assert wants_live_brief_or_followup(phrase) is True

    with patch.object(h.voice_engine, "generate_done_summary", return_value="Root disk is at 42 percent."):
        h.app._on_voice_transcript(phrase, utterance_gen=1, session=h.voice_engine._live_session)
        assert _wait_until(lambda: bool(h.spoken), timeout=3.0)

    assert any("42" in s for s in h.spoken)


def test_t1_f11_05_live_mode_start_background_returns_immediately_and_overlaps_prewarm(
    isolated_tchiko_env: Dict[str, Any],
) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    warm_calls: List[str] = []
    arm_started = threading.Event()
    arm_release = threading.Event()
    disarmed = threading.Event()

    ve = SimpleNamespace(
        is_active=True,
        start_live=lambda: True,
        stop_live=lambda: None,
        invalidate_live_session=lambda: None,
    )
    da = SimpleNamespace(
        is_live_vision_running=False,
        is_active=False,
        arm_live_vision=lambda: (arm_started.set(), arm_release.wait(1.0))[1] or (True, "ok"),
        disarm_live_vision=lambda: disarmed.set(),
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

    t0 = time.perf_counter()
    ok, _ = lm.start(background=True)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert ok is True
    assert elapsed_ms < 10.0
    assert _wait_until(lambda: bool(warm_calls), timeout=1.5)
    assert arm_started.wait(timeout=1.5)

    lm.stop(background=True)
    arm_release.set()
    assert disarmed.wait(timeout=2.0)


def test_t1_f11_06_on_voice_transcript_returns_without_blocking_gtk_thread(desktop_live_harness: Any) -> None:
    h = desktop_live_harness
    h.live_mode.start()
    h.fake_agy.delay_per_turn = 0.25

    t0 = time.perf_counter()
    h.app._on_voice_transcript("inspect journald logs", utterance_gen=1, session=h.voice_engine._live_session)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert elapsed_ms < 5.0
    assert h.completion_event.wait(timeout=3.0)


# ═════════════════════════════════════════════════════════════════════════════
# F12 — Remote Control Live Mode Direct-Execute & Parity (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t1_f12_01_rc_live_voice_utterance_bypasses_classifier_and_noca(remote_live_harness: Any) -> None:
    rh = remote_live_harness
    dh = rh.desktop

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())
        await cli.send_json({"type": "live_voice_utterance", "utterance_id": "u1", "client_transcript": "check why nginx failed"})
        done = await cli.recv_until(lambda m: m.get("type") == "reply_complete", timeout=4.0)
        assert "OK-" in done["text"]
        await cli.close()

    asyncio.run(_run())
    assert dh.classify_calls == []
    assert dh.noca_calls == []
    assert len(dh.fake_agy.prompts) == 1


def test_t1_f12_02_rc_instant_controls_work_with_zero_agent_calls(remote_live_harness: Any) -> None:
    rh = remote_live_harness
    dh = rh.desktop
    rh.service._last_rc_spoken_text = "Previous RC answer."

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())
        with patch.object(dh.voice_engine, "synthesize_wav", return_value=b"RIFF" + b"\x00" * 64):
            await cli.send_json({"type": "live_voice_utterance", "utterance_id": "c3", "client_transcript": "repeat that"})
            chunk = await cli.recv_until(lambda m: m.get("type") == "live_tts_chunk" and m.get("utterance_id") == "c3", timeout=3.0)
            assert "Previous RC answer" in chunk["text"]

        await cli.send_json({"type": "live_voice_utterance", "utterance_id": "c1", "client_transcript": "stop talking"})
        await cli.recv_until(lambda m: m.get("type") == "live_tts_stop", timeout=3.0)

        with patch.object(dh.voice_engine, "synthesize_wav", return_value=b"RIFF" + b"\x00" * 64):
            await cli.send_json({"type": "live_voice_utterance", "utterance_id": "c2", "client_transcript": "stop desktop control"})
            await cli.recv_until(lambda m: m.get("type") == "live_tts_chunk" and m.get("utterance_id") == "c2", timeout=3.0)
        await cli.close()

    asyncio.run(_run())
    assert dh.fake_agy.prompts == []


def test_t1_f12_03_rc_live_voice_utterance_with_wav_b64_transcribes_and_dispatches(
    remote_live_harness: Any, mock_stt_tts_server: Any, pcm_audio_factory: Any
) -> None:
    rh = remote_live_harness
    dh = rh.desktop
    dh.config.data["voice"]["stt_base_url"] = mock_stt_tts_server.base_url
    mock_stt_tts_server.transcription_text = "show kernel version"
    wav = pcm_audio_factory.to_wav(pcm_audio_factory.voice_frames(200))
    wav_b64 = base64.b64encode(wav).decode("ascii")

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())
        await cli.send_json({"type": "live_voice_utterance", "utterance_id": "w1", "wav_b64": wav_b64})
        tr = await cli.recv_until(lambda m: m.get("type") == "live_voice_transcript" and m.get("utterance_id") == "w1", timeout=4.0)
        assert tr["text"] == "show kernel version"
        await cli.recv_until(lambda m: m.get("type") == "reply_complete", timeout=4.0)
        await cli.close()

    asyncio.run(_run())
    assert dh.classify_calls == []
    assert dh.noca_calls == []


def test_t1_f12_04_rc_honors_explicit_brief_and_silent_actions_default(remote_live_harness: Any) -> None:
    rh = remote_live_harness
    dh = rh.desktop

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())

        await cli.send_json({"type": "live_voice_utterance", "utterance_id": "s1", "client_transcript": "list open ports"})
        await cli.recv_until(lambda m: m.get("type") == "live_voice_stage" and m.get("utterance_id") == "s1" and m.get("stage") == "idle", timeout=4.0)
        assert not any(m.get("type") == "live_tts_chunk" for m in cli.messages)

        with (
            patch.object(dh.voice_engine, "generate_done_summary", return_value="Memory usage is 45 percent."),
            patch.object(dh.voice_engine, "synthesize_wav", return_value=b"RIFF" + b"\x00" * 64),
        ):
            await cli.send_json({"type": "live_voice_utterance", "utterance_id": "b1", "client_transcript": "give me a brief on memory usage"})
            chunk = await cli.recv_until(lambda m: m.get("type") == "live_tts_chunk" and m.get("utterance_id") == "b1", timeout=4.0)
            assert "45 percent" in chunk["text"]
            await cli.recv_until(lambda m: m.get("type") == "live_tts_done" and m.get("utterance_id") == "b1", timeout=4.0)
        await cli.close()

    asyncio.run(_run())


def test_t1_f12_05_rc_noca_opt_in_routes_via_noca(remote_live_harness: Any) -> None:
    rh = remote_live_harness
    dh = rh.desktop

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())
        await cli.send_json({"type": "update_config", "patch": {"live_mode": {"command_path": "noca"}}})
        await cli.recv_until(lambda m: m.get("type") == "config_updated", timeout=3.0)

        with patch(
            "tchiko.noca_live.try_noca_live_command",
            return_value=SimpleNamespace(handled=True, output="NOCA inspected systemd", reason="completed"),
        ):
            await cli.send_json({"type": "live_voice_utterance", "utterance_id": "n1", "client_transcript": "inspect systemd logs"})
            done = await cli.recv_until(lambda m: m.get("type") == "reply_complete", timeout=4.0)
            assert "NOCA inspected systemd" in done["text"]
        await cli.close()

    asyncio.run(_run())
    assert dh.fake_agy.prompts == []


def test_t1_f12_06_rc_live_mode_toggle_and_update_config_sync_flags(
    remote_live_harness: Any, antigravity_yaml_integrity_guard: Dict[str, Any]
) -> None:
    rh = remote_live_harness

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())
        await cli.send_json({"type": "live_mode_toggle", "enabled": True})
        ls = await cli.recv_until(lambda m: m.get("type") == "live_state" and m["live"]["active"] is True, timeout=3.0)
        assert ls["live"]["active"] is True

        await cli.send_json({"type": "update_config", "patch": {"live_mode": {"silent_actions": False}}})
        cu = await cli.recv_until(
            lambda m: m.get("type") == "config_updated" and m["config"]["live_mode"]["silent_actions"] is False,
            timeout=3.0,
        )
        assert cu["config"]["live_mode"]["enabled"] is True
        assert cu["config"]["voice"]["enabled"] is True
        await cli.close()

    asyncio.run(_run())


# ═════════════════════════════════════════════════════════════════════════════
# F13 — Live Safety Guardrails & RC Guardrail Parity (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t1_f13_01_destructive_command_triggers_verbal_confirm_gate_desktop_and_rc(
    desktop_live_harness: Any, remote_live_harness: Any
) -> None:
    dh = desktop_live_harness
    dh.live_mode.start()
    dh.app._on_voice_transcript("delete /tmp/important.db", utterance_gen=1, session=dh.voice_engine._live_session)
    assert dh.live_mode.upgrade is not None
    assert dh.live_mode.upgrade.confirm.pending == "delete /tmp/important.db"
    assert dh.spoken and "confirm" in dh.spoken[-1].lower()
    assert dh.fake_agy.prompts == []

    # RC parity check
    rh = remote_live_harness

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())
        dh.live_mode.upgrade.confirm.take_confirmed()
        with patch.object(dh.voice_engine, "synthesize_wav", return_value=b"RIFF" + b"\x00" * 64):
            await cli.send_json({"type": "live_voice_utterance", "utterance_id": "d1", "client_transcript": "sudo rm -rf /tmp/x"})
            chunk = await cli.recv_until(lambda m: m.get("type") == "live_tts_chunk" and m.get("utterance_id") == "d1", timeout=3.0)
            assert "confirm" in chunk["text"].lower()
        await cli.close()

    asyncio.run(_run())
    assert dh.fake_agy.prompts == []


def test_t1_f13_02_verbal_confirmation_executes_pending_destructive_intent_once(desktop_live_harness: Any) -> None:
    dh = desktop_live_harness
    dh.live_mode.start()
    dh.app._on_voice_transcript("delete /tmp/test_file.log", utterance_gen=1, session=dh.voice_engine._live_session)
    assert dh.live_mode.upgrade.confirm.pending == "delete /tmp/test_file.log"

    dh.app._on_voice_transcript("yes", utterance_gen=2, session=dh.voice_engine._live_session)
    assert dh.completion_event.wait(timeout=3.0)
    assert dh.live_mode.upgrade.confirm.pending is None
    assert len(dh.fake_agy.prompts) == 1


def test_t1_f13_03_verbal_denial_aborts_pending_destructive_intent(desktop_live_harness: Any) -> None:
    dh = desktop_live_harness
    dh.live_mode.start()
    dh.app._on_voice_transcript("reboot now", utterance_gen=1, session=dh.voice_engine._live_session)
    assert dh.live_mode.upgrade.confirm.pending == "reboot now"

    dh.app._on_voice_transcript("cancel", utterance_gen=2, session=dh.voice_engine._live_session)
    time.sleep(0.05)
    assert dh.live_mode.upgrade.confirm.pending is None
    assert any("cancelled" in s.lower() for s in dh.spoken)
    assert dh.fake_agy.prompts == []


def test_t1_f13_04_kill_switch_aborts_desktop_run_goal_and_blocks_until_reset(
    isolated_tchiko_env: Dict[str, Any],
) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    agent = DesktopVisionAgent(cfg, LinuxSystemToolkit(cfg))
    kill = KillSwitch()
    kill.trip("hotkey")
    agent.live_upgrade = SimpleNamespace(kill=kill)

    res = agent.run_goal("scroll down")
    assert res.ok is False and res.exit_code == 130
    assert guard_action("open firefox", kill=kill) == "abort"

    kill.reset()
    assert guard_action("open firefox", kill=kill) == "allow"


def test_t1_f13_05_barge_in_correction_window_cancels_and_flags_telemetry(desktop_live_harness: Any) -> None:
    dh = desktop_live_harness
    dh.live_mode.start()
    up = dh.live_mode.upgrade
    from tchiko.live_telemetry import OutcomeTimer

    rec_id = up.record_outcome(
        voice_intent="open firefox",
        app_context="ubuntu_desktop",
        strategy="early_start",
        action_sequence=["launch"],
        timer=OutcomeTimer(),
        process_found=True,
    )
    seq_before = dh.engine.desktop_agent._cancel_seq
    dh.app._on_voice_transcript("no, undo", utterance_gen=1, session=dh.voice_engine._live_session)
    assert dh.engine.desktop_agent._cancel_seq > seq_before
    rows = up.telemetry.recent(limit=20)
    assert any(r.get("id") == rec_id and r.get("user_correction") == 1 for r in rows)


def test_t1_f13_06_stale_turn_suppression_and_rc_rbac_enforcement(
    desktop_live_harness: Any, remote_live_harness: Any
) -> None:
    dh = desktop_live_harness
    dh.live_mode.start()

    # (a) Stale utterance generation & superseded session dropped silently
    dh.app._on_voice_transcript("check memory", utterance_gen=5, session=dh.voice_engine._live_session)
    assert dh.completion_event.wait(timeout=3.0)
    count_after_valid = len(dh.fake_agy.prompts)

    dh.app._on_voice_transcript("stale gen command", utterance_gen=4, session=dh.voice_engine._live_session)
    dh.app._on_voice_transcript("stale sess command", utterance_gen=6, session=dh.voice_engine._live_session + 99)
    time.sleep(0.08)
    assert len(dh.fake_agy.prompts) == count_after_valid

    # (b) RC live_screen_input RBAC enforcement
    rh = remote_live_harness
    dh.config.data["permissions"]["approve_all_system_permissions"] = False
    dh.config.data["permissions"]["capabilities"]["desktop_automation"] = False
    dh.config.save(notify=False)

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())
        await cli.send_json({"type": "live_screen_input", "action": "click", "x": 500, "y": 500})
        ack = await cli.recv_until(lambda m: m.get("type") == "live_input_ack", timeout=3.0)
        assert ack["ok"] is False
        assert "Settings" in ack["detail"] or "disabled" in ack["detail"].lower()
        await cli.close()

    asyncio.run(_run())


# ═════════════════════════════════════════════════════════════════════════════
# F14 — VirtualRedCursor & Pointer Preservation (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t1_f14_01_should_use_virtual_red_cursor_true_in_live_mode(desktop_live_harness: Any) -> None:
    dh = desktop_live_harness
    dh.config.data["desktop_control"]["show_virtual_cursor"] = False
    dh.config.data["live_mode"]["enabled"] = True
    assert should_use_virtual_red_cursor(dh.config.data) is True

    ok, _ = dh.live_mode.start()
    assert ok is True
    assert dh.engine.desktop_agent._controller.preserve_system_pointer is True
    assert ("show", 0.5, 0.5, "live") in dh.cursor_events


def test_t1_f14_02_execute_action_preserves_and_restores_system_pointer(desktop_live_harness: Any) -> None:
    dh = desktop_live_harness
    ctrl = dh.engine.desktop_agent._controller
    ctrl.preserve_system_pointer = True

    with patch("tchiko.desktop_agent.get_screen_size", return_value=(1000, 1000)):
        ctrl.execute_action({"action": "click", "x": 800, "y": 400})

    assert any(ev == "click" and abs(nx - 0.8) < 1e-4 and abs(ny - 0.4) < 1e-4 for ev, nx, ny, _ in dh.cursor_events)
    assert dh.pointer_restores == [(0.15, 0.25)]


def test_t1_f14_03_instant_zero_duration_move_and_drag_when_preserving_pointer(desktop_live_harness: Any) -> None:
    dh = desktop_live_harness
    ctrl = dh.engine.desktop_agent._controller
    ctrl.preserve_system_pointer = True

    with patch("tchiko.desktop_agent.get_screen_size", return_value=(1000, 1000)):
        ctrl.execute_action({"action": "move", "x": 300, "y": 300})
        ctrl.execute_action({"action": "click", "x": 400, "y": 400})
        ctrl.execute_action({"action": "drag", "x": 200, "y": 200, "x2": 700, "y2": 700})

    assert all(dur == 0.0 for _, _, dur in dh.fake_uinput.moves)
    assert all(dur == 0.0 for _, _, _, _, dur in dh.fake_uinput.drags)


def test_t1_f14_04_pointer_query_skips_xdotool_when_gdk_returns_coords(desktop_live_harness: Any) -> None:
    assert unpack_gdk_pointer_xy((object(), 100, 200)) == (100.0, 200.0)
    assert unpack_gdk_pointer_xy((100, 200)) == (100.0, 200.0)

    ctrl = DesktopInputController()
    with (
        patch("tchiko.desktop_agent.get_desktop_size", return_value=(1920, 1080)),
        patch("tchiko.desktop_agent.threading.current_thread", return_value=threading.main_thread()),
        patch.object(ctrl, "_read_gdk_pointer_xy", return_value=(960.0, 540.0)),
        patch("tchiko.desktop_agent.subprocess.check_output", side_effect=AssertionError("xdotool must not be spawned")),
    ):
        pos = ctrl._query_pointer_norm()
    assert pos is not None
    assert abs(pos[0] - 0.5) < 1e-4 and abs(pos[1] - 0.5) < 1e-4


def test_t1_f14_05_virtual_red_cursor_handles_all_events_safely_headless() -> None:
    vc = VirtualRedCursor(is_enabled=lambda: True, color="#ff2d3d")
    scheduled: List[Tuple[Any, tuple]] = []
    vc._schedule = lambda fn, *args: scheduled.append((fn, args))  # type: ignore[method-assign]

    for ev in ("show", "move", "click", "right_click", "double_click", "drag", "scroll", "reticle", "hide"):
        vc.handle_cursor_event(ev, 1.4, -0.3, "detail")

    assert len(scheduled) == 9
    # Verify coordinates clamped [0.0, 1.0] for non-hide events
    for fn, args in scheduled:
        if len(args) >= 3 and isinstance(args[1], float):
            assert 0.0 <= args[1] <= 1.0
            assert 0.0 <= args[2] <= 1.0


def test_t1_f14_06_live_mode_stop_restores_preserve_flag_and_hides_cursor(desktop_live_harness: Any) -> None:
    dh = desktop_live_harness
    dh.config.data["desktop_control"]["show_virtual_cursor"] = False
    dh.live_mode.start()
    assert dh.engine.desktop_agent._controller.preserve_system_pointer is True

    dh.live_mode.stop()
    assert dh.engine.desktop_agent._controller.preserve_system_pointer is False
    assert any(ev == "hide" for ev, *_ in dh.cursor_events)


# ═════════════════════════════════════════════════════════════════════════════
# F15 — Non-Live-Mode Chat & GTK UI Responsiveness (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t1_f15_01_non_live_slash_commands_execute_deterministically(isolated_tchiko_env: Dict[str, Any]) -> None:
    from tchiko.agent_engine import TchikoAgentEngine

    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.data["live_mode"]["enabled"] = False
    cfg.data["voice"]["enabled"] = False
    engine = TchikoAgentEngine(cfg, LinuxSystemToolkit(cfg))
    done = threading.Event()
    replies: List[str] = []
    try:
        with patch.object(engine.conversation, "analyze", side_effect=AssertionError("slash bypasses analyzer")):
            engine.process_prompt_async(
                "/sysinfo",
                on_thought=lambda _t: None,
                on_tool_call=lambda _n, _a: None,
                on_token=lambda _tok: None,
                on_complete=lambda txt: (replies.append(txt), done.set()),
                on_state_change=lambda _s: None,
            )
            assert done.wait(timeout=3.0)
    finally:
        engine.shutdown()

    assert replies and ("CPU" in replies[0] or "Host" in replies[0] or "RAM" in replies[0])


def test_t1_f15_02_non_live_conversation_analyzer_casual_and_pending_task(isolated_tchiko_env: Dict[str, Any]) -> None:
    from tchiko.agent_engine import TchikoAgentEngine

    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.data["live_mode"]["enabled"] = False
    cfg.data["voice"]["enabled"] = False
    cfg.data["learning"]["ask_before_ambiguous"] = True
    engine = TchikoAgentEngine(cfg, LinuxSystemToolkit(cfg))
    try:
        d1 = threading.Event()
        r1: List[str] = []
        engine.process_prompt_async(
            "hello",
            on_thought=lambda _t: None,
            on_tool_call=lambda _n, _a: None,
            on_token=lambda _tok: None,
            on_complete=lambda txt: (r1.append(txt), d1.set()),
            on_state_change=lambda _s: None,
        )
        assert d1.wait(timeout=3.0)
        assert r1 and engine.memory.get("pending_task") is None

        d2 = threading.Event()
        clars: List[Dict[str, Any]] = []
        engine.process_prompt_async(
            "fix it",
            on_thought=lambda _t: None,
            on_tool_call=lambda _n, _a: None,
            on_token=lambda _tok: None,
            on_complete=lambda _txt: d2.set(),
            on_state_change=lambda _s: None,
            on_clarification_needed=clars.append,
        )
        assert d2.wait(timeout=3.0)
        assert len(clars) == 1
        assert engine.memory.get("pending_task") is not None
    finally:
        engine.shutdown()


def test_t1_f15_03_non_live_contextual_remember_and_memory_slash(isolated_tchiko_env: Dict[str, Any]) -> None:
    from tchiko.agent_engine import TchikoAgentEngine

    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.data["live_mode"]["enabled"] = False
    cfg.data["voice"]["enabled"] = False
    engine = TchikoAgentEngine(cfg, LinuxSystemToolkit(cfg))
    try:
        d1 = threading.Event()
        engine.process_prompt_async(
            "remember prod ip is 10.0.0.5",
            on_thought=lambda _t: None,
            on_tool_call=lambda _n, _a: None,
            on_token=lambda _tok: None,
            on_complete=lambda _txt: d1.set(),
            on_state_change=lambda _s: None,
        )
        assert d1.wait(timeout=3.0)

        d2 = threading.Event()
        r2: List[str] = []
        engine.process_prompt_async(
            "/memory",
            on_thought=lambda _t: None,
            on_tool_call=lambda _n, _a: None,
            on_token=lambda _tok: None,
            on_complete=lambda txt: (r2.append(txt), d2.set()),
            on_state_change=lambda _s: None,
        )
        assert d2.wait(timeout=3.0)
        assert "10.0.0.5" in r2[0]
    finally:
        engine.shutdown()


def test_t1_f15_04_assistant_window_tick_avatars_skips_when_hidden() -> None:
    from tchiko.assistant_window import TchikoAssistantWindow

    win = TchikoAssistantWindow.__new__(TchikoAssistantWindow)
    win._avatar_frame_us = 0
    stepped: List[float] = []
    updated: List[bool] = []
    win._mini_renderer = SimpleNamespace(step=lambda dt: stepped.append(dt))
    win._update_avatars = lambda: updated.append(True)  # type: ignore[method-assign]
    win.get_visible = lambda: False  # type: ignore[method-assign]
    win.get_mapped = lambda: False  # type: ignore[method-assign]

    frame_clock = SimpleNamespace(get_frame_time=lambda: 30_000)
    assert win._tick_avatars(None, frame_clock) is True
    assert stepped == []
    assert updated == []


def test_t1_f15_05_live_mode_start_and_stop_background_never_block_caller(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    ve = SimpleNamespace(
        is_active=True,
        start_live=lambda: (time.sleep(0.25), True)[1],
        stop_live=lambda: time.sleep(0.25),
        invalidate_live_session=lambda: None,
    )
    da = SimpleNamespace(
        is_live_vision_running=False,
        is_active=False,
        arm_live_vision=lambda: (time.sleep(0.25), (True, "ok"))[1],
        disarm_live_vision=lambda: None,
        cancel=lambda: None,
        _controller=SimpleNamespace(preserve_system_pointer=False, _emit_cursor=lambda *_a: None),
    )
    lm = LiveModeController(cfg, ve, da)  # type: ignore[arg-type]
    lm.upgrade = None

    t0 = time.perf_counter()
    ok, _ = lm.start(background=True)
    start_ms = (time.perf_counter() - t0) * 1000.0
    t1 = time.perf_counter()
    lm.stop(background=True)
    stop_ms = (time.perf_counter() - t1) * 1000.0

    assert ok is True
    assert start_ms < 15.0
    assert stop_ms < 15.0


def test_t1_f15_06_main_self_test_and_validate_config_isolated(isolated_tchiko_env: Dict[str, Any]) -> None:
    import main as main_mod
    from tchiko.config_manager import supervised_permissions_template

    tmp = isolated_tchiko_env["tmp_path"]
    cfg_path = isolated_tchiko_env["config_path"]
    cfg_path.write_text(
        json.dumps({"version": "2.0.0", "permissions": supervised_permissions_template(), "agent": {"workspace_dir": str(tmp)}}),
        encoding="utf-8",
    )
    (tmp / "assets").mkdir(exist_ok=True)
    (tmp / "landing" / "assets").mkdir(parents=True, exist_ok=True)
    (tmp / "rc" / "assets").mkdir(parents=True, exist_ok=True)

    fake_pixbuf = MagicMock()
    fake_pixbuf.get_width.return_value = 220
    fake_pixbuf.get_height.return_value = 220
    fake_pixbuf.savev.side_effect = lambda p, *_a: Path(p).write_bytes(b"PNG" + b"\x00" * 1200)
    fake_renderer = MagicMock()
    fake_renderer.render_to_pixbuf.return_value = fake_pixbuf
    fake_renderer.export_to_svg.side_effect = lambda p, **_k: Path(p).write_text("<svg/>", encoding="utf-8")

    orig_which = shutil.which
    with (
        patch.object(main_mod, "PROJECT_ROOT", tmp),
        patch.object(main_mod, "CONFIG_PATH", cfg_path),
        patch("tchiko.system_tools.shutil.which", side_effect=lambda n: None if n in ("bwrap", "firejail") else orig_which(n)),
        patch("tchiko.svg_ghost_renderer.SvgGhostRenderer", return_value=fake_renderer),
        patch("tchiko.experiences.ExperienceRegistry") as mock_reg,
    ):
        mock_reg.return_value.maintainer_self_check.return_value = []
        mock_reg.return_value.list_experiences.return_value = []
        assert main_mod.run_self_test() == 0


# ═════════════════════════════════════════════════════════════════════════════
# F16 — Reproducible Latency Benchmark & Written Audit Report (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t1_f16_01_benchmark_script_exists_and_runs_offline_json() -> None:
    bench = PROJECT_ROOT / "benchmarks" / "bench_live_mode_e2e.py"
    assert bench.is_file(), f"Missing {bench}"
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
    assert isinstance(data, dict)


def test_t1_f16_02_benchmark_reports_sub_5ms_dispatch_and_zero_classifier_noca() -> None:
    bench = PROJECT_ROOT / "benchmarks" / "bench_live_mode_e2e.py"
    assert bench.is_file(), f"Missing {bench}"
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


def test_t1_f16_03_benchmark_measures_stt_pipeline_and_zero_warm_models_probes() -> None:
    bench = PROJECT_ROOT / "benchmarks" / "bench_live_mode_e2e.py"
    assert bench.is_file(), f"Missing {bench}"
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
    assert data["warm_models_probes"] == 0
    assert "stt_pipeline_ms" in data or "stt" in data


def test_t1_f16_04_benchmark_measures_warm_vs_cold_antigravity_execution() -> None:
    bench = PROJECT_ROOT / "benchmarks" / "bench_live_mode_e2e.py"
    assert bench.is_file(), f"Missing {bench}"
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
    agy = data.get("agy") or data
    assert "cold_ms" in agy or "cold_completion_ms" in agy
    assert "warm_ms" in agy or "warm_completion_ms" in agy


def test_t1_f16_05_audit_report_documents_all_four_pipeline_stages() -> None:
    audit = PROJECT_ROOT / "docs" / "LIVE_MODE_LATENCY_AUDIT.md"
    assert audit.is_file(), f"Missing {audit}"
    text = audit.read_text(encoding="utf-8").lower()
    for term in ("vad", "stt", "dispatch", "antigravity", "gtk", "remote"):
        assert term in text, f"Audit report missing section/topic: {term}"


def test_t1_f16_06_benchmark_never_mutates_project_antigravity_yaml(
    antigravity_yaml_integrity_guard: Dict[str, Any],
) -> None:
    bench = PROJECT_ROOT / "benchmarks" / "bench_live_mode_e2e.py"
    assert bench.is_file(), f"Missing {bench}"
    agy_path = PROJECT_ROOT / "antigravity.yaml"
    before_sha = hashlib.sha256(agy_path.read_bytes()).hexdigest()
    proc = subprocess.run(
        [sys.executable, str(bench), "--json"],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    after_sha = hashlib.sha256(agy_path.read_bytes()).hexdigest()
    assert after_sha == before_sha
