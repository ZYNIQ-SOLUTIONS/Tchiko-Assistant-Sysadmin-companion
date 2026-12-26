#!/usr/bin/env bash
# =============================================================================
# Launch Tchiko Assistant (Single Entrypoint with Managed .venv & Pre-Run Check)
#
# First run:  Creates .venv (--system-site-packages for Ubuntu GTK3/AT-SPI/Gst)
#             and installs requirements.txt.
# Next runs:  Fast-checks .venv, requirements.txt hash, and core imports,
#             syncing automatically if requirements changed, then starts local
#             services the live stack can use and launches Tchiko.
#
# Usage:
#   ./run_tchiko.sh                  # Check/sync, start local services, launch UI
#   ./run_tchiko.sh --mcp [args...]  # Check/sync .venv & start Direct Host MCP server
#   ./run_tchiko.sh --check          # Check/sync .venv & environment only (no launch)
#
# Model weights are never downloaded here. Missing live-mode servers are reported
# and Tchiko still starts.
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

VENV_DIR="${TCHIKO_VENV_DIR:-$SCRIPT_DIR/.venv}"
REQ_FILE="$SCRIPT_DIR/requirements.txt"
STAMP_FILE="$VENV_DIR/.requirements.sha256"
SYS_PYTHON="${TCHIKO_PYTHON:-/usr/bin/python3}"
if [ ! -x "$SYS_PYTHON" ]; then
    SYS_PYTHON="$(command -v python3)"
fi

LOG_DIR="$SCRIPT_DIR/logs"
LOG_FILE="${TCHIKO_LOG_FILE:-$LOG_DIR/tchiko.log}"
mkdir -p "$LOG_DIR"

# Stream unbuffered stdout & stderr to both terminal and log file
export PYTHONUNBUFFERED=1
exec > >(tee -a "$LOG_FILE") 2>&1

echo ""
echo "=================================================================="
echo "[$(date -Iseconds)] Tchiko Assistant Launcher (args: $*)"
echo "Log file: $LOG_FILE"
echo "=================================================================="

# ── 1. Ensure Virtual Environment exists (.venv with system-site-packages) ──
VENV_PYTHON="$VENV_DIR/bin/python"
FIRST_RUN=0

if [ ! -x "$VENV_PYTHON" ]; then
    FIRST_RUN=1
    echo "[setup] First run detected — creating virtual environment at $VENV_DIR..."
    if command -v uv >/dev/null 2>&1; then
        uv venv --system-site-packages --python "$SYS_PYTHON" "$VENV_DIR"
    else
        "$SYS_PYTHON" -m venv --system-site-packages "$VENV_DIR"
    fi
fi

# ── 2. Always check requirements hash + critical imports before running ─────
REQ_HASH=""
if [ -f "$REQ_FILE" ]; then
    REQ_HASH="$(sha256sum "$REQ_FILE" | awk '{print $1}')"
fi

SAVED_HASH=""
if [ -f "$STAMP_FILE" ]; then
    SAVED_HASH="$(cat "$STAMP_FILE" 2>/dev/null || true)"
fi

NEED_INSTALL=0
if [ "$FIRST_RUN" -eq 1 ]; then
    NEED_INSTALL=1
elif [ -n "$REQ_HASH" ] && [ "$REQ_HASH" != "$SAVED_HASH" ]; then
    echo "[check] requirements.txt changed — syncing virtual environment..."
    NEED_INSTALL=1
elif ! "$VENV_PYTHON" -c "import fastmcp, mss, screenenv, PIL, cryptography, numpy, onnxruntime, importlib.util; assert importlib.util.find_spec('pyautogui')" >/dev/null 2>&1; then
    echo "[check] Missing Python dependencies in $VENV_DIR — installing requirements.txt..."
    NEED_INSTALL=1
fi

if [ "$NEED_INSTALL" -eq 1 ] && [ -f "$REQ_FILE" ]; then
    echo "[install] Installing Python dependencies from requirements.txt..."
    if command -v uv >/dev/null 2>&1; then
        uv pip install --python "$VENV_PYTHON" -r "$REQ_FILE"
    else
        "$VENV_PYTHON" -m pip install --upgrade pip
        "$VENV_PYTHON" -m pip install -r "$REQ_FILE"
    fi
    if [ -n "$REQ_HASH" ]; then
        printf '%s\n' "$REQ_HASH" > "$STAMP_FILE"
    fi
    echo "[install] Virtual environment is up to date."
