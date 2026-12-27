"""Visual Adaptive Brain Dashboard for Tchiko Desktop GTK3 (`tchiko/brain_view.py`).

Top-level **Brain** section unifying Tchiko's self-learning intelligence:
- **Overview** — Adaptation Rank & XP progress, multi-series PyCairo Brain Learning Curve
  (Knowledge Growth + Adaptation Score % + Reliability %), 6-Pillar Intelligence Breakdown,
  live consolidation delta banner, and active adaptation directives.
- **Knowledge** — Searchable, category-filterable Adaptive Knowledge Graph with Pin,
  Enable/Disable, Promote-to-Skill, Forget, and instant "Teach Brain" composer.
- **Profile** — Learned User Habits (style, domains, favorite commands, workspaces, peak hours)
  and System Fingerprint (host, OS, toolchains, desktop macros).
- **Skills** — Pluggable Markdown runbooks library with match telemetry and detail viewer.
- **Experiences** — Embeds the full `ExperiencesView` as a dedicated sub-tab under Brain.
"""

from __future__ import annotations

from datetime import datetime
import math
import threading
from typing import Any, Callable, Dict, List, Optional

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from . import ui_theme as ui
from .agent_engine import TchikoAgentEngine
from .brain import KnowledgeItem
from .experiences_view import ExperiencesView


def _hex_to_rgb(hex_color: str) -> tuple[float, float, float]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0


def _card(spacing: int = 6) -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
    ctx = box.get_style_context()
    ctx.add_class("tchiko-card")
    ctx.add_class("tchiko-card-pad")
    return box


_CAT_LABELS: Dict[str, str] = {
    "all": "All",
    "user_habit": "Habits",
    "preference": "Preferences",
    "workflow": "Workflows",
    "system_fact": "System",
    "memory": "Memory",
    "error_recovery": "Recoveries",
    "skill_insight": "Skills",
    "experience_insight": "Experiences",
}

_SOURCE_BADGE_CSS: Dict[str, str] = {
    "user_order": "learn",
    "chats": "tool",
    "audit_log": "verified",
    "memory": "ask",
    "skills": "hardened",
    "experiences": "hardened",
    "system": "draft",
}


