"""Tchiko chat & system window (`tchiko/assistant_window.py`).

Three views behind a segmented switcher in the header bar:

- **Chat** — a centred conversation column. Your messages sit right in soft bubbles; Tchiko's
  replies are unboxed, with a live activity chip while it works, rendered Markdown, code cards
  with one-click copy, and a footer showing how many tools ran and how long it took.
  A collapsible right-hand Live Mode monitor sidebar shows whether speech, voice, vision and
  the other Live Mode services are actually up, lets you launch down services directly, and
  displays the step-by-step Live Mode log.
- **System** — host summary, live CPU / memory / disk ring gauges, the full-access switch and
  one-click sysadmin actions.
- **Activity** — a timeline of every thought and tool call the agent made.

All styling comes from `tchiko/ui_theme.py`.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime
import html
import inspect
import os
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from . import ui_theme as ui
from .agent_engine import TchikoAgentEngine
from .brain_view import BrainView
from .config_manager import ConfigManager
from .conversation import parse_ask_user_tag, strip_ask_user_tags
from .live_monitor import (
    LIVE_LOG,
    LiveLogEntry,
    RequirementStatus,
    probe_live_requirements,
    runtime_view_from_controller,
    status_display_text,
)
from .live_monitor_sidebar import LiveMonitorSidebar
from .svg_ghost_renderer import SvgGhostRenderer
from .system_tools import LinuxSystemToolkit

SSH_KEY_PROMPT = "create an ssh key for my remote hetzner server in OpenSSH format"

# (icon, title, description, prompt)
STARTERS: List[Tuple[str, str, str, str]] = [
    ("utilities-system-monitor-symbolic", "Run a health check", "CPU, memory, disk, services and ports", "/doctor"),
    ("network-wired-symbolic", "See what's listening", "Open ports and the processes behind them", "check listening ports"),
    ("dialog-password-symbolic", "Create an SSH key", "Ed25519 keypair, public key copied for you", SSH_KEY_PROMPT),
    ("document-open-recent-symbolic", "What do you remember?", "Working directory, notes and last results", "/memory"),
]

QUICK_ACTIONS: List[Tuple[str, str, str, str]] = [
    ("utilities-system-monitor-symbolic", "System doctor", "Full health audit", "/doctor"),
    ("view-list-symbolic", "Top processes", "By CPU and memory", "/procs"),
    ("network-wired-symbolic", "Listening ports", "Sockets and owners", "check listening ports"),
    ("package-x-generic-symbolic", "Docker containers", "Running and stopped", "check docker containers"),
    ("applications-engineering-symbolic", "Dev tool versions", "python, node, git and more", "check installed tools versions"),
    ("dialog-password-symbolic", "New SSH key", "Ed25519, OpenSSH format", SSH_KEY_PROMPT),
]

SLASH_MENU: List[Tuple[str, str]] = [
    ("Adaptive Brain status", "/brain"),
    ("Consolidate Brain now", "/brain sync"),
    ("System doctor", "/doctor"),
    ("Learned experiences", "/experiences"),
    ("Learn from last task", "/learn"),
    ("System report", "/sysinfo"),
    ("Top processes", "/procs"),
    ("Listening ports", "check listening ports"),
    ("Desktop files", "/files ~/Desktop"),
    ("Memory and notes", "/memory"),
    ("Permission policy", "/permissions"),
    ("Help", "/help"),
]

MAX_TIMELINE_ROWS = 400
_MAX_TRACKED_LIVE_TIDS = 512
_TASK_SEQ_INIT_LOCK = threading.Lock()


@dataclass
class _ReplyTask:
    """Isolated UI state for one concurrently executing prompt in the chat feed."""

    task_id: int
    prompt: str
    from_voice: bool
    stream_label: Gtk.Label
    content: Gtk.Box
    chip_row: Gtk.Box
    chip_label: Gtk.Label
    footer: Gtk.Box
    meta: Gtk.Label
    chip_orb: Optional[ui.StateOrb] = None
    chip_box: Optional[Gtk.Box] = None
    started: float = field(default_factory=time.monotonic)
    tokens: List[str] = field(default_factory=list)
    flush_id: Optional[int] = None
    tools: int = 0
    steps: List[Tuple[str, str]] = field(default_factory=list)
    pending_clarification: Optional[Dict[str, Any]] = None
    pending_exp_events: List[Dict[str, Any]] = field(default_factory=list)


class _ChatColumn(Gtk.Box):
    """Pure C-backed chat column (avoids Python do_get_preferred_width trampolines)."""

    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.set_halign(Gtk.Align.FILL)
        self.set_hexpand(True)
        self.set_margin_start(24)
        self.set_margin_end(24)


class TchikoAssistantWindow(Gtk.Window):
    """Chat, system overview and agent activity for Tchiko."""

    def __init__(
        self,
        config: ConfigManager,
        toolkit: LinuxSystemToolkit,
        engine: TchikoAgentEngine,
        on_open_settings: Callable[[], None],
        on_ghost_state: Callable[[str, Optional[str]], None],
        on_open_remote: Optional[Callable[[], None]] = None,
        on_toggle_voice: Optional[Callable[[], None]] = None,
        on_response_done: Optional[Callable[[str, str, bool], None]] = None,
        on_tool_progress: Optional[Callable[[str, str], None]] = None,
        on_response_token: Optional[Callable[[int, str, bool], None]] = None,
    ) -> None:
        super().__init__(title="Tchiko")
        self.config = config
        self.toolkit = toolkit
        self.engine = engine
        self.on_open_settings = on_open_settings
        self.on_ghost_state = on_ghost_state
        self.on_open_remote = on_open_remote
        self.on_toggle_voice = on_toggle_voice
        self.on_response_done = on_response_done
        self.on_tool_progress = on_tool_progress
        self.on_response_token = on_response_token
        self._last_prompt_text = ""
        self._last_prompt_from_voice = False

        self._mini_renderer = SvgGhostRenderer()
        self._bubble_listener: Optional[Callable[[str], None]] = None
        self._approve_cb: Optional[Callable[[], None]] = None
        self._deny_cb: Optional[Callable[[], None]] = None
        self._approval_queue: List[Tuple[str, Callable[[], None], Callable[[], None]]] = []

        # Active concurrent reply tasks (supports multiple parallel jobs at once).
        self._task_seq = 0
        self._task_seq_lock = threading.Lock()
        self._active_tasks: Dict[int, _ReplyTask] = {}
        self._task_done_callbacks: Dict[int, Callable[[str, str, bool], None]] = {}
        self._task_tool_callbacks: Dict[int, Callable[[str, str], None]] = {}
        self._live_submitted_tids: OrderedDict[int, bool] = OrderedDict()
        self._live_bound_tids: OrderedDict[int, bool] = OrderedDict()
        self._aborted_live_tids: set[int] = set()
        self._destroyed = False
        self._welcome: Optional[Gtk.Widget] = None
        self._welcome_avatar: Optional[ui.AvatarImage] = None
        self._live_mode: Any = None
        self._live_probe_busy = False
        self._live_probe_pending = False
        self._last_probe_active = False
        self._live_status_rows: List[RequirementStatus] = []
        self._live_log_seq = 0
        self._log_sync_lock = threading.Lock()
        self._log_sync_pending = False
        self._live_monitor_expanded = True

        ui.apply_theme()
        self.get_style_context().add_class("tchiko-window")
        ui.enable_frosted_window(self)
        self.set_default_size(1180, 740)
        self.set_size_request(480, 420)
        self.set_resizable(True)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_keep_above(True)
        self.connect("delete-event", self._on_delete_event)
        self.connect("key-press-event", self._on_window_key_press)

        LIVE_LOG.attach_logging()
        LIVE_LOG.subscribe(self._on_live_log_entry)
        self._build_body()
        self._build_headerbar()

        self.config.subscribe(self._on_config_changed)
        self._on_config_changed(self.config.data)

        self._avatar_frame_us = 0
        self.add_tick_callback(self._tick_avatars)
        self._telemetry_busy = False
        self._telemetry_timer_id: Optional[int] = GLib.timeout_add_seconds(3, self._refresh_telemetry)
        self.stack.connect("notify::visible-child", lambda *_: self._refresh_telemetry())
        self.connect("destroy", self._on_live_monitor_destroy)
        self.connect("show", self._on_live_monitor_window_show)
        self._live_monitor_timer_id: Optional[int] = GLib.timeout_add_seconds(2, self._tick_live_monitor)

    def _get_task_seq_lock(self) -> threading.Lock:
        lock = getattr(self, "_task_seq_lock", None)
        if lock is not None:
            return lock
        with _TASK_SEQ_INIT_LOCK:
            lock = getattr(self, "_task_seq_lock", None)
            if lock is None:
                lock = threading.Lock()
                self._task_seq_lock = lock
            return lock

    @staticmethod
    def _record_bounded_tid(store: OrderedDict[int, bool], tid: int) -> None:
        store[tid] = True
        store.move_to_end(tid)
        while len(store) > _MAX_TRACKED_LIVE_TIDS:
            store.popitem(last=False)

    def _mark_live_submitted_tid_locked(self, tid: int) -> None:
        submitted = getattr(self, "_live_submitted_tids", None)
        if submitted is None:
            submitted = OrderedDict()
            self._live_submitted_tids = submitted
        self._record_bounded_tid(submitted, tid)

    def _mark_live_bound_tid_locked(self, tid: int) -> None:
        bound = getattr(self, "_live_bound_tids", None)
        if bound is None:
            bound = OrderedDict()
            self._live_bound_tids = bound
        self._record_bounded_tid(bound, tid)

    # ── Window chrome ────────────────────────────────────────────────────────
    def _on_delete_event(self, _widget: Gtk.Widget, _event: Any) -> bool:
        self.hide()
        return True

    def _on_window_key_press(self, _widget: Gtk.Widget, event: Gdk.EventKey) -> bool:
        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(event.state & Gdk.ModifierType.SHIFT_MASK)
        if ctrl and shift and event.keyval in (Gdk.KEY_L, Gdk.KEY_l):
            self._toggle_live_monitor()
            return True
        if ctrl and event.keyval in (Gdk.KEY_k, Gdk.KEY_K):
            self._open_command_palette()
            return True
        if ctrl and event.keyval == Gdk.KEY_slash:
            from .command_palette import show_shortcuts_dialog

            show_shortcuts_dialog(self)
            return True
        if ctrl and event.keyval == Gdk.KEY_b:
            self._toggle_history_sidebar()
            return True
        if ctrl and event.keyval in (Gdk.KEY_n, Gdk.KEY_l):
            self._on_new_chat()
            return True
        if ctrl and event.keyval == Gdk.KEY_comma:
            self.on_open_settings()
            return True
        if event.keyval == Gdk.KEY_Escape and self.stack.get_visible_child_name() == "chat":
            self.prompt_entry.grab_focus()
            return True
        return False

    def _build_headerbar(self) -> None:
        hbar = Gtk.HeaderBar()
        hbar.set_show_close_button(True)
        hbar.get_style_context().add_class("tchiko-titlebar")

        brand = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=9)
        self.sidebar_toggle_btn = ui.icon_button("open-menu-symbolic", "Toggle chat history sidebar (Ctrl+B)", pixel_size=15)
        self.sidebar_toggle_btn.connect("clicked", lambda *_: self._toggle_history_sidebar())
        brand.pack_start(self.sidebar_toggle_btn, False, False, 0)
        self.mini_avatar_img = ui.AvatarImage(self._mini_renderer, 34)
        brand.pack_start(self.mini_avatar_img, False, False, 0)
        name_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        name_box.set_valign(Gtk.Align.CENTER)
        name_lbl = Gtk.Label(xalign=0.0)
        name_lbl.set_markup(f"<span weight='bold' foreground='{ui.TEXT}'>Tchiko</span>")
        self.status_lbl = Gtk.Label(xalign=0.0)
        self.status_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self.status_lbl.set_max_width_chars(24)
        name_box.pack_start(name_lbl, False, False, 0)
        name_box.pack_start(self.status_lbl, False, False, 0)
        brand.pack_start(name_box, False, False, 0)
        hbar.pack_start(brand)
        self._set_status("idle", "Ready")

        switcher = Gtk.StackSwitcher()
        switcher.set_stack(self.stack)
        switcher.get_style_context().add_class("tchiko-segmented")
        hbar.set_custom_title(switcher)

        self.live_monitor_header_btn = ui.icon_button(
            "utilities-system-monitor-symbolic",
            "Toggle Live Monitor sidebar (Ctrl+Shift+L)",
            pixel_size=15,
        )
        self.live_monitor_header_btn.connect("clicked", lambda *_: self._toggle_live_monitor())
        hbar.pack_end(self.live_monitor_header_btn)

        settings_btn = ui.icon_button("emblem-system-symbolic", "Settings")
        settings_btn.connect("clicked", lambda *_: self.on_open_settings())
        hbar.pack_end(settings_btn)

        new_btn = ui.icon_button("document-new-symbolic", "New chat")
        new_btn.connect("clicked", self._on_new_chat)
        hbar.pack_end(new_btn)

        palette_btn = ui.icon_button("edit-find-symbolic", "Command palette (Ctrl+K)", pixel_size=14)
        palette_btn.connect("clicked", lambda *_: self._open_command_palette())
        hbar.pack_end(palette_btn)

        self.rc_pill: Optional[Gtk.Button] = None
        if self.on_open_remote is not None:
            self.rc_pill = Gtk.Button(label="RC")
            self.rc_pill.set_valign(Gtk.Align.CENTER)
            self.rc_pill.set_tooltip_text("Pair & connect Tchiko RC (Remote Control)")
            self.rc_pill.get_style_context().add_class("tchiko-pill")
            self.rc_pill.connect("clicked", lambda *_: self.on_open_remote and self.on_open_remote())
            hbar.pack_end(self.rc_pill)

        self.perm_pill = Gtk.Button(label="Full access")
        self.perm_pill.set_valign(Gtk.Align.CENTER)
        self.perm_pill.get_style_context().add_class("tchiko-pill")
        self.perm_pill.connect("clicked", lambda *_: self.on_open_settings())
        hbar.pack_end(self.perm_pill)

        self.set_titlebar(hbar)
        self._update_avatars()

    def set_remote_connected(self, connected: bool, device_name: str = "") -> None:
        """Update the Tchiko RC header pill with live connection status."""
        if getattr(self, "_destroyed", False):
            return
        if self.rc_pill is None:
            return
        ctx = self.rc_pill.get_style_context()
        ctx.remove_class("ok")
        if connected:
            ctx.add_class("ok")
            self.rc_pill.set_label("●  RC")
            self.rc_pill.set_tooltip_text(f"Tchiko RC connected: {device_name or 'Remote Browser'}")
        else:
            self.rc_pill.set_label("RC")
            self.rc_pill.set_tooltip_text("Pair & connect Tchiko RC (Remote Control)")

    def _build_body(self) -> None:
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        root.get_style_context().add_class("tchiko-root")

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(160)
        self.stack.add_titled(self._build_chat_page(), "chat", "Chat")
        self.stack.add_titled(self._build_system_page(), "system", "System")
        self.brain_view = BrainView(self.engine, on_run_in_chat=self.submit_external_command)
        self.experiences_view = self.brain_view.experiences_view
        self.stack.add_titled(self.brain_view, "brain", "Brain")
        self.stack.add_titled(self._build_activity_page(), "activity", "Activity")

        root.pack_start(self.stack, True, True, 0)
        self.add(root)

    def _toggle_history_sidebar(self) -> None:
        revealed = self.history_revealer.get_reveal_child()
        self.history_revealer.set_reveal_child(not revealed)
        if not revealed:
            self._refresh_sessions_sidebar()

    # ── Chat page ────────────────────────────────────────────────────────────
    def _build_chat_page(self) -> Gtk.Widget:
        outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)

        # Collapsible left sidebar with previous chats & per-session Mem0 counts
        self.history_revealer = Gtk.Revealer()
        self.history_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_RIGHT)
        self.history_revealer.set_transition_duration(170)
        self.history_revealer.set_reveal_child(True)

        sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        sidebar.get_style_context().add_class("tchiko-chat-sidebar")
        sidebar.set_size_request(156, -1)

        sb_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        sb_head.set_margin_start(4)
        sb_head.pack_start(ui.label("CHATS", "caption"), True, True, 0)
        sb_new = ui.icon_button("list-add-symbolic", "New chat (Ctrl+N)", pixel_size=14)
        sb_new.connect("clicked", self._on_new_chat)
        sb_head.pack_end(sb_new, False, False, 0)
        sidebar.pack_start(sb_head, False, False, 0)

        self.session_search = Gtk.Entry()
        self.session_search.set_placeholder_text("Filter chats…")
        self.session_search.get_style_context().add_class("tchiko-search")
        self.session_search.connect("changed", lambda *_: self._refresh_sessions_sidebar())
        sidebar.pack_start(self.session_search, False, False, 0)

        sb_scroll = Gtk.ScrolledWindow()
        sb_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sb_scroll.get_style_context().add_class("tchiko-scroll")
        self.session_list = Gtk.ListBox()
        self.session_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.session_list.get_style_context().add_class("tchiko-session-list")
        self.session_list.connect("row-selected", self._on_session_row_selected)
        self._reloading_sessions = False
        sb_scroll.add(self.session_list)
        sidebar.pack_start(sb_scroll, True, True, 0)

        mem_badge = ui.label(f"Mem0 · {self.engine.sessions.backend_name}", "muted", xalign=0.0)
        mem_badge.set_margin_start(4)
        mem_badge.set_margin_top(2)
        sidebar.pack_end(mem_badge, False, False, 0)

        self.history_revealer.add(sidebar)
        self.chat_left_paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self.chat_left_paned.set_wide_handle(True)
        self.chat_left_paned.set_position(224)
        self.chat_left_paned.pack1(self.history_revealer, resize=False, shrink=True)
        outer.pack_start(self.chat_left_paned, True, True, 0)

        page = _ChatColumn()

        self.chat_scroll = Gtk.ScrolledWindow()
        self.chat_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.chat_scroll.get_style_context().add_class("tchiko-scroll")
        self.feed_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=22)
        self.feed_box.set_margin_top(22)
        self.feed_box.set_margin_bottom(14)
        self.chat_scroll.add(self.feed_box)
        page.pack_start(self.chat_scroll, True, True, 0)
        self._show_welcome()

        # Approval banner (review mode only).
        self.approval_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.approval_bar.get_style_context().add_class("tchiko-banner")
        self.approval_bar.set_margin_bottom(10)
        warn = ui.icon("dialog-warning-symbolic", 18)
        warn.get_style_context().add_class("tchiko-warn-icon")
        self.approval_bar.pack_start(warn, False, False, 0)
        ap_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        ap_title = ui.label("Tchiko wants to run a command", "tchiko-row-title")
        self.approval_cmd_lbl = ui.label("", "tchiko-code-text")
        self.approval_cmd_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        ap_text.pack_start(ap_title, False, False, 0)
        ap_text.pack_start(self.approval_cmd_lbl, False, False, 0)
        self.approval_bar.pack_start(ap_text, True, True, 0)
        for text, css, handler in (
            ("Run", "tchiko-primary", self._on_approve_clicked),
            ("Always allow", "tchiko-btn", self._on_approve_all_clicked),
            ("Deny", "tchiko-btn", self._on_deny_clicked),
        ):
            btn = Gtk.Button(label=text)
            btn.set_valign(Gtk.Align.CENTER)
            btn.get_style_context().add_class(css)
            btn.connect("clicked", handler)
            self.approval_bar.pack_end(btn, False, False, 0)
        self.approval_bar.set_no_show_all(True)
        page.pack_start(self.approval_bar, False, False, 0)

        # Composer.
        self.composer_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.composer_wrap.set_margin_bottom(12)

        self.composer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        self.composer.get_style_context().add_class("tchiko-composer")

        slash_btn = ui.icon_button("view-more-symbolic", "Quick commands")
        slash_btn.connect("clicked", self._on_slash_menu_clicked)
        self.composer.pack_start(slash_btn, False, False, 0)

        self.prompt_entry = Gtk.Entry()
        self.prompt_entry.set_has_frame(False)
        self.prompt_entry.get_style_context().add_class("tchiko-entry")
        self.prompt_entry.set_placeholder_text("Ask Tchiko to check, fix or set up anything on this machine")
        self.prompt_entry.connect("activate", self._on_send_clicked)
        self.prompt_entry.connect("changed", lambda *_: self._sync_send_state())
        self.prompt_entry.connect("focus-in-event", self._on_entry_focus, True)
        self.prompt_entry.connect("focus-out-event", self._on_entry_focus, False)
        self.composer.pack_start(self.prompt_entry, True, True, 0)

        self.voice_btn = ui.icon_button("audio-input-microphone-symbolic", "Toggle Live Mode (Voice + Screen + Desktop Control)")
        self.voice_btn.connect("clicked", lambda *_: self.on_toggle_voice and self.on_toggle_voice())
        self.composer.pack_start(self.voice_btn, False, False, 0)

        mood_btn = ui.icon_button("face-smile-symbolic", "Make Tchiko do a trick")
        mood_btn.connect("clicked", self._on_mood_menu_clicked)
        self.composer.pack_start(mood_btn, False, False, 0)

        self.send_btn = Gtk.Button()
        self.send_btn.set_image(ui.icon("go-up-symbolic", 16))
        self.send_btn.set_always_show_image(True)
        self.send_btn.set_tooltip_text("Send (Enter)")
        self.send_btn.set_valign(Gtk.Align.CENTER)
        self.send_btn.set_margin_start(4)
        self.send_btn.get_style_context().add_class("tchiko-send")
        self.send_btn.connect("clicked", self._on_send_clicked)
        self.composer.pack_start(self.send_btn, False, False, 0)
        self.composer_wrap.pack_start(self.composer, False, False, 0)

        hints = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        hints.set_margin_start(6)
        hints.set_margin_end(6)
        hint_lbl = Gtk.Label(xalign=0.0)
        hint_lbl.set_markup(
            f"<span size='small' foreground='{ui.TEXT_MUTED}'>"
            f"<b>Enter</b> to send   ·   <b>$</b> runs a shell command   ·   <b>/help</b> lists commands</span>"
        )
        self.cwd_lbl = Gtk.Label(xalign=1.0)
        self.cwd_lbl.set_ellipsize(Pango.EllipsizeMode.START)
        self.cwd_lbl.set_tooltip_text("Tchiko's working directory (change it with: cd <path>)")
        hints.pack_start(hint_lbl, False, False, 0)
        hints.pack_end(self.cwd_lbl, True, True, 0)
        self.composer_wrap.pack_start(hints, False, False, 0)
        page.pack_start(self.composer_wrap, False, False, 0)

        self._sync_send_state()
        self._refresh_cwd()

        # Collapsible, user-resizable right sidebar for Live Mode monitoring
        self.live_monitor_revealer = Gtk.Revealer()
        self.live_monitor_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_LEFT)
        self.live_monitor_revealer.set_transition_duration(170)
        self.live_monitor_revealer.set_reveal_child(self._live_monitor_expanded)
        self.live_monitor_revealer.add(self._build_live_monitor())

        self.chat_right_paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self.chat_right_paned.set_wide_handle(True)
        self.chat_right_paned.pack1(page, resize=True, shrink=True)
        self.chat_right_paned.pack2(self.live_monitor_revealer, resize=False, shrink=True)
        self.chat_left_paned.pack2(self.chat_right_paned, resize=True, shrink=True)

        self._refresh_sessions_sidebar()
        return outer

    def _is_live_screen_active(self) -> bool:
        lm = getattr(self, "_live_mode", None)
        agent = getattr(lm, "desktop_agent", None) if lm is not None else None
        if agent is None:
            return False
        try:
            return bool(agent.is_live_vision_running())
        except Exception:
            return False

    def _share_live_screen(self) -> Tuple[bool, str]:
        lm = getattr(self, "_live_mode", None)
        agent = getattr(lm, "desktop_agent", None) if lm is not None else None
        if agent is None:
            return False, "Live Mode desktop agent is not attached yet."
        return agent.arm_live_vision()

    def _build_live_monitor(self) -> Gtk.Widget:
        sidebar = LiveMonitorSidebar(
            get_config=lambda: self.config.data,
            on_toggle=self._toggle_live_monitor,
            on_refresh=self._refresh_live_monitor,
            on_clear_log=self._clear_live_log,
            is_destroyed=lambda: bool(getattr(self, "_destroyed", False)),
            on_share_screen=self._share_live_screen,
            is_screen_active=self._is_live_screen_active,
        )
        self.live_monitor_sidebar = sidebar
        self.live_monitor_wrap = sidebar
        self.live_monitor_summary = sidebar.summary_label
        self.live_monitor_toggle = sidebar.toggle_btn
        self.live_monitor_body = sidebar.body
        self.live_status_box = sidebar.status_box
        self.live_actions_section = sidebar.actions_section
        self.live_actions_box = sidebar.actions_box
        self.live_start_all_btn = sidebar.start_all_btn
        self.live_log_scroll = sidebar.log_scroll
        self.live_log_list = sidebar.log_list
        self._sync_live_monitor_visibility()
        self._rebuild_live_log()
        return sidebar

    def attach_live_mode(self, live_mode: Any) -> None:
        """Bind the Live Mode controller so the monitor can read real runtime state."""
        self._live_mode = live_mode
        if live_mode is not None:
            live_mode.subscribe(self._on_live_mode_monitor_state)
        self._refresh_live_monitor()

    def record_live_log(self, kind: str, text: str) -> None:
        """Record a Live Mode step from the application (transcripts, desktop narration)."""
        LIVE_LOG.append(kind, text)

    def live_status_snapshot(self) -> List[RequirementStatus]:
        """Return the last probed Live Mode requirement rows."""
        return list(self._live_status_rows)

    def live_log_texts(self) -> List[str]:
        """Return the currently displayed Live Mode log lines."""
        texts: List[str] = []
        for row in self.live_log_list.get_children():
            child = row.get_child() if isinstance(row, Gtk.ListBoxRow) else row
            label = getattr(child, "_live_text", None)
            if label:
                texts.append(str(label))
        return texts

    def _sync_live_monitor_visibility(self) -> None:
        if hasattr(self, "live_monitor_sidebar"):
            self.live_monitor_sidebar.sync_visibility(self._live_monitor_expanded)
        elif hasattr(self, "live_monitor_body"):
            # no_show_all makes Gtk.Widget.show_all() a no-op, so lift it while applying state.
            self.live_monitor_body.set_no_show_all(False)
            if self._live_monitor_expanded:
                self.live_monitor_body.show_all()
                self.live_monitor_body.set_visible(True)
            else:
                self.live_monitor_body.hide()
                self.live_monitor_body.set_visible(False)
            self.live_monitor_body.set_no_show_all(True)
            self.live_monitor_toggle.set_label("Hide" if self._live_monitor_expanded else "Show")
        if hasattr(self, "live_monitor_revealer"):
            self.live_monitor_revealer.set_reveal_child(self._live_monitor_expanded)

    def _toggle_live_monitor(self) -> None:
        self._live_monitor_expanded = not self._live_monitor_expanded
        self._sync_live_monitor_visibility()

    def _on_live_mode_monitor_state(self, state: str, _detail: str) -> None:
        if getattr(self, "_destroyed", False):
            return

        def _apply() -> bool:
            if getattr(self, "_destroyed", False):
                return False
            # Listening/hearing/speaking events can arrive many times per
            # second. Only transitions on/off need a probe between ticks.
            active = bool(self._live_mode and self._live_mode.is_active)
            if active != self._last_probe_active:
                self._refresh_live_monitor()
            return False

        GLib.idle_add(_apply)

    def _on_live_monitor_destroy(self, *_args: Any) -> None:
        self._destroyed = True
        if hasattr(self, "live_monitor_sidebar"):
            self.live_monitor_sidebar.stop_background_tasks()
        for attr in ("_telemetry_timer_id", "_live_monitor_timer_id"):
            tid = getattr(self, attr, None)
            if tid is not None:
                setattr(self, attr, None)
                if isinstance(tid, int) and tid > 0:
                    try:
                        GLib.source_remove(tid)
                    except Exception:
                        pass
        for task in list(self._active_tasks.values()):
            fid = getattr(task, "flush_id", None)
            if isinstance(fid, int) and fid > 0:
                try:
                    GLib.source_remove(fid)
                except Exception:
                    pass
                task.flush_id = None
        self._active_tasks.clear()
        with self._get_task_seq_lock():
            task_callbacks = getattr(self, "_task_done_callbacks", None)
            if task_callbacks is not None:
                task_callbacks.clear()
            tool_callbacks = getattr(self, "_task_tool_callbacks", None)
            if tool_callbacks is not None:
                tool_callbacks.clear()
            aborted_tids = getattr(self, "_aborted_live_tids", None)
            if aborted_tids is not None:
                aborted_tids.clear()
            live_submitted = getattr(self, "_live_submitted_tids", None)
            if live_submitted is not None:
                live_submitted.clear()
            live_bound = getattr(self, "_live_bound_tids", None)
            if live_bound is not None:
                live_bound.clear()
        try:
            LIVE_LOG.unsubscribe(self._on_live_log_entry)
        except Exception:
            pass
        if self._live_mode is not None:
            try:
                self._live_mode.unsubscribe(self._on_live_mode_monitor_state)
            except Exception:
                pass
        if hasattr(self.config, "unsubscribe"):
            try:
                self.config.unsubscribe(self._on_config_changed)
            except Exception:
                pass

    def _on_live_monitor_window_show(self, *_args: Any) -> None:
        self._sync_live_monitor_visibility()
        self._sync_live_log()
        self._refresh_telemetry()
        self._refresh_live_monitor()

    def _tick_live_monitor(self) -> bool:
        if getattr(self, "_destroyed", False):
            return False
        if self.get_visible():
            self._refresh_live_monitor()
        return True

    def _refresh_live_monitor(self) -> None:
        if getattr(self, "_destroyed", False):
            return
        if not self.get_visible() and hasattr(self, "live_status_box"):
            return
        if self._live_probe_busy:
            self._live_probe_pending = True
            return
        self._live_probe_busy = True
        self._live_probe_pending = False
        config_data = dict(self.config.data)
        controller = self._live_mode
        self._last_probe_active = bool(controller and controller.is_active)

        def _worker() -> None:
            try:
                runtime = runtime_view_from_controller(controller)
                rows = probe_live_requirements(config_data, runtime)
            except Exception as exc:
                rows = [
                    RequirementStatus("probe", "Live Mode probe", "down", f"Probe failed: {exc}"),
                ]
            if not getattr(self, "_destroyed", False):
                GLib.idle_add(self._apply_live_status, rows)

        threading.Thread(target=_worker, daemon=True, name="tchiko-live-monitor").start()

    def _apply_live_status(self, rows: List[RequirementStatus]) -> bool:
        self._live_probe_busy = False
        if getattr(self, "_destroyed", False) or not self.get_visible():
            self._live_probe_pending = False
            return False
        previous = {(row.key, row.state, row.detail) for row in self._live_status_rows}
        self._live_status_rows = list(rows)
        for row in rows:
            key = (row.key, row.state, row.detail)
            if previous and key not in previous:
                LIVE_LOG.append("STATUS", f"{status_display_text(row)} — {row.detail}")
        live_on = bool(self._live_mode is not None and getattr(self._live_mode, "is_active", False))
        down = self.live_monitor_sidebar.render_status(rows, live_on=live_on)
        header_btn = getattr(self, "live_monitor_header_btn", None)
        if header_btn is not None:
            tip = "Toggle Live Monitor sidebar (Ctrl+Shift+L)"
            if down:
                tip += f" · {down} service{'s' if down != 1 else ''} down"
            header_btn.set_tooltip_text(tip)
        self._live_probe_pending = False
        return False

    def _on_live_log_entry(self, entry: LiveLogEntry) -> None:
        if getattr(self, "_destroyed", False):
            return
        # A burst from a worker needs one GTK refresh, not one full scan
        # of the ring per log entry. Never render a hidden Chat window.
        with self._log_sync_lock:
            if self._log_sync_pending:
                return
            self._log_sync_pending = True
        GLib.idle_add(self._flush_live_log)

    def _flush_live_log(self) -> bool:
        with self._log_sync_lock:
            self._log_sync_pending = False
        if getattr(self, "_destroyed", False):
            return False
        if self.get_visible():
            self._sync_live_log()
        return False

    def _live_log_row_box(self, row: Gtk.Widget) -> Gtk.Widget:
        return row.get_child() if isinstance(row, Gtk.ListBoxRow) else row

    def _shown_live_log_seqs(self) -> List[int]:
        seqs: List[int] = []
        for row in self.live_log_list.get_children():
            seq = getattr(self._live_log_row_box(row), "_live_seq", None)
            if isinstance(seq, int):
                seqs.append(seq)
        return seqs

    def _rebuild_live_log(self) -> bool:
        return self._sync_live_log(force=True)

    def _sync_live_log(self, force: bool = False) -> bool:
        """Keep the log view aligned with the shared snapshot without rebuilding every row."""
        if not hasattr(self, "live_log_list"):
            return False
        entries = LIVE_LOG.snapshot()
        wanted = [entry.seq for entry in entries]
        shown = self._shown_live_log_seqs()
        if not force and shown == wanted:
            return False
        # Sequence numbers are monotonic: after rollover the surviving
        # suffix is still in order. Retain those widgets, not just on append.
        drop = len(shown)
        if not force and wanted and wanted[0] in shown:
            drop = shown.index(wanted[0])
            if shown[drop:] != wanted[:len(shown) - drop]:
                drop = len(shown)
        if drop:
            for child in self.live_log_list.get_children()[:drop]:
                self.live_log_list.remove(child)
        for entry in entries[len(shown) - drop:]:
            self._append_live_log_row(entry)
        if entries:
            self._scroll_live_log()
            self._live_log_seq = entries[-1].seq
        else:
            self._live_log_seq = 0
        return False

    def _append_live_log_row(self, entry: LiveLogEntry) -> bool:
        self.live_monitor_sidebar.append_log_row(entry)
        return False

    def _scroll_live_log(self) -> None:
        if getattr(self, "_destroyed", False):
            return

        def _scroll() -> bool:
            if getattr(self, "_destroyed", False):
                return False
            adj = self.live_log_scroll.get_vadjustment()
            if adj is not None:
                adj.set_value(max(0.0, adj.get_upper() - adj.get_page_size()))
            return False

        GLib.idle_add(_scroll)

    def _clear_live_log(self) -> None:
        LIVE_LOG.clear()
        self._rebuild_live_log()

    # ── Chat history sidebar helpers ─────────────────────────────────────────
    def _refresh_sessions_sidebar(self) -> None:
        if getattr(self, "_destroyed", False) or not hasattr(self, "session_list"):
            return
        self._reloading_sessions = True
        try:
            for child in list(self.session_list.get_children()):
                self.session_list.remove(child)
            query = self.session_search.get_text() if hasattr(self, "session_search") else ""
            sessions = self.engine.sessions.list_sessions(query=query, limit=40)
            active_id = self.engine.active_session_id
            to_select: Optional[Gtk.ListBoxRow] = None
            now = time.time()
            for s in sessions:
                row = Gtk.ListBoxRow()
                row._session_id = s.session_id
                box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                txt_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)

                title_lbl = ui.label(s.title or "New chat", "tchiko-session-title")
                title_lbl.set_ellipsize(Pango.EllipsizeMode.END)
                title_lbl.set_max_width_chars(21)

                age_sec = max(0, int(now - s.updated_at))
                if age_sec < 60:
                    age = "now"
                elif age_sec < 3600:
                    age = f"{age_sec // 60}m"
                elif age_sec < 86400:
                    age = f"{age_sec // 3600}h"
                else:
                    age = f"{age_sec // 86400}d"
                meta_lbl = ui.label(f"{age} · {s.message_count}msg · 🧠 {s.memory_count}", "tchiko-session-meta")
                txt_box.pack_start(title_lbl, False, False, 0)
                txt_box.pack_start(meta_lbl, False, False, 0)
                box.pack_start(txt_box, True, True, 0)

                del_btn = ui.icon_button("window-close-symbolic", "Delete chat", pixel_size=11)
                del_btn.connect("clicked", lambda _b, sid=s.session_id: self._on_delete_session(sid))
                box.pack_end(del_btn, False, False, 0)

                row.add(box)
                self.session_list.add(row)
                if s.session_id == active_id:
                    to_select = row
            self.session_list.show_all()
            if to_select is not None:
                self.session_list.select_row(to_select)
        finally:
            self._reloading_sessions = False

    def _on_session_row_selected(self, _lb: Gtk.ListBox, row: Optional[Gtk.ListBoxRow]) -> None:
        if self._reloading_sessions or row is None:
            return
        sid = getattr(row, "_session_id", "")
        if not sid or sid == self.engine.active_session_id:
            return
        if self._active_tasks:
            return
        msgs = self.engine.switch_session(sid)
        self._render_saved_session(msgs)
        self._refresh_cwd()

    def _on_delete_session(self, sid: str) -> None:
        if self._active_tasks:
            return
        was_active = sid == self.engine.active_session_id
        self.engine.sessions.delete_session(sid)
        if was_active:
            nxt = self.engine.sessions.ensure_session(None, cwd=str(self.engine.memory.get("cwd") or "~"))
            msgs = self.engine.switch_session(nxt.session_id)
            self._render_saved_session(msgs)
        self._refresh_sessions_sidebar()

    def _render_saved_session(self, msgs: List[Dict[str, Any]]) -> None:
        for child in list(self.feed_box.get_children()):
            self.feed_box.remove(child)
        self._welcome = None
        if not msgs:
            self._show_welcome()
            return
        for m in msgs:
            role = m.get("role")
            content_txt = str(m.get("content") or "")
            if role == "user":
                self._append_user_bubble(content_txt)
            else:
                ts_str = datetime.fromtimestamp(float(m.get("ts") or time.time())).strftime("%H:%M")
                reply = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
                head = Gtk.Label(xalign=0.0)
                head.set_markup(
                    f"<span foreground='{ui.ACCENT}'>●</span>  <b>Tchiko</b>"
                    f"<span size='small' foreground='{ui.TEXT_MUTED}'>   {ts_str}</span>"
                )
                reply.pack_start(head, False, False, 0)
                body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
                saved_clar = parse_ask_user_tag(content_txt)
                clean_txt = strip_ask_user_tags(content_txt) if saved_clar is not None else content_txt
                body._raw_text = clean_txt or (saved_clar.format_markdown() if saved_clar is not None else content_txt)
                if clean_txt or saved_clar is None:
                    self._render_reply(body, clean_txt)
                if saved_clar is not None:
                    self._render_clarification_card(body, saved_clar.to_dict())
                reply.pack_start(body, False, False, 0)
                self.feed_box.pack_start(reply, False, False, 0)
                reply.show_all()
        self._scroll_feed_to_bottom(force=True)

    def _on_entry_focus(self, _w: Gtk.Widget, _e: Any, focused: bool) -> bool:
        ctx = self.composer.get_style_context()
        if focused:
            ctx.add_class("focused")
        else:
            ctx.remove_class("focused")
        return False

    def _sync_send_state(self) -> None:
        self.send_btn.set_sensitive(bool(self.prompt_entry.get_text().strip()))

    def _refresh_cwd(self) -> None:
        cwd = str(self.engine.memory.get("cwd", "~"))
        home = os.path.expanduser("~")
        shown = "~" + cwd[len(home):] if cwd.startswith(home) else cwd
        self.cwd_lbl.set_markup(
            f"<span size='small' font_family='{ui.PANGO_MONO}' foreground='{ui.TEXT_MUTED}'>{html.escape(shown)}</span>"
        )

    def _tile(self, icon_name: str, title: str, desc: str, prompt: str) -> Gtk.Button:
        btn = Gtk.Button()
        btn.get_style_context().add_class("tchiko-tile")
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        chip = Gtk.Box()
        chip.set_valign(Gtk.Align.CENTER)
        chip.get_style_context().add_class("tchiko-tile-icon")
        chip.add(ui.icon(icon_name, 16))
        row.pack_start(chip, False, False, 0)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        text.set_valign(Gtk.Align.CENTER)
        t_lbl = ui.label(title, "tchiko-row-title")
        d_lbl = Gtk.Label(xalign=0.0)
        d_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        d_lbl.set_markup(f"<span size='small' foreground='{ui.TEXT_SECONDARY}'>{html.escape(desc)}</span>")
        text.pack_start(t_lbl, False, False, 0)
        text.pack_start(d_lbl, False, False, 0)
        row.pack_start(text, True, True, 0)
        btn.add(row)
        btn.connect("clicked", lambda *_: self.submit_external_command(prompt))
        return btn

    def _show_welcome(self) -> None:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_margin_top(28)

        avatar_eb = Gtk.EventBox()
        avatar_eb.set_visible_window(False)
        avatar_eb.set_halign(Gtk.Align.CENTER)
        avatar_eb.set_tooltip_text("Click to boop Tchiko!")
        self._welcome_avatar = ui.AvatarImage(self._mini_renderer, 120)
        self._welcome_avatar.set_halign(Gtk.Align.CENTER)
        avatar_eb.add(self._welcome_avatar)
        avatar_eb.connect("button-press-event", self._on_welcome_avatar_boop)
        box.pack_start(avatar_eb, False, False, 0)

        title = ui.label("What needs doing?", "display", xalign=0.5)
        title.set_margin_top(4)
        sub = Gtk.Label(xalign=0.5)
        sub.set_justify(Gtk.Justification.CENTER)
        sub.set_line_wrap(True)
        sub.set_markup(
            f"<span foreground='{ui.TEXT_SECONDARY}'>I'm Tchiko. Tell me in plain words and I'll do it on this "
            f"machine — install, configure, diagnose, fix.</span>"
        )
        box.pack_start(title, False, False, 0)
        box.pack_start(sub, False, False, 0)

        grid = Gtk.Grid(column_spacing=12, row_spacing=12, column_homogeneous=True)
        grid.set_margin_top(22)
        for idx, (icon_name, s_title, s_desc, s_prompt) in enumerate(STARTERS):
            grid.attach(self._tile(icon_name, s_title, s_desc, s_prompt), idx % 2, idx // 2, 1, 1)
        box.pack_start(grid, False, False, 0)

        shortcut_hint = Gtk.Label(xalign=0.5)
        shortcut_hint.set_margin_top(14)
        shortcut_hint.set_markup(
            f"<span size='small' foreground='{ui.TEXT_MUTED}'>"
            f"<b>Ctrl+N</b> new chat   ·   <b>Ctrl+,</b> settings   ·   Drag files onto Tchiko to inspect</span>"
        )
        box.pack_start(shortcut_hint, False, False, 0)

        self._welcome = box
        self.feed_box.pack_start(box, False, False, 0)
        box.show_all()
        self._update_avatars()

    def _on_welcome_avatar_boop(self, *_args: Any) -> bool:
        self._mini_renderer.trigger_boop_squish()
        self._mini_renderer.set_emotion("excited", duration=2.4)
        self.on_ghost_state("excited", None)
        return True

    def _hide_welcome(self) -> None:
        if self._welcome is not None:
            self.feed_box.remove(self._welcome)
            self._welcome = None
            self._welcome_avatar = None

    # ── System page ──────────────────────────────────────────────────────────
    def _build_system_page(self) -> Gtk.Widget:
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.get_style_context().add_class("tchiko-scroll")

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        for setter in (box.set_margin_start, box.set_margin_end):
            setter(28)
        box.set_margin_top(24)
        box.set_margin_bottom(24)

        self.host_title_lbl = ui.label("", "display")
        self.host_sub_lbl = ui.label("", "dim")
        box.pack_start(self.host_title_lbl, False, False, 0)
        box.pack_start(self.host_sub_lbl, False, False, 0)

        gauges = Gtk.FlowBox()
        gauges.set_selection_mode(Gtk.SelectionMode.NONE)
        gauges.set_homogeneous(True)
        gauges.set_column_spacing(12)
        gauges.set_row_spacing(12)
        gauges.set_min_children_per_line(1)
        gauges.set_max_children_per_line(3)
        gauges.set_margin_top(8)
        self._gauges: Dict[str, Tuple[ui.RingGauge, Gtk.Label, Gtk.Label]] = {}
        for key, caption in (("cpu", "CPU LOAD"), ("ram", "MEMORY"), ("disk", "DISK  ·  HOME")):
            card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
            card.get_style_context().add_class("tchiko-card")
            card.get_style_context().add_class("tchiko-card-pad")
            ring = ui.RingGauge(74)
            card.pack_start(ring, False, False, 0)
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            text.set_valign(Gtk.Align.CENTER)
            value_lbl = ui.label("—", "title")
            detail_lbl = ui.label("", "dim")
            text.pack_start(ui.label(caption, "caption"), False, False, 0)
            text.pack_start(value_lbl, False, False, 0)
            text.pack_start(detail_lbl, False, False, 0)
            card.pack_start(text, True, True, 0)
            gauges.add(card)
            self._gauges[key] = (ring, value_lbl, detail_lbl)
        box.pack_start(gauges, False, False, 0)

        access = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        access.get_style_context().add_class("tchiko-card")
        access.get_style_context().add_class("tchiko-card-pad")
        chip = Gtk.Box()
        chip.set_valign(Gtk.Align.CENTER)
        chip.get_style_context().add_class("tchiko-tile-icon")
        chip.add(ui.icon("security-high-symbolic", 18))
        access.pack_start(chip, False, False, 0)
        a_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        a_text.pack_start(ui.label("Full system access", "tchiko-row-title"), False, False, 0)
        a_text.pack_start(
            ui.label("Run commands, edit files and manage services without asking each time.", "dim", wrap=True),
            False, False, 0,
        )
        access.pack_start(a_text, True, True, 0)
        self.access_switch = Gtk.Switch()
        self.access_switch.set_valign(Gtk.Align.CENTER)
        self.access_switch.connect("notify::active", self._on_access_switch_toggled)
        access.pack_end(self.access_switch, False, False, 0)
        box.pack_start(access, False, False, 0)

        qa_caption = ui.label("QUICK ACTIONS", "caption")
        qa_caption.set_margin_top(10)
        box.pack_start(qa_caption, False, False, 0)
        grid = Gtk.FlowBox()
        grid.set_selection_mode(Gtk.SelectionMode.NONE)
        grid.set_homogeneous(True)
        grid.set_column_spacing(10)
        grid.set_row_spacing(10)
        grid.set_min_children_per_line(1)
        grid.set_max_children_per_line(3)
        for icon_name, a_title, a_desc, a_prompt in QUICK_ACTIONS:
            grid.add(self._tile(icon_name, a_title, a_desc, a_prompt))
        box.pack_start(grid, False, False, 0)

        scroll.add(box)
        return scroll

    def _refresh_telemetry(self) -> bool:
        if getattr(self, "_destroyed", False):
            return False
        if self._telemetry_busy or not self.get_visible() or self.stack.get_visible_child_name() != "system":
            return True
        self._telemetry_busy = True

        def _worker() -> None:
            try:
                data = self.toolkit.get_system_telemetry()
            except Exception:
                data = None
            if not getattr(self, "_destroyed", False):
                GLib.idle_add(self._apply_telemetry, data)

        threading.Thread(target=_worker, daemon=True, name="tchiko-telemetry").start()
        return True

    def _apply_telemetry(self, t: Optional[Dict[str, Any]]) -> bool:
        self._telemetry_busy = False
        if getattr(self, "_destroyed", False) or not t or not self.get_visible():
            return False
        self.host_title_lbl.set_text(str(t["hostname"]))
        self.host_sub_lbl.set_text(f"{t['distro']}   ·   up {t['uptime_str']}")

        cores = max(1, int(t["cpu_cores"]))
        values = {
            "cpu": (float(t["cpu_load_1m"]) / cores, f"{t['cpu_load_1m']}", f"1-min load · {cores} cores"),
            "ram": (float(t["ram_percent"]) / 100.0, f"{t['ram_used_gb']} GB", f"of {t['ram_total_gb']} GB"),
            "disk": (float(t["disk_percent"]) / 100.0, f"{t['disk_used_gb']} GB", f"of {t['disk_total_gb']} GB"),
        }
        for key, (fraction, value, detail) in values.items():
            ring, value_lbl, detail_lbl = self._gauges[key]
            ring.set_fraction(fraction)
            value_lbl.set_text(value)
            detail_lbl.set_text(detail)
        return False

    # ── Activity page ────────────────────────────────────────────────────────
    def _build_activity_page(self) -> Gtk.Widget:
        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for setter in (vbox.set_margin_start, vbox.set_margin_end):
            setter(28)
        vbox.set_margin_top(24)
        vbox.set_margin_bottom(24)

        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        titles.pack_start(ui.label("Activity", "display"), False, False, 0)
        titles.pack_start(ui.label("Every step the agent takes, as it happens.", "dim"), False, False, 0)
        head.pack_start(titles, True, True, 0)
        clear_btn = Gtk.Button(label="Clear")
        clear_btn.set_valign(Gtk.Align.END)
        clear_btn.get_style_context().add_class("tchiko-btn")
        clear_btn.connect("clicked", lambda *_: [self.timeline.remove(r) for r in self.timeline.get_children()])
        head.pack_end(clear_btn, False, False, 0)
        vbox.pack_start(head, False, False, 0)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card.get_style_context().add_class("tchiko-card")
        self.timeline_scroll = Gtk.ScrolledWindow()
        self.timeline_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.timeline_scroll.get_style_context().add_class("tchiko-scroll")
        self.timeline = Gtk.ListBox()
        self.timeline.set_selection_mode(Gtk.SelectionMode.NONE)
        self.timeline.get_style_context().add_class("tchiko-timeline")
        empty = ui.label("Nothing yet. Ask Tchiko something and its steps will show up here.", "muted", xalign=0.5)
        empty.set_margin_top(48)
        empty.show()
        self.timeline.set_placeholder(empty)
        self.timeline_scroll.add(self.timeline)
        card.pack_start(self.timeline_scroll, True, True, 0)
        vbox.pack_start(card, True, True, 0)
        return vbox

    def _append_activity(self, kind: str, text: str) -> None:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        ts = Gtk.Label(xalign=0.0)
        ts.set_valign(Gtk.Align.START)
        ts.set_markup(
            f"<span font_family='{ui.PANGO_MONO}' size='small' foreground='{ui.TEXT_MUTED}'>"
            f"{datetime.now().strftime('%H:%M:%S')}</span>"
        )
        badge_map = {
            "tool": ("TOOL", "tool"),
            "think": ("THINK", "thinking"),
            "recover": ("RECOVER", "recover"),
            "rollback": ("ROLLBACK", "recover"),
            "verify": ("VERIFY", "verify"),
            "learn": ("LEARN", "learn"),
            "ask_user": ("ASK", "ask"),
            "ask": ("ASK", "ask"),
        }
        b_label, b_class = badge_map.get(kind.lower(), (kind.upper()[:8], ""))
        badge = Gtk.Label(label=b_label)
        badge.set_valign(Gtk.Align.START)
        badge.set_size_request(56, -1)
        badge.get_style_context().add_class("tchiko-badge")
        if b_class:
            badge.get_style_context().add_class(b_class)
        body = ui.label(text, "tchiko-code-text" if kind in ("tool", "recover") else "dim", wrap=True, selectable=True)
        row.pack_start(ts, False, False, 0)
        row.pack_start(badge, False, False, 0)
        row.pack_start(body, True, True, 0)
        self.timeline.add(row)
        row.show_all()
        rows = self.timeline.get_children()
        if len(rows) > MAX_TIMELINE_ROWS:
            self.timeline.remove(rows[0])

        def _scroll() -> bool:
            if getattr(self, "_destroyed", False):
                return False
            adj = self.timeline_scroll.get_vadjustment()
            if adj is not None:
                adj.set_value(max(0.0, adj.get_upper() - adj.get_page_size()))
            return False

        GLib.idle_add(_scroll)

    # ── Avatars, status, config ──────────────────────────────────────────────
    def _tick_avatars(self, _widget: Gtk.Widget, frame_clock: Gdk.FrameClock) -> bool:
        if getattr(self, "_destroyed", False):
            return False
        get_mapped = getattr(self, "get_mapped", None)
        if not self.get_visible() or (callable(get_mapped) and not get_mapped()):
            self._avatar_frame_us = 0
            return True
        now = frame_clock.get_frame_time()
        elapsed = now - self._avatar_frame_us
        min_interval = 33_000 if getattr(self._mini_renderer, "state", None) == "sleepy" else 15_000
        if elapsed < min_interval:
            return True
        self._avatar_frame_us = now
        self._mini_renderer.step(min(elapsed / 1_000_000, 0.05))
        self._update_avatars()
        return True

    def _update_avatars(self) -> None:
        theme = self.config.data.get("ghost_widget", {}).get("theme", "phantom_cyan")
        if hasattr(self, "mini_avatar_img"):
            self.mini_avatar_img.refresh(34, theme)
        if self._welcome_avatar is not None and self.stack.get_visible_child_name() == "chat":
            self._welcome_avatar.refresh(120, theme)

    def _set_status(self, state: str, text: str) -> None:
        color = {
            "idle": ui.SUCCESS,
            "happy": ui.SUCCESS,
            "listening": ui.CYAN,
            "hearing": ui.CYAN,
            "thinking": ui.VIOLET_TEXT,
            "executing": ui.ACCENT_TEXT,
            "alert": ui.WARNING,
        }.get(state, ui.TEXT_SECONDARY)
        self.status_lbl.set_markup(
            f"<span size='small'><span foreground='{color}'>●</span> "
            f"<span foreground='{ui.TEXT_SECONDARY}'>{html.escape(text)}</span></span>"
        )

    def _on_config_changed(self, _data: Dict[str, Any]) -> None:
        if getattr(self, "_destroyed", False):
            return
        if threading.current_thread() is not threading.main_thread():
            GLib.idle_add(self._on_config_changed, _data)
            return
        all_ok = self.config.is_all_permissions_approved()
        ctx = self.perm_pill.get_style_context()
        ctx.remove_class("ok")
        ctx.remove_class("review")
        ctx.add_class("ok" if all_ok else "review")
        self.perm_pill.set_label("●  Full access" if all_ok else "●  Review mode")
        self.perm_pill.set_tooltip_text(
            "Tchiko acts without asking. Click to change."
            if all_ok else "Tchiko asks before running commands. Click to change."
        )
        if self.access_switch.get_active() != all_ok:
            self.access_switch.set_active(all_ok)

    def _on_access_switch_toggled(self, switch: Gtk.Switch, _gparam: Any) -> None:
        if switch.get_active() != self.config.is_all_permissions_approved():
            self.config.set_all_permissions(switch.get_active())

    # ── Menus ────────────────────────────────────────────────────────────────
    def _on_slash_menu_clicked(self, widget: Gtk.Widget) -> None:
        menu = Gtk.Menu()
        for text, cmd in SLASH_MENU:
            item = Gtk.MenuItem(label=text)
            item.connect("activate", lambda _w, c=cmd: self.submit_external_command(c))
            menu.append(item)
        menu.show_all()
        menu.popup_at_widget(widget, Gdk.Gravity.NORTH_WEST, Gdk.Gravity.SOUTH_WEST, None)

    def _on_mood_menu_clicked(self, widget: Gtk.Widget) -> None:
        menu = Gtk.Menu()
        for mood_key, mood_label in ui.MOOD_NAMES:
            item = Gtk.MenuItem(label=mood_label)
            item.connect("activate", lambda _w, mk=mood_key: self._trigger_emotion(mk))
            menu.append(item)
        menu.show_all()
        menu.popup_at_widget(widget, Gdk.Gravity.NORTH_EAST, Gdk.Gravity.SOUTH_EAST, None)

    def _trigger_emotion(self, emotion: str) -> None:
        self._mini_renderer.set_emotion(emotion, duration=6.0)
        self.on_ghost_state(emotion, None)

    # ── Public API used by the floating companion ────────────────────────────
    def set_bubble_listener(self, callback: Callable[[str], None]) -> None:
        """Register the callback that mirrors replies into the companion's speech bubble."""
        self._bubble_listener = callback

    def set_voice_active(self, active: bool) -> None:
        """Highlight the chat composer's Live Mode button when Live Mode is active."""
        if getattr(self, "_destroyed", False):
            return
        ctx = self.voice_btn.get_style_context()
        if active:
            ctx.add_class("voice-active")
            self.voice_btn.set_tooltip_text("Live Mode ON (Voice + Screen + Control) · Click to turn off")
        else:
            ctx.remove_class("voice-active")
            self.voice_btn.set_tooltip_text("Toggle Live Mode (Voice + Screen + Desktop Control)")

    def submit_inline_prompt(self, prompt: str, from_voice: bool = False) -> None:
        """Run a prompt typed into the companion's quick-input bar or spoken via live voice."""
        if getattr(self, "_destroyed", False):
            return
        cmd = prompt.strip()
        if cmd:
            self._dispatch_prompt(cmd, from_voice=from_voice)

    def _cleanup_failed_live_task(self, tid: int) -> bool:
        with self._get_task_seq_lock():
            task_callbacks = getattr(self, "_task_done_callbacks", None)
            if task_callbacks is not None:
                task_callbacks.pop(tid, None)
            tool_callbacks = getattr(self, "_task_tool_callbacks", None)
            popped_tool_cb = tool_callbacks.pop(tid, None) if tool_callbacks is not None else None
            live_submitted = getattr(self, "_live_submitted_tids", None)
            was_live_submitted = bool(live_submitted.pop(tid, False)) if live_submitted is not None else False
            if popped_tool_cb is not None or was_live_submitted:
                self._mark_live_bound_tid_locked(tid)
            aborted = getattr(self, "_aborted_live_tids", None)
            if aborted is not None:
                aborted.discard(tid)
        active_tasks = getattr(self, "_active_tasks", None)
        task = active_tasks.pop(tid, None) if active_tasks is not None else None
        if task is not None:
            fid = getattr(task, "flush_id", None)
            if isinstance(fid, int) and fid > 0:
                try:
                    GLib.source_remove(fid)
                except Exception:
                    pass
                task.flush_id = None
            for attr in ("chip_row", "footer"):
                w = getattr(task, attr, None)
                if w is not None and hasattr(w, "destroy"):
                    try:
                        w.destroy()
                    except Exception:
                        pass
        if not getattr(self, "_destroyed", False):
            self._sync_send_state()
            self._refresh_multi_status("idle", "Ready")
        return False

    def _attach_live_task_ui(self, tid: int, prompt: str, from_voice: bool, ts: str) -> bool:
        if getattr(self, "_destroyed", False):
            return False
        with self._get_task_seq_lock():
            aborted = getattr(self, "_aborted_live_tids", None)
            if aborted is not None and tid in aborted:
                aborted.discard(tid)
                return False
        self._last_prompt_text = prompt
        self._last_prompt_from_voice = bool(from_voice)
        self._sync_send_state()
        self._hide_welcome()
        self._append_user_bubble(prompt)
        task = self._create_reply_task(tid, prompt, from_voice, ts)
        self._active_tasks[tid] = task
        self._scroll_feed_to_bottom(force=True)
        self._refresh_multi_status("thinking", "Thinking…")
        return False

    def submit_live_prompt_off_gtk(
        self,
        prompt: str,
        *,
        from_voice: bool = True,
        live_direct: bool = True,
        on_response_token: Optional[Callable[[int, str, bool], None]] = None,
        on_response_done: Optional[Callable[[str, str, bool], None]] = None,
        on_tchiko_response: Optional[Callable[[Any], None]] = None,
        should_abort: Optional[Callable[[], bool]] = None,
        on_tool_progress: Optional[Callable[[str, str], None]] = None,
    ) -> Optional[int]:
        """Dispatch a live voice prompt to the engine immediately off the GTK main thread."""
        if getattr(self, "_destroyed", False) or (should_abort is not None and should_abort()):
            return None
        cmd = prompt.strip()
        if not cmd:
            return None
        ts = datetime.now().strftime("%H:%M")
        with self._get_task_seq_lock():
            if getattr(self, "_destroyed", False):
                return None
            self._task_seq += 1
            tid = self._task_seq
            if on_response_done is not None:
                if not hasattr(self, "_task_done_callbacks"):
                    self._task_done_callbacks = {}
                self._task_done_callbacks[tid] = on_response_done
            if on_tool_progress is not None:
                if not hasattr(self, "_task_tool_callbacks"):
                    self._task_tool_callbacks = {}
                self._task_tool_callbacks[tid] = on_tool_progress
                self._mark_live_bound_tid_locked(tid)
            else:
                self._mark_live_submitted_tid_locked(tid)
            GLib.idle_add(self._attach_live_task_ui, tid, cmd, bool(from_voice), ts)

        tok_cb = on_response_token if on_response_token is not None else self.on_response_token

        def _on_tok_fast(
            tok: str,
            _id: int = tid,
            _fv: bool = bool(from_voice),
            _cb: Optional[Callable[[int, str, bool], None]] = tok_cb,
        ) -> None:
            if getattr(self, "_destroyed", False):
                return
            if _cb is not None:
                try:
                    _cb(_id, tok, _fv)
                except Exception:
                    pass
            GLib.idle_add(self._append_token, _id, tok)

        effective_tchiko_cb = (
            on_tchiko_response if on_tchiko_response is not None else (None if from_voice else (lambda _r: None))
        )
        extra_kwargs: Dict[str, Any] = {}
        if effective_tchiko_cb is not None:
            try:
                sig = inspect.signature(self.engine.process_prompt_async)
                if "on_tchiko_response" in sig.parameters or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                ):
                    extra_kwargs["on_tchiko_response"] = effective_tchiko_cb
            except (TypeError, ValueError):
                pass

        def _abort_queued_task() -> None:
            with self._get_task_seq_lock():
                task_callbacks = getattr(self, "_task_done_callbacks", None)
                if task_callbacks is not None:
                    task_callbacks.pop(tid, None)
                tool_callbacks = getattr(self, "_task_tool_callbacks", None)
                popped_tool_cb = tool_callbacks.pop(tid, None) if tool_callbacks is not None else None
                live_submitted = getattr(self, "_live_submitted_tids", None)
                was_live_submitted = bool(live_submitted.pop(tid, False)) if live_submitted is not None else False
                if popped_tool_cb is not None or was_live_submitted:
                    self._mark_live_bound_tid_locked(tid)
                if not hasattr(self, "_aborted_live_tids"):
                    self._aborted_live_tids = set()
                self._aborted_live_tids.add(tid)
            GLib.idle_add(self._cleanup_failed_live_task, tid)

        try:
            if getattr(self, "_destroyed", False) or (should_abort is not None and should_abort()):
                _abort_queued_task()
                return None

            self.engine.process_prompt_async(
                prompt=cmd,
                on_thought=lambda th, _id=tid: GLib.idle_add(self._on_thought_update, _id, th),
                on_tool_call=lambda name, args, _id=tid: GLib.idle_add(self._on_tool_update, _id, name, args),
                on_token=_on_tok_fast,
                on_complete=lambda _full, _id=tid: GLib.idle_add(self._on_response_complete, _id, _full),
                on_state_change=lambda st, _id=tid: GLib.idle_add(self._on_engine_state, _id, st),
                on_approval_needed=lambda c, yes, no: GLib.idle_add(self._prompt_inline_approval, c, yes, no),
                on_clarification_needed=lambda payload, _id=tid: GLib.idle_add(self._on_clarification_needed, _id, payload),
                on_experience_event=lambda payload, _id=tid: GLib.idle_add(self._on_experience_event, _id, payload),
                on_phase=lambda phase, text, _id=tid: GLib.idle_add(self._on_phase_update, _id, phase, text),
                live_direct=live_direct,
                **extra_kwargs,
            )
        except Exception:
            _abort_queued_task()
            raise
        return tid

    def submit_external_command(self, cmd: str) -> None:
        """Bring the chat forward and run a command."""
        self.show_all()
        self._sync_live_monitor_visibility()
        self.present()
        self.stack.set_visible_child_name("chat")
        self._dispatch_prompt(cmd)

    def _on_new_chat(self, *_args: Any) -> None:
        if self._active_tasks:
            return
        for child in list(self.feed_box.get_children()):
            self.feed_box.remove(child)
        self._welcome = None
        self.engine.reset_conversation()
        self._show_welcome()
        self._refresh_sessions_sidebar()
        self.stack.set_visible_child_name("chat")
        self.prompt_entry.grab_focus()

    # ── Sending & concurrent streaming ───────────────────────────────────────
    def _on_send_clicked(self, *_args: Any) -> None:
        prompt = self.prompt_entry.get_text().strip()
        if not prompt:
            return
        self.prompt_entry.set_text("")
        self._dispatch_prompt(prompt)

    def _mirror_to_bubble(self, text: str) -> None:
        if self._bubble_listener is not None:
            n = len(self._active_tasks)
            prefix = f"*[{n} tasks running]*\n" if n > 1 and not text.startswith("*[") else ""
            self._bubble_listener(prefix + text)

    def _refresh_multi_status(self, state: str, fallback_text: str) -> None:
        n = len(self._active_tasks)
        if n > 1:
            self._set_status("executing", f"{n} tasks running…")
        elif n == 1:
            self._set_status(state, fallback_text)
        else:
            self._set_status("idle", "Ready")

    def _dispatch_prompt(self, prompt: str, from_voice: bool = False) -> None:
        if getattr(self, "_destroyed", False):
            return
        self._last_prompt_text = prompt
        self._last_prompt_from_voice = bool(from_voice)
        self._sync_send_state()
        self._hide_welcome()

        with self._get_task_seq_lock():
            if getattr(self, "_destroyed", False):
                return
            self._task_seq += 1
            tid = self._task_seq
        ts = datetime.now().strftime("%H:%M")
        self._append_user_bubble(prompt)
        task = self._create_reply_task(tid, prompt, from_voice, ts)
        self._active_tasks[tid] = task
        self._scroll_feed_to_bottom(force=True)
        self._refresh_multi_status("thinking", "Thinking…")

        def _on_tok_fast(tok: str, _id: int = tid, _fv: bool = from_voice) -> None:
            if getattr(self, "_destroyed", False):
                return
            if self.on_response_token is not None:
                try:
                    self.on_response_token(_id, tok, _fv)
                except Exception:
                    pass
            GLib.idle_add(self._append_token, _id, tok)

        extra_kwargs: Dict[str, Any] = {}
        if not from_voice:
            try:
                sig = inspect.signature(self.engine.process_prompt_async)
                if "on_tchiko_response" in sig.parameters or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                ):
                    extra_kwargs["on_tchiko_response"] = lambda _r: None
            except (TypeError, ValueError):
                pass

        try:
            self.engine.process_prompt_async(
                prompt=prompt,
                on_thought=lambda th, _id=tid: GLib.idle_add(self._on_thought_update, _id, th),
                on_tool_call=lambda name, args, _id=tid: GLib.idle_add(self._on_tool_update, _id, name, args),
                on_token=_on_tok_fast,
                on_complete=lambda _full, _id=tid: GLib.idle_add(self._on_response_complete, _id, _full),
                on_state_change=lambda st, _id=tid: GLib.idle_add(self._on_engine_state, _id, st),
                on_approval_needed=lambda cmd, yes, no: GLib.idle_add(self._prompt_inline_approval, cmd, yes, no),
                on_clarification_needed=lambda payload, _id=tid: GLib.idle_add(self._on_clarification_needed, _id, payload),
                on_experience_event=lambda payload, _id=tid: GLib.idle_add(self._on_experience_event, _id, payload),
                on_phase=lambda phase, text, _id=tid: GLib.idle_add(self._on_phase_update, _id, phase, text),
                **extra_kwargs,
            )
        except Exception:
            self._cleanup_failed_live_task(tid)
            raise

    def _append_user_bubble(self, text: str) -> None:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        bubble = Gtk.Box()
        bubble.get_style_context().add_class("tchiko-user-bubble")
        bubble.set_margin_start(110)
        msg = ui.label(text, wrap=True, selectable=True)
        msg.set_max_width_chars(64)
        bubble.add(msg)
        row.pack_end(bubble, False, True, 0)
        self.feed_box.pack_start(row, False, False, 0)
        row.show_all()

    def _create_reply_task(self, tid: int, prompt: str, from_voice: bool, ts: str) -> _ReplyTask:
        reply = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9)

        head = Gtk.Label(xalign=0.0)
        tag = f"  ·  #{tid}" if len(self._active_tasks) >= 1 else ""
        head.set_markup(
            f"<span foreground='{ui.ACCENT}'>●</span>  <b>Tchiko</b>"
            f"<span size='small' foreground='{ui.TEXT_MUTED}'>   {ts}{tag}</span>"
        )
        reply.pack_start(head, False, False, 0)

        chip_row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        chip_inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        chip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        chip.get_style_context().add_class("tchiko-activity-chip")
        chip_orb = ui.StateOrb(size=15, state="thinking")
        chip_lbl = Gtk.Label(label="Thinking…", xalign=0.0)
        chip_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        chip_lbl.set_max_width_chars(70)
        chip.pack_start(chip_orb, False, False, 0)
        chip.pack_start(chip_lbl, False, False, 0)
        chip_inner.pack_start(chip, False, False, 0)
        chip_row.pack_start(chip_inner, False, False, 0)
        shimmer = ui.ShimmerLoader(height=2, color_hex=ui.VIOLET)
        shimmer.set_hexpand(True)
        chip_row.pack_start(shimmer, True, True, 0)
        reply.pack_start(chip_row, False, False, 0)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        stream_lbl = ui.label("", wrap=True, selectable=True)
        stream_lbl.set_no_show_all(True)
        content.pack_start(stream_lbl, False, False, 0)
        reply.pack_start(content, False, False, 0)

        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        meta = ui.label("", "muted")
        copy_btn = ui.icon_button("edit-copy-symbolic", "Copy reply", pixel_size=14)
        footer.pack_start(copy_btn, False, False, 0)
        footer.pack_start(meta, False, False, 0)
        footer.set_no_show_all(True)
        reply.pack_start(footer, False, False, 0)
        copy_btn.connect("clicked", lambda b, c=content: self._copy_to_clipboard(getattr(c, "_raw_text", ""), b))

        self.feed_box.pack_start(reply, False, False, 0)
        reply.show_all()

        return _ReplyTask(
            task_id=tid,
            prompt=prompt,
            from_voice=from_voice,
            stream_label=stream_lbl,
            content=content,
            chip_row=chip_row,
            chip_label=chip_lbl,
            footer=footer,
            meta=meta,
            chip_orb=chip_orb,
            chip_box=chip,
        )

    @staticmethod
    def _set_task_chip(task: Optional[_ReplyTask], text: str, mode: str = "thinking") -> None:
        if task is None:
            return
        task.chip_label.set_text(" ".join(text.split())[:160])
        if task.chip_orb is not None:
            task.chip_orb.set_state(mode)
        if task.chip_box is not None:
            ctx = task.chip_box.get_style_context()
            for cls in ("listening", "thinking", "executing", "verify", "recover"):
                ctx.remove_class(cls)
            if mode in ("listening", "executing", "verify", "recover"):
                ctx.add_class(mode)

    def _open_command_palette(self) -> None:
        from .command_palette import PaletteAction, TchikoCommandPalette, show_shortcuts_dialog

        actions = [
            PaletteAction("chat", "Go to Chat", "Switch to the conversation feed", "NAV", lambda: self.stack.set_visible_child_name("chat"), badge_class="verified"),
            PaletteAction("system", "Go to System Telemetry", "CPU, memory, disk ring gauges", "NAV", lambda: self.stack.set_visible_child_name("system"), badge_class="verified"),
            PaletteAction("brain", "Go to Adaptive Brain", "Learning curve, knowledge & experiences", "NAV", lambda: self.stack.set_visible_child_name("brain"), badge_class="learn"),
            PaletteAction("activity", "Go to Activity Timeline", "Full log of thoughts, tools, and verifications", "NAV", lambda: self.stack.set_visible_child_name("activity"), badge_class="thinking"),
            PaletteAction("new", "New Chat", "Start a fresh conversation", "CMD", lambda: self._on_new_chat(), shortcut="Ctrl+N", badge_class="tool"),
            PaletteAction("sidebar", "Toggle Chat History Sidebar", "Show or hide saved sessions", "CMD", self._toggle_history_sidebar, shortcut="Ctrl+B", badge_class="draft"),
            PaletteAction("monitor", "Toggle Live Monitor", "Inspect Live Mode service probes & logs", "SYS", self._toggle_live_monitor, shortcut="Ctrl+Shift+L", badge_class="live"),
            PaletteAction("doctor", "Run System Doctor", "Quick health check via /doctor", "TOOL", lambda: self.submit_external_command("/doctor"), badge_class="verify"),
            PaletteAction("settings", "Open Settings", "Configure access, agent, live mode & remote", "SYS", self.on_open_settings, shortcut="Ctrl+,", badge_class="draft"),
            PaletteAction("shortcuts", "Keyboard Shortcuts", "View all shortcuts", "HELP", lambda: show_shortcuts_dialog(self), shortcut="Ctrl+/", badge_class="ask"),
        ]
        if self.on_open_remote is not None:
            actions.append(
                PaletteAction("remote", "Open Tchiko RC Pairing", "Pair encrypted remote control device", "SYS", self.on_open_remote, badge_class="voice")
            )
        if self.on_toggle_voice is not None:
            actions.append(
                PaletteAction("voice", "Toggle Live Voice Mode", "Start or stop live voice & listening", "SYS", self.on_toggle_voice, badge_class="voice")
            )
        pal = getattr(self, "_command_palette", None)
        if pal is not None:
            try:
                pal.destroy()
            except Exception:
                pass
        self._command_palette = TchikoCommandPalette(self, actions)
        self._command_palette.open_palette()

    def _on_thought_update(self, tid: int, thought_text: str) -> bool:
        if getattr(self, "_destroyed", False):
            return False
        task = self._active_tasks.get(tid)
        if task is not None:
            task.steps.append(("think", thought_text))
        self._append_activity("think", thought_text)
        self._set_task_chip(task, thought_text, mode="thinking")
        if task is not None and not task.tokens:
            self._mirror_to_bubble(f"*{thought_text}*")
        return False

    def _on_phase_update(self, tid: int, phase: str, text: str) -> bool:
        if getattr(self, "_destroyed", False):
            return False
        task = self._active_tasks.get(tid)
        pl = phase.lower()
        if task is not None:
            task.steps.append((pl, text))
        self._append_activity(pl, text)
        mode = "verify" if "verif" in pl else ("recover" if ("recover" in pl or "repair" in pl or "roll" in pl) else ("executing" if "tool" in pl or "exec" in pl else "thinking"))
        self._set_task_chip(task, f"[{phase}] {text}", mode=mode)
        return False

    def _on_clarification_needed(self, tid: int, payload: Dict[str, Any]) -> bool:
        if getattr(self, "_destroyed", False):
            return False
        task = self._active_tasks.get(tid)
        if task is not None:
            task.pending_clarification = dict(payload)
        return False

    def _on_experience_event(self, tid: int, payload: Dict[str, Any]) -> bool:
        if getattr(self, "_destroyed", False):
            return False
        task = self._active_tasks.get(tid)
        if task is not None:
            task.pending_exp_events.append(dict(payload))
        return False

    def _open_experience(self, slug: str) -> None:
        self.brain_view.select_subtab("experiences")
        self.experiences_view.select_slug(slug)
        self.stack.set_visible_child_name("brain")

    def open_brain(self, subtab: str = "overview") -> None:
        self.brain_view.select_subtab(subtab)
        self.stack.set_visible_child_name("brain")

    def _render_clarification_card(self, container: Gtk.Box, clar: Dict[str, Any]) -> None:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.get_style_context().add_class("tchiko-clarify-card")

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        badge = Gtk.Label(label="CLARIFY")
        badge.get_style_context().add_class("tchiko-badge")
        badge.get_style_context().add_class("ask")
        header.pack_start(badge, False, False, 0)
        header.pack_start(
            ui.label(str(clar.get("question") or "Could you clarify before I proceed?"), "tchiko-row-title", wrap=True),
            True,
            True,
            0,
        )
        card.pack_start(header, False, False, 0)

        reason = str(clar.get("context") or clar.get("reason") or "").strip()
        if reason:
            card.pack_start(ui.label(reason, "dim", wrap=True), False, False, 0)

        options = list(clar.get("options") or [])
        btn_flow = Gtk.FlowBox()
        btn_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        btn_flow.set_row_spacing(6)
        btn_flow.set_column_spacing(6)
        btn_flow.set_max_children_per_line(3)

        def _pick(answer: str) -> None:
            card.set_sensitive(False)
            self._dispatch_prompt(answer)

        for idx, opt in enumerate(options[:5], 1):
            btn = Gtk.Button()
            btn_lbl = Gtk.Label(label=f"{idx}. {opt}", xalign=0.0)
            btn_lbl.set_line_wrap(True)
            btn_lbl.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            btn_lbl.set_max_width_chars(54)
            btn.add(btn_lbl)
            btn.get_style_context().add_class("tchiko-option-chip")
            btn.connect("clicked", lambda _b, ans=str(opt): _pick(ans))
            btn_flow.add(btn)

        cancel_btn = Gtk.Button(label="Cancel")
        cancel_btn.get_style_context().add_class("tchiko-ghost-btn")
        cancel_btn.connect("clicked", lambda _b: _pick("cancel"))
        btn_flow.add(cancel_btn)

        card.pack_start(btn_flow, False, False, 0)
        card.pack_start(
            ui.label("Click an option above or type your own answer in the chat box.", "muted"),
            False,
            False,
            0,
        )
        container.pack_start(card, False, False, 0)

    def _render_experience_banner(self, container: Gtk.Box, ev: Dict[str, Any]) -> None:
        slug = str(ev.get("slug") or "")
        if not slug:
            return
        banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        banner.get_style_context().add_class("tchiko-exp-banner")

        is_learned = ev.get("event") == "learned"
        badge = Gtk.Label(label="LEARNED" if is_learned else "EXPERIENCE")
        badge.get_style_context().add_class("tchiko-badge")
        badge.get_style_context().add_class("learn" if is_learned else "verify")
        badge.set_valign(Gtk.Align.CENTER)
        banner.pack_start(badge, False, False, 0)

        ver = ev.get("version", 1)
        mat = ev.get("maturity", "")
        summary = (
            f"Saved Python tool `{slug}` v{ver} [{mat}]"
            if is_learned
            else f"Used Python tool `{slug}` v{ver} [{mat}]"
        )
        banner.pack_start(ui.label(summary, "dim", wrap=True), True, True, 0)

        open_btn = Gtk.Button(label="Inspect")
        open_btn.set_valign(Gtk.Align.CENTER)
        open_btn.get_style_context().add_class("tchiko-btn")
        open_btn.connect("clicked", lambda _b, s=slug: self._open_experience(s))
        banner.pack_end(open_btn, False, False, 0)
        container.pack_start(banner, False, False, 0)

    def _on_tool_update(self, tid: int, name: str, args: str) -> bool:
        if getattr(self, "_destroyed", False):
            return False
        tool_cb: Optional[Callable[[str, str], None]] = None
        suppress_unbound_fallback = False
        tool_callbacks = getattr(self, "_task_tool_callbacks", None)
        aborted = getattr(self, "_aborted_live_tids", None)
        live_bound = getattr(self, "_live_bound_tids", None)
        if tool_callbacks is not None or aborted is not None or live_bound is not None:
            with self._get_task_seq_lock():
                if aborted is not None and tid in aborted:
                    return False
                if tool_callbacks is not None:
                    tool_cb = tool_callbacks.get(tid)
                if tool_cb is None and live_bound is not None and tid in live_bound:
                    suppress_unbound_fallback = True
        if tool_cb is None and suppress_unbound_fallback:
            return False
        active_tasks = getattr(self, "_active_tasks", None)
        task = active_tasks.get(tid) if active_tasks is not None else None
        if task is not None:
            task.tools += 1
            task.steps.append(("tool", f"{name}  {args}".strip()))
        self._append_activity("tool", f"{name}  {args}")
        self._set_task_chip(task, f"Running {name}…", mode="executing")
        self._refresh_multi_status("executing", f"Running {name}…")
        resolved_tool_cb = tool_cb if tool_cb is not None else getattr(self, "on_tool_progress", None)
        if resolved_tool_cb is not None:
            try:
                resolved_tool_cb(name, args)
            except Exception:
                pass
        if task is not None and not task.tokens:
            self._mirror_to_bubble(f"*Running `{name}`…*")
        return False

    def _on_engine_state(self, tid: int, state: str) -> bool:
        if getattr(self, "_destroyed", False):
            return False
        if tid in self._active_tasks and state in ("idle", "happy"):
            if len(self._active_tasks) <= 1:
                self.on_ghost_state(state, None)
            return False
        texts = {"idle": "Ready", "happy": "Ready", "thinking": "Thinking…", "executing": "Working…", "alert": "Needs attention"}
        self._mini_renderer.set_emotion(state, duration=4.0)
        self._refresh_multi_status(state, texts.get(state, state.capitalize()))
        self.on_ghost_state(state, None)
        return False

    def _append_token(self, tid: int, token: str) -> bool:
        if getattr(self, "_destroyed", False):
            return False
        task = self._active_tasks.get(tid)
        if task is None:
            return False
        task.tokens.append(token)
        if task.flush_id is None:
            task.flush_id = GLib.timeout_add(35, self._flush_stream, tid)
        return False

    def _flush_stream(self, tid: int) -> bool:
        if getattr(self, "_destroyed", False):
            return False
        task = self._active_tasks.get(tid)
        if task is None:
            return False
        task.flush_id = None
        current = "".join(task.tokens)
        if current.strip():
            task.stream_label.set_markup(ui.streaming_markup(current))
            task.stream_label.show()
            self._scroll_feed_to_bottom()
        self._mirror_to_bubble(current)
        return False

    def _on_response_complete(self, tid: int, final_text: str = "") -> bool:
        done_cb: Optional[Callable[[str, str, bool], None]] = None
        task_callbacks = getattr(self, "_task_done_callbacks", None)
        tool_callbacks = getattr(self, "_task_tool_callbacks", None)
        live_submitted = getattr(self, "_live_submitted_tids", None)
        if task_callbacks is not None or tool_callbacks is not None or live_submitted is not None:
            with self._get_task_seq_lock():
                if task_callbacks is not None:
                    done_cb = task_callbacks.pop(tid, None)
                popped_tool_cb = tool_callbacks.pop(tid, None) if tool_callbacks is not None else None
                was_live_submitted = bool(live_submitted.pop(tid, False)) if live_submitted is not None else False
                if popped_tool_cb is not None or was_live_submitted:
                    self._mark_live_bound_tid_locked(tid)
        active_tasks = getattr(self, "_active_tasks", None)
        task = active_tasks.pop(tid, None) if active_tasks is not None else None
        if task is None:
            return False
        if task.flush_id is not None:
            try:
                GLib.source_remove(task.flush_id)
            except Exception:
                pass
            task.flush_id = None
        if getattr(self, "_destroyed", False):
            return False
        streamed_raw = "".join(task.tokens).strip()
        if task.pending_clarification is None:
            fallback_clar = parse_ask_user_tag(streamed_raw or final_text, original_prompt=task.prompt)
            if fallback_clar is not None:
                task.pending_clarification = fallback_clar.to_dict()
        full_raw = strip_ask_user_tags(streamed_raw) if streamed_raw else strip_ask_user_tags(final_text)
        task.content._raw_text = strip_ask_user_tags(final_text) or full_raw
        if full_raw or task.pending_clarification is None:
            self._render_reply(task.content, full_raw or "*(no reply)*")
        else:
            for child in list(task.content.get_children()):
                task.content.remove(child)
        if task.pending_exp_events:
            for ev in task.pending_exp_events:
                self._render_experience_banner(task.content, ev)
        if task.pending_clarification is not None:
            self._render_clarification_card(task.content, task.pending_clarification)
        elapsed = time.monotonic() - task.started
        took = f"{elapsed:.1f}s" if elapsed < 60 else f"{int(elapsed // 60)}m {int(elapsed % 60)}s"
        tools = task.tools
        if task.steps:
            self._render_steps_card(task.content, task.steps, took, tools)
        task.content.show_all()
        task.chip_row.destroy()

        parts = ([f"{tools} tool call{'s' if tools != 1 else ''}"] if tools else []) + [took]
        task.meta.set_markup(f"<span size='small'>{'  ·  '.join(parts)}</span>")
        task.footer.set_no_show_all(False)
        task.footer.show_all()

        has_clarification = task.pending_clarification is not None
        if full_raw:
            self._mirror_to_bubble(full_raw)
        self._sync_send_state()
        self._refresh_cwd()
        GLib.timeout_add(350, lambda: (self._refresh_sessions_sidebar(), False)[1])
        resolved_done = done_cb if done_cb is not None else self.on_response_done
        if resolved_done is not None:
            try:
                resolved_done(task.prompt, full_raw, task.from_voice)
            except Exception:
                pass
        if has_clarification:
            self._mini_renderer.set_emotion("thinking", duration=4.0)
            self._refresh_multi_status("thinking", "Waiting for your answer")
        elif self._active_tasks:
            self._refresh_multi_status("executing", f"{len(self._active_tasks)} task(s) still running…")
        else:
            self._mini_renderer.set_emotion("happy", duration=4.0)
            self._set_status("idle", "Ready")
            self.on_ghost_state("happy", None)
        self._scroll_feed_to_bottom()
        return False

    def _render_reply(self, container: Gtk.Box, markdown_text: str) -> None:
        """Replace the streaming label with rendered prose and code cards."""
        for child in list(container.get_children()):
            container.remove(child)

        for kind, content, lang in ui.split_markdown_blocks(markdown_text):
            if kind == "code":
                card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
                card.get_style_context().add_class("tchiko-code-card")

                head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                head.get_style_context().add_class("tchiko-code-head")
                shown_lang = "output" if lang in ("", "text") else lang
                head.pack_start(ui.label(shown_lang.upper(), "caption"), True, True, 0)
                c_btn = ui.icon_button("edit-copy-symbolic", "Copy", pixel_size=14)
                c_btn.connect("clicked", lambda b, t=content: self._copy_to_clipboard(t, b))
                head.pack_end(c_btn, False, False, 0)
                card.pack_start(head, False, False, 0)

                body = Gtk.Box()
                body.get_style_context().add_class("tchiko-code-body")
                code_lbl = ui.label("", "tchiko-code-text", wrap=True, selectable=True)
                try:
                    code_lbl.set_markup(ui.highlight_code_pango(content, lang))
                except Exception:
                    code_lbl.set_text(content)
                body.pack_start(code_lbl, True, True, 0)
                card.pack_start(body, False, False, 0)
                container.pack_start(card, False, False, 0)
            else:
                lbl = ui.label("", wrap=True, selectable=True)
                lbl.set_markup(ui.markdown_to_pango(content))
                container.pack_start(lbl, False, False, 0)
        container.show_all()

    @staticmethod
    def _render_steps_card(container: Gtk.Box, steps: List[Tuple[str, str]], took: str, tools: int) -> None:
        """Render a collapsible inline reasoning & tool-call step card at the top of a turn."""
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        card.get_style_context().add_class("tchiko-steps-card")

        summary_parts = [f"{len(steps)} step{'s' if len(steps) != 1 else ''}"]
        if tools:
            summary_parts.append(f"{tools} tool{'s' if tools != 1 else ''}")
        summary_parts.append(took)
        summary_txt = "  ·  ".join(summary_parts)

        toggle = Gtk.Button(label=f"▸  {summary_txt}")
        toggle.set_relief(Gtk.ReliefStyle.NONE)
        toggle.set_halign(Gtk.Align.START)
        toggle.get_style_context().add_class("tchiko-steps-toggle")
        ui.set_accessible_name(toggle, f"Toggle reasoning steps ({summary_txt})")
        card.pack_start(toggle, False, False, 0)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        body.get_style_context().add_class("tchiko-steps-body")
        for kind, text in steps[-20:]:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            kl = kind.lower()
            badge_cls = (
                "tool" if kl == "tool"
                else "verify" if "verif" in kl
                else "recover" if ("recover" in kl or "repair" in kl or "roll" in kl)
                else "thinking"
            )
            badge = ui.label(kl.upper()[:8], "tchiko-badge", badge_cls)
            badge.set_valign(Gtk.Align.START)
            row.pack_start(badge, False, False, 0)
            row.pack_start(ui.label(" ".join(text.split())[:220], "dim", wrap=True, selectable=True), True, True, 0)
            body.pack_start(row, False, False, 0)
        body.set_no_show_all(True)
        body.hide()
        card.pack_start(body, False, False, 0)

        def _toggle_steps(_btn: Gtk.Button) -> None:
            showing = not body.get_visible()
            if showing:
                body.set_no_show_all(False)
                body.show_all()
                body.set_no_show_all(True)
                toggle.set_label(f"▾  {summary_txt}")
            else:
                body.hide()
                toggle.set_label(f"▸  {summary_txt}")

        toggle.connect("clicked", _toggle_steps)
        container.pack_start(card, False, False, 0)
        container.reorder_child(card, 0)

    @staticmethod
    def _copy_to_clipboard(text: str, btn: Gtk.Button) -> None:
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(text, -1)
        ui.flash_button_icon(btn)

    # ── Approval flow ────────────────────────────────────────────────────────
    def _prompt_inline_approval(
        self, cmd: str, approve_cb: Callable[[], None], deny_cb: Callable[[], None]
    ) -> bool:
        if getattr(self, "_destroyed", False):
            return False
        if self._approve_cb is not None or self._deny_cb is not None:
            self._approval_queue.append((cmd, approve_cb, deny_cb))
            return False
        self._show_approval_entry(cmd, approve_cb, deny_cb)
        return False

    def _show_approval_entry(
        self, cmd: str, approve_cb: Callable[[], None], deny_cb: Callable[[], None]
    ) -> None:
        self._approve_cb = approve_cb
        self._deny_cb = deny_cb
        self.approval_cmd_lbl.set_text(cmd)
        self.approval_cmd_lbl.set_tooltip_text(cmd)
        self._set_status("alert", "Waiting for approval")
        self.approval_bar.set_no_show_all(False)
        self.approval_bar.show_all()
        self.approval_bar.set_no_show_all(True)

    def _resolve_approval(self, approved: bool) -> None:
        self.approval_bar.hide()
        cb = self._approve_cb if approved else self._deny_cb
        self._approve_cb = None
        self._deny_cb = None
        if cb:
            cb()
        if self._approval_queue:
            next_cmd, next_approve, next_deny = self._approval_queue.pop(0)
            self._show_approval_entry(next_cmd, next_approve, next_deny)

    def _on_approve_clicked(self, *_args: Any) -> None:
        self._resolve_approval(True)

    def _on_approve_all_clicked(self, *_args: Any) -> None:
        self.config.set_all_permissions(True)
        self._resolve_approval(True)

    def _on_deny_clicked(self, *_args: Any) -> None:
        self._resolve_approval(False)

    def _scroll_feed_to_bottom(self, force: bool = False) -> None:
        """Follow new content, unless the user has scrolled up to read something."""
        if getattr(self, "_destroyed", False):
            return
        adj = self.chat_scroll.get_vadjustment()
        if adj is None:
            return
        near_bottom = adj.get_upper() - adj.get_page_size() - adj.get_value() < 90
        if not (force or near_bottom):
            return

        def _do_scroll() -> bool:
            if getattr(self, "_destroyed", False):
                return False
            cur_adj = self.chat_scroll.get_vadjustment()
            if cur_adj is not None:
                cur_adj.set_value(max(0.0, cur_adj.get_upper() - cur_adj.get_page_size()))
            return False

        GLib.idle_add(_do_scroll)