else
    echo "[check] Virtual environment OK ($VENV_DIR)."
fi

# ── 3. Quick non-blocking desktop environment health check ──────────────────
SESSION_TYPE="${XDG_SESSION_TYPE:-$( [ -n "${WAYLAND_DISPLAY:-}" ] && echo wayland || echo x11 )}"
if ! "$VENV_PYTHON" -c "import gi; gi.require_version('Gtk', '3.0')" >/dev/null 2>&1; then
    echo "[warn] GTK3 PyGObject (python3-gi) not detected. Install with:"
    echo "       sudo apt install -y python3-gi python3-gi-cairo gir1.2-gtk-3.0"
fi
if [ -w /dev/uinput ]; then
    echo "[check] Desktop input: /dev/uinput ready ($SESSION_TYPE native)."
elif [ "$SESSION_TYPE" = "wayland" ]; then
    if command -v ydotool >/dev/null 2>&1 || command -v wtype >/dev/null 2>&1; then
        echo "[check] Desktop input: Wayland CLI fallback ready."
    else
        echo "[warn] /dev/uinput not writable and ydotool/wtype missing. For Wayland control:"
        echo "       sudo usermod -aG input \"\$USER\"  (or: sudo apt install -y ydotool wtype grim)"
    fi
else
    if command -v xdotool >/dev/null 2>&1; then
        echo "[check] Desktop input: xdotool (X11) ready."
    else
        echo "[warn] /dev/uinput not writable and xdotool missing (sudo apt install -y xdotool scrot)."
    fi
fi

# ── 4. Local services used by live mode (no weight downloads) ───────────────
port_open() {
    local host="$1" port="$2"
    "$VENV_PYTHON" - "$host" "$port" <<'PY' >/dev/null 2>&1
import socket, sys
host, port = sys.argv[1], int(sys.argv[2])
s = socket.socket()
s.settimeout(0.3)
try:
    s.connect((host, port))
except OSError:
    sys.exit(1)
finally:
    s.close()
PY
}

