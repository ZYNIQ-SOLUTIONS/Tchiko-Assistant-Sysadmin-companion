"""Tests for Live Mode enhancements: `<tchiko_response>`, red second cursor, and live vision prompt."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tchiko.agent_engine import TchikoAgentEngine
from tchiko.config_manager import ConfigManager
from tchiko.conversation import (
    LIVE_RESPONSE_TAG_INSTRUCTION,
    TchikoResponse,
    TchikoResponseStreamFilter,
    parse_tchiko_response_tag,
    strip_tchiko_response_tags,
)
from tchiko.desktop_agent import DesktopInputController, DesktopVisionAgent, unpack_gdk_pointer_xy
from tchiko.system_tools import LinuxSystemToolkit
from tchiko.virtual_cursor import VirtualRedCursor, _hex_to_rgb


class TestTchikoResponseTag(unittest.TestCase):
    def test_parse_with_tone(self) -> None:
        raw = (
            "### Nginx Status\n"
            "- Active on port 80\n"
            "<tchiko_response tone=\"proud\">All set! Nginx is back up and serving cleanly on port 80.</tchiko_response>"
        )
        resp = parse_tchiko_response_tag(raw)
        self.assertIsNotNone(resp)
        assert resp is not None
        self.assertEqual(resp.tone, "proud")
        self.assertEqual(resp.text, "All set! Nginx is back up and serving cleanly on port 80.")

    def test_parse_ignores_code_fence(self) -> None:
        raw = (
            "Example:\n```xml\n<tchiko_response tone=\"excited\">Not real</tchiko_response>\n```\n"
            "Done."
        )
        self.assertIsNone(parse_tchiko_response_tag(raw))

    def test_parse_unknown_tone_defaults_to_warm(self) -> None:
        raw = '<tchiko_response tone="robotic-alien">Hey, that worked!</tchiko_response>'
        resp = parse_tchiko_response_tag(raw)
        self.assertIsNotNone(resp)
        assert resp is not None
        self.assertEqual(resp.tone, "warm")
        self.assertEqual(resp.text, "Hey, that worked!")

    def test_strip_removes_tag_outside_fence(self) -> None:
        raw = (
            "Full details here.\n\n"
            "```xml\n<tchiko_response>keep inside code</tchiko_response>\n```\n\n"
            "<tchiko_response tone=\"brief\">Done cleanly.</tchiko_response>"
        )
        cleaned = strip_tchiko_response_tags(raw)
        self.assertIn("Full details here.", cleaned)
        self.assertIn("<tchiko_response>keep inside code</tchiko_response>", cleaned)
        self.assertNotIn("Done cleanly.", cleaned)

    def test_stream_filter_split_chunks(self) -> None:
        captured: list[TchikoResponse] = []
        flt = TchikoResponseStreamFilter(on_response=captured.append)
        chunks = [
            "Here is the detailed ",
            "answer.\n<tch",
            "iko_response tone='calm'>",
            "All good, I fixed the config ",
            "and restarted it.</tchiko_",
            "response>\n",
        ]
        visible = "".join(flt.feed(c) for c in chunks) + flt.flush()
        self.assertEqual(visible.strip(), "Here is the detailed answer.")
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0].tone, "calm")
        self.assertEqual(captured[0].text, "All good, I fixed the config and restarted it.")

    def test_stream_filter_salvages_unclosed_tag_on_flush(self) -> None:
        captured: list[TchikoResponse] = []
        flt = TchikoResponseStreamFilter(on_response=captured.append)
        visible = flt.feed("Details.<tchiko_response tone=\"focused\">Checking logs now") + flt.flush()
        self.assertEqual(visible, "Details.")
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0].tone, "focused")
        self.assertEqual(captured[0].text, "Checking logs now")


class TestVirtualRedCursorAndConfig(unittest.TestCase):
    def test_hex_to_rgb(self) -> None:
        r, g, b = _hex_to_rgb("#ff0000")
        self.assertAlmostEqual(r, 1.0)
        self.assertAlmostEqual(g, 0.0)
        self.assertAlmostEqual(b, 0.0)
        self.assertEqual(_hex_to_rgb("zzz"), (1.0, 0.18, 0.24))

    def test_virtual_cursor_safe_when_disabled_or_headless(self) -> None:
        cur = VirtualRedCursor(is_enabled=lambda: False)
        # Should never raise
        cur.handle_cursor_event("click", 0.5, 0.5, "test")
        cur.handle_cursor_event("hide", 0.5, 0.5, "")
        cur.destroy()

    def test_controller_emits_cursor_events(self) -> None:
        events: list[tuple[str, float, float]] = []
        ctrl = DesktopInputController(on_cursor_event=lambda ev, x, y, _d: events.append((ev, x, y)))
        ctrl.backend = "none"
        ctrl.execute_action({"action": "click", "x": 500, "y": 250})
        ctrl.execute_action({"action": "right_click", "x": 100, "y": 900})
        ctrl.execute_action({"action": "drag", "x": 100, "y": 100, "x2": 750, "y2": 800})
        self.assertEqual(events[0], ("click", 0.5, 0.25))
        self.assertEqual(events[1], ("right_click", 0.1, 0.9))
        self.assertEqual(events[2], ("drag", 0.75, 0.8))

    def test_unpack_gdk_pointer_xy_handles_gtk3_and_xy_tuples(self) -> None:
        self.assertEqual(unpack_gdk_pointer_xy((object(), 192, 108)), (192.0, 108.0))
        self.assertEqual(unpack_gdk_pointer_xy((960.0, 540.0)), (960.0, 540.0))
        self.assertEqual(unpack_gdk_pointer_xy((None, 10, 20, 0)), (10.0, 20.0))
        self.assertIsNone(unpack_gdk_pointer_xy(None))
        self.assertIsNone(unpack_gdk_pointer_xy((1,)))

    def test_preserve_system_pointer_restores_after_click(self) -> None:
        restored: list[tuple[float, float]] = []
        ctrl = DesktopInputController()
        ctrl.backend = "none"
        ctrl.preserve_system_pointer = True
        ctrl._query_pointer_norm = lambda: (0.12, 0.34)  # type: ignore[method-assign]
        ctrl._restore_pointer_silent = lambda x, y: restored.append((x, y))  # type: ignore[method-assign]
        ctrl.execute_action({"action": "click", "x": 500, "y": 250})
        self.assertEqual(restored, [(0.12, 0.34)])

    def test_worker_pointer_query_asks_the_main_thread(self) -> None:
        import threading

        ctrl = DesktopInputController()
        calls = {"direct": 0, "main": 0}

        def _direct() -> tuple[float, float]:
            calls["direct"] += 1
            return (40.0, 20.0)

        def _on_main() -> tuple[float, float]:
            calls["main"] += 1
            return (40.0, 20.0)

        ctrl._read_gdk_pointer_xy = _direct  # type: ignore[method-assign]
        ctrl._read_gdk_pointer_xy_on_main = _on_main  # type: ignore[method-assign]

        self.assertIsNotNone(ctrl._query_pointer_norm())
        self.assertEqual(calls, {"direct": 1, "main": 0})

        result: list[tuple[float, float] | None] = []

        def _worker() -> None:
            result.append(ctrl._query_pointer_norm())

        worker = threading.Thread(target=_worker, name="pointer-worker")
        worker.start()
        worker.join(2)
        self.assertEqual(calls, {"direct": 1, "main": 1})
        self.assertIsNotNone(result[0])

    def test_preserve_off_does_not_restore(self) -> None:
        restored: list[tuple[float, float]] = []
        ctrl = DesktopInputController()
        ctrl.backend = "none"
        ctrl.preserve_system_pointer = False
        ctrl._query_pointer_norm = lambda: (0.12, 0.34)  # type: ignore[method-assign]
        ctrl._restore_pointer_silent = lambda x, y: restored.append((x, y))  # type: ignore[method-assign]
        ctrl.execute_action({"action": "click", "x": 500, "y": 250})
        self.assertEqual(restored, [])

    def test_defaults_and_live_mode_prompt_injection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(Path(tmp) / "settings.json")
            self.assertIn("show_virtual_cursor", cfg.data["desktop_control"])
            self.assertFalse(cfg.data["desktop_control"]["show_virtual_cursor"])
            self.assertEqual(cfg.data["desktop_control"]["virtual_cursor_color"], "#ff2d3d")
            self.assertTrue(cfg.data["voice"]["prefer_tchiko_response_tag"])

            toolkit = LinuxSystemToolkit(cfg)
            engine = TchikoAgentEngine(cfg, toolkit)
            brief_off = engine._build_context_brief(include_history=False)
            self.assertNotIn(LIVE_RESPONSE_TAG_INSTRUCTION, brief_off)

            cfg.data["live_mode"]["enabled"] = True
            brief_on = engine._build_context_brief(include_history=False)
            self.assertIn("<tchiko_response", brief_on)

    def test_desktop_agent_set_cursor_callback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(Path(tmp) / "settings.json")
            toolkit = LinuxSystemToolkit(cfg)
            agent = DesktopVisionAgent(cfg, toolkit)
            seen: list[str] = []
            agent.set_cursor_callback(lambda ev, _x, _y, _d: seen.append(ev))
            agent._controller._emit_cursor("show", 0.5, 0.5, "")
            self.assertEqual(seen, ["show"])


if __name__ == "__main__":
    unittest.main()
