"""Strict JSON desktop-action schema with normalized coordinates.

Expected format from the upgrade spec::

    {
      "action": "left_click | double_click | type | hotkey | scroll",
      "coordinate": [0, 0],
      "text": "optional text to type",
      "keys": ["ctrl", "t"]
    }

Coordinates may be unit-interval ``[0, 1]`` or the existing Tchiko
``0..1000`` scale. Both map onto the actual monitor resolution.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

ALLOWED_ACTIONS = (
    "left_click",
    "click",
    "double_click",
    "right_click",
    "type",
    "hotkey",
    "key",
    "scroll",
    "move",
    "drag",
    "wait",
)

_ACTION_ALIASES = {
    "left_click": "click",
    "click": "click",
    "double_click": "double_click",
    "right_click": "right_click",
    "type": "type",
    "hotkey": "hotkey",
    "key": "hotkey",
    "scroll": "scroll",
    "move": "move",
    "drag": "drag",
    "wait": "wait",
}


class ActionSchemaError(ValueError):
    """Raised when a model-emitted action fails the strict schema."""


def _as_float_pair(raw: Any) -> Optional[Tuple[float, float]]:
    if isinstance(raw, (list, tuple)) and len(raw) >= 2:
        try:
            return float(raw[0]), float(raw[1])
        except (TypeError, ValueError):
            return None
    return None


def detect_coord_scale(x: float, y: float) -> str:
    """Return ``unit`` for 0..1 coordinates, otherwise ``milli`` for 0..1000."""
    if 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0:
        return "unit"
    return "milli"


def normalize_xy(
    x: float,
    y: float,
    screen_w: int,
    screen_h: int,
    scale: Optional[str] = None,
) -> Tuple[int, int, float, float]:
    """Map a normalized coordinate onto monitor pixels.

    Returns ``(px, py, nx, ny)`` where ``nx, ny`` are unit-interval values.
    """
    sw = max(1, int(screen_w))
    sh = max(1, int(screen_h))
    used = scale or detect_coord_scale(x, y)
    if used == "unit":
        nx = max(0.0, min(1.0, float(x)))
        ny = max(0.0, min(1.0, float(y)))
    else:
        nx = max(0.0, min(1000.0, float(x))) / 1000.0
        ny = max(0.0, min(1000.0, float(y))) / 1000.0
    px = int(round(nx * (sw - 1)))
    py = int(round(ny * (sh - 1)))
    return px, py, nx, ny


def parse_action(raw: Any, *, strict: bool = True) -> Dict[str, Any]:
    """Validate and normalize one action object.

    Accepts both the spec schema (``coordinate`` + ``left_click``) and the
    existing Tchiko desktop schema (``x``/``y`` + ``click``).
    """
    if not isinstance(raw, dict):
        raise ActionSchemaError("action must be a JSON object")
    kind_in = str(raw.get("action") or "").strip().lower()
    if not kind_in:
        raise ActionSchemaError("missing action")
    if kind_in not in _ACTION_ALIASES:
        raise ActionSchemaError(f"unsupported action: {kind_in}")
    kind = _ACTION_ALIASES[kind_in]

    coord = _as_float_pair(raw.get("coordinate"))
    x = raw.get("x")
    y = raw.get("y")
    if coord is not None:
        x, y = coord
    nx = ny = None
    scale = None
    if x is not None and y is not None:
        try:
            fx, fy = float(x), float(y)
        except (TypeError, ValueError) as exc:
            raise ActionSchemaError("coordinate values must be numeric") from exc
        scale = detect_coord_scale(fx, fy)
        if scale == "unit":
            nx, ny = max(0.0, min(1.0, fx)), max(0.0, min(1.0, fy))
        else:
            nx = max(0.0, min(1000.0, fx)) / 1000.0
            ny = max(0.0, min(1000.0, fy)) / 1000.0

    text = raw.get("text")
    keys = raw.get("keys")
    if isinstance(keys, str):
        keys = [k.strip() for k in keys.replace("+", " ").split() if k.strip()]
    elif isinstance(keys, (list, tuple)):
        keys = [str(k).strip() for k in keys if str(k).strip()]
    else:
        keys = []

    if strict:
        if kind in ("click", "double_click", "right_click", "move") and (nx is None or ny is None):
            if raw.get("target_id") is None:
                raise ActionSchemaError(f"{kind} requires coordinate [x, y] or target_id")
        if kind == "type" and not str(text or "").strip():
            raise ActionSchemaError("type requires text")
        if kind == "hotkey" and not keys:
            raise ActionSchemaError("hotkey requires keys")

    out: Dict[str, Any] = {
        "action": kind,
        "spec_action": "left_click" if kind == "click" else kind,
        "text": str(text) if text is not None else "",
        "keys": keys,
        "press_enter": bool(raw.get("press_enter", False)),
        "scroll_y": int(raw.get("scroll_y", raw.get("amount", -4)) or -4),
        "seconds": float(raw.get("seconds", 0.5) or 0.5),
        "target_id": raw.get("target_id"),
    }
    if nx is not None and ny is not None:
        out["coordinate"] = [nx, ny]
        out["x"] = int(round(nx * 1000.0))
        out["y"] = int(round(ny * 1000.0))
        out["nx"] = nx
        out["ny"] = ny
    if kind == "drag":
        end = _as_float_pair(raw.get("coordinate_end") or raw.get("end"))
        x2 = raw.get("x2")
        y2 = raw.get("y2")
        if end is not None:
            x2, y2 = end
        if x2 is not None and y2 is not None:
            _, _, nx2, ny2 = normalize_xy(float(x2), float(y2), 1000, 1000)
            out["x2"] = int(round(nx2 * 1000.0))
            out["y2"] = int(round(ny2 * 1000.0))
    return out


def parse_action_batch(raw: Any, *, strict: bool = True) -> List[Dict[str, Any]]:
    """Parse a single action, an ``actions`` list, or a bare list."""
    if raw is None:
        return []
    if isinstance(raw, list):
        items: Iterable[Any] = raw
    elif isinstance(raw, dict) and isinstance(raw.get("actions"), list):
        items = raw["actions"]
    elif isinstance(raw, dict):
        items = [raw]
    else:
        raise ActionSchemaError("expected an action object or list")
    parsed: List[Dict[str, Any]] = []
    for item in items:
        parsed.append(parse_action(item, strict=strict))
    return parsed


def to_executor_dict(action: Dict[str, Any]) -> Dict[str, Any]:
    """Convert a parsed action into the dict ``DesktopInputController`` expects."""
    out = {
        "action": action.get("action"),
        "text": action.get("text") or "",
        "keys": list(action.get("keys") or []),
        "press_enter": bool(action.get("press_enter")),
        "scroll_y": int(action.get("scroll_y", -4) or -4),
        "seconds": float(action.get("seconds", 0.5) or 0.5),
    }
    if action.get("x") is not None and action.get("y") is not None:
        out["x"] = int(action["x"])
        out["y"] = int(action["y"])
    if action.get("x2") is not None:
        out["x2"] = int(action["x2"])
        out["y2"] = int(action.get("y2") or 500)
    if action.get("target_id") is not None:
        out["target_id"] = action["target_id"]
    return out


def map_actions_to_pixels(
    actions: Sequence[Dict[str, Any]],
    screen_w: int,
    screen_h: int,
) -> List[Dict[str, Any]]:
    """Attach pixel coordinates for logging / overlay without mutating input."""
    mapped: List[Dict[str, Any]] = []
    for act in actions:
        item = dict(act)
        if act.get("nx") is not None and act.get("ny") is not None:
            px, py, _, _ = normalize_xy(float(act["nx"]), float(act["ny"]), screen_w, screen_h, scale="unit")
            item["pixel"] = [px, py]
        mapped.append(item)
    return mapped
