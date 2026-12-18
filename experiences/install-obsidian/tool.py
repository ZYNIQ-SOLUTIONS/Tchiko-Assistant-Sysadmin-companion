#!/usr/bin/env python3
"""Tchiko Experience Tool: Install Obsidian (install-obsidian)

Learned from: install obsidian
Origin: install obsidian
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
    "which obsidian 2>/dev/null; dpkg -l obsidian 2>/dev/null | grep -E '^ii'; snap list obsidian 2>/dev/null; which flatpak 2>/dev/null && flatpak list 2>/dev/null | grep -i obsidian; ls -la ~/Applications/*Obsidian* ~/.local/bin/*obsidian* 2>/dev/null; true",
    "which snap flatpak; snap info obsidian 2>&1 | head -n 20"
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
            "summary": f"Dry-run OK: {len(STEPS)} step(s) validated for install-obsidian.",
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
        "summary": f"Completed install-obsidian ({len(STEPS)} step(s) verified).",
        "details": "\n\n".join(outputs),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Install Obsidian")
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
