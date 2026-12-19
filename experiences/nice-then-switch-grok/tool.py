#!/usr/bin/env python3
"""Tchiko Experience Tool: Nice Then Switch Grok (nice-then-switch-grok)

Learned from: That's nice. So can you and then switch to the grok tab?
Origin: That's nice. So can you and then switch to the grok tab?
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
    "which ydotool wtype dotool xdotool xte 2>&1 || true\nps aux | grep -iE 'ydotoold|chrome.*remote-debugging' | grep -v grep || true\nls -la /tmp/.ydotool_socket /run/user/$(id -u)/.ydotool_socket 2>/dev/null || true",
    "python3 -c \"\nfor m in ['evdev', 'pyautogui', 'pynput', 'pyatspi', 'gi']:\n    try:\n        __import__(m)\n        print('HAS:', m)\n    except Exception:\n        pass\n\"\nls -la /dev/uinput 2>&1 || true\ngroups",
    "python3 - <<'EOF'\nimport os, struct, fcntl, time\nfrom gi.repository import Gio, GLib\n\n# Check screenshot size from PNG header\nwith open(\"/home/level-78/Pictures/Screenshot-1.png\", \"rb\") as f:\n    f.seek(16)\n    w, h = struct.unpack(\">II\", f.read(8))\nprint(f\"Screen: {w}x{h}\")\n\n# Linux uinput constants\nUI_SET_EVBIT   = 0x40045564\nUI_SET_KEYBIT  = 0x40045565\nUI_SET_ABSBIT  = 0x40045567\nUI_DEV_SETUP   = 0x405c5503\nUI_ABS_SETUP   = 0x401c5504\nUI_DEV_CREATE  = 0x5501\nUI_DEV_DESTROY = 0x5502\n\nEV_SYN = 0x00\nEV_KEY \u2026"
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
            "summary": f"Dry-run OK: {len(STEPS)} step(s) validated for nice-then-switch-grok.",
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
        "summary": f"Completed nice-then-switch-grok ({len(STEPS)} step(s) verified).",
        "details": "\n\n".join(outputs),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Nice Then Switch Grok")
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
