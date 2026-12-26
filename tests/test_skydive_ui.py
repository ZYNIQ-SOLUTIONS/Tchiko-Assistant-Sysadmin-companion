"""Tests for the Skydive & Freefall UI modernization across Desktop GTK3 and RC PWA."""

from __future__ import annotations

import hashlib
import math
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

BOOPFACE_BASELINE_SHA256 = {
    "tchiko/svg_ghost_renderer.py": "fda3fa3a04571d313d44b9fcac3f11a5a4992e9a498d8678d9ab9e44d49d8763",
    "rc/js/boopface.js": "7bdde0297494098076a29c7676a985db7597cb9c7655efff2da69638a226e6d1",
}


class TestBoopFaceIntegrity(unittest.TestCase):
    """BoopFace SVG renderers must remain byte-for-byte untouched."""

    def test_boopface_hashes_unchanged(self) -> None:
        for rel_path, expected in BOOPFACE_BASELINE_SHA256.items():
            full = ROOT / rel_path
            self.assertTrue(full.is_file(), f"Missing protected file: {rel_path}")
            actual = hashlib.sha256(full.read_bytes()).hexdigest()
            self.assertEqual(
                actual,
                expected,
                f"Protected BoopFace file modified: {rel_path} (got {actual}, expected {expected})",
            )


class TestSkydiveDesignTokens(unittest.TestCase):
    def test_semantic_palette_and_hex_borders(self) -> None:
        from tchiko import ui_theme as ui

        self.assertEqual(ui.ACCENT, "#e5484d")
        self.assertEqual(ui.CYAN, "#22d3ee")
        self.assertEqual(ui.VIOLET, "#a78bfa")
        self.assertEqual(ui.SUCCESS, "#34d399")
        self.assertEqual(ui.WARNING, "#f5a524")
        # BORDER / BORDER_STRONG must stay hex because Cairo helpers call _hex_rgb on them.
        self.assertTrue(ui.BORDER.startswith("#") and len(ui.BORDER) == 7)
        self.assertTrue(ui.BORDER_STRONG.startswith("#") and len(ui.BORDER_STRONG) == 7)

        self.assertEqual(ui.state_color("listening"), ui.CYAN)
        self.assertEqual(ui.state_color("hearing"), ui.CYAN)
        self.assertEqual(ui.state_color("thinking"), ui.VIOLET)
        self.assertEqual(ui.state_color("planning"), ui.VIOLET)
        self.assertEqual(ui.state_color("executing"), ui.ACCENT)
        self.assertEqual(ui.state_color("speaking"), ui.ACCENT)
        self.assertEqual(ui.state_color("alert"), ui.WARNING)
        self.assertEqual(ui.state_color("recover"), ui.WARNING)
        self.assertEqual(ui.state_color("error"), ui.WARNING)
        self.assertEqual(ui.state_color("verify"), ui.SUCCESS)
        self.assertEqual(ui.state_color("ready"), ui.SUCCESS)

    def test_gtk_css_parses_cleanly(self) -> None:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk

        from tchiko import ui_theme as ui

        provider = Gtk.CssProvider()
        errors: list[str] = []
        provider.connect("parsing-error", lambda _p, _sec, err: errors.append(err.message))
        provider.load_from_data(ui._CSS.encode("utf-8"))
        self.assertEqual(errors, [], f"GTK CSS parsing errors: {errors}")

    def test_all_desktop_windows_wire_frosted_helper(self) -> None:
        for rel_path in (
            "tchiko/assistant_window.py",
            "tchiko/settings_window.py",
            "tchiko/env_window.py",
            "tchiko/remote/pair_window.py",
        ):
            text = (ROOT / rel_path).read_text(encoding="utf-8")
            self.assertIn("ui.enable_frosted_window(self)", text, f"Missing frosted wiring in {rel_path}")


