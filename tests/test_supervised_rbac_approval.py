"""Supervised RBAC and approval gate tests (AC-007)."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from tchiko.agent_engine import TchikoAgentEngine
from tchiko.config_manager import ConfigManager, supervised_permissions_template
from tchiko.system_tools import LinuxSystemToolkit


class TestSupervisedRbacApproval(unittest.TestCase):
    def test_mutating_slash_command_blocked_without_approval_handler(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                cfg = ConfigManager(Path(tmp) / "settings.json")
                cfg.data["permissions"] = supervised_permissions_template()
                cfg.data["agent"]["workspace_dir"] = tmp
                audit_path = Path(tmp) / "audit.jsonl"
                tk = LinuxSystemToolkit(cfg, audit_log_path=audit_path)
                engine = TchikoAgentEngine(cfg, tk)
                engine.memory["cwd"] = tmp
                marker = Path(tmp) / "blocked-marker"
                tokens: list[str] = []
                completed: list[str] = []

                await engine._execute_command_with_policy(
                    f"touch {marker.name}",
                    lambda _s: None,
                    lambda _a, _b: None,
                    tokens.append,
                    completed.append,
                    lambda _s: None,
                    None,
                )

                self.assertFalse(marker.exists())
                self.assertTrue(any("Blocked" in t for t in tokens))
                self.assertTrue(completed)
                audit_lines = audit_path.read_text(encoding="utf-8").strip().splitlines()
                self.assertGreaterEqual(len(audit_lines), 1)
                entry = json.loads(audit_lines[-1])
                self.assertEqual(entry.get("action"), "bash_blocked")
                self.assertIn("approval", (entry.get("detail") or "").lower())

        asyncio.run(_run())

    def test_read_only_echo_allowed_under_supervised_policy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(Path(tmp) / "settings.json")
            tk = LinuxSystemToolkit(cfg, audit_log_path=Path(tmp) / "audit.jsonl")
            res = tk.run_shell_command("echo supervised-ok", bypass_check=False)
            self.assertTrue(res.ok)
            self.assertIn("supervised-ok", res.output)


if __name__ == "__main__":
    unittest.main()