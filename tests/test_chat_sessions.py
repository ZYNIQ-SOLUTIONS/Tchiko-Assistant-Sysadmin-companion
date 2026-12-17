"""Unit tests for multi-session chat history and per-session Mem0 memory (`tchiko/chat_sessions.py`)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tchiko.chat_sessions import PerSessionMem0Store


class TestChatSessionsAndMem0(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "chat_sessions.db"
        self.store = PerSessionMem0Store(db_path=self.db_path, use_embeddings=False)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_sessions_crud_and_auto_title(self) -> None:
        s1 = self.store.create_session(cwd="/tmp")
        self.assertEqual(s1.title, "New chat")
        self.store.append_message(s1.session_id, "user", "Install Obsidian and configure sync")
        self.store.append_message(s1.session_id, "assistant", "Installed Obsidian successfully.")

        fetched = self.store.get_session(s1.session_id)
        self.assertIsNotNone(fetched)
        assert fetched is not None
        self.assertIn("Install Obsidian", fetched.title)
        self.assertEqual(fetched.message_count, 2)

        msgs = self.store.get_messages(s1.session_id)
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[0]["role"], "user")
        self.assertEqual(msgs[1]["role"], "assistant")

    def test_per_session_memory_isolation_and_search(self) -> None:
        s1 = self.store.create_session(title="Hetzner Deploy")
        s2 = self.store.create_session(title="Docker Debug")

        self.store.add_turn_memory(s1.session_id, "My Hetzner IP is 95.216.10.20", "Saved your Hetzner server IP 95.216.10.20.")
        self.store.add_turn_memory(s2.session_id, "Postgres container crashed with OOM 137", "Increased Docker memory limit for Postgres.")

        # Session 1 recalls Hetzner, NOT Postgres
        s1_hits = self.store.search_memories(s1.session_id, "Hetzner IP", limit=5)
        self.assertEqual(len(s1_hits), 1)
        self.assertIn("95.216.10.20", s1_hits[0])

        # Session 2 recalls Postgres, NOT Hetzner
        s2_hits = self.store.search_memories(s2.session_id, "Postgres OOM", limit=5)
        self.assertEqual(len(s2_hits), 1)
        self.assertIn("Postgres", s2_hits[0])

        # Deleting session removes its messages & memories cleanly
        self.store.delete_session(s1.session_id)
        self.assertIsNone(self.store.get_session(s1.session_id))
        self.assertEqual(self.store.list_memories(s1.session_id), [])
        self.assertEqual(len(self.store.list_memories(s2.session_id)), 1)


if __name__ == "__main__":
    unittest.main()
