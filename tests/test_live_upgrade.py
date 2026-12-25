"""Tests for the live-mode upgrade stack (no large model downloads required)."""

from __future__ import annotations

import json
import math
import sqlite3
import struct
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import patch

from tchiko.action_schema import ActionSchemaError, map_actions_to_pixels, parse_action, parse_action_batch
from tchiko.config_manager import DEFAULT_SETTINGS, ConfigManager
from tchiko.early_start import EarlyStartController, classify_early_start
from tchiko.live_guardrails import (
    KillSwitch,
    VerbalConfirmGate,
    guard_action,
    is_barge_in_correction,
    is_destructive_intent,
)
from tchiko.live_models import (
    DEFAULT_STT_MODEL,
    DEFAULT_TTS_MODEL,
    DEFAULT_VLM_MODEL,
    LEGACY_VOICE_MODELS,
    STT_STREAMING_ALTERNATIVES,
    TTS_ACK_MODELS,
    catalog_snapshot,
)
from tchiko.live_reflection import EXPORT_MIN, cluster_failures, maybe_export_jsonl, run_reflection
from tchiko.live_router import choose_tier
from tchiko.live_telemetry import LiveTelemetryStore, normalize_intent
from tchiko.live_verify import CorrectionWindow, verify_outcome
from tchiko.semantic_memory import SemanticMemory
from tchiko.silero_vad import BargeInDetector, SileroVAD, detect_barge_in_sequence, energy_speech_prob
from tchiko.streaming_stt import pick_stt_target, should_probe_partial, transcribe_live, transcribe_wav_vllm
from tchiko.tts_runtime import configured_vllm_tts_url, pick_tts_target, synthesize_clone_wav, tts_base_urls, tts_catalog
from tchiko.vision_ring import DiffGatedRingBuffer, frames_differ, perceptual_hash
from tchiko.vlm_runtime import ground_action, pick_vlm_target, single_model_options, verify_state


def _tone_frame(freq: float = 440.0, amp: int = 12000, n: int = 320) -> bytes:
    return b"".join(struct.pack("<h", int(amp * math.sin(2 * math.pi * freq * i / 16000))) for i in range(n))


def _silence_frame(n: int = 320) -> bytes:
    return b"\x00\x00" * n


class TestLiveDefaults(unittest.TestCase):
    def test_ollama_lfm3_audio_is_not_the_live_default(self) -> None:
        self.assertNotEqual(DEFAULT_SETTINGS["voice"]["model"], "lfm3-audio:2b")
        self.assertEqual(DEFAULT_SETTINGS["voice"]["stt_model"], DEFAULT_STT_MODEL)
        self.assertEqual(DEFAULT_SETTINGS["voice"]["tts_model"], DEFAULT_TTS_MODEL)
        self.assertEqual(DEFAULT_SETTINGS["desktop_control"]["vision_model"], DEFAULT_VLM_MODEL)
        self.assertIn("lfm3-audio:2b", LEGACY_VOICE_MODELS)
        snap = catalog_snapshot()
        self.assertIn("Qwen/Qwen3-ASR-1.7B", snap["stt"])
        self.assertIn("mistralai/Voxtral-Mini-4B-Realtime", STT_STREAMING_ALTERNATIVES)
        self.assertTrue(any("Kokoro" in m or "phonon" in m for m in TTS_ACK_MODELS))
        self.assertIn("LiquidAI/LFM3-Omni-2B", single_model_options())
        self.assertEqual(tts_catalog()["primary"], DEFAULT_TTS_MODEL)

    def test_tracked_settings_no_longer_default_to_lfm3_audio(self) -> None:
        cfg = ConfigManager()
        self.assertNotEqual(cfg.data["voice"]["model"], "lfm3-audio:2b")
        self.assertNotEqual(cfg.data["desktop_control"]["vision_model"], "lfm3-vl:2b")


class TestActionSchema(unittest.TestCase):
    def test_spec_schema_and_normalized_coordinates(self) -> None:
        parsed = parse_action(
            {"action": "left_click", "coordinate": [0.5, 0.25], "text": "", "keys": []}
        )
        self.assertEqual(parsed["action"], "click")
        self.assertEqual(parsed["spec_action"], "left_click")
        mapped = map_actions_to_pixels([parsed], 1920, 1080)
        self.assertEqual(mapped[0]["pixel"], [960, 270])

    def test_milli_coordinates_and_hotkey(self) -> None:
        parsed = parse_action({"action": "hotkey", "keys": ["ctrl", "t"]})
        self.assertEqual(parsed["keys"], ["ctrl", "t"])
        click = parse_action({"action": "click", "x": 500, "y": 250})
        self.assertAlmostEqual(click["nx"], 0.5)
        self.assertAlmostEqual(click["ny"], 0.25)

    def test_rejects_unknown_or_incomplete_actions(self) -> None:
        with self.assertRaises(ActionSchemaError):
            parse_action({"action": "explode"})
        with self.assertRaises(ActionSchemaError):
            parse_action({"action": "type"})
        batch = parse_action_batch(
            {"actions": [{"action": "scroll", "coordinate": [0.1, 0.1]}, {"action": "type", "text": "hi"}]}
        )
        self.assertEqual(len(batch), 2)


class TestSileroBargeIn(unittest.TestCase):
    def test_injected_scorer_triggers_barge_in_and_ignores_silence(self) -> None:
        def scorer(pcm: bytes) -> float:
            return 0.9 if pcm != _silence_frame() else 0.05

        vad = SileroVAD(scorer=scorer, barge_threshold=0.6)
        speech = [_tone_frame()] * 4
        silence = [_silence_frame()] * 4
        self.assertTrue(detect_barge_in_sequence(speech, vad, speaking=True, consecutive_frames=3))
        self.assertFalse(detect_barge_in_sequence(speech, vad, speaking=False, consecutive_frames=3))
        self.assertFalse(detect_barge_in_sequence(silence, vad, speaking=True, consecutive_frames=3))

        det = BargeInDetector(vad, consecutive_frames=2)
        self.assertFalse(det.observe(_tone_frame(), speaking=True))
        self.assertTrue(det.observe(_tone_frame(), speaking=True))

    def test_end_of_turn_silence_timeout(self) -> None:
        vad = SileroVAD(scorer=lambda _p: 0.0, min_silence_ms=400)
        self.assertFalse(vad.end_of_turn(200))
        self.assertTrue(vad.end_of_turn(400))


