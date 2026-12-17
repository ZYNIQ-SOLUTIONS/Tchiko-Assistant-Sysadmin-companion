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
    DesktopActionRecorder,
    DesktopInputController,
    DesktopVisionAgent,
    parse_vision_action_json,
    try_instant_desktop_action,
    try_smart_app_or_url_launch,
)
from tchiko.screen_stream import compute_frame_diff
from tchiko.system_tools import LinuxSystemToolkit
from tchiko.ui_grounding import DesktopUITree, UIElement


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
        agent.recorder = DesktopActionRecorder(path=Path(self.tmp.name) / "macros_loop.json")
        fake_ctrl = MagicMock()
        fake_ctrl.backend = "uinput"
        fake_ctrl.ensure_ready.return_value = (True, "mock-uinput")
        fake_ctrl.execute_action.return_value = "Clicked at (960, 540)"
        agent._controller = fake_ctrl
        agent._controller_ready = True

        steps_seen: list[tuple[int, str, str]] = []
        active_states: list[bool] = []
        responses = [
            {"action": "click", "x": 500, "y": 500, "narration": "Clicking the button.", "done": False},
            {"action": "done", "summary": "Opened the settings panel.", "done": True},
        ]

        with (
            patch.object(agent.ui_tree, "snapshot_active_window", return_value=("Settings", [])),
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

    def test_instant_desktop_actions_and_macro_recorder(self) -> None:
        m1 = try_instant_desktop_action("scroll down")
        self.assertIsNotNone(m1)
        assert m1 is not None
        self.assertEqual(m1[1][0]["action"], "scroll")
        self.assertLess(m1[1][0]["scroll_y"], 0)

        m2 = try_instant_desktop_action("type github.com and press enter")
        self.assertIsNotNone(m2)
        assert m2 is not None
        self.assertEqual(m2[1][0]["text"], "github.com")
        self.assertTrue(m2[1][0]["press_enter"])

        m3 = try_instant_desktop_action("close this tab")
        self.assertIsNotNone(m3)
        assert m3 is not None
        self.assertEqual(m3[1][0]["keys"], ["ctrl", "w"])

        rec = DesktopActionRecorder(path=Path(self.tmp.name) / "macros.json")
        rec.record("open settings", [{"action": "click", "x": 100, "y": 200}])
        found = rec.find_match("  Open   Settings ")
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(found["actions"][0]["x"], 100)

    def test_multi_action_burst_execution(self) -> None:
        agent = DesktopVisionAgent(self.cfg, self.toolkit)
        agent.recorder = DesktopActionRecorder(path=Path(self.tmp.name) / "macros2.json")
        fake_ctrl = MagicMock()
        fake_ctrl.backend = "uinput"
        fake_ctrl.ensure_ready.return_value = (True, "mock-uinput")
        fake_ctrl.execute_action.side_effect = ["Clicked", "Typed", "Pressed enter"]
        agent._controller = fake_ctrl
        agent._controller_ready = True

        # Populate AT-SPI tree with 4 elements to verify Tier 2 target_id resolution (0 image tokens!)
        els = [
            UIElement(1, "push button", "Back", 40, 60, 76, 64, 30, 30),
            UIElement(2, "entry", "Search", 450, 60, 864, 64, 400, 34),
            UIElement(3, "push button", "New Tab", 140, 24, 268, 25, 28, 28),
            UIElement(4, "push button", "Menu", 960, 60, 1843, 64, 30, 30),
        ]
        agent.ui_tree._last_elements = els

        burst_reply = {
            "narration": "Clicking search and typing ubuntu.",
            "actions": [
                {"action": "click", "target_id": 2},
                {"action": "type", "text": "ubuntu", "press_enter": True},
            ],
            "done": True,
            "summary": "Searched for Ubuntu.",
        }
        with (
            patch.object(agent.ui_tree, "snapshot_active_window", return_value=("Firefox", els)),
            patch.object(agent.ui_tree, "get_active_window_info", return_value=("firefox", "Mozilla Firefox")),
            patch.object(agent, "_query_vision_step", return_value=burst_reply) as mock_q,
            patch("tchiko.desktop_agent.time.sleep", return_value=None),
        ):
            res = agent.run_goal("search for ubuntu in browser")

        self.assertTrue(res.ok)
        self.assertEqual(fake_ctrl.execute_action.call_count, 2)
        # Verified target_id=2 resolved to exact AT-SPI coordinates (450, 60) with zero image tokens!
        first_act = fake_ctrl.execute_action.call_args_list[0][0][0]
        self.assertEqual((first_act["x"], first_act["y"]), (450, 60))
        self.assertIsNone(mock_q.call_args[0][2])  # jpg_bytes was None (AT-SPI-first!)
        self.assertIsNotNone(agent.recorder.find_match("search for ubuntu in browser"))

    def test_atspi_formatting_and_frame_diff(self) -> None:
        txt = DesktopUITree.format_tree_for_prompt("Firefox", [UIElement(1, "entry", "URL", 500, 60, 960, 65, 400, 30)])
        self.assertIn('[1] entry "URL" (500,60)', txt)
        self.assertEqual(compute_frame_diff(b"same", b"same"), 0.0)

    def test_smart_browser_url_launch_and_terminal_focus_guard(self) -> None:
        # Exact user scenario: "open mozilla and navigate to facebook" -> direct browser launch, 0 misclicks!
        launch = try_smart_app_or_url_launch("open mozilla and navigate to facebook")
        self.assertIsNotNone(launch)
        assert launch is not None
        narr, argv = launch
        self.assertIn("facebook", narr.lower())
        self.assertIn("https://www.facebook.com", argv)

        # Terminal Focus Guard: if Firefox closes and Terminal gets focus, NEVER type facebook.com into Terminal!
        agent = DesktopVisionAgent(self.cfg, self.toolkit)
        agent.recorder = DesktopActionRecorder(path=Path(self.tmp.name) / "lessons.json")
        fake_ctrl = MagicMock()
        fake_ctrl.backend = "uinput"
        fake_ctrl.execute_action.return_value = "Typed"
        agent._controller = fake_ctrl
        agent._controller_ready = True

        with (
            patch.object(agent.ui_tree, "snapshot_active_window", return_value=("Terminal", [])),
            patch.object(agent.ui_tree, "get_active_window_info", return_value=("gnome-terminal", "level-78@ubuntu: ~")),
            patch.object(agent, "_capture_frame", return_value=b"\xff\xd8fake"),
            patch.object(
                agent,
                "_query_vision_step",
                side_effect=[
                    {"actions": [{"action": "type", "text": "facebook.com", "press_enter": True}], "done": False},
                    {"action": "done", "summary": "Aborted typing into terminal.", "done": True},
                ],
            ),
            patch("tchiko.desktop_agent.time.sleep", return_value=None),
        ):
            agent.run_goal("click address bar in browser and type facebook.com", max_steps=2)

        # Typing into terminal was completely blocked AND a lesson was automatically learned!
        self.assertEqual(fake_ctrl.execute_action.call_count, 0)
        lessons = agent.recorder.list_lessons()
        self.assertTrue(any("Terminal" in l for l in lessons))


if __name__ == "__main__":
    unittest.main()
