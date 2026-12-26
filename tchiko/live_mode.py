"""Unified Live Mode Controller for Tchiko Assistant (`tchiko/live_mode.py`).

Unifies Tchiko's four live interaction capabilities into one cohesive **Live Mode**:
1. **Live Voice Mode** — Continuous hands-free VAD + STT + TTS + barge-in (`TchikoVoiceEngine`).
2. **Live Screen Stream** — Persistent PipeWire ScreenCast + GStreamer rolling JPEG buffer (`LiveScreenStream`).
3. **Look at My Screen** — Instant `<1ms` RAM frame inspection via local vision (`analyze_screen`).
4. **Desktop Control** — Fast AT-SPI + `/dev/uinput` + Live Vision control (`DesktopVisionAgent`).

Also provides `detect_execution_mode(prompt)` so Live Mode strictly respects when
the user asks for a specific approach (e.g. "using the mouse cursor" vs "via command line")
while letting the Antigravity SDK choose the fastest approach otherwise.
"""

from __future__ import annotations

import logging
import re
import threading
from typing import TYPE_CHECKING, Callable, Optional, Tuple

from .live_config import apply_voice_enabled, should_use_virtual_red_cursor

_log = logging.getLogger("tchiko.live_mode")

if TYPE_CHECKING:
    from .config_manager import ConfigManager
    from .desktop_agent import DesktopVisionAgent
    from .voice_engine import TchikoVoiceEngine


_EXPLICIT_MOUSE_RE = re.compile(
    r"\b(?:"
    r"(?:using|with|via|by)\s+(?:my\s+|the\s+)?(?:mouse|cursor|gui|desktop\s+control)"
    r"|use\s+(?:my\s+|the\s+)?(?:mouse|cursor|desktop)"
    r"|control\s+(?:my\s+|the\s+)?(?:mouse|cursor|desktop)"
    r"|move\s+(?:my\s+|the\s+)?(?:mouse|cursor)"
    r"|click\s+(?:on\s+)?(?:the\s+)?"
    r"|double\s+click"
    r"|right\s+click"
    r"|visually\s+(?:open|click|navigate|type|scroll)"
    r")\b",
    re.IGNORECASE,
)

_EXPLICIT_CLI_RE = re.compile(
    r"\b(?:"
    r"(?:using|with|via|by|from|in)\s+(?:the\s+)?(?:command\s*line|cli|terminal|bash|shell)"
    r"|run\s+(?:a\s+)?(?:shell|bash|terminal)\s+command"
    r")\b",
    re.IGNORECASE,
)

_LOOK_SCREEN_RE = re.compile(
    r"\b(?:look\s+at|check|see|inspect|read|what(?:'s| is)\s+on)\s+(?:my\s+)?screen\b",
    re.IGNORECASE,
)


def detect_execution_mode(prompt: str) -> str:
    """Detect whether the user explicitly requested a specific execution method.

    Returns one of:
    - ``"mouse"``: User explicitly asked for mouse/cursor/visual GUI control.
    - ``"cli"``: User explicitly asked for command line / terminal / bash / CLI.
    - ``"screen"``: User asked to look at / inspect / read their screen.
    - ``"auto"``: No explicit method specified; let Antigravity SDK pick the fastest approach.
    """
    text = (prompt or "").strip()
    if not text:
        return "auto"
    if _EXPLICIT_MOUSE_RE.search(text):
        return "mouse"
    if _EXPLICIT_CLI_RE.search(text):
        return "cli"
    if _LOOK_SCREEN_RE.search(text):
        return "screen"
    return "auto"


def strip_execution_mode_hint(prompt: str) -> str:
    """Remove trailing method hints like 'using the mouse cursor' or 'via command line' for cleaner goal text."""
    cleaned = re.sub(
        r"\s*(?:using|with|via|by|from|in)\s+(?:my\s+|the\s+)?"
        r"(?:mouse(?:\s+cursor)?|cursor|gui|desktop\s+control|command\s*line|cli|terminal|bash|shell)\s*[.!?]*$",
        "",
        (prompt or "").strip(),
        flags=re.IGNORECASE,
    ).strip()
    return cleaned or (prompt or "").strip()