class TestSkydiveWidgetsAndHUD(unittest.TestCase):
    def test_state_orb_waveform_shimmer_and_ring_gauge(self) -> None:
        from tchiko import ui_theme as ui

        orb = ui.StateOrb(size=16, state="ready")
        self.assertEqual(orb.state, "ready")
        self.assertFalse(orb._is_animated())
        orb.set_state("thinking")
        self.assertEqual(orb.state, "thinking")
        self.assertTrue(orb._is_animated())
        orb.set_state("listening")
        self.assertTrue(orb._is_animated())
        for amber in ("alert", "confirm", "recover", "error"):
            orb.set_state(amber)
            self.assertTrue(orb._is_animated(), f"StateOrb should animate for {amber}")
        orb.set_state("idle")
        self.assertFalse(orb._is_animated())

        import cairo

        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 64, 32)
        cr = cairo.Context(surf)
        wave = ui.BargeInWaveform(width=22, height=13)
        wave.set_mode("idle")
        self.assertFalse(wave._is_active())
        wave._on_draw(wave, cr)  # Must render cleanly without self-intersecting arcs
        wave.set_mode("hearing")
        self.assertTrue(wave._is_active())
        wave.set_level(1.5)
        self.assertEqual(wave._level, 1.0)
        wave._on_draw(wave, cr)
        wave.set_mode("idle")
        self.assertFalse(wave._is_active())

        shimmer = ui.ShimmerLoader(height=2, color_hex=ui.CYAN)
        shimmer.set_color(ui.VIOLET)
        self.assertEqual(shimmer._h, 2)

        gauge = ui.RingGauge(size=64)
        gauge.set_fraction(0.72)
        self.assertIsNotNone(gauge.get_gicon())

    def test_hud_overlay_state_and_spotlight(self) -> None:
        from tchiko.hud_overlay import AmbientEdgeVignette, SpotlightCoachmark

        vig = AmbientEdgeVignette()
        self.assertEqual(vig.state, "idle")
        self.assertEqual(vig.target_alpha, 0.0)
        vig.set_state("listening")
        self.assertEqual(vig.state, "listening")
        self.assertGreater(vig.target_alpha, 0.0)
        vig.set_state("error")
        self.assertGreater(vig.target_alpha, 0.0)
        vig.set_state("controlling")
        self.assertGreaterEqual(vig.target_alpha, 0.45)
        vig.set_state("idle")
        self.assertEqual(vig.target_alpha, 0.0)

        # Verify background-thread destroy() dispatches cleanup via GLib.idle_add
        import threading
        from unittest.mock import MagicMock

        mock_glib = MagicMock()
        vig._GLib = mock_glib
        t = threading.Thread(target=vig.destroy)
        t.start()
        t.join(timeout=2.0)
        self.assertTrue(vig._destroyed)
        self.assertTrue(mock_glib.idle_add.called, "Background destroy() must dispatch via GLib.idle_add")

        # Verify SpotlightCoachmark dim_outside=True dims OUTSIDE the cutout, not inside!
        import cairo
        from unittest.mock import MagicMock as MM

        spot = SpotlightCoachmark()
        spot._cairo = cairo
        spot._area = MM()
        spot._area.get_allocation.return_value = MM(width=200, height=200)
        spot._rect = (0.25, 0.25, 0.50, 0.50)  # Center box: [50..150, 50..150]
        spot._dim_outside = True
        spot._label = ""
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 200, 200)
        spot._on_draw(None, cairo.Context(surf))
        data = surf.get_data()
        # ARGB32 alpha byte (little-endian index 3)
        outer_alpha = data[(10 * 200 + 10) * 4 + 3]
        inner_alpha = data[(100 * 200 + 100) * 4 + 3]
        self.assertGreater(outer_alpha, 40, "Outside region must be dimmed")
        self.assertEqual(inner_alpha, 0, "Inside cutout must stay clear/undimmed")
        spot.show_rect(-0.1, 0.2, 0.3, 0.4, label="Target", state="thinking", dim_outside=True, duration_sec=0.5)
        self.assertIsNotNone(spot._rect)
        assert spot._rect is not None
        self.assertEqual(spot._rect[0], 0.0)
        spot.clear()
        spot.destroy()


class TestBezierGhostCursor(unittest.TestCase):
    def test_cubic_bezier_endpoints_and_curve(self) -> None:
        from tchiko.virtual_cursor import compute_telegraph_controls, cubic_bezier_point

        p0 = (0.1, 0.2)
        p3 = (0.8, 0.6)
        p1, p2 = compute_telegraph_controls(p0[0], p0[1], p3[0], p3[1])

        start = cubic_bezier_point(p0, p1, p2, p3, 0.0)
        end = cubic_bezier_point(p0, p1, p2, p3, 1.0)
        mid = cubic_bezier_point(p0, p1, p2, p3, 0.5)

        self.assertAlmostEqual(start[0], p0[0], places=6)
        self.assertAlmostEqual(start[1], p0[1], places=6)
        self.assertAlmostEqual(end[0], p3[0], places=6)
        self.assertAlmostEqual(end[1], p3[1], places=6)
        # Curved midpoint should deviate slightly from straight chord midpoint.
        straight_mid = ((p0[0] + p3[0]) * 0.5, (p0[1] + p3[1]) * 0.5)
        dev = math.hypot(mid[0] - straight_mid[0], mid[1] - straight_mid[1])
        self.assertGreater(dev, 0.001)

        # Short move should scale arc proportionally (no exaggerated swoop).
        from tchiko.virtual_cursor import VirtualRedCursor

        sp1, _sp2 = compute_telegraph_controls(0.5, 0.5, 0.505, 0.5)
        self.assertLess(abs(sp1[1] - 0.5), 0.002)
        # Outer ripple (max r=25px) must fit cleanly inside window tip margins.
        self.assertGreaterEqual(VirtualRedCursor.TIP_X, 25)
        self.assertGreaterEqual(VirtualRedCursor.TIP_Y, 25)


class TestRcPwaSkydiveContracts(unittest.TestCase):
    def test_rc_css_and_js_tokens_present(self) -> None:
        css = (ROOT / "rc/css/rc.css").read_text(encoding="utf-8")
        for token in (
            "--cyan:",
            "--violet:",
            "--glass-specular:",
            ".skydive-orb",
            ".skydive-shimmer",
            ".skydive-waveform",
            ".activity-chip",
            ".live-tap-ripple",
            "margin-left: 0;",
            "margin-top: 0;",
            "skydive-pulse-diamond",
            ".bottom-tabbar",
            ".live-topbar",
            "backdrop-filter: blur",
            "prefers-reduced-motion: reduce",
        ):
            self.assertIn(token, css, f"Missing {token!r} in rc/css/rc.css")

        ui_js = (ROOT / "rc/js/ui.js").read_text(encoding="utf-8")
        for sym in ("STATE_COLORS", "stateColor", "createStateOrb", "createWaveformBars", "class RingGauge"):
            self.assertIn(sym, ui_js, f"Missing {sym!r} in rc/js/ui.js")

        app_js = (ROOT / "rc/js/app.js").read_text(encoding="utf-8")
        self.assertIn("skydive-orb thinking", app_js)
        self.assertIn("skydive-shimmer", app_js)


if __name__ == "__main__":
    unittest.main()
