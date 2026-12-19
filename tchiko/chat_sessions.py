"""Multi-Session Chat History & Per-Session Mem0 Memory Store (`tchiko/chat_sessions.py`).

Provides:
- Persistent SQLite store (`config/chat_sessions.db`, mode `0600`) for previous chat
  sessions, full message transcripts, and per-session semantic memories.
- **Native `mem0` (`mem0ai`) integration**: Automatically uses `mem0.Memory` scoped by
  `run_id=session_id` (backed by local Ollama) whenever `mem0ai` is installed.
- **Built-in Local Semantic Memory (Mem0-compatible fallback)**: Uses Ollama's local
  `nomic-embed-text:latest` embeddings + cosine similarity (with lexical fallback when
  offline) so every chat session has real persistent recall out of the box with zero
  mandatory third-party packages.
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import threading
import time
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config_manager import PROJECT_ROOT, ollama_base_urls

CHAT_DB_PATH = PROJECT_ROOT / "config" / "chat_sessions.db"

# Detect optional upstream `mem0ai` library
try:
    from mem0 import Memory as Mem0Memory  # type: ignore

    HAS_MEM0 = True
except Exception:
    Mem0Memory = None  # type: ignore
    HAS_MEM0 = False


@dataclass
class ChatSession:
    """Metadata summary for one saved chat window."""

    session_id: str
    title: str
    created_at: float
    updated_at: float
    cwd: str = ""
    message_count: int = 0
    memory_count: int = 0


def _cosine_sim(a: List[float], b: List[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _embed_text_ollama(text: str, timeout: float = 2.5) -> Optional[List[float]]:
    """Compute a local semantic embedding via Ollama `nomic-embed-text:latest`."""
    base = ollama_base_urls()[0].rstrip("/")
    payload = {"model": "nomic-embed-text:latest", "prompt": text[:1200]}
    req = urllib.request.Request(
        f"{base}/api/embeddings",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            emb = data.get("embedding")
            if isinstance(emb, list) and emb:
                return [float(x) for x in emb]
    except Exception:
        pass
    return None


def _extract_memorable_fact(user_text: str, assistant_text: str) -> Optional[str]:
    """Distill a concise memorable fact from a chat turn for per-session memory."""
    u = re.sub(r"\s+", " ", (user_text or "").strip())
    a = re.sub(r"```[\s\S]*?```", " ", (assistant_text or ""))
    a = re.sub(r"\s+", " ", a).strip()
    if len(u) < 4:
        return None
    # Skip trivial greetings
    if re.fullmatch(r"(?:hi|hey|hello|yo|ok|okay|thanks|thank you|bye)[!?.]*", u, re.IGNORECASE):
        return None
    first_sent = re.split(r"(?<=[.!?])\s+", a)[0][:180] if a else ""
    if first_sent:
        return f"User asked: {u[:120]} -> Outcome: {first_sent}"
    return f"User noted/asked: {u[:160]}"


def _make_session_title(first_prompt: str) -> str:
    clean = re.sub(r"\s+", " ", (first_prompt or "").strip())
    clean = re.sub(r"^/\w+\s*", "", clean) or clean
    if not clean:
        return "New chat"
    return (clean[:38].rstrip() + "…") if len(clean) > 39 else clean


class PerSessionMem0Store:
    """Per-session Mem0 memory engine with native `mem0ai` + local SQLite/Ollama fallback."""

    def __init__(self, db_path: Path = CHAT_DB_PATH, use_embeddings: bool = True) -> None:
        self.db_path = db_path
        self.use_embeddings = use_embeddings
        self._lock = threading.RLock()
        self._mem0_client: Any = None
        self.backend_name = "local-mem0-sqlite"
        self._init_db()
        self._init_optional_mem0()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_db(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS sessions (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL,
                        cwd TEXT NOT NULL DEFAULT ''
                    );
                    CREATE TABLE IF NOT EXISTS messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_id TEXT NOT NULL,
                        role TEXT NOT NULL,
                        content TEXT NOT NULL,
                        ts REAL NOT NULL,
                        tools_count INTEGER NOT NULL DEFAULT 0,
                        elapsed_sec REAL NOT NULL DEFAULT 0.0,
                        FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
                    );
                    CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);
                    CREATE TABLE IF NOT EXISTS memories (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_id TEXT NOT NULL,
                        fact TEXT NOT NULL,
                        embedding_json TEXT NOT NULL DEFAULT '',
                        created_at REAL NOT NULL,
                        FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
                    );
                    CREATE INDEX IF NOT EXISTS idx_memories_session ON memories(session_id, id);
                    """
                )
                conn.commit()
            finally:
                conn.close()
            try:
                os.chmod(self.db_path, 0o600)
            except OSError:
                pass

    def _init_optional_mem0(self) -> None:
        """Initialize official `mem0ai` backed by local Ollama if the package is installed."""
        if not HAS_MEM0 or Mem0Memory is None:
            return
        try:
            base = ollama_base_urls()[0].rstrip("/")
            cfg = {
                "llm": {
                    "provider": "ollama",
                    "config": {"model": "lfm2.5:8b", "ollama_base_url": base},
                },
                "embedder": {
                    "provider": "ollama",
                    "config": {"model": "nomic-embed-text:latest", "ollama_base_url": base},
                },
            }
            self._mem0_client = Mem0Memory.from_config(cfg)
            self.backend_name = "mem0ai-ollama"
        except Exception:
            self._mem0_client = None
            self.backend_name = "local-mem0-sqlite"

    # ── Session CRUD ─────────────────────────────────────────────────────────
    def create_session(self, title: str = "New chat", cwd: str = "") -> ChatSession:
        sid = uuid.uuid4().hex[:12]
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO sessions (id, title, created_at, updated_at, cwd) VALUES (?, ?, ?, ?, ?)",
                    (sid, title, now, now, cwd or str(Path.home())),
                )
                conn.commit()
            finally:
                conn.close()
        return ChatSession(session_id=sid, title=title, created_at=now, updated_at=now, cwd=cwd)

    def ensure_session(self, session_id: Optional[str], cwd: str = "") -> ChatSession:
        if session_id:
            existing = self.get_session(session_id)
            if existing is not None:
                return existing
        sessions = self.list_sessions(limit=1)
        if sessions:
            return sessions[0]
        return self.create_session(title="New chat", cwd=cwd)

    def get_session(self, session_id: str) -> Optional[ChatSession]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT s.id, s.title, s.created_at, s.updated_at, s.cwd,
                           (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS msg_cnt,
                           (SELECT COUNT(*) FROM memories k WHERE k.session_id = s.id) AS mem_cnt
                    FROM sessions s WHERE s.id = ?
                    """,
                    (session_id,),
                ).fetchone()
                if row is None:
                    return None
                return ChatSession(
                    session_id=row["id"],
                    title=row["title"],
                    created_at=float(row["created_at"]),
                    updated_at=float(row["updated_at"]),
                    cwd=row["cwd"],
                    message_count=int(row["msg_cnt"]),
                    memory_count=int(row["mem_cnt"]),
                )
            finally:
                conn.close()

    def list_sessions(self, query: str = "", limit: int = 50) -> List[ChatSession]:
        q = query.strip().lower()
        with self._lock:
            conn = self._connect()
            try:
                if q:
                    rows = conn.execute(
                        """
                        SELECT s.id, s.title, s.created_at, s.updated_at, s.cwd,
                               (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS msg_cnt,
                               (SELECT COUNT(*) FROM memories k WHERE k.session_id = s.id) AS mem_cnt
                        FROM sessions s
                        WHERE LOWER(s.title) LIKE ?
                        ORDER BY s.updated_at DESC LIMIT ?
                        """,
                        (f"%{q}%", int(limit)),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT s.id, s.title, s.created_at, s.updated_at, s.cwd,
                               (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS msg_cnt,
                               (SELECT COUNT(*) FROM memories k WHERE k.session_id = s.id) AS mem_cnt
                        FROM sessions s
                        ORDER BY s.updated_at DESC LIMIT ?
                        """,
                        (int(limit),),
                    ).fetchall()
                return [
                    ChatSession(
                        session_id=r["id"],
                        title=r["title"],
                        created_at=float(r["created_at"]),
                        updated_at=float(r["updated_at"]),
                        cwd=r["cwd"],
                        message_count=int(r["msg_cnt"]),
                        memory_count=int(r["mem_cnt"]),
                    )
                    for r in rows
                ]
            finally:
                conn.close()

    def delete_session(self, session_id: str) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
                conn.execute("DELETE FROM memories WHERE session_id = ?", (session_id,))
                conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
                conn.commit()
            finally:
                conn.close()
        if self._mem0_client is not None:
            try:
                self._mem0_client.delete_all(user_id="tchiko_user", run_id=session_id)
            except Exception:
                pass

    def update_session_cwd(self, session_id: str, cwd: str) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("UPDATE sessions SET cwd = ?, updated_at = ? WHERE id = ?", (cwd, time.time(), session_id))
                conn.commit()
            finally:
                conn.close()

    # ── Messages ─────────────────────────────────────────────────────────────
    def append_message(
        self,
        session_id: str,
        role: str,
        content: str,
        tools_count: int = 0,
        elapsed_sec: float = 0.0,
    ) -> None:
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO messages (session_id, role, content, ts, tools_count, elapsed_sec) VALUES (?, ?, ?, ?, ?, ?)",
                    (session_id, role, content, now, int(tools_count), float(elapsed_sec)),
                )
                # Auto-title the session on its first user message
                if role == "user":
                    row = conn.execute("SELECT title FROM sessions WHERE id = ?", (session_id,)).fetchone()
                    if row is not None and row["title"] in ("New chat", ""):
                        conn.execute(
                            "UPDATE sessions SET title = ?, updated_at = ? WHERE id = ?",
                            (_make_session_title(content), now, session_id),
                        )
                    else:
                        conn.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (now, session_id))
                else:
                    conn.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (now, session_id))
                conn.commit()
            finally:
                conn.close()

    def get_messages(self, session_id: str, limit: int = 200) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT role, content, ts, tools_count, elapsed_sec FROM ("
                    "  SELECT id, role, content, ts, tools_count, elapsed_sec FROM messages"
                    "  WHERE session_id = ? ORDER BY id DESC LIMIT ?"
                    ") ORDER BY id ASC",
                    (session_id, int(limit)),
                ).fetchall()
                return [
                    {
                        "role": r["role"],
                        "content": r["content"],
                        "ts": float(r["ts"]),
                        "tools_count": int(r["tools_count"]),
                        "elapsed_sec": float(r["elapsed_sec"]),
                    }
                    for r in rows
                ]
            finally:
                conn.close()

    # ── Per-Session Mem0 Memory ──────────────────────────────────────────────
    def add_turn_memory(self, session_id: str, user_text: str, assistant_text: str) -> Optional[str]:
        """Store a distilled memory scoped strictly to `session_id` (via mem0ai + local SQLite)."""
        fact = _extract_memorable_fact(user_text, assistant_text)
        if not fact:
            return None

        # 1. Upstream mem0ai when installed
        if self._mem0_client is not None:
            try:
                self._mem0_client.add(
                    [
                        {"role": "user", "content": user_text[:800]},
                        {"role": "assistant", "content": assistant_text[:800]},
                    ],
                    user_id="tchiko_user",
                    run_id=session_id,
                )
            except Exception:
                pass

        # 2. Local SQLite + Ollama nomic-embed-text vector store
        emb = _embed_text_ollama(fact) if self.use_embeddings else None
        emb_json = json.dumps(emb) if emb else ""
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO memories (session_id, fact, embedding_json, created_at) VALUES (?, ?, ?, ?)",
                    (session_id, fact, emb_json, time.time()),
                )
                conn.commit()
            finally:
                conn.close()
        return fact

    def list_memories(self, session_id: str, limit: int = 30) -> List[str]:
        """Return stored memory facts for a specific chat session."""
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT fact FROM memories WHERE session_id = ? ORDER BY id DESC LIMIT ?",
                    (session_id, int(limit)),
                ).fetchall()
                return [str(r["fact"]) for r in rows]
            finally:
                conn.close()

    def search_memories(self, session_id: str, query: str, limit: int = 5) -> List[str]:
        """Retrieve top relevant memories strictly for `session_id` (mem0ai -> vector cosine -> lexical)."""
        # 1. Upstream mem0ai search when available
        if self._mem0_client is not None:
            try:
                res = self._mem0_client.search(query, user_id="tchiko_user", run_id=session_id, limit=limit)
                items = res.get("results", res) if isinstance(res, dict) else res
                facts = [str(it.get("memory") or it.get("fact") or "").strip() for it in (items or []) if isinstance(it, dict)]
                facts = [f for f in facts if f]
                if facts:
                    return facts[:limit]
            except Exception:
                pass

        # 2. Local SQLite semantic / lexical retrieval
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT fact, embedding_json FROM memories WHERE session_id = ? ORDER BY id DESC LIMIT 120",
                    (session_id,),
                ).fetchall()
            finally:
                conn.close()

        if not rows:
            return []

        q_emb = _embed_text_ollama(query) if self.use_embeddings else None
        q_tokens = set(re.findall(r"[a-z0-9_.-]{3,}", (query or "").lower()))

        scored: List[Tuple[float, str]] = []
        for idx, r in enumerate(rows):
            fact = str(r["fact"])
            score = 0.0
            if q_emb and r["embedding_json"]:
                try:
                    f_emb = json.loads(r["embedding_json"])
                    score = _cosine_sim(q_emb, f_emb)
                except Exception:
                    score = 0.0
            if score == 0.0 and q_tokens:
                f_tokens = set(re.findall(r"[a-z0-9_.-]{3,}", fact.lower()))
                overlap = len(q_tokens & f_tokens)
                score = overlap / max(1, len(q_tokens))
            # Mild recency tie-breaker
            score += max(0.0, 0.08 - idx * 0.002)
            scored.append((score, fact))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [fact for _sc, fact in scored[:limit]]
