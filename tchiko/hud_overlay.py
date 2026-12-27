"""Click-through spatial HUD overlays for Tchiko Desktop (`tchiko/hud_overlay.py`).

Two lightweight, always-on-top, input-transparent Cairo overlays:
- ``AmbientEdgeVignette``: soft animated perimeter glow tinted strictly by semantic state
  (Cyan=listening, Violet=thinking/planning, Crimson=executing/controlling, Amber=alert).
  Fades cleanly to zero alpha and stops its frame timer when idle (zero idle CPU).
- ``SpotlightCoachmark``: bounding-box contour highlight with corner reticle ticks and an
  optional subtle exterior dim for guiding attention to a target UI coordinate.

Both classes are completely thread-safe (marshal to GTK main loop via ``GLib.idle_add``)
and become safe no-ops in headless / non-composited environments.
"""

from __future__ import annotations

import math
import threading
import time
from typing import Any, Callable, Optional, Tuple

from . import ui_theme as ui


def _hex_rgb(hex_color: str) -> Tuple[float, float, float]:
    s = (hex_color or "").strip().lstrip("#")
    if len(s) != 6:
        return (0.65, 0.55, 0.98)
    try:
        return (int(s[0:2], 16) / 255.0, int(s[2:4], 16) / 255.0, int(s[4:6], 16) / 255.0)
    except ValueError:
        return (0.65, 0.55, 0.98)


def _rounded_rect_path(cr: Any, x: float, y: float, w: float, h: float, r: float, *, new_path: bool = True) -> None:
    rad = max(0.0, min(r, w * 0.5, h * 0.5))
    if new_path:
        cr.new_path()
    else:
        cr.new_sub_path()
    cr.arc(x + rad, y + rad, rad, math.pi, 1.5 * math.pi)
    cr.arc(x + w - rad, y + rad, rad, 1.5 * math.pi, 2.0 * math.pi)
    cr.arc(x + w - rad, y + h - rad, rad, 0.0, 0.5 * math.pi)
    cr.arc(x + rad, y + h - rad, rad, 0.5 * math.pi, math.pi)
    cr.close_path()


def _try_load_layer_shell() -> Any:
    """Return GtkLayerShell module only when supported by the active Wayland compositor."""
    import os

    if not os.environ.get("WAYLAND_DISPLAY"):
        return None
    try:
        import gi

        gi.require_version("GtkLayerShell", "0.1")
        from gi.repository import GtkLayerShell

        if GtkLayerShell.is_supported():
            return GtkLayerShell
    except Exception:
        pass
    return None


def _is_native_wayland(Gdk: Any) -> bool:
    try:
        display = Gdk.Display.get_default()
        return display is not None and "wayland" in type(display).__name__.lower()
    except Exception:
        return False


def _make_overlay_window(
    Gtk: Any,
    Gdk: Any,
    cairo: Any,
    on_draw: Callable[[Any, Any], bool],
) -> Tuple[Any, Any]:
    """Create a fullscreen, click-through, non-focusable transparent GTK3 overlay window.

    Uses ``GtkLayerShell`` on wlroots/KDE Wayland compositors when supported, and falls
    back cleanly to a click-through ``POPUP`` window on X11 / Mutter.
    """
    layer_shell = _try_load_layer_shell()
    if layer_shell is not None:
        win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        layer_shell.init_for_window(win)
        layer_shell.set_layer(win, layer_shell.Layer.OVERLAY)
        layer_shell.set_keyboard_mode(win, layer_shell.KeyboardMode.NONE)
        layer_shell.set_exclusive_zone(win, -1)
        for edge in (layer_shell.Edge.TOP, layer_shell.Edge.BOTTOM, layer_shell.Edge.LEFT, layer_shell.Edge.RIGHT):
            layer_shell.set_anchor(win, edge, True)
        win._tchiko_layer_shell = True
    else:
        win = Gtk.Window(type=Gtk.WindowType.POPUP)
        win._tchiko_layer_shell = False
    win.set_decorated(False)
    win.set_app_paintable(True)
    win.set_accept_focus(False)
    win.set_focus_on_map(False)
    win.set_skip_taskbar_hint(True)
    win.set_skip_pager_hint(True)
    win.set_keep_above(True)
    win.stick()

    screen = win.get_screen()
    if screen is not None:
        visual = screen.get_rgba_visual()
        if visual is not None and screen.is_composited():
            win.set_visual(visual)

    area = Gtk.DrawingArea()
    area.connect("draw", on_draw)
    win.add(area)

    def _apply_click_through(*_args: Any) -> None:
        try:
            empty = cairo.Region()
            win.input_shape_combine_region(empty)
            gdk_win = win.get_window()
            if gdk_win is not None:
                gdk_win.input_shape_combine_region(empty, 0, 0)
                gdk_win.set_pass_through(True)
        except Exception:
            pass

    win.connect("realize", _apply_click_through)
    win.connect("map", _apply_click_through)
    return win, area