class BrainCurveChart(Gtk.Image):
    """PyCairo multi-series Brain Learning Curve (Knowledge Growth + Adaptation % + Reliability %)."""

    def __init__(self) -> None:
        super().__init__()
        self._points: List[Dict[str, Any]] = []
        self._last_width: int = 0
        self._chart_h: int = 172
        self.set_size_request(-1, self._chart_h)
        self.connect("size-allocate", self._on_size_allocate)

    def set_metrics(self, metrics: Dict[str, Any]) -> None:
        self._points = list(metrics.get("curve_points") or [])
        self._render()

    def _on_size_allocate(self, _widget: Gtk.Widget, alloc: Gdk.Rectangle) -> None:
        w = max(140, alloc.width)
        if abs(w - self._last_width) >= 8:
            self._last_width = w
            GLib.idle_add(self._render)

    def _render(self) -> bool:
        w = max(140, self._last_width or self.get_allocation().width or 720)
        h = self._chart_h
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        cr = cairo.Context(surface)
        self._draw(cr, w, h)
        self.set_from_pixbuf(ui.surface_to_pixbuf(surface, w, h))
        return False

    def _draw(self, cr: cairo.Context, w: int, h: int) -> None:
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(*_hex_to_rgb(ui.CANVAS_DEEP), 0.94)
        cr.rectangle(0, 0, w, h)
        cr.fill()
        cr.set_operator(cairo.OPERATOR_OVER)

        # Subtle frosted ambient wash
        bg_grad = cairo.LinearGradient(0, 0, w, h)
        bg_grad.add_color_stop_rgba(0.0, 0.65, 0.55, 0.98, 0.05)
        bg_grad.add_color_stop_rgba(0.55, 0.13, 0.83, 0.93, 0.025)
        bg_grad.add_color_stop_rgba(1.0, 0.90, 0.28, 0.30, 0.04)
        cr.set_source(bg_grad)
        cr.rectangle(0, 0, w, h)
        cr.fill()

        pad_l, pad_r, pad_t, pad_b = 40.0, 44.0, 28.0, 26.0
        plot_w = max(40.0, w - pad_l - pad_r)
        plot_h = max(36.0, h - pad_t - pad_b)

        # Header & Legend
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(10.0)
        cr.set_source_rgb(*_hex_to_rgb(ui.TEXT_MUTED))
        cr.move_to(pad_l, 16.0)
        cr.show_text("ADAPTIVE BRAIN LEARNING CURVE")

        c_know = _hex_to_rgb(ui.ACCENT)
        c_adapt = _hex_to_rgb(ui.VIOLET)  # luminous violet
        c_rate = _hex_to_rgb(ui.SUCCESS)

        legend = [
            (c_know, "Knowledge"),
            (c_adapt, "Adaptation %"),
            (c_rate, "Reliability %"),
        ]
        lx = w - pad_r - 270.0
        if lx > pad_l + 180.0:
            cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
            cr.set_font_size(9.2)
            for col, label in legend:
                cr.set_source_rgb(*col)
                cr.arc(lx, 12.5, 3.3, 0, math.tau)
                cr.fill()
                cr.set_source_rgb(*_hex_to_rgb(ui.TEXT_SECONDARY))
                cr.move_to(lx + 7.5, 15.5)
                cr.show_text(label)
                lx += 92.0

        # Gridlines
        gr, gg, gb = _hex_to_rgb(ui.BORDER)
        cr.set_line_width(1.0)
        cr.set_font_size(8.5)
        for frac in (0.0, 0.5, 1.0):
            y = pad_t + plot_h * (1.0 - frac)
            cr.set_source_rgba(gr, gg, gb, 0.72)
            cr.move_to(pad_l, y)
            cr.line_to(pad_l + plot_w, y)
            cr.stroke()
            cr.set_source_rgba(*c_adapt, 0.78)
            cr.move_to(pad_l + plot_w + 6.0, y + 3.0)
            cr.show_text(f"{int(frac * 100)}%")

        pts = self._points
        if len(pts) < 2:
            cr.set_source_rgb(*_hex_to_rgb(ui.TEXT_MUTED))
            cr.set_font_size(10.5)
            cr.move_to(pad_l + 12.0, pad_t + plot_h * 0.52)
            cr.show_text("Click 'Consolidate Now' or interact with Tchiko to populate the Brain learning curve.")
            return

        max_k = max(2, max(int(p.get("knowledge_count", 0)) for p in pts))
        cr.set_source_rgba(*_hex_to_rgb(ui.TEXT_MUTED), 0.9)
        cr.move_to(6.0, pad_t + 4.0)
        cr.show_text(str(max_k))
        cr.move_to(6.0, pad_t + plot_h + 3.0)
        cr.show_text("0")

        n = len(pts)
        know_xy: List[tuple[float, float]] = []
        adapt_xy: List[tuple[float, float]] = []
        rate_xy: List[tuple[float, float]] = []

        for i, pt in enumerate(pts):
            x = pad_l + (plot_w * i / max(1, n - 1))
            k_val = int(pt.get("knowledge_count", 0))
            a_val = max(0.0, min(100.0, float(pt.get("adaptation_score", 0.0))))
            r_val = max(0.0, min(100.0, float(pt.get("success_rate", 0.0))))
            know_xy.append((x, pad_t + plot_h * (1.0 - (k_val / max_k))))
            adapt_xy.append((x, pad_t + plot_h * (1.0 - (a_val / 100.0))))
            rate_xy.append((x, pad_t + plot_h * (1.0 - (r_val / 100.0))))

        # Soft gradient fill under Knowledge curve
        grad = cairo.LinearGradient(0, pad_t, 0, pad_t + plot_h)
        grad.add_color_stop_rgba(0.0, c_know[0], c_know[1], c_know[2], 0.24)
        grad.add_color_stop_rgba(1.0, c_know[0], c_know[1], c_know[2], 0.02)
        cr.move_to(know_xy[0][0], pad_t + plot_h)
        for x, y in know_xy:
            cr.line_to(x, y)
        cr.line_to(know_xy[-1][0], pad_t + plot_h)
        cr.close_path()
        cr.set_source(grad)
        cr.fill()

        # Soft gradient fill under Adaptation curve (violet glow)
        a_grad = cairo.LinearGradient(0, pad_t, 0, pad_t + plot_h)
        a_grad.add_color_stop_rgba(0.0, c_adapt[0], c_adapt[1], c_adapt[2], 0.18)
        a_grad.add_color_stop_rgba(1.0, c_adapt[0], c_adapt[1], c_adapt[2], 0.01)
        cr.move_to(adapt_xy[0][0], pad_t + plot_h)
        for x, y in adapt_xy:
            cr.line_to(x, y)
        cr.line_to(adapt_xy[-1][0], pad_t + plot_h)
        cr.close_path()
        cr.set_source(a_grad)
        cr.fill()

        # Draw series strokes with subtle halo
        def _stroke_series(coords: List[tuple[float, float]], col: tuple[float, float, float], width: float, dashed: bool = False) -> None:
            cr.save()
            cr.set_line_join(cairo.LINE_JOIN_ROUND)
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            if dashed:
                cr.set_dash([4.0, 3.0])
            else:
                cr.set_source_rgba(col[0], col[1], col[2], 0.22)
                cr.set_line_width(width + 3.6)
                cr.move_to(*coords[0])
                for x, y in coords[1:]:
                    cr.line_to(x, y)
                cr.stroke()
            cr.set_source_rgb(*col)
            cr.set_line_width(width)
            cr.move_to(*coords[0])
            for x, y in coords[1:]:
                cr.line_to(x, y)
            cr.stroke()
            cr.restore()

        _stroke_series(rate_xy, c_rate, 1.5, dashed=True)
        _stroke_series(know_xy, c_know, 2.2)
        _stroke_series(adapt_xy, c_adapt, 2.4)

        # Glowing endpoint milestone dots
        for coords, col in ((know_xy, c_know), (adapt_xy, c_adapt), (rate_xy, c_rate)):
            ex, ey = coords[-1]
            cr.set_source_rgba(col[0], col[1], col[2], 0.22)
            cr.arc(ex, ey, 8.0, 0, math.tau)
            cr.fill()
            cr.set_source_rgba(col[0], col[1], col[2], 0.42)
            cr.arc(ex, ey, 5.0, 0, math.tau)
            cr.fill()
            cr.set_source_rgb(*col)
            cr.arc(ex, ey, 2.8, 0, math.tau)
            cr.fill()
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.90)
            cr.arc(ex, ey, 1.1, 0, math.tau)
            cr.fill()

        # X-axis start/end dates
        def _short_ts(raw: str) -> str:
            if not raw:
                return ""
            try:
                dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                return dt.strftime("%b %d %H:%M")
            except Exception:
                return raw[:10]

        cr.set_source_rgb(*_hex_to_rgb(ui.TEXT_MUTED))
        cr.set_font_size(8.5)
        t0 = _short_ts(str(pts[0].get("ts", "")))
        t1 = _short_ts(str(pts[-1].get("ts", "")))
        if t0:
            cr.move_to(pad_l, h - 7.0)
            cr.show_text(t0)
        if t1:
            ext = cr.text_extents(t1)
            cr.move_to(pad_l + plot_w - ext.width, h - 7.0)
            cr.show_text(t1)


