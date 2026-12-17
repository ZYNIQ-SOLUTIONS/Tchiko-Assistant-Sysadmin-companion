"""Unit & integration tests for Visual Desktop Control (`tchiko/desktop_agent.py`)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tchiko.agent_engine import TchikoAgentEngine
from tchiko.config_manager import ConfigManager
from tchiko.desktop_agent import (
    DesktopInputController,
    DesktopVisionAgent,
    parse_vision_action_json,
)
from tchiko.system_tools import LinuxSystemToolkit


class TestDesktopVisionAgent(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = ConfigManager(config_path=Path(self.tmp.name) / "settings.json")
        self.cfg.set_all_permissions(True)
        self.toolkit = LinuxSystemToolkit(self.cfg, audit_log_path=Path(self.tmp.name) / "audit.jsonl")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_parse_vision_action_json_handles_think_and_fences(self) -> None:
        raw = (
            "<think>I see the search bar at top.</think>\n"
            "```json\n"
            '{"thought": "Click search bar", "narration": "Clicking the search bar.", "action": "click", "x": 450, "y": 80, "done": false}\n'
            "```"
        )
        act = parse_vision_action_json(raw)
        self.assertIsNotNone(act)
        assert act is not None
        self.assertEqual(act["action"], "click")
        self.assertEqual(act["x"], 450)
        self.assertEqual(act["y"], 80)

    def test_uinput_driver_opens_cleanly_when_accessible(self) -> None:
        if not (os.path.exists("/dev/uinput") and os.access("/dev/uinput", os.W_OK)):
            self.skipTest("/dev/uinput not writable in this environment")
        ctrl = DesktopInputController()
        ok, info = ctrl.ensure_ready()
        try:
            self.assertTrue(ok, info)
            self.assertEqual(ctrl.backend, "uinput")
        finally:
            ctrl.close()

    def test_desktop_vision_loop_executes_steps_and_finishes(self) -> None:
        agent = DesktopVisionAgent(self.cfg, self.toolkit)
        fake_ctrl = MagicMock()
        fake_ctrl.ensure_ready.return_value = (True, "mock-uinput")
        fake_ctrl.execute_action.return_value = "Clicked at (960, 540)"

        steps_seen: list[tuple[int, str, str]] = []
        active_states: list[bool] = []
        responses = [
            {"action": "click", "x": 500, "y": 500, "narration": "Clicking the button.", "done": False},
            {"action": "done", "summary": "Opened the settings panel.", "done": True},
        ]

        with (
            patch("tchiko.desktop_agent.DesktopInputController", return_value=fake_ctrl),
            patch.object(agent, "_capture_frame", return_value=b"\x89PNG\r\n\x1a\nfakedata"),
            patch.object(agent, "_query_vision_step", side_effect=responses),
            patch("tchiko.desktop_agent.time.sleep", return_value=None),
        ):
            res = agent.run_goal(
                "open settings panel",
                on_step=lambda i, k, n: steps_seen.append((i, k, n)),
                on_active_change=lambda a, _lbl: active_states.append(a),
            )

        self.assertTrue(res.ok)
        self.assertIn("Opened the settings panel.", res.output)
        self.assertEqual(fake_ctrl.execute_action.call_count, 1)
        self.assertEqual(active_states, [True, False])
        self.assertEqual(len(steps_seen), 2)

    def test_desktop_tag_extraction(self) -> None:
        acts = TchikoAgentEngine._extract_tool_actions('<desktop goal="open Firefox and search Ubuntu" />')
        self.assertEqual(len(acts), 1)
        self.assertEqual(acts[0]["tool"], "desktop")
        self.assertEqual(acts[0]["goal"], "open Firefox and search Ubuntu")


if __name__ == "__main__":
    unittest.main()
