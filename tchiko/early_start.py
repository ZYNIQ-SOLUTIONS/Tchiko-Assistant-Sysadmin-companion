"""Early-start speculative execution from partial transcripts.

Safe, reversible actions can fire before Silero VAD declares end-of-turn.
Matching uses the same instant-action and smart-launch helpers as
``DesktopVisionAgent.run_goal``. Two consecutive partials must agree
before a launch or input event. A later correction can stop or supersede
a tracked process. Destructive work never early-starts.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import signal
import subprocess
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

from .live_guardrails import is_destructive_intent

_log = logging.getLogger("tchiko.early_start")

_OPEN_APP_RE = re.compile(
    r"\b(?:open|launch|start)\s+(firefox|chrome|chromium|brave|terminal|files|nautilus|"
    r"calculator|settings|code|vscode|spotify|discord)\b",
    re.IGNORECASE,
)
_NAV_RE = re.compile(
    r"\b(?:open|launch|start)\s+(firefox|chrome|chromium|brave|browser)\b.*\b"
    r"(?:navigate to|go to|visit)\s+([a-z0-9.-]+\.[a-z]{2,}|facebook|youtube|google|github|gmail)\b",
    re.IGNORECASE,
)

_APP_BIN = {
    "firefox": "firefox",
    "chrome": "google-chrome",
    "chromium": "chromium-browser",
    "brave": "brave-browser",
    "terminal": "gnome-terminal",
    "files": "nautilus",
    "nautilus": "nautilus",
    "calculator": "gnome-calculator",
    "settings": "gnome-control-center",
    "code": "code",
    "vscode": "code",
    "spotify": "spotify",
    "discord": "discord",
}

_SITE = {
    "facebook": "https://www.facebook.com",
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "github": "https://github.com",
    "gmail": "https://mail.google.com",
}

_AGREE_NEEDED = 2
_INCOMPLETE_CLICK_RE = re.compile(
    r"(?:"
    r"\b(?:click|double\s+click|right\s+click)(?:\s+on)?(?:\s+the)?\s*$"
    r"|\b(?:click|double\s+click|right\s+click)\s+(?:on\s+)?(?:the\s+|a\s+|an\s+)?\S+\s*$"
    r")",
    re.IGNORECASE,
)
_TRAILING_FUNCTION_WORD_RE = re.compile(
    r"\b(?:the|a|an|on|to|of|and|or|with|my|this|that|please)\s*$",
    re.IGNORECASE,
)


def _plan_key(plan: Dict[str, Any]) -> str:
    argv = plan.get("argv") or []
    return (
        f"{plan.get('kind')}:{plan.get('app', '')}:{plan.get('url', '')}:"
        f"{plan.get('goal', '')}:{' '.join(str(part) for part in argv)}"
    )


def classify_early_start(partial: str) -> Optional[Dict[str, Any]]:
    """Return a safe early-start plan, or None if the partial is not eligible."""
    text = (partial or "").strip()
    if not text or is_destructive_intent(text):
        return None
    try:
        from .desktop_agent import try_instant_desktop_action, try_smart_app_or_url_launch
        from .live_mode import detect_execution_mode
    except Exception:
        try_instant_desktop_action = None  # type: ignore[assignment]
        try_smart_app_or_url_launch = None  # type: ignore[assignment]
        detect_execution_mode = None  # type: ignore[assignment]
    if detect_execution_mode is not None and detect_execution_mode(text) == "mouse":
        # Warm vision/cursor during speech, but never fire a vision click from a
        # partial. Instant matchers below may still early-start complete phrases.
        try:
            from .voice_engine import is_utterance_incomplete
        except Exception:
            is_utterance_incomplete = None  # type: ignore[assignment]
        if _INCOMPLETE_CLICK_RE.search(text) or _TRAILING_FUNCTION_WORD_RE.search(text):
            return None
        if is_utterance_incomplete is not None and is_utterance_incomplete(text):
            return None
        mouse_mode = True
    else:
        mouse_mode = False
    if try_instant_desktop_action is not None:
        instant = try_instant_desktop_action(text)
        if instant is not None:
            narr, _acts = instant
            return {"kind": "instant", "goal": text, "narration": narr, "intent": text}
    if mouse_mode:
        return None
    if try_smart_app_or_url_launch is not None:
        smart = try_smart_app_or_url_launch(text)
        if smart is not None:
            narr, argv = smart
            app = os.path.basename(str(argv[0])) if argv else ""
            url = str(argv[1]) if len(argv) > 1 else ""
            kind = "navigate" if url else "launch"
            return {
                "kind": kind,
                "app": app,
                "url": url,
                "argv": list(argv),
                "goal": text,
                "narration": narr,
                "intent": text,
            }
    nav = _NAV_RE.search(text)
    if nav:
        app = nav.group(1).lower()
        site = nav.group(2).lower()
        url = _SITE.get(site) or (site if site.startswith("http") else f"https://{site}")
        return {"kind": "navigate", "app": app, "url": url, "goal": text, "intent": text}
    opened = _OPEN_APP_RE.search(text)
    if opened:
        app = opened.group(1).lower()
        return {"kind": "launch", "app": app, "goal": text, "intent": text}
    return None


class EarlyStartController:
    """Fire each eligible partial intent after two agreeing partials."""

    def __init__(
        self,
        launcher: Optional[Callable[[List[str]], Any]] = None,
        on_reticle: Optional[Callable[[str], None]] = None,
        action_runner: Optional[Callable[[str], Any]] = None,
    ) -> None:
        self._launcher = launcher or _spawn
        self._on_reticle = on_reticle
        self._action_runner = action_runner
        self._fired: set[str] = set()
        self._pending_key = ""
        self._agree = 0
        self._fired_plan: Optional[Dict[str, Any]] = None
        self._proc: Any = None
        self._lock = threading.Lock()
        self._runner_done = threading.Event()
        self._runner_done.set()
        self._in_flight_key = ""
        self._plan_seq = 0
        self._fired_seq = 0
        self._fired_gen = 0
        self._utterance_gen = 0
        self._deferred_plan: Optional[Dict[str, Any]] = None
        self._deferred_partial = ""
        self._deferred_key = ""
        self.last_result: Any = None
        self.last_narration = ""

    @property
    def fired_seq(self) -> int:
        """Sequence of the plan that is currently fired, or 0 when none is."""
        return int(self._fired_seq)

    @property
    def fired_gen(self) -> int:
        """Utterance generation stamped on the fired plan, or 0 when none is."""
        return int(self._fired_gen)

    def set_utterance_gen(self, generation: int) -> None:
        """Record which spoken utterance later fires should be stamped with.

        A new utterance starts its own partial agreement. An in-flight launch
        from the previous utterance is left alone so barge-in does not wait.
        """
        self._utterance_gen = int(generation)
        self._pending_key = ""
        self._agree = 0

    def reset(self) -> None:
        self.wait_for_runner()
        with self._lock:
            self._fired.clear()
            self._pending_key = ""
            self._agree = 0
            self._fired_plan = None
            self._fired_seq = 0
            self._fired_gen = 0
            self._proc = None
            self._in_flight_key = ""
            self._deferred_plan = None
            self._deferred_partial = ""
            self._deferred_key = ""
            self.last_result = None
            self.last_narration = ""

    def wait_for_runner(self, timeout: float = 30.0) -> bool:
        """Wait until an in-flight early action finishes."""
        return bool(self._runner_done.wait(timeout))

    def covers(self, goal: str) -> bool:
        """True when the fired early-start plan still matches ``goal``."""
        if self._in_flight_key:
            current = classify_early_start(goal)
            probe = current or {"goal": goal, "kind": "desktop_goal"}
            return _plan_key(probe) == self._in_flight_key or (
                re.sub(r"[^a-z0-9]+", " ", str(goal or "").lower()).strip()
                == re.sub(r"[^a-z0-9]+", " ", str((self._fired_plan or {}).get("goal") or "").lower()).strip()
            )
        if self._fired_plan is None:
            return False
        current = classify_early_start(goal)
        if current is None:
            fired_goal = re.sub(r"[^a-z0-9]+", " ", str(self._fired_plan.get("goal") or "").lower()).strip()
            now_goal = re.sub(r"[^a-z0-9]+", " ", str(goal or "").lower()).strip()
            return bool(fired_goal) and fired_goal == now_goal
        if _plan_key(current) == _plan_key(self._fired_plan):
            return True
        fired_goal = re.sub(r"[^a-z0-9]+", " ", str(self._fired_plan.get("goal") or "").lower()).strip()
        now_goal = re.sub(r"[^a-z0-9]+", " ", str(current.get("goal") or goal or "").lower()).strip()
        return bool(fired_goal) and fired_goal == now_goal

    def cancel_fired(self) -> None:
        """Stop a tracked early-start process after a correction."""
        proc = self._proc
        self._proc = None
        self._fired_plan = None
        self._fired_seq = 0
        self._fired_gen = 0
        self._fired.clear()
        if proc is None:
            return
        pid = getattr(proc, "pid", None)
        try:
            if pid:
                os.killpg(int(pid), signal.SIGTERM)
                return
        except Exception:
            _log.debug("early-start process group stop failed", exc_info=True)
        try:
            proc.terminate()
        except Exception:
            _log.debug("early-start process terminate failed", exc_info=True)

    def consider(
        self,
        partial: str,
        generation: Optional[int] = None,
        *,
        still_current: Optional[Callable[[], bool]] = None,
        defer_launch: bool = False,
        plan: Optional[Dict[str, Any]] = None,
        plan_ready: bool = False,
    ) -> Optional[Dict[str, Any]]:
        if still_current is not None and not still_current():
            return None
        if not plan_ready:
            plan = classify_early_start(partial)
        if plan is None:
            self._pending_key = ""
            self._agree = 0
            return None
        key = _plan_key(plan)
        if self._fired_plan is not None and key != _plan_key(self._fired_plan):
            self.cancel_fired()
        if key in self._fired:
            return None
        if key == self._pending_key:
            self._agree += 1
        else:
            self._pending_key = key
            self._agree = 1
        if self._agree < _AGREE_NEEDED:
            return None
        if still_current is not None and not still_current():
            self._pending_key = ""
            self._agree = 0
            return None
        if self._on_reticle is not None:
            try:
                self._on_reticle(str(plan.get("app") or plan.get("goal") or "target")[:40])
            except Exception:
                _log.debug("early-start reticle callback failed", exc_info=True)
        # Publish the plan before the runner so a final transcript can wait
        # instead of starting a second desktop action.
        self._fired.add(key)
        self._fired_plan = plan
        self._plan_seq += 1
        self._fired_seq = self._plan_seq
        self._fired_gen = int(self._utterance_gen if generation is None else generation)
        self._in_flight_key = key
        self._runner_done.clear()
        if defer_launch:
            self._deferred_plan = plan
            self._deferred_partial = partial
            self._deferred_key = key
            return plan
        return self._launch_published_plan(plan, partial, key)

    def complete_deferred_launch(
        self, still_current: Optional[Callable[[], bool]] = None
    ) -> Optional[Dict[str, Any]]:
        """Launch a plan that ``consider(..., defer_launch=True)`` already published."""
        plan = self._deferred_plan
        partial = self._deferred_partial
        key = self._deferred_key
        self._deferred_plan = None
        self._deferred_partial = ""
        self._deferred_key = ""
        if plan is None or not key:
            return None
        if still_current is not None and not still_current():
            self._abandon_published_plan(key)
            return None
        return self._launch_published_plan(plan, partial, key)

    def abandon_deferred_launch(self) -> None:
        """Drop a published plan that must not launch after the utterance changed."""
        key = self._deferred_key
        self._deferred_plan = None
        self._deferred_partial = ""
        self._deferred_key = ""
        if key:
            self._abandon_published_plan(key)

    def _abandon_published_plan(self, key: str) -> None:
        self._clear_failed_fire(key)
        self._in_flight_key = ""
        self._runner_done.set()

    def _launch_published_plan(
        self, plan: Dict[str, Any], partial: str, key: str
    ) -> Optional[Dict[str, Any]]:
        result: Any = None
        try:
            if plan.get("kind") in ("instant", "desktop_goal"):
                if self._action_runner is None:
                    self._clear_failed_fire(key)
                    return None
                result = self._action_runner(str(plan.get("goal") or partial))
            else:
                argv = list(plan.get("argv") or []) or (_argv_for(plan) or [])
                if not argv:
                    self._clear_failed_fire(key)
                    return None
                launched = self._launcher(argv)
                self._proc = launched
                result = launched
        except Exception:
            self._clear_failed_fire(key)
            return None
        finally:
            self._in_flight_key = ""
            self._runner_done.set()
        self.last_result = result
        self.last_narration = str(plan.get("narration") or "")
        if _early_result_failed(result):
            self._clear_failed_fire(key)
            return None
        return plan

    def _clear_failed_fire(self, key: str) -> None:
        self._fired.discard(key)
        self._fired_plan = None
        self._fired_seq = 0
        self._fired_gen = 0
        self._proc = None


def _early_result_failed(result: Any) -> bool:
    """True when an action runner reported failure without raising."""
    if result is None:
        return False
    ok = getattr(result, "ok", None)
    if ok is False:
        return True
    exit_code = getattr(result, "exit_code", None)
    return exit_code not in (None, 0)


def _argv_for(plan: Dict[str, Any]) -> Optional[List[str]]:
    app = str(plan.get("app") or "")
    binary = _APP_BIN.get(app, app)
    exe = shutil.which(binary) or shutil.which("xdg-open")
    if not exe:
        return None
    if plan.get("kind") == "navigate" and plan.get("url"):
        return [exe, str(plan["url"])]
    return [exe]


def _spawn(argv: List[str]) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        argv,
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def early_start_pair() -> Tuple[str, str]:
    """Spec example used by tests: partial 'Open Firefox' is enough to launch."""
    return "Open Firefox", "Open Firefox and navigate to Facebook"
