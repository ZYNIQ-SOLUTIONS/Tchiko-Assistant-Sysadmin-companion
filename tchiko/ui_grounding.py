"""AT-SPI2 Accessibility Tree UI Grounding for Tchiko (`tchiko/ui_grounding.py`).

Implements the **AT-SPI-First, Vision-Second** workflow for Linux desktop control:
- Reads the active/focused application's live interactive accessibility tree via
  `gi.repository.Atspi` in `<15ms` (0 screenshot tokens!).
- Extracts clickable/editable elements (buttons, text entries, tabs, links, menu items,
  checkboxes) with exact normalized `(0..1000, 0..1000)` center coordinates.
- Supports **background native click (`invoke_element_action`)** via AT-SPI `Action`
  interface when available, so Tchiko can click elements with 0px error and optionally
  without hijacking the user's physical cursor.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, List, Optional, Tuple


_INTERACTIVE_ROLES = {
    "push button",
    "toggle button",
    "check box",
    "radio button",
    "menu item",
    "check menu item",
    "radio menu item",
    "page tab",
    "entry",
    "password text",
    "text",
    "combo box",
    "link",
    "list item",
    "tree item",
    "icon",
    "spin button",
    "slider",
}


@dataclass
class UIElement:
    """One interactive accessibility element on the active Linux desktop window."""

    element_id: int
    role: str
    name: str
    x: int  # normalized 0..1000 center X
    y: int  # normalized 0..1000 center Y
    px: int
    py: int
    width: int
    height: int
    accessible: Any = None


class DesktopUITree:
    """Fast AT-SPI2 semantic UI tree reader for exact element grounding."""

    def __init__(self) -> None:
        self._last_elements: List[UIElement] = []
        self._last_window_title: str = ""

    @property
    def last_window_title(self) -> str:
        return self._last_window_title

    def get_active_window_info(self) -> Tuple[str, str]:
        """Return `(app_name, window_title)` of the currently focused desktop window in <5ms."""
        try:
            import gi

            gi.require_version("Atspi", "2.0")
            from gi.repository import Atspi

            desktop = Atspi.get_desktop(0)
            if desktop is None:
                return "", ""
            for ai in range(desktop.get_child_count()):
                app = desktop.get_child_at_index(ai)
                if app is None:
                    continue
                app_name = (app.get_name() or "").strip()
                try:
                    w_cnt = app.get_child_count()
                except Exception:
                    continue
                for wi in range(w_cnt):
                    win = app.get_child_at_index(wi)
                    if win is None:
                        continue
                    try:
                        states = win.get_state_set()
                        if states and states.contains(Atspi.StateType.ACTIVE):
                            return app_name, (win.get_name() or app_name).strip()
                    except Exception:
                        continue
        except Exception:
            pass
        return "", ""

    def get_element(self, element_id: int) -> Optional[UIElement]:
        for el in self._last_elements:
            if el.element_id == int(element_id):
                return el
        return None

    def snapshot_active_window(
        self, screen_w: int = 1920, screen_h: int = 1080, max_elements: int = 40
    ) -> Tuple[str, List[UIElement]]:
        """Return `(active_window_title, elements)` from AT-SPI2 for the currently focused window."""
        elements: List[UIElement] = []
        win_title = ""
        try:
            import gi

            gi.require_version("Atspi", "2.0")
            from gi.repository import Atspi

            desktop = Atspi.get_desktop(0)
            if desktop is None:
                return "", []

            active_win = None
            app_count = desktop.get_child_count()
            for ai in range(app_count):
                app = desktop.get_child_at_index(ai)
                if app is None:
                    continue
                try:
                    w_cnt = app.get_child_count()
                except Exception:
                    continue
                for wi in range(w_cnt):
                    win = app.get_child_at_index(wi)
                    if win is None:
                        continue
                    try:
                        states = win.get_state_set()
                        if states and states.contains(Atspi.StateType.ACTIVE):
                            active_win = win
                            win_title = (win.get_name() or app.get_name() or "").strip()
                            break
                    except Exception:
                        continue
                if active_win is not None:
                    break

            if active_win is None:
                self._last_elements = []
                self._last_window_title = ""
                return "", []

            sw = max(1, int(screen_w))
            sh = max(1, int(screen_h))
            visited = 0
            max_nodes = 450

            def _walk(node: Any, depth: int) -> None:
                nonlocal visited
                if node is None or depth > 12 or visited >= max_nodes or len(elements) >= max_elements:
                    return
                visited += 1
                try:
                    role = (node.get_role_name() or "").strip().lower()
                    if role in _INTERACTIVE_ROLES:
                        states = node.get_state_set()
                        showing = states is not None and states.contains(Atspi.StateType.SHOWING)
                        if showing:
                            comp = node.get_component_iface()
                            if comp is not None:
                                ext = comp.get_extents(Atspi.CoordType.SCREEN)
                                if ext.width >= 6 and ext.height >= 6 and ext.x >= 0 and ext.y >= 0:
                                    cx = int(ext.x + ext.width / 2)
                                    cy = int(ext.y + ext.height / 2)
                                    if 0 <= cx <= sw and 0 <= cy <= sh:
                                        name = (node.get_name() or "").strip()
                                        if not name:
                                            try:
                                                desc = (node.get_description() or "").strip()
                                                name = desc
                                            except Exception:
                                                pass
                                        if name or role in ("entry", "text", "password text", "combo box"):
                                            nx = max(0, min(1000, int(round(cx * 1000.0 / sw))))
                                            ny = max(0, min(1000, int(round(cy * 1000.0 / sh))))
                                            elements.append(
                                                UIElement(
                                                    element_id=len(elements) + 1,
                                                    role=role,
                                                    name=(name or role)[:48],
                                                    x=nx,
                                                    y=ny,
                                                    px=cx,
                                                    py=cy,
                                                    width=int(ext.width),
                                                    height=int(ext.height),
                                                    accessible=node,
                                                )
                                            )
                except Exception:
                    pass

                try:
                    n_children = min(40, node.get_child_count())
                    for ci in range(n_children):
                        if len(elements) >= max_elements or visited >= max_nodes:
                            break
                        _walk(node.get_child_at_index(ci), depth + 1)
                except Exception:
                    pass

            _walk(active_win, 0)
        except Exception:
            pass

        self._last_window_title = win_title
        self._last_elements = elements
        return win_title, elements

    @staticmethod
    def format_tree_for_prompt(win_title: str, elements: List[UIElement]) -> str:
        """Render a compact token-efficient AT-SPI element list for `lfm3-vl:2b`."""
        if not elements:
            return "(No AT-SPI interactive elements exposed by this window — use visual coordinates.)"
        header = f"Active window: {win_title or 'Unknown'}"
        lines = [
            f"[{el.element_id}] {el.role} \"{el.name}\" ({el.x},{el.y})"
            for el in elements
        ]
        return header + "\n" + "\n".join(lines)

    def invoke_element_action(self, element_id: int) -> bool:
        """Attempt a background native AT-SPI click/press without moving the physical mouse."""
        el = self.get_element(element_id)
        if el is None or el.accessible is None:
            return False
        try:
            action_iface = el.accessible.get_action_iface()
            if action_iface is None or action_iface.get_n_actions() <= 0:
                return False
            for idx in range(action_iface.get_n_actions()):
                aname = (action_iface.get_action_name(idx) or "").lower()
                if aname in ("click", "press", "activate", "jump", "toggle"):
                    return bool(action_iface.do_action(idx))
            return bool(action_iface.do_action(0))
        except Exception:
            return False
