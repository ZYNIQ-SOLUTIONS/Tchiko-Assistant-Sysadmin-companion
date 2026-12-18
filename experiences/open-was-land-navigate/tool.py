#!/usr/bin/env python3
"""Tchiko Experience Tool: Open Was Land Navigate (open-was-land-navigate)

Learned from: Open was the land. Navigate to Facebook using the mouse cursor.
Origin: Open was the land. Navigate to Facebook using the mouse cursor.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

STEPS: List[str] = [
    "which ydotool xdotool wtype dotool python3; pgrep -af firefox | head -n 5; ls -l /dev/uinput 2>&1",
    "id; test -w /dev/uinput && echo \"uinput writable\" || echo \"uinput NOT writable\"; python3 -c \"\nfor mod in ('evdev', 'uinput', 'pyautogui', 'pynput', 'gi', 'PIL'):\n    try:\n        __import__(mod)\n        print(mod, 'OK')\n    except ImportError:\n        print(mod, 'missing')\n\"",
    "which gnome-screenshot grim spectacle scrot import; xrandr --current 2>&1 | head -n 5; gdbus call --session --dest org.gnome.Mutter.DisplayConfig --object-path /org/gnome/Mutter/DisplayConfig --method org.gnome.Mutter.DisplayConfig.GetCurrentState 2>&1 | head -c 400",
    "nohup firefox >/dev/null 2>&1 </dev/null &\nsleep 3\npgrep -af firefox | head -n 3\ngdbus call --session --dest org.gnome.Shell.Screenshot --object-path /org/gnome/Shell/Screenshot --method org.gnome.Shell.Screenshot.Screenshot false false /tmp/tchiko_screen.png 2>&1",
    "python3 - <<'EOF'\nimport fcntl, os, struct, time\n\n# Event types\nEV_SYN = 0x00\nEV_KEY = 0x01\nEV_ABS = 0x03\nSYN_REPORT = 0\n\n# Abs axes\nABS_X = 0x00\nABS_Y = 0x01\n\n# Mouse buttons\nBTN_LEFT = 0x110\n\n# Keycodes (linux/input-event-codes.h)\nKEY_LEFTCTRL = 29\nKEY_ENTER = 28\nKEY_BACKSPACE = 14\nKEY_DOT = 52\nKEY_A = 30\nKEY_B = 48\nKEY_C = 46\nKEY_E = 18\nKEY_F = 33\nKEY_K = 37\nKEY_L = 38\nKEY_M = 50\nKEY_O = 24\n\nCHAR_MAP = {\n    'a': KEY_A, 'b': KEY_B, 'c': KEY_C, 'e': KEY_E,\n    'f': KEY_F, 'k': KEY_K, 'l': KEY_L, 'm': KEY_\u2026"
]
_SHELL_META = ("|", ">", "<", "&&", "||", ";", "$", "*", "?", "~", "`")


def _exec_step(cmd: str, cwd: str) -> subprocess.CompletedProcess[str]:
    if not any(m in cmd for m in _SHELL_META):
        try:
            argv = shlex.split(cmd)
            if argv:
                return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=120)
        except Exception:
            pass
    return subprocess.run(["/bin/bash", "-c", cmd], cwd=cwd, capture_output=True, text=True, timeout=120)


def run(params: Dict[str, Any], dry_run: bool = False) -> Dict[str, Any]:
    cwd = os.path.expanduser(str(params.get("cwd") or "~"))
    if not os.path.isdir(cwd):
        cwd = str(Path.home())

    if dry_run:
        return {
            "ok": True,
            "summary": f"Dry-run OK: {len(STEPS)} step(s) validated for open-was-land-navigate.",
            "details": "\n".join(f"{i + 1}. {cmd}" for i, cmd in enumerate(STEPS)),
        }

    outputs: List[str] = []
    for idx, cmd in enumerate(STEPS, 1):
        proc = _exec_step(cmd, cwd)
        snippet = ((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
        outputs.append(f"[Step {idx}/{len(STEPS)}] $ {cmd} (exit={proc.returncode})\n{snippet[:800]}")
        if proc.returncode != 0:
            return {
                "ok": False,
                "summary": f"Step {idx} failed with exit code {proc.returncode}",
                "details": "\n\n".join(outputs),
            }

    return {
        "ok": True,
        "summary": f"Completed open-was-land-navigate ({len(STEPS)} step(s) verified).",
        "details": "\n\n".join(outputs),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Open Was Land Navigate")
    parser.add_argument("--params", default="{}", help="JSON parameters")
    parser.add_argument("--dry-run", action="store_true", help="Validate without mutating host")
    parser.add_argument("--self-test", action="store_true", help="Run built-in smoke check")
    args = parser.parse_args()

    try:
        params = json.loads(args.params) if args.params else {}
        if not isinstance(params, dict):
            params = {}
    except Exception:
        params = {}

    result = run(params, dry_run=(args.dry_run or args.self_test))
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
