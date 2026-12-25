#!/usr/bin/env bash
# Launch openbmb/MiniCPM-o-4_5 (vLLM-Omni STT+TTS) or openbmb/MiniCPM-o-2_6 (vLLM STT) for Tchiko.
# Usage:
#   ./scripts/serve_vllm_minicpm.sh 4.5          # MiniCPM-o-4_5 turn-based STT+TTS on :8099
#   ./scripts/serve_vllm_minicpm.sh 4.5-duplex   # MiniCPM-o-4_5 full-duplex WebSocket on :8099
#   ./scripts/serve_vllm_minicpm.sh 2.6          # MiniCPM-o-2_6 STT+Vision on :8001
#
# Override binaries with VLLM_PY, VLLM_BIN, or VLLM_OMNI_BIN. Defaults resolve from PATH.

set -euo pipefail

MODE="${1:-4.5}"
VLLM_PY="${VLLM_PY:-python3}"
VLLM_BIN="${VLLM_BIN:-vllm}"
VLLM_OMNI_BIN="${VLLM_OMNI_BIN:-vllm-omni}"
HOST="${LIVE_HOST:-127.0.0.1}"

need_bin() {
  local bin="$1"
  if ! command -v "$bin" >/dev/null 2>&1 && [[ ! -x "$bin" ]]; then
    echo "$bin is not installed or not on PATH." >&2
    exit 1
  fi
}

case "$MODE" in
  4.5|4_5|omni)
    PORT="${VLLM_PORT:-8099}"
    CFG_PATH="$("$VLLM_PY" -c 'import vllm_omni, pathlib; p=list(pathlib.Path(vllm_omni.__file__).parent.rglob("minicpmo_4_5.yaml")); print(p[0] if p else "")' 2>/dev/null || true)"
    ARGS=(serve "openbmb/MiniCPM-o-4_5" --omni --trust-remote-code --host "$HOST" --port "$PORT")
    if [[ -n "$CFG_PATH" && -f "$CFG_PATH" ]]; then
      ARGS+=(--deploy-config "$CFG_PATH")
    fi
    echo "[Tchiko] Launching openbmb/MiniCPM-o-4_5 via vLLM-Omni on http://127.0.0.1:${PORT} ..."
    if command -v "$VLLM_OMNI_BIN" >/dev/null 2>&1 || [[ -x "$VLLM_OMNI_BIN" ]]; then
      exec "$VLLM_OMNI_BIN" "${ARGS[@]}"
    fi
    need_bin "$VLLM_BIN"
    exec "$VLLM_BIN" "${ARGS[@]}"
    ;;

  4.5-duplex|duplex)
    PORT="${VLLM_PORT:-8099}"
    CFG_PATH="$("$VLLM_PY" -c 'import vllm_omni, pathlib; p=list(pathlib.Path(vllm_omni.__file__).parent.rglob("minicpmo_4_5_duplex.yaml")); print(p[0] if p else "")' 2>/dev/null || true)"
    ARGS=(serve "openbmb/MiniCPM-o-4_5" --omni --trust-remote-code --host "$HOST" --port "$PORT")
    if [[ -n "$CFG_PATH" && -f "$CFG_PATH" ]]; then
      ARGS+=(--deploy-config "$CFG_PATH")
    fi
    echo "[Tchiko] Launching openbmb/MiniCPM-o-4_5 Full-Duplex via vLLM-Omni on http://127.0.0.1:${PORT} ..."
    if command -v "$VLLM_OMNI_BIN" >/dev/null 2>&1 || [[ -x "$VLLM_OMNI_BIN" ]]; then
      exec "$VLLM_OMNI_BIN" "${ARGS[@]}"
    fi
    need_bin "$VLLM_BIN"
    exec "$VLLM_BIN" "${ARGS[@]}"
    ;;

  2.6|2_6)
    PORT="${VLLM_PORT:-8001}"
    need_bin "$VLLM_BIN"
    echo "[Tchiko] Launching openbmb/MiniCPM-o-2_6 via vLLM on http://127.0.0.1:${PORT} ..."
    exec "$VLLM_BIN" serve "openbmb/MiniCPM-o-2_6" \
      --trust-remote-code \
      --host "$HOST" \
      --port "$PORT"
    ;;

  *)
    echo "Usage: $0 [4.5 | 4.5-duplex | 2.6]" >&2
    exit 2
    ;;
esac
