"""Live-mode safety: kill-switch, destructive-intent detection, verbal confirmation."""

from __future__ import annotations

import logging
import re
import threading
import time
from typing import Callable, Optional

_log = logging.getLogger("tchiko.live_guardrails")

_DESTRUCTIVE_RE = re.compile(
    r"\b(?:"
    r"rm\s+-|delete|unlink|shred|wipe|format|mkfs|"
    r"drop\s+table|truncate|"
    r"send\s+(?:an?\s+)?(?:email|message|mail|sms|dm)|"
    r"email\s+\S+|"
    r"post\s+(?:to|on)\s+|"
    r"shutdown|reboot|poweroff|"
    r"kill\s+-9|killall|"
    r"chmod\s+|chown\s+|"
    r"apt(?:-get)?\s+(?:remove|purge)|"
    r"run\s+(?:this\s+)?(?:command|terminal)|"
    r"in\s+the\s+terminal|"
    r"sudo\s+"
    r")\b",
    re.IGNORECASE,
)

_TERMINAL_RE = re.compile(
    r"(?:^|[`$]|please\s+)(?:run|execute)\s+\S+|"
    r"\b(?:bash|zsh|terminal command|shell command)\b",
    re.IGNORECASE,
)

_CONFIRM_YES_RE = re.compile(
    r"^(?:yes|yeah|yep|confirm|confirmed|do it|go ahead|proceed|affirmative)[\s!?.]*$",
    re.IGNORECASE,
)
_CONFIRM_NO_RE = re.compile(
    r"^(?:no|nope|cancel|stop|abort|don't|do not|negative)[\s!?.]*$",
    re.IGNORECASE,
)
_CORRECTION_RE = re.compile(
    r"\b(?:no[, ]+undo|undo(?: that)?|not that(?: one)?|wrong(?: one)?|cancel that|stop that)\b",
    re.IGNORECASE,
)


def is_destructive_intent(text: str) -> bool:
    """True for terminal commands, file deletion, sending messages, and similar."""
    t = (text or "").strip()
    if not t:
        return False
    if _DESTRUCTIVE_RE.search(t) or _TERMINAL_RE.search(t):
        return True
    if t.startswith("$") or t.startswith("sudo "):
        return True
    return False


def is_verbal_confirmation(text: str) -> bool:
    return bool(_CONFIRM_YES_RE.match((text or "").strip()))


def is_verbal_denial(text: str) -> bool:
    return bool(_CONFIRM_NO_RE.match((text or "").strip()))


def is_barge_in_correction(text: str) -> bool:
    """User interrupted with 'no, undo' / 'not that one' within the correction window."""
    return bool(_CORRECTION_RE.search((text or "").strip()))


def enable_pyautogui_failsafe() -> bool:
    """Turn on pyautogui's corner failsafe when the package is installed."""
    try:
        import pyautogui  # type: ignore[import-not-found]

        pyautogui.FAILSAFE = True
        return True
    except Exception:
        return False


class KillSwitch:
    """Process-wide abort flag shared by voice, vision, and the input executor."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self.reason = ""

    @property
    def tripped(self) -> bool:
        return self._event.is_set()

    def trip(self, reason: str = "kill-switch") -> None:
        with self._lock:
            self.reason = reason
            self._event.set()

    def reset(self) -> None:
        with self._lock:
            self.reason = ""
            self._event.clear()

    def check(self) -> None:
        if self._event.is_set():
            raise RuntimeError(f"Live mode aborted ({self.reason or 'kill-switch'})")


class VerbalConfirmGate:
    """Hold a destructive action until the user confirms by voice."""

    def __init__(self, timeout_sec: float = 12.0) -> None:
        self.timeout_sec = float(timeout_sec)
        self._lock = threading.Lock()
        self._pending: Optional[str] = None
        self._asked_at = 0.0

    @property
    def pending(self) -> Optional[str]:
        with self._lock:
            if self._pending and (time.monotonic() - self._asked_at) > self.timeout_sec:
                self._pending = None
            return self._pending

    def request(self, intent: str) -> str:
        with self._lock:
            self._pending = intent
            self._asked_at = time.monotonic()
        return (
            f"That could change or delete something ({intent[:80]}). "
            "Say yes to confirm, or no to cancel."
        )

    def resolve(self, utterance: str) -> Optional[str]:
        """Return ``confirm``, ``deny``, or None if this utterance is unrelated."""
        pending = self.pending
        if not pending:
            return None
        if is_verbal_confirmation(utterance):
            return "confirm"
        if is_verbal_denial(utterance):
            with self._lock:
                self._pending = None
            return "deny"
        return None

    def take_confirmed(self) -> Optional[str]:
        with self._lock:
            intent = self._pending
            self._pending = None
            return intent


def guard_action(
    intent: str,
    *,
    confirmed: bool = False,
    kill: Optional[KillSwitch] = None,
) -> str:
    """Return ``allow``, ``confirm``, or ``abort`` for one live intent."""
    if kill is not None and kill.tripped:
        return "abort"
    if is_destructive_intent(intent) and not confirmed:
        return "confirm"
    return "allow"


def bind_kill_hotkey(
    kill: KillSwitch,
    combo: str = "<Super>Escape",
    on_trip: Optional[Callable[[], None]] = None,
) -> bool:
    """Register a global kill-switch hotkey when Keybinder is available."""
    try:
        import gi

        gi.require_version("Keybinder", "3.0")
        from gi.repository import Keybinder

        Keybinder.init()

        def _on_hotkey(_key: str) -> None:
            kill.trip("hotkey")
            if on_trip is not None:
                try:
                    on_trip()
                except Exception:
                    _log.exception("kill-switch cancel callback failed")

        Keybinder.bind(combo, _on_hotkey)
        return True
    except Exception:
        return False


CorrectionCallback = Callable[[str], None]
