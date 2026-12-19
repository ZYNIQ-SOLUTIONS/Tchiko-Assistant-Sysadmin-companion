"""Live-mode model catalog and defaults for the Skydive-style upgrade stack.

Ollama ``lfm3-audio:2b`` is retained only as an explicit legacy option. New
installs default to vLLM streaming STT (granite-speech / parakeet) and
CosyVoice3 voice-clone TTS, with the listed alternatives.
"""

from __future__ import annotations

from typing import Dict, List, Sequence, Tuple

# ── STT ──────────────────────────────────────────────────────────────────────
STT_ENGLISH_FASTEST = "ibm-granite/granite-speech-5.0-470m-turboctc"
STT_MULTILINGUAL_FASTEST = "nvidia/parakeet-tdt-0.6b-v3"
STT_STREAMING_ALTERNATIVES: Tuple[str, ...] = (
    "Qwen/Qwen3-ASR-1.7B",
    "mistralai/Voxtral-Mini-4B-Realtime",
)
STT_MODELS: Tuple[str, ...] = (
    STT_ENGLISH_FASTEST,
    STT_MULTILINGUAL_FASTEST,
    *STT_STREAMING_ALTERNATIVES,
)

# ── TTS ──────────────────────────────────────────────────────────────────────
TTS_PRIMARY = "FunAudioLLM/Fun-CosyVoice3-0.5B-2512"
TTS_ALTERNATIVES: Tuple[str, ...] = (
    "k2-fsa/OmniVoice",
    "Zyphra/ZONOS3-Mini",
    "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice",
)
TTS_ACK_MODELS: Tuple[str, ...] = (
    "hexgrad/Kokoro-82M",
    "gradium/phonon-31m-en",
    "gradium/phonon-40m-multilingual",
)
TTS_MODELS: Tuple[str, ...] = (TTS_PRIMARY, *TTS_ALTERNATIVES, *TTS_ACK_MODELS)

# ── Vision / grounding ───────────────────────────────────────────────────────
VLM_PRIMARY = "LiquidAI/LFM2.5-VL-3B"
VLM_DRAFTER = "LFM2.5-VL-DSpark"
VLM_SLOW_FALLBACKS: Tuple[str, ...] = (
    "Qwen/Qwen2.5-VL-3B-Instruct",
    "Qwen/Qwen2.5-VL-7B-Instruct",
)
VLM_VERIFIERS: Tuple[str, ...] = (
    "HuggingFaceTB/SmolVLM2-256M-Video-Instruct",
    "HuggingFaceTB/SmolVLM2-500M-Video-Instruct",
    "vikhyatk/moondream2",
)
SINGLE_MODEL_OPTIONS: Tuple[str, ...] = (
    "LiquidAI/LFM3-Omni-2B",
    "WorldSeek-AI/WorldSeek-Omni-2B-Preview",
)

# Legacy Ollama IDs kept so existing installs can still select them explicitly.
LEGACY_VOICE_MODELS: Tuple[str, ...] = ("lfm3-audio:2b", "lfm3-omni:2b")
LEGACY_VISION_MODELS: Tuple[str, ...] = (
    "lfm3-vl:2b",
    "lfm3-omni:2b",
    "gemma4:e4b",
    "qwen3.8:27b-mtp-q4_K_M",
    "gemma4:26b",
    "llama3.2-vision:11b",
)

VOICE_MODELS: Tuple[str, ...] = STT_MODELS + TTS_MODELS + LEGACY_VOICE_MODELS
VISION_MODELS: Tuple[str, ...] = (
    VLM_PRIMARY,
    *VLM_SLOW_FALLBACKS,
    *VLM_VERIFIERS,
    *SINGLE_MODEL_OPTIONS,
    *LEGACY_VISION_MODELS,
)

DEFAULT_STT_MODEL = STT_ENGLISH_FASTEST
DEFAULT_TTS_MODEL = TTS_PRIMARY
DEFAULT_ACK_TTS_MODEL = "hexgrad/Kokoro-82M"
DEFAULT_VLM_MODEL = VLM_PRIMARY
DEFAULT_VLM_DRAFTER = VLM_DRAFTER
DEFAULT_VLM_FALLBACK = "Qwen/Qwen2.5-VL-7B-Instruct"
DEFAULT_VERIFIER = "HuggingFaceTB/SmolVLM2-256M-Video-Instruct"

# Substrings used when probing a live vLLM / SGLang / llama.cpp model list.
STT_ID_HINTS: Tuple[str, ...] = (
    "granite-speech",
    "parakeet",
    "qwen3-asr",
    "voxtral",
    "whisper",
    "asr",
    "transcri",
)
TTS_ID_HINTS: Tuple[str, ...] = (
    "cosyvoice",
    "omnivoice",
    "zonos",
    "qwen3-tts",
    "kokoro",
    "phonon",
    "tts",
)
VLM_ID_HINTS: Tuple[str, ...] = (
    "lfm2.5-vl",
    "lfm2.5_vl",
    "qwen2.5-vl",
    "qwen2.5_vl",
    "smolvlm",
    "moondream",
    "lfm3-omni",
    "worldseek",
)
REALTIME_ID_HINTS: Tuple[str, ...] = ("voxtral", "realtime", "qwen3-asr")

VLLM_STT_PORT = 8002
VLLM_TTS_PORT = 8003
VLM_PORT = 8004
VERIFIER_PORT = 8005


def pick_first_matching(ids: Sequence[str], hints: Sequence[str]) -> str:
    """Return the first served model id whose lowercase form contains any hint."""
    lowered = [(mid, mid.lower()) for mid in ids if mid]
    for hint in hints:
        h = hint.lower()
        for mid, low in lowered:
            if h in low:
                return mid
    return ""


def catalog_snapshot() -> Dict[str, List[str]]:
    """Return the upgrade-spec model lists for docs, settings, and tests."""
    return {
        "stt": list(STT_MODELS),
        "tts": list(TTS_MODELS),
        "ack_tts": list(TTS_ACK_MODELS),
        "vlm": [VLM_PRIMARY, *VLM_SLOW_FALLBACKS],
        "drafter": [VLM_DRAFTER],
        "verifier": list(VLM_VERIFIERS),
        "single_model": list(SINGLE_MODEL_OPTIONS),
        "legacy_voice": list(LEGACY_VOICE_MODELS),
    }