class BrainPillarChart(Gtk.Image):
    """PyCairo 6-Pillar Intelligence Breakdown horizontal bar chart."""

    PILLARS = (
        ("user_habits", "User Habits & Style", ui.SKY),
        ("command_fluency", "Command & Log Fluency", ui.SUCCESS),
        ("memory_depth", "Memory & Recall Depth", ui.VIOLET),
        ("system_mastery", "System & Host Mastery", ui.BLUE),
        ("experiences", "Learned Experiences", ui.WARNING),
        ("skills_coverage", "Skills & Runbooks", ui.PINK),
    )

    def __init__(self) -> None:
        super().__init__()
        self._pillars: Dict[str, float] = {}
        self._last_width: int = 0
        self._chart_h: int = 166
        self.set_size_request(-1, self._chart_h)
        self.connect("size-allocate", self._on_size_allocate)

    def set_pillars(self, pillars: Dict[str, float]) -> None:
        self._pillars = dict(pillars or {})
        self._render()

    def _on_size_allocate(self, _widget: Gtk.Widget, alloc: Gdk.Rectangle) -> None:
        w = max(140, alloc.width)
        if abs(w - self._last_width) >= 8:
            self._last_width = w
            GLib.idle_add(self._render)

    def _render(self) -> bool:
        w = max(140, self._last_width or self.get_allocation().width or 360)
        h = self._chart_h
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        cr = cairo.Context(surface)
        self._draw(cr, w, h)
        self.set_from_pixbuf(ui.surface_to_pixbuf(surface, w, h))
        return False

    def _draw(self, cr: cairo.Context, w: int, h: int) -> None:
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(*_hex_to_rgb(ui.CANVAS_DEEP), 0.94)
        cr.rectangle(0, 0, w, h)
        cr.fill()
        cr.set_operator(cairo.OPERATOR_OVER)

        # Subtle frosted ambient wash
        bg_grad = cairo.LinearGradient(0, 0, w, h)
        bg_grad.add_color_stop_rgba(0.0, 0.65, 0.55, 0.98, 0.05)
        bg_grad.add_color_stop_rgba(0.55, 0.13, 0.83, 0.93, 0.025)
        bg_grad.add_color_stop_rgba(1.0, 0.90, 0.28, 0.30, 0.04)
        cr.set_source(bg_grad)
        cr.rectangle(0, 0, w, h)
        cr.fill()

        pad_x = 12.0
        row_h = (h - 14.0) / len(self.PILLARS)
        bar_x = 152.0
        bar_w = max(60.0, w - bar_x - 46.0)

        for idx, (key, label, color_hex) in enumerate(self.PILLARS):
            val = max(0.0, min(100.0, float(self._pillars.get(key, 0.0))))
            y = 10.0 + idx * row_h

            cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
            cr.set_font_size(9.5)
            cr.set_source_rgb(*_hex_to_rgb(ui.TEXT_SECONDARY))
            cr.move_to(pad_x, y + 12.0)
            cr.show_text(label)

            # Track
            track_y = y + 5.0
            track_h = 8.0
            cr.set_source_rgba(*_hex_to_rgb(ui.BORDER), 0.9)
            cr.rectangle(bar_x, track_y, bar_w, track_h)
            cr.fill()

            # Fill
            fill_w = max(2.0, bar_w * (val / 100.0)) if val > 0 else 0.0
            if fill_w > 0:
                cr.set_source_rgb(*_hex_to_rgb(color_hex))
                cr.rectangle(bar_x, track_y, fill_w, track_h)
                cr.fill()

            # Value %
            cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(9.2)
            cr.set_source_rgb(*_hex_to_rgb(ui.TEXT))
            cr.move_to(bar_x + bar_w + 8.0, y + 12.0)
            cr.show_text(f"{val:.0f}%")


