"""Offline reflection pass and JSONL export for optional LoRA fine-tuning."""

from __future__ import annotations

import json
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config_manager import PROJECT_ROOT
from .live_telemetry import LiveTelemetryStore

DEFAULT_EXPORT = PROJECT_ROOT / "config" / "live_lora_export.jsonl"
DEFAULT_RULES = PROJECT_ROOT / "config" / "live_reflection_rules.json"
EXPORT_MIN = 500
EXPORT_MAX = 1000


def cluster_failures(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Group repeated failures by normalized intent and propose wait/rule updates."""
    by_intent: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if row.get("success"):
            continue
        by_intent[str(row.get("normalized_intent") or "unknown")].append(row)
    clusters = []
    for intent, items in sorted(by_intent.items(), key=lambda kv: -len(kv[1])):
        reasons = Counter(str(i.get("failure_reason") or "unknown") for i in items)
        strategies = Counter(str(i.get("strategy") or "") for i in items)
        clusters.append(
            {
                "normalized_intent": intent,
                "count": len(items),
                "top_reason": reasons.most_common(1)[0][0] if reasons else "unknown",
                "top_strategy": strategies.most_common(1)[0][0] if strategies else "",
                "suggested_wait_ms": 400 if "load" in (reasons.most_common(1)[0][0] if reasons else "") else 180,
                "rule": f"Retry {intent} on tier 2 after verifying the window is focused.",
            }
        )
    return {"clusters": clusters, "failure_count": sum(len(v) for v in by_intent.values())}


def maybe_export_jsonl(
    store: LiveTelemetryStore,
    dest: Path = DEFAULT_EXPORT,
    *,
    min_tuples: int = EXPORT_MIN,
    max_tuples: int = EXPORT_MAX,
) -> Optional[Path]:
    """Export verified tuples once 500–1000 successful outcomes exist."""
    n = store.verified_count()
    if n < int(min_tuples):
        return None
    # Cap is informational; export everything verified up to the collected set.
    _ = max_tuples
    store.export_jsonl(dest, only_success=True)
    return dest


def run_reflection(
    store: LiveTelemetryStore,
    *,
    rules_path: Path = DEFAULT_RULES,
    export_path: Path = DEFAULT_EXPORT,
    min_tuples: int = EXPORT_MIN,
) -> Dict[str, Any]:
    rows = store.recent(limit=2000)
    report = cluster_failures(rows)
    rules_path = Path(rules_path)
    rules_path.parent.mkdir(parents=True, exist_ok=True)
    rules_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    exported = maybe_export_jsonl(store, export_path, min_tuples=min_tuples)
    report["exported"] = str(exported) if exported else None
    report["verified_count"] = store.verified_count()
    return report


class IdleReflectionScheduler:
    """Run reflection when live mode has been idle; never blocks the fast loop."""

    def __init__(
        self,
        store: LiveTelemetryStore,
        idle_sec: float = 45.0,
        interval_sec: float = 300.0,
    ) -> None:
        self.store = store
        self.idle_sec = float(idle_sec)
        self.interval_sec = float(interval_sec)
        self._last_activity = time.monotonic()
        self._last_run = 0.0
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.last_report: Optional[Dict[str, Any]] = None

    def touch(self) -> None:
        self._last_activity = time.monotonic()

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="tchiko-live-reflect")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        th = self._thread
        self._thread = None
        if th is not None:
            th.join(timeout=1.0)

    def _loop(self) -> None:
        while not self._stop.wait(2.0):
            now = time.monotonic()
            if (now - self._last_activity) < self.idle_sec:
                continue
            if (now - self._last_run) < self.interval_sec:
                continue
            try:
                self.last_report = run_reflection(self.store)
            except Exception:
                self.last_report = None
            self._last_run = now