class TestRoutingTelemetryGuardrails(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = LiveTelemetryStore(Path(self.tmp.name) / "tel.sqlite")
        self.mem = SemanticMemory(Path(self.tmp.name) / "mem.sqlite")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _fill(self, intent: str, successes: int, failures: int = 0) -> None:
        for _ in range(successes):
            self.store.record(
                {
                    "voice_intent": intent,
                    "normalized_intent": normalize_intent(intent),
                    "success": True,
                    "verification_signal": "screen_diff_high",
                    "strategy": "hotkey",
                    "action_sequence": [{"action": "hotkey", "keys": ["ctrl", "alt", "t"]}],
                    "latency_ms": 80,
                }
            )
        for _ in range(failures):
            self.store.record(
                {
                    "voice_intent": intent,
                    "normalized_intent": normalize_intent(intent),
                    "success": False,
                    "verification_signal": "screen_diff_low",
                    "failure_reason": "miss",
                    "strategy": "vlm_click",
                }
            )

    def test_three_tier_thresholds_rolling_window_and_demotion(self) -> None:
        self.assertEqual(choose_tier([]).tier, 3)
        rows = [{"success": True}] * 5
        self.assertEqual(choose_tier(rows).tier, 1)
        mixed = [{"success": True}] * 6 + [{"success": False}] * 4
        self.assertEqual(choose_tier(mixed).tier, 2)
        weak = [{"success": True}] * 2 + [{"success": False}] * 8
        self.assertEqual(choose_tier(weak).tier, 3)
        demote = [{"success": False}, {"success": False}] + [{"success": True}] * 5
        decision = choose_tier(demote)
        self.assertEqual(decision.tier, 2)
        self.assertEqual(decision.reason, "tier1_demoted_after_consecutive_failures")
        self.assertEqual(choose_tier([{"success": False}, {"success": False}]).tier, 3)

    def test_telemetry_fields_and_barge_in_correction(self) -> None:
        rec_id = self.store.record(
            {
                "voice_intent": "open terminal and check docker status",
                "normalized_intent": "docker_status_check",
                "app_context": "ubuntu_desktop",
                "strategy": "cli_shortcut",
                "action_sequence": [{"action": "hotkey", "keys": ["ctrl", "alt", "t"]}],
                "success": True,
                "verification_signal": "process_found",
                "latency_ms": 1420,
                "failure_reason": None,
                "user_correction": False,
            }
        )
        row = self.store.recent(limit=1)[0]
        for key in (
            "id",
            "timestamp",
            "voice_intent",
            "normalized_intent",
            "app_context",
            "strategy",
            "action_sequence",
            "success",
            "verification_signal",
            "latency_ms",
            "failure_reason",
            "user_correction",
        ):
            self.assertIn(key, row)
        window = CorrectionWindow(window_sec=4.0)
        window.remember(rec_id)
        self.assertTrue(is_barge_in_correction("no, undo"))
        hit = window.observe_utterance("not that one")
        self.assertEqual(hit, rec_id)
        self.store.mark_user_correction(rec_id)
        flagged = self.store.recent(limit=1)[0]
        self.assertFalse(flagged["success"])
        self.assertTrue(flagged["user_correction"])

    def test_semantic_memory_retrieves_success_and_failure(self) -> None:
        self.mem.add("a", intent="open firefox", app_context="ubuntu_desktop", success=True, document="click dock firefox")
        self.mem.add("b", intent="open firefox", app_context="ubuntu_desktop", success=True, document="hotkey super then firefox")
        self.mem.add("c", intent="open firefox", app_context="ubuntu_desktop", success=False, document="clicked terminal by mistake")
        hits = self.mem.retrieve("open firefox", "ubuntu_desktop")
        self.assertEqual(len(hits["successes"]), 2)
        self.assertEqual(len(hits["failures"]), 1)
        prompt = self.mem.format_prompt_hints("open firefox", "ubuntu_desktop")
        self.assertIn("Past success", prompt)
        self.assertIn("Past failure", prompt)

    def test_guardrails_require_confirmation_for_destructive_intents(self) -> None:
        self.assertTrue(is_destructive_intent("delete the log file"))
        self.assertTrue(is_destructive_intent("run this terminal command rm -rf /tmp/x"))
        self.assertTrue(is_destructive_intent("send a message to alex"))
        self.assertFalse(is_destructive_intent("open firefox"))
        self.assertEqual(guard_action("open firefox"), "allow")
        self.assertEqual(guard_action("delete the log file"), "confirm")
        kill = KillSwitch()
        kill.trip("hotkey")
        self.assertEqual(guard_action("open firefox", kill=kill), "abort")
        gate = VerbalConfirmGate()
        gate.request("delete the log file")
        self.assertEqual(gate.resolve("yes"), "confirm")
        self.assertEqual(gate.take_confirmed(), "delete the log file")
        gate.request("delete the log file")
        self.assertEqual(gate.resolve("no"), "deny")

    def test_early_start_only_safe_reversible_actions(self) -> None:
        launched: list[list[str]] = []
        ctl = EarlyStartController(launcher=launched.append)
        self.assertIsNone(classify_early_start("delete the file"))
        self.assertIsNone(ctl.consider("Open Firefox"))  # first partial is not enough
        plan = ctl.consider("Open Firefox")
        self.assertIsNotNone(plan)
        self.assertEqual(plan["kind"], "launch")
        self.assertTrue(launched)
        self.assertIsNone(ctl.consider("Open Firefox and navigate"))  # already fired

    def test_vision_ring_diff_gate_skips_identical_frames(self) -> None:
        ring = DiffGatedRingBuffer(fps=4, capturer=lambda: None)
        rgb = bytes([10, 20, 30] * (32 * 18))
        first = ring.push_rgb(rgb, 32, 18)
        second = ring.push_rgb(rgb, 32, 18)
        changed = bytes([200, 10, 10] * (32 * 18))
        third = ring.push_rgb(changed, 32, 18)
        self.assertIsNotNone(first)
        self.assertIsNone(second)
        self.assertIsNotNone(third)
        self.assertGreaterEqual(ring.fps, 2.0)
        self.assertLessEqual(ring.fps, 5.0)
        prev = first
        differ, _ph = frames_differ(prev, changed, 32, 18)
        self.assertTrue(differ)
        self.assertNotEqual(perceptual_hash(rgb, 32, 18), perceptual_hash(changed, 32, 18))

    def test_verification_and_reflection_export_threshold(self) -> None:
        verdict = verify_outcome(goal="open firefox", before=None, after=None, process_found=True)
        self.assertTrue(verdict["success"])
        self.assertEqual(verdict["verification_signal"], "process_found")
        for i in range(3):
            self.store.record(
                {
                    "voice_intent": "open firefox",
                    "success": i != 0,
                    "verification_signal": "screen_diff_high",
                    "failure_reason": None if i else "miss",
                    "normalized_intent": "open_firefox",
                }
            )
        report = cluster_failures(self.store.recent(limit=10))
        self.assertGreaterEqual(report["failure_count"], 1)
        dest = Path(self.tmp.name) / "out.jsonl"
        self.assertIsNone(maybe_export_jsonl(self.store, dest, min_tuples=EXPORT_MIN))
        # Force export with a tiny threshold to prove JSONL writing without 500 live runs.
        written = maybe_export_jsonl(self.store, dest, min_tuples=1)
        self.assertEqual(written, dest)
        lines = dest.read_text(encoding="utf-8").strip().splitlines()
        self.assertGreaterEqual(len(lines), 1)
        json.loads(lines[0])
        reflected = run_reflection(
            self.store,
            rules_path=Path(self.tmp.name) / "rules.json",
            export_path=dest,
            min_tuples=1,
        )
        self.assertIn("clusters", reflected)


class _MockLiveHandler(BaseHTTPRequestHandler):
    models: List[str] = []
    last_transcription: bytes = b""
    last_speech: Dict[str, Any] = {}
    last_chat: Dict[str, Any] = {}
    chat_text = '{"action":"left_click","coordinate":[0.5,0.5],"text":"","keys":[]}'
    speech_wav = b"RIFF" + b"\x00" * 48

    def log_message(self, _fmt: str, *_args: Any) -> None:
        return

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/v1/models"):
            payload = {"data": [{"id": mid} for mid in self.models]}
            self._send(200, json.dumps(payload).encode("utf-8"), "application/json")
            return
        if self.path.startswith("/health"):
            self._send(200, b'{"ok":true}', "application/json")
            return
        self._send(404, b"missing", "text/plain")

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if self.path.startswith("/v1/audio/transcriptions"):
            type(self).last_transcription = raw
            self._send(200, b'{"text":"open firefox"}', "application/json")
            return
        if self.path.startswith("/v1/audio/speech") or self.path in ("/tts", "/api/tts"):
            try:
                type(self).last_speech = json.loads(raw.decode("utf-8"))
            except Exception:
                type(self).last_speech = {}
            self._send(200, self.speech_wav, "audio/wav")
            return
        if self.path.startswith("/v1/chat/completions"):
            try:
                type(self).last_chat = json.loads(raw.decode("utf-8"))
            except Exception:
                type(self).last_chat = {}
            payload = {"choices": [{"message": {"content": self.chat_text}}]}
            self._send(200, json.dumps(payload).encode("utf-8"), "application/json")
            return
        self._send(404, b"missing", "text/plain")


class _MockLiveServer:
    def __init__(self, models: List[str], chat_text: str = "") -> None:
        handler = type("H", (_MockLiveHandler,), {})
        handler.models = list(models)
        handler.last_transcription = b""
        handler.last_speech = {}
        handler.last_chat = {}
        if chat_text:
            handler.chat_text = chat_text
        self.handler = handler
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> "_MockLiveServer":
        self.thread.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class TestStreamingSttClientShape(unittest.TestCase):
    def setUp(self) -> None:
        from tchiko.model_probe_cache import invalidate_model_probe_cache

        invalidate_model_probe_cache()

    def tearDown(self) -> None:
        from tchiko.model_probe_cache import invalidate_model_probe_cache

        invalidate_model_probe_cache()

    def test_transcription_helper_is_callable_without_models(self) -> None:
        # No server is required; the helper must fail closed rather than raise.
        self.assertIsNone(
            transcribe_wav_vllm(b"RIFF", base_url="http://127.0.0.1:9", model=DEFAULT_STT_MODEL, timeout=1)
        )

    def test_mock_vllm_transcriptions_send_prefix_caching(self) -> None:
        with _MockLiveServer([DEFAULT_STT_MODEL, "nvidia/parakeet-tdt-0.6b-v3"]) as srv:
            cfg = {
                "voice": {
                    "stt_base_url": srv.url,
                    "stt_model": DEFAULT_STT_MODEL,
                    "stt_runtime": "transcriptions",
                }
            }
            picked = pick_stt_target(cfg)
            self.assertIsNotNone(picked)
            assert picked is not None
            self.assertEqual(picked[1], DEFAULT_STT_MODEL)
            self.assertEqual(picked[2], "transcriptions")
            text = transcribe_live(b"RIFF" + b"\x00" * 12, cfg, timeout=3)
            self.assertEqual(text, "open firefox")
            self.assertIn(b"enable_prefix_caching", srv.handler.last_transcription)
            self.assertIn(DEFAULT_STT_MODEL.encode("utf-8"), srv.handler.last_transcription)

    def test_parakeet_speaches_url_is_a_stt_fallback(self) -> None:
        with _MockLiveServer(["nvidia/parakeet-tdt-0.6b-v3"]) as srv:
            cfg = {
                "voice": {
                    "stt_base_url": "http://127.0.0.1:9",
                    "speaches_url": srv.url,
                    "stt_model": "nvidia/parakeet-tdt-0.6b-v3",
                }
            }
            picked = pick_stt_target(cfg)
            self.assertIsNotNone(picked)
            assert picked is not None
            self.assertEqual(picked[0], srv.url)
            self.assertIn("parakeet", picked[1])

    def test_sherpa_onnx_local_dir_fallback_without_download(self) -> None:
        class _FakeSherpa:
            @staticmethod
            def transcribe_wav_bytes(_wav: bytes, model_dir: str) -> str:
                return f"sherpa:{Path(model_dir).name}"

        with tempfile.TemporaryDirectory() as tmp:
            cfg = {"voice": {"sherpa_model_dir": tmp, "stt_base_url": "http://127.0.0.1:9"}}
            with patch.dict("sys.modules", {"sherpa_onnx": _FakeSherpa}):
                text = transcribe_live(b"RIFF", cfg, timeout=1)
            self.assertTrue(str(text).startswith("sherpa:"))

    def test_single_model_path_selects_omni_for_stt(self) -> None:
        with _MockLiveServer(["LiquidAI/LFM3-Omni-2B", DEFAULT_STT_MODEL]) as srv:
            cfg = {
                "voice": {"stt_base_url": srv.url, "stt_model": DEFAULT_STT_MODEL},
                "desktop_control": {
                    "use_single_model": True,
                    "single_model": "LiquidAI/LFM3-Omni-2B",
                },
            }
            picked = pick_stt_target(cfg)
            self.assertIsNotNone(picked)
            assert picked is not None
            self.assertEqual(picked[1], "LiquidAI/LFM3-Omni-2B")

    def test_partial_probe_runs_before_end_of_turn_silence(self) -> None:
        self.assertFalse(should_probe_partial(200, 0, 200))
        self.assertFalse(should_probe_partial(480, 0, 480))
        self.assertTrue(should_probe_partial(500, 0, 500))
        self.assertTrue(should_probe_partial(640, 1, 40))

    def test_voxtral_runtime_selects_realtime_mode(self) -> None:
        with _MockLiveServer(["mistralai/Voxtral-Mini-4B-Realtime"]) as srv:
            cfg = {
                "voice": {
                    "stt_base_url": srv.url,
                    "stt_model": "mistralai/Voxtral-Mini-4B-Realtime",
                    "stt_runtime": "realtime",
                }
            }
            picked = pick_stt_target(cfg)
            self.assertIsNotNone(picked)
            assert picked is not None
            self.assertEqual(picked[2], "realtime")


class TestSileroFallbackAndTtsClone(unittest.TestCase):
    def test_energy_fallback_scores_speech_above_silence(self) -> None:
        vad = SileroVAD()
        self.assertEqual(vad.backend, "energy")
        self.assertGreater(energy_speech_prob(_tone_frame()), energy_speech_prob(_silence_frame()))
        self.assertTrue(vad.is_speech(_tone_frame(amp=20000)))
        self.assertFalse(vad.is_speech(_silence_frame()))

    def test_clone_tts_posts_sample_and_falls_back_when_server_missing(self) -> None:
        self.assertIsNone(synthesize_clone_wav("hello there", {"voice": {"tts_base_url": "http://127.0.0.1:9"}}))
        with _MockLiveServer(["FunAudioLLM/Fun-CosyVoice3-0.5B-2512"]) as srv:
            cfg = {
                "voice": {
                    "tts_base_url": srv.url,
                    "tts_model": "FunAudioLLM/Fun-CosyVoice3-0.5B-2512",
                    "clone_sample_wav": "config/voice_sample.wav",
                    "ack_tts_model": "hexgrad/Kokoro-82M",
                }
            }
            picked = pick_tts_target(cfg)
            self.assertIsNotNone(picked)
            wav = synthesize_clone_wav("Got it, checking that now.", cfg)
            self.assertIsNotNone(wav)
            assert wav is not None
            self.assertTrue(wav.startswith(b"RIFF"))
            self.assertEqual(srv.handler.last_speech.get("prompt_wav"), "config/voice_sample.wav")
        with _MockLiveServer(["hexgrad/Kokoro-82M"]) as ack_srv:
            ack_cfg = {
                "voice": {
                    "tts_base_url": ack_srv.url,
                    "ack_tts_model": "hexgrad/Kokoro-82M",
                }
            }
            ack = pick_tts_target(ack_cfg, ack=True)
            self.assertEqual(ack, (ack_srv.url, "hexgrad/Kokoro-82M"))


class TestVlmGroundingAndVerifierClients(unittest.TestCase):
    def test_lfm_grounding_sends_dspark_and_qwen_is_slow_fallback(self) -> None:
        with _MockLiveServer(["LiquidAI/LFM2.5-VL-3B"]) as fast:
            cfg = {
                "desktop_control": {
                    "vlm_base_url": fast.url,
                    "vision_model": "LiquidAI/LFM2.5-VL-3B",
                    "vlm_drafter": "LFM2.5-VL-DSpark",
                    "vlm_fallback": "Qwen/Qwen2.5-VL-7B-Instruct",
                }
            }
            picked = pick_vlm_target(cfg, role="ground")
            self.assertEqual(picked, (fast.url, "LiquidAI/LFM2.5-VL-3B"))
            action = ground_action("click save", b"jpeg", cfg)
            self.assertIsNotNone(action)
            extra = fast.handler.last_chat.get("extra_body") or {}
            self.assertEqual(extra.get("speculative_model"), "LFM2.5-VL-DSpark")
        with _MockLiveServer(["Qwen/Qwen2.5-VL-7B-Instruct"]) as slow:
            cfg = {
                "desktop_control": {
                    "vlm_base_url": slow.url,
                    "vision_model": "LiquidAI/LFM2.5-VL-3B",
                    "vlm_fallback": "Qwen/Qwen2.5-VL-7B-Instruct",
                }
            }
            picked = pick_vlm_target(cfg, role="slow")
            self.assertEqual(picked, (slow.url, "Qwen/Qwen2.5-VL-7B-Instruct"))
            action = ground_action("click save", b"jpeg", cfg, slow=True)
            self.assertIsNotNone(action)

    def test_smolvlm_verifier_client_and_hash_fallback(self) -> None:
        verdict = verify_outcome(goal="open firefox", before=None, after=None, process_found=False)
        self.assertFalse(verdict["success"])
        with _MockLiveServer(
            ["HuggingFaceTB/SmolVLM2-256M-Video-Instruct"],
            chat_text='{"ok": true, "reason": "window open"}',
        ) as srv:
            cfg = {
                "desktop_control": {
                    "vlm_base_url": srv.url,
                    "verifier_model": "HuggingFaceTB/SmolVLM2-256M-Video-Instruct",
                }
            }
            picked = pick_vlm_target(cfg, role="verify")
            self.assertEqual(picked, (srv.url, "HuggingFaceTB/SmolVLM2-256M-Video-Instruct"))
            raw = verify_state("Did the window open?", b"jpeg", cfg)
            self.assertIsNotNone(raw)
            checked = verify_outcome(
                goal="open firefox",
                before=None,
                after=None,
                jpeg_after=b"jpeg",
                config_data=cfg,
            )
            self.assertTrue(checked["success"])
            self.assertEqual(checked["verification_signal"], "vlm_state_ok")
        with _MockLiveServer(["vikhyatk/moondream2"]) as moon:
            cfg = {"desktop_control": {"vlm_base_url": moon.url, "verifier_model": "vikhyatk/moondream2"}}
            picked = pick_vlm_target(cfg, role="verify")
            self.assertEqual(picked, (moon.url, "vikhyatk/moondream2"))


class TestLiveWiringGaps(unittest.TestCase):
    def test_partial_stt_callback_fires_from_growing_pcm(self) -> None:
        from tchiko.config_manager import ConfigManager
        from tchiko.voice_engine import TchikoVoiceEngine

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        engine = TchikoVoiceEngine(cfg)
        seen: list[str] = []
        done = threading.Event()

        def _cb(text: str) -> None:
            seen.append(text)
            done.set()

        engine.on_partial_transcript = _cb
        pcm = b"\x00\x10" * 16000
        with patch("tchiko.streaming_stt.transcribe_live", return_value="Open Firefox"):
            engine._schedule_partial_transcript(pcm)
            self.assertTrue(done.wait(2.0))
        self.assertEqual(seen, ["Open Firefox"])

    def test_live_vision_falls_back_to_qwen_when_fast_vlm_fails(self) -> None:
        from tchiko.config_manager import ConfigManager
        from tchiko.desktop_agent import DesktopVisionAgent
        from tchiko.system_tools import LinuxSystemToolkit

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        agent = DesktopVisionAgent(cfg, LinuxSystemToolkit(cfg, audit_log_path=Path(tmp.name) / "audit.jsonl"))
        calls: list[tuple[Any, bool]] = []

        def _post(target: Any, _msg: str, _jpg: Any, *, speculative: bool) -> Any:
            calls.append((target, speculative))
            if target and "Qwen" in str(target[1]):
                return {"action": "done", "done": True}
            return None

        with (
            patch(
                "tchiko.vlm_runtime.pick_vlm_target",
                side_effect=[
                    ("http://fast", "LiquidAI/LFM2.5-VL-3B"),
                    ("http://slow", "Qwen/Qwen2.5-VL-7B-Instruct"),
                ],
            ),
            patch.object(agent, "_post_vllm_vision", side_effect=_post),
        ):
            out = agent._query_vision_step("vllm:LiquidAI/LFM2.5-VL-3B", "click save", b"jpeg", "", [], 1, 3)
        self.assertIsNotNone(out)
        assert out is not None
        self.assertEqual(out.get("action"), "done")
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0][1])
        self.assertFalse(calls[1][1])

    def test_tier3_live_loop_attaches_screenshot_and_records_outcome(self) -> None:
        from tchiko.config_manager import ConfigManager
        from tchiko.desktop_agent import DesktopActionRecorder, DesktopVisionAgent
        from tchiko.live_guardrails import KillSwitch, VerbalConfirmGate
        from tchiko.system_tools import LinuxSystemToolkit

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        cfg.set_all_permissions(True)
        agent = DesktopVisionAgent(cfg, LinuxSystemToolkit(cfg, audit_log_path=Path(tmp.name) / "audit.jsonl"))
        agent.recorder = DesktopActionRecorder(path=Path(tmp.name) / "macros.json")
        fake_ctrl = type("C", (), {})()
        fake_ctrl.backend = "xdotool"
        fake_ctrl.ensure_ready = lambda: (True, "mock")
        fake_ctrl.execute_action = lambda _a: "Clicked"
        fake_ctrl._emit_cursor = lambda *_a, **_k: None
        agent._controller = fake_ctrl
        agent._controller_ready = True

        recorded: list[dict[str, Any]] = []
        reticles: list[str] = []

        class _Upgrade:
            kill = KillSwitch()
            confirm = VerbalConfirmGate()
            ring = type("R", (), {"latest": staticmethod(lambda: None)})()

            def flash_reticle(self, label: str = "target") -> None:
                reticles.append(label)

            def check_guard(self, _intent: str, confirmed: bool = False) -> str:
                return "allow"

            def route_intent(self, _intent: str, app_context: str = "ubuntu_desktop", ui_changed: bool = False):
                return type("D", (), {"tier": 3})()

            def prompt_hints(self, _intent: str, app_context: str = "ubuntu_desktop") -> str:
                return "Past success: click dock"

            def record_outcome(self, **kwargs: Any) -> str:
                recorded.append(kwargs)
                return "rec-1"

        agent.live_upgrade = _Upgrade()
        els = []
        with (
            patch.object(agent.ui_tree, "snapshot_active_window", return_value=("Firefox", els)),
            patch.object(agent, "_capture_frame", return_value=b"jpeg-frame") as cap,
            patch.object(
                agent,
                "_query_vision_step",
                return_value={"action": "done", "done": True, "summary": "Opened."},
            ) as query,
            patch("tchiko.desktop_agent.time.sleep", return_value=None),
        ):
            res = agent.run_goal("click the mystery widget")
        self.assertTrue(res.ok)
        self.assertTrue(reticles)
        self.assertTrue(cap.called)
        self.assertEqual(query.call_args[0][2], b"jpeg-frame")
        self.assertTrue(recorded)
        self.assertEqual(recorded[0]["voice_intent"], "click the mystery widget")


