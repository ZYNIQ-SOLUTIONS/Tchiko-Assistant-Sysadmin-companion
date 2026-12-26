"""Optional Gemini speech helpers for the Live Mode experiment.

These helpers stay off unless Settings ``voice.speech_path`` is ``gemini`` or
``TCHIKO_LIVE_GEMINI_SPEECH`` is truthy. They read the Gemini API key from the
encrypted environment store, then ``GEMINI_API_KEY``. If the key is missing
they return without making an HTTP request.

Documented endpoints used when a key is present (Interactions API, v1beta):

- STT: ``POST /v1beta/interactions`` with model ``gemini-transcribe-1``
- TTS: ``POST /v1beta/interactions`` with model ``gemini-3.8-flash-lite-tts``

Gemini Transcribe 1 is a pre-recorded transcription model. Gemini's audio
docs say this path is not real-time. Live streaming STT is
``gemini-transcribe-live-1`` on the Live API and is not wired here.
"""

from __future__ import annotations

import base64
import http.client
import json
import logging
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Optional, Tuple

import config

from .model_probe_cache import pooled_urlopen

_ORIG_URLOPEN = urllib.request.urlopen
_log = logging.getLogger("tchiko.gemini_speech")

_TRUTHY = {"1", "true", "yes", "on"}
_GEMINI_HOST = "https://generativelanguage.googleapis.com"
_state_lock = threading.Lock()
_speech_path_cache: Optional[Tuple[str, int, str]] = None
_failure_until = 0.0
_FAILURE_COOLDOWN_SEC = 15.0
_AUTH_FAILURE_COOLDOWN_SEC = 60.0


def _gemini_host() -> str:
    try:
        from .env_store import gemini_base_url

        return gemini_base_url()
    except Exception:
        return _GEMINI_HOST
_STT_MODEL = "gemini-transcribe-1"
_TTS_MODEL = "gemini-3.8-flash-lite-tts"
_LIVE_MODEL = "gemini-live-1"
_LIVE_DUPLEX_MODEL = "gemini-live-duplex-1"
_TTS_VOICE = "Kore"
_voice_settings_cache: Optional[Tuple[str, int, Dict[str, Any]]] = None


def _settings_voice_dict() -> Dict[str, Any]:
    """Return the cached ``voice`` dict from ``config/settings.json`` (keyed by path + mtime)."""
    global _voice_settings_cache
    try:
        from .config_manager import CONFIG_PATH

        path_str = str(CONFIG_PATH)
        mtime_ns = CONFIG_PATH.stat().st_mtime_ns
        with _state_lock:
            cached = _voice_settings_cache
            if cached is not None and cached[0] == path_str and cached[1] == mtime_ns:
                return cached[2]
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        voice = data.get("voice") if isinstance(data, dict) else {}
        voice_dict = dict(voice) if isinstance(voice, dict) else {}
        with _state_lock:
            _voice_settings_cache = (path_str, mtime_ns, voice_dict)
        return voice_dict
    except Exception:
        return {}


def gemini_live_duplex_model() -> str:
    """Return the configured Gemini Live Duplex model (`settings` -> `MODEL_GEMINI_LIVE_DUPLEX` -> default)."""
    cfg_val = str(_settings_voice_dict().get("gemini_live_duplex_model") or "").strip()
    if cfg_val:
        return cfg_val
    return (config.get_env("MODEL_GEMINI_LIVE_DUPLEX", _LIVE_DUPLEX_MODEL) or _LIVE_DUPLEX_MODEL).strip() or _LIVE_DUPLEX_MODEL


def gemini_live_model() -> str:
    """Return the configured Gemini Live model (`settings` -> `MODEL_GEMINI_LIVE` -> default)."""
    cfg_val = str(_settings_voice_dict().get("gemini_live_model") or "").strip()
    if cfg_val:
        return cfg_val
    return (config.get_env("MODEL_GEMINI_LIVE", _LIVE_MODEL) or _LIVE_MODEL).strip() or _LIVE_MODEL


def gemini_tts_model() -> str:
    """Return the configured Gemini TTS model (`settings` -> `TCHIKO_GEMINI_TTS_MODEL` -> `MODEL_GEMINI_TTS` -> default)."""
    cfg_val = str(_settings_voice_dict().get("gemini_tts_model") or "").strip()
    if cfg_val:
        return cfg_val
    override = (config.get_env("TCHIKO_GEMINI_TTS_MODEL", "") or "").strip()
    if override:
        return override
    env_val = (config.get_env("MODEL_GEMINI_TTS", "") or "").strip()
    if env_val:
        return env_val
    return _TTS_MODEL


