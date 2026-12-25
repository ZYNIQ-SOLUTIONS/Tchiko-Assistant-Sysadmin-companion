"""Optional NOCA Live Mode experiment stays off and degrades without a sandbox."""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from tchiko.noca_live import (
    noca_experiment_enabled,
    probe_noca_runtime,
    try_noca_live_command,
)


class TestNocaLiveExperiment(unittest.TestCase):
    def test_flag_defaults_off(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TCHIKO_LIVE_NOCA", None)
            with patch("tchiko.noca_live._settings_command_path", return_value="current"):
                self.assertFalse(noca_experiment_enabled())
                outcome = try_noca_live_command("open firefox")
                self.assertFalse(outcome.handled)
                self.assertIn("off", outcome.reason)

    def test_settings_command_path_enables_noca(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TCHIKO_LIVE_NOCA", None)
            with patch("tchiko.noca_live._settings_command_path", return_value="noca"):
                self.assertTrue(noca_experiment_enabled())

    def test_enabled_without_runtime_falls_back(self) -> None:
        env = {
            "TCHIKO_LIVE_NOCA": "1",
            "TCHIKO_NOCA_BIN": "/tmp/tchiko-missing-noca-bin",
        }
        with patch.dict(os.environ, env, clear=False):
            os.environ.pop("TCHIKO_NOCA_SANDBOX", None)
            self.assertTrue(noca_experiment_enabled())
            probe = probe_noca_runtime()
            self.assertFalse(probe["ready"])
            self.assertTrue(probe["missing"])
            outcome = try_noca_live_command("check disk space")
            self.assertFalse(outcome.handled)
            self.assertTrue(outcome.missing)

    def test_probe_lists_documented_commands_only(self) -> None:
        probe = probe_noca_runtime()
        joined = " ".join(probe["documented_commands"])
        self.assertIn("noca task start", joined)
        self.assertIn("noca version", joined)
        self.assertNotIn("noca speak", joined)
        self.assertEqual(probe["speech"], "NOCA has no STT or TTS API")


if __name__ == "__main__":
    unittest.main()
