"""Voice-clone TTS runtime: CosyVoice3 primary, listed alternatives, Kokoro/phonon acks.

Servers are expected on local OpenAI-style or CosyVoice HTTP endpoints. When
none are reachable the caller falls back to the existing PCM/WAV path.
"""

from __future__ import annotations

import json
import urllib.request
from typing import Any, Dict, Iterator, List, Optional, Tuple

import config

from .config_manager import PROJECT_ROOT, vllm_api_key
from .live_models import (
    DEFAULT_ACK_TTS_MODEL,
    DEFAULT_TTS_MODEL,
    TTS_ACK_MODELS,
    TTS_ALTERNATIVES,
    TTS_ID_HINTS,
    TTS_PRIMARY,
    pick_first_matching,
)
def _speech_helpers():
    from .voice_engine import pcm16_to_wav_bytes, prepare_speech_text, split_speech_sentences

    return pcm16_to_wav_bytes, prepare_speech_text, split_speech_sentences


def default_voice_sample_path(config_data: Optional[Dict[str, Any]] = None) -> str:
    voice = (config_data or {}).get("voice") or {}
    raw = str(voice.get("clone_sample_wav") or "").strip()
    if raw:
        return raw
    env = (config.get_env("TCHIKO_VOICE_SAMPLE", "") or "").strip()
    if env:
        return env
    return str(PROJECT_ROOT / "config" / "voice_sample.wav")


def _normalize_tts_url(raw: str) -> str:
    text = (raw or "").strip().rstrip("/")
    if not text:
        return ""
    if text.endswith("/v1"):
        text = text[:-3].rstrip("/")
    if not (text.startswith("http://") or text.startswith("https://")):
        text = "http://" + text
    return text


def configured_vllm_tts_url(voice: Optional[Dict[str, Any]] = None) -> str:
    """Return the configured TTS URL. An explicit empty base URL does not revive the legacy key."""
    cfg = voice or {}
    if "vllm_tts_base_url" in cfg:
        raw = str(cfg.get("vllm_tts_base_url") or "")
    else:
        raw = str(cfg.get("vllm_tts_url") or "")
    return raw.strip().rstrip("/")


def tts_base_urls(config_data: Optional[Dict[str, Any]] = None) -> List[str]:
    urls: List[str] = []
    voice = (config_data or {}).get("voice") or {}
    keys = ["tts_base_url", "vllm_tts_base_url"]
    if "vllm_tts_base_url" not in voice:
        keys.append("vllm_tts_url")
    keys.append("cosyvoice_url")
    for key in keys:
        raw = str(voice.get(key) or "").strip().rstrip("/")
        if not raw:
            continue
        if raw.endswith("/v1"):
            raw = raw[:-3].rstrip("/")
        if not (raw.startswith("http://") or raw.startswith("https://")):
            raw = "http://" + raw
        if raw not in urls:
            urls.append(raw)
    stored = ""
    stored_vllm_tts = ""
    try:
        from .env_store import stored_or_env

        stored = stored_or_env("tts_base_url")
        stored_vllm_tts = stored_or_env("vllm_tts_base_url")
    except Exception:
        stored = ""
        stored_vllm_tts = ""
    env = (config.get_env("TCHIKO_TTS_URL", "") or "").strip()
    for candidate in (stored, stored_vllm_tts, env):
        normalized = _normalize_tts_url(candidate)
        if normalized and normalized not in urls:
            urls.append(normalized)
    for default in ("http://127.0.0.1:8003", "http://127.0.0.1:50000"):
        if default not in urls:
            urls.append(default)
    return urls


