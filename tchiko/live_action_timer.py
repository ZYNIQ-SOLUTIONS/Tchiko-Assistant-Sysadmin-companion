"""Speech-to-action timer for Live Mode.

The clock starts at speech onset and again at end of speech, and stops at
the first process launch or input event. Stage splits are kept so a later
run on the target machine can separate silence, STT, coalescing, classify,
planner, and ``run_goal``. This is not the ``run_goal`` ``latency_ms`` field,
which starts only after desktop control is entered.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, Optional


class SpeechToActionTimer:
    """Record monotonic stage marks for one live voice turn."""

    STAGES = (
        "speech_onset",
        "end_of_speech",
        "final_stt",
        "coalescer",
        "classify",
        "planner",
        "run_goal",
        "first_action",
    )

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._marks: Dict[str, float] = {}
        self._early_start = False
        self._intent = ""

    def reset(self, intent: str = "") -> None:
        """Clear marks for a new utterance."""
        with self._lock:
            self._marks = {}
            self._early_start = False
            self._intent = str(intent or "")

    def mark(self, stage: str, *, once: bool = True) -> None:
        """Stamp ``stage`` with the current monotonic time."""
        if stage not in self.STAGES:
            return
        now = time.monotonic()
        with self._lock:
            if once and stage in self._marks:
                return
            self._marks[stage] = now

    def mark_speech_onset(self) -> None:
        self.reset()
        self.mark("speech_onset", once=False)

    def mark_end_of_speech(self) -> None:
        self.mark("end_of_speech")

    def mark_final_stt(self) -> None:
        self.mark("final_stt")

    def mark_coalescer(self) -> None:
        self.mark("coalescer")

    def mark_classify(self) -> None:
        self.mark("classify")

    def mark_planner(self) -> None:
        self.mark("planner")

    def mark_run_goal(self) -> None:
        self.mark("run_goal")

    def mark_first_action(self, *, early_start: bool = False) -> None:
        self.mark("first_action")
        if early_start:
            with self._lock:
                self._early_start = True

    def set_intent(self, intent: str) -> None:
        with self._lock:
            self._intent = str(intent or "")

    def snapshot(self) -> Dict[str, Any]:
        """Return stage timestamps and millisecond splits. Not a published latency result."""
        with self._lock:
            marks = dict(self._marks)
            early = self._early_start
            intent = self._intent
        onset = marks.get("speech_onset")
        ended = marks.get("end_of_speech")
        first = marks.get("first_action")

        def _delta(start: Optional[float], end: Optional[float]) -> Optional[int]:
            if start is None or end is None:
                return None
            return int(max(0.0, (end - start) * 1000.0))

        splits = {
            "silence_wait_ms": _delta(ended, marks.get("final_stt")),
            "final_stt_ms": _delta(marks.get("final_stt"), marks.get("coalescer")),
            "coalescer_ms": _delta(marks.get("coalescer"), marks.get("classify")),
            "classify_ms": _delta(marks.get("classify"), marks.get("planner") or marks.get("run_goal")),
            "planner_ms": _delta(marks.get("planner"), marks.get("run_goal") or first),
            "run_goal_ms": _delta(marks.get("run_goal"), first),
            "speech_to_action_ms": _delta(onset, first),
            "end_of_speech_to_action_ms": _delta(ended, first),
        }
        return {
            "intent": intent,
            "early_start": early,
            "marks": marks,
            "splits": splits,
            "complete": first is not None,
        }
