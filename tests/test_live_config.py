"""Tests for live_mode / voice settings alignment."""

from __future__ import annotations

import unittest

from tchiko.live_config import apply_voice_enabled, want_live_runtime


class TestLiveConfig(unittest.TestCase):
    def test_want_live_runtime_or_of_flags(self) -> None:
        data = {"live_mode": {"enabled": True}, "voice": {"enabled": False}}
        self.assertTrue(want_live_runtime(data))
        data = {"live_mode": {"enabled": False}, "voice": {"enabled": True}}
        self.assertTrue(want_live_runtime(data))
        data = {"live_mode": {"enabled": False}, "voice": {"enabled": False}}
        self.assertFalse(want_live_runtime(data))

    def test_voice_off_clears_live_mode(self) -> None:
        data = {"live_mode": {"enabled": True}, "voice": {"enabled": True}}
        apply_voice_enabled(data, False)
        self.assertFalse(data["voice"]["enabled"])
        self.assertFalse(data["live_mode"]["enabled"])
        self.assertFalse(want_live_runtime(data))

    def test_voice_on_sets_live_mode(self) -> None:
        data = {"live_mode": {"enabled": False}, "voice": {"enabled": False}}
        apply_voice_enabled(data, True)
        self.assertTrue(data["voice"]["enabled"])
        self.assertTrue(data["live_mode"]["enabled"])
        self.assertTrue(want_live_runtime(data))


if __name__ == "__main__":
    unittest.main()