class LiveModeController:
    """Coordinates Live Voice, Live Screen Stream, Screen Vision, and Desktop Control as one feature."""

    def __init__(
        self,
        config: "ConfigManager",
        voice_engine: "TchikoVoiceEngine",
        desktop_agent: "DesktopVisionAgent",
        on_state_change: Optional[Callable[[str, str], None]] = None,
        on_warm_agent: Optional[Callable[[], object]] = None,
    ) -> None:
        self.config = config
        self.voice_engine = voice_engine
        self.desktop_agent = desktop_agent
        self.on_state_change = on_state_change
        self.on_warm_agent = on_warm_agent

        self._lock = threading.Lock()
        self._startup_lock = threading.Lock()
        self._startup_owner: Optional[int] = None
        self._active = False
        self._arm_token = 0
        self._voice_state = "off"
        self._voice_detail = ""
        self._vision_active = False
        self._controlling = False
        self._control_detail = ""
        self._unified_state = "off"
        self._unified_detail = "Live Mode off"
        self._subscribers: list[Callable[[str, str], None]] = []
        self.upgrade = None
        try:
            from .live_upgrade import LiveUpgradeRuntime

            self.upgrade = LiveUpgradeRuntime(config)
            self.upgrade.desktop_agent = desktop_agent
            voice_engine.on_partial_transcript = self._on_partial_transcript
            voice_engine.on_speech_onset = self._on_speech_onset
            voice_engine.live_upgrade = self.upgrade
            voice_engine.speech_timer = self.upgrade.speech_timer
        except Exception:
            self.upgrade = None

    def subscribe(self, callback: Callable[[str, str], None]) -> None:
        """Register an observer notified with `(state, detail)` on every Live Mode state update."""
        with self._lock:
            if callback not in self._subscribers:
                self._subscribers.append(callback)

    def unsubscribe(self, callback: Callable[[str, str], None]) -> None:
        """Unregister a previously subscribed state observer."""
        with self._lock:
            if callback in self._subscribers:
                self._subscribers.remove(callback)

    def status_snapshot(self) -> dict:
        """Return a thread-safe snapshot of unified Live Mode runtime state."""
        with self._lock:
            active = self._active
            state = self._unified_state
            detail = self._unified_detail
            control_detail = self._control_detail
            vis_flag = self._vision_active
            ctrl_flag = self._controlling
        return {
            "active": bool(active),
            "state": state,
            "detail": detail,
            "voice_active": bool(self.is_voice_active),
            "vision_active": bool(vis_flag or self.desktop_agent.is_live_vision_running),
            "controlling": bool(ctrl_flag or self.desktop_agent.is_active),
            "control_detail": control_detail,
        }

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def is_voice_active(self) -> bool:
        return self.voice_engine.is_active

    @property
    def is_vision_active(self) -> bool:
        return self._vision_active or self.desktop_agent.is_live_vision_running

    @property
    def is_controlling(self) -> bool:
        return self._controlling or self.desktop_agent.is_active

    def _emit_unified_state(self) -> None:
        with self._lock:
            active = self._active
            controlling = self._controlling
            control_detail = self._control_detail
            v_state = self._voice_state
            v_detail = self._voice_detail
            vis_active = self._vision_active

        if not active and not controlling:
            state, detail = "off", "Live Mode off"
        elif controlling:
            state = "controlling"
            detail = control_detail or "Controlling desktop…"
        elif v_state in ("hearing", "transcribing", "speaking", "error"):
            state = v_state
            detail = v_detail or v_state.capitalize()
        elif active:
            state = "listening"
            if vis_active:
                detail = "Live · Listening & Watching"
            else:
                detail = v_detail or "Live · Listening…"
        else:
            state, detail = "off", "Live Mode off"

        with self._lock:
            self._unified_state = state
            self._unified_detail = detail
            subs = list(self._subscribers)

        try:
            from .live_monitor import record_live_step

            if state not in ("hearing", "transcribing", "speaking"):
                record_live_step("LIVE", detail or state)
        except Exception:
            pass
        if self.on_state_change is not None:
            try:
                self.on_state_change(state, detail)
            except Exception:
                pass
        for cb in subs:
            try:
                cb(state, detail)
            except Exception:
                pass

    def on_voice_state_update(self, state: str, detail: str = "") -> None:
        """Bridge voice engine state updates into the unified Live Mode state."""
        with self._lock:
            self._voice_state = state
            self._voice_detail = detail
        self._emit_unified_state()

    def on_vision_state_update(self, active: bool, _detail: str = "") -> None:
        """Bridge LiveScreenStream state updates into the unified Live Mode state."""
        with self._lock:
            if not self._active:
                self._vision_active = False
            else:
                self._vision_active = bool(active)
        self._emit_unified_state()

    def on_desktop_control_update(self, active: bool, detail: str = "") -> None:
        """Bridge DesktopVisionAgent active state updates into the unified Live Mode state."""
        with self._lock:
            self._controlling = bool(active)
            self._control_detail = detail
        self._emit_unified_state()

    def _startup_held_by_this_thread(self) -> bool:
        return self._startup_owner == threading.get_ident()

    def start(
        self, *, background: bool = False, on_started: Optional[Callable[[], None]] = None,
    ) -> Tuple[bool, str]:
        """Enable unified Live Mode: start Live Voice + arm Live Screen Stream & Desktop Control."""
        # stop_live() can notify config listeners, which may call start() again
        # on this same thread while the startup lock is already held.
        if self._startup_held_by_this_thread():
            return self._active, "Live Mode startup already in progress"
        with self._lock:
            if self._active:
                return True, "Live Mode already active"
            self._active = True
            self._arm_token += 1
            arm_token = self._arm_token
            apply_voice_enabled(self.config.data, True)

        # Publish intent before returning to GTK. A second click or quit can
        # immediately invalidate this request even if its worker hasn't run.
        if background:
            threading.Thread(
                target=self._finish_start, args=(arm_token, on_started), daemon=True, name="tchiko-live-start",
            ).start()
            return True, "Live Mode starting"
        return self._finish_start(arm_token, on_started)

    def _finish_start(self, arm_token: int, on_started: Optional[Callable[[], None]]) -> Tuple[bool, str]:
        with self._startup_lock:
            # If a queued start never ran, it has nothing to unwind. Leave
            # teardown to the stop that superseded it.
            if arm_token != self._arm_token:
                return False, "Live Mode start superseded"
            self._startup_owner = threading.get_ident()
            try:
                result = self._start_locked(arm_token)
                if result[0] and on_started and self._active and arm_token == self._arm_token:
                    on_started()
                return result
            finally:
                self._startup_owner = None

    def _start_locked(self, arm_token: int) -> Tuple[bool, str]:
        stale = self._startup_interrupted(arm_token)
        if stale is not None:
            return stale
        if self.upgrade is not None:
            try:
                self.upgrade.kill.reset()
            except Exception:
                _log.debug("live upgrade kill-switch reset failed", exc_info=True)

        self.config.save(notify=False)
        stale = self._startup_interrupted(arm_token)
        if stale is not None:
            return stale

        try:
            from .gemini_speech import reset_gemini_speech_backoff
            from .model_probe_cache import invalidate_model_probe_cache

            invalidate_model_probe_cache()
            reset_gemini_speech_backoff()
        except Exception:
            _log.debug("model probe cache reset failed", exc_info=True)
        # Overlap WarmAgySession prewarm with upgrade/VAD/mic startup so the
        # first spoken command meets an already-warming or warm agent.
        self._trigger_warm_agent()
        # Start the upgrade before the microphone. Speech onset binds the
        # generation from begin_utterance, and that call does not advance the
        # generation until start() has run. Starting the mic first lets the
        # first utterance tag partials with the pre-start generation, which
        # start() then replaces.
        if self.upgrade is not None:
            try:
                self.upgrade.start()
                self.upgrade.desktop_agent = self.desktop_agent
                self.desktop_agent.live_upgrade = self.upgrade
                self.voice_engine.live_upgrade = self.upgrade
                self.voice_engine.speech_timer = self.upgrade.speech_timer
            except Exception:
                _log.warning("live upgrade start failed; continuing without upgrade services", exc_info=True)
        stale = self._startup_interrupted(arm_token)
        if stale is not None:
            return stale
        voice_ok = self.voice_engine.start_live()
        stale = self._startup_interrupted(arm_token)
        if stale is not None:
            return stale

        # Arm PipeWire Live Screen Stream + persistent /dev/uinput off-thread so startup is instant.
        def _arm_vision() -> None:
            if not self._active or arm_token != self._arm_token:
                return
            ok = False
            try:
                result = self.desktop_agent.arm_live_vision()
                if isinstance(result, tuple) and result:
                    ok = bool(result[0])
                else:
                    ok = bool(result)
            except Exception:
                _log.warning("live vision arm failed", exc_info=True)
                ok = False
            # Stop can land while ScreenCast is still waiting on the portal.
            # A newer start owns the stream; only disarm if Live Mode is still off.
            if arm_token != self._arm_token:
                if not self._active:
                    try:
                        self.desktop_agent.disarm_live_vision()
                    except Exception:
                        _log.debug("late live vision disarm failed", exc_info=True)
                return
            if not self._active:
                try:
                    self.desktop_agent.disarm_live_vision()
                except Exception:
                    _log.debug("late live vision disarm failed", exc_info=True)
                return
            if ok and self.upgrade is not None:
                try:
                    self.upgrade.prefer_screen_stream(self.desktop_agent.screen_stream)
                except Exception:
                    _log.debug("vision ring stream handoff failed", exc_info=True)
            with self._lock:
                if not self._active or arm_token != self._arm_token:
                    publish = False
                else:
                    self._vision_active = bool(ok or (self.upgrade is not None and self.upgrade.ring.is_running))
                    publish = True
            if not publish:
                if not self._active:
                    try:
                        self.desktop_agent.disarm_live_vision()
                    except Exception:
                        _log.debug("late live vision disarm failed", exc_info=True)
                return
            self._emit_unified_state()

        threading.Thread(target=_arm_vision, daemon=True, name="tchiko-live-arm").start()
        try:
            if should_use_virtual_red_cursor(self.config.data):
                self.desktop_agent._controller.preserve_system_pointer = True
                self.desktop_agent._controller._emit_cursor("show", 0.5, 0.5, "live")
        except Exception:
            _log.debug("live-mode red cursor show failed", exc_info=True)
        self._emit_unified_state()

        if voice_ok:
            return True, "Live Mode active (Voice + Screen Stream + Desktop Control)"
        return False, "Microphone recorder unavailable; Live Screen & Desktop Control remain ready"

    def _startup_interrupted(self, arm_token: int) -> Optional[Tuple[bool, str]]:
        """Undo a start that stop() or a newer start invalidated after the lock was released."""
        with self._lock:
            if self._active and arm_token == self._arm_token:
                return None
            if self._active:
                return False, "Live Mode start superseded"
            # stop_live() can notify config listeners on this same thread.
            apply_voice_enabled(self.config.data, False)
        self.config.save(notify=False)
        try:
            self.voice_engine.stop_live()
        except Exception:
            _log.debug("interrupted Live Mode voice stop failed", exc_info=True)
        if self.upgrade is not None:
            try:
                self.upgrade.stop()
            except Exception:
                _log.debug("interrupted Live Mode upgrade stop failed", exc_info=True)
        try:
            self.desktop_agent.cancel()
            self.desktop_agent.disarm_live_vision()
        except Exception:
            _log.debug("interrupted Live Mode vision stop failed", exc_info=True)
        return False, "Live Mode stopped during startup"

    def stop(self, *, background: bool = False) -> None:
        """Disable unified Live Mode: stop Live Voice, Live Screen Stream, and any desktop control."""
        if self._startup_held_by_this_thread():
            return
        with self._lock:
            self._active = False
            self._arm_token += 1
            stop_token = self._arm_token
            self._controlling = False
            self._vision_active = False
            self._voice_state = "off"
            self._voice_detail = "Live Mode off"
            apply_voice_enabled(self.config.data, False)

        # Trip the kill switch before config I/O so a partial that already
        # passed the _active check cannot launch after stop begins.
        if self.upgrade is not None:
            try:
                self.upgrade.kill.trip("live-mode-stop")
            except Exception:
                _log.warning("live upgrade kill-switch trip failed", exc_info=True)
        invalidate = getattr(self.voice_engine, "invalidate_live_session", None)
        if callable(invalidate):
            try:
                invalidate()
            except Exception:
                _log.debug("live session invalidate failed", exc_info=True)

        if background:
            threading.Thread(
                target=self._finish_stop, args=(stop_token,), daemon=True, name="tchiko-live-stop",
            ).start()
        else:
            self._finish_stop(stop_token)

    def _finish_stop(self, stop_token: int) -> None:
        with self._startup_lock:
            self._startup_owner = threading.get_ident()
            try:
                self._stop_locked(stop_token)
            finally:
                self._startup_owner = None

    def _stop_locked(self, stop_token: int) -> None:
        with self._lock:
            superseded = self._active or self._arm_token != stop_token
        if superseded:
            return
        self.config.save(notify=False)

        if self.upgrade is not None:
            try:
                self.upgrade.stop()
            except Exception:
                _log.warning("live upgrade stop failed", exc_info=True)
        self.desktop_agent.cancel()
        self.desktop_agent.disarm_live_vision()
        try:
            self.desktop_agent._controller.preserve_system_pointer = bool(
                self.config.data.get("desktop_control", {}).get("show_virtual_cursor", False)
            )
            if not should_use_virtual_red_cursor(self.config.data):
                self.desktop_agent._controller._emit_cursor("hide", 0.5, 0.5, "")
        except Exception:
            _log.debug("live-mode red cursor hide failed", exc_info=True)
        self.voice_engine.stop_live()
        self._emit_unified_state()

    def _trigger_warm_agent(self) -> None:
        cb = self.on_warm_agent
        if cb is None or not self._active:
            return
        try:
            cb()
        except Exception:
            _log.debug("live mode agent prewarm failed", exc_info=True)

    def _on_speech_onset(self) -> None:
        if not self._active:
            return
        self._trigger_warm_agent()
        if self.upgrade is None:
            return
        try:
            self.upgrade.warm_speech_onset()
        except Exception:
            _log.debug("speech onset upgrade hook failed", exc_info=True)

    def _on_partial_transcript(self, text: str, generation: Optional[int] = None) -> None:
        cleaned = (text or "").strip()
        if cleaned:
            try:
                from .live_monitor import record_live_step

                record_live_step("STT", f"Partial: {cleaned}")
            except Exception:
                pass
        if self.upgrade is None or not self._active:
            return
        try:
            self.upgrade.on_partial_transcript(text, generation)
        except Exception:
            _log.debug("partial transcript upgrade hook failed", exc_info=True)

    def toggle(self) -> bool:
        """Toggle unified Live Mode on or off; returns the new active state."""
        if self._active:
            self.stop()
            return False
        ok, _ = self.start()
        return ok or self._active
