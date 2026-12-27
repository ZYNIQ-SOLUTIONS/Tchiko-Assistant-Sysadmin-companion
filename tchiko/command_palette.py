"""Frosted Command Palette (`Ctrl+K`) and Shortcut Sheet (`Ctrl+/`) for Tchiko Desktop.

Provides a fast, keyboard-first launcher styled to match the Skydive / Freefall HUD.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence, Tuple

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk

from . import ui_theme as ui


@dataclass(frozen=True)
class PaletteAction:
    """One searchable action row inside the Command Palette."""

    id: str
    title: str
    subtitle: str
    category: str
    callback: Callable[[], None]
    shortcut: str = ""
    badge_class: str = "thinking"


class TchikoCommandPalette(Gtk.Window):
    """Floating frosted command palette modal with fuzzy substring filtering."""

    def __init__(self, parent: Optional[Gtk.Window], actions: Sequence[PaletteAction]) -> None:
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self._actions: List[PaletteAction] = list(actions)
        self._filtered: List[PaletteAction] = list(actions)

        ui.apply_theme()
        self.set_decorated(False)
        self.set_modal(True)
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_default_size(560, 420)
        self.set_size_request(360, 280)
        self.set_resizable(True)
        self.set_position(Gtk.WindowPosition.CENTER_ON_PARENT if parent is not None else Gtk.WindowPosition.CENTER)
        if parent is not None:
            self.set_transient_for(parent)
        self.get_style_context().add_class("tchiko-palette-win")
        self.get_style_context().add_class("tchiko-root")
        self.connect("key-press-event", self._on_key_press)
        self.connect("focus-out-event", lambda *_: (self.hide(), False)[1])

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        # Search input header
        search_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        search_bar.set_margin_start(14)
        search_bar.set_margin_end(14)
        search_bar.set_margin_top(12)
        search_bar.set_margin_bottom(10)
        search_bar.pack_start(ui.StateOrb(size=14, state="thinking"), False, False, 0)

        self.search_entry = Gtk.Entry()
        self.search_entry.set_has_frame(False)
        self.search_entry.get_style_context().add_class("tchiko-entry")
        self.search_entry.set_placeholder_text("Jump to a view, command, or action…")
        self.search_entry.connect("changed", lambda e: self._refilter(e.get_text()))
        self.search_entry.connect("activate", lambda *_: self._run_selected())
        ui.set_accessible_name(self.search_entry, "Command palette search")
        search_bar.pack_start(self.search_entry, True, True, 0)

        esc_hint = ui.label("ESC", "tchiko-env-chip")
        search_bar.pack_end(esc_hint, False, False, 0)
        root.pack_start(search_bar, False, False, 0)
        root.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)

        # Results list
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.get_style_context().add_class("tchiko-scroll")
        self.listbox = Gtk.ListBox()
        self.listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.listbox.get_style_context().add_class("tchiko-palette-list")
        self.listbox.connect("row-activated", self._on_row_activated)
        scroll.add(self.listbox)
        root.pack_start(scroll, True, True, 0)

        # Footer hint strip
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        footer.set_margin_start(14)
        footer.set_margin_end(14)
        footer.set_margin_top(7)
        footer.set_margin_bottom(9)
        footer.pack_start(ui.label("↑↓ Navigate   ↵ Run   Esc Close", "muted"), False, False, 0)
        self.count_lbl = ui.label("", "muted", xalign=1.0)
        footer.pack_end(self.count_lbl, False, False, 0)
        root.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)
        root.pack_start(footer, False, False, 0)

        self.add(root)
        self._refilter("")

    def open_palette(self) -> None:
        self.search_entry.set_text("")
        self._refilter("")
        self.show_all()
        self.present()
        self.search_entry.grab_focus()

    def _refilter(self, query: str) -> None:
        q = (query or "").strip().lower()
        for child in self.listbox.get_children():
            self.listbox.remove(child)
        self._filtered = [
            act
            for act in self._actions
            if not q or q in f"{act.title} {act.subtitle} {act.category}".lower()
        ]
        for act in self._filtered:
            row = Gtk.ListBoxRow()
            row.set_activatable(True)
            hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            badge = ui.label(act.category.upper(), "tchiko-badge", act.badge_class)
            badge.set_valign(Gtk.Align.CENTER)
            hbox.pack_start(badge, False, False, 0)

            text_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            text_col.pack_start(ui.label(act.title, "row-title"), False, False, 0)
            if act.subtitle:
                text_col.pack_start(ui.label(act.subtitle, "muted"), False, False, 0)
            hbox.pack_start(text_col, True, True, 0)

            if act.shortcut:
                sc = ui.label(act.shortcut, "tchiko-env-chip")
                sc.set_valign(Gtk.Align.CENTER)
                hbox.pack_end(sc, False, False, 0)

            row.add(hbox)
            self.listbox.add(row)
        self.listbox.show_all()
        if self._filtered:
            first = self.listbox.get_row_at_index(0)
            if first is not None:
                self.listbox.select_row(first)
        self.count_lbl.set_text(f"{len(self._filtered)} actions")

    def _on_key_press(self, _widget: Gtk.Widget, event: Gdk.EventKey) -> bool:
        if event.keyval == Gdk.KEY_Escape:
            self.hide()
            return True
        if event.keyval in (Gdk.KEY_Down, Gdk.KEY_Up):
            if not self._filtered:
                return True
            sel = self.listbox.get_selected_row()
            idx = sel.get_index() if sel is not None else -1
            step = 1 if event.keyval == Gdk.KEY_Down else -1
            nxt = (idx + step) % len(self._filtered)
            row = self.listbox.get_row_at_index(nxt)
            if row is not None:
                self.listbox.select_row(row)
                row.grab_focus()
                self.search_entry.grab_focus()
            return True
        if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self._run_selected()
            return True
        return False

    def _on_row_activated(self, _lb: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        self._execute_index(row.get_index())

    def _run_selected(self) -> None:
        sel = self.listbox.get_selected_row()
        if sel is not None:
            self._execute_index(sel.get_index())

    def _execute_index(self, idx: int) -> None:
        if 0 <= idx < len(self._filtered):
            act = self._filtered[idx]
            self.hide()
            act.callback()


SHORTCUTS: Tuple[Tuple[str, str], ...] = (
    ("Ctrl+K", "Open Command Palette"),
    ("Ctrl+/", "Show Keyboard Shortcuts"),
    ("Ctrl+N / Ctrl+L", "Start a new chat"),
    ("Ctrl+B", "Toggle chat history sidebar"),
    ("Ctrl+Shift+L", "Toggle Live Mode monitor"),
    ("Ctrl+,", "Open Settings"),
    ("Esc", "Focus chat composer / close palette"),
)


def show_shortcuts_dialog(parent: Optional[Gtk.Window]) -> Gtk.Dialog:
    """Display a clean frosted keyboard shortcuts reference dialog."""
    dlg = Gtk.Dialog(title="Keyboard Shortcuts", transient_for=parent, flags=Gtk.DialogFlags.MODAL)
    dlg.set_default_size(400, 320)
    dlg.set_size_request(320, 240)
    dlg.set_resizable(True)
    dlg.get_style_context().add_class("tchiko-palette-win")
    dlg.get_style_context().add_class("tchiko-root")
    area = dlg.get_content_area()
    area.set_spacing(10)
    for setter in (area.set_margin_start, area.set_margin_end):
        setter(20)
    area.set_margin_top(16)
    area.set_margin_bottom(14)
    area.pack_start(ui.label("Keyboard Shortcuts", "title"), False, False, 0)
    for key, desc in SHORTCUTS:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        row.pack_start(ui.label(desc, "dim"), True, True, 0)
        row.pack_end(ui.label(key, "tchiko-env-chip"), False, False, 0)
        area.pack_start(row, False, False, 0)
    close_btn = dlg.add_button("Close", Gtk.ResponseType.CLOSE)
    close_btn.get_style_context().add_class("tchiko-btn")
    dlg.connect("response", lambda d, _r: d.destroy())
    dlg.show_all()
    return dlg
