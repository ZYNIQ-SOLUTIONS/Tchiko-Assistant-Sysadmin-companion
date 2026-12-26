"""Streaming STT runtime: vLLM ``/v1/audio/transcriptions`` and ``/v1/realtime``.

Prefix caching is requested on every transcription call so repeated system
audio prefixes stay hot. Partial transcripts are emitted for early-start.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import select
import socket
import ssl
import struct
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple
from urllib.parse import urlparse

import config

from .config_manager import vllm_api_key, vllm_base_urls
from .model_probe_cache import (
    get_cached_models,
    is_probe_in_backoff,
    pooled_urlopen,
    store_cached_models,
    store_probe_failure,
)
from .live_models import (
    DEFAULT_STT_MODEL,
    REALTIME_ID_HINTS,
    STT_ID_HINTS,
    STT_MODELS,
    pick_first_matching,
)

_ORIG_URLOPEN = urllib.request.urlopen
_log = logging.getLogger("tchiko.streaming_stt")

_sherpa_lock = threading.Lock()
_sherpa_recognizers: Dict[Tuple[int, str], Tuple[Any, threading.Lock]] = {}

_ws_pool_lock = threading.Lock()
_ws_pool: Dict[Tuple[str, Tuple[Tuple[str, str], ...]], "_MiniWebSocket"] = {}

_FINAL_EVENT_TYPES = frozenset(
    {
        "conversation.item.input_audio_transcription.completed",
        "transcript.final",
        "response.audio_transcript.done",
        "transcription.completed",
        "transcription.done",
        "transcript.done",
        "response.done",
    }
)


def _normalize_stt_url(raw: str) -> str:
    text = (raw or "").strip().rstrip("/")
    if not text:
        return ""
    if text.endswith("/v1"):
        text = text[:-3].rstrip("/")
    if not (text.startswith("http://") or text.startswith("https://")):
        text = "http://" + text
    return text


def stt_base_urls(config_data: Optional[Dict[str, Any]] = None) -> List[str]:
    """STT endpoints: dedicated live STT URL, then the shared vLLM list."""
    urls: List[str] = []
    if isinstance(config_data, dict):
        raw = str((config_data.get("voice") or {}).get("stt_base_url") or "").strip().rstrip("/")
        if raw:
            if raw.endswith("/v1"):
                raw = raw[:-3].rstrip("/")
            if not (raw.startswith("http://") or raw.startswith("https://")):
                raw = "http://" + raw
            urls.append(raw)
    stored = ""
    try:
        from .env_store import stored_or_env

        stored = stored_or_env("stt_base_url")
    except Exception:
        stored = ""
    env = (config.get_env("TCHIKO_STT_URL", "") or "").strip()
    for candidate in (stored, env):
        normalized = _normalize_stt_url(candidate)
        if normalized and normalized not in urls:
            urls.append(normalized)
    speaches = ""
    if isinstance(config_data, dict):
        speaches = str((config_data.get("voice") or {}).get("speaches_url") or "").strip().rstrip("/")
    if not speaches:
        try:
            from .env_store import stored_or_env

            speaches = stored_or_env("speaches_url").rstrip("/")
        except Exception:
            speaches = ""
    if not speaches:
        speaches = (config.get_env("TCHIKO_SPEACHES_URL", "") or "").strip().rstrip("/")
    if speaches:
        if speaches.endswith("/v1"):
            speaches = speaches[:-3].rstrip("/")
        if not (speaches.startswith("http://") or speaches.startswith("https://")):
            speaches = "http://" + speaches
        if speaches not in urls:
            urls.append(speaches)
    for u in vllm_base_urls(config_data):
        if u not in urls:
            urls.append(u)
    return urls


def sherpa_model_dir(config_data: Optional[Dict[str, Any]] = None) -> str:
    """Local Parakeet / sherpa-onnx directory. Empty when unset; never downloads weights."""
    voice = (config_data or {}).get("voice") or {}
    raw = str(voice.get("sherpa_model_dir") or "").strip()
    if raw:
        return raw
    return (config.get_env("TCHIKO_SHERPA_MODEL_DIR", "") or "").strip()


def transcribe_sherpa_onnx(
    wav_bytes: bytes,
    config_data: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    """Transcribe with sherpa-onnx when a local model directory is configured.

    Returns ``None`` when sherpa-onnx is not installed or the directory is missing.
    """
    model_dir = sherpa_model_dir(config_data)
    if not model_dir or not os.path.isdir(model_dir):
        return None
    try:
        import sherpa_onnx  # type: ignore[import-not-found]
    except Exception:
        return None
    try:
        hook = getattr(sherpa_onnx, "transcribe_wav_bytes", None)
        if callable(hook):
            text = hook(wav_bytes, model_dir)
            return str(text or "").strip() or None
        recognizer_cls = getattr(sherpa_onnx, "OfflineRecognizer", None)
        factory = getattr(recognizer_cls, "from_transducer", None) if recognizer_cls else None
        if factory is None:
            return None
        cache_key = (id(recognizer_cls), model_dir)
        with _sherpa_lock:
            entry = _sherpa_recognizers.get(cache_key)
            if entry is None:
                entry = (factory(model_dir), threading.Lock())
                _sherpa_recognizers[cache_key] = entry
        recognizer, rec_lock = entry
        decode = getattr(recognizer, "decode_wav_bytes", None)
        if decode is None:
            return None
        with rec_lock:
            text = decode(wav_bytes)
        return str(text or "").strip() or None
    except Exception:
        return None


def _headers(config_data: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    api_key = vllm_api_key(config_data)
    headers = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def probe_models(
    base_url: str,
    config_data: Optional[Dict[str, Any]] = None,
    timeout: float = 1.0,
    *,
    use_cache: bool = True,
) -> List[str]:
    """GET ``/v1/models``, reusing a Live Mode session cache and failure backoff."""
    if use_cache:
        if is_probe_in_backoff("stt", base_url):
            return []
        cached = get_cached_models("stt", base_url)
        if cached is not None:
            return cached
    req = urllib.request.Request(f"{base_url.rstrip('/')}/v1/models", headers=_headers(config_data), method="GET")
    try:
        with pooled_urlopen(
            req,
            timeout=timeout,
            urlopen_fn=urllib.request.urlopen,
            orig_urlopen=_ORIG_URLOPEN,
        ) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            ids = [str(m.get("id", "")).strip() for m in (data.get("data") or []) if m.get("id")]
            if ids:
                store_cached_models("stt", base_url, ids)
            else:
                store_probe_failure("stt", base_url, cooldown_sec=6.0)
            return ids
    except Exception:
        store_probe_failure("stt", base_url, cooldown_sec=10.0)
        return []


def has_live_stt_candidate(config_data: Optional[Dict[str, Any]] = None) -> bool:
    """Return True if a local sherpa model or non-backed-off STT endpoint exists."""
    model_dir = sherpa_model_dir(config_data)
    if model_dir and os.path.isdir(model_dir):
        return True
    for base in stt_base_urls(config_data):
        if is_probe_in_backoff("stt", base):
            continue
        if get_cached_models("stt", base) is not None:
            return True
        return True
    return False


PARTIAL_WINDOW_MS = 480
FIRST_PARTIAL_MS = 500


def single_model_id(config_data: Optional[Dict[str, Any]] = None) -> str:
    """Return the optional all-in-one model id when the user enabled that path."""
    dc = (config_data or {}).get("desktop_control") or {}
    voice = (config_data or {}).get("voice") or {}
    if not (dc.get("use_single_model") or voice.get("use_single_model")):
        return ""
    return str(dc.get("single_model") or voice.get("single_model") or "").strip()


def should_probe_partial(
    speech_ms: int,
    silence_chunks: int,
    ms_since_partial: int,
    *,
    window_ms: int = PARTIAL_WINDOW_MS,
) -> bool:
    """True when live mode should transcribe a mid-utterance prefix.

    Early-start must see text before Silero finishes its end-of-turn silence
    timeout. Probe on the first silence frame and every ``window_ms`` of speech.
    """
    if int(speech_ms) < FIRST_PARTIAL_MS:
        return False
    if int(silence_chunks) == 1:
        return True
    return int(ms_since_partial) >= int(window_ms)


def pick_stt_target(
    config_data: Optional[Dict[str, Any]] = None,
) -> Optional[Tuple[str, str, str]]:
    """Return ``(base_url, model_id, mode)`` with mode ``transcriptions`` or ``realtime``."""
    voice = (config_data or {}).get("voice") or {}
    override = str(voice.get("stt_model") or voice.get("vllm_stt_model") or voice.get("model") or "").strip()
    if override in ("lfm3-audio:2b", "lfm3-omni:2b"):
        override = ""
    single = single_model_id(config_data)
    for base in stt_base_urls(config_data):
        ids = probe_models(base, config_data)
        if not ids:
            continue
        if single and single in ids:
            chosen = single
        else:
            chosen = override if override and override in ids else pick_first_matching(ids, STT_ID_HINTS)
        if not chosen:
            continue
        mode = "realtime" if any(h in chosen.lower() for h in REALTIME_ID_HINTS) else "transcriptions"
        if str(voice.get("stt_runtime") or "").strip().lower() == "realtime":
            mode = "realtime"
        return base, chosen, mode
    return None


def _transcribe_wav_vllm_with_status(
    wav_bytes: bytes,
    *,
    base_url: str,
    model: str,
    config_data: Optional[Dict[str, Any]] = None,
    timeout: int = 30,
    enable_prefix_caching: bool = True,
    language: str = "",
) -> Tuple[Optional[str], bool]:
    """POST ``/v1/audio/transcriptions`` and return ``(text, transport_failed)``."""
    boundary = "----TchikoLiveSTT918273"
    parts = [
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"model\"\r\n\r\n{model}\r\n",
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"enable_prefix_caching\"\r\n\r\n"
        f"{'true' if enable_prefix_caching else 'false'}\r\n",
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"response_format\"\r\n\r\njson\r\n",
    ]
    if language:
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"language\"\r\n\r\n{language}\r\n")
    head = "".join(parts).encode("utf-8")
    file_hdr = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="utterance.wav"\r\n'
        f"Content-Type: audio/wav\r\n\r\n"
    ).encode("utf-8")
    body = head + file_hdr + wav_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    headers.update(_headers(config_data))
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/v1/audio/transcriptions",
        data=body,
        headers=headers,
        method="POST",
    )
    try:
        with pooled_urlopen(
            req,
            timeout=timeout,
            urlopen_fn=urllib.request.urlopen,
            orig_urlopen=_ORIG_URLOPEN,
        ) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            if not isinstance(data, dict):
                return None, True
            text = str(data.get("text") or "").strip()
            return (text or None), False
    except Exception:
        return None, True


def transcribe_wav_vllm(
    wav_bytes: bytes,
    *,
    base_url: str,
    model: str,
    config_data: Optional[Dict[str, Any]] = None,
    timeout: int = 30,
    enable_prefix_caching: bool = True,
    language: str = "",
) -> Optional[str]:
    """POST ``/v1/audio/transcriptions`` (OpenAI-compatible, vLLM)."""
    text, _failed = _transcribe_wav_vllm_with_status(
        wav_bytes,
        base_url=base_url,
        model=model,
        config_data=config_data,
        timeout=timeout,
        enable_prefix_caching=enable_prefix_caching,
        language=language,
    )
    return text


_ORIG_TRANSCRIBE_WAV_VLLM = transcribe_wav_vllm


class _MiniWebSocket:
    """Tiny RFC6455 client for ``ws://`` / ``wss://`` JSON realtime sessions."""

    def __init__(self, url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 8.0) -> None:
        self.url = url
        self.headers = headers or {}
        self.timeout = timeout
        self._sock: Optional[socket.socket] = None
        self._closed = False
        self.session_initialized = False
        self._rx_buf = bytearray()

    def connect(self) -> None:
        parsed = urlparse(self.url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "wss" else 80)
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        raw = socket.create_connection((host, port), timeout=self.timeout)
        if parsed.scheme == "wss":
            ctx = ssl.create_default_context()
            raw = ctx.wrap_socket(raw, server_hostname=host)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        hdrs = [
            f"GET {path} HTTP/1.1",
            f"Host: {host}:{port}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Key: {key}",
            "Sec-WebSocket-Version: 13",
        ]
        for k, v in self.headers.items():
            hdrs.append(f"{k}: {v}")
        raw.sendall(("\r\n".join(hdrs) + "\r\n\r\n").encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = raw.recv(4096)
            if not chunk:
                raw.close()
                raise ConnectionError("websocket handshake closed")
            buf += chunk
        head, _sep, rest = buf.partition(b"\r\n\r\n")
        status = head.split(b"\r\n", 1)[0]
        if b"101" not in status:
            raw.close()
            raise ConnectionError(f"websocket upgrade failed: {status!r}")
        self._rx_buf = bytearray(rest)
        self._sock = raw
        self._closed = False

    def is_alive(self) -> bool:
        sock = self._sock
        if sock is None or self._closed or self._rx_buf:
            return False
        try:
            if sock.fileno() == -1:
                return False
            readable, _, _ = select.select([sock], [], [], 0.0)
            if readable:
                # Any readability while idle means EOF, close frame, or unexpected wire data.
                return False
            return True
        except Exception:
            return False

    def _close_socket_quietly(self) -> None:
        self._rx_buf.clear()
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass

    def send_json(self, payload: Dict[str, Any]) -> None:
        data = json.dumps(payload).encode("utf-8")
        self._send_frame(0x1, data)

    def recv_event(self, timeout: Optional[float] = None) -> Tuple[str, Optional[Dict[str, Any]]]:
        """Receive one WebSocket event as ``(status, obj)`` where status is ``msg|closed|timeout|skip``."""
        sock = self._sock
        if sock is None or self._closed:
            return "closed", None
        deadline = (time.monotonic() + float(timeout)) if timeout is not None else None
        while True:
            rem = None
            if deadline is not None:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    return "timeout", None
                sock.settimeout(rem)
            try:
                opcode, payload = self._recv_frame()
            except (TimeoutError, socket.timeout):
                return "timeout", None
            except (ConnectionError, EOFError, OSError, ssl.SSLError):
                self._closed = True
                self._close_socket_quietly()
                return "closed", None

            if opcode == 0x8:
                self._closed = True
                try:
                    if self._sock is not None:
                        self._send_frame(0x8, b"")
                except Exception:
                    pass
                self._close_socket_quietly()
                return "closed", None
            if opcode == 0x9:
                try:
                    self._send_frame(0xA, payload)
                except OSError:
                    self._closed = True
                    self._close_socket_quietly()
                    return "closed", None
                continue
            if opcode not in (0x1, 0x2):
                return "skip", None
            try:
                obj = json.loads(payload.decode("utf-8", errors="replace"))
                if isinstance(obj, dict):
                    return "msg", obj
                return "skip", None
            except Exception:
                return "skip", None

    def recv_json(self, timeout: Optional[float] = None) -> Optional[Dict[str, Any]]:
        status, obj = self.recv_event(timeout=timeout)
        return obj if status == "msg" else None

    def close(self) -> None:
        was_closed = self._closed
        self._closed = True
        sock = self._sock
        if sock is None:
            return
        try:
            if not was_closed:
                self._send_frame(0x8, b"")
        except Exception:
            _log.debug("realtime websocket close failed", exc_info=True)
        self._close_socket_quietly()

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        sock = self._sock
        if sock is None or (self._closed and opcode != 0x8):
            raise ConnectionError("websocket closed")
        mask = os.urandom(4)
        header = bytearray()
        header.append(0x80 | (opcode & 0x0F))
        n = len(payload)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", n))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", n))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        sock.sendall(bytes(header) + masked)

    def _recv_exact(self, n: int) -> bytes:
        if n <= 0:
            return b""
        sock = self._sock
        if sock is None:
            raise ConnectionError("websocket closed")
        while len(self._rx_buf) < n:
            chunk = sock.recv(max(4096, n - len(self._rx_buf)))
            if not chunk:
                raise ConnectionError("websocket closed")
            self._rx_buf.extend(chunk)
        out = bytes(self._rx_buf[:n])
        del self._rx_buf[:n]
        return out

    def _recv_frame(self) -> Tuple[int, bytes]:
        hdr = self._recv_exact(2)
        opcode = hdr[0] & 0x0F
        masked = bool(hdr[1] & 0x80)
        n = hdr[1] & 0x7F
        if n == 126:
            n = struct.unpack("!H", self._recv_exact(2))[0]
        elif n == 127:
            n = struct.unpack("!Q", self._recv_exact(8))[0]
        mask = self._recv_exact(4) if masked else b""
        payload = self._recv_exact(n)
        if masked:
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        return opcode, payload


