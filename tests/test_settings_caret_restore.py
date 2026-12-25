"""Tests for Settings entry caret restore after an external disk merge."""

from __future__ import annotations

import unittest


def _gtk_importable() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk  # noqa: F401

        return True
    except Exception:
        return False


def _gtk_ready() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk

        return bool(Gtk.init_check()[0] if hasattr(Gtk, "init_check") else True)
    except Exception:
        return False


@unittest.skipUnless(_gtk_importable(), "PyGObject GTK is required")
class TestEntrySelectionBounds(unittest.TestCase):
    def test_documented_and_pair_bounds(self) -> None:
        from tchiko.settings_window import _entry_selection

        self.assertIsNone(_entry_selection(()))
        self.assertIsNone(_entry_selection((False, 6, 6)))
        self.assertEqual(_entry_selection((True, 2, 6)), (2, 6))
        self.assertEqual(_entry_selection((2, 6)), (2, 6))
        self.assertIsNone(_entry_selection((6, 6)))


@unittest.skipUnless(_gtk_ready(), "GTK display is required")
class TestSettingsCaretRestore(unittest.TestCase):
    def _window(self):
        from tchiko.settings_window import TchikoSettingsWindow

        window = TchikoSettingsWindow.__new__(TchikoSettingsWindow)
        window._updating_ui = False
        window._coat_buttons = {}
        return window

    def test_entry_caret_and_selection_survive_restore(self) -> None:
        from gi.repository import Gtk

        window = self._window()
        entry = Gtk.Entry()
        entry.set_text("tunnel-token")
        entry.set_position(6)
        captured = window._capture_widget_state(entry)
        self.assertIsNotNone(captured)
        self.assertIsNone(captured[2][2])

        entry.set_text("replaced")
        entry.set_position(0)
        window._restore_widget_state(captured)  # type: ignore[arg-type]
        self.assertEqual(entry.get_text(), "tunnel-token")
        self.assertEqual(entry.get_position(), 6)

        entry.select_region(0, 6)
        selected = window._capture_widget_state(entry)
        entry.set_text("other")
        window._restore_widget_state(selected)  # type: ignore[arg-type]
        self.assertEqual(entry.get_text(), "tunnel-token")
        self.assertEqual(tuple(entry.get_selection_bounds())[-2:], (0, 6))
        self.assertEqual(entry.get_position(), 6)

    def test_backward_selection_keeps_caret(self) -> None:
        from gi.repository import Gtk

        window = self._window()
        entry = Gtk.Entry()
        entry.set_text("tunnel-token")
        entry.select_region(6, 0)
        self.assertEqual(entry.get_position(), 0)
        captured = window._capture_widget_state(entry)
        entry.set_text("other")
        window._restore_widget_state(captured)  # type: ignore[arg-type]
        self.assertEqual(entry.get_text(), "tunnel-token")
        bounds = tuple(entry.get_selection_bounds())
        self.assertEqual(bounds[-2:], (0, 6))
        self.assertEqual(entry.get_position(), 0)


if __name__ == "__main__":
    unittest.main()
