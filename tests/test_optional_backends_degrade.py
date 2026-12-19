"""Optional Antigravity SDK and mem0 degrade gracefully (AC-015)."""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestOptionalBackendsDegrade(unittest.TestCase):
    def test_validate_config_without_gi_import_path(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "main.py"), "--validate-config"],
            capture_output=True,
            text=True,
            timeout=60,
            cwd=str(PROJECT_ROOT),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

    def test_engine_status_label_without_sdk_import(self) -> None:
        from tchiko.agent_engine import HAS_ANTIGRAVITY_SDK, TchikoAgentEngine
        from tchiko.config_manager import ConfigManager
        from tchiko.system_tools import LinuxSystemToolkit

        cfg = ConfigManager()
        eng = TchikoAgentEngine(cfg, LinuxSystemToolkit(cfg))
        label = eng.get_engine_status_label()
        if HAS_ANTIGRAVITY_SDK:
            self.assertIn("Antigravity", label)
        else:
            self.assertIn("Autonomous Linux Engine", label)

    def test_chat_sessions_backend_name_without_mem0(self) -> None:
        import tempfile
        from pathlib import Path as P

        from tchiko.chat_sessions import PerSessionMem0Store

        with tempfile.TemporaryDirectory() as tmp:
            store = PerSessionMem0Store(P(tmp) / "sessions.db")
            self.assertIn(store.backend_name, ("local-mem0-sqlite", "mem0ai"))


if __name__ == "__main__":
    unittest.main()