hf_model_cached() {
    local repo="$1"
    local slug="models--${repo/\//--}"
    local root snap
    for root in "${HF_HOME:-}" "${HUGGINGFACE_HUB_CACHE:-}" "$HOME/.cache/huggingface/hub" "$HOME/.cache/huggingface"; do
        [ -n "$root" ] || continue
        for snap in "$root/$slug/snapshots"/* "$root/hub/$slug/snapshots"/*; do
            [ -d "$snap" ] || continue
            if [ -n "$(find -L "$snap" -maxdepth 3 -type f \( -name '*.safetensors' -o -name '*.bin' -o -name '*.gguf' -o -name '*.pt' -o -name '*.onnx' \) -size +10M -print -quit 2>/dev/null)" ]; then
                if [ -f "$snap/config.json" ] \
                    && [ "$(wc -c < "$snap/config.json" | tr -d ' ')" -gt 8 ] \
                    && grep -q -E 'model_type|architectures|model_name' "$snap/config.json"; then
                    return 0
                fi
                # CosyVoice3 ships a 2-byte "{}" config.json plus cosyvoice3.yaml.
                if [ -f "$snap/cosyvoice3.yaml" ] || [ -f "$snap/config.yaml" ] || [ -f "$snap/params.json" ]; then
                    return 0
                fi
            fi
        done
    done
    return 1
}

LAST_BG_PID=""
start_logged() {
    local name="$1"
    shift
    local log="$LOG_DIR/${name}.log"
    echo "[service] Starting $name (log: $log)"
    nohup "$@" >>"$log" 2>&1 &
    LAST_BG_PID=$!
    echo "[service] $name pid $LAST_BG_PID"
}

ensure_local_services() {
    local start_servers="${1:-1}"

    if port_open 127.0.0.1 11434; then
        echo "[check] Ollama is listening on :11434."
    elif command -v ollama >/dev/null 2>&1; then
        if [ "$start_servers" -eq 1 ]; then
            start_logged ollama ollama serve
        else
            echo "[warn] Ollama is installed but not listening on :11434."
        fi
    else
        echo "[warn] Ollama is not installed. Legacy voice and local Ollama models will be unavailable."
    fi

    local sample="${TCHIKO_VOICE_SAMPLE:-$SCRIPT_DIR/config/voice_sample.wav}"
    if [ -f "$sample" ]; then
        echo "[check] Clone voice sample found at $sample."
    else
        echo "[warn] Clone voice sample missing at $sample. Live TTS will skip clone playback until a 10-30s WAV is placed there."
    fi

    if [ -f "$SCRIPT_DIR/models/silero_vad.onnx" ] || [ -f "$HOME/.cache/tchiko/silero_vad.onnx" ] || [ -n "${TCHIKO_SILERO_ONNX:-}" ]; then
        echo "[check] Silero VAD weights found."
    else
        echo "[warn] Silero ONNX weights missing (models/silero_vad.onnx). Live mode will use the energy VAD fallback."
    fi

    if ! command -v vllm >/dev/null 2>&1; then
        echo "[warn] vLLM is not installed. Live STT/TTS/VLM servers were not started."
        return 0
    fi
    if ! command -v nvidia-smi >/dev/null 2>&1; then
        echo "[warn] No NVIDIA GPU detected. Live vLLM servers were not started."
        return 0
    fi

    # Avoid launching several heavyweight Python workers that vLLM will
    # immediately reject on a full GPU. Leave ambiguous devices to vLLM.
    local gpu_free="" gpu_total="" gpu_checked=0
    local prev_vllm_port="" prev_vllm_pid=""

    check_gpu_budget() {
        local label="$1" percent="$2"
        if [[ $gpu_checked == 0 && ${CUDA_VISIBLE_DEVICES-0} == 0 ]]; then
            gpu_checked=1
            local memory
            if memory="$(timeout 1s nvidia-smi --query-gpu=memory.free,memory.total --format=csv,noheader,nounits 2>/dev/null)" &&
                [[ $memory =~ ^([0-9]+),[[:blank:]]*([0-9]+)$ ]]; then
                gpu_free="${BASH_REMATCH[1]}"
                gpu_total="${BASH_REMATCH[2]}"
            fi
        fi
        if [[ -n $gpu_total && $gpu_total -gt 0 ]]; then
            local required=$(( (gpu_total * percent + 99) / 100 ))
            if (( gpu_free < required )); then
                echo "[warn] Skipping $label: $gpu_free MiB of GPU memory available, $required MiB requested."
                return 1
            fi
            gpu_free=$((gpu_free - required))
        fi
        return 0
    }

    wait_for_prev_vllm() {
        [[ -n $prev_vllm_port && $prev_vllm_pid =~ ^[0-9]+$ ]] || return 0
        local waited=0 max_wait="${TCHIKO_VLLM_STAGGER_SECONDS:-60}"
        while (( waited < max_wait )); do
            if port_open 127.0.0.1 "$prev_vllm_port" || ! kill -0 "$prev_vllm_pid" 2>/dev/null; then
                break
            fi
            sleep 1
            waited=$((waited + 1))
        done
    }

    start_vllm_if_cached() {
        local label="$1" port="$2" repo="$3" percent="$4"
        shift 4
        if port_open 127.0.0.1 "$port"; then
            echo "[check] $label already listening on :$port."
            return 0
        fi
        if ! hf_model_cached "$repo"; then
            echo "[warn] $label weights for $repo are not cached. Not downloading. Start is skipped; Tchiko will continue."
            return 0
        fi
        if [ "$start_servers" -ne 1 ]; then
            echo "[check] $label weights cached for $repo; server is not running on :$port."
            return 0
        fi
        if ! check_gpu_budget "$label" "$percent"; then
            return 0
        fi
        wait_for_prev_vllm
        LAST_BG_PID=""
        start_logged "live-${label}" env HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
            vllm serve "$repo" --host 127.0.0.1 --port "$port" --trust-remote-code \
            --gpu-memory-utilization "$(printf '0.%02d' "$percent")" "$@"
        prev_vllm_port="$port"
        prev_vllm_pid="${LAST_BG_PID:-}"
    }

    # Prefer the dedicated granite-stt-server for GraniteSpeech5ForCTC; vLLM
    # V1 rejects its forward signature (missing input_ids).
    if port_open 127.0.0.1 8002; then
        echo "[check] stt already listening on :8002."
    elif ! hf_model_cached "ibm-granite/granite-speech-5.0-470m-turboctc"; then
        echo "[warn] stt weights for ibm-granite/granite-speech-5.0-470m-turboctc are not cached. Not downloading. Start is skipped; Tchiko will continue."
    elif [ "$start_servers" -ne 1 ]; then
        echo "[check] stt weights cached for ibm-granite/granite-speech-5.0-470m-turboctc; server is not running on :8002."
    elif command -v granite-stt-server >/dev/null 2>&1; then
        if check_gpu_budget stt 12; then
            start_logged live-stt env HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
                granite-stt-server --model "ibm-granite/granite-speech-5.0-470m-turboctc" --host 127.0.0.1 --port 8002
        fi
    elif [ "${TCHIKO_ENABLE_VLLM_STT:-0}" -eq 1 ]; then
        start_vllm_if_cached stt 8002 "ibm-granite/granite-speech-5.0-470m-turboctc" 12 --enable-prefix-caching
    else
        echo "[warn] Skipping live-stt: granite-stt-server is not installed and GraniteSpeech5ForCTC is incompatible with vLLM."
    fi

    # Prefer the dedicated cosyvoice-server for CosyVoice3; vLLM rejects its
    # Qwen2ForCausalLM checkpoint layout (missing 'input_embedding').
    if port_open 127.0.0.1 8003; then
        echo "[check] tts already listening on :8003."
    elif ! hf_model_cached "FunAudioLLM/Fun-CosyVoice3-0.5B-2512"; then
        echo "[warn] tts weights for FunAudioLLM/Fun-CosyVoice3-0.5B-2512 are not cached. Not downloading. Start is skipped; Tchiko will continue."
    elif [ "$start_servers" -ne 1 ]; then
        echo "[check] tts weights cached for FunAudioLLM/Fun-CosyVoice3-0.5B-2512; server is not running on :8003."
    elif command -v cosyvoice-server >/dev/null 2>&1; then
        if check_gpu_budget tts 12; then
            local tts_args=(cosyvoice-server --model "FunAudioLLM/Fun-CosyVoice3-0.5B-2512" --host 127.0.0.1 --port 8003)
            if [ -f "$sample" ]; then
                tts_args+=(--prompt-wav "$sample")
            fi
            start_logged live-tts env HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 "${tts_args[@]}"
        fi
    else
        echo "[warn] Skipping live-tts: cosyvoice-server is not installed and vLLM cannot load Fun-CosyVoice3-0.5B-2512."
    fi

    # Right-sized VRAM budgets + --enforce-eager --max-model-len 2048 so
    # LFM2.5-VL-3B (5.83 GiB weights) and SmolVLM2 (0.49 GiB) fit alongside TTS.
    start_vllm_if_cached vlm 8004 "LiquidAI/LFM2.5-VL-3B" 45 --max-model-len 2048 --enforce-eager --enable-prefix-caching
    start_vllm_if_cached verify 8005 "HuggingFaceTB/SmolVLM2-256M-Video-Instruct" 15 --max-model-len 2048 --enforce-eager
}

CHECK_ONLY=0
case "${1:-}" in
    --check|--setup-only) CHECK_ONLY=1 ;;
esac
ensure_local_services "$((1 - CHECK_ONLY))"

# ── 5. Dispatch mode (--check, --mcp, or default Tchiko Desktop UI) ─────────
case "${1:-}" in
    --check|--setup-only)
        echo "[check] Pre-flight check complete. Exiting (--check)."
        exit 0
        ;;
    --mcp)
        shift
        echo "[run] Starting Direct Host Ubuntu Desktop MCP Server..."
        exec "$VENV_PYTHON" -m tchiko.desktop_mcp "$@"
        ;;
esac

export DISPLAY="${DISPLAY:-:0}"
export WAYLAND_DISPLAY="${WAYLAND_DISPLAY:-wayland-0}"
# Prefer native Wayland on Wayland sessions to avoid XWayland/Mutter frame-counter stalls; fall back to X11.
export GDK_BACKEND="${GDK_BACKEND:-wayland,x11}"

exec "$VENV_PYTHON" "$SCRIPT_DIR/main.py" "$@"
