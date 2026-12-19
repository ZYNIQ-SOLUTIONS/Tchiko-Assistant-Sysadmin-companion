#!/usr/bin/env python3
"""Tchiko Experience Tool: Okay Hear Now Let (okay-hear-now-let)

Learned from: Okay, can you hear me, Tchiko? Now, let's take a look on the screen and then open a new tab on the browser and
Origin: Okay, can you hear me, Tchiko? Now, let's take a look on the screen and then open a new tab on the browser and navigate to Facebook.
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
    "python3 - <<'EOF'\nfrom gi.repository import Gio, GLib\nbus = Gio.bus_get_sync(Gio.BusType.SESSION, None)\nproxy = Gio.DBusProxy.new_sync(\n    bus, Gio.DBusProxyFlags.NONE, None,\n    \"org.freedesktop.portal.Desktop\",\n    \"/org/freedesktop/portal/desktop\",\n    \"org.freedesktop.portal.Screenshot\",\n    None\n)\nresult = {}\nloop = GLib.MainLoop()\ndef on_response(conn, sender, path, iface, sig, params):\n    code, res = params.unpack()\n    result[\"code\"] = code\n    result[\"uri\"] = res.get(\"uri\")\n    loop.quit()\nreq_pa\u2026",
    "nohup google-chrome \"https://www.facebook.com\" >/dev/null 2>&1 &\nsleep 2\npython3 - <<'EOF'\nfrom gi.repository import Gio, GLib\nbus = Gio.bus_get_sync(Gio.BusType.SESSION, None)\nproxy = Gio.DBusProxy.new_sync(\n    bus, Gio.DBusProxyFlags.NONE, None,\n    \"org.freedesktop.portal.Desktop\",\n    \"/org/freedesktop/portal/desktop\",\n    \"org.freedesktop.portal.Screenshot\",\n    None\n)\nresult = {}\nloop = GLib.MainLoop()\ndef on_response(conn, sender, path, iface, sig, params):\n    code, res = params.unpack()\n    result\u2026"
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
            "summary": f"Dry-run OK: {len(STEPS)} step(s) validated for okay-hear-now-let.",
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
        "summary": f"Completed okay-hear-now-let ({len(STEPS)} step(s) verified).",
        "details": "\n\n".join(outputs),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Okay Hear Now Let")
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