def _env_flag(name: str) -> bool:
    return (config.get_env(name, "") or "").strip().lower() in _TRUTHY


def _settings_speech_path() -> str:
    """Return ``voice.speech_path`` from settings (cached by path + mtime), or ``local``."""
    global _speech_path_cache
    try:
        from .config_manager import CONFIG_PATH

        path_str = str(CONFIG_PATH)
        mtime_ns = CONFIG_PATH.stat().st_mtime_ns
        with _state_lock:
            cached = _speech_path_cache
            if cached is not None and cached[0] == path_str and cached[1] == mtime_ns:
                return cached[2]
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        voice = data.get("voice") if isinstance(data, dict) else None
        value = str(voice.get("speech_path") or "local").strip().lower() if isinstance(voice, dict) else "local"
        with _state_lock:
            _speech_path_cache = (path_str, mtime_ns, value)
        return value
    except Exception:
        return "local"


def is_gemini_speech_in_backoff() -> bool:
    """Return True while Gemini speech is cooling down after a recent outage or auth error."""
    now = time.monotonic()
    with _state_lock:
        if _failure_until <= 0.0:
            return False
        return now < _failure_until


def reset_gemini_speech_backoff() -> None:
    """Clear the Gemini speech circuit-breaker cooldown (e.g. on Live Mode restart or key change)."""
    global _failure_until, _speech_path_cache, _voice_settings_cache
    with _state_lock:
        _failure_until = 0.0
        _speech_path_cache = None
        _voice_settings_cache = None


def _record_gemini_failure(exc: Exception) -> None:
    global _failure_until
    cooldown = _FAILURE_COOLDOWN_SEC
    if isinstance(exc, urllib.error.HTTPError) and exc.code in (401, 403, 404):
        cooldown = _AUTH_FAILURE_COOLDOWN_SEC
    with _state_lock:
        _failure_until = time.monotonic() + cooldown


def _clear_gemini_failure() -> None:
    global _failure_until
    with _state_lock:
        _failure_until = 0.0


def gemini_speech_enabled() -> bool:
    """Return True when Settings or ``TCHIKO_LIVE_GEMINI_SPEECH`` selects Gemini STT/TTS."""
    if _env_flag("TCHIKO_LIVE_GEMINI_SPEECH"):
        return True
    return _settings_speech_path() == "gemini"


def gemini_api_key() -> str:
    """Return the Gemini API key from the encrypted store or the environment."""
    try:
        from .env_store import gemini_api_key as stored_gemini_api_key

        key = stored_gemini_api_key()
    except Exception:
        key = (config.get_env("GEMINI_API_KEY", "") or "").strip()
    if not key or key == "your_gemini_api_key_here":
        return ""
    return key


def gemini_speech_ready() -> bool:
    """Return True when the speech flag is on and an environment key exists."""
    return gemini_speech_enabled() and bool(gemini_api_key())


def gemini_speech_status() -> Dict[str, Any]:
    """Describe Gemini speech wiring without calling the API."""
    key_present = bool(gemini_api_key())
    return {
        "enabled": gemini_speech_enabled(),
        "key_present": key_present,
        "ready": gemini_speech_enabled() and key_present,
        "stt_model": _STT_MODEL,
        "tts_model": gemini_tts_model(),
        "live_model": gemini_live_model(),
        "live_duplex_model": gemini_live_duplex_model(),
        "missing": (
            []
            if key_present
            else ["GEMINI_API_KEY environment secret"]
        ),
        "realtime_stt": "not wired; gemini-transcribe-1 is pre-recorded, Live API is separate",
    }


def _post_json(url: str, payload: Dict[str, Any], timeout: float) -> Optional[Dict[str, Any]]:
    if is_gemini_speech_in_backoff():
        _log.debug("Gemini speech skipped: endpoint in backoff cooldown")
        return None
    key = gemini_api_key()
    if not key:
        _log.info("Gemini speech skipped: Gemini API key is not set")
        return None
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": key,
        },
        method="POST",
    )
    try:
        with pooled_urlopen(
            req,
            timeout=timeout,
            urlopen_fn=urllib.request.urlopen,
            orig_urlopen=_ORIG_URLOPEN,
        ) as resp:
            raw = resp.read()
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
        _record_gemini_failure(exc)
        _log.warning("Gemini speech request failed: %s", exc)
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if isinstance(data, dict):
        _clear_gemini_failure()
        return data
    return None


