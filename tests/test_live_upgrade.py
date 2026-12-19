"""Tests for the live-mode upgrade stack (no large model downloads required)."""

from __future__ import annotations

import json
import math
import struct
import tempfile
import unittest
from pathlib import Path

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
from tchiko.silero_vad import BargeInDetector, SileroVAD, detect_barge_in_sequence
from tchiko.streaming_stt import transcribe_wav_vllm
from tchiko.tts_runtime import tts_catalog
from tchiko.vision_ring import DiffGatedRingBuffer, frames_differ, perceptual_hash
from tchiko.vlm_runtime import single_model_options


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


class TestStreamingSttClientShape(unittest.TestCase):
    def test_transcription_helper_is_callable_without_models(self) -> None:
        # No server is required; the helper must fail closed rather than raise.
        self.assertIsNone(
            transcribe_wav_vllm(b"RIFF", base_url="http://127.0.0.1:9", model=DEFAULT_STT_MODEL, timeout=1)
        )


if __name__ == "__main__":
    unittest.main()