class BrainView(Gtk.Box):
    """Top-level Brain dashboard with Overview, Knowledge, Profile, Skills, and Experiences sub-tabs."""

    def __init__(
        self,
        engine: TchikoAgentEngine,
        on_run_in_chat: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.engine = engine
        self.on_run_in_chat = on_run_in_chat
        self._filter_cat: str = "all"
        self._search_text: str = ""
        self._selected_item_id: Optional[str] = None
        self._item_rows: Dict[str, Gtk.ListBoxRow] = {}
        self._skill_search_text: str = ""
        self._selected_skill_name: Optional[str] = None

        self._build_ui()
        self.engine.brain.subscribe(self._on_brain_changed)
        self.connect("destroy", self._on_destroy)
        self.refresh()

    def _on_destroy(self, *_args: object) -> None:
        self.engine.brain.unsubscribe(self._on_brain_changed)

    def _on_brain_changed(self, event: str, payload: Dict[str, Any]) -> None:
        def _apply() -> bool:
            if event == "consolidated" and isinstance(payload.get("result"), dict):
                self._show_delta_banner(payload["result"].get("summary", "Brain consolidated."))
            elif event == "taught" and isinstance(payload.get("item"), dict):
                self._show_delta_banner(f"Learned & pinned: {payload['item'].get('title', '')}")
            self.refresh()
            return False

        GLib.idle_add(_apply)

    def select_subtab(self, name: str) -> None:
        if name in ("overview", "knowledge", "profile", "skills", "experiences"):
            self.sub_stack.set_visible_child_name(name)
            if name == "experiences":
                self.experiences_view.refresh()

    # ── UI Construction ───────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        # Top Brain Header Strip
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        header.set_margin_start(18)
        header.set_margin_end(18)
        header.set_margin_top(12)
        header.set_margin_bottom(8)

        title_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        title_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title_row.pack_start(ui.label("Brain", "display"), False, False, 0)
        self.rank_badge = ui.label("Lv.1 · Spark", "tchiko-badge learn")
        title_row.pack_start(self.rank_badge, False, False, 0)
        title_col.pack_start(title_row, False, False, 0)

        self.sync_status_lbl = ui.label("Self-learning companion knowledge across chats, commands, memory, skills & experiences", "dim")
        title_col.pack_start(self.sync_status_lbl, False, False, 0)
        header.pack_start(title_col, True, True, 0)

        self.teach_toggle_btn = Gtk.Button.new_with_label("Teach Brain")
        self.teach_toggle_btn.get_style_context().add_class("tchiko-btn")
        self.teach_toggle_btn.connect("clicked", self._on_toggle_teach_bar)
        header.pack_start(self.teach_toggle_btn, False, False, 0)

        self.consolidate_btn = Gtk.Button.new_with_label("Consolidate Now")
        self.consolidate_btn.get_style_context().add_class("tchiko-btn-primary")
        self.consolidate_btn.set_tooltip_text("Scan chats, audit logs, memory, skills, experiences, and system now")
        self.consolidate_btn.connect("clicked", self._on_consolidate_clicked)
        header.pack_start(self.consolidate_btn, False, False, 0)

        refresh_btn = ui.icon_button("view-refresh-symbolic", "Refresh Brain dashboard")
        refresh_btn.connect("clicked", lambda _b: self.refresh())
        header.pack_start(refresh_btn, False, False, 0)
        self.pack_start(header, False, False, 0)

        # Collapsible "Teach Brain" quick bar
        self.teach_revealer = Gtk.Revealer()
        self.teach_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        teach_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        teach_box.set_margin_start(18)
        teach_box.set_margin_end(18)
        teach_box.set_margin_bottom(8)
        self.teach_entry = Gtk.Entry()
        self.teach_entry.set_placeholder_text("Teach Tchiko a permanent rule, preference, or host fact (e.g. Always use uv instead of pip)…")
        self.teach_entry.connect("activate", self._on_teach_submit)
        teach_box.pack_start(self.teach_entry, True, True, 0)
        save_teach_btn = Gtk.Button.new_with_label("Pin to Brain")
        save_teach_btn.get_style_context().add_class("tchiko-btn-primary")
        save_teach_btn.connect("clicked", self._on_teach_submit)
        teach_box.pack_start(save_teach_btn, False, False, 0)
        self.teach_revealer.add(teach_box)
        self.pack_start(self.teach_revealer, False, False, 0)

        # Collapsible consolidation delta banner
        self.delta_revealer = Gtk.Revealer()
        self.delta_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        delta_card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        delta_card.get_style_context().add_class("tchiko-exp-banner")
        delta_card.set_margin_start(18)
        delta_card.set_margin_end(18)
        delta_card.set_margin_bottom(8)
        self.delta_lbl = ui.label("", "dim", wrap=True)
        delta_card.pack_start(self.delta_lbl, True, True, 0)
        dismiss_btn = ui.icon_button("window-close-symbolic", "Dismiss")
        dismiss_btn.connect("clicked", lambda _b: self.delta_revealer.set_reveal_child(False))
        delta_card.pack_start(dismiss_btn, False, False, 0)
        self.delta_revealer.add(delta_card)
        self.pack_start(self.delta_revealer, False, False, 0)

        # Sub-navigation bar (Overview | Knowledge | Profile | Skills | Experiences)
        sub_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        sub_bar.set_margin_start(18)
        sub_bar.set_margin_end(18)
        sub_bar.set_margin_bottom(8)
        self.sub_stack = Gtk.Stack()
        self.sub_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.sub_stack.set_transition_duration(140)

        switcher = Gtk.StackSwitcher()
        switcher.set_stack(self.sub_stack)
        switcher.get_style_context().add_class("tchiko-brain-switcher")
        sub_bar.pack_start(switcher, False, False, 0)
        self.pack_start(sub_bar, False, False, 0)

        self.sub_stack.add_titled(self._build_overview_tab(), "overview", "Overview")
        self.sub_stack.add_titled(self._build_knowledge_tab(), "knowledge", "Knowledge")
        self.sub_stack.add_titled(self._build_profile_tab(), "profile", "User & System")
        self.sub_stack.add_titled(self._build_skills_tab(), "skills", "Skills")
        self.experiences_view = ExperiencesView(self.engine, on_run_in_chat=self.on_run_in_chat)
        self.sub_stack.add_titled(self.experiences_view, "experiences", "Experiences")
        self.pack_start(self.sub_stack, True, True, 0)

    def _build_overview_tab(self) -> Gtk.Widget:
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        body.set_margin_start(18)
        body.set_margin_end(18)
        body.set_margin_top(4)
        body.set_margin_bottom(18)

        # KPI Row (reflows smoothly across narrow widths)
        kpi_row = Gtk.FlowBox()
        kpi_row.set_selection_mode(Gtk.SelectionMode.NONE)
        kpi_row.set_homogeneous(True)
        kpi_row.set_column_spacing(10)
        kpi_row.set_row_spacing(10)
        kpi_row.set_min_children_per_line(1)
        kpi_row.set_max_children_per_line(4)

        # Adaptation Ring Gauge Card
        gauge_card = _card(spacing=4)
        gauge_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.adapt_gauge = ui.RingGauge(56)
        gauge_box.pack_start(self.adapt_gauge, False, False, 0)
        lvl_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        lvl_col.set_valign(Gtk.Align.CENTER)
        self.lvl_title_lbl = ui.label("Lv.1 Spark", "title")
        self.lvl_xp_lbl = ui.label("0 / 60 XP", "dim")
        self.lvl_bar = Gtk.ProgressBar()
        self.lvl_bar.set_size_request(80, 6)
        self.lvl_bar.set_hexpand(True)
        lvl_col.pack_start(self.lvl_title_lbl, False, False, 0)
        lvl_col.pack_start(self.lvl_xp_lbl, False, False, 0)
        lvl_col.pack_start(self.lvl_bar, False, False, 0)
        gauge_box.pack_start(lvl_col, True, True, 0)
        gauge_card.pack_start(gauge_box, True, True, 0)
        kpi_row.add(gauge_card)

        self.kpi_nodes_val, c1 = self._make_kpi_card("KNOWLEDGE NODES", "0", "0 pinned")
        self.kpi_signals_val, c2 = self._make_kpi_card("SIGNALS ANALYZED", "0", "chats + commands")
        self.kpi_sources_val, c3 = self._make_kpi_card("ACTIVE SOURCES", "0 / 6", "all feeds unified")
        self.kpi_applied_val, c4 = self._make_kpi_card("BRAIN RECALLS", "0", "applied in prompts")
        for c in (c1, c2, c3, c4):
            kpi_row.add(c)
        body.pack_start(kpi_row, False, False, 0)

        # Unified Brain Learning Curve Card
        curve_card = _card(spacing=4)
        self.brain_curve = BrainCurveChart()
        curve_card.pack_start(self.brain_curve, True, True, 0)
        body.pack_start(curve_card, False, False, 0)

        # Resizable two-column lower section: 6-Pillar Breakdown | Active Adaptation Directives
        lower = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        lower.set_wide_handle(True)

        pillar_card = _card(spacing=6)
        pillar_card.pack_start(ui.label("6-PILLAR INTELLIGENCE BREAKDOWN", "caption"), False, False, 4)
        self.pillar_chart = BrainPillarChart()
        pillar_card.pack_start(self.pillar_chart, True, True, 0)
        lower.pack1(pillar_card, resize=True, shrink=True)

        rules_card = _card(spacing=6)
        rules_card.set_margin_start(6)
        rules_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        rules_hdr.pack_start(ui.label("ACTIVE ADAPTATION DIRECTIVES", "caption"), True, True, 0)
        open_exp_btn = Gtk.Button.new_with_label("Open Experiences →")
        open_exp_btn.get_style_context().add_class("tchiko-btn")
        open_exp_btn.connect("clicked", lambda _b: self.select_subtab("experiences"))
        rules_hdr.pack_start(open_exp_btn, False, False, 0)
        rules_card.pack_start(rules_hdr, False, False, 4)
        self.rules_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        rules_card.pack_start(self.rules_box, True, True, 0)
        lower.pack2(rules_card, resize=True, shrink=True)

        body.pack_start(lower, False, False, 0)

        scroll.add(body)
        return scroll

    def _make_kpi_card(self, title: str, value: str, sub: str) -> tuple[Gtk.Label, Gtk.Box]:
        box = _card(spacing=2)
        box.pack_start(ui.label(title, "caption"), False, False, 0)
        val_lbl = ui.label(value, "title")
        box.pack_start(val_lbl, False, False, 2)
        sub_lbl = ui.label(sub, "dim")
        val_lbl._sub_lbl = sub_lbl  # type: ignore[attr-defined]
        box.pack_start(sub_lbl, False, False, 0)
        return val_lbl, box

    def _build_knowledge_tab(self) -> Gtk.Widget:
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        root.set_margin_start(18)
        root.set_margin_end(18)
        root.set_margin_top(4)
        root.set_margin_bottom(14)

        # Filter & Search Toolbar (category pills wrap cleanly when narrow)
        toolbar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.k_search = Gtk.SearchEntry()
        self.k_search.set_placeholder_text("Search learned knowledge, habits, commands, memories…")
        self.k_search.connect("search-changed", self._on_k_search_changed)
        toolbar.pack_start(self.k_search, False, False, 0)

        self._cat_buttons: Dict[str, Gtk.ToggleButton] = {}
        pills_box = Gtk.FlowBox()
        pills_box.set_selection_mode(Gtk.SelectionMode.NONE)
        pills_box.set_column_spacing(5)
        pills_box.set_row_spacing(5)
        pills_box.set_min_children_per_line(2)
        pills_box.set_max_children_per_line(7)
        for key in ("all", "user_habit", "preference", "workflow", "memory", "system_fact", "error_recovery"):
            btn = Gtk.ToggleButton(label=_CAT_LABELS[key])
            btn.get_style_context().add_class("tchiko-btn")
            btn.set_active(key == "all")
            btn.connect("toggled", self._on_cat_toggled, key)
            self._cat_buttons[key] = btn
            pills_box.add(btn)
        toolbar.pack_start(pills_box, False, False, 0)
        root.pack_start(toolbar, False, False, 0)

        # Master-detail Paned
        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        paned.set_wide_handle(True)
        paned.set_position(390)

        left_scroll = Gtk.ScrolledWindow()
        left_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.k_listbox = Gtk.ListBox()
        self.k_listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.k_listbox.get_style_context().add_class("tchiko-exp-list")
        self.k_listbox.connect("row-selected", self._on_k_row_selected)
        left_scroll.add(self.k_listbox)
        paned.pack1(left_scroll, resize=True, shrink=True)

        right_scroll = Gtk.ScrolledWindow()
        right_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        insp = _card(spacing=6)
        insp.set_margin_start(10)

        self.k_insp_title = ui.label("Select a knowledge node", "title", wrap=True)
        self.k_insp_meta = ui.label("", "dim", wrap=True)
        self.k_insp_summary = ui.label("", wrap=True, selectable=True)
        self.k_insp_tags = ui.label("", "dim", wrap=True)
        self.k_insp_evidence = ui.label("", "dim", wrap=True, selectable=True)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.btn_k_pin = Gtk.Button.new_with_label("Pin")
        self.btn_k_pin.get_style_context().add_class("tchiko-btn")
        self.btn_k_pin.connect("clicked", self._on_k_pin)
        self.btn_k_toggle = Gtk.Button.new_with_label("Disable")
        self.btn_k_toggle.get_style_context().add_class("tchiko-btn")
        self.btn_k_toggle.connect("clicked", self._on_k_toggle)
        self.btn_k_promote = Gtk.Button.new_with_label("Promote to Skill")
        self.btn_k_promote.get_style_context().add_class("tchiko-btn")
        self.btn_k_promote.connect("clicked", self._on_k_promote)
        self.btn_k_delete = Gtk.Button.new_with_label("Forget")
        self.btn_k_delete.get_style_context().add_class("tchiko-btn")
        self.btn_k_delete.connect("clicked", self._on_k_delete)
        for b in (self.btn_k_pin, self.btn_k_toggle, self.btn_k_promote, self.btn_k_delete):
            btn_row.pack_start(b, False, False, 0)

        insp.pack_start(self.k_insp_title, False, False, 0)
        insp.pack_start(self.k_insp_meta, False, False, 4)
        insp.pack_start(btn_row, False, False, 6)
        insp.pack_start(ui.label("SUMMARY", "section"), False, False, 4)
        insp.pack_start(self.k_insp_summary, False, False, 4)
        insp.pack_start(ui.label("TAGS", "section"), False, False, 4)
        insp.pack_start(self.k_insp_tags, False, False, 4)
        insp.pack_start(ui.label("EVIDENCE", "section"), False, False, 4)
        insp.pack_start(self.k_insp_evidence, False, False, 4)

        right_scroll.add(insp)
        paned.pack2(right_scroll, resize=True, shrink=False)
        root.pack_start(paned, True, True, 0)
        return root

    def _build_profile_tab(self) -> Gtk.Widget:
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        grid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        grid.set_homogeneous(True)
        grid.set_margin_start(18)
        grid.set_margin_end(18)
        grid.set_margin_top(6)
        grid.set_margin_bottom(18)

        user_card = _card(spacing=6)
        user_card.pack_start(ui.label("HOW TCHIKO SEES YOUR STYLE & HABITS", "caption"), False, False, 4)
        self.profile_user_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        user_card.pack_start(self.profile_user_box, True, True, 0)
        grid.pack_start(user_card, True, True, 0)

        sys_card = _card(spacing=6)
        sys_card.pack_start(ui.label("SYSTEM & ENVIRONMENT FINGERPRINT", "caption"), False, False, 4)
        self.profile_sys_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        sys_card.pack_start(self.profile_sys_box, True, True, 0)
        grid.pack_start(sys_card, True, True, 0)

        scroll.add(grid)
        return scroll

    def _build_skills_tab(self) -> Gtk.Widget:
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        root.set_margin_start(18)
        root.set_margin_end(18)
        root.set_margin_top(4)
        root.set_margin_bottom(14)

        self.skill_search = Gtk.SearchEntry()
        self.skill_search.set_placeholder_text("Search skills and runbooks…")
        self.skill_search.connect("search-changed", self._on_skill_search_changed)
        root.pack_start(self.skill_search, False, False, 0)

        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        paned.set_wide_handle(True)
        paned.set_position(320)

        left_scroll = Gtk.ScrolledWindow()
        left_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.skill_listbox = Gtk.ListBox()
        self.skill_listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.skill_listbox.get_style_context().add_class("tchiko-exp-list")
        self.skill_listbox.connect("row-selected", self._on_skill_row_selected)
        left_scroll.add(self.skill_listbox)
        paned.pack1(left_scroll, resize=True, shrink=True)

        right_scroll = Gtk.ScrolledWindow()
        right_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        s_insp = _card(spacing=6)
        s_insp.set_margin_start(10)
        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.skill_insp_title = ui.label("Select a skill", "title", wrap=True)
        hdr.pack_start(self.skill_insp_title, True, True, 0)
        self.btn_skill_run = Gtk.Button.new_with_label("Open in Chat")
        self.btn_skill_run.get_style_context().add_class("tchiko-btn-primary")
        self.btn_skill_run.connect("clicked", self._on_skill_run_in_chat)
        hdr.pack_start(self.btn_skill_run, False, False, 0)
        s_insp.pack_start(hdr, False, False, 4)

        self.skill_insp_meta = ui.label("", "dim", wrap=True)
        s_insp.pack_start(self.skill_insp_meta, False, False, 4)
        self.skill_insp_body = ui.label("", "tchiko-code-text", wrap=True, selectable=True)
        s_insp.pack_start(self.skill_insp_body, True, True, 4)
        right_scroll.add(s_insp)
        paned.pack2(right_scroll, resize=True, shrink=False)

        root.pack_start(paned, True, True, 0)
        return root

    # ── Data Refresh ──────────────────────────────────────────────────────────
    def refresh(self) -> None:
        payload = self.engine.brain.export_payload()
        metrics = payload["metrics"]
        lvl = metrics["level_info"]
        score = float(metrics["adaptation_score"])
        src = metrics["stats"].get("sources", {})

        self.rank_badge.set_text(f"Lv.{lvl['level']} · {lvl['rank']} · {score:.0f}%")
        last_ts = metrics["stats"].get("last_consolidated_at") or ""
        sync_str = f"Last sync: {last_ts[:19].replace('T', ' ')} UTC" if last_ts else "Ready to consolidate"
        next_sec = metrics.get("next_sync_sec")
        if next_sec is not None:
            sync_str += f" · Auto-sync every {metrics.get('interval_min', 15)}m"
        self.sync_status_lbl.set_text(sync_str)

        self.adapt_gauge.set_fraction(score / 100.0)
        self.lvl_title_lbl.set_text(f"Lv.{lvl['level']} {lvl['rank']}")
        self.lvl_xp_lbl.set_text(f"{lvl['xp']} / {lvl['next_xp']} XP → {lvl['next_rank']}")
        self.lvl_bar.set_fraction(float(lvl.get("level_progress", 0.0)))

        self.kpi_nodes_val.set_text(str(metrics["total_knowledge"]))
        self.kpi_nodes_val._sub_lbl.set_text(f"{metrics['pinned_count']} pinned · {metrics['total_reinforcements']} reinforcements")  # type: ignore[attr-defined]

        total_sig = int(src.get("messages", 0)) + int(src.get("audit_commands", 0)) + int(src.get("mem0_facts", 0))
        self.kpi_signals_val.set_text(str(total_sig))
        self.kpi_signals_val._sub_lbl.set_text(f"{src.get('messages', 0)} msgs · {src.get('audit_commands', 0)} cmds")  # type: ignore[attr-defined]

        self.kpi_sources_val.set_text(f"{metrics['active_sources']} / {metrics['total_sources']}")
        self.kpi_sources_val._sub_lbl.set_text(f"{src.get('skills', 0)} skills · {src.get('experiences', 0)} experiences")  # type: ignore[attr-defined]

        self.kpi_applied_val.set_text(str(metrics.get("total_applied", 0)))
        self.kpi_applied_val._sub_lbl.set_text(f"{metrics['stats'].get('total_consolidations', 0)} consolidations")  # type: ignore[attr-defined]

        self.brain_curve.set_metrics(metrics)
        self.pillar_chart.set_pillars(metrics.get("pillars") or {})
        self._populate_rules(metrics.get("user_profile", {}).get("adaptation_rules") or [])
        self._populate_knowledge_list()
        self._populate_profile(metrics.get("user_profile") or {}, metrics.get("system_profile") or {})
        self._populate_skills(payload.get("skills") or [])

    def _populate_rules(self, rules: List[str]) -> None:
        for ch in list(self.rules_box.get_children()):
            self.rules_box.remove(ch)
        if not rules:
            self.rules_box.pack_start(
                ui.label("No adaptation directives yet — click 'Consolidate Now' or 'Teach Brain'.", "dim", wrap=True),
                False, False, 0,
            )
        else:
            for r in rules[:7]:
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                row.pack_start(ui.label("•", "tchiko-badge tool"), False, False, 0)
                row.pack_start(ui.label(r, wrap=True), True, True, 0)
                self.rules_box.pack_start(row, False, False, 0)
        self.rules_box.show_all()

    def _populate_knowledge_list(self) -> None:
        for ch in list(self.k_listbox.get_children()):
            self.k_listbox.remove(ch)
        self._item_rows.clear()

        items = self.engine.brain.list_knowledge(
            category=self._filter_cat,
            query=self._search_text,
            include_disabled=True,
        )
        for it in items:
            row = Gtk.ListBoxRow()
            row._item_id = it.id  # type: ignore[attr-defined]
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            box.set_margin_start(8)
            box.set_margin_end(8)
            box.set_margin_top(6)
            box.set_margin_bottom(6)

            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            prefix = "📌 " if it.pinned else ("" if it.enabled else "⏸ ")
            t_lbl = ui.label(f"{prefix}{it.title}", "heading" if it.enabled else "dim", wrap=False)
            t_lbl.set_ellipsize(Pango.EllipsizeMode.END)
            top.pack_start(t_lbl, True, True, 0)
            src_css = _SOURCE_BADGE_CSS.get(it.source, "draft")
            top.pack_start(ui.label(it.source.upper(), f"tchiko-badge {src_css}"), False, False, 0)
            box.pack_start(top, False, False, 0)

            sub = ui.label(
                f"{_CAT_LABELS.get(it.category, it.category)} · {int(it.confidence * 100)}% conf · "
                f"{it.reinforcements}x observed · {it.applied_count}x recalled",
                "dim",
            )
            box.pack_start(sub, False, False, 0)
            row.add(box)
            self.k_listbox.add(row)
            self._item_rows[it.id] = row

        self.k_listbox.show_all()
        if self._selected_item_id and self._selected_item_id in self._item_rows:
            self.k_listbox.select_row(self._item_rows[self._selected_item_id])
        elif items:
            self.k_listbox.select_row(self._item_rows[items[0].id])
        else:
            self._render_k_inspector(None)

    def _render_k_inspector(self, item: Optional[KnowledgeItem]) -> None:
        if item is None:
            self.k_insp_title.set_text("No knowledge item selected")
            self.k_insp_meta.set_text("")
            self.k_insp_summary.set_text("Consolidate your Brain or click 'Teach Brain' to add knowledge.")
            self.k_insp_tags.set_text("")
            self.k_insp_evidence.set_text("")
            for b in (self.btn_k_pin, self.btn_k_toggle, self.btn_k_promote, self.btn_k_delete):
                b.set_sensitive(False)
            return

        for b in (self.btn_k_pin, self.btn_k_toggle, self.btn_k_promote, self.btn_k_delete):
            b.set_sensitive(True)
        self.k_insp_title.set_text(item.title)
        self.k_insp_meta.set_text(
            f"ID: {item.id} · Category: {_CAT_LABELS.get(item.category, item.category)} · "
            f"Source: {item.source} · Confidence: {int(item.confidence * 100)}% · "
            f"Observed {item.reinforcements}x · Applied {item.applied_count}x"
        )
        self.k_insp_summary.set_text(item.summary)
        self.k_insp_tags.set_text(", ".join(f"#{t}" for t in item.tags) if item.tags else "—")
        self.k_insp_evidence.set_text("\n".join(f"• {e}" for e in item.evidence) if item.evidence else "—")
        self.btn_k_pin.set_label("Unpin" if item.pinned else "Pin")
        self.btn_k_toggle.set_label("Disable" if item.enabled else "Enable")

    def _populate_profile(self, up: Dict[str, Any], sp: Dict[str, Any]) -> None:
        for box in (self.profile_user_box, self.profile_sys_box):
            for ch in list(box.get_children()):
                box.remove(ch)

        doms = ", ".join(f"{d['name']} ({d['count']})" for d in (up.get("top_domains") or [])[:6]) or "Still learning…"
        cmds = "\n".join(
            f"• {c['name']} — {c['count']} runs ({c['success_rate']}% ok)"
            for c in (up.get("favorite_commands") or [])[:8]
        ) or "No command logs analyzed yet."
        ws = "\n".join(f"• {w['path']}" for w in (up.get("active_workspaces") or [])[:4]) or "—"
        hours = ", ".join(f"{h['hour']:02d}:00 ({h['count']})" for h in (up.get("peak_hours") or [])[:4]) or "—"

        for heading, text in (
            ("Communication Style", f"{up.get('communication_style', 'adaptive')} (avg {up.get('avg_prompt_words', 0)} words/prompt, {int(float(up.get('slash_ratio', 0)) * 100)}% slash commands)"),
            ("Primary Domains", doms),
            ("Top CLI Commands", cmds),
            ("Active Workspaces", ws),
            ("Peak Activity Hours", hours),
        ):
            self.profile_user_box.pack_start(ui.label(heading.upper(), "section"), False, False, 0)
            self.profile_user_box.pack_start(ui.label(text, wrap=True, selectable=True), False, False, 4)

        toolchains = ", ".join(sp.get("toolchains") or []) or "—"
        for heading, text in (
            ("Host & OS", f"{sp.get('hostname', 'localhost')} · {sp.get('distro', 'Linux')} ({sp.get('kernel', '')})"),
            ("Hardware", f"{sp.get('cpu_cores', '?')} CPU cores · {sp.get('ram_total_gb', '?')} GB RAM · Disk {sp.get('disk_percent', '?')}% of {sp.get('disk_total_gb', '?')} GB"),
            ("Desktop & Shell", f"Shell: {sp.get('shell', 'bash')} · Desktop: {sp.get('desktop', 'unknown')} ({sp.get('session_type', '')})"),
            ("Detected Toolchains", toolchains),
            ("Recorded Desktop Macros", str(sp.get("desktop_macros", 0))),
        ):
            self.profile_sys_box.pack_start(ui.label(heading.upper(), "section"), False, False, 0)
            self.profile_sys_box.pack_start(ui.label(text, wrap=True, selectable=True), False, False, 4)

        self.profile_user_box.show_all()
        self.profile_sys_box.show_all()

    def _populate_skills(self, skills: List[Dict[str, Any]]) -> None:
        for ch in list(self.skill_listbox.get_children()):
            self.skill_listbox.remove(ch)
        q = self._skill_search_text.lower().strip()
        filtered = [
            s for s in skills
            if not q or q in s["name"].lower() or q in s["description"].lower()
            or any(q in t for t in (s.get("triggers") or []))
        ]
        self._skills_cache = {s["name"]: s for s in filtered}
        for s in filtered:
            row = Gtk.ListBoxRow()
            row._skill_name = s["name"]  # type: ignore[attr-defined]
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            box.set_margin_start(8)
            box.set_margin_end(8)
            box.set_margin_top(6)
            box.set_margin_bottom(6)
            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            top.pack_start(ui.label(s["name"], "heading"), True, True, 0)
            if s.get("matches", 0) > 0:
                top.pack_start(ui.label(f"{s['matches']}x", "tchiko-badge hardened"), False, False, 0)
            box.pack_start(top, False, False, 0)
            desc = ui.label(s["description"], "dim", wrap=False)
            desc.set_ellipsize(Pango.EllipsizeMode.END)
            box.pack_start(desc, False, False, 0)
            row.add(box)
            self.skill_listbox.add(row)
        self.skill_listbox.show_all()
        if filtered:
            first_row = self.skill_listbox.get_row_at_index(0)
            if first_row:
                self.skill_listbox.select_row(first_row)

    # ── Event Handlers ────────────────────────────────────────────────────────
    def _show_delta_banner(self, text: str) -> None:
        self.delta_lbl.set_text(text)
        self.delta_revealer.set_reveal_child(True)

    def _on_toggle_teach_bar(self, _btn: Gtk.Button) -> None:
        shown = not self.teach_revealer.get_reveal_child()
        self.teach_revealer.set_reveal_child(shown)
        if shown:
            self.teach_entry.grab_focus()

    def _on_teach_submit(self, _widget: Gtk.Widget) -> None:
        text = self.teach_entry.get_text().strip()
        if not text:
            return
        self.teach_entry.set_text("")
        self.teach_revealer.set_reveal_child(False)
        threading.Thread(target=self.engine.brain.teach, args=(text,), daemon=True).start()

    def _on_consolidate_clicked(self, _btn: Gtk.Button) -> None:
        self.consolidate_btn.set_sensitive(False)
        self.consolidate_btn.set_label("Consolidating…")

        def _worker() -> None:
            try:
                self.engine.brain.consolidate(reason="user_order")
            finally:
                def _done() -> bool:
                    self.consolidate_btn.set_sensitive(True)
                    self.consolidate_btn.set_label("Consolidate Now")
                    return False

                GLib.idle_add(_done)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_k_search_changed(self, entry: Gtk.SearchEntry) -> None:
        self._search_text = entry.get_text()
        self._populate_knowledge_list()

    def _on_cat_toggled(self, btn: Gtk.ToggleButton, key: str) -> None:
        if not btn.get_active():
            if self._filter_cat == key:
                btn.set_active(True)
            return
        self._filter_cat = key
        for k, b in self._cat_buttons.items():
            if k != key and b.get_active():
                b.set_active(False)
        self._populate_knowledge_list()

    def _on_k_row_selected(self, _lb: Gtk.ListBox, row: Optional[Gtk.ListBoxRow]) -> None:
        if row is None:
            self._selected_item_id = None
            self._render_k_inspector(None)
            return
        iid = getattr(row, "_item_id", None)
        self._selected_item_id = iid
        self._render_k_inspector(self.engine.brain.get_item(iid) if iid else None)

    def _on_k_pin(self, _btn: Gtk.Button) -> None:
        if not self._selected_item_id:
            return
        it = self.engine.brain.get_item(self._selected_item_id)
        if it:
            self.engine.brain.set_item_pinned(it.id, not it.pinned)

    def _on_k_toggle(self, _btn: Gtk.Button) -> None:
        if not self._selected_item_id:
            return
        it = self.engine.brain.get_item(self._selected_item_id)
        if it:
            self.engine.brain.set_item_enabled(it.id, not it.enabled)

    def _on_k_promote(self, _btn: Gtk.Button) -> None:
        if not self._selected_item_id:
            return
        ok, msg = self.engine.brain.promote_to_skill(self._selected_item_id)
        self._show_delta_banner(msg)
        if ok:
            self.refresh()

    def _on_k_delete(self, _btn: Gtk.Button) -> None:
        if not self._selected_item_id:
            return
        self.engine.brain.delete_item(self._selected_item_id)
        self._selected_item_id = None

    def _on_skill_search_changed(self, entry: Gtk.SearchEntry) -> None:
        self._skill_search_text = entry.get_text()
        self.refresh()

    def _on_skill_row_selected(self, _lb: Gtk.ListBox, row: Optional[Gtk.ListBoxRow]) -> None:
        if row is None:
            return
        name = getattr(row, "_skill_name", None)
        self._selected_skill_name = name
        s = getattr(self, "_skills_cache", {}).get(name)
        if not s:
            return
        self.skill_insp_title.set_text(s["name"])
        trigs = ", ".join(s.get("triggers") or [])
        self.skill_insp_meta.set_text(f"{s['description']} · Triggers: {trigs}")
        self.skill_insp_body.set_text(s.get("body", ""))

    def _on_skill_run_in_chat(self, _btn: Gtk.Button) -> None:
        if self._selected_skill_name and self.on_run_in_chat:
            self.on_run_in_chat(f"/skills {self._selected_skill_name}")
