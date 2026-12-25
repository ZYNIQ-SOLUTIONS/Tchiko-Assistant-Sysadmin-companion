"""Tchiko RC home-screen manifest, icons, and install shell."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RC_ROOT = PROJECT_ROOT / "rc"


class TestRcHomeScreenAssets(unittest.TestCase):
    def test_manifest_declares_installable_png_icons(self) -> None:
        manifest = json.loads((RC_ROOT / "manifest.webmanifest").read_text(encoding="utf-8"))
        self.assertEqual(manifest["display"], "standalone")
        self.assertEqual(manifest["short_name"], "Tchiko")
        icons = {(item["sizes"], item.get("purpose", "any")): item for item in manifest["icons"]}
        self.assertIn(("192x192", "any"), icons)
        self.assertIn(("512x512", "any"), icons)
        self.assertIn(("192x192", "maskable"), icons)
        self.assertIn(("512x512", "maskable"), icons)
        for item in manifest["icons"]:
            if item["type"] != "image/png":
                continue
            path = RC_ROOT / item["src"]
            self.assertTrue(path.is_file(), item["src"])
            self.assertGreater(path.stat().st_size, 400)

    def test_ios_touch_icon_and_install_markup(self) -> None:
        html = (RC_ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn('rel="apple-touch-icon"', html)
        self.assertIn("assets/apple-touch-icon.png", html)
        self.assertIn('apple-mobile-web-app-title" content="Tchiko"', html)
        self.assertIn('id="install-card"', html)
        self.assertIn('id="btn-install-app"', html)
        self.assertTrue((RC_ROOT / "assets" / "apple-touch-icon.png").is_file())
        self.assertTrue((RC_ROOT / "sw.js").is_file())
        app_js = (RC_ROOT / "js" / "app.js").read_text(encoding="utf-8")
        self.assertIn("initHomeScreenInstall", app_js)
        sw = (RC_ROOT / "sw.js").read_text(encoding="utf-8")
        self.assertIn("tchiko-rc-shell-v1", sw)
        self.assertIn('url.pathname === "/ws"', sw)


if __name__ == "__main__":
    unittest.main()