class TestLiveReviewFixes(unittest.TestCase):
    def test_early_start_requires_desktop_automation_and_clear_kill_switch(self) -> None:
        from tchiko.live_upgrade import LiveUpgradeRuntime

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        runtime = LiveUpgradeRuntime(
            cfg,
            telemetry_path=Path(tmp.name) / "tel.sqlite",
            memory_path=Path(tmp.name) / "mem.sqlite",
        )
        launched: list[list[str]] = []
        runtime.early._launcher = launched.append
        self.addCleanup(runtime.stop)
        with patch("tchiko.early_start.shutil.which", return_value="/usr/bin/firefox"):
            self.assertIsNone(runtime.on_partial_transcript("Open Firefox"))
            self.assertFalse(launched)
            runtime.start()
            cfg.data["permissions"]["capabilities"]["desktop_automation"] = False
            cfg.data["permissions"]["approve_all_system_permissions"] = False
            self.assertIsNone(runtime.on_partial_transcript("Open Firefox"))
            self.assertIsNone(runtime.on_partial_transcript("Open Firefox"))
            self.assertFalse(launched)
            cfg.data["permissions"]["capabilities"]["desktop_automation"] = True
            runtime.kill.trip("test")
            self.assertIsNone(runtime.on_partial_transcript("Open Firefox"))
            self.assertIsNone(runtime.on_partial_transcript("Open Firefox"))
            self.assertFalse(launched)
            runtime.kill.reset()
            self.assertIsNone(runtime.on_partial_transcript("Open Firefox"))
            plan = runtime.on_partial_transcript("Open Firefox")
        self.assertIsNotNone(plan)
        self.assertTrue(launched)

    def test_final_turn_ignores_late_partial_until_next_onset(self) -> None:
        from tchiko.live_upgrade import LiveUpgradeRuntime

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        runtime = LiveUpgradeRuntime(
            cfg,
            telemetry_path=Path(tmp.name) / "tel.sqlite",
            memory_path=Path(tmp.name) / "mem.sqlite",
        )
        launched: list[list[str]] = []
        runtime.early._launcher = launched.append
        self.addCleanup(runtime.stop)
        runtime.start()
        runtime.on_speech_onset()
        with patch("tchiko.early_start.shutil.which", return_value="/usr/bin/firefox"):
            self.assertIsNone(runtime.on_partial_transcript("Open Firefox"))
            plan = runtime.on_partial_transcript("Open Firefox")
        self.assertIsNotNone(plan)
        self.assertEqual(len(launched), 1)
        fired_seq = runtime.early.fired_seq
        fired_gen = runtime.early.fired_gen
        self.assertEqual(fired_gen, runtime.utterance_gen)
        runtime.on_final_turn()
        with patch("tchiko.early_start.shutil.which", return_value="/usr/bin/firefox"):
            self.assertIsNone(runtime.on_partial_transcript("Open Chrome"))
            self.assertIsNone(runtime.on_partial_transcript("Open Chrome"))
        self.assertEqual(len(launched), 1)
        self.assertEqual(runtime.early.fired_seq, fired_seq)
        self.assertTrue(runtime.early.covers("Open Firefox"))
        runtime.on_speech_onset()
        with (
            patch("tchiko.early_start.shutil.which", return_value="/usr/bin/google-chrome"),
            patch("tchiko.desktop_agent.shutil.which", return_value="/usr/bin/google-chrome"),
        ):
            self.assertIsNone(runtime.on_partial_transcript("Open Chrome"))
            chrome = runtime.on_partial_transcript("Open Chrome")
        self.assertIsNotNone(chrome)
        self.assertEqual(len(launched), 2)
        self.assertGreater(runtime.early.fired_gen, fired_gen)

    def test_stale_final_close_does_not_drop_next_utterance_partials(self) -> None:
        from tchiko.live_upgrade import LiveUpgradeRuntime

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        runtime = LiveUpgradeRuntime(
            cfg,
            telemetry_path=Path(tmp.name) / "tel.sqlite",
            memory_path=Path(tmp.name) / "mem.sqlite",
        )
        launched: list[list[str]] = []
        runtime.early._launcher = launched.append
        self.addCleanup(runtime.stop)
        runtime.start()
        runtime.on_speech_onset()
        finished = runtime.utterance_gen
        runtime.finish_utterance(finished)
        runtime.on_speech_onset()
        runtime.finish_utterance(finished)
        with (
            patch("tchiko.early_start.shutil.which", return_value="/usr/bin/google-chrome"),
            patch("tchiko.desktop_agent.shutil.which", return_value="/usr/bin/google-chrome"),
        ):
            self.assertIsNone(runtime.on_partial_transcript("Open Chrome"))
            plan = runtime.on_partial_transcript("Open Chrome")
        self.assertIsNotNone(plan)
        self.assertTrue(launched)

    def test_stale_partial_does_not_fire_after_next_utterance_begins(self) -> None:
        from tchiko.live_upgrade import LiveUpgradeRuntime

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        runtime = LiveUpgradeRuntime(
            cfg,
            telemetry_path=Path(tmp.name) / "tel.sqlite",
            memory_path=Path(tmp.name) / "mem.sqlite",
        )
        launched: list[list[str]] = []
        runtime.early._launcher = launched.append
        self.addCleanup(runtime.stop)
        runtime.start()
        runtime.on_speech_onset()
        old_gen = runtime.utterance_gen
        runtime.begin_utterance()
        with (
            patch("tchiko.early_start.shutil.which", return_value="/usr/bin/google-chrome"),
            patch("tchiko.desktop_agent.shutil.which", return_value="/usr/bin/google-chrome"),
        ):
            self.assertIsNone(runtime.on_partial_transcript("Open Chrome", old_gen))
            self.assertIsNone(runtime.on_partial_transcript("Open Chrome", old_gen))
        self.assertFalse(launched)

    def test_begin_utterance_does_not_wait_for_in_flight_early_start(self) -> None:
        from tchiko.live_upgrade import LiveUpgradeRuntime

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        runtime = LiveUpgradeRuntime(
            cfg,
            telemetry_path=Path(tmp.name) / "tel.sqlite",
            memory_path=Path(tmp.name) / "mem.sqlite",
        )
        entered = threading.Event()
        release = threading.Event()

        def _slow_launch(_argv: list[str]) -> None:
            entered.set()
            self.assertTrue(release.wait(2.0))

        runtime.early._launcher = _slow_launch
        self.addCleanup(runtime.stop)
        runtime.start()
        runtime.on_speech_onset()

        def _partial() -> None:
            with (
                patch("tchiko.early_start.shutil.which", return_value="/usr/bin/firefox"),
                patch("tchiko.desktop_agent.shutil.which", return_value="/usr/bin/firefox"),
            ):
                runtime.on_partial_transcript("Open Firefox")
                runtime.on_partial_transcript("Open Firefox")

        worker = threading.Thread(target=_partial)
        worker.start()
        self.assertTrue(entered.wait(2.0))
        started = time.monotonic()
        new_gen = runtime.begin_utterance()
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertGreater(new_gen, 0)
        release.set()
        worker.join(2.0)

    def test_slow_classify_does_not_block_begin_utterance(self) -> None:
        from tchiko.live_upgrade import LiveUpgradeRuntime

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        runtime = LiveUpgradeRuntime(
            cfg,
            telemetry_path=Path(tmp.name) / "tel.sqlite",
            memory_path=Path(tmp.name) / "mem.sqlite",
        )
        self.addCleanup(runtime.stop)
        runtime.start()
        runtime.begin_utterance()
        entered = threading.Event()
        release = threading.Event()

        def _slow_classify(_text: str) -> None:
            entered.set()
            self.assertTrue(release.wait(2.0))
            return None

        with patch("tchiko.live_upgrade.classify_early_start", side_effect=_slow_classify):
            worker = threading.Thread(
                target=runtime.on_partial_transcript,
                args=("Open Chrome", runtime.utterance_gen),
            )
            worker.start()
            self.assertTrue(entered.wait(2.0))
            started = time.monotonic()
            new_gen = runtime.begin_utterance()
            self.assertLess(time.monotonic() - started, 0.5)
            self.assertGreater(new_gen, 0)
            release.set()
            worker.join(2.0)
        self.assertFalse(worker.is_alive())

    def test_older_partial_does_not_replace_newer_partial(self) -> None:
        from tchiko.live_upgrade import LiveUpgradeRuntime

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        runtime = LiveUpgradeRuntime(
            cfg,
            telemetry_path=Path(tmp.name) / "tel.sqlite",
            memory_path=Path(tmp.name) / "mem.sqlite",
        )
        self.addCleanup(runtime.stop)
        runtime.start()
        runtime.begin_utterance()
        entered = threading.Event()
        release = threading.Event()
        real_classify = __import__("tchiko.early_start", fromlist=["classify_early_start"]).classify_early_start

        def _classify(text: str) -> object:
            if text == "Open Chrome":
                entered.set()
                self.assertTrue(release.wait(2.0))
            return real_classify(text)

        with (
            patch("tchiko.live_upgrade.classify_early_start", side_effect=_classify),
            patch("tchiko.early_start.shutil.which", return_value="/usr/bin/google-chrome"),
            patch("tchiko.desktop_agent.shutil.which", return_value="/usr/bin/google-chrome"),
        ):
            worker = threading.Thread(
                target=runtime.on_partial_transcript,
                args=("Open Chrome", runtime.utterance_gen),
            )
            worker.start()
            self.assertTrue(entered.wait(2.0))
            runtime.on_partial_transcript("scroll down", runtime.utterance_gen)
            newer_key = runtime.early._pending_key
            release.set()
            worker.join(2.0)
        self.assertFalse(worker.is_alive())
        self.assertIn("scroll down", newer_key)
        self.assertEqual(runtime.early._pending_key, newer_key)

    def test_older_partial_waits_out_newer_classification(self) -> None:
        from tchiko.live_upgrade import LiveUpgradeRuntime

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        runtime = LiveUpgradeRuntime(
            cfg,
            telemetry_path=Path(tmp.name) / "tel.sqlite",
            memory_path=Path(tmp.name) / "mem.sqlite",
        )
        self.addCleanup(runtime.stop)
        runtime.start()
        runtime.begin_utterance()
        old_entered = threading.Event()
        old_release = threading.Event()
        new_entered = threading.Event()
        new_release = threading.Event()
        real_classify = __import__("tchiko.early_start", fromlist=["classify_early_start"]).classify_early_start

        def _classify(text: str) -> object:
            if text == "Open Chrome":
                old_entered.set()
                self.assertTrue(old_release.wait(2.0))
            if text == "scroll down":
                new_entered.set()
                self.assertTrue(new_release.wait(2.0))
            return real_classify(text)

        with (
            patch("tchiko.live_upgrade.classify_early_start", side_effect=_classify),
            patch("tchiko.early_start.shutil.which", return_value="/usr/bin/google-chrome"),
            patch("tchiko.desktop_agent.shutil.which", return_value="/usr/bin/google-chrome"),
        ):
            older = threading.Thread(
                target=runtime.on_partial_transcript,
                args=("Open Chrome", runtime.utterance_gen),
            )
            older.start()
            self.assertTrue(old_entered.wait(2.0))
            newer = threading.Thread(
                target=runtime.on_partial_transcript,
                args=("scroll down", runtime.utterance_gen),
            )
            newer.start()
            self.assertTrue(new_entered.wait(2.0))
            old_release.set()
            older.join(2.0)
            self.assertNotIn("Open Chrome", runtime.early._pending_key or "")
            new_release.set()
            newer.join(2.0)
        self.assertFalse(older.is_alive())
        self.assertFalse(newer.is_alive())
        self.assertIn("scroll down", runtime.early._pending_key)

    def test_kill_hotkey_does_not_freeze_utterance_generation(self) -> None:
        from tchiko.live_upgrade import LiveUpgradeRuntime

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        runtime = LiveUpgradeRuntime(
            cfg,
            telemetry_path=Path(tmp.name) / "tel.sqlite",
            memory_path=Path(tmp.name) / "mem.sqlite",
        )
        self.addCleanup(runtime.stop)
        runtime.start()
        first = runtime.begin_utterance()
        runtime.kill.trip("hotkey")
        second = runtime.begin_utterance()
        self.assertGreater(second, first)
        self.assertFalse(runtime._partials_open)

    def test_barge_in_before_deferred_launch_does_not_fire_stale_partial(self) -> None:
        from tchiko.live_upgrade import LiveUpgradeRuntime

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        runtime = LiveUpgradeRuntime(
            cfg,
            telemetry_path=Path(tmp.name) / "tel.sqlite",
            memory_path=Path(tmp.name) / "mem.sqlite",
        )
        launched: list[list[str]] = []
        runtime.early._launcher = launched.append
        self.addCleanup(runtime.stop)
        runtime.start()
        runtime.begin_utterance()
        old_gen = runtime.utterance_gen
        real_complete = runtime.early.complete_deferred_launch

        def _barge_in_then_launch(still_current=None):
            runtime.begin_utterance()
            return real_complete(still_current=still_current)

        runtime.early.complete_deferred_launch = _barge_in_then_launch  # type: ignore[method-assign]
        with (
            patch("tchiko.early_start.shutil.which", return_value="/usr/bin/google-chrome"),
            patch("tchiko.desktop_agent.shutil.which", return_value="/usr/bin/google-chrome"),
        ):
            self.assertIsNone(runtime.on_partial_transcript("Open Chrome", old_gen))
            self.assertIsNone(runtime.on_partial_transcript("Open Chrome", old_gen))
        self.assertFalse(launched)

    def test_new_utterance_does_not_inherit_previous_partial_agreement(self) -> None:
        from tchiko.live_upgrade import LiveUpgradeRuntime

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        runtime = LiveUpgradeRuntime(
            cfg,
            telemetry_path=Path(tmp.name) / "tel.sqlite",
            memory_path=Path(tmp.name) / "mem.sqlite",
        )
        launched: list[list[str]] = []
        runtime.early._launcher = launched.append
        self.addCleanup(runtime.stop)
        runtime.start()
        runtime.begin_utterance()
        with (
            patch("tchiko.early_start.shutil.which", return_value="/usr/bin/google-chrome"),
            patch("tchiko.desktop_agent.shutil.which", return_value="/usr/bin/google-chrome"),
        ):
            self.assertIsNone(runtime.on_partial_transcript("Open Chrome", runtime.utterance_gen))
            runtime.begin_utterance()
            self.assertIsNone(runtime.on_partial_transcript("Open Chrome", runtime.utterance_gen))
            self.assertFalse(launched)
            plan = runtime.on_partial_transcript("Open Chrome", runtime.utterance_gen)
        self.assertIsNotNone(plan)
        self.assertTrue(launched)

    def test_delayed_onset_does_not_reshow_cursor_after_stop(self) -> None:
        from tchiko.live_upgrade import LiveUpgradeRuntime

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        cfg.data.setdefault("desktop_control", {})["show_virtual_cursor"] = True
        runtime = LiveUpgradeRuntime(
            cfg,
            telemetry_path=Path(tmp.name) / "tel.sqlite",
            memory_path=Path(tmp.name) / "mem.sqlite",
        )
        self.addCleanup(runtime.stop)
        runtime.start()
        shown: list[str] = []

        class _Controller:
            preserve_system_pointer = False

            def _emit_cursor(self, action: str, *_args: object, **_kwargs: object) -> None:
                shown.append(action)
                if action == "show":
                    runtime.stop()

        runtime.desktop_agent = type("Agent", (), {"_controller": _Controller()})()
        runtime.warm_speech_onset()
        self.assertIn("show", shown)
        self.assertEqual(shown[-1], "hide")
        self.assertFalse(runtime.desktop_agent._controller.preserve_system_pointer)

    def test_restart_keeps_generation_ahead_of_previous_session(self) -> None:
        from tchiko.live_upgrade import LiveUpgradeRuntime

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        runtime = LiveUpgradeRuntime(
            cfg,
            telemetry_path=Path(tmp.name) / "tel.sqlite",
            memory_path=Path(tmp.name) / "mem.sqlite",
        )
        self.addCleanup(runtime.stop)
        runtime.start()
        first = runtime.utterance_gen
        runtime.stop()
        runtime.start()
        self.assertGreater(runtime.utterance_gen, first)

    def test_telemetry_opt_out_and_secret_redaction(self) -> None:
        from tchiko.live_telemetry import OutcomeTimer
        from tchiko.live_upgrade import LiveUpgradeRuntime

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        store_path = Path(tmp.name) / "tel.sqlite"
        runtime = LiveUpgradeRuntime(
            cfg,
            telemetry_path=store_path,
            memory_path=Path(tmp.name) / "mem.sqlite",
        )
        cfg.data.setdefault("live_mode", {})["telemetry"] = False
        rec_id = runtime.record_outcome(
            voice_intent="open firefox",
            app_context="ubuntu_desktop",
            strategy="cli_shortcut",
            action_sequence=[{"action": "launch"}],
            timer=OutcomeTimer(),
            process_found=True,
        )
        self.assertEqual(rec_id, "")
        self.assertEqual(runtime.telemetry.recent(limit=5), [])

        cfg.data["live_mode"]["telemetry"] = True
        runtime.record_outcome(
            voice_intent="paste api_key=supersecretvalue now",
            app_context="ubuntu_desktop",
            strategy="cli_shortcut",
            action_sequence=[{"action": "type", "text": "password=hunter2secret"}],
            timer=OutcomeTimer(),
            process_found=True,
        )
        row = runtime.telemetry.recent(limit=1)[0]
        self.assertNotIn("supersecretvalue", row["voice_intent"])
        self.assertIn("[REDACTED]", row["voice_intent"])
        dumped = json.dumps(row["action_sequence"])
        self.assertNotIn("hunter2secret", dumped)

    def test_early_start_does_not_launch_after_stop_even_if_kill_reset(self) -> None:
        from tchiko.live_upgrade import LiveUpgradeRuntime

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        runtime = LiveUpgradeRuntime(
            cfg,
            telemetry_path=Path(tmp.name) / "tel.sqlite",
            memory_path=Path(tmp.name) / "mem.sqlite",
        )
        launched: list[list[str]] = []
        runtime.early._launcher = launched.append
        runtime.start()
        self.addCleanup(runtime.stop)
        entered = threading.Event()
        release = threading.Event()
        original_allowed = runtime._desktop_automation_allowed

        def _slow_allowed() -> bool:
            entered.set()
            self.assertTrue(release.wait(2.0))
            return original_allowed()

        runtime._desktop_automation_allowed = _slow_allowed  # type: ignore[method-assign]
        result: list[Any] = []

        def _partial() -> None:
            with patch("tchiko.early_start.shutil.which", return_value="/usr/bin/firefox"):
                runtime.on_partial_transcript("Open Firefox")
                result.append(runtime.on_partial_transcript("Open Firefox"))

        worker = threading.Thread(target=_partial)
        worker.start()
        self.assertTrue(entered.wait(2.0))
        runtime.stop()
        release.set()
        worker.join(2.0)
        self.assertEqual(result, [None])
        self.assertFalse(launched)
        runtime.kill.reset()
        with patch("tchiko.early_start.shutil.which", return_value="/usr/bin/firefox"):
            self.assertIsNone(runtime.on_partial_transcript("Open Firefox"))
            self.assertIsNone(runtime.on_partial_transcript("Open Firefox"))
        self.assertFalse(launched)

    def test_record_outcome_verifies_original_intent_then_redacts_storage(self) -> None:
        from tchiko.live_telemetry import OutcomeTimer
        from tchiko.live_upgrade import LiveUpgradeRuntime

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        runtime = LiveUpgradeRuntime(
            cfg,
            telemetry_path=Path(tmp.name) / "tel.sqlite",
            memory_path=Path(tmp.name) / "mem.sqlite",
        )
        seen: list[str] = []

        def _verify(**kwargs: Any) -> Dict[str, Any]:
            seen.append(str(kwargs.get("goal") or ""))
            return {
                "success": True,
                "verification_signal": "process_found",
                "failure_reason": None,
                "vlm_raw": None,
            }

        secret_goal = "paste api_key=supersecretvalue now"
        with patch("tchiko.live_upgrade.verify_outcome", side_effect=_verify):
            runtime.record_outcome(
                voice_intent=secret_goal,
                app_context="ubuntu_desktop",
                strategy="cli_shortcut",
                action_sequence=[{"action": "type"}],
                timer=OutcomeTimer(),
                process_found=True,
            )
        self.assertEqual(seen, [secret_goal])
        row = runtime.telemetry.recent(limit=1)[0]
        self.assertNotIn("supersecretvalue", row["voice_intent"])
        self.assertIn("[REDACTED]", row["voice_intent"])

    def test_correction_stops_control_when_telemetry_is_off(self) -> None:
        from tchiko.live_telemetry import OutcomeTimer
        from tchiko.live_upgrade import LiveUpgradeRuntime

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        runtime = LiveUpgradeRuntime(
            cfg,
            telemetry_path=Path(tmp.name) / "tel.sqlite",
            memory_path=Path(tmp.name) / "mem.sqlite",
        )
        cfg.data.setdefault("live_mode", {})["telemetry"] = False
        rec_id = runtime.record_outcome(
            voice_intent="open firefox",
            app_context="ubuntu_desktop",
            strategy="cli_shortcut",
            action_sequence=[{"action": "launch"}],
            timer=OutcomeTimer(),
            process_found=True,
        )
        self.assertEqual(rec_id, "")
        self.assertEqual(runtime.telemetry.recent(limit=5), [])
        hit = runtime.observe_correction("no, undo")
        self.assertIsNotNone(hit)
        self.assertIsNone(runtime.observe_correction("no, undo"))

    def test_telemetry_opt_out_during_verification_skips_write(self) -> None:
        from tchiko.live_telemetry import OutcomeTimer
        from tchiko.live_upgrade import LiveUpgradeRuntime

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        runtime = LiveUpgradeRuntime(
            cfg,
            telemetry_path=Path(tmp.name) / "tel.sqlite",
            memory_path=Path(tmp.name) / "mem.sqlite",
        )

        def _verify(**_kwargs: Any) -> Dict[str, Any]:
            cfg.data.setdefault("live_mode", {})["telemetry"] = False
            return {
                "success": True,
                "verification_signal": "process_found",
                "failure_reason": None,
                "vlm_raw": None,
            }

        with patch("tchiko.live_upgrade.verify_outcome", side_effect=_verify):
            rec_id = runtime.record_outcome(
                voice_intent="open firefox",
                app_context="ubuntu_desktop",
                strategy="cli_shortcut",
                action_sequence=[{"action": "launch"}],
                timer=OutcomeTimer(),
                process_found=True,
            )
        self.assertEqual(rec_id, "")
        self.assertEqual(runtime.telemetry.recent(limit=5), [])

    def test_jwt_and_supplied_normalized_intent_are_redacted(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = LiveTelemetryStore(Path(tmp.name) / "tel.sqlite")
        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc123def456"
        rec_id = store.record(
            {
                "voice_intent": f"use {jwt}",
                "normalized_intent": jwt,
                "success": True,
                "verification_signal": "process_found",
            }
        )
        self.assertTrue(rec_id)
        row = store.recent(limit=1)[0]
        self.assertNotIn(jwt, row["voice_intent"])
        self.assertNotIn(jwt, row["normalized_intent"])
        dest = Path(tmp.name) / "jwt.jsonl"
        store.export_jsonl(dest, only_success=True)
        exported = dest.read_text(encoding="utf-8")
        self.assertNotIn(jwt, exported)

    def test_legacy_unredacted_rows_are_redacted_on_read(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = LiveTelemetryStore(Path(tmp.name) / "tel.sqlite")
        mem = SemanticMemory(Path(tmp.name) / "mem.sqlite")
        secret = "api_key=legacysecretvalue"
        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc123def456"
        with sqlite3.connect(str(store.path)) as conn:
            conn.execute(
                """
                INSERT INTO live_outcomes (
                    id, timestamp, voice_intent, normalized_intent, app_context, strategy,
                    action_sequence, success, verification_signal, latency_ms, failure_reason,
                    user_correction
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "legacy-1",
                    "2026-01-01T00:00:00Z",
                    f"paste {secret} {jwt}",
                    jwt,
                    "ubuntu_desktop",
                    "cli_shortcut",
                    json.dumps([{"action": "type", "text": secret}]),
                    1,
                    "process_found",
                    10,
                    secret,
                    0,
                ),
            )
        row = store.recent(limit=1)[0]
        dumped = json.dumps(row)
        self.assertNotIn("legacysecretvalue", dumped)
        self.assertNotIn(jwt, dumped)
        dest = Path(tmp.name) / "legacy.jsonl"
        store.export_jsonl(dest, only_success=True)
        exported = dest.read_text(encoding="utf-8")
        self.assertNotIn("legacysecretvalue", exported)
        self.assertNotIn(jwt, exported)

        with sqlite3.connect(str(mem.path)) as conn:
            conn.execute(
                """
                INSERT INTO memories (id, app_context, intent, success, document, embedding)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                ("legacy-mem", "ubuntu_desktop", f"paste {secret}", 1, f"typed {secret} {jwt}", "[]"),
            )
        hits = mem.retrieve("paste api_key", "ubuntu_desktop")
        memory_dump = json.dumps(hits)
        self.assertNotIn("legacysecretvalue", memory_dump)
        self.assertNotIn(jwt, memory_dump)


class TestLiveHardening(unittest.TestCase):
    def test_tts_urls_accept_legacy_rc_key(self) -> None:
        urls = tts_base_urls({"voice": {"vllm_tts_url": "http://127.0.0.1:8123"}})
        self.assertIn("http://127.0.0.1:8123", urls)

    def test_cleared_tts_base_url_does_not_revive_legacy_key(self) -> None:
        voice = {"vllm_tts_base_url": "", "vllm_tts_url": "http://127.0.0.1:8123"}
        self.assertEqual(configured_vllm_tts_url(voice), "")
        urls = tts_base_urls({"voice": voice})
        self.assertNotIn("http://127.0.0.1:8123", urls)

    def test_invalid_vision_fps_does_not_drop_upgrade_runtime(self) -> None:
        from tchiko.live_upgrade import LiveUpgradeRuntime

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
        cfg.data.setdefault("live_mode", {})["vision_fps"] = "fast"
        runtime = LiveUpgradeRuntime(
            cfg,
            telemetry_path=Path(tmp.name) / "tel.sqlite",
            memory_path=Path(tmp.name) / "mem.sqlite",
        )
        self.addCleanup(runtime.stop)
        self.assertGreaterEqual(runtime.ring.fps, 2.0)
        self.assertLessEqual(runtime.ring.fps, 5.0)


if __name__ == "__main__":
    unittest.main()
