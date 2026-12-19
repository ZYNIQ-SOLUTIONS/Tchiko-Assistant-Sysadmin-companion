"""Unit tests for Pillar 1: Humanized Natural Conversation & Interactive Clarification."""

from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from tchiko.agent_engine import TchikoAgentEngine
from tchiko.config_manager import ConfigManager
from tchiko.conversation import (
    AskUserStreamFilter,
    ConversationAnalyzer,
    PendingTask,
    extract_suggested_command,
    is_anaphoric_run_target,
    parse_ask_user_tag,
    strip_ask_user_tags,
)
from tchiko.system_tools import LinuxSystemToolkit
from tchiko.ui_theme import strip_hidden_blocks


class TestConversationAnalyzer(unittest.TestCase):
    def setUp(self) -> None:
        self.analyzer = ConversationAnalyzer()

    def test_casual_greetings_and_thanks(self) -> None:
        for text in ("hi", "hey tchiko", "hello!", "thanks so much", "good morning"):
            dec = self.analyzer.analyze(text, memory={})
            self.assertEqual(dec.kind, "casual_chat", f"Expected casual_chat for {text!r}")
            self.assertTrue(len(dec.reply_text) > 0)

    def test_slash_commands_always_bypass_gating(self) -> None:
        for cmd in ("/doctor", "/experiences", "/learn", "$ uname -a"):
            dec = self.analyzer.analyze(cmd, memory={})
            self.assertEqual(dec.kind, "clear_task")
            self.assertEqual(dec.resolved_prompt, cmd)

    def test_anaphora_run_it_resolves_suggested_command_and_converts_sudo(self) -> None:
        mem = {
            "last_suggested_command": "sudo tailscale up --ssh",
            "history": [],
        }
        dec = self.analyzer.analyze("run it", memory=mem)
        self.assertEqual(dec.kind, "anaphora_command")
        self.assertEqual(dec.suggested_command, "pkexec tailscale up --ssh")

    def test_anaphora_run_it_falls_back_to_history_code_block(self) -> None:
        mem = {
            "history": [
                {"role": "assistant", "content": "Next step:\n```bash\nsystemctl status nginx\n```"}
            ]
        }
        dec = self.analyzer.analyze("go ahead", memory=mem)
        self.assertEqual(dec.kind, "anaphora_command")
        self.assertEqual(dec.suggested_command, "systemctl status nginx")

    def test_anaphora_run_it_asks_clarification_when_no_command_exists(self) -> None:
        dec = self.analyzer.analyze("run it", memory={})
        self.assertEqual(dec.kind, "needs_clarification")
        self.assertIsNotNone(dec.clarification)
        assert dec.clarification is not None
        self.assertTrue(len(dec.clarification.options) >= 2)

    def test_underspecified_prompts_trigger_clarification(self) -> None:
        for prompt in (
            "install something",
            "clean up",
            "fix it",
            "restart the service",
            "kill the port",
            "delete files",
            "setup my server",
        ):
            dec = self.analyzer.analyze(prompt, memory={})
            self.assertEqual(dec.kind, "needs_clarification", f"Expected clarification for {prompt!r}")
            self.assertIsNotNone(dec.clarification)
            assert dec.clarification is not None
            self.assertTrue(len(dec.clarification.question) > 5)

    def test_fix_it_proceeds_when_recent_error_in_memory(self) -> None:
        mem = {"last_output": "Error: nginx.service failed with exit code 1"}
        dec = self.analyzer.analyze("fix it", memory=mem)
        self.assertEqual(dec.kind, "clear_task")

    def test_ask_before_ambiguous_false_bypasses_preflight(self) -> None:
        dec = self.analyzer.analyze("clean up", memory={}, ask_before_ambiguous=False)
        self.assertEqual(dec.kind, "clear_task")

    def test_pending_task_merges_ordinal_reply(self) -> None:
        pending = PendingTask(
            id="clarify_1234",
            original_prompt="clean up",
            question="What level of cleanup?",
            options=["Safe audit first", "Clean safe caches", "Include Docker cache"],
        )
        dec = self.analyzer.analyze("2", memory={"pending_task": pending.to_dict()})
        self.assertEqual(dec.kind, "clarification_reply")
        self.assertIn("clean up", dec.resolved_prompt)
        self.assertIn("Clean safe caches", dec.resolved_prompt)

    def test_pending_task_cancel_phrase(self) -> None:
        pending = PendingTask(
            id="clarify_1234",
            original_prompt="delete files",
            question="Which path?",
        )
        dec = self.analyzer.analyze("nevermind", memory={"pending_task": pending.to_dict()})
        self.assertEqual(dec.kind, "cancel_pending")
        self.assertIn("cancelled", dec.reply_text.lower())

    def test_pending_task_expiry(self) -> None:
        old = PendingTask(
            id="clarify_old",
            original_prompt="clean up",
            question="Which level?",
            created_at=time.time() - 3600,
        )
        self.assertTrue(old.is_expired())
        dec = self.analyzer.analyze("check listening ports", memory={"pending_task": old.to_dict()})
        self.assertEqual(dec.kind, "clear_task")

    def test_extract_suggested_command(self) -> None:
        md = "Here is the command:\n```bash\n# comment\napt update\napt upgrade -y\n```"
        self.assertEqual(extract_suggested_command(md), "apt update && apt upgrade -y")
        inline = "Try running `systemctl restart docker` to apply."
        self.assertEqual(extract_suggested_command(inline), "systemctl restart docker")

    def test_parse_and_strip_ask_user_tags(self) -> None:
        raw = (
            "Before proceeding, I need one detail.\n"
            '<ask_user question="Which container should I restart?" context="Found 2 nginx containers.">'
            "<option>nginx-prod</option><option>nginx-staging</option></ask_user>"
        )
        req = parse_ask_user_tag(raw, original_prompt="restart nginx")
        self.assertIsNotNone(req)
        assert req is not None
        self.assertEqual(req.question, "Which container should I restart?")
        self.assertEqual(req.context, "Found 2 nginx containers.")
        self.assertEqual(req.options, ["nginx-prod", "nginx-staging"])
        self.assertEqual(strip_ask_user_tags(raw), "Before proceeding, I need one detail.")

    def test_parse_ask_user_self_closing_with_reason_alias(self) -> None:
        raw = '<ask_user question="Confirm target host?" reason="Multiple SSH hosts configured." />'
        req = parse_ask_user_tag(raw)
        self.assertIsNotNone(req)
        assert req is not None
        self.assertEqual(req.question, "Confirm target host?")
        self.assertEqual(req.context, "Multiple SSH hosts configured.")
        self.assertEqual(strip_ask_user_tags(raw), "")

    def test_is_anaphoric_run_target(self) -> None:
        self.assertTrue(is_anaphoric_run_target("it"))
        self.assertTrue(is_anaphoric_run_target("that command"))
        self.assertFalse(is_anaphoric_run_target("uname -a"))

    def test_elongated_greetings_and_natural_ambiguity(self) -> None:
        for casual in ("heyyy", "good night", "thx bro", "how are you doing?", "are you there?"):
            dec = self.analyzer.analyze(casual, memory={})
            self.assertEqual(dec.kind, "casual_chat", f"Expected casual_chat for: {casual}")

        for ambig in ("can you help me", "update my apps", "my docker is acting weird", "network is slow", "fix permissions", "delete old backups"):
            dec = self.analyzer.analyze(ambig, memory={})
            self.assertEqual(dec.kind, "needs_clarification", f"Expected needs_clarification for: {ambig}")

        # Must preserve 0% false positives on specific commands
        for clear in ("restart docker", "show listening ports", "check nginx status", "update apt packages"):
            dec = self.analyzer.analyze(clear, memory={})
            self.assertEqual(dec.kind, "clear_task", f"Unexpected clarify for clear task: {clear}")

        dec_anaph = self.analyzer.analyze("try it", memory={"last_suggested_command": "ss -tulnp"})
        self.assertEqual(dec_anaph.kind, "anaphora_command")
        self.assertEqual(dec_anaph.suggested_command, "ss -tulnp")

    def test_parse_ask_user_handles_apostrophes_gt_and_ignores_code_fences(self) -> None:
        raw = (
            "```bash\n# Command that would install the missing apt packages\n"
            "pkexec apt install -y python3-gi-cairo ydotool wtype grim\n```\n\n"
            "Which requirements would you like me to install?\n\n"
            '<ask_user question="Which of Tchiko\'s requirements (count > 0) should I install?">\n'
            "  <option>Install Tchiko's missing apt packages (python3-gi-cairo, ydotool, wtype, grim)</option>\n"
            "  <option>Install only python3-gi-cairo</option>\n"
            "  <option>Sync Tchiko's full Python env (uv sync / pyproject.toml)</option>\n"
            "  <option>Install requirements for a different project (tell me which)</option>\n"
            "</ask_user>"
        )
        req = parse_ask_user_tag(raw, original_prompt="install requirements")
        self.assertIsNotNone(req)
        assert req is not None
        self.assertEqual(req.question, "Which of Tchiko's requirements (count > 0) should I install?")
        self.assertEqual(len(req.options), 4)
        self.assertIn("Tchiko's missing apt packages", req.options[0])
        stripped = strip_ask_user_tags(raw)
        self.assertNotIn("<ask_user", stripped)
        self.assertNotIn("<option>", stripped)
        self.assertIn("Which requirements would you like me to install?", stripped)

        # Code-fenced example must not be parsed as an action or stripped
        fenced_only = 'Example:\n```xml\n<ask_user question="Demo?"><option>Yes</option></ask_user>\n```'
        self.assertIsNone(parse_ask_user_tag(fenced_only))
        self.assertIn("<ask_user", strip_ask_user_tags(fenced_only))

    def test_stream_filter_suppresses_ask_user_char_by_char(self) -> None:
        payload = (
            "Checking status < 5s.\n```xml\n<ask_user question=\"Keep\" />\n```\n"
            "Which requirements would you like me to install?\n\n"
            '<ask_user question="Which requirements should I install?">\n'
            "<option>Install Tchiko's missing apt packages</option>\n"
            "<option>Install only python3-gi-cairo</option>\n"
            "</ask_user>"
        )
        flt = AskUserStreamFilter()
        emitted = "".join(flt.feed(ch) for ch in payload) + flt.flush()
        self.assertIn("Checking status < 5s.", emitted)
        self.assertIn('<ask_user question="Keep" />', emitted)
        self.assertIn("Which requirements would you like me to install?", emitted)
        self.assertNotIn("Which requirements should I install?", emitted)
        self.assertNotIn("<option>", emitted)

    def test_agy_cli_turn_converts_ask_user_into_clarification_and_pending_task(self) -> None:
        raw_agy_reply = (
            "Which requirements would you like me to install?\n\n"
            '<ask_user question="Which requirements should I install?">\n'
            "  <option>Install Tchiko's missing apt packages (python3-gi-cairo, ydotool, wtype, grim)</option>\n"
            "  <option>Install only python3-gi-cairo</option>\n"
            "</ask_user>"
        )
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(Path(tmp) / "settings.json")
            tk = LinuxSystemToolkit(cfg)
            engine = TchikoAgentEngine(cfg, tk, experiences_dir=Path(tmp) / "exps")
            engine.agy_bin = "/bin/true"

            streamed_tokens: list[str] = []
            clar_payloads: list[dict] = []
            states: list[str] = []
            completed: list[str] = []
            phases: list[tuple[str, str]] = []

            async def fake_agy_turn(prompt, conv_id, on_thought, on_tool_call, on_token, on_state_change):
                flt = AskUserStreamFilter()
                for part in (raw_agy_reply[:30], raw_agy_reply[30:95], raw_agy_reply[95:]):
                    vis = flt.feed(part)
                    if vis:
                        on_token(vis)
                rem = flt.flush()
                if rem:
                    on_token(rem)
                return "ok", raw_agy_reply, "", {"prompt": prompt, "steps": []}

            with patch.object(engine, "_agy_turn", side_effect=fake_agy_turn):
                ok = asyncio.run(
                    engine._run_agy_cli_stream_json(
                        "install requirements",
                        on_thought=lambda _: None,
                        on_tool_call=lambda _n, _a: None,
                        on_token=streamed_tokens.append,
                        on_complete=completed.append,
                        on_state_change=states.append,
                        on_clarification_needed=clar_payloads.append,
                        on_phase=lambda p, t: phases.append((p, t)),
                    )
                )

            self.assertTrue(ok)
            joined_stream = "".join(streamed_tokens)
            self.assertNotIn("<ask_user", joined_stream)
            self.assertNotIn("<option>", joined_stream)
            self.assertEqual(len(clar_payloads), 1)
            self.assertEqual(clar_payloads[0]["question"], "Which requirements should I install?")
            self.assertEqual(len(clar_payloads[0]["options"]), 2)
            self.assertEqual(states[-1], "thinking")
            self.assertTrue(any(p == "ASK_USER" for p, _ in phases))
            self.assertIsNotNone(engine.memory.get("pending_task"))
            self.assertNotIn("<ask_user", completed[0])
            self.assertIn("Quick Clarification", completed[0])

    def test_ui_strip_hidden_blocks_formats_legacy_ask_user_xml(self) -> None:
        legacy = (
            "Pick one:\n"
            '<ask_user question="Which option?"><option>Alpha</option><option>Beta</option></ask_user>'
        )
        rendered = strip_hidden_blocks(legacy)
        self.assertNotIn("<ask_user", rendered)
        self.assertNotIn("<option>", rendered)
        self.assertIn("Which option?", rendered)
        self.assertIn("Alpha", rendered)


if __name__ == "__main__":
    unittest.main()