def _ws_pool_key(ws_url: str, headers: Dict[str, str]) -> Tuple[str, Tuple[Tuple[str, str], ...]]:
    return (ws_url, tuple(sorted((str(k), str(v)) for k, v in headers.items())))


def close_realtime_ws_pool(base_url: Optional[str] = None) -> None:
    """Close pooled realtime WebSockets (all, or only those matching ``base_url``)."""
    target_host = ""
    target_port: Optional[int] = None
    if base_url:
        parsed = urlparse(base_url)
        target_host = parsed.hostname or ""
        target_port = parsed.port
    to_close: List[_MiniWebSocket] = []
    with _ws_pool_lock:
        for key in list(_ws_pool.keys()):
            if target_host:
                kp = urlparse(key[0])
                if (kp.hostname or "") != target_host or kp.port != target_port:
                    continue
            ws = _ws_pool.pop(key, None)
            if ws is not None:
                to_close.append(ws)
    for ws in to_close:
        ws.close()


def _checkout_ws(ws_url: str, headers: Dict[str, str], timeout: float) -> Tuple[_MiniWebSocket, bool]:
    key = _ws_pool_key(ws_url, headers)
    pooled: Optional[_MiniWebSocket] = None
    with _ws_pool_lock:
        pooled = _ws_pool.pop(key, None)
    if pooled is not None:
        if pooled.is_alive():
            pooled.timeout = timeout
            try:
                if pooled._sock is not None:
                    pooled._sock.settimeout(timeout)
                return pooled, True
            except OSError:
                pass
        pooled.close()
    ws = _MiniWebSocket(ws_url, headers=headers, timeout=timeout)
    ws.connect()
    return ws, False


