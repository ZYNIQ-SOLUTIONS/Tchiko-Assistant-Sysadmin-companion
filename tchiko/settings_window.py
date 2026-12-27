"""Tchiko settings window (`tchiko/settings_window.py`).

A sidebar with pages, each built from grouped preference rows:

- **Access** — the master full-access switch, per-capability switches, and the execution
  policies (tool policy, file access, internet, terminal sandbox).
- **Agent** — model selection.
- **Live Mode** — voice, speech path, command path, vision and desktop control.
- **Companion** — coat picker with live previews, size, opacity and window behaviour.

Every change is written straight to `config/settings.json` (and mirrored to `antigravity.yaml`).
"""

from __future__ import annotations

import html
import threading
from typing import Any, Dict, List, Optional, Tuple

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

from . import ui_theme as ui
from .config_manager import ConfigManager, LOCAL_AI_BACKENDS
from .live_config import apply_voice_enabled, want_live_runtime
from .desktop_agent import DESKTOP_BACKENDS, VISION_MODELS
from .remote.tunnel import find_cloudflared, install_cloudflared, normalize_tunnel_token
from .svg_ghost_renderer import SvgGhostRenderer
from .voice_engine import VOICE_CHOICES, VOICE_MODELS


def _entry_selection(bounds: Any) -> Optional[Tuple[int, int]]:
    """Return selected ``(start, end)`` from Gtk.Editable.get_selection_bounds().

    PyGObject may return ``()``, ``(start, end)``, or ``(has_selection, start, end)``.
    """
    if not bounds:
        return None
    values = tuple(bounds)
    if len(values) >= 3:
        if not values[0]:
            return None
        return (int(values[1]), int(values[2]))
    if len(values) >= 2:
        start, end = int(values[0]), int(values[1])
        if start == end:
            return None
        return (start, end)
    return None

# (config key, icon, title, description)
CAPABILITIES: List[Tuple[str, str, str, str]] = [
    ("bash_execution", "utilities-terminal-symbolic", "Shell commands", "Run bash and terminal commands"),
    ("filesystem_read_write", "folder-symbolic", "Files", "Read and write anywhere on the filesystem"),
    ("process_management", "system-run-symbolic", "Processes and services", "Inspect and manage with ps and systemctl"),
    ("desktop_automation", "computer-symbolic", "Desktop", "Open apps, files and links; send notifications"),
    ("package_management", "package-x-generic-symbolic", "Packages", "Install and update with apt, pip and npm"),
    ("network_requests", "network-wired-symbolic", "Network", "Diagnostics and outbound requests"),
]

TOOL_POLICIES: List[Tuple[str, str]] = [
    ("always-proceed", "Run without asking"),
    ("request-review", "Ask before each command"),
    ("proceed-in-sandbox", "Run inside the sandbox"),
    ("strict", "Read-only"),
]
ACCESS_CHOICES: List[Tuple[str, str]] = [("allow", "Allow"), ("ask", "Ask first"), ("deny", "Block")]
MODELS = ("gemini-2.5-pro", "gemini-2.5-flash", "gemini-next", "antigravity-default")


