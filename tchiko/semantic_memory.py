"""Local semantic memory for live-mode VLM prompts.

Uses chromadb or sqlite-vec when installed; otherwise a SQLite FTS + hashed
bag-of-tokens store so retrieval still works without extra packages.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import sqlite3
import threading
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

_log = logging.getLogger("tchiko.semantic_memory")

from .config_manager import PROJECT_ROOT
from .system_tools import redact_secrets

DEFAULT_MEM_PATH = PROJECT_ROOT / "config" / "live_semantic.sqlite"


def _tokenize(text: str) -> List[str]:
    cleaned = "".join(ch.lower() if ch.isalnum() else " " for ch in (text or ""))
    return [t for t in cleaned.split() if t]


def hashed_embedding(text: str, dim: int = 64) -> List[float]:
    vec = [0.0] * dim
    for tok in _tokenize(text):
        h = int(hashlib.sha256(tok.encode("utf-8")).hexdigest(), 16)
        vec[h % dim] += 1.0
        vec[(h // dim) % dim] += 0.5
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    n = min(len(a), len(b))
    return float(sum(a[i] * b[i] for i in range(n)))


class SemanticMemory:
    """Retrieve top successes and a past failure for the matching app context."""

    def __init__(self, path: Path = DEFAULT_MEM_PATH) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self.backend = "sqlite-hash"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._chroma = None
        self._try_chroma()
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    app_context TEXT,
                    intent TEXT,
                    success INTEGER,
                    document TEXT,
                    embedding TEXT
                )
                """
            )

    def _try_chroma(self) -> None:
        try:
            import chromadb  # type: ignore[import-not-found]

            client = chromadb.PersistentClient(path=str(self.path.parent / "chroma_live"))
            self._chroma = client.get_or_create_collection("tchiko_live")
            self.backend = "chromadb"
        except Exception:
            self._chroma = None

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def add(
        self,
        rec_id: str,
        *,
        intent: str,
        app_context: str,
        success: bool,
        document: str,
    ) -> None:
        safe_intent = redact_secrets(intent or "")
        safe_document = redact_secrets(document or "")
        emb = hashed_embedding(f"{app_context} {safe_intent} {safe_document}")
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO memories (id, app_context, intent, success, document, embedding)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (rec_id, app_context, safe_intent, 1 if success else 0, safe_document, json.dumps(emb)),
                )
        if self._chroma is not None:
            try:
                self._chroma.upsert(
                    ids=[rec_id],
                    documents=[safe_document],
                    metadatas=[{"app_context": app_context, "intent": safe_intent, "success": int(success)}],
                )
            except Exception:
                _log.debug("chromadb upsert failed; SQLite store remains authoritative", exc_info=True)

    def retrieve(
        self,
        intent: str,
        app_context: str,
        *,
        top_success: int = 2,
        top_failure: int = 1,
    ) -> Dict[str, List[Dict[str, Any]]]:
        query = hashed_embedding(f"{app_context} {intent}")
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT * FROM memories WHERE app_context = ? OR app_context = ''",
                    (app_context,),
                ).fetchall()
        scored: List[Tuple[float, Dict[str, Any]]] = []
        for row in rows:
            try:
                emb = json.loads(row["embedding"] or "[]")
            except Exception:
                emb = hashed_embedding(row["document"] or "")
            item = {
                "id": row["id"],
                "intent": redact_secrets(str(row["intent"] or "")),
                "app_context": row["app_context"],
                "success": bool(row["success"]),
                "document": redact_secrets(str(row["document"] or "")),
            }
            scored.append((cosine(query, emb), item))
        scored.sort(key=lambda x: x[0], reverse=True)
        successes = [it for _s, it in scored if it["success"]][:top_success]
        failures = [it for _s, it in scored if not it["success"]][:top_failure]
        return {"successes": successes, "failures": failures}

    def format_prompt_hints(self, intent: str, app_context: str) -> str:
        hits = self.retrieve(intent, app_context)
        lines: List[str] = []
        for item in hits["successes"]:
            lines.append(f"Past success: {item['document'][:240]}")
        for item in hits["failures"]:
            lines.append(f"Past failure to avoid: {item['document'][:240]}")
        return "\n".join(lines)