def _return_ws(key: Tuple[str, Tuple[Tuple[str, str], ...]], ws: _MiniWebSocket) -> None:
    if not ws.is_alive():
        ws.close()
        return
    displaced: Optional[_MiniWebSocket] = None
    with _ws_pool_lock:
        displaced = _ws_pool.get(key)
        _ws_pool[key] = ws
    if displaced is not None and displaced is not ws:
        displaced.close()


def _extract_realtime_raw_text(msg: Dict[str, Any]) -> str:
    delta = msg.get("delta")
    delta_text = ""
    if isinstance(delta, dict):
        delta_text = str(delta.get("text") or delta.get("transcript") or "")
    elif isinstance(delta, str):
        delta_text = delta
    raw = msg.get("transcript") or msg.get("text") or delta_text or ""
    return str(raw)


def _extract_realtime_text(msg: Dict[str, Any]) -> str:
    return _extract_realtime_raw_text(msg).strip()


def _is_final_realtime_event(kind: str, msg: Dict[str, Any]) -> bool:
    if kind in _FINAL_EVENT_TYPES:
        return True
    if bool(msg.get("final") or msg.get("is_final")):
        return True
    return kind.endswith((".completed", ".done")) and "partial" not in kind and "delta" not in kind


def _transcribe_realtime_with_status(
    wav_bytes: bytes,
    *,
    base_url: str,
    model: str,
    config_data: Optional[Dict[str, Any]] = None,
    on_partial: Optional[Callable[[str], None]] = None,
    timeout: float = 12.0,
) -> Tuple[Optional[str], bool]:
    """Stream audio to ``/v1/realtime`` and return ``(transcript, transport_failed)``."""
    parsed = urlparse(base_url)
    scheme = "wss" if parsed.scheme == "https" else "ws"
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port
    netloc = f"{host}:{port}" if port else host
    ws_url = f"{scheme}://{netloc}/v1/realtime?model={model}"
    headers = _headers(config_data)
    pool_key = _ws_pool_key(ws_url, headers)
    audio_b64 = base64.b64encode(wav_bytes).decode("ascii")

    ws: Optional[_MiniWebSocket] = None
    reused = False
    final = ""
    last_partial = ""
    delta_accum = ""
    completed = False
    ws_closed = False
    transport_failed = False

    def _send_turn(sock_ws: _MiniWebSocket) -> None:
        if not sock_ws.session_initialized:
            sock_ws.send_json(
                {
                    "type": "session.update",
                    "session": {
                        "model": model,
                        "input_audio_format": "wav",
                        "enable_prefix_caching": True,
                    },
                }
            )
            sock_ws.session_initialized = True
        sock_ws.send_json({"type": "input_audio_buffer.append", "audio": audio_b64})
        sock_ws.send_json({"type": "input_audio_buffer.commit"})

    try:
        ws, reused = _checkout_ws(ws_url, headers, timeout)
        try:
            _send_turn(ws)
        except (OSError, ConnectionError):
            if not reused:
                raise
            ws.close()
            ws = _MiniWebSocket(ws_url, headers=headers, timeout=timeout)
            ws.connect()
            reused = False
            _send_turn(ws)

        deadline = time.monotonic() + float(timeout)
        got_any_msg = False
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            slice_timeout = min(0.25, max(0.05, remaining))
            status, msg = ws.recv_event(timeout=slice_timeout)
            if status == "closed":
                if reused and not got_any_msg:
                    # Stale pooled connection closed by server right after send; reconnect once.
                    ws.close()
                    ws = _MiniWebSocket(ws_url, headers=headers, timeout=timeout)
                    ws.connect()
                    reused = False
                    _send_turn(ws)
                    continue
                ws_closed = True
                break
            if status == "timeout":
                if final:
                    break
                continue
            if status != "msg" or msg is None:
                continue

            got_any_msg = True
            kind = str(msg.get("type") or "")
            raw_text = _extract_realtime_raw_text(msg)
            text = raw_text.strip()
            if _is_final_realtime_event(kind, msg):
                if text:
                    final = text
                completed = True
                break
            if kind.endswith(".delta"):
                if raw_text:
                    delta_accum += raw_text
                if text and on_partial is not None:
                    try:
                        on_partial(text)
                    except Exception:
                        _log.debug("realtime on_partial callback failed", exc_info=True)
                continue
            if "partial" in kind:
                if text:
                    last_partial = text
                    if on_partial is not None:
                        try:
                            on_partial(text)
                        except Exception:
                            _log.debug("realtime on_partial callback failed", exc_info=True)
                continue
            if not text:
                continue
            final = text
        result = final or last_partial or delta_accum.strip()
        if not got_any_msg and not result:
            transport_failed = True
        return (result or None), transport_failed
    except Exception:
        partial_res = final or last_partial or delta_accum.strip()
        if partial_res:
            return partial_res, False
        return None, True
    finally:
        if ws is not None:
            if completed and not ws_closed and ws.is_alive():
                _return_ws(pool_key, ws)
            else:
                ws.close()


