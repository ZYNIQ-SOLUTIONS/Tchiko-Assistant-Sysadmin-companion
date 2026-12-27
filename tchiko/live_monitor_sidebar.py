"""Right-hand Live Mode monitor sidebar widget (`tchiko/live_monitor_sidebar.py`).

Displays Live Mode dependency statuses, offers one-click launching for local
services that are currently down, and hosts the live step-by-step event log.
"""

from __future__ import annotations

import html
import threading
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Pango

from . import ui_theme as ui
from .live_monitor import LiveLogEntry, RequirementStatus, STATE_DOWN, status_display_text
from .live_services import (
    STARTABLE_SERVICE_KEYS,
    ServiceLaunchResult,
    ServiceLaunchSpec,
    can_start_service,
    get_managed_service_state,
    resolve_service_launch_spec,
    start_all_down_services,
    start_service,
)

SIDEBAR_WIDTH = 304


class LiveMonitorSidebar(Gtk.Box):
    """Collapsible right-side panel for Live Mode status, service control, and log."""

    def __init__(
        self,
        *,
        get_config: Callable[[], Dict[str, Any]],
        on_toggle: Callable[[], None],
        on_refresh: Callable[[], None],
        on_clear_log: Callable[[], None],
        is_destroyed: Callable[[], bool],
        on_share_screen: Optional[Callable[[], Any]] = None,
        is_screen_active: Optional[Callable[[], bool]] = None,
        is_wayland: Optional[Callable[[], bool]] = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._get_config = get_config
        self._on_toggle = on_toggle
        self._on_refresh = on_refresh
        self._on_clear_log = on_clear_log
        self._is_destroyed = is_destroyed
        self._on_share_screen = on_share_screen
        self._is_screen_active = is_screen_active
        self._is_wayland = is_wayland

        self._starting_keys: set[str] = set()
        self._start_all_busy = False
        self._share_screen_busy = False
        self._share_screen_error = ""
        self._launch_errors: Dict[str, str] = {}
        self._last_rows: List[RequirementStatus] = []
        self._stop_event = threading.Event()
        self._rendered_actions_sig: Optional[Tuple[Any, ...]] = None

        self.get_style_context().add_class("tchiko-live-sidebar")
        self.set_size_request(SIDEBAR_WIDTH, -1)

        # Header
        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        titles.pack_start(ui.label("LIVE MONITOR", "caption", xalign=0.0), False, False, 0)
        self.summary_label = ui.label("Checking Live Mode services…", "dim", xalign=0.0)
        self.summary_label.set_ellipsize(Pango.EllipsizeMode.END)
        titles.pack_start(self.summary_label, False, False, 0)
        head.pack_start(titles, True, True, 0)

        self.refresh_btn = ui.icon_button("view-refresh-symbolic", "Refresh Live Mode status", pixel_size=14)
        self.refresh_btn.connect("clicked", lambda *_: self._on_refresh())
        head.pack_end(self.refresh_btn, False, False, 0)

        self.toggle_btn = Gtk.Button(label="Hide")
        self.toggle_btn.set_valign(Gtk.Align.CENTER)
        self.toggle_btn.get_style_context().add_class("tchiko-btn")
        self.toggle_btn.connect("clicked", lambda *_: self._on_toggle())
        head.pack_end(self.toggle_btn, False, False, 0)
        self.pack_start(head, False, False, 0)

        # Body (guarded by no_show_all so collapsed state survives window.show_all())
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.body.set_no_show_all(True)

        # Service status chips
        chips_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        chips_card.get_style_context().add_class("tchiko-live-monitor")
        chips_card.pack_start(ui.label("STATUS", "caption", xalign=0.0), False, False, 0)
        self.status_box = Gtk.FlowBox()
        self.status_box.set_selection_mode(Gtk.SelectionMode.NONE)
        self.status_box.set_max_children_per_line(2)
        self.status_box.set_min_children_per_line(1)
        self.status_box.set_column_spacing(5)
        self.status_box.set_row_spacing(5)
        self.status_box.set_homogeneous(False)
        chips_card.pack_start(self.status_box, False, False, 0)
        self.body.pack_start(chips_card, False, False, 0)

        # Wayland ScreenCast re-arm banner (shown only on Wayland while capture is inactive)
        self.share_screen_banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.share_screen_banner.get_style_context().add_class("tchiko-live-monitor")
        self.share_screen_banner.set_no_show_all(True)
        share_info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        share_info.pack_start(ui.label("Wayland screen capture paused", "tchiko-service-title", xalign=0.0), False, False, 0)
        self.share_screen_detail = ui.label(
            "Share a screen so visual /desktop goals aren't blind.",
            "tchiko-service-detail",
            wrap=True,
            xalign=0.0,
        )
        share_info.pack_start(self.share_screen_detail, False, False, 0)
        self.share_screen_banner.pack_start(share_info, True, True, 0)
        self.share_screen_btn = Gtk.Button(label="Share Screen")
        self.share_screen_btn.set_valign(Gtk.Align.CENTER)
        self.share_screen_btn.set_tooltip_text("Open GNOME ScreenCast dialog to enable live desktop frames")
        self.share_screen_btn.get_style_context().add_class("tchiko-service-run-btn")
        self.share_screen_btn.connect("clicked", lambda *_: self._on_share_screen_clicked())
        self.share_screen_banner.pack_end(self.share_screen_btn, False, False, 0)
        self.body.pack_start(self.share_screen_banner, False, False, 0)

        # Offline / managed service launcher controls
        self.actions_section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.actions_section.get_style_context().add_class("tchiko-live-monitor")
        self.actions_section.set_no_show_all(True)

        actions_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        actions_head.pack_start(ui.label("SERVICES", "caption", xalign=0.0), True, True, 0)
        self.start_all_btn = Gtk.Button(label="Start all")
        self.start_all_btn.set_valign(Gtk.Align.CENTER)
        self.start_all_btn.set_tooltip_text("Start all down local Live Mode services")
        self.start_all_btn.get_style_context().add_class("tchiko-service-run-btn")
        self.start_all_btn.connect("clicked", lambda *_: self._on_start_all_clicked())
        actions_head.pack_end(self.start_all_btn, False, False, 0)
        self.actions_section.pack_start(actions_head, False, False, 0)

        self.actions_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        self.actions_section.pack_start(self.actions_box, False, False, 0)
        self.body.pack_start(self.actions_section, False, False, 0)

        # Live Mode log (fills remaining sidebar height)
        log_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        log_wrap.get_style_context().add_class("tchiko-live-monitor")
        log_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        log_head.pack_start(ui.label("LIVE MODE LOG", "caption", xalign=0.0), True, True, 0)
        self.clear_btn = Gtk.Button(label="Clear")
        self.clear_btn.get_style_context().add_class("tchiko-btn")
        self.clear_btn.connect("clicked", lambda *_: self._on_clear_log())
        log_head.pack_end(self.clear_btn, False, False, 0)
        log_wrap.pack_start(log_head, False, False, 0)

        self.log_scroll = Gtk.ScrolledWindow()
        self.log_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.log_scroll.get_style_context().add_class("tchiko-scroll")
        self.log_scroll.set_min_content_height(120)
        self.log_list = Gtk.ListBox()
        self.log_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.log_list.get_style_context().add_class("tchiko-timeline")
        empty = ui.label("Live Mode steps will show here as they happen.", "muted", wrap=True, xalign=0.5)
        empty.set_margin_top(18)
        empty.set_margin_bottom(18)
        empty.set_margin_start(8)
        empty.set_margin_end(8)
        empty.show()
        self.log_list.set_placeholder(empty)
        self.log_scroll.add(self.log_list)
        log_wrap.pack_start(self.log_scroll, True, True, 0)
        self.body.pack_start(log_wrap, True, True, 0)

        self.pack_start(self.body, True, True, 0)

    def stop_background_tasks(self) -> None:
        self._stop_event.set()

    def sync_visibility(self, expanded: bool) -> None:
        self.body.set_no_show_all(False)
        if expanded:
            self.body.show_all()
            self.body.set_visible(True)
            self._update_share_screen_visibility()
            self._update_actions_visibility()
        else:
            self.body.hide()
            self.body.set_visible(False)
        self.body.set_no_show_all(True)
        self.toggle_btn.set_label("Hide" if expanded else "Show")

    def render_status(self, rows: Sequence[RequirementStatus], *, live_on: bool) -> int:
        """Render probed requirement chips and down-service action controls. Returns down count."""
        self._last_rows = list(rows)
        for child in list(self.status_box.get_children()):
            self.status_box.remove(child)
        down = 0
        for row in rows:
            chip = Gtk.Label(label=status_display_text(row))
            chip.set_ellipsize(Pango.EllipsizeMode.END)
            chip.set_xalign(0.0)
            chip.set_tooltip_text(row.detail)
            chip.get_style_context().add_class("tchiko-live-chip")
            chip.get_style_context().add_class(row.state)
            self.status_box.add(chip)
            if row.state == STATE_DOWN:
                down += 1
            elif row.key in self._launch_errors:
                self._launch_errors.pop(row.key, None)
        self.status_box.show_all()

        self._update_share_screen_visibility()
        self._render_service_actions(rows)

        summary = "Live Mode on" if live_on else "Live Mode off"
        if down:
            summary += f" · {down} service{'s' if down != 1 else ''} down"
        else:
            summary += " · required services reachable"
        self.summary_label.set_text(summary)
        return down

    def _collect_action_items(
        self,
        rows: Sequence[RequirementStatus],
    ) -> List[Tuple[RequirementStatus, ServiceLaunchSpec, str, str]]:
        cfg = self._get_config()
        items: List[Tuple[RequirementStatus, ServiceLaunchSpec, str, str]] = []
        seen: set[str] = set()
        for row in rows:
            if row.key not in STARTABLE_SERVICE_KEYS or row.key in seen:
                continue
            if not can_start_service(row.key, cfg):
                continue
            managed_state, managed_detail = get_managed_service_state(row.key)
            err = self._launch_errors.get(row.key, "")
            is_starting = row.key in self._starting_keys or managed_state == "starting"
            if row.state != STATE_DOWN and not is_starting and not err and managed_state != "failed":
                continue
            seen.add(row.key)
            spec = resolve_service_launch_spec(row.key, cfg)
            if is_starting:
                state, detail = "starting", managed_detail or "Starting…"
            elif managed_state == "failed":
                state, detail = "failed", managed_detail
            elif err:
                state, detail = "failed", err
            elif spec.can_start:
                state, detail = "down", spec.summary or f"Start {spec.label}"
            else:
                state, detail = "unavailable", spec.reason or "Unavailable"
            items.append((row, spec, state, detail))
        return items

    def _render_service_actions(self, rows: Sequence[RequirementStatus]) -> None:
        items = self._collect_action_items(rows)
        sig = tuple(
            (row.key, state, detail, spec.can_start, self._start_all_busy)
            for row, spec, state, detail in items
        )
        if sig == self._rendered_actions_sig:
            return
        self._rendered_actions_sig = sig

        for child in list(self.actions_box.get_children()):
            self.actions_box.remove(child)

        startable_count = 0
        for row, spec, state, detail in items:
            card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            card.get_style_context().add_class("tchiko-service-row")
            card._service_key = row.key  # type: ignore[attr-defined]

            info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            title = ui.label(row.label, "tchiko-service-title", xalign=0.0)
            title.set_ellipsize(Pango.EllipsizeMode.END)
            sub = ui.label(detail, "tchiko-service-detail", wrap=True, xalign=0.0)
            if state == "failed":
                sub.get_style_context().add_class("error")
            elif state == "starting":
                sub.get_style_context().add_class("starting")
            info.pack_start(title, False, False, 0)
            info.pack_start(sub, False, False, 0)
            card.pack_start(info, True, True, 0)

            if state == "starting":
                btn = Gtk.Button(label="Starting…")
                btn.set_sensitive(False)
            elif spec.can_start:
                btn = Gtk.Button(label="Retry" if state == "failed" else "Run")
                btn.set_tooltip_text(f"Run {spec.summary}" if spec.summary else f"Start {row.label}")
                btn.set_sensitive(not self._start_all_busy)
                btn.connect("clicked", lambda _b, key=row.key: self._on_start_service_clicked(key))
                startable_count += 1
            else:
                btn = Gtk.Button(label="N/A")
                btn.set_tooltip_text(spec.reason or "Cannot be started locally")
                btn.set_sensitive(False)
            btn.set_valign(Gtk.Align.CENTER)
            btn.get_style_context().add_class("tchiko-service-run-btn")
            card.pack_end(btn, False, False, 0)
            self.actions_box.add(card)

        self.start_all_btn.set_label("Starting…" if self._start_all_busy else "Start all")
        self.start_all_btn.set_sensitive(startable_count > 0 and not self._start_all_busy)
        self._update_actions_visibility()

    def _needs_screen_share(self) -> bool:
        if self._on_share_screen is None:
            return False
        try:
            if self._is_wayland is not None:
                wayland = bool(self._is_wayland())
            else:
                from .desktop_agent import detect_display_session

                wayland = detect_display_session() == "wayland"
        except Exception:
            wayland = False
        if not wayland:
            return False
        try:
            active = bool(self._is_screen_active()) if self._is_screen_active is not None else False
        except Exception:
            active = False
        return not active

    def _update_share_screen_visibility(self) -> None:
        show = self._needs_screen_share() and self.body.get_visible()
        if show and self._share_screen_error:
            self.share_screen_detail.set_text(self._share_screen_error)
            self.share_screen_detail.get_style_context().add_class("error")
        else:
            self.share_screen_detail.set_text("Share a screen so visual /desktop goals aren't blind.")
            self.share_screen_detail.get_style_context().remove_class("error")
        self.share_screen_btn.set_label("Sharing…" if self._share_screen_busy else "Share Screen")
        self.share_screen_btn.set_sensitive(not self._share_screen_busy)
        self.share_screen_banner.set_no_show_all(False)
        if show:
            self.share_screen_banner.show_all()
            self.share_screen_banner.set_visible(True)
        else:
            self.share_screen_banner.hide()
            self.share_screen_banner.set_visible(False)
        self.share_screen_banner.set_no_show_all(True)

    def _on_share_screen_clicked(self) -> None:
        if self._is_destroyed() or self._share_screen_busy or self._on_share_screen is None:
            return
        self._share_screen_busy = True
        self._share_screen_error = ""
        self._update_share_screen_visibility()
        cb = self._on_share_screen

        def _worker() -> None:
            ok = True
            detail = ""
            try:
                res = cb()
                if isinstance(res, tuple) and len(res) >= 2:
                    ok = bool(res[0])
                    detail = str(res[1] or "")
            except Exception as exc:
                ok = False
                detail = str(exc)
            if not self._is_destroyed():
                GLib.idle_add(self._on_share_screen_done, ok, detail)

        threading.Thread(target=_worker, daemon=True, name="tchiko-share-screen").start()

    def _on_share_screen_done(self, ok: bool, detail: str) -> bool:
        self._share_screen_busy = False
        if ok:
            self._share_screen_error = ""
        else:
            self._share_screen_error = detail or "Screen share was cancelled or failed."
        self._update_share_screen_visibility()
        self._on_refresh()
        return False

    def _update_actions_visibility(self) -> None:
        has_rows = bool(self.actions_box.get_children())
        self.actions_section.set_no_show_all(False)
        if has_rows and self.body.get_visible():
            self.actions_section.show_all()
            self.actions_section.set_visible(True)
        else:
            self.actions_section.hide()
            self.actions_section.set_visible(False)
        self.actions_section.set_no_show_all(True)

    def _on_start_service_clicked(self, key: str) -> None:
        if self._is_destroyed() or key in self._starting_keys:
            return
        self._starting_keys.add(key)
        self._launch_errors.pop(key, None)
        self._rendered_actions_sig = None
        self._render_service_actions(self._last_rows)
        cfg = dict(self._get_config())

        def _worker() -> None:
            result = start_service(key, cfg)
            if not self._is_destroyed():
                GLib.idle_add(self._on_service_launch_done, result)

        threading.Thread(target=_worker, daemon=True, name=f"tchiko-start-{key}").start()

    def _on_start_all_clicked(self) -> None:
        if self._is_destroyed() or self._start_all_busy:
            return
        self._start_all_busy = True
        self._rendered_actions_sig = None
        self._render_service_actions(self._last_rows)
        cfg = dict(self._get_config())
        snapshot = list(self._last_rows)

        def _worker() -> None:
            results = start_all_down_services(snapshot, cfg, stop_event=self._stop_event)
            if not self._is_destroyed():
                GLib.idle_add(self._on_start_all_done, results)

        threading.Thread(target=_worker, daemon=True, name="tchiko-start-all").start()

    def _on_service_launch_done(self, result: ServiceLaunchResult) -> bool:
        self._starting_keys.discard(result.key)
        if not result.ok:
            self._launch_errors[result.key] = result.message
        if self._is_destroyed():
            return False
        self._rendered_actions_sig = None
        self._render_service_actions(self._last_rows)
        self._on_refresh()
        return False

    def _on_start_all_done(self, results: List[ServiceLaunchResult]) -> bool:
        self._start_all_busy = False
        for result in results:
            self._starting_keys.discard(result.key)
            if not result.ok:
                self._launch_errors[result.key] = result.message
        if self._is_destroyed():
            return False
        self._rendered_actions_sig = None
        self._render_service_actions(self._last_rows)
        self._on_refresh()
        return False

    def append_log_row(self, entry: LiveLogEntry) -> None:
        row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        row._live_text = f"{entry.kind}  {entry.text}"  # type: ignore[attr-defined]
        row._live_seq = entry.seq  # type: ignore[attr-defined]

        meta = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        badge = Gtk.Label(label=entry.kind)
        badge.set_valign(Gtk.Align.CENTER)
        badge.get_style_context().add_class("tchiko-badge")
        badge.get_style_context().add_class(entry.kind.lower())
        ts = Gtk.Label(xalign=1.0)
        ts.set_valign(Gtk.Align.CENTER)
        ts.set_markup(
            f"<span font_family='{ui.PANGO_MONO}' size='small' foreground='{ui.TEXT_MUTED}'>"
            f"{html.escape(entry.ts)}</span>"
        )
        meta.pack_start(badge, False, False, 0)
        meta.pack_end(ts, False, False, 0)

        body = ui.label(entry.text, "dim", wrap=True, selectable=True, xalign=0.0)
        row.pack_start(meta, False, False, 0)
        row.pack_start(body, False, False, 0)
        self.log_list.add(row)
        row.show_all()

    def service_action_buttons(self) -> Dict[str, Gtk.Button]:
        """Return ``{service_key: button}`` for currently rendered service rows."""
        out: Dict[str, Gtk.Button] = {}
        for child in self.actions_box.get_children():
            key = getattr(child, "_service_key", None)
            if not key:
                continue
            for widget in child.get_children():
                if isinstance(widget, Gtk.Button):
                    out[str(key)] = widget
                    break
        return out
