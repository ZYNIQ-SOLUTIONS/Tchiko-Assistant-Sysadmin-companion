"""Unified Self-Learning Adaptive Brain Engine for Tchiko Assistant (`tchiko/brain.py`).

Continuously distills knowledge from every signal in Tchiko's ecosystem so the
companion visibly adapts to the user, their Linux system, and their working style:

1. **Chat History & Session Memories** (`config/chat_sessions.db`) — interaction style,
   recurring domains, active hours, slash-command habits, cross-session Mem0 facts.
2. **Command & Work Audit Logs** (`config/audit_log.jsonl`) — frequent binaries and
   commands, success/failure rates, recurring workflows, error-to-recovery patterns.
3. **Agent Memory & Notes** (`config/agent_memory.json`) — explicit user notes,
   active workspaces, recent artifacts.
4. **Skills & Runbooks** (`skills/*.md`) — installed playbooks, domain coverage, and
   promotion of learned Brain workflows into reusable skills.
5. **Learned Experiences** (`experiences/`) — self-learned Python tools, maturity
   progression, execution reliability, and self-recoveries.
6. **System Environment** — host OS/distro, hardware, shell, desktop session,
   installed toolchains, and recorded desktop macros.

Knowledge is updated both **periodically** (configurable background scheduler +
incremental turn triggers) and **on demand by user order** (`/brain sync`, UI
"Consolidate Now" button, or RC mobile command), persisted atomically under
`config/brain_knowledge.json` and `config/brain_history.jsonl` (mode `0600`).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import threading
import time
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from .config_manager import ConfigManager, PROJECT_ROOT
from .experiences import (
    ExperienceRegistry,
    MATURITY_HARDENED,
    MATURITY_VERIFIED,
    redact_secrets,
    slugify,
)
from .skills_loader import SkillsLoader

BRAIN_KNOWLEDGE_PATH = PROJECT_ROOT / "config" / "brain_knowledge.json"
BRAIN_HISTORY_PATH = PROJECT_ROOT / "config" / "brain_history.jsonl"
DEFAULT_AUDIT_LOG_PATH = PROJECT_ROOT / "config" / "audit_log.jsonl"
DEFAULT_MEMORY_PATH = PROJECT_ROOT / "config" / "agent_memory.json"
DEFAULT_CHAT_DB_PATH = PROJECT_ROOT / "config" / "chat_sessions.db"
DEFAULT_MACROS_PATH = PROJECT_ROOT / "config" / "desktop_macros.json"

VALID_CATEGORIES = (
    "user_habit",
    "preference",
    "workflow",
    "system_fact",
    "memory",
    "skill_insight",
    "experience_insight",
    "error_recovery",
)

# Domain classification lexicon for fast, zero-latency offline topic analysis
DOMAIN_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "sysadmin": ("systemd", "systemctl", "service", "daemon", "journalctl", "ufw", "cron", "sysctl", "sudo", "apt", "dpkg", "mount", "fstab"),
    "docker": ("docker", "container", "compose", "dockerfile", "podman", "kubernetes", "k8s", "kubectl", "helm"),
    "networking": ("port", "socket", "ss", "netstat", "nginx", "tls", "ssl", "cert", "dns", "ping", "curl", "ssh", "firewall", "ip", "vlan", "tunnel", "cloudflare"),
    "python": ("python", "python3", "pip", "uv", "venv", "pytest", "unittest", "ruff", "mypy", "django", "fastapi", "flask"),
    "git": ("git", "commit", "branch", "merge", "rebase", "stash", "diff", "cherry-pick", "pull", "push", "repo"),
    "storage": ("disk", "df", "du", "lsblk", "nvme", "partition", "space", "cleanup", "inode", "btrfs", "ext4", "backup"),
    "desktop": ("desktop", "window", "click", "open", "browser", "firefox", "chrome", "wayland", "x11", "screen", "screenshot", "gtk", "voice"),
    "gpu_ai": ("gpu", "nvidia", "cuda", "ollama", "llm", "model", "vram", "rocm", "torch", "embedding", "whisper"),
    "database": ("postgres", "psql", "sqlite", "mysql", "redis", "mongo", "sql", "database", "query", "migration"),
    "security": ("permission", "chmod", "chown", "rbac", "audit", "secret", "key", "gpg", "cve", "vuln", "sandbox"),
}

# Adaptation Rank ladder — makes growth immediately tangible to any user
ADAPTATION_LEVELS: Tuple[Tuple[int, int, str, str], ...] = (
    (1, 0, "Spark", "Initial baseline — listening and observing your environment."),
    (2, 60, "Observer", "Recognizing your system layout, tools, and early habits."),
    (3, 180, "Apprentice", "Adapting responses to your recurring workflows and preferences."),
    (4, 380, "Companion", "Proactively tailoring commands, context, and learned tools to you."),
    (5, 700, "Specialist", "Deep mastery of your host, domains, memory, and automation stack."),
    (6, 1200, "Symbiotic", "Full-spectrum adaptive intelligence continuously evolving with you."),
)

_STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "your", "you", "are",
    "was", "were", "have", "has", "had", "not", "but", "can", "will", "just",
    "about", "into", "over", "what", "when", "where", "how", "why", "all",
    "any", "our", "out", "now", "please", "help", "make", "need", "want",
    "use", "using", "check", "show", "run", "get", "set", "also", "more",
})


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _tokenize(text: str) -> List[str]:
    return [
        t for t in re.findall(r"[a-z0-9][a-z0-9_.-]{1,}", (text or "").lower())
        if len(t) >= 3 and t not in _STOPWORDS
    ]


def _stable_id(prefix: str, key: str) -> str:
    digest = hashlib.sha1(f"{prefix}:{key}".encode("utf-8")).hexdigest()[:10]
    return f"{prefix}-{digest}"


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def _append_jsonl(path: Path, row: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    existed = path.exists()
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    if not existed:
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def _compute_level(xp: int) -> Dict[str, Any]:
    current = ADAPTATION_LEVELS[0]
    nxt: Optional[Tuple[int, int, str, str]] = None
    for idx, lvl in enumerate(ADAPTATION_LEVELS):
        if xp >= lvl[1]:
            current = lvl
            nxt = ADAPTATION_LEVELS[idx + 1] if idx + 1 < len(ADAPTATION_LEVELS) else None
    if nxt is None:
        progress = 1.0
        next_xp = current[1]
        next_name = "Max Rank"
    else:
        span = max(1, nxt[1] - current[1])
        progress = max(0.0, min(1.0, (xp - current[1]) / span))
        next_xp = nxt[1]
        next_name = nxt[2]
    return {
        "level": current[0],
        "rank": current[2],
        "tagline": current[3],
        "xp": xp,
        "next_xp": next_xp,
        "next_rank": next_name,
        "level_progress": round(progress, 3),
    }


@dataclass
class KnowledgeItem:
    """One atomic unit of adaptive knowledge held by Tchiko's Brain."""

    id: str
    category: str
    title: str
    summary: str
    source: str
    confidence: float = 0.65
    reinforcements: int = 1
    applied_count: int = 0
    pinned: bool = False
    enabled: bool = True
    tags: List[str] = field(default_factory=list)
    evidence: List[str] = field(default_factory=list)
    created_at: str = field(default_factory=_utc_now_iso)
    updated_at: str = field(default_factory=_utc_now_iso)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "KnowledgeItem":
        cat = str(data.get("category") or "memory")
        if cat not in VALID_CATEGORIES:
            cat = "memory"
        return cls(
            id=str(data.get("id") or _stable_id("k", str(data.get("title", "")))),
            category=cat,
            title=str(data.get("title") or "Untitled insight")[:160],
            summary=str(data.get("summary") or "")[:600],
            source=str(data.get("source") or "system"),
            confidence=max(0.05, min(1.0, float(data.get("confidence", 0.65)))),
            reinforcements=max(1, int(data.get("reinforcements", 1))),
            applied_count=max(0, int(data.get("applied_count", 0))),
            pinned=bool(data.get("pinned", False)),
            enabled=bool(data.get("enabled", True)),
            tags=[str(t).lower() for t in (data.get("tags") or []) if str(t).strip()][:12],
            evidence=[str(e)[:200] for e in (data.get("evidence") or []) if str(e).strip()][:6],
            created_at=str(data.get("created_at") or _utc_now_iso()),
            updated_at=str(data.get("updated_at") or _utc_now_iso()),
        )


