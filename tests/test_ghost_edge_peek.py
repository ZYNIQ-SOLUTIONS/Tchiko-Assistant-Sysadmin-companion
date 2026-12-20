"""Unit tests for the companion edge auto-hide / wall-peek behaviour."""

from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock

import cairo

from tchiko.config_manager import ConfigManager
from tchiko.svg_ghost_renderer import SvgGhostRenderer


def _opaque_column_bounds(surface: cairo.ImageSurface, alpha_threshold: int = 128) -> tuple[int, int]:
    """Return (min_x, max_x) of columns containing pixels with alpha >= alpha_threshold."""
    surface.flush()
    w = surface.get_width()
    h = surface.get_height()
    stride = surface.get_stride()
    data = surface.get_data()
    min_x, max_x = w, -1
    for y in range(h):
        row_off = y * stride
        for x in range(w):
            # CAIRO_FORMAT_ARGB32 on little-endian stores bytes as B, G, R, A
            a = data[row_off + x * 4 + 3]
            if a >= alpha_threshold:
                if x < min_x:
                    min_x = x
                if x > max_x:
                    max_x = x
    return min_x, max_x


class TestGhostEdgePeekConfigAndRenderer(unittest.TestCase):
    def test_config_defaults_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(config_path=Path(tmp) / "settings.json")
            ghost = cfg.data["ghost_widget"]
            self.assertTrue(ghost["auto_hide_edge"])
            self.assertEqual(ghost["auto_hide_delay"], 15)
            self.assertEqual(cfg.validate_config(), [])

            ghost["auto_hide_delay"] = 1
            errs = cfg.validate_config()
            self.assertTrue(any("auto_hide_delay" in e for e in errs))

            ghost["auto_hide_delay"] = True
            errs = cfg.validate_config()
            self.assertTrue(any("auto_hide_delay" in e for e in errs))

            ghost["auto_hide_delay"] = 30
            self.assertEqual(cfg.validate_config(), [])

    def test_renderer_right_wall_peek_shows_quarter_on_right_and_looks_left(self) -> None:
        r = SvgGhostRenderer()
        r.peek_side = 1
        r.target_peek = 1.0
        for _ in range(40):
            r.step(0.05)

        self.assertEqual(r.peek_progress, 1.0)
        # Peeking from right wall -> eyes look left into the desktop
        self.assertLess(r.look_x, -0.5)
        self.assertNotEqual(r.state, "sleepy")

        w, h = 200, 200
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        cr = cairo.Context(surface)
        r.draw(cr, width=w, height=h)

        min_x, max_x = _opaque_column_bounds(surface, alpha_threshold=128)
        self.assertEqual(max_x, w - 1)
        visible_fraction = (max_x - min_x + 1) / float(w)
        # Roughly a quarter (20% - 35%) of the companion widget remains visible on the right wall
        self.assertGreaterEqual(visible_fraction, 0.18)
        self.assertLessEqual(visible_fraction, 0.35)
        self.assertGreater(min_x, w * 0.65)

    def test_renderer_left_wall_peek_shows_quarter_on_left_and_looks_right(self) -> None:
        r = SvgGhostRenderer()
        r.peek_side = -1
        r.target_peek = 1.0
        for _ in range(40):
            r.step(0.05)

        self.assertEqual(r.peek_progress, 1.0)
        # Peeking from left wall -> eyes look right into the desktop
        self.assertGreater(r.look_x, 0.5)

        w, h = 200, 200
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        cr = cairo.Context(surface)
        r.draw(cr, width=w, height=h)

        min_x, max_x = _opaque_column_bounds(surface, alpha_threshold=128)
        self.assertEqual(min_x, 0)
        visible_fraction = (max_x - min_x + 1) / float(w)
        self.assertGreaterEqual(visible_fraction, 0.18)
        self.assertLessEqual(visible_fraction, 0.35)
        self.assertLess(max_x, w * 0.35)

    def test_renderer_unhide_resets_peek_state(self) -> None:
        r = SvgGhostRenderer()
        r.peek_side = 1
        r.target_peek = 1.0
        for _ in range(40):
            r.step(0.05)
        self.assertEqual(r.peek_progress, 1.0)

        r.target_peek = 0.0
        for _ in range(40):
            r.step(0.05)
        self.assertEqual(r.peek_progress, 0.0)
        self.assertEqual(r.peek_side, 0)


