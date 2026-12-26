"""Environment window: tokens, URLs, and API keys in one tabbed GTK window.

Secret fields show only whether a value is set. The stored secret is never
written into an entry, a log line, or the window title.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

from . import ui_theme as ui
from .config_manager import ConfigManager
from .env_store import (
    KIND_API_KEY,
    KIND_TOKEN,
    KIND_URL,
    EnvField,
    fields_for_kind,
    stored_or_env,
)


class TchikoEnvironmentWindow(Gtk.Window):
    """Central editor for tokens, URLs, and API keys."""

    def __init__(self, config: ConfigManager) -> None:
        super().__init__(title="Tchiko Environment")
        self.config = config
        self._secret_status: Dict[str, Gtk.Label] = {}
        self._secret_entries: Dict[str, Gtk.Entry] = {}
        self._url_entries: Dict[str, Gtk.Entry] = {}

        ui.apply_theme()
        self.get_style_context().add_class("tchiko-window")
        ui.enable_frosted_window(self)
        self.set_default_size(720, 640)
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
        hbar.get_style_context().add_class("tchiko-titlebar")
        self.set_titlebar(hbar)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        root.get_style_context().add_class("tchiko-root")

        notebook = Gtk.Notebook()
        notebook.set_scrollable(True)
        notebook.append_page(self._scrolled(self._build_secret_page(KIND_TOKEN)), Gtk.Label(label="Tokens"))
        notebook.append_page(self._scrolled(self._build_url_page()), Gtk.Label(label="URLs"))
        notebook.append_page(self._scrolled(self._build_secret_page(KIND_API_KEY)), Gtk.Label(label="API keys"))
        root.pack_start(notebook, True, True, 0)
        self.add(root)

    @staticmethod
    def _scrolled(child: Gtk.Widget) -> Gtk.Widget:
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.get_style_context().add_class("tchiko-scroll")
        scroll.add(child)
        return scroll

    @staticmethod
    def _page(title: str, subtitle: str) -> Gtk.Box:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for setter in (page.set_margin_start, page.set_margin_end):
            setter(24)
        page.set_margin_top(20)
        page.set_margin_bottom(24)
        page.pack_start(ui.label(title, "display"), False, False, 0)
        page.pack_start(ui.label(subtitle, "dim", wrap=True), False, False, 0)
        return page

    def _build_secret_page(self, kind: str) -> Gtk.Widget:
        if kind == KIND_TOKEN:
            page = self._page(
                "Tokens",
                "Tunnel and access tokens are stored encrypted. The window shows whether a token is set and never prints it.",
            )
        else:
            page = self._page(
                "API keys",
                "API keys are stored encrypted at rest. Leave a field blank to keep the current value.",
            )
        for field in fields_for_kind(kind):
            page.pack_start(self._secret_row(field), False, False, 0)
        return page

    def _build_url_page(self) -> Gtk.Widget:
        page = self._page(
            "URLs",
            "Service endpoints used by chat, Live Mode, Tchiko RC, Gemini speech, and the optional NOCA path.",
        )
        for field in fields_for_kind(KIND_URL):
            page.pack_start(self._url_row(field), False, False, 0)
        return page

    def _secret_row(self, field: EnvField) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.get_style_context().add_class("tchiko-card")
        card.get_style_context().add_class("tchiko-card-pad")
        card.set_margin_top(10)
        card.pack_start(ui.label(field.label, "title"), False, False, 0)
        card.pack_start(ui.label(field.description, "dim", wrap=True), False, False, 0)

        status = ui.label("", "dim")
        self._secret_status[field.name] = status
        card.pack_start(status, False, False, 0)

        entry = Gtk.Entry()
        entry.set_visibility(False)
        entry.set_invisible_char("•")
        entry.set_placeholder_text("Enter a new value to replace the stored secret")
        self._secret_entries[field.name] = entry
        card.pack_start(entry, False, False, 0)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        save_btn = Gtk.Button(label="Save")
        save_btn.get_style_context().add_class("tchiko-primary")
        save_btn.connect("clicked", lambda *_a, name=field.name: self._save_secret(name))
        clear_btn = Gtk.Button(label="Clear")
        clear_btn.get_style_context().add_class("tchiko-btn")
        clear_btn.connect("clicked", lambda *_a, name=field.name: self._clear_value(name))
        buttons.pack_start(save_btn, False, False, 0)
        buttons.pack_start(clear_btn, False, False, 0)
        card.pack_start(buttons, False, False, 0)
        return card

    def _url_row(self, field: EnvField) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.get_style_context().add_class("tchiko-card")
        card.get_style_context().add_class("tchiko-card-pad")
        card.set_margin_top(10)
        card.pack_start(ui.label(field.label, "title"), False, False, 0)
        card.pack_start(ui.label(field.description, "dim", wrap=True), False, False, 0)

        entry = Gtk.Entry()
        entry.set_placeholder_text(field.env_vars[0] if field.env_vars else field.name)
        self._url_entries[field.name] = entry
        card.pack_start(entry, False, False, 0)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        save_btn = Gtk.Button(label="Save")
        save_btn.get_style_context().add_class("tchiko-primary")
        save_btn.connect("clicked", lambda *_a, name=field.name: self._save_url(name))
        clear_btn = Gtk.Button(label="Clear")
        clear_btn.get_style_context().add_class("tchiko-btn")
        clear_btn.connect("clicked", lambda *_a, name=field.name: self._clear_value(name))
        buttons.pack_start(save_btn, False, False, 0)
        buttons.pack_start(clear_btn, False, False, 0)
        card.pack_start(buttons, False, False, 0)
        return card

    def refresh(self) -> None:
        """Reload status labels and URL fields without revealing secrets."""
        store = self.config.env_store
        for field in fields_for_kind(KIND_TOKEN) + fields_for_kind(KIND_API_KEY):
            status = self._secret_status[field.name]
            entry = self._secret_entries[field.name]
            entry.set_text("")
            if store.is_set(field.name):
                status.set_text("Set")
            elif stored_or_env(field.name):
                status.set_text("Set in environment")
            else:
                status.set_text("Not set")
        for field in fields_for_kind(KIND_URL):
            entry = self._url_entries[field.name]
            value = stored_or_env(field.name)
            if not value and field.config_path:
                value = _config_url(self.config.data, field)
            entry.set_text(value)

    def _save_secret(self, name: str) -> None:
        raw = self._secret_entries[name].get_text()
        if not raw.strip():
            self.refresh()
            return
        try:
            with self.config._lock:
                self.config.env_store.set(name, raw)
                self._apply_store_to_config()
        except Exception:
            self._secret_status[name].set_text("Not saved")
            return
        if not self.config.secret_is_stored(name, raw):
            # set() already failed to leave the value in the store, or a later
            # read cannot see it. Do not refresh as though the secret persisted.
            self._secret_status[name].set_text("Not saved")
            return
        self.refresh()

    def _save_url(self, name: str) -> None:
        value = self._url_entries[name].get_text().strip()
        if not value:
            self._clear_value(name)
            return
        with self.config._lock:
            self.config.env_store.set(name, value)
            self._apply_store_to_config()
        self.refresh()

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
            if name in self._secret_status and self._secret_still_stored(name):
                self._secret_status[name].set_text("Not cleared")
                return
            if name in self._secret_entries and self._secret_still_stored(name):
                self._secret_status[name].set_text("Not cleared")
                return
        if name in self._secret_entries and self._secret_still_stored(name):
            self._secret_status[name].set_text("Not cleared")
            return
        self.refresh()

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
