"""Coordinator for the live-mode upgrade stack.

Wires streaming STT, Silero VAD, clone TTS, the diff-gated vision ring,
early-start, 3-tier routing, telemetry, semantic memory, and guardrails
into the existing Live Mode entry points.
"""

from __future__ import annotations

import logging
import threading
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Optional

_log = logging.getLogger("tchiko.live_upgrade")

from .early_start import EarlyStartController, classify_early_start
from .live_action_timer import SpeechToActionTimer
from .live_guardrails import KillSwitch, VerbalConfirmGate, bind_kill_hotkey, enable_pyautogui_failsafe, guard_action
from .model_probe_cache import invalidate_model_probe_cache
from .live_reflection import IdleReflectionScheduler
from .live_router import LiveRouter
from .live_telemetry import LiveTelemetryStore, OutcomeTimer, normalize_intent
from .system_tools import redact_secrets
from .live_verify import CorrectionWindow, verify_outcome
from .semantic_memory import SemanticMemory
from .vision_ring import DiffGatedRingBuffer


class LiveUpgradeRuntime:
    """Process-local live-mode upgrade services."""

    def __init__(
        self,
        config: Any,
        *,
        telemetry_path: Optional[Path] = None,
        memory_path: Optional[Path] = None,
        on_reticle: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.config = config
        self.telemetry = LiveTelemetryStore(telemetry_path) if telemetry_path else LiveTelemetryStore()
        self.memory = SemanticMemory(memory_path) if memory_path else SemanticMemory()
        self.router = LiveRouter(self.telemetry)
        # The voice listener loads Silero on demand. Do not create a second
        # ONNX session (and its CPU thread pool) when constructing the UI.
        live_cfg = (getattr(config, "data", {}) or {}).get("live_mode") or {}
        try:
            fps = float(live_cfg.get("vision_fps") or 4.0)
        except (TypeError, ValueError):
            fps = 4.0
        self.ring = DiffGatedRingBuffer(fps=fps)
        self.kill = KillSwitch()
        self.confirm = VerbalConfirmGate()
        self.corrections = CorrectionWindow()
        self.early = EarlyStartController(on_reticle=on_reticle)
        self.speech_timer = SpeechToActionTimer()
        self.last_speech_to_action: Optional[Dict[str, Any]] = None
        self.desktop_agent = None
        self.reflect = IdleReflectionScheduler(self.telemetry)
        self._on_reticle = on_reticle
        self._started = False
        self._hotkey_bound = False
        self._partials_open = True
        self._utterance_gen = 0
        self._partial_seq = 0
        self._applied_partial_seq = 0
        self._applied_partial_gen = 0
        self._lock = threading.Lock()
        # Held across early-start launches. The microphone loop must not wait on it.
        self._launch_lock = threading.Lock()
        enable_pyautogui_failsafe()

    @property
    def utterance_gen(self) -> int:
        """Generation of the utterance that may currently fire an early-start plan."""
        return int(self._utterance_gen)

    def prefer_screen_stream(self, screen_stream: Any) -> None:
        """Feed the diff-gated ring from PipeWire when Live ScreenCast is already running."""
        if screen_stream is None or not bool(getattr(screen_stream, "is_running", False)):
            return
        from .vision_ring import capturer_from_screen_stream

        self.ring.set_capturer(capturer_from_screen_stream(screen_stream))

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True
            self._partials_open = True
            # Generations stay monotonic across restarts. A stale release from the
            # previous session must not treat the new session's plan as older.
            self._utterance_gen += 1
            self._partial_seq = 0
            self._applied_partial_seq = 0
            self._applied_partial_gen = int(self._utterance_gen)
            self.early.set_utterance_gen(self._utterance_gen)
        self.kill.reset()
        self.ring.start()
        self.reflect.start()
        if threading.current_thread() is threading.main_thread():
            self._bind_hotkey()
        else:
            try:
                from gi.repository import GLib
            except ImportError:
                return
            GLib.idle_add(self._bind_hotkey)

    def _bind_hotkey(self) -> None:
        if self._started and not self._hotkey_bound:
            self._hotkey_bound = bind_kill_hotkey(self.kill, on_trip=self._on_kill_hotkey)

    def _on_kill_hotkey(self) -> None:
        """Abort in-flight desktop input when the global kill hotkey fires."""
        agent = self.desktop_agent
        if agent is None:
            return
        try:
            agent.cancel()
        except Exception:
            _log.debug("kill-hotkey desktop cancel failed", exc_info=True)

    def stop(self) -> None:
        with self._launch_lock:
            with self._lock:
                self._started = False
                self._partials_open = False
            self.early.reset()
        invalidate_model_probe_cache()
        self.ring.stop()
        self.reflect.stop()
        self.confirm = VerbalConfirmGate()

    def _live_cfg(self) -> Dict[str, Any]:
        """Return the current `live_mode` settings mapping."""
        return (getattr(self.config, "data", {}) or {}).get("live_mode") or {}

    def _telemetry_enabled(self) -> bool:
        """Return True when live-mode outcome telemetry is enabled."""
        return bool(self._live_cfg().get("telemetry", True))

    def _desktop_automation_allowed(self) -> bool:
        checker = getattr(self.config, "can_execute_capability", None)
        if not callable(checker):
            return False
        try:
            return bool(checker("desktop_automation"))
        except Exception:
            _log.debug("desktop_automation capability check failed", exc_info=True)
            return False

    def begin_utterance(self) -> int:
        """Advance the utterance generation and reopen partials.

        This only takes the short state lock, so the microphone loop can bind a
        new utterance without waiting for an in-flight early-start action.
        """
        with self._lock:
            if not self._started:
                return int(self._utterance_gen)
            # Advance even after the kill hotkey. Listening can continue, and a
            # frozen generation would make the next distinct command look like a
            # duplicate of the last accepted transcript.
            self._utterance_gen += 1
            self._partials_open = not bool(self.kill.tripped)
            self._partial_seq = 0
            self._applied_partial_seq = 0
            self._applied_partial_gen = int(self._utterance_gen)
            self.early.set_utterance_gen(self._utterance_gen)
            return int(self._utterance_gen)

    def _onset_still_live(self) -> bool:
        """True while Live Mode may still warm vision or show the red cursor."""
        return bool(self._started) and not bool(self.kill.tripped)

    def _partial_is_current_locked(self, generation: int) -> bool:
        """True when ``generation`` may still update agreement or launch. Caller holds ``_lock``."""
        return (
            bool(self._started)
            and not bool(self.kill.tripped)
            and bool(self._partials_open)
            and int(generation) == int(self._utterance_gen)
        )

    def _hide_onset_cursor(self) -> None:
        """Undo a speech-onset cursor show that lost a race with stop."""
        agent = self.desktop_agent
        if agent is None:
            return
        try:
            agent._controller.preserve_system_pointer = False
            agent._controller._emit_cursor("hide", 0.5, 0.5, "")
        except Exception:
            _log.debug("speech-onset red cursor hide failed", exc_info=True)

    def warm_speech_onset(self) -> None:
        """Warm vision and the red cursor after an utterance has already begun."""
        if not self._onset_still_live():
            return
        self.reflect.touch()
        try:
            self.ring.latest()
        except Exception:
            _log.debug("speech-onset vision touch failed", exc_info=True)
        if not self._onset_still_live():
            return
        if self._on_reticle is not None:
            try:
                self._on_reticle("listening")
            except Exception:
                _log.debug("speech-onset reticle failed", exc_info=True)
        agent = self.desktop_agent
        from .live_config import should_use_virtual_red_cursor

        if agent is not None and should_use_virtual_red_cursor(getattr(self.config, "data", None) or {}):
            try:
                if not self._onset_still_live():
                    return
                agent._controller.preserve_system_pointer = True
                if not self._onset_still_live():
                    self._hide_onset_cursor()
                    return
                agent._controller._emit_cursor("show", 0.5, 0.5, "live")
                if not self._onset_still_live():
                    self._hide_onset_cursor()
            except Exception:
                _log.debug("speech-onset red cursor show failed", exc_info=True)

    def on_speech_onset(self) -> None:
        """Begin the next utterance and warm vision as soon as the user starts talking."""
        if not self._started or self.kill.tripped:
            return
        self.begin_utterance()
        self.warm_speech_onset()

    def on_partial_transcript(
        self, text: str, generation: Optional[int] = None
    ) -> Optional[Dict[str, str]]:
        live_cfg = self._live_cfg()
        if not bool(live_cfg.get("early_start", True)):
            return None
        if not self._started or self.kill.tripped:
            return None
        if not self._desktop_automation_allowed():
            return None
        self.reflect.touch()
        # Stamp arrival order before classification. Classification stays off the
        # state lock, and a slower older partial must not apply after a newer one.
        with self._lock:
            if not self._started or self.kill.tripped:
                return None
            if not bool(self._live_cfg().get("early_start", True)):
                return None
            if not self._partials_open:
                return None
            if generation is not None and int(generation) != int(self._utterance_gen):
                return None
            self._partial_seq += 1
            partial_seq = int(self._partial_seq)
            partial_gen = int(self._utterance_gen if generation is None else generation)
        # Classify before the state lock. Executable lookup can stall, and the
        # microphone loop must still be able to bind the next utterance.
        classified = classify_early_start(text)
        # Launch lock is separate from the state lock so speech onset can bind a
        # new utterance while an early action is still running. stop() takes the
        # launch lock before returning, so a launch cannot land after stop.
        with self._launch_lock:
            with self._lock:
                if not self._started or self.kill.tripped:
                    return None
                if not bool(self._live_cfg().get("early_start", True)):
                    return None
                if not self._partials_open:
                    return None
                if generation is not None and int(generation) != int(self._utterance_gen):
                    return None
                if partial_gen != int(self._utterance_gen):
                    return None
                # A newer partial may still be classifying. Arrival order, not
                # classification finish order, decides which partial may apply.
                if partial_seq != int(self._partial_seq):
                    return None
                if (
                    int(self._applied_partial_gen) == int(partial_gen)
                    and partial_seq <= int(self._applied_partial_seq)
                ):
                    return None
                bound_gen = int(partial_gen)
                if self.desktop_agent is not None:
                    agent = self.desktop_agent
                    accepted_seq = agent._cancel_seq

                    def _run_instant(goal: str, seq: int = accepted_seq) -> Any:
                        return agent.run_goal(goal, cancel_seq=seq)

                    self.early._action_runner = _run_instant
                # Agreement stays on the state lock so barge-in cannot open the
                # next utterance between the generation check and this partial.
                plan = self.early.consider(
                    text,
                    generation=bound_gen,
                    still_current=lambda gen=bound_gen: self._partial_is_current_locked(gen),
                    defer_launch=True,
                    plan=classified,
                    plan_ready=True,
                )
                self._applied_partial_seq = partial_seq
                self._applied_partial_gen = int(bound_gen)
            if plan is None:
                return None
            with self._lock:
                still_current = self._partial_is_current_locked(bound_gen)
            if not still_current:
                self.early.abandon_deferred_launch()
                return None

            def _still_current(gen: int = bound_gen) -> bool:
                with self._lock:
                    return self._partial_is_current_locked(gen)

            plan = self.early.complete_deferred_launch(still_current=_still_current)
            if plan is not None:
                self.speech_timer.mark_first_action(early_start=True)
            return plan

    def finish_utterance(self, generation: int) -> None:
        """Close partials for ``generation`` unless a newer utterance already started.

        The fired plan stays until the owning turn finishes, so the final
        transcript can still skip a duplicate launch.
        """
        with self._lock:
            if int(generation) != int(self._utterance_gen):
                return
            self._partials_open = False

    def on_final_turn(self, generation: Optional[int] = None) -> None:
        """Close partials for the finished utterance and keep its fired plan."""
        gen = int(self._utterance_gen if generation is None else generation)
        self.finish_utterance(gen)
        self.reflect.touch()

    def finish_speech_timer(self) -> Optional[Dict[str, Any]]:
        """Store the last in-memory speech-to-action snapshot. Not a published result."""
        snap = self.speech_timer.snapshot()
        self.last_speech_to_action = snap
        return snap

    def flash_reticle(self, label: str = "target") -> None:
        if self._on_reticle is not None:
            try:
                self._on_reticle(label)
            except Exception:
                _log.debug("reticle callback failed", exc_info=True)

    def route_intent(self, intent: str, app_context: str = "ubuntu_desktop", ui_changed: bool = False):
        return self.router.route(normalize_intent(intent), app_context, ui_changed=ui_changed)

    def prompt_hints(self, intent: str, app_context: str = "ubuntu_desktop") -> str:
        return self.memory.format_prompt_hints(intent, app_context)

    def check_guard(self, intent: str, confirmed: bool = False) -> str:
        return guard_action(intent, confirmed=confirmed, kill=self.kill)

    def observe_correction(self, utterance: str) -> Optional[str]:
        rec_id = self.corrections.observe_utterance(utterance)
        if rec_id and self._telemetry_enabled():
            self.telemetry.mark_user_correction(rec_id)
        return rec_id

    def record_outcome(
        self,
        *,
        voice_intent: str,
        app_context: str,
        strategy: str,
        action_sequence: Any,
        timer: OutcomeTimer,
        before=None,
        after=None,
        jpeg_after: Optional[bytes] = None,
        process_found: bool = False,
        latency_ms: Optional[int] = None,
    ) -> str:
        raw_intent = voice_intent or ""
        if not self._telemetry_enabled():
            rec_id = str(uuid.uuid4())
            self.corrections.remember(rec_id)
            self.reflect.touch()
            return ""
        stored_intent = redact_secrets(raw_intent)
        if before is None:
            before = self.ring.latest()
        if after is None:
            after = self.ring.latest()
        if jpeg_after is None and after is not None:
            jpeg_after = getattr(after, "jpeg", None)
        verdict = verify_outcome(
            goal=raw_intent,
            before=before,
            after=after,
            jpeg_after=jpeg_after,
            config_data=getattr(self.config, "data", None),
            process_found=process_found,
        )
        if not self._telemetry_enabled():
            rec_id = str(uuid.uuid4())
            self.corrections.remember(rec_id)
            self.reflect.touch()
            return ""
        rec_id = self.telemetry.record(
            {
                "voice_intent": stored_intent,
                "normalized_intent": normalize_intent(stored_intent),
                "app_context": app_context,
                "strategy": strategy,
                "action_sequence": action_sequence,
                "success": verdict["success"],
                "verification_signal": verdict["verification_signal"],
                "latency_ms": int(latency_ms) if latency_ms is not None else timer.ms(),
                "failure_reason": verdict["failure_reason"],
                "user_correction": False,
            }
        )
        self.memory.add(
            rec_id,
            intent=stored_intent,
            app_context=app_context,
            success=bool(verdict["success"]),
            document=f"{strategy} {action_sequence} {verdict['verification_signal']}",
        )
        self.corrections.remember(rec_id)
        self.reflect.touch()
        return rec_id
