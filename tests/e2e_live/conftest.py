"""Shared opaque-box E2E test harness, isolation guards, and local service stubs.

Guarantees:
- ``PROJECT_ROOT / "antigravity.yaml"`` and ``PROJECT_ROOT / "config" / "settings.json"``
  are NEVER mutated by any test in ``tests/e2e_live/``.
- All HTTP/WS STT, TTS, LLM, Antigravity ``agy`` CLI, microphone recorder, and desktop
  input/cursor components run locally in-process with zero external GPU servers.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import http.server
import inspect
import json
import math
import os
import secrets
import socket
import socketserver
import struct
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional, Tuple
from unittest.mock import patch

import pytest

import tchiko.agent_engine as agent_engine_mod
import tchiko.brain as brain_mod
import tchiko.chat_sessions as chat_sessions_mod
import tchiko.config_manager as config_manager_mod
import tchiko.desktop_agent as desktop_agent_mod
import tchiko.env_store as env_store_mod
import tchiko.experiences as experiences_mod
import tchiko.live_reflection as live_reflection_mod
import tchiko.live_telemetry as live_telemetry_mod
import tchiko.noca_live as noca_live_mod
import tchiko.screen_stream as screen_stream_mod
import tchiko.semantic_memory as semantic_memory_mod
import tchiko.system_tools as system_tools_mod
from tchiko.antigravity_runtime import WarmAgySession
from tchiko.chat_sessions import PerSessionMem0Store
from tchiko.config_manager import PROJECT_ROOT, ConfigManager
from tchiko.desktop_agent import DesktopActionRecorder
from tchiko.experiences import ExperienceRegistry
from tchiko.gemini_speech import reset_gemini_speech_backoff
from tchiko.live_mode import LiveModeController
from tchiko.live_reflection import maybe_export_jsonl, run_reflection
from tchiko.live_telemetry import LiveTelemetryStore
from tchiko.model_probe_cache import invalidate_model_probe_cache
from tchiko.noca_live import invalidate_noca_probe_cache
from tchiko.remote.crypto import (
    DIR_CLIENT_TO_SERVER,
    DIR_SERVER_TO_CLIENT,
    EcdhKeyPair,
    SecureChannel,
    b64u_decode,
    b64u_encode,
    derive_session_keys,
    proof,
    safety_code,
    transcript_hash,
)
from tchiko.remote.service import RemoteControlService
from tchiko.screen_stream import LiveScreenStream
from tchiko.semantic_memory import SemanticMemory
from tchiko.system_tools import LinuxSystemToolkit
from tchiko.voice_engine import TchikoVoiceEngine, pcm16_to_wav_bytes

_ANTIGRAVITY_YAML_FILE = PROJECT_ROOT / "antigravity.yaml"
_SETTINGS_JSON_FILE = PROJECT_ROOT / "config" / "settings.json"
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def pytest_configure(config: Any) -> None:
    config.addinivalue_line(
        "markers",
        "real_agy: exercises real local agy binary when installed and TCHIKO_E2E_REAL_AGY=1",
    )
    config.addinivalue_line(
        "markers",
        "xvfb: exercises real GTK3 windows under DISPLAY or xvfb-run",
    )


def _file_digest(path: Path) -> Tuple[bool, Optional[bytes], str]:
    if not path.exists():
        return False, None, ""
    data = path.read_bytes()
    return True, data, hashlib.sha256(data).hexdigest()


@pytest.fixture(scope="session", autouse=True)
def antigravity_yaml_integrity_guard() -> Any:
    """Record PROJECT_ROOT/antigravity.yaml and config/settings.json before tests; verify unchanged after."""
    agy_before = _file_digest(_ANTIGRAVITY_YAML_FILE)
    settings_before = _file_digest(_SETTINGS_JSON_FILE)
    yield {"antigravity_yaml": agy_before, "settings_json": settings_before}
    agy_after = _file_digest(_ANTIGRAVITY_YAML_FILE)
    settings_after = _file_digest(_SETTINGS_JSON_FILE)
    assert agy_after[0] == agy_before[0] and agy_after[2] == agy_before[2], (
        f"antigravity.yaml was mutated during E2E suite! "
        f"before={agy_before[2]!r}, after={agy_after[2]!r}"
    )
    assert settings_after[0] == settings_before[0] and settings_after[2] == settings_before[2], (
        f"config/settings.json was mutated during E2E suite! "
        f"before={settings_before[2]!r}, after={settings_after[2]!r}"
    )


@pytest.fixture(autouse=True)
def isolated_tchiko_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    antigravity_yaml_integrity_guard: Dict[str, Any],
) -> Any:
    """Isolate all config, yaml, memory, macros, SQLite DB, env_store, and probe caches per test."""
    from tchiko.brain import AdaptiveBrain

    cfg_path = tmp_path / "settings.json"
    yaml_path = tmp_path / "antigravity.yaml"
    mem_path = tmp_path / "agent_memory.json"
    macros_path = tmp_path / "desktop_macros.json"
    db_path = tmp_path / "chat_sessions.db"
    audit_path = tmp_path / "audit_log.jsonl"
    telemetry_path = tmp_path / "live_telemetry.sqlite"
    semantic_path = tmp_path / "live_semantic.sqlite"
    brain_knowledge_path = tmp_path / "brain_knowledge.json"
    brain_history_path = tmp_path / "brain_history.jsonl"
    reflect_rules_path = tmp_path / "live_reflection_rules.json"
    reflect_export_path = tmp_path / "live_lora_export.jsonl"
    screencast_token_path = tmp_path / "screencast_token.txt"
    experiences_dir = tmp_path / "experiences"
    rc_pair_path = tmp_path / "rc_pair.json"
    rc_cert_dir = tmp_path / "rc_cert"

    prev_store_dir = env_store_mod.active_store_dir()
    orig_cfg_defaults = ConfigManager.__init__.__defaults__
    orig_rec_defaults = DesktopActionRecorder.__init__.__defaults__
    orig_mem0_defaults = PerSessionMem0Store.__init__.__defaults__
    orig_brain_defaults = AdaptiveBrain.__init__.__defaults__
    orig_tel_defaults = LiveTelemetryStore.__init__.__defaults__
    orig_sem_defaults = SemanticMemory.__init__.__defaults__
    orig_screen_defaults = LiveScreenStream.__init__.__defaults__
    orig_exp_defaults = ExperienceRegistry.__init__.__defaults__
    orig_export_defaults = maybe_export_jsonl.__defaults__
    orig_refl_kwdefaults = dict(run_reflection.__kwdefaults__ or {})

    try:
        env_store_mod.bind_store_dir(tmp_path)
        env_store_mod.reset_store_cache()

        monkeypatch.setattr(config_manager_mod, "CONFIG_PATH", cfg_path)
        monkeypatch.setattr(config_manager_mod, "ANTIGRAVITY_YAML_PATH", yaml_path)
        monkeypatch.setattr(agent_engine_mod, "MEMORY_FILE", mem_path)
        monkeypatch.setattr(agent_engine_mod, "CHAT_DB_PATH", db_path)
        monkeypatch.setattr(agent_engine_mod, "EXPERIENCES_DIR", experiences_dir)
        monkeypatch.setattr(experiences_mod, "EXPERIENCES_DIR", experiences_dir)
        monkeypatch.setattr(RemoteControlService, "DEFAULT_PAIR_STORE_PATH", rc_pair_path)
        monkeypatch.setattr(RemoteControlService, "DEFAULT_CERT_DIR", rc_cert_dir)
        monkeypatch.setattr(desktop_agent_mod, "MACROS_PATH", macros_path)
        monkeypatch.setattr(chat_sessions_mod, "CHAT_DB_PATH", db_path)
        monkeypatch.setattr(system_tools_mod, "AUDIT_LOG_PATH", audit_path)
        monkeypatch.setattr(live_telemetry_mod, "DEFAULT_DB_PATH", telemetry_path)
        monkeypatch.setattr(semantic_memory_mod, "DEFAULT_MEM_PATH", semantic_path)
        monkeypatch.setattr(live_reflection_mod, "DEFAULT_RULES", reflect_rules_path)
        monkeypatch.setattr(live_reflection_mod, "DEFAULT_EXPORT", reflect_export_path)
        monkeypatch.setattr(screen_stream_mod, "RESTORE_TOKEN_PATH", screencast_token_path)
        monkeypatch.setattr(brain_mod, "BRAIN_KNOWLEDGE_PATH", brain_knowledge_path)
        monkeypatch.setattr(brain_mod, "BRAIN_HISTORY_PATH", brain_history_path)
        monkeypatch.setattr(brain_mod, "DEFAULT_AUDIT_LOG_PATH", audit_path)
        monkeypatch.setattr(brain_mod, "DEFAULT_MEMORY_PATH", mem_path)
        monkeypatch.setattr(brain_mod, "DEFAULT_CHAT_DB_PATH", db_path)
        monkeypatch.setattr(brain_mod, "DEFAULT_MACROS_PATH", macros_path)

        # Also patch default-argument bindings so zero-arg instantiations stay isolated.
        ConfigManager.__init__.__defaults__ = (cfg_path,)
        DesktopActionRecorder.__init__.__defaults__ = (macros_path,)
        PerSessionMem0Store.__init__.__defaults__ = (db_path, True)
        AdaptiveBrain.__init__.__defaults__ = (
            None,
            None,
            None,
            brain_knowledge_path,
            brain_history_path,
            db_path,
            audit_path,
            mem_path,
            macros_path,
        )
        LiveTelemetryStore.__init__.__defaults__ = (telemetry_path,)
        SemanticMemory.__init__.__defaults__ = (semantic_path,)
        LiveScreenStream.__init__.__defaults__ = (960, 72, screencast_token_path, None)
        ExperienceRegistry.__init__.__defaults__ = (experiences_dir, None, True)
        maybe_export_jsonl.__defaults__ = (reflect_export_path,)
        if run_reflection.__kwdefaults__ is not None:
            run_reflection.__kwdefaults__["rules_path"] = reflect_rules_path
            run_reflection.__kwdefaults__["export_path"] = reflect_export_path

        monkeypatch.setenv("TCHIKO_LIVE_GEMINI_SPEECH", "0")
        for var in (
            "TCHIKO_LIVE_NOCA",
            "TCHIKO_NOCA_BIN",
            "TCHIKO_NOCA_SANDBOX",
            "TCHIKO_STT_URL",
            "TCHIKO_SPEACHES_URL",
            "TCHIKO_TTS_URL",
            "VLLM_BASE_URL",
            "OPENAI_BASE_URL",
            "OLLAMA_HOST",
            "GEMINI_API_KEY",
            "TCHIKO_SILERO_ONNX",
            "TCHIKO_SHERPA_MODEL_DIR",
            "TCHIKO_VOICE_SAMPLE",
        ):
            monkeypatch.delenv(var, raising=False)

        invalidate_model_probe_cache()
        invalidate_noca_probe_cache()
        reset_gemini_speech_backoff()

        yield {
            "tmp_path": tmp_path,
            "config_path": cfg_path,
            "yaml_path": yaml_path,
            "memory_path": mem_path,
            "macros_path": macros_path,
            "db_path": db_path,
            "audit_log_path": audit_path,
            "telemetry_path": telemetry_path,
            "semantic_path": semantic_path,
            "experiences_dir": experiences_dir,
            "rc_pair_path": rc_pair_path,
        }
    finally:
        if run_reflection.__kwdefaults__ is not None:
            run_reflection.__kwdefaults__.clear()
            run_reflection.__kwdefaults__.update(orig_refl_kwdefaults)
        maybe_export_jsonl.__defaults__ = orig_export_defaults
        ExperienceRegistry.__init__.__defaults__ = orig_exp_defaults
        LiveScreenStream.__init__.__defaults__ = orig_screen_defaults
        SemanticMemory.__init__.__defaults__ = orig_sem_defaults
        LiveTelemetryStore.__init__.__defaults__ = orig_tel_defaults
        AdaptiveBrain.__init__.__defaults__ = orig_brain_defaults
        PerSessionMem0Store.__init__.__defaults__ = orig_mem0_defaults
        DesktopActionRecorder.__init__.__defaults__ = orig_rec_defaults
        ConfigManager.__init__.__defaults__ = orig_cfg_defaults
        env_store_mod.bind_store_dir(prev_store_dir)
        env_store_mod.reset_store_cache()
        invalidate_model_probe_cache()
        invalidate_noca_probe_cache()
        reset_gemini_speech_backoff()

        agy_before = antigravity_yaml_integrity_guard["antigravity_yaml"]
        agy_now = _file_digest(_ANTIGRAVITY_YAML_FILE)
        assert agy_now[0] == agy_before[0] and agy_now[2] == agy_before[2], (
            f"Test mutated PROJECT_ROOT/antigravity.yaml! "
            f"before={agy_before[2]!r}, after={agy_now[2]!r}"
        )


# ── Local HTTP + RFC6455 WS Mock Server (STT / TTS / Chat LLM) ────────────────


def _build_wav_tone(duration_ms: int = 120, sample_rate: int = 24000) -> bytes:
    n_samples = max(1, int(sample_rate * duration_ms / 1000))
    samples = [int(6000 * math.sin(2.0 * math.pi * 440.0 * i / sample_rate)) for i in range(n_samples)]
    pcm = struct.pack(f"<{n_samples}h", *samples)
    return pcm16_to_wav_bytes(pcm, sample_rate=sample_rate, channels=1)


def _ws_send_server_frame(sock: socket.socket, opcode: int, payload: bytes) -> None:
    header = bytearray()
    header.append(0x80 | (opcode & 0x0F))
    n = len(payload)
    if n < 126:
        header.append(n)
    elif n < 65536:
        header.append(126)
        header.extend(struct.pack("!H", n))
    else:
        header.append(127)
        header.extend(struct.pack("!Q", n))
    sock.sendall(bytes(header) + payload)


def _ws_recv_client_frame(sock: socket.socket) -> Tuple[int, bytes]:
    def _exact(n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("eof")
            buf += chunk
        return buf

    hdr = _exact(2)
    opcode = hdr[0] & 0x0F
    masked = bool(hdr[1] & 0x80)
    n = hdr[1] & 0x7F
    if n == 126:
        n = struct.unpack("!H", _exact(2))[0]
    elif n == 127:
        n = struct.unpack("!Q", _exact(8))[0]
    mask = _exact(4) if masked else b""
    payload = _exact(n)
    if masked:
        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return opcode, payload


def _parse_multipart(content_type: str, body: bytes) -> Dict[str, Any]:
    fields: Dict[str, Any] = {}
    if "boundary=" not in content_type:
        return fields
    boundary = content_type.split("boundary=", 1)[1].split(";", 1)[0].strip().strip('"')
    sep = f"--{boundary}".encode("utf-8")
    for part in body.split(sep):
        if b"\r\n\r\n" not in part:
            continue
        hdr_raw, val = part.split(b"\r\n\r\n", 1)
        val = val.rstrip(b"\r\n")
        if val.endswith(b"--"):
            val = val[:-2].rstrip(b"\r\n")
        hdr_str = hdr_raw.decode("utf-8", errors="replace")
        if 'name="' in hdr_str:
            name = hdr_str.split('name="', 1)[1].split('"', 1)[0]
            if 'filename="' in hdr_str:
                fields[name] = val
            else:
                fields[name] = val.decode("utf-8", errors="replace")
    return fields


class MockSttTtsServer:
    """Thread-safe local HTTP + RFC6455 WS server stubbing vLLM/CosyVoice/Kokoro/LLM."""

    def __init__(self) -> None:
        self.models: List[str] = [
            "ibm-granite/granite-speech-5.0-470m-turboctc",
            "FunAudioLLM/Fun-CosyVoice3-0.5B-2512",
            "hexgrad/Kokoro-82M",
            "Qwen/Qwen3-0.6B",
        ]
        self.models_status: int = 200
        self.models_raw: Optional[bytes] = None
        self.health_status: int = 200
        self.transcription_status: int = 200
        self.transcription_text: str = "check disk space"
        self.transcription_fn: Optional[Callable[[Dict[str, Any]], str]] = None
        self.realtime_fail_handshake: bool = False
        self.realtime_partials: List[str] = ["check"]
        self.realtime_final: Optional[str] = "check disk space"
        self.realtime_close_after_partials: bool = False
        self.chat_status: int = 200
        self.chat_reply: str = "TASK"
        self.chat_stream_tokens: List[str] = ["Doing ", "great!"]
        self.tts_status: int = 200
        self.tts_payload: bytes = _build_wav_tone(120, 24000)
        self.requests: List[Dict[str, Any]] = []
        self._lock = threading.Lock()
        self._httpd: Optional[socketserver.ThreadingTCPServer] = None
        self._thread: Optional[threading.Thread] = None
        self.port: int = 0

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def record_request(self, method: str, path: str, body: bytes = b"", headers: Optional[Dict[str, str]] = None, meta: Optional[Dict[str, Any]] = None) -> None:
        with self._lock:
            self.requests.append(
                {
                    "method": method,
                    "path": path.split("?", 1)[0],
                    "full_path": path,
                    "body": body,
                    "headers": dict(headers or {}),
                    "meta": dict(meta or {}),
                }
            )

    def count(self, path_prefix: str) -> int:
        with self._lock:
            return sum(1 for r in self.requests if r["path"].startswith(path_prefix))

    def matching(self, path_prefix: str) -> List[Dict[str, Any]]:
        with self._lock:
            return [r for r in self.requests if r["path"].startswith(path_prefix)]

    def reset_counts(self) -> None:
        with self._lock:
            self.requests.clear()

    def start(self) -> "MockSttTtsServer":
        owner = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                return

            def _send_json(self, code: int, obj: Any) -> None:
                raw = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _read_body(self) -> bytes:
                length = int(self.headers.get("Content-Length") or 0)
                return self.rfile.read(length) if length > 0 else b""

            def do_GET(self) -> None:
                path = self.path.split("?", 1)[0]
                hdrs = {k: v for k, v in self.headers.items()}
                if path == "/v1/realtime":
                    owner.record_request("GET", self.path, b"", hdrs)
                    if owner.realtime_fail_handshake:
                        self._send_json(503, {"error": "ws disabled"})
                        return
                    ws_key = self.headers.get("Sec-WebSocket-Key", "")
                    accept = base64.b64encode(hashlib.sha1((ws_key + _WS_GUID).encode("ascii")).digest()).decode("ascii")
                    self.send_response(101, "Switching Protocols")
                    self.send_header("Upgrade", "websocket")
                    self.send_header("Connection", "Upgrade")
                    self.send_header("Sec-WebSocket-Accept", accept)
                    self.end_headers()
                    sock = self.connection
                    sock.settimeout(3.0)
                    try:
                        while True:
                            op, payload = _ws_recv_client_frame(sock)
                            if op == 0x8:
                                break
                            if op in (0x1, 0x2):
                                msg = json.loads(payload.decode("utf-8", errors="replace"))
                                if msg.get("type") == "input_audio_buffer.commit":
                                    for p in owner.realtime_partials:
                                        _ws_send_server_frame(
                                            sock,
                                            0x1,
                                            json.dumps(
                                                {
                                                    "type": "conversation.item.input_audio_transcription.partial",
                                                    "transcript": p,
                                                }
                                            ).encode("utf-8"),
                                        )
                                    if owner.realtime_final is not None:
                                        _ws_send_server_frame(
                                            sock,
                                            0x1,
                                            json.dumps(
                                                {
                                                    "type": "conversation.item.input_audio_transcription.completed",
                                                    "transcript": owner.realtime_final,
                                                }
                                            ).encode("utf-8"),
                                        )
                                    elif owner.realtime_close_after_partials:
                                        _ws_send_server_frame(sock, 0x8, b"")
                                        break
                    except Exception:
                        pass
                    return

                owner.record_request("GET", self.path, b"", hdrs)
                if path == "/v1/models":
                    if owner.models_raw is not None:
                        self.send_response(owner.models_status)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(owner.models_raw)))
                        self.end_headers()
                        self.wfile.write(owner.models_raw)
                        return
                    if owner.models_status != 200:
                        self._send_json(owner.models_status, {"error": "unavailable"})
                        return
                    self._send_json(
                        200,
                        {"object": "list", "data": [{"id": m, "object": "model"} for m in owner.models]},
                    )
                    return

                if path == "/health":
                    self._send_json(owner.health_status, {"ok": owner.health_status == 200})
                    return

                self._send_json(404, {"error": "not found"})

            def do_POST(self) -> None:
                path = self.path.split("?", 1)[0]
                hdrs = {k: v for k, v in self.headers.items()}
                body = self._read_body()

                if path == "/v1/audio/transcriptions":
                    fields = _parse_multipart(self.headers.get("Content-Type", ""), body)
                    owner.record_request("POST", self.path, body, hdrs, meta={"fields": fields})
                    if owner.transcription_status != 200:
                        self._send_json(owner.transcription_status, {"error": "stt error"})
                        return
                    txt = (
                        owner.transcription_fn(fields)
                        if owner.transcription_fn is not None
                        else owner.transcription_text
                    )
                    self._send_json(200, {"text": txt})
                    return

                if path in ("/v1/audio/speech", "/tts", "/api/tts"):
                    try:
                        parsed = json.loads(body.decode("utf-8", errors="replace"))
                    except Exception:
                        parsed = {}
                    owner.record_request("POST", self.path, body, hdrs, meta={"json": parsed})
                    if owner.tts_status != 200:
                        self._send_json(owner.tts_status, {"error": "tts offline"})
                        return
                    wav = owner.tts_payload
                    self.send_response(200)
                    self.send_header("Content-Type", "audio/wav")
                    self.send_header("Content-Length", str(len(wav)))
                    self.end_headers()
                    self.wfile.write(wav)
                    return

                if path == "/v1/chat/completions":
                    try:
                        parsed = json.loads(body.decode("utf-8", errors="replace"))
                    except Exception:
                        parsed = {}
                    owner.record_request("POST", self.path, body, hdrs, meta={"json": parsed})
                    if owner.chat_status != 200:
                        self._send_json(owner.chat_status, {"error": "llm offline"})
                        return
                    if parsed.get("stream"):
                        chunks = [
                            f"data: {json.dumps({'choices': [{'delta': {'content': tok}}]})}\n\n"
                            for tok in owner.chat_stream_tokens
                        ]
                        chunks.append("data: [DONE]\n\n")
                        raw = "".join(chunks).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
                        self.send_header("Content-Length", str(len(raw)))
                        self.end_headers()
                        self.wfile.write(raw)
                        return
                    self._send_json(
                        200,
                        {"choices": [{"message": {"role": "assistant", "content": owner.chat_reply}}]},
                    )
                    return

                owner.record_request("POST", self.path, body, hdrs)
                self._send_json(404, {"error": "not found"})

        class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        self._httpd = _Server(("127.0.0.1", 0), _Handler)
        self.port = int(self._httpd.server_address[1])
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True, name="e2e-mock-stt-tts")
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass
            self._httpd = None


@pytest.fixture
def mock_stt_tts_server() -> Any:
    srv = MockSttTtsServer().start()
    try:
        yield srv
    finally:
        srv.stop()


# ── Fake Agy NDJSON Subprocess Stub ──────────────────────────────────────────


class _FakePipe:
    def __init__(self) -> None:
        self._items: List[str] = []
        self._cond = threading.Condition()
        self.closed = False
        self.written: List[str] = []

    def push(self, line: str) -> None:
        with self._cond:
            self._items.append(line)
            self._cond.notify_all()

    def close_eof(self) -> None:
        with self._cond:
            self.closed = True
            self._cond.notify_all()

    def __iter__(self):
        while True:
            with self._cond:
                while not self._items and not self.closed:
                    self._cond.wait(timeout=0.05)
                if not self._items:
                    return
                item = self._items.pop(0)
            yield item

    def write(self, data: str) -> int:
        self.written.append(data)
        return len(data)

    def flush(self) -> None:
        pass


class FakeAgyProc:
    def __init__(
        self,
        cmd: List[str],
        *,
        factory: "FakeAgyFactory",
        conv_id: str,
    ) -> None:
        self.cmd = list(cmd)
        self.pid = 90000 + len(factory.calls)
        self.conv_id = conv_id
        self.returncode: Optional[int] = None
        self.stdin = _FakePipe()
        self.stdout = _FakePipe()
        self.stderr = _FakePipe()
        self._factory = factory
        self._turn_count = 0

        if factory.reject_effort and "--effort" in self.cmd:
            idx = self.cmd.index("--effort")
            if idx + 1 < len(self.cmd) and self.cmd[idx + 1] == factory.reject_effort:
                self.stderr.push(
                    f'error: invalid model selection: model has no "{factory.reject_effort}" effort (available: low, medium, high)\n'
                )
                self.stderr.close_eof()
                self.stdout.close_eof()
                self.returncode = 1
                return

        def _boot() -> None:
            if factory.init_delay_sec > 0:
                time.sleep(factory.init_delay_sec)
            if self.returncode is not None:
                return
            if factory.hang_init:
                return
            if factory.emit_debug_banner:
                self.stdout.push("DEBUG: initializing antigravity runtime...\n")
            self.stdout.push(json.dumps({"event": "init", "conversation_id": self.conv_id}) + "\n")

        if factory.init_delay_sec > 0 or factory.hang_init:
            threading.Thread(target=_boot, daemon=True).start()
        else:
            _boot()

        orig_write = self.stdin.write

        def _on_stdin_write(data: str) -> int:
            orig_write(data)
            try:
                msg = json.loads(data)
            except Exception:
                return len(data)
            if msg.get("event") != "user":
                return len(data)
            content = str((msg.get("message") or {}).get("content") or "")
            factory.prompts.append(content)
            self._turn_count += 1
            turn_idx = self._turn_count

            def _respond() -> None:
                if factory.delay_per_turn > 0:
                    time.sleep(factory.delay_per_turn)
                if self.returncode is not None:
                    return
                if factory.crash_before_activity:
                    self.stderr.push("fatal crash before activity\n")
                    self.returncode = 1
                    self.stdout.close_eof()
                    self.stderr.close_eof()
                    return
                if factory.emit_malformed_json:
                    self.stdout.push("{malformed-json\n")
                reply = factory.reply_builder(turn_idx, content)
                self.stdout.push(
                    json.dumps(
                        {
                            "event": "step_update",
                            "step_update": {
                                "step_type": "tool",
                                "step_index": turn_idx,
                                "state": "ACTIVE",
                                "tool_name": "run_bash",
                            },
                        }
                    )
                    + "\n"
                )
                self.stdout.push(
                    json.dumps(
                        {
                            "event": "step_update",
                            "step_update": {
                                "step_type": "agent_response",
                                "step_index": turn_idx,
                                "state": "DONE",
                                "text_delta": reply,
                            },
                        }
                    )
                    + "\n"
                )
                if factory.crash_after_activity:
                    self.stderr.push("fatal crash after activity\n")
                    self.returncode = 1
                    self.stdout.close_eof()
                    self.stderr.close_eof()
                    return
                if factory.error_status:
                    self.stdout.push(
                        json.dumps(
                            {
                                "event": "result",
                                "result": {"status": "ERROR", "error": factory.error_status},
                            }
                        )
                        + "\n"
                    )
                    return
                self.stdout.push(
                    json.dumps(
                        {
                            "event": "result",
                            "result": {"status": "SUCCESS", "response": reply, "denied_actions": []},
                        }
                    )
                    + "\n"
                )

            if factory.delay_per_turn > 0:
                threading.Thread(target=_respond, daemon=True).start()
            else:
                _respond()
            return len(data)

        self.stdin.write = _on_stdin_write  # type: ignore[method-assign]

    def poll(self) -> Optional[int]:
        return self.returncode

    def terminate(self) -> None:
        self.returncode = 0
        self.stdout.close_eof()
        self.stderr.close_eof()

    def kill(self) -> None:
        self.returncode = -9
        self.stdout.close_eof()
        self.stderr.close_eof()

    def wait(self, timeout: Optional[float] = None) -> int:
        return 0 if self.returncode is None else self.returncode


class FakeAgyFactory:
    def __init__(self) -> None:
        self.calls: List[List[str]] = []
        self.procs: List[FakeAgyProc] = []
        self.prompts: List[str] = []
        self.init_delay_sec: float = 0.0
        self.delay_per_turn: float = 0.0
        self.reject_effort: Optional[str] = None
        self.emit_debug_banner: bool = False
        self.emit_malformed_json: bool = False
        self.hang_init: bool = False
        self.crash_before_activity: bool = False
        self.crash_after_activity: bool = False
        self.error_status: Optional[str] = None
        self.conv_prefix: str = "conv"
        self.reply_builder: Callable[[int, str], str] = lambda idx, _prompt: f"OK-{idx}"

    def __call__(self, cmd: List[str], **_kwargs: Any) -> FakeAgyProc:
        self.calls.append(list(cmd))
        proc = FakeAgyProc(cmd, factory=self, conv_id=f"{self.conv_prefix}-{len(self.calls)}")
        self.procs.append(proc)
        return proc


@pytest.fixture
def fake_agy_factory() -> FakeAgyFactory:
    return FakeAgyFactory()


# ── PCM Audio & Recorder Factories ───────────────────────────────────────────


class PcmAudioFactory:
    SAMPLE_RATE = 16000
    CHUNK_MS = 20
    CHUNK_SAMPLES = 320
    CHUNK_BYTES = 640

    def silence_frames(self, ms: int = 200, amp: int = 0) -> List[bytes]:
        count = max(1, int(ms // self.CHUNK_MS))
        frame = struct.pack(f"<{self.CHUNK_SAMPLES}h", *([amp] * self.CHUNK_SAMPLES))
        return [frame for _ in range(count)]

    def voice_frames(self, ms: int = 400, amp: int = 4500, freq: float = 210.0) -> List[bytes]:
        count = max(1, int(ms // self.CHUNK_MS))
        frames: List[bytes] = []
        idx = 0
        for _ in range(count):
            vals = []
            for _s in range(self.CHUNK_SAMPLES):
                v = int(amp * math.sin(2.0 * math.pi * freq * idx / self.SAMPLE_RATE))
                vals.append(max(-32767, min(32767, v)))
                idx += 1
            frames.append(struct.pack(f"<{self.CHUNK_SAMPLES}h", *vals))
        return frames

    def impulse_frames(self, ms: int = 100, amp: int = 5000) -> List[bytes]:
        """High-ZCR alternating polarity impulse frames (>0.75 ZCR) simulating clicks."""
        count = max(1, int(ms // self.CHUNK_MS))
        vals = [amp if (i % 2 == 0) else -amp for i in range(self.CHUNK_SAMPLES)]
        frame = struct.pack(f"<{self.CHUNK_SAMPLES}h", *vals)
        return [frame for _ in range(count)]

    def to_wav(self, frames: List[bytes]) -> bytes:
        return pcm16_to_wav_bytes(b"".join(frames), sample_rate=self.SAMPLE_RATE, channels=1)


@pytest.fixture
def pcm_audio_factory() -> PcmAudioFactory:
    return PcmAudioFactory()


class FakeRecorderStdout:
    def __init__(self, chunks: List[bytes], *, linger_after_eof: bool = False, chunk_delay: float = 0.0) -> None:
        self._chunks = list(chunks)
        self._idx = 0
        self._linger = linger_after_eof
        self._chunk_delay = float(chunk_delay)
        self.eof_reached = threading.Event()
        self.closed = False

    def read(self, _n: int) -> bytes:
        if self.closed:
            return b""
        if self._idx < len(self._chunks):
            if self._chunk_delay > 0:
                time.sleep(self._chunk_delay)
            c = self._chunks[self._idx]
            self._idx += 1
            return c
        self.eof_reached.set()
        if self._linger:
            time.sleep(0.02)
            return b"\x00" * 640
        return b""


class FakeRecorderProc:
    def __init__(
        self,
        chunks: List[bytes],
        *,
        returncode: int = 0,
        linger_after_eof: bool = False,
        chunk_delay: float = 0.0,
    ) -> None:
        self.stdout = FakeRecorderStdout(chunks, linger_after_eof=linger_after_eof, chunk_delay=chunk_delay)
        self._rc = returncode
        self.terminated = False

    def poll(self) -> Optional[int]:
        if self.terminated:
            return 0
        if self.stdout.eof_reached.is_set() and not self.stdout._linger:
            return self._rc
        return None

    def terminate(self) -> None:
        self.terminated = True
        self.stdout.closed = True

    def kill(self) -> None:
        self.terminated = True
        self.stdout.closed = True

    def wait(self, timeout: Optional[float] = None) -> int:
        return self._rc


@pytest.fixture
def fake_recorder_factory() -> Callable[..., FakeRecorderProc]:
    def _make(
        chunks: List[bytes],
        *,
        returncode: int = 0,
        linger_after_eof: bool = False,
        chunk_delay: float = 0.0,
    ) -> FakeRecorderProc:
        return FakeRecorderProc(
            chunks,
            returncode=returncode,
            linger_after_eof=linger_after_eof,
            chunk_delay=chunk_delay,
        )

    return _make


# ── Desktop Live Mode Harness ────────────────────────────────────────────────


class FakeUInput:
    def __init__(self) -> None:
        self.opened = True
        self._cur_x = 0.5
        self._cur_y = 0.5
        self.moves: List[Tuple[float, float, Optional[float]]] = []
        self.drags: List[Tuple[float, float, float, float, Optional[float]]] = []
        self.clicks: List[Tuple[int, int]] = []
        self.scrolls: List[int] = []
        self.keys: List[List[str]] = []
        self.typed: List[str] = []

    def open(self) -> bool:
        self.opened = True
        return True

    def close(self) -> None:
        self.opened = False

    def move_norm(self, nx: float, ny: float, duration: Optional[float] = None) -> None:
        self._cur_x, self._cur_y = nx, ny
        self.moves.append((nx, ny, duration))

    def click(self, button: int = 0x110, count: int = 1) -> None:
        self.clicks.append((button, count))

    def drag_norm(self, x1: float, y1: float, x2: float, y2: float, duration: Optional[float] = None) -> None:
        self._cur_x, self._cur_y = x2, y2
        self.drags.append((x1, y1, x2, y2, duration))

    def scroll(self, clicks: int) -> None:
        self.scrolls.append(clicks)

    def press_keys(self, key_names: Any) -> None:
        self.keys.append(list(key_names))

    def type_text(self, text: str) -> None:
        self.typed.append(text)


@pytest.fixture
def desktop_live_harness(isolated_tchiko_env: Dict[str, Any], fake_agy_factory: FakeAgyFactory) -> Any:
    """Full isolated Desktop Live Mode harness wired with TchikoApplication router, engine, voice, and fake agy."""
    from main import TchikoApplication
    from tchiko.agent_engine import TchikoAgentEngine

    tmp_path = isolated_tchiko_env["tmp_path"]
    fake_agy_bin = tmp_path / "agy"
    fake_agy_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_agy_bin.chmod(0o755)

    cfg = ConfigManager(config_path=isolated_tchiko_env["config_path"])
    cfg.set_all_permissions(True)
    cfg.data.setdefault("agent", {})["use_antigravity_sdk"] = False
    cfg.data["agent"]["use_agy_cli_fallback"] = True
    cfg.data["agent"]["warm_session"] = True
    cfg.data.setdefault("live_mode", {})["enabled"] = True
    cfg.data["live_mode"]["silent_actions"] = True
    cfg.data["live_mode"]["command_path"] = "current"
    cfg.data.setdefault("voice", {})["enabled"] = True
    cfg.data["voice"]["speak_acknowledgements"] = False
    cfg.data["voice"]["speak_progress"] = False
    cfg.data["voice"]["speak_completions"] = False
    cfg.data.setdefault("learning", {})["brain_auto_consolidate"] = False
    cfg.save(notify=False)

    toolkit = LinuxSystemToolkit(cfg, audit_log_path=isolated_tchiko_env["audit_log_path"])
    engine = TchikoAgentEngine(cfg, toolkit, experiences_dir=tmp_path / "experiences")
    engine.agy_bin = str(fake_agy_bin)
    engine._warm_agy = WarmAgySession(popen_factory=fake_agy_factory, event_idle_timeout_sec=30.0)
    engine.desktop_agent.arm_live_vision = lambda: (True, "fake-live-vision")  # type: ignore[method-assign]
    engine.desktop_agent.disarm_live_vision = lambda: None  # type: ignore[method-assign]

    cursor_events: List[Tuple[str, float, float, str]] = []
    fake_uinput = FakeUInput()
    engine.desktop_agent._controller._uinput = fake_uinput  # type: ignore[assignment]
    engine.desktop_agent._controller.backend = "uinput"
    engine.desktop_agent._controller.ensure_ready = lambda *_a, **_k: (True, "fake-uinput")  # type: ignore[method-assign]
    engine.desktop_agent._controller.on_cursor_event = (
        lambda ev, nx, ny, det="": cursor_events.append((ev, nx, ny, det))
    )
    engine.desktop_agent._controller._query_pointer_norm = lambda: (0.15, 0.25)  # type: ignore[method-assign]
    pointer_restores: List[Tuple[float, float]] = []

    def _spy_restore(nx: float, ny: float) -> None:
        pointer_restores.append((nx, ny))
        fake_uinput.move_norm(nx, ny, duration=0.0)

    engine.desktop_agent._controller._restore_pointer_silent = _spy_restore  # type: ignore[method-assign]

    voice_states: List[Tuple[str, str]] = []
    voice_engine = TchikoVoiceEngine(cfg, on_voice_state=lambda s, d: voice_states.append((s, d)))
    spoken: List[str] = []
    acks: List[str] = []
    voice_engine.speak = lambda text, **_k: spoken.append(text)  # type: ignore[method-assign]
    voice_engine.speak_ack = lambda text, **_k: acks.append(text)  # type: ignore[method-assign]
    voice_engine._warm_up_model = lambda: None  # type: ignore[method-assign]
    voice_engine._spawn_recorder = lambda: FakeRecorderProc([], linger_after_eof=True)  # type: ignore[method-assign]

    app = TchikoApplication.__new__(TchikoApplication)
    app.config = cfg
    app.toolkit = toolkit
    app.engine = engine
    app.voice_engine = voice_engine
    app._live_voice_turn = 0
    app._last_voice_utterance_gen = 0
    app._active_voice_stream = None
    app._tchiko_response_spoken = False
    app._ack_cancel_event = None
    app.GLib = SimpleNamespace(idle_add=lambda fn, *args: fn(*args))

    bubbles: List[str] = []
    logs: List[Tuple[str, str]] = []
    submitted: List[Tuple[str, bool]] = []
    completions: List[Tuple[str, str]] = []
    completion_event = threading.Event()

    def _submit_inline(prompt: str, from_voice: bool = False) -> None:
        submitted.append((prompt, from_voice))
        completion_event.clear()

        def _done(full_text: str) -> None:
            completions.append((prompt, full_text))
            app._on_agent_response_done(prompt, full_text, from_voice)
            completion_event.set()

        sig = inspect.signature(engine.process_prompt_async)
        kwargs: Dict[str, Any] = {}
        if "live_direct" in sig.parameters:
            try:
                from tchiko.live_config import should_use_direct_live_fast_path

                kwargs["live_direct"] = bool(from_voice and should_use_direct_live_fast_path(cfg.data, prompt))
            except Exception:
                kwargs["live_direct"] = bool(from_voice)

        engine.process_prompt_async(
            prompt=prompt,
            on_thought=lambda _t: None,
            on_tool_call=lambda n, a: app._on_agent_tool_progress(n, a),
            on_token=lambda tok: app._on_agent_response_token(0, tok, from_voice),
            on_complete=_done,
            on_state_change=lambda _s: None,
            **kwargs,
        )

    app.assistant_win = SimpleNamespace(
        record_live_log=lambda tag, text: logs.append((tag, text)),
        submit_inline_prompt=_submit_inline,
    )
    app.ghost_win = SimpleNamespace(
        show_speech_bubble=lambda text, **_k: bubbles.append(text),
        set_voice_state=lambda *_a: None,
        set_live_vision_active=lambda *_a: None,
        set_desktop_control_active=lambda *_a: None,
    )

    live_mode = LiveModeController(
        config=cfg,
        voice_engine=voice_engine,
        desktop_agent=engine.desktop_agent,
        on_state_change=app._on_live_mode_state,
        on_warm_agent=engine.warm_antigravity_session,
    )
    if live_mode.upgrade is not None:
        from tchiko.live_upgrade import LiveUpgradeRuntime

        live_mode.upgrade = LiveUpgradeRuntime(
            cfg,
            telemetry_path=isolated_tchiko_env["telemetry_path"],
            memory_path=isolated_tchiko_env["semantic_path"],
        )
        live_mode.upgrade.desktop_agent = engine.desktop_agent
        engine.desktop_agent.live_upgrade = live_mode.upgrade
        voice_engine.live_upgrade = live_mode.upgrade
        voice_engine.speech_timer = live_mode.upgrade.speech_timer

    app.live_mode = live_mode
    voice_engine.on_transcript = app._on_voice_transcript

    classify_calls: List[str] = []
    orig_classify = voice_engine.classify_voice_turn

    def _spy_classify(text: str, history: Optional[List[dict]] = None) -> str:
        classify_calls.append(text)
        return orig_classify(text, history=history)

    voice_engine.classify_voice_turn = _spy_classify  # type: ignore[method-assign]

    noca_calls: List[str] = []
    orig_try_noca = noca_live_mod.try_noca_live_command

    def _spy_noca(query: str, should_continue: Optional[Callable[[], bool]] = None) -> Any:
        noca_calls.append(query)
        return orig_try_noca(query, should_continue=should_continue)

    with patch.object(noca_live_mod, "try_noca_live_command", side_effect=_spy_noca):
        try:
            yield SimpleNamespace(
                app=app,
                assistant_win=app.assistant_win,
                config=cfg,
                toolkit=toolkit,
                engine=engine,
                voice_engine=voice_engine,
                live_mode=live_mode,
                fake_agy=fake_agy_factory,
                fake_uinput=fake_uinput,
                cursor_events=cursor_events,
                pointer_restores=pointer_restores,
                spoken=spoken,
                acks=acks,
                bubbles=bubbles,
                logs=logs,
                submitted=submitted,
                completions=completions,
                completion_event=completion_event,
                classify_calls=classify_calls,
                noca_calls=noca_calls,
                voice_states=voice_states,
                tmp_path=tmp_path,
            )
        finally:
            try:
                app._quitting = True
                app._cancel_active_voice_stream(mute_pending=True)
            except Exception:
                pass
            try:
                live_mode.stop()
            except Exception:
                pass
            try:
                pool = getattr(app, "_direct_dispatch_pool", None)
                if pool is not None:
                    pool.shutdown()
            except Exception:
                pass
            try:
                deadline = time.monotonic() + 2.0
                while engine.active_task_count() > 0 and time.monotonic() < deadline:
                    time.sleep(0.005)
            except Exception:
                pass
            try:
                engine.brain.stop_scheduler()
            except Exception:
                pass
            try:
                engine.shutdown()
            except Exception:
                pass


# ── Real Encrypted Remote Control Test Client & Harness ──────────────────────


class RcTestClient:
    """Asyncio WebSocket + ECDH/HKDF/AES-256-GCM SecureChannel client for Tchiko RC."""

    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port
        self.reader: Optional[asyncio.StreamReader] = None
        self.writer: Optional[asyncio.StreamWriter] = None
        self.channel: Optional[SecureChannel] = None
        self.messages: List[Dict[str, Any]] = []
        self.inbox: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()
        self.close_code: Optional[int] = None
        self.safety_code: str = ""
        self.device_id: str = ""
        self.resume_secret: str = ""
        self._recv_task: Optional[asyncio.Task[None]] = None

    async def _ws_connect(self) -> None:
        self.reader, self.writer = await asyncio.open_connection(self.host, self.port)
        ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET /ws HTTP/1.1\r\n"
            f"Host: {self.host}:{self.port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {ws_key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        self.writer.write(req)
        await self.writer.drain()
        hdr = await self.reader.readuntil(b"\r\n\r\n")
        if b"101" not in hdr.split(b"\r\n", 1)[0]:
            raise ConnectionError(f"WS upgrade failed: {hdr!r}")

    async def _ws_send_frame(self, opcode: int, payload: bytes) -> None:
        assert self.writer is not None
        mask = os.urandom(4)
        hdr = bytearray([0x80 | (opcode & 0x0F)])
        n = len(payload)
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126)
            hdr.extend(struct.pack("!H", n))
        else:
            hdr.append(0x80 | 127)
            hdr.extend(struct.pack("!Q", n))
        hdr.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.writer.write(bytes(hdr) + masked)
        await self.writer.drain()

    async def _ws_recv_frame(self) -> Tuple[int, bytes]:
        assert self.reader is not None
        hdr = await self.reader.readexactly(2)
        op = hdr[0] & 0x0F
        masked = bool(hdr[1] & 0x80)
        n = hdr[1] & 0x7F
        if n == 126:
            n = struct.unpack("!H", await self.reader.readexactly(2))[0]
        elif n == 127:
            n = struct.unpack("!Q", await self.reader.readexactly(8))[0]
        mask = await self.reader.readexactly(4) if masked else b""
        payload = await self.reader.readexactly(n)
        if masked:
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        return op, payload

    async def _handshake(self, mode: str, *, session_bytes: bytes = b"", device_id: str = "", secret: bytes = b"", device_name: str = "E2E Client") -> Dict[str, Any]:
        await self._ws_connect()
        op, raw = await self._ws_recv_frame()
        assert op == 0x1
        hello = json.loads(raw.decode("utf-8"))
        assert hello["type"] == "hello"

        srv_pub = b64u_decode(hello["server_pub"])
        srv_nonce = b64u_decode(hello["server_nonce"])
        cli_kp = EcdhKeyPair()
        cli_nonce = secrets.token_bytes(16)
        shared = cli_kp.shared_secret(srv_pub)

        if mode == "pair":
            ctx = b"pair:" + session_bytes
        else:
            ctx = b"resume:" + b64u_decode(device_id)
        th = transcript_hash(ctx, cli_kp.public_raw, srv_pub, cli_nonce, srv_nonce)
        c2s_key, s2c_key, confirm_key = derive_session_keys(shared, secret, th)
        cli_proof = proof(confirm_key, b"client", th)

        auth_msg: Dict[str, Any] = {
            "type": "auth",
            "mode": mode,
            "client_pub": b64u_encode(cli_kp.public_raw),
            "client_nonce": b64u_encode(cli_nonce),
            "proof": b64u_encode(cli_proof),
            "device_name": device_name,
        }
        if mode == "pair":
            auth_msg["session_id"] = b64u_encode(session_bytes)
        else:
            auth_msg["device_id"] = device_id

        await self._ws_send_frame(0x1, json.dumps(auth_msg).encode("utf-8"))
        op2, raw2 = await self._ws_recv_frame()
        if op2 == 0x8:
            self.close_code = struct.unpack("!H", raw2[:2])[0] if len(raw2) >= 2 else 1000
            raise ConnectionError(f"closed {self.close_code}")
        resp = json.loads(raw2.decode("utf-8"))
        if resp.get("type") == "auth_error":
            op3, raw3 = await self._ws_recv_frame()
            if op3 == 0x8 and len(raw3) >= 2:
                self.close_code = struct.unpack("!H", raw3[:2])[0]
            return resp
        assert resp["type"] == "auth_ok"
        self.safety_code = resp["safety_code"]
        assert self.safety_code == safety_code(th)
        self.channel = SecureChannel(
            send_key=c2s_key,
            recv_key=s2c_key,
            send_dir=DIR_CLIENT_TO_SERVER,
            recv_dir=DIR_SERVER_TO_CLIENT,
        )
        self._recv_task = asyncio.create_task(self._recv_loop())
        if mode == "pair":
            paired = await self.recv_until(lambda m: m.get("type") == "paired", timeout=3.0)
            self.device_id = paired["device_id"]
            self.resume_secret = paired["resume_secret"]
        await self.recv_until(lambda m: m.get("type") == "state_sync", timeout=3.0)
        return resp

    async def pair(self, pairing_session: Any, device_name: str = "E2E Client") -> Dict[str, Any]:
        return await self._handshake(
            "pair",
            session_bytes=pairing_session.payload.session_bytes,
            secret=pairing_session.payload.secret,
            device_name=device_name,
        )

    async def resume(self, device_id: str, resume_secret: str, device_name: str = "E2E Client") -> Dict[str, Any]:
        return await self._handshake(
            "resume",
            device_id=device_id,
            secret=b64u_decode(resume_secret),
            device_name=device_name,
        )

    async def _recv_loop(self) -> None:
        assert self.channel is not None
        try:
            while True:
                op, raw = await self._ws_recv_frame()
                if op == 0x8:
                    self.close_code = struct.unpack("!H", raw[:2])[0] if len(raw) >= 2 else 1000
                    break
                if op == 0x9:
                    await self._ws_send_frame(0xA, raw)
                    continue
                if op == 0x2:
                    plain = self.channel.open(raw)
                    msg = json.loads(plain.decode("utf-8"))
                    self.messages.append(msg)
                    await self.inbox.put(msg)
        except Exception:
            pass

    async def send_json(self, msg: Dict[str, Any]) -> None:
        assert self.channel is not None
        frame = self.channel.seal(json.dumps(msg).encode("utf-8"))
        await self._ws_send_frame(0x2, frame)

    async def recv_until(self, pred: Callable[[Dict[str, Any]], bool], timeout: float = 5.0) -> Dict[str, Any]:
        for m in self.messages:
            if pred(m):
                return m
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            rem = max(0.05, deadline - time.monotonic())
            try:
                m = await asyncio.wait_for(self.inbox.get(), timeout=rem)
            except asyncio.TimeoutError:
                break
            if pred(m):
                return m
        raise TimeoutError("Timed out waiting for RC message matching predicate")

    async def close(self) -> None:
        if self._recv_task is not None:
            self._recv_task.cancel()
        if self.writer is not None:
            try:
                await self._ws_send_frame(0x8, b"")
            except Exception:
                pass
            try:
                self.writer.close()
            except Exception:
                pass


@pytest.fixture
def remote_live_harness(desktop_live_harness: Any) -> Any:
    """Real RemoteControlService over localhost WS attached to isolated desktop_live_harness."""
    tmp = desktop_live_harness.tmp_path
    service = RemoteControlService(
        config=desktop_live_harness.config,
        toolkit=desktop_live_harness.toolkit,
        engine=desktop_live_harness.engine,
        host="127.0.0.1",
        port=0,
        use_tls=False,
        tunnel_enabled=False,
        pair_store_path=tmp / "rc_pair.json",
        cert_dir=tmp / "certs",
    )
    service.attach_live_mode(desktop_live_harness.live_mode, desktop_live_harness.voice_engine)
    port = service.start()

    def _client_factory() -> RcTestClient:
        return RcTestClient("127.0.0.1", port)

    try:
        yield SimpleNamespace(
            service=service,
            port=port,
            desktop=desktop_live_harness,
            make_client=_client_factory,
        )
    finally:
        service.stop()
