"""Click-through red second-cursor overlay for Tchiko Live Mode (`tchiko/virtual_cursor.py`).

When the user enables ``desktop_control.show_virtual_cursor`` in Settings, Tchiko displays
its own sleek **red companion pointer** (with a subtle ``Tchiko`` pill and expanding click
ripple) while driving the desktop, so the user can clearly distinguish Tchiko's cursor
movements and clicks from their own pointer.

Design notes:
- Always click-through (empty Cairo input shape region), never accepts focus, always on top.
- Thread-safe API: ``handle_cursor_event(event, nx, ny, detail)`` marshals cleanly onto
  the GTK main loop via ``GLib.idle_add`` and becomes a safe no-op in headless environments.
"""

from __future__ import annotations

import math
import threading
import time
from typing import Any, Callable, Optional, Tuple


def _hex_to_rgb(hex_color: str, fallback: Tuple[float, float, float] = (1.0, 0.18, 0.24)) -> Tuple[float, float, float]:
    s = (hex_color or "").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) != 6:
        return fallback
    try:
        return (int(s[0:2], 16) / 255.0, int(s[2:4], 16) / 255.0, int(s[4:6], 16) / 255.0)
    except ValueError:
        return fallback


def cubic_bezier_point(
    p0: Tuple[float, float],
    p1: Tuple[float, float],
    p2: Tuple[float, float],
    p3: Tuple[float, float],
    t: float,
) -> Tuple[float, float]:
    """Evaluate a 2D cubic Bézier curve at parameter ``t`` in ``[0, 1]``."""
    u = max(0.0, min(1.0, t))
    inv = 1.0 - u
    inv2 = inv * inv
    inv3 = inv2 * inv
    u2 = u * u
    u3 = u2 * u
    x = inv3 * p0[0] + 3.0 * inv2 * u * p1[0] + 3.0 * inv * u2 * p2[0] + u3 * p3[0]
    y = inv3 * p0[1] + 3.0 * inv2 * u * p1[1] + 3.0 * inv * u2 * p2[1] + u3 * p3[1]
    return (x, y)


def compute_telegraph_controls(
    sx: float,
    sy: float,
    tx: float,
    ty: float,
) -> Tuple[Tuple[float, float], Tuple[float, float]]:
    """Compute smooth S-curve cubic Bézier control points for telegraphed pointer motion."""
    dx = tx - sx
    dy = ty - sy
    dist = math.hypot(dx, dy)
    if dist < 1e-6:
        return (sx, sy), (tx, ty)
    arc = min(0.06, dist * 0.14)
    nx = -dy / dist
    ny = dx / dist
    p1 = (sx + dx * 0.30 + nx * arc, sy + dy * 0.30 + ny * arc)
    p2 = (sx + dx * 0.72 - nx * (arc * 0.45), sy + dy * 0.72 - ny * (arc * 0.45))
    return p1, p2


