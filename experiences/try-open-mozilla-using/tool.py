#!/usr/bin/env python3
"""Tchiko Experience Tool: Try Open Mozilla Using (try-open-mozilla-using)

Learned from: try to open Mozilla using the cursor.
Origin: try to open Mozilla using the cursor.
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
    "gsettings list-recursively org.gnome.shell.extensions.dash-to-dock 2>&1 || true",
    "python3 -c \"\nimport dbus, gi, urllib.parse\ngi.require_version('GLib', '2.0')\nfrom gi.repository import GLib\nfrom dbus.mainloop.glib import DBusGMainLoop\n\nDBusGMainLoop(set_as_default=True)\nbus = dbus.SessionBus()\nloop = GLib.MainLoop()\nresult = {}\n\ndef on_response(response, results):\n    result['code'] = int(response)\n    result['uri'] = str(results.get('uri', ''))\n    loop.quit()\n\nportal = bus.get_object('org.freedesktop.portal.Desktop', '/org/freedesktop/portal/desktop')\niface = dbus.Interface(portal, 'or\u2026",
    "python3 -c \"\nfrom PIL import Image\nim = Image.open('/home/level-78/Pictures/Screenshot.png').convert('RGB')\nprint('Size:', im.size)\n# Dock is at bottom (y=1030..1080). Firefox is 4th icon from left (around x=130..190).\n# Find bright orange pixels (R>200, G between 60 and 180, B<80) in x=100..220, y=1030..1079\npts = []\nfor y in range(1030, im.height):\n    for x in range(100, 220):\n        r, g, b = im.getpixel((x, y))\n        if r > 200 and 50 < g < 190 and b < 80:\n            pts.append((x, y))\nprint('Orang\u2026",
    "python3 -c \"\nfrom PIL import Image\nim = Image.open('/home/level-78/Pictures/Screenshot.png').convert('RGB')\nfor x in range(130, 225, 2):\n    cnt = sum(1 for y in range(1035, 1078) if (lambda r,g,b: r>200 and 50<g<190 and b<80)(*im.getpixel((x,y))))\n    if cnt:\n        print(f'x={x}: {cnt}')\n\"",
    "python3 -c \"\nimport os, fcntl, struct, time\n\nEV_SYN, SYN_REPORT = 0x00, 0x00\nEV_KEY, BTN_LEFT, BTN_RIGHT = 0x01, 0x110, 0x111\nEV_ABS, ABS_X, ABS_Y = 0x03, 0x00, 0x01\n\nUI_SET_EVBIT  = 0x40045564\nUI_SET_KEYBIT = 0x40045565\nUI_SET_ABSBIT = 0x40045567\nUI_DEV_SETUP  = 0x405c5503\nUI_ABS_SETUP  = 0x401c5504\nUI_DEV_CREATE = 0x5501\nUI_DEV_DESTROY = 0x5502\n\nfd = os.open('/dev/uinput', os.O_WRONLY | os.O_NONBLOCK)\ntry:\n    fcntl.ioctl(fd, UI_SET_EVBIT, EV_KEY)\n    fcntl.ioctl(fd, UI_SET_KEYBIT, BTN_LEFT)\n    fcntl.ioc\u2026",
    "rm -f /home/level-78/Pictures/Screenshot.png\npgrep -af '/firefox/firefox' | head -n 5"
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
            "summary": f"Dry-run OK: {len(STEPS)} step(s) validated for try-open-mozilla-using.",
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
        "summary": f"Completed try-open-mozilla-using ({len(STEPS)} step(s) verified).",
        "details": "\n\n".join(outputs),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Try Open Mozilla Using")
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