def _interaction_text(payload: Dict[str, Any]) -> str:
    output = payload.get("output_text")
    if isinstance(output, str) and output.strip():
        return output.strip()
    steps = payload.get("steps")
    if isinstance(steps, list):
        chunks: list[str] = []
        for step in steps:
            if not isinstance(step, dict):
                continue
            content = step.get("content")
            if not isinstance(content, list):
                continue
            for part in content:
                if isinstance(part, dict):
                    text = part.get("text")
                    if isinstance(text, str) and text.strip():
                        chunks.append(text.strip())
        if chunks:
            return " ".join(chunks)
    return ""


def _interaction_audio(payload: Dict[str, Any]) -> Optional[bytes]:
    """Decode the last inline audio block from a REST interactions response."""
    output_audio = payload.get("output_audio")
    if isinstance(output_audio, dict):
        encoded = output_audio.get("data")
        if isinstance(encoded, str) and encoded:
            try:
                audio = base64.b64decode(encoded)
            except (ValueError, TypeError):
                audio = b""
            if audio:
                return audio
    steps = payload.get("steps")
    last: Optional[bytes] = None
    if isinstance(steps, list):
        for step in steps:
            if not isinstance(step, dict):
                continue
            content = step.get("content")
            if not isinstance(content, list):
                continue
            for part in content:
                if not isinstance(part, dict):
                    continue
                if part.get("type") not in (None, "audio"):
                    continue
                encoded = part.get("data")
                if not isinstance(encoded, str) or not encoded:
                    continue
                try:
                    audio = base64.b64decode(encoded)
                except (ValueError, TypeError):
                    continue
                if audio:
                    last = audio
    return last


def transcribe_wav(wav_bytes: bytes, timeout: float = 10.0) -> Optional[str]:
    """Transcribe a WAV clip with Gemini Transcribe 1, or return None.

    Returns None immediately when the experiment flag is off or the key is
    missing. Does not call Gemini in those cases.
    """
    if not gemini_speech_enabled() or not wav_bytes:
        return None
    if not gemini_api_key():
        _log.info("Gemini STT skipped: Gemini API key is not set")
        return None
    payload = {
        "model": (config.get_env("TCHIKO_GEMINI_STT_MODEL", _STT_MODEL) or _STT_MODEL).strip() or _STT_MODEL,
        "store": False,
        "input": [
            {
                "type": "audio",
                "mime_type": "audio/wav",
                "data": base64.b64encode(wav_bytes).decode("ascii"),
            }
        ],
        "generation_config": {
            "transcription_config": {
                "language_codes": ["en"],
                "mode": {"type": "verbatim"},
            }
        },
    }
    data = _post_json(f"{_gemini_host()}/v1beta/interactions", payload, timeout)
    if not data:
        return None
    text = _interaction_text(data)
    return text or None


def synthesize_wav(text: str, timeout: float = 30.0) -> Optional[bytes]:
    """Synthesize WAV bytes with Gemini 3.8 Flash-Lite TTS, or return None.

    Returns None immediately when the experiment flag is off or the key is
    missing. Does not call Gemini in those cases.
    """
    clean = (text or "").strip()
    if not gemini_speech_enabled() or not clean:
        return None
    if not gemini_api_key():
        _log.info("Gemini TTS skipped: Gemini API key is not set")
        return None
    model = gemini_tts_model()
    voice = (config.get_env("TCHIKO_GEMINI_TTS_VOICE", _TTS_VOICE) or _TTS_VOICE).strip() or _TTS_VOICE
    payload = {
        "model": model,
        "store": False,
        "input": [
            {
                "type": "user_input",
                "content": [{"type": "text", "text": clean}],
            }
        ],
        "response_format": {"type": "audio", "mime_type": "audio/wav"},
        "generation_config": {
            "speech_config": [{"voice": voice}],
        },
    }
    data = _post_json(f"{_gemini_host()}/v1beta/interactions", payload, timeout)
    if not data:
        return None
    return _interaction_audio(data)
