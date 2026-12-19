"""Canonical landing site checks (AC-013)."""

from __future__ import annotations

import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestLandingCanonical(unittest.TestCase):
    def test_landing_assets_exist(self) -> None:
        landing = PROJECT_ROOT / "landing" / "index.html"
        logo = PROJECT_ROOT / "landing" / "assets" / "tchiko-logo.svg"
        self.assertTrue(landing.is_file())
        self.assertTrue(logo.is_file())

    def test_root_index_redirects_to_landing(self) -> None:
        root = (PROJECT_ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn("landing/index.html", root)
        self.assertLess(len(root), 800, "root index.html should be a redirect stub, not a duplicate site")


if __name__ == "__main__":
    unittest.main()