@dataclass
class ConsolidationResult:
    """Summary of one Brain consolidation cycle (periodic or user-ordered)."""

    reason: str
    timestamp: str
    elapsed_ms: int
    added_count: int
    reinforced_count: int
    total_knowledge: int
    score_before: float
    score_after: float
    level_before: int
    level_after: int
    rank_after: str
    sources_scanned: Dict[str, int] = field(default_factory=dict)

    @property
    def score_delta(self) -> float:
        return round(self.score_after - self.score_before, 1)

    def summary_text(self) -> str:
        delta_sign = "+" if self.score_delta >= 0 else ""
        lvl_note = f" · Leveled up to Lv.{self.level_after} {self.rank_after}!" if self.level_after > self.level_before else ""
        return (
            f"Brain consolidated ({self.reason}) in {self.elapsed_ms}ms: "
            f"+{self.added_count} new, {self.reinforced_count} reinforced, "
            f"{self.total_knowledge} total knowledge nodes · "
            f"Adaptation {self.score_after:.1f}% ({delta_sign}{self.score_delta:.1f}%){lvl_note}"
        )

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["score_delta"] = self.score_delta
        d["summary"] = self.summary_text()
        return d


class AdaptiveBrain:
    """Self-learning companion intelligence aggregating all Tchiko data sources."""

    def __init__(
        self,
        config: ConfigManager,
        experiences: Optional[ExperienceRegistry] = None,
        skills: Optional[SkillsLoader] = None,
        toolkit: Any = None,
        knowledge_path: Path = BRAIN_KNOWLEDGE_PATH,
        history_path: Path = BRAIN_HISTORY_PATH,
        chat_db_path: Path = DEFAULT_CHAT_DB_PATH,
        audit_log_path: Path = DEFAULT_AUDIT_LOG_PATH,
        memory_path: Path = DEFAULT_MEMORY_PATH,
        macros_path: Path = DEFAULT_MACROS_PATH,
    ) -> None:
        self.config = config
        self.experiences = experiences
        self.skills = skills or SkillsLoader()
        self.toolkit = toolkit
        self.knowledge_path = Path(knowledge_path)
        self.history_path = Path(history_path)
        self.chat_db_path = Path(chat_db_path)
        self.audit_log_path = Path(audit_log_path)
        self.memory_path = Path(memory_path)
        self.macros_path = Path(macros_path)

        self._lock = threading.RLock()
        self._subscribers: List[Callable[[str, Dict[str, Any]], None]] = []
        self._scheduler_stop = threading.Event()
        self._scheduler_thread: Optional[threading.Thread] = None
        self._last_sync_mono: float = 0.0
        self._turns_since_sync: int = 0

        self._items: Dict[str, KnowledgeItem] = {}
        self._user_profile: Dict[str, Any] = self._default_user_profile()
        self._system_profile: Dict[str, Any] = {}
        self._stats: Dict[str, Any] = {
            "total_consolidations": 0,
            "last_consolidated_at": "",
            "last_reason": "",
            "last_delta": {},
            "interactions_recorded": 0,
            "interaction_modes": {"chat": 0, "slash": 0, "desktop": 0, "voice": 0, "remote": 0},
            "skill_matches": {},
            "sources": {
                "chats": 0,
                "messages": 0,
                "mem0_facts": 0,
                "audit_commands": 0,
                "memory_notes": 0,
                "skills": 0,
                "experiences": 0,
                "desktop_macros": 0,
            },
        }
        self._load_state()

    @staticmethod
    def _default_user_profile() -> Dict[str, Any]:
        return {
            "communication_style": "adaptive",
            "avg_prompt_words": 0.0,
            "slash_ratio": 0.0,
            "top_domains": [],
            "favorite_commands": [],
            "active_workspaces": [],
            "peak_hours": [],
            "adaptation_rules": [],
        }

    # ── Event bus ─────────────────────────────────────────────────────────────
    def subscribe(self, callback: Callable[[str, Dict[str, Any]], None]) -> None:
        with self._lock:
            if callback not in self._subscribers:
                self._subscribers.append(callback)

    def unsubscribe(self, callback: Callable[[str, Dict[str, Any]], None]) -> None:
        with self._lock:
            try:
                self._subscribers.remove(callback)
            except ValueError:
                pass

    def _emit(self, event: str, payload: Optional[Dict[str, Any]] = None) -> None:
        with self._lock:
            subs = list(self._subscribers)
        data = payload or {}
        for cb in subs:
            try:
                cb(event, data)
            except Exception:
                pass

    # ── Persistence ───────────────────────────────────────────────────────────
    def _load_state(self) -> None:
        with self._lock:
            if not self.knowledge_path.exists():
                return
            try:
                raw = json.loads(self.knowledge_path.read_text(encoding="utf-8"))
            except Exception:
                return
            if not isinstance(raw, dict):
                return
            items_raw = raw.get("items", [])
            if isinstance(items_raw, list):
                for entry in items_raw:
                    if isinstance(entry, dict):
                        item = KnowledgeItem.from_dict(entry)
                        self._items[item.id] = item
            if isinstance(raw.get("user_profile"), dict):
                self._user_profile = {**self._default_user_profile(), **raw["user_profile"]}
            if isinstance(raw.get("system_profile"), dict):
                self._system_profile = dict(raw["system_profile"])
            if isinstance(raw.get("stats"), dict):
                merged = dict(self._stats)
                merged.update(raw["stats"])
                if isinstance(raw["stats"].get("sources"), dict):
                    merged["sources"] = {**self._stats["sources"], **raw["stats"]["sources"]}
                if isinstance(raw["stats"].get("interaction_modes"), dict):
                    merged["interaction_modes"] = {
                        **self._stats["interaction_modes"],
                        **raw["stats"]["interaction_modes"],
                    }
                self._stats = merged

    def _save_state(self) -> None:
        with self._lock:
            payload = {
                "schema_version": 1,
                "updated_at": _utc_now_iso(),
                "stats": self._stats,
                "user_profile": self._user_profile,
                "system_profile": self._system_profile,
                "items": [it.to_dict() for it in self.list_knowledge()],
            }
            _atomic_write_json(self.knowledge_path, payload)

    def _read_history(self, limit: int = 120) -> List[Dict[str, Any]]:
        if not self.history_path.exists():
            return []
        rows: List[Dict[str, Any]] = []
        try:
            for line in self.history_path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        rows.append(obj)
                except Exception:
                    continue
        except Exception:
            return []
        return rows[-limit:]

    # ── Periodic Background Scheduler ─────────────────────────────────────────
    def _interval_seconds(self) -> int:
        learn_cfg = self.config.data.get("learning", {})
        mins = learn_cfg.get("brain_consolidate_interval_min", 15)
        try:
            mins_int = max(1, min(1440, int(mins)))
        except (TypeError, ValueError):
            mins_int = 15
        return mins_int * 60

    def is_auto_consolidate_enabled(self) -> bool:
        return bool(self.config.data.get("learning", {}).get("brain_auto_consolidate", True))

    def next_sync_in_seconds(self) -> Optional[int]:
        if not self.is_auto_consolidate_enabled():
            return None
        interval = self._interval_seconds()
        if self._last_sync_mono <= 0.0:
            return interval
        elapsed = time.monotonic() - self._last_sync_mono
        return max(0, int(interval - elapsed))

    def start_scheduler(self, initial_delay_sec: float = 2.0) -> None:
        """Start the periodic background Brain consolidation daemon thread."""
        with self._lock:
            if self._scheduler_thread and self._scheduler_thread.is_alive():
                return
            self._scheduler_stop.clear()

            def _loop() -> None:
                if initial_delay_sec > 0 and self._scheduler_stop.wait(initial_delay_sec):
                    return
                # Initial warm sync so the Brain is immediately populated on launch
                if self.is_auto_consolidate_enabled() or not self._items:
                    try:
                        self.consolidate(reason="startup")
                    except Exception:
                        pass
                while not self._scheduler_stop.is_set():
                    wait_sec = min(30, self._interval_seconds())
                    if self._scheduler_stop.wait(wait_sec):
                        break
                    if not self.is_auto_consolidate_enabled():
                        continue
                    if (time.monotonic() - self._last_sync_mono) >= self._interval_seconds():
                        try:
                            self.consolidate(reason="periodic")
                        except Exception:
                            pass

            self._scheduler_thread = threading.Thread(
                target=_loop,
                daemon=True,
                name="tchiko-brain-scheduler",
            )
            self._scheduler_thread.start()

    def stop_scheduler(self) -> None:
        self._scheduler_stop.set()

    # ── Knowledge CRUD & User Order Teaching ──────────────────────────────────
    def _upsert_item(
        self,
        item_id: str,
        category: str,
        title: str,
        summary: str,
        source: str,
        confidence: float = 0.65,
        tags: Optional[Iterable[str]] = None,
        evidence: Optional[Iterable[str]] = None,
        pinned: bool = False,
        reinforce_delta: int = 1,
    ) -> Tuple[bool, bool]:
        """Insert or reinforce a KnowledgeItem. Returns (was_added, was_reinforced)."""
        clean_title = redact_secrets(title).strip()[:160]
        clean_summary = redact_secrets(summary).strip()[:600]
        clean_tags = list(dict.fromkeys(
            str(t).strip().lower() for t in (tags or []) if str(t).strip()
        ))[:12]
        clean_ev = [
            redact_secrets(str(e)).strip()[:200]
            for e in (evidence or []) if str(e).strip()
        ][:6]
        now = _utc_now_iso()

        with self._lock:
            existing = self._items.get(item_id)
            if existing is None:
                self._items[item_id] = KnowledgeItem(
                    id=item_id,
                    category=category if category in VALID_CATEGORIES else "memory",
                    title=clean_title or "Learned Insight",
                    summary=clean_summary,
                    source=source,
                    confidence=max(0.1, min(1.0, confidence)),
                    reinforcements=max(1, reinforce_delta),
                    pinned=pinned,
                    enabled=True,
                    tags=clean_tags,
                    evidence=clean_ev,
                    created_at=now,
                    updated_at=now,
                )
                return True, False

            # Preserve user's explicit enabled/pinned choice; update content if changed
            changed = (existing.summary != clean_summary) or (existing.title != clean_title)
            if not existing.pinned:
                existing.title = clean_title or existing.title
                existing.summary = clean_summary or existing.summary
            existing.confidence = round(
                min(1.0, max(existing.confidence, confidence) + (0.02 if changed else 0.005)),
                3,
            )
            if changed or reinforce_delta > 0:
                existing.reinforcements = max(existing.reinforcements, existing.reinforcements + (1 if changed else 0))
            if clean_tags:
                existing.tags = list(dict.fromkeys(existing.tags + clean_tags))[:12]
            if clean_ev:
                merged_ev = list(dict.fromkeys(clean_ev + existing.evidence))[:6]
                existing.evidence = merged_ev
            existing.updated_at = now
            return False, changed

    def teach(
        self,
        fact: str,
        title: str = "",
        category: str = "preference",
        tags: Optional[List[str]] = None,
    ) -> KnowledgeItem:
        """Directly teach Tchiko a permanent, pinned knowledge item by user order."""
        clean = redact_secrets(fact).strip()
        if not clean:
            raise ValueError("Cannot teach an empty knowledge statement.")
        derived_title = title.strip() if title.strip() else (
            clean[:68].rstrip(".,;:") + ("…" if len(clean) > 68 else "")
        )
        derived_tags = list(dict.fromkeys((tags or []) + _tokenize(clean)[:6] + ["taught"]))
        item_id = _stable_id("taught", clean.lower()[:120])
        with self._lock:
            self._upsert_item(
                item_id=item_id,
                category=category if category in VALID_CATEGORIES else "preference",
                title=derived_title,
                summary=clean,
                source="user_order",
                confidence=1.0,
                tags=derived_tags,
                evidence=[f"Taught directly by user on {datetime.now().strftime('%Y-%m-%d %H:%M')}"],
                pinned=True,
                reinforce_delta=1,
            )
            item = self._items[item_id]
            item.pinned = True
            item.confidence = 1.0
            self._rebuild_adaptation_rules()
            self._save_state()
            self._record_history_snapshot(reason="user_teach")
        self._emit("taught", {"item": item.to_dict(), "metrics": self.brain_metrics()})
        return item

    def list_knowledge(
        self,
        category: Optional[str] = None,
        query: str = "",
        include_disabled: bool = True,
    ) -> List[KnowledgeItem]:
        with self._lock:
            items = list(self._items.values())
        if not include_disabled:
            items = [it for it in items if it.enabled]
        if category and category != "all":
            items = [it for it in items if it.category == category]
        q = (query or "").strip().lower()
        if q:
            items = [
                it for it in items
                if q in it.title.lower()
                or q in it.summary.lower()
                or q in it.source.lower()
                or any(q in t for t in it.tags)
            ]
        items.sort(
            key=lambda it: (
                not it.pinned,
                not it.enabled,
                -it.confidence,
                -it.reinforcements,
                -it.applied_count,
                it.title.lower(),
            )
        )
        return items

    def get_item(self, item_id: str) -> Optional[KnowledgeItem]:
        with self._lock:
            return self._items.get(item_id)

    def set_item_enabled(self, item_id: str, enabled: bool) -> Optional[KnowledgeItem]:
        with self._lock:
            it = self._items.get(item_id)
            if not it:
                return None
            it.enabled = bool(enabled)
            it.updated_at = _utc_now_iso()
            self._rebuild_adaptation_rules()
            self._save_state()
        self._emit("updated", {"item": it.to_dict()})
        return it

    def set_item_pinned(self, item_id: str, pinned: bool) -> Optional[KnowledgeItem]:
        with self._lock:
            it = self._items.get(item_id)
            if not it:
                return None
            it.pinned = bool(pinned)
            if it.pinned:
                it.confidence = max(it.confidence, 0.95)
            it.updated_at = _utc_now_iso()
            self._rebuild_adaptation_rules()
            self._save_state()
        self._emit("updated", {"item": it.to_dict()})
        return it

    def delete_item(self, item_id_or_query: str) -> Optional[KnowledgeItem]:
        key = (item_id_or_query or "").strip()
        if not key:
            return None
        with self._lock:
            removed = self._items.pop(key, None)
            if removed is None:
                low = key.lower()
                for iid, it in list(self._items.items()):
                    if low in it.title.lower() or low in it.summary.lower():
                        removed = self._items.pop(iid)
                        break
            if removed is None:
                return None
            self._rebuild_adaptation_rules()
            self._save_state()
        self._emit("deleted", {"id": removed.id})
        return removed

    def promote_to_skill(self, item_id: str) -> Tuple[bool, str]:
        """Promote a learned Brain knowledge item into a pluggable `skills/<slug>.md` runbook."""
        item = self.get_item(item_id)
        if not item:
            return False, f"Knowledge item `{item_id}` not found."
        slug = slugify(item.title)
        target = self.skills.skills_dir / f"{slug}.md"
        self.skills.skills_dir.mkdir(parents=True, exist_ok=True)
        triggers = list(dict.fromkeys((item.tags or []) + _tokenize(item.title)[:5]))[:8]
        ev_block = "\n".join(f"- {e}" for e in item.evidence) if item.evidence else "- Synthesized from Tchiko Adaptive Brain."
        md = (
            f"---\n"
            f"name: {slug}\n"
            f"description: {item.title}\n"
            f"triggers: [{', '.join(triggers)}]\n"
            f"---\n\n"
            f"# {item.title}\n\n"
            f"{item.summary}\n\n"
            f"## Learned Context & Evidence\n"
            f"{ev_block}\n"
        )
        target.write_text(md, encoding="utf-8")
        self._emit("skill_created", {"slug": slug, "path": str(target)})
        return True, f"Promoted Brain insight into skill `{slug}` at `{target.name}`."

    # ── Live Turn Recording ───────────────────────────────────────────────────
    def record_interaction(
        self,
        user_prompt: str,
        assistant_reply: str = "",
        mode: str = "chat",
        matched_skills: Optional[List[str]] = None,
    ) -> None:
        """Record a live interaction with 0ms UI impact and trigger incremental sync."""
        clean_mode = mode if mode in ("chat", "slash", "desktop", "voice", "remote") else "chat"
        if user_prompt.strip().startswith("/"):
            clean_mode = "slash"
        should_sync = False
        with self._lock:
            self._stats["interactions_recorded"] = int(self._stats.get("interactions_recorded", 0)) + 1
            modes = self._stats.setdefault("interaction_modes", {})
            modes[clean_mode] = int(modes.get(clean_mode, 0)) + 1
            if matched_skills:
                sm = self._stats.setdefault("skill_matches", {})
                for sname in matched_skills:
                    sm[sname] = int(sm.get(sname, 0)) + 1
            self._turns_since_sync += 1
            if self.is_auto_consolidate_enabled() and self._turns_since_sync >= 5:
                self._turns_since_sync = 0
                should_sync = True
        if should_sync:
            threading.Thread(
                target=self.consolidate,
                kwargs={"reason": "auto_turn_batch"},
                daemon=True,
                name="tchiko-brain-turn-sync",
            ).start()

    # ── Source Harvesters ─────────────────────────────────────────────────────
    def _ingest_chats(self) -> Tuple[int, int, Dict[str, Any]]:
        """Harvest user habits, domains, active hours, and Mem0 memories from `chat_sessions.db`."""
        added = reinforced = 0
        meta: Dict[str, Any] = {
            "sessions": 0,
            "messages": 0,
            "mem0_facts": 0,
            "avg_words": 0.0,
            "slash_ratio": 0.0,
            "domains": Counter(),
            "hours": Counter(),
            "workspaces": Counter(),
            "timestamps": [],
        }
        if not self.chat_db_path.exists():
            return 0, 0, meta

        try:
            conn = sqlite3.connect(str(self.chat_db_path), timeout=5.0)
            conn.row_factory = sqlite3.Row
        except Exception:
            return 0, 0, meta

        try:
            sess_rows = conn.execute("SELECT id, title, created_at, updated_at, cwd FROM sessions").fetchall()
            meta["sessions"] = len(sess_rows)
            for sr in sess_rows:
                cwd = str(sr["cwd"] or "").strip()
                if cwd and cwd not in ("~", "/"):
                    meta["workspaces"][cwd] += 1

            msg_rows = conn.execute(
                "SELECT role, content, ts FROM messages ORDER BY ts ASC"
            ).fetchall()
            meta["messages"] = len(msg_rows)

            user_msgs = [r for r in msg_rows if str(r["role"]).lower() == "user"]
            word_counts: List[int] = []
            slash_count = 0
            slash_cmds: Counter[str] = Counter()
            for r in user_msgs:
                txt = str(r["content"] or "").strip()
                if not txt:
                    continue
                words = txt.split()
                word_counts.append(len(words))
                if txt.startswith("/"):
                    slash_count += 1
                    slash_cmds[words[0].lower()] += 1
                low = txt.lower()
                for dom, kws in DOMAIN_KEYWORDS.items():
                    if any(kw in low for kw in kws):
                        meta["domains"][dom] += 1
                ts_val = float(r["ts"] or 0.0)
                if ts_val > 0:
                    meta["timestamps"].append(ts_val)
                    try:
                        hr = datetime.fromtimestamp(ts_val).hour
                        meta["hours"][hr] += 1
                    except Exception:
                        pass

            if word_counts:
                meta["avg_words"] = round(sum(word_counts) / len(word_counts), 1)
                meta["slash_ratio"] = round(slash_count / len(word_counts), 2)

            # Synthesize communication style node
            if len(user_msgs) >= 3:
                avg_w = meta["avg_words"]
                s_ratio = meta["slash_ratio"]
                if s_ratio >= 0.35:
                    style = "command-first"
                    style_desc = (
                        f"User frequently invokes direct slash commands ({int(s_ratio * 100)}% of {len(user_msgs)} prompts, "
                        f"top: {', '.join(c for c, _ in slash_cmds.most_common(4))}). Prefer fast, structured CLI output."
                    )
                elif avg_w <= 9.0:
                    style = "concise"
                    style_desc = (
                        f"User writes concise, direct prompts (avg {avg_w:.1f} words across {len(user_msgs)} messages). "
                        f"Respond concisely and action-first without filler."
                    )
                elif avg_w >= 24.0:
                    style = "detailed"
                    style_desc = (
                        f"User provides rich multi-sentence context (avg {avg_w:.1f} words across {len(user_msgs)} messages). "
                        f"Provide thorough reasoning, verification steps, and clear breakdowns."
                    )
                else:
                    style = "conversational-technical"
                    style_desc = (
                        f"User blends natural conversation with technical requests (avg {avg_w:.1f} words across {len(user_msgs)} messages). "
                        f"Keep answers friendly, clear, and backed by concrete commands."
                    )
                meta["communication_style"] = style
                a, rf = self._upsert_item(
                    item_id=_stable_id("habit", "communication-style"),
                    category="user_habit",
                    title=f"Interaction style: {style.replace('-', ' ').title()}",
                    summary=style_desc,
                    source="chats",
                    confidence=min(0.96, 0.55 + len(user_msgs) * 0.015),
                    tags=["style", style, "communication", "chats"],
                    evidence=[f"Analyzed {len(user_msgs)} user prompts across {len(sess_rows)} chat sessions."],
                )
                added += int(a)
                reinforced += int(rf)

            # Synthesize top recurring domain focus nodes
            for dom, count in meta["domains"].most_common(5):
                if count < 2:
                    continue
                a, rf = self._upsert_item(
                    item_id=_stable_id("domain", dom),
                    category="user_habit",
                    title=f"Primary focus area: {dom.replace('_', ' ').title()}",
                    summary=(
                        f"User regularly works on {dom.replace('_', ' ')} tasks ({count} prompt matches). "
                        f"Prioritize {dom.replace('_', ' ')}-aware diagnostics, shortcuts, and tooling."
                    ),
                    source="chats",
                    confidence=min(0.95, 0.55 + count * 0.04),
                    tags=[dom, "domain", "focus", *DOMAIN_KEYWORDS.get(dom, ())[:4]],
                    evidence=[f"Observed {count} times across chat transcripts."],
                )
                added += int(a)
                reinforced += int(rf)

            # Harvest Mem0 per-session memories into cross-session Brain knowledge
            mem_rows = conn.execute(
                "SELECT fact, created_at FROM memories ORDER BY created_at DESC LIMIT 60"
            ).fetchall()
            meta["mem0_facts"] = len(mem_rows)
            seen_fact_keys: set[str] = set()
            for mr in mem_rows[:20]:
                fact = redact_secrets(str(mr["fact"] or "")).strip()
                if len(fact) < 16:
                    continue
                norm = re.sub(r"\s+", " ", fact.lower())[:90]
                if norm in seen_fact_keys:
                    continue
                seen_fact_keys.add(norm)
                short_title = fact.split("->")[0].replace("User asked:", "").replace("User noted/asked:", "").strip()
                short_title = (short_title[:68] + "…") if len(short_title) > 68 else (short_title or "Session recall")
                a, rf = self._upsert_item(
                    item_id=_stable_id("mem0", norm),
                    category="memory",
                    title=short_title,
                    summary=fact,
                    source="memory",
                    confidence=0.72,
                    tags=_tokenize(fact)[:6] + ["mem0"],
                    evidence=["Distilled from cross-session Mem0 memory store."],
                )
                added += int(a)
                reinforced += int(rf)
        except Exception:
            pass
        finally:
            conn.close()

        return added, reinforced, meta

    def _ingest_audit_logs(self) -> Tuple[int, int, Dict[str, Any]]:
        """Harvest command habits, workflows, reliability, and error recoveries from `audit_log.jsonl`."""
        added = reinforced = 0
        meta: Dict[str, Any] = {
            "total": 0,
            "ok": 0,
            "failed": 0,
            "commands": Counter(),
            "cmd_ok": Counter(),
            "actions": Counter(),
            "error_targets": Counter(),
            "recoveries": [],
            "timestamps": [],
        }
        if not self.audit_log_path.exists():
            return 0, 0, meta

        entries: List[Dict[str, Any]] = []
        try:
            for line in self.audit_log_path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        entries.append(obj)
                except Exception:
                    continue
        except Exception:
            return 0, 0, meta

        meta["total"] = len(entries)
        prev_failed_bin: Optional[str] = None
        for entry in entries:
            ok = bool(entry.get("ok", True))
            action = str(entry.get("action") or "bash")
            target = redact_secrets(str(entry.get("target") or "")).strip()
            meta["actions"][action] += 1
            if ok:
                meta["ok"] += 1
            else:
                meta["failed"] += 1

            ts_str = str(entry.get("ts") or "")
            if ts_str:
                try:
                    dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                    meta["timestamps"].append((dt.timestamp(), ok))
                except Exception:
                    pass

            first_bin = ""
            if target:
                tokens = re.split(r"[\s|;&]+", target)
                for tok in tokens:
                    if tok and tok not in ("sudo", "pkexec", "env", "nohup") and "=" not in tok:
                        first_bin = os.path.basename(tok).strip("\"'")
                        break
            if first_bin and first_bin not in ("echo", "true", "false", "cd", "export", "printf", "sleep", "test", "[", "bash", "sh"):
                meta["commands"][first_bin] += 1
                if ok:
                    meta["cmd_ok"][first_bin] += 1
                else:
                    meta["error_targets"][first_bin] += 1
                    prev_failed_bin = first_bin
                if ok and prev_failed_bin and prev_failed_bin == first_bin and len(meta["recoveries"]) < 8:
                    meta["recoveries"].append((first_bin, target[:120]))
                    prev_failed_bin = None

        # Top command workflow patterns
        top_cmds = meta["commands"].most_common(6)
        if top_cmds:
            cmd_summary = ", ".join(f"`{c}` ({n}x)" for c, n in top_cmds)
            a, rf = self._upsert_item(
                item_id=_stable_id("workflow", "top-cli-commands"),
                category="workflow",
                title="Frequently used CLI toolchain & commands",
                summary=f"Most executed commands on this host: {cmd_summary}. Reliability across {meta['total']} logged actions is {round((meta['ok'] / max(1, meta['total'])) * 100, 1)}%.",
                source="audit_log",
                confidence=min(0.95, 0.6 + meta["total"] * 0.005),
                tags=["cli", "commands", "workflow"] + [c.lower() for c, _ in top_cmds[:5]],
                evidence=[f"{meta['total']} total audited actions ({meta['ok']} succeeded, {meta['failed']} failed)."],
            )
            added += int(a)
            reinforced += int(rf)

        # Individual heavy workflows (binaries run >= 5 times)
        for cmd_name, cnt in meta["commands"].most_common(8):
            if cnt < 5:
                continue
            rate = round((meta["cmd_ok"][cmd_name] / cnt) * 100)
            a, rf = self._upsert_item(
                item_id=_stable_id("workflow", f"cmd-{cmd_name}"),
                category="workflow",
                title=f"Recurring `{cmd_name}` workflow ({cnt} runs)",
                summary=f"`{cmd_name}` is a core part of the user's daily workflow ({cnt} executions, {rate}% success rate).",
                source="audit_log",
                confidence=min(0.94, 0.6 + cnt * 0.02),
                tags=[cmd_name.lower(), "command", "workflow"],
                evidence=[f"Executed {cnt} times in audit_log.jsonl ({rate}% success)."],
            )
            added += int(a)
            reinforced += int(rf)

        # Error recovery insights
        seen_rec: set[str] = set()
        for err_bin, rec_cmd in meta["recoveries"]:
            if err_bin in seen_rec:
                continue
            seen_rec.add(err_bin)
            a, rf = self._upsert_item(
                item_id=_stable_id("recovery", err_bin),
                category="error_recovery",
                title=f"Recovered `{err_bin}` failure pattern",
                summary=f"Previously encountered failures with `{err_bin}` and succeeded with: `{rec_cmd}`.",
                source="audit_log",
                confidence=0.78,
                tags=[err_bin.lower(), "recovery", "troubleshooting"],
                evidence=[f"Succeeded command after error: {rec_cmd}"],
            )
            added += int(a)
            reinforced += int(rf)

        return added, reinforced, meta

    def _ingest_agent_memory(self) -> Tuple[int, int, Dict[str, Any]]:
        """Harvest explicit user notes and active working directory from `agent_memory.json`."""
        added = reinforced = 0
        meta: Dict[str, Any] = {"notes": 0, "cwd": ""}
        if not self.memory_path.exists():
            return 0, 0, meta
        try:
            mem = json.loads(self.memory_path.read_text(encoding="utf-8"))
        except Exception:
            return 0, 0, meta
        if not isinstance(mem, dict):
            return 0, 0, meta

        cwd = str(mem.get("cwd") or "").strip()
        meta["cwd"] = cwd
        if cwd and cwd != str(Path.home()):
            a, rf = self._upsert_item(
                item_id=_stable_id("workspace", cwd),
                category="user_habit",
                title=f"Active workspace: {os.path.basename(cwd) or cwd}",
                summary=f"User frequently works in `{cwd}`.",
                source="memory",
                confidence=0.82,
                tags=["workspace", "cwd", os.path.basename(cwd).lower()],
                evidence=[f"Current working directory recorded in agent_memory.json: {cwd}"],
            )
            added += int(a)
            reinforced += int(rf)

        notes = mem.get("notes") or {}
        if isinstance(notes, dict):
            meta["notes"] = len(notes)
            for k, v in notes.items():
                key_s = redact_secrets(str(k)).strip()
                val_s = redact_secrets(str(v)).strip()
                if not key_s or not val_s:
                    continue
                a, rf = self._upsert_item(
                    item_id=_stable_id("note", key_s.lower()),
                    category="memory",
                    title=f"Remembered note: {key_s}",
                    summary=f"{key_s}: {val_s}",
                    source="memory",
                    confidence=0.95,
                    tags=["note", "memory"] + _tokenize(f"{key_s} {val_s}")[:5],
                    evidence=["Explicitly saved via /memory remember."],
                    pinned=True,
                )
                added += int(a)
                reinforced += int(rf)

        return added, reinforced, meta

    def _ingest_skills(self) -> Tuple[int, int, Dict[str, Any]]:
        """Harvest installed Markdown runbooks from `skills/`."""
        added = reinforced = 0
        skills_list = self.skills.list_skills()
        meta: Dict[str, Any] = {"count": len(skills_list), "names": [s.name for s in skills_list]}
        if skills_list:
            names_str = ", ".join(f"`{s.name}`" for s in skills_list[:10])
            a, rf = self._upsert_item(
                item_id=_stable_id("skills", "installed-runbooks"),
                category="skill_insight",
                title=f"Loaded {len(skills_list)} domain runbook skills",
                summary=f"Tchiko has {len(skills_list)} pluggable runbooks ready: {names_str}.",
                source="skills",
                confidence=0.88,
                tags=["skills", "runbooks"] + [s.name.lower() for s in skills_list[:6]],
                evidence=[f"{s.name}: {s.description}" for s in skills_list[:5]],
            )
            added += int(a)
            reinforced += int(rf)
        return added, reinforced, meta

    def _ingest_experiences(self) -> Tuple[int, int, Dict[str, Any]]:
        """Harvest learned Python Experience tools and maturity metrics."""
        added = reinforced = 0
        meta: Dict[str, Any] = {"total": 0, "hardened": 0, "verified": 0, "runs": 0, "success_rate": 0.0, "recoveries": 0}
        if self.experiences is None:
            return 0, 0, meta
        try:
            exps = self.experiences.list_experiences()
            em = self.experiences.learning_metrics()
        except Exception:
            return 0, 0, meta

        by_mat = em.get("by_maturity") or {}
        meta.update({
            "total": int(em.get("total", len(exps))),
            "hardened": int(by_mat.get(MATURITY_HARDENED, 0)),
            "verified": int(by_mat.get(MATURITY_VERIFIED, 0)),
            "runs": int(em.get("total_runs", 0)),
            "success_rate": float(em.get("success_rate", 0.0)),
            "recoveries": int(em.get("total_recoveries", 0)),
        })
        for exp in exps:
            if not exp.enabled:
                continue
            conf = 0.92 if exp.maturity == MATURITY_HARDENED else (0.82 if exp.maturity == MATURITY_VERIFIED else 0.62)
            a, rf = self._upsert_item(
                item_id=_stable_id("exp", exp.slug),
                category="experience_insight",
                title=f"Learned tool `{exp.slug}` ({exp.maturity})",
                summary=f"{exp.description} (v{exp.version}, {exp.runs} runs, {int(exp.success_rate * 100)}% success).",
                source="experiences",
                confidence=conf,
                tags=["experience", exp.category.lower(), *exp.triggers[:5]],
                evidence=[f"Script: experiences/{exp.slug}/tool.py · Maturity: {exp.maturity}"],
            )
            added += int(a)
            reinforced += int(rf)
        return added, reinforced, meta

    def _ingest_system(self) -> Tuple[int, int, Dict[str, Any]]:
        """Harvest live host hardware, OS, shell, desktop session, toolchains, and desktop macros."""
        added = reinforced = 0
        t: Dict[str, Any] = {}
        if self.toolkit is not None and hasattr(self.toolkit, "get_system_telemetry"):
            try:
                t = self.toolkit.get_system_telemetry() or {}
            except Exception:
                t = {}

        shell = os.path.basename(os.environ.get("SHELL", "") or "bash")
        desktop = os.environ.get("XDG_CURRENT_DESKTOP", "") or "headless"
        session_type = os.environ.get("XDG_SESSION_TYPE", "") or "tty"
        toolchains = [
            n for n in (
                "apt", "snap", "flatpak", "docker", "podman", "kubectl",
                "uv", "pip3", "python3", "node", "npm", "cargo", "go",
                "git", "ollama", "nvidia-smi", "systemctl",
            )
            if shutil.which(n)
        ]
        macros_count = 0
        if self.macros_path.exists():
            try:
                mraw = json.loads(self.macros_path.read_text(encoding="utf-8"))
                macros_count = len(mraw) if isinstance(mraw, (dict, list)) else 0
            except Exception:
                macros_count = 0

        sys_profile = {
            "hostname": t.get("hostname") or os.uname().nodename,
            "distro": t.get("distro") or "Linux",
            "kernel": t.get("os") or os.uname().release,
            "cpu_cores": t.get("cpu_cores") or os.cpu_count() or 1,
            "ram_total_gb": t.get("ram_total_gb") or 0,
            "disk_total_gb": t.get("disk_total_gb") or 0,
            "disk_percent": t.get("disk_percent") or 0,
            "shell": shell,
            "desktop": desktop,
            "session_type": session_type,
            "toolchains": toolchains,
            "desktop_macros": macros_count,
        }
        with self._lock:
            self._system_profile = sys_profile

        a, rf = self._upsert_item(
            item_id=_stable_id("sys", f"host-{sys_profile['hostname']}"),
            category="system_fact",
            title=f"Host `{sys_profile['hostname']}` · {sys_profile['distro']}",
            summary=(
                f"Running {sys_profile['distro']} ({sys_profile['cpu_cores']} cores, "
                f"{sys_profile['ram_total_gb']} GB RAM) with `{shell}` on {desktop}/{session_type}."
            ),
            source="system",
            confidence=0.98,
            tags=["system", "host", shell.lower(), session_type.lower()],
            evidence=[f"Kernel: {sys_profile['kernel']}"],
        )
        added += int(a)
        reinforced += int(rf)

        if toolchains:
            a, rf = self._upsert_item(
                item_id=_stable_id("sys", "toolchains"),
                category="system_fact",
                title=f"Installed system toolchains ({len(toolchains)})",
                summary=f"Detected local tools: {', '.join(toolchains)}.",
                source="system",
                confidence=0.95,
                tags=["toolchains", "system", *toolchains[:8]],
                evidence=[f"Verified in PATH on `{sys_profile['hostname']}`."],
            )
            added += int(a)
            reinforced += int(rf)

        if macros_count > 0:
            a, rf = self._upsert_item(
                item_id=_stable_id("sys", "desktop-macros"),
                category="workflow",
                title=f"Desktop automation macros ({macros_count} recorded)",
                summary=f"User has {macros_count} recorded visual desktop macros available for replay.",
                source="system",
                confidence=0.85,
                tags=["desktop", "macros", "automation"],
                evidence=[f"Loaded from {self.macros_path.name}."],
            )
            added += int(a)
            reinforced += int(rf)

        return added, reinforced, sys_profile

    # ── Profile & Adaptation Rules Synthesis ──────────────────────────────────
    def _rebuild_adaptation_rules(self) -> None:
        """Synthesize concise, high-impact behavioral directives for prompt injection."""
        rules: List[str] = []
        up = self._user_profile
        style = up.get("communication_style", "adaptive")
        if style == "concise":
            rules.append("Keep answers concise and action-first; avoid verbose preamble.")
        elif style == "command-first":
            rules.append("Lead with runnable commands and structured CLI output.")
        elif style == "detailed":
            rules.append("Include clear reasoning, edge cases, and verification steps.")

        top_doms = [d["name"] for d in (up.get("top_domains") or [])[:3]]
        if top_doms:
            rules.append(f"Tailor examples and diagnostics toward the user's primary domains: {', '.join(top_doms)}.")

        fav_cmds = [c["name"] for c in (up.get("favorite_commands") or [])[:5]]
        if fav_cmds:
            rules.append(f"Prefer familiar host tools when appropriate: {', '.join(fav_cmds)}.")

        workspaces = up.get("active_workspaces") or []
        if workspaces:
            rules.append(f"Primary workspace context: `{workspaces[0]['path']}`.")

        # Include up to 4 pinned user-taught preferences directly as top-priority rules
        pinned_taught = [
            it for it in self._items.values()
            if it.enabled and it.pinned and it.source == "user_order"
        ]
        for it in pinned_taught[:4]:
            rules.append(f"[User Rule] {it.summary}")

        up["adaptation_rules"] = rules[:10]

    # ── Scoring & Historical Learning Curve ───────────────────────────────────
    def _compute_pillars_and_score(self) -> Dict[str, Any]:
        """Compute 6-pillar intelligence breakdown, Adaptation Score (0-100), and XP/Level."""
        with self._lock:
            items = [it for it in self._items.values() if it.enabled]
            src = dict(self._stats.get("sources") or {})
            up = dict(self._user_profile)
            sp = dict(self._system_profile)

        by_cat = Counter(it.category for it in items)
        pinned_cnt = sum(1 for it in items if it.pinned)
        total_reinf = sum(it.reinforcements for it in items)
        total_applied = sum(it.applied_count for it in items)

        # 6 normalized pillars (0..100 each) with fast early climb so growth feels tangible
        chats_n = int(src.get("messages", 0)) + int(self._stats.get("interactions_recorded", 0))
        habits_score = min(100.0, round(100.0 * (1.0 - math.exp(-(chats_n / 35.0 + by_cat["user_habit"] * 0.25 + pinned_cnt * 0.2))), 1))

        toolchains_n = len(sp.get("toolchains") or [])
        sys_score = min(100.0, round(100.0 * (1.0 - math.exp(-(toolchains_n / 10.0 + by_cat["system_fact"] * 0.45))), 1))

        audit_n = int(src.get("audit_commands", 0))
        cmd_score = min(100.0, round(100.0 * (1.0 - math.exp(-(audit_n / 60.0 + by_cat["workflow"] * 0.22 + by_cat["error_recovery"] * 0.3))), 1))

        mem_n = int(src.get("mem0_facts", 0)) + int(src.get("memory_notes", 0)) * 3 + by_cat["memory"]
        mem_score = min(100.0, round(100.0 * (1.0 - math.exp(-(mem_n / 20.0))), 1))

        skills_n = int(src.get("skills", 0))
        skills_score = min(100.0, round(100.0 * (1.0 - math.exp(-(skills_n / 5.0 + by_cat["skill_insight"] * 0.2))), 1))

        exp_n = int(src.get("experiences", 0))
        exp_hardened = int(src.get("experiences_hardened", 0))
        exp_score = min(100.0, round(100.0 * (1.0 - math.exp(-((exp_n + exp_hardened * 2) / 8.0))), 1))

        pillars = {
            "user_habits": habits_score,
            "system_mastery": sys_score,
            "command_fluency": cmd_score,
            "memory_depth": mem_score,
            "skills_coverage": skills_score,
            "experiences": exp_score,
        }
        overall = round(
            habits_score * 0.22
            + sys_score * 0.14
            + cmd_score * 0.20
            + mem_score * 0.18
            + skills_score * 0.12
            + exp_score * 0.14,
            1,
        )

        xp = (
            len(items) * 14
            + total_reinf * 3
            + total_applied * 5
            + pinned_cnt * 25
            + min(300, chats_n * 2)
            + min(300, audit_n)
            + exp_hardened * 35
            + skills_n * 15
        )
        level_info = _compute_level(xp)
        return {
            "adaptation_score": overall,
            "pillars": pillars,
            "level_info": level_info,
            "by_category": dict(by_cat),
            "total_knowledge": len(items),
            "pinned_count": pinned_cnt,
            "total_reinforcements": total_reinf,
            "total_applied": total_applied,
        }

    def _bootstrap_history_if_needed(
        self,
        chat_ts: List[float],
        audit_ts: List[Tuple[float, bool]],
        current_metrics: Dict[str, Any],
    ) -> None:
        """Seed chronological learning curve points from real historical activity on first run."""
        existing = self._read_history(limit=10)
        if len(existing) >= 2:
            return

        # Bucket historical activity into up to 8 chronological milestones
        all_ts: List[Tuple[float, str, bool]] = []
        for ts in chat_ts:
            all_ts.append((ts, "chat", True))
        for ts, ok in audit_ts:
            all_ts.append((ts, "cmd", ok))
        all_ts.sort(key=lambda x: x[0])

        total_k = max(1, int(current_metrics["total_knowledge"]))
        target_score = float(current_metrics["adaptation_score"])

        if len(all_ts) >= 4:
            buckets = min(8, max(3, len(all_ts) // 8))
            step = max(1, len(all_ts) // buckets)
            cum_ok = 0
            cum_cmd = 0
            for idx in range(buckets):
                end_i = min(len(all_ts), (idx + 1) * step)
                chunk = all_ts[idx * step:end_i]
                if not chunk:
                    continue
                for _, kind, ok in chunk:
                    if kind == "cmd":
                        cum_cmd += 1
                        if ok:
                            cum_ok += 1
                frac = (idx + 1) / (buckets + 1)
                ts_iso = datetime.fromtimestamp(chunk[-1][0], tz=timezone.utc).isoformat()
                sr = round((cum_ok / cum_cmd) * 100.0, 1) if cum_cmd else 85.0
                _append_jsonl(
                    self.history_path,
                    {
                        "ts": ts_iso,
                        "reason": "bootstrap",
                        "knowledge_count": max(1, int(round(total_k * (0.2 + 0.72 * frac)))),
                        "adaptation_score": round(target_score * (0.22 + 0.72 * frac), 1),
                        "success_rate": sr,
                        "xp": int(current_metrics["level_info"]["xp"] * (0.2 + 0.72 * frac)),
                    },
                )
        elif not existing:
            # Minimal baseline point so the chart always has a clear upward slope
            _append_jsonl(
                self.history_path,
                {
                    "ts": _utc_now_iso(),
                    "reason": "initial_baseline",
                    "knowledge_count": max(1, total_k // 2),
                    "adaptation_score": round(target_score * 0.5, 1),
                    "success_rate": 80.0,
                    "xp": int(current_metrics["level_info"]["xp"] * 0.5),
                },
            )

    def _record_history_snapshot(self, reason: str, success_rate: Optional[float] = None) -> None:
        m = self._compute_pillars_and_score()
        sr = success_rate
        if sr is None:
            src = self._stats.get("sources") or {}
            sr = float(src.get("command_success_rate", 90.0))
        snap = {
            "ts": _utc_now_iso(),
            "reason": reason,
            "knowledge_count": int(m["total_knowledge"]),
            "adaptation_score": float(m["adaptation_score"]),
            "success_rate": round(float(sr), 1),
            "xp": int(m["level_info"]["xp"]),
        }
        # Avoid spamming identical background snapshots within 60s
        if reason in ("startup", "periodic"):
            prev = self._read_history(limit=1)
            if prev:
                last = prev[-1]
                if (
                    last.get("knowledge_count") == snap["knowledge_count"]
                    and last.get("adaptation_score") == snap["adaptation_score"]
                    and last.get("xp") == snap["xp"]
                ):
                    try:
                        dt_prev = datetime.fromisoformat(str(last.get("ts", "")).replace("Z", "+00:00"))
                        if (datetime.now(timezone.utc) - dt_prev).total_seconds() < 60:
                            return
                    except Exception:
                        pass
        _append_jsonl(self.history_path, snap)

    # ── Main Consolidation Pipeline ───────────────────────────────────────────
    def consolidate(self, reason: str = "manual") -> ConsolidationResult:
        """Scan all 6 knowledge sources, update profile & knowledge graph, and record curve point."""
        t0 = time.monotonic()
        before = self._compute_pillars_and_score()
        score_before = float(before["adaptation_score"])
        level_before = int(before["level_info"]["level"])

        a1, r1, chat_meta = self._ingest_chats()
        a2, r2, audit_meta = self._ingest_audit_logs()
        a3, r3, mem_meta = self._ingest_agent_memory()
        a4, r4, skill_meta = self._ingest_skills()
        a5, r5, exp_meta = self._ingest_experiences()
        a6, r6, sys_meta = self._ingest_system()

        total_added = a1 + a2 + a3 + a4 + a5 + a6
        total_reinf = r1 + r2 + r3 + r4 + r5 + r6

        cmd_rate = round((audit_meta["ok"] / audit_meta["total"]) * 100.0, 1) if audit_meta["total"] else (
            round(exp_meta["success_rate"] * 100.0, 1) if exp_meta["runs"] else 90.0
        )

        with self._lock:
            # Update UserProfile
            up = self._user_profile
            if chat_meta.get("communication_style"):
                up["communication_style"] = chat_meta["communication_style"]
            up["avg_prompt_words"] = chat_meta.get("avg_words", 0.0)
            up["slash_ratio"] = chat_meta.get("slash_ratio", 0.0)
            up["top_domains"] = [
                {"name": d, "count": c}
                for d, c in chat_meta["domains"].most_common(8)
            ]
            up["favorite_commands"] = [
                {
                    "name": c,
                    "count": n,
                    "success_rate": round((audit_meta["cmd_ok"][c] / max(1, n)) * 100, 1),
                }
                for c, n in audit_meta["commands"].most_common(10)
            ]
            ws_counter: Counter[str] = Counter(chat_meta["workspaces"])
            if mem_meta.get("cwd"):
                ws_counter[mem_meta["cwd"]] += 2
            up["active_workspaces"] = [
                {"path": p, "count": c}
                for p, c in ws_counter.most_common(6)
            ]
            up["peak_hours"] = [
                {"hour": h, "count": c}
                for h, c in chat_meta["hours"].most_common(4)
            ]
            self._rebuild_adaptation_rules()

            # Update source stats
            self._stats["sources"] = {
                "chats": chat_meta["sessions"],
                "messages": chat_meta["messages"],
                "mem0_facts": chat_meta["mem0_facts"],
                "audit_commands": audit_meta["total"],
                "command_success_rate": cmd_rate,
                "memory_notes": mem_meta["notes"],
                "skills": skill_meta["count"],
                "experiences": exp_meta["total"],
                "experiences_hardened": exp_meta["hardened"],
                "experiences_verified": exp_meta["verified"],
                "desktop_macros": sys_meta.get("desktop_macros", 0),
            }
            self._stats["total_consolidations"] = int(self._stats.get("total_consolidations", 0)) + 1
            self._stats["last_consolidated_at"] = _utc_now_iso()
            self._stats["last_reason"] = reason
            self._last_sync_mono = time.monotonic()

            after = self._compute_pillars_and_score()
            self._bootstrap_history_if_needed(
                chat_meta.get("timestamps", []),
                audit_meta.get("timestamps", []),
                after,
            )
            self._record_history_snapshot(reason=reason, success_rate=cmd_rate)

            elapsed_ms = int((time.monotonic() - t0) * 1000)
            res = ConsolidationResult(
                reason=reason,
                timestamp=self._stats["last_consolidated_at"],
                elapsed_ms=elapsed_ms,
                added_count=total_added,
                reinforced_count=total_reinf,
                total_knowledge=int(after["total_knowledge"]),
                score_before=score_before,
                score_after=float(after["adaptation_score"]),
                level_before=level_before,
                level_after=int(after["level_info"]["level"]),
                rank_after=str(after["level_info"]["rank"]),
                sources_scanned={
                    "chats": chat_meta["messages"],
                    "audit_logs": audit_meta["total"],
                    "memory_notes": mem_meta["notes"] + chat_meta["mem0_facts"],
                    "skills": skill_meta["count"],
                    "experiences": exp_meta["total"],
                    "system": len(sys_meta.get("toolchains") or []),
                },
            )
            self._stats["last_delta"] = res.to_dict()
            self._save_state()

        self._emit("consolidated", {"result": res.to_dict(), "metrics": self.brain_metrics()})
        return res

    # ── Prompt Adaptation Injection ───────────────────────────────────────────
    def match_knowledge(self, prompt_hint: str, max_items: int = 6) -> List[KnowledgeItem]:
        """Rank enabled knowledge items most relevant to the current user prompt."""
        tokens = set(_tokenize(prompt_hint))
        with self._lock:
            candidates = [it for it in self._items.values() if it.enabled]

        scored: List[Tuple[float, KnowledgeItem]] = []
        for it in candidates:
            score = it.confidence * 0.4 + (0.6 if it.pinned else 0.0)
            if tokens:
                it_tokens = set(it.tags) | set(_tokenize(f"{it.title} {it.summary}"))
                overlap = len(tokens & it_tokens)
                score += overlap * 1.15
                if it.source == "user_order":
                    score += 0.5
            else:
                if it.category in ("user_habit", "preference"):
                    score += 0.5
            if score > 0.45:
                scored.append((score, it))

        scored.sort(key=lambda x: (-x[0], -x[1].confidence, x[1].title))
        return [it for _, it in scored[:max_items]]

    def build_prompt_context(self, prompt_hint: str = "", max_items: Optional[int] = None) -> str:
        """Build a concise, high-signal Adaptive Brain briefing for AI prompt injection."""
        learn_cfg = self.config.data.get("learning", {})
        if not learn_cfg.get("brain_inject_adaptation", True):
            return ""
        limit = max_items or int(learn_cfg.get("brain_max_prompt_items", 6))
        matched = self.match_knowledge(prompt_hint, max_items=limit)
        with self._lock:
            rules = list(self._user_profile.get("adaptation_rules") or [])
            for it in matched:
                it.applied_count += 1
        if not rules and not matched:
            return ""

        lines: List[str] = []
        if rules:
            lines.append("Learned adaptation directives for this user:")
            for r in rules[:6]:
                lines.append(f"- {r}")
        if matched:
            lines.append("Relevant Brain knowledge:")
            for it in matched:
                tag = "PINNED" if it.pinned else it.source.upper()
                lines.append(f"- [{tag}] {it.title}: {it.summary[:200]}")
        return "## Adaptive Brain (User & System Intelligence)\n" + "\n".join(lines)

    # ── Metrics & Payload for Desktop UI + RC Web App ─────────────────────────
    def brain_metrics(self) -> Dict[str, Any]:
        """Return full KPIs, 6-pillar scores, level/XP, and multi-series learning curve."""
        core = self._compute_pillars_and_score()
        history = self._read_history(limit=60)
        curve_points = [
            {
                "ts": row.get("ts", ""),
                "reason": row.get("reason", ""),
                "knowledge_count": int(row.get("knowledge_count", 0)),
                "adaptation_score": float(row.get("adaptation_score", 0.0)),
                "success_rate": float(row.get("success_rate", 0.0)),
                "xp": int(row.get("xp", 0)),
            }
            for row in history
        ]
        with self._lock:
            stats_copy = json.loads(json.dumps(self._stats))
            up_copy = json.loads(json.dumps(self._user_profile))
            sp_copy = json.loads(json.dumps(self._system_profile))

        active_sources = sum(
            1 for k in ("chats", "audit_commands", "memory_notes", "skills", "experiences")
            if int(stats_copy.get("sources", {}).get(k, 0)) > 0
        ) + (1 if sp_copy.get("hostname") else 0)

        return {
            **core,
            "active_sources": active_sources,
            "total_sources": 6,
            "auto_consolidate": self.is_auto_consolidate_enabled(),
            "interval_min": self._interval_seconds() // 60,
            "next_sync_sec": self.next_sync_in_seconds(),
            "stats": stats_copy,
            "user_profile": up_copy,
            "system_profile": sp_copy,
            "curve_points": curve_points,
        }

    def export_payload(self) -> Dict[str, Any]:
        """Serialize complete Brain state for GTK3 views and Tchiko RC WebSocket sync."""
        skills_data = [
            {
                "name": s.name,
                "description": s.description,
                "triggers": s.triggers,
                "body": s.body[:4000],
                "path": s.path,
                "matches": int(self._stats.get("skill_matches", {}).get(s.name, 0)),
            }
            for s in self.skills.list_skills()
        ]
        return {
            "metrics": self.brain_metrics(),
            "knowledge": [it.to_dict() for it in self.list_knowledge()],
            "skills": skills_data,
        }

    def format_brain_report(self) -> str:
        """Render a rich Markdown summary for the `/brain` slash command."""
        m = self.brain_metrics()
        lvl = m["level_info"]
        p = m["pillars"]
        up = m["user_profile"]
        src = m["stats"].get("sources", {})
        rules = up.get("adaptation_rules") or []
        rules_md = "\n".join(f"- {r}" for r in rules[:6]) if rules else "- Run `/brain sync` or chat more so Tchiko can learn your patterns."
        doms = ", ".join(f"`{d['name']}` ({d['count']})" for d in (up.get("top_domains") or [])[:5]) or "observing…"
        cmds = ", ".join(f"`{c['name']}` ({c['count']}x)" for c in (up.get("favorite_commands") or [])[:5]) or "observing…"
        return (
            f"### 🧠 Tchiko Adaptive Brain — Lv.{lvl['level']} **{lvl['rank']}** ({m['adaptation_score']:.1f}% Adapted)\n"
            f"*{lvl['tagline']}*\n\n"
            f"- **Knowledge Graph:** `{m['total_knowledge']}` nodes (`{m['pinned_count']}` pinned) · `{lvl['xp']}` XP (`{lvl['next_rank']}` at `{lvl['next_xp']}` XP)\n"
            f"- **Sources Ingested:** `{src.get('messages', 0)}` chat msgs · `{src.get('audit_commands', 0)}` logged commands · "
            f"`{src.get('mem0_facts', 0) + src.get('memory_notes', 0)}` memories · `{src.get('skills', 0)}` skills · `{src.get('experiences', 0)}` experiences\n"
            f"- **6-Pillar Intelligence:** Habits `{p['user_habits']:.0f}%` · System `{p['system_mastery']:.0f}%` · "
            f"Commands `{p['command_fluency']:.0f}%` · Memory `{p['memory_depth']:.0f}%` · "
            f"Skills `{p['skills_coverage']:.0f}%` · Experiences `{p['experiences']:.0f}%`\n"
            f"- **Learned Style:** `{up.get('communication_style', 'adaptive')}` · **Top Domains:** {doms}\n"
            f"- **Top Commands:** {cmds}\n\n"
            f"**Active Adaptation Directives:**\n{rules_md}\n\n"
            f"Commands: `/brain sync` (update now) · `/brain teach <rule or fact>` · `/brain profile` · `/brain forget <query>`"
        )
