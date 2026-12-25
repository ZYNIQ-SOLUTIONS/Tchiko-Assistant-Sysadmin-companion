"""Gemini speech experiment refuses to call the API when the key is missing."""

from __future__ import annotations

import base64
import json
import os
import unittest
from unittest.mock import MagicMock, patch

from tchiko.gemini_speech import (
    gemini_speech_enabled,
    gemini_speech_ready,
    gemini_speech_status,
    synthesize_wav,
    transcribe_wav,
)


class TestGeminiSpeechGate(unittest.TestCase):
    def test_flag_defaults_off_and_does_not_need_a_key(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TCHIKO_LIVE_GEMINI_SPEECH", None)
            os.environ.pop("GEMINI_API_KEY", None)
            with patch("tchiko.gemini_speech._settings_speech_path", return_value="local"):
                self.assertFalse(gemini_speech_enabled())
                self.assertFalse(gemini_speech_ready())
                self.assertIsNone(transcribe_wav(b"RIFF"))
                self.assertIsNone(synthesize_wav("hello"))

    def test_settings_speech_path_enables_gemini_without_calling_api(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TCHIKO_LIVE_GEMINI_SPEECH", None)
            os.environ.pop("GEMINI_API_KEY", None)
            with patch("tchiko.gemini_speech._settings_speech_path", return_value="gemini"):
                self.assertTrue(gemini_speech_enabled())
                self.assertFalse(gemini_speech_ready())
                with patch("urllib.request.urlopen") as mocked:
                    self.assertIsNone(transcribe_wav(b"RIFF"))
                    self.assertIsNone(synthesize_wav("hello"))
                    mocked.assert_not_called()

    def test_missing_key_stops_before_http(self) -> None:
        env = {"TCHIKO_LIVE_GEMINI_SPEECH": "1"}
        with patch.dict(os.environ, env, clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            status = gemini_speech_status()
            self.assertTrue(status["enabled"])
            self.assertFalse(status["key_present"])
            self.assertIn("GEMINI_API_KEY environment secret", status["missing"])
            with patch("urllib.request.urlopen") as mocked:
                self.assertIsNone(transcribe_wav(b"RIFFDATA"))
                self.assertIsNone(synthesize_wav("Reply instantly."))
                mocked.assert_not_called()

    def test_mocked_interactions_payloads_use_documented_fields(self) -> None:
        env = {
            "TCHIKO_LIVE_GEMINI_SPEECH": "1",
            "GEMINI_API_KEY": "test-key-not-a-real-secret",
        }
        wav = b"RIFFWAV"
        audio_b64 = base64.b64encode(wav).decode("ascii")

        def _fake_urlopen(req, timeout=0):  # noqa: ANN001
            body = json.loads(req.data.decode("utf-8"))
            self.assertTrue(req.full_url.endswith("/v1beta/interactions"))
            self.assertEqual(req.get_header("X-goog-api-key"), "test-key-not-a-real-secret")
            resp = MagicMock()
            if body["model"] == "gemini-transcribe-1":
                self.assertEqual(body["input"][0]["type"], "audio")
                self.assertEqual(body["input"][0]["mime_type"], "audio/wav")
                resp.read.return_value = json.dumps({"output_text": "open firefox"}).encode("utf-8")
            else:
                self.assertEqual(body["model"], "gemini-3.8-flash-lite-tts")
                self.assertEqual(body["response_format"]["type"], "audio")
                self.assertEqual(body["generation_config"]["speech_config"][0]["voice"], "Kore")
                resp.read.return_value = json.dumps(
                    {
                        "steps": [
                            {
                                "type": "model_output",
                                "content": [{"type": "audio", "data": audio_b64}],
                            }
                        ]
                    }
                ).encode("utf-8")
            resp.__enter__.return_value = resp
            resp.__exit__.return_value = False
            return resp

        with patch.dict(os.environ, env, clear=False):
            with patch("urllib.request.urlopen", side_effect=_fake_urlopen) as mocked:
                self.assertEqual(transcribe_wav(wav), "open firefox")
                self.assertEqual(synthesize_wav("Done."), wav)
                self.assertEqual(mocked.call_count, 2)


if __name__ == "__main__":
    unittest.main()
