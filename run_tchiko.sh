#!/usr/bin/env bash
# =============================================================================
# Launch Tchiko Assistant (Single Entrypoint with Managed .venv & Pre-Run Check)
#
# First run:  Creates .venv (--system-site-packages for Ubuntu GTK3/AT-SPI/Gst)
#             and installs requirements.txt.
# Next runs:  Fast-checks .venv, requirements.txt hash, and core imports,
#             syncing automatically if requirements changed, then launches Tchiko.
#
# Usage:
#   ./run_tchiko.sh                  # Check/sync .venv & launch Tchiko UI
#   ./run_tchiko.sh --mcp [args...]  # Check/sync .venv & start Direct Host MCP server
#   ./run_tchiko.sh --check          # Check/sync .venv & environment only (no launch)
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
elif ! "$VENV_PYTHON" -c "import fastmcp, mss, screenenv, PIL, cryptography" >/dev/null 2>&1; then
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

# ── 4. Dispatch mode (--check, --mcp, or default Tchiko Desktop UI) ─────────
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
# Force GDK x11 backend fallback if needed so window positioning & always-on-top work across Ubuntu Wayland/X11
export GDK_BACKEND="${GDK_BACKEND:-x11,wayland}"

exec "$VENV_PYTHON" "$SCRIPT_DIR/main.py" "$@"
