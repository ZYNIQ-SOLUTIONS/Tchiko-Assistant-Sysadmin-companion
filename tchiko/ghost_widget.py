"""Floating always-on-top Tchiko companion (`tchiko/ghost_widget.py`).

Three stacked pieces in one frameless, transparent window:

- **Speech bubble** above the pet: replies stream in live with a live state badge,
  pointer tail, and reply / copy / open-chat / dismiss controls. Stays open while
  hovered and fades out on its own otherwise.
- **The pet** itself: anchored in place on screen even when the speech bubble or
  dock opens/grows. Drag to move, click to open chat, middle-click for quick input,
  scroll to cycle moods, right-click for the menu, double-click for settings.
- **Hover micro-dock & Quick input** below the pet: hovering reveals a compact
  one-click action pill (Ask / Chat / Doctor / Settings); clicking Ask (or
  middle-clicking) opens the inline prompt bar.

Styling comes from `tchiko/ui_theme.py`.
"""

from __future__ import annotations

import math
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from . import ui_theme as ui
from .config_manager import ConfigManager
from .hud_overlay import AmbientEdgeVignette
from .svg_ghost_renderer import EMOTION_LIST, SvgGhostRenderer, THEMES
from .voice_engine import VOICE_CHOICES

QUICK_ACTIONS = (
    ("System doctor", "/doctor"),
    ("System report", "/sysinfo"),
    ("Top processes", "/procs"),
    ("Listening ports", "check listening ports"),
    ("Desktop files", "/files ~/Desktop"),
    ("Memory and notes", "/memory"),
)

_STATE_META: Dict[str, Tuple[str, str]] = {
    "idle": ("Ready", "ready"),
    "happy": ("Ready", "ready"),
    "excited": ("Excited", "ready"),
    "thinking": ("Thinking…", "thinking"),
    "executing": ("Working…", "executing"),
    "alert": ("Needs attention", "alert"),
    "roar": ("Alert", "alert"),
    "sleepy": ("Resting", "muted"),
}


class _BubbleTail(Gtk.Image):
    """Subtle downward caret connecting the speech bubble to Tchiko's head (no gi-cairo required)."""

    def __init__(self) -> None:
        super().__init__()
        self.set_halign(Gtk.Align.CENTER)
        w, h = 24, 9
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        cr = cairo.Context(surface)
        cx = w / 2.0
        # Fill triangle matching bubble surface
        cr.move_to(cx - 8.5, 0.0)
        cr.line_to(cx + 8.5, 0.0)
        cr.line_to(cx, 8.0)
        cr.close_path()
        cr.set_source_rgba(20 / 255.0, 22 / 255.0, 26 / 255.0, 0.97)
        cr.fill()
        # Crisp border strokes on the two angled edges
        cr.move_to(cx - 8.5, 0.0)
        cr.line_to(cx, 8.0)
        cr.line_to(cx + 8.5, 0.0)
        cr.set_source_rgba(53 / 255.0, 58 / 255.0, 69 / 255.0, 0.95)
        cr.set_line_width(1.1)
        cr.stroke()
        self.set_from_pixbuf(ui.surface_to_pixbuf(surface, w, h))


