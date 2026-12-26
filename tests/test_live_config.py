"""Tests for live_mode / voice settings alignment."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from tchiko.live_config import (
    apply_voice_enabled,
    direct_execute_enabled,
    is_live_casual_talk,
    should_use_direct_live_fast_path,
    want_live_runtime,
    wants_live_brief_or_followup,
)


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

    def test_direct_execute_enabled_defaults_true_and_respects_opt_out(self) -> None:
        self.assertTrue(direct_execute_enabled({}))
        self.assertTrue(direct_execute_enabled({"live_mode": {}}))
        self.assertFalse(direct_execute_enabled({"live_mode": {"direct_execute": False}}))

    def test_wants_live_brief_or_followup_detection(self) -> None:
        for phrase in (
            "give me a brief",
            "explain why nginx failed",
            "follow up",
            "status update",
            "what happened",
            "tell me more",
            "summarize",
        ):
            self.assertTrue(wants_live_brief_or_followup(phrase), msg=phrase)

        for cmd in (
            "check disk usage",
            "check nginx status",
            "git status",
            "show docker containers",
            "open firefox",
            "",
        ):
            self.assertFalse(wants_live_brief_or_followup(cmd), msg=cmd)

    def test_should_use_direct_live_fast_path_routing(self) -> None:
        cfg = {"live_mode": {"enabled": True, "command_path": "current", "direct_execute": True}}
        with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
            for cmd in (
                "check disk usage",
                "check nginx status",
                "git status",
                "show docker containers",
                "fix my nginx config",
                "clean up",
                "",
            ):
                self.assertTrue(should_use_direct_live_fast_path(cfg, cmd), msg=cmd)

            for brief_req in (
                "give me a brief",
                "explain why nginx failed",
                "follow up",
                "status update",
            ):
                self.assertFalse(should_use_direct_live_fast_path(cfg, brief_req), msg=brief_req)

            for casual in (
                "let's chat",
                "talk to me",
                "how are you today",
                "hi",
                "thanks",
            ):
                self.assertTrue(is_live_casual_talk(casual), msg=casual)
                self.assertFalse(should_use_direct_live_fast_path(cfg, casual), msg=casual)

            self.assertFalse(
                should_use_direct_live_fast_path(
                    {"live_mode": {"direct_execute": False}}, "check disk usage"
                )
            )
            self.assertFalse(
                should_use_direct_live_fast_path(
                    {"live_mode": {"command_path": "noca"}}, "check disk usage"
                )
            )

        with patch("tchiko.noca_live.noca_experiment_enabled", return_value=True):
            self.assertFalse(should_use_direct_live_fast_path(cfg, "check disk usage"))

    def test_brief_or_followup_avoids_filename_false_positives(self) -> None:
        cfg = {"live_mode": {"enabled": True, "command_path": "current", "direct_execute": True}}
        with patch("tchiko.noca_live.noca_experiment_enabled", return_value=False):
            for cmd in (
                "run summary.py",
                "check recap.md",
                "open summary.json",
                "run explain.py",
                "cat elaborate.txt",
            ):
                self.assertFalse(wants_live_brief_or_followup(cmd), msg=cmd)
                self.assertTrue(should_use_direct_live_fast_path(cfg, cmd), msg=cmd)

            for brief in (
                "give me a brief",
                "give me a brief.",
                "summary",
                "summary.",
                "recap",
                "recap please",
            ):
                self.assertTrue(wants_live_brief_or_followup(brief), msg=brief)
                self.assertFalse(should_use_direct_live_fast_path(cfg, brief), msg=brief)


if __name__ == "__main__":
    unittest.main()