def transcribe_realtime(
    wav_bytes: bytes,
    *,
    base_url: str,
    model: str,
    config_data: Optional[Dict[str, Any]] = None,
    on_partial: Optional[Callable[[str], None]] = None,
    timeout: float = 12.0,
) -> Optional[str]:
    """Stream audio to ``/v1/realtime`` and collect partial + final transcripts."""
    text, _failed = _transcribe_realtime_with_status(
        wav_bytes,
        base_url=base_url,
        model=model,
        config_data=config_data,
        on_partial=on_partial,
        timeout=timeout,
    )
    return text


_ORIG_TRANSCRIBE_REALTIME = transcribe_realtime


def transcribe_live_with_status(
    wav_bytes: bytes,
    config_data: Optional[Dict[str, Any]] = None,
    *,
    timeout: int = 30,
    on_partial: Optional[Callable[[str], None]] = None,
) -> Tuple[Optional[str], bool]:
    """Transcribe with the live STT runtime, returning ``(text, healthy_empty)``."""
    sherpa_text = transcribe_sherpa_onnx(wav_bytes, config_data)
    if sherpa_text:
        return sherpa_text, False

    tried_bases: set[str] = set()
    max_attempts = max(1, len(stt_base_urls(config_data)))
    for _ in range(max_attempts):
        target = pick_stt_target(config_data)
        if target is None:
            return None, False
        base, model, mode = target
        if base in tried_bases:
            return None, False
        tried_bases.add(base)

        realtime_failed = False
        if mode == "realtime":
            if transcribe_realtime is _ORIG_TRANSCRIBE_REALTIME:
                rt_text, realtime_failed = _transcribe_realtime_with_status(
                    wav_bytes,
                    base_url=base,
                    model=model,
                    config_data=config_data,
                    on_partial=on_partial,
                    timeout=float(timeout),
                )
            else:
                rt_text = transcribe_realtime(
                    wav_bytes,
                    base_url=base,
                    model=model,
                    config_data=config_data,
                    on_partial=on_partial,
                    timeout=float(timeout),
                )
                realtime_failed = rt_text is None
            if rt_text:
                return rt_text, False

        if transcribe_wav_vllm is _ORIG_TRANSCRIBE_WAV_VLLM:
            text, vllm_failed = _transcribe_wav_vllm_with_status(
                wav_bytes,
                base_url=base,
                model=model or DEFAULT_STT_MODEL,
                config_data=config_data,
                timeout=timeout,
                enable_prefix_caching=True,
            )
        else:
            text = transcribe_wav_vllm(
                wav_bytes,
                base_url=base,
                model=model or DEFAULT_STT_MODEL,
                config_data=config_data,
                timeout=timeout,
                enable_prefix_caching=True,
            )
            vllm_failed = text is None

        if text:
            return text, False
        if not vllm_failed or (mode == "realtime" and not realtime_failed):
            # Healthy server returned empty text (silence / non-speech).
            return None, True
        store_probe_failure("stt", base, cooldown_sec=8.0)
        close_realtime_ws_pool(base)
    return None, False


def transcribe_live(
    wav_bytes: bytes,
    config_data: Optional[Dict[str, Any]] = None,
    *,
    timeout: int = 30,
    on_partial: Optional[Callable[[str], None]] = None,
) -> Optional[str]:
    """Transcribe with the live STT runtime, preferring realtime when selected."""
    text, _healthy_empty = transcribe_live_with_status(
        wav_bytes,
        config_data,
        timeout=timeout,
        on_partial=on_partial,
    )
    return text


_ORIG_TRANSCRIBE_LIVE = transcribe_live


def iter_partial_windows(pcm: bytes, sample_rate: int = 16000, window_ms: int = 480) -> Iterator[bytes]:
    """Yield growing PCM prefixes so a streaming STT backend can emit partials."""
    frame = max(2, (sample_rate * 2 * window_ms) // 1000)
    end = frame
    while end < len(pcm):
        yield pcm[:end]
        end += frame
    if pcm:
        yield pcm


def preferred_stt_models() -> Tuple[str, ...]:
    return STT_MODELS
