#!/usr/bin/env python3
"""Tchiko Assistant — Main Application Entry Point.

Launches the Floating SVG Companion on Ubuntu Linux with:
- Fast inline quick-input bar below the Tchiko SVG + talking response bubble above Tchiko
- Full Antigravity 2.0-styled Chat & System Studio window (`💬`)
- Tchiko Settings & Linux System Permissions window (`⚙️`)
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
from typing import Any, Optional

# Ensure XWayland/X11 backend is preferred on Ubuntu GNOME Wayland so that
# frameless window positioning (`move(x, y)`) and `set_keep_above(True)` work reliably.
os.environ.setdefault("GDK_BACKEND", "x11,wayland")
os.environ.setdefault("DISPLAY", ":0")

from tchiko.agent_engine import TchikoAgentEngine
from tchiko.config_manager import CONFIG_PATH, ConfigManager, PROJECT_ROOT, supervised_permissions_template
from tchiko.system_tools import LinuxSystemToolkit

_log = logging.getLogger("tchiko.main")

# Documented maintainer self-test stages (AC-002); stage labels are printed in run_self_test().
SELF_TEST_STAGES: tuple[str, ...] = (
    "ConfigManager supervised policy & validate-config",
    "LinuxSystemToolkit read-only shell smoke",
    "TchikoAgentEngine bootstrap",
    "SvgGhostRenderer Cairo/SVG/GdkPixbuf pipeline",
    "Experience catalog (VERIFIED-only enablement + tool smoke)",
)


def _assert_tracked_supervised_policy(cfg: ConfigManager) -> None:
    """When using repo `config/settings.json`, enforce supervised RBAC template (S02)."""
    try:
        if cfg.config_path.resolve() != CONFIG_PATH.resolve():
            return
    except OSError:
        return
    perms = cfg.data.get("permissions", {})
    template = supervised_permissions_template()
    for key in (
        "approve_all_system_permissions",
        "tool_execution_policy",
        "terminal_sandbox",
        "non_workspace_file_access",
        "internet_access_policy",
        "artifact_review_mode",
    ):
        if perms.get(key) != template.get(key):
            raise AssertionError(
                f"Tracked config/settings.json permissions.{key}={perms.get(key)!r} "
                f"expected supervised {template.get(key)!r}"
            )
    if "*" in perms.get("command_allowlist", []):
        raise AssertionError("Tracked settings must not use command_allowlist wildcard '*'")


def run_self_test() -> int:
    """Verify ConfigManager, toolkit, engine, renderer, and experience catalog (see SELF_TEST_STAGES)."""
    from tchiko.experiences import ExperienceRegistry
    from tchiko.svg_ghost_renderer import SvgGhostRenderer

    total = len(SELF_TEST_STAGES)

    print(f"🔍 [1/{total}] Testing ConfigManager & Permission Policies...")
    cfg = ConfigManager()
    validate_errors = cfg.validate_config()
    assert not validate_errors, validate_errors
    _assert_tracked_supervised_policy(cfg)
    assert cfg.requires_manual_review("touch /tmp/tchiko-selftest-marker")
    allowed, reason = cfg.is_command_allowed("echo 'Tchiko Linux Execution OK'")
    assert allowed is True, reason
    print(
        f"    ✓ Supervised policy active (approve_all={cfg.is_all_permissions_approved()}); "
        f"read-only echo allowed ({reason})"
    )

    print(f"🔍 [2/{total}] Testing LinuxSystemToolkit on Ubuntu...")
    toolkit = LinuxSystemToolkit(cfg)
    telemetry = toolkit.get_system_telemetry()
    print(
        f"    ✓ Host: {telemetry['hostname']} | OS: {telemetry['distro']} | "
        f"RAM: {telemetry['ram_used_gb']}/{telemetry['ram_total_gb']} GB"
    )
    cmd_res = toolkit.run_shell_command(
        "echo 'Tchiko Linux Execution OK'",
        bypass_check=False,
    )
    assert cmd_res.ok is True and "Tchiko Linux Execution OK" in cmd_res.output
    print(f"    ✓ Shell command execution verified ({cmd_res.duration_ms}ms)")

    print(f"🔍 [3/{total}] Testing TchikoAgentEngine...")
    engine = TchikoAgentEngine(cfg, toolkit)
    print(f"    ✓ Engine status: {engine.get_engine_status_label()}")

    print(f"🔍 [4/{total}] Testing SvgGhostRenderer Cairo + SVG + GdkPixbuf pipeline...")
    renderer = SvgGhostRenderer()
    renderer.step(0.5)
    pixbuf = renderer.render_to_pixbuf(220, 220, theme_name="phantom_cyan")
    assert pixbuf is not None and pixbuf.get_width() == 220 and pixbuf.get_height() == 220
    preview_path = PROJECT_ROOT / "assets" / "tchiko_preview.png"
    pixbuf.savev(str(preview_path), "png", [], [])
    assert preview_path.exists() and preview_path.stat().st_size > 1000

    # Export exact desktop assistant SVG files for logo & Netlify landing page
    landing_assets = PROJECT_ROOT / "landing" / "assets"
    landing_assets.mkdir(parents=True, exist_ok=True)
    logo_svg_path = PROJECT_ROOT / "assets" / "tchiko-logo.svg"
    renderer.set_emotion("idle")
    renderer.export_to_svg(str(logo_svg_path), width=360, height=340, theme_name="phantom_cyan")
    renderer.export_to_svg(str(landing_assets / "tchiko-logo.svg"), width=360, height=340, theme_name="phantom_cyan")
    rc_icon_svg = PROJECT_ROOT / "rc" / "assets" / "tchiko-icon.svg"
    rc_icon_tmp = rc_icon_svg.with_name(rc_icon_svg.name + ".tmp")
    rc_icon_tmp.write_bytes(logo_svg_path.read_bytes())
    os.replace(rc_icon_tmp, rc_icon_svg)
    for mood in ("happy", "excited", "roar", "executing", "sleepy", "thinking"):
        r_mood = SvgGhostRenderer()
        r_mood.set_emotion(mood, duration=5.0)
        r_mood.step(0.4)
        for out_dir in (PROJECT_ROOT / "assets", landing_assets):
            r_mood.export_to_svg(
                str(out_dir / f"tchiko-{mood}.svg"),
                width=360,
                height=340,
                theme_name="phantom_cyan",
            )
    print(f"    ✓ Exported exact desktop assistant SVGs to: {logo_svg_path} & {landing_assets}")

    print(f"🔍 [5/{total}] Testing Experience catalog & VERIFIED-only enablement...")
    registry = ExperienceRegistry(config=cfg, seed_starters=False)
    catalog_errors = registry.maintainer_self_check()
    assert not catalog_errors, "Experience catalog self-check failed:\n  - " + "\n  - ".join(catalog_errors)
    enabled = [e.slug for e in registry.list_experiences() if e.enabled]
    print(f"    ✓ {len(enabled)} enabled experience(s): {', '.join(enabled)}")

    print("\n✅ All Tchiko Assistant self-tests passed!")
    return 0


def run_desktop_smoke(timeout_sec: float = 5.0) -> int:
    """Boot GTK companion briefly for CI/Xvfb smoke (AC-004). Exits cleanly without user interaction."""
    if not os.environ.get("DISPLAY"):
        print("❌ Desktop smoke requires DISPLAY (use xvfb-run -a)", file=sys.stderr)
        return 1

    app = TchikoApplication()

    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib

    def _stop() -> bool:
        app.quit()
        return False

    GLib.timeout_add(max(500, int(timeout_sec * 1000)), _stop)
    print(f"🔍 Desktop GTK smoke: starting main loop ({timeout_sec}s bounded)...")
    app.run()
    print("✅ Desktop GTK smoke passed")
    return 0


class TchikoApplication:
    """Coordinates the Floating Tchiko Companion, Quick Input Bubble, Chat Window, Settings, and RC."""

    def __init__(
        self,
        open_chat: bool = False,
        open_settings: bool = False,
        open_remote: bool = False,
        rc_port: int = 8765,
        rc_tunnel: Optional[bool] = None,
        rc_tunnel_token: Optional[str] = None,
        rc_public_url: Optional[str] = None,
    ) -> None:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import GLib, Gtk

        from tchiko.assistant_window import TchikoAssistantWindow
        from tchiko.ghost_widget import FloatingGhostWidget
        from tchiko.live_mode import LiveModeController
        from tchiko.remote.pair_window import TchikoPairWindow
        from tchiko.remote.service import RemoteControlService
        from tchiko.env_window import TchikoEnvironmentWindow
        from tchiko.settings_window import TchikoSettingsWindow
        from tchiko.virtual_cursor import VirtualRedCursor
        from tchiko.voice_engine import TchikoVoiceEngine
        from tchiko.watchdog import SystemWatchdog

        self.Gtk = Gtk
        self.GLib = GLib
        self.GLib.set_prgname("tchiko-assistant")
        self.GLib.set_application_name("Tchiko Assistant")

        self.config = ConfigManager()
        self.toolkit = LinuxSystemToolkit(self.config)
        self.engine = TchikoAgentEngine(self.config, self.toolkit)
        self._live_voice_turn = 0
        self._last_voice_utterance_gen = 0
        self._voice_transcript_lock = __import__("threading").Lock()
        self._early_owner_turn: Optional[int] = None
        self._early_owner_seq = 0
        self._early_owner_gen = 0

        self.remote_service = RemoteControlService(
            config=self.config,
            toolkit=self.toolkit,
            engine=self.engine,
            port=rc_port,
            on_status_change=self._on_remote_status,
            on_remote_mood=self._on_remote_mood,
            tunnel_enabled=rc_tunnel,
            tunnel_token=rc_tunnel_token,
            tunnel_public_url=rc_public_url,
        )
        self.pair_win = TchikoPairWindow(
            self.remote_service,
            on_open_tunnel_settings=self.show_remote_settings,
        )

        self.voice_engine = TchikoVoiceEngine(
            config=self.config,
            on_transcript=self._on_voice_transcript,
        )
        self.live_mode = LiveModeController(
            config=self.config,
            voice_engine=self.voice_engine,
            desktop_agent=self.engine.desktop_agent,
            on_state_change=self._on_live_mode_state,
        )
        self.voice_engine.on_voice_state = self.live_mode.on_voice_state_update
        self.remote_service.attach_live_mode(self.live_mode, self.voice_engine)

        self.env_win = TchikoEnvironmentWindow(self.config)
        self.settings_win = TchikoSettingsWindow(
            self.config,
            on_test_voice=self.test_voice,
            on_open_remote=self.show_remote,
            on_open_environment=self.show_environment,
        )
        self.assistant_win = TchikoAssistantWindow(
            config=self.config,
            toolkit=self.toolkit,
            engine=self.engine,
            on_open_settings=self.show_settings,
            on_ghost_state=self.set_ghost_state,
            on_open_remote=self.show_remote,
            on_toggle_voice=self.toggle_live_mode,
            on_response_done=self._on_agent_response_done,
            on_tool_progress=self._on_agent_tool_progress,
            on_response_token=self._on_agent_response_token,
        )
        self.assistant_win.attach_live_mode(self.live_mode)
        self._active_voice_stream = None
        self._tchiko_response_spoken = False
        self.virtual_cursor = VirtualRedCursor(
            is_enabled=lambda: bool(self.config.data.get("desktop_control", {}).get("show_virtual_cursor", False)),
            color=str(self.config.data.get("desktop_control", {}).get("virtual_cursor_color") or "#ff2d3d"),
        )
        self.engine.desktop_agent.set_cursor_callback(self.virtual_cursor.handle_cursor_event)
        if getattr(self.live_mode, "upgrade", None) is not None:
            def _reticle(_label: str) -> None:
                self.virtual_cursor.handle_cursor_event("reticle", 0.5, 0.5, _label)

            self.live_mode.upgrade._on_reticle = _reticle
            self.live_mode.upgrade.early._on_reticle = _reticle
            self.engine.desktop_agent.live_upgrade = self.live_mode.upgrade
        self.engine.set_tchiko_response_callback(self._on_tchiko_response_ready)
        self.ghost_win = FloatingGhostWidget(
            config=self.config,
            on_toggle_chat=self.toggle_chat,
            on_open_settings=self.show_settings,
            on_quick_command=self.run_inline_prompt,
            on_inline_prompt=self.run_inline_prompt,
            on_quit=self.quit,
            on_open_remote=self.show_remote,
            on_toggle_voice=self.toggle_live_mode,
            on_stop_desktop=self.engine.stop_desktop_control,
            on_open_environment=self.show_environment,
        )
        self.engine.desktop_agent.screen_stream.on_state_change = self._on_live_vision_state
        self.engine.set_desktop_callbacks(
            on_active=self._on_desktop_control_state,
            on_narrate=self._on_desktop_step_narrate,
        )
        self.config.subscribe(self._on_voice_config_sync)

        # Connect live streaming from AssistantWindow -> FloatingGhostWidget's talking bubble!
        self.assistant_win.set_bubble_listener(self.ghost_win.show_speech_bubble)

        # Start proactive background anomaly watchdog
        def _on_watchdog_alert(msg: str) -> None:
            self.GLib.idle_add(self._deliver_watchdog_alert, msg)
            self.remote_service.notify_watchdog_alert(msg)

        self.watchdog = SystemWatchdog(self.toolkit, on_anomaly=_on_watchdog_alert)
        self.watchdog.start()

        # Start the encrypted RC server so previously paired clients reconnect seamlessly.
        try:
            self.remote_service.start()
        except Exception as exc:
            print(f"[Tchiko RC] Warning: failed to auto-start remote server: {exc}", file=sys.stderr)

        # Optional global summon hotkey (Super+Shift+T) via Keybinder3 + AppIndicator3 system tray
        self._setup_global_hotkey()
        self._setup_system_tray()

        self.ghost_win.show_all()
        self.ghost_win.present()
        if self.config.data.get("live_mode", {}).get("enabled", False) or self.config.data.get("voice", {}).get("enabled", False):
            self.live_mode.start()
        if open_chat:
            self.toggle_chat()
        if open_settings:
            self.show_settings()
        if open_remote:
            self.show_remote()

    def _center_window(self, win: object) -> None:
        """Center a GTK window on the monitor workarea where the companion lives."""
        from gi.repository import Gdk

        gx, gy = self.ghost_win.get_position()
        wx, wy, ww, wh = 0, 0, 1920, 1080
        display = Gdk.Display.get_default()
        if display is not None:
            try:
                mon = display.get_monitor_at_point(gx, gy) or display.get_primary_monitor()
                if mon is not None:
                    geo = mon.get_workarea()
                    if geo.width > 200 and geo.height > 200:
                        wx, wy, ww, wh = geo.x, geo.y, geo.width, geo.height
            except Exception:
                pass
        else:
            screen = win.get_screen()
            if screen is not None and screen.get_width() > 200:
                ww, wh = screen.get_width(), screen.get_height()

        alloc = win.get_allocation()
        win_w, win_h = win.get_size()
        if alloc.width > 100:
            win_w, win_h = alloc.width, alloc.height
        elif win_w <= 100 or win_h <= 100:
            win_w, win_h = win.get_default_size()
        win_w = max(320, win_w)
        win_h = max(240, win_h)

        target_x = wx + max(0, (ww - win_w) // 2)
        target_y = wy + max(0, (wh - win_h) // 2)
        win.set_position(self.Gtk.WindowPosition.CENTER)
        win.move(int(target_x), int(target_y))

    def toggle_chat(self) -> None:
        if self.assistant_win.get_visible():
            self.assistant_win.hide()
        else:
            self._center_window(self.assistant_win)
            self.assistant_win.show_all()
            self.assistant_win._sync_live_monitor_visibility()
            self._center_window(self.assistant_win)
            self.assistant_win.present()

    def show_environment(self) -> None:
        self.env_win.refresh()
        self._center_window(self.env_win)
        self.env_win.show_all()
        self._center_window(self.env_win)
        self.env_win.present()

    def show_settings(self) -> None:
        self._center_window(self.settings_win)
        self.settings_win.show_all()
        self._center_window(self.settings_win)
        self.settings_win.present()

    def show_remote_settings(self) -> None:
        self.show_settings()
        self.settings_win.open_page("remote")

    def show_remote(self) -> None:
        self._center_window(self.pair_win)
        self.pair_win.show_all()
        self._center_window(self.pair_win)
        self.pair_win.present()

    def _on_remote_status(self, snapshot: dict) -> None:
        if hasattr(self, "pair_win"):
            self.pair_win.refresh_status(snapshot)
        if hasattr(self, "assistant_win"):
            connected = bool(snapshot.get("connected"))
            device = str(snapshot.get("device_name") or "")
            self.GLib.idle_add(self.assistant_win.set_remote_connected, connected, device)

    def _on_remote_mood(self, mood: str) -> None:
        if hasattr(self, "ghost_win"):
            self.GLib.idle_add(self.set_ghost_state, mood, None)

    def run_inline_prompt(self, prompt: str) -> None:
        """Execute prompt from the quick-input bar below Tchiko and reply in the talking bubble."""
        self.assistant_win.submit_inline_prompt(prompt)

    def set_ghost_state(self, state: str, speech: Optional[str] = None) -> None:
        self.ghost_win.set_agent_state(state, speech)

    def _setup_global_hotkey(self) -> None:
        """Register global Super+Shift+T shortcut via Keybinder3 if installed."""
        try:
            import gi

            gi.require_version("Keybinder", "3.0")
            from gi.repository import Keybinder

            Keybinder.init()
            Keybinder.bind("<Super><Shift>T", lambda _key: self.GLib.idle_add(self._on_global_summon))
        except Exception:
            pass

    def _on_global_summon(self) -> bool:
        if not self.ghost_win.get_visible():
            self.ghost_win.show_all()
        self.ghost_win.present()
        if self.config.data.get("live_mode", {}).get("enabled", False) or self.config.data.get("voice", {}).get("enabled", False):
            self.live_mode.start()
        self.ghost_win.show_quick_input()
        return False

    def _setup_system_tray(self) -> None:
        """Add an AppIndicator3 / AyatanaAppIndicator3 top-panel tray icon if available."""
        self._tray_indicator = None
        indicator_mod = None
        for ns in ("AyatanaAppIndicator3", "AppIndicator3"):
            try:
                import gi

                gi.require_version(ns, "0.1")
                indicator_mod = __import__(f"gi.repository.{ns}", fromlist=[ns])
                break
            except Exception:
                continue
        if indicator_mod is None:
            return
        try:
            icon_png = PROJECT_ROOT / "assets" / "tchiko-assistant.png"
            icon_svg = PROJECT_ROOT / "assets" / "tchiko-logo.svg"
            if icon_png.is_file():
                icon_path = str(icon_png)
            elif icon_svg.is_file():
                icon_path = str(icon_svg)
            else:
                icon_path = "tchiko-assistant"
            ind = indicator_mod.Indicator.new(
                "tchiko-assistant",
                icon_path,
                indicator_mod.IndicatorCategory.APPLICATION_STATUS,
            )
            ind.set_status(indicator_mod.IndicatorStatus.ACTIVE)

            menu = self.Gtk.Menu()

            def _add(label: str, cb: object) -> None:
                item = self.Gtk.MenuItem(label=label)
                item.connect("activate", lambda *_: cb())
                menu.append(item)

            _add("Show / Hide Companion", self._toggle_ghost_visibility)
            _add("Open Chat Window", self.toggle_chat)
            _add("Quick Ask (Super+Shift+T)", self._on_global_summon)
            _add("Toggle Live Mode", self.toggle_live_mode)
            menu.append(self.Gtk.SeparatorMenuItem())

            mode_item = self.Gtk.CheckMenuItem(label="Autonomous Mode (Full Access)")
            mode_item.set_active(self.config.is_all_permissions_approved())
            mode_item.connect("toggled", lambda w: self.config.set_all_permissions(w.get_active()))
            menu.append(mode_item)

            _add("Settings…", self.show_settings)
            _add("Environment…", self.show_environment)
            _add("Remote Control (Tchiko RC)…", self.show_remote)
            menu.append(self.Gtk.SeparatorMenuItem())
            _add("Quit Tchiko", self.quit)
            menu.show_all()
            ind.set_menu(menu)
            self._tray_indicator = ind
        except Exception:
            pass

    def _toggle_ghost_visibility(self) -> None:
        if self.ghost_win.get_visible():
            self.ghost_win.hide()
        else:
            self.ghost_win.show_all()
            self.ghost_win.present()

    def _deliver_watchdog_alert(self, msg: str) -> bool:
        trace = getattr(self.watchdog, "last_trace", "") or msg
        self.ghost_win.show_watchdog_alert(msg, trace)
        return False

    def toggle_live_mode(self) -> None:
        """Activate or deactivate unified Live Mode (Voice + Screen Stream + Desktop Control)."""
        now_active = self.live_mode.toggle()
        if now_active and self.voice_engine.is_active:
            self.voice_engine.speak("Hey! Live mode is active — I'm listening and ready to help.", blocking=False)

    def toggle_voice(self) -> None:
        """Backward-compatible alias for `toggle_live_mode`."""
        self.toggle_live_mode()

    def test_voice(self) -> None:
        """Speak a short preview line using the currently selected voice."""
        self.voice_engine.speak(
            "Hey there! I'm Tchiko, your Linux companion. Ready to help whenever you say the word!",
            blocking=False,
        )

    def _on_agent_tool_progress(self, tool_name: str, tool_args: str) -> None:
        """Give a brief, friendly spoken update whenever Tchiko runs an action/tool."""
        if not self.voice_engine.is_active:
            return
        if not bool(self.config.data.get("voice", {}).get("speak_progress", True)):
            return
        self.voice_engine.narrate_action(tool_name, tool_args)

    def _on_live_vision_state(self, active: bool, detail: str) -> None:
        self.live_mode.on_vision_state_update(active, detail)
        if hasattr(self, "ghost_win"):
            self.ghost_win.set_live_vision_active(active, detail)

    def _on_desktop_control_state(self, active: bool, label: str) -> None:
        self.live_mode.on_desktop_control_update(active, label)
        if hasattr(self, "assistant_win"):
            self.assistant_win.record_live_log("DESKTOP", label or ("Controlling desktop" if active else "Desktop control idle"))
        if hasattr(self, "ghost_win"):
            self.ghost_win.set_desktop_control_active(active, label)

    def _on_desktop_step_narrate(self, narration: str) -> None:
        """Show and speak each live visual desktop control step."""
        if hasattr(self, "assistant_win"):
            self.assistant_win.record_live_log("DESKTOP", narration)
        self.ghost_win.show_speech_bubble(f"🖱️ {narration}", is_markup=False, auto_hide_sec=10)
        if hasattr(self, "remote_service"):
            self.remote_service.notify_live_narration(narration)
        if self.voice_engine.is_active and bool(self.config.data.get("voice", {}).get("speak_progress", True)):
            self.voice_engine.speak(narration, blocking=False)

    def _on_voice_config_sync(self, new_data: dict) -> None:
        from tchiko.live_config import want_live_runtime

        want = want_live_runtime(new_data)
        if want and not self.live_mode.is_active:
            self.live_mode.start()
        elif not want and self.live_mode.is_active:
            self.live_mode.stop()

    def _on_live_mode_state(self, state: str, detail: str) -> None:
        if hasattr(self, "ghost_win"):
            self.ghost_win.set_voice_state(state, detail)
        if hasattr(self, "assistant_win"):
            self.GLib.idle_add(self.assistant_win.set_voice_active, state not in ("off", ""))

    def _voice_transcript_is_stale(self, utterance_gen: Optional[int]) -> bool:
        """True when a newer transcript has already been accepted.

        Speech onset advances the upgrade generation before the previous final
        transcript arrives. That onset alone must not drop the finished command,
        including a buffered command whose later speech burst produced no text.
        """
        if utterance_gen is None:
            return False
        gen = int(utterance_gen)
        if gen <= 0:
            return False
        last = int(getattr(self, "_last_voice_utterance_gen", 0) or 0)
        return bool(last and gen <= last)

    def _voice_transcript_guard(self) -> Any:
        """Serialize transcript acceptance so an older callback cannot overwrite a newer turn."""
        import threading

        lock = getattr(self, "_voice_transcript_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._voice_transcript_lock = lock
        return lock

    def _voice_session_is_current(self, session: Optional[int]) -> bool:
        """True when ``session`` is absent or still the active Live Mode session."""
        if session is None:
            return True
        engine = getattr(self, "voice_engine", None)
        current = getattr(engine, "_live_session", None) if engine is not None else None
        if current is None:
            return True
        return int(session) == int(current)

    def _on_voice_transcript(
        self,
        transcript: str,
        utterance_gen: Optional[int] = None,
        session: Optional[int] = None,
    ) -> None:
        """Handle a live spoken command with <1ms voice-control shortcuts and live token-to-speech streaming."""
        with self._voice_transcript_guard():
            # Hold the session lock across routing. Invalidation waits until an
            # accepted turn finishes, and a turn that lost the race is dropped.
            engine = getattr(self, "voice_engine", None)
            session_lock = getattr(engine, "_live_session_lock", None)
            if session_lock is not None:
                with session_lock:
                    if not self._voice_session_is_current(session):
                        return
                    self._route_voice_transcript(transcript, utterance_gen)
                return
            if not self._voice_session_is_current(session):
                return
            self._route_voice_transcript(transcript, utterance_gen)

    def _route_voice_transcript(self, transcript: str, utterance_gen: Optional[int] = None) -> None:
        """Accept one transcript and start its live routing. Caller holds the transcript lock."""
        import threading
        from tchiko.voice_engine import detect_instant_voice_control

        if self._voice_transcript_is_stale(utterance_gen):
            return
        if utterance_gen is not None and int(utterance_gen) > 0:
            self._last_voice_utterance_gen = int(utterance_gen)

        if hasattr(self, "assistant_win"):
            self.assistant_win.record_live_log("STT", transcript)

        # 1. Instant zero-latency voice controls ("stop talking", "stop desktop control", "repeat that")
        ctrl = detect_instant_voice_control(transcript)
        if ctrl == "mute_speech":
            if self._active_voice_stream is not None:
                self._active_voice_stream.cancel()
                self._active_voice_stream = None
            self.voice_engine.stop_speaking()
            return
        if ctrl == "stop_desktop":
            self._bump_live_voice_turn()
            self.engine.stop_desktop_control()
            self.voice_engine.speak("Stopped.", blocking=False, interrupt=True)
            return
        if ctrl == "repeat_last":
            last = self.voice_engine.last_spoken_text
            self.voice_engine.speak(last or "I haven't said anything yet.", blocking=False, interrupt=True)
            return

        upgrade = getattr(self.live_mode, "upgrade", None)
        if upgrade is not None:
            corrected = upgrade.observe_correction(transcript)
            if corrected:
                self._bump_live_voice_turn()
                self.engine.stop_desktop_control()
                self.voice_engine.speak("Okay, I'll undo that.", blocking=False, interrupt=True)
                return
            resolved = upgrade.confirm.resolve(transcript)
            if resolved == "deny":
                self.voice_engine.speak("Cancelled.", blocking=False, interrupt=True)
                return
            if resolved == "confirm":
                pending = upgrade.confirm.take_confirmed()
                if pending:
                    self.engine.desktop_agent.confirm_destructive()
                    transcript = pending
            gate = upgrade.check_guard(transcript)
            if gate == "confirm":
                prompt = upgrade.confirm.request(transcript)
                self.voice_engine.speak(prompt, blocking=False, interrupt=True)
                return
            if gate == "abort":
                self.voice_engine.speak("Stopped.", blocking=False, interrupt=True)
                return
            turn_gen = int(utterance_gen or 0)
            upgrade.on_final_turn(turn_gen)
            upgrade.flash_reticle(transcript[:40] or "target")
            try:
                upgrade.speech_timer.mark_classify()
            except Exception:
                _log.debug("speech-to-action classify mark failed", exc_info=True)

        # Stop any previous speech/stream
        if self._active_voice_stream is not None:
            self._active_voice_stream.cancel()
            self._active_voice_stream = None
        self.voice_engine.stop_speaking()

        from tchiko.voice_engine import matched_live_desktop_command

        turn_id = self._bump_live_voice_turn()
        turn_gen = int(utterance_gen or 0)
        if self.live_mode.is_active and matched_live_desktop_command(transcript):
            upgrade_rt = getattr(self.live_mode, "upgrade", None)
            self._claim_early_owner(turn_id, upgrade_rt, turn_gen)
            if upgrade_rt is not None:
                try:
                    if upgrade_rt.early.covers(transcript):
                        cancel_seq = self.engine.desktop_agent._cancel_seq
                        threading.Thread(
                            target=self._settle_covered_early_start,
                            args=(transcript, upgrade_rt, cancel_seq, True, turn_id, turn_gen),
                            daemon=True,
                            name="tchiko-live-early",
                        ).start()
                        return
                except Exception:
                    _log.debug("early-start covers check before matched desktop failed", exc_info=True)
            cancel_seq = self.engine.desktop_agent._cancel_seq
            threading.Thread(
                target=self._run_matched_live_desktop,
                args=(transcript, cancel_seq, turn_id, turn_gen),
                daemon=True,
                name="tchiko-live-matched",
            ).start()
            return

        def _route_and_execute() -> None:
            if not self._live_turn_is_current(turn_id):
                return
            voice_cfg = self.config.data.get("voice", {})
            speak_ack = bool(voice_cfg.get("speak_acknowledgements", True))
            speak_done = bool(voice_cfg.get("speak_completions", True))
            history = self.engine.memory.get("history", [])

            # 2. Understand meaning: is this casual talk (answer locally in ~90ms) or a real task for Gemini?
            intent = self.voice_engine.classify_voice_turn(transcript, history=history)
            if not self._live_turn_is_current(turn_id):
                return
            if intent == "talk":
                stream = (
                    self.voice_engine.start_stream_session()
                    if (speak_done and bool(voice_cfg.get("stream_tts", True)))
                    else None
                )
                self._active_voice_stream = stream
                tokens: list[str] = []

                def _on_talk_tok(tok: str) -> None:
                    tokens.append(tok)
                    if stream is not None:
                        stream.feed(tok)

                reply = self.voice_engine.stream_casual_reply(transcript, on_token=_on_talk_tok, history=history, timeout=3.0)
                if not reply:
                    reply = "I'm right here! Let me know if you want me to do something on your system."
                    if stream is not None:
                        stream.feed(reply)
                spoke_live = stream.finish() if stream is not None else False
                if self._active_voice_stream is stream:
                    self._active_voice_stream = None
                if speak_done and not spoke_live:
                    self.voice_engine.speak(reply, blocking=False)
                self.ghost_win.show_speech_bubble(
                    f"🎙 *\"{transcript}\"*\n\n{reply}", is_markup=False, auto_hide_sec=8
                )
                self.engine.record_turn("user", transcript)
                self.engine.record_turn("assistant", reply)
                return

            # 3. Actionable task -> hand off ONCE as a clean combined prompt to Gemini / Antigravity SDK
            upgrade_rt = getattr(self.live_mode, "upgrade", None)
            if upgrade_rt is not None:
                try:
                    self._claim_early_owner(turn_id, upgrade_rt, turn_gen)
                    upgrade_rt.speech_timer.mark_planner()
                    if upgrade_rt.early.covers(transcript):
                        # Wait off the STT worker; retry the full goal if the early run failed.
                        if self._settle_covered_early_start(
                            transcript, upgrade_rt, None, False, turn_id, turn_gen
                        ):
                            return
                        if not self._live_turn_is_current(turn_id):
                            self._release_unowned_early_start(upgrade_rt, turn_id)
                            return
                    self._release_unowned_early_start(upgrade_rt, turn_id)
                except Exception:
                    _log.debug("speech-to-action planner mark failed", exc_info=True)
                    self._release_unowned_early_start(upgrade_rt, turn_id)
            if not self._live_turn_is_current(turn_id):
                return
            self.voice_engine.set_agent_busy(True)
            self._tchiko_response_spoken = False
            ack_cancel = threading.Event()
            self._ack_cancel_event = ack_cancel

            prefer_tag = bool(voice_cfg.get("prefer_tchiko_response_tag", True))
            if speak_done and bool(voice_cfg.get("stream_tts", True)) and not prefer_tag:
                self._active_voice_stream = self.voice_engine.start_stream_session(
                    on_first_spoken=ack_cancel.set,
                )
            else:
                self._active_voice_stream = None

            self.GLib.idle_add(self.assistant_win.submit_inline_prompt, transcript, True)

            if speak_ack and self.voice_engine.should_speak_ack(transcript):
                ack = self.voice_engine.generate_start_ack(transcript)
                self.ghost_win.show_speech_bubble(
                    f"🎙 *\"{transcript}\"*\n\n{ack}", is_markup=False, auto_hide_sec=0
                )
                # Wait briefly so ultra-fast (<180ms) commands or immediate streamed tokens skip redundant acks
                if not ack_cancel.wait(timeout=0.18):
                    self.voice_engine.speak_ack(ack)
            else:
                self.ghost_win.show_speech_bubble(
                    f"🎙 *\"{transcript}\"*", is_markup=False, auto_hide_sec=0
                )

        def _maybe_noca_then_route() -> None:
            try:
                from tchiko.noca_live import noca_experiment_enabled, try_noca_live_command

                if noca_experiment_enabled() and self._live_turn_is_current(turn_id):
                    history = self.engine.memory.get("history", [])
                    try:
                        intent = self.voice_engine.classify_voice_turn(transcript, history=history)
                    except Exception:
                        intent = "talk"
                    if intent != "talk" and self._live_turn_is_current(turn_id):
                        outcome = try_noca_live_command(
                            transcript,
                            should_continue=lambda: self._live_turn_is_current(turn_id),
                        )
                        if outcome.handled:
                            if not self._live_turn_is_current(turn_id):
                                return
                            spoken = (outcome.output or "Done.").splitlines()[0][:180]
                            self.ghost_win.show_speech_bubble(
                                f"🎙 *\"{transcript}\"*\n\n{outcome.output or spoken}",
                                is_markup=False,
                                auto_hide_sec=8,
                            )
                            if self.voice_engine.is_active and bool(
                                self.config.data.get("voice", {}).get("speak_completions", True)
                            ):
                                self.voice_engine.speak(spoken, blocking=False)
                            self.engine.record_turn("user", transcript)
                            self.engine.record_turn("assistant", outcome.output or spoken)
                            return
                        if outcome.reason == "live turn superseded":
                            return
            except Exception:
                _log.debug("optional NOCA Live Mode path failed; using the current command path", exc_info=True)
            _route_and_execute()

        threading.Thread(target=_maybe_noca_then_route, daemon=True, name="tchiko-voice-router").start()

    def _bump_live_voice_turn(self) -> int:
        """Advance the live voice turn so a waiting early-start cannot retry a superseded command."""
        self._live_voice_turn = int(getattr(self, "_live_voice_turn", 0)) + 1
        return self._live_voice_turn

    def _live_turn_is_current(self, turn_id: Optional[int]) -> bool:
        return turn_id is None or int(getattr(self, "_live_voice_turn", 0)) == int(turn_id)

    def _cancel_seq_is_current(self, cancel_seq: Optional[int]) -> bool:
        if cancel_seq is None:
            return True
        return int(self.engine.desktop_agent._cancel_seq) == int(cancel_seq)

    def _claim_early_owner(
        self,
        turn_id: Optional[int],
        upgrade: object = None,
        turn_gen: Optional[int] = None,
    ) -> None:
        """Mark this desktop turn as the owner of the early-start fired plan.

        ``turn_gen`` is the utterance generation captured when that turn's final
        transcript was accepted. The live generation may already belong to the
        next utterance by the time a delayed claim runs.
        """
        if turn_id is None:
            return
        self._early_owner_turn = int(turn_id)
        early = getattr(upgrade, "early", None) if upgrade is not None else None
        self._early_owner_seq = int(getattr(early, "fired_seq", 0) or 0)
        self._early_owner_gen = int(turn_gen or 0)

    def _release_unowned_early_start(self, upgrade: object, turn_id: Optional[int]) -> None:
        """Clear a leftover fired plan unless a newer desktop turn already owns it.

        Casual talk does not claim the plan. A superseded desktop run can therefore
        drop the old plan so a later identical command is not treated as covered.
        A later sequence from the same utterance is a late partial of this turn and
        is cleared. A plan stamped with a newer utterance generation is left alone,
        because that next utterance may have fired before its turn claimed ownership.
        """
        if upgrade is None:
            return
        owner = getattr(self, "_early_owner_turn", None)
        if turn_id is not None and owner is not None and int(owner) != int(turn_id):
            return
        early = getattr(upgrade, "early", None)
        current_gen = int(getattr(early, "fired_gen", 0) or 0)
        owned_gen = int(getattr(self, "_early_owner_gen", 0) or 0)
        if current_gen > owned_gen:
            return
        try:
            upgrade.early.reset()
        except Exception:
            _log.debug("early-start reset failed", exc_info=True)
        if owner is None or turn_id is None or int(owner) == int(turn_id):
            self._early_owner_turn = None
            self._early_owner_seq = 0
            self._early_owner_gen = 0

    def _settle_covered_early_start(
        self,
        transcript: str,
        upgrade: object,
        cancel_seq: Optional[int],
        retry_matched: bool,
        turn_id: Optional[int] = None,
        turn_gen: Optional[int] = None,
    ) -> bool:
        """Wait for early start. Present success, or retry only if this turn is still current."""
        try:
            upgrade.early.wait_for_runner()
        except Exception:
            _log.debug("early-start wait failed", exc_info=True)
        if not self._live_turn_is_current(turn_id) or not self._cancel_seq_is_current(cancel_seq):
            self._release_unowned_early_start(upgrade, turn_id)
            return False
        if not upgrade.early.covers(transcript):
            if retry_matched:
                self._run_matched_live_desktop(transcript, cancel_seq, turn_id, turn_gen)
            return False
        self._finish_covered_early_start(transcript, upgrade, turn_id)
        return True

    def _finish_covered_early_start(
        self, transcript: str, upgrade: object, turn_id: Optional[int] = None
    ) -> None:
        """Present an early desktop run, then clear the fired plan."""
        if not self._live_turn_is_current(turn_id):
            self._release_unowned_early_start(upgrade, turn_id)
            return
        try:
            result = getattr(upgrade.early, "last_result", None)
            narration = str(getattr(upgrade.early, "last_narration", "") or "").strip()
            output = str(getattr(result, "output", "") or "").strip() or narration or "Done."
            if getattr(result, "exit_code", 0) == 409:
                self.voice_engine.speak(output, blocking=False, interrupt=True)
            elif getattr(result, "exit_code", 0) == 130:
                self.voice_engine.speak("Stopped.", blocking=False, interrupt=True)
            else:
                if hasattr(self, "ghost_win"):
                    self.ghost_win.show_speech_bubble(
                        f"🎙 *\"{transcript}\"*\n\n{output}", is_markup=False, auto_hide_sec=8
                    )
                if self.voice_engine.is_active and bool(
                    self.config.data.get("voice", {}).get("speak_completions", True)
                ):
                    spoken = output.splitlines()[0][:180]
                    self.voice_engine.speak(spoken, blocking=False)
            self.engine.record_turn("user", transcript)
            self.engine.record_turn("assistant", output)
            if self._live_turn_is_current(turn_id):
                upgrade.finish_speech_timer()
        except Exception:
            _log.debug("covered early-start completion failed", exc_info=True)
        finally:
            self._release_unowned_early_start(upgrade, turn_id)

    def _run_matched_live_desktop(
        self,
        transcript: str,
        cancel_seq: Optional[int] = None,
        turn_id: Optional[int] = None,
        turn_gen: Optional[int] = None,
    ) -> None:
        """Run a matcher-hit live command through ``run_goal`` without an Antigravity plan."""
        if not self._live_turn_is_current(turn_id) or not self._cancel_seq_is_current(cancel_seq):
            self._release_unowned_early_start(getattr(self.live_mode, "upgrade", None), turn_id)
            return
        upgrade = getattr(self.live_mode, "upgrade", None)
        if upgrade is not None:
            try:
                if upgrade.early.covers(transcript):
                    if self._settle_covered_early_start(
                        transcript, upgrade, cancel_seq, False, turn_id, turn_gen
                    ):
                        return
                    if not self._live_turn_is_current(turn_id) or not self._cancel_seq_is_current(
                        cancel_seq
                    ):
                        self._release_unowned_early_start(upgrade, turn_id)
                        return
                fired_gen = int(getattr(upgrade.early, "fired_gen", 0) or 0)
                if fired_gen <= int(turn_gen or 0):
                    upgrade.early.cancel_fired()
            except Exception:
                _log.debug("early-start cancel before matched run_goal failed", exc_info=True)
        self.voice_engine.set_agent_busy(True)
        try:
            result = self.engine.desktop_agent.run_goal(
                transcript,
                lambda _i, _k, n: n and self._on_desktop_step_narrate(n),
                self._on_desktop_control_state,
                cancel_seq=cancel_seq,
            )
            output = str(getattr(result, "output", "") or "").strip() or "Done."
            if getattr(result, "exit_code", 0) == 409:
                self.voice_engine.speak(output, blocking=False, interrupt=True)
            elif getattr(result, "exit_code", 0) == 130:
                self.voice_engine.speak("Stopped.", blocking=False, interrupt=True)
            else:
                self.ghost_win.show_speech_bubble(
                    f"🎙 *\"{transcript}\"*\n\n{output}", is_markup=False, auto_hide_sec=8
                )
                if self.voice_engine.is_active and bool(
                    self.config.data.get("voice", {}).get("speak_completions", True)
                ):
                    spoken = output.splitlines()[0][:180]
                    self.voice_engine.speak(spoken, blocking=False)
            self.engine.record_turn("user", transcript)
            self.engine.record_turn("assistant", output)
        finally:
            self.voice_engine.set_agent_busy(False)
            if upgrade is not None:
                try:
                    if self._live_turn_is_current(turn_id):
                        upgrade.finish_speech_timer()
                    self._release_unowned_early_start(upgrade, turn_id)
                except Exception:
                    _log.debug("matched live desktop timer cleanup failed", exc_info=True)

    def _on_tchiko_response_ready(self, resp: object) -> None:
        """Speak the brief, natural `<tchiko_response tone='...'>` summary immediately when it arrives."""
        text = str(getattr(resp, "text", "") or "").strip()
        tone = str(getattr(resp, "tone", "warm") or "warm").strip().lower()
        if not text:
            return
        voice_cfg = self.config.data.get("voice", {})
        if not self.voice_engine.is_active or not bool(voice_cfg.get("speak_completions", True)):
            return
        ack_ev = getattr(self, "_ack_cancel_event", None)
        if ack_ev is not None:
            ack_ev.set()
        self._tchiko_response_spoken = True
        if self._active_voice_stream is not None:
            self._active_voice_stream.cancel()
            self._active_voice_stream = None
        if hasattr(self, "ghost_win"):
            self.ghost_win.show_speech_bubble(text, is_markup=False, auto_hide_sec=10)
        self.voice_engine.speak(text, blocking=False, interrupt=self.voice_engine.is_speaking, tone=tone)

    def _on_agent_response_token(self, _tid: int, token: str, from_voice: bool) -> None:
        """Stream LLM tokens directly into the active live PCM speech session with zero GTK delay."""
        stream = self._active_voice_stream
        if stream is None:
            return
        if not (from_voice or self.voice_engine.is_active):
            return
        stream.feed(token)

    def _on_agent_response_done(self, prompt: str, full_reply: str, from_voice: bool) -> None:
        """Finish live speech stream or speak `<tchiko_response>` (fallback: concise summary)."""
        import threading
        from tchiko.conversation import parse_tchiko_response_tag

        ack_ev = getattr(self, "_ack_cancel_event", None)
        if ack_ev is not None:
            ack_ev.set()
        self.voice_engine.set_agent_busy(False)

        stream = self._active_voice_stream
        self._active_voice_stream = None
        if stream is not None:
            if stream.finish():
                return

        if self._tchiko_response_spoken:
            self._tchiko_response_spoken = False
            return

        voice_cfg = self.config.data.get("voice", {})
        if not (from_voice or self.voice_engine.is_active):
            return
        if not bool(voice_cfg.get("speak_completions", True)):
            return

        tagged = getattr(self.engine, "last_tchiko_response", None) or parse_tchiko_response_tag(full_reply)
        if tagged is not None and getattr(tagged, "text", "").strip():
            self._on_tchiko_response_ready(tagged)
            self._tchiko_response_spoken = False
            return

        if not full_reply.strip():
            return

        def _speak_done() -> None:
            summary = self.voice_engine.generate_done_summary(prompt, full_reply)
            if summary:
                self.voice_engine.speak(summary, blocking=False, interrupt=self.voice_engine.is_speaking)

        threading.Thread(target=_speak_done, daemon=True, name="tchiko-voice-done").start()

    def quit(self) -> None:
        if hasattr(self, "virtual_cursor"):
            self.virtual_cursor.destroy()
        if hasattr(self, "live_mode"):
            self.live_mode.stop()
        if hasattr(self, "engine") and hasattr(self.engine, "desktop_agent"):
            self.engine.desktop_agent.shutdown()
        if hasattr(self, "remote_service"):
            self.remote_service.stop()
        if hasattr(self, "watchdog"):
            self.watchdog.stop()
        self.Gtk.main_quit()

    def run(self) -> None:
        def _stop_from_signal(_signum: int, _frame: object) -> None:
            self.GLib.idle_add(self.quit)

        signal.signal(signal.SIGINT, _stop_from_signal)
        signal.signal(signal.SIGTERM, _stop_from_signal)
        self.Gtk.main()


def run_remote_headless(
    port: int = 8765,
    use_tls: bool = True,
    sigil_out: Optional[str] = None,
    public_url: Optional[str] = None,
    tunnel_enabled: Optional[bool] = None,
    tunnel_token: Optional[str] = None,
) -> int:
    """Run Tchiko RC headless (no GTK display required) for servers / SSH sessions / containers.

    `public_url` (e.g. `https://my-host:8765`) replaces the auto-detected LAN address in the
    printed links; inside a container the detected address is the unreachable bridge IP.
    When `tunnel_enabled` is True (or `remote.cloudflare_tunnel.enabled` is True in config),
    launches a Cloudflare Tunnel (`cloudflared`) so Tchiko RC is reachable outside the network.
    While no device is paired, an expired one-time pairing link is re-issued automatically.
    """
    import time
    from pathlib import Path

    from tchiko.remote.service import PAIR_TTL_SEC, PairingSession, RemoteControlService

    cfg = ConfigManager()
    if not public_url:
        from tchiko.env_store import stored_or_env

        public_url = stored_or_env("rc_public_url") or None
    toolkit = LinuxSystemToolkit(cfg)
    engine = TchikoAgentEngine(cfg, toolkit)

    last_state = {"connected": None, "safety_code": "", "tunnel_url": ""}

    def _on_status(snap: dict) -> None:
        conn = bool(snap.get("connected"))
        code = str(snap.get("safety_code") or "")
        prev_conn = last_state["connected"]
        if conn != prev_conn or code != last_state["safety_code"]:
            last_state["connected"] = conn
            last_state["safety_code"] = code
            if conn:
                dev = snap.get("device_name") or "Remote Browser"
                ip = snap.get("peer_ip") or ""
                print(f"\n[Tchiko RC] Connected: {dev} ({ip})  |  Safety Code: {code}", flush=True)
            elif prev_conn is True:
                print("\n[Tchiko RC] Client disconnected.", flush=True)
        tun = snap.get("tunnel") or {}
        t_url = str(tun.get("public_url") or "")
        if t_url and t_url != last_state["tunnel_url"]:
            prev_t_url = last_state["tunnel_url"]
            last_state["tunnel_url"] = t_url
            if prev_t_url:
                print(f"\n[Tchiko RC] Cloudflare Tunnel URL updated: {t_url}", flush=True)

    service = RemoteControlService(
        config=cfg,
        toolkit=toolkit,
        engine=engine,
        port=port,
        use_tls=use_tls,
        on_status_change=_on_status,
        tunnel_enabled=False,
        tunnel_token=tunnel_token,
        tunnel_public_url=public_url,
    )
    bound = service.start()

    from tchiko.remote.tunnel import resolve_tunnel_token

    cf_cfg = (cfg.data.get("remote") or {}).get("cloudflare_tunnel") or {}
    configured_token = resolve_tunnel_token(tunnel_token or str(cf_cfg.get("tunnel_token") or ""))
    want_tunnel = (
        bool(tunnel_enabled)
        if tunnel_enabled is not None
        else (bool(configured_token) or bool(cf_cfg.get("enabled", False)))
    )
    tunnel_snap = service.tunnel_status()
    if want_tunnel:
        mode_hint = "named tunnel (token found)" if configured_token else "quick tunnel"
        print(f"Starting Cloudflare Tunnel ({mode_hint})…", flush=True)
        tunnel_snap = service.start_tunnel(
            mode="named" if configured_token else None,
            token=configured_token or None,
            wait_timeout=20.0,
        )
        if tunnel_snap.get("state") == "running" and tunnel_snap.get("public_url"):
            last_state["tunnel_url"] = str(tunnel_snap["public_url"])
        elif tunnel_snap.get("error"):
            print(f"[Tchiko RC] Cloudflare Tunnel warning: {tunnel_snap['error']}", file=sys.stderr, flush=True)

    def _current_primary() -> str:
        tun_url = service.tunnel.public_url
        if tun_url:
            return tun_url
        return (public_url or "").rstrip("/") or service.primary_url()

    out_path = Path(sigil_out) if sigil_out else (PROJECT_ROOT / "config" / "tchiko_sigil.svg")

    def _issue_pairing() -> PairingSession:
        session = service.new_pairing_session()
        primary = _current_primary()
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(session.svg(size=420), encoding="utf-8")
            sigil_note = f"{out_path} (valid for {int(PAIR_TTL_SEC)}s, single-use)"
        except OSError as exc:
            sigil_note = f"not written ({exc}); use the One-Step Link"
        print(f"  One-Step Link: {primary}/#pair={session.pair_fragment()}")
        print(f"  Tchiko Sigil : {sigil_note}", flush=True)
        return session

    print(f"Tchiko RC listening on port {bound} ({'HTTPS/WSS' if use_tls else 'HTTP/WS'})")
    if service.bound_tunnel_port is not None and service.bound_tunnel_port != bound:
        print(f"  Tunnel Origin: http://localhost:{service.bound_tunnel_port}  (fixed loopback HTTP for Cloudflare Tunnel)")
    if service.tunnel.public_url:
        print(f"  Cloudflare   : {service.tunnel.public_url}  (outside-network access active)")
    elif public_url:
        print(f"  Public URL   : {(public_url or '').rstrip('/')}")
    for url in service.local_urls():
        print(f"  Local Web App: {url}")
    session: Optional[PairingSession]
    if service.status_snapshot().get("paired"):
        print("  Paired device on record: reconnect from it. Tap Unpair in the web app to pair a new one.")
        session = None
    else:
        session = _issue_pairing()
    print("Press Ctrl+C to stop.", flush=True)

    stop_flag = {"stop": False}

    def _handle_sig(_signum: int, _frame: object) -> None:
        stop_flag["stop"] = True

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)

    try:
        ticks = 0
        while not stop_flag["stop"]:
            time.sleep(0.5)
            ticks += 1
            if session is not None and session.active:
                continue
            if session is None and ticks % 4:
                continue  # idle while paired: poll the pairing state every 2s
            snap = service.status_snapshot()
            if snap.get("paired") or snap.get("connected"):
                session = None
                continue
            if session is None:
                print("\n[Tchiko RC] No device paired (unpaired); issuing a new pairing link.")
            else:
                print("\n[Tchiko RC] Pairing link expired; issuing a new one.")
            session = _issue_pairing()
    finally:
        service.stop()
        try:
            if out_path.exists() and sigil_out is None:
                out_path.unlink()
        except OSError:
            pass
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Tchiko Assistant — Floating Companion")
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run automated self-tests and render preview PNG without opening GUI",
    )
    parser.add_argument(
        "--smoke-desktop",
        action="store_true",
        help="Boot GTK UI under DISPLAY/Xvfb for a few seconds and exit (CI desktop smoke)",
    )
    parser.add_argument(
        "--open-chat",
        action="store_true",
        help="Open the full Tchiko Chat Canvas window alongside the floating companion on startup",
    )
    parser.add_argument(
        "--open-settings",
        action="store_true",
        help="Open the Tchiko Settings & Permissions window on startup",
    )
    parser.add_argument(
        "--open-remote",
        action="store_true",
        help="Open the Tchiko RC pairing window on startup",
    )
    parser.add_argument(
        "--remote",
        action="store_true",
        help="Run Tchiko RC in headless server mode without launching the GTK desktop UI",
    )
    parser.add_argument(
        "--rc-port",
        type=int,
        default=8765,
        help="TCP port for the Tchiko RC HTTPS/WSS server (default: 8765)",
    )
    parser.add_argument(
        "--rc-no-tls",
        action="store_true",
        help="Disable TLS in headless --remote mode (only for localhost/reverse-proxy setups)",
    )
    parser.add_argument(
        "--rc-public-url",
        type=str,
        default=os.environ.get("TCHIKO_RC_PUBLIC_URL") or None,
        help="Externally reachable base URL printed in pairing links, e.g. https://host:8765 "
        "(env: TCHIKO_RC_PUBLIC_URL; useful behind NAT, Docker, or a reverse proxy)",
    )
    parser.add_argument(
        "--sigil-out",
        type=str,
        default=None,
        help="Optional path to write the Tchiko Sigil SVG in --remote mode",
    )
    parser.add_argument(
        "--validate-config",
        action="store_true",
        help="Validate config/settings.json schema and exit (0 = valid, 1 = invalid)",
    )
    parser.add_argument(
        "--rc-tls-cert",
        type=str,
        default=os.environ.get("TCHIKO_RC_TLS_CERT") or None,
        help="Path to a custom TLS certificate PEM file for Tchiko RC (e.g. Let's Encrypt fullchain.pem)",
    )
    parser.add_argument(
        "--rc-tls-key",
        type=str,
        default=os.environ.get("TCHIKO_RC_TLS_KEY") or None,
        help="Path to a custom TLS private key PEM file for Tchiko RC (e.g. Let's Encrypt privkey.pem)",
    )
    parser.add_argument(
        "--rc-tunnel",
        action="store_true",
        default=os.environ.get("TCHIKO_RC_TUNNEL", "").strip().lower() in ("1", "true", "yes", "on"),
        help="Expose Tchiko RC outside the local network using Cloudflare Tunnel (cloudflared)",
    )
    parser.add_argument(
        "--rc-tunnel-token",
        type=str,
        default=os.environ.get("CLOUDFLARE_TUNNEL_TOKEN") or os.environ.get("TCHIKO_CF_TUNNEL_TOKEN") or None,
        help="Cloudflare Zero Trust named tunnel token (implies named tunnel mode; env: CLOUDFLARE_TUNNEL_TOKEN)",
    )
    parser.add_argument(
        "--rc-tunnel-install",
        action="store_true",
        help="Download and verify the official Linux cloudflared binary into ~/.local/bin/cloudflared and exit",
    )
    args = parser.parse_args()

    if args.rc_tunnel_install:
        from tchiko.remote.tunnel import install_cloudflared

        print("Downloading official Linux cloudflared binary to ~/.local/bin/cloudflared…")
        ok, msg = install_cloudflared()
        if ok:
            print(f"✅ {msg}")
            return 0
        print(f"❌ {msg}", file=sys.stderr)
        return 1

    if args.validate_config:
        cfg = ConfigManager()
        errs = cfg.validate_config()
        if errs:
            print("❌ Configuration validation failed:", file=sys.stderr)
            for e in errs:
                print(f"  - {e}", file=sys.stderr)
            return 1
        print(f"✅ Configuration valid ({cfg.config_path}, version={cfg.data.get('version')})")
        return 0

    if args.rc_tls_cert:
        os.environ["TCHIKO_RC_TLS_CERT"] = args.rc_tls_cert
    if args.rc_tls_key:
        os.environ["TCHIKO_RC_TLS_KEY"] = args.rc_tls_key

    if args.self_test:
        return run_self_test()

    if args.smoke_desktop:
        return run_desktop_smoke()

    tunnel_override: Optional[bool] = True if (args.rc_tunnel or args.rc_tunnel_token) else None

    if args.remote:
        return run_remote_headless(
            port=args.rc_port,
            use_tls=not args.rc_no_tls,
            sigil_out=args.sigil_out,
            public_url=args.rc_public_url,
            tunnel_enabled=tunnel_override,
            tunnel_token=args.rc_tunnel_token,
        )

    app = TchikoApplication(
        open_chat=args.open_chat,
        open_settings=args.open_settings,
        open_remote=args.open_remote,
        rc_port=args.rc_port,
        rc_tunnel=tunnel_override,
        rc_tunnel_token=args.rc_tunnel_token,
        rc_public_url=args.rc_public_url,
    )
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
