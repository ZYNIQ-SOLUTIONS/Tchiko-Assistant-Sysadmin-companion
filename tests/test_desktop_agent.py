"""Unit & integration tests for Visual Desktop Control (`tchiko/desktop_agent.py`)."""

from __future__ import annotations

import base64
import http.server
import io
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tchiko.agent_engine import TchikoAgentEngine
from tchiko.config_manager import ConfigManager
from tchiko.desktop_agent import (
    DesktopActionRecorder,
    DesktopInputController,
    DesktopVisionAgent,
    detect_display_session,
    parse_vision_action_json,
    try_instant_desktop_action,
    try_smart_app_or_url_launch,
)
from tchiko.desktop_mcp import MCPDesktopClient, build_host_desktop_handlers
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
        self.assertTrue(any("Terminal" in lesson for lesson in lessons))

    def test_session_aware_backend_priority_wayland_vs_x11(self) -> None:
        # Wayland should prefer ydotool -> wtype -> xdotool when /dev/uinput is unavailable
        ctrl_w = DesktopInputController()
        with (
            patch.object(ctrl_w._uinput, "open", return_value=False),
            patch.dict(os.environ, {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"}, clear=False),
            patch("tchiko.desktop_agent.shutil.which", side_effect=lambda cmd: f"/usr/bin/{cmd}" if cmd in ("xdotool", "ydotool", "wtype") else None),
        ):
            self.assertEqual(detect_display_session(), "wayland")
            ok, info = ctrl_w.ensure_ready("auto")
            self.assertTrue(ok)
            self.assertEqual(ctrl_w.backend, "ydotool")
            self.assertIn("Wayland", info)

        # Wayland without ydotool should pick wtype before xdotool
        ctrl_wt = DesktopInputController()
        with (
            patch.object(ctrl_wt._uinput, "open", return_value=False),
            patch.dict(os.environ, {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"}, clear=False),
            patch("tchiko.desktop_agent.shutil.which", side_effect=lambda cmd: f"/usr/bin/{cmd}" if cmd in ("xdotool", "wtype") else None),
        ):
            ok, _ = ctrl_wt.ensure_ready("auto")
            self.assertTrue(ok)
            self.assertEqual(ctrl_wt.backend, "wtype")

        # X11 should prefer xdotool over ydotool when /dev/uinput is unavailable
        ctrl_x = DesktopInputController()
        with (
            patch.object(ctrl_x._uinput, "open", return_value=False),
            patch.dict(os.environ, {"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0", "WAYLAND_DISPLAY": ""}, clear=False),
            patch("tchiko.desktop_agent.shutil.which", side_effect=lambda cmd: f"/usr/bin/{cmd}" if cmd in ("xdotool", "ydotool") else None),
        ):
            self.assertEqual(detect_display_session(), "x11")
            ok, info = ctrl_x.ensure_ready("auto")
            self.assertTrue(ok)
            self.assertEqual(ctrl_x.backend, "xdotool")
            self.assertIn("X11", info)

    def test_ydotool_drag_and_hotkey_and_wtype_actions(self) -> None:
        ctrl = DesktopInputController()
        ctrl.backend = "ydotool"
        with (
            patch("tchiko.desktop_agent.get_screen_size", return_value=(1000, 1000)),
            patch("tchiko.desktop_agent.subprocess.run") as mock_run,
            patch("tchiko.desktop_agent.time.sleep", return_value=None),
        ):
            res_drag = ctrl.execute_action({"action": "drag", "x": 100, "y": 200, "x2": 500, "y2": 600})
            self.assertIn("Dragged to (500, 600)", res_drag)
            cmds = [call[0][0] for call in mock_run.call_args_list]
            self.assertIn(["ydotool", "click", "0x40"], cmds)
            self.assertIn(["ydotool", "click", "0x80"], cmds)

            mock_run.reset_mock()
            res_hk = ctrl.execute_action({"action": "hotkey", "keys": ["ctrl", "c"]})
            self.assertIn("ctrl+c", res_hk)
            self.assertEqual(mock_run.call_args[0][0], ["ydotool", "key", "29:1", "46:1", "46:0", "29:0"])

        ctrl_wt = DesktopInputController()
        ctrl_wt.backend = "wtype"
        with patch("tchiko.desktop_agent.subprocess.run") as mock_run:
            res_t = ctrl_wt.execute_action({"action": "type", "text": "hello", "press_enter": True})
            self.assertIn("wtype", res_t)
            self.assertEqual(mock_run.call_args_list[0][0][0], ["wtype", "--", "hello"])
            self.assertEqual(mock_run.call_args_list[1][0][0], ["wtype", "-k", "Return"])

            mock_run.reset_mock()
            ctrl_wt.execute_action({"action": "hotkey", "keys": ["ctrl", "l"]})
            self.assertEqual(mock_run.call_args[0][0], ["wtype", "-M", "ctrl", "-k", "l", "-m", "ctrl"])

    def test_mcp_screenenv_client_and_vision_agent_integration(self) -> None:
        # Spin up a tiny mock Streamable HTTP MCP server mimicking Hugging Face `screenenv`
        calls_log: list[tuple[str, dict]] = []
        # Create a valid 16x16 JPEG payload for screenshot testing
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (640, 480), color=(40, 120, 200)).save(buf, format="JPEG")
        fake_jpg_b64 = base64.b64encode(buf.getvalue()).decode("ascii")

        class _MockMCPHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                method = body.get("method")
                req_id = body.get("id")
                if method == "notifications/initialized":
                    self.send_response(202)
                    self.end_headers()
                    return
                if method == "initialize":
                    resp = {"jsonrpc": "2.0", "id": req_id, "result": {"protocolVersion": "2025-03-26", "capabilities": {}}}
                    raw = json.dumps(resp).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Mcp-Session-Id", "sess-test-123")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                if method == "tools/list":
                    resp = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "tools": [
                                {"name": "screenshot", "inputSchema": {"type": "object", "properties": {}}},
                                {"name": "left_click", "inputSchema": {"type": "object", "properties": {"x": {}, "y": {}}}},
                                {"name": "write", "inputSchema": {"type": "object", "properties": {"text": {}}}},
                                {"name": "press_key", "inputSchema": {"type": "object", "properties": {"key": {}}}},
                                {"name": "drag_and_drop", "inputSchema": {"type": "object", "properties": {"start_x": {}, "start_y": {}, "end_x": {}, "end_y": {}}}},
                                {"name": "scroll", "inputSchema": {"type": "object", "properties": {"direction": {}, "amount": {}}}},
                            ]
                        },
                    }
                    # Test SSE framing (`text/event-stream`) used by Streamable HTTP MCP servers!
                    raw = f"event: message\ndata: {json.dumps(resp)}\n\n".encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                if method == "tools/call":
                    params = body.get("params") or {}
                    tname = params.get("name")
                    targs = params.get("arguments") or {}
                    calls_log.append((tname, targs))
                    if tname == "screenshot":
                        result = {"content": [{"type": "image", "mimeType": "image/jpeg", "data": fake_jpg_b64}]}
                    else:
                        result = {"content": [{"type": "text", "text": f"executed {tname}"}]}
                    resp = {"jsonrpc": "2.0", "id": req_id, "result": result}
                    raw = json.dumps(resp).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockMCPHandler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            mcp_url = f"http://127.0.0.1:{port}/mcp"
            # 1. Direct MCPDesktopClient test
            client = MCPDesktopClient(server_url=mcp_url)
            ok, info = client.connect()
            self.assertTrue(ok, info)
            self.assertIn("screenshot", client.available_tools)
            jpg = client.capture_jpeg()
            self.assertIsNotNone(jpg)
            self.assertEqual(client._screen_size, (640, 480))

            # 2. Full DesktopVisionAgent run_goal routed to `screenenv` MCP sandbox
            self.cfg.data["desktop_control"]["backend"] = "screenenv"
            self.cfg.data["desktop_control"]["mcp_server_url"] = mcp_url
            agent = DesktopVisionAgent(self.cfg, self.toolkit)
            agent.recorder = DesktopActionRecorder(path=Path(self.tmp.name) / "macros_mcp.json")
            try:
                with (
                    patch.object(
                        agent,
                        "_query_vision_step",
                        return_value={
                            "narration": "Clicking sandbox button and typing.",
                            "actions": [
                                {"action": "click", "x": 500, "y": 500},
                                {"action": "type", "text": "uname -a", "press_enter": True},
                            ],
                            "done": True,
                            "summary": "Ran command in screenenv sandbox.",
                        },
                    ) as mock_q,
                    patch("tchiko.desktop_agent.time.sleep", return_value=None),
                ):
                    res = agent.run_goal("click terminal in sandbox and run uname")
                self.assertTrue(res.ok, res.output)
                self.assertIn("screenenv sandbox", res.output)
                # Verified frame was captured via MCP screenshot tool (not host screen)
                self.assertIsNotNone(mock_q.call_args[0][2])
                called_names = [name for name, _ in calls_log]
                self.assertIn("screenshot", called_names)
                self.assertIn("left_click", called_names)
                self.assertIn("write", called_names)
                self.assertIn("press_key", called_names)
            finally:
                agent.shutdown()
        finally:
            srv.shutdown()
            srv.server_close()

    def test_host_desktop_mcp_handlers_and_atspi_background_invoke(self) -> None:
        bundle = build_host_desktop_handlers()
        ctrl = bundle["controller"]
        ctrl.backend = "xdotool"
        tools = bundle["tools"]
        with (
            patch("tchiko.desktop_agent.get_screen_size", return_value=(1920, 1080)),
            patch("tchiko.desktop_agent.subprocess.run") as mock_run,
        ):
            status = tools["desktop_status"]()
            self.assertEqual(status["input_backend"], "xdotool")
            self.assertEqual(status["screen_width"], 1920)
            click_msg = tools["left_click"](960, 540)
            self.assertIn("click at (960, 540)", click_msg)
            self.assertTrue(mock_run.called)

        # Verify AT-SPI background invoke skips physical mouse click when enabled
        self.cfg.data["desktop_control"]["use_atspi_invoke"] = True
        agent = DesktopVisionAgent(self.cfg, self.toolkit)
        agent.recorder = DesktopActionRecorder(path=Path(self.tmp.name) / "macros_atspi.json")
        fake_ctrl = MagicMock()
        fake_ctrl.backend = "uinput"
        fake_ctrl.is_remote_mcp = False
        fake_ctrl._configured_mode = "auto"
        fake_ctrl._configured_mcp_url = ""
        fake_ctrl.ensure_ready.return_value = (True, "mock-uinput")
        agent._controller = fake_ctrl
        agent._controller_ready = True

        els = [
            UIElement(1, "push button", "Save", 500, 500, 960, 540, 80, 30),
            UIElement(2, "push button", "Cancel", 600, 500, 1152, 540, 80, 30),
            UIElement(3, "entry", "Name", 400, 400, 768, 432, 200, 30),
            UIElement(4, "push button", "Help", 100, 100, 192, 108, 60, 30),
        ]
        agent.ui_tree._last_elements = els
        with (
            patch.object(agent.ui_tree, "snapshot_active_window", return_value=("Editor", els)),
            patch.object(agent.ui_tree, "invoke_element_action", return_value=True) as mock_inv,
            patch.object(
                agent,
                "_query_vision_step",
                return_value={"actions": [{"action": "click", "target_id": 1}], "done": True, "summary": "Saved!"},
            ),
            patch("tchiko.desktop_agent.time.sleep", return_value=None),
        ):
            res = agent.run_goal("click save button")
        self.assertTrue(res.ok)
        mock_inv.assert_called_once_with(1)
        self.assertEqual(fake_ctrl.execute_action.call_count, 0)

    def test_uinput_restore_pointer_silent_skips_xdotool_subprocess(self) -> None:
        ctrl = DesktopInputController()
        ctrl.backend = "uinput"
        moves: list[tuple[float, float, float]] = []
        ctrl._uinput = MagicMock()
        ctrl._uinput.move_norm.side_effect = lambda x, y, duration=0.0: moves.append((x, y, duration))

        with (
            patch("tchiko.desktop_agent.get_desktop_size", return_value=(1920, 1080)),
            patch("tchiko.desktop_agent.subprocess.run", side_effect=AssertionError("xdotool must not run")) as mock_run,
        ):
            ctrl._restore_pointer_silent(0.25, 0.75)

        mock_run.assert_not_called()
        self.assertEqual(moves, [(0.25, 0.75, 0.0)])
        self.assertEqual((ctrl._uinput._cur_x, ctrl._uinput._cur_y), (0.25, 0.75))

    def test_read_gdk_pointer_xy_on_main_short_circuits_without_main_loop(self) -> None:
        ctrl = DesktopInputController()
        fake_ctx = MagicMock()
        fake_ctx.acquire.return_value = True
        fake_display = MagicMock()

        with (
            patch("gi.repository.Gdk.Display.get_default", return_value=fake_display),
            patch("gi.repository.GLib.MainContext.default", return_value=fake_ctx),
            patch("gi.repository.GLib.idle_add", side_effect=AssertionError("idle_add must not leak")),
        ):
            res = ctrl._read_gdk_pointer_xy_on_main()

        self.assertIsNone(res)
        fake_ctx.acquire.assert_called_once()
        fake_ctx.release.assert_called_once()

    def test_screen_and_desktop_size_cache_ttl(self) -> None:
        from tchiko import desktop_agent as da

        prev_screen = (da._CACHED_SCREEN_SIZE, da._CACHED_SCREEN_SIZE_TS)
        prev_desktop = (da._CACHED_DESKTOP_SIZE, da._CACHED_DESKTOP_SIZE_TS)
        try:
            da._CACHED_SCREEN_SIZE = (1280, 720)
            da._CACHED_SCREEN_SIZE_TS = da.time.monotonic()
            da._CACHED_DESKTOP_SIZE = (2560, 1440)
            da._CACHED_DESKTOP_SIZE_TS = da.time.monotonic()
            with patch("tchiko.desktop_agent.subprocess.check_output", side_effect=AssertionError("xrandr must not run")):
                self.assertEqual(da.get_screen_size(), (1280, 720))
                self.assertEqual(da.get_desktop_size(), (2560, 1440))
        finally:
            da._CACHED_SCREEN_SIZE, da._CACHED_SCREEN_SIZE_TS = prev_screen
            da._CACHED_DESKTOP_SIZE, da._CACHED_DESKTOP_SIZE_TS = prev_desktop

    def test_virtual_red_cursor_cancels_timers_on_hide_and_destroy(self) -> None:
        from tchiko.virtual_cursor import VirtualRedCursor

        vc = VirtualRedCursor(is_enabled=lambda: True)
        removed: list[int] = []
        vc._GLib = MagicMock()
        vc._GLib.source_remove.side_effect = lambda tid: removed.append(tid)
        vc._win = MagicMock()
        vc._visible = True
        vc._anim_timer_id = 11
        vc._ripple_timer_id = 22
        vc._reticle_timer_id = 33

        vc._hide_on_main()
        self.assertEqual(removed, [11, 22, 33])
        self.assertIsNone(vc._anim_timer_id)
        self.assertIsNone(vc._ripple_timer_id)
        self.assertIsNone(vc._reticle_timer_id)
        self.assertFalse(vc._visible)

        removed.clear()
        vc._anim_timer_id = 44
        vc._reticle_timer_id = 55
        vc._win = MagicMock()
        vc._schedule = lambda fn, *args: fn(*args)  # type: ignore[method-assign]
        vc.destroy()
        self.assertEqual(removed, [44, 55])
        self.assertIsNone(vc._win)

    def test_virtual_red_cursor_destroyed_guard_prevents_resurrection_and_sync_cleans_on_main_thread(self) -> None:
        from tchiko.virtual_cursor import VirtualRedCursor

        vc = VirtualRedCursor(is_enabled=lambda: True)
        removed: list[int] = []
        vc._GLib = MagicMock()
        vc._GLib.source_remove.side_effect = lambda tid: removed.append(tid)
        fake_win = MagicMock()
        vc._win = fake_win
        vc._area = MagicMock()
        vc._visible = True
        vc._anim_timer_id = 11
        vc._ripple_timer_id = 22
        vc._reticle_timer_id = 33

        # Main-thread destroy() must synchronously cancel timers and destroy _win without waiting for idle_add
        vc.destroy()
        self.assertTrue(vc._destroyed)
        self.assertEqual(removed, [11, 22, 33])
        self.assertIsNone(vc._anim_timer_id)
        self.assertIsNone(vc._ripple_timer_id)
        self.assertIsNone(vc._reticle_timer_id)
        self.assertIsNone(vc._win)
        self.assertIsNone(vc._area)
        self.assertFalse(vc._visible)
        fake_win.destroy.assert_called_once()
        vc._GLib.idle_add.assert_not_called()

        # Late events and main-thread helpers must never resurrect _win or schedule timers after destroy()
        vc.handle_cursor_event("click", 0.2, 0.2, "late")
        vc.handle_cursor_event("reticle", 0.5, 0.5, "late")
        vc._apply_event_on_main("show", 0.5, 0.5, "")
        vc._flash_reticle_on_main(0.5, 0.5)
        self.assertFalse(vc._ensure_gtk_window())
        self.assertIsNone(vc._win)
        self.assertFalse(vc._visible)
        vc._GLib.idle_add.assert_not_called()
        vc._GLib.timeout_add.assert_not_called()


if __name__ == "__main__":
    unittest.main()
