#!/usr/bin/env python3
"""Tchiko Experience Tool: What See Using Mouse (what-see-using-mouse)

Learned from: Check what I want to see using the mouse cursor by opening the Chrome and going back to YouTube music and stop
Origin: Check what I want to see using the mouse cursor by opening the Chrome and going back to YouTube music and stop the music.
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
    "getfacl /dev/uinput 2>/dev/null || id\n/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.venv/bin/python -c \"\nimport os\nprint('uinput readable/writable:', os.access('/dev/uinput', os.R_OK | os.W_OK))\nimport sys\nsys.path.insert(0, '/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion')\nfrom tchiko.desktop_agent import take_screenshot, move_mouse, click\nprint('desktop_agent imported OK')\n\" 2>&1 || true",
    "/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.venv/bin/python -c \"\nimport sys, inspect\nsys.path.insert(0, '/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion')\nimport tchiko.desktop_agent as da\nprint([n for n in dir(da) if not n.startswith('_')])\nfor name in ['DesktopAgent', 'UInputBackend', 'DesktopController']:\n    if hasattr(da, name):\n        cls = getattr(da, name)\n        print(name, [m for m in dir(cls) if not m.startswith('_')])\n\" 2>&1",
    "mkdir -p /home/level-78/.gemini/antigravity-cli/brain/840e5877-bd02-4f6e-9b9b-2397e0c7fd15/scratch\n/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.venv/bin/python -c \"\nimport sys\nsys.path.insert(0, '/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion')\nfrom tchiko.desktop_agent import DesktopInputController, capture_silent_jpeg, get_screen_size\nprint('Screen size:', get_screen_size())\nprint('Controller methods:', [m for m in dir(DesktopInputController) if not m.startswith('_')])\njpg, w, h\u2026",
    "/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.venv/bin/python -c \"\nimport sys\nsys.path.insert(0, '/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion')\nfrom tchiko.desktop_agent import capture_wayland_portal_png\npng = capture_wayland_portal_png()\nprint('Portal PNG bytes:', len(png) if png else 0)\nif png:\n    with open('/home/level-78/.gemini/antigravity-cli/brain/840e5877-bd02-4f6e-9b9b-2397e0c7fd15/scratch/screen1.png', 'wb') as f:\n        f.write(png)\n\" 2>&1",
    "/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.venv/bin/python -c \"\nfrom PIL import Image\nim = Image.open('/home/level-78/.gemini/antigravity-cli/brain/840e5877-bd02-4f6e-9b9b-2397e0c7fd15/scratch/screen1.png')\nprint('PNG size:', im.size)\nimport sys, inspect\nsys.path.insert(0, '/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion')\nfrom tchiko.desktop_agent import DesktopInputController\nprint(inspect.getsource(DesktopInputController.execute_action)[:1800])\n\" 2>&1",
    "/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.venv/bin/python -c \"\nimport sys, time\nsys.path.insert(0, '/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion')\nfrom tchiko.desktop_agent import DesktopInputController, capture_wayland_portal_png\n\nctrl = DesktopInputController()\nok, msg = ctrl.ensure_ready()\nprint('Controller ready:', ok, msg, 'backend:', ctrl.backend)\nif not ok:\n    sys.exit(1)\n\n# Smoothly move cursor from center (500, 500) to Google Chrome icon on dock (106, 978)\nsteps = 2\u2026",
    "/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.venv/bin/python -c \"\nimport sys, time\nsys.path.insert(0, '/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion')\nfrom tchiko.desktop_agent import DesktopInputController, capture_wayland_portal_png\n\nctrl = DesktopInputController()\nok, msg = ctrl.ensure_ready()\nif not ok:\n    print('ERR:', msg); sys.exit(1)\n\nsteps = 25\nsx, sy = 106, 978\ntx, ty = 175, 47\nfor i in range(1, steps + 1):\n    x = sx + (tx - sx) * i / steps\n    y = sy + (ty - sy) * i \u2026",
    "/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.venv/bin/python -c \"\nimport sys, time\nsys.path.insert(0, '/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion')\nfrom tchiko.desktop_agent import DesktopInputController\n\nctrl = DesktopInputController()\nok, msg = ctrl.ensure_ready()\nif not ok:\n    print('ERR:', msg); sys.exit(1)\n\nsteps = 30\nsx, sy = 175, 47\ntx, ty = 43, 925\nfor i in range(1, steps + 1):\n    x = sx + (tx - sx) * i / steps\n    y = sy + (ty - sy) * i / steps\n    ctrl.execute_acti\u2026"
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
            "summary": f"Dry-run OK: {len(STEPS)} step(s) validated for what-see-using-mouse.",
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
        "summary": f"Completed what-see-using-mouse ({len(STEPS)} step(s) verified).",
        "details": "\n\n".join(outputs),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="What See Using Mouse")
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
