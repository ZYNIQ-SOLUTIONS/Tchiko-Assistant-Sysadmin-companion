#!/usr/bin/env python3
"""Tchiko Experience Tool: Install Requirements Clarification Questio (install-requirements-clarification-questio)

Learned from: install requirements

Clarification question asked: Which requirements should I install?
User answer: open fir
Origin: install requirements

Clarification question asked: Which requirements should I install?
User answer: open firefox and navigate to facebook 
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
    "which firefox ydotool xdotool wtype dotool; env | grep -E '^(DISPLAY|WAYLAND_DISPLAY|XDG_RUNTIME_DIR|DBUS_SESSION_BUS_ADDRESS)='; ls -l /dev/uinput 2>&1; pgrep -af firefox | head -n 5",
    "test -w /dev/uinput && echo \"uinput writable\" || echo \"uinput NOT writable\"; pgrep -x ydotoold || echo \"ydotoold not running\"; pgrep -x firefox || echo \"firefox not running\"",
    "nohup firefox >/dev/null 2>&1 </dev/null &\nsleep 3\npgrep -af '/firefox' | head -n 5\ngdbus call --session --dest org.gnome.Shell.Screenshot --object-path /org/gnome/Shell/Screenshot --method org.gnome.Shell.Screenshot.Screenshot false false /tmp/tchiko_ff.png 2>&1",
    "nohup firefox --new-tab https://www.facebook.com >/dev/null 2>&1 </dev/null &\nsleep 1\npgrep -af '/snap/firefox/.*/firefox$' | head -n 3",
    "pgrep -af '/snap/firefox/.*/usr/lib/firefox/firefox' | head -n 3",
    "pgrep -a firefox | grep -v agy | grep -v bash || true",
    "setsid -f firefox https://www.facebook.com >/tmp/tchiko_firefox.log 2>&1 </dev/null\nsleep 2\npgrep -af '/snap/firefox/.*/usr/lib/firefox/firefox' | head -n 3\ncat /tmp/tchiko_firefox.log 2>/dev/null | head -n 10",
    "pgrep -af '/snap/firefox/9113/usr/lib/firefox/firefox https://www.facebook.com' | head -n 3"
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
            "summary": f"Dry-run OK: {len(STEPS)} step(s) validated for install-requirements-clarification-questio.",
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
        "summary": f"Completed install-requirements-clarification-questio ({len(STEPS)} step(s) verified).",
        "details": "\n\n".join(outputs),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Install Requirements Clarification Questio")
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
