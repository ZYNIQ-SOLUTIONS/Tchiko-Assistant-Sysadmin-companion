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
    reset_gemini_speech_backoff,
    synthesize_wav,
    transcribe_wav,
)


class TestGeminiSpeechGate(unittest.TestCase):
    def setUp(self) -> None:
        reset_gemini_speech_backoff()

    def tearDown(self) -> None:
        reset_gemini_speech_backoff()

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
            os.environ.pop("MODEL_GEMINI_TTS", None)
            os.environ.pop("TCHIKO_GEMINI_TTS_MODEL", None)
            with (
                patch("tchiko.gemini_speech._settings_voice_dict", return_value={}),
                patch("urllib.request.urlopen", side_effect=_fake_urlopen) as mocked,
            ):
                self.assertEqual(transcribe_wav(wav), "open firefox")
                self.assertEqual(synthesize_wav("Done."), wav)
                self.assertEqual(mocked.call_count, 2)

    def test_model_resolvers_prefer_settings_then_env_then_defaults(self) -> None:
        from tchiko.gemini_speech import (
            gemini_live_duplex_model,
            gemini_live_model,
            gemini_tts_model,
        )

        env = {
            "MODEL_GEMINI_LIVE_DUPLEX": "gemini-live-duplex-1",
            "MODEL_GEMINI_LIVE": "gemini-live-1",
            "MODEL_GEMINI_TTS": "gemini-2.5-flash-preview-tts",
        }
        with patch.dict(os.environ, env, clear=False):
            os.environ.pop("TCHIKO_GEMINI_TTS_MODEL", None)
            with patch("tchiko.gemini_speech._settings_voice_dict", return_value={}):
                self.assertEqual(gemini_live_duplex_model(), "gemini-live-duplex-1")
                self.assertEqual(gemini_live_model(), "gemini-live-1")
                self.assertEqual(gemini_tts_model(), "gemini-2.5-flash-preview-tts")
            with patch(
                "tchiko.gemini_speech._settings_voice_dict",
                return_value={
                    "gemini_live_duplex_model": "custom-duplex",
                    "gemini_live_model": "custom-live",
                    "gemini_tts_model": "custom-tts",
                },
            ):
                self.assertEqual(gemini_live_duplex_model(), "custom-duplex")
                self.assertEqual(gemini_live_model(), "custom-live")
                self.assertEqual(gemini_tts_model(), "custom-tts")

    def test_pooled_http_response_translates_urllib3_body_errors_and_closes(self) -> None:
        import urllib.error
        import urllib3.exceptions

        from tchiko.model_probe_cache import _PooledHTTPResponse

        for exc_cls, expected_cls in (
            (urllib3.exceptions.ReadTimeoutError, TimeoutError),
            (urllib3.exceptions.ProtocolError, urllib.error.URLError),
        ):
            for method_name in ("read", "readline", "__iter__", "__iter_mid__"):
                raw_resp = MagicMock()
                raw_resp.isclosed.return_value = False
                if exc_cls is urllib3.exceptions.ReadTimeoutError:
                    err = exc_cls(None, "http://127.0.0.1/test", "Read timed out.")
                else:
                    err = exc_cls("Connection broken")
                if method_name == "__iter__":
                    raw_resp.__iter__.side_effect = lambda e=err: (_ for _ in ()).throw(e)
                elif method_name == "__iter_mid__":
                    def _gen(e=err):
                        yield b"data: ok\n"
                        raise e
                    raw_resp.__iter__.side_effect = _gen
                else:
                    getattr(raw_resp, method_name).side_effect = err

                wrapped = _PooledHTTPResponse(raw_resp)
                with self.assertRaises(expected_cls):
                    if method_name in ("__iter__", "__iter_mid__"):
                        list(wrapped)
                    else:
                        getattr(wrapped, method_name)()
                raw_resp.close.assert_called_once()
                raw_resp.release_conn.assert_called_once()

    def test_gemini_post_json_catches_mid_body_read_timeout_and_records_backoff(self) -> None:
        import socket
        import threading

        from tchiko.gemini_speech import _post_json, is_gemini_speech_in_backoff

        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(4)
        port = srv.getsockname()[1]
        release = threading.Event()

        def _stall_server() -> None:
            try:
                conn, _ = srv.accept()
                try:
                    conn.recv(4096)
                    conn.sendall(
                        b"HTTP/1.1 200 OK\r\n"
                        b"Content-Type: application/json\r\n"
                        b"Content-Length: 100\r\n\r\n"
                        b'{"output_text":'
                    )
                    release.wait(2.0)
                finally:
                    conn.close()
            except OSError:
                pass

        t = threading.Thread(target=_stall_server, daemon=True)
        t.start()
        self.addCleanup(release.set)
        self.addCleanup(srv.close)

        env = {
            "TCHIKO_LIVE_GEMINI_SPEECH": "1",
            "GEMINI_API_KEY": "test-key-not-a-real-secret",
        }
        with patch.dict(os.environ, env, clear=False):
            res = _post_json(f"http://127.0.0.1:{port}/v1beta/interactions", {"model": "gemini-transcribe-1"}, timeout=0.05)
        self.assertIsNone(res)
        self.assertTrue(is_gemini_speech_in_backoff())
        t.join(timeout=1.0)


if __name__ == "__main__":
    unittest.main()

