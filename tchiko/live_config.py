"""Helpers for keeping ``live_mode`` and ``voice`` settings aligned with runtime."""

from __future__ import annotations

import re
from typing import Any, Dict

_LIVE_BRIEF_OR_FOLLOWUP_RE = re.compile(
    r"(?:"
    r"\b(?:give\s+me\s+a\s+brief|brief\s+me|quick\s+brief|full\s+brief|summary|summarize|recap)\b|"
    r"\b(?:follow[\s-]?up|status\s+update|status\s+report|progress\s+update|progress\s+report|"
    r"what(?:'s|\s+is)\s+the\s+status|how(?:'s|\s+is)\s+it\s+going|what\s+happened|"
    r"did\s+(?:it|that)\s+(?:work|finish|succeed|fail))\b|"
    r"\b(?:explain|elaborate|tell\s+me\s+more|walk\s+me\s+through|talk\s+me\s+through|"
    r"(?:give\s+me\s+|more\s+)details|ask\s+me\s+first|clarify\s+first)\b"
    r")(?!\.[a-z0-9]{1,5}\b)",
    re.IGNORECASE,
)

_LIVE_EXPLICIT_CASUAL_RE = re.compile(
    r"(?:"
    r"\b(?:let'?s\s+chat|chat\s+with\s+me|talk\s+to\s+me|just\s+(?:chat|chatting|talking))\b|"
    r"^(?:hi+|hey+|hello+|yo+|hiya|sup|what'?s\s+up|good\s+(?:morning|afternoon|evening|night)|"
    r"how\s+are\s+you(?:\s+(?:doing|today))?|how'?s\s+(?:it\s+going|everything)|"
    r"thanks?(?:\s+you)?(?:\s+(?:so\s+much|a\s+lot|buddy|tchiko))?|"
    r"haha+|lol|nice|cool|awesome|great|good\s+job|well\s+done|okay|ok|got\s+it|alright|bye|goodbye|"
    r"who\s+are\s+you|what\s+can\s+you\s+do|tell\s+me\s+a\s+joke|are\s+you\s+(?:there|listening|awake|ready))"
    r"(?:\s+tchiko)?[\s!?.]*$"
    r")",
    re.IGNORECASE,
)


def want_live_runtime(config_data: Dict[str, Any]) -> bool:
    """Return True when Live Mode voice/vision services should be running."""
    live_on = bool((config_data.get("live_mode") or {}).get("enabled", False))
    voice_on = bool((config_data.get("voice") or {}).get("enabled", False))
    return live_on or voice_on


def apply_voice_enabled(config_data: Dict[str, Any], enabled: bool) -> None:
    """Keep the unified Live Mode flag aligned with the Settings / voice toggle."""
    on = bool(enabled)
    config_data.setdefault("voice", {})["enabled"] = on
    config_data.setdefault("live_mode", {})["enabled"] = on


def silent_actions_enabled(config_data: Dict[str, Any]) -> bool:
    """Return True when Live Mode should execute actions silently without voice replies.

    Defaults to ``True`` so voice commands go straight to action without waiting
    for greetings, acknowledgements, progress narration, or completion speech.
    """
    live_cfg = (config_data or {}).get("live_mode") or {}
    return bool(live_cfg.get("silent_actions", True))


def should_speak_live_action(config_data: Dict[str, Any], flag_key: str) -> bool:
    """Return True when spoken action feedback for ``flag_key`` is allowed."""
    if silent_actions_enabled(config_data):
        return False
    voice_cfg = (config_data or {}).get("voice") or {}
    return bool(voice_cfg.get(flag_key, False))


def should_speak_casual_talk(config_data: Dict[str, Any]) -> bool:
    """Return True when casual conversational replies should still be spoken.

    When ``silent_actions`` is active, casual talk stays audible while action
    commands run silently. When ``silent_actions`` is off, honor
    ``voice.speak_completions``.
    """
    if silent_actions_enabled(config_data):
        return True
    voice_cfg = (config_data or {}).get("voice") or {}
    return bool(voice_cfg.get("speak_completions", False))


def should_use_virtual_red_cursor(config_data: Dict[str, Any]) -> bool:
    """Return True when Tchiko should drive its red companion cursor instead of the client's normal pointer.

    Enabled whenever ``desktop_control.show_virtual_cursor`` is True OR Live Mode is active,
    so every Live Mode desktop result visibly uses Tchiko's red cursor and preserves the user's pointer.
    """
    data = config_data or {}
    dc_cfg = data.get("desktop_control") or {}
    if bool(dc_cfg.get("show_virtual_cursor", False)):
        return True
    return want_live_runtime(data)


def direct_execute_enabled(config_data: Dict[str, Any]) -> bool:
    """Return True when Live Mode should dispatch spoken commands straight to Antigravity."""
    live_cfg = (config_data or {}).get("live_mode") or {}
    return bool(live_cfg.get("direct_execute", True))


def wants_live_brief_or_followup(transcript: str) -> bool:
    """Return True when the user explicitly requests a brief, follow-up, status update, or explanation."""
    text = (transcript or "").strip()
    if not text:
        return False
    return bool(_LIVE_BRIEF_OR_FOLLOWUP_RE.search(text))


def is_live_casual_talk(transcript: str) -> bool:
    """Return True when the user explicitly initiates casual chat rather than a system command."""
    text = (transcript or "").strip()
    if not text:
        return False
    return bool(_LIVE_EXPLICIT_CASUAL_RE.search(text))


def should_use_direct_live_fast_path(config_data: Dict[str, Any], transcript: str = "") -> bool:
    """Return True when a Live Mode transcript should bypass classifier/NOCA/briefing layers."""
    if not direct_execute_enabled(config_data):
        return False
    live_cfg = (config_data or {}).get("live_mode") or {}
    if str(live_cfg.get("command_path") or "").strip().lower() == "noca":
        return False
    try:
        from .noca_live import noca_experiment_enabled

        if noca_experiment_enabled():
            return False
    except Exception:
        pass
    if transcript:
        if wants_live_brief_or_followup(transcript) or is_live_casual_talk(transcript):
            return False
    return True
