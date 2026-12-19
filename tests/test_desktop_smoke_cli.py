"""CLI contract for desktop GTK smoke entrypoint (AC-004)."""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestDesktopSmokeCli(unittest.TestCase):
    def test_smoke_desktop_help_lists_flag(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "main.py"), "--help"],
            capture_output=True,
            text=True,
            timeout=30,
            cwd=str(PROJECT_ROOT),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("--smoke-desktop", proc.stdout)


if __name__ == "__main__":
    unittest.main()