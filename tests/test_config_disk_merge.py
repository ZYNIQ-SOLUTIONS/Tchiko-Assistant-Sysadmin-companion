"""Tests for external settings.json merge before local saves."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from tchiko.config_manager import ConfigManager


class TestConfigDiskMerge(unittest.TestCase):
    def test_merge_disk_if_externally_modified(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            cfg = ConfigManager(config_path=path)
            cfg.data.setdefault("voice", {})["enabled"] = False
            cfg.save(notify=False)
            time.sleep(0.05)
            on_disk = json.loads(path.read_text(encoding="utf-8"))
            on_disk.setdefault("voice", {})["enabled"] = True
            path.write_text(json.dumps(on_disk, indent=2) + "\n", encoding="utf-8")
            cfg.data.setdefault("voice", {})["enabled"] = False
            self.assertTrue(cfg.merge_disk_if_externally_modified())
            self.assertTrue(cfg.data["voice"]["enabled"])
            self.assertFalse(cfg.merge_disk_if_externally_modified())


if __name__ == "__main__":
    unittest.main()