"""Tests for the chat-window Live Mode monitor (status probes + step log)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, List, Optional
from unittest import mock

from tchiko.config_manager import ConfigManager
from tchiko import live_monitor
from tchiko.live_monitor import (
    LIVE_LOG,
    LiveModeLog,
    LiveRuntimeView,
    RequirementStatus,
    probe_live_requirements,
    probe_mcp_ready,
    record_live_step,
    status_display_text,
    _read_mcp_body,
)


class _ModelsHandler(BaseHTTPRequestHandler):
    models: List[str] = []
    health_ok = False
    health_status = 0
    ollama_models: Optional[List[dict]] = None
    seen_auth: List[str] = []

    def log_message(self, _fmt: str, *_args: Any) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        auth = self.headers.get("Authorization") or ""
        if auth:
            type(self).seen_auth.append(auth)
        if self.path.startswith("/api/tags") and type(self).ollama_models is not None:
            body = json.dumps({"models": type(self).ollama_models}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/v1/models"):
            body = json.dumps({"data": [{"id": mid} for mid in type(self).models]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/health"):
            status = type(self).health_status or (200 if type(self).health_ok else 404)
            body = b'{"ok":true}' if status < 400 else b""
            self.send_response(status)
            if body:
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()


class _MockServer:
    def __init__(
        self,
        models: List[str],
        health_ok: bool = False,
        health_status: int = 0,
        ollama_models: Optional[List[dict]] = None,
    ) -> None:
        handler = type(
            "H",
            (_ModelsHandler,),
            {
                "models": list(models),
                "health_ok": health_ok,
                "health_status": health_status,
                "ollama_models": None if ollama_models is None else list(ollama_models),
                "seen_auth": [],
            },
        )
        self.handler = handler
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


def _row(rows: List[RequirementStatus], key: str) -> RequirementStatus:
    for row in rows:
        if row.key == key:
            return row
    raise AssertionError(f"missing requirement {key}: {[r.key for r in rows]}")


class _ReadyMcpHandler(BaseHTTPRequestHandler):
    initialize_ok = True
    tools_ok = True
    deletes = 0

    def log_message(self, _fmt: str, *_args: Any) -> None:
        return

    def do_DELETE(self) -> None:  # noqa: N802
        type(self).deletes += 1
        self.send_response(200)
        self.end_headers()

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        method = body.get("method")
        if method == "notifications/initialized":
            self.send_response(202)
            self.end_headers()
            return
        if method == "initialize":
            if not type(self).initialize_ok:
                self.send_response(401)
                self.end_headers()
                return
            raw = json.dumps(
                {"jsonrpc": "2.0", "id": body.get("id"), "result": {"protocolVersion": "2025-03-26"}}
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Mcp-Session-Id", "sess-probe")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if method == "tools/list":
            if not type(self).tools_ok:
                self.send_response(500)
                self.end_headers()
                return
            raw = json.dumps(
                {"jsonrpc": "2.0", "id": body.get("id"), "result": {"tools": [{"name": "screenshot"}]}}
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        self.send_response(404)
        self.end_headers()


class TestLiveModeLog(unittest.TestCase):
    def setUp(self) -> None:
        LIVE_LOG.clear()

    def tearDown(self) -> None:
        LIVE_LOG.clear()

    def test_append_notifies_subscribers_and_keeps_order(self) -> None:
        log = LiveModeLog()
        seen: List[str] = []
        log.subscribe(lambda entry: seen.append(entry.text))
        log.append("VOICE", "Listening…")
        log.append("STT", "Partial: open")
        log.append("STT", "Partial: open firefox")
        self.assertEqual(seen, ["Listening…", "Partial: open", "Partial: open firefox"])
        self.assertEqual([e.text for e in log.snapshot()], seen)

    def test_duplicate_consecutive_steps_are_ignored(self) -> None:
        log = LiveModeLog()
        first = log.append("LIVE", "Live Mode off")
        second = log.append("LIVE", "Live Mode off")
        self.assertIsNotNone(first)
        self.assertIsNone(second)
        self.assertEqual(len(log.snapshot()), 1)

    def test_record_live_step_updates_shared_log(self) -> None:
        record_live_step("VOICE", "Hearing you…")
        texts = [e.text for e in LIVE_LOG.snapshot()]
        self.assertIn("Hearing you…", texts)

    def test_voice_steps_outside_live_session_are_not_logged(self) -> None:
        from tchiko.voice_engine import TchikoVoiceEngine

        tmp = tempfile.TemporaryDirectory()
        yaml_path = Path(__file__).resolve().parent.parent / "antigravity.yaml"
        backup = yaml_path.read_bytes() if yaml_path.exists() else None
        try:
            cfg = ConfigManager(config_path=Path(tmp.name) / "settings.json")
            engine = TchikoVoiceEngine(cfg)
            engine._emit_state("speaking", "Speaking…")
            texts = [e.text for e in LIVE_LOG.snapshot()]
            self.assertNotIn("Speaking…", texts)
            engine._live_log_session = True
            engine._emit_state("listening", "Listening…")
            texts = [e.text for e in LIVE_LOG.snapshot()]
            self.assertIn("Listening…", texts)
        finally:
            tmp.cleanup()
            if backup is not None:
                yaml_path.write_bytes(backup)


class TestLiveRequirementProbe(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        yaml_path = Path(__file__).resolve().parent.parent / "antigravity.yaml"
        self._yaml_backup = yaml_path.read_bytes() if yaml_path.exists() else None
        self.cfg = ConfigManager(config_path=Path(self._tmp.name) / "settings.json")
        self.cfg.data["voice"]["backend"] = "vllm"
        self.cfg.data["voice"]["stt_base_url"] = "http://127.0.0.1:1"
        self.cfg.data["voice"]["tts_base_url"] = "http://127.0.0.1:1"
        self.cfg.data["voice"]["vllm_tts_base_url"] = "http://127.0.0.1:1"
        self.cfg.data["desktop_control"]["vlm_base_url"] = "http://127.0.0.1:1"
        self.cfg.data["agent"]["vllm_base_url"] = "http://127.0.0.1:1"

    def tearDown(self) -> None:
        self._tmp.cleanup()
        yaml_path = Path(__file__).resolve().parent.parent / "antigravity.yaml"
        if self._yaml_backup is not None:
            yaml_path.write_bytes(self._yaml_backup)

    def test_unreachable_speech_and_vision_servers_show_down(self) -> None:
        rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
        self.assertEqual(_row(rows, "stt").state, "down")
        self.assertEqual(_row(rows, "tts").state, "down")
        self.assertEqual(_row(rows, "vlm").state, "down")
        self.assertEqual(_row(rows, "verifier").state, "down")
        self.assertIn("Down", status_display_text(_row(rows, "stt")))

    def test_live_servers_show_up_only_when_probe_succeeds(self) -> None:
        stt = _MockServer(["ibm-granite/granite-speech-5.0-470m-turboctc"])
        tts = _MockServer(["FunAudioLLM/Fun-CosyVoice3-0.5B-2512"])
        vlm = _MockServer(
            [
                "LiquidAI/LFM2.5-VL-3B",
                "HuggingFaceTB/SmolVLM2-256M-Video-Instruct",
            ]
        )
        try:
            self.cfg.data["voice"]["stt_base_url"] = stt.url
            self.cfg.data["voice"]["tts_base_url"] = tts.url
            self.cfg.data["voice"]["vllm_tts_base_url"] = tts.url
            self.cfg.data["desktop_control"]["vlm_base_url"] = vlm.url
            rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
            self.assertEqual(_row(rows, "stt").state, "up")
            self.assertEqual(_row(rows, "tts").state, "up")
            self.assertEqual(_row(rows, "vlm").state, "up")
            self.assertEqual(_row(rows, "verifier").state, "up")
            self.assertIn("granite-speech", _row(rows, "stt").detail)
        finally:
            stt.close()
            tts.close()
            vlm.close()

    def test_tts_health_without_models_counts_as_up(self) -> None:
        tts = _MockServer([], health_ok=True)
        try:
            self.cfg.data["voice"]["tts_base_url"] = tts.url
            self.cfg.data["voice"]["vllm_tts_base_url"] = tts.url
            rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
            self.assertEqual(_row(rows, "tts").state, "up")
            self.assertIn("/health", _row(rows, "tts").detail)
        finally:
            tts.close()

    def test_live_runtime_marks_mic_and_ring_from_actual_flags(self) -> None:
        idle = probe_live_requirements(self.cfg.data, LiveRuntimeView(live_active=False, voice_active=False))
        live_down = probe_live_requirements(
            self.cfg.data,
            LiveRuntimeView(live_active=True, voice_active=False, ring_running=False, screen_running=False),
        )
        live_up = probe_live_requirements(
            self.cfg.data,
            LiveRuntimeView(live_active=True, voice_active=True, ring_running=True, screen_running=True),
        )
        with mock.patch("tchiko.live_monitor.shutil.which", side_effect=lambda name: "/usr/bin/pw-record" if name == "pw-record" else None):
            idle_mic = probe_live_requirements(self.cfg.data, LiveRuntimeView(live_active=False, voice_active=False))
            live_down_mic = probe_live_requirements(
                self.cfg.data,
                LiveRuntimeView(live_active=True, voice_active=False, ring_running=False, screen_running=False),
            )
            live_up_mic = probe_live_requirements(
                self.cfg.data,
                LiveRuntimeView(live_active=True, voice_active=True, ring_running=True, screen_running=True),
            )
        self.assertEqual(_row(idle_mic, "mic").state, "idle")
        self.assertEqual(_row(live_down_mic, "mic").state, "down")
        self.assertEqual(_row(live_up_mic, "mic").state, "up")
        with mock.patch("tchiko.live_monitor.shutil.which", return_value=None):
            missing = probe_live_requirements(self.cfg.data, LiveRuntimeView())
        self.assertEqual(_row(missing, "mic").state, "down")
        self.assertEqual(_row(idle, "ring").state, "idle")
        self.assertEqual(_row(live_down, "ring").state, "down")
        self.assertEqual(_row(live_up, "ring").state, "up")
        self.assertEqual(_row(live_up, "screen").state, "up")

    def test_missing_clone_sample_is_down(self) -> None:
        missing = Path(self._tmp.name) / "no-such-voice.wav"
        self.cfg.data["voice"]["clone_sample_wav"] = str(missing)
        rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
        self.assertEqual(_row(rows, "clone").state, "down")

    def test_tts_health_client_error_is_down(self) -> None:
        tts = _MockServer([], health_status=404)
        try:
            self.cfg.data["voice"]["tts_base_url"] = tts.url
            self.cfg.data["voice"]["vllm_tts_base_url"] = tts.url
            rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
            self.assertEqual(_row(rows, "tts").state, "down")
        finally:
            tts.close()

    def test_single_model_counts_when_role_models_are_absent(self) -> None:
        shared = _MockServer(["LiquidAI/LFM3-Omni-2B"])
        try:
            self.cfg.data["voice"]["use_single_model"] = True
            self.cfg.data["desktop_control"]["use_single_model"] = True
            self.cfg.data["voice"]["single_model"] = "LiquidAI/LFM3-Omni-2B"
            self.cfg.data["desktop_control"]["single_model"] = "LiquidAI/LFM3-Omni-2B"
            self.cfg.data["voice"]["stt_base_url"] = shared.url
            self.cfg.data["voice"]["tts_base_url"] = shared.url
            self.cfg.data["voice"]["vllm_tts_base_url"] = shared.url
            self.cfg.data["desktop_control"]["vlm_base_url"] = shared.url
            rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
            self.assertEqual(_row(rows, "stt").state, "up")
            self.assertEqual(_row(rows, "tts").state, "up")
            self.assertEqual(_row(rows, "vlm").state, "up")
            self.assertEqual(_row(rows, "verifier").state, "up")
            self.assertIn("LFM3-Omni-2B", _row(rows, "stt").detail)
        finally:
            shared.close()

    def test_local_backend_ollama_does_not_mark_vllm_stt_up(self) -> None:
        stt = _MockServer(["ibm-granite/granite-speech-5.0-470m-turboctc"])
        ollama = _MockServer([], ollama_models=[])
        previous = os.environ.get("OLLAMA_HOST")
        os.environ["OLLAMA_HOST"] = ollama.url
        try:
            self.cfg.data["voice"]["backend"] = "auto"
            self.cfg.data["agent"]["local_backend"] = "ollama"
            self.cfg.data["voice"]["stt_base_url"] = stt.url
            rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
            self.assertEqual(_row(rows, "stt").state, "down")
            self.assertIn("no models", _row(rows, "stt").detail)
        finally:
            if previous is None:
                os.environ.pop("OLLAMA_HOST", None)
            else:
                os.environ["OLLAMA_HOST"] = previous
            stt.close()
            ollama.close()

    def test_sherpa_does_not_bypass_legacy_ollama_voice(self) -> None:
        model_dir = Path(self._tmp.name) / "sherpa"
        model_dir.mkdir()
        (model_dir / "encoder.onnx").write_bytes(b"onnx")
        fake = types.ModuleType("sherpa_onnx")
        ollama = _MockServer([], ollama_models=[])
        previous_mod = sys.modules.get("sherpa_onnx")
        previous_host = os.environ.get("OLLAMA_HOST")
        sys.modules["sherpa_onnx"] = fake
        os.environ["OLLAMA_HOST"] = ollama.url
        try:
            self.cfg.data["voice"]["backend"] = "ollama"
            self.cfg.data["voice"]["sherpa_model_dir"] = str(model_dir)
            rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
            self.assertEqual(_row(rows, "stt").state, "down")
            self.assertNotIn("sherpa-onnx", _row(rows, "stt").detail)
        finally:
            if previous_mod is None:
                sys.modules.pop("sherpa_onnx", None)
            else:
                sys.modules["sherpa_onnx"] = previous_mod
            if previous_host is None:
                os.environ.pop("OLLAMA_HOST", None)
            else:
                os.environ["OLLAMA_HOST"] = previous_host
            ollama.close()

    def test_configured_input_backend_is_reported(self) -> None:
        self.cfg.data["desktop_control"]["backend"] = "uinput"
        with mock.patch("tchiko.live_monitor.os.path.exists", return_value=False):
            rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
        self.assertEqual(_row(rows, "input").state, "down")
        self.assertIn("uinput", _row(rows, "input").detail)

    def test_ollama_vision_fallback_when_vllm_is_down(self) -> None:
        ollama = _MockServer(
            [],
            ollama_models=[{"name": "lfm3-vl:2b", "capabilities": ["vision"]}],
        )
        previous = os.environ.get("OLLAMA_HOST")
        os.environ["OLLAMA_HOST"] = ollama.url
        try:
            self.cfg.data["agent"]["local_backend"] = "auto"
            rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
            self.assertEqual(_row(rows, "vlm").state, "fallback")
            self.assertIn("lfm3-vl:2b", _row(rows, "vlm").detail)
            self.assertEqual(ollama.handler.seen_auth, [])
        finally:
            if previous is None:
                os.environ.pop("OLLAMA_HOST", None)
            else:
                os.environ["OLLAMA_HOST"] = previous
            ollama.close()

    def test_ollama_vision_fallback_uses_only_the_first_url(self) -> None:
        first = _MockServer([], ollama_models=[])
        second = _MockServer(
            [],
            ollama_models=[{"name": "lfm3-vl:2b", "capabilities": ["vision"]}],
        )
        try:
            with mock.patch("tchiko.live_monitor.ollama_base_urls", return_value=[first.url, second.url]):
                rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
            self.assertEqual(_row(rows, "vlm").state, "down")
            self.assertNotIn("lfm3-vl:2b", _row(rows, "vlm").detail)
        finally:
            first.close()
            second.close()

    def test_sherpa_dummy_files_do_not_hide_stt_outage(self) -> None:
        model_dir = Path(self._tmp.name) / "sherpa-dummy"
        model_dir.mkdir()
        (model_dir / "notes.txt").write_text("not a model", encoding="utf-8")
        fake = types.ModuleType("sherpa_onnx")
        previous_mod = sys.modules.get("sherpa_onnx")
        sys.modules["sherpa_onnx"] = fake
        try:
            self.cfg.data["voice"]["sherpa_model_dir"] = str(model_dir)
            rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
            self.assertEqual(_row(rows, "stt").state, "down")
            self.assertIn("no ONNX weights", _row(rows, "stt").detail)
        finally:
            if previous_mod is None:
                sys.modules.pop("sherpa_onnx", None)
            else:
                sys.modules["sherpa_onnx"] = previous_mod

    def test_sherpa_onnx_weights_count_as_stt_ready(self) -> None:
        model_dir = Path(self._tmp.name) / "sherpa-onnx"
        model_dir.mkdir()
        (model_dir / "encoder.onnx").write_bytes(b"onnx")
        fake = types.ModuleType("sherpa_onnx")

        class _Recognizer:
            @classmethod
            def from_transducer(cls, _model_dir: str) -> "_Recognizer":
                return cls()

            def decode_wav_bytes(self, _wav_bytes: bytes) -> str:
                return "ok"

        fake.OfflineRecognizer = _Recognizer
        previous_mod = sys.modules.get("sherpa_onnx")
        sys.modules["sherpa_onnx"] = fake
        try:
            self.cfg.data["voice"]["sherpa_model_dir"] = str(model_dir)
            rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
            self.assertEqual(_row(rows, "stt").state, "up")
            self.assertIn("sherpa-onnx", _row(rows, "stt").detail)
        finally:
            if previous_mod is None:
                sys.modules.pop("sherpa_onnx", None)
            else:
                sys.modules["sherpa_onnx"] = previous_mod

    def test_unloadable_sherpa_onnx_does_not_hide_stt_outage(self) -> None:
        model_dir = Path(self._tmp.name) / "sherpa-broken"
        model_dir.mkdir()
        (model_dir / "encoder.onnx").write_bytes(b"onnx")
        fake = types.ModuleType("sherpa_onnx")

        class _Recognizer:
            @classmethod
            def from_transducer(cls, _model_dir: str) -> "_Recognizer":
                raise RuntimeError("invalid model")

        fake.OfflineRecognizer = _Recognizer
        previous_mod = sys.modules.get("sherpa_onnx")
        sys.modules["sherpa_onnx"] = fake
        try:
            self.cfg.data["voice"]["sherpa_model_dir"] = str(model_dir)
            rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
            self.assertEqual(_row(rows, "stt").state, "down")
            self.assertIn("could not load", _row(rows, "stt").detail)
        finally:
            if previous_mod is None:
                sys.modules.pop("sherpa_onnx", None)
            else:
                sys.modules["sherpa_onnx"] = previous_mod

    def test_sherpa_without_decode_does_not_hide_stt_outage(self) -> None:
        model_dir = Path(self._tmp.name) / "sherpa-nodecode"
        model_dir.mkdir()
        (model_dir / "encoder.onnx").write_bytes(b"onnx")
        fake = types.ModuleType("sherpa_onnx")

        class _Recognizer:
            @classmethod
            def from_transducer(cls, _model_dir: str) -> "_Recognizer":
                return cls()

        fake.OfflineRecognizer = _Recognizer
        previous_mod = sys.modules.get("sherpa_onnx")
        sys.modules["sherpa_onnx"] = fake
        try:
            self.cfg.data["voice"]["sherpa_model_dir"] = str(model_dir)
            rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
            self.assertEqual(_row(rows, "stt").state, "down")
            self.assertIn("could not load", _row(rows, "stt").detail)
        finally:
            if previous_mod is None:
                sys.modules.pop("sherpa_onnx", None)
            else:
                sys.modules["sherpa_onnx"] = previous_mod

    def test_mcp_reader_returns_complete_payload_from_open_stream(self) -> None:
        payload = b'data: {"jsonrpc":"2.0","id":1,"result":{"ok":true}}\n\n'

        class _OpenStream:
            def __init__(self) -> None:
                self._sent = False

            def read(self, _n: int) -> bytes:
                raise AssertionError("read() waits for a full buffer or EOF")

            def read1(self, _n: int) -> bytes:
                if self._sent:
                    return b""
                self._sent = True
                return payload

        self.assertEqual(_read_mcp_body(_OpenStream(), "text/event-stream"), payload)

    def test_mcp_input_requires_initialize_success(self) -> None:
        ok_handler = type("OkMcp", (_ReadyMcpHandler,), {"initialize_ok": True, "tools_ok": True, "deletes": 0})
        bad_handler = type("BadMcp", (_ReadyMcpHandler,), {"initialize_ok": False, "tools_ok": True, "deletes": 0})
        tools_handler = type("NoToolsMcp", (_ReadyMcpHandler,), {"initialize_ok": True, "tools_ok": False, "deletes": 0})
        ok_httpd = ThreadingHTTPServer(("127.0.0.1", 0), ok_handler)
        bad_httpd = ThreadingHTTPServer(("127.0.0.1", 0), bad_handler)
        tools_httpd = ThreadingHTTPServer(("127.0.0.1", 0), tools_handler)
        threading.Thread(target=ok_httpd.serve_forever, daemon=True).start()
        threading.Thread(target=bad_httpd.serve_forever, daemon=True).start()
        threading.Thread(target=tools_httpd.serve_forever, daemon=True).start()
        ok_url = f"http://127.0.0.1:{ok_httpd.server_address[1]}/mcp"
        bad_url = f"http://127.0.0.1:{bad_httpd.server_address[1]}/mcp"
        tools_url = f"http://127.0.0.1:{tools_httpd.server_address[1]}/mcp"
        try:
            self.assertTrue(probe_mcp_ready(ok_url))
            self.assertFalse(probe_mcp_ready(bad_url))
            self.assertFalse(probe_mcp_ready(tools_url))
            self.assertGreaterEqual(ok_handler.deletes, 1)
            self.cfg.data["desktop_control"]["backend"] = "mcp"
            self.cfg.data["desktop_control"]["mcp_server_url"] = bad_url
            down_rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
            self.assertEqual(_row(down_rows, "input").state, "down")
            self.cfg.data["desktop_control"]["mcp_server_url"] = ok_url
            up_rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
            self.assertEqual(_row(up_rows, "input").state, "up")
        finally:
            ok_httpd.shutdown()
            bad_httpd.shutdown()
            tools_httpd.shutdown()
            ok_httpd.server_close()
            bad_httpd.server_close()
            tools_httpd.server_close()

    def test_screenenv_without_url_does_not_treat_http_errors_as_up(self) -> None:
        class _GetOnlyHandler(BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *_args: Any) -> None:
                return

            def do_GET(self) -> None:  # noqa: N802
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:  # noqa: N802
                self.send_response(404)
                self.end_headers()

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), _GetOnlyHandler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{httpd.server_address[1]}/mcp"
        try:
            self.cfg.data["desktop_control"]["backend"] = "screenenv"
            self.cfg.data["desktop_control"]["mcp_server_url"] = ""
            with mock.patch("tchiko.live_monitor.DEFAULT_MCP_URL", url), mock.patch(
                "tchiko.live_monitor._screenenv_can_start", return_value=False
            ), mock.patch("tchiko.live_monitor._screenenv_installed", return_value=False):
                rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
            self.assertEqual(_row(rows, "input").state, "down")
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_screenenv_without_url_does_not_trust_default_mcp_when_package_installed(self) -> None:
        handler = type("ScreenenvReadyMcp", (_ReadyMcpHandler,), {"deletes": 0})
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{httpd.server_address[1]}/mcp"
        try:
            self.cfg.data["desktop_control"]["backend"] = "screenenv"
            self.cfg.data["desktop_control"]["mcp_server_url"] = ""
            with mock.patch("tchiko.live_monitor.DEFAULT_MCP_URL", url), mock.patch(
                "tchiko.live_monitor._screenenv_can_start", return_value=True
            ):
                idle_rows = probe_live_requirements(self.cfg.data, LiveRuntimeView(live_active=False))
                live_rows = probe_live_requirements(
                    self.cfg.data,
                    LiveRuntimeView(live_active=True, input_ready=False),
                )
            self.assertEqual(_row(idle_rows, "input").state, "idle")
            self.assertIn("unverified", _row(idle_rows, "input").detail)
            self.assertEqual(_row(live_rows, "input").state, "down")
            self.assertNotIn(url, _row(idle_rows, "input").detail)
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_screenenv_falls_back_to_default_mcp_when_package_missing(self) -> None:
        handler = type("ScreenenvFallbackMcp", (_ReadyMcpHandler,), {"deletes": 0})
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{httpd.server_address[1]}/mcp"
        try:
            self.cfg.data["desktop_control"]["backend"] = "screenenv"
            self.cfg.data["desktop_control"]["mcp_server_url"] = ""
            with mock.patch("tchiko.live_monitor.DEFAULT_MCP_URL", url), mock.patch(
                "tchiko.live_monitor._screenenv_can_start", return_value=False
            ), mock.patch("tchiko.live_monitor._screenenv_installed", return_value=False):
                rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
            self.assertEqual(_row(rows, "input").state, "fallback")
            self.assertIn(url, _row(rows, "input").detail)
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_screenenv_falls_back_when_docker_is_missing(self) -> None:
        handler = type("ScreenenvDockerMcp", (_ReadyMcpHandler,), {"deletes": 0})
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{httpd.server_address[1]}/mcp"
        try:
            self.cfg.data["desktop_control"]["backend"] = "screenenv"
            self.cfg.data["desktop_control"]["mcp_server_url"] = ""
            with mock.patch("tchiko.live_monitor.DEFAULT_MCP_URL", url), mock.patch(
                "tchiko.live_monitor._screenenv_installed", return_value=True
            ), mock.patch("tchiko.live_monitor.shutil.which", side_effect=lambda name: None if name == "docker" else "/usr/bin/" + name):
                rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
            self.assertEqual(_row(rows, "input").state, "fallback")
            self.assertIn("cannot start a sandbox", _row(rows, "input").detail)
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_live_screen_fallback_does_not_claim_active_silent_capture(self) -> None:
        with mock.patch("tchiko.live_monitor._silent_capture_ready", return_value="mss"):
            rows = probe_live_requirements(
                self.cfg.data,
                LiveRuntimeView(live_active=True, screen_running=False),
            )
        self.assertEqual(_row(rows, "screen").state, "fallback")
        self.assertIn("silent capture (mss) is available", _row(rows, "screen").detail)
        self.assertNotIn("is using silent capture", _row(rows, "screen").detail)

    def test_silero_cache_refreshes_when_onnx_appears(self) -> None:
        onnx_path = Path(self._tmp.name) / "silero_vad.onnx"
        previous_cache = live_monitor._SILERO_BACKEND_CACHE
        previous_fp = live_monitor._SILERO_FINGERPRINT
        previous_env = os.environ.get("TCHIKO_SILERO_ONNX")
        live_monitor._SILERO_BACKEND_CACHE = ""
        live_monitor._SILERO_FINGERPRINT = None
        os.environ["TCHIKO_SILERO_ONNX"] = str(onnx_path)

        class _FakeVad:
            def __init__(self) -> None:
                self.backend = "silero-onnx" if onnx_path.is_file() else "energy"

        try:
            with mock.patch("tchiko.silero_vad.SileroVAD", _FakeVad):
                first = live_monitor._cached_silero_backend()
                onnx_path.write_bytes(b"onnx")
                second = live_monitor._cached_silero_backend()
            self.assertEqual(first, "energy")
            self.assertEqual(second, "silero-onnx")
        finally:
            live_monitor._SILERO_BACKEND_CACHE = previous_cache
            live_monitor._SILERO_FINGERPRINT = previous_fp
            if previous_env is None:
                os.environ.pop("TCHIKO_SILERO_ONNX", None)
            else:
                os.environ["TCHIKO_SILERO_ONNX"] = previous_env


def _gtk_available() -> bool:
    if not os.environ.get("DISPLAY"):
        return False
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk

        return bool(Gtk.init_check()[0] if hasattr(Gtk, "init_check") else True)
    except Exception:
        return False


@unittest.skipUnless(_gtk_available(), "GTK chat window needs DISPLAY")
class TestLiveMonitorChatWindow(unittest.TestCase):
    def setUp(self) -> None:
        LIVE_LOG.clear()
        self._tmp = tempfile.TemporaryDirectory()
        self._yaml_backup: Optional[bytes] = None
        yaml_path = Path(__file__).resolve().parent.parent / "antigravity.yaml"
        if yaml_path.exists():
            self._yaml_backup = yaml_path.read_bytes()
        self.cfg = ConfigManager(config_path=Path(self._tmp.name) / "settings.json")
        from tchiko.agent_engine import TchikoAgentEngine
        from tchiko.assistant_window import TchikoAssistantWindow
        from tchiko.system_tools import LinuxSystemToolkit

        self.toolkit = LinuxSystemToolkit(self.cfg)
        self.engine = TchikoAgentEngine(self.cfg, self.toolkit)
        self.win = TchikoAssistantWindow(
            config=self.cfg,
            toolkit=self.toolkit,
            engine=self.engine,
            on_open_settings=lambda: None,
            on_ghost_state=lambda *_: None,
        )
        self.win.show_all()

    def tearDown(self) -> None:
        try:
            self.win.destroy()
        except Exception:
            pass
        self._tmp.cleanup()
        LIVE_LOG.clear()
        yaml_path = Path(__file__).resolve().parent.parent / "antigravity.yaml"
        if self._yaml_backup is not None:
            yaml_path.write_bytes(self._yaml_backup)

    def _pump(self, timeout: float = 4.0, ready=None) -> None:
        from gi.repository import Gtk

        deadline = time.time() + timeout
        while time.time() < deadline:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            if ready is None or ready():
                if ready is not None:
                    return
            time.sleep(0.03)
        if ready is not None and not ready():
            self.fail("GTK Live Mode monitor did not reach the expected state")

    def test_status_chips_render_probed_rows(self) -> None:
        self._pump(ready=lambda: bool(self.win.live_status_snapshot()))
        rows = self.win.live_status_snapshot()
        keys = {row.key for row in rows}
        for key in ("mic", "playback", "vad", "stt", "tts", "clone", "screen", "ring", "vlm", "verifier", "input"):
            self.assertIn(key, keys)
        labels = [child.get_child().get_text() for child in self.win.live_status_box.get_children()]
        self.assertTrue(any(text.startswith("Speech-to-text:") for text in labels))
        self.assertTrue(any("Down" in text or "Up" in text or "Idle" in text or "Fallback" in text for text in labels))

    def test_log_updates_when_live_steps_arrive(self) -> None:
        self.win.record_live_log("VOICE", "Listening…")
        self.win.record_live_log("STT", "Partial: open firefox")
        self.win.record_live_log("STT", "open firefox")
        self._pump(ready=lambda: len(self.win.live_log_texts()) >= 3)
        texts = self.win.live_log_texts()
        self.assertTrue(any("Listening" in line for line in texts))
        self.assertTrue(any("Partial: open firefox" in line for line in texts))
        self.assertTrue(any(line.endswith("open firefox") or "STT  open firefox" in line for line in texts))

    def test_status_refresh_replaces_chip_text(self) -> None:
        fake = [
            RequirementStatus("stt", "Speech-to-text", "down", "Unreachable (http://127.0.0.1:1)"),
            RequirementStatus("tts", "Voice TTS", "up", "FunAudioLLM/Fun-CosyVoice3-0.5B-2512 @ http://127.0.0.1:9"),
        ]
        self.win._apply_live_status(fake)
        labels = [child.get_child().get_text() for child in self.win.live_status_box.get_children()]
        self.assertEqual(labels, ["Speech-to-text: Down", "Voice TTS: Up"])
        self.assertIn("1 service down", self.win.live_monitor_summary.get_text())

    def test_cleared_log_stays_cleared_after_queued_updates(self) -> None:
        self.win.record_live_log("VOICE", "Listening…")
        self._pump(ready=lambda: any("Listening" in line for line in self.win.live_log_texts()))
        self.win._clear_live_log()
        self.win.record_live_log("STT", "after clear")
        self._pump(ready=lambda: self.win.live_log_texts() == ["STT  after clear"] or any("after clear" in line for line in self.win.live_log_texts()))
        texts = self.win.live_log_texts()
        self.assertFalse(any("Listening" in line for line in texts))
        self.assertTrue(any("after clear" in line for line in texts))

    def test_hidden_monitor_stays_hidden_when_live_mode_updates(self) -> None:
        self.win._toggle_live_monitor()
        self.assertFalse(self.win._live_monitor_expanded)
        self.assertFalse(self.win.live_monitor_body.get_visible())
        self.win.set_voice_active(True)
        self.win._on_live_mode_monitor_state("listening", "Live · Listening…")
        self._pump(timeout=0.4)
        self.assertFalse(self.win._live_monitor_expanded)
        self.assertFalse(self.win.live_monitor_body.get_visible())
        self.win.show_all()
        self.win._sync_live_monitor_visibility()
        self.assertFalse(self.win.live_monitor_body.get_visible())
        self.assertFalse(self.win.live_monitor_body.is_visible())
        self.assertFalse(self.win.live_log_scroll.is_visible())

    def test_new_log_rows_keep_existing_widgets(self) -> None:
        self.win.record_live_log("VOICE", "Listening…")
        self._pump(ready=lambda: any("Listening" in line for line in self.win.live_log_texts()))
        first = self.win.live_log_list.get_children()[0]
        self.win.record_live_log("STT", "Partial: open firefox")
        self._pump(ready=lambda: any("Partial: open firefox" in line for line in self.win.live_log_texts()))
        self.assertIs(self.win.live_log_list.get_children()[0], first)

    def test_pending_probe_waits_for_the_next_tick(self) -> None:
        self._pump(ready=lambda: bool(self.win.live_status_snapshot()) and not self.win._live_probe_busy)
        self.win._live_probe_busy = True
        self.win._live_probe_pending = False
        self.win._refresh_live_monitor()
        self.assertTrue(self.win._live_probe_pending)
        fake = [
            RequirementStatus("stt", "Speech-to-text", "down", "Unreachable (http://127.0.0.1:1)"),
        ]
        self.win._apply_live_status(fake)
        self.assertFalse(self.win._live_probe_busy)
        self.assertFalse(self.win._live_probe_pending)

    def test_expanded_monitor_shows_log_rows(self) -> None:
        self.win.record_live_log("VOICE", "Listening…")
        self._pump(ready=lambda: any("Listening" in line for line in self.win.live_log_texts()))
        self.assertTrue(self.win.live_monitor_body.get_visible())
        self.assertTrue(self.win.live_log_scroll.get_visible())
        self.assertGreater(self.win.live_log_scroll.get_allocated_height(), 1)


if __name__ == "__main__":
    unittest.main()
