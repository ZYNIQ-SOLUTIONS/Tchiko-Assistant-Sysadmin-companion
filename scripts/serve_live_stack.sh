#!/usr/bin/env bash
# Launch the live-mode upgrade servers (vLLM STT, CosyVoice/Kokoro TTS, LFM2.5-VL).
# These commands download large Hugging Face weights and need a local NVIDIA GPU.
# Usage:
#   ./scripts/serve_live_stack.sh stt          # granite-speech on :8002 with prefix caching
#   ./scripts/serve_live_stack.sh stt-parakeet
#   ./scripts/serve_live_stack.sh stt-qwen
#   ./scripts/serve_live_stack.sh stt-voxtral  # /v1/realtime
#   ./scripts/serve_live_stack.sh tts          # Fun-CosyVoice3 on :8003
#   ./scripts/serve_live_stack.sh tts-kokoro
#   ./scripts/serve_live_stack.sh vlm          # LFM2.5-VL-3B (+ optional DSpark drafter)
#   ./scripts/serve_live_stack.sh vlm-qwen     # Qwen2.5-VL-7B fallback
#   ./scripts/serve_live_stack.sh verify       # SmolVLM2
#   ./scripts/serve_live_stack.sh omni         # optional single-model LFM3-Omni-2B

set -euo pipefail

MODE="${1:-stt}"
VLLM_BIN="${VLLM_BIN:-vllm}"
HOST="${LIVE_HOST:-127.0.0.1}"

# vLLM default 0.92 needs ~14.2 GiB free; desktop GPU clients leave ~13.9 GiB.
# LIVE_GPU_MEMORY_UTILIZATION overrides the per-mode default.
gpu_util_flag() {
  local default="${1:?}"
  echo --gpu-memory-utilization "${LIVE_GPU_MEMORY_UTILIZATION:-$default}"
}

need_vllm() {
  if ! command -v "$VLLM_BIN" >/dev/null 2>&1; then
    echo "vLLM is not installed. Install vLLM on a CUDA machine, then re-run." >&2
    exit 1
  fi
}

case "$MODE" in
  stt|granite)
    need_vllm
    PORT="${STT_PORT:-8002}"
    echo "[Tchiko] Serving ibm-granite/granite-speech-5.0-470m-turboctc on :${PORT} (prefix caching on)"
    exec "$VLLM_BIN" serve "ibm-granite/granite-speech-5.0-470m-turboctc" \
      --host "$HOST" --port "$PORT" --enable-prefix-caching --trust-remote-code \
      $(gpu_util_flag 0.25)
    ;;
  stt-parakeet|parakeet)
    need_vllm
    PORT="${STT_PORT:-8002}"
    echo "[Tchiko] Serving nvidia/parakeet-tdt-0.6b-v3 on :${PORT}"
    exec "$VLLM_BIN" serve "nvidia/parakeet-tdt-0.6b-v3" \
      --host "$HOST" --port "$PORT" --enable-prefix-caching --trust-remote-code
    ;;
  stt-qwen|qwen-asr)
    need_vllm
    PORT="${STT_PORT:-8002}"
    exec "$VLLM_BIN" serve "Qwen/Qwen3-ASR-1.7B" \
      --host "$HOST" --port "$PORT" --enable-prefix-caching --trust-remote-code
    ;;
  stt-voxtral|voxtral)
    need_vllm
    PORT="${STT_PORT:-8002}"
    echo "[Tchiko] Voxtral realtime: point Tchiko at /v1/realtime on :${PORT}"
    exec "$VLLM_BIN" serve "mistralai/Voxtral-Mini-4B-Realtime" \
      --host "$HOST" --port "$PORT" --enable-prefix-caching --trust-remote-code
    ;;
  tts|cosyvoice)
    PORT="${TTS_PORT:-8003}"
    SAMPLE="${TCHIKO_VOICE_SAMPLE:-config/voice_sample.wav}"
    echo "[Tchiko] CosyVoice3 expects a 10-30s clone sample at ${SAMPLE}"
    if [[ -x "$(command -v cosyvoice-server || true)" ]]; then
      exec cosyvoice-server --model FunAudioLLM/Fun-CosyVoice3-0.5B-2512 --port "$PORT" --prompt-wav "$SAMPLE"
    fi
    need_vllm
    # Hub root config.json is empty {}; the published transformers checkpoint
    # with model_type lives in CosyVoice-BlankEN/.
    COSY_BLANKEN="$(ls -d "${HOME}/.cache/huggingface/hub/models--FunAudioLLM--Fun-CosyVoice3-0.5B-2512/snapshots/"*/CosyVoice-BlankEN 2>/dev/null | head -1 || true)"
    COSY_MODEL="${COSY_BLANKEN:-FunAudioLLM/Fun-CosyVoice3-0.5B-2512}"
    echo "[Tchiko] TTS model path: ${COSY_MODEL}"
    exec "$VLLM_BIN" serve "$COSY_MODEL" \
      --host "$HOST" --port "$PORT" --trust-remote-code \
      $(gpu_util_flag 0.20)
    ;;
  tts-kokoro|kokoro)
    PORT="${TTS_PORT:-8003}"
    need_vllm
    exec "$VLLM_BIN" serve "hexgrad/Kokoro-82M" --host "$HOST" --port "$PORT" --trust-remote-code
    ;;
  tts-omnivoice)
    need_vllm
    exec "$VLLM_BIN" serve "k2-fsa/OmniVoice" --host "$HOST" --port "${TTS_PORT:-8003}" --trust-remote-code
    ;;
  tts-zonos)
    need_vllm
    exec "$VLLM_BIN" serve "Zyphra/ZONOS3-Mini" --host "$HOST" --port "${TTS_PORT:-8003}" --trust-remote-code
    ;;
  tts-qwen)
    need_vllm
    exec "$VLLM_BIN" serve "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice" --host "$HOST" --port "${TTS_PORT:-8003}" --trust-remote-code
    ;;
  vlm|lfm)
    need_vllm
    PORT="${VLM_PORT:-8004}"
    echo "[Tchiko] LFM2.5-VL-3B on :${PORT}; set desktop_control.vlm_drafter=LFM2.5-VL-DSpark for speculative decoding"
    exec "$VLLM_BIN" serve "LiquidAI/LFM2.5-VL-3B" \
      --host "$HOST" --port "$PORT" --enable-prefix-caching --trust-remote-code \
      $(gpu_util_flag 0.40)
    ;;
  vlm-qwen|qwen-vl)
    need_vllm
    exec "$VLLM_BIN" serve "Qwen/Qwen2.5-VL-7B-Instruct" \
      --host "$HOST" --port "${VLM_PORT:-8004}" --quantization awq --trust-remote-code
    ;;
  verify|smolvlm)
    need_vllm
    exec "$VLLM_BIN" serve "HuggingFaceTB/SmolVLM2-256M-Video-Instruct" \
      --host "$HOST" --port "${VERIFY_PORT:-8005}" --trust-remote-code \
      $(gpu_util_flag 0.15)
    ;;
  omni|single)
    need_vllm
    exec "$VLLM_BIN" serve "LiquidAI/LFM3-Omni-2B" \
      --host "$HOST" --port "${OMNI_PORT:-8001}" --trust-remote-code
    ;;
  *)
    echo "Usage: $0 [stt|stt-parakeet|stt-qwen|stt-voxtral|tts|tts-kokoro|vlm|vlm-qwen|verify|omni]" >&2
    exit 2
    ;;
esac
