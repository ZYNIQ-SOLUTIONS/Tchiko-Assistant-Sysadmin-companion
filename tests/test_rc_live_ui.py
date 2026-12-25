"""Tchiko RC Live Mode client wiring and browser smoke."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tchiko.agent_engine import TchikoAgentEngine
from tchiko.config_manager import ConfigManager
from tchiko.remote.service import RemoteControlService
from tchiko.system_tools import LinuxSystemToolkit

try:
    from playwright.sync_api import sync_playwright

    HAS_PLAYWRIGHT = True
except ImportError:
    HAS_PLAYWRIGHT = False

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestRcLiveClientWired(unittest.TestCase):
    def test_app_js_wires_live_mode_protocol(self) -> None:
        src = (PROJECT_ROOT / "rc" / "js" / "app.js").read_text(encoding="utf-8")
        self.assertIn("from './live_audio.js'", src)
        self.assertIn("live_mode_toggle", src)
        self.assertIn("live_voice_utterance", src)
        self.assertIn("live_screen_subscribe", src)
        self.assertIn("'live'", src)
        self.assertIn("settings-panel-", src)
        self.assertIn("'access', 'agent', 'live', 'companion', 'remote'", src)
        self.assertIn("'chat', 'live', 'system', 'brain', 'activity', 'settings'", src)
        html = (PROJECT_ROOT / "rc" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="set-live-command-path"', html)
        self.assertIn('id="set-speech-path"', html)
        self.assertIn("set-live-command-path", src)
        self.assertIn("set-speech-path", src)
        settings_src = (PROJECT_ROOT / "tchiko" / "settings_window.py").read_text(encoding="utf-8")
        self.assertIn("Live Mode command path", settings_src)
        self.assertIn("NVIDIA NOCA (unmatched tasks)", settings_src)
        self.assertIn("Gemini STT and TTS", settings_src)


@unittest.skipUnless(HAS_PLAYWRIGHT, "playwright not installed (pip install playwright && playwright install chromium)")
class TestRcLiveUiSmoke(unittest.TestCase):
    def test_live_tab_and_settings_panel_become_visible(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = ConfigManager(tmp_path / "settings.json")
            cfg.set_all_permissions(True)
            toolkit = LinuxSystemToolkit(cfg)
            engine = TchikoAgentEngine(cfg, toolkit)
            service = RemoteControlService(
                config=cfg,
                toolkit=toolkit,
                engine=engine,
                host="127.0.0.1",
                port=0,
                use_tls=False,
                pair_store_path=tmp_path / "pair.json",
                cert_dir=tmp_path / "certs",
                static_dir=PROJECT_ROOT / "rc",
            )
            port = service.start()
            session = service.new_pairing_session()
            url = f"http://127.0.0.1:{port}/#pair={session.pair_fragment()}"
            errors: list[str] = []
            try:
                with sync_playwright() as pw:
                    try:
                        browser = pw.chromium.launch(headless=True)
                    except Exception:
                        browser = pw.chromium.launch(headless=True, executable_path="/usr/bin/google-chrome")
                    context = browser.new_context(
                        viewport={"width": 390, "height": 844},
                        is_mobile=True,
                        has_touch=True,
                    )
                    page = context.new_page()
                    page.on("pageerror", lambda err: errors.append(str(err)))
                    page.goto(url, wait_until="domcontentloaded", timeout=30_000)
                    page.wait_for_selector("#app-shell:not([hidden])", timeout=15_000)

                    page.locator('.bottom-tabbar button[data-nav="live"]').click()
                    page.wait_for_selector("#view-live:not([hidden])", timeout=5_000)
                    self.assertFalse(page.locator("#view-live").evaluate("el => el.hidden"))
                    self.assertTrue(page.locator("#btn-live-ptt").is_visible())
                    self.assertTrue(page.locator("#btn-live-host-toggle").is_visible())

                    page.locator('.bottom-tabbar button[data-nav="settings"]').click()
                    page.locator('button[data-settings-tab="live"]').click()
                    page.wait_for_selector("#settings-panel-live:not([hidden])", timeout=5_000)
                    self.assertTrue(page.locator("#set-live-enabled").is_visible())
                    context.close()
                    browser.close()
            finally:
                service.stop()

            self.assertEqual(errors, [], f"unexpected page errors: {errors}")


if __name__ == "__main__":
    unittest.main()
