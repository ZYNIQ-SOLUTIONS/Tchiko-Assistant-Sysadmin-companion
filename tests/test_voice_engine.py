"""Unit and live-Ollama integration tests for TchikoVoiceEngine (`tchiko/voice_engine.py`)."""

from __future__ import annotations

import math
import struct
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

from tchiko.config_manager import ConfigManager
from tchiko.voice_engine import (
    VOICE_CHOICES,
    TchikoVoiceEngine,
    compute_pcm16_rms,
    has_wake_word,
    normalize_transcript,
    pcm16_to_wav_bytes,
    prepare_speech_text,
)


def _ollama_has_lfm3_audio() -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=1.5) as r:
            body = r.read().decode("utf-8", errors="ignore")
            return "lfm3-audio:2b" in body
    except Exception:
        return False


class TestVoiceEngineUnit(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = ConfigManager(config_path=Path(self.tmp.name) / "settings.json")
        self.engine = TchikoVoiceEngine(self.cfg)

    def tearDown(self) -> None:
        self.engine.stop_live()
        self.tmp.cleanup()

    def test_prepare_speech_text_cleans_markdown_and_code(self) -> None:
        raw = "### ✅ Done!\nInstalled **Obsidian** from https://obsidian.md\n```bash\nsnap install obsidian\n```\nReady to launch."
        spoken = prepare_speech_text(raw)
        self.assertNotIn("```", spoken)
        self.assertNotIn("snap install", spoken)
        self.assertNotIn("https://", spoken)
        self.assertIn("Obsidian", spoken)
        self.assertIn("Ready to launch", spoken)

    def test_normalize_transcript_fixes_name_and_strips_wake_phrase(self) -> None:
        self.assertEqual(normalize_transcript("Hey Tico, install obsidian"), "install obsidian")
        self.assertEqual(normalize_transcript("OK Chico check docker"), "check docker")
        self.assertEqual(normalize_transcript("Tchiko, check disk space"), "check disk space")
        self.assertEqual(normalize_transcript("   "), "")

    def test_pcm_rms_and_wav_wrapping(self) -> None:
        silence = b"\x00\x00" * 400
        self.assertEqual(compute_pcm16_rms(silence), 0.0)
        tone = b"".join(struct.pack("<h", int(12000 * math.sin(2 * math.pi * 440 * i / 16000))) for i in range(400))
        rms = compute_pcm16_rms(tone)
        self.assertGreater(rms, 7000.0)
        wav = pcm16_to_wav_bytes(tone, sample_rate=16000, channels=1)
        self.assertEqual(wav[:4], b"RIFF")
        self.assertGreater(len(wav), len(tone))

    def test_should_speak_ack_policy(self) -> None:
        self.assertTrue(TchikoVoiceEngine.should_speak_ack("install obsidian"))
        self.assertTrue(TchikoVoiceEngine.should_speak_ack("/doctor"))
        self.assertFalse(TchikoVoiceEngine.should_speak_ack("hi"))
        self.assertFalse(TchikoVoiceEngine.should_speak_ack("thanks!"))

    def test_deterministic_fallback_ack_and_done_summary(self) -> None:
        with patch.object(self.engine, "_quick_llm_humanize", return_value=None):
            ack = self.engine.generate_start_ack("install obsidian")
            self.assertIn("installing", ack.lower())
            self.assertIn("obsidian", ack.lower())
            done = self.engine.generate_done_summary("install obsidian", "All done, Obsidian is ready.")
            self.assertIn("Obsidian", done)

    def test_voice_catalog_and_action_narration_briefs(self) -> None:
        self.assertGreaterEqual(len(VOICE_CHOICES), 30)
        b1 = TchikoVoiceEngine.describe_action_brief("run_shell_command", "{'command': 'snap install obsidian --classic'}")
        self.assertIn("obsidian", b1.lower())
        b2 = TchikoVoiceEngine.describe_action_brief("view_file_lines", "{'path': '/etc/nginx/nginx.conf'}")
        self.assertIn("nginx.conf", b2)
        b3 = TchikoVoiceEngine.describe_action_brief("diagnose_kubernetes", "{'namespace': 'prod'}")
        self.assertIn("prod", b3)
        b4 = TchikoVoiceEngine.describe_action_brief("analyze_screen", "{}")
        self.assertIn("screen", b4.lower())

        self.assertTrue(has_wake_word("Hey Tchiko install obsidian"))
        self.assertTrue(has_wake_word("hey tico check disk"))
        self.assertFalse(has_wake_word("random background chatter"))

    @unittest.skipUnless(_ollama_has_lfm3_audio(), "Local Ollama lfm3-audio:2b not running")
    def test_live_lfm3_audio_tts_stt_and_humanized_flow(self) -> None:
        # 1. Humanized start ack
        ack = self.engine.generate_start_ack("install obsidian")
        self.assertTrue(len(ack) >= 5)

        # 2. Synthesize spoken command -> WAV via lfm3-audio:2b /v1/audio/speech
        wav = self.engine.synthesize_wav("Hey Tchiko, install Obsidian.")
        self.assertIsNotNone(wav)
        assert wav is not None
        self.assertEqual(wav[:4], b"RIFF")

        # 3. Transcribe WAV -> text via lfm3-audio:2b /v1/audio/transcriptions
        transcript = self.engine.transcribe_wav(wav)
        self.assertIsNotNone(transcript)
        assert transcript is not None
        cleaned = normalize_transcript(transcript)
        self.assertIn("obsidian", cleaned.lower())

        # 4. Humanized completion summary
        done = self.engine.generate_done_summary(
            "install obsidian",
            "✅ Installed Obsidian v1.8.10 via snap (`snap install obsidian --classic`). You can launch it now.",
        )
        self.assertTrue(len(done) >= 5)


if __name__ == "__main__":
    unittest.main()