class TchikoSettingsWindow(Gtk.Window):
    """Preferences for access control, the agent and the floating companion."""

    def __init__(
        self,
        config: ConfigManager,
        on_test_voice: Optional[Any] = None,
        on_open_remote: Optional[Any] = None,
        on_open_environment: Optional[Any] = None,
    ) -> None:
        super().__init__(title="Tchiko Settings")
        self.config = config
        self.on_test_voice = on_test_voice
        self.on_open_remote = on_open_remote
        self.on_open_environment = on_open_environment
        self._updating_ui = False
        self._installing_cf = False
        self._cf_probe_pending = False
        self._live_probe_pending = False
        self._cap_switches: Dict[str, Gtk.Switch] = {}
        self._coat_buttons: Dict[str, Gtk.RadioButton] = {}
        self._nav_buttons: Dict[str, Gtk.RadioButton] = {}
        self._env_link_pills: Dict[str, Gtk.Label] = {}
        self._save_timer_id: int = 0
        self._save_debounce_ms: int = 380

        ui.apply_theme()
        self.get_style_context().add_class("tchiko-window")
        ui.enable_frosted_window(self)
        self.set_default_size(860, 660)
        self.set_size_request(480, 420)
        self.set_resizable(True)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_keep_above(False)
        self.connect("delete-event", self._on_delete_event)

        self._build_ui()
        self.config.subscribe(self._sync_from_config)
        self._sync_from_config(self.config.data)
        self.get_titlebar().show_all()
        self.get_child().show_all()
        self.open_page("access")

    def _on_delete_event(self, _widget: Gtk.Widget, _event: Any) -> bool:
        if self._save_timer_id:
            self._persist_config_now()
        self.hide()
        return True

    def _cancel_config_save(self) -> None:
        if self._save_timer_id:
            GLib.source_remove(self._save_timer_id)
            self._save_timer_id = 0

    def _schedule_config_save(self) -> None:
        self._cancel_config_save()
        self._save_timer_id = GLib.timeout_add(self._save_debounce_ms, self._flush_config_save)

    def _persist_config_now(self) -> None:
        self._cancel_config_save()
        self.config.save(notify=True)
        self._note_url_save_result()

    def _flush_config_save(self) -> bool:
        self._save_timer_id = 0
        self._persist_config_now()
        return False

    # ── Layout ───────────────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        hbar = Gtk.HeaderBar()
        hbar.set_show_close_button(True)
        hbar.set_title("Settings")
        hbar.get_style_context().add_class("tchiko-titlebar")
        if self.on_open_environment is not None:
            env_btn = Gtk.Button(label="Environment")
            env_btn.get_style_context().add_class("tchiko-btn")
            env_btn.connect("clicked", lambda *_: self.on_open_environment())
            hbar.pack_end(env_btn)
        self.set_titlebar(hbar)

        root = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        root.get_style_context().add_class("tchiko-root")

        self.stack = Gtk.Stack()
        # Keep controls available for config sync, but only style and measure
        # each page on its first visit, not all five on every window open.
        self.stack.set_homogeneous(False)
        self.stack.set_no_show_all(True)
        self.stack.show()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(140)

        sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        sidebar.get_style_context().add_class("tchiko-sidebar")
        sidebar.set_size_request(206, -1)

        # Instant sidebar search filter (matches section title & keywords)
        self.nav_search_entry = Gtk.Entry()
        self.nav_search_entry.get_style_context().add_class("tchiko-search")
        self.nav_search_entry.set_placeholder_text("Filter settings…")
        self.nav_search_entry.set_margin_bottom(6)
        ui.set_accessible_name(self.nav_search_entry, "Filter settings sections")
        sidebar.pack_start(self.nav_search_entry, False, False, 0)

        nav_keywords = {
            "access": "access permissions sandbox review full allow approve security",
            "agent": "agent model gemini vllm ollama thinking instructions workspace",
            "live": "live mode voice stt tts vlm screen audio mic silero cosyvoice",
            "companion": "companion ghost boopface theme coat size opacity edge peek",
            "remote": "remote rc pair cloudflare tunnel mobile qr sigil",
        }
        group: Optional[Gtk.RadioButton] = None
        for page_id, icon_name, title, builder in (
            ("access", "security-high-symbolic", "Access", self._build_access_page),
            ("agent", "applications-engineering-symbolic", "Agent", self._build_agent_page),
            ("live", "audio-input-microphone-symbolic", "Live Mode", self._build_live_page),
            ("companion", "preferences-desktop-appearance-symbolic", "Companion", self._build_companion_page),
            ("remote", "network-transmit-receive-symbolic", "Tchiko RC", self._build_remote_page),
        ):
            self.stack.add_named(self._scrolled(builder()), page_id)
            btn = Gtk.RadioButton.new_from_widget(group)
            group = group or btn
            btn.set_mode(False)
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            row.pack_start(ui.icon(icon_name, 16), False, False, 0)
            row.pack_start(Gtk.Label(label=title, xalign=0.0), True, True, 0)
            btn.add(row)
            btn.connect("toggled", lambda b, pid=page_id: b.get_active() and self.open_page(pid))
            self._nav_buttons[page_id] = btn
            sidebar.pack_start(btn, False, False, 0)

        def _filter_nav(entry: Gtk.Entry) -> None:
            q = entry.get_text().strip().lower()
            first_match: Optional[str] = None
            for pid, btn in self._nav_buttons.items():
                match = not q or q in nav_keywords.get(pid, pid)
                btn.set_visible(match)
                if match and first_match is None:
                    first_match = pid
            if q and first_match is not None and not self._nav_buttons[self.stack.get_visible_child_name() or first_match].get_visible():
                self.open_page(first_match)

        self.nav_search_entry.connect("changed", _filter_nav)

        self.status_lbl = Gtk.Label(xalign=0.0)
        self.status_lbl.set_line_wrap(True)
        self.status_lbl.set_margin_start(12)
        self.status_lbl.set_margin_bottom(6)
        self.status_lbl.set_markup(
            f"<span size='small' foreground='{ui.TEXT_MUTED}'>Changes save automatically</span>"
        )
        sidebar.pack_end(self.status_lbl, False, False, 0)

        # User-resizable horizontal Paned split between sidebar and content
        self.main_paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self.main_paned.set_wide_handle(True)
        self.main_paned.set_position(216)
        sidebar.set_size_request(140, -1)
        self.main_paned.pack1(sidebar, resize=False, shrink=True)
        self.main_paned.pack2(self.stack, resize=True, shrink=True)
        root.pack_start(self.main_paned, True, True, 0)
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
            setter(28)
        page.set_margin_top(24)
        page.set_margin_bottom(28)
        page.pack_start(ui.label(title, "display"), False, False, 0)
        page.pack_start(ui.label(subtitle, "dim", wrap=True), False, False, 0)
        return page

    @staticmethod
    def _group(page: Gtk.Box, caption: str) -> Gtk.Box:
        """Add a captioned card to `page` and return the box rows are packed into."""
        cap = ui.label(caption.upper(), "caption")
        cap.set_margin_top(14)
        cap.set_margin_start(4)
        page.pack_start(cap, False, False, 0)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card.get_style_context().add_class("tchiko-card")
        page.pack_start(card, False, False, 0)
        return card

    @staticmethod
    def _row(
        card: Gtk.Box, title: str, description: str, control: Gtk.Widget, icon_name: str = ""
    ) -> Gtk.Box:
        """A preference row: optional icon, title + description on the left, control on the right."""
        if card.get_children():
            card.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        row.get_style_context().add_class("tchiko-row")
        if icon_name:
            img = ui.icon(icon_name, 16)
            img.get_style_context().add_class("tchiko-dim")
            row.pack_start(img, False, False, 0)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        text.set_valign(Gtk.Align.CENTER)
        text.pack_start(ui.label(title, "tchiko-row-title"), False, False, 0)
        if description:
            desc = Gtk.Label(xalign=0.0)
            desc.set_line_wrap(True)
            desc.set_markup(
                f"<span size='small' foreground='{ui.TEXT_SECONDARY}'>{html.escape(description)}</span>"
            )
            text.pack_start(desc, False, False, 0)
        row.pack_start(text, True, True, 0)
        control.set_valign(Gtk.Align.CENTER)
        row.pack_end(control, False, False, 0)
        card.pack_start(row, False, False, 0)
        return row

    def _env_link_row(
        self, card: Gtk.Box, field_name: str, title: str, description: str, icon_name: str = ""
    ) -> Gtk.Box:
        """Compact read-only status row linking directly to the Environment Vault."""
        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        pill = ui.label("Not set", "tchiko-vault-status-pill")
        pill.set_valign(Gtk.Align.CENTER)
        self._env_link_pills[field_name] = pill
        controls.pack_start(pill, False, False, 0)

        open_btn = Gtk.Button(label="Environment →")
        open_btn.get_style_context().add_class("tchiko-btn")
        open_btn.set_valign(Gtk.Align.CENTER)
        open_btn.set_sensitive(self.on_open_environment is not None)
        open_btn.connect("clicked", lambda *_: self.on_open_environment and self.on_open_environment())
        controls.pack_start(open_btn, False, False, 0)
        return self._row(card, title, description, controls, icon_name)

    def _sync_env_link_pills(self, data: Dict[str, Any]) -> None:
        from .env_store import FIELDS_BY_NAME

        for name, pill in self._env_link_pills.items():
            field = FIELDS_BY_NAME.get(name)
            val = ""
            if field is not None and field.config_path:
                cur: Any = data
                for part in field.config_path:
                    if not isinstance(cur, dict):
                        cur = ""
                        break
                    cur = cur.get(part)
                val = str(cur or "").strip()
            ctx = pill.get_style_context()
            ctx.remove_class("saved")
            ctx.remove_class("env")
            if val:
                pill.set_text("Set")
                ctx.add_class("saved")
            else:
                pill.set_text("Not set")

    def _combo(self, choices: List[Tuple[str, str]]) -> Gtk.ComboBoxText:
        combo = Gtk.ComboBoxText()
        for cid, text in choices:
            combo.append(cid, text)
        combo.connect("changed", self._on_field_changed)
        return combo

    def _switch(self) -> Gtk.Switch:
        sw = Gtk.Switch()
        sw.connect("notify::active", self._on_field_changed)
        return sw

    # ── Pages ────────────────────────────────────────────────────────────────
    def _build_access_page(self) -> Gtk.Widget:
        page = self._page("Access", "Decide how much of this machine Tchiko may touch, and whether it asks first.")

        self.hero = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        self.hero.get_style_context().add_class("tchiko-card")
        self.hero.get_style_context().add_class("tchiko-card-pad")
        self.hero.set_margin_top(12)
        chip = Gtk.Box()
        chip.set_valign(Gtk.Align.CENTER)
        chip.get_style_context().add_class("tchiko-tile-icon")
        chip.add(ui.icon("security-high-symbolic", 20))
        self.hero.pack_start(chip, False, False, 0)
        hero_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.hero_title = ui.label("", "title")
        self.hero_desc = ui.label("", "dim", wrap=True)
        hero_text.pack_start(self.hero_title, False, False, 0)
        hero_text.pack_start(self.hero_desc, False, False, 0)
        self.hero.pack_start(hero_text, True, True, 0)
        self.master_switch = Gtk.Switch()
        self.master_switch.set_valign(Gtk.Align.CENTER)
        self.master_switch.connect("notify::active", self._on_master_switch_toggled)
        self.hero.pack_end(self.master_switch, False, False, 0)
        page.pack_start(self.hero, False, False, 0)

        caps = self._group(page, "Capabilities")
        for key, icon_name, title, desc in CAPABILITIES:
            sw = self._switch()
            self._cap_switches[key] = sw
            self._row(caps, title, desc, sw, icon_name)

        policy = self._group(page, "Execution policy")
        self.policy_combo = self._combo(TOOL_POLICIES)
        self._row(policy, "When Tchiko wants to run a tool", "Applies to commands and file edits", self.policy_combo)
        self.file_access_combo = self._combo(ACCESS_CHOICES)
        self._row(policy, "Files outside the workspace", "Anything beyond the working directory", self.file_access_combo)
        self.net_access_combo = self._combo(ACCESS_CHOICES)
        self._row(policy, "Internet access", "Downloads, package indexes and web requests", self.net_access_combo)
        self.sandbox_switch = self._switch()
        self._row(policy, "Terminal sandbox", "Isolate commands from the host. Turn off for direct access.", self.sandbox_switch)
        return page

    def _build_agent_page(self) -> Gtk.Widget:
        page = self._page("Agent", "The model, conversation clarity, and Python Experience learning behaviour.")
        card = self._group(page, "Model & Local Backend (vLLM / Ollama)")
        self.model_combo = self._combo([(m, m) for m in MODELS])
        self._row(card, "Preferred model", "Used by the Antigravity backend", self.model_combo)
        self.local_backend_combo = self._combo(list(LOCAL_AI_BACKENDS))
        self._row(
            card,
            "Local AI backend",
            "Choose vLLM (OpenAI API), Ollama, or Auto (vLLM first with Ollama fallback)",
            self.local_backend_combo,
        )
        self.vllm_url_entry = Gtk.Entry()
        self.vllm_url_entry.set_placeholder_text("http://127.0.0.1:8001")
        self.vllm_url_entry.connect("changed", self._on_field_changed)
        self._env_link_row(
            card,
            "vllm_base_url",
            "vLLM server URL",
            "Managed in Environment Vault (URLs tab)",
        )
        self.vllm_model_entry = Gtk.Entry()
        self.vllm_model_entry.set_placeholder_text("auto-detect from /v1/models")
        self.vllm_model_entry.connect("changed", self._on_field_changed)
        self._env_link_row(
            card,
            "vllm_model",
            "vLLM model override",
            "Managed in Environment Vault (URLs → Model overrides)",
        )

        learn = self._group(page, "Learning & Conversation")
        self.ask_ambiguous_switch = self._switch()
        self._row(
            learn,
            "Ask clarifying questions",
            "Pause and ask concise follow-up questions when a request is ambiguous or underspecified",
            self.ask_ambiguous_switch,
        )
        self.auto_learn_switch = self._switch()
        self._row(
            learn,
            "Auto-learn Python Experiences",
            "Automatically distill verified multi-step tasks into reusable Python tool scripts",
            self.auto_learn_switch,
        )
        self.auto_promote_switch = self._switch()
        self._row(
            learn,
            "Auto-promote verified tools",
            "Promote safe & local Python Experiences to VERIFIED when AST + self-test pass",
            self.auto_promote_switch,
        )
        self.auto_rollback_switch = self._switch()
        self._row(
            learn,
            "Auto-rollback on loop failure",
            "Automatically restore file snapshots if an agentic loop aborts after repeated failures",
            self.auto_rollback_switch,
        )

        brain_grp = self._group(page, "Adaptive Brain")
        self.brain_auto_switch = self._switch()
        self._row(
            brain_grp,
            "Periodic Brain consolidation",
            "Automatically synthesize chats, commands, memory, skills, experiences, and system facts on a schedule",
            self.brain_auto_switch,
        )
        self.brain_interval_combo = self._combo([
            ("5", "Every 5 minutes"),
            ("15", "Every 15 minutes"),
            ("30", "Every 30 minutes"),
            ("60", "Every 60 minutes"),
        ])
        self._row(
            brain_grp,
            "Consolidation interval",
            "How frequently Tchiko updates its Adaptive Brain in the background",
            self.brain_interval_combo,
        )
        self.brain_inject_switch = self._switch()
        self._row(
            brain_grp,
            "Apply Adaptive Brain to prompts",
            "Inject learned user habits, pinned rules, and system knowledge into every AI response",
            self.brain_inject_switch,
        )
        return page

    def _build_companion_page(self) -> Gtk.Widget:
        page = self._page("Companion", "How the floating Tchiko looks and behaves on your desktop.")

        cap = ui.label("COAT", "caption")
        cap.set_margin_top(14)
        cap.set_margin_start(4)
        page.pack_start(cap, False, False, 0)
        coats = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10, homogeneous=True)
        group: Optional[Gtk.RadioButton] = None
        preview = SvgGhostRenderer()
        preview.step(0.4)
        for theme_key, coat_name in ui.COAT_NAMES:
            btn = Gtk.RadioButton.new_from_widget(group)
            group = group or btn
            btn.set_mode(False)
            btn.get_style_context().add_class("tchiko-coat")
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            thumb = Gtk.Image()
            px = 84 * ui.safe_scale_factor(self)
            ui.set_hidpi_pixbuf(thumb, preview.render_to_pixbuf(px, px, theme_name=theme_key, opacity=1.0), 84)
            inner.pack_start(thumb, False, False, 0)
            inner.pack_start(Gtk.Label(label=coat_name), False, False, 0)
            btn.add(inner)
            btn.connect("toggled", self._on_field_changed)
            self._coat_buttons[theme_key] = btn
            coats.pack_start(btn, True, True, 0)
        page.pack_start(coats, False, False, 0)

        look = self._group(page, "Appearance")
        self.size_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 90, 220, 5)
        self.size_scale.set_draw_value(False)
        self.size_scale.set_size_request(110, -1)
        self.size_scale.set_hexpand(True)
        self.size_scale.connect("value-changed", self._on_field_changed)
        self.size_value_lbl = ui.label("", "dim", xalign=1.0)
        self.size_value_lbl.set_width_chars(6)
        self._row(look, "Size", "", self._with_value(self.size_scale, self.size_value_lbl))
        self.opacity_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.40, 1.0, 0.02)
        self.opacity_scale.set_draw_value(False)
        self.opacity_scale.set_size_request(110, -1)
        self.opacity_scale.set_hexpand(True)
        self.opacity_scale.connect("value-changed", self._on_field_changed)
        self.opacity_value_lbl = ui.label("", "dim", xalign=1.0)
        self.opacity_value_lbl.set_width_chars(6)
        self._row(look, "Opacity", "", self._with_value(self.opacity_scale, self.opacity_value_lbl))
        self.speed_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.4, 2.0, 0.1)
        self.speed_scale.set_draw_value(False)
        self.speed_scale.set_size_request(110, -1)
        self.speed_scale.set_hexpand(True)
        self.speed_scale.connect("value-changed", self._on_field_changed)
        self.speed_value_lbl = ui.label("", "dim", xalign=1.0)
        self.speed_value_lbl.set_width_chars(6)
        self._row(look, "Animation speed", "", self._with_value(self.speed_scale, self.speed_value_lbl))

        behave = self._group(page, "Behaviour")
        self.always_top_switch = self._switch()
        self._row(behave, "Always on top", "Keep Tchiko above other windows", self.always_top_switch)
        self.bubble_switch = self._switch()
        self._row(behave, "Speech bubble", "Show replies in a bubble above Tchiko", self.bubble_switch)
        self.auto_hide_switch = self._switch()
        self._row(
            behave,
            "Auto-hide to screen edge",
            "Tuck Tchiko behind the nearest screen edge when idle, leaving a quarter peeking out",
            self.auto_hide_switch,
        )
        self.auto_hide_delay_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 5, 120, 5)
        self.auto_hide_delay_scale.set_draw_value(False)
        self.auto_hide_delay_scale.set_size_request(110, -1)
        self.auto_hide_delay_scale.set_hexpand(True)
        self.auto_hide_delay_scale.connect("value-changed", self._on_field_changed)
        self.auto_hide_delay_lbl = ui.label("", "dim", xalign=1.0)
        self.auto_hide_delay_lbl.set_width_chars(6)
        self._row(
            behave,
            "Auto-hide delay",
            "Seconds of inactivity before Tchiko hides behind the screen edge",
            self._with_value(self.auto_hide_delay_scale, self.auto_hide_delay_lbl),
        )
        reset_btn = Gtk.Button(label="Reset position")
        reset_btn.get_style_context().add_class("tchiko-btn")
        reset_btn.connect("clicked", self._on_reset_position)
        self._row(behave, "Screen position", "Snap Tchiko back to the bottom-right corner", reset_btn)
        return page

    def _build_live_page(self) -> Gtk.Widget:
        page = self._page(
            "Live Mode",
            "Hands-free voice, live screen stream, and desktop control. These parameters are separate from Tchiko coat and size.",
        )

        voice = self._group(page, "Live Mode — Voice, Screen & Control (vLLM / Ollama)")
        self.voice_enabled_switch = self._switch()
        self._row(voice, "Live Mode", "Unified hands-free voice, live screen stream, and desktop control", self.voice_enabled_switch)
        self.voice_backend_combo = self._combo([
            ("auto", "Auto (Follow Local AI Backend)"),
            ("vllm", "vLLM (OpenAI API + Ollama TTS fallback)"),
            ("ollama", "Legacy Ollama (lfm3-audio:2b)"),
        ])
        self._row(voice, "Voice backend", "vLLM streaming STT/TTS is the live-mode default; Ollama is legacy only", self.voice_backend_combo)
        self.live_command_path_combo = self._combo([
            ("current", "Current matcher and agent"),
            ("noca", "NVIDIA NOCA (unmatched tasks)"),
        ])
        self._row(
            voice,
            "Live Mode command path",
            "NOCA handles unmatched Live Mode tasks when the noca CLI and sandbox are ready; matched commands stay local",
            self.live_command_path_combo,
        )
        self.speech_path_combo = self._combo([
            ("local", "Local STT and TTS"),
            ("gemini", "Gemini STT and TTS"),
        ])
        self._row(
            voice,
            "Speech path",
            "Gemini speech uses the configured Gemini models below when GEMINI_API_KEY is stored or in .env",
            self.speech_path_combo,
        )
        self.gemini_live_duplex_entry = Gtk.Entry()
        self.gemini_live_duplex_entry.set_placeholder_text("gemini-live-duplex-1 (MODEL_GEMINI_LIVE_DUPLEX)")
        self.gemini_live_duplex_entry.connect("changed", self._on_field_changed)
        self._env_link_row(voice, "gemini_live_duplex_model", "Gemini Live Duplex model", "Managed in Environment Vault (`MODEL_GEMINI_LIVE_DUPLEX`)")
        self.gemini_live_entry = Gtk.Entry()
        self.gemini_live_entry.set_placeholder_text("gemini-live-1 (MODEL_GEMINI_LIVE)")
        self.gemini_live_entry.connect("changed", self._on_field_changed)
        self._env_link_row(voice, "gemini_live_model", "Gemini Live model", "Managed in Environment Vault (`MODEL_GEMINI_LIVE`)")
        self.gemini_tts_entry = Gtk.Entry()
        self.gemini_tts_entry.set_placeholder_text("gemini-2.5-flash-preview-tts (MODEL_GEMINI_TTS)")
        self.gemini_tts_entry.connect("changed", self._on_field_changed)
        self._env_link_row(voice, "gemini_tts_model", "Gemini TTS model", "Managed in Environment Vault (`MODEL_GEMINI_TTS`)")
        self.vllm_tts_url_entry = Gtk.Entry()
        self.vllm_tts_url_entry.set_placeholder_text("http://127.0.0.1:8003 (CosyVoice3 /v1/audio/speech)")
        self.vllm_tts_url_entry.connect("changed", self._on_field_changed)
        self._env_link_row(voice, "vllm_tts_base_url", "TTS URL", "Managed in Environment Vault (CosyVoice3 / Kokoro server)")
        self.voice_model_combo = self._combo([(m, m) for m in VOICE_MODELS])
        self._row(voice, "STT / voice model", "Default: granite-speech; parakeet, Qwen3-ASR, and Voxtral are listed alternatives", self.voice_model_combo)
        self.voice_preset_combo = self._combo(list(VOICE_CHOICES))
        voice_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        voice_box.pack_start(self.voice_preset_combo, False, False, 0)
        if self.on_test_voice is not None:
            test_v_btn = Gtk.Button(label="Test")
            test_v_btn.get_style_context().add_class("tchiko-btn")
            test_v_btn.connect("clicked", lambda *_: self.on_test_voice())
            voice_box.pack_start(test_v_btn, False, False, 0)
        self._row(voice, "Voice", "Choose from 40 voices across 20 languages", voice_box)
        self.voice_input_device_combo = self._combo([("", "System default microphone")])
        self._row(
            voice,
            "Input microphone",
            "PipeWire source for Live Mode (avoid clipped or railed onboard inputs)",
            self.voice_input_device_combo,
        )
        self.live_silent_actions_switch = self._switch()
        self._row(
            voice,
            "Direct action mode (silent actions)",
            "Take action immediately with no spoken greeting, ack, progress, or completion reply (casual talk and safety confirmations still speak)",
            self.live_silent_actions_switch,
        )
        self.voice_ack_switch = self._switch()
        self._row(voice, "Speak start acknowledgements", "Respond warmly before starting a task", self.voice_ack_switch)
        self.voice_wake_switch = self._switch()
        self._row(voice, "Require wake word (\"Hey Tchiko\")", "Ignore background speech until you say Tchiko (15s follow-up window)", self.voice_wake_switch)
        self.voice_barge_switch = self._switch()
        self._row(voice, "Instant barge-in", "Interrupt Tchiko mid-sentence by speaking clearly", self.voice_barge_switch)
        self.voice_progress_switch = self._switch()
        self._row(voice, "Narrate actions in progress", "Give brief spoken updates while running commands and tools", self.voice_progress_switch)
        self.voice_done_switch = self._switch()
        self._row(voice, "Speak when finished", "Summarize and speak the result once the task completes", self.voice_done_switch)

        vision = self._group(page, "Visual Desktop Control (Computer Use)")
        self.vision_model_combo = self._combo([(m, m) for m in VISION_MODELS])
        self._row(vision, "Vision model", "Default: LFM2.5-VL-3B + DSpark; Qwen2.5-VL is the slow-brain fallback", self.vision_model_combo)
        self.gemini_fallback_combo = self._combo([
            ("gemini-flash-lite-latest", "gemini-flash-lite-latest (fastest, ~0.9s)"),
            ("gemini-3.5-flash-lite", "gemini-3.5-flash-lite (~1.5s)"),
            ("gemini-2.5-flash", "gemini-2.5-flash (~1.9s)"),
        ])
        self._row(
            vision,
            "Gemini Live REST fallback",
            "Fallback REST model used when Gemini Live WebSocket fails or returns no tool call",
            self.gemini_fallback_combo,
        )
        self.desktop_backend_combo = self._combo(list(DESKTOP_BACKENDS))
        self._row(
            vision,
            "Input backend",
            "Host driver (Wayland/X11) or Streamable HTTP MCP (Hugging Face screenenv / Direct Host MCP)",
            self.desktop_backend_combo,
        )
        self.desktop_mcp_url_entry = Gtk.Entry()
        self.desktop_mcp_url_entry.set_placeholder_text("http://127.0.0.1:7860/mcp")
        self.desktop_mcp_url_entry.connect("changed", self._on_field_changed)
        self._env_link_row(
            vision,
            "mcp_server_url",
            "MCP server URL",
            "Managed in Environment Vault (screenenv / tchiko-desktop-mcp endpoint)",
        )
        self.desktop_atspi_invoke_switch = self._switch()
        self._row(
            vision,
            "AT-SPI background clicks",
            "Invoke accessible buttons directly without moving your physical mouse cursor",
            self.desktop_atspi_invoke_switch,
        )
        self.desktop_red_cursor_switch = self._switch()
        self._row(
            vision,
            "Show Tchiko red cursor (second cursor)",
            "Display a click-through red companion cursor overlay during Live Mode instead of relying only on your system pointer",
            self.desktop_red_cursor_switch,
        )
        self.vision_steps_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 3, 25, 1)
        self.vision_steps_scale.set_draw_value(False)
        self.vision_steps_scale.set_size_request(110, -1)
        self.vision_steps_scale.set_hexpand(True)
        self.vision_steps_scale.connect("value-changed", self._on_field_changed)
        self.vision_steps_lbl = ui.label("", "dim", xalign=1.0)
        self.vision_steps_lbl.set_width_chars(6)
        self._row(vision, "Max visual steps", "Maximum Observe → Click/Type steps per desktop task", self._with_value(self.vision_steps_scale, self.vision_steps_lbl))
        return page

    def open_page(self, page_id: str) -> None:
        """Switch the settings window to a specific sidebar page (e.g. `'remote'`)."""
        btn = self._nav_buttons.get(page_id)
        if btn is None:
            return
        if not btn.get_active():
            btn.set_active(True)
            return
        child = self.stack.get_child_by_name(page_id)
        if not child.get_visible():
            child.show_all()
        if page_id == "remote":
            self._refresh_cf_binary_status()
        elif page_id == "live":
            self._refresh_live_service_choices()
        self.stack.set_visible_child_name(page_id)

    def _build_remote_page(self) -> Gtk.Widget:
        page = self._page(
            "Tchiko RC · Cloudflare Tunnel",
            "Paste your Cloudflare Zero Trust tunnel token to access Tchiko RC from outside your network. "
            "Whenever Tchiko RC runs, it automatically uses the tunnel if a token is set, or falls back to your local LAN link.",
        )

        self.cf_hero = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        self.cf_hero.get_style_context().add_class("tchiko-card")
        self.cf_hero.get_style_context().add_class("tchiko-card-pad")
        self.cf_hero.set_margin_top(12)
        chip = Gtk.Box()
        chip.set_valign(Gtk.Align.CENTER)
        chip.get_style_context().add_class("tchiko-tile-icon")
        chip.add(ui.icon("network-transmit-receive-symbolic", 20))
        self.cf_hero.pack_start(chip, False, False, 0)
        hero_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.cf_hero_title = ui.label("", "title")
        self.cf_hero_desc = ui.label("", "dim", wrap=True)
        hero_text.pack_start(self.cf_hero_title, False, False, 0)
        hero_text.pack_start(self.cf_hero_desc, False, False, 0)
        self.cf_hero.pack_start(hero_text, True, True, 0)
        if self.on_open_remote is not None:
            open_rc_btn = Gtk.Button(label="Open Tchiko RC")
            open_rc_btn.get_style_context().add_class("tchiko-primary")
            open_rc_btn.set_valign(Gtk.Align.CENTER)
            open_rc_btn.connect("clicked", lambda *_: self.on_open_remote())
            self.cf_hero.pack_end(open_rc_btn, False, False, 0)
        page.pack_start(self.cf_hero, False, False, 0)

        cf_card = self._group(page, "Cloudflare Tunnel Token")

        # Hidden backing controls preserved for programmatic callers & tests;
        # users manage tunnel token & public URL directly in the Environment Vault.
        self.cf_token_entry = Gtk.Entry()
        self.cf_token_entry.set_visibility(False)
        self.cf_token_entry.set_invisible_char("•")
        self.cf_token_entry.set_placeholder_text("Paste tunnel token (eyJ…) or cloudflared command")
        self.cf_token_entry.connect("activate", self._on_save_cf_tunnel)
        self.cf_token_vis_btn = Gtk.ToggleButton(label="Show")
        self.cf_token_vis_btn.connect("toggled", self._on_toggle_cf_token_vis)
        self.cf_public_url_entry = Gtk.Entry()
        self.cf_public_url_entry.set_placeholder_text("https://rc.yourdomain.com")
        self.cf_public_url_entry.connect("activate", self._on_save_cf_tunnel)
        self.cf_clear_btn = Gtk.Button(label="Clear Token")
        self.cf_clear_btn.connect("clicked", self._on_clear_cf_tunnel)
        self.cf_save_btn = Gtk.Button(label="Save Tunnel Settings")
        self.cf_save_btn.connect("clicked", self._on_save_cf_tunnel)
        self.cf_feedback_lbl = ui.label("", "dim", wrap=True)

        self._env_link_row(
            cf_card,
            "cloudflare_tunnel_token",
            "Tunnel token",
            "Stored encrypted in Environment Vault (Tokens tab)",
            "dialog-password-symbolic",
        )
        self._env_link_row(
            cf_card,
            "rc_public_url",
            "Public URL (optional)",
            "Managed in Environment Vault (URLs tab)",
            "web-browser-symbolic",
        )

        # cloudflared binary status row
        bin_card = self._group(page, "Cloudflare Dashboard Setup & Runtime")

        origin_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        origin_lbl = ui.label("http://localhost:8766", "tchiko-row-title")
        origin_lbl.set_selectable(True)
        origin_box.pack_start(origin_lbl, False, False, 0)
        copy_origin_btn = Gtk.Button(label="Copy")
        copy_origin_btn.get_style_context().add_class("tchiko-btn")
        copy_origin_btn.connect("clicked", self._on_copy_tunnel_origin)
        origin_box.pack_start(copy_origin_btn, False, False, 0)
        self._row(
            bin_card,
            "Cloudflare Service URL (Fixed)",
            "In Cloudflare Zero Trust → Public Hostname, set Type = HTTP and URL = localhost:8766 (loopback only, never changes with Wi-Fi).",
            origin_box,
            "network-server-symbolic",
        )

        bin_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.cf_bin_lbl = ui.label("", "dim")
        bin_box.pack_start(self.cf_bin_lbl, False, False, 0)
        self.cf_install_btn = Gtk.Button(label="Install cloudflared")
        self.cf_install_btn.get_style_context().add_class("tchiko-primary")
        self.cf_install_btn.connect("clicked", self._on_install_cloudflared)
        bin_box.pack_start(self.cf_install_btn, False, False, 0)
        self._row(
            bin_card,
            "cloudflared binary",
            "Required on this machine to establish outbound Cloudflare Tunnels (no sudo needed).",
            bin_box,
            "utilities-terminal-symbolic",
        )
        return page

    def _replace_combo_choices(
        self,
        combo: Gtk.ComboBoxText,
        choices: List[Tuple[str, str]],
        preferred_id: Optional[str] = None,
    ) -> None:
        current = preferred_id or combo.get_active_id() or ""
        prev_updating = self._updating_ui
        self._updating_ui = True
        try:
            combo.remove_all()
            ids = []
            for cid, text in choices:
                combo.append(cid, text)
                ids.append(cid)
            if current in ids:
                combo.set_active_id(current)
            elif ids:
                combo.set_active_id(ids[0])
        finally:
            self._updating_ui = prev_updating

    def _refresh_live_service_choices(self) -> None:
        """Probe running local services and optional APIs off the GTK thread."""
        if self._live_probe_pending:
            return
        self._live_probe_pending = True
        data = dict(self.config.data or {})
        voice_cfg = dict(data.get("voice") or {})
        dc_cfg = dict(data.get("desktop_control") or {})
        stt_url = str(voice_cfg.get("stt_base_url") or "http://127.0.0.1:8002").rstrip("/")
        tts_url = str(voice_cfg.get("tts_base_url") or "http://127.0.0.1:8003").rstrip("/")
        vlm_url = str(dc_cfg.get("vlm_base_url") or "http://127.0.0.1:8004").rstrip("/")

        def _fetch_model_ids(base_url: str, path: str = "/v1/models") -> List[str]:
            import json
            import urllib.request

            try:
                req = urllib.request.Request(f"{base_url}{path}", method="GET")
                with urllib.request.urlopen(req, timeout=0.5) as resp:
                    if resp.status != 200:
                        return []
                    payload = json.loads(resp.read().decode("utf-8", errors="replace"))
            except Exception:
                return []
            if path == "/api/tags":
                items = payload.get("models") if isinstance(payload, dict) else []
                return [str(m.get("name") or "").strip() for m in (items or []) if isinstance(m, dict) and m.get("name")]
            items = payload.get("data") if isinstance(payload, dict) else []
            return [str(m.get("id") or "").strip() for m in (items or []) if isinstance(m, dict) and m.get("id")]

        def _fetch_ollama_vision_ids(base_url: str) -> List[str]:
            import json
            import urllib.request

            try:
                req = urllib.request.Request(f"{base_url}/api/tags", method="GET")
                with urllib.request.urlopen(req, timeout=0.8) as resp:
                    if resp.status != 200:
                        return []
                    payload = json.loads(resp.read().decode("utf-8", errors="replace"))
            except Exception:
                return []
            items = payload.get("models") if isinstance(payload, dict) else []
            out: List[str] = []
            for m in items or []:
                if not isinstance(m, dict) or not m.get("name"):
                    continue
                caps = m.get("capabilities") or []
                if "vision" in caps:
                    out.append(str(m["name"]).strip())
            return out

        def _worker() -> None:
            from .gemini_speech import gemini_api_key
            from .noca_live import probe_noca_runtime
            from .voice_engine import list_pipewire_input_sources

            stt_models = _fetch_model_ids(stt_url)
            tts_models = _fetch_model_ids(tts_url)
            vlm_models = _fetch_model_ids(vlm_url)
            ollama_models = _fetch_model_ids("http://127.0.0.1:11434", "/api/tags")
            ollama_vision_models = _fetch_ollama_vision_ids("http://127.0.0.1:11434")
            try:
                input_sources = list_pipewire_input_sources()
            except Exception:
                input_sources = []
            try:
                gemini_ready = bool(gemini_api_key())
            except Exception:
                gemini_ready = False
            try:
                noca_info = probe_noca_runtime(use_cache=True)
                noca_ready = bool(noca_info.get("ready"))
            except Exception:
                noca_ready = False

            result = {
                "stt_models": stt_models,
                "tts_models": tts_models,
                "vlm_models": vlm_models,
                "ollama_up": bool(ollama_models),
                "ollama_vision_models": ollama_vision_models,
                "input_sources": input_sources,
                "gemini_ready": gemini_ready,
                "noca_ready": noca_ready,
            }
            GLib.idle_add(self._apply_live_service_choices, result)

        threading.Thread(target=_worker, daemon=True, name="tchiko-live-choices-probe").start()

    def _apply_live_service_choices(self, state: Dict[str, Any]) -> bool:
        self._live_probe_pending = False
        if self.voice_backend_combo.get_parent() is None:
            return False

        voice_cfg = self.config.data.get("voice") or {}
        live_cfg = self.config.data.get("live_mode") or {}
        dc_cfg = self.config.data.get("desktop_control") or {}

        stt_models: List[str] = list(state.get("stt_models") or [])
        tts_models: List[str] = list(state.get("tts_models") or [])
        vlm_models: List[str] = list(state.get("vlm_models") or [])
        ollama_up = bool(state.get("ollama_up"))
        gemini_ready = bool(state.get("gemini_ready"))
        noca_ready = bool(state.get("noca_ready"))
        local_live_up = bool(stt_models or tts_models)

        backend_choices: List[Tuple[str, str]] = [("auto", "Auto (Follow Local AI Backend)")]
        if local_live_up:
            backend_choices.append(("vllm", "vLLM (OpenAI API + local TTS)"))
        if ollama_up:
            backend_choices.append(("ollama", "Legacy Ollama (lfm3-audio:2b)"))
        self._replace_combo_choices(
            self.voice_backend_combo,
            backend_choices,
            str(voice_cfg.get("backend") or "auto"),
        )

        cmd_choices: List[Tuple[str, str]] = [("current", "Current matcher and agent")]
        if noca_ready:
            cmd_choices.append(("noca", "NVIDIA NOCA (unmatched tasks)"))
        self._replace_combo_choices(
            self.live_command_path_combo,
            cmd_choices,
            str(live_cfg.get("command_path") or "current"),
        )

        speech_choices: List[Tuple[str, str]] = []
        if local_live_up or not gemini_ready:
            speech_choices.append(("local", "Local STT and TTS"))
        if gemini_ready:
            speech_choices.append(("gemini", "Gemini STT and TTS"))
        self._replace_combo_choices(
            self.speech_path_combo,
            speech_choices,
            str(voice_cfg.get("speech_path") or "local"),
        )

        stt_choices: List[Tuple[str, str]] = [(m, m) for m in stt_models]
        if not stt_choices:
            stt_choices = [("", "No healthy STT server running")]
        self._replace_combo_choices(
            self.voice_model_combo,
            stt_choices,
            str(voice_cfg.get("stt_model") or voice_cfg.get("model") or ""),
        )

        ollama_vision_models: List[str] = list(state.get("ollama_vision_models") or [])
        self._last_vlm_server_models = set(vlm_models)
        vlm_choices: List[Tuple[str, str]] = []
        seen_vlm: set[str] = set()
        for m in vlm_models:
            if m and m not in seen_vlm:
                seen_vlm.add(m)
                vlm_choices.append((m, f"{m} (vLLM)"))
        if gemini_ready:
            live_gem = str(voice_cfg.get("gemini_live_model") or "gemini-live-1").strip() or "gemini-live-1"
            for gid, glabel in (
                (f"gemini-live:{live_gem}", f"gemini-live:{live_gem} (Gemini Live WS)"),
                ("gemini:gemini-3.5-flash-lite", "gemini:gemini-3.5-flash-lite (Gemini REST)"),
                ("gemini:gemini-2.5-flash", "gemini:gemini-2.5-flash (Gemini REST)"),
            ):
                if gid not in seen_vlm:
                    seen_vlm.add(gid)
                    vlm_choices.append((gid, glabel))
        for m in ollama_vision_models:
            if m and m not in seen_vlm:
                seen_vlm.add(m)
                vlm_choices.append((m, f"{m} (Ollama)"))
        if not vlm_choices:
            vlm_choices = [("", "No healthy VLM server running")]
        cur_vision = str(dc_cfg.get("vision_model") or "").strip()
        cur_vllm = str(dc_cfg.get("vllm_vision_model") or "").strip()
        if cur_vision in seen_vlm:
            preferred_vlm = cur_vision
        elif cur_vllm in seen_vlm:
            preferred_vlm = cur_vllm
        else:
            preferred_vlm = cur_vision or cur_vllm
        self._replace_combo_choices(
            self.vision_model_combo,
            vlm_choices,
            preferred_vlm,
        )

        input_sources: List[Tuple[str, str]] = list(state.get("input_sources") or [])
        saved_input_dev = str(voice_cfg.get("input_device") or "").strip()
        input_choices: List[Tuple[str, str]] = [("", "System default microphone")]
        seen_inputs: set[str] = {""}
        for name, label in input_sources:
            if name and name not in seen_inputs:
                seen_inputs.add(name)
                input_choices.append((name, label))
        if saved_input_dev and saved_input_dev not in seen_inputs:
            input_choices.append((saved_input_dev, f"{saved_input_dev} (disconnected)"))
        self._replace_combo_choices(
            self.voice_input_device_combo,
            input_choices,
            saved_input_dev,
        )
        if not saved_input_dev:
            prev_updating = self._updating_ui
            self._updating_ui = True
            try:
                self.voice_input_device_combo.set_active_id("")
            finally:
                self._updating_ui = prev_updating
        return False

    def _refresh_cf_binary_status(self) -> None:
        if self._cf_probe_pending:
            return
        self._cf_probe_pending = True

        def _worker() -> None:
            try:
                path = find_cloudflared()
            except OSError:
                path = None
            GLib.idle_add(self._apply_cf_binary_status, path)

        threading.Thread(target=_worker, daemon=True, name="tchiko-cf-probe").start()

    def _apply_cf_binary_status(self, bin_path: Optional[str]) -> None:
        self._cf_probe_pending = False
        if self.cf_bin_lbl.get_parent() is None:
            return
        if bin_path:
            self.cf_bin_lbl.set_text(f"Installed ({bin_path})")
            self.cf_install_btn.set_no_show_all(True)
            self.cf_install_btn.hide()
        else:
            self.cf_bin_lbl.set_text("Not installed")
            self.cf_install_btn.set_no_show_all(False)
            self.cf_install_btn.show()

    def _on_toggle_cf_token_vis(self, btn: Gtk.ToggleButton) -> None:
        visible = btn.get_active()
        self.cf_token_entry.set_visibility(visible)
        btn.set_label("Hide" if visible else "Show")

    def _on_save_cf_tunnel(self, *_args: Any) -> None:
        raw_tok = self.cf_token_entry.get_text()
        clean_tok = normalize_tunnel_token(raw_tok)
        if not clean_tok:
            existing = str(
                ((self.config.data.get("remote") or {}).get("cloudflare_tunnel") or {}).get("tunnel_token") or ""
            ).strip()
            if not existing:
                try:
                    existing = self.config.env_store.get("cloudflare_tunnel_token")
                except Exception:
                    existing = ""
            clean_tok = existing
        pub_url = self.cf_public_url_entry.get_text().strip().rstrip("/")
        if pub_url and not (pub_url.startswith("https://") or pub_url.startswith("http://")):
            pub_url = "https://" + pub_url

        rem = self.config.data.setdefault("remote", {})
        cf = rem.setdefault("cloudflare_tunnel", {})
        cf["tunnel_token"] = clean_tok
        cf["public_url"] = pub_url
        if clean_tok:
            cf["enabled"] = True
            cf["mode"] = "named"
        else:
            cf["enabled"] = False
            cf["mode"] = "quick"
        self._persist_config_now()

        if clean_tok and not self.config.secret_is_stored("cloudflare_tunnel_token", clean_tok):
            self.cf_save_btn.set_label("Not saved")
            self.cf_feedback_lbl.set_text(
                "The tunnel token was not stored. It will be gone after restart."
            )
            GLib.timeout_add(2400, lambda: (self.cf_save_btn.set_label("Save Tunnel Settings"), False)[1])
            return

        self.cf_feedback_lbl.set_text("")
        self.cf_save_btn.set_label("Saved!")
        GLib.timeout_add(1600, lambda: (self.cf_save_btn.set_label("Save Tunnel Settings"), False)[1])

    def _on_clear_cf_tunnel(self, *_args: Any) -> None:
        rem = self.config.data.setdefault("remote", {})
        cf = rem.setdefault("cloudflare_tunnel", {})
        self.config.note_secret_cleared("cloudflare_tunnel_token")
        cf["tunnel_token"] = ""
        cf["public_url"] = ""
        cf["enabled"] = False
        cf["mode"] = "quick"
        self._persist_config_now()
        stored = self.config.stored_text("cloudflare_tunnel_token")
        if stored is None or stored:
            self.cf_feedback_lbl.set_text(
                "The tunnel token was not cleared from the encrypted store."
            )
        else:
            self.cf_feedback_lbl.set_text("")

    def _note_url_save_result(self) -> None:
        if self.config.urls_stored() or self.config.service_urls_survive_restart():
            self.status_lbl.set_markup(
                f"<span size='small' foreground='{ui.TEXT_MUTED}'>Changes save automatically</span>"
            )
            return
        self.status_lbl.set_markup(
            "<span size='small'>A service URL was not stored and will not be kept after restart.</span>"
        )

    def _on_copy_tunnel_origin(self, btn: Gtk.Button) -> None:
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text("http://localhost:8766", -1)
        btn.set_label("Copied!")
        GLib.timeout_add(1600, lambda: (btn.set_label("Copy"), False)[1])

    def _on_install_cloudflared(self, btn: Gtk.Button) -> None:
        if self._installing_cf:
            return
        self._installing_cf = True
        btn.set_sensitive(False)
        btn.set_label("Installing…")
        self.cf_bin_lbl.set_text("Downloading cloudflared…")

        def _worker() -> None:
            ok, msg = install_cloudflared()

            def _done() -> bool:
                self._installing_cf = False
                btn.set_sensitive(True)
                btn.set_label("Install cloudflared")
                if ok:
                    self._refresh_cf_binary_status()
                else:
                    self.cf_bin_lbl.set_text(msg)
                return False

            GLib.idle_add(_done)

        threading.Thread(target=_worker, daemon=True, name="tchiko-settings-cf-install").start()

    @staticmethod
    def _with_value(scale: Gtk.Scale, value_lbl: Gtk.Label) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        box.pack_start(scale, True, True, 0)
        box.pack_start(value_lbl, False, False, 0)
        return box

    # ── Config sync ──────────────────────────────────────────────────────────
    def sync_live_switch(self) -> None:
        """Mirror a tray/chat/ghost toggle without initiating another save."""
        self._updating_ui = True
        try:
            self.voice_enabled_switch.set_active(want_live_runtime(self.config.data))
        finally:
            self._updating_ui = False

    def _sync_from_config(self, data: Dict[str, Any]) -> None:
        if threading.current_thread() is not threading.main_thread():
            GLib.idle_add(self._sync_from_config, data)
            return
        self._updating_ui = True
        try:
            perms = data.get("permissions", {})
            all_ok = bool(perms.get("approve_all_system_permissions", False))
            self.master_switch.set_active(all_ok)
            hero_ctx = self.hero.get_style_context()
            hero_ctx.remove_class("tchiko-hero-ok")
            hero_ctx.remove_class("tchiko-hero-review")
            hero_ctx.add_class("tchiko-hero-ok" if all_ok else "tchiko-hero-review")
            if all_ok:
                self.hero_title.set_text("Full access is on")
                self.hero_desc.set_text(
                    "Tchiko runs commands, edits files and manages services on its own, without asking."
                )
            else:
                self.hero_title.set_text("Supervised mode")
                self.hero_desc.set_text(
                    "Tchiko is limited to the capabilities below and follows the execution policy. "
                    "Turn this on to grant everything at once."
                )

            agent_cfg = data.get("agent", {})
            self.model_combo.set_active_id(agent_cfg.get("model", "gemini-2.5-pro"))
            self.local_backend_combo.set_active_id(str(agent_cfg.get("local_backend", "auto")))
            saved_vllm_url = str(agent_cfg.get("vllm_base_url", "http://127.0.0.1:8001"))
            if self.vllm_url_entry.get_text() != saved_vllm_url:
                self.vllm_url_entry.set_text(saved_vllm_url)
            saved_vllm_model = str(agent_cfg.get("vllm_model", ""))
            if self.vllm_model_entry.get_text() != saved_vllm_model:
                self.vllm_model_entry.set_text(saved_vllm_model)
            learn_cfg = data.get("learning", {})
            self.ask_ambiguous_switch.set_active(bool(learn_cfg.get("ask_before_ambiguous", True)))
            self.auto_learn_switch.set_active(bool(learn_cfg.get("auto_learn_experiences", True)))
            self.auto_promote_switch.set_active(bool(learn_cfg.get("auto_promote_verified", True)))
            self.auto_rollback_switch.set_active(bool(learn_cfg.get("auto_rollback_on_failure", False)))
            self.brain_auto_switch.set_active(bool(learn_cfg.get("brain_auto_consolidate", True)))
            self.brain_interval_combo.set_active_id(str(learn_cfg.get("brain_consolidate_interval_min", 15)))
            self.brain_inject_switch.set_active(bool(learn_cfg.get("brain_inject_adaptation", True)))

            self.policy_combo.set_active_id(perms.get("tool_execution_policy", "always-proceed"))
            self.file_access_combo.set_active_id(perms.get("non_workspace_file_access", "allow"))
            self.net_access_combo.set_active_id(perms.get("internet_access_policy", "allow"))
            self.sandbox_switch.set_active(bool(perms.get("terminal_sandbox", False)))

            caps = perms.get("capabilities", {})
            for key, sw in self._cap_switches.items():
                sw.set_active(bool(caps.get(key, True)))

            ghost_cfg = data.get("ghost_widget", {})
            coat = ghost_cfg.get("theme", "phantom_cyan")
            if coat in self._coat_buttons:
                self._coat_buttons[coat].set_active(True)
            self.size_scale.set_value(float(ghost_cfg.get("size", 140)))
            self.opacity_scale.set_value(float(ghost_cfg.get("opacity", 0.96)))
            self.speed_scale.set_value(float(ghost_cfg.get("animation_speed", 1.0)))
            self.always_top_switch.set_active(bool(ghost_cfg.get("always_on_top", True)))
            self.bubble_switch.set_active(bool(ghost_cfg.get("show_speech_bubble", True)))
            self.auto_hide_switch.set_active(bool(ghost_cfg.get("auto_hide_edge", True)))
            self.auto_hide_delay_scale.set_value(float(ghost_cfg.get("auto_hide_delay", 15)))
            self.auto_hide_delay_scale.set_sensitive(bool(ghost_cfg.get("auto_hide_edge", True)))
            voice_cfg = data.get("voice", {})
            self.voice_enabled_switch.set_active(want_live_runtime(data))
            self.voice_backend_combo.set_active_id(str(voice_cfg.get("backend", "auto")))
            live_cfg = data.get("live_mode", {})
            command_path = str(live_cfg.get("command_path") or "current")
            if command_path not in ("current", "noca"):
                command_path = "current"
            self.live_command_path_combo.set_active_id(command_path)
            speech_path = str(voice_cfg.get("speech_path") or "local")
            if speech_path not in ("local", "gemini"):
                speech_path = "local"
            self.speech_path_combo.set_active_id(speech_path)
            for entry, key in (
                (self.gemini_live_duplex_entry, "gemini_live_duplex_model"),
                (self.gemini_live_entry, "gemini_live_model"),
                (self.gemini_tts_entry, "gemini_tts_model"),
            ):
                val = str(voice_cfg.get(key) or "")
                if entry.get_text() != val:
                    entry.set_text(val)
            saved_vtts = str(voice_cfg.get("vllm_tts_base_url", ""))
            if self.vllm_tts_url_entry.get_text() != saved_vtts:
                self.vllm_tts_url_entry.set_text(saved_vtts)
            self.voice_model_combo.set_active_id(str(voice_cfg.get("model", "ibm-granite/granite-speech-5.0-470m-turboctc")))
            self.voice_preset_combo.set_active_id(str(voice_cfg.get("voice", "female-american-english")))
            saved_input_dev = str(voice_cfg.get("input_device") or "").strip()
            if saved_input_dev and self.voice_input_device_combo.set_active_id(saved_input_dev) is False:
                self.voice_input_device_combo.append(saved_input_dev, saved_input_dev)
            self.voice_input_device_combo.set_active_id(saved_input_dev)
            silent_actions = bool(live_cfg.get("silent_actions", True))
            self.live_silent_actions_switch.set_active(silent_actions)
            self.voice_ack_switch.set_active(bool(voice_cfg.get("speak_acknowledgements", False)))
            self.voice_ack_switch.set_sensitive(not silent_actions)
            self.voice_wake_switch.set_active(bool(voice_cfg.get("wake_word_only", False)))
            self.voice_barge_switch.set_active(bool(voice_cfg.get("barge_in", True)))
            self.voice_progress_switch.set_active(bool(voice_cfg.get("speak_progress", False)))
            self.voice_progress_switch.set_sensitive(not silent_actions)
            self.voice_done_switch.set_active(bool(voice_cfg.get("speak_completions", False)))
            self.voice_done_switch.set_sensitive(not silent_actions)
            dc_cfg = data.get("desktop_control", {})
            self.vision_model_combo.set_active_id(str(dc_cfg.get("vision_model", "LiquidAI/LFM2.5-VL-3B")))
            self.gemini_fallback_combo.set_active_id(
                str(dc_cfg.get("gemini_vision_fallback") or "gemini-flash-lite-latest")
            )
            self.desktop_backend_combo.set_active_id(str(dc_cfg.get("backend", "auto")))
            self.desktop_mcp_url_entry.set_text(str(dc_cfg.get("mcp_server_url", "")))
            self.desktop_atspi_invoke_switch.set_active(bool(dc_cfg.get("use_atspi_invoke", False)))
            self.desktop_red_cursor_switch.set_active(bool(dc_cfg.get("show_virtual_cursor", False)))
            self.vision_steps_scale.set_value(float(dc_cfg.get("max_steps", 10)))

            cf_cfg = (data.get("remote") or {}).get("cloudflare_tunnel") or {}
            # ConfigManager already overlays stored secrets on load/save.
            # Do not open SQLite again from a GTK config callback.
            saved_tok = str(cf_cfg.get("tunnel_token") or "").strip()
            saved_pub = str(cf_cfg.get("public_url") or "").strip()
            # Never copy a stored token back into the entry.
            if not self.cf_token_entry.get_text():
                self.cf_token_entry.set_placeholder_text(
                    "Token is set" if saved_tok else "Paste tunnel token (eyJ…) or cloudflared command"
                )
            if self.cf_public_url_entry.get_text() != saved_pub:
                self.cf_public_url_entry.set_text(saved_pub)
            self._sync_env_link_pills(data)
            cf_ctx = self.cf_hero.get_style_context()
            cf_ctx.remove_class("tchiko-hero-ok")
            cf_ctx.remove_class("tchiko-hero-review")
            cf_ctx.add_class("tchiko-hero-ok" if saved_tok else "tchiko-hero-review")
            if saved_tok:
                self.cf_hero_title.set_text("Cloudflare Tunnel token configured")
                self.cf_hero_desc.set_text(
                    "Tchiko RC will automatically use your Cloudflare Tunnel"
                    + (f" ({saved_pub})." if saved_pub else ". Set a Public URL below for custom-domain QR codes.")
                )
            else:
                self.cf_hero_title.set_text("Local network mode (LAN link)")
                self.cf_hero_desc.set_text(
                    "No Cloudflare Tunnel token is set. Tchiko RC will use your local network address until you paste a token below."
                )
            self._update_value_labels()
        finally:
            self._updating_ui = False

    def _capture_widget_state(self, widget: Any) -> Optional[Tuple[str, Any]]:
        """Preserve in-flight edits when merging newer settings.json from disk."""
        if isinstance(widget, Gtk.Entry):
            return (
                "entry",
                widget,
                (widget.get_text(), int(widget.get_position()), _entry_selection(widget.get_selection_bounds())),
            )
        if isinstance(widget, Gtk.Scale):
            return ("scale", widget, widget.get_value())
        if isinstance(widget, Gtk.Switch):
            return ("switch", widget, widget.get_active())
        if isinstance(widget, Gtk.ComboBoxText):
            return ("combo", widget, widget.get_active_id())
        if isinstance(widget, Gtk.RadioButton) and widget in self._coat_buttons.values():
            active_coat = next((key for key, btn in self._coat_buttons.items() if btn.get_active()), None)
            return ("coat", widget, active_coat)
        return None

    def _restore_widget_state(self, captured: Tuple[str, Any]) -> None:
        kind, widget, value = captured
        self._updating_ui = True
        try:
            if kind == "entry":
                text, pos, sel = value
                widget.set_text(str(text))
                caret = int(pos)
                if sel is not None:
                    start, end = int(sel[0]), int(sel[1])
                    if start != end:
                        # select_region(anchor, caret) keeps a backward selection's caret.
                        anchor = end if caret == start else start
                        widget.select_region(anchor, caret if caret in (start, end) else end)
                    else:
                        widget.set_position(caret)
                else:
                    widget.set_position(caret)
            elif kind == "scale":
                widget.set_value(float(value))
            elif kind == "switch":
                widget.set_active(bool(value))
            elif kind == "combo":
                if value is not None:
                    widget.set_active_id(str(value))
            elif kind == "coat" and value in self._coat_buttons:
                self._coat_buttons[str(value)].set_active(True)
        finally:
            self._updating_ui = False

    def _update_value_labels(self) -> None:
        self.size_value_lbl.set_text(f"{int(self.size_scale.get_value())} px")
        self.opacity_value_lbl.set_text(f"{int(round(self.opacity_scale.get_value() * 100))}%")
        self.speed_value_lbl.set_text(f"{self.speed_scale.get_value():.1f}×")
        self.auto_hide_delay_lbl.set_text(f"{int(self.auto_hide_delay_scale.get_value())} s")
        self.vision_steps_lbl.set_text(f"{int(self.vision_steps_scale.get_value())}")

    def _on_reset_position(self, *_args: Any) -> None:
        screen = self.get_screen()
        sw = screen.get_width() if screen is not None and screen.get_width() > 300 else 1440
        sh = screen.get_height() if screen is not None and screen.get_height() > 300 else 900
        size = int(self.size_scale.get_value()) + 36
        ghost_cfg = self.config.data.setdefault("ghost_widget", {})
        ghost_cfg["position_x"] = max(24, sw - size - 36)
        ghost_cfg["position_y"] = max(48, sh - size - 64)
        self._persist_config_now()

    def _on_master_switch_toggled(self, switch: Gtk.Switch, _gparam: Any) -> None:
        if self._updating_ui:
            return
        self._cancel_config_save()
        self.config.set_all_permissions(switch.get_active())
        self._note_url_save_result()

    def _on_field_changed(self, widget: Any, *_args: Any) -> None:
        if self._updating_ui:
            return
        if isinstance(widget, Gtk.RadioButton) and not widget.get_active():
            return
        preserved: Optional[Tuple[str, Any]] = None
        if self.config.merge_disk_if_externally_modified():
            preserved = self._capture_widget_state(widget)
            self._sync_from_config(self.config.data)
            if preserved is not None:
                self._restore_widget_state(preserved)
        self._update_value_labels()
        perms = self.config.data.setdefault("permissions", {})
        perms["tool_execution_policy"] = self.policy_combo.get_active_id() or "always-proceed"
        perms["non_workspace_file_access"] = self.file_access_combo.get_active_id() or "allow"
        perms["internet_access_policy"] = self.net_access_combo.get_active_id() or "allow"
        perms["terminal_sandbox"] = self.sandbox_switch.get_active()

        caps = perms.setdefault("capabilities", {})
        for key, sw in self._cap_switches.items():
            caps[key] = sw.get_active()

        # Full access means every capability on, no review step, no sandbox, and full file/net access.
        perms["approve_all_system_permissions"] = (
            all(caps.values())
            and perms["tool_execution_policy"] == "always-proceed"
            and perms["non_workspace_file_access"] == "allow"
            and perms["internet_access_policy"] == "allow"
            and not perms["terminal_sandbox"]
        )

        agent_cfg = self.config.data.setdefault("agent", {})
        agent_cfg["model"] = self.model_combo.get_active_id() or "gemini-2.5-pro"
        agent_cfg["local_backend"] = self.local_backend_combo.get_active_id() or "auto"
        agent_cfg["vllm_base_url"] = self.vllm_url_entry.get_text().strip() or "http://127.0.0.1:8001"
        agent_cfg["vllm_model"] = self.vllm_model_entry.get_text().strip()

        learn_cfg = self.config.data.setdefault("learning", {})
        learn_cfg["ask_before_ambiguous"] = self.ask_ambiguous_switch.get_active()
        learn_cfg["auto_learn_experiences"] = self.auto_learn_switch.get_active()
        learn_cfg["auto_promote_verified"] = self.auto_promote_switch.get_active()
        learn_cfg["auto_rollback_on_failure"] = self.auto_rollback_switch.get_active()
        learn_cfg["brain_auto_consolidate"] = self.brain_auto_switch.get_active()
        try:
            learn_cfg["brain_consolidate_interval_min"] = int(self.brain_interval_combo.get_active_id() or "15")
        except ValueError:
            learn_cfg["brain_consolidate_interval_min"] = 15
        learn_cfg["brain_inject_adaptation"] = self.brain_inject_switch.get_active()

        ghost_cfg = self.config.data.setdefault("ghost_widget", {})
        ghost_cfg["theme"] = next(
            (key for key, btn in self._coat_buttons.items() if btn.get_active()), "phantom_cyan"
        )
        ghost_cfg["size"] = int(self.size_scale.get_value())
        ghost_cfg["opacity"] = round(float(self.opacity_scale.get_value()), 2)
        ghost_cfg["animation_speed"] = round(float(self.speed_scale.get_value()), 1)
        ghost_cfg["always_on_top"] = self.always_top_switch.get_active()
        ghost_cfg["show_speech_bubble"] = self.bubble_switch.get_active()
        ghost_cfg["auto_hide_edge"] = self.auto_hide_switch.get_active()
        ghost_cfg["auto_hide_delay"] = int(self.auto_hide_delay_scale.get_value())
        self.auto_hide_delay_scale.set_sensitive(ghost_cfg["auto_hide_edge"])

        apply_voice_enabled(self.config.data, self.voice_enabled_switch.get_active())
        voice_cfg = self.config.data.setdefault("voice", {})
        voice_cfg["backend"] = self.voice_backend_combo.get_active_id() or "auto"
        live_cfg = self.config.data.setdefault("live_mode", {})
        command_path = self.live_command_path_combo.get_active_id() or "current"
        live_cfg["command_path"] = command_path if command_path in ("current", "noca") else "current"
        silent_actions = self.live_silent_actions_switch.get_active()
        live_cfg["silent_actions"] = silent_actions
        self.voice_ack_switch.set_sensitive(not silent_actions)
        self.voice_progress_switch.set_sensitive(not silent_actions)
        self.voice_done_switch.set_sensitive(not silent_actions)
        speech_path = self.speech_path_combo.get_active_id() or "local"
        voice_cfg["speech_path"] = speech_path if speech_path in ("local", "gemini") else "local"
        voice_cfg["gemini_live_duplex_model"] = self.gemini_live_duplex_entry.get_text().strip()
        voice_cfg["gemini_live_model"] = self.gemini_live_entry.get_text().strip()
        voice_cfg["gemini_tts_model"] = self.gemini_tts_entry.get_text().strip()
        voice_cfg["vllm_tts_base_url"] = self.vllm_tts_url_entry.get_text().strip()
        voice_cfg["vllm_tts_url"] = voice_cfg["vllm_tts_base_url"]
        voice_cfg["model"] = self.voice_model_combo.get_active_id() or "ibm-granite/granite-speech-5.0-470m-turboctc"
        voice_cfg["stt_model"] = voice_cfg["model"]
        voice_cfg["voice"] = self.voice_preset_combo.get_active_id() or "female-american-english"
        voice_cfg["input_device"] = self.voice_input_device_combo.get_active_id() or ""
        voice_cfg["speak_acknowledgements"] = self.voice_ack_switch.get_active()
        voice_cfg["wake_word_only"] = self.voice_wake_switch.get_active()
        voice_cfg["barge_in"] = self.voice_barge_switch.get_active()
        voice_cfg["speak_progress"] = self.voice_progress_switch.get_active()
        voice_cfg["speak_completions"] = self.voice_done_switch.get_active()

        dc_cfg = self.config.data.setdefault("desktop_control", {})
        picked_vlm = self.vision_model_combo.get_active_id() or ""
        if picked_vlm:
            dc_cfg["vision_model"] = picked_vlm
            if picked_vlm in getattr(self, "_last_vlm_server_models", set()):
                dc_cfg["vllm_vision_model"] = picked_vlm
        elif not dc_cfg.get("vision_model"):
            dc_cfg["vision_model"] = "gemma4:e4b"
        dc_cfg["gemini_vision_fallback"] = (
            self.gemini_fallback_combo.get_active_id() or "gemini-flash-lite-latest"
        )
        dc_cfg["backend"] = self.desktop_backend_combo.get_active_id() or "auto"
        dc_cfg["mcp_server_url"] = self.desktop_mcp_url_entry.get_text().strip()
        dc_cfg["use_atspi_invoke"] = self.desktop_atspi_invoke_switch.get_active()
        dc_cfg["show_virtual_cursor"] = self.desktop_red_cursor_switch.get_active()
        dc_cfg["max_steps"] = int(self.vision_steps_scale.get_value())

        if isinstance(widget, Gtk.Scale) or isinstance(widget, Gtk.Entry):
            self._schedule_config_save()
        else:
            self._persist_config_now()
