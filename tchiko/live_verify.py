"""Post-action verification: visual diff, optional VLM check, barge-in correction."""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, Optional

from .live_guardrails import is_barge_in_correction
from .vision_ring import FrameSlot, frames_differ, hamming_distance, perceptual_hash
from .vlm_runtime import verify_state

CORRECTION_WINDOW_SEC = 4.0


def visual_diff_signal(before: Optional[FrameSlot], after: Optional[FrameSlot]) -> str:
    if before is None or after is None:
        return "screen_diff_unknown"
    if before.phash == after.phash:
        return "screen_diff_low"
    dist = hamming_distance(before.phash, after.phash)
    return "screen_diff_high" if dist >= 6 else "screen_diff_low"


def verify_outcome(
    *,
    goal: str,
    before: Optional[FrameSlot],
    after: Optional[FrameSlot],
    jpeg_after: Optional[bytes] = None,
    config_data: Optional[Dict[str, Any]] = None,
    process_found: bool = False,
) -> Dict[str, Any]:
    """Combine pixel/hash diff with an optional SmolVLM2 state check."""
    signal = visual_diff_signal(before, after)
    success = signal == "screen_diff_high" or process_found
    reason = None if success else "no_visible_change"
    vlm_raw = None
    if jpeg_after:
        vlm_raw = verify_state(f"Did this succeed: {goal}?", jpeg_after, config_data)
        if vlm_raw:
            low = vlm_raw.lower()
            if '"ok": true' in low or '"ok":true' in low:
                success = True
                signal = "vlm_state_ok"
                reason = None
            elif '"ok": false' in low or '"ok":false' in low:
                success = False
                signal = "vlm_state_fail"
                reason = "verifier_rejected"
    if process_found and success:
        signal = "process_found" if signal.startswith("screen_diff") else signal
    return {
        "success": bool(success),
        "verification_signal": signal if success else (signal or "unverified"),
        "failure_reason": reason,
        "vlm_raw": vlm_raw,
    }


class CorrectionWindow:
    """If the user barges in with a correction within 3–5 s, flag the last action."""

    def __init__(self, window_sec: float = CORRECTION_WINDOW_SEC) -> None:
        self.window_sec = max(3.0, min(5.0, float(window_sec)))
        self._last_id: Optional[str] = None
        self._last_ts = 0.0

    def remember(self, rec_id: str) -> None:
        self._last_id = rec_id
        self._last_ts = time.monotonic()

    def observe_utterance(self, text: str) -> Optional[str]:
        if not self._last_id:
            return None
        if (time.monotonic() - self._last_ts) > self.window_sec:
            return None
        if is_barge_in_correction(text):
            rec = self._last_id
            self._last_id = None
            return rec
        return None


def hash_rgb(rgb: bytes, width: int, height: int) -> int:
    return perceptual_hash(rgb, width, height)


def rgb_changed(a: bytes, aw: int, ah: int, b: bytes, bw: int, bh: int) -> bool:
    from .vision_ring import FrameSlot as _Slot

    prev = _Slot(ts=0.0, width=aw, height=ah, rgb=a, phash=perceptual_hash(a, aw, ah))
    changed, _ph = frames_differ(prev, b, bw, bh)
    return changed


VerifyFn = Callable[..., Dict[str, Any]]
