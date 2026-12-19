"""Session cache for live STT and vision ``/v1/models`` probes.

Successful probe results stay valid for the life of a Live Mode session.
A failed transcription or vision request clears the matching cache so the
next call can refresh the served model list.
"""

from __future__ import annotations

import threading
from typing import Dict, List, Optional, Tuple

_lock = threading.Lock()
_models: Dict[Tuple[str, str], List[str]] = {}


def get_cached_models(kind: str, base_url: str) -> Optional[List[str]]:
    """Return cached model ids for ``kind`` + ``base_url``, or ``None`` on a miss."""
    key = (str(kind or ""), str(base_url or "").rstrip("/"))
    with _lock:
        hit = _models.get(key)
        return list(hit) if hit is not None else None


def store_cached_models(kind: str, base_url: str, ids: List[str]) -> None:
    """Remember a successful non-empty ``/v1/models`` result."""
    cleaned = [str(mid).strip() for mid in ids if str(mid).strip()]
    if not cleaned:
        return
    key = (str(kind or ""), str(base_url or "").rstrip("/"))
    with _lock:
        _models[key] = cleaned


def invalidate_model_probe_cache(kind: Optional[str] = None) -> None:
    """Drop cached probes. ``kind`` limits the clear to ``stt`` or ``vision``."""
    with _lock:
        if not kind:
            _models.clear()
            return
        prefix = str(kind)
        for key in [item for item in _models if item[0] == prefix]:
            _models.pop(key, None)