class TestGhostWidgetEdgeStateMachine(unittest.TestCase):
    """Test FloatingGhostWidget edge selection, idle trigger, and wake-up without needing a live WM."""

    def _make_stub_widget(self, anchor_x: int, workarea: tuple[int, int, int, int] = (0, 0, 1920, 1080)):
        import types
        from tchiko.ghost_widget import FloatingGhostWidget

        class _StubWidget:
            pass

        w = _StubWidget()
        for name in (
            "_compute_edge_target",
            "_should_auto_hide",
            "_touch_activity",
            "_hide_to_edge",
            "_unhide_from_edge",
            "_update_input_region",
            "_hide_hover_dock",
            "_on_tick",
            "_should_render_anim_frame",
        ):
            setattr(w, name, types.MethodType(getattr(FloatingGhostWidget, name), w))
        w.config = MagicMock()
        w.config.data = {
            "ghost_widget": {
                "auto_hide_edge": True,
                "auto_hide_delay": 10,
                "animation_speed": 1.0,
            }
        }
        w.renderer = SvgGhostRenderer()
        w._width = 176
        w._height = 176
        w._anchor_x = anchor_x
        w._anchor_y = 200
        w._dragging = False
        w._pet_hovered = False
        w._dock_hovered = False
        w._bubble_hovered = False
        w._voice_active = False
        w._live_vision_active = False
        w._anim_tick = 0
        w._agent_state = "idle"
        w._shake_energy = 0.0
        w._last_activity_ts = time.monotonic()
        w._edge_hidden = False
        w._peek_side = 0
        w._sliding_edge = False
        w._edge_slide_start_x = anchor_x
        w._edge_slide_target_x = anchor_x
        w._edge_slide_progress = 1.0
        w._edge_slide_duration = 0.30
        w._input_region_clipped = False

        w.quick_pill = MagicMock()
        w.quick_pill.get_visible.return_value = False
        w.bubble_eb = MagicMock()
        w.bubble_eb.get_visible.return_value = False
        w.desktop_stop_btn = MagicMock()
        w.desktop_stop_btn.get_visible.return_value = False
        w.hover_dock_eb = MagicMock()
        w.hover_dock_eb.get_visible.return_value = False
        w._dock_hide_timer = None

        w._get_workarea = MagicMock(return_value=workarea)
        w.get_position = MagicMock(return_value=(anchor_x, 200))
        w.get_realized = MagicMock(return_value=False)
        w.move = MagicMock()
        w._render_frame = MagicMock()
        w._reanchor_to_pet = MagicMock()
        return w

    def test_compute_edge_target_right_and_left(self) -> None:
        w_right = self._make_stub_widget(anchor_x=1500)
        self.assertEqual(w_right._compute_edge_target(), (1, 1920 - 176))

        w_left = self._make_stub_widget(anchor_x=120)
        self.assertEqual(w_left._compute_edge_target(), (-1, 0))

    def test_idle_timeout_hides_and_activity_wakes(self) -> None:
        w = self._make_stub_widget(anchor_x=1500)
        # Simulate 12 seconds of inactivity (> 10s delay)
        w._last_activity_ts = time.monotonic() - 12.0
        w._on_tick()

        self.assertTrue(w._edge_hidden)
        self.assertEqual(w._peek_side, 1)
        self.assertEqual(w.renderer.peek_side, 1)
        self.assertEqual(w.renderer.target_peek, 1.0)
        self.assertEqual(w._edge_slide_target_x, 1920 - 176)

        # User interacts -> wakes up and slides back to anchor_x
        w._touch_activity(wake=True)
        self.assertFalse(w._edge_hidden)
        self.assertEqual(w.renderer.target_peek, 0.0)
        self.assertEqual(w._edge_slide_target_x, 1500)

    def test_auto_hide_suppressed_while_active_or_disabled(self) -> None:
        w = self._make_stub_widget(anchor_x=1500)
        w._pet_hovered = True
        self.assertFalse(w._should_auto_hide())
        w._pet_hovered = False

        w._agent_state = "thinking"
        self.assertFalse(w._should_auto_hide())
        w._agent_state = "idle"

        w.bubble_eb.get_visible.return_value = True
        self.assertFalse(w._should_auto_hide())
        w.bubble_eb.get_visible.return_value = False

        w.config.data["ghost_widget"]["auto_hide_edge"] = False
        self.assertFalse(w._should_auto_hide())

    def test_settled_edge_peek_allows_idle_frame_skip(self) -> None:
        w = self._make_stub_widget(anchor_x=1500)
        w._edge_hidden = True
        w.renderer.peek_side = 1
        w.renderer.peek_progress = 1.0
        w.renderer.target_peek = 1.0
        w._anim_tick = 1
        self.assertFalse(w._should_render_anim_frame())
        w._anim_tick = 0
        self.assertTrue(w._should_render_anim_frame())


if __name__ == "__main__":
    unittest.main()