def _position_overlay(win: Any, Gdk: Any, gx: int, gy: int, gw: int, gh: int) -> None:
    """Move/resize an overlay window without triggering native Wayland POPUP warnings."""
    if not getattr(win, "_tchiko_layer_shell", False):
        if not _is_native_wayland(Gdk):
            win.move(gx, gy)
        win.resize(gw, gh)


def _primary_geometry(Gdk: Any) -> Tuple[int, int, int, int]:
    try:
        display = Gdk.Display.get_default()
        if display is not None:
            mon = display.get_primary_monitor() or display.get_monitor(0)
            if mon is not None:
                geo = mon.get_geometry()
                if geo.width > 200 and geo.height > 200:
                    return int(geo.x), int(geo.y), int(geo.width), int(geo.height)
    except Exception:
        pass
    return 0, 0, 1920, 1080


class AmbientEdgeVignette:
    """Subtle animated perimeter glow around the screen signaling active AI state."""

    ACTIVE_STATES = frozenset({
        "listening", "hearing", "thinking", "transcribing", "planning",
        "executing", "speaking", "controlling", "alert", "confirm", "error",
    })

    def __init__(self) -> None:
        self._state = "idle"
        self._rgb: Tuple[float, float, float] = _hex_rgb(ui.CYAN)
        self._alpha = 0.0
        self._target_alpha = 0.0
        self._phase = 0.0
        self._visible = False
        self._destroyed = False
        self._timer_id: Optional[int] = None
        self._win: Any = None
        self._area: Any = None
        self._gtk_ready: Optional[bool] = None
        self._cairo: Any = None
        self._Gdk: Any = None
        self._GLib: Any = None
        self._Gtk: Any = None

    @property
    def state(self) -> str:
        return self._state

    @property
    def target_alpha(self) -> float:
        return self._target_alpha

    def _ensure_gtk(self) -> bool:
        if self._destroyed:
            return False
        if self._win is not None:
            return True
        if self._gtk_ready is False:
            return False
        try:
            import cairo  # type: ignore[import-not-found]
            import gi

            gi.require_version("Gtk", "3.0")
            gi.require_version("Gdk", "3.0")
            from gi.repository import Gdk, GLib, Gtk
        except Exception:
            self._gtk_ready = False
            return False

        display = Gdk.Display.get_default()
        if display is None:
            self._gtk_ready = False
            return False
        screen = display.get_default_screen()
        if screen is None or not screen.is_composited():
            self._gtk_ready = False
            return False

        self._cairo = cairo
        self._Gdk = Gdk
        self._GLib = GLib
        self._Gtk = Gtk
        self._win, self._area = _make_overlay_window(Gtk, Gdk, cairo, self._on_draw)
        self._gtk_ready = True
        return True

    def _schedule(self, fn: Callable[..., Any], *args: Any) -> None:
        if self._destroyed:
            return
        try:
            GLib = self._GLib
            if GLib is None:
                from gi.repository import GLib as _GLib

                self._GLib = _GLib
                GLib = _GLib
            GLib.idle_add(lambda: (fn(*args), False)[1])
        except Exception:
            pass

    def set_state(self, state: str) -> None:
        """Thread-safe update of the perimeter glow semantic state."""
        if self._destroyed:
            return
        norm = (state or "idle").strip().lower()
        self._state = norm
        if norm in self.ACTIVE_STATES:
            self._rgb = _hex_rgb(ui.state_color(norm))
            self._target_alpha = 0.50 if norm in ("executing", "controlling") else (0.42 if norm in ("listening", "hearing") else 0.34)
        else:
            self._target_alpha = 0.0
        self._schedule(self._sync_on_main)

    def _sync_on_main(self) -> None:
        if self._destroyed:
            return
        if self._target_alpha <= 0.001 and not self._visible:
            return
        if not self._ensure_gtk():
            return
        if self._target_alpha > 0.001 and not self._visible:
            gx, gy, gw, gh = _primary_geometry(self._Gdk)
            _position_overlay(self._win, self._Gdk, gx, gy, gw, gh)
            self._area.set_size_request(gw, gh)
            self._win.show_all()
            self._visible = True
        if self._timer_id is None:
            self._timer_id = self._GLib.timeout_add(33, self._on_tick)

    def _on_tick(self) -> bool:
        if self._destroyed:
            self._timer_id = None
            return False
        self._phase += 0.09
        diff = self._target_alpha - self._alpha
        self._alpha += diff * 0.18
        if abs(diff) < 0.008:
            self._alpha = self._target_alpha
        if self._alpha <= 0.005 and self._target_alpha <= 0.001:
            self._alpha = 0.0
            if self._win is not None and self._visible:
                try:
                    self._win.hide()
                except Exception:
                    pass
            self._visible = False
            self._timer_id = None
            return False
        if self._area is not None:
            self._area.queue_draw()
        return True

    def _on_draw(self, _widget: Any, cr: Any) -> bool:
        cairo = self._cairo
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)

        if self._alpha <= 0.005:
            return True
        alloc = self._area.get_allocation()
        w, h = float(alloc.width), float(alloc.height)
        if w < 10 or h < 10:
            return True

        r, g, b = self._rgb
        pulse = 0.84 + 0.16 * math.sin(self._phase)
        peak = self._alpha * pulse
        band = max(18.0, min(w, h) * 0.042)

        # Top edge gradient
        gt = cairo.LinearGradient(0, 0, 0, band)
        gt.add_color_stop_rgba(0.0, r, g, b, peak * 0.58)
        gt.add_color_stop_rgba(1.0, r, g, b, 0.0)
        cr.set_source(gt)
        cr.rectangle(0, 0, w, band)
        cr.fill()

        # Bottom edge gradient
        gb = cairo.LinearGradient(0, h, 0, h - band)
        gb.add_color_stop_rgba(0.0, r, g, b, peak * 0.58)
        gb.add_color_stop_rgba(1.0, r, g, b, 0.0)
        cr.set_source(gb)
        cr.rectangle(0, h - band, w, band)
        cr.fill()

        # Left edge gradient
        gl = cairo.LinearGradient(0, 0, band, 0)
        gl.add_color_stop_rgba(0.0, r, g, b, peak * 0.50)
        gl.add_color_stop_rgba(1.0, r, g, b, 0.0)
        cr.set_source(gl)
        cr.rectangle(0, 0, band, h)
        cr.fill()

        # Right edge gradient
        gr = cairo.LinearGradient(w, 0, w - band, 0)
        gr.add_color_stop_rgba(0.0, r, g, b, peak * 0.50)
        gr.add_color_stop_rgba(1.0, r, g, b, 0.0)
        cr.set_source(gr)
        cr.rectangle(w - band, 0, band, h)
        cr.fill()

        # Crisp 2px inner hairline rim
        cr.set_source_rgba(r, g, b, min(0.85, peak * 1.15))
        cr.set_line_width(2.0)
        cr.rectangle(1.0, 1.0, w - 2.0, h - 2.0)
        cr.stroke()
        return True

    def destroy(self) -> None:
        self._destroyed = True

        def _do_destroy() -> None:
            if self._timer_id is not None and self._GLib is not None:
                try:
                    self._GLib.source_remove(self._timer_id)
                except Exception:
                    pass
                self._timer_id = None
            if self._win is not None:
                try:
                    self._win.destroy()
                except Exception:
                    pass
                self._win = None
                self._area = None
            self._visible = False

        if threading.current_thread() is threading.main_thread():
            _do_destroy()
            return
        try:
            GLib = self._GLib
            if GLib is None:
                from gi.repository import GLib as _GLib

                self._GLib = _GLib
                GLib = _GLib
            GLib.idle_add(lambda: (_do_destroy(), False)[1])
        except Exception:
            pass


