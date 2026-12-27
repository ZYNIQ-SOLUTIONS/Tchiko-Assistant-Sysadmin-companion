"""Environment window: encrypted tokens, URLs, and API keys locker (`tchiko/env_window.py`).

Styled like a modern password & secrets locker:
- Vault KPI summary strip with live RingGauge, saved counts per category, and encryption badge.
- Clickable category summary pills mirroring the ``Gtk.Notebook`` tabs ("Tokens", "URLs", "API keys").
- Live search bar + "Saved only" filter toggle.
- Visual saved state on every card (emerald rail = saved encrypted, cyan = OS env, violet = config).
- Eye show/hide toggle for *newly typed* secrets only, and one-click Copy for URLs.

Security invariant: Secret fields show only whether a value is set. The stored secret
is never written into an entry, a label, a clipboard copy, a log line, or the window title.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk, Pango

from . import ui_theme as ui
from .config_manager import ConfigManager
from .env_store import (
    KIND_API_KEY,
    KIND_MODEL,
    KIND_TOKEN,
    KIND_URL,
    EnvField,
    fields_for_kind,
    stored_or_env,
)

_TAB_META: Tuple[Tuple[str, str, str], ...] = (
    (KIND_TOKEN, "Tokens", "dialog-password-symbolic"),
    (KIND_URL, "URLs", "network-server-symbolic"),
    (KIND_API_KEY, "API keys", "security-high-symbolic"),
)

_STATE_CLASSES = ("saved", "env", "config", "error")


class TchikoEnvironmentWindow(Gtk.Window):
    """Encrypted vault editor for tokens, URLs, and API keys."""

    def __init__(self, config: ConfigManager) -> None:
        super().__init__(title="Tchiko Environment")
        self.config = config
        self._secret_status: Dict[str, Gtk.Label] = {}
        self._secret_entries: Dict[str, Gtk.Entry] = {}
        self._url_entries: Dict[str, Gtk.Entry] = {}
        self._url_status: Dict[str, Gtk.Label] = {}
        self._cards: Dict[str, Gtk.Box] = {}
        self._card_fields: Dict[str, EnvField] = {}
        self._card_saved: Dict[str, bool] = {}
        self._mask_bars: Dict[str, Gtk.Box] = {}
        self._mask_labels: Dict[str, Gtk.Label] = {}
        self._clear_buttons: Dict[str, Gtk.Button] = {}
        self._copy_buttons: Dict[str, Gtk.Button] = {}
        self._eye_buttons: Dict[str, Gtk.Button] = {}
        self._page_empty_labels: Dict[str, Gtk.Box] = {}
        self._tab_pill_buttons: Dict[str, Gtk.Button] = {}
        self._tab_pill_counts: Dict[str, Gtk.Label] = {}
        self._search_query: str = ""
        self._saved_only: bool = False
        self._last_error_fields: Dict[str, str] = {}

        ui.apply_theme()
        self.get_style_context().add_class("tchiko-window")
        ui.enable_frosted_window(self)
        self.set_default_size(820, 700)
        self.set_size_request(480, 420)
        self.set_resizable(True)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_keep_above(True)
        self.connect("delete-event", self._on_delete_event)

        self._build_ui()
        self.refresh()

    def _on_delete_event(self, _widget: Gtk.Widget, _event: Any) -> bool:
        self.hide()
        return True

    def _build_ui(self) -> None:
        hbar = Gtk.HeaderBar()
        hbar.set_show_close_button(True)
        hbar.set_title("Environment")
        hbar.set_subtitle("Encrypted AES-256-GCM Vault")
        hbar.get_style_context().add_class("tchiko-titlebar")

        lock_pill = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        lock_pill.get_style_context().add_class("tchiko-vault-status-pill")
        lock_pill.get_style_context().add_class("saved")
        lock_pill.set_valign(Gtk.Align.CENTER)
        lock_pill.pack_start(ui.icon("changes-prevent-symbolic", 12), False, False, 0)
        lock_pill.pack_start(ui.label("AES-256-GCM"), False, False, 0)
        hbar.pack_end(lock_pill)

        refresh_btn = ui.icon_button("view-refresh-symbolic", "Reload vault status", pixel_size=14)
        refresh_btn.connect("clicked", lambda *_: self._manual_refresh())
        hbar.pack_end(refresh_btn)

        self.set_titlebar(hbar)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        root.get_style_context().add_class("tchiko-root")

        # ── Top Vault KPI Summary Strip + Search & Filter ────────────────────
        top_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        top_wrap.set_margin_start(20)
        top_wrap.set_margin_end(20)
        top_wrap.set_margin_top(14)
        top_wrap.set_margin_bottom(12)

        kpi_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        kpi_wrap.get_style_context().add_class("tchiko-vault-kpi")

        kpi_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        self.vault_gauge = ui.RingGauge(size=54)
        kpi_top.pack_start(self.vault_gauge, False, False, 0)

        summary_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        summary_col.set_valign(Gtk.Align.CENTER)
        title_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=7)
        self.vault_orb = ui.StateOrb(size=12, state="ready")
        title_row.pack_start(self.vault_orb, False, False, 0)
        self.vault_total_lbl = ui.label("0 saved", "title")
        title_row.pack_start(self.vault_total_lbl, False, False, 0)
        summary_col.pack_start(title_row, False, False, 0)
        self.vault_sub_lbl = ui.label("No variables configured yet", "dim", wrap=True)
        summary_col.pack_start(self.vault_sub_lbl, False, False, 0)
        kpi_top.pack_start(summary_col, True, True, 0)
        kpi_wrap.pack_start(kpi_top, False, False, 0)

        # Clickable per-tab saved-count summary pills in a wrapping FlowBox
        pills_row = Gtk.FlowBox()
        pills_row.set_selection_mode(Gtk.SelectionMode.NONE)
        pills_row.set_homogeneous(True)
        pills_row.set_row_spacing(6)
        pills_row.set_column_spacing(8)
        pills_row.set_min_children_per_line(1)
        pills_row.set_max_children_per_line(3)
        for idx, (kind, label_txt, icon_name) in enumerate(_TAB_META):
            btn = Gtk.Button()
            btn.set_relief(Gtk.ReliefStyle.NONE)
            btn.set_hexpand(True)
            btn.get_style_context().add_class("tchiko-vault-tab-btn")
            inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            inner.pack_start(ui.icon(icon_name, 13), False, False, 0)
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            col.pack_start(ui.label(label_txt, xalign=0.0), False, False, 0)
            cnt = ui.label("0/0 saved", "muted", xalign=0.0)
            col.pack_start(cnt, False, False, 0)
            inner.pack_start(col, False, False, 0)
            btn.add(inner)
            btn.connect("clicked", lambda *_a, page_idx=idx: self.notebook.set_current_page(page_idx))
            self._tab_pill_buttons[kind] = btn
            self._tab_pill_counts[kind] = cnt
            pills_row.add(btn)
        kpi_wrap.pack_start(pills_row, False, False, 0)
        top_wrap.pack_start(kpi_wrap, False, False, 0)

        # Search + Saved-only toggle row
        filter_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        search_wrap = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        search_wrap.get_style_context().add_class("tchiko-vault-entry-wrap")
        search_wrap.pack_start(ui.icon("edit-find-symbolic", 13), False, False, 0)
        self.search_entry = Gtk.Entry()
        self.search_entry.set_has_frame(False)
        self.search_entry.get_style_context().add_class("tchiko-vault-entry")
        self.search_entry.set_placeholder_text("Search keys, env vars, or service URLs…")
        self.search_entry.connect("changed", self._on_search_changed)
        search_wrap.pack_start(self.search_entry, True, True, 0)
        filter_row.pack_start(search_wrap, True, True, 0)

        self.saved_only_btn = Gtk.ToggleButton(label="Saved only")
        self.saved_only_btn.get_style_context().add_class("tchiko-filter-btn")
        self.saved_only_btn.set_tooltip_text("Show only variables currently saved in vault or environment")
        self.saved_only_btn.connect("toggled", self._on_saved_only_toggled)
        filter_row.pack_end(self.saved_only_btn, False, False, 0)
        top_wrap.pack_start(filter_row, False, False, 0)

        root.pack_start(top_wrap, False, False, 0)

        # ── Tabbed Notebook (exact tab labels kept for tests/compatibility) ──
        self.notebook = Gtk.Notebook()
        self.notebook.set_scrollable(True)
        self.notebook.get_style_context().add_class("tchiko-vault-notebook")
        self.notebook.append_page(self._scrolled(self._build_secret_page(KIND_TOKEN)), Gtk.Label(label="Tokens"))
        self.notebook.append_page(self._scrolled(self._build_url_page()), Gtk.Label(label="URLs"))
        self.notebook.append_page(self._scrolled(self._build_secret_page(KIND_API_KEY)), Gtk.Label(label="API keys"))
        self.notebook.connect("switch-page", self._on_tab_switched)
        root.pack_start(self.notebook, True, True, 0)

        # ── Bottom Inline Status Toast Bar ───────────────────────────────────
        self.toast_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.toast_bar.get_style_context().add_class("tchiko-vault-toast")
        self.toast_icon = ui.icon("changes-prevent-symbolic", 13)
        self.toast_bar.pack_start(self.toast_icon, False, False, 0)
        self.toast_lbl = ui.label("Stored locally in config/environment.sqlite (mode 0600)", "dim", xalign=0.0)
        self.toast_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self.toast_bar.pack_start(self.toast_lbl, True, True, 0)
        root.pack_end(self.toast_bar, False, False, 0)

        self.add(root)
        self._sync_active_tab_pill(0)

    def _on_tab_switched(self, _nb: Gtk.Notebook, _page: Gtk.Widget, page_num: int) -> None:
        self._sync_active_tab_pill(page_num)

    def _sync_active_tab_pill(self, page_num: int) -> None:
        for idx, (kind, _lbl, _ico) in enumerate(_TAB_META):
            btn = self._tab_pill_buttons.get(kind)
            if btn is None:
                continue
            ctx = btn.get_style_context()
            if idx == page_num:
                ctx.add_class("active")
            else:
                ctx.remove_class("active")

    def _manual_refresh(self) -> None:
        self._last_error_fields.clear()
        self.refresh()
        self._set_toast("Vault status refreshed", "ok")

    def _on_search_changed(self, entry: Gtk.Entry) -> None:
        self._search_query = entry.get_text().strip().lower()
        self._apply_filters()

    def _on_saved_only_toggled(self, btn: Gtk.ToggleButton) -> None:
        self._saved_only = bool(btn.get_active())
        self._apply_filters()

    def _apply_filters(self) -> None:
        query = self._search_query
        for kind, _lbl, _ico in _TAB_META:
            shown = 0
            kind_fields = list(fields_for_kind(kind))
            if kind == KIND_URL:
                kind_fields.extend(fields_for_kind(KIND_MODEL))
            for field in kind_fields:
                card = self._cards.get(field.name)
                if card is None:
                    continue
                hay = " ".join((field.label, field.name, field.description, " ".join(field.env_vars))).lower()
                matches_q = not query or query in hay
                matches_s = not self._saved_only or self._card_saved.get(field.name, False)
                visible = matches_q and matches_s
                card.set_visible(visible)
                if visible:
                    shown += 1
            empty_box = self._page_empty_labels.get(kind)
            if empty_box is not None:
                empty_box.set_visible(shown == 0)

    def _set_toast(self, message: str, tone: str = "info") -> None:
        ctx = self.toast_bar.get_style_context()
        for cls in ("ok", "warn", "error"):
            ctx.remove_class(cls)
        if tone in ("ok", "warn", "error"):
            ctx.add_class(tone)
        self.toast_lbl.set_text(message)

    @staticmethod
    def _scrolled(child: Gtk.Widget) -> Gtk.Widget:
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.get_style_context().add_class("tchiko-scroll")
        scroll.add(child)
        return scroll

    @staticmethod
    def _page(title: str, subtitle: str) -> Gtk.Box:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for setter in (page.set_margin_start, page.set_margin_end):
            setter(22)
        page.set_margin_top(16)
        page.set_margin_bottom(22)
        hdr = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        hdr.pack_start(ui.label(title, "title"), False, False, 0)
        hdr.pack_start(ui.label(subtitle, "dim", wrap=True), False, False, 0)
        page.pack_start(hdr, False, False, 0)
        return page

    def _empty_filter_box(self, kind: str) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.get_style_context().add_class("tchiko-card")
        box.get_style_context().add_class("tchiko-card-pad")
        box.set_margin_top(8)
        box.pack_start(ui.label("No matching variables", "title", xalign=0.5), False, False, 0)
        box.pack_start(
            ui.label("Try clearing your search or turning off 'Saved only'.", "dim", xalign=0.5),
            False,
            False,
            0,
        )
        box.set_no_show_all(True)
        box.hide()
        self._page_empty_labels[kind] = box
        return box

    def _build_secret_page(self, kind: str) -> Gtk.Widget:
        if kind == KIND_TOKEN:
            page = self._page(
                "Tokens",
                "Encrypted tunnel and access tokens. Cards show saved status only — stored secrets are never displayed.",
            )
        else:
            page = self._page(
                "API keys",
                "Encrypted provider API keys stored at rest. Leave an input blank to keep the saved key untouched.",
            )
        for field in fields_for_kind(kind):
            page.pack_start(self._secret_row(field), False, False, 0)
        page.pack_start(self._empty_filter_box(kind), False, False, 0)
        return page

    def _build_url_page(self) -> Gtk.Widget:
        page = self._page(
            "URLs & Models",
            "Service endpoints and model overrides used by chat, Live Mode, Tchiko RC, Gemini speech, and optional backends.",
        )
        for field in fields_for_kind(KIND_URL):
            page.pack_start(self._url_row(field), False, False, 0)
        model_fields = fields_for_kind(KIND_MODEL)
        if model_fields:
            cap = ui.label("MODEL OVERRIDES", "caption")
            cap.set_margin_top(14)
            page.pack_start(cap, False, False, 0)
            for field in model_fields:
                page.pack_start(self._url_row(field), False, False, 0)
        page.pack_start(self._empty_filter_box(KIND_URL), False, False, 0)
        return page

    @staticmethod
    def _env_var_chips(env_vars: Tuple[str, ...]) -> Optional[Gtk.Box]:
        if not env_vars:
            return None
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        for var in env_vars:
            chip = ui.label(var, "tchiko-env-chip")
            chip.set_selectable(True)
            row.pack_start(chip, False, False, 0)
        return row

    def _secret_row(self, field: EnvField) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9)
        card.get_style_context().add_class("tchiko-vault-card")
        self._cards[field.name] = card
        self._card_fields[field.name] = field

        # Top row: semantic icon tile + title/desc + status pill
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=11)
        icon_tile = Gtk.Box()
        icon_tile.get_style_context().add_class("tchiko-vault-icon-tile")
        icon_tile.get_style_context().add_class(field.kind)
        icon_tile.set_valign(Gtk.Align.START)
        icon_name = "dialog-password-symbolic" if field.kind == KIND_TOKEN else "security-high-symbolic"
        icon_tile.add(ui.icon(icon_name, 16))
        top.pack_start(icon_tile, False, False, 0)

        meta = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        title_line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title_line.pack_start(ui.label(field.label, "row-title"), False, False, 0)
        meta.pack_start(title_line, False, False, 0)
        meta.pack_start(ui.label(field.description, "dim", wrap=True), False, False, 0)
        chips = self._env_var_chips(field.env_vars)
        if chips is not None:
            meta.pack_start(chips, False, False, 0)
        top.pack_start(meta, True, True, 0)

        status = ui.label("Not set", "tchiko-vault-status-pill")
        status.set_valign(Gtk.Align.START)
        self._secret_status[field.name] = status
        top.pack_end(status, False, False, 0)
        card.pack_start(top, False, False, 0)

        # Read-only masked preview bar shown ONLY when a secret is stored (zero leakage!)
        mask_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=7)
        mask_bar.get_style_context().add_class("tchiko-vault-mask-bar")
        mask_bar.pack_start(ui.icon("changes-prevent-symbolic", 12), False, False, 0)
        mask_lbl = ui.label("••••••••••••   Encrypted in vault", xalign=0.0)
        mask_bar.pack_start(mask_lbl, True, True, 0)
        mask_bar.set_no_show_all(True)
        mask_bar.hide()
        self._mask_bars[field.name] = mask_bar
        self._mask_labels[field.name] = mask_lbl
        card.pack_start(mask_bar, False, False, 0)

        # Input + inline eye toggle + Save / Clear controls
        action_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        entry_wrap = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        entry_wrap.get_style_context().add_class("tchiko-vault-entry-wrap")

        entry = Gtk.Entry()
        entry.set_has_frame(False)
        entry.set_visibility(False)
        entry.set_invisible_char("•")
        entry.get_style_context().add_class("tchiko-vault-entry")
        entry.set_placeholder_text("Enter a new secret value to store encrypted…")
        entry.connect("activate", lambda *_a, name=field.name: self._save_secret(name))
        self._secret_entries[field.name] = entry
        entry_wrap.pack_start(entry, True, True, 0)

        eye_btn = ui.icon_button("view-reveal-symbolic", "Show or hide the value you are typing", pixel_size=14)
        eye_btn.connect("clicked", lambda b, e=entry: self._toggle_entry_visibility(b, e))
        self._eye_buttons[field.name] = eye_btn
        entry_wrap.pack_end(eye_btn, False, False, 0)
        action_row.pack_start(entry_wrap, True, True, 0)

        save_btn = Gtk.Button(label="Save")
        save_btn.get_style_context().add_class("tchiko-primary")
        save_btn.connect("clicked", lambda *_a, name=field.name: self._save_secret(name))
        action_row.pack_start(save_btn, False, False, 0)

        clear_btn = Gtk.Button(label="Clear")
        clear_btn.get_style_context().add_class("tchiko-danger-btn")
        clear_btn.connect("clicked", lambda *_a, name=field.name: self._clear_value(name))
        self._clear_buttons[field.name] = clear_btn
        action_row.pack_start(clear_btn, False, False, 0)

        card.pack_start(action_row, False, False, 0)
        return card

    def _url_row(self, field: EnvField) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9)
        card.get_style_context().add_class("tchiko-vault-card")
        self._cards[field.name] = card
        self._card_fields[field.name] = field

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=11)
        icon_tile = Gtk.Box()
        icon_tile.get_style_context().add_class("tchiko-vault-icon-tile")
        icon_tile.get_style_context().add_class("url" if field.kind == KIND_URL else "token")
        icon_tile.set_valign(Gtk.Align.START)
        icon_name = "network-server-symbolic" if field.kind == KIND_URL else "applications-engineering-symbolic"
        icon_tile.add(ui.icon(icon_name, 16))
        top.pack_start(icon_tile, False, False, 0)

        meta = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        meta.pack_start(ui.label(field.label, "row-title"), False, False, 0)
        meta.pack_start(ui.label(field.description, "dim", wrap=True), False, False, 0)
        chips = self._env_var_chips(field.env_vars)
        if chips is not None:
            meta.pack_start(chips, False, False, 0)
        top.pack_start(meta, True, True, 0)

        status = ui.label("Not set", "tchiko-vault-status-pill")
        status.set_valign(Gtk.Align.START)
        self._url_status[field.name] = status
        top.pack_end(status, False, False, 0)
        card.pack_start(top, False, False, 0)

        action_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        entry_wrap = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        entry_wrap.get_style_context().add_class("tchiko-vault-entry-wrap")

        entry = Gtk.Entry()
        entry.set_has_frame(False)
        entry.get_style_context().add_class("tchiko-vault-entry")
        entry.set_placeholder_text(field.env_vars[0] if field.env_vars else field.name)
        entry.connect("activate", lambda *_a, name=field.name: self._save_url(name))
        self._url_entries[field.name] = entry
        entry_wrap.pack_start(entry, True, True, 0)

        copy_btn = ui.icon_button("edit-copy-symbolic", "Copy URL to clipboard", pixel_size=14)
        copy_btn.connect("clicked", lambda b, name=field.name: self._copy_url(name, b))
        self._copy_buttons[field.name] = copy_btn
        entry_wrap.pack_end(copy_btn, False, False, 0)
        action_row.pack_start(entry_wrap, True, True, 0)

        save_btn = Gtk.Button(label="Save")
        save_btn.get_style_context().add_class("tchiko-primary")
        save_btn.connect("clicked", lambda *_a, name=field.name: self._save_url(name))
        action_row.pack_start(save_btn, False, False, 0)

        clear_btn = Gtk.Button(label="Clear")
        clear_btn.get_style_context().add_class("tchiko-danger-btn")
        clear_btn.connect("clicked", lambda *_a, name=field.name: self._clear_value(name))
        self._clear_buttons[field.name] = clear_btn
        action_row.pack_start(clear_btn, False, False, 0)

        card.pack_start(action_row, False, False, 0)
        return card

    @staticmethod
    def _toggle_entry_visibility(btn: Gtk.Button, entry: Gtk.Entry) -> None:
        visible = not entry.get_visibility()
        entry.set_visibility(visible)
        btn.set_image(ui.icon("view-conceal-symbolic" if visible else "view-reveal-symbolic", 14))

    def _copy_url(self, name: str, btn: Gtk.Button) -> None:
        entry = self._url_entries.get(name)
        val = entry.get_text().strip() if entry is not None else ""
        if not val:
            self._set_toast("Nothing to copy — URL is empty", "warn")
            return
        cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        if cb is not None:
            cb.set_text(val, -1)
        ui.flash_button_icon(btn)
        self._set_toast(f"Copied URL for {self._card_fields[name].label}", "ok")

    @staticmethod
    def _apply_state_class(widget: Gtk.Widget, state_cls: str) -> None:
        ctx = widget.get_style_context()
        for cls in _STATE_CLASSES:
            ctx.remove_class(cls)
        if state_cls in _STATE_CLASSES:
            ctx.add_class(state_cls)

    def refresh(self) -> None:
        """Reload status labels, saved indicators, vault counts, and URL fields without revealing secrets."""
        store = self.config.env_store
        kind_counts: Dict[str, List[int]] = {KIND_TOKEN: [0, 0], KIND_URL: [0, 0], KIND_API_KEY: [0, 0]}

        for field in fields_for_kind(KIND_TOKEN) + fields_for_kind(KIND_API_KEY):
            kind_counts[field.kind][1] += 1
            status = self._secret_status[field.name]
            entry = self._secret_entries[field.name]
            card = self._cards[field.name]
            mask_bar = self._mask_bars[field.name]
            mask_lbl = self._mask_labels[field.name]
            clear_btn = self._clear_buttons[field.name]

            # Security invariant: never populate stored secret into entry!
            entry.set_text("")
            entry.set_visibility(False)
            eye_btn = self._eye_buttons.get(field.name)
            if eye_btn is not None:
                eye_btn.set_image(ui.icon("view-reveal-symbolic", 14))

            in_store = store.is_set(field.name)
            in_env = bool(not in_store and stored_or_env(field.name))
            is_saved = in_store or in_env
            self._card_saved[field.name] = is_saved
            if is_saved:
                kind_counts[field.kind][0] += 1

            if in_store:
                status.set_text("Set")
                self._apply_state_class(status, "saved")
                self._apply_state_class(card, "saved")
                mask_lbl.set_text("••••••••••••   Saved encrypted in vault")
                self._apply_state_class(mask_bar, "")
                mask_bar.show()
                clear_btn.set_sensitive(True)
            elif in_env:
                status.set_text("Set in environment")
                self._apply_state_class(status, "env")
                self._apply_state_class(card, "env")
                mask_lbl.set_text("••••••••••••   Provided by OS environment")
                self._apply_state_class(mask_bar, "env")
                mask_bar.show()
                clear_btn.set_sensitive(False)
            else:
                status.set_text("Not set")
                self._apply_state_class(status, "")
                self._apply_state_class(card, "")
                mask_bar.hide()
                clear_btn.set_sensitive(False)

            # Re-show explicit error styling if last action failed before a manual refresh
            err_msg = self._last_error_fields.get(field.name)
            if err_msg:
                status.set_text(err_msg)
                self._apply_state_class(status, "error")
                self._apply_state_class(card, "error")

        for field in fields_for_kind(KIND_URL) + fields_for_kind(KIND_MODEL):
            kind_counts[KIND_URL][1] += 1
            entry = self._url_entries[field.name]
            status = self._url_status[field.name]
            card = self._cards[field.name]
            clear_btn = self._clear_buttons[field.name]
            copy_btn = self._copy_buttons[field.name]

            in_store = store.is_set(field.name)
            env_val = stored_or_env(field.name)
            cfg_val = _config_url(self.config.data, field) if field.config_path else ""
            value = env_val or cfg_val
            entry.set_text(value)
            copy_btn.set_sensitive(bool(value))

            if in_store:
                status.set_text("Saved")
                self._apply_state_class(status, "saved")
                self._apply_state_class(card, "saved")
                clear_btn.set_sensitive(True)
                self._card_saved[field.name] = True
                kind_counts[KIND_URL][0] += 1
            elif env_val:
                status.set_text("Env")
                self._apply_state_class(status, "env")
                self._apply_state_class(card, "env")
                clear_btn.set_sensitive(False)
                self._card_saved[field.name] = True
                kind_counts[KIND_URL][0] += 1
            elif cfg_val:
                status.set_text("Config")
                self._apply_state_class(status, "config")
                self._apply_state_class(card, "config")
                clear_btn.set_sensitive(False)
                self._card_saved[field.name] = True
                kind_counts[KIND_URL][0] += 1
            else:
                status.set_text("Not set")
                self._apply_state_class(status, "")
                self._apply_state_class(card, "")
                clear_btn.set_sensitive(False)
                self._card_saved[field.name] = False

        # Update Vault KPI summary strip & per-tab saved counts
        total_saved = sum(pair[0] for pair in kind_counts.values())
        total_fields = max(1, sum(pair[1] for pair in kind_counts.values()))
        self.vault_gauge.set_fraction(total_saved / total_fields)
        self.vault_orb.set_state("ready" if total_saved > 0 else "muted")
        self.vault_total_lbl.set_text(f"{total_saved} of {total_fields} configured")
        self.vault_sub_lbl.set_text(
            "All secrets are AES-256-GCM encrypted at rest"
            if total_saved > 0
            else "No variables saved yet — add a token, URL, or API key"
        )
        for kind, _lbl, _ico in _TAB_META:
            saved_n, all_n = kind_counts[kind]
            cnt_lbl = self._tab_pill_counts.get(kind)
            if cnt_lbl is not None:
                cnt_lbl.set_text(f"{saved_n}/{all_n} saved")
            tab_btn = self._tab_pill_buttons.get(kind)
            if tab_btn is not None:
                ctx = tab_btn.get_style_context()
                if saved_n > 0:
                    ctx.add_class("has-saved")
                else:
                    ctx.remove_class("has-saved")

        self._apply_filters()

    def _save_secret(self, name: str) -> None:
        raw = self._secret_entries[name].get_text()
        if not raw.strip():
            self._last_error_fields.pop(name, None)
            self.refresh()
            return
        try:
            with self.config._lock:
                self.config.env_store.set(name, raw)
                self._apply_store_to_config()
        except Exception:
            self._mark_field_error(name, "Not saved")
            self._set_toast(f"Failed to save {self._card_fields[name].label} — value retained", "error")
            return
        if not self.config.secret_is_stored(name, raw):
            # set() already failed to leave the value in the store, or a later
            # read cannot see it. Do not refresh as though the secret persisted.
            self._mark_field_error(name, "Not saved")
            self._set_toast(f"Could not verify saved secret for {self._card_fields[name].label}", "error")
            return
        self._last_error_fields.pop(name, None)
        self.refresh()
        self._set_toast(f"Saved encrypted value for {self._card_fields[name].label}", "ok")

    def _save_url(self, name: str) -> None:
        value = self._url_entries[name].get_text().strip()
        if not value:
            self._clear_value(name)
            return
        try:
            with self.config._lock:
                self.config.env_store.set(name, value)
                self._apply_store_to_config()
        except Exception:
            self._mark_field_error(name, "Not saved")
            self._set_toast(f"Failed to save URL for {self._card_fields[name].label}", "error")
            return
        self._last_error_fields.pop(name, None)
        self.refresh()
        self._set_toast(f"Saved endpoint URL for {self._card_fields[name].label}", "ok")

    def _clear_value(self, name: str) -> None:
        try:
            with self.config._lock:
                self.config.env_store.clear(name)
                field_kind_secret = name in self._secret_entries
                if field_kind_secret:
                    self._secret_entries[name].set_text("")
                self._apply_store_to_config(cleared=name)
        except Exception:
            # clear() runs before save(). A later settings write can fail after
            # the stored secret is already gone.
            if name in self._url_entries:
                try:
                    still_set = bool(self.config.env_store.is_set(name))
                except Exception:
                    still_set = True
                if still_set:
                    self._mark_field_error(name, "Not cleared")
                    self._set_toast(f"Could not clear {self._card_fields[name].label}", "error")
                    return
            if name in self._secret_status and self._secret_still_stored(name):
                self._mark_field_error(name, "Not cleared")
                self._set_toast(f"Could not clear {self._card_fields[name].label}", "error")
                return
            if name in self._secret_entries and self._secret_still_stored(name):
                self._mark_field_error(name, "Not cleared")
                self._set_toast(f"Could not clear {self._card_fields[name].label}", "error")
                return
        if name in self._secret_entries and self._secret_still_stored(name):
            self._mark_field_error(name, "Not cleared")
            self._set_toast(f"Could not clear {self._card_fields[name].label}", "error")
            return
        self._last_error_fields.pop(name, None)
        self.refresh()
        self._set_toast(f"Cleared {self._card_fields[name].label} from vault", "warn")

    def _mark_field_error(self, name: str, msg: str) -> None:
        self._last_error_fields[name] = msg
        if name in self._secret_status:
            self._secret_status[name].set_text(msg)
            self._apply_state_class(self._secret_status[name], "error")
        elif name in self._url_status:
            self._url_status[name].set_text(msg)
            self._apply_state_class(self._url_status[name], "error")
        if name in self._cards:
            self._apply_state_class(self._cards[name], "error")

    def _secret_still_stored(self, name: str) -> bool:
        stored = self.config.stored_text(name)
        return stored is None or bool(stored)

    def _apply_store_to_config(self, cleared: Optional[str] = None) -> None:
        store = self.config.env_store
        store.overlay_config(self.config.data)
        if cleared:
            store.drop_from_config(self.config.data, cleared)
        self.config.save(notify=True)


def _config_url(data: Dict[str, Any], field: EnvField) -> str:
    cur: Any = data
    for part in field.config_path:
        if not isinstance(cur, dict):
            return ""
        cur = cur.get(part)
    return str(cur or "").strip()
