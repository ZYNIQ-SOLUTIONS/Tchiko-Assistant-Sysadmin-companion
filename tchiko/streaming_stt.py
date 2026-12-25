"""Streaming STT runtime: vLLM ``/v1/audio/transcriptions`` and ``/v1/realtime``.

Prefix caching is requested on every transcription call so repeated system
audio prefixes stay hot. Partial transcripts are emitted for early-start.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import socket
import ssl
import struct
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple
from urllib.parse import urlparse

import config

from .config_manager import vllm_api_key, vllm_base_urls
from .model_probe_cache import get_cached_models, invalidate_model_probe_cache, store_cached_models
from .live_models import (
    DEFAULT_STT_MODEL,
    REALTIME_ID_HINTS,
    STT_ID_HINTS,
    STT_MODELS,
    pick_first_matching,
)

_log = logging.getLogger("tchiko.streaming_stt")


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
        recognizer = factory(model_dir)
        decode = getattr(recognizer, "decode_wav_bytes", None)
        if decode is None:
            return None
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
    """GET ``/v1/models``, reusing a Live Mode session cache when present."""
    if use_cache:
        cached = get_cached_models("stt", base_url)
        if cached is not None:
            return cached
    req = urllib.request.Request(f"{base_url.rstrip('/')}/v1/models", headers=_headers(config_data), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            ids = [str(m.get("id", "")).strip() for m in (data.get("data") or []) if m.get("id")]
            if ids:
                store_cached_models("stt", base_url, ids)
            return ids
    except Exception:
        return []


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
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return str(data.get("text") or "").strip() or None
    except Exception:
        return None


class _MiniWebSocket:
    """Tiny RFC6455 client for ``ws://`` / ``wss://`` JSON realtime sessions."""

    def __init__(self, url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 8.0) -> None:
        self.url = url
        self.headers = headers or {}
        self.timeout = timeout
        self._sock: Optional[socket.socket] = None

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
                raise ConnectionError("websocket handshake closed")
            buf += chunk
        status = buf.split(b"\r\n", 1)[0]
        if b"101" not in status:
            raise ConnectionError(f"websocket upgrade failed: {status!r}")
        self._sock = raw

    def send_json(self, payload: Dict[str, Any]) -> None:
        data = json.dumps(payload).encode("utf-8")
        self._send_frame(0x1, data)

    def recv_json(self, timeout: Optional[float] = None) -> Optional[Dict[str, Any]]:
        sock = self._sock
        if sock is None:
            return None
        if timeout is not None:
            sock.settimeout(timeout)
        opcode, payload = self._recv_frame()
        if opcode == 0x8:
            return None
        if opcode == 0x9:
            self._send_frame(0xA, payload)
            return self.recv_json(timeout=timeout)
        if opcode not in (0x1, 0x2):
            return None
        try:
            obj = json.loads(payload.decode("utf-8", errors="replace"))
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None

    def close(self) -> None:
        try:
            if self._sock is not None:
                self._send_frame(0x8, b"")
                self._sock.close()
        except Exception:
            _log.debug("realtime websocket close failed", exc_info=True)
        self._sock = None

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        sock = self._sock
        if sock is None:
            return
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
        sock = self._sock
        assert sock is not None
        buf = b""
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("websocket closed")
            buf += chunk
        return buf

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
    parsed = urlparse(base_url)
    scheme = "wss" if parsed.scheme == "https" else "ws"
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port
    netloc = f"{host}:{port}" if port else host
    ws_url = f"{scheme}://{netloc}/v1/realtime?model={model}"
    headers = _headers(config_data)
    ws = _MiniWebSocket(ws_url, headers=headers, timeout=timeout)
    try:
        ws.connect()
        ws.send_json(
            {
                "type": "session.update",
                "session": {
                    "model": model,
                    "input_audio_format": "wav",
                    "enable_prefix_caching": True,
                },
            }
        )
        ws.send_json(
            {
                "type": "input_audio_buffer.append",
                "audio": base64.b64encode(wav_bytes).decode("ascii"),
            }
        )
        ws.send_json({"type": "input_audio_buffer.commit"})
        final = ""
        deadline_slices = max(4, int(timeout / 0.4))
        for _ in range(deadline_slices):
            msg = ws.recv_json(timeout=0.4)
            if not msg:
                continue
            kind = str(msg.get("type") or "")
            text = str(
                msg.get("transcript")
                or msg.get("text")
                or ((msg.get("delta") or {}) if isinstance(msg.get("delta"), dict) else "")
                or ""
            ).strip()
            if isinstance(msg.get("delta"), str) and not text:
                text = str(msg.get("delta") or "").strip()
            if text and on_partial is not None and "partial" in kind:
                on_partial(text)
            if text and kind in (
                "conversation.item.input_audio_transcription.completed",
                "transcript.final",
                "response.audio_transcript.done",
            ):
                final = text
                break
            if text and not final:
                final = text
        return final or None
    except Exception:
        return None
    finally:
        ws.close()


def transcribe_live(
    wav_bytes: bytes,
    config_data: Optional[Dict[str, Any]] = None,
    *,
    timeout: int = 30,
    on_partial: Optional[Callable[[str], None]] = None,
) -> Optional[str]:
    """Transcribe with the live STT runtime, preferring realtime when selected."""
    sherpa_text = transcribe_sherpa_onnx(wav_bytes, config_data)
    if sherpa_text:
        return sherpa_text
    target = pick_stt_target(config_data)
    if target is None:
        return None
    base, model, mode = target
    text: Optional[str] = None
    if mode == "realtime":
        text = transcribe_realtime(
            wav_bytes,
            base_url=base,
            model=model,
            config_data=config_data,
            on_partial=on_partial,
            timeout=float(timeout),
        )
        if text:
            return text
    text = transcribe_wav_vllm(
        wav_bytes,
        base_url=base,
        model=model or DEFAULT_STT_MODEL,
        config_data=config_data,
        timeout=timeout,
        enable_prefix_caching=True,
    )
    if text:
        return text
    invalidate_model_probe_cache("stt")
    return None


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
