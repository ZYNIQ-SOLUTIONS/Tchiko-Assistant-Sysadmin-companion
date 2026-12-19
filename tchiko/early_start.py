"""Early-start speculative execution from partial transcripts.

Only safe, reversible actions fire before Silero VAD declares end-of-turn
(for example launching Firefox while the user is still saying the rest of
the sentence). Destructive work never early-starts.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from typing import Callable, Dict, List, Optional, Tuple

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


def classify_early_start(partial: str) -> Optional[Dict[str, str]]:
    """Return a safe early-start plan, or None if the partial is not eligible."""
    text = (partial or "").strip()
    if not text or is_destructive_intent(text):
        return None
    nav = _NAV_RE.search(text)
    if nav:
        app = nav.group(1).lower()
        site = nav.group(2).lower()
        url = _SITE.get(site) or (site if site.startswith("http") else f"https://{site}")
        return {"kind": "navigate", "app": app, "url": url, "intent": text}
    opened = _OPEN_APP_RE.search(text)
    if opened:
        app = opened.group(1).lower()
        return {"kind": "launch", "app": app, "intent": text}
    return None


class EarlyStartController:
    """Fire each eligible partial intent at most once per turn."""

    def __init__(
        self,
        launcher: Optional[Callable[[List[str]], None]] = None,
        on_reticle: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._launcher = launcher or _spawn
        self._on_reticle = on_reticle
        self._fired: set[str] = set()

    def reset(self) -> None:
        self._fired.clear()

    def consider(self, partial: str) -> Optional[Dict[str, str]]:
        plan = classify_early_start(partial)
        if plan is None:
            return None
        key = f"{plan['kind']}:{plan.get('app')}:{plan.get('url', '')}"
        if key in self._fired:
            return None
        argv = _argv_for(plan)
        if not argv:
            return None
        self._fired.add(key)
        if self._on_reticle is not None:
            try:
                self._on_reticle(plan.get("app") or "target")
            except Exception:
                _log.debug("early-start reticle callback failed", exc_info=True)
        try:
            self._launcher(argv)
        except Exception:
            return None
        return plan


def _argv_for(plan: Dict[str, str]) -> Optional[List[str]]:
    app = plan.get("app") or ""
    binary = _APP_BIN.get(app, app)
    exe = shutil.which(binary) or shutil.which("xdg-open")
    if not exe:
        return None
    if plan.get("kind") == "navigate" and plan.get("url"):
        return [exe, plan["url"]]
    return [exe]


def _spawn(argv: List[str]) -> None:
    subprocess.Popen(argv, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def early_start_pair() -> Tuple[str, str]:
    """Spec example used by tests: partial 'Open Firefox' is enough to launch."""
    return "Open Firefox", "Open Firefox and navigate to Facebook"
