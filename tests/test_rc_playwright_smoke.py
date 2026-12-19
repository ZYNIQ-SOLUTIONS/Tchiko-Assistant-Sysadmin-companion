"""Minimal Playwright RC shell smoke (AC-010). Full E2EE pair+chat is covered by tests/rc/e2e_channel.test.mjs."""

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


@unittest.skipUnless(HAS_PLAYWRIGHT, "playwright not installed (pip install playwright && playwright install chromium)")
class TestRcPlaywrightSmoke(unittest.TestCase):
    def test_rc_shell_loads_without_console_errors(self) -> None:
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
            )
            port = service.start()
            errors: list[str] = []
            try:
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(headless=True)
                    page = browser.new_page()
                    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
                    page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle", timeout=30_000)
                    body = page.content()
                    self.assertIn("Tchiko", body)
                    browser.close()
            finally:
                service.stop()

            hard_errors = [e for e in errors if "favicon" not in e.lower()]
            self.assertEqual(hard_errors, [], f"unexpected console errors: {hard_errors}")


if __name__ == "__main__":
    unittest.main()