class SpotlightCoachmark:
    """Click-through bounding-box spotlight highlighting a target screen coordinate."""

    def __init__(self) -> None:
        self._rect: Optional[Tuple[float, float, float, float]] = None
        self._label = ""
        self._rgb: Tuple[float, float, float] = _hex_rgb(ui.CYAN)
        self._dim_outside = False
        self._visible = False
        self._destroyed = False
        self._hide_timer_id: Optional[int] = None
        self._start_ts = 0.0
        self._win: Any = None
        self._area: Any = None
        self._gtk_ready: Optional[bool] = None
        self._cairo: Any = None
        self._Gdk: Any = None
        self._GLib: Any = None
        self._Gtk: Any = None

    def _ensure_gtk(self) -> bool:
        if self._destroyed:
            return False
        if self._win is not None:
            return True
        if self._gtk_ready is False:
            return False
        try:
            import cairo  # type: ignore[import-not-found]
            import gi

            gi.require_version("Gtk", "3.0")
            gi.require_version("Gdk", "3.0")
            from gi.repository import Gdk, GLib, Gtk
        except Exception:
            self._gtk_ready = False
            return False

        display = Gdk.Display.get_default()
        if display is None:
            self._gtk_ready = False
            return False
        screen = display.get_default_screen()
        if screen is None or not screen.is_composited():
            self._gtk_ready = False
            return False

        self._cairo = cairo
        self._Gdk = Gdk
        self._GLib = GLib
        self._Gtk = Gtk
        self._win, self._area = _make_overlay_window(Gtk, Gdk, cairo, self._on_draw)
        self._gtk_ready = True
        return True

    def _schedule(self, fn: Callable[..., Any], *args: Any) -> None:
        if self._destroyed:
            return
        try:
            GLib = self._GLib
            if GLib is None:
                from gi.repository import GLib as _GLib

                self._GLib = _GLib
                GLib = _GLib
            GLib.idle_add(lambda: (fn(*args), False)[1])
        except Exception:
            pass

    def show_rect(
        self,
        nx: float,
        ny: float,
        nw: float,
        nh: float,
        *,
        label: str = "",
        state: str = "listening",
        dim_outside: bool = False,
        duration_sec: float = 2.6,
    ) -> None:
        """Show a normalized (0..1) glowing squircle spotlight contour on screen."""
        if self._destroyed:
            return
        self._rect = (
            max(0.0, min(1.0, float(nx))),
            max(0.0, min(1.0, float(ny))),
            max(0.01, min(1.0, float(nw))),
            max(0.01, min(1.0, float(nh))),
        )
        self._label = (label or "").strip()[:48]
        self._rgb = _hex_rgb(ui.state_color(state))
        self._dim_outside = bool(dim_outside)
        self._start_ts = time.monotonic()
        self._schedule(self._show_on_main, max(0.3, float(duration_sec)))

    def clear(self) -> None:
        """Hide the spotlight overlay immediately."""
        if self._destroyed:
            return
        self._schedule(self._hide_on_main)

    def _show_on_main(self, duration_sec: float) -> None:
        if self._destroyed or not self._ensure_gtk():
            return
        if self._hide_timer_id is not None:
            try:
                self._GLib.source_remove(self._hide_timer_id)
            except Exception:
                pass
            self._hide_timer_id = None
        gx, gy, gw, gh = _primary_geometry(self._Gdk)
        _position_overlay(self._win, self._Gdk, gx, gy, gw, gh)
        self._area.set_size_request(gw, gh)
        self._win.show_all()
        self._visible = True
        self._area.queue_draw()
        self._hide_timer_id = self._GLib.timeout_add(int(duration_sec * 1000), self._on_timeout)

    def _on_timeout(self) -> bool:
        self._hide_timer_id = None
        self._hide_on_main()
        return False

    def _hide_on_main(self) -> None:
        if self._hide_timer_id is not None and self._GLib is not None:
            try:
                self._GLib.source_remove(self._hide_timer_id)
            except Exception:
                pass
            self._hide_timer_id = None
        if self._win is not None and self._visible:
            try:
                self._win.hide()
            except Exception:
                pass
        self._visible = False
        self._rect = None

    def _on_draw(self, _widget: Any, cr: Any) -> bool:
        cairo = self._cairo
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)

        if self._rect is None:
            return True
        alloc = self._area.get_allocation()
        w, h = float(alloc.width), float(alloc.height)
        nx, ny, nw, nh = self._rect
        rx, ry, rw, rh = nx * w, ny * h, nw * w, nh * h
        r, g, b = self._rgb

        if self._dim_outside:
            cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            cr.new_path()
            cr.rectangle(0, 0, w, h)
            _rounded_rect_path(cr, rx, ry, rw, rh, 14.0, new_path=False)
            cr.set_source_rgba(0.02, 0.03, 0.06, 0.36)
            cr.fill()
            cr.set_fill_rule(cairo.FILL_RULE_WINDING)

        # Outer halo
        _rounded_rect_path(cr, rx - 3.0, ry - 3.0, rw + 6.0, rh + 6.0, 16.0)
        cr.set_source_rgba(r, g, b, 0.24)
        cr.set_line_width(6.0)
        cr.stroke()

        # Crisp squircle contour
        _rounded_rect_path(cr, rx, ry, rw, rh, 13.0)
        cr.set_source_rgba(r, g, b, 0.96)
        cr.set_line_width(2.0)
        cr.stroke()

        # Optional label pill above box
        if self._label:
            cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(11.0)
            ext = cr.text_extents(self._label)
            pw, ph = ext.width + 18.0, 22.0
            px = max(8.0, min(w - pw - 8.0, rx))
            py = max(8.0, ry - ph - 8.0)
            _rounded_rect_path(cr, px, py, pw, ph, ph * 0.5)
            cr.set_source_rgba(0.05, 0.06, 0.10, 0.92)
            cr.fill_preserve()
            cr.set_source_rgba(r, g, b, 0.85)
            cr.set_line_width(1.2)
            cr.stroke()
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.96)
            cr.move_to(px + 9.0, py + 14.5)
            cr.show_text(self._label)
        return True

    def destroy(self) -> None:
        self._destroyed = True

        def _do_destroy() -> None:
            self._hide_on_main()
            if self._win is not None:
                try:
                    self._win.destroy()
                except Exception:
                    pass
                self._win = None
                self._area = None

        if threading.current_thread() is threading.main_thread():
            _do_destroy()
            return
        try:
            GLib = self._GLib
            if GLib is None:
                from gi.repository import GLib as _GLib

                self._GLib = _GLib
                GLib = _GLib
            GLib.idle_add(lambda: (_do_destroy(), False)[1])
        except Exception:
            pass
