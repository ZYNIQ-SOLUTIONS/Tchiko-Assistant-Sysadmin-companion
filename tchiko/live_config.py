"""Helpers for keeping ``live_mode`` and ``voice`` settings aligned with runtime."""

from __future__ import annotations

from typing import Any, Dict


def want_live_runtime(config_data: Dict[str, Any]) -> bool:
    """Return True when Live Mode voice/vision services should be running."""
    live_on = bool((config_data.get("live_mode") or {}).get("enabled", False))
    voice_on = bool((config_data.get("voice") or {}).get("enabled", False))
    return live_on or voice_on


def apply_voice_enabled(config_data: Dict[str, Any], enabled: bool) -> None:
    """Persist voice toggle; turning voice off also disables unified Live Mode."""
    voice_cfg = config_data.setdefault("voice", {})
    voice_cfg["enabled"] = bool(enabled)
    if not enabled:
        config_data.setdefault("live_mode", {})["enabled"] = False