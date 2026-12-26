#!/usr/bin/env python3
"""Tchiko Assistant — Main Application Entry Point.

Launches the Floating SVG Companion on Ubuntu Linux with:
- Fast inline quick-input bar below the Tchiko SVG + talking response bubble above Tchiko
- Full Antigravity 2.0-styled Chat & System Studio window (`💬`)
- Tchiko Settings & Linux System Permissions window (`⚙️`)
"""

from __future__ import annotations

import argparse
import contextvars
import inspect
import logging
import os
import signal
import sys
import threading
import time
from collections import deque
from typing import Any, Optional

import config

# Set the GTK defaults before importing any application modules that may load GTK.
config.set_defaults()

from tchiko.agent_engine import TchikoAgentEngine
from tchiko.config_manager import CONFIG_PATH, ConfigManager, PROJECT_ROOT, supervised_permissions_template
from tchiko.live_config import (
    is_live_casual_talk,
    should_speak_casual_talk,
    should_speak_live_action,
    should_use_direct_live_fast_path,
    silent_actions_enabled,
    wants_live_brief_or_followup,
)
from tchiko.system_tools import LinuxSystemToolkit
from tchiko.voice_engine import detect_instant_voice_control, matched_live_desktop_command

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
    if not config.get_env("DISPLAY"):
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


_BRIEF_STATE_INIT_LOCK = threading.Lock()
_MAX_PENDING_VOICE_TURNS = 8
_BOUND_VOICE_TURN: contextvars.ContextVar[Optional[dict[str, Any]]] = contextvars.ContextVar(
    "_tchiko_bound_voice_turn", default=None
)


