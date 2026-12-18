"""Smoke tests for maintainer `main.py --self-test` entrypoint (AC-002)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tchiko.config_manager import ConfigManager, supervised_permissions_template
from tchiko.experiences import MATURITY_DRAFT, Experience, ExperienceRegistry


class TestMaintainerSelfTest(unittest.TestCase):
    def test_maintainer_catalog_self_check_rejects_enabled_draft(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slug = "draft-enabled"
            exp_dir = root / slug
            exp_dir.mkdir()
            (exp_dir / "tool.py").write_text(
                "#!/usr/bin/env python3\nimport json,sys\n"
                "print(json.dumps({'ok':True,'summary':'ok'})); sys.exit(0)\n",
                encoding="utf-8",
            )
            manifest = Experience.from_manifest_dict(
                {
                    "slug": slug,
                    "title": "Draft",
                    "maturity": MATURITY_DRAFT,
                    "enabled": True,
                    "risk_tier": "SAFE_READONLY",
                },
                script_path=str(exp_dir / "tool.py"),
            )
            (exp_dir / "manifest.json").write_text(
                json.dumps(manifest.to_manifest_dict(), indent=2),
                encoding="utf-8",
            )
            reg = ExperienceRegistry(experiences_dir=root, seed_starters=False)
            errs = reg.maintainer_self_check(run_enabled_tool_smoke=False)
            self.assertTrue(any("enabled=true but maturity=DRAFT" in e for e in errs))

    def test_run_self_test_does_not_escalate_supervised_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "settings.json"
            cfg_path.write_text(
                json.dumps(
                    {
                        "version": "2.0.0",
                        "permissions": supervised_permissions_template(),
                        "agent": {"workspace_dir": str(Path(tmp))},
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            before = json.loads(cfg_path.read_text(encoding="utf-8"))["permissions"]

            fake_pixbuf = mock.MagicMock()
            fake_pixbuf.get_width.return_value = 220
            fake_pixbuf.get_height.return_value = 220
            fake_renderer = mock.MagicMock()
            fake_renderer.render_to_pixbuf.return_value = fake_pixbuf

            with (
                mock.patch("tchiko.config_manager.CONFIG_PATH", cfg_path),
                mock.patch("main.CONFIG_PATH", cfg_path),
                mock.patch("tchiko.svg_ghost_renderer.SvgGhostRenderer", return_value=fake_renderer),
                mock.patch("tchiko.experiences.ExperienceRegistry") as mock_reg_cls,
            ):
                mock_reg_cls.return_value.maintainer_self_check.return_value = []
                mock_reg_cls.return_value.list_experiences.return_value = []

                import main as main_mod

                rc = main_mod.run_self_test()
                self.assertEqual(rc, 0)

            after = json.loads(cfg_path.read_text(encoding="utf-8"))["permissions"]
            self.assertEqual(before.get("approve_all_system_permissions"), after.get("approve_all_system_permissions"))
            self.assertFalse(after.get("approve_all_system_permissions"))


if __name__ == "__main__":
    unittest.main()