def _auth_headers(config_data: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    headers = {"Content-Type": "application/json"}
    key = vllm_api_key(config_data)
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return headers


def probe_tts_models(base_url: str, timeout: float = 0.8) -> List[str]:
    try:
        req = urllib.request.Request(f"{base_url.rstrip('/')}/v1/models", method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return [str(m.get("id", "")).strip() for m in (data.get("data") or []) if m.get("id")]
    except Exception:
        return []


def pick_tts_target(
    config_data: Optional[Dict[str, Any]] = None,
    *,
    ack: bool = False,
) -> Optional[Tuple[str, str]]:
    voice = (config_data or {}).get("voice") or {}
    dc = (config_data or {}).get("desktop_control") or {}
    single = ""
    if dc.get("use_single_model") or voice.get("use_single_model"):
        single = str(dc.get("single_model") or voice.get("single_model") or "").strip()
    if ack:
        override = str(voice.get("ack_tts_model") or DEFAULT_ACK_TTS_MODEL).strip()
        hints = tuple(m.split("/")[-1].lower() for m in TTS_ACK_MODELS) + ("kokoro", "phonon")
    else:
        override = str(voice.get("tts_model") or DEFAULT_TTS_MODEL).strip()
        hints = TTS_ID_HINTS
    for base in tts_base_urls(config_data):
        ids = probe_tts_models(base)
        if ids:
            if single and single in ids and not ack:
                return base, single
            if override and override in ids:
                return base, override
            hit = pick_first_matching(ids, hints)
            if hit:
                return base, hit
            continue
        # CosyVoice often has no /v1/models; probe a cheap health path.
        try:
            req = urllib.request.Request(f"{base.rstrip('/')}/health", method="GET")
            with urllib.request.urlopen(req, timeout=0.4) as resp:
                if 200 <= resp.status < 500:
                    return base, override or (DEFAULT_ACK_TTS_MODEL if ack else DEFAULT_TTS_MODEL)
        except Exception:
            continue
    return None


def _post_json(url: str, payload: Dict[str, Any], headers: Dict[str, str], timeout: int) -> Optional[bytes]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except Exception:
        return None


def synthesize_clone_wav(
    text: str,
    config_data: Optional[Dict[str, Any]] = None,
    *,
    ack: bool = False,
    timeout: int = 30,
) -> Optional[bytes]:
    """Synthesize one utterance. CosyVoice3 uses the configured 10–30 s WAV sample."""
    pcm16_to_wav_bytes, prepare_speech_text, _split = _speech_helpers()
    clean = prepare_speech_text(text)
    if not clean:
        return None
    target = pick_tts_target(config_data, ack=ack)
    if target is None:
        return None
    base, model = target
    headers = _auth_headers(config_data)
    sample = default_voice_sample_path(config_data)
    payload = {
        "model": model,
        "input": clean,
        "text": clean,
        "response_format": "wav",
        "voice": str(((config_data or {}).get("voice") or {}).get("voice") or "clone"),
        "prompt_wav": sample,
        "reference_audio": sample,
    }
    for path in ("/v1/audio/speech", "/tts", "/api/tts"):
        raw = _post_json(f"{base.rstrip('/')}{path}", payload, headers, timeout)
        if raw and len(raw) > 44:
            if raw[:4] == b"RIFF":
                return raw
            return pcm16_to_wav_bytes(raw, sample_rate=24000, channels=1)
    return None


def stream_sentence_wavs(
    text: str,
    config_data: Optional[Dict[str, Any]] = None,
    *,
    ack: bool = False,
) -> Iterator[Tuple[str, bytes]]:
    """Yield ``(sentence, wav_bytes)`` as soon as each sentence finishes synthesizing."""
    _pcm, prepare_speech_text, split_speech_sentences = _speech_helpers()
    clean = prepare_speech_text(text)
    for sent in split_speech_sentences(clean):
        wav = synthesize_clone_wav(sent, config_data, ack=ack)
        if wav:
            yield sent, wav


def tts_catalog() -> Dict[str, Any]:
    return {
        "primary": TTS_PRIMARY,
        "alternatives": list(TTS_ALTERNATIVES),
        "ack": list(TTS_ACK_MODELS),
    }
