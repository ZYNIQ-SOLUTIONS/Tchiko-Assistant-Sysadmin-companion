"""Tests for dual-backend vLLM + Ollama support across Agent, Vision, Screen, and Voice."""

from __future__ import annotations

import http.server
import json
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any, Dict, List

from tchiko.agent_engine import TchikoAgentEngine
from tchiko.config_manager import (
    ConfigManager,
    local_backend_preference,
    vllm_api_key,
    vllm_base_urls,
)
from tchiko.desktop_agent import DesktopVisionAgent
from tchiko.system_tools import LinuxSystemToolkit
from tchiko.voice_engine import TchikoVoiceEngine


class _MockVLLMHandler(http.server.BaseHTTPRequestHandler):
    served_models: List[str] = ["google/gemma-4-12B-it", "openai/whisper-large-v3-turbo"]
    last_chat_body: Dict[str, Any] = {}
    last_auth_header: str = ""

    def log_message(self, _fmt: str, *_args: Any) -> None:
        pass

    def do_GET(self) -> None:
        if self.path == "/v1/models":
            type(self).last_auth_header = self.headers.get("Authorization", "")
            payload = {"object": "list", "data": [{"id": m, "object": "model"} for m in self.served_models]}
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length > 0 else b""
        type(self).last_auth_header = self.headers.get("Authorization", "")

        if self.path == "/v1/chat/completions":
            req_obj = json.loads(raw.decode("utf-8"))
            type(self).last_chat_body = req_obj
            if req_obj.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                chunks = [
                    {"choices": [{"delta": {"content": "Hello from "}}]},
                    {"choices": [{"delta": {"content": "local vLLM!"}}]},
                ]
                for ch in chunks:
                    self.wfile.write(f"data: {json.dumps(ch)}\n\n".encode("utf-8"))
                self.wfile.write(b"data: [DONE]\n\n")
                return
            # Non-streaming (used by Vision, MiniCPM-o STT, MiniCPM-o-4_5 Omni TTS, & humanizer)
            msgs = req_obj.get("messages") or []
            is_vision_step = any("Next JSON:" in str(m.get("content", "")) for m in msgs)
            has_input_audio = any(
                isinstance(m.get("content"), list)
                and any(p.get("type") == "input_audio" for p in m["content"])
                for m in msgs
            )
            wants_audio_out = (
                "audio" in (req_obj.get("modalities") or [])
                and bool((req_obj.get("chat_template_kwargs") or {}).get("use_tts_template"))
            )
            if has_input_audio:
                msg_payload: Dict[str, Any] = {"role": "assistant", "content": "Hey Tchiko check my disk space"}
            elif wants_audio_out:
                import base64
                from tchiko.voice_engine import pcm16_to_wav_bytes

                wav_b = pcm16_to_wav_bytes(b"\x01\x02" * 400, sample_rate=24000, channels=1)
                msg_payload = {
                    "role": "assistant",
                    "content": "Hello from MiniCPM-o 4.5.",
                    "audio": {"data": base64.b64encode(wav_b).decode("ascii")},
                }
            else:
                reply_content = (
                    '{"action": "done", "narration": "Done via vLLM vision."}'
                    if is_vision_step
                    else "I see your Ubuntu desktop via vLLM."
                )
                msg_payload = {"role": "assistant", "content": reply_content}
            body = json.dumps({"choices": [{"message": msg_payload}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/v1/audio/transcriptions":
            body = json.dumps({"text": "Hey Tchiko open firefox"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/v1/audio/speech":
            pcm = b"\x01\x02" * 512
            self.send_response(200)
            self.send_header("Content-Type", "audio/pcm")
            self.send_header("Content-Length", str(len(pcm)))
            self.end_headers()
            self.wfile.write(pcm)
            return

        self.send_response(404)
        self.end_headers()


class TestVLLMBackend(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockVLLMHandler)
        cls.port = cls.server.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.cfg = ConfigManager(config_path=Path(self._tmp.name) / "settings.json")
        self.cfg.set_all_permissions(True)
        self.cfg.data["agent"]["local_backend"] = "vllm"
        self.cfg.data["agent"]["vllm_base_url"] = self.base_url
        self.cfg.data["agent"]["vllm_api_key"] = "test-secret-key"
        self.cfg.data["voice"]["vllm_tts_base_url"] = self.base_url
        TchikoAgentEngine._VLLM_MODELS_CACHE.clear()
        try:
            from tchiko.model_probe_cache import invalidate_model_probe_cache

            invalidate_model_probe_cache()
        except Exception:
            # Probe-cache module is optional for this mock-server fixture.
            pass

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_config_helpers_normalize_vllm_url(self) -> None:
        urls = vllm_base_urls({"agent": {"vllm_base_url": f"{self.base_url}/v1/"}})
        self.assertEqual(urls[0], self.base_url)
        self.assertEqual(vllm_api_key(self.cfg.data), "test-secret-key")
        self.assertEqual(local_backend_preference(self.cfg.data), "vllm")
        self.assertEqual(local_backend_preference({"agent": {"local_backend": "ollama"}}), "ollama")

    def test_agent_vllm_model_list_pick_and_sse_chat(self) -> None:
        models = TchikoAgentEngine._list_vllm_models(self.base_url, api_key="test-secret-key")
        self.assertIn("google/gemma-4-12B-it", models)
        self.assertEqual(_MockVLLMHandler.last_auth_header, "Bearer test-secret-key")

        picked = TchikoAgentEngine._pick_vllm_model(models)
        self.assertEqual(picked, "google/gemma-4-12B-it")  # skips whisper model for chat

        streamed: List[str] = []
        out = TchikoAgentEngine._call_local_vllm(
            self.base_url,
            picked or "",
            "You are Tchiko.",
            [{"role": "user", "content": "Say hi"}],
            api_key="test-secret-key",
            on_chunk=streamed.append,
        )
        self.assertEqual(out, "Hello from local vLLM!")
        self.assertEqual("".join(streamed), "Hello from local vLLM!")

    def test_screen_analysis_and_desktop_vision_use_vllm_openai_image_url(self) -> None:
        import io
        from PIL import Image

        buf = io.BytesIO()
        im = Image.new("RGB", (64, 64), (20, 40, 80))
        for x in range(32):
            for y in range(64):
                im.putpixel((x, y), (220, 180, 60))
        im.save(buf, format="JPEG")
        fake_jpg = buf.getvalue()

        toolkit = LinuxSystemToolkit(self.cfg)
        res = toolkit.analyze_screen("What is on my screen?", live_jpeg=fake_jpg)
        self.assertTrue(res.ok)
        self.assertIn("vllm:google/gemma-4-12B-it", res.output)
        self.assertIn("Ubuntu desktop via vLLM", res.output)
        # Confirm OpenAI multimodal image_url payload structure
        user_content = _MockVLLMHandler.last_chat_body["messages"][0]["content"]
        self.assertTrue(any(p.get("type") == "image_url" for p in user_content))

        agent = DesktopVisionAgent(self.cfg, toolkit)
        model = agent._pick_vision_model()
        self.assertEqual(model, "vllm:google/gemma-4-12B-it")
        step = agent._query_vision_step(model, "open firefox", fake_jpg, "(no elements)", [], 1, 5)
        self.assertIsNotNone(step)
        assert step is not None
        self.assertEqual(step.get("action"), "done")

    def test_voice_engine_vllm_stt_chat_and_tts_stream(self) -> None:
        ve = TchikoVoiceEngine(self.cfg)
        # 1. STT routes to vLLM Whisper model
        txt = ve.transcribe_wav(b"RIFF\x00\x00\x00\x00WAVEfmt ")
        self.assertEqual(txt, "Hey Tchiko open firefox")

        # 2. Streaming casual chat routes to vLLM SSE
        toks: List[str] = []
        reply = ve.stream_casual_reply("Hi!", on_token=toks.append)
        self.assertEqual(reply, "Hello from local vLLM!")

        # 3. Streaming PCM TTS routes to configured vllm_tts_base_url
        pcm = b"".join(ve.stream_pcm_chunks("Hello world."))
        self.assertEqual(len(pcm), 1024)

        # 4. Switching backend to 'ollama' disables vLLM routing cleanly
        self.cfg.data["voice"]["backend"] = "ollama"
        self.assertIsNone(ve._pick_vllm_chat_target())
        self.assertIsNone(ve._pick_vllm_stt_target())

    def test_vllm_omni_minicpm_o_4_5_audio_in_and_tts_out(self) -> None:
        orig_models = list(_MockVLLMHandler.served_models)
        try:
            _MockVLLMHandler.served_models = ["openbmb/MiniCPM-o-4_5"]
            ve = TchikoVoiceEngine(self.cfg)
            # 1. STT uses multimodal input_audio on /v1/chat/completions
            txt = ve.transcribe_wav(b"RIFF\x00\x00\x00\x00WAVEfmt ")
            self.assertEqual(txt, "Hey Tchiko check my disk space")
            # 2. TTS passes modalities=["text","audio"] + chat_template_kwargs={"use_tts_template": True}
            pcm = b"".join(ve.stream_pcm_chunks("Hello from MiniCPM."))
            self.assertEqual(len(pcm), 800)
            self.assertEqual(_MockVLLMHandler.last_chat_body.get("modalities"), ["text", "audio"])
            self.assertTrue(_MockVLLMHandler.last_chat_body.get("chat_template_kwargs", {}).get("use_tts_template"))
            # 3. synthesize_wav returns valid RIFF WAV directly from MiniCPM-o-4_5
            wav = ve.synthesize_wav("Hello from MiniCPM.")
            self.assertIsNotNone(wav)
            assert wav is not None
            self.assertEqual(wav[:4], b"RIFF")
        finally:
            _MockVLLMHandler.served_models = orig_models


if __name__ == "__main__":
    unittest.main()
