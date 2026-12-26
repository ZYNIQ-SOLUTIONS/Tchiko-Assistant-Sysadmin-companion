"""Central environment configuration for Tchiko Assistant."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, Optional

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent

load_dotenv(PROJECT_ROOT / ".env", override=False)

GDK_BACKEND = os.environ.get("GDK_BACKEND", "x11,wayland")
DISPLAY = os.environ.get("DISPLAY", ":0")

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
TCHIKO_LIVE_GEMINI_SPEECH = os.environ.get("TCHIKO_LIVE_GEMINI_SPEECH", "0")
MODEL_GEMINI_LIVE_DUPLEX = os.environ.get("MODEL_GEMINI_LIVE_DUPLEX", "")
MODEL_GEMINI_LIVE = os.environ.get("MODEL_GEMINI_LIVE", "")
MODEL_GEMINI_TTS = os.environ.get("MODEL_GEMINI_TTS", "")


def set_defaults() -> None:
    """Apply desktop environment defaults when starting the GUI application."""
    os.environ.setdefault("GDK_BACKEND", "x11,wayland")
    os.environ.setdefault("DISPLAY", ":0")
    # Live imports NumPy lazily on a worker. A full OpenBLAS pool spins up
    # during that import even for our tiny audio frames, starving GTK.
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")


def get_env(name: str, default: Optional[str] = None) -> Optional[str]:
    """Read an environment value at call time, preserving runtime overrides."""
    return os.environ.get(name, default)


def set_env(name: str, value: str) -> None:
    """Set an environment value for the current process."""
    os.environ[name] = value


def copy_env() -> Dict[str, str]:
    """Return a snapshot of the current environment for child processes."""
    return os.environ.copy()
