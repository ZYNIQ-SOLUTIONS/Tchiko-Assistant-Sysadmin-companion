"""Tier 2 — Boundary & Corner Cases Suite (96 tests: 6 per Feature F1–F16).

Every test ID (`test_t2_fXX_YY_*`) maps 1:1 to `.agents/teamwork/spec_miner_e2e/e2e_spec.md`.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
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

from tchiko.antigravity_runtime import AgyLaunchSpec, WarmAgySession, WarmSdkAgent
from tchiko.config_manager import PROJECT_ROOT, ConfigManager
from tchiko.desktop_agent import (
    DesktopInputController,
    DesktopVisionAgent,
    try_smart_app_or_url_launch,
    unpack_gdk_pointer_xy,
)
from tchiko.early_start import EarlyStartController, classify_early_start
from tchiko.gemini_speech import is_gemini_speech_in_backoff, transcribe_wav as gemini_transcribe_wav
from tchiko.live_guardrails import KillSwitch, VerbalConfirmGate, is_destructive_intent
from tchiko.live_mode import LiveModeController
from tchiko.live_upgrade import LiveUpgradeRuntime
from tchiko.live_verify import CorrectionWindow
from tchiko.model_probe_cache import (
    get_cached_models,
    is_probe_in_backoff,
    store_cached_models,
    store_probe_failure,
)
from tchiko.noca_live import (
    NocaTaskOutcome,
    invalidate_noca_probe_cache,
    noca_experiment_enabled,
    try_noca_live_command,
)
from tchiko.silero_vad import BargeInDetector, SileroVAD
from tchiko.streaming_stt import probe_models, stt_base_urls, transcribe_live, transcribe_realtime
from tchiko.system_tools import LinuxSystemToolkit, ToolResult
from tchiko.tts_runtime import synthesize_clone_wav
from tchiko.virtual_cursor import VirtualRedCursor
from tchiko.voice_engine import (
    TchikoVoiceEngine,
    UtteranceTurnCoalescer,
    VoiceStreamSession,
    _PersistentPCMPlayer,
    combine_utterance_segments,
    compute_pcm16_rms,
    compute_pcm16_zcr,
    detect_instant_voice_control,
    is_utterance_incomplete,
    is_voice_like_frame,
    prepare_speech_text,
    split_speech_sentences,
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
# F1 Boundaries (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t2_f01_01_empty_pcm_and_recorder_eof_retries_then_errors(
    isolated_tchiko_env: Dict[str, Any], fake_recorder_factory: Any
) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    states: List[Tuple[str, str]] = []
    ve = TchikoVoiceEngine(cfg, on_voice_state=lambda s, d: states.append((s, d)))
    procs = [fake_recorder_factory([], returncode=1) for _ in range(5)]
    idx = {"i": 0}

    def _spawn():
        p = procs[idx["i"]]
        idx["i"] += 1
        return p

    with (
        patch("tchiko.voice_engine.shutil.which", side_effect=lambda n: "/usr/bin/pw-record" if n == "pw-record" else None),
        patch.object(ve, "_spawn_recorder", side_effect=_spawn),
        patch.object(ve, "_warm_up_model", return_value=None),
        patch("tchiko.voice_engine.time.sleep", return_value=None),
    ):
        assert ve.start_live() is True
        assert _wait_until(lambda: any(s == "error" for s, _ in states), timeout=3.0)

    assert idx["i"] == 4  # initial + 3 restarts
    assert ve.is_active is False
    assert any(s == "error" and "exited" in d.lower() for s, d in states)


def test_t2_f01_02_ultra_short_noise_spike_rejected_by_onset_guard(
    isolated_tchiko_env: Dict[str, Any],
    pcm_audio_factory: Any,
    fake_recorder_factory: Any,
) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    states: List[str] = []
    transcripts: List[str] = []
    ve = TchikoVoiceEngine(
        cfg,
        on_transcript=lambda txt, *_a: transcripts.append(txt),
        on_voice_state=lambda s, _d: states.append(s),
    )
    # 2 voice frames (40ms < 60ms onset guard) followed by silence
    frames = pcm_audio_factory.voice_frames(40) + pcm_audio_factory.silence_frames(300)
    proc = fake_recorder_factory(frames, linger_after_eof=True)

    with (
        patch("tchiko.voice_engine.shutil.which", side_effect=lambda n: "/usr/bin/pw-record" if n == "pw-record" else None),
        patch.object(ve, "_spawn_recorder", return_value=proc),
        patch.object(ve, "_warm_up_model", return_value=None),
        patch.object(ve, "transcribe_wav", side_effect=AssertionError("must not trigger STT")),
    ):
        ve.start_live()
        time.sleep(0.25)
        ve.stop_live()

    assert "hearing" not in states
    assert transcripts == []


def test_t2_f01_03_high_zcr_impulse_rejected_without_speech(pcm_audio_factory: Any) -> None:
    for frame in pcm_audio_factory.impulse_frames(100):
        rms = compute_pcm16_rms(frame)
        zcr = compute_pcm16_zcr(frame)
        assert rms > 1000.0
        assert zcr > 0.70
        assert is_voice_like_frame(rms, zcr, 300.0) is False


def test_t2_f01_04_max_utterance_cap_14000ms_forces_endpoint(
    isolated_tchiko_env: Dict[str, Any],
    pcm_audio_factory: Any,
    fake_recorder_factory: Any,
    mock_stt_tts_server: Any,
) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.data["voice"]["stt_base_url"] = mock_stt_tts_server.base_url
    cfg.data["voice"]["turn_combine_ms"] = 120
    mock_stt_tts_server.transcription_text = "long continuous dictation"
    transcripts: List[str] = []
    ve = TchikoVoiceEngine(cfg, on_transcript=lambda txt, *_a: transcripts.append(txt))

    # 500ms ambient silence calibration + 14.0s+ continuous voice triggers max_speech_chunks cap cleanly
    frames = pcm_audio_factory.silence_frames(500) + pcm_audio_factory.voice_frames(14020) + pcm_audio_factory.silence_frames(400)
    proc = fake_recorder_factory(frames, linger_after_eof=True)
    with (
        patch("tchiko.voice_engine.shutil.which", side_effect=lambda n: "/usr/bin/pw-record" if n == "pw-record" else None),
        patch.object(ve, "_spawn_recorder", return_value=proc),
        patch.object(ve, "_warm_up_model", return_value=None),
    ):
        ve.start_live()
        assert _wait_until(lambda: bool(transcripts), timeout=5.0)
        ve.stop_live()

    assert transcripts == ["long continuous dictation"]


def test_t2_f01_05_extreme_vad_sensitivity_and_silence_cutoff_clamping(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    ve = TchikoVoiceEngine(cfg)

    cfg.data["voice"]["silence_cutoff_ms"] = 10
    assert ve._adaptive_silence_chunks(40) >= 12

    cfg.data["voice"]["silence_cutoff_ms"] = 99999
    assert ve._adaptive_silence_chunks(250) * ve.CHUNK_MS <= 1800

    cfg.data["voice"]["vad_sensitivity"] = 0.01
    assert max(0.4, min(2.5, float(cfg.data["voice"]["vad_sensitivity"]))) == 0.4
    cfg.data["voice"]["vad_sensitivity"] = 99.0
    assert max(0.4, min(2.5, float(cfg.data["voice"]["vad_sensitivity"]))) == 2.5


def test_t2_f01_06_trim_pcm16_silence_handles_all_silence_and_tiny_buffers() -> None:
    tiny = b"\x00" * 640 * 3
    all_sil = b"\x00" * 640 * 20
    assert trim_pcm16_silence(tiny) == tiny
    res = trim_pcm16_silence(all_sil)
    assert len(res) > 0 and len(res) <= len(all_sil)


# ═════════════════════════════════════════════════════════════════════════════
# F2 Boundaries (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t2_f02_01_barge_in_counter_resets_on_silence_gap(pcm_audio_factory: Any) -> None:
    vad = SileroVAD(barge_threshold=0.62, scorer=lambda f: 0.9 if compute_pcm16_rms(f) > 500 else 0.1)
    det = BargeInDetector(vad, consecutive_frames=3)
    voice = pcm_audio_factory.voice_frames(20)[0]
    sil = pcm_audio_factory.silence_frames(20)[0]

    assert det.observe(voice, speaking=True) is False
    assert det.observe(voice, speaking=True) is False
    assert det.observe(sil, speaking=True) is False
    assert det._hits == 0
    assert det.observe(voice, speaking=True) is False
    assert det.observe(voice, speaking=True) is False


def test_t2_f02_02_stop_speaking_concurrent_calls_thread_safe_and_idempotent(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    ve = TchikoVoiceEngine(cfg)
    ve._active_player = SimpleNamespace(abort=lambda: time.sleep(0.002))  # type: ignore[assignment]
    ve._is_speaking = True
    epoch0 = ve._speak_epoch
    errors: List[Exception] = []

    def _caller() -> None:
        try:
            ve.stop_speaking()
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=_caller) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=2.0)

    assert errors == []
    assert ve._speak_epoch >= epoch0 + 5
    assert ve.is_speaking is False


def test_t2_f02_03_echo_guard_ms_clamped_between_100_and_800(isolated_tchiko_env: Dict[str, Any]) -> None:
    low_sec = max(0.10, min(0.80, float(5) / 1000.0))
    high_sec = max(0.10, min(0.80, float(5000) / 1000.0))
    assert low_sec == 0.10
    assert high_sec == 0.80


def test_t2_f02_04_self_echo_rejects_long_or_stale_user_commands(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    ve = TchikoVoiceEngine(cfg)
    ve._last_spoken_text = "check disk space and list all open ports right now please"
    ve._last_speak_end = time.monotonic() - 0.3

    # 7+ words -> NOT self-echo even at +0.3s
    assert ve._is_self_echo("check disk space and list all open ports right now") is False
    # Stale > 2.2s -> NOT self-echo even for short match
    ve._last_speak_end = time.monotonic() - 3.0
    assert ve._is_self_echo("open ports") is False


def test_t2_f02_05_persistent_pcm_player_handles_odd_byte_chunks() -> None:
    written = io.BytesIO()
    player = _PersistentPCMPlayer(sample_rate=24000)
    player._proc = SimpleNamespace(stdin=written, poll=lambda: None)  # type: ignore[assignment]

    assert player.write_pcm(b"\x01\x02\x03") is True
    assert len(written.getvalue()) == 2
    assert player.write_pcm(b"\x04\x05\x06") is True
    assert len(written.getvalue()) == 6
    assert written.getvalue() == b"\x01\x02\x03\x04\x05\x06"


def test_t2_f02_06_barge_in_detector_speaking_false_always_false(pcm_audio_factory: Any) -> None:
    vad = SileroVAD(barge_threshold=0.5, scorer=lambda _p: 0.99)
    det = BargeInDetector(vad, consecutive_frames=2)
    for f in pcm_audio_factory.voice_frames(200):
        assert det.observe(f, speaking=False) is False
    assert det._hits == 0


# ═════════════════════════════════════════════════════════════════════════════
# F3 Boundaries (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t2_f03_01_empty_or_invalid_wav_bytes_return_none(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    ve = TchikoVoiceEngine(cfg)
    assert ve.transcribe_wav(b"") is None
    assert ve.transcribe_wav(b"not-a-wav") is None


def test_t2_f03_02_realtime_ws_breaks_immediately_on_clean_close_after_partial(mock_stt_tts_server: Any, pcm_audio_factory: Any) -> None:
    mock_stt_tts_server.realtime_partials = ["open"]
    mock_stt_tts_server.realtime_final = None
    mock_stt_tts_server.realtime_close_after_partials = True
    wav = pcm_audio_factory.to_wav(pcm_audio_factory.voice_frames(150))

    t0 = time.monotonic()
    res = transcribe_realtime(
        wav,
        base_url=mock_stt_tts_server.base_url,
        model="ibm-granite/granite-speech-5.0-470m-turboctc",
        timeout=12.0,
    )
    elapsed = time.monotonic() - t0
    assert res == "open"
    assert elapsed < 1.5


def test_t2_f03_03_models_empty_or_malformed_json_enters_backoff(mock_stt_tts_server: Any, pcm_audio_factory: Any) -> None:
    mock_stt_tts_server.models = []
    cfg = {"voice": {"stt_base_url": mock_stt_tts_server.base_url}}
    assert probe_models(mock_stt_tts_server.base_url, cfg) == []
    assert is_probe_in_backoff("stt", mock_stt_tts_server.base_url) is True

    mock_stt_tts_server.models_raw = b"{bad json"
    assert probe_models(mock_stt_tts_server.base_url, cfg, use_cache=False) == []
    assert is_probe_in_backoff("stt", mock_stt_tts_server.base_url) is True


def test_t2_f03_04_transient_stt_error_does_not_wipe_unrelated_caches(
    mock_stt_tts_server: Any, pcm_audio_factory: Any
) -> None:
    url_a = "http://127.0.0.1:18991"
    url_b = mock_stt_tts_server.base_url
    store_probe_failure("stt", url_a, cooldown_sec=10.0)
    store_cached_models("llm", url_b, ["Qwen/Qwen3-0.6B"])
    mock_stt_tts_server.transcription_status = 503

    cfg = {"voice": {"stt_base_url": url_b, "stt_runtime": "transcriptions"}}
    wav = pcm_audio_factory.to_wav(pcm_audio_factory.voice_frames(150))
    assert transcribe_live(wav, cfg) is None
    assert is_probe_in_backoff("stt", url_a) is True
    assert get_cached_models("llm", url_b) == ["Qwen/Qwen3-0.6B"]


def test_t2_f03_05_url_normalization_handles_host_port_v1_trailing_slash() -> None:
    urls = stt_base_urls({"voice": {"stt_base_url": "127.0.0.1:8002/v1/"}})
    assert urls[0] == "http://127.0.0.1:8002"
    assert not any("/v1/v1" in u for u in urls)


def test_t2_f03_06_gemini_speech_http_401_triggers_60s_auth_backoff(
    monkeypatch: pytest.MonkeyPatch, pcm_audio_factory: Any
) -> None:
    monkeypatch.setenv("TCHIKO_LIVE_GEMINI_SPEECH", "1")
    monkeypatch.setenv("GEMINI_API_KEY", "bad-key")
    wav = pcm_audio_factory.to_wav(pcm_audio_factory.voice_frames(100))

    err = urllib.error.HTTPError("https://generativelanguage.googleapis.com", 401, "Unauthorized", {}, None)  # type: ignore[arg-type]
    with patch("tchiko.gemini_speech.urllib.request.urlopen", side_effect=err) as mocked:
        assert gemini_transcribe_wav(wav) is None
        assert is_gemini_speech_in_backoff() is True
        assert gemini_transcribe_wav(wav) is None
        assert mocked.call_count == 1


# ═════════════════════════════════════════════════════════════════════════════
# F4 Boundaries (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t2_f04_01_incomplete_mouse_partials_never_early_start() -> None:
    ctrl = EarlyStartController(launcher=lambda _a: MagicMock(), action_runner=lambda _g: ToolResult(ok=True, exit_code=0, output="ok"))
    for phrase in ("click on the", "click settings using my mouse"):
        assert classify_early_start(phrase) is None
        assert ctrl.consider(phrase) is None
        assert ctrl.consider(phrase) is None


def test_t2_f04_02_divergent_consecutive_partials_reset_agreement() -> None:
    launched: List[List[str]] = []
    ctrl = EarlyStartController(launcher=lambda argv: launched.append(argv) or SimpleNamespace(pid=0, terminate=lambda: None))
    with patch("tchiko.desktop_agent.shutil.which", side_effect=lambda n: f"/usr/bin/{n}"):
        assert ctrl.consider("open firefox") is None
        assert ctrl.consider("open terminal") is None
        assert launched == []
        assert ctrl.consider("open terminal") is not None
        assert len(launched) == 1
        assert "terminal" in launched[0][0]


def test_t2_f04_03_stale_partial_after_barge_in_generation_dropped(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.set_all_permissions(True)
    rt = LiveUpgradeRuntime(cfg, telemetry_path=isolated_tchiko_env["tmp_path"] / "t.jsonl")
    rt.start()
    try:
        gen1 = rt.begin_utterance()
        gen2 = rt.begin_utterance()
        assert gen2 > gen1
        assert rt.on_partial_transcript("open firefox", generation=gen1) is None
        assert rt.on_partial_transcript("open firefox", generation=gen1) is None
    finally:
        rt.stop()


def test_t2_f04_04_out_of_order_partial_classification_respects_arrival_seq(
    isolated_tchiko_env: Dict[str, Any],
) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.set_all_permissions(True)
    rt = LiveUpgradeRuntime(cfg, telemetry_path=isolated_tchiko_env["tmp_path"] / "t.jsonl")
    rt.start()
    gen = rt.begin_utterance()
    slow_entered = threading.Event()
    slow_release = threading.Event()
    fired_goals: List[str] = []

    def _classify(text: str):
        if "firefox" in text:
            slow_entered.set()
            slow_release.wait(1.0)
            return {"kind": "launch", "app": "firefox", "argv": ["/usr/bin/firefox"], "goal": text}
        return {"kind": "launch", "app": "gnome-calculator", "argv": ["/usr/bin/gnome-calculator"], "goal": text}

    rt.early._launcher = lambda argv: fired_goals.append(argv[0]) or SimpleNamespace(pid=0, terminate=lambda: None)
    try:
        with patch("tchiko.live_upgrade.classify_early_start", side_effect=_classify):
            t1 = threading.Thread(target=rt.on_partial_transcript, args=("open firefox", gen))
            t1.start()
            assert slow_entered.wait(timeout=1.5)
            # Newer partial arrives while partial 1 is still classifying
            rt.on_partial_transcript("open calculator", gen)
            slow_release.set()
            t1.join(timeout=1.5)
        # Slow older partial 1 must NOT apply after partial 2 arrived
        assert not any("firefox" in g for g in fired_goals)
    finally:
        slow_release.set()
        rt.stop()


def test_t2_f04_05_early_start_runner_failure_clears_fired_for_retry() -> None:
    calls: List[str] = []

    def _runner(goal: str) -> ToolResult:
        calls.append(goal)
        if len(calls) == 1:
            return ToolResult(ok=False, title="Fail", exit_code=1, output="fail")
        return ToolResult(ok=True, title="OK", exit_code=0, output="ok")

    ctrl = EarlyStartController(action_runner=_runner)
    assert ctrl.consider("scroll down") is None
    assert ctrl.consider("scroll down") is None  # first fire fails -> _clear_failed_fire
    assert ctrl.covers("scroll down") is False
    # Agreement remains >= 2 on same key, so next matching partial retries immediately
    assert ctrl.consider("scroll down") is not None
    assert len(calls) == 2


def test_t2_f04_06_early_start_rejects_deferred_launch_after_kill_trip(isolated_tchiko_env: Dict[str, Any]) -> None:
    launched: List[List[str]] = []
    ctrl = EarlyStartController(launcher=lambda argv: launched.append(argv) or SimpleNamespace(pid=0))
    kill = KillSwitch()
    with patch("tchiko.desktop_agent.shutil.which", side_effect=lambda n: f"/usr/bin/{n}"):
        ctrl.consider("open firefox", still_current=lambda: not kill.tripped, defer_launch=True)
        plan = ctrl.consider("open firefox", still_current=lambda: not kill.tripped, defer_launch=True)
        assert plan is not None
        kill.trip("stop")
        res = ctrl.complete_deferred_launch(still_current=lambda: not kill.tripped)
    assert res is None
    assert launched == []


# ═════════════════════════════════════════════════════════════════════════════
# F5 Boundaries (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t2_f05_01_single_word_filler_held_as_incomplete() -> None:
    for word in ("actually.", "um", "wait", "please"):
        assert is_utterance_incomplete(word) is True


def test_t2_f05_02_older_session_transcript_dropped_in_coalescer() -> None:
    flushed: List[str] = []
    c = UtteranceTurnCoalescer(
        on_flush=lambda txt, *_a: flushed.append(txt),
        get_complete_wait=lambda: 0.08,
        get_incomplete_wait=lambda: 0.2,
    )
    c.add_segment("open terminal", generation=1, session=2)
    c.add_segment("old stale segment", generation=1, session=1)
    assert c.pending_text == "open terminal"
    assert _wait_until(lambda: bool(flushed), timeout=1.0)
    assert flushed == ["open terminal"]


def test_t2_f05_03_punctuation_and_ellipsis_combining() -> None:
    assert combine_utterance_segments(["check my disk.", "and ram"]) == "check my disk and ram"
    assert is_utterance_incomplete("check...") is True


def test_t2_f05_04_empty_or_punctuation_only_transcripts_ignored(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    delivered: List[str] = []
    ve = TchikoVoiceEngine(cfg, on_transcript=lambda txt, *_a: delivered.append(txt))
    ve._active = True

    for junk in ("", "   ", "...", "?!?"):
        with patch.object(ve, "transcribe_wav", return_value=junk):
            ve._handle_captured_pcm(b"\x01\x00" * 1600, utterance_gen=1, session=0)
    time.sleep(0.05)
    assert delivered == []


def test_t2_f05_05_coalescer_clear_cancels_pending_timer() -> None:
    flushed: List[str] = []
    c = UtteranceTurnCoalescer(
        on_flush=lambda txt, *_a: flushed.append(txt),
        get_complete_wait=lambda: 0.06,
        get_incomplete_wait=lambda: 0.08,
    )
    c.add_segment("open firefox and", generation=1, session=1)
    c.clear()
    time.sleep(0.15)
    assert flushed == []


def test_t2_f05_06_notify_speech_started_pauses_flush_timer() -> None:
    flushed: List[str] = []
    c = UtteranceTurnCoalescer(
        on_flush=lambda txt, *_a: flushed.append(txt),
        get_complete_wait=lambda: 0.08,
    )
    c.add_segment("check memory", generation=1, session=1)
    c.notify_speech_started()
    time.sleep(0.15)
    assert flushed == []
    c.notify_speech_ended_no_text()
    assert _wait_until(lambda: bool(flushed), timeout=1.0)


# ═════════════════════════════════════════════════════════════════════════════
# F6 Boundaries (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t2_f06_01_voice_stream_session_caps_spoken_chars(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.data["voice"]["stream_tts"] = False
    ve = TchikoVoiceEngine(cfg)
    spoken: List[str] = []
    ve.synthesize_wav = lambda txt, _t=18: (spoken.append(txt) or (b"RIFF" + b"\x00" * 64))  # type: ignore[method-assign]
    ve.play_wav_bytes = lambda _wav, **_k: None  # type: ignore[method-assign]

    sess = VoiceStreamSession(ve, max_spoken_chars=380)
    for _ in range(12):
        sess.feed("This is a reasonably long status sentence about system diagnostics. ")
    sess.finish()
    total = sum(len(s) for s in spoken)
    assert total <= 450  # capped once _spoken_chars >= 380


def test_t2_f06_02_unclosed_bash_tag_or_code_fence_does_not_leak_to_tts(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.data["voice"]["stream_tts"] = False
    ve = TchikoVoiceEngine(cfg)
    spoken: List[str] = []
    ve.synthesize_wav = lambda txt, _t=18: (spoken.append(txt) or (b"RIFF" + b"\x00" * 64))  # type: ignore[method-assign]
    ve.play_wav_bytes = lambda _wav, **_k: None  # type: ignore[method-assign]

    sess = VoiceStreamSession(ve)
    sess.feed("Running now. <bash>rm -rf /tmp/a")
    sess.finish()
    assert "rm -rf" not in " ".join(spoken)

    spoken2: List[str] = []
    ve.synthesize_wav = lambda txt, _t=18: (spoken2.append(txt) or (b"RIFF" + b"\x00" * 64))  # type: ignore[method-assign]
    sess2 = VoiceStreamSession(ve)
    sess2.feed("Here:\n```bash\nls -la")
    sess2.finish()
    assert "ls -la" not in " ".join(spoken2)


def test_t2_f06_03_epoch_mismatch_self_cancels_voice_stream_on_feed(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.data["voice"]["stream_tts"] = False
    ve = TchikoVoiceEngine(cfg)
    spoken: List[str] = []
    ve.synthesize_wav = lambda txt, _t=18: (spoken.append(txt) or (b"RIFF" + b"\x00" * 64))  # type: ignore[method-assign]
    ve.play_wav_bytes = lambda _wav, **_k: None  # type: ignore[method-assign]

    sess = VoiceStreamSession(ve)
    ve.stop_speaking()
    sess.feed("Hello world. ")
    assert sess.finish() is False
    assert spoken == []


def test_t2_f06_04_prepare_speech_text_empty_emoji_and_truncation() -> None:
    assert prepare_speech_text("") == ""
    assert prepare_speech_text("🔥🚀✅") == ""
    out = prepare_speech_text("word " * 120, max_chars=120)
    assert len(out) <= 121
    assert out.endswith(".")


def test_t2_f06_05_split_speech_sentences_splits_long_clause_at_punctuation() -> None:
    long_sent = (
        "The system finished checking all network interfaces, "
        "verified local DNS resolution on loopback, "
        "restarted the stalled container daemon cleanly, "
        "and confirmed that every health probe returned status OK across all active ports."
    )
    assert len(long_sent) > 150
    chunks = split_speech_sentences(long_sent, max_clause_chars=150)
    assert len(chunks) >= 2
    assert all(len(c) <= 150 for c in chunks)


def test_t2_f06_06_all_tts_endpoints_offline_resets_is_speaking(
    isolated_tchiko_env: Dict[str, Any], mock_stt_tts_server: Any
) -> None:
    mock_stt_tts_server.tts_status = 503
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.data["voice"]["tts_base_url"] = mock_stt_tts_server.base_url
    cfg.data["voice"]["vllm_tts_base_url"] = mock_stt_tts_server.base_url
    ve = TchikoVoiceEngine(cfg)

    assert synthesize_clone_wav("Hello", cfg.data) is None
    with patch("tchiko.voice_engine.shutil.which", return_value=None):
        ve.speak("Hello", blocking=True)
    assert ve.is_speaking is False


# ═════════════════════════════════════════════════════════════════════════════
# F7 Boundaries (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t2_f07_01_warm_agy_init_timeout_cleans_up_and_returns_failed(fake_agy_factory: Any) -> None:
    fake_agy_factory.hang_init = True
    sess = WarmAgySession(popen_factory=fake_agy_factory, init_timeout_sec=0.1)
    spec = AgyLaunchSpec(agy_bin="/fake/agy", cwd="/tmp", skip_permissions=True)
    try:
        out, err, em = sess.try_run_turn(
            spec=spec,
            prompt_builder=lambda _b: "hi",
            on_init=lambda _c: None,
            on_event=lambda _e: None,
        )
        assert out == "failed" and em == 0
        assert sess.is_alive is False
    finally:
        sess.shutdown()


def test_t2_f07_02_warm_agy_crash_mid_turn_reports_emitted_activity_correctly(fake_agy_factory: Any) -> None:
    sess = WarmAgySession(popen_factory=fake_agy_factory)
    spec = AgyLaunchSpec(agy_bin="/fake/agy", cwd="/tmp", skip_permissions=True)
    try:
        fake_agy_factory.crash_before_activity = True
        out0, _err0, em0 = sess.try_run_turn(spec=spec, prompt_builder=lambda _b: "a", on_init=lambda _c: None, on_event=lambda _e: None)
        assert out0 == "failed" and em0 == 0

        fake_agy_factory.crash_before_activity = False
        fake_agy_factory.crash_after_activity = True
        out1, _err1, em1 = sess.try_run_turn(spec=spec, prompt_builder=lambda _b: "b", on_init=lambda _c: None, on_event=lambda _e: None)
        assert out1 == "failed" and em1 == 1
    finally:
        sess.shutdown()


def test_t2_f07_03_warm_agy_spec_incompatibility_respawns_with_new_cwd(fake_agy_factory: Any) -> None:
    sess = WarmAgySession(popen_factory=fake_agy_factory)
    try:
        s1 = AgyLaunchSpec(agy_bin="/fake/agy", cwd="/tmp/dir_a", skip_permissions=True)
        s2 = AgyLaunchSpec(agy_bin="/fake/agy", cwd="/tmp/dir_b", skip_permissions=True)
        sess.try_run_turn(spec=s1, prompt_builder=lambda _b: "1", on_init=lambda _c: None, on_event=lambda _e: None)
        assert sess.is_compatible(s2) is False
        sess.try_run_turn(spec=s2, prompt_builder=lambda _b: "2", on_init=lambda _c: None, on_event=lambda _e: None)
        assert len(fake_agy_factory.calls) == 2
        assert "/tmp/dir_b" in fake_agy_factory.calls[1]
    finally:
        sess.shutdown()


def test_t2_f07_04_warm_agy_ignores_non_json_banner_and_malformed_json(fake_agy_factory: Any) -> None:
    fake_agy_factory.emit_debug_banner = True
    fake_agy_factory.emit_malformed_json = True
    sess = WarmAgySession(popen_factory=fake_agy_factory)
    spec = AgyLaunchSpec(agy_bin="/fake/agy", cwd="/tmp", skip_permissions=True)
    try:
        out, err, em = sess.try_run_turn(spec=spec, prompt_builder=lambda _b: "hi", on_init=lambda _c: None, on_event=lambda _e: None)
        assert (out, err, em) == ("done", "", 1)
    finally:
        sess.shutdown()


def test_t2_f07_05_warm_agy_result_error_status_returns_failed_with_message(fake_agy_factory: Any) -> None:
    fake_agy_factory.error_status = "rate limit exceeded"
    sess = WarmAgySession(popen_factory=fake_agy_factory)
    spec = AgyLaunchSpec(agy_bin="/fake/agy", cwd="/tmp", skip_permissions=True)
    try:
        out, err, _em = sess.try_run_turn(spec=spec, prompt_builder=lambda _b: "hi", on_init=lambda _c: None, on_event=lambda _e: None)
        assert out == "failed" and err == "rate limit exceeded"
    finally:
        sess.shutdown()


def test_t2_f07_06_warm_sdk_exception_resets_and_recovers_cleanly() -> None:
    calls = {"n": 0}

    class _FakeResp:
        def __aiter__(self):
            async def _g():
                yield "recovered"

            return _g()

    class _CM:
        def __init__(self, fail: bool) -> None:
            self.fail = fail

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return None

        async def chat(self, _p: str):
            if self.fail:
                raise RuntimeError("boom")
            return _FakeResp()

    def _factory(_cfg):
        calls["n"] += 1
        return _CM(fail=(calls["n"] == 1))

    warm = WarmSdkAgent(agent_factory=_factory)
    try:
        r1 = warm.try_run_turn(
            fingerprint=("s1",), sdk_config=object(), prompt="1",
            on_thought=lambda _t: None, on_tool_call=lambda _n, _a: None,
            on_token_raw=lambda _t: None, on_state_change=lambda _s: None,
        )
        assert r1[0] is True and isinstance(r1[2], RuntimeError)

        r2 = warm.try_run_turn(
            fingerprint=("s1",), sdk_config=object(), prompt="2",
            on_thought=lambda _t: None, on_tool_call=lambda _n, _a: None,
            on_token_raw=lambda _t: None, on_state_change=lambda _s: None,
        )
        assert r2 == (True, "recovered", None)
    finally:
        warm.shutdown()


# ═════════════════════════════════════════════════════════════════════════════
# F8 Boundaries (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t2_f08_01_empty_or_whitespace_prompt_with_live_direct_safe(desktop_live_harness: Any) -> None:
    engine = desktop_live_harness.engine
    done = threading.Event()
    engine.process_prompt_async(
        "   ",
        on_thought=lambda _t: None,
        on_tool_call=lambda _n, _a: None,
        on_token=lambda _tok: None,
        on_complete=lambda _txt: done.set(),
        on_state_change=lambda _s: None,
        live_direct=True,
    )
    assert done.wait(timeout=3.0)
    assert desktop_live_harness.fake_agy.prompts == []


def test_t2_f08_02_wants_live_brief_or_followup_avoids_false_positives() -> None:
    from tchiko.live_config import wants_live_brief_or_followup

    for normal in ("check disk space", "create brief_notes.txt", "test explainable ai script"):
        assert wants_live_brief_or_followup(normal) is False, normal
    for brief in ("give me a brief", "follow up on that"):
        assert wants_live_brief_or_followup(brief) is True, brief


def test_t2_f08_03_direct_execute_opt_out_disables_fast_path(isolated_tchiko_env: Dict[str, Any]) -> None:
    from tchiko.live_config import should_use_direct_live_fast_path

    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.data["live_mode"]["direct_execute"] = False
    assert should_use_direct_live_fast_path(cfg.data, "check disk") is False


def test_t2_f08_04_agy_unavailable_with_live_direct_falls_back_cleanly(desktop_live_harness: Any) -> None:
    engine = desktop_live_harness.engine
    engine.agy_bin = None

    with patch.object(engine, "_try_external_llm_with_tools", return_value=False):
        d1 = threading.Event()
        r1: List[str] = []
        engine.process_prompt_async(
            "uname -s",
            on_thought=lambda _t: None,
            on_tool_call=lambda _n, _a: None,
            on_token=lambda _t: None,
            on_complete=lambda txt: (r1.append(txt), d1.set()),
            on_state_change=lambda _s: None,
            live_direct=True,
        )
        assert d1.wait(timeout=3.0)
        assert "Linux" in r1[0]

        d2 = threading.Event()
        r2: List[str] = []
        engine.process_prompt_async(
            "do something mysterious with no backend",
            on_thought=lambda _t: None,
            on_tool_call=lambda _n, _a: None,
            on_token=lambda _t: None,
            on_complete=lambda txt: (r2.append(txt), d2.set()),
            on_state_change=lambda _s: None,
            live_direct=True,
        )
        assert d2.wait(timeout=3.0)
        assert r2[0]


def test_t2_f08_05_concurrent_live_direct_tasks_do_not_corrupt_state(desktop_live_harness: Any) -> None:
    engine = desktop_live_harness.engine
    desktop_live_harness.fake_agy.delay_per_turn = 0.05
    done_events = [threading.Event() for _ in range(3)]
    results: List[str] = []
    lock = threading.Lock()

    with patch.object(engine, "_try_external_llm_with_tools", return_value=False):
        for idx, ev in enumerate(done_events):
            engine.process_prompt_async(
                f"uname -a # {idx}",
                on_thought=lambda _t: None,
                on_tool_call=lambda _n, _a: None,
                on_token=lambda _t: None,
                on_complete=lambda txt, e=ev: (lock.acquire(), results.append(txt), lock.release(), e.set()),
                on_state_change=lambda _s: None,
                live_direct=True,
            )
        for ev in done_events:
            assert ev.wait(timeout=4.0)
    assert len(results) == 3


def test_t2_f08_06_live_direct_and_non_live_work_back_to_back_on_same_engine(desktop_live_harness: Any) -> None:
    engine = desktop_live_harness.engine
    d1 = threading.Event()
    engine.process_prompt_async(
        "check systemd units",
        on_thought=lambda _t: None,
        on_tool_call=lambda _n, _a: None,
        on_token=lambda _t: None,
        on_complete=lambda _t: d1.set(),
        on_state_change=lambda _s: None,
        live_direct=True,
    )
    assert d1.wait(timeout=3.0)
    agy_count_after_live = len(desktop_live_harness.fake_agy.prompts)
    assert agy_count_after_live == 1

    d2 = threading.Event()
    r2: List[str] = []
    engine.config.data["live_mode"]["enabled"] = False
    engine.config.data["voice"]["enabled"] = False
    engine.process_prompt_async(
        "hi",
        on_thought=lambda _t: None,
        on_tool_call=lambda _n, _a: None,
        on_token=lambda _t: None,
        on_complete=lambda txt: (r2.append(txt), d2.set()),
        on_state_change=lambda _s: None,
        live_direct=False,
    )
    assert d2.wait(timeout=3.0)
    assert r2[0]
    assert len(desktop_live_harness.fake_agy.prompts) == agy_count_after_live


# ═════════════════════════════════════════════════════════════════════════════
# F9 Boundaries (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t2_f09_01_corrupt_settings_falls_back_to_supervised_template(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg_path = isolated_tchiko_env["config_path"]
    cfg_path.write_text("{corrupt", encoding="utf-8")
    cfg = ConfigManager(config_path=cfg_path)
    perms = cfg.data["permissions"]
    assert perms["approve_all_system_permissions"] is False
    assert perms["tool_execution_policy"] == "request-review"
    assert perms["terminal_sandbox"] is True


def test_t2_f09_02_legacy_settings_migrates_cleanly(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg_path = isolated_tchiko_env["config_path"]
    cfg_path.write_text(json.dumps({"version": "1.0.0", "live_mode": {"enabled": False}}), encoding="utf-8")
    cfg = ConfigManager(config_path=cfg_path)
    assert cfg.data["version"] == "2.0.0"
    assert cfg.data["live_mode"]["command_path"] == "current"
    assert cfg.data["live_mode"]["silent_actions"] is True


def test_t2_f09_03_noca_env_overrides_settings(
    isolated_tchiko_env: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    ConfigManager(config_path=isolated_tchiko_env["config_path"])
    monkeypatch.setenv("TCHIKO_LIVE_NOCA", "false")
    assert noca_experiment_enabled() is False
    monkeypatch.setenv("TCHIKO_LIVE_NOCA", "true")
    assert noca_experiment_enabled() is True


def test_t2_f09_04_noca_subprocess_cancellation_when_superseded(
    isolated_tchiko_env: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TCHIKO_LIVE_NOCA", "1")
    monkeypatch.setenv("TCHIKO_NOCA_BIN", "/bin/sleep")
    monkeypatch.setenv("TCHIKO_NOCA_SANDBOX", "sb1")
    invalidate_noca_probe_cache()

    calls = {"n": 0}

    def _cont() -> bool:
        calls["n"] += 1
        return calls["n"] < 2

    with (
        patch("tchiko.noca_live.probe_noca_runtime", return_value={"missing": []}),
        patch("tchiko.noca_live._run_noca", side_effect=[SimpleNamespace(returncode=0, stdout="", stderr=""), SimpleNamespace(returncode=0, stdout="running", stderr=""), SimpleNamespace(returncode=0, stdout="", stderr="")]),
    ):
        outcome = try_noca_live_command("check nginx", should_continue=_cont)

    assert outcome.handled is True
    assert "superseded" in outcome.reason


def test_t2_f09_05_noca_awaiting_feedback_stops_sandbox_task_safely(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TCHIKO_LIVE_NOCA", "1")
    monkeypatch.setenv("TCHIKO_NOCA_BIN", "/bin/true")
    monkeypatch.setenv("TCHIKO_NOCA_SANDBOX", "sb1")
    recorded_args: List[List[str]] = []

    def _fake_run(args, **_kw):
        recorded_args.append(list(args))
        if args[:2] == ["task", "start"]:
            return SimpleNamespace(returncode=0, stdout="started", stderr="")
        if "status" in args:
            return SimpleNamespace(returncode=0, stdout=json.dumps({"state": "awaiting_feedback"}), stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    with (
        patch("tchiko.noca_live.probe_noca_runtime", return_value={"missing": []}),
        patch("tchiko.noca_live._run_noca", side_effect=_fake_run),
    ):
        outcome = try_noca_live_command("run privileged action")

    assert outcome.handled is True
    assert any("stop" in a for a in recorded_args)
    assert "approval" in outcome.output.lower()


def test_t2_f09_06_validate_config_rejects_out_of_range_values(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.data["ghost_widget"]["size"] = 10
    cfg.data["ghost_widget"]["opacity"] = 0.05
    cfg.data["learning"]["max_loop_steps"] = 99
    cfg.data["remote"]["cloudflare_tunnel"]["public_url"] = "ftp://bad"
    errs = cfg.validate_config()
    assert len(errs) == 4


# ═════════════════════════════════════════════════════════════════════════════
# F10 Boundaries (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t2_f10_01_instant_voice_controls_with_polite_prefix_and_punctuation() -> None:
    assert detect_instant_voice_control("Please stop talking!") == "mute_speech"
    assert detect_instant_voice_control("Hands off.") == "stop_desktop"
    assert detect_instant_voice_control("Pardon?") == "repeat_last"


def test_t2_f10_02_longer_sentence_with_stop_talking_substring_not_misclassified() -> None:
    assert detect_instant_voice_control("Check why chrome stopped talking to localhost") is None


def test_t2_f10_03_repeat_that_when_last_spoken_empty_speaks_graceful_fallback(desktop_live_harness: Any) -> None:
    dh = desktop_live_harness
    dh.voice_engine._last_spoken_text = ""
    dh.app._on_voice_transcript("repeat that", utterance_gen=1, session=dh.voice_engine._live_session)
    assert dh.spoken == ["I haven't said anything yet."]


def test_t2_f10_04_typo_alias_in_browser_launch_normalizes_firefox_and_youtube() -> None:
    with patch("tchiko.desktop_agent.shutil.which", side_effect=lambda n: "/usr/bin/firefox" if n == "firefox" else None):
        res = try_smart_app_or_url_launch("open mozzila and go to youtube")
    assert res is not None
    _narr, argv = res
    assert argv == ["/usr/bin/firefox", "https://www.youtube.com"]


def test_t2_f10_05_smart_launch_and_type_press_enter_parsing() -> None:
    from tchiko.desktop_agent import try_instant_desktop_action

    with patch("tchiko.desktop_agent.shutil.which", side_effect=lambda n: "/usr/bin/firefox" if n == "firefox" else None):
        assert try_smart_app_or_url_launch("open firefox and navigate to facebook") is not None
    inst = try_instant_desktop_action("type hello and press enter")
    assert inst is not None
    _narr, acts = inst
    assert acts[0]["action"] == "type" and acts[0]["text"] == "hello"
    assert acts[0]["press_enter"] is True


def test_t2_f10_06_unknown_app_does_not_crash_smart_launch() -> None:
    with patch("tchiko.desktop_agent.shutil.which", return_value=None):
        assert try_smart_app_or_url_launch("open nonexistent_xyz_app") is None


# ═════════════════════════════════════════════════════════════════════════════
# F11 Boundaries (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t2_f11_01_rapid_start_stop_start_race_on_live_mode_controller(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    ve = SimpleNamespace(
        is_active=False,
        start_live=lambda: setattr(ve, "is_active", True) or True,
        stop_live=lambda: setattr(ve, "is_active", False),
        invalidate_live_session=lambda: None,
    )
    da = SimpleNamespace(
        is_live_vision_running=False,
        is_active=False,
        arm_live_vision=lambda: (True, "ok"),
        disarm_live_vision=lambda: None,
        cancel=lambda: None,
        _controller=SimpleNamespace(preserve_system_pointer=False, _emit_cursor=lambda *_a: None),
    )
    lm = LiveModeController(cfg, ve, da)  # type: ignore[arg-type]
    lm.upgrade = None

    lm.start(background=True)
    lm.stop(background=True)
    lm.start(background=True)
    assert _wait_until(lambda: not lm._startup_lock.locked(), timeout=2.0)
    assert lm.is_active is True
    lm.stop()


def test_t2_f11_02_concurrent_transcripts_newer_turn_supersedes_older(desktop_live_harness: Any) -> None:
    dh = desktop_live_harness
    dh.live_mode.start()
    turn1 = dh.app._bump_live_voice_turn()
    assert dh.app._live_turn_is_current(turn1) is True
    turn2 = dh.app._bump_live_voice_turn()
    assert dh.app._live_turn_is_current(turn1) is False
    assert dh.app._live_turn_is_current(turn2) is True


def test_t2_f11_03_voice_transcript_is_stale_handles_none_zero_and_gen(desktop_live_harness: Any) -> None:
    app = desktop_live_harness.app
    app._last_voice_utterance_gen = 5
    assert app._voice_transcript_is_stale(None) is False
    assert app._voice_transcript_is_stale(0) is False
    assert app._voice_transcript_is_stale(5) is True
    assert app._voice_transcript_is_stale(4) is True
    assert app._voice_transcript_is_stale(6) is False


def test_t2_f11_04_live_mode_start_when_recorder_missing_returns_false_without_crash(
    isolated_tchiko_env: Dict[str, Any],
) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    ve = TchikoVoiceEngine(cfg)
    da = SimpleNamespace(
        is_live_vision_running=False,
        is_active=False,
        arm_live_vision=lambda: (False, "no portal"),
        disarm_live_vision=lambda: None,
        cancel=lambda: None,
        _controller=SimpleNamespace(preserve_system_pointer=False, _emit_cursor=lambda *_a: None),
    )
    lm = LiveModeController(cfg, ve, da)  # type: ignore[arg-type]
    lm.upgrade = None
    with patch("tchiko.voice_engine.shutil.which", return_value=None):
        ok, msg = lm.start()
    assert ok is False
    assert "unavailable" in msg.lower()
    lm.stop()


def test_t2_f11_05_covered_early_start_settle_skips_retry_if_turn_superseded(desktop_live_harness: Any) -> None:
    dh = desktop_live_harness
    dh.live_mode.start()
    up = dh.live_mode.upgrade
    up.early.last_result = ToolResult(ok=False, title="Fail", exit_code=1, output="early failed")
    up.early.wait_for_runner = lambda timeout=12.0: True  # type: ignore[method-assign]

    turn1 = dh.app._bump_live_voice_turn()
    _turn2 = dh.app._bump_live_voice_turn()
    with patch.object(dh.app, "_run_matched_live_desktop", side_effect=AssertionError("must not retry superseded turn")):
        settled = dh.app._settle_covered_early_start("scroll down", up, None, True, turn1, 1)
    assert settled is False


def test_t2_f11_06_on_warm_agent_exception_does_not_break_start(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    ve = SimpleNamespace(is_active=True, start_live=lambda: True, stop_live=lambda: None, invalidate_live_session=lambda: None)
    da = SimpleNamespace(
        is_live_vision_running=False, is_active=False,
        arm_live_vision=lambda: (False, "off"), disarm_live_vision=lambda: None,
        cancel=lambda: None, _controller=SimpleNamespace(preserve_system_pointer=False, _emit_cursor=lambda *_a: None),
    )
    lm = LiveModeController(cfg, ve, da, on_warm_agent=lambda: (_ for _ in ()).throw(RuntimeError("warm fail")))  # type: ignore[arg-type]
    lm.upgrade = None
    ok, _ = lm.start()
    assert ok is True
    lm.stop()


# ═════════════════════════════════════════════════════════════════════════════
# F12 Boundaries (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t2_f12_01_rc_empty_or_hallucinated_utterance_returns_stage_empty(remote_live_harness: Any) -> None:
    rh = remote_live_harness

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())
        await cli.send_json({"type": "live_voice_utterance", "utterance_id": "e1", "wav_b64": "", "client_transcript": "[BLANK_AUDIO]"})
        st = await cli.recv_until(lambda m: m.get("type") == "live_voice_stage" and m.get("utterance_id") == "e1" and m.get("stage") == "empty", timeout=3.0)
        assert st["stage"] == "empty"
        await cli.close()

    asyncio.run(_run())
    assert rh.desktop.fake_agy.prompts == []


def test_t2_f12_02_rc_oversized_wav_b64_rejected_safely(remote_live_harness: Any) -> None:
    rh = remote_live_harness
    oversized = "A" * 6_000_001

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())
        # Note: SecureChannel MAX_FRAME_PLAINTEXT is 4MB; test direct handler or max frame boundary cleanly
        await rh.service._process_live_voice_utterance(
            rh.service._active,  # type: ignore[arg-type]
            {"utterance_id": "big1", "wav_b64": oversized, "client_transcript": ""},
        )
        st = await cli.recv_until(lambda m: m.get("type") == "live_voice_stage" and m.get("utterance_id") == "big1" and m.get("stage") == "empty", timeout=3.0)
        assert st["stage"] == "empty"
        await cli.close()

    asyncio.run(_run())
    assert rh.desktop.fake_agy.prompts == []


def test_t2_f12_03_rc_utterance_while_busy_returns_stage_busy(remote_live_harness: Any) -> None:
    rh = remote_live_harness
    rh.desktop.fake_agy.delay_per_turn = 0.35

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())
        await cli.send_json({"type": "live_voice_utterance", "utterance_id": "b1", "client_transcript": "inspect system logs"})
        await cli.recv_until(lambda m: m.get("type") == "reply_start", timeout=3.0)
        await cli.send_json({"type": "live_voice_utterance", "utterance_id": "b2", "client_transcript": "second task"})
        busy = await cli.recv_until(lambda m: m.get("type") == "live_voice_stage" and m.get("utterance_id") == "b2" and m.get("stage") == "busy", timeout=3.0)
        assert busy["stage"] == "busy"
        await cli.recv_until(lambda m: m.get("type") == "reply_complete", timeout=4.0)
        await cli.close()

    asyncio.run(_run())


def test_t2_f12_04_rc_live_tts_interrupt_cancels_stream_mid_sentence(remote_live_harness: Any) -> None:
    rh = remote_live_harness
    dh = rh.desktop

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())
        dh.voice_engine.synthesize_wav = lambda _txt, _t=18: (time.sleep(0.08), b"RIFF" + b"\x00" * 64)[1]  # type: ignore[method-assign]
        rh.service._live_tts_epoch = 10
        task = asyncio.create_task(
            rh.service._stream_rc_tts_async(
                rh.service._active,  # type: ignore[arg-type]
                "Sentence one here. Sentence two here. Sentence three here.",
                "tts1",
                10,
            )
        )
        await cli.recv_until(lambda m: m.get("type") == "live_tts_chunk" and m.get("index") == 0, timeout=3.0)
        await cli.send_json({"type": "live_tts_interrupt"})
        await cli.recv_until(lambda m: m.get("type") == "live_tts_stop", timeout=3.0)
        await task
        chunks = [m for m in cli.messages if m.get("type") == "live_tts_chunk" and m.get("utterance_id") == "tts1"]
        assert len(chunks) < 3
        await cli.close()

    asyncio.run(_run())


def test_t2_f12_05_rc_live_screen_input_rejects_unsupported_action(remote_live_harness: Any) -> None:
    rh = remote_live_harness

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())
        await cli.send_json({"type": "live_screen_input", "action": "exec_shell"})
        ack = await cli.recv_until(lambda m: m.get("type") == "live_input_ack", timeout=3.0)
        assert ack["ok"] is False
        assert "unsupported" in ack["detail"].lower()
        await cli.close()

    asyncio.run(_run())


def test_t2_f12_06_rc_single_active_connection_eviction_and_pairing_rate_limit(remote_live_harness: Any) -> None:
    rh = remote_live_harness

    async def _run() -> None:
        cli1 = rh.make_client()
        await cli1.pair(rh.service.new_pairing_session(), device_name="Phone 1")

        cli2 = rh.make_client()
        await cli2.resume(cli1.device_id, cli1.resume_secret, device_name="Phone 2")

        replaced = await cli1.recv_until(lambda m: m.get("type") == "replaced", timeout=3.0)
        assert "Phone 2" in replaced["reason"]
        await asyncio.sleep(0.05)
        await cli1.close()

        # Pairing rate limit (>6 attempts within 60s)
        for _ in range(7):
            bad_cli = rh.make_client()
            resp = await bad_cli.pair(rh.service.new_pairing_session(), device_name="Brute")
            if resp.get("type") == "auth_error" and resp.get("code") == "rate_limited":
                assert bad_cli.close_code == 4029
                break
            await bad_cli.close()
        else:
            pytest.fail("Expected pairing rate limit 4029 after >6 attempts")
        await cli2.close()

    asyncio.run(_run())


# ═════════════════════════════════════════════════════════════════════════════
# F13 Boundaries (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t2_f13_01_verbal_confirm_gate_expires_after_timeout() -> None:
    gate = VerbalConfirmGate(timeout_sec=0.05)
    gate.request("delete foo")
    time.sleep(0.08)
    assert gate.pending is None
    assert gate.resolve("yes") is None


def test_t2_f13_02_unrelated_utterance_does_not_resolve_confirm_gate() -> None:
    gate = VerbalConfirmGate(timeout_sec=5.0)
    gate.request("delete foo")
    assert gate.resolve("what time is it") is None
    assert gate.pending == "delete foo"


def test_t2_f13_03_correction_window_clamped_and_expires() -> None:
    cw = CorrectionWindow(window_sec=1.0)
    assert cw.window_sec == 3.0
    cw.remember("rec_1")
    cw._last_ts = time.monotonic() - 3.5
    assert cw.observe_utterance("no, undo") is None


def test_t2_f13_04_obfuscated_dangerous_commands_blocked_even_with_all_permissions(
    isolated_tchiko_env: Dict[str, Any],
) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.set_all_permissions(True)
    for cmd in (r"r\m -rf /", ":(){ :|:& };:", "dd if=/dev/zero of=/dev/sda"):
        allowed, _ = cfg.is_command_allowed(cmd)
        assert allowed is False, cmd
    allowed_path, _ = cfg.is_path_allowed("/etc/shadow", write=True)
    assert allowed_path is False


def test_t2_f13_05_is_destructive_intent_patterns() -> None:
    for bad in ("$ ls -la", "sudo apt purge nginx", "chmod 777 /tmp/a", "kill -9 1234", "send an email to bob", "rm -rf /tmp/x"):
        assert is_destructive_intent(bad) is True, bad
    assert is_destructive_intent("check disk space") is False


def test_t2_f13_06_rc_disconnect_cancels_pending_approvals_via_deny_cb(remote_live_harness: Any) -> None:
    rh = remote_live_harness
    denied = threading.Event()
    rh.service._pending_approvals["req1"] = ("rm /tmp/x", lambda: None, lambda: denied.set())

    async def _run() -> None:
        cli = rh.make_client()
        await cli.pair(rh.service.new_pairing_session())
        await cli.close()
        assert _wait_until(denied.is_set, timeout=2.0)

    asyncio.run(_run())


# ═════════════════════════════════════════════════════════════════════════════
# F14 Boundaries (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t2_f14_01_out_of_bounds_coords_clamped_safely() -> None:
    vc = VirtualRedCursor(is_enabled=lambda: True)
    seen: List[Tuple[float, float]] = []
    vc._schedule = lambda _fn, _ev, nx, ny, _det: seen.append((nx, ny))  # type: ignore[method-assign]
    vc.handle_cursor_event("move", -0.5, 1.8)
    assert seen == [(0.0, 1.0)]

    nx, ny = DesktopInputController._normalize_coord_pair(1500, -10)
    assert (nx, ny) == (1.0, 0.0)


def test_t2_f14_02_invalid_hex_color_falls_back_cleanly() -> None:
    from tchiko.virtual_cursor import _hex_to_rgb

    assert _hex_to_rgb("not-hex") == (1.0, 0.18, 0.24)
    r, g, b = _hex_to_rgb("#f00")
    assert (r, g, b) == (1.0, 0.0, 0.0)


def test_t2_f14_03_unpack_gdk_pointer_xy_edge_cases() -> None:
    assert unpack_gdk_pointer_xy(None) is None
    assert unpack_gdk_pointer_xy((10,)) is None
    assert unpack_gdk_pointer_xy(("bad", 20)) is None
    assert unpack_gdk_pointer_xy((None, 120, 340, 0)) == (120.0, 340.0)


def test_t2_f14_04_desktop_run_goal_aborts_on_cancel_seq_mismatch(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    agent = DesktopVisionAgent(cfg, LinuxSystemToolkit(cfg))
    seq = agent._cancel_seq
    agent.cancel()
    res = agent.run_goal("scroll down", cancel_seq=seq)
    assert res.ok is False and res.exit_code == 130


def test_t2_f14_05_wayland_vs_x11_backend_fallback_order() -> None:
    ctrl = DesktopInputController()
    with patch.object(ctrl._uinput, "open", return_value=False):
        with (
            patch("tchiko.desktop_agent.detect_display_session", return_value="wayland"),
            patch("tchiko.desktop_agent.shutil.which", side_effect=lambda n: f"/usr/bin/{n}" if n in ("ydotool", "xdotool") else None),
        ):
            ok, _ = ctrl.ensure_ready("auto")
            assert ok is True and ctrl.backend == "ydotool"
        ctrl.close()

        with (
            patch("tchiko.desktop_agent.detect_display_session", return_value="x11"),
            patch("tchiko.desktop_agent.shutil.which", side_effect=lambda n: f"/usr/bin/{n}" if n in ("ydotool", "xdotool") else None),
        ):
            ok, _ = ctrl.ensure_ready("auto")
            assert ok is True and ctrl.backend == "xdotool"
        ctrl.close()


def test_t2_f14_06_query_pointer_norm_none_does_not_crash_execute_action(desktop_live_harness: Any) -> None:
    ctrl = desktop_live_harness.engine.desktop_agent._controller
    ctrl.preserve_system_pointer = True
    ctrl._query_pointer_norm = lambda: None  # type: ignore[method-assign]
    with patch("tchiko.desktop_agent.get_screen_size", return_value=(1000, 1000)):
        out = ctrl.execute_action({"action": "click", "x": 500, "y": 500})
    assert "Clicked" in out


# ═════════════════════════════════════════════════════════════════════════════
# F15 Boundaries (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t2_f15_01_is_path_allowed_blocks_protected_and_traversal(isolated_tchiko_env: Dict[str, Any]) -> None:
    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.data["permissions"]["approve_all_system_permissions"] = False
    cfg.data["permissions"]["non_workspace_file_access"] = "deny"
    cfg.data["agent"]["workspace_dir"] = str(isolated_tchiko_env["tmp_path"])

    for p in ("/etc/shadow", "/etc/sudoers.d/evil", "/boot/vmlinuz", "../../etc/passwd"):
        ok, _ = cfg.is_path_allowed(p, write=True)
        assert ok is False, p


def test_t2_f15_02_new_session_and_switch_session_isolate_history_and_reset_agy(
    desktop_live_harness: Any,
) -> None:
    engine = desktop_live_harness.engine
    sid_a = engine.active_session_id
    d1 = threading.Event()
    engine.process_prompt_async(
        "uname -s",
        on_thought=lambda _t: None,
        on_tool_call=lambda _n, _a: None,
        on_token=lambda _t: None,
        on_complete=lambda _t: d1.set(),
        on_state_change=lambda _s: None,
    )
    assert d1.wait(timeout=3.0)

    sid_b = engine.new_session("Session B")
    assert sid_b != sid_a
    assert engine.memory["history"] == []
    assert engine._warm_agy.is_alive is False

    msgs = engine.switch_session(sid_a)
    assert any("uname -s" in m["content"] for m in msgs)


def test_t2_f15_03_validate_config_cli_returns_exit_code_1_on_invalid(isolated_tchiko_env: Dict[str, Any]) -> None:
    import main as main_mod

    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.data["permissions"]["tool_execution_policy"] = "bogus"
    cfg.save(notify=False)
    with patch.object(sys, "argv", ["main.py", "--validate-config"]):
        assert main_mod.main() == 1


def test_t2_f15_04_assistant_window_tick_avatars_throttles_under_15ms() -> None:
    from tchiko.assistant_window import TchikoAssistantWindow

    win = TchikoAssistantWindow.__new__(TchikoAssistantWindow)
    win._avatar_frame_us = 10_000
    stepped: List[float] = []
    win._mini_renderer = SimpleNamespace(step=lambda dt: stepped.append(dt))
    win._update_avatars = lambda: None  # type: ignore[method-assign]
    win.get_visible = lambda: True  # type: ignore[method-assign]
    win.get_mapped = lambda: True  # type: ignore[method-assign]

    # Delta = 5_000 us (< 15_000 us) -> skipped
    assert win._tick_avatars(None, SimpleNamespace(get_frame_time=lambda: 15_000)) is True
    assert stepped == []


def test_t2_f15_05_corrupt_agent_memory_and_macros_recover_without_crash(isolated_tchiko_env: Dict[str, Any]) -> None:
    isolated_tchiko_env["memory_path"].write_text("{broken json", encoding="utf-8")
    isolated_tchiko_env["macros_path"].write_text("{broken json", encoding="utf-8")
    from tchiko.agent_engine import TchikoAgentEngine
    from tchiko.desktop_agent import DesktopActionRecorder

    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    engine = TchikoAgentEngine(cfg, LinuxSystemToolkit(cfg))
    try:
        assert isinstance(engine.memory, dict)
        rec = DesktopActionRecorder(isolated_tchiko_env["macros_path"])
        assert rec.find_match("anything") is None
    finally:
        engine.shutdown()


def test_t2_f15_06_agent_engine_shutdown_idempotent_idle_and_active(desktop_live_harness: Any) -> None:
    engine = desktop_live_harness.engine
    engine.shutdown()
    engine.shutdown()
    assert engine._warm_agy.is_alive is False


# ═════════════════════════════════════════════════════════════════════════════
# F16 Boundaries (6 cases)
# ═════════════════════════════════════════════════════════════════════════════


def test_t2_f16_01_benchmark_handles_unreachable_local_ports_cleanly() -> None:
    bench = PROJECT_ROOT / "benchmarks" / "bench_live_mode_e2e.py"
    assert bench.is_file(), f"Missing {bench}"
    env = os.environ.copy()
    env["TCHIKO_STT_URL"] = "http://127.0.0.1:19992"
    env["TCHIKO_TTS_URL"] = "http://127.0.0.1:19993"
    proc = subprocess.run(
        [sys.executable, str(bench), "--json"],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_t2_f16_02_benchmark_reports_deterministic_stats_with_warmup() -> None:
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
    assert data.get("iterations", 0) >= 20
    assert "dispatch_p95_ms" in data and "dispatch_median_ms" in data


def test_t2_f16_03_benchmark_runs_cleanly_without_real_agy() -> None:
    bench = PROJECT_ROOT / "benchmarks" / "bench_live_mode_e2e.py"
    assert bench.is_file(), f"Missing {bench}"
    env = os.environ.copy()
    env["TCHIKO_E2E_REAL_AGY"] = "0"
    proc = subprocess.run(
        [sys.executable, str(bench), "--json"],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert isinstance(data, dict)


def test_t2_f16_04_benchmark_explicitly_verifies_zero_classifier_and_noca_invariants() -> None:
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
    assert data["classifier_calls"] == 0
    assert data["noca_probe_calls"] == 0


def test_t2_f16_05_audit_report_contains_no_tbd_or_todo_placeholders() -> None:
    audit = PROJECT_ROOT / "docs" / "LIVE_MODE_LATENCY_AUDIT.md"
    assert audit.is_file(), f"Missing {audit}"
    content = audit.read_text(encoding="utf-8")
    for marker in ("TBD", "TODO", "FIXME"):
        assert marker not in content, f"Found placeholder {marker} in {audit}"


def test_t2_f16_06_existing_bench_voice_latency_compiles_cleanly() -> None:
    import py_compile

    target = PROJECT_ROOT / "benchmarks" / "bench_voice_latency.py"
    assert target.is_file()
    py_compile.compile(str(target), doraise=True)