class VirtualRedCursor:
    """Floating, click-through red second cursor overlay rendered with GTK3 + Cairo."""

    WIN_W = 128
    WIN_H = 82
    TIP_X = 26
    TIP_Y = 26

    def __init__(
        self,
        is_enabled: Optional[Callable[[], bool]] = None,
        color: str = "#ff2d3d",
    ) -> None:
        self._is_enabled = is_enabled or (lambda: True)
        self._color = color or "#ff2d3d"
        self._rgb: Tuple[float, float, float] = _hex_to_rgb(self._color)
        self._win: Any = None
        self._area: Any = None
        self._visible = False
        self._cur_nx = 0.5
        self._cur_ny = 0.5
        self._ripple_progress = 0.0  # 0.0 = inactive, (0..1] = expanding ring
        self._ripple_button = "left"
        self._anim_gen = 0
        self._anim_timer_id: Optional[int] = None
        self._ripple_timer_id: Optional[int] = None
        self._reticle_timer_id: Optional[int] = None
        self._screen_size_cache: Optional[Tuple[int, int]] = None
        self._screen_size_ts: float = 0.0
        self._GLib: Any = None
        self._lock = threading.Lock()
        self._gtk_ready: Optional[bool] = None
        self._destroyed: bool = False

    def _ensure_gtk_window(self) -> bool:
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

        self._cairo = cairo
        self._Gdk = Gdk
        self._GLib = GLib
        self._Gtk = Gtk

        if Gdk.Display.get_default() is None:
            self._gtk_ready = False
            return False

        win = Gtk.Window(type=Gtk.WindowType.POPUP)
        win.set_decorated(False)
        win.set_app_paintable(True)
        win.set_accept_focus(False)
        win.set_focus_on_map(False)
        win.set_skip_taskbar_hint(True)
        win.set_skip_pager_hint(True)
        win.set_keep_above(True)
        win.stick()
        win.set_default_size(self.WIN_W, self.WIN_H)
        win.set_size_request(self.WIN_W, self.WIN_H)

        screen = win.get_screen()
        if screen is not None:
            visual = screen.get_rgba_visual()
            if visual is not None and screen.is_composited():
                win.set_visual(visual)

        area = Gtk.DrawingArea()
        area.set_size_request(self.WIN_W, self.WIN_H)
        area.connect("draw", self._on_draw)
        win.add(area)

        def _make_click_through(*_args: Any) -> None:
            try:
                empty = cairo.Region()
                win.input_shape_combine_region(empty)
                gdk_win = win.get_window()
                if gdk_win is not None:
                    gdk_win.input_shape_combine_region(empty, 0, 0)
                    gdk_win.set_pass_through(True)
            except Exception:
                pass

        win.connect("realize", _make_click_through)
        win.connect("map", _make_click_through)

        self._win = win
        self._area = area
        self._gtk_ready = True
        return True

    def _screen_size(self) -> Tuple[int, int]:
        now = time.monotonic()
        if self._screen_size_cache is not None and (now - self._screen_size_ts) < 5.0:
            return self._screen_size_cache
        try:
            display = self._Gdk.Display.get_default()
            if display is not None:
                mon = display.get_primary_monitor() or display.get_monitor(0)
                if mon is not None:
                    geo = mon.get_geometry()
                    if geo.width > 200 and geo.height > 200:
                        self._screen_size_cache = (int(geo.width), int(geo.height))
                        self._screen_size_ts = now
                        return self._screen_size_cache
        except Exception:
            pass
        return self._screen_size_cache or (1920, 1080)

    def _move_window_to_norm(self, nx: float, ny: float) -> None:
        if self._win is None:
            return
        sw, sh = self._screen_size()
        px = int(round(max(0.0, min(1.0, nx)) * sw)) - self.TIP_X
        py = int(round(max(0.0, min(1.0, ny)) * sh)) - self.TIP_Y
        try:
            self._win.move(px, py)
        except Exception:
            pass

    def _on_draw(self, _widget: Any, cr: Any) -> bool:
        cairo = self._cairo
        # Clear transparent background
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)

        r, g, b = self._rgb
        tx, ty = float(self.TIP_X), float(self.TIP_Y)

        # Expanding dual-ring click ripple + contracting target reticle centered at pointer tip
        if self._ripple_progress > 0.0:
            p = self._ripple_progress
            alpha = max(0.0, 0.90 * (1.0 - p))
            rc, gc, bc = (0.96, 0.65, 0.14) if self._ripple_button == "right" else (r, g, b)
            outer_r = 5.0 + p * 20.0
            inner_r = 3.0 + (p ** 0.7) * 12.0
            # Outer expanding halo ring
            cr.set_source_rgba(rc, gc, bc, alpha * 0.75)
            cr.set_line_width(1.6)
            cr.arc(tx, ty, outer_r, 0, math.tau)
            cr.stroke()
            # Secondary crisp inner ring
            cr.set_source_rgba(1.0, 1.0, 1.0, alpha * 0.65)
            cr.set_line_width(1.2)
            cr.arc(tx, ty, inner_r, 0, math.tau)
            cr.stroke()
            # Translucent fill wash
            cr.set_source_rgba(rc, gc, bc, alpha * 0.20)
            cr.arc(tx, ty, outer_r * 0.68, 0, math.tau)
            cr.fill()
            # 4 precision corner reticle ticks contracting around tip
            ret = max(5.0, 13.0 - p * 6.0)
            arm = 3.6
            cr.set_source_rgba(rc, gc, bc, alpha * 0.95)
            cr.set_line_width(1.5)
            for sx_sign, sy_sign in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                cx_r = tx + sx_sign * ret
                cy_r = ty + sy_sign * ret
                cr.move_to(cx_r - sx_sign * arm, cy_r)
                cr.line_to(cx_r, cy_r)
                cr.line_to(cx_r, cy_r - sy_sign * arm)
                cr.stroke()

        # Pointer arrow polygon (crisp classic cursor tip at (tx, ty))
        pts = [
            (tx, ty),
            (tx, ty + 23.0),
            (tx + 5.8, ty + 17.6),
            (tx + 9.4, ty + 25.5),
            (tx + 12.8, ty + 23.8),
            (tx + 9.2, ty + 16.1),
            (tx + 16.8, ty + 16.1),
        ]

        # Soft drop shadow
        cr.new_path()
        cr.move_to(pts[0][0] + 1.5, pts[0][1] + 2.0)
        for px, py in pts[1:]:
            cr.line_to(px + 1.5, py + 2.0)
        cr.close_path()
        cr.set_source_rgba(0.0, 0.0, 0.0, 0.35)
        cr.fill()

        # Red body + crisp white border
        cr.new_path()
        cr.move_to(*pts[0])
        for px, py in pts[1:]:
            cr.line_to(px, py)
        cr.close_path()
        cr.set_source_rgba(r, g, b, 0.98)
        cr.fill_preserve()
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.96)
        cr.set_line_width(1.7)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.stroke()

        # Frosted obsidian capsule "Tchiko" micro-pill beside the tail
        bx, by, bw, bh = tx + 18.0, ty + 21.0, 50.0, 18.0
        rad = bh * 0.5
        cr.new_path()
        cr.arc(bx + rad, by + rad, rad, math.pi, 1.5 * math.pi)
        cr.arc(bx + bw - rad, by + rad, rad, 1.5 * math.pi, 2.0 * math.pi)
        cr.arc(bx + bw - rad, by + bh - rad, rad, 0.0, 0.5 * math.pi)
        cr.arc(bx + rad, by + bh - rad, rad, 0.5 * math.pi, math.pi)
        cr.close_path()
        cr.set_source_rgba(0.06, 0.07, 0.11, 0.90)
        cr.fill_preserve()
        cr.set_source_rgba(r, g, b, 0.88)
        cr.set_line_width(1.1)
        cr.stroke()

        # Tiny live semantic dot inside pill
        cr.set_source_rgba(r, g, b, 1.0)
        cr.arc(bx + 8.0, by + bh * 0.5, 2.4, 0, math.tau)
        cr.fill()

        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(9.5)
        cr.set_source_rgba(0.95, 0.96, 0.98, 1.0)
        cr.move_to(bx + 13.5, by + 12.4)
        cr.show_text("Tchiko")
        return True

    def handle_cursor_event(self, event: str, nx: float = 0.5, ny: float = 0.5, detail: str = "") -> None:
        """Thread-safe entry point invoked by ``DesktopVisionAgent`` during Live Mode cursor actions.

        Events: ``"show"`` | ``"hide"`` | ``"move"`` | ``"click"`` | ``"right_click"`` | ``"double_click"`` | ``"drag"`` | ``"scroll"`` | ``"reticle"``
        """
        if self._destroyed:
            return
        ev = (event or "").strip().lower()
        if ev == "hide" or (ev != "reticle" and not self._is_enabled()):
            self._schedule(self._hide_on_main)
            return
        try:
            fx = float(nx)
            fy = float(ny)
        except (TypeError, ValueError):
            return
        if not (math.isfinite(fx) and math.isfinite(fy)):
            return
        clamped_x = max(0.0, min(1.0, fx))
        clamped_y = max(0.0, min(1.0, fy))
        if ev == "reticle":
            self._schedule(self._flash_reticle_on_main, clamped_x, clamped_y)
            return
        self._schedule(self._apply_event_on_main, ev, clamped_x, clamped_y, detail)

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

    def _cancel_timers(self, *, include_reticle: bool = True) -> None:
        GLib = self._GLib
        if GLib is None:
            return
        attrs = ("_anim_timer_id", "_ripple_timer_id", "_reticle_timer_id") if include_reticle else (
            "_anim_timer_id",
            "_ripple_timer_id",
        )
        for attr in attrs:
            tid = getattr(self, attr, None)
            if tid is not None:
                setattr(self, attr, None)
                try:
                    GLib.source_remove(tid)
                except Exception:
                    pass

    def _apply_event_on_main(self, ev: str, nx: float, ny: float, detail: str) -> None:
        if self._destroyed:
            return
        if not self._is_enabled():
            self._hide_on_main()
            return
        if not self._ensure_gtk_window():
            return
        if self._reticle_timer_id is not None and self._GLib is not None:
            try:
                self._GLib.source_remove(self._reticle_timer_id)
            except Exception:
                pass
            self._reticle_timer_id = None
        if not self._visible:
            self._move_window_to_norm(nx, ny)
            self._win.show_all()
            self._visible = True
            self._cur_nx, self._cur_ny = nx, ny

        if ev == "show":
            self._move_window_to_norm(nx, ny)
            self._cur_nx, self._cur_ny = nx, ny
            return

        if ev in ("move", "drag", "scroll"):
            self._animate_move(nx, ny, duration=0.14 if ev != "drag" else 0.22)
            return

        if ev in ("click", "double_click", "right_click"):
            self._animate_move(nx, ny, duration=0.11)
            self._start_ripple("right" if ev == "right_click" else "left")

    def _flash_reticle_on_main(self, nx: float, ny: float) -> None:
        """Flash a target reticle even when the red companion cursor is disabled."""
        if self._destroyed:
            return
        if not self._ensure_gtk_window():
            return
        GLib = self._GLib
        if self._reticle_timer_id is not None:
            try:
                GLib.source_remove(self._reticle_timer_id)
            except Exception:
                pass
            self._reticle_timer_id = None
        self._move_window_to_norm(nx, ny)
        if self._win is not None:
            self._win.show_all()
            self._visible = True
        self._start_ripple("left")

        def _hide_later() -> bool:
            self._reticle_timer_id = None
            if self._destroyed:
                return False
            if not self._is_enabled():
                self._hide_on_main()
            return False

        self._reticle_timer_id = GLib.timeout_add(420, _hide_later)

    def _animate_move(self, tx: float, ty: float, duration: float = 0.14) -> None:
        if self._destroyed:
            return
        GLib = self._GLib
        if self._anim_timer_id is not None:
            try:
                GLib.source_remove(self._anim_timer_id)
            except Exception:
                pass
            self._anim_timer_id = None

        sx, sy = self._cur_nx, self._cur_ny
        dist = math.hypot(tx - sx, ty - sy)
        if dist < 0.004 or duration <= 0.02:
            self._cur_nx, self._cur_ny = tx, ty
            self._move_window_to_norm(tx, ty)
            return

        p0 = (sx, sy)
        p3 = (tx, ty)
        p1, p2 = compute_telegraph_controls(sx, sy, tx, ty)
        t_start = time.monotonic()

        def _tick() -> bool:
            if self._destroyed:
                self._anim_timer_id = None
                return False
            t = min(1.0, (time.monotonic() - t_start) / duration)
            e = (t ** 3) * (10.0 + t * (-15.0 + 6.0 * t))
            px, py = cubic_bezier_point(p0, p1, p2, p3, e)
            self._cur_nx, self._cur_ny = px, py
            self._move_window_to_norm(px, py)
            if t >= 1.0:
                self._anim_timer_id = None
                return False
            return True

        self._anim_timer_id = GLib.timeout_add(16, _tick)

    def _start_ripple(self, button: str = "left") -> None:
        if self._destroyed:
            return
        GLib = self._GLib
        if self._ripple_timer_id is not None:
            try:
                GLib.source_remove(self._ripple_timer_id)
            except Exception:
                pass
            self._ripple_timer_id = None

        self._ripple_button = button
        self._ripple_progress = 0.01
        t_start = time.monotonic()
        dur = 0.34

        def _tick() -> bool:
            if self._destroyed:
                self._ripple_timer_id = None
                return False
            p = (time.monotonic() - t_start) / dur
            if p >= 1.0:
                self._ripple_progress = 0.0
                self._ripple_timer_id = None
                if self._area is not None:
                    self._area.queue_draw()
                return False
            self._ripple_progress = p
            if self._area is not None:
                self._area.queue_draw()
            return True

        self._ripple_timer_id = GLib.timeout_add(16, _tick)

    def _hide_on_main(self) -> None:
        self._cancel_timers(include_reticle=True)
        if self._win is not None and self._visible:
            try:
                self._win.hide()
            except Exception:
                pass
        self._visible = False
        self._ripple_progress = 0.0

    def destroy(self) -> None:
        self._destroyed = True

        def _do_destroy() -> None:
            self._cancel_timers(include_reticle=True)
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