def _callable_accepts_kwargs(fn: Any, *names: str) -> bool:
    """True when callable ``fn`` accepts all keyword argument ``names`` (or ``**kwargs``)."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return True
    return all(name in params for name in names)


def _voice_turn_is_muted_locked(app: Any, turn_id: Optional[int]) -> bool:
    mute_turn = int(getattr(app, "_voice_speech_mute_turn", 0) or 0)
    if turn_id is not None and mute_turn > 0 and int(turn_id) <= mute_turn:
        return True
    if (
        turn_id is None
        and getattr(app, "_voice_zero_turn_muted", False)
        and int(getattr(app, "_live_voice_turn", 0) or 0) == 0
    ):
        return True
    return False


def _voice_turn_is_muted(app: Any, turn_id: Optional[int]) -> bool:
    with app._get_brief_state_lock():
        return _voice_turn_is_muted_locked(app, turn_id)


def _talk_is_stopped(app: Any) -> bool:
    return (
        getattr(getattr(app, "live_mode", None), "is_active", True) is False
        and not getattr(getattr(app, "voice_engine", None), "is_active", True)
    )


class _StandbyWorker:
    """Reusable daemon worker thread parked on an Event for zero-spawn fast dispatch."""

    __slots__ = ("event", "ready", "done", "fn", "args", "kwargs", "skip_events", "pool", "_thread")

    def __init__(self, pool: "_StandbyDispatchPool") -> None:
        self.event = threading.Event()
        self.ready = threading.Event()
        self.done = threading.Event()
        self.fn: Any = None
        self.args: tuple[Any, ...] = ()
        self.kwargs: dict[str, Any] = {}
        self.skip_events: tuple[threading.Event, ...] = ()
        self.pool = pool
        t = threading.Thread(target=self._run, daemon=True, name="tchiko-voice-direct")
        self._thread = t
        t.start()

    def _run(self) -> None:
        self.ready.set()
        while True:
            self.event.wait()
            self.event.clear()
            with self.pool._lock:
                closed = self.pool._closed
                fn = self.fn
                args = self.args
                kwargs = self.kwargs
                skip_events = self.skip_events
                self.fn = None
                self.args = ()
                self.kwargs = {}
                self.skip_events = ()
                if closed or fn is None:
                    self.pool._in_flight.discard(self)
            if closed or fn is None:
                for ev in skip_events:
                    ev.set()
                self.done.set()
                return
            try:
                fn(*args, **kwargs)
            except Exception:
                _log.debug("direct voice dispatch worker failed", exc_info=True)
            finally:
                for ev in skip_events:
                    ev.set()
                self.done.set()
                with self.pool._lock:
                    self.pool._in_flight.discard(self)
                    reusable = not self.pool._closed and len(self.pool._idle) < self.pool._max_idle
                    if reusable:
                        self.pool._idle.append(self)
            if not reusable:
                return


class _StandbyDispatchPool:
    """Pool of pre-warmed standby threads avoiding per-turn OS thread creation."""

    def __init__(self, prewarm: int = 4, max_idle: int = 12) -> None:
        self._lock = threading.Lock()
        self._idle: list[_StandbyWorker] = []
        self._in_flight: set[_StandbyWorker] = set()
        self._max_idle = max(0, int(max_idle))
        self._closed = False
        for _ in range(max(0, int(prewarm))):
            self._idle.append(_StandbyWorker(self))
        for w in self._idle:
            w.ready.wait(timeout=0.05)

    def _dispatch(
        self,
        fn: Any,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        skip_events: tuple[threading.Event, ...] = (),
    ) -> Optional[_StandbyWorker]:
        with self._lock:
            if self._closed:
                return None
            if self._idle:
                w = self._idle.pop()
                self._in_flight.add(w)
                w.done.clear()
                w.fn = fn
                w.args = args
                w.kwargs = kwargs
                w.skip_events = skip_events
                w.event.set()
                return w
        w = _StandbyWorker(self)
        with self._lock:
            if self._closed:
                w.fn = None
                w.args = ()
                w.kwargs = {}
                w.skip_events = ()
                w.event.set()
                return None
            self._in_flight.add(w)
            w.done.clear()
            w.fn = fn
            w.args = args
            w.kwargs = kwargs
            w.skip_events = skip_events
            w.event.set()
            return w

    def submit(self, fn: Any, *args: Any, handover_sec: float = 0.001, **kwargs: Any) -> None:
        w = self._dispatch(fn, args, kwargs)
        if w is None:
            return
        if handover_sec > 0.0 and not w.done.is_set():
            w.done.wait(timeout=handover_sec)

    def submit_handover(
        self,
        fn: Any,
        *args: Any,
        pre_event: threading.Event,
        handover_event: threading.Event,
        pre_timeout_sec: float = 0.02,
        handover_sec: float = 0.001,
        **kwargs: Any,
    ) -> None:
        w = self._dispatch(fn, args, kwargs, skip_events=(pre_event, handover_event))
        if w is None:
            pre_event.set()
            handover_event.set()
            return
        if pre_timeout_sec > 0.0 and not pre_event.is_set():
            pre_event.wait(timeout=pre_timeout_sec)
        if handover_sec > 0.0 and not handover_event.is_set():
            handover_event.wait(timeout=handover_sec)

    def shutdown(self) -> None:
        with self._lock:
            self._closed = True
            workers = list(self._idle)
            self._idle.clear()
            in_flight = list(self._in_flight)
            for w in workers:
                w.fn = None
                w.args = ()
                w.kwargs = {}
                w.skip_events = ()
                w.event.set()
        if workers or in_flight:
            deadline = time.monotonic() + 0.05
            for w in workers:
                rem = max(0.0, deadline - time.monotonic())
                if rem > 0.0 and w._thread.is_alive():
                    w._thread.join(timeout=rem)
            for w in in_flight:
                rem = max(0.0, deadline - time.monotonic())
                if rem > 0.0:
                    w.done.wait(timeout=rem)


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
            on_warm_agent=self.engine.warm_antigravity_session,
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
        self._active_voice_stream_turn_id: Optional[int] = None
        self._voice_stream_cancel_epoch = 0
        self._voice_speech_mute_turn = 0
        self._voice_zero_turn_muted = False
        self._quitting = False
        self._tchiko_response_spoken = False
        self._live_brief_requested = False
        self._pending_brief_prompts: list[str] = []
        self._brief_state_lock = threading.Lock()
        self._voice_turns: list[dict[str, Any]] = []
        self._suppressed_tchiko_resp_refs: deque[object] = deque(maxlen=16)
        self._retired_tchiko_resp_refs: deque[object] = deque(maxlen=16)
        self._direct_dispatch_pool = _StandbyDispatchPool(prewarm=4, max_idle=12)
        from tchiko.live_config import should_use_virtual_red_cursor

        self.virtual_cursor = VirtualRedCursor(
            is_enabled=lambda: should_use_virtual_red_cursor(self.config.data),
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
            self.remote_service.start(background=True)
        except Exception as exc:
            print(f"[Tchiko RC] Warning: failed to auto-start remote server: {exc}", file=sys.stderr)

        # Optional global summon hotkey (Super+Shift+T) via Keybinder3 + AppIndicator3 system tray
        self._setup_global_hotkey()
        self._setup_system_tray()

        self.ghost_win.show_all()
        self.ghost_win.present()
        if self.config.data.get("live_mode", {}).get("enabled", False) or self.config.data.get("voice", {}).get("enabled", False):
            self.live_mode.start(background=True)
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
        if not self.settings_win.get_visible():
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
            self.live_mode.start(background=True)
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
        if getattr(self, "_quitting", False):
            return False
        trace = getattr(self.watchdog, "last_trace", "") or msg
        self.ghost_win.show_watchdog_alert(msg, trace)
        return False

    def toggle_live_mode(self) -> None:
        """Activate or deactivate unified Live Mode (Voice + Screen Stream + Desktop Control)."""
        if self.live_mode.is_active:
            self.live_mode.stop(background=True)
        else:
            self.live_mode.start(background=True, on_started=self._greet_live)
        self.settings_win.sync_live_switch()

    def _greet_live(self) -> None:
        with self._get_brief_state_lock():
            if (
                getattr(self, "_quitting", False)
                or getattr(getattr(self, "live_mode", None), "is_active", True) is False
                or _voice_turn_is_muted_locked(self, getattr(self, "_live_voice_turn", 0) or None)
            ):
                return
        if self.voice_engine.is_active and not silent_actions_enabled(self.config.data):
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

    def _on_agent_tool_progress(
        self,
        tool_name: str,
        tool_args: str,
        *,
        turn_entry: Optional[dict[str, Any]] = None,
        turn_id: Optional[int] = None,
    ) -> None:
        """Give a brief, friendly spoken update whenever Tchiko runs an action/tool."""
        with self._get_brief_state_lock():
            if getattr(self, "_quitting", False):
                return
            if getattr(getattr(self, "live_mode", None), "is_active", True) is False:
                return
            if not getattr(getattr(self, "voice_engine", None), "is_active", False):
                return
            effective_tid: Optional[int] = (
                turn_entry.get("turn_id")
                if turn_entry is not None
                else (turn_id if turn_id is not None else (getattr(self, "_live_voice_turn", 0) or None))
            )
            if _voice_turn_is_muted_locked(self, effective_tid):
                return
            if turn_entry is not None and (
                turn_entry.get("completed")
                or turn_entry.get("speech_muted")
                or turn_entry.get("stream_cancelled")
            ):
                return
            if turn_id is not None and not self._live_turn_is_current(turn_id):
                return
        if not should_speak_live_action(self.config.data, "speak_progress"):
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

    def _on_desktop_step_narrate(self, narration: str, *, turn_id: Optional[int] = None) -> None:
        """Show and speak each live visual desktop control step."""
        if getattr(self, "_quitting", False):
            return
        if hasattr(self, "assistant_win"):
            self.assistant_win.record_live_log("DESKTOP", narration)
        if hasattr(self, "ghost_win"):
            self.ghost_win.show_speech_bubble(f"🖱️ {narration}", is_markup=False, auto_hide_sec=10)
        if hasattr(self, "remote_service"):
            self.remote_service.notify_live_narration(narration)
        with self._get_brief_state_lock():
            if getattr(self, "_quitting", False):
                return
            if getattr(getattr(self, "live_mode", None), "is_active", True) is False:
                return
            if not getattr(getattr(self, "voice_engine", None), "is_active", False):
                return
            effective_tid: Optional[int] = (
                turn_id if turn_id is not None else (getattr(self, "_live_voice_turn", 0) or None)
            )
            if _voice_turn_is_muted_locked(self, effective_tid):
                return
            if turn_id is not None and not self._live_turn_is_current(turn_id):
                return
        if should_speak_live_action(self.config.data, "speak_progress"):
            self.voice_engine.speak(narration, blocking=False)

    def _on_voice_config_sync(self, new_data: dict) -> None:
        if getattr(self, "_quitting", False):
            return
        from tchiko.live_config import want_live_runtime

        want = want_live_runtime(new_data)
        if want and not self.live_mode.is_active:
            self.live_mode.start(background=True)
        elif not want and self.live_mode.is_active:
            self.live_mode.stop(background=True)

    def _ensure_direct_dispatch_pool(self, *, prewarm: int = 4, max_idle: int = 12) -> _StandbyDispatchPool:
        pool = getattr(self, "_direct_dispatch_pool", None)
        if pool is not None and not getattr(pool, "_closed", False):
            return pool
        lock = getattr(self, "_direct_dispatch_pool_lock", None)
        if lock is None:
            with _BRIEF_STATE_INIT_LOCK:
                lock = getattr(self, "_direct_dispatch_pool_lock", None)
                if lock is None:
                    lock = threading.Lock()
                    self._direct_dispatch_pool_lock = lock
        with lock:
            pool = getattr(self, "_direct_dispatch_pool", None)
            if pool is None or getattr(pool, "_closed", False):
                pool = _StandbyDispatchPool(prewarm=prewarm, max_idle=max_idle)
                self._direct_dispatch_pool = pool
            return pool

    def _cancel_active_voice_stream(self, *, mute_pending: bool = False) -> None:
        with self._get_brief_state_lock():
            self._voice_stream_cancel_epoch = int(getattr(self, "_voice_stream_cancel_epoch", 0)) + 1
            if mute_pending:
                cur_live = int(getattr(self, "_live_voice_turn", 0) or 0)
                self._voice_speech_mute_turn = max(
                    int(getattr(self, "_voice_speech_mute_turn", 0) or 0),
                    cur_live,
                )
                if cur_live == 0:
                    self._voice_zero_turn_muted = True
            stream = getattr(self, "_active_voice_stream", None)
            self._active_voice_stream = None
            self._active_voice_stream_turn_id = None
            for item in self._get_voice_turns_locked():
                if stream is not None and item.get("stream") is stream:
                    item["stream"] = None
                    item["stream_cancelled"] = True
                item_ack = item.get("ack_cancel")
                if item_ack is not None:
                    item_ack.set()
                if mute_pending:
                    item["speech_muted"] = True
            ack_ev = getattr(self, "_ack_cancel_event", None)
            if ack_ev is not None:
                ack_ev.set()
                self._ack_cancel_event = None
        if stream is not None:
            try:
                stream.cancel()
            except Exception:
                pass

    def _on_live_mode_state(self, state: str, detail: str) -> None:
        if state not in ("off", "", "stopped"):
            self._ensure_direct_dispatch_pool(prewarm=4)
        else:
            self._cancel_active_voice_stream(mute_pending=True)
            extra_stream = None
            with self._get_brief_state_lock():
                self._live_voice_turn = int(getattr(self, "_live_voice_turn", 0) or 0) + 1
                self._voice_stream_cancel_epoch = int(getattr(self, "_voice_stream_cancel_epoch", 0)) + 1
                turns = self._get_voice_turns_locked()
                for item in turns:
                    item["stream_cancelled"] = True
                    item["speech_muted"] = True
                    item["completed"] = True
                    item["stream"] = None
                    item_ack = item.get("ack_cancel")
                    if item_ack is not None:
                        item_ack.set()
                turns.clear()
                self._get_suppressed_resp_refs_locked().clear()
                self._get_retired_resp_refs_locked().clear()
                self._sync_brief_state_attrs_locked(turns)
                extra_stream = getattr(self, "_active_voice_stream", None)
                self._active_voice_stream = None
                self._active_voice_stream_turn_id = None
                self._tchiko_response_spoken = False
                ack_ev = getattr(self, "_ack_cancel_event", None)
                if ack_ev is not None:
                    ack_ev.set()
                    self._ack_cancel_event = None
            if extra_stream is not None:
                try:
                    extra_stream.cancel()
                except Exception:
                    pass
            ve = getattr(self, "voice_engine", None)
            if ve is not None and callable(getattr(ve, "set_agent_busy", None)):
                try:
                    ve.set_agent_busy(False)
                except Exception:
                    pass
        if getattr(self, "ghost_win", None) is not None:
            self.ghost_win.set_voice_state(state, detail)
        if getattr(self, "assistant_win", None) is not None:
            self.GLib.idle_add(self.assistant_win.set_voice_active, state not in ("off", "", "stopped"))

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
        if self._voice_transcript_is_stale(utterance_gen):
            return
        if utterance_gen is not None and int(utterance_gen) > 0:
            self._last_voice_utterance_gen = int(utterance_gen)

        if getattr(self, "assistant_win", None) is not None:
            self.assistant_win.record_live_log("STT", transcript)

        # 1. Instant zero-latency voice controls ("stop talking", "stop desktop control", "repeat that")
        ctrl = detect_instant_voice_control(transcript)
        if ctrl == "mute_speech":
            self._cancel_active_voice_stream(mute_pending=True)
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

        confirmed_destructive = False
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
                    transcript = pending
                    confirmed_destructive = True
            if confirmed_destructive:
                try:
                    gate = upgrade.check_guard(transcript, confirmed=True)
                except TypeError:
                    gate = "abort" if getattr(getattr(upgrade, "kill", None), "tripped", False) else "allow"
            else:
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
        self._cancel_active_voice_stream()
        self.voice_engine.stop_speaking()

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
                            kwargs={"confirmed_destructive": confirmed_destructive},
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
                kwargs={"confirmed_destructive": confirmed_destructive},
                daemon=True,
                name="tchiko-live-matched",
            ).start()
            return

        # Default Live Mode fast path: dispatch unmatched spoken commands straight to Antigravity
        # with zero classifier or NOCA overhead unless user asked for a brief/chat or opted into NOCA.
        if should_use_direct_live_fast_path(self.config.data, transcript):
            upgrade_rt = getattr(getattr(self, "live_mode", None), "upgrade", None)
            early = getattr(upgrade_rt, "early", None) if upgrade_rt is not None else None
            has_early = bool(
                early is not None
                and (
                    not hasattr(early, "_fired_plan")
                    or getattr(early, "_fired_plan", None) is not None
                    or getattr(early, "_in_flight_key", "")
                )
            )
            assistant_win = getattr(self, "assistant_win", None)
            off_gtk_submit = (
                getattr(assistant_win, "submit_live_prompt_off_gtk", None)
                if assistant_win is not None
                else None
            )
            pool = self._ensure_direct_dispatch_pool(prewarm=4)
            if (
                not has_early
                and assistant_win is not None
                and not callable(off_gtk_submit)
                and silent_actions_enabled(self.config.data)
            ):
                self._dispatch_live_prompt_to_agent(
                    transcript,
                    turn_id,
                    turn_gen,
                    live_direct=True,
                    speak_done_override=False,
                )
                return
            pre_entry: Optional[dict[str, Any]] = None
            if not has_early and (transcript or "").strip():
                pre_entry = self._register_voice_turn_brief_state(
                    turn_id=turn_id,
                    prompt=transcript,
                    brief_requested=False,
                    require_active=True,
                )
                if pre_entry is None:
                    return
            pool.submit(
                self._dispatch_live_prompt_to_agent,
                transcript,
                turn_id,
                turn_gen,
                handover_sec=0.0,
                live_direct=True,
                speak_done_override=False,
                _turn_entry=pre_entry,
            )
            if getattr(pool, "_closed", False) and pre_entry is not None:
                self._rollback_voice_turn_brief_state(pre_entry)
            return

        def _route_and_execute(preclassified_intent: Optional[str] = None) -> None:
            if not self._live_turn_is_current(turn_id):
                return
            voice_cfg = self.config.data.get("voice", {})
            speak_talk = should_speak_casual_talk(self.config.data)
            history = self.engine.memory.get("history", [])
            brief_requested = wants_live_brief_or_followup(transcript)

            if preclassified_intent is not None:
                intent = preclassified_intent
            elif brief_requested:
                intent = "task"
            elif is_live_casual_talk(transcript):
                intent = "talk"
            else:
                intent = self.voice_engine.classify_voice_turn(transcript, history=history)
            if not self._live_turn_is_current(turn_id):
                return
            if intent == "talk":
                with self._get_brief_state_lock():
                    if (
                        not self._live_turn_is_current(turn_id)
                        or _talk_is_stopped(self)
                        or _voice_turn_is_muted_locked(self, turn_id)
                    ):
                        return
                    talk_cancel_epoch = int(getattr(self, "_voice_stream_cancel_epoch", 0))
                stream = (
                    self.voice_engine.start_stream_session()
                    if (speak_talk and bool(voice_cfg.get("stream_tts", True)))
                    else None
                )
                stale_talk_stream = None
                aborted_talk = False
                with self._get_brief_state_lock():
                    cur_cancel_epoch = int(getattr(self, "_voice_stream_cancel_epoch", 0))
                    if (
                        not self._live_turn_is_current(turn_id)
                        or cur_cancel_epoch != talk_cancel_epoch
                        or _talk_is_stopped(self)
                        or _voice_turn_is_muted_locked(self, turn_id)
                    ):
                        stale_talk_stream = stream
                        stream = None
                        aborted_talk = True
                    else:
                        self._active_voice_stream = stream
                        self._active_voice_stream_turn_id = turn_id if stream is not None else None
                if aborted_talk:
                    if stale_talk_stream is not None:
                        try:
                            stale_talk_stream.cancel()
                        except Exception:
                            pass
                    return
                tokens: list[str] = []

                def _on_talk_tok(tok: str) -> None:
                    tokens.append(tok)
                    if stream is not None:
                        with self._get_brief_state_lock():
                            active_ok = (
                                getattr(self, "_active_voice_stream", None) is stream
                                and int(getattr(self, "_voice_stream_cancel_epoch", 0)) == talk_cancel_epoch
                                and not getattr(self, "_quitting", False)
                                and self._live_turn_is_current(turn_id)
                                and not _talk_is_stopped(self)
                                and not _voice_turn_is_muted_locked(self, turn_id)
                            )
                        if active_ok:
                            stream.feed(tok)

                reply = self.voice_engine.stream_casual_reply(transcript, on_token=_on_talk_tok, history=history, timeout=3.0)
                with self._get_brief_state_lock():
                    was_cancelled = (
                        getattr(self, "_quitting", False)
                        or not self._live_turn_is_current(turn_id)
                        or int(getattr(self, "_voice_stream_cancel_epoch", 0)) != talk_cancel_epoch
                        or _talk_is_stopped(self)
                        or _voice_turn_is_muted_locked(self, turn_id)
                    )
                    if was_cancelled and getattr(self, "_active_voice_stream", None) is stream:
                        self._active_voice_stream = None
                        self._active_voice_stream_turn_id = None
                if was_cancelled:
                    if stream is not None:
                        try:
                            stream.cancel()
                        except Exception:
                            pass
                    return
                if not reply:
                    reply = "I'm right here! Let me know if you want me to do something on your system."
                    if stream is not None:
                        stream.feed(reply)
                spoke_live = stream.finish() if stream is not None else False
                with self._get_brief_state_lock():
                    if getattr(self, "_active_voice_stream", None) is stream:
                        self._active_voice_stream = None
                        self._active_voice_stream_turn_id = None
                    post_finish_cancelled = (
                        getattr(self, "_quitting", False)
                        or not self._live_turn_is_current(turn_id)
                        or int(getattr(self, "_voice_stream_cancel_epoch", 0)) != talk_cancel_epoch
                        or _talk_is_stopped(self)
                        or _voice_turn_is_muted_locked(self, turn_id)
                    )
                if post_finish_cancelled:
                    return
                if speak_talk and not spoke_live:
                    self.voice_engine.speak(reply, blocking=False)
                self.ghost_win.show_speech_bubble(
                    f"🎙 *\"{transcript}\"*\n\n{reply}", is_markup=False, auto_hide_sec=8
                )
                self.engine.record_turn("user", transcript)
                self.engine.record_turn("assistant", reply)
                return

            # Actionable task or explicit brief/follow-up -> hand off immediately to Antigravity
            self._dispatch_live_prompt_to_agent(
                transcript,
                turn_id,
                turn_gen,
                live_direct=False,
                speak_done_override=brief_requested,
            )

        def _maybe_noca_then_route() -> None:
            preclassified: Optional[str] = None
            try:
                from tchiko.noca_live import noca_experiment_enabled, try_noca_live_command

                live_cfg = (self.config.data.get("live_mode") or {}) if isinstance(self.config.data, dict) else {}
                noca_opt_in = (
                    str(live_cfg.get("command_path") or "").strip().lower() == "noca"
                    or noca_experiment_enabled()
                )
                if noca_opt_in and not getattr(self, "_quitting", False) and self._live_turn_is_current(turn_id):
                    if wants_live_brief_or_followup(transcript):
                        preclassified = "task"
                    else:
                        history = self.engine.memory.get("history", [])
                        try:
                            preclassified = self.voice_engine.classify_voice_turn(transcript, history=history)
                        except Exception:
                            preclassified = "talk"
                    if preclassified != "talk" and not getattr(self, "_quitting", False) and self._live_turn_is_current(turn_id):
                        outcome = try_noca_live_command(
                            transcript,
                            should_continue=lambda: not getattr(self, "_quitting", False) and self._live_turn_is_current(turn_id),
                        )
                        if outcome.handled:
                            if getattr(self, "_quitting", False) or not self._live_turn_is_current(turn_id):
                                return
                            spoken = (outcome.output or "Done.").splitlines()[0][:180]
                            self.ghost_win.show_speech_bubble(
                                f"🎙 *\"{transcript}\"*\n\n{outcome.output or spoken}",
                                is_markup=False,
                                auto_hide_sec=8,
                            )
                            if (
                                not getattr(self, "_quitting", False)
                                and self.voice_engine.is_active
                                and self._live_turn_is_current(turn_id)
                                and not _voice_turn_is_muted(self, turn_id)
                                and (
                                    wants_live_brief_or_followup(transcript)
                                    or should_speak_live_action(self.config.data, "speak_completions")
                                )
                            ):
                                self.voice_engine.speak(spoken, blocking=False)
                            self.engine.record_turn("user", transcript)
                            self.engine.record_turn("assistant", outcome.output or spoken)
                            return
                        if outcome.reason == "live turn superseded":
                            return
            except Exception:
                _log.debug("optional NOCA Live Mode path failed; using the current command path", exc_info=True)
            _route_and_execute(preclassified_intent=preclassified)

        threading.Thread(target=_maybe_noca_then_route, daemon=True, name="tchiko-voice-router").start()

    def _dispatch_live_prompt_to_agent(
        self,
        transcript: str,
        turn_id: int,
        turn_gen: int,
        *,
        live_direct: bool,
        speak_done_override: bool = False,
        _pre_dispatch_event: Optional[threading.Event] = None,
        _handover_event: Optional[threading.Event] = None,
        _turn_entry: Optional[dict[str, Any]] = None,
    ) -> None:
        """Dispatch a Live Mode command off-GTK to the agent, settling early-start only if active."""
        try:
            if not (transcript or "").strip():
                if _turn_entry is not None:
                    self._rollback_voice_turn_brief_state(_turn_entry)
                return
            upgrade_rt = getattr(getattr(self, "live_mode", None), "upgrade", None)
            has_early = False
            if _turn_entry is None:
                if (
                    getattr(self, "_quitting", False)
                    or not self._live_turn_is_current(turn_id)
                    or getattr(getattr(self, "live_mode", None), "is_active", True) is False
                ):
                    return
                if upgrade_rt is not None:
                    early = getattr(upgrade_rt, "early", None)
                    has_early = bool(
                        early is not None
                        and (
                            not hasattr(early, "_fired_plan")
                            or getattr(early, "_fired_plan", None) is not None
                            or getattr(early, "_in_flight_key", "")
                        )
                    )
                    if has_early:
                        try:
                            self._claim_early_owner(turn_id, upgrade_rt, turn_gen)
                            upgrade_rt.speech_timer.mark_planner()
                            if early.covers(transcript):
                                if _pre_dispatch_event is not None:
                                    _pre_dispatch_event.set()
                                if _handover_event is not None:
                                    _handover_event.set()
                                if self._settle_covered_early_start(
                                    transcript, upgrade_rt, None, False, turn_id, turn_gen
                                ):
                                    return
                                if (
                                    getattr(self, "_quitting", False)
                                    or not self._live_turn_is_current(turn_id)
                                    or getattr(getattr(self, "live_mode", None), "is_active", True) is False
                                ):
                                    self._release_unowned_early_start(upgrade_rt, turn_id)
                                    return
                            self._release_unowned_early_start(upgrade_rt, turn_id, cancel=True)
                        except Exception:
                            _log.debug("speech-to-action planner mark failed", exc_info=True)
                            self._release_unowned_early_start(upgrade_rt, turn_id)
                        if (
                            getattr(self, "_quitting", False)
                            or not self._live_turn_is_current(turn_id)
                            or getattr(getattr(self, "live_mode", None), "is_active", True) is False
                        ):
                            return

                assistant_win = getattr(self, "assistant_win", None)
                if assistant_win is not None and getattr(assistant_win, "_destroyed", False):
                    return

                turn_entry = self._register_voice_turn_brief_state(
                    turn_id=turn_id,
                    prompt=transcript,
                    brief_requested=bool(speak_done_override),
                    require_active=True,
                )
                if turn_entry is None:
                    return
            else:
                turn_entry = _turn_entry
                assistant_win = getattr(self, "assistant_win", None)
                if assistant_win is not None and getattr(assistant_win, "_destroyed", False):
                    self._rollback_voice_turn_brief_state(turn_entry)
                    return

            dispatched = False
            ack_cancel: Optional[threading.Event] = None
            turn_stream: Any = None
            speak_ack = False

            def _cleanup_aborted_turn() -> None:
                has_remaining = self._rollback_voice_turn_brief_state(turn_entry)
                if turn_stream is not None:
                    try:
                        turn_stream.cancel()
                    except Exception:
                        pass
                    with self._get_brief_state_lock():
                        if getattr(self, "_active_voice_stream", None) is turn_stream:
                            self._active_voice_stream = None
                            self._active_voice_stream_turn_id = None
                if ack_cancel is not None:
                    ack_cancel.set()
                    with self._get_brief_state_lock():
                        if getattr(self, "_ack_cancel_event", None) is ack_cancel:
                            self._ack_cancel_event = None
                if not has_remaining:
                    with self._get_brief_state_lock():
                        stream = getattr(self, "_active_voice_stream", None)
                        self._active_voice_stream = None
                        self._active_voice_stream_turn_id = None
                        self._ack_cancel_event = None
                    if stream is not None:
                        try:
                            stream.cancel()
                        except Exception:
                            pass
                    try:
                        self.voice_engine.set_agent_busy(False)
                    except Exception:
                        pass

            try:
                with self._get_brief_state_lock():
                    aborted = bool(
                        turn_entry.get("completed")
                        or getattr(self, "_quitting", False)
                        or getattr(getattr(self, "live_mode", None), "is_active", True) is False
                    )
                if aborted:
                    return
                self.voice_engine.set_agent_busy(True)

                silent_mode = silent_actions_enabled(self.config.data)
                speak_ack = False if silent_mode else should_speak_live_action(self.config.data, "speak_acknowledgements")
                speak_done = bool(speak_done_override) or (
                    False if silent_mode else should_speak_live_action(self.config.data, "speak_completions")
                )
                if speak_ack or speak_done:
                    ack_cancel = threading.Event()
                    voice_cfg = self.config.data.get("voice", {})
                    prefer_tag = bool(voice_cfg.get("prefer_tchiko_response_tag", True))
                    stream_cancel_epoch = 0
                    can_start_stream = False
                    with self._get_brief_state_lock():
                        if not (
                            turn_entry.get("completed")
                            or turn_entry.get("speech_muted")
                            or turn_entry.get("stream_cancelled")
                            or getattr(self, "_quitting", False)
                            or not self._live_turn_is_current(turn_id)
                            or getattr(getattr(self, "live_mode", None), "is_active", True) is False
                        ):
                            self._ack_cancel_event = ack_cancel
                            stream_cancel_epoch = int(getattr(self, "_voice_stream_cancel_epoch", 0))
                            can_start_stream = bool(speak_done and bool(voice_cfg.get("stream_tts", True)) and not prefer_tag)
                        else:
                            ack_cancel.set()
                    if can_start_stream:
                        turn_stream = self.voice_engine.start_stream_session(
                            on_first_spoken=ack_cancel.set,
                        )
                        if turn_stream is not None:
                            prev_stream = None
                            stale_stream = None
                            with self._get_brief_state_lock():
                                active_tid = getattr(self, "_active_voice_stream_turn_id", None)
                                cur_cancel_epoch = int(getattr(self, "_voice_stream_cancel_epoch", 0))
                                if (
                                    turn_entry.get("completed")
                                    or turn_entry.get("speech_muted")
                                    or turn_entry.get("stream_cancelled")
                                    or getattr(self, "_quitting", False)
                                    or not self._live_turn_is_current(turn_id)
                                    or getattr(getattr(self, "live_mode", None), "is_active", True) is False
                                    or cur_cancel_epoch != stream_cancel_epoch
                                    or (active_tid is not None and int(active_tid) > int(turn_id))
                                ):
                                    stale_stream = turn_stream
                                    turn_stream = None
                                    turn_entry["stream_cancelled"] = True
                                else:
                                    prev_stream = getattr(self, "_active_voice_stream", None)
                                    if prev_stream is not None and prev_stream is not turn_stream:
                                        for item in self._get_voice_turns_locked():
                                            if item.get("stream") is prev_stream:
                                                item["stream"] = None
                                                item["stream_cancelled"] = True
                                    self._active_voice_stream = turn_stream
                                    self._active_voice_stream_turn_id = int(turn_id)
                            if stale_stream is not None:
                                try:
                                    stale_stream.cancel()
                                except Exception:
                                    pass
                            elif prev_stream is not None and prev_stream is not turn_stream:
                                try:
                                    prev_stream.cancel()
                                except Exception:
                                    pass
                    with self._get_brief_state_lock():
                        turn_entry["ack_cancel"] = ack_cancel
                        if turn_entry.get("speech_muted") or turn_entry.get("stream_cancelled"):
                            ack_cancel.set()
                        turn_entry["stream"] = turn_stream

                def _turn_on_token(win_tid: int, tok: str, fv: bool) -> None:
                    self._on_agent_response_token(win_tid, tok, fv, turn_entry=turn_entry)

                def _turn_on_done(p: str, full: str, fv: bool) -> None:
                    tok_ctx = _BOUND_VOICE_TURN.set(turn_entry)
                    try:
                        self._on_agent_response_done(p, full, fv)
                    finally:
                        _BOUND_VOICE_TURN.reset(tok_ctx)

                def _turn_on_tchiko_resp(resp: object) -> None:
                    self._on_tchiko_response_ready(resp, turn_entry=turn_entry)

                def _turn_on_tool_progress(name: str, args: str) -> None:
                    self._on_agent_tool_progress(name, args, turn_entry=turn_entry, turn_id=turn_id)

                def _should_abort_submit() -> bool:
                    with self._get_brief_state_lock():
                        return bool(
                            turn_entry.get("completed")
                            or getattr(self, "_quitting", False)
                            or getattr(getattr(self, "live_mode", None), "is_active", True) is False
                        )

                if _should_abort_submit():
                    return

                if _pre_dispatch_event is not None:
                    _pre_dispatch_event.set()

                off_gtk_submit = getattr(assistant_win, "submit_live_prompt_off_gtk", None)
                if callable(off_gtk_submit):
                    if getattr(assistant_win, "_destroyed", False) or _should_abort_submit():
                        return
                    accepts_callbacks = _callable_accepts_kwargs(
                        off_gtk_submit, "on_response_token", "on_response_done", "on_tchiko_response"
                    )
                    accepts_abort = _callable_accepts_kwargs(off_gtk_submit, "should_abort")
                    accepts_tool_progress = _callable_accepts_kwargs(off_gtk_submit, "on_tool_progress")
                    if getattr(assistant_win, "_destroyed", False) or _should_abort_submit():
                        return
                    if accepts_callbacks:
                        submit_kwargs: dict[str, Any] = {
                            "from_voice": True,
                            "live_direct": live_direct,
                            "on_response_token": _turn_on_token,
                            "on_response_done": _turn_on_done,
                            "on_tchiko_response": _turn_on_tchiko_resp,
                        }
                        if accepts_abort:
                            submit_kwargs["should_abort"] = _should_abort_submit
                        if accepts_tool_progress:
                            submit_kwargs["on_tool_progress"] = _turn_on_tool_progress
                        res = off_gtk_submit(transcript, **submit_kwargs)
                        if isinstance(res, int) and not isinstance(res, bool):
                            with self._get_brief_state_lock():
                                turn_entry["win_tid"] = res
                    else:
                        extra_submit_kwargs: dict[str, Any] = {}
                        if accepts_abort:
                            extra_submit_kwargs["should_abort"] = _should_abort_submit
                        if accepts_tool_progress:
                            extra_submit_kwargs["on_tool_progress"] = _turn_on_tool_progress
                        res = off_gtk_submit(
                            transcript,
                            from_voice=True,
                            live_direct=live_direct,
                            **extra_submit_kwargs,
                        )
                    if (
                        res is False
                        or getattr(assistant_win, "_destroyed", False)
                        or (res is None and _should_abort_submit())
                    ):
                        return
                    dispatched = True
                elif assistant_win is not None:
                    if getattr(assistant_win, "_destroyed", False) or _should_abort_submit():
                        return
                    inline_aborted = False

                    def _run_inline_idle() -> bool:
                        nonlocal inline_aborted
                        if getattr(assistant_win, "_destroyed", False) or _should_abort_submit():
                            inline_aborted = True
                            _cleanup_aborted_turn()
                            return False
                        assistant_win.submit_inline_prompt(transcript, True)
                        return False

                    self.GLib.idle_add(_run_inline_idle)
                    if getattr(assistant_win, "_destroyed", False) or inline_aborted:
                        return
                    dispatched = True
                else:
                    extra_kwargs: dict[str, Any] = {}
                    if _callable_accepts_kwargs(self.engine.process_prompt_async, "on_tchiko_response"):
                        extra_kwargs["on_tchiko_response"] = _turn_on_tchiko_resp
                    if _should_abort_submit():
                        return
                    self.engine.process_prompt_async(
                        prompt=transcript,
                        on_thought=lambda _t: None,
                        on_tool_call=lambda n, a: self._on_agent_tool_progress(
                            n, a, turn_entry=turn_entry, turn_id=turn_id
                        ),
                        on_token=lambda tok: _turn_on_token(0, tok, True),
                        on_complete=lambda full: _turn_on_done(transcript, full, True),
                        on_state_change=lambda _s: None,
                        live_direct=live_direct,
                        **extra_kwargs,
                    )
                    dispatched = True
            except Exception:
                _log.debug("live prompt dispatch failed", exc_info=True)
                return
            finally:
                if _handover_event is not None:
                    _handover_event.set()
                if not dispatched:
                    _cleanup_aborted_turn()

            if upgrade_rt is not None and not has_early:
                try:
                    upgrade_rt.speech_timer.mark_planner()
                except Exception:
                    _log.debug("speech-to-action planner mark failed", exc_info=True)

            with self._get_brief_state_lock():
                suppress_ack = bool(
                    getattr(self, "_quitting", False)
                    or getattr(getattr(self, "live_mode", None), "is_active", True) is False
                    or not getattr(getattr(self, "voice_engine", None), "is_active", True)
                    or not self._live_turn_is_current(turn_id)
                    or _voice_turn_is_muted_locked(self, turn_id)
                    or turn_entry.get("completed")
                    or turn_entry.get("speech_muted")
                    or turn_entry.get("stream_cancelled")
                )
            if speak_ack and not suppress_ack and self.voice_engine.should_speak_ack(transcript):
                ack = self.voice_engine.generate_start_ack(transcript)
                self.ghost_win.show_speech_bubble(
                    f"🎙 *\"{transcript}\"*\n\n{ack}", is_markup=False, auto_hide_sec=0
                )
                if ack_cancel is None or not ack_cancel.wait(timeout=0.18):
                    with self._get_brief_state_lock():
                        suppress_ack = bool(
                            getattr(self, "_quitting", False)
                            or getattr(getattr(self, "live_mode", None), "is_active", True) is False
                            or not getattr(getattr(self, "voice_engine", None), "is_active", True)
                            or not self._live_turn_is_current(turn_id)
                            or _voice_turn_is_muted_locked(self, turn_id)
                            or turn_entry.get("completed")
                            or turn_entry.get("speech_muted")
                            or turn_entry.get("stream_cancelled")
                        )
                    if not suppress_ack:
                        self.voice_engine.speak_ack(ack)
            else:
                with self._get_brief_state_lock():
                    show_bubble = not (
                        getattr(self, "_quitting", False)
                        or getattr(getattr(self, "live_mode", None), "is_active", True) is False
                        or not self._live_turn_is_current(turn_id)
                    )
                if show_bubble:
                    self.ghost_win.show_speech_bubble(
                        f"🎙 *\"{transcript}\"*", is_markup=False, auto_hide_sec=0
                    )
        finally:
            if _pre_dispatch_event is not None:
                _pre_dispatch_event.set()
            if _handover_event is not None:
                _handover_event.set()

    def _bump_live_voice_turn(self) -> int:
        """Advance the live voice turn so a waiting early-start cannot retry a superseded command."""
        with self._get_brief_state_lock():
            self._live_voice_turn = int(getattr(self, "_live_voice_turn", 0)) + 1
            self._voice_zero_turn_muted = False
            return self._live_voice_turn

    def _live_turn_is_current(self, turn_id: Optional[int]) -> bool:
        return turn_id is None or int(getattr(self, "_live_voice_turn", 0)) == int(turn_id)

    def _is_voice_turn_muted(self, turn_id: Optional[int]) -> bool:
        with self._get_brief_state_lock():
            mute_turn = int(getattr(self, "_voice_speech_mute_turn", 0) or 0)
            return turn_id is not None and mute_turn > 0 and int(turn_id) <= mute_turn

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

    def _release_unowned_early_start(
        self, upgrade: object, turn_id: Optional[int], *, cancel: bool = False
    ) -> None:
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
        if cancel:
            wait_fn = getattr(upgrade.early, "wait_for_runner", None)
            if callable(wait_fn):
                try:
                    wait_fn()
                except Exception:
                    _log.debug("early-start wait_for_runner failed", exc_info=True)
            try:
                upgrade.early.cancel_fired()
            except Exception:
                _log.debug("early-start cancel_fired failed", exc_info=True)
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
        *,
        confirmed_destructive: bool = False,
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
                self._run_matched_live_desktop(
                    transcript,
                    cancel_seq,
                    turn_id,
                    turn_gen,
                    confirmed_destructive=confirmed_destructive,
                )
            return False
        self._finish_covered_early_start(transcript, upgrade, turn_id)
        return True

    def _finish_covered_early_start(
        self, transcript: str, upgrade: object, turn_id: Optional[int] = None
    ) -> None:
        """Present an early desktop run, then clear the fired plan."""
        if (
            getattr(self, "_quitting", False)
            or not self._live_turn_is_current(turn_id)
            or getattr(getattr(self, "live_mode", None), "is_active", True) is False
        ):
            self._release_unowned_early_start(upgrade, turn_id)
            return
        try:
            result = getattr(upgrade.early, "last_result", None)
            narration = str(getattr(upgrade.early, "last_narration", "") or "").strip()
            output = str(getattr(result, "output", "") or "").strip() or narration or "Done."
            can_speak_turn = (
                not getattr(self, "_quitting", False)
                and not _voice_turn_is_muted(self, turn_id)
                and self._live_turn_is_current(turn_id)
                and getattr(getattr(self, "live_mode", None), "is_active", True) is not False
            )
            if getattr(result, "exit_code", 0) == 409:
                if can_speak_turn:
                    self.voice_engine.speak(output, blocking=False, interrupt=True)
            elif getattr(result, "exit_code", 0) == 130:
                if can_speak_turn and should_speak_live_action(self.config.data, "speak_completions"):
                    self.voice_engine.speak("Stopped.", blocking=False, interrupt=True)
            else:
                if hasattr(self, "ghost_win"):
                    self.ghost_win.show_speech_bubble(
                        f"🎙 *\"{transcript}\"*\n\n{output}", is_markup=False, auto_hide_sec=8
                    )
                if (
                    can_speak_turn
                    and self.voice_engine.is_active
                    and should_speak_live_action(self.config.data, "speak_completions")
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
            self._release_unowned_early_start(upgrade, turn_id, cancel=False)

    def _run_matched_live_desktop(
        self,
        transcript: str,
        cancel_seq: Optional[int] = None,
        turn_id: Optional[int] = None,
        turn_gen: Optional[int] = None,
        *,
        confirmed_destructive: bool = False,
    ) -> None:
        """Run a matcher-hit live command through ``run_goal`` without an Antigravity plan."""
        if (
            getattr(self, "_quitting", False)
            or not self._live_turn_is_current(turn_id)
            or not self._cancel_seq_is_current(cancel_seq)
            or getattr(getattr(self, "live_mode", None), "is_active", True) is False
        ):
            self._release_unowned_early_start(getattr(getattr(self, "live_mode", None), "upgrade", None), turn_id)
            return
        upgrade = getattr(getattr(self, "live_mode", None), "upgrade", None)
        if upgrade is not None:
            try:
                if upgrade.early.covers(transcript):
                    if self._settle_covered_early_start(
                        transcript,
                        upgrade,
                        cancel_seq,
                        False,
                        turn_id,
                        turn_gen,
                        confirmed_destructive=confirmed_destructive,
                    ):
                        return
                    if (
                        getattr(self, "_quitting", False)
                        or not self._live_turn_is_current(turn_id)
                        or not self._cancel_seq_is_current(cancel_seq)
                        or getattr(getattr(self, "live_mode", None), "is_active", True) is False
                    ):
                        self._release_unowned_early_start(upgrade, turn_id)
                        return
                fired_gen = int(getattr(upgrade.early, "fired_gen", 0) or 0)
                if fired_gen <= int(turn_gen or 0):
                    wait_fn = getattr(upgrade.early, "wait_for_runner", None)
                    if callable(wait_fn):
                        wait_fn()
                    upgrade.early.cancel_fired()
            except Exception:
                _log.debug("early-start cancel before matched run_goal failed", exc_info=True)
        self.voice_engine.set_agent_busy(True)
        try:
            if (
                getattr(self, "_quitting", False)
                or not self._live_turn_is_current(turn_id)
                or not self._cancel_seq_is_current(cancel_seq)
                or getattr(getattr(self, "live_mode", None), "is_active", True) is False
            ):
                return
            if confirmed_destructive and hasattr(self.engine.desktop_agent, "confirm_destructive"):
                self.engine.desktop_agent.confirm_destructive()
            result = self.engine.desktop_agent.run_goal(
                transcript,
                lambda _i, _k, n: n and self._on_desktop_step_narrate(n, turn_id=turn_id),
                self._on_desktop_control_state,
                cancel_seq=cancel_seq,
            )
            output = str(getattr(result, "output", "") or "").strip() or "Done."
            can_speak_turn = (
                not getattr(self, "_quitting", False)
                and not _voice_turn_is_muted(self, turn_id)
                and self._live_turn_is_current(turn_id)
                and getattr(getattr(self, "live_mode", None), "is_active", True) is not False
            )
            if getattr(result, "exit_code", 0) == 409:
                if can_speak_turn:
                    self.voice_engine.speak(output, blocking=False, interrupt=True)
            elif getattr(result, "exit_code", 0) == 130:
                if can_speak_turn and should_speak_live_action(self.config.data, "speak_completions"):
                    self.voice_engine.speak("Stopped.", blocking=False, interrupt=True)
            else:
                self.ghost_win.show_speech_bubble(
                    f"🎙 *\"{transcript}\"*\n\n{output}", is_markup=False, auto_hide_sec=8
                )
                if (
                    can_speak_turn
                    and self.voice_engine.is_active
                    and should_speak_live_action(self.config.data, "speak_completions")
                ):
                    spoken = output.splitlines()[0][:180]
                    self.voice_engine.speak(spoken, blocking=False)
            self.engine.record_turn("user", transcript)
            self.engine.record_turn("assistant", output)
        finally:
            if confirmed_destructive and hasattr(self.engine.desktop_agent, "_confirmed_destructive"):
                self.engine.desktop_agent._confirmed_destructive = False
            self.voice_engine.set_agent_busy(False)
            if upgrade is not None:
                try:
                    if self._live_turn_is_current(turn_id):
                        upgrade.finish_speech_timer()
                    self._release_unowned_early_start(upgrade, turn_id)
                except Exception:
                    _log.debug("matched live desktop timer cleanup failed", exc_info=True)

    def _get_brief_state_lock(self) -> threading.Lock:
        lock = getattr(self, "_brief_state_lock", None)
        if lock is not None:
            return lock
        with _BRIEF_STATE_INIT_LOCK:
            lock = getattr(self, "_brief_state_lock", None)
            if lock is None:
                lock = threading.Lock()
                self._brief_state_lock = lock
            return lock

    def _get_voice_turns_locked(self) -> list[dict[str, Any]]:
        turns = getattr(self, "_voice_turns", None)
        if turns is None:
            turns = []
            self._voice_turns = turns
        return turns

    def _get_suppressed_resp_refs_locked(self) -> deque[object]:
        refs = getattr(self, "_suppressed_tchiko_resp_refs", None)
        if refs is None:
            refs = deque(maxlen=16)
            self._suppressed_tchiko_resp_refs = refs
        return refs

    def _get_retired_resp_refs_locked(self) -> deque[object]:
        refs = getattr(self, "_retired_tchiko_resp_refs", None)
        if refs is None:
            refs = deque(maxlen=16)
            self._retired_tchiko_resp_refs = refs
        return refs

    def _retire_resp_locked(self, target: object) -> None:
        if target is None:
            return
        suppressed = self._get_suppressed_resp_refs_locked()
        kept = [r for r in suppressed if r is not target]
        if len(kept) != len(suppressed):
            suppressed.clear()
            suppressed.extend(kept)
        retired = self._get_retired_resp_refs_locked()
        if not any(r is target for r in retired):
            retired.append(target)

    def _sync_brief_state_attrs_locked(self, turns: list[dict[str, Any]]) -> None:
        brief_prompts = [t["prompt"] for t in turns if t["brief_requested"]]
        existing = getattr(self, "_pending_brief_prompts", None)
        if isinstance(existing, list):
            existing[:] = brief_prompts
        else:
            self._pending_brief_prompts = brief_prompts
        self._live_brief_requested = bool(brief_prompts)

    def _register_voice_turn_brief_state(
        self,
        *,
        turn_id: int,
        prompt: str,
        brief_requested: bool,
        require_active: bool = False,
    ) -> Optional[dict[str, Any]]:
        entry: dict[str, Any] = {
            "turn_id": int(turn_id),
            "win_tid": None,
            "prompt": (prompt or "").strip(),
            "brief_requested": bool(brief_requested),
            "spoken": False,
            "completed": False,
            "stream_cancelled": False,
            "speech_muted": False,
            "spoken_text": "",
            "spoken_resp": None,
            "stream": None,
            "ack_cancel": None,
        }
        with self._get_brief_state_lock():
            if require_active and (
                getattr(self, "_quitting", False)
                or not self._live_turn_is_current(turn_id)
                or getattr(getattr(self, "live_mode", None), "is_active", True) is False
            ):
                return None
            muted = _voice_turn_is_muted_locked(self, turn_id)
            entry["speech_muted"] = muted
            entry["stream_cancelled"] = muted
            turns = self._get_voice_turns_locked()
            turns.append(entry)
            evicted_any = False
            while len(turns) > _MAX_PENDING_VOICE_TURNS:
                evicted_any = True
                evict_idx: Optional[int] = None
                for idx, item in enumerate(turns[:-1]):
                    if not item["brief_requested"]:
                        evict_idx = idx
                        break
                if evict_idx is None:
                    for idx, item in enumerate(turns[:-1]):
                        if not item["spoken"]:
                            evict_idx = idx
                            break
                if evict_idx is None:
                    evict_idx = 0
                evicted = turns.pop(evict_idx)
                ev_stream = evicted.get("stream")
                if ev_stream is not None and ev_stream is not getattr(self, "_active_voice_stream", None):
                    evicted["stream"] = None
                    evicted["stream_cancelled"] = True
            if brief_requested or evicted_any:
                self._sync_brief_state_attrs_locked(turns)
        return entry

    def _rollback_voice_turn_brief_state(self, entry: dict[str, Any]) -> bool:
        with self._get_brief_state_lock():
            entry["completed"] = True
            entry["stream"] = None
            entry["stream_cancelled"] = True
            turns = self._get_voice_turns_locked()
            for idx, item in enumerate(turns):
                if item is entry:
                    del turns[idx]
                    break
            self._sync_brief_state_attrs_locked(turns)
            return bool(turns)

    def _pop_matching_voice_turn_locked(
        self,
        turns: list[dict[str, Any]],
        prompt_key: str,
        tagged_in_reply: Optional[object],
        engine_resp: Optional[object],
        reply_stripped: str,
    ) -> Optional[dict[str, Any]]:
        matching = [idx for idx, item in enumerate(turns) if item["prompt"] == prompt_key]
        if not matching:
            return None
        if len(matching) == 1:
            return turns.pop(matching[0])

        tag_text = str(getattr(tagged_in_reply, "text", "") or "").strip() if tagged_in_reply is not None else ""
        if tag_text:
            for idx in matching:
                if turns[idx].get("spoken_text") == tag_text:
                    return turns.pop(idx)
            for idx in matching:
                if not turns[idx]["spoken"]:
                    return turns.pop(idx)

        if engine_resp is not None:
            if not reply_stripped:
                for idx in matching:
                    if turns[idx].get("spoken_resp") is engine_resp:
                        return turns.pop(idx)
            eng_text = str(getattr(engine_resp, "text", "") or "").strip()
            if eng_text and not reply_stripped:
                for idx in matching:
                    if turns[idx].get("spoken_text") == eng_text:
                        return turns.pop(idx)
            if not reply_stripped:
                for idx in matching:
                    if not turns[idx]["spoken"]:
                        return turns.pop(idx)

        for idx in matching:
            if not turns[idx]["spoken"]:
                return turns.pop(idx)
        return turns.pop(matching[0])

    def _on_tchiko_response_ready(
        self,
        resp: object,
        *,
        force_speak: bool = False,
        turn_entry: Optional[dict[str, Any]] = None,
        expected_live_turn: Optional[int] = None,
        expected_cancel_epoch: Optional[int] = None,
    ) -> None:
        """Speak the brief, natural `<tchiko_response tone='...'>` summary immediately when it arrives."""
        text = str(getattr(resp, "text", "") or "").strip()
        tone = str(getattr(resp, "tone", "warm") or "warm").strip().lower()
        if not text:
            return

        turn_ack = None
        turn_stream = None
        bound_mode = turn_entry is not None and not force_speak
        with self._get_brief_state_lock():
            voice_was_active = bool(getattr(getattr(self, "voice_engine", None), "is_active", False))
            entry_live_turn: Optional[int] = int(getattr(self, "_live_voice_turn", 0) or 0) or None
            if (
                getattr(self, "_quitting", False)
                or getattr(getattr(self, "live_mode", None), "is_active", True) is False
                or (
                    expected_live_turn is not None
                    and int(getattr(self, "_live_voice_turn", 0) or 0) != int(expected_live_turn)
                )
                or (
                    expected_cancel_epoch is not None
                    and int(getattr(self, "_voice_stream_cancel_epoch", 0) or 0) != int(expected_cancel_epoch)
                )
            ):
                self._retire_resp_locked(resp)
                return
            if bound_mode:
                assert turn_entry is not None
                if (
                    turn_entry.get("completed")
                    or turn_entry.get("stream_cancelled")
                    or turn_entry.get("speech_muted")
                    or _voice_turn_is_muted_locked(self, turn_entry.get("turn_id"))
                ):
                    self._retire_resp_locked(resp)
                    return
                brief_active = bool(turn_entry["brief_requested"])
                can_speak = (
                    (brief_active or self.voice_engine.is_active)
                    and (brief_active or should_speak_live_action(self.config.data, "speak_completions"))
                )
                if not can_speak:
                    return
                if turn_entry["spoken"]:
                    return
                turn_entry["spoken"] = True
                turn_entry["spoken_text"] = text
                turn_entry["spoken_resp"] = resp
                turn_ack = turn_entry.get("ack_cancel")
                turn_stream = turn_entry.get("stream")
                if turn_stream is not None:
                    turn_entry["stream"] = None
                self._retire_resp_locked(resp)
            else:
                turns = self._get_voice_turns_locked()
                if force_speak:
                    brief_active = True
                    active_turn = None
                elif turns:
                    active_turn = turns[-1]
                    brief_active = bool(active_turn["brief_requested"])
                else:
                    active_turn = None
                    brief_active = bool(getattr(self, "_live_brief_requested", False))

                can_speak = (
                    (brief_active or self.voice_engine.is_active)
                    and (brief_active or should_speak_live_action(self.config.data, "speak_completions"))
                )
                if not can_speak:
                    if active_turn is not None:
                        suppressed = self._get_suppressed_resp_refs_locked()
                        if not any(r is resp for r in suppressed):
                            suppressed.append(resp)
                    return

                if active_turn is not None:
                    if (
                        active_turn.get("completed")
                        or active_turn.get("stream_cancelled")
                        or active_turn.get("speech_muted")
                        or _voice_turn_is_muted_locked(self, active_turn.get("turn_id"))
                    ):
                        self._retire_resp_locked(resp)
                        return
                    if active_turn["spoken"]:
                        if resp is not active_turn.get("spoken_resp"):
                            suppressed = self._get_suppressed_resp_refs_locked()
                            if not any(r is resp for r in suppressed):
                                suppressed.append(resp)
                        return
                    active_turn["spoken"] = True
                    active_turn["spoken_text"] = text
                    active_turn["spoken_resp"] = resp
                    turn_ack = active_turn.get("ack_cancel")
                    turn_stream = active_turn.get("stream")
                    if turn_stream is not None:
                        active_turn["stream"] = None
                else:
                    expected_mute_tid = (
                        (int(expected_live_turn) or None) if expected_live_turn is not None else entry_live_turn
                    )
                    if (
                        _voice_turn_is_muted_locked(self, entry_live_turn)
                        or _voice_turn_is_muted_locked(self, expected_mute_tid)
                    ):
                        self._retire_resp_locked(resp)
                        return
                    if not force_speak:
                        self._tchiko_response_spoken = True
                self._retire_resp_locked(resp)

        if not force_speak:
            if bound_mode:
                if turn_ack is not None:
                    turn_ack.set()
                if turn_stream is not None:
                    try:
                        turn_stream.cancel()
                    except Exception:
                        pass
                    with self._get_brief_state_lock():
                        if getattr(self, "_active_voice_stream", None) is turn_stream:
                            self._active_voice_stream = None
                            self._active_voice_stream_turn_id = None
            else:
                ack_ev = turn_ack if turn_ack is not None else getattr(self, "_ack_cancel_event", None)
                if ack_ev is not None:
                    ack_ev.set()
                if active_turn is None:
                    with self._get_brief_state_lock():
                        cur_live_turn = int(getattr(self, "_live_voice_turn", 0) or 0)
                        stream_tid = getattr(self, "_active_voice_stream_turn_id", None)
                        if cur_live_turn == (entry_live_turn or 0) and stream_tid in (None, entry_live_turn):
                            stream = getattr(self, "_active_voice_stream", None)
                            self._active_voice_stream = None
                            self._active_voice_stream_turn_id = None
                        else:
                            stream = None
                    if stream is not None:
                        try:
                            stream.cancel()
                        except Exception:
                            pass
                elif turn_stream is not None:
                    try:
                        turn_stream.cancel()
                    except Exception:
                        pass
                    with self._get_brief_state_lock():
                        if getattr(self, "_active_voice_stream", None) is turn_stream:
                            self._active_voice_stream = None
                            self._active_voice_stream_turn_id = None
        with self._get_brief_state_lock():
            if (
                getattr(self, "_quitting", False)
                or getattr(getattr(self, "live_mode", None), "is_active", True) is False
                or (voice_was_active and not getattr(getattr(self, "voice_engine", None), "is_active", True))
                or (
                    expected_live_turn is not None
                    and int(getattr(self, "_live_voice_turn", 0) or 0) != int(expected_live_turn)
                )
                or (
                    expected_cancel_epoch is not None
                    and int(getattr(self, "_voice_stream_cancel_epoch", 0) or 0) != int(expected_cancel_epoch)
                )
            ):
                return
            if bound_mode:
                assert turn_entry is not None
                if (
                    turn_entry.get("stream_cancelled")
                    or turn_entry.get("speech_muted")
                    or _voice_turn_is_muted_locked(self, turn_entry.get("turn_id"))
                ):
                    return
            elif active_turn is not None:
                if (
                    active_turn.get("stream_cancelled")
                    or active_turn.get("speech_muted")
                    or _voice_turn_is_muted_locked(self, active_turn.get("turn_id"))
                ):
                    return
            else:
                cur_live_turn = int(getattr(self, "_live_voice_turn", 0) or 0) or None
                if (
                    _voice_turn_is_muted_locked(self, entry_live_turn)
                    or _voice_turn_is_muted_locked(self, cur_live_turn)
                    or cur_live_turn != entry_live_turn
                ):
                    return
        if hasattr(self, "ghost_win"):
            self.ghost_win.show_speech_bubble(text, is_markup=False, auto_hide_sec=10)
        self.voice_engine.speak(text, blocking=False, interrupt=self.voice_engine.is_speaking, tone=tone)

    def _on_agent_response_token(
        self,
        tid: int,
        token: str,
        from_voice: bool,
        *,
        turn_entry: Optional[dict[str, Any]] = None,
    ) -> None:
        """Stream LLM tokens directly into the owning turn's live PCM speech session with zero GTK delay."""
        if getattr(self, "_quitting", False):
            return
        if turn_entry is None and not from_voice:
            return
        if not (from_voice or self.voice_engine.is_active):
            return
        stream = None
        with self._get_brief_state_lock():
            if getattr(self, "_quitting", False) or getattr(getattr(self, "live_mode", None), "is_active", True) is False:
                return
            active_stream = getattr(self, "_active_voice_stream", None)
            if turn_entry is not None:
                if (
                    not turn_entry.get("completed")
                    and not turn_entry.get("stream_cancelled")
                    and not turn_entry.get("speech_muted")
                    and not _voice_turn_is_muted_locked(self, turn_entry.get("turn_id"))
                ):
                    candidate = turn_entry.get("stream")
                    if candidate is not None and candidate is active_stream:
                        stream = candidate
            elif tid and int(tid) > 0:
                tid_int = int(tid)
                turns = self._get_voice_turns_locked()
                matched = None
                for item in turns:
                    if item.get("win_tid") == tid_int:
                        matched = item
                        break
                if matched is None:
                    for item in turns:
                        if item.get("turn_id") == tid_int:
                            matched = item
                            break
                if (
                    matched is not None
                    and not matched.get("completed")
                    and not matched.get("stream_cancelled")
                    and not matched.get("speech_muted")
                    and not _voice_turn_is_muted_locked(self, matched.get("turn_id"))
                ):
                    candidate = matched.get("stream")
                    if candidate is not None and candidate is active_stream:
                        stream = candidate
            else:
                stream_tid = getattr(self, "_active_voice_stream_turn_id", None)
                mute_tid = stream_tid if stream_tid is not None else (getattr(self, "_live_voice_turn", 0) or None)
                if not _voice_turn_is_muted_locked(self, mute_tid):
                    stream = active_stream
        if stream is None:
            return
        stream.feed(token)

    def _on_agent_response_done(self, prompt: str, full_reply: str, from_voice: bool) -> None:
        """Finish live speech stream or speak `<tchiko_response>` (fallback: concise summary)."""
        from tchiko.conversation import parse_tchiko_response_tag

        bound_turn = _BOUND_VOICE_TURN.get()
        if bound_turn is None and not from_voice:
            return
        prompt_key = (prompt or "").strip()
        reply_stripped = (full_reply or "").strip()
        tagged_in_reply = parse_tchiko_response_tag(full_reply)
        engine_resp = None if bound_turn is not None else getattr(getattr(self, "engine", None), "last_tchiko_response", None)

        turn_ack = None
        turn_stream = None
        has_remaining_turns = False
        matched_entry: Optional[dict[str, Any]] = None
        chosen_tagged: Optional[object] = tagged_in_reply
        speech_suppressed = False

        with self._get_brief_state_lock():
            turns = self._get_voice_turns_locked()
            if bound_turn is not None:
                for idx, item in enumerate(turns):
                    if item is bound_turn:
                        del turns[idx]
                        break
                bound_turn["completed"] = True
                matched_entry = bound_turn
            elif from_voice and turns:
                matched_entry = self._pop_matching_voice_turn_locked(
                    turns, prompt_key, tagged_in_reply, engine_resp, reply_stripped
                )
                if matched_entry is not None:
                    matched_entry["completed"] = True
            self._sync_brief_state_attrs_locked(turns)
            has_remaining_turns = bool(turns)

            if matched_entry is not None:
                speech_suppressed = bool(
                    matched_entry.get("stream_cancelled") or matched_entry.get("speech_muted")
                )
                already_spoken = bool(matched_entry["spoken"] or speech_suppressed)
                brief_requested = bool(matched_entry["brief_requested"] or wants_live_brief_or_followup(prompt))
                turn_ack = matched_entry.get("ack_cancel")
                turn_stream = matched_entry.get("stream")
                matched_entry["stream"] = None
            else:
                if not turns:
                    already_spoken = bool(getattr(self, "_tchiko_response_spoken", False))
                    if already_spoken:
                        self._tchiko_response_spoken = False
                else:
                    already_spoken = False
                brief_requested = bool(from_voice and wants_live_brief_or_followup(prompt))

            speak_turn_id: Optional[int] = matched_entry.get("turn_id") if matched_entry is not None else None
            speak_cancel_epoch = int(getattr(self, "_voice_stream_cancel_epoch", 0) or 0)
            speak_live_turn = int(getattr(self, "_live_voice_turn", 0) or 0)
            voice_was_active = bool(getattr(getattr(self, "voice_engine", None), "is_active", False))

            if bound_turn is None:
                suppressed = self._get_suppressed_resp_refs_locked()
                retired = self._get_retired_resp_refs_locked()

                will_speak = (
                    not already_spoken
                    and (from_voice or self.voice_engine.is_active)
                    and (brief_requested or should_speak_live_action(self.config.data, "speak_completions"))
                )

                if not will_speak:
                    if tagged_in_reply is not None:
                        t_text = str(getattr(tagged_in_reply, "text", "") or "").strip()
                        for r in list(suppressed):
                            if str(getattr(r, "text", "") or "").strip() == t_text:
                                self._retire_resp_locked(r)
                        if engine_resp is not None and str(getattr(engine_resp, "text", "") or "").strip() == t_text:
                            self._retire_resp_locked(engine_resp)
                    elif from_voice and not reply_stripped:
                        if engine_resp is not None and (
                            any(r is engine_resp for r in suppressed) or not any(t["brief_requested"] for t in turns)
                        ):
                            self._retire_resp_locked(engine_resp)
                        elif suppressed:
                            self._retire_resp_locked(suppressed[-1])
                else:
                    if chosen_tagged is not None:
                        t_text = str(getattr(chosen_tagged, "text", "") or "").strip()
                        for r in list(suppressed):
                            if str(getattr(r, "text", "") or "").strip() == t_text:
                                self._retire_resp_locked(r)
                        if engine_resp is not None and str(getattr(engine_resp, "text", "") or "").strip() == t_text:
                            self._retire_resp_locked(engine_resp)
                    else:
                        if (
                            (not reply_stripped or any(not t["brief_requested"] for t in turns))
                            and len(suppressed) > 1
                            and engine_resp is suppressed[-1]
                        ):
                            candidate = suppressed.popleft()
                            if not any(r is candidate for r in retired):
                                chosen_tagged = candidate
                                self._retire_resp_locked(candidate)
                        if chosen_tagged is None and engine_resp is not None and not any(r is engine_resp for r in retired):
                            chosen_tagged = engine_resp
                            self._retire_resp_locked(engine_resp)
                        elif chosen_tagged is None and not reply_stripped and suppressed:
                            while suppressed:
                                candidate = suppressed.popleft()
                                if not any(r is candidate for r in retired):
                                    chosen_tagged = candidate
                                    self._retire_resp_locked(candidate)
                                    break

        if matched_entry is not None:
            if turn_ack is not None:
                turn_ack.set()
                if getattr(self, "_ack_cancel_event", None) is turn_ack:
                    self._ack_cancel_event = None
            if not has_remaining_turns:
                self.voice_engine.set_agent_busy(False)
            if turn_stream is not None:
                with self._get_brief_state_lock():
                    if getattr(self, "_active_voice_stream", None) is turn_stream:
                        self._active_voice_stream = None
                        self._active_voice_stream_turn_id = None
                if speech_suppressed:
                    try:
                        turn_stream.cancel()
                    except Exception:
                        pass
                elif turn_stream.finish():
                    return
        elif bound_turn is None and (from_voice or not has_remaining_turns):
            ack_ev = getattr(self, "_ack_cancel_event", None)
            if ack_ev is not None:
                ack_ev.set()
                self._ack_cancel_event = None
            if not has_remaining_turns:
                self.voice_engine.set_agent_busy(False)
            stream = None
            if not has_remaining_turns:
                with self._get_brief_state_lock():
                    stream = getattr(self, "_active_voice_stream", None)
                    if stream is not None:
                        self._active_voice_stream = None
                        self._active_voice_stream_turn_id = None
            if stream is not None and stream.finish():
                return

        if already_spoken:
            return

        if not (from_voice or self.voice_engine.is_active):
            return
        if not (brief_requested or should_speak_live_action(self.config.data, "speak_completions")):
            return

        def _can_speak_done_locked() -> bool:
            if getattr(self, "_quitting", False):
                return False
            if getattr(getattr(self, "live_mode", None), "is_active", True) is False:
                return False
            if voice_was_active and not getattr(getattr(self, "voice_engine", None), "is_active", True):
                return False
            mute_check_tid = speak_turn_id if matched_entry is not None else (getattr(self, "_live_voice_turn", 0) or None)
            if _voice_turn_is_muted_locked(self, mute_check_tid):
                return False
            if int(getattr(self, "_voice_stream_cancel_epoch", 0) or 0) != speak_cancel_epoch:
                return False
            if int(getattr(self, "_live_voice_turn", 0) or 0) != speak_live_turn:
                return False
            if matched_entry is not None and (
                matched_entry.get("speech_muted") or matched_entry.get("stream_cancelled")
            ):
                return False
            return True

        with self._get_brief_state_lock():
            if not _can_speak_done_locked():
                return

        if chosen_tagged is not None and getattr(chosen_tagged, "text", "").strip():
            self._on_tchiko_response_ready(
                chosen_tagged,
                force_speak=True,
                expected_live_turn=speak_live_turn,
                expected_cancel_epoch=speak_cancel_epoch,
            )
            return

        if not reply_stripped:
            return

        def _speak_done() -> None:
            summary = self.voice_engine.generate_done_summary(prompt, full_reply)
            if not summary:
                return
            with self._get_brief_state_lock():
                if not _can_speak_done_locked():
                    return
            ve = getattr(self, "voice_engine", None)
            if ve is None:
                return
            ve.speak(summary, blocking=False, interrupt=bool(getattr(ve, "is_speaking", False)))

        threading.Thread(target=_speak_done, daemon=True, name="tchiko-voice-done").start()

    def quit(self) -> None:
        with self._get_brief_state_lock():
            self._quitting = True
        cfg = getattr(self, "config", None)
        unsub = getattr(cfg, "unsubscribe", None)
        if callable(unsub):
            try:
                unsub(self._on_voice_config_sync)
            except Exception:
                pass
        if hasattr(self, "virtual_cursor"):
            self.virtual_cursor.destroy()
        if hasattr(self, "live_mode"):
            self.live_mode.stop()
        stream = None
        with self._get_brief_state_lock():
            self._quitting = True
            self._live_voice_turn = int(getattr(self, "_live_voice_turn", 0) or 0) + 1
            self._voice_stream_cancel_epoch = int(getattr(self, "_voice_stream_cancel_epoch", 0) or 0) + 1
            self._voice_speech_mute_turn = 0
            self._voice_zero_turn_muted = False
            turns = self._get_voice_turns_locked()
            for item in turns:
                item["stream_cancelled"] = True
                item["speech_muted"] = True
                item["completed"] = True
                item["stream"] = None
                item_ack = item.get("ack_cancel")
                if item_ack is not None:
                    item_ack.set()
            turns.clear()
            self._get_suppressed_resp_refs_locked().clear()
            self._get_retired_resp_refs_locked().clear()
            self._sync_brief_state_attrs_locked(turns)
            stream = getattr(self, "_active_voice_stream", None)
            self._active_voice_stream = None
            self._active_voice_stream_turn_id = None
            self._tchiko_response_spoken = False
            ack_ev = getattr(self, "_ack_cancel_event", None)
            if ack_ev is not None:
                ack_ev.set()
                self._ack_cancel_event = None
        if stream is not None:
            try:
                stream.cancel()
            except Exception:
                pass
        pool = getattr(self, "_direct_dispatch_pool", None)
        if pool is not None:
            pool.shutdown()
        if hasattr(self, "engine") and hasattr(self.engine, "desktop_agent"):
            self.engine.desktop_agent.shutdown()
        if hasattr(self, "engine") and hasattr(self.engine, "shutdown"):
            self.engine.shutdown()
        if hasattr(self, "remote_service"):
            self.remote_service.stop()
        if hasattr(self, "watchdog"):
            self.watchdog.stop()
        if hasattr(self, "Gtk"):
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
        default=config.get_env("TCHIKO_RC_PUBLIC_URL") or None,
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
        default=config.get_env("TCHIKO_RC_TLS_CERT") or None,
        help="Path to a custom TLS certificate PEM file for Tchiko RC (e.g. Let's Encrypt fullchain.pem)",
    )
    parser.add_argument(
        "--rc-tls-key",
        type=str,
        default=config.get_env("TCHIKO_RC_TLS_KEY") or None,
        help="Path to a custom TLS private key PEM file for Tchiko RC (e.g. Let's Encrypt privkey.pem)",
    )
    parser.add_argument(
        "--rc-tunnel",
        action="store_true",
        default=(config.get_env("TCHIKO_RC_TUNNEL", "") or "").strip().lower() in ("1", "true", "yes", "on"),
        help="Expose Tchiko RC outside the local network using Cloudflare Tunnel (cloudflared)",
    )
    parser.add_argument(
        "--rc-tunnel-token",
        type=str,
        default=config.get_env("CLOUDFLARE_TUNNEL_TOKEN") or config.get_env("TCHIKO_CF_TUNNEL_TOKEN") or None,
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
        config.set_env("TCHIKO_RC_TLS_CERT", args.rc_tls_cert)
    if args.rc_tls_key:
        config.set_env("TCHIKO_RC_TLS_KEY", args.rc_tls_key)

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