class FloatingGhostWidget(Gtk.Window):
    """Frameless, transparent, draggable interactive Tchiko companion with quick input & speech bubble."""

    def __init__(
        self,
        config: ConfigManager,
        on_toggle_chat: Callable[[], None],
        on_open_settings: Callable[[], None],
        on_quick_command: Callable[[str], None],
        on_inline_prompt: Callable[[str], None],
        on_quit: Callable[[], None],
        on_open_remote: Optional[Callable[[], None]] = None,
        on_toggle_voice: Optional[Callable[[], None]] = None,
        on_stop_desktop: Optional[Callable[[], None]] = None,
        on_toggle_live_vision: Optional[Callable[[], None]] = None,
        on_open_environment: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.config = config
        self.on_toggle_chat = on_toggle_chat
        self.on_open_settings = on_open_settings
        self.on_open_environment = on_open_environment
        self.on_quick_command = on_quick_command
        self.on_inline_prompt = on_inline_prompt
        self.on_quit = on_quit
        self.on_open_remote = on_open_remote
        self.on_toggle_voice = on_toggle_voice
        self.on_stop_desktop = on_stop_desktop
        self.on_toggle_live_vision = on_toggle_live_vision
        self._voice_active = False
        self._live_vision_active = False

        self.renderer = SvgGhostRenderer()
        self._dragging = False
        self._chat_click_timer = 0
        self.connect("destroy", self._cancel_chat_click)
        self._drag_moved = False
        self._press_root_x = 0.0
        self._press_root_y = 0.0
        self._last_root_x = 0.0
        self._last_root_y = 0.0
        self._last_local_x = 0.0
        self._last_local_y = 0.0
        self._shake_energy = 0.0
        self._win_start_x = 0
        self._win_start_y = 0
        self._anchor_x = 960
        self._anchor_y = 140
        self._width = 186
        self._height = 186
        self._emotion_idx = 0
        self._agent_state = "idle"
        self._last_bubble_raw = ""
        self._last_watchdog_trace = ""
        self._bubble_hide_timer: Optional[int] = None
        self._bubble_hovered = False
        self._dock_hide_timer: Optional[int] = None
        self._pet_hovered = False
        self._dock_hovered = False
        self._last_reanchor_size: Tuple[int, int] = (0, 0)
        # Edge auto-hide / wall-peek state
        self._last_activity_ts: float = time.monotonic()
        self._edge_hidden: bool = False
        self._peek_side: int = 0
        self._sliding_edge: bool = False
        self._edge_slide_start_x: int = 960
        self._edge_slide_target_x: int = 960
        self._edge_slide_progress: float = 1.0
        self._edge_slide_duration: float = 0.30
        self._input_region_clipped: bool = False
        self._anim_tick: int = 0
        self._edge_vignette = AmbientEdgeVignette()
        self._desktop_controlling: bool = False

        self._apply_transparent_css()
        self._setup_window_properties()
        self._build_composite_widget()
        self.connect("size-allocate", self._on_window_size_allocate)
        self.connect("map-event", self._on_first_map)
        self.connect("destroy", lambda *_: self._edge_vignette.destroy())
        self.config.subscribe(self._on_config_updated)

        self._render_frame()
        self._last_frame_us = 0
        self._anim_tick_id = self.add_tick_callback(self._on_frame)

    def _apply_transparent_css(self) -> None:
        ui.apply_theme()
        self.get_style_context().add_class("tchiko-ghost-win")

    def _get_workarea(self, near_x: int, near_y: int) -> Tuple[int, int, int, int]:
        """Return (x, y, width, height) of the monitor workarea near (near_x, near_y)."""
        display = Gdk.Display.get_default()
        if display is not None:
            try:
                mon = display.get_monitor_at_point(near_x, near_y)
                if mon is not None:
                    geo = mon.get_workarea()
                    if geo.width > 200 and geo.height > 200:
                        return geo.x, geo.y, geo.width, geo.height
            except Exception:
                pass
        screen = self.get_screen()
        if screen is not None:
            sw = screen.get_width()
            sh = screen.get_height()
            if sw > 200 and sh > 200:
                return 0, 0, sw, sh
        return 0, 0, 1920, 1080

    def _setup_window_properties(self) -> None:
        ghost_cfg = self.config.data.get("ghost_widget", {})
        size = int(ghost_cfg.get("size", 150))
        self._width = size + 36
        self._height = size + 36

        self.set_title("Tchiko Companion")
        self.set_decorated(False)
        self.set_resizable(False)

        self.set_keep_above(bool(ghost_cfg.get("always_on_top", True)))
        if ghost_cfg.get("stick_all_workspaces", True):
            self.stick()
        self.set_type_hint(Gdk.WindowTypeHint.NORMAL)

        screen = self.get_screen()
        visual = screen.get_rgba_visual()
        if visual is not None:
            self.set_visual(visual)

        pos_x = int(ghost_cfg.get("position_x", 960))
        pos_y = int(ghost_cfg.get("position_y", 140))
        wx, wy, ww, wh = self._get_workarea(pos_x, pos_y)
        pos_x = max(wx + 12, min(pos_x, wx + ww - self._width - 12))
        pos_y = max(wy + 12, min(pos_y, wy + wh - self._height - 12))
        self._anchor_x = pos_x
        self._anchor_y = pos_y
        self.move(pos_x, pos_y)

    def _on_first_map(self, *_args: Any) -> bool:
        """Gentle greeting bounce when Tchiko first appears on screen."""
        self.renderer.trigger_boop_squish()
        self.renderer.set_emotion("happy", duration=1.8)
        return False

    def _build_composite_widget(self) -> None:
        """Build: [Top Talking Speech Bubble] + [Middle Tchiko SVG Pet] + [Hover Micro-Dock / Quick Input]."""
        self.main_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.main_vbox.get_style_context().add_class("tchiko-ghost-transparent")
        self.main_vbox.set_halign(Gtk.Align.CENTER)

        # ── 1. TOP TALKING SPEECH BUBBLE (Hidden until Tchiko speaks) ─────────
        self.bubble_eb = Gtk.EventBox()
        self.bubble_eb.set_visible_window(False)
        self.bubble_eb.connect("enter-notify-event", self._on_bubble_enter)
        self.bubble_eb.connect("leave-notify-event", self._on_bubble_leave)

        bubble_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        bubble_wrap.get_style_context().add_class("tchiko-ghost-transparent")

        self.bubble_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.bubble_card.get_style_context().add_class("tchiko-bubble")
        self.bubble_card.set_size_request(240, -1)

        # Header: morphing semantic StateOrb (+ hidden status-dot compat), name + state badge, then compact icon actions.
        b_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.bubble_orb = ui.StateOrb(size=14, state="ready")
        self.bubble_orb.set_margin_end(2)
        b_hdr.pack_start(self.bubble_orb, False, False, 0)
        self.bubble_dot = Gtk.Box()
        self.bubble_dot.set_valign(Gtk.Align.CENTER)
        self.bubble_dot.set_no_show_all(True)
        self.bubble_dot.hide()
        self.bubble_dot.get_style_context().add_class("tchiko-status-dot")
        b_hdr.pack_start(self.bubble_dot, False, False, 0)
        b_hdr.pack_start(ui.label("Tchiko", "bubble-name"), False, False, 0)
        self.bubble_state_lbl = ui.label("", "bubble-state")
        self.bubble_state_lbl.set_margin_start(6)
        b_hdr.pack_start(self.bubble_state_lbl, True, True, 0)

        b_close_btn = ui.icon_button("window-close-symbolic", "Dismiss", pixel_size=13)
        b_close_btn.connect("clicked", lambda *_: self.hide_speech_bubble())
        b_hdr.pack_end(b_close_btn, False, False, 0)

        b_chat_btn = ui.icon_button("view-reveal-symbolic", "Open in the chat window", pixel_size=13)
        b_chat_btn.connect("clicked", lambda *_: self.on_toggle_chat())
        b_hdr.pack_end(b_chat_btn, False, False, 0)

        self.bubble_copy_btn = ui.icon_button("edit-copy-symbolic", "Copy (the code block, if there is one)", pixel_size=13)
        self.bubble_copy_btn.connect("clicked", self._on_copy_bubble)
        b_hdr.pack_end(self.bubble_copy_btn, False, False, 0)

        self.bubble_reply_btn = ui.icon_button("mail-reply-sender-symbolic", "Reply", pixel_size=13)
        self.bubble_reply_btn.connect("clicked", lambda *_: self.show_quick_input())
        b_hdr.pack_end(self.bubble_reply_btn, False, False, 0)

        self.bubble_card.pack_start(b_hdr, False, False, 0)

        # Scrollable reply body (short answers stay compact, long ones scroll).
        self.bubble_scroll = Gtk.ScrolledWindow()
        self.bubble_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.bubble_scroll.set_max_content_height(220)
        self.bubble_scroll.set_propagate_natural_height(True)
        self.bubble_scroll.get_style_context().add_class("tchiko-scroll")

        self.bubble_label = Gtk.Label(xalign=0.0)
        self.bubble_label.get_style_context().add_class("bubble-body")
        self.bubble_label.set_line_wrap(True)
        self.bubble_label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.bubble_label.set_max_width_chars(44)
        self.bubble_label.set_margin_end(6)
        self.bubble_label.set_selectable(True)
        self.bubble_scroll.add(self.bubble_label)
        self.bubble_card.pack_start(self.bubble_scroll, False, False, 0)

        # 1-click Watchdog Auto-Remediation action bar (shown only for watchdog alerts)
        self.watchdog_action_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.watchdog_action_row.set_margin_top(4)
        self.watchdog_fix_btn = Gtk.Button(label="⚡ Auto-Diagnose & Fix")
        self.watchdog_fix_btn.get_style_context().add_class("tchiko-primary")
        self.watchdog_fix_btn.connect("clicked", self._on_watchdog_auto_fix)
        self.watchdog_action_row.pack_start(self.watchdog_fix_btn, False, False, 0)
        self.watchdog_action_row.set_no_show_all(True)
        self.watchdog_action_row.hide()
        self.bubble_card.pack_start(self.watchdog_action_row, False, False, 0)

        bubble_wrap.pack_start(self.bubble_card, False, False, 0)
        bubble_wrap.pack_start(_BubbleTail(), False, False, 0)

        self.bubble_eb.add(bubble_wrap)
        bubble_wrap.show_all()
        self.bubble_eb.set_no_show_all(True)
        self.bubble_eb.hide()
        self.main_vbox.pack_start(self.bubble_eb, False, False, 0)

        # ── 2. MIDDLE: BOOPFACE TCHIKO PET ────────────────────────────────────
        self.event_box = Gtk.EventBox()
        self.event_box.set_visible_window(False)
        self.event_box.set_halign(Gtk.Align.CENTER)
        self.event_box.get_style_context().add_class("tchiko-ghost-box")
        self.event_box.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.ENTER_NOTIFY_MASK
            | Gdk.EventMask.LEAVE_NOTIFY_MASK
            | Gdk.EventMask.SCROLL_MASK
        )

        self.image = ui.AvatarImage(self.renderer, self._width)
        self.event_box.add(self.image)

        self.event_box.connect("button-press-event", self._on_button_press)
        self.event_box.connect("button-release-event", self._on_button_release)
        self.event_box.connect("motion-notify-event", self._on_motion_notify)
        self.event_box.connect("enter-notify-event", self._on_enter_notify)
        self.event_box.connect("leave-notify-event", self._on_leave_notify)
        self.event_box.connect("scroll-event", self._on_scroll_event)
        self.event_box.drag_dest_set(Gtk.DestDefaults.ALL, [], Gdk.DragAction.COPY)
        self.event_box.drag_dest_add_uri_targets()
        self.event_box.drag_dest_add_text_targets()
        self.event_box.connect("drag-data-received", self._on_drag_data_received)
        self.main_vbox.pack_start(self.event_box, False, False, 0)

        # ── 2B. UNIFIED LIVE MODE DYNAMIC PILL (StateOrb + Label + BargeInWaveform) ──
        self.voice_pill_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.voice_pill_row.set_halign(Gtk.Align.CENTER)
        self.voice_orb = ui.StateOrb(size=14, state="listening")
        self.voice_waveform = ui.BargeInWaveform(width=22, height=13)
        self.voice_pill_btn = Gtk.Button(label="🎙 Live · Listening…")
        self.voice_pill_btn.set_halign(Gtk.Align.CENTER)
        self.voice_pill_btn.set_tooltip_text("Live Mode active (Voice + Screen + Control) · Click to turn off")
        self.voice_pill_btn.get_style_context().add_class("tchiko-voice-pill")
        self.voice_pill_btn.connect("clicked", self._on_voice_toggle_clicked)
        self.voice_pill_row.pack_start(self.voice_orb, False, False, 0)
        self.voice_pill_row.pack_start(self.voice_pill_btn, False, False, 0)
        self.voice_pill_row.pack_start(self.voice_waveform, False, False, 0)
        self.voice_pill_row.set_no_show_all(True)
        self.voice_pill_row.hide()
        self.main_vbox.pack_start(self.voice_pill_row, False, False, 0)

        # ── 2C. EMERGENCY STOP PILL FOR VISUAL DESKTOP CONTROL ────────────────
        self.desktop_stop_btn = Gtk.Button(label="⏹ Stop Desktop Control")
        self.desktop_stop_btn.set_halign(Gtk.Align.CENTER)
        self.desktop_stop_btn.set_tooltip_text("Click to immediately halt Tchiko's cursor & keyboard control")
        self.desktop_stop_btn.get_style_context().add_class("tchiko-desktop-stop-pill")
        self.desktop_stop_btn.connect("clicked", lambda *_: self.on_stop_desktop and self.on_stop_desktop())
        self.desktop_stop_btn.set_no_show_all(True)
        self.desktop_stop_btn.hide()
        self.main_vbox.pack_start(self.desktop_stop_btn, False, False, 0)

        # ── 3A. HOVER MICRO-DOCK (Compact 1-click actions on hover) ───────────
        self.hover_dock_eb = Gtk.EventBox()
        self.hover_dock_eb.set_visible_window(False)
        self.hover_dock_eb.set_halign(Gtk.Align.CENTER)
        self.hover_dock_eb.connect("enter-notify-event", self._on_dock_enter)
        self.hover_dock_eb.connect("leave-notify-event", self._on_dock_leave)

        dock_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        dock_box.get_style_context().add_class("tchiko-hover-dock")

        self.dock_voice_btn = ui.icon_button(
            "audio-input-microphone-symbolic",
            "Toggle Live Mode (Voice + Screen Stream + Desktop Control)",
            pixel_size=13,
        )
        self.dock_voice_btn.connect("clicked", self._on_voice_toggle_clicked)
        self.dock_voice_btn.connect("enter-notify-event", self._on_dock_enter)
        dock_box.pack_start(self.dock_voice_btn, False, False, 0)

        for ico, tip, cb in (
            ("mail-reply-sender-symbolic", "Quick ask Tchiko (Middle-click)", lambda *_: self.show_quick_input()),
            ("view-reveal-symbolic", "Open chat window (Click)", lambda *_: self.on_toggle_chat()),
            ("utilities-system-monitor-symbolic", "Run System Doctor", lambda *_: self.on_quick_command("/doctor")),
            ("emblem-system-symbolic", "Settings (Double-click)", lambda *_: self.on_open_settings()),
        ):
            btn = ui.icon_button(ico, tip, pixel_size=13)
            btn.connect("clicked", cb)
            btn.connect("enter-notify-event", self._on_dock_enter)
            dock_box.pack_start(btn, False, False, 0)

        self.hover_dock_eb.add(dock_box)
        dock_box.show_all()
        self.hover_dock_eb.set_no_show_all(True)
        self.hover_dock_eb.hide()
        self.main_vbox.pack_start(self.hover_dock_eb, False, False, 0)

        # ── 3B. FAST INTERACTION QUICK-INPUT BAR ──────────────────────────────
        self.quick_pill = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        self.quick_pill.get_style_context().add_class("tchiko-quick-pill")
        self.quick_pill.set_halign(Gtk.Align.CENTER)

        self.quick_entry = Gtk.Entry()
        self.quick_entry.set_has_frame(False)
        self.quick_entry.get_style_context().add_class("tchiko-entry")
        self.quick_entry.set_width_chars(14)
        self.quick_entry.set_hexpand(True)
        self.quick_entry.set_placeholder_text("Ask Tchiko…")
        self.quick_entry.connect("activate", self._on_quick_entry_activate)
        self.quick_entry.connect("key-press-event", self._on_quick_entry_key_press)
        self.quick_pill.pack_start(self.quick_entry, True, True, 0)

        open_chat_btn = ui.icon_button("view-reveal-symbolic", "Open the chat window", pixel_size=14)
        open_chat_btn.connect("clicked", lambda *_: self.on_toggle_chat())
        self.quick_pill.pack_start(open_chat_btn, False, False, 0)

        close_quick_btn = ui.icon_button("window-close-symbolic", "Close (Esc)", pixel_size=13)
        close_quick_btn.connect("clicked", lambda *_: self.hide_quick_input())
        self.quick_pill.pack_start(close_quick_btn, False, False, 0)

        send_quick_btn = Gtk.Button()
        send_quick_btn.set_image(ui.icon("go-up-symbolic", 14))
        send_quick_btn.set_always_show_image(True)
        send_quick_btn.set_tooltip_text("Send (Enter) · Esc to close")
        send_quick_btn.set_valign(Gtk.Align.CENTER)
        send_quick_btn.set_margin_start(2)
        send_quick_btn.get_style_context().add_class("tchiko-send")
        send_quick_btn.connect("clicked", lambda *_: self._on_quick_entry_activate(self.quick_entry))
        self.quick_pill.pack_end(send_quick_btn, False, False, 0)

        self.quick_entry.show()
        open_chat_btn.show()
        close_quick_btn.show()
        send_quick_btn.show()
        self.quick_pill.set_no_show_all(True)
        self.quick_pill.hide()
        self.main_vbox.pack_start(self.quick_pill, False, False, 0)
        self.add(self.main_vbox)
        self._sync_bubble_state_ui()

    # ── Screen anchoring (keeps the pet stationary when bubble/dock toggles) ──
    def _on_window_size_allocate(self, _widget: Gtk.Widget, alloc: Gdk.Rectangle) -> None:
        if self._dragging:
            return
        size_key = (alloc.width, alloc.height)
        if size_key == self._last_reanchor_size:
            return
        self._last_reanchor_size = size_key
        GLib.idle_add(self._reanchor_to_pet)

    def _reanchor_to_pet(self) -> bool:
        if self._dragging or self._edge_hidden or self._sliding_edge or not self.get_realized():
            return False
        pet_alloc = self.event_box.get_allocation()
        win_alloc = self.get_allocation()
        if pet_alloc.width <= 0 or win_alloc.width <= 0:
            return False

        target_x = self._anchor_x - pet_alloc.x
        target_y = self._anchor_y - pet_alloc.y

        wx, wy, ww, wh = self._get_workarea(self._anchor_x, self._anchor_y)
        min_x = wx + 8
        max_x = max(min_x, wx + ww - win_alloc.width - 8)
        min_y = wy + 8
        max_y = max(min_y, wy + wh - win_alloc.height - 8)
        clamped_x = max(min_x, min(target_x, max_x))
        clamped_y = max(min_y, min(target_y, max_y))

        cur_x, cur_y = self.get_position()
        if abs(cur_x - clamped_x) >= 1 or abs(cur_y - clamped_y) >= 1:
            self.move(int(clamped_x), int(clamped_y))
        return False

    # ── Edge auto-hide ("peeking behind a wall") ──────────────────────────────
    def _compute_edge_target(self) -> Tuple[int, int]:
        """Return (side, edge_x) for the nearest horizontal screen edge (-1=left, +1=right)."""
        wx, _wy, ww, _wh = self._get_workarea(self._anchor_x, self._anchor_y)
        pet_cx = self._anchor_x + self._width / 2.0
        mon_cx = wx + ww / 2.0
        if pet_cx >= mon_cx:
            return 1, int(wx + ww - self._width)
        return -1, int(wx)

    def _should_auto_hide(self) -> bool:
        """Return True when Tchiko is idle and allowed to tuck behind the nearest screen edge."""
        ghost_cfg = self.config.data.get("ghost_widget", {})
        if not bool(ghost_cfg.get("auto_hide_edge", True)):
            return False
        if self._dragging or self._pet_hovered or self._dock_hovered or self._bubble_hovered:
            return False
        if self._voice_active:
            return False
        if self._agent_state in ("thinking", "executing", "alert"):
            return False
        if (
            self.quick_pill.get_visible()
            or self.bubble_eb.get_visible()
            or self.desktop_stop_btn.get_visible()
        ):
            return False
        return True

    def _touch_activity(self, wake: bool = True) -> None:
        """Record user/agent interaction and optionally slide Tchiko back out from the screen edge."""
        self._last_activity_ts = time.monotonic()
        if wake and self._edge_hidden:
            self._unhide_from_edge()

    def _hide_to_edge(self) -> None:
        """Slide Tchiko to the nearest horizontal screen edge so only ~25% peeks out."""
        if self._edge_hidden:
            return
        self._hide_hover_dock()
        side, edge_x = self._compute_edge_target()
        cur_x, _cur_y = self.get_position()
        self._edge_hidden = True
        self._peek_side = side
        self._edge_slide_start_x = int(cur_x)
        self._edge_slide_target_x = int(edge_x)
        self._edge_slide_progress = 0.0
        self._edge_slide_duration = 0.32
        self._sliding_edge = True
        self.renderer.peek_side = side
        self.renderer.target_peek = 1.0
        if self.renderer.state == "sleepy":
            self.renderer.state = "idle"

    def _unhide_from_edge(self) -> None:
        """Smoothly slide Tchiko back out from behind the screen edge to its anchored position."""
        if not self._edge_hidden and self.renderer.target_peek == 0.0:
            return
        self._edge_hidden = False
        self.renderer.target_peek = 0.0
        self._update_input_region(force_full=True)
        cur_x, _cur_y = self.get_position()
        self._edge_slide_start_x = int(cur_x)
        self._edge_slide_target_x = int(self._anchor_x)
        self._edge_slide_progress = 0.0
        self._edge_slide_duration = 0.26
        self._sliding_edge = True
        self.renderer.trigger_boop_squish()

    def _update_input_region(self, force_full: bool = False) -> None:
        """Clip window input hit-testing to the visible peeking quarter when edge-hidden."""
        if not self.get_realized():
            return
        if force_full or not self._edge_hidden or self._peek_side == 0:
            if self._input_region_clipped:
                try:
                    self.input_shape_combine_region(None)
                except Exception:
                    pass
                self._input_region_clipped = False
            return

        alloc = self.get_allocation()
        win_w = max(self._width, int(alloc.width))
        win_h = max(self._height, int(alloc.height))
        strip_w = max(32, int(round(self._width * 0.28)))
        rx = max(0, win_w - strip_w) if self._peek_side > 0 else 0
        try:
            region = cairo.Region(cairo.RectangleInt(rx, 0, strip_w, win_h))
            self.input_shape_combine_region(region)
            self._input_region_clipped = True
        except Exception:
            pass

    def set_live_vision_active(self, active: bool, detail: str = "") -> None:
        """Record Live Screen Stream state on the unified Live Mode indicator."""
        GLib.idle_add(self._apply_live_vision_active, active, detail)

    def _apply_live_vision_active(self, active: bool, _detail: str) -> bool:
        self._live_vision_active = bool(active)
        if active and self._voice_active:
            self.dock_voice_btn.set_tooltip_text("Live Mode ON (Voice + Screen + Control) · Click to turn off")
        return False

    def set_desktop_control_active(self, active: bool, label: str = "") -> None:
        """Show or hide the emergency stop pill while Tchiko is visually controlling the desktop."""
        GLib.idle_add(self._apply_desktop_control_active, active, label)

    def _apply_desktop_control_active(self, active: bool, label: str) -> bool:
        self._desktop_controlling = bool(active)
        if active:
            self._touch_activity(wake=True)
            self.desktop_stop_btn.set_label(f"⏹ Stop · {label[:26]}" if label else "⏹ Stop Desktop Control")
            self.desktop_stop_btn.set_no_show_all(False)
            self.desktop_stop_btn.show()
            self.desktop_stop_btn.set_no_show_all(True)
        elif self.desktop_stop_btn.get_visible():
            self.desktop_stop_btn.hide()
            self.resize(1, 1)
        self._sync_edge_vignette()
        return False

    def _sync_edge_vignette(self) -> None:
        if self._desktop_controlling:
            self._edge_vignette.set_state("controlling")
        elif getattr(self, "_voice_state_name", "") in ("hearing", "listening", "transcribing", "speaking", "controlling", "error"):
            self._edge_vignette.set_state(self._voice_state_name)
        elif self._agent_state in ("thinking", "executing", "alert"):
            self._edge_vignette.set_state(self._agent_state)
        else:
            self._edge_vignette.set_state("idle")

    # ── Live Voice UI state ───────────────────────────────────────────────────
    def _on_voice_toggle_clicked(self, *_args: Any) -> None:
        self.renderer.trigger_boop_squish()
        if self.on_toggle_voice is not None:
            self.on_toggle_voice()

    def set_voice_state(self, state: str, detail: str = "") -> None:
        """Update floating companion live-voice indicator, hover dock highlight, and renderer glow."""
        GLib.idle_add(self._apply_voice_state, state, detail)

    def set_voice_level(self, level: float) -> None:
        """Feed live mic/TTS RMS amplitude (0.0–1.0) into the pill's reactive BargeInWaveform."""
        clamped = max(0.0, min(1.0, float(level)))
        if hasattr(self, "voice_waveform"):
            GLib.idle_add(lambda v=clamped: (self.voice_waveform.set_level(v), False)[1])

    def _apply_voice_state(self, state: str, detail: str) -> bool:
        active = state not in ("off", "")
        self._voice_active = active
        self._voice_state_name = state if active else ""
        dock_ctx = self.dock_voice_btn.get_style_context()
        pill_ctx = self.voice_pill_btn.get_style_context()
        for cls in ("hearing", "transcribing", "speaking", "controlling", "error"):
            pill_ctx.remove_class(cls)

        if active:
            self._touch_activity(wake=True)
            dock_ctx.add_class("voice-active")
            self.dock_voice_btn.set_tooltip_text("Live Mode ON (Voice + Screen + Control) · Click to turn off")
            icons = {
                "listening": "🎙",
                "hearing": "●",
                "transcribing": "◌",
                "speaking": "◈",
                "controlling": "⌖",
                "error": "▲",
            }
            ico = icons.get(state, "🎙")
            self.voice_pill_btn.set_label(f"{ico} {detail or state.capitalize()}")
            if state in ("hearing", "transcribing", "speaking", "controlling", "error"):
                pill_ctx.add_class(state)
            self.voice_orb.set_state(state)
            self.voice_waveform.set_mode(state)
            self.voice_pill_row.set_no_show_all(False)
            self.voice_pill_row.show_all()
            self.voice_pill_row.set_no_show_all(True)
        else:
            dock_ctx.remove_class("voice-active")
            self.dock_voice_btn.set_tooltip_text("Toggle Live Mode (Voice + Screen Stream + Desktop Control)")
            self.voice_orb.set_state("ready")
            self.voice_waveform.set_mode("idle")
            if self.voice_pill_row.get_visible():
                self.voice_pill_row.hide()
                self.resize(1, 1)

        self.renderer.listening = state in ("listening", "hearing")
        if state == "speaking":
            self.renderer.speaking = True
        elif not self.bubble_eb.get_visible():
            self.renderer.speaking = False
        self._sync_edge_vignette()
        return False

    # ── Hover micro-dock ──────────────────────────────────────────────────────
    def _show_hover_dock(self) -> None:
        if self._dock_hide_timer is not None:
            GLib.source_remove(self._dock_hide_timer)
            self._dock_hide_timer = None
        if self.quick_pill.get_visible() or self._dragging:
            return
        if not self.hover_dock_eb.get_visible():
            self.hover_dock_eb.set_no_show_all(False)
            self.hover_dock_eb.show_all()
            self.hover_dock_eb.set_no_show_all(True)

    def _schedule_dock_hide(self) -> None:
        if self._dock_hide_timer is not None:
            GLib.source_remove(self._dock_hide_timer)
        self._dock_hide_timer = GLib.timeout_add(1200, self._maybe_hide_hover_dock)

    def _pointer_inside_dock_or_pet(self) -> bool:
        """Check actual pointer coordinates so the dock never hides while cursor is over Tchiko or dock buttons."""
        try:
            gdk_win = self.get_window()
            display = self.get_display()
            if gdk_win is None or display is None:
                return False
            seat = display.get_default_seat()
            pointer = seat.get_pointer() if seat is not None else None
            if pointer is None:
                return False
            _w, px, py, _mask = gdk_win.get_device_position(pointer)
            for widget in (self.event_box, self.hover_dock_eb):
                if not widget.get_visible():
                    continue
                a = widget.get_allocation()
                # Small 12px vertical padding bridges the gap between pet and dock
                if (a.x - 10) <= px <= (a.x + a.width + 10) and (a.y - 12) <= py <= (a.y + a.height + 12):
                    return True
        except Exception:
            pass
        return False

    def _maybe_hide_hover_dock(self) -> bool:
        self._dock_hide_timer = None
        if self._pet_hovered or self._dock_hovered or self._pointer_inside_dock_or_pet():
            # Keep checking gently until pointer actually moves away
            self._dock_hide_timer = GLib.timeout_add(500, self._maybe_hide_hover_dock)
            return False
        self._hide_hover_dock()
        return False

    def _hide_hover_dock(self) -> None:
        if self._dock_hide_timer is not None:
            GLib.source_remove(self._dock_hide_timer)
            self._dock_hide_timer = None
        if self.hover_dock_eb.get_visible():
            self.hover_dock_eb.hide()
            self.resize(1, 1)

    def _on_dock_enter(self, *_args: Any) -> bool:
        self._dock_hovered = True
        self._touch_activity(wake=True)
        if self._dock_hide_timer is not None:
            GLib.source_remove(self._dock_hide_timer)
            self._dock_hide_timer = None
        return False

    def _on_dock_leave(self, _widget: Gtk.Widget, event: Gdk.EventCrossing) -> bool:
        # Moving from the dock container onto one of its child buttons fires INFERIOR — ignore it!
        if event.detail == Gdk.NotifyType.INFERIOR:
            return False
        self._dock_hovered = False
        self._schedule_dock_hide()
        return False

    # ── Quick input bar ───────────────────────────────────────────────────────
    def toggle_quick_input(self) -> None:
        """Toggle the quick-input bar below Tchiko (triggered by middle-click or hover dock)."""
        if self.quick_pill.get_visible():
            self.hide_quick_input()
        else:
            self.show_quick_input()

    def show_quick_input(self) -> None:
        """Show and focus the quick-input bar below Tchiko."""
        self._touch_activity(wake=True)
        self._hide_hover_dock()
        self.quick_pill.set_no_show_all(False)
        self.quick_pill.show_all()
        self.quick_pill.set_no_show_all(True)
        self.set_accept_focus(True)
        self.present_with_time(Gdk.CURRENT_TIME)
        self.quick_entry.grab_focus()

    def hide_quick_input(self) -> None:
        """Hide the quick-input bar below Tchiko and shrink window bounds."""
        self.quick_pill.hide()
        self.resize(1, 1)

    def _on_quick_entry_key_press(self, _widget: Gtk.Widget, event: Gdk.EventKey) -> bool:
        if event.keyval == Gdk.KEY_Escape:
            self.hide_quick_input()
            return True
        return False

    def _on_quick_entry_activate(self, entry: Gtk.Entry) -> None:
        """Called when the user presses Enter in the quick input below Tchiko."""
        text = entry.get_text().strip()
        if not text:
            return
        entry.set_text("")
        self.hide_quick_input()
        self.renderer.trigger_boop_squish()
        self._agent_state = "thinking"
        self._sync_bubble_state_ui()
        self.renderer.set_emotion("thinking", duration=6.0)
        self.show_speech_bubble(
            f"<span foreground='{ui.TEXT_SECONDARY}'><i>Thinking…</i></span>", is_markup=True, auto_hide_sec=0
        )
        self.on_inline_prompt(text)

    # ── Speech bubble ─────────────────────────────────────────────────────────
    def _sync_bubble_state_ui(self) -> None:
        label_txt, css_cls = _STATE_META.get(self._agent_state, ("Ready", "ready"))
        ctx = self.bubble_dot.get_style_context()
        for cls in ("ready", "listening", "thinking", "executing", "alert", "muted"):
            ctx.remove_class(cls)
        ctx.add_class(css_cls)
        if hasattr(self, "bubble_orb"):
            self.bubble_orb.set_state(css_cls)
        self.bubble_state_lbl.set_text(f"·  {label_txt}")

    def show_watchdog_alert(self, msg: str, trace: str = "") -> None:
        """Display a watchdog alert with a 1-click Auto-Diagnose & Fix button."""
        self._last_watchdog_trace = trace or msg
        self.set_agent_state("alert")
        GLib.idle_add(self._apply_watchdog_alert, msg)

    def _apply_watchdog_alert(self, msg: str) -> bool:
        self._apply_speech_bubble(msg, False, 24)
        self.watchdog_action_row.set_no_show_all(False)
        self.watchdog_action_row.show_all()
        self.watchdog_action_row.set_no_show_all(True)
        return False

    def _on_watchdog_auto_fix(self, *_args: Any) -> None:
        trace = self._last_watchdog_trace or self._last_bubble_raw
        self.watchdog_action_row.hide()
        self.renderer.set_emotion("thinking", duration=4.0)
        self.on_inline_prompt(
            f"Watchdog detected a system anomaly. Diagnose root cause and propose or apply a safe fix:\n```text\n{trace[:2000]}\n```"
        )

    def show_speech_bubble(
        self, text: str, is_markup: bool = False, auto_hide_sec: int = 22
    ) -> None:
        """Show or update the talking speech bubble above Tchiko."""
        GLib.idle_add(self._apply_speech_bubble, text, is_markup, auto_hide_sec)

    def _apply_speech_bubble(self, text: str, is_markup: bool, auto_hide_sec: int) -> bool:
        if not self.config.data.get("ghost_widget", {}).get("show_speech_bubble", True):
            return False
        self._touch_activity(wake=True)
        self.watchdog_action_row.hide()
        self._last_bubble_raw = text
        self.bubble_label.set_markup(text if is_markup else self._format_bubble_pango(text))
        self.renderer.speaking = True
        self._sync_bubble_state_ui()

        # Keep the newest text in view while a reply streams in.
        def _scroll_bubble_to_end() -> bool:
            if getattr(self, "_destroyed", False):
                return False
            adj = self.bubble_scroll.get_vadjustment()
            if adj is not None:
                adj.set_value(max(0.0, adj.get_upper() - adj.get_page_size()))
            return False

        GLib.idle_add(_scroll_bubble_to_end)

        self.bubble_eb.set_no_show_all(False)
        self.bubble_eb.show_all()
        self.bubble_eb.set_no_show_all(True)

        if self._bubble_hide_timer is not None:
            GLib.source_remove(self._bubble_hide_timer)
            self._bubble_hide_timer = None

        if auto_hide_sec > 0:
            self._bubble_hide_timer = GLib.timeout_add_seconds(
                auto_hide_sec, self._on_bubble_timeout
            )
        return False

    def hide_speech_bubble(self) -> None:
        if self._bubble_hide_timer is not None:
            GLib.source_remove(self._bubble_hide_timer)
            self._bubble_hide_timer = None
        self.renderer.speaking = False
        self.bubble_eb.hide()
        self.resize(1, 1)

    def _on_bubble_timeout(self) -> bool:
        if self._bubble_hovered:
            # Keep open while the user's cursor is hovering over the bubble
            return True
        self._bubble_hide_timer = None
        self.renderer.speaking = False
        self.bubble_eb.hide()
        self.resize(1, 1)
        return False

    def _on_bubble_enter(self, *_args: Any) -> bool:
        self._bubble_hovered = True
        self._touch_activity(wake=False)
        return False

    def _on_bubble_leave(self, *_args: Any) -> bool:
        self._bubble_hovered = False
        return False

    def _on_copy_bubble(self, btn: Gtk.Button) -> None:
        # A fenced code block (an SSH key, a command) is what people want on the clipboard.
        to_copy = ui.first_code_block(self._last_bubble_raw) or ui.strip_hidden_blocks(self._last_bubble_raw).strip()
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(to_copy, -1)
        ui.flash_button_icon(btn)

    @staticmethod
    def _format_bubble_pango(raw_text: str) -> str:
        """Render a Markdown reply as compact Pango markup for the speech bubble."""
        return ui.streaming_markup(raw_text, compact=True) or " "

    # ── Rendering & state ─────────────────────────────────────────────────────
    def _render_frame(self) -> None:
        ghost_cfg = self.config.data.get("ghost_widget", {})
        self.image.refresh(
            self._width, ghost_cfg.get("theme", "phantom_cyan"), float(ghost_cfg.get("opacity", 0.98)),
        )

    def set_agent_state(self, state: str, _speech: Optional[str] = None) -> None:
        """Update Tchiko pet animation state."""
        GLib.idle_add(self._apply_state, state)

    def _apply_state(self, state: str) -> bool:
        self._agent_state = state
        if state not in ("idle", "sleepy"):
            self._touch_activity(wake=True)
        self._sync_bubble_state_ui()
        duration = 0.0 if state in ("idle", "thinking", "executing") else 4.2
        self.renderer.set_emotion(state, duration=duration)
        self._sync_edge_vignette()
        self._render_frame()
        return False

    def _on_config_updated(self, new_data: Dict[str, Any]) -> None:
        if threading.current_thread() is not threading.main_thread():
            GLib.idle_add(self._on_config_updated, new_data)
            return
        ghost_cfg = new_data.get("ghost_widget", {})
        size = int(ghost_cfg.get("size", 150))
        theme = str(ghost_cfg.get("theme", "phantom_cyan"))
        opacity = float(ghost_cfg.get("opacity", 0.96))
        anim_speed = float(ghost_cfg.get("animation_speed", 1.0))
        always_top = bool(ghost_cfg.get("always_on_top", True))
        visual_tuple = (theme, size, opacity, anim_speed)
        visual_changed = visual_tuple != getattr(self, "_ghost_visual_tuple", None)
        self._ghost_visual_tuple = visual_tuple

        self._width = size + 36
        self._height = size + 36
        self.set_keep_above(always_top)
        if ghost_cfg.get("stick_all_workspaces", True):
            self.stick()
        else:
            self.unstick()

        # Respect external position reset (e.g. from Settings)
        cfg_x = int(ghost_cfg.get("position_x", self._anchor_x))
        cfg_y = int(ghost_cfg.get("position_y", self._anchor_y))
        if abs(cfg_x - self._anchor_x) > 2 or abs(cfg_y - self._anchor_y) > 2:
            self._anchor_x = cfg_x
            self._anchor_y = cfg_y
            self._touch_activity(wake=True)
            GLib.idle_add(self._reanchor_to_pet)

        if not bool(ghost_cfg.get("auto_hide_edge", True)) and self._edge_hidden:
            self._unhide_from_edge()

        if visual_changed:
            self._render_frame()

    def _on_frame(self, _widget: Gtk.Widget, frame_clock: Gdk.FrameClock) -> bool:
        now = frame_clock.get_frame_time()
        elapsed = (now - self._last_frame_us) / 1_000_000
        self._last_frame_us = now
        return self._on_tick(min(elapsed, 0.05) if 0 < elapsed < 1 else 1 / 60)

    def _on_tick(self, dt: float = 0.036) -> bool:
        ghost_cfg = self.config.data.get("ghost_widget", {})
        speed = float(ghost_cfg.get("animation_speed", 1.0))
        self._shake_energy = max(0.0, self._shake_energy - 1.5 * dt / 0.036)

        # Auto-hide to nearest horizontal screen edge after idle timeout
        if not self._edge_hidden and self._should_auto_hide():
            delay = max(3.0, float(ghost_cfg.get("auto_hide_delay", 15)))
            if (time.monotonic() - self._last_activity_ts) >= delay:
                self._hide_to_edge()

        # Smoothly slide window horizontally to/from the wall edge
        if self._sliding_edge and not self._dragging:
            self._edge_slide_progress = min(
                1.0, self._edge_slide_progress + dt / max(0.05, self._edge_slide_duration)
            )
            ease = 1.0 - (1.0 - self._edge_slide_progress) ** 3
            nx = int(round(self._edge_slide_start_x + (self._edge_slide_target_x - self._edge_slide_start_x) * ease))
            self.move(nx, int(self._anchor_y))
            if self._edge_slide_progress >= 1.0:
                self._sliding_edge = False
                if self._edge_hidden:
                    self._update_input_region(force_full=False)
                else:
                    self._update_input_region(force_full=True)
                    self._reanchor_to_pet()
        elif self._edge_hidden and not self._input_region_clipped and self.renderer.peek_progress >= 0.85:
            self._update_input_region(force_full=False)

        self.renderer.step(dt, speed=speed)
        self._anim_tick = int(getattr(self, "_anim_tick", 0)) + 1
        if self._should_render_anim_frame():
            self._render_frame()
        return True

    def _should_render_anim_frame(self) -> bool:
        """Keep smooth ~60 FPS motion; only throttle when tucked at the edge or sleepy."""
        if self._pet_hovered or self._dragging or self._sliding_edge:
            return True
        if self._edge_hidden and abs(self.renderer.peek_progress - self.renderer.target_peek) <= 0.02:
            return self._anim_tick % 4 == 0
        if self.renderer.state == "sleepy" and self._agent_state == "sleepy":
            return self._anim_tick % 2 == 0
        return True

    # ── Pointer interactions ──────────────────────────────────────────────────
    def _on_enter_notify(self, _widget: Gtk.Widget, event: Gdk.EventCrossing) -> bool:
        self._pet_hovered = True
        self._touch_activity(wake=True)
        self.renderer.hovered = True
        self._last_local_x = event.x
        self._last_local_y = event.y
        if self.renderer.state == "sleepy":
            self.renderer.set_emotion("happy", duration=2.0)
        self._show_hover_dock()
        return False

    def _on_leave_notify(self, _widget: Gtk.Widget, _event: Gdk.EventCrossing) -> bool:
        self._pet_hovered = False
        self._touch_activity(wake=False)
        self.renderer.hovered = False
        self.renderer.target_look_x = 0.0
        self.renderer.target_look_y = 0.0
        self._schedule_dock_hide()
        return False

    def _on_scroll_event(self, _widget: Gtk.Widget, event: Gdk.EventScroll) -> bool:
        """Scroll wheel on Tchiko cycles through pet moods."""
        self._touch_activity(wake=True)
        if event.direction in (Gdk.ScrollDirection.UP, Gdk.ScrollDirection.RIGHT):
            self._emotion_idx = (self._emotion_idx + 1) % len(EMOTION_LIST)
        else:
            self._emotion_idx = (self._emotion_idx - 1) % len(EMOTION_LIST)
        chosen = EMOTION_LIST[self._emotion_idx]
        self.renderer.set_emotion(chosen, duration=6.0)
        return True

    def _on_motion_notify(self, widget: Gtk.Widget, event: Gdk.EventMotion) -> bool:
        self._touch_activity(wake=True)
        alloc = widget.get_allocation()
        if alloc.width > 0 and alloc.height > 0:
            self.renderer.target_look_x = (event.x - alloc.width / 2.0) / (alloc.width / 2.0)
            self.renderer.target_look_y = (event.y - alloc.height / 2.0) / (alloc.height / 2.0)

        if self._dragging:
            step_dx = event.x_root - self._last_root_x
            step_dy = event.y_root - self._last_root_y
            self._last_root_x = event.x_root
            self._last_root_y = event.y_root

            self.renderer.apply_drag_velocity(step_dx, step_dy)
            speed_mag = math.hypot(step_dx, step_dy)
            if speed_mag > 26.0:
                self._shake_energy += speed_mag * 0.32
                if self._shake_energy > 85.0:
                    self.renderer.set_emotion("wing_slash", duration=2.5)
                    self._shake_energy = 0.0

            dx = int(event.x_root - self._press_root_x)
            dy = int(event.y_root - self._press_root_y)
            if abs(dx) > 4 or abs(dy) > 4:
                self._drag_moved = True
                self._hide_hover_dock()
                display = self.get_display()
                if display is not None and "Wayland" in type(display).__name__:
                    # GNOME Wayland ignores client window.move(); hand the drag to the compositor.
                    self._dragging = False
                    self.begin_move_drag(1, int(event.x_root), int(event.y_root), event.time)
                    return True
                new_x = max(0, self._win_start_x + dx)
                new_y = max(0, self._win_start_y + dy)
                self.move(new_x, new_y)
        else:
            pet_dist = math.hypot(event.x - self._last_local_x, event.y - self._last_local_y)
            self._last_local_x = event.x
            self._last_local_y = event.y
            if 2.0 < pet_dist < 45.0:
                self.renderer.register_petting(pet_dist)
        return True

    def _cancel_chat_click(self, *_args: Any) -> None:
        if self._chat_click_timer:
            GLib.source_remove(self._chat_click_timer)
            self._chat_click_timer = 0

    def _open_chat_on_single_click(self) -> bool:
        self._chat_click_timer = 0
        self.on_toggle_chat()
        return False

    def _on_button_press(self, _widget: Gtk.Widget, event: Gdk.EventButton) -> bool:
        self._touch_activity(wake=True)
        self.renderer.trigger_boop_squish()
        if event.button == 1:
            if event.type == Gdk.EventType._2BUTTON_PRESS:
                self._cancel_chat_click()
                self._dragging = False
                self.renderer.set_emotion("excited", duration=3.0)
                self.on_open_settings()
                return True
            self._dragging = True
            self._sliding_edge = False
            self._drag_moved = False
            self._press_root_x = event.x_root
            self._press_root_y = event.y_root
            self._last_root_x = event.x_root
            self._last_root_y = event.y_root
            win_x, win_y = self.get_position()
            self._win_start_x = win_x
            self._win_start_y = win_y
            return True
        elif event.button == 2:
            if event.type == Gdk.EventType.BUTTON_PRESS:
                self.renderer.set_emotion("happy", duration=2.5)
                self.toggle_quick_input()
            return True
        elif event.button == 3:
            self._show_context_menu(event)
            return True
        return False

    def _on_button_release(self, _widget: Gtk.Widget, event: Gdk.EventButton) -> bool:
        self._touch_activity(wake=False)
        if event.button == 1 and self._dragging:
            self._dragging = False
            if self._drag_moved:
                win_x, win_y = self.get_position()
                pet_alloc = self.event_box.get_allocation()
                self._anchor_x = int(win_x + max(0, pet_alloc.x))
                self._anchor_y = int(win_y + max(0, pet_alloc.y))
                ghost_cfg = self.config.data.setdefault("ghost_widget", {})
                ghost_cfg["position_x"] = self._anchor_x
                ghost_cfg["position_y"] = self._anchor_y
                self.config.save(notify=False)
                if self.renderer.state not in ("wing_slash", "roar"):
                    self.renderer.set_emotion("happy", duration=2.0)
            else:
                self.renderer.set_emotion("happy", duration=2.2)
                # GTK emits a full press/release before the double-click
                # signal. Don't map Chat and start its probes under Settings.
                self._cancel_chat_click()
                delay = self.get_settings().get_property("gtk-double-click-time")
                self._chat_click_timer = GLib.timeout_add(delay, self._open_chat_on_single_click)
            return True
        return False

    def _show_context_menu(self, event: Gdk.EventButton) -> None:
        menu = Gtk.Menu()

        def _item(parent: Gtk.Menu, text: str, handler: Callable[[], None]) -> None:
            entry = Gtk.MenuItem(label=text)
            entry.connect("activate", lambda *_: handler())
            parent.append(entry)

        def _submenu(text: str) -> Gtk.Menu:
            holder = Gtk.MenuItem(label=text)
            sub = Gtk.Menu()
            holder.set_submenu(sub)
            menu.append(holder)
            return sub

        _item(menu, "Ask Tchiko…", self.toggle_quick_input)
        if self.on_toggle_voice is not None:
            live_item = Gtk.CheckMenuItem(label="Live Mode (Voice + Screen + Control)")
            live_item.set_active(self._voice_active or self._live_vision_active)
            live_item.connect("toggled", lambda _w: self.on_toggle_voice and self.on_toggle_voice())
            menu.append(live_item)
        _item(menu, "Diagnose Clipboard", self._diagnose_clipboard)
        _item(menu, "Open chat window", self.on_toggle_chat)
        menu.append(Gtk.SeparatorMenuItem())

        actions = _submenu("Quick actions")
        for text, cmd in QUICK_ACTIONS:
            _item(actions, text, lambda c=cmd: self.on_quick_command(c))

        moods = _submenu("Moods")
        for mood_key, mood_label in ui.MOOD_NAMES:
            _item(moods, mood_label, lambda mk=mood_key: self.renderer.set_emotion(mk, duration=7.0))

        coats = _submenu("Coat")
        current = self.config.data.get("ghost_widget", {}).get("theme", "phantom_cyan")
        for theme_key, coat_name in ui.COAT_NAMES:
            coat_item = Gtk.CheckMenuItem(label=coat_name)
            coat_item.set_draw_as_radio(True)
            coat_item.set_active(theme_key == current)
            coat_item.connect("activate", lambda _w, tk=theme_key: self._set_theme(tk))
            coats.append(coat_item)

        voices_sub = _submenu("Voice")
        cur_voice = self.config.data.get("voice", {}).get("voice", "female-american-english")
        for v_key, v_label in VOICE_CHOICES[:14]:
            v_item = Gtk.CheckMenuItem(label=v_label)
            v_item.set_draw_as_radio(True)
            v_item.set_active(v_key == cur_voice)
            v_item.connect("activate", lambda w, vk=v_key: w.get_active() and self._set_voice(vk))
            voices_sub.append(v_item)

        menu.append(Gtk.SeparatorMenuItem())
        auto_hide_item = Gtk.CheckMenuItem(label="Auto-hide to screen edge")
        auto_hide_item.set_active(bool(self.config.data.get("ghost_widget", {}).get("auto_hide_edge", True)))
        auto_hide_item.connect("toggled", self._on_toggle_auto_hide_menu)
        menu.append(auto_hide_item)
        perm_item = Gtk.CheckMenuItem(label="Full system access")
        perm_item.set_active(self.config.is_all_permissions_approved())
        perm_item.connect("toggled", lambda item: self.config.set_all_permissions(item.get_active()))
        menu.append(perm_item)
        _item(menu, "Settings…", self.on_open_settings)
        if self.on_open_environment is not None:
            _item(menu, "Environment…", self.on_open_environment)
        if self.on_open_remote is not None:
            _item(menu, "Remote Control (Tchiko RC)…", self.on_open_remote)

        menu.append(Gtk.SeparatorMenuItem())
        _item(menu, "Quit Tchiko", self.on_quit)

        menu.show_all()
        menu.popup_at_pointer(event)

    def _on_toggle_auto_hide_menu(self, item: Gtk.CheckMenuItem) -> None:
        enabled = item.get_active()
        self.config.data.setdefault("ghost_widget", {})["auto_hide_edge"] = enabled
        self.config.save(notify=True)
        if not enabled and self._edge_hidden:
            self._unhide_from_edge()

    def _set_theme(self, theme_key: str) -> None:
        if theme_key in THEMES:
            self.config.data.setdefault("ghost_widget", {})["theme"] = theme_key
            self.config.save(notify=True)
            self.renderer.set_emotion("roar", duration=2.5)

    def _set_voice(self, voice_key: str) -> None:
        self.config.data.setdefault("voice", {})["voice"] = voice_key
        self.config.save(notify=True)
        self.renderer.set_emotion("happy", duration=2.0)

    def _diagnose_clipboard(self) -> None:
        """Grab text from the X11/Wayland clipboard and send it to Tchiko for instant diagnosis."""
        for sel in (Gdk.SELECTION_CLIPBOARD, Gdk.SELECTION_PRIMARY):
            clip = Gtk.Clipboard.get(sel)
            txt = (clip.wait_for_text() or "").strip()
            if txt:
                self.renderer.set_emotion("thinking", duration=3.0)
                self.on_inline_prompt(
                    f"Diagnose and explain how to fix this error/output from my clipboard:\n```text\n{txt[:2500]}\n```"
                )
                return
        self.show_speech_bubble("Clipboard is empty — copy an error or command output first.", auto_hide_sec=5)

    def _on_drag_data_received(
        self,
        _widget: Gtk.Widget,
        _drag_context: Gdk.DragContext,
        _x: int,
        _y: int,
        data: Gtk.SelectionData,
        _info: int,
        _time: int,
    ) -> None:
        """Handle files, directories, or text dropped onto Tchiko."""
        self._touch_activity(wake=True)
        from pathlib import Path
        from urllib.parse import unquote, urlparse

        uris = data.get_uris()
        if uris:
            first_path = Path(unquote(urlparse(uris[0]).path))
            self.renderer.trigger_boop_squish()
            if first_path.is_dir():
                self.on_inline_prompt(
                    f"cd {first_path} — switch working directory to `{first_path}` and give a concise project summary."
                )
            elif first_path.suffix.lower() in (".log", ".dmp", ".txt", ".out", ".err"):
                self.on_inline_prompt(f"Inspect `{first_path}` for errors or crash traces and summarize the root cause.")
            elif first_path.suffix.lower() in (".sh", ".bash", ".zsh", ".py", ".yaml", ".yml", ".service"):
                self.on_inline_prompt(
                    f"Perform a security and reliability audit of `{first_path}`, highlighting any risky patterns or bugs."
                )
            else:
                self.on_inline_prompt(f"Inspect `{first_path}` and summarize what it does or any issues.")
            return

        dropped_text = (data.get_text() or "").strip()
        if dropped_text:
            self.renderer.trigger_boop_squish()
            self.on_inline_prompt(f"Analyze this dropped snippet:\n```text\n{dropped_text[:2500]}\n```")
