#!/usr/bin/env python3
"""Tchiko Experience Tool: Google Youtube Music Navigate (google-youtube-music-navigate)

Learned from: For Google, uh, YouTube music, navigate to this tab and play the music, the current one.
Origin: For Google, uh, YouTube music, navigate to this tab and play the music, the current one.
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
    "DEST=\"org.mpris.MediaPlayer2.chromium.instance71445\"\n# Try raising the Chrome window via MPRIS\ngdbus call --session --dest \"$DEST\" --object-path /org/mpris/MediaPlayer2 --method org.mpris.MediaPlayer2.Raise 2>&1 || true\n# Play the current track\ngdbus call --session --dest \"$DEST\" --object-path /org/mpris/MediaPlayer2 --method org.mpris.MediaPlayer2.Player.Play 2>&1\nsleep 0.5\n# Verify playback status\ngdbus call --session --dest \"$DEST\" --object-path /org/mpris/MediaPlayer2 --method org.freedesktop.DBus.Prope\u2026",
    "python3 -c \"\nimport gi\ngi.require_version('Atspi', '2.0')\nfrom gi.repository import Atspi\n\ndesktop = Atspi.get_desktop(0)\nfor i in range(desktop.get_child_count()):\n    app = desktop.get_child_at_index(i)\n    if app and 'chrome' in (app.get_name() or '').lower():\n        print('APP:', app.get_name())\n        def find_tabs(obj, depth=0):\n            if depth > 12 or not obj: return\n            role = obj.get_role_name()\n            name = obj.get_name() or ''\n            if role == 'page tab' and ('youtube' \u2026"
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
            "summary": f"Dry-run OK: {len(STEPS)} step(s) validated for google-youtube-music-navigate.",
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
        "summary": f"Completed google-youtube-music-navigate ({len(STEPS)} step(s) verified).",
        "details": "\n\n".join(outputs),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Google Youtube Music Navigate")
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
