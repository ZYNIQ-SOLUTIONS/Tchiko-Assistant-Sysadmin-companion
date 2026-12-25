"""Tchiko RC home-screen manifest, icons, and install shell."""

from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from html.parser import HTMLParser
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RC_ROOT = PROJECT_ROOT / "rc"
REQUIRED_PNG_ICONS = (
    ("192x192", "any"),
    ("512x512", "any"),
    ("192x192", "maskable"),
    ("512x512", "maskable"),
)


class _AppleTouchIconParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "link":
            return
        attr = {key: value or "" for key, value in attrs}
        if attr.get("rel") == "apple-touch-icon":
            self.hrefs.append(attr.get("href", ""))


class TestRcHomeScreenAssets(unittest.TestCase):
    def test_manifest_declares_installable_png_icons(self) -> None:
        manifest = json.loads((RC_ROOT / "manifest.webmanifest").read_text(encoding="utf-8"))
        self.assertEqual(manifest["display"], "standalone")
        self.assertEqual(manifest["short_name"], "Tchiko")
        icons = {(item["sizes"], item.get("purpose", "any")): item for item in manifest["icons"]}
        for key in REQUIRED_PNG_ICONS:
            self.assertIn(key, icons)
            item = icons[key]
            self.assertEqual(item.get("type"), "image/png", key)
            path = RC_ROOT / item["src"]
            self.assertTrue(path.is_file(), item["src"])
            self.assertGreater(path.stat().st_size, 400)

    def test_ios_touch_icon_and_install_markup(self) -> None:
        html = (RC_ROOT / "index.html").read_text(encoding="utf-8")
        parser = _AppleTouchIconParser()
        parser.feed(html)
        self.assertEqual(parser.hrefs, ["assets/apple-touch-icon.png"])
        self.assertIn('apple-mobile-web-app-title" content="Tchiko"', html)
        self.assertIn('id="install-card"', html)
        self.assertIn('id="btn-install-app"', html)
        self.assertTrue((RC_ROOT / "assets" / "apple-touch-icon.png").is_file())
        self.assertTrue((RC_ROOT / "sw.js").is_file())

        app_js = (RC_ROOT / "js" / "app.js").read_text(encoding="utf-8")
        self.assertRegex(app_js, r"init\(\)\s*\{[^}]*initHomeScreenInstall\(\);")

        pwa_js = (RC_ROOT / "js" / "pwa.js").read_text(encoding="utf-8")
        self.assertIn("hideInstallCards()", pwa_js)
        self.assertIn("clearDismissed()", pwa_js)
        self.assertIn("isPhoneViewport()", pwa_js)

        sw = (RC_ROOT / "sw.js").read_text(encoding="utf-8")
        self.assertIn('CACHE_PREFIX = "tchiko-rc-shell-"', sw)
        self.assertIn('CACHE_NAME = "tchiko-rc-shell-v2"', sw)
        self.assertIn("key.startsWith(CACHE_PREFIX)", sw)

    @unittest.skipUnless(shutil.which("node"), "node is required to execute the service worker")
    def test_service_worker_bypasses_websocket_and_serves_cache_on_server_error(self) -> None:
        script = r"""
const fs = require('fs');
const vm = require('vm');
const source = fs.readFileSync(process.argv[1], 'utf8');
const listeners = {};
const deleted = [];
const stored = new Map();
const cache = {
  addAll: async () => {},
  put: async (req, res) => { stored.set(req.url, res); },
};
const caches = {
  open: async () => cache,
  keys: async () => ['tchiko-rc-shell-v1', 'other-app-cache', 'tchiko-rc-shell-v2'],
  delete: async (key) => { deleted.push(key); return true; },
  match: async (req) => {
    const url = typeof req === 'string' ? req : req.url;
    return stored.get(url) || null;
  },
};
const self = {
  location: { origin: 'https://rc.example' },
  addEventListener: (type, fn) => { listeners[type] = fn; },
  skipWaiting: async () => {},
  clients: { claim: async () => {} },
};
vm.runInNewContext(source, { self, caches, URL, Response, fetch: async () => { throw new Error('offline'); }, console });

function dispatchFetch(url, mode) {
  let responded = null;
  const req = { method: 'GET', url, mode: mode || 'cors', destination: mode === 'navigate' ? 'document' : '' };
  listeners.fetch({ request: req, respondWith: (value) => { responded = value; } });
  return responded;
}

(async () => {
  const ws = dispatchFetch('https://rc.example/ws');
  if (ws !== null) throw new Error('websocket fetch was intercepted');

  let activateDone = null;
  listeners.activate({ waitUntil: (value) => { activateDone = value; } });
  await activateDone;
  if (deleted.join(',') !== 'tchiko-rc-shell-v1') {
    throw new Error('activate deleted unexpected caches: ' + deleted.join(','));
  }

  stored.set('https://rc.example/css/rc.css', { cached: true, status: 200 });
  global.fetch = undefined;
  const contextFetch = async () => ({ ok: false, status: 503, type: 'basic' });
  vm.runInNewContext(source, {
    self, caches, URL, Response,
    fetch: contextFetch,
    console,
  });
  const failed = dispatchFetch('https://rc.example/css/rc.css');
  const served = await failed;
  if (!served || served.cached !== true) throw new Error('5xx did not fall back to cache');
  console.log('sw-ok');
})().catch((err) => { console.error(err); process.exit(1); });
"""
        result = subprocess.run(
            ["node", "-e", script, str(RC_ROOT / "sw.js")],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        self.assertIn("sw-ok", result.stdout)


if __name__ == "__main__":
    unittest.main()
