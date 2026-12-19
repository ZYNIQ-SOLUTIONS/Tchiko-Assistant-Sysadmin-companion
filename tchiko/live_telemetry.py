"""SQLite telemetry and outcome table for live-mode self-improvement."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config_manager import PROJECT_ROOT
from .system_tools import redact_secrets

DEFAULT_DB_PATH = PROJECT_ROOT / "config" / "live_telemetry.sqlite"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS live_outcomes (
    id TEXT PRIMARY KEY,
    timestamp TEXT NOT NULL,
    voice_intent TEXT,
    normalized_intent TEXT,
    app_context TEXT,
    strategy TEXT,
    action_sequence TEXT,
    success INTEGER,
    verification_signal TEXT,
    latency_ms INTEGER,
    failure_reason TEXT,
    user_correction INTEGER
);
CREATE INDEX IF NOT EXISTS idx_live_norm ON live_outcomes(normalized_intent, timestamp);
CREATE INDEX IF NOT EXISTS idx_live_ctx ON live_outcomes(app_context, timestamp);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def normalize_intent(text: str) -> str:
    cleaned = "".join(ch.lower() if ch.isalnum() or ch.isspace() else " " for ch in (text or ""))
    tokens = [t for t in cleaned.split() if t]
    return "_".join(tokens[:8]) or "unknown"


def _redact_value(value: Any) -> Any:
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    if isinstance(value, dict):
        return {str(k): _redact_value(v) for k, v in value.items()}
    return value


class LiveTelemetryStore:
    """Append-only outcome log used by the 3-tier router and reflection job."""

    def __init__(self, path: Path = DEFAULT_DB_PATH) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def record(self, row: Dict[str, Any]) -> str:
        rec_id = str(row.get("id") or uuid.uuid4())
        voice_intent = redact_secrets(str(row.get("voice_intent") or ""))
        failure_reason = row.get("failure_reason")
        payload = {
            "id": rec_id,
            "timestamp": str(row.get("timestamp") or utc_now_iso()),
            "voice_intent": voice_intent,
            "normalized_intent": redact_secrets(
                str(row.get("normalized_intent") or normalize_intent(voice_intent))
            ),
            "app_context": str(row.get("app_context") or "ubuntu_desktop"),
            "strategy": str(row.get("strategy") or "vlm_click"),
            "action_sequence": json.dumps(_redact_value(row.get("action_sequence") or []), ensure_ascii=False),
            "success": 1 if row.get("success") else 0,
            "verification_signal": str(row.get("verification_signal") or ""),
            "latency_ms": int(row.get("latency_ms") or 0),
            "failure_reason": redact_secrets(str(failure_reason)) if failure_reason else failure_reason,
            "user_correction": 1 if row.get("user_correction") else 0,
        }
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO live_outcomes (
                        id, timestamp, voice_intent, normalized_intent, app_context, strategy,
                        action_sequence, success, verification_signal, latency_ms, failure_reason,
                        user_correction
                    ) VALUES (
                        :id, :timestamp, :voice_intent, :normalized_intent, :app_context, :strategy,
                        :action_sequence, :success, :verification_signal, :latency_ms, :failure_reason,
                        :user_correction
                    )
                    """,
                    payload,
                )
        return rec_id

    def recent(
        self,
        *,
        normalized_intent: str = "",
        app_context: str = "",
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM live_outcomes WHERE 1=1"
        args: List[Any] = []
        if normalized_intent:
            sql += " AND normalized_intent = ?"
            args.append(normalized_intent)
        if app_context:
            sql += " AND app_context = ?"
            args.append(app_context)
        sql += " ORDER BY timestamp DESC LIMIT ?"
        args.append(int(limit))
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(sql, args).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def successes(self, normalized_intent: str, app_context: str, limit: int = 2) -> List[Dict[str, Any]]:
        return [
            r
            for r in self.recent(normalized_intent=normalized_intent, app_context=app_context, limit=40)
            if r.get("success")
        ][:limit]

    def failures(self, normalized_intent: str, app_context: str, limit: int = 1) -> List[Dict[str, Any]]:
        return [
            r
            for r in self.recent(normalized_intent=normalized_intent, app_context=app_context, limit=40)
            if not r.get("success")
        ][:limit]

    def verified_count(self) -> int:
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT COUNT(*) AS n FROM live_outcomes WHERE verification_signal IS NOT NULL AND verification_signal != ''"
                ).fetchone()
        return int(row["n"] if row else 0)

    def mark_user_correction(self, rec_id: str, reason: str = "barge_in_correction") -> None:
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    UPDATE live_outcomes
                    SET success = 0, user_correction = 1, failure_reason = ?, verification_signal = ?
                    WHERE id = ?
                    """,
                    (reason, "user_correction", rec_id),
                )

    def last_id(self) -> Optional[str]:
        rows = self.recent(limit=1)
        return str(rows[0]["id"]) if rows else None

    def export_jsonl(self, dest: Path, *, only_success: bool = True) -> int:
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        sql = "SELECT * FROM live_outcomes"
        if only_success:
            sql += " WHERE success = 1"
        sql += " ORDER BY timestamp ASC"
        n = 0
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(sql).fetchall()
        with dest.open("w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(self._row_to_dict(row), ensure_ascii=False) + "\n")
                n += 1
        return n

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
        seq_raw = row["action_sequence"] or "[]"
        try:
            seq = json.loads(seq_raw)
        except Exception:
            seq = []
        failure_reason = row["failure_reason"]
        return {
            "id": row["id"],
            "timestamp": row["timestamp"],
            "voice_intent": redact_secrets(str(row["voice_intent"] or "")),
            "normalized_intent": redact_secrets(str(row["normalized_intent"] or "")),
            "app_context": row["app_context"],
            "strategy": row["strategy"],
            "action_sequence": _redact_value(seq),
            "success": bool(row["success"]),
            "verification_signal": row["verification_signal"],
            "latency_ms": int(row["latency_ms"] or 0),
            "failure_reason": redact_secrets(str(failure_reason)) if failure_reason else failure_reason,
            "user_correction": bool(row["user_correction"]),
        }


class OutcomeTimer:
    """Tiny helper so callers can stamp latency_ms."""

    def __init__(self) -> None:
        self.t0 = time.monotonic()

    def ms(self) -> int:
        return int((time.monotonic() - self.t0) * 1000)
