"""Live Mode requirement probes and step log (`tchiko/live_monitor.py`).

The chat window uses this module to show whether the services Live Mode
actually calls are reachable, and to collect the real runtime steps those
services emit. Probes reuse the same URL lists and local checks as the
voice, TTS, STT, VLM, screen, and desktop-control code. A requirement is
marked up only when that check succeeds.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import config

from .config_manager import PROJECT_ROOT, local_backend_preference, ollama_base_urls, vllm_api_key
from .live_models import (
    DEFAULT_TTS_MODEL,
    DEFAULT_VERIFIER,
    DEFAULT_VLM_MODEL,
    LEGACY_VISION_MODELS,
    STT_ID_HINTS,
    TTS_ID_HINTS,
    VLM_ID_HINTS,
    VLM_VERIFIERS,
    pick_first_matching,
)
from .desktop_mcp import DEFAULT_MCP_URL, _parse_mcp_http_payload
from .silero_vad import DEFAULT_ONNX_CANDIDATES
from .streaming_stt import sherpa_model_dir, single_model_id, stt_base_urls
from .tts_runtime import default_voice_sample_path, tts_base_urls
from .vlm_runtime import vlm_base_urls

_log = logging.getLogger("tchiko.live_monitor")

MAX_LIVE_LOG_ROWS = 400
PROBE_TIMEOUT_SEC = 0.7
PROBE_MAX_BYTES = 512_000
_SILERO_BACKEND_CACHE = ""
_SILERO_FINGERPRINT: Optional[Tuple[Any, ...]] = None
_SHERPA_LOAD_CACHE: Dict[str, Tuple[Tuple[Any, ...], bool]] = {}
MCP_PROBE_TIMEOUT_SEC = 2.0

LIVE_LOGGER_NAMES: Tuple[str, ...] = (
    "tchiko.live_mode",
    "tchiko.live_upgrade",
    "tchiko.live_monitor",
    "tchiko.voice_engine",
    "tchiko.streaming_stt",
    "tchiko.tts_runtime",
    "tchiko.vlm_runtime",
    "tchiko.screen_stream",
    "tchiko.silero_vad",
    "tchiko.desktop_agent",
    "tchiko.early_start",
    "tchiko.live_verify",
    "tchiko.vision_ring",
)

STATE_UP = "up"
STATE_DOWN = "down"
STATE_IDLE = "idle"
STATE_FALLBACK = "fallback"

_STATE_LABELS = {
    STATE_UP: "Up",
    STATE_DOWN: "Down",
    STATE_IDLE: "Idle",
    STATE_FALLBACK: "Fallback",
}


@dataclass(frozen=True)
class RequirementStatus:
    """One Live Mode dependency and whether it is actually available."""

    key: str
    label: str
    state: str
    detail: str

    @property
    def state_label(self) -> str:
        return _STATE_LABELS.get(self.state, self.state.capitalize())


@dataclass(frozen=True)
class LiveLogEntry:
    """One Live Mode step recorded from the running app."""

    ts: str
    kind: str
    text: str
    seq: int = 0


@dataclass
class LiveRuntimeView:
    """In-process Live Mode runtime flags used by the requirement probe."""

    live_active: bool = False
    voice_active: bool = False
    screen_running: bool = False
    ring_running: bool = False
    vision_active: bool = False
    controlling: bool = False
    silero_backend: str = ""
    input_backend: str = ""
    input_ready: bool = False


class LiveModeLog:
    """Thread-safe ring of Live Mode steps with UI subscribers."""

    def __init__(self, maxlen: int = MAX_LIVE_LOG_ROWS) -> None:
        self._maxlen = max(1, int(maxlen))
        self._lock = threading.Lock()
        self._entries: List[LiveLogEntry] = []
        self._seq = 0
        self._subscribers: List[Callable[[LiveLogEntry], None]] = []
        self._handler: Optional[logging.Handler] = None

    def append(self, kind: str, text: str) -> Optional[LiveLogEntry]:
        """Record one step. Duplicate consecutive lines are ignored."""
        clean = " ".join(str(text or "").split())
        if not clean:
            return None
        kind_label = (kind or "LIVE").strip().upper()[:10] or "LIVE"
        with self._lock:
            if self._entries and self._entries[-1].kind == kind_label and self._entries[-1].text == clean:
                return None
            self._seq += 1
            entry = LiveLogEntry(
                ts=datetime.now().strftime("%H:%M:%S"),
                kind=kind_label,
                text=clean,
                seq=self._seq,
            )
            self._entries.append(entry)
            if len(self._entries) > self._maxlen:
                self._entries = self._entries[-self._maxlen :]
            subs = list(self._subscribers)
        for cb in subs:
            try:
                cb(entry)
            except Exception:
                _log.debug("live log subscriber failed", exc_info=True)
        return entry

    def snapshot(self) -> List[LiveLogEntry]:
        with self._lock:
            return list(self._entries)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def subscribe(self, callback: Callable[[LiveLogEntry], None]) -> None:
        with self._lock:
            if callback not in self._subscribers:
                self._subscribers.append(callback)

    def unsubscribe(self, callback: Callable[[LiveLogEntry], None]) -> None:
        with self._lock:
            if callback in self._subscribers:
                self._subscribers.remove(callback)

    def attach_logging(self) -> None:
        """Forward INFO+ records from Live Mode loggers into this log."""
        if self._handler is not None:
            return
        handler = _LiveLogHandler(self)
        handler.setLevel(logging.INFO)
        self._handler = handler
        for name in LIVE_LOGGER_NAMES:
            logger = logging.getLogger(name)
            if logger.level == logging.NOTSET or logger.level > logging.INFO:
                logger.setLevel(logging.INFO)
            if handler not in logger.handlers:
                logger.addHandler(handler)

    def detach_logging(self) -> None:
        handler = self._handler
        if handler is None:
            return
        for name in LIVE_LOGGER_NAMES:
            logger = logging.getLogger(name)
            if handler in logger.handlers:
                logger.removeHandler(handler)
        self._handler = None


class _LiveLogHandler(logging.Handler):
    def __init__(self, log: LiveModeLog) -> None:
        super().__init__()
        self._log = log

    def emit(self, record: logging.LogRecord) -> None:
        try:
            kind = record.name.rsplit(".", 1)[-1].replace("_", " ").upper()
            self._log.append(kind[:10], record.getMessage())
        except Exception:
            self.handleError(record)


LIVE_LOG = LiveModeLog()


def record_live_step(kind: str, text: str) -> Optional[LiveLogEntry]:
    """Append a Live Mode step to the process-wide log."""
    return LIVE_LOG.append(kind, text)


def status_display_text(status: RequirementStatus) -> str:
    """Human-readable chip text used by the chat monitor and tests."""
    return f"{status.label}: {status.state_label}"


def _voice_cfg(config_data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    return (config_data or {}).get("voice") or {}


def _desktop_cfg(config_data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    return (config_data or {}).get("desktop_control") or {}


def _voice_backend(config_data: Optional[Dict[str, Any]]) -> str:
    """Match ``TchikoVoiceEngine._voice_backend`` / ``_legacy_ollama_voice``."""
    voice = _voice_cfg(config_data)
    backend = str(voice.get("backend") or "auto").strip().lower()
    model = str(voice.get("model") or "").strip()
    if backend in ("ollama", "legacy", "lfm3") or model in ("lfm3-audio:2b", "lfm3-omni:2b"):
        return "ollama"
    if backend == "vllm":
        return "vllm"
    pref = local_backend_preference(config_data)
    if pref == "ollama":
        return "ollama"
    if pref == "vllm":
        return "vllm"
    return "auto"


def _auth_headers(config_data: Optional[Dict[str, Any]]) -> Dict[str, str]:
    headers: Dict[str, str] = {}
    key = vllm_api_key(config_data)
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return headers


def _read_limited(resp: Any, limit: int = PROBE_MAX_BYTES) -> bytes:
    chunks: List[bytes] = []
    total = 0
    while True:
        piece = resp.read(min(65536, limit - total + 1))
        if not piece:
            break
        total += len(piece)
        if total > limit:
            raise OSError("probe response exceeded size limit")
        chunks.append(piece)
    return b"".join(chunks)


def _http_request(
    url: str,
    config_data: Optional[Dict[str, Any]] = None,
    timeout: float = PROBE_TIMEOUT_SEC,
    *,
    auth: bool = True,
    method: str = "GET",
    data: Optional[bytes] = None,
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[Optional[int], bytes, str]:
    req_headers = _auth_headers(config_data) if auth else {}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = str(resp.headers.get("Content-Type") or "")
            return int(resp.status), _read_limited(resp), ctype
    except urllib.error.HTTPError as exc:
        try:
            body = _read_limited(exc)
        except Exception:
            body = b""
        hdrs = getattr(exc, "headers", None)
        ctype = str(hdrs.get("Content-Type") or "") if hdrs is not None else ""
        return int(exc.code), body, ctype
    except Exception:
        return None, b"", ""


def _http_get(
    url: str,
    config_data: Optional[Dict[str, Any]] = None,
    timeout: float = PROBE_TIMEOUT_SEC,
    *,
    auth: bool = True,
) -> Tuple[Optional[int], bytes]:
    status, body, _ctype = _http_request(url, config_data, timeout, auth=auth)
    return status, body


def _mcp_payload_complete(buf: bytes, content_type: str) -> bool:
    """True when ``buf`` already contains one JSON-RPC result or error."""
    if not buf:
        return False
    text = buf.decode("utf-8", errors="replace")
    stream = "text/event-stream" in (content_type or "").lower() or text.lstrip().startswith(("event:", "data:"))
    if stream:
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped.startswith("data:"):
                continue
            payload = stripped[5:].strip()
            if not payload or payload == "[DONE]":
                continue
            try:
                obj = json.loads(payload)
            except Exception:
                continue
            if isinstance(obj, dict) and ("result" in obj or "error" in obj):
                return True
        return False
    try:
        obj = json.loads(text)
    except Exception:
        return False
    return isinstance(obj, dict)


def _read_mcp_body(resp: Any, content_type: str, limit: int = PROBE_MAX_BYTES) -> bytes:
    """Read until a JSON-RPC payload is complete, without waiting for an open SSE stream to end."""
    chunks: List[bytes] = []
    total = 0
    while total <= limit:
        reader = getattr(resp, "read1", None) or resp.read
        piece = reader(min(4096, limit - total + 1))
        if not piece:
            break
        total += len(piece)
        if total > limit:
            raise OSError("probe response exceeded size limit")
        chunks.append(piece)
        buf = b"".join(chunks)
        if _mcp_payload_complete(buf, content_type):
            return buf
    return b"".join(chunks)


def _mcp_rpc(
    url: str,
    payload: Dict[str, Any],
    *,
    session_id: str = "",
    timeout: float = MCP_PROBE_TIMEOUT_SEC,
) -> Tuple[Optional[int], Dict[str, Any], str]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if session_id:
        headers["Mcp-Session-Id"] = session_id
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            sid = str(resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id") or "").strip()
            ctype = str(resp.headers.get("Content-Type") or "")
            status = int(resp.status)
            if payload.get("id") is None or status == 202:
                return status, {}, sid
            body = _read_mcp_body(resp, ctype)
            try:
                parsed = _parse_mcp_http_payload(body, ctype)
            except Exception:
                parsed = {}
            return status, parsed, sid
    except urllib.error.HTTPError as exc:
        return int(exc.code), {}, ""
    except Exception:
        return None, {}, ""


def _mcp_close_session(url: str, session_id: str, timeout: float = 0.6) -> None:
    if not session_id:
        return
    req = urllib.request.Request(
        url,
        headers={"Mcp-Session-Id": session_id},
        method="DELETE",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout):
            return
    except Exception:
        return


def probe_mcp_ready(url: str, timeout: float = MCP_PROBE_TIMEOUT_SEC) -> bool:
    """True when MCP ``initialize`` and ``tools/list`` both succeed, matching Live Mode connect."""
    target = (url or "").strip()
    if not target:
        return False
    session_id = ""
    try:
        status, parsed, session_id = _mcp_rpc(
            target,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "tchiko-live-monitor", "version": "probe"},
                },
            },
            timeout=timeout,
        )
        if status is None or not (200 <= status < 300) or parsed.get("error") or not isinstance(parsed.get("result"), dict):
            return False
        _mcp_rpc(
            target,
            {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
            session_id=session_id,
            timeout=timeout,
        )
        listed_status, listed, _sid = _mcp_rpc(
            target,
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            session_id=session_id,
            timeout=timeout,
        )
        if listed_status is None or not (200 <= listed_status < 300) or listed.get("error"):
            return False
        return isinstance(listed.get("result"), dict)
    finally:
        _mcp_close_session(target, session_id)


def probe_openai_models(base_url: str, config_data: Optional[Dict[str, Any]] = None) -> Optional[List[str]]:
    """Return served model ids from ``/v1/models``, or ``None`` when the host is unreachable."""
    status, body = _http_get(f"{base_url.rstrip('/')}/v1/models", config_data)
    if status is None:
        return None
    if status >= 400:
        return []
    try:
        data = json.loads(body.decode("utf-8", errors="replace"))
        return [str(m.get("id", "")).strip() for m in (data.get("data") or []) if m.get("id")]
    except Exception:
        return []


def probe_http_health(base_url: str, timeout: float = 0.4) -> bool:
    """True when ``/health`` succeeds. ``urlopen`` raises on HTTP 4xx, so only 2xx counts."""
    status, _body = _http_get(f"{base_url.rstrip('/')}/health", timeout=timeout)
    return status is not None and 200 <= status < 300


def _first_reachable_models(
    urls: Sequence[str],
    config_data: Optional[Dict[str, Any]],
) -> Tuple[Optional[str], Optional[List[str]]]:
    last_url = None
    for url in urls:
        last_url = url
        ids = probe_openai_models(url, config_data)
        if ids is not None:
            return url, ids
    return last_url, None


def _resolve_sample_path(config_data: Optional[Dict[str, Any]]) -> Path:
    raw = default_voice_sample_path(config_data)
    path = Path(raw)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path


def _silero_fingerprint() -> Tuple[Any, ...]:
    """Cheap stamp of the ONNX file and runtime so the backend cache can refresh."""
    env = (config.get_env("TCHIKO_SILERO_ONNX", "") or "").strip()
    candidates = [Path(env)] if env else list(DEFAULT_ONNX_CANDIDATES)
    stamps: List[Tuple[str, bool, int, int]] = []
    for path in candidates:
        try:
            stat = path.stat()
            stamps.append((str(path), True, int(stat.st_mtime_ns), int(stat.st_size)))
        except Exception:
            stamps.append((str(path), False, 0, 0))
    try:
        import onnxruntime  # type: ignore[import-not-found]  # noqa: F401

        runtime_ok = True
    except Exception:
        runtime_ok = False
    return (tuple(stamps), runtime_ok)


def _cached_silero_backend() -> str:
    global _SILERO_BACKEND_CACHE, _SILERO_FINGERPRINT
    fingerprint = _silero_fingerprint()
    if _SILERO_BACKEND_CACHE and fingerprint == _SILERO_FINGERPRINT:
        return _SILERO_BACKEND_CACHE
    from .silero_vad import SileroVAD

    _SILERO_BACKEND_CACHE = str(SileroVAD().backend or "")
    _SILERO_FINGERPRINT = fingerprint
    return _SILERO_BACKEND_CACHE


def _silero_status(runtime: LiveRuntimeView) -> RequirementStatus:
    backend = (runtime.silero_backend or "").strip()
    if not backend:
        try:
            backend = _cached_silero_backend()
        except Exception as exc:
            return RequirementStatus("vad", "VAD", STATE_DOWN, f"Silero VAD failed to start: {exc}")
    if backend == "silero-onnx":
        return RequirementStatus("vad", "VAD", STATE_UP, "Silero ONNX")
    if backend == "energy":
        return RequirementStatus("vad", "VAD", STATE_FALLBACK, "Energy fallback (Silero ONNX unavailable)")
    return RequirementStatus("vad", "VAD", STATE_DOWN, f"Unknown VAD backend: {backend}")


def _mic_status(runtime: LiveRuntimeView) -> RequirementStatus:
    recorder = "pw-record" if shutil.which("pw-record") else ("arecord" if shutil.which("arecord") else "")
    if not recorder:
        return RequirementStatus("mic", "Microphone", STATE_DOWN, "No pw-record or arecord on PATH")
    if runtime.live_active and not runtime.voice_active:
        return RequirementStatus("mic", "Microphone", STATE_DOWN, f"{recorder} present, but live listening is not running")
    if runtime.voice_active:
        return RequirementStatus("mic", "Microphone", STATE_UP, f"Listening with {recorder}")
    return RequirementStatus("mic", "Microphone", STATE_IDLE, f"{recorder} available")


def _playback_status() -> RequirementStatus:
    player = ""
    if shutil.which("pw-cat"):
        player = "pw-cat"
    elif shutil.which("aplay"):
        player = "aplay"
    wav_player = "pw-play" if shutil.which("pw-play") else ("aplay" if shutil.which("aplay") else "")
    if player or wav_player:
        detail = player or wav_player
        if player and wav_player and wav_player != player:
            detail = f"{player} / {wav_player}"
        return RequirementStatus("playback", "Playback", STATE_UP, detail)
    if shutil.which("spd-say"):
        return RequirementStatus("playback", "Playback", STATE_FALLBACK, "spd-say only (no pw-cat / pw-play / aplay)")
    return RequirementStatus("playback", "Playback", STATE_DOWN, "No pw-cat, pw-play, aplay, or spd-say")


def _sherpa_dir_has_model(model_dir: str) -> bool:
    """True when the directory holds a non-empty ONNX weight file sherpa can load."""
    root = Path(model_dir)
    if not root.is_dir():
        return False
    try:
        return any(
            child.is_file() and child.suffix.lower() == ".onnx" and child.stat().st_size > 0
            for child in root.rglob("*")
        )
    except Exception:
        return False


def _sherpa_fingerprint(model_dir: str) -> Tuple[Any, ...]:
    root = Path(model_dir)
    stamps: List[Tuple[str, int, int]] = []
    try:
        for child in sorted(root.rglob("*")):
            if child.is_file():
                stat = child.stat()
                stamps.append((str(child.relative_to(root)), int(stat.st_mtime_ns), int(stat.st_size)))
    except Exception:
        return tuple()
    return tuple(stamps)


def _sherpa_model_ready(model_dir: str) -> bool:
    """True when sherpa-onnx can load the configured directory, matching live transcription."""
    if not _sherpa_dir_has_model(model_dir):
        return False
    fingerprint = _sherpa_fingerprint(model_dir)
    cached = _SHERPA_LOAD_CACHE.get(model_dir)
    if cached and cached[0] == fingerprint:
        return cached[1]
    ok = False
    try:
        import sherpa_onnx  # type: ignore[import-not-found]

        hook = getattr(sherpa_onnx, "transcribe_wav_bytes", None)
        if callable(hook):
            ok = True
        else:
            recognizer_cls = getattr(sherpa_onnx, "OfflineRecognizer", None)
            factory = getattr(recognizer_cls, "from_transducer", None) if recognizer_cls else None
            if factory is not None:
                recognizer = factory(model_dir)
                ok = callable(getattr(recognizer, "decode_wav_bytes", None))
    except Exception:
        ok = False
    _SHERPA_LOAD_CACHE[model_dir] = (fingerprint, ok)
    return ok


def _stt_status(config_data: Optional[Dict[str, Any]]) -> RequirementStatus:
    backend = _voice_backend(config_data)
    sherpa_detail = ""
    if backend != "ollama":
        sherpa_dir = sherpa_model_dir(config_data)
        if sherpa_dir and os.path.isdir(sherpa_dir):
            try:
                import sherpa_onnx  # type: ignore[import-not-found]  # noqa: F401

                sherpa_ok = True
            except Exception:
                sherpa_ok = False
            if sherpa_ok and _sherpa_model_ready(sherpa_dir):
                return RequirementStatus("stt", "Speech-to-text", STATE_UP, f"sherpa-onnx · {sherpa_dir}")
            if sherpa_ok and not _sherpa_dir_has_model(sherpa_dir):
                sherpa_detail = f"sherpa model directory has no ONNX weights ({sherpa_dir})"
            elif sherpa_ok:
                sherpa_detail = f"sherpa-onnx could not load {sherpa_dir}"
            else:
                sherpa_detail = f"sherpa-onnx missing for {sherpa_dir}"

    if backend == "ollama":
        return _ollama_status(config_data, key="stt", label="Speech-to-text")

    urls = stt_base_urls(config_data)
    voice = _voice_cfg(config_data)
    override = str(voice.get("stt_model") or voice.get("vllm_stt_model") or voice.get("model") or "").strip()
    if override in ("lfm3-audio:2b", "lfm3-omni:2b"):
        override = ""
    single = single_model_id(config_data)
    saw_server = False
    last_url = urls[0] if urls else ""
    for url in urls:
        ids = probe_openai_models(url, config_data)
        if ids is None:
            continue
        saw_server = True
        last_url = url
        if not ids:
            continue
        if single and single in ids:
            chosen = single
        else:
            chosen = override if override and override in ids else pick_first_matching(ids, STT_ID_HINTS)
        if chosen:
            return RequirementStatus("stt", "Speech-to-text", STATE_UP, f"{chosen} @ {url}")
    if saw_server:
        detail = f"Server at {last_url} has no STT model"
    else:
        probed = ", ".join(urls[:4]) if urls else "no STT URL configured"
        detail = f"Unreachable ({probed})"
    if sherpa_detail:
        detail = f"{detail}; {sherpa_detail}"
    if backend != "vllm":
        ollama = _ollama_status(config_data, key="stt", label="Speech-to-text")
        if ollama.state == STATE_UP:
            return ollama
        detail = f"{detail}; {ollama.detail}"
    return RequirementStatus("stt", "Speech-to-text", STATE_DOWN, detail)


def _tts_status(config_data: Optional[Dict[str, Any]]) -> RequirementStatus:
    backend = _voice_backend(config_data)
    if backend == "ollama":
        return _ollama_status(config_data, key="tts", label="Voice TTS")

    urls = tts_base_urls(config_data)
    voice = _voice_cfg(config_data)
    override = str(voice.get("tts_model") or DEFAULT_TTS_MODEL).strip()
    single = single_model_id(config_data)
    saw_server = False
    last_url = urls[0] if urls else ""
    for url in urls:
        ids = probe_openai_models(url, config_data)
        if ids:
            saw_server = True
            last_url = url
            if single and single in ids:
                chosen = single
            else:
                chosen = override if override and override in ids else pick_first_matching(ids, TTS_ID_HINTS)
            if chosen:
                return RequirementStatus("tts", "Voice TTS", STATE_UP, f"{chosen} @ {url}")
            continue
        if ids is not None:
            saw_server = True
            last_url = url
        if probe_http_health(url):
            return RequirementStatus(
                "tts",
                "Voice TTS",
                STATE_UP,
                f"{override or DEFAULT_TTS_MODEL} @ {url} (/health)",
            )
    if saw_server:
        detail = f"Server at {last_url} has no TTS model"
    else:
        probed = ", ".join(urls[:4]) if urls else "no TTS URL configured"
        detail = f"Unreachable ({probed})"
    if backend != "vllm":
        ollama = _ollama_status(config_data, key="tts", label="Voice TTS")
        if ollama.state == STATE_UP:
            return RequirementStatus("tts", "Voice TTS", STATE_FALLBACK, f"Clone TTS down; {ollama.detail}")
        detail = f"{detail}; {ollama.detail}"
    return RequirementStatus("tts", "Voice TTS", STATE_DOWN, detail)


def _clone_sample_status(config_data: Optional[Dict[str, Any]]) -> RequirementStatus:
    path = _resolve_sample_path(config_data)
    if path.is_file() and path.stat().st_size > 44:
        return RequirementStatus("clone", "Clone sample", STATE_UP, str(path))
    return RequirementStatus("clone", "Clone sample", STATE_DOWN, f"Missing or empty WAV at {path}")


def _ollama_status(
    config_data: Optional[Dict[str, Any]],
    *,
    key: str = "ollama",
    label: str = "Ollama voice",
) -> RequirementStatus:
    urls = ollama_base_urls()
    for url in urls:
        status, body = _http_get(f"{url.rstrip('/')}/api/tags", config_data, auth=False)
        if status is None:
            continue
        if status >= 400:
            return RequirementStatus(key, label, STATE_DOWN, f"Ollama at {url} returned HTTP {status}")
        names: List[str] = []
        try:
            data = json.loads(body.decode("utf-8", errors="replace"))
            names = [str(m.get("name") or m.get("model") or "") for m in (data.get("models") or [])]
        except Exception:
            names = []
        wanted = str(_voice_cfg(config_data).get("model") or "lfm3-audio:2b")
        if any(wanted in name or "lfm3-audio" in name or "lfm3-omni" in name for name in names if name):
            return RequirementStatus(key, label, STATE_UP, f"{wanted} @ {url}")
        if names:
            return RequirementStatus(key, label, STATE_DOWN, f"Ollama at {url} has no {wanted}")
        return RequirementStatus(key, label, STATE_DOWN, f"Ollama at {url} has no models")
    return RequirementStatus(key, label, STATE_DOWN, f"Ollama unreachable ({', '.join(urls)})")


def _screen_status(config_data: Optional[Dict[str, Any]], runtime: LiveRuntimeView) -> RequirementStatus:
    pipewire_ok, pipewire_detail = _pipewire_capture_ready()
    fallback = _silent_capture_ready()
    if runtime.live_active:
        if runtime.screen_running:
            return RequirementStatus("screen", "Screen stream", STATE_UP, "PipeWire ScreenCast running")
        if fallback:
            return RequirementStatus(
                "screen",
                "Screen stream",
                STATE_FALLBACK,
                f"PipeWire stream not running; silent capture ({fallback}) is available",
            )
        reason = pipewire_detail or "PipeWire ScreenCast is not running"
        return RequirementStatus("screen", "Screen stream", STATE_DOWN, reason)
    if pipewire_ok:
        return RequirementStatus("screen", "Screen stream", STATE_IDLE, pipewire_detail)
    if fallback:
        return RequirementStatus("screen", "Screen stream", STATE_FALLBACK, f"PipeWire unavailable; {fallback} capture ready")
    return RequirementStatus("screen", "Screen stream", STATE_DOWN, pipewire_detail or "No screen capture backend")


def _pipewire_capture_ready() -> Tuple[bool, str]:
    try:
        import gi

        gi.require_version("Gst", "1.0")
        from gi.repository import Gst

        Gst.init(None)
        if Gst.ElementFactory.find("pipewiresrc") is None:
            return False, "GStreamer pipewiresrc plugin not installed"
        return True, "GStreamer pipewiresrc available"
    except Exception as exc:
        return False, f"GStreamer/Gio unavailable: {exc}"


def _silent_capture_ready() -> str:
    try:
        import mss  # type: ignore[import-not-found]  # noqa: F401

        return "mss"
    except Exception:
        pass
    for binary in ("grim", "ffmpeg", "scrot"):
        if shutil.which(binary):
            return binary
    return ""


def _vision_ring_status(runtime: LiveRuntimeView) -> RequirementStatus:
    if runtime.ring_running:
        return RequirementStatus("ring", "Vision ring", STATE_UP, "Diff-gated capture ring running")
    if runtime.live_active:
        return RequirementStatus("ring", "Vision ring", STATE_DOWN, "Live Mode is on, but the vision ring is not running")
    return RequirementStatus("ring", "Vision ring", STATE_IDLE, "Starts with Live Mode")


def _vlm_status(config_data: Optional[Dict[str, Any]], *, role: str) -> RequirementStatus:
    urls = vlm_base_urls(config_data)
    dc = _desktop_cfg(config_data)
    voice = _voice_cfg(config_data)
    single = ""
    if dc.get("use_single_model"):
        single = str(dc.get("single_model") or voice.get("single_model") or "").strip()
    if role == "verify":
        key, label = "verifier", "Verifier"
        override = str(dc.get("verifier_model") or DEFAULT_VERIFIER).strip()
        hints = tuple(v.split("/")[-1].lower() for v in VLM_VERIFIERS) + ("smolvlm", "moondream")
    else:
        key, label = "vlm", "Vision model"
        override = str(dc.get("vision_model") or DEFAULT_VLM_MODEL).strip()
        if override in ("lfm3-vl:2b", "lfm3-omni:2b"):
            override = DEFAULT_VLM_MODEL
        hints = VLM_ID_HINTS
    saw_server = False
    last_url = urls[0] if urls else ""
    fallback_hit = ""
    for url in urls:
        ids = probe_openai_models(url, config_data)
        if ids is None:
            continue
        saw_server = True
        last_url = url
        if not ids:
            if single:
                return RequirementStatus(key, label, STATE_UP, f"{single} @ {url}")
            continue
        if single and single in ids:
            return RequirementStatus(key, label, STATE_UP, f"{single} @ {url}")
        if override and override in ids:
            return RequirementStatus(key, label, STATE_UP, f"{override} @ {url}")
        hit = pick_first_matching(ids, hints)
        if hit:
            return RequirementStatus(key, label, STATE_UP, f"{hit} @ {url}")
        if role == "verify":
            continue
        for mid in ids:
            low = mid.lower()
            if any(token in low for token in ("vl", "vision", "omni", "gemma")):
                fallback_hit = f"{mid} @ {url}"
                break
        if not fallback_hit:
            fallback_hit = f"{ids[0]} @ {url}"
    if role != "verify" and fallback_hit:
        return RequirementStatus(key, label, STATE_FALLBACK, f"No preferred VLM; serving {fallback_hit}")
    if saw_server:
        detail = f"No {label.lower()} on {last_url}"
    else:
        probed = ", ".join(urls[:4]) if urls else "no VLM URL configured"
        detail = f"Unreachable ({probed})"
    if role != "verify":
        ollama = _ollama_vision_status(config_data)
        if ollama is not None:
            return ollama
    return RequirementStatus(key, label, STATE_DOWN, detail)


def _ollama_vision_status(config_data: Optional[Dict[str, Any]]) -> Optional[RequirementStatus]:
    """Desktop vision falls back to the first Ollama URL after vLLM misses."""
    urls = ollama_base_urls()
    if not urls:
        return None
    url = urls[0].rstrip("/")
    cfg_model = str(_desktop_cfg(config_data).get("vision_model") or "").strip()
    status, body = _http_get(f"{url}/api/tags", auth=False)
    if status is None or status >= 400:
        return None
    names: List[str] = []
    vision_names: List[str] = []
    try:
        models = json.loads(body.decode("utf-8", errors="replace")).get("models") or []
        for item in models:
            name = str(item.get("name") or item.get("model") or "").strip()
            if not name:
                continue
            names.append(name)
            caps = item.get("capabilities") or []
            if "vision" in caps or name in LEGACY_VISION_MODELS:
                vision_names.append(name)
    except Exception:
        return None
    pool = vision_names or names
    if cfg_model and cfg_model in pool:
        return RequirementStatus("vlm", "Vision model", STATE_FALLBACK, f"Ollama {cfg_model} @ {url}")
    for pref_name in LEGACY_VISION_MODELS:
        if pref_name in pool:
            return RequirementStatus("vlm", "Vision model", STATE_FALLBACK, f"Ollama {pref_name} @ {url}")
    if vision_names:
        return RequirementStatus("vlm", "Vision model", STATE_FALLBACK, f"Ollama {vision_names[0]} @ {url}")
    return None


def _screenenv_installed() -> bool:
    try:
        import screenenv  # type: ignore[import-not-found]  # noqa: F401

        return True
    except Exception:
        return False


def _screenenv_can_start() -> bool:
    """True when the package and Docker binary Live Mode needs for sandbox start are present."""
    return _screenenv_installed() and bool(shutil.which("docker"))


def _mcp_input_status(mode: str, mcp_url: str, runtime: LiveRuntimeView) -> RequirementStatus:
    """Match ``DesktopInputController._connect_mcp`` without starting a sandbox."""
    target = (mcp_url or "").strip()
    if target:
        if probe_mcp_ready(target):
            return RequirementStatus("input", "Desktop input", STATE_UP, f"{mode} ({target})")
        return RequirementStatus("input", "Desktop input", STATE_DOWN, f"{mode} unreachable ({target})")
    if mode == "screenenv":
        if _screenenv_can_start():
            # Live Mode starts the sandbox first and connects to that URL.
            # DEFAULT_MCP_URL is used only when sandbox.start() fails.
            if runtime.live_active:
                return RequirementStatus(
                    "input",
                    "Desktop input",
                    STATE_DOWN,
                    "screenenv sandbox startup is unverified, and the sandbox MCP endpoint is not connected",
                )
            return RequirementStatus(
                "input",
                "Desktop input",
                STATE_IDLE,
                "screenenv and Docker are present; sandbox startup is unverified until desktop control connects",
            )
        if probe_mcp_ready(DEFAULT_MCP_URL):
            reason = "screenenv cannot start a sandbox" if _screenenv_installed() else "screenenv is not installed"
            return RequirementStatus(
                "input",
                "Desktop input",
                STATE_FALLBACK,
                f"{reason}; using default MCP endpoint ({DEFAULT_MCP_URL})",
            )
        reason = "screenenv cannot start a sandbox" if _screenenv_installed() else "screenenv is not installed"
        return RequirementStatus(
            "input",
            "Desktop input",
            STATE_DOWN,
            f"{reason} and {DEFAULT_MCP_URL} is unreachable",
        )
    if probe_mcp_ready(DEFAULT_MCP_URL):
        return RequirementStatus("input", "Desktop input", STATE_UP, f"mcp ({DEFAULT_MCP_URL})")
    return RequirementStatus("input", "Desktop input", STATE_DOWN, f"mcp unreachable ({DEFAULT_MCP_URL})")


def _desktop_input_status(
    config_data: Optional[Dict[str, Any]] = None,
    runtime: Optional[LiveRuntimeView] = None,
) -> RequirementStatus:
    from .desktop_agent import detect_display_session

    view = runtime or LiveRuntimeView()
    if view.input_ready and view.input_backend:
        return RequirementStatus("input", "Desktop input", STATE_UP, view.input_backend)

    dc = _desktop_cfg(config_data)
    mode = str(dc.get("backend") or "auto").strip().lower() or "auto"
    mcp_url = str(dc.get("mcp_server_url") or "").strip()
    session = detect_display_session()
    uinput_ok = os.path.exists("/dev/uinput") and os.access("/dev/uinput", os.W_OK)

    if mode in ("mcp", "screenenv"):
        return _mcp_input_status(mode, mcp_url, view)

    if mode == "uinput":
        if uinput_ok:
            return RequirementStatus("input", "Desktop input", STATE_UP, f"/dev/uinput ({session})")
        return RequirementStatus("input", "Desktop input", STATE_DOWN, "Cannot open /dev/uinput")
    if mode == "ydotool":
        if shutil.which("ydotool"):
            return RequirementStatus("input", "Desktop input", STATE_UP, "ydotool")
        return RequirementStatus("input", "Desktop input", STATE_DOWN, "ydotool is not installed")
    if mode == "wtype":
        if shutil.which("wtype"):
            return RequirementStatus("input", "Desktop input", STATE_UP, "wtype")
        return RequirementStatus("input", "Desktop input", STATE_DOWN, "wtype is not installed")
    if mode == "xdotool":
        if shutil.which("xdotool"):
            return RequirementStatus("input", "Desktop input", STATE_UP, "xdotool")
        return RequirementStatus("input", "Desktop input", STATE_DOWN, "xdotool is not installed")
    if mode == "pyautogui":
        try:
            import pyautogui  # type: ignore[import-not-found]  # noqa: F401

            return RequirementStatus("input", "Desktop input", STATE_UP, "pyautogui")
        except Exception:
            return RequirementStatus("input", "Desktop input", STATE_DOWN, "pyautogui is not installed")

    if uinput_ok:
        return RequirementStatus("input", "Desktop input", STATE_UP, f"/dev/uinput ({session})")
    if session == "wayland":
        for binary, note in (("ydotool", "ydotool"), ("wtype", "wtype"), ("xdotool", "xdotool (XWayland fallback)")):
            if shutil.which(binary):
                state = STATE_FALLBACK if binary == "xdotool" else STATE_UP
                return RequirementStatus("input", "Desktop input", state, note)
        return RequirementStatus(
            "input",
            "Desktop input",
            STATE_DOWN,
            "No /dev/uinput write access and no ydotool/wtype/xdotool",
        )
    if shutil.which("xdotool"):
        return RequirementStatus("input", "Desktop input", STATE_UP, "xdotool (X11)")
    if shutil.which("ydotool"):
        return RequirementStatus("input", "Desktop input", STATE_UP, "ydotool")
    try:
        import pyautogui  # type: ignore[import-not-found]  # noqa: F401

        return RequirementStatus("input", "Desktop input", STATE_FALLBACK, "pyautogui")
    except Exception:
        pass
    return RequirementStatus("input", "Desktop input", STATE_DOWN, "No /dev/uinput write access and no xdotool/ydotool")


def probe_live_requirements(
    config_data: Optional[Dict[str, Any]] = None,
    runtime: Optional[LiveRuntimeView] = None,
) -> List[RequirementStatus]:
    """Probe every service Live Mode actually depends on.

    HTTP checks use the same URL helpers as STT, TTS, and VLM. Local checks
    look for the recorder, playback, capture, and input backends the engines
    already call. Unreachable servers are reported as down.
    """
    view = runtime or LiveRuntimeView()
    rows = [
        _mic_status(view),
        _playback_status(),
        _silero_status(view),
        _stt_status(config_data),
        _tts_status(config_data),
        _clone_sample_status(config_data),
        _screen_status(config_data, view),
        _vision_ring_status(view),
        _vlm_status(config_data, role="ground"),
        _vlm_status(config_data, role="verify"),
        _desktop_input_status(config_data, view),
    ]
    if _voice_backend(config_data) == "ollama":
        rows.insert(3, _ollama_status(config_data))
    return rows


def runtime_view_from_controller(live_mode: Any) -> LiveRuntimeView:
    """Build a runtime view from the live controller, voice engine, and desktop agent."""
    view = LiveRuntimeView()
    if live_mode is None:
        return view
    view.live_active = bool(getattr(live_mode, "is_active", False))
    voice = getattr(live_mode, "voice_engine", None)
    desktop = getattr(live_mode, "desktop_agent", None)
    upgrade = getattr(live_mode, "upgrade", None)
    if voice is not None:
        view.voice_active = bool(getattr(voice, "is_active", False))
        silero = getattr(voice, "_silero", None)
        if silero is not None:
            view.silero_backend = str(getattr(silero, "backend", "") or "")
    if desktop is not None:
        stream = getattr(desktop, "screen_stream", None)
        view.screen_running = bool(getattr(stream, "is_running", False))
        view.controlling = bool(getattr(desktop, "is_active", False))
        view.vision_active = bool(getattr(desktop, "is_live_vision_running", False) or view.screen_running)
        controller = getattr(desktop, "_controller", None)
        backend = str(getattr(controller, "backend", "") or "")
        if backend and backend != "none":
            view.input_backend = backend
            view.input_ready = bool(getattr(desktop, "_controller_ready", False))
    if upgrade is not None:
        ring = getattr(upgrade, "ring", None)
        view.ring_running = bool(getattr(ring, "is_running", False))
        vad = getattr(upgrade, "vad", None)
        if vad is not None and not view.silero_backend:
            view.silero_backend = str(getattr(vad, "backend", "") or "")
    return view
