"""Unit & integration tests for Tchiko Adaptive Brain (`tchiko/brain.py`, engine, RC, & charts)."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List

from tchiko.agent_engine import TchikoAgentEngine
from tchiko.brain import AdaptiveBrain
from tchiko.config_manager import ConfigManager
from tchiko.experiences import ExperienceRegistry
from tchiko.remote.service import RemoteControlService
from tchiko.skills_loader import SkillsLoader
from tchiko.system_tools import LinuxSystemToolkit


def _seed_chat_db(db_path: Path) -> None:
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE sessions (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            cwd TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            ts REAL NOT NULL,
            tools_count INTEGER NOT NULL DEFAULT 0,
            elapsed_sec REAL NOT NULL DEFAULT 0.0
        );
        CREATE TABLE memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            fact TEXT NOT NULL,
            embedding TEXT,
            created_at REAL NOT NULL
        );
        """
    )
    now = time.time()
    conn.execute(
        "INSERT INTO sessions (id, title, created_at, updated_at, cwd) VALUES (?, ?, ?, ?, ?)",
        ("s1", "Docker & systemd audit", now - 3600, now - 100, "/home/dev/infra"),
    )
    prompts = [
        "check docker containers status",
        "restart nginx systemd service",
        "inspect listening ports with ss",
        "check docker compose logs",
        "git status and diff on repo",
        "/doctor",
        "python pytest failing in docker container",
    ]
    for i, text in enumerate(prompts):
        conn.execute(
            "INSERT INTO messages (session_id, role, content, ts) VALUES (?, ?, ?, ?)",
            ("s1", "user", text, now - 3000 + i * 300),
        )
    conn.execute(
        "INSERT INTO memories (session_id, fact, created_at) VALUES (?, ?, ?)",
        ("s1", "User asked: restart nginx -> Outcome: Reloaded nginx systemd service cleanly.", now - 1200),
    )
    conn.commit()
    conn.close()


def _seed_audit_log(log_path: Path) -> None:
    rows = [
        {"ts": "2026-12-17T10:00:00+00:00", "action": "bash", "target": "docker ps -a", "ok": True},
        {"ts": "2026-12-17T10:05:00+00:00", "action": "bash", "target": "docker ps -a", "ok": True},
        {"ts": "2026-12-17T10:10:00+00:00", "action": "bash", "target": "docker logs web", "ok": False},
        {"ts": "2026-12-17T10:12:00+00:00", "action": "bash", "target": "docker logs --tail 50 web", "ok": True},
        {"ts": "2026-12-17T10:15:00+00:00", "action": "bash", "target": "docker compose ps", "ok": True},
        {"ts": "2026-12-17T10:20:00+00:00", "action": "bash", "target": "docker stats --no-stream", "ok": True},
        {"ts": "2026-12-17T10:25:00+00:00", "action": "bash", "target": "git status -sb", "ok": True},
        {"ts": "2026-12-17T10:30:00+00:00", "action": "bash", "target": "systemctl status nginx", "ok": True},
    ]
    log_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


class AdaptiveBrainTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.config = ConfigManager(config_path=self.tmp / "settings.json")
        self.exp_dir = self.tmp / "experiences"
        self.skills_dir = self.tmp / "skills"
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        (self.skills_dir / "docker-audit.md").write_text(
            "---\nname: docker-audit\ndescription: Inspect Docker containers\ntriggers: [docker, container]\n---\nRun `docker ps -a`.\n",
            encoding="utf-8",
        )
        self.chat_db = self.tmp / "chat_sessions.db"
        self.audit_log = self.tmp / "audit_log.jsonl"
        self.memory_json = self.tmp / "agent_memory.json"
        self.macros_json = self.tmp / "desktop_macros.json"
        _seed_chat_db(self.chat_db)
        _seed_audit_log(self.audit_log)
        self.memory_json.write_text(
            json.dumps({
                "cwd": "/home/dev/infra",
                "notes": {
                    "prod_server": "10.0.0.42",
                    "leaked_token": "AIzaSyA12345678901234567890123456789012345",
                },
            }),
            encoding="utf-8",
        )
        self.macros_json.write_text(json.dumps({"open_terminal": []}), encoding="utf-8")

        self.experiences = ExperienceRegistry(experiences_dir=self.exp_dir, config=self.config)
        self.experiences.ensure_starter_experiences()
        self.skills = SkillsLoader(skills_dir=self.skills_dir)
        self.toolkit = LinuxSystemToolkit(self.config)

        self.brain = AdaptiveBrain(
            config=self.config,
            experiences=self.experiences,
            skills=self.skills,
            toolkit=self.toolkit,
            knowledge_path=self.tmp / "brain_knowledge.json",
            history_path=self.tmp / "brain_history.jsonl",
            chat_db_path=self.chat_db,
            audit_log_path=self.audit_log,
            memory_path=self.memory_json,
            macros_path=self.macros_json,
        )

    def tearDown(self) -> None:
        self.brain.stop_scheduler()
        self._tmp.cleanup()

    def test_full_consolidation_ingests_all_six_sources_and_builds_curve(self) -> None:
        res = self.brain.consolidate(reason="user_order")
        self.assertGreater(res.added_count, 5)
        self.assertGreater(res.total_knowledge, 5)
        self.assertGreater(res.score_after, 20.0)
        self.assertGreaterEqual(res.level_after, 2)

        metrics = self.brain.brain_metrics()
        self.assertEqual(metrics["active_sources"], 6)
        self.assertGreaterEqual(len(metrics["curve_points"]), 2)
        up = metrics["user_profile"]
        self.assertIn("docker", [d["name"] for d in up["top_domains"]])
        self.assertIn("docker", [c["name"] for c in up["favorite_commands"]])
        self.assertTrue(any("docker" in r.lower() for r in up["adaptation_rules"]))

        # Verify secret redaction in persisted brain_knowledge.json
        raw_saved = (self.tmp / "brain_knowledge.json").read_text(encoding="utf-8")
        self.assertNotIn("AIzaSyA1234567890", raw_saved)
        self.assertIn("<REDACTED_API_KEY>", raw_saved)

    def test_teach_pin_toggle_promote_to_skill_and_forget(self) -> None:
        self.brain.consolidate(reason="initial")
        item = self.brain.teach("Always prefer uv instead of pip for Python virtualenvs")
        self.assertTrue(item.pinned)
        self.assertEqual(item.confidence, 1.0)
        self.assertEqual(item.source, "user_order")

        # Prompt injection should immediately surface the taught preference and track recalls
        ctx = self.brain.build_prompt_context("create a python virtualenv with pip")
        self.assertIn("Adaptive Brain", ctx)
        self.assertIn("uv instead of pip", ctx)
        self.assertGreaterEqual(self.brain.get_item(item.id).applied_count, 1)  # type: ignore[union-attr]

        # Promote to skill
        ok, msg = self.brain.promote_to_skill(item.id)
        self.assertTrue(ok, msg)
        self.assertTrue(any("uv" in s.body.lower() for s in self.skills.list_skills()))

        # Toggle & forget
        self.brain.set_item_enabled(item.id, False)
        self.assertFalse(self.brain.get_item(item.id).enabled)  # type: ignore[union-attr]
        removed = self.brain.delete_item(item.id)
        self.assertIsNotNone(removed)
        self.assertIsNone(self.brain.get_item(item.id))

    def test_persistence_across_reload(self) -> None:
        self.brain.consolidate(reason="initial")
        self.brain.teach("My staging Kubernetes namespace is staging-eu")
        reloaded = AdaptiveBrain(
            config=self.config,
            experiences=self.experiences,
            skills=self.skills,
            toolkit=self.toolkit,
            knowledge_path=self.tmp / "brain_knowledge.json",
            history_path=self.tmp / "brain_history.jsonl",
            chat_db_path=self.chat_db,
            audit_log_path=self.audit_log,
            memory_path=self.memory_json,
            macros_path=self.macros_json,
        )
        items = reloaded.list_knowledge(query="staging-eu")
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0].pinned)


class BrainEngineAndRemoteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.config = ConfigManager(config_path=self.tmp / "settings.json")
        self.exp_dir = self.tmp / "experiences"
        self.toolkit = LinuxSystemToolkit(self.config)
        self.engine = TchikoAgentEngine(self.config, self.toolkit, experiences_dir=self.exp_dir)
        # Isolate Brain storage to temp dir so tests never pollute real user Brain
        self.engine.brain.stop_scheduler()
        self.engine.brain = AdaptiveBrain(
            config=self.config,
            experiences=self.engine.experiences,
            skills=self.engine.skills,
            toolkit=self.toolkit,
            knowledge_path=self.tmp / "brain_knowledge.json",
            history_path=self.tmp / "brain_history.jsonl",
            chat_db_path=self.tmp / "chat.db",
            audit_log_path=self.tmp / "audit.jsonl",
            memory_path=self.tmp / "mem.json",
            macros_path=self.tmp / "macros.json",
        )

    def tearDown(self) -> None:
        self.engine.brain.stop_scheduler()
        self._tmp.cleanup()

    def test_engine_brain_slash_and_natural_order_commands(self) -> None:
        async def _run(cmd: str) -> str:
            out: List[str] = []
            handled = await self.engine._try_handle_slash_commands(
                cmd,
                on_thought=lambda _t: None,
                on_tool_call=lambda _n, _a: None,
                on_token=lambda _t: None,
                on_complete=lambda txt: out.append(txt),
                on_state_change=lambda _s: None,
                on_approval_needed=None,
            )
            self.assertTrue(handled, f"Expected '{cmd}' to be handled")
            return out[-1]

        sync_out = asyncio.run(_run("/brain sync"))
        self.assertIn("Brain Updated", sync_out)

        teach_out = asyncio.run(_run("/brain teach Prefer concise bullet replies"))
        self.assertIn("Learned & Pinned", teach_out)

        status_out = asyncio.run(_run("/brain"))
        self.assertIn("Tchiko Adaptive Brain", status_out)

        nl_out = asyncio.run(_run("update your brain now"))
        self.assertIn("Brain Updated", nl_out)

        profile_out = asyncio.run(_run("what have you learned about me?"))
        self.assertIn("Adaptive User & System Profile", profile_out)

    def test_remote_service_brain_sync_and_commands(self) -> None:
        service = RemoteControlService(
            config=self.config,
            engine=self.engine,
            toolkit=self.toolkit,
            pair_store_path=self.tmp / "rc_pair.json",
        )
        sent: List[Dict[str, Any]] = []

        async def fake_send(_client: Any, payload: Dict[str, Any]) -> None:
            sent.append(payload)

        service._send_encrypted = fake_send  # type: ignore[method-assign]

        class _DummyClient:
            safety_code = "000000"
            device_name = "TestPhone"
            ws = None

        client = _DummyClient()
        sync = service._build_state_sync(client)  # type: ignore[arg-type]
        self.assertIn("brain", sync)
        self.assertIn("metrics", sync["brain"])

        async def _run_rc() -> None:
            await service._dispatch_client_message(client, {"type": "brain_consolidate"})  # type: ignore[arg-type]
            self.assertEqual(sent[-1]["type"], "brain_sync")
            self.assertGreater(sent[-1]["brain"]["metrics"]["total_knowledge"], 0)

            await service._dispatch_client_message(
                client, {"type": "brain_teach", "fact": "Prefer systemd journalctl over syslog"}
            )  # type: ignore[arg-type]
            self.assertEqual(sent[-1]["type"], "brain_sync")
            taught_items = [k for k in sent[-1]["brain"]["knowledge"] if "journalctl" in k["summary"]]
            self.assertEqual(len(taught_items), 1)
            iid = taught_items[0]["id"]

            await service._dispatch_client_message(client, {"type": "brain_delete", "id": iid})  # type: ignore[arg-type]
            self.assertEqual(sent[-1]["type"], "brain_sync")
            self.assertFalse(any(k["id"] == iid for k in sent[-1]["brain"]["knowledge"]))

        asyncio.run(_run_rc())
        service.stop()


if __name__ == "__main__":
    unittest.main()
