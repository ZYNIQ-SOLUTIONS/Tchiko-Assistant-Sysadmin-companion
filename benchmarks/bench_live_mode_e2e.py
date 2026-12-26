"""Reproducible end-to-end Live Mode latency benchmark for Tchiko Assistant.

Measures before-vs-after performance completely offline by default (using an
in-process HTTP/1.1 + RFC6455 WebSocket mock server and an isolated NDJSON
``stub_agy.py`` subprocess in a temporary directory), while optionally probing
the real host ``agy`` CLI (``--real-agy``) in an isolated workspace:

1. Transcript arrival -> Antigravity dispatch (legacy classifier/slow path vs
   M3 direct-execute fast path & off-GTK standby pool).
2. STT pipeline, utterance coalescer, HTTP/WS connection reuse, model probe
   cache (``warm_models_probes == 0``), and unreachable-port backoff.
3. Warm persistent ``WarmAgySession`` vs cold one-shot ``agy -p`` execution
   and lean ``_build_context_brief(..., live_direct=True)``.
4. Remote Control E2EE ``live_voice_utterance`` fast path and
   ``DesktopInputController`` / ``VirtualRedCursor`` pointer preservation.

Guarantees ``PROJECT_ROOT / "antigravity.yaml"`` and
``PROJECT_ROOT / "config" / "settings.json"`` are never mutated.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
from contextlib import contextmanager
import hashlib
import http.server
import inspect
import json
import logging
import math
import os
import secrets
import shutil
import socket
import socketserver
import statistics
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import tchiko.agent_engine as agent_engine_mod
import tchiko.brain as brain_mod
import tchiko.chat_sessions as chat_sessions_mod
import tchiko.config_manager as config_manager_mod
import tchiko.desktop_agent as desktop_agent_mod
import tchiko.env_store as env_store_mod
import tchiko.live_reflection as live_reflection_mod
import tchiko.live_telemetry as live_telemetry_mod
import tchiko.noca_live as noca_live_mod
import tchiko.screen_stream as screen_stream_mod
import tchiko.semantic_memory as semantic_memory_mod
import tchiko.system_tools as system_tools_mod
from tchiko.antigravity_runtime import AgyLaunchSpec, WarmAgySession
from tchiko.chat_sessions import PerSessionMem0Store
from tchiko.config_manager import ConfigManager
from tchiko.desktop_agent import DesktopActionRecorder, DesktopInputController
from tchiko.gemini_speech import reset_gemini_speech_backoff
from tchiko.live_config import (
    should_use_direct_live_fast_path,
    silent_actions_enabled,
)
from tchiko.live_mode import LiveModeController
from tchiko.live_reflection import maybe_export_jsonl, run_reflection
from tchiko.live_telemetry import LiveTelemetryStore
from tchiko.live_upgrade import LiveUpgradeRuntime
from tchiko.model_probe_cache import (
    close_http_pool,
    invalidate_model_probe_cache,
    is_probe_in_backoff,
)
from tchiko.noca_live import (
    invalidate_noca_probe_cache,
    invalidate_noca_settings_cache,
)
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
from tchiko.streaming_stt import (
    close_realtime_ws_pool,
    probe_models,
    transcribe_live,
    transcribe_wav_vllm,
)
from tchiko.system_tools import LinuxSystemToolkit
from tchiko.voice_engine import (
    TchikoVoiceEngine,
    UtteranceTurnCoalescer,
    pcm16_to_wav_bytes,
)

_ANTIGRAVITY_YAML_FILE = PROJECT_ROOT / "antigravity.yaml"
_SETTINGS_JSON_FILE = PROJECT_ROOT / "config" / "settings.json"
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

_ENV_SCRUB_KEYS = (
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
)


def _sha256_file(path: Path) -> Tuple[bool, str]:
    if not path.exists():
        return False, ""
    return True, hashlib.sha256(path.read_bytes()).hexdigest()


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(pct * (len(ordered) - 1))))
    return float(ordered[idx])


def _summary_stats(values: List[float]) -> Dict[str, float]:
    if not values:
        return {"min": 0.0, "median": 0.0, "p95": 0.0, "max": 0.0}
    ordered = sorted(values)
    return {
        "min": round(ordered[0], 4),
        "median": round(float(statistics.median(ordered)), 4),
        "p95": round(_percentile(ordered, 0.95), 4),
        "max": round(ordered[-1], 4),
    }


def _build_wav_tone(duration_ms: int = 120, sample_rate: int = 16000) -> bytes:
    n_samples = max(1, int(sample_rate * duration_ms / 1000))
    samples = [
        int(6000 * math.sin(2.0 * math.pi * 440.0 * i / sample_rate))
        for i in range(n_samples)
    ]
    pcm = struct.pack(f"<{n_samples}h", *samples)
    return pcm16_to_wav_bytes(pcm, sample_rate=sample_rate, channels=1)


# ── Isolation Layer ──────────────────────────────────────────────────────────


@contextmanager
def _isolated_bench_env() -> Iterator[Dict[str, Any]]:
    """Isolate all mutable configs, YAML, DBs, env_store, env vars, and probe caches."""
    from tchiko import experiences as experiences_mod
    from tchiko.brain import AdaptiveBrain
    from tchiko.experiences import ExperienceRegistry
    from tchiko.remote.service import RemoteControlService

    agy_before = _sha256_file(_ANTIGRAVITY_YAML_FILE)
    settings_before = _sha256_file(_SETTINGS_JSON_FILE)

    orig_external_urls = {
        "TCHIKO_STT_URL": os.environ.get("TCHIKO_STT_URL", ""),
        "TCHIKO_TTS_URL": os.environ.get("TCHIKO_TTS_URL", ""),
    }

    prev_store_dir = env_store_mod.active_store_dir()
    orig_cfg_path = config_manager_mod.CONFIG_PATH
    orig_yaml_path = config_manager_mod.ANTIGRAVITY_YAML_PATH
    orig_mem_file = agent_engine_mod.MEMORY_FILE
    orig_engine_db_path = agent_engine_mod.CHAT_DB_PATH
    orig_engine_exp_dir = agent_engine_mod.EXPERIENCES_DIR
    orig_exp_dir = experiences_mod.EXPERIENCES_DIR
    orig_rc_pair_path = RemoteControlService.DEFAULT_PAIR_STORE_PATH
    orig_rc_cert_dir = RemoteControlService.DEFAULT_CERT_DIR
    orig_macros_path = desktop_agent_mod.MACROS_PATH
    orig_db_path = chat_sessions_mod.CHAT_DB_PATH
    orig_audit_path = system_tools_mod.AUDIT_LOG_PATH
    orig_tel_db_path = live_telemetry_mod.DEFAULT_DB_PATH
    orig_sem_mem_path = semantic_memory_mod.DEFAULT_MEM_PATH
    orig_refl_rules = live_reflection_mod.DEFAULT_RULES
    orig_refl_export = live_reflection_mod.DEFAULT_EXPORT
    orig_token_path = screen_stream_mod.RESTORE_TOKEN_PATH
    orig_brain_paths = (
        brain_mod.BRAIN_KNOWLEDGE_PATH,
        brain_mod.BRAIN_HISTORY_PATH,
        brain_mod.DEFAULT_AUDIT_LOG_PATH,
        brain_mod.DEFAULT_MEMORY_PATH,
        brain_mod.DEFAULT_CHAT_DB_PATH,
        brain_mod.DEFAULT_MACROS_PATH,
    )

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

    saved_env: Dict[str, Optional[str]] = {}
    for k in (*_ENV_SCRUB_KEYS, "TCHIKO_LIVE_GEMINI_SPEECH", "OPENBLAS_NUM_THREADS"):
        saved_env[k] = os.environ.get(k)

    tmp_ctx: Optional[tempfile.TemporaryDirectory[str]] = None
    try:
        tmp_ctx = tempfile.TemporaryDirectory(prefix="tchiko_bench_e2e_")
        tmp_path = Path(tmp_ctx.name)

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

        env_store_mod.bind_store_dir(tmp_path)
        env_store_mod.reset_store_cache()

        config_manager_mod.CONFIG_PATH = cfg_path
        config_manager_mod.ANTIGRAVITY_YAML_PATH = yaml_path
        agent_engine_mod.MEMORY_FILE = mem_path
        agent_engine_mod.CHAT_DB_PATH = db_path
        agent_engine_mod.EXPERIENCES_DIR = experiences_dir
        experiences_mod.EXPERIENCES_DIR = experiences_dir
        RemoteControlService.DEFAULT_PAIR_STORE_PATH = rc_pair_path
        RemoteControlService.DEFAULT_CERT_DIR = rc_cert_dir
        desktop_agent_mod.MACROS_PATH = macros_path
        chat_sessions_mod.CHAT_DB_PATH = db_path
        system_tools_mod.AUDIT_LOG_PATH = audit_path
        live_telemetry_mod.DEFAULT_DB_PATH = telemetry_path
        semantic_memory_mod.DEFAULT_MEM_PATH = semantic_path
        live_reflection_mod.DEFAULT_RULES = reflect_rules_path
        live_reflection_mod.DEFAULT_EXPORT = reflect_export_path
        screen_stream_mod.RESTORE_TOKEN_PATH = screencast_token_path
        brain_mod.BRAIN_KNOWLEDGE_PATH = brain_knowledge_path
        brain_mod.BRAIN_HISTORY_PATH = brain_history_path
        brain_mod.DEFAULT_AUDIT_LOG_PATH = audit_path
        brain_mod.DEFAULT_MEMORY_PATH = mem_path
        brain_mod.DEFAULT_CHAT_DB_PATH = db_path
        brain_mod.DEFAULT_MACROS_PATH = macros_path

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

        for k in _ENV_SCRUB_KEYS:
            os.environ.pop(k, None)
        os.environ["TCHIKO_LIVE_GEMINI_SPEECH"] = "0"
        os.environ["OPENBLAS_NUM_THREADS"] = "1"

        invalidate_model_probe_cache()
        invalidate_noca_probe_cache()
        invalidate_noca_settings_cache()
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
            "orig_external_urls": orig_external_urls,
            "agy_before": agy_before,
            "settings_before": settings_before,
        }
    finally:
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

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

        (
            brain_mod.BRAIN_KNOWLEDGE_PATH,
            brain_mod.BRAIN_HISTORY_PATH,
            brain_mod.DEFAULT_AUDIT_LOG_PATH,
            brain_mod.DEFAULT_MEMORY_PATH,
            brain_mod.DEFAULT_CHAT_DB_PATH,
            brain_mod.DEFAULT_MACROS_PATH,
        ) = orig_brain_paths
        screen_stream_mod.RESTORE_TOKEN_PATH = orig_token_path
        live_reflection_mod.DEFAULT_EXPORT = orig_refl_export
        live_reflection_mod.DEFAULT_RULES = orig_refl_rules
        semantic_memory_mod.DEFAULT_MEM_PATH = orig_sem_mem_path
        live_telemetry_mod.DEFAULT_DB_PATH = orig_tel_db_path
        system_tools_mod.AUDIT_LOG_PATH = orig_audit_path
        chat_sessions_mod.CHAT_DB_PATH = orig_db_path
        desktop_agent_mod.MACROS_PATH = orig_macros_path
        RemoteControlService.DEFAULT_CERT_DIR = orig_rc_cert_dir
        RemoteControlService.DEFAULT_PAIR_STORE_PATH = orig_rc_pair_path
        experiences_mod.EXPERIENCES_DIR = orig_exp_dir
        agent_engine_mod.EXPERIENCES_DIR = orig_engine_exp_dir
        agent_engine_mod.CHAT_DB_PATH = orig_engine_db_path
        agent_engine_mod.MEMORY_FILE = orig_mem_file
        config_manager_mod.ANTIGRAVITY_YAML_PATH = orig_yaml_path
        config_manager_mod.CONFIG_PATH = orig_cfg_path
        env_store_mod.bind_store_dir(prev_store_dir)
        env_store_mod.reset_store_cache()

        try:
            close_realtime_ws_pool()
        except Exception:
            pass
        try:
            close_http_pool()
        except Exception:
            pass

        invalidate_model_probe_cache()
        invalidate_noca_probe_cache()
        invalidate_noca_settings_cache()
        reset_gemini_speech_backoff()

        if tmp_ctx is not None:
            tmp_ctx.cleanup()

        agy_after = _sha256_file(_ANTIGRAVITY_YAML_FILE)
        settings_after = _sha256_file(_SETTINGS_JSON_FILE)
        if agy_after != agy_before:
            raise RuntimeError(
                f"PROJECT_ROOT/antigravity.yaml mutated: before={agy_before!r}, after={agy_after!r}"
            )
        if settings_after != settings_before:
            raise RuntimeError(
                f"PROJECT_ROOT/config/settings.json mutated: before={settings_before!r}, after={settings_after!r}"
            )


# ── Local HTTP/1.1 + RFC6455 WS Mock Server (TCP_NODELAY) ───────────────────


def _ws_send_server_frame(sock: socket.socket, opcode: int, payload: bytes) -> None:
    header = bytearray([0x80 | (opcode & 0x0F)])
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


class _LocalMockSttServer:
    """Thread-safe loopback HTTP/1.1 + WS server with Nagle disabled."""

    def __init__(self) -> None:
        self.models = [
            "ibm-granite/granite-speech-5.0-470m-turboctc",
            "Qwen/Qwen3-0.6B",
        ]
        self.transcription_text = "check disk space"
        self.realtime_final = "check disk space"
        self.chat_reply = "TASK"
        self.requests: List[Tuple[str, str]] = []
        self.ws_commits = 0
        self.tcp_connections = 0
        self._lock = threading.Lock()
        self._stopping = False
        self._client_sockets: set[socket.socket] = set()
        self._handler_threads: List[threading.Thread] = []
        self._httpd: Optional[socketserver.ThreadingTCPServer] = None
        self._thread: Optional[threading.Thread] = None
        self.port = 0

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def record(self, method: str, path: str) -> None:
        with self._lock:
            self.requests.append((method, path.split("?", 1)[0]))

    def count(self, path_prefix: str) -> int:
        with self._lock:
            return sum(1 for _m, p in self.requests if p.startswith(path_prefix))

    def reset_counts(self) -> None:
        with self._lock:
            self.requests.clear()
            self.ws_commits = 0
            self.tcp_connections = 0

    def start(self) -> "_LocalMockSttServer":
        owner = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            disable_nagle_algorithm = True

            def setup(self) -> None:
                super().setup()
                with owner._lock:
                    owner.tcp_connections += 1
                    if isinstance(self.connection, socket.socket):
                        owner._client_sockets.add(self.connection)

            def finish(self) -> None:
                with owner._lock:
                    if isinstance(self.connection, socket.socket):
                        owner._client_sockets.discard(self.connection)
                super().finish()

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
                if path == "/v1/realtime":
                    owner.record("GET", self.path)
                    ws_key = self.headers.get("Sec-WebSocket-Key", "")
                    accept = base64.b64encode(
                        hashlib.sha1((ws_key + _WS_GUID).encode("ascii")).digest()
                    ).decode("ascii")
                    self.send_response(101, "Switching Protocols")
                    self.send_header("Upgrade", "websocket")
                    self.send_header("Connection", "Upgrade")
                    self.send_header("Sec-WebSocket-Accept", accept)
                    self.end_headers()
                    sock = self.connection
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    sock.settimeout(5.0)
                    try:
                        while True:
                            op, payload = _ws_recv_client_frame(sock)
                            if op == 0x8:
                                break
                            if op in (0x1, 0x2):
                                msg = json.loads(payload.decode("utf-8", errors="replace"))
                                if msg.get("type") == "input_audio_buffer.commit":
                                    with owner._lock:
                                        owner.ws_commits += 1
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
                    except Exception:
                        pass
                    return

                owner.record("GET", self.path)
                if path == "/v1/models":
                    self._send_json(
                        200,
                        {
                            "object": "list",
                            "data": [{"id": m, "object": "model"} for m in owner.models],
                        },
                    )
                    return
                if path == "/health":
                    self._send_json(200, {"ok": True})
                    return
                self._send_json(404, {"error": "not found"})

            def do_POST(self) -> None:
                path = self.path.split("?", 1)[0]
                _ = self._read_body()
                owner.record("POST", self.path)
                if path == "/v1/audio/transcriptions":
                    self._send_json(200, {"text": owner.transcription_text})
                    return
                if path == "/v1/chat/completions":
                    self._send_json(
                        200,
                        {
                            "choices": [
                                {"message": {"role": "assistant", "content": owner.chat_reply}}
                            ]
                        },
                    )
                    return
                self._send_json(404, {"error": "not found"})

        class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            allow_reuse_address = True

            def process_request(self, request: Any, client_address: Any) -> None:
                with owner._lock:
                    if owner._stopping:
                        try:
                            request.close()
                        except Exception:
                            pass
                        return
                    if isinstance(request, socket.socket):
                        owner._client_sockets.add(request)
                    owner._handler_threads = [
                        th for th in owner._handler_threads if th.is_alive()
                    ]
                    t = threading.Thread(
                        target=self.process_request_thread,
                        args=(request, client_address),
                        daemon=self.daemon_threads,
                        name="bench-mock-stt-req",
                    )
                    owner._handler_threads.append(t)
                t.start()

            def handle_error(self, request: Any, client_address: Any) -> None:
                with owner._lock:
                    stopping = owner._stopping
                if stopping:
                    return
                super().handle_error(request, client_address)

        self._httpd = _Server(("127.0.0.1", 0), _Handler)
        self.port = int(self._httpd.server_address[1])
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, daemon=True, name="bench-mock-stt"
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        with self._lock:
            self._stopping = True
            httpd = self._httpd
            self._httpd = None
        if httpd is not None:
            try:
                httpd.shutdown()
            except Exception:
                pass
            try:
                httpd.server_close()
            except Exception:
                pass
        with self._lock:
            sockets = list(self._client_sockets)
            self._client_sockets.clear()
            threads = list(self._handler_threads)
            self._handler_threads.clear()
        for sock in sockets:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
        accept_thread = self._thread
        self._thread = None
        if accept_thread is not None and accept_thread.is_alive():
            accept_thread.join(timeout=2.0)
        for th in threads:
            if th.is_alive() and th is not threading.current_thread():
                th.join(timeout=2.0)
        for sock in sockets:
            try:
                sock.close()
            except Exception:
                pass


# ── Fake Agy In-Process & Subprocess Stubs ───────────────────────────────────


class _FakePipe:
    def __init__(self) -> None:
        self._items: List[str] = []
        self._cond = threading.Condition()
        self.closed = False

    def push(self, line: str) -> None:
        with self._cond:
            self._items.append(line)
            self._cond.notify_all()

    def close_eof(self) -> None:
        with self._cond:
            self.closed = True
            self._cond.notify_all()

    def __iter__(self) -> Iterator[str]:
        while True:
            with self._cond:
                while not self._items and not self.closed:
                    self._cond.wait(timeout=0.05)
                if not self._items:
                    return
                item = self._items.pop(0)
            yield item

    def write(self, data: str) -> int:
        return len(data)

    def flush(self) -> None:
        pass


class _FakeAgyProc:
    def __init__(self, cmd: List[str], *, conv_id: str, factory: "_FakeAgyFactory") -> None:
        self.cmd = list(cmd)
        self.pid = 91000 + len(factory.calls)
        self.conv_id = conv_id
        self.returncode: Optional[int] = None
        self.stdin = _FakePipe()
        self.stdout = _FakePipe()
        self.stderr = _FakePipe()
        self._turn_count = 0
        self.stdout.push(json.dumps({"event": "init", "conversation_id": self.conv_id}) + "\n")

        def _on_write(data: str) -> int:
            try:
                msg = json.loads(data)
            except Exception:
                return len(data)
            if msg.get("event") != "user":
                return len(data)
            content = str((msg.get("message") or {}).get("content") or "")
            factory.prompts.append(content)
            self._turn_count += 1
            idx = self._turn_count

            def _emit() -> None:
                if factory.delay_per_turn > 0:
                    time.sleep(factory.delay_per_turn)
                if self.returncode is not None:
                    return
                reply = f"OK-{idx}"
                self.stdout.push(
                    json.dumps(
                        {
                            "event": "step_update",
                            "step_update": {
                                "step_type": "agent_response",
                                "step_index": idx,
                                "state": "DONE",
                                "text_delta": reply,
                            },
                        }
                    )
                    + "\n"
                )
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
                threading.Thread(target=_emit, daemon=True).start()
            else:
                _emit()
            return len(data)

        self.stdin.write = _on_write  # type: ignore[method-assign]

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


class _FakeAgyFactory:
    def __init__(self) -> None:
        self.calls: List[List[str]] = []
        self.prompts: List[str] = []
        self.delay_per_turn = 0.0

    def __call__(self, cmd: List[str], **_kwargs: Any) -> _FakeAgyProc:
        self.calls.append(list(cmd))
        return _FakeAgyProc(cmd, conv_id=f"bench-conv-{len(self.calls)}", factory=self)


class _FakeRecorderProc:
    def __init__(self) -> None:
        self.stdout = self
        self._closed = False

    def read(self, _n: int) -> bytes:
        if self._closed:
            return b""
        time.sleep(0.02)
        return b"\x00" * 640

    def poll(self) -> Optional[int]:
        return 0 if self._closed else None

    def terminate(self) -> None:
        self._closed = True

    def kill(self) -> None:
        self._closed = True

    def wait(self, timeout: Optional[float] = None) -> int:
        return 0


class _FakeUInput:
    def __init__(self) -> None:
        self.opened = True
        self.moves: List[Tuple[float, float, Optional[float]]] = []
        self.drags: List[Tuple[float, float, float, float, Optional[float]]] = []
        self.clicks: List[Tuple[int, int]] = []

    def open(self) -> bool:
        self.opened = True
        return True

    def close(self) -> None:
        self.opened = False

    def move_norm(self, nx: float, ny: float, duration: Optional[float] = None) -> None:
        self.moves.append((nx, ny, duration))

    def click(self, button: int = 0x110, count: int = 1) -> None:
        self.clicks.append((button, count))

    def drag_norm(
        self, x1: float, y1: float, x2: float, y2: float, duration: Optional[float] = None
    ) -> None:
        self.drags.append((x1, y1, x2, y2, duration))


def _write_stub_agy_script(tmp_path: Path) -> Path:
    """Create a real executable NDJSON agy stub in tmp_path for subprocess cold-vs-warm timing."""
    stub_path = tmp_path / "stub_agy.py"
    stub_path.write_text(
        "\n".join(
            [
                "#!" + sys.executable,
                "import json, sys, uuid",
                "conv_id = str(uuid.uuid4())",
                "if '-p' in sys.argv:",
                "    print(json.dumps({'event': 'init', 'conversation_id': conv_id}), flush=True)",
                "    print(json.dumps({'event': 'step_update', 'step_update': {'step_type': 'agent_response', 'step_index': 1, 'state': 'DONE', 'text_delta': 'OK'}}), flush=True)",
                "    print(json.dumps({'event': 'result', 'result': {'status': 'SUCCESS', 'response': 'OK', 'denied_actions': []}}), flush=True)",
                "    sys.exit(0)",
                "print(json.dumps({'event': 'init', 'conversation_id': conv_id}), flush=True)",
                "turn = 0",
                "for line in sys.stdin:",
                "    line = line.strip()",
                "    if not line:",
                "        continue",
                "    try:",
                "        msg = json.loads(line)",
                "    except Exception:",
                "        continue",
                "    if msg.get('event') != 'user':",
                "        continue",
                "    turn += 1",
                "    reply = f'OK-{turn}'",
                "    print(json.dumps({'event': 'step_update', 'step_update': {'step_type': 'tool', 'step_index': turn, 'state': 'ACTIVE', 'tool_name': 'run_bash'}}), flush=True)",
                "    print(json.dumps({'event': 'step_update', 'step_update': {'step_type': 'agent_response', 'step_index': turn, 'state': 'DONE', 'text_delta': reply}}), flush=True)",
                "    print(json.dumps({'event': 'result', 'result': {'status': 'SUCCESS', 'response': reply, 'denied_actions': []}}), flush=True)",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    stub_path.chmod(0o755)
    return stub_path


# ── Lightweight E2EE Remote Control Client ───────────────────────────────────


class _RcBenchClient:
    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port
        self.reader: Optional[asyncio.StreamReader] = None
        self.writer: Optional[asyncio.StreamWriter] = None
        self.channel: Optional[SecureChannel] = None
        self.messages: List[Dict[str, Any]] = []
        self.inbox: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()
        self._recv_task: Optional[asyncio.Task[None]] = None

    async def _ws_connect(self) -> None:
        self.reader, self.writer = await asyncio.open_connection(self.host, self.port)
        sock = self.writer.get_extra_info("socket")
        if sock is not None:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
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

    async def pair(self, pairing_session: Any) -> None:
        await self._ws_connect()
        op, raw = await self._ws_recv_frame()
        assert op == 0x1
        hello = json.loads(raw.decode("utf-8"))
        srv_pub = b64u_decode(hello["server_pub"])
        srv_nonce = b64u_decode(hello["server_nonce"])
        cli_kp = EcdhKeyPair()
        cli_nonce = secrets.token_bytes(16)
        shared = cli_kp.shared_secret(srv_pub)
        ctx = b"pair:" + pairing_session.payload.session_bytes
        th = transcript_hash(ctx, cli_kp.public_raw, srv_pub, cli_nonce, srv_nonce)
        c2s_key, s2c_key, confirm_key = derive_session_keys(
            shared, pairing_session.payload.secret, th
        )
        cli_proof = proof(confirm_key, b"client", th)
        auth_msg = {
            "type": "auth",
            "mode": "pair",
            "client_pub": b64u_encode(cli_kp.public_raw),
            "client_nonce": b64u_encode(cli_nonce),
            "proof": b64u_encode(cli_proof),
            "device_name": "Bench Client",
            "session_id": b64u_encode(pairing_session.payload.session_bytes),
        }
        await self._ws_send_frame(0x1, json.dumps(auth_msg).encode("utf-8"))
        _op2, raw2 = await self._ws_recv_frame()
        resp = json.loads(raw2.decode("utf-8"))
        assert resp["type"] == "auth_ok"
        assert resp["safety_code"] == safety_code(th)
        self.channel = SecureChannel(
            send_key=c2s_key,
            recv_key=s2c_key,
            send_dir=DIR_CLIENT_TO_SERVER,
            recv_dir=DIR_SERVER_TO_CLIENT,
        )
        self._recv_task = asyncio.create_task(self._recv_loop())
        await self.recv_until(lambda m: m.get("type") == "paired", timeout=3.0)
        await self.recv_until(lambda m: m.get("type") == "state_sync", timeout=3.0)

    async def _recv_loop(self) -> None:
        assert self.channel is not None
        try:
            while True:
                op, raw = await self._ws_recv_frame()
                if op == 0x8:
                    break
                if op == 0x9:
                    await self._ws_send_frame(0xA, raw)
                    continue
                if op == 0x2:
                    msg = json.loads(self.channel.open(raw).decode("utf-8"))
                    self.messages.append(msg)
                    await self.inbox.put(msg)
        except Exception:
            pass

    async def send_json(self, msg: Dict[str, Any]) -> None:
        assert self.channel is not None
        await self._ws_send_frame(0x2, self.channel.seal(json.dumps(msg).encode("utf-8")))

    async def recv_until(
        self, pred: Callable[[Dict[str, Any]], bool], timeout: float = 4.0
    ) -> Dict[str, Any]:
        for m in self.messages:
            if pred(m):
                return m
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            rem = max(0.05, deadline - time.monotonic())
            m = await asyncio.wait_for(self.inbox.get(), timeout=rem)
            if pred(m):
                return m
        raise TimeoutError("RC client timed out waiting for message")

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


# ── Benchmark Stages ─────────────────────────────────────────────────────────


def _build_headless_stack(
    env: Dict[str, Any], mock_server: _LocalMockSttServer
) -> Dict[str, Any]:
    from main import TchikoApplication

    tmp_path: Path = env["tmp_path"]
    fake_agy_bin = tmp_path / "agy"
    fake_agy_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_agy_bin.chmod(0o755)

    cfg = ConfigManager(config_path=env["config_path"])
    cfg.set_all_permissions(True)
    cfg.data.setdefault("agent", {})["use_antigravity_sdk"] = False
    cfg.data["agent"]["use_agy_cli_fallback"] = True
    cfg.data["agent"]["warm_session"] = True
    cfg.data.setdefault("live_mode", {})["enabled"] = True
    cfg.data["live_mode"]["silent_actions"] = True
    cfg.data["live_mode"]["command_path"] = "current"
    cfg.data["live_mode"]["direct_execute"] = True
    cfg.data.setdefault("voice", {})["enabled"] = True
    cfg.data["voice"]["speak_acknowledgements"] = False
    cfg.data["voice"]["speak_progress"] = False
    cfg.data["voice"]["speak_completions"] = False
    cfg.data.setdefault("learning", {})["brain_auto_consolidate"] = False
    cfg.save(notify=False)

    toolkit = LinuxSystemToolkit(cfg, audit_log_path=env["audit_log_path"])
    engine = agent_engine_mod.TchikoAgentEngine(
        cfg, toolkit, experiences_dir=tmp_path / "experiences"
    )
    fake_agy = _FakeAgyFactory()
    engine.agy_bin = str(fake_agy_bin)
    engine._warm_agy = WarmAgySession(
        popen_factory=fake_agy, event_idle_timeout_sec=15.0
    )
    engine.desktop_agent.arm_live_vision = lambda: (True, "bench-live-vision")  # type: ignore[method-assign]
    engine.desktop_agent.disarm_live_vision = lambda: None  # type: ignore[method-assign]

    voice_engine = TchikoVoiceEngine(cfg)
    tts_calls: List[str] = []
    voice_engine.speak = lambda text, **_k: tts_calls.append(text)  # type: ignore[method-assign]
    voice_engine.speak_ack = lambda text, **_k: tts_calls.append(text)  # type: ignore[method-assign]
    voice_engine._warm_up_model = lambda: None  # type: ignore[method-assign]
    voice_engine._spawn_recorder = lambda: _FakeRecorderProc()  # type: ignore[method-assign]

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

    dispatched_event = threading.Event()
    dispatch_lock = threading.Lock()
    dispatch_hook: Dict[str, Optional[Callable[[str, bool], None]]] = {"fn": None}

    def _submit_inline(prompt: str, from_voice: bool = False) -> None:
        hook = dispatch_hook["fn"]
        if hook is not None:
            hook(prompt, from_voice)
            return
        dispatched_event.set()
        sig = inspect.signature(engine.process_prompt_async)
        kwargs: Dict[str, Any] = {}
        if "live_direct" in sig.parameters:
            kwargs["live_direct"] = bool(
                from_voice and should_use_direct_live_fast_path(cfg.data, prompt)
            )
        engine.process_prompt_async(
            prompt=prompt,
            on_thought=lambda _t: None,
            on_tool_call=lambda _n, _a: None,
            on_token=lambda _tok: None,
            on_complete=lambda full: app._on_agent_response_done(
                prompt, full, from_voice
            ),
            on_state_change=lambda _s: None,
            **kwargs,
        )

    app.assistant_win = SimpleNamespace(
        record_live_log=lambda _tag, _text: None,
        submit_inline_prompt=_submit_inline,
    )
    app.ghost_win = SimpleNamespace(
        show_speech_bubble=lambda _text, **_k: None,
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
        live_mode.upgrade = LiveUpgradeRuntime(
            cfg,
            telemetry_path=env["telemetry_path"],
            memory_path=env["semantic_path"],
        )
        live_mode.upgrade.desktop_agent = engine.desktop_agent
        voice_engine.live_upgrade = live_mode.upgrade
        voice_engine.speech_timer = live_mode.upgrade.speech_timer

    app.live_mode = live_mode
    voice_engine.on_transcript = app._on_voice_transcript

    return {
        "app": app,
        "cfg": cfg,
        "toolkit": toolkit,
        "engine": engine,
        "voice_engine": voice_engine,
        "live_mode": live_mode,
        "fake_agy": fake_agy,
        "tts_calls": tts_calls,
        "dispatched_event": dispatched_event,
        "dispatch_lock": dispatch_lock,
        "dispatch_hook": dispatch_hook,
    }


def _benchmark_dispatch(
    stack: Dict[str, Any],
    mock_server: _LocalMockSttServer,
    *,
    iterations: int,
    warmup: int,
) -> Dict[str, Any]:
    app = stack["app"]
    cfg: ConfigManager = stack["cfg"]
    ve: TchikoVoiceEngine = stack["voice_engine"]
    live_mode: LiveModeController = stack["live_mode"]
    tts_calls: List[str] = stack["tts_calls"]
    dispatched_ev: threading.Event = stack["dispatched_event"]
    dispatch_hook = stack["dispatch_hook"]

    classifier_calls = 0
    noca_probe_calls = 0
    noca_calls = 0

    orig_classify = ve.classify_voice_turn
    orig_try_noca = noca_live_mod.try_noca_live_command
    orig_probe_noca = noca_live_mod.probe_noca_runtime

    def _spy_classify(text: str, history: Optional[List[dict]] = None) -> str:
        nonlocal classifier_calls
        classifier_calls += 1
        return orig_classify(text, history=history)

    def _spy_try_noca(
        query: str, should_continue: Optional[Callable[[], bool]] = None
    ) -> Any:
        nonlocal noca_calls
        noca_calls += 1
        return orig_try_noca(query, should_continue=should_continue)

    def _spy_probe_noca(*, use_cache: bool = True) -> Dict[str, Any]:
        nonlocal noca_probe_calls
        noca_probe_calls += 1
        return orig_probe_noca(use_cache=use_cache)

    ve.classify_voice_turn = _spy_classify  # type: ignore[method-assign]
    live_mode.start()

    with (
        patch.object(noca_live_mod, "try_noca_live_command", side_effect=_spy_try_noca),
        patch.object(noca_live_mod, "probe_noca_runtime", side_effect=_spy_probe_noca),
    ):
        os.environ["VLLM_BASE_URL"] = mock_server.base_url
        os.environ["OPENAI_BASE_URL"] = mock_server.base_url
        invalidate_model_probe_cache()

        # ── Before (Legacy slow path: direct_execute=False -> HTTP classify_voice_turn) ──
        cfg.data["live_mode"]["direct_execute"] = False
        ve.set_direct_execute_mode(False)
        dispatch_hook["fn"] = lambda _p, _fv: dispatched_ev.set()

        # Warm classifier model cache once so before measures steady-state HTTP classifier round-trip
        ve.classify_voice_turn("warmup check status")
        classifier_calls = 0

        before_latencies: List[float] = []
        gen = 0
        for i in range(10):
            gen += 1
            dispatched_ev.clear()
            t0 = time.perf_counter()
            app._on_voice_transcript(
                f"check nginx error log {i}",
                utterance_gen=gen,
                session=ve._live_session,
            )
            if not dispatched_ev.wait(timeout=2.0):
                raise TimeoutError("Legacy dispatch timed out")
            before_latencies.append((time.perf_counter() - t0) * 1000.0)
        before_classifier_calls = classifier_calls
        before_stats = _summary_stats(before_latencies)

        # ── After (Default M3 fast path: direct_execute=True, silent_actions=True) ──
        cfg.data["live_mode"]["direct_execute"] = True
        cfg.data["live_mode"]["silent_actions"] = True
        cfg.data["live_mode"]["command_path"] = "current"
        ve.set_direct_execute_mode(True)
        invalidate_noca_settings_cache()

        classifier_calls = 0
        noca_probe_calls = 0
        noca_calls = 0
        tts_calls.clear()
        mock_server.reset_counts()

        for i in range(warmup):
            gen += 1
            dispatched_ev.clear()
            app._on_voice_transcript(
                f"warmup service check {i}",
                utterance_gen=gen,
                session=ve._live_session,
            )
            if not dispatched_ev.wait(timeout=1.0):
                raise TimeoutError("Warmup dispatch timed out")

        after_latencies: List[float] = []
        for i in range(iterations):
            gen += 1
            dispatched_ev.clear()
            t0 = time.perf_counter()
            app._on_voice_transcript(
                f"check service status {i}",
                utterance_gen=gen,
                session=ve._live_session,
            )
            if not dispatched_ev.wait(timeout=1.0):
                raise TimeoutError("Direct dispatch timed out")
            after_latencies.append((time.perf_counter() - t0) * 1000.0)

        after_stats = _summary_stats(after_latencies)

        # Also measure off-GTK standby pool path with a 50ms slow submit_live_prompt_off_gtk
        off_gtk_done = threading.Event()
        off_gtk_latencies: List[float] = []
        off_gtk_count = 0

        def _slow_off_gtk(prompt: str, **kwargs: Any) -> int:
            nonlocal off_gtk_count
            off_gtk_done.set()
            time.sleep(0.05)
            off_gtk_count += 1
            cb = kwargs.get("on_response_done")
            if cb is not None:
                cb(prompt, "OK", True)
            return off_gtk_count

        app.assistant_win.submit_live_prompt_off_gtk = _slow_off_gtk
        try:
            for i in range(10):
                gen += 1
                off_gtk_done.clear()
                t0 = time.perf_counter()
                app._on_voice_transcript(
                    f"inspect journald logs {i}",
                    utterance_gen=gen,
                    session=ve._live_session,
                )
                caller_ms = (time.perf_counter() - t0) * 1000.0
                off_gtk_latencies.append(caller_ms)
                if not off_gtk_done.wait(timeout=1.0):
                    raise TimeoutError("Off-GTK dispatch did not reach worker pool")
            # Wait for 50ms worker completions to drain before teardown
            deadline = time.monotonic() + 2.0
            while off_gtk_count < 10 and time.monotonic() < deadline:
                time.sleep(0.005)
        finally:
            delattr(app.assistant_win, "submit_live_prompt_off_gtk")

        off_gtk_stats = _summary_stats(off_gtk_latencies)
        dispatch_hook["fn"] = None

    speedup = round(before_stats["p95"] / max(after_stats["p95"], 1e-6), 2)
    return {
        "iterations": iterations,
        "warmup_iterations": warmup,
        "dispatch_min_ms": after_stats["min"],
        "dispatch_median_ms": after_stats["median"],
        "dispatch_p95_ms": after_stats["p95"],
        "dispatch_max_ms": after_stats["max"],
        "before_dispatch_median_ms": before_stats["median"],
        "dispatch_before_p95_ms": before_stats["p95"],
        "before_classifier_calls": before_classifier_calls,
        "dispatch_speedup_x": speedup,
        "off_gtk_p95_ms": off_gtk_stats["p95"],
        "classifier_calls": classifier_calls,
        "noca_probe_calls": noca_probe_calls,
        "noca_calls": noca_calls,
        "silent_actions_enforced": bool(silent_actions_enabled(cfg.data)),
        "silent_tts_calls": len(tts_calls),
    }


def _probe_external_url_fast(url: str, timeout: float = 0.2) -> str:
    if not url:
        return "not_configured"
    try:
        from urllib.parse import urlparse

        parsed = urlparse(url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        with socket.create_connection((host, port), timeout=timeout):
            return "reachable"
    except Exception:
        return "unavailable"


def _benchmark_stt(
    mock_server: _LocalMockSttServer, orig_external_urls: Dict[str, str]
) -> Dict[str, Any]:
    wav_bytes = _build_wav_tone(120, 16000)

    # 1. Coalescer before (legacy direct_execute=False) vs after (direct_execute=True immediate flush)
    flushed = threading.Event()
    flushed_texts: List[str] = []
    coalescer = UtteranceTurnCoalescer(
        on_flush=lambda txt: (flushed_texts.append(txt), flushed.set()),
        get_complete_wait=lambda: 0.65,
        get_incomplete_wait=lambda: 1.55,
    )
    try:
        flushed.clear()
        t0 = time.perf_counter()
        coalescer.add_segment("tell me why the server is slow", generation=1, session=1)
        if not flushed.wait(timeout=2.0):
            raise TimeoutError("Coalescer before-mode flush timed out")
        coalescer_before_ms = (time.perf_counter() - t0) * 1000.0

        flushed.clear()
        t0 = time.perf_counter()
        coalescer.add_segment("turn dark mode on", generation=2, session=2)
        coalescer.flush_now()
        if not flushed.wait(timeout=1.0):
            raise TimeoutError("Coalescer after-mode flush timed out")
        coalescer_after_ms = (time.perf_counter() - t0) * 1000.0
    finally:
        coalescer.clear()

    # 2. Uncached cold probes vs warm cached STT + persistent WS reuse + HTTP keep-alive
    prev_stt = os.environ.get("TCHIKO_STT_URL")
    os.environ["TCHIKO_STT_URL"] = mock_server.base_url
    cfg_rt = {
        "voice": {
            "stt_runtime": "realtime",
            "stt_model": "ibm-granite/granite-speech-5.0-470m-turboctc",
        }
    }
    cfg_http = {
        "voice": {
            "stt_runtime": "transcriptions",
            "stt_model": "ibm-granite/granite-speech-5.0-470m-turboctc",
        }
    }

    try:
        invalidate_model_probe_cache("stt")
        mock_server.reset_counts()
        cold_latencies: List[float] = []
        for _ in range(5):
            invalidate_model_probe_cache("stt")
            t0 = time.perf_counter()
            ids = probe_models(mock_server.base_url, cfg_http, use_cache=False)
            assert ids
            txt = transcribe_wav_vllm(
                wav_bytes, base_url=mock_server.base_url, model=ids[0], config_data=cfg_http
            )
            assert txt
            cold_latencies.append((time.perf_counter() - t0) * 1000.0)
        cold_models_probes = mock_server.count("/v1/models")
        cold_stats = _summary_stats(cold_latencies)

        # Warm up WS + model probe cache
        invalidate_model_probe_cache("stt")
        warm_probe_txt = transcribe_live(wav_bytes, cfg_rt)
        assert warm_probe_txt

        mock_server.reset_counts()
        warm_latencies: List[float] = []
        for _ in range(20):
            t0 = time.perf_counter()
            txt = transcribe_live(wav_bytes, cfg_rt)
            assert txt
            warm_latencies.append((time.perf_counter() - t0) * 1000.0)
        warm_models_probes = mock_server.count("/v1/models")
        warm_ws_handshakes = mock_server.count("/v1/realtime")
        warm_ws_commits = mock_server.ws_commits
        warm_stats = _summary_stats(warm_latencies)

        # HTTP keep-alive warm check
        mock_server.reset_counts()
        http_warm_latencies: List[float] = []
        for _ in range(10):
            t0 = time.perf_counter()
            txt = transcribe_live(wav_bytes, cfg_http)
            assert txt
            http_warm_latencies.append((time.perf_counter() - t0) * 1000.0)
        http_warm_models_probes = mock_server.count("/v1/models")
        http_tcp_accepts = mock_server.tcp_connections
        http_warm_stats = _summary_stats(http_warm_latencies)

        # 3. Closed-port negative backoff check (verifies T2-F16-01 unreachable ports never stall)
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        dead_port = sock.getsockname()[1]
        sock.close()
        dead_url = f"http://127.0.0.1:{dead_port}"
        invalidate_model_probe_cache("stt")
        probe_models(dead_url, timeout=0.25, use_cache=True)
        in_backoff = is_probe_in_backoff("stt", dead_url)
        repeat_calls = 0
        t0 = time.perf_counter()
        for _ in range(4):
            if not is_probe_in_backoff("stt", dead_url):
                repeat_calls += 1
            res = probe_models(dead_url, timeout=0.25, use_cache=True)
            assert res == []
        backoff_skip_ms = (time.perf_counter() - t0) * 1000.0
    finally:
        if prev_stt is None:
            os.environ.pop("TCHIKO_STT_URL", None)
        else:
            os.environ["TCHIKO_STT_URL"] = prev_stt

    ext_status = {
        "TCHIKO_STT_URL": _probe_external_url_fast(orig_external_urls.get("TCHIKO_STT_URL", "")),
        "TCHIKO_TTS_URL": _probe_external_url_fast(orig_external_urls.get("TCHIKO_TTS_URL", "")),
    }

    return {
        "before_ms": round(cold_stats["median"] + coalescer_before_ms, 4),
        "after_ms": round(warm_stats["median"] + coalescer_after_ms, 4),
        "cold_ms": cold_stats["median"],
        "warm_ms": warm_stats["median"],
        "p95_ms": warm_stats["p95"],
        "http_warm_median_ms": http_warm_stats["median"],
        "http_warm_tcp_accepts": http_tcp_accepts,
        "cold_models_probes": cold_models_probes,
        "warm_models_probes": warm_models_probes + http_warm_models_probes,
        "ws_new_handshakes_during_warm": warm_ws_handshakes,
        "ws_turns_served": warm_ws_commits,
        "ws_connection_reused": warm_ws_handshakes == 0 and warm_ws_commits == 20,
        "coalescer_before_ms": round(coalescer_before_ms, 4),
        "coalescer_after_ms": round(coalescer_after_ms, 4),
        "unreachable_backoff_active": in_backoff,
        "unreachable_repeat_probes": repeat_calls,
        "unreachable_skip_4x_ms": round(backoff_skip_ms, 4),
        "external_probe_status": ext_status,
    }


def _run_cold_oneshot_agy(
    cmd: List[str], *, cwd: str, timeout_sec: float = 25.0
) -> Tuple[int, float, float, float, str, str]:
    t0 = time.perf_counter()
    init_ms = 0.0
    ttft_ms = 0.0
    conv_id = ""
    reply_text = ""
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=cwd,
        start_new_session=True,
    )
    timer = threading.Timer(timeout_sec, proc.kill)
    timer.start()
    try:
        assert proc.stdout is not None
        for raw in proc.stdout:
            s = raw.strip()
            if not s.startswith("{"):
                continue
            try:
                ev = json.loads(s)
            except Exception:
                continue
            ev_type = ev.get("event")
            if ev_type == "init" and init_ms == 0.0:
                init_ms = (time.perf_counter() - t0) * 1000.0
                conv_id = str(ev.get("conversation_id") or "")
            elif ev_type == "step_update":
                su = ev.get("step_update") or {}
                if ttft_ms == 0.0 and su.get("step_type") == "agent_response":
                    ttft_ms = (time.perf_counter() - t0) * 1000.0
                    reply_text += str(su.get("text_delta") or "")
            elif ev_type == "result":
                res = ev.get("result") or {}
                if not reply_text:
                    reply_text = str(res.get("response") or "")
        stderr_out = proc.stderr.read().strip() if proc.stderr is not None else ""
        rc = proc.wait(timeout=5.0)
        total_ms = (time.perf_counter() - t0) * 1000.0
        if ttft_ms == 0.0:
            ttft_ms = total_ms
        return rc, init_ms, ttft_ms, total_ms, conv_id, stderr_out
    finally:
        timer.cancel()
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def _join_warm_agy_readers(sess: Any, timeout: float = 0.5) -> None:
    if sess is None:
        return
    for attr in ("_reader_thread", "_stderr_thread"):
        th = getattr(sess, attr, None)
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=timeout)


def _benchmark_agy(
    env: Dict[str, Any], engine: Any, *, run_real_agy: bool
) -> Dict[str, Any]:
    tmp_path: Path = env["tmp_path"]
    stub_agy = _write_stub_agy_script(tmp_path)
    ws_dir = tmp_path / "agy_ws"
    ws_dir.mkdir(parents=True, exist_ok=True)

    # 1. Cold one-shot subprocess against stub_agy.py
    cold_totals: List[float] = []
    cold_ttfts: List[float] = []
    cold_inits: List[float] = []
    for _ in range(3):
        rc, init_ms, ttft_ms, total_ms, _cid, err = _run_cold_oneshot_agy(
            [str(stub_agy), "-p", "check disk space", "--output-format", "stream-json"],
            cwd=str(ws_dir),
            timeout_sec=10.0,
        )
        if rc != 0:
            raise RuntimeError(f"stub_agy cold failed rc={rc}: {err}")
        cold_inits.append(init_ms)
        cold_ttfts.append(ttft_ms)
        cold_totals.append(total_ms)

    # 2. Warm persistent WarmAgySession against real subprocess stub_agy.py
    spec = AgyLaunchSpec(
        agy_bin=str(stub_agy),
        cwd=str(ws_dir),
        skip_permissions=True,
        effort="low",
        disable_slash_commands=True,
    )
    warm_sess = WarmAgySession(init_timeout_sec=10.0, event_idle_timeout_sec=10.0)
    warm_totals: List[float] = []
    warm_ttfts: List[float] = []
    conv_ids: List[str] = []
    try:
        t_pre = time.perf_counter()
        assert warm_sess.prewarm_async(spec)
        deadline = time.monotonic() + 5.0
        while (warm_sess._warming or not warm_sess.is_alive) and time.monotonic() < deadline:
            time.sleep(0.002)
        assert warm_sess.is_alive
        prewarm_ms = (time.perf_counter() - t_pre) * 1000.0

        for idx in range(5):
            t0 = time.perf_counter()
            ttft_ms = 0.0

            def _on_ev(ev: Dict[str, Any], *, t_start: float = t0) -> None:
                nonlocal ttft_ms
                if ev.get("event") == "step_update":
                    su = ev.get("step_update") or {}
                    if su.get("step_type") == "agent_response" and ttft_ms == 0.0:
                        ttft_ms = (time.perf_counter() - t_start) * 1000.0

            outcome, err, _em = warm_sess.try_run_turn(
                spec=spec,
                prompt_builder=lambda _b, i=idx: f"check status {i}",
                on_init=lambda cid: conv_ids.append(cid),
                on_event=_on_ev,
            )
            total_ms = (time.perf_counter() - t0) * 1000.0
            if outcome != "done":
                raise RuntimeError(f"stub_agy warm turn failed: {outcome} {err}")
            warm_ttfts.append(ttft_ms if ttft_ms > 0 else total_ms)
            warm_totals.append(total_ms)
    finally:
        warm_sess.shutdown()
        _join_warm_agy_readers(warm_sess)

    conv_id_reused = len(conv_ids) >= 2 and len(set(conv_ids)) == 1

    # 3. Context brief size/time comparison (live_direct=False vs True)
    engine._machine_profile_cache = "Ubuntu 24.04 x86_64 | Python 3.12"
    t0 = time.perf_counter()
    brief_before = engine._build_context_brief(
        include_history=True, prompt_hint="check nginx status", live_direct=False
    )
    brief_ms_before = (time.perf_counter() - t0) * 1000.0

    t0 = time.perf_counter()
    brief_after = engine._build_context_brief(
        include_history=True, prompt_hint="check nginx status", live_direct=True
    )
    brief_ms_after = (time.perf_counter() - t0) * 1000.0

    # 4. Optional bounded real agy probe
    real_agy_info: Dict[str, Any] = {"status": "skipped", "reason": "offline_default"}
    if os.environ.get("TCHIKO_E2E_REAL_AGY") == "0":
        real_agy_info = {"status": "skipped", "reason": "TCHIKO_E2E_REAL_AGY=0"}
    elif run_real_agy:
        agy_bin = shutil.which("agy") or "/home/level-78/.local/bin/agy"
        if not agy_bin or not os.path.isfile(agy_bin) or not os.access(agy_bin, os.X_OK):
            real_agy_info = {"status": "unavailable", "reason": "agy binary not found"}
        else:
            real_ws = tmp_path / "real_agy_ws"
            real_ws.mkdir(parents=True, exist_ok=True)
            real_warm = WarmAgySession(init_timeout_sec=20.0, event_idle_timeout_sec=25.0)
            try:
                ver_proc = subprocess.run(
                    [agy_bin, "--version"],
                    capture_output=True,
                    text=True,
                    timeout=5.0,
                    check=False,
                )
                ver = (ver_proc.stdout or ver_proc.stderr or "").strip()
                rc, r_init, r_ttft, r_total, r_cold_cid, r_err = _run_cold_oneshot_agy(
                    [
                        agy_bin,
                        "-p",
                        "Reply with exactly OK",
                        "--output-format",
                        "stream-json",
                        "--add-dir",
                        str(real_ws),
                        "--disable-slash-commands",
                        "--dangerously-skip-permissions",
                        "--effort",
                        "low",
                    ],
                    cwd=str(real_ws),
                    timeout_sec=25.0,
                )
                real_spec = AgyLaunchSpec(
                    agy_bin=agy_bin,
                    cwd=str(real_ws),
                    skip_permissions=True,
                    effort="low",
                    disable_slash_commands=True,
                )
                t_pw = time.perf_counter()
                real_warm.prewarm_async(real_spec)
                pw_deadline = time.monotonic() + 20.0
                while (real_warm._warming or not real_warm.is_alive) and time.monotonic() < pw_deadline:
                    time.sleep(0.01)
                prewarm_real_ms = (time.perf_counter() - t_pw) * 1000.0

                warm_turns: List[Dict[str, Any]] = []
                real_cids: List[str] = []
                for turn_idx in (1, 2):
                    t_turn = time.perf_counter()
                    t_ttft = 0.0

                    def _on_real_ev(ev: Dict[str, Any], *, t_start: float = t_turn) -> None:
                        nonlocal t_ttft
                        if ev.get("event") == "step_update":
                            su = ev.get("step_update") or {}
                            if su.get("step_type") == "agent_response" and t_ttft == 0.0:
                                t_ttft = (time.perf_counter() - t_start) * 1000.0

                    out, w_err, _em = real_warm.try_run_turn(
                        spec=real_spec,
                        prompt_builder=lambda _b, ti=turn_idx: f"Reply with exactly OK{ti}",
                        on_init=lambda cid: real_cids.append(cid),
                        on_event=_on_real_ev,
                    )
                    t_comp = (time.perf_counter() - t_turn) * 1000.0
                    warm_turns.append(
                        {
                            "turn": turn_idx,
                            "outcome": out,
                            "error": w_err,
                            "ttft_ms": round(t_ttft if t_ttft > 0 else t_comp, 2),
                            "completion_ms": round(t_comp, 2),
                        }
                    )

                if rc == 0 and all(t["outcome"] == "done" for t in warm_turns):
                    real_agy_info = {
                        "status": "ok",
                        "version": ver,
                        "cold_init_ms": round(r_init, 2),
                        "cold_ttft_ms": round(r_ttft, 2),
                        "cold_completion_ms": round(r_total, 2),
                        "cold_conv_id": r_cold_cid,
                        "prewarm_ms": round(prewarm_real_ms, 2),
                        "warm_turn1_ttft_ms": warm_turns[0]["ttft_ms"],
                        "warm_turn1_completion_ms": warm_turns[0]["completion_ms"],
                        "warm_turn2_ttft_ms": warm_turns[1]["ttft_ms"],
                        "warm_turn2_completion_ms": warm_turns[1]["completion_ms"],
                        "conv_id_reused": len(real_cids) >= 2 and len(set(real_cids)) == 1,
                        "speedup_x": round(
                            r_total / max(warm_turns[1]["completion_ms"], 1.0), 2
                        ),
                    }
                else:
                    real_agy_info = {
                        "status": "unavailable",
                        "version": ver,
                        "cold_rc": rc,
                        "cold_error": r_err,
                        "warm_turns": warm_turns,
                    }
            except Exception as exc:
                real_agy_info = {"status": "unavailable", "error": f"{type(exc).__name__}: {exc}"}
            finally:
                real_warm.shutdown()
                _join_warm_agy_readers(real_warm)

    cold_med = float(statistics.median(cold_totals))
    warm_med = float(statistics.median(warm_totals))
    return {
        "mode": "mocked_subprocess",
        "cold_init_ms": round(float(statistics.median(cold_inits)), 4),
        "cold_ttft_ms": round(float(statistics.median(cold_ttfts)), 4),
        "cold_ms": round(cold_med, 4),
        "cold_completion_ms": round(cold_med, 4),
        "prewarm_ms": round(prewarm_ms, 4),
        "warm_ttft_ms": round(float(statistics.median(warm_ttfts)), 4),
        "warm_ms": round(warm_med, 4),
        "warm_completion_ms": round(warm_med, 4),
        "speedup_x": round(cold_med / max(warm_med, 1e-6), 2),
        "conv_id_reused": conv_id_reused,
        "brief_chars_before": len(brief_before),
        "brief_chars_after": len(brief_after),
        "brief_ms_before": round(brief_ms_before, 4),
        "brief_ms_after": round(brief_ms_after, 4),
        "real_agy": real_agy_info,
    }


def _benchmark_remote_and_cursor(
    env: Dict[str, Any], stack: Dict[str, Any]
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    tmp_path: Path = env["tmp_path"]
    cfg: ConfigManager = stack["cfg"]
    toolkit = stack["toolkit"]
    engine = stack["engine"]
    ve: TchikoVoiceEngine = stack["voice_engine"]
    live_mode: LiveModeController = stack["live_mode"]

    rc_cls_calls = 0
    rc_noca_calls = 0
    orig_cls = ve.classify_voice_turn

    def _spy_rc_cls(text: str, history: Optional[List[dict]] = None) -> str:
        nonlocal rc_cls_calls
        rc_cls_calls += 1
        return orig_cls(text, history=history)

    def _spy_rc_noca(*_a: Any, **_k: Any) -> Any:
        nonlocal rc_noca_calls
        rc_noca_calls += 1
        return None

    ve.classify_voice_turn = _spy_rc_cls  # type: ignore[method-assign]
    service = RemoteControlService(
        config=cfg,
        toolkit=toolkit,
        engine=engine,
        host="127.0.0.1",
        port=0,
        use_tls=False,
        tunnel_enabled=False,
        pair_store_path=tmp_path / "rc_pair.json",
        cert_dir=tmp_path / "certs",
    )
    service.attach_live_mode(live_mode, ve)
    rc_port = service.start()
    rc_latencies: List[float] = []
    try:
        with patch.object(noca_live_mod, "try_noca_live_command", side_effect=_spy_rc_noca):
            async def _run_rc() -> None:
                cli = _RcBenchClient("127.0.0.1", rc_port)
                await cli.pair(service.new_pairing_session())
                for w in range(2):
                    await cli.send_json(
                        {
                            "type": "live_voice_utterance",
                            "utterance_id": f"bench-rc-warm-{w}",
                            "client_transcript": f"warmup rc status {w}",
                        }
                    )
                    await cli.recv_until(
                        lambda m: m.get("type") == "reply_complete"
                        and "OK-" in str(m.get("text") or ""),
                        timeout=4.0,
                    )
                    cli.messages.clear()
                for i in range(10):
                    uid = f"bench-rc-{i}"
                    t0 = time.perf_counter()
                    await cli.send_json(
                        {
                            "type": "live_voice_utterance",
                            "utterance_id": uid,
                            "client_transcript": f"check why nginx failed {i}",
                        }
                    )
                    done = await cli.recv_until(
                        lambda m: m.get("type") == "reply_complete"
                        and "OK-" in str(m.get("text") or ""),
                        timeout=4.0,
                    )
                    assert "OK-" in str(done.get("text") or "")
                    rc_latencies.append((time.perf_counter() - t0) * 1000.0)
                    cli.messages.clear()
                await cli.close()

            asyncio.run(_run_rc())
    finally:
        service.stop()

    rc_stats = _summary_stats(rc_latencies)
    remote_metrics = {
        "rc_dispatch_median_ms": rc_stats["median"],
        "rc_dispatch_p95_ms": rc_stats["p95"],
        "classifier_calls": rc_cls_calls,
        "noca_probe_calls": rc_noca_calls,
    }

    # VirtualRedCursor & DesktopInputController pointer preservation benchmark
    ctrl = DesktopInputController()
    ctrl.preserve_system_pointer = True
    fake_uinput = _FakeUInput()
    ctrl._uinput = fake_uinput  # type: ignore[assignment]
    ctrl.backend = "uinput"
    ctrl.ensure_ready = lambda *_a, **_k: (True, "fake-uinput")  # type: ignore[method-assign]
    cursor_events: List[Tuple[str, float, float]] = []
    ctrl.on_cursor_event = lambda ev, nx, ny, _det="": cursor_events.append((ev, nx, ny))
    ctrl._query_pointer_norm = lambda: (0.15, 0.25)  # type: ignore[method-assign]
    restores: List[Tuple[float, float, Optional[float]]] = []

    def _spy_restore(nx: float, ny: float) -> None:
        restores.append((nx, ny, 0.0))
        fake_uinput.move_norm(nx, ny, duration=0.0)

    ctrl._restore_pointer_silent = _spy_restore  # type: ignore[method-assign]

    cursor_latencies: List[float] = []
    for i in range(20):
        t0 = time.perf_counter()
        if i % 2 == 0:
            ctrl.execute_action({"action": "click", "x": 500, "y": 500})
        else:
            ctrl.execute_action({"action": "drag", "x": 100, "y": 100, "x2": 400, "y2": 400})
        cursor_latencies.append((time.perf_counter() - t0) * 1000.0)

    cursor_stats = _summary_stats(cursor_latencies)
    drag_hops = [d[4] for d in fake_uinput.drags]
    cursor_metrics = {
        "action_median_ms": cursor_stats["median"],
        "action_p95_ms": cursor_stats["p95"],
        "pointer_preserved": len(restores) == 20 and all(r[:2] == (0.15, 0.25) for r in restores),
        "drag_hop_sec": drag_hops[0] if drag_hops else 0.0,
        "cursor_events_emitted": len(cursor_events),
    }
    return remote_metrics, cursor_metrics


def _teardown_stack(stack: Dict[str, Any]) -> None:
    app = stack["app"]
    live_mode = stack["live_mode"]
    engine = stack["engine"]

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
    try:
        _join_warm_agy_readers(getattr(engine, "_warm_agy", None))
    except Exception:
        pass


def run_benchmark(
    *,
    iterations: int = 40,
    warmup: int = 5,
    run_real_agy: bool = False,
) -> Dict[str, Any]:
    t_bench_start = time.perf_counter()
    with _isolated_bench_env() as env:
        mock_server = _LocalMockSttServer().start()
        stack: Optional[Dict[str, Any]] = None
        try:
            stack = _build_headless_stack(env, mock_server)
            dispatch_m = _benchmark_dispatch(
                stack, mock_server, iterations=iterations, warmup=warmup
            )
            stt_m = _benchmark_stt(mock_server, env["orig_external_urls"])
            agy_m = _benchmark_agy(
                env, stack["engine"], run_real_agy=run_real_agy
            )
            remote_m, cursor_m = _benchmark_remote_and_cursor(env, stack)
        finally:
            if stack is not None:
                _teardown_stack(stack)
            try:
                close_realtime_ws_pool(mock_server.base_url)
            except Exception:
                pass
            try:
                close_http_pool()
            except Exception:
                pass
            mock_server.stop()

    agy_after = _sha256_file(_ANTIGRAVITY_YAML_FILE)
    settings_after = _sha256_file(_SETTINGS_JSON_FILE)
    elapsed_ms = round((time.perf_counter() - t_bench_start) * 1000.0, 2)

    report: Dict[str, Any] = {
        **dispatch_m,
        "warm_models_probes": stt_m["warm_models_probes"],
        "stt_pipeline_ms": stt_m["warm_ms"],
        "stt": stt_m,
        "agy": agy_m,
        "remote": remote_m,
        "virtual_cursor": cursor_m,
        "antigravity_yaml_intact": agy_after[0],
        "antigravity_yaml_sha256": agy_after[1],
        "settings_json_intact": settings_after[0],
        "total_benchmark_ms": elapsed_ms,
    }
    return report


def _check_slas(report: Dict[str, Any]) -> List[str]:
    failures: List[str] = []
    if int(report.get("iterations", 0)) < 20:
        failures.append(f"iterations={report.get('iterations')} < 20")
    if float(report.get("dispatch_p95_ms", 999.0)) >= 5.0:
        failures.append(f"dispatch_p95_ms={report.get('dispatch_p95_ms')} >= 5.0")
    if int(report.get("classifier_calls", -1)) != 0:
        failures.append(f"classifier_calls={report.get('classifier_calls')} != 0")
    if int(report.get("noca_probe_calls", -1)) != 0:
        failures.append(f"noca_probe_calls={report.get('noca_probe_calls')} != 0")
    if int(report.get("noca_calls", -1)) != 0:
        failures.append(f"noca_calls={report.get('noca_calls')} != 0")
    if int(report.get("warm_models_probes", -1)) != 0:
        failures.append(f"warm_models_probes={report.get('warm_models_probes')} != 0")
    if not report.get("silent_actions_enforced"):
        failures.append("silent_actions_enforced is False")
    if int(report.get("silent_tts_calls", -1)) != 0:
        failures.append(f"silent_tts_calls={report.get('silent_tts_calls')} != 0")
    agy = report.get("agy") or {}
    if float(agy.get("warm_ms", 999.0)) >= float(agy.get("cold_ms", 0.0)):
        failures.append(
            f"agy warm_ms={agy.get('warm_ms')} not faster than cold_ms={agy.get('cold_ms')}"
        )
    if not report.get("antigravity_yaml_intact"):
        failures.append("antigravity.yaml integrity check failed")
    return failures


def _format_text(report: Dict[str, Any]) -> str:
    stt = report["stt"]
    agy = report["agy"]
    rc = report["remote"]
    vc = report["virtual_cursor"]
    lines = [
        "=== Tchiko Live Mode E2E Latency Benchmark ===",
        (
            f"Dispatch (n={report['iterations']}, warmup={report['warmup_iterations']}): "
            f"min={report['dispatch_min_ms']:.3f}ms  median={report['dispatch_median_ms']:.3f}ms  "
            f"p95={report['dispatch_p95_ms']:.3f}ms  max={report['dispatch_max_ms']:.3f}ms  "
            f"(before p95={report['dispatch_before_p95_ms']:.3f}ms, {report['dispatch_speedup_x']}x faster)"
        ),
        (
            f"Off-GTK Caller p95: {report['off_gtk_p95_ms']:.3f}ms | "
            f"classifier_calls={report['classifier_calls']} | "
            f"noca_probe_calls={report['noca_probe_calls']} | "
            f"silent_tts_calls={report['silent_tts_calls']}"
        ),
        (
            f"STT Pipeline: cold={stt['cold_ms']:.3f}ms ({stt['cold_models_probes']} /v1/models) -> "
            f"warm={stt['warm_ms']:.3f}ms (p95={stt['p95_ms']:.3f}ms, {stt['warm_models_probes']} /v1/models, "
            f"ws_reused={stt['ws_connection_reused']}) | "
            f"coalescer {stt['coalescer_before_ms']:.2f}ms -> {stt['coalescer_after_ms']:.2f}ms"
        ),
        (
            f"Antigravity ({agy['mode']}): cold={agy['cold_ms']:.2f}ms (ttft={agy['cold_ttft_ms']:.2f}ms) -> "
            f"warm={agy['warm_ms']:.2f}ms (ttft={agy['warm_ttft_ms']:.2f}ms, {agy['speedup_x']}x faster) | "
            f"brief {agy['brief_chars_before']} -> {agy['brief_chars_after']} chars"
        ),
        f"Real agy probe: {json.dumps(agy['real_agy'])}",
        (
            f"Remote Control: p95={rc['rc_dispatch_p95_ms']:.3f}ms "
            f"(classifier={rc['classifier_calls']}, noca={rc['noca_probe_calls']}) | "
            f"VirtualRedCursor: p95={vc['action_p95_ms']:.3f}ms, "
            f"preserved={vc['pointer_preserved']}, drag_hop={vc['drag_hop_sec']}s"
        ),
        f"antigravity.yaml sha256={report['antigravity_yaml_sha256']} | total={report['total_benchmark_ms']:.1f}ms",
    ]
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Tchiko Live Mode E2E latency benchmark")
    parser.add_argument("--json", action="store_true", help="Emit single JSON object to stdout")
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON output file path")
    parser.add_argument(
        "--iterations",
        type=int,
        default=40,
        help="Measured dispatch iterations after warmup (minimum 20)",
    )
    parser.add_argument(
        "--warmup",
        type=int,
        default=5,
        help="Warmup iterations excluded from steady-state dispatch stats",
    )
    parser.add_argument(
        "--skip-agy",
        action="store_true",
        help="Skip real /home/level-78/.local/bin/agy probe even if enabled by env",
    )
    parser.add_argument(
        "--real-agy",
        action="store_true",
        help="Run bounded real host agy cold-vs-warm probe in isolated temp workspace",
    )
    args = parser.parse_args(argv)

    if args.iterations < 20:
        parser.error("--iterations must be >= 20")
    if args.warmup < 0:
        parser.error("--warmup must be >= 0")

    if args.json:
        logging.disable(logging.CRITICAL)

    run_real_agy = bool(
        (args.real_agy or os.environ.get("TCHIKO_BENCH_REAL_AGY") == "1")
        and not args.skip_agy
        and os.environ.get("TCHIKO_E2E_REAL_AGY") != "0"
    )

    report = run_benchmark(
        iterations=args.iterations,
        warmup=args.warmup,
        run_real_agy=run_real_agy,
    )
    failures = _check_slas(report)
    report["sla_passed"] = len(failures) == 0
    if failures:
        report["sla_failures"] = failures

    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if args.json:
        sys.stdout.write(json.dumps(report, indent=2) + "\n")
    else:
        sys.stdout.write(_format_text(report) + "\n")

    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
