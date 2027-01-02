"""Regression tests for stabilization & hardening fixes."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path

from tchiko.agent_engine import TchikoAgentEngine
from tchiko.agent_loop import (
    FailureClassifier,
    KNOWN_TOOL_TAGS,
    MUTATING_TOOLS,
    READONLY_TOOLS,
    ResilientAgentLoop,
)
from tchiko.chat_sessions import PerSessionMem0Store
from tchiko.config_manager import CONFIG_PATH, ConfigManager, supervised_permissions_template
from tchiko.conversation import ClarificationRequest, PendingTask
from tchiko.experiences import ExperienceRegistry, ExperienceValidator
from tchiko.remote.service import RemoteControlService
from tchiko.system_tools import LinuxSystemToolkit
from tchiko.ui_theme import markdown_to_pango, strip_hidden_blocks


class TestStabilizationHardening(unittest.TestCase):
    def test_tx_id_regex_matches_hyphen_and_underscore(self) -> None:
        self.assertEqual(FailureClassifier.extract_tx_id("Patched [`tx-1710000000123`] ok"), "tx-1710000000123")
        self.assertEqual(FailureClassifier.extract_tx_id("Patched [`tx_abc123`] ok"), "tx_abc123")

    def test_agent_loop_knows_and_strips_extended_tool_tags(self) -> None:
        for tag in ("k8s", "logs", "pkg", "screen", "desktop"):
            self.assertIn(tag, KNOWN_TOOL_TAGS)
        self.assertIn("k8s", READONLY_TOOLS)
        self.assertIn("screen", READONLY_TOOLS)
        for tag in ("logs", "pkg", "desktop"):
            self.assertIn(tag, MUTATING_TOOLS)

        raw = 'Checking <k8s namespace="default" /> and <screen /> and <desktop>click ok</desktop> Done.'
        cleaned = ResilientAgentLoop._strip_all_tool_tags(raw)
        self.assertEqual(cleaned, "Checking  and  and  Done.")

    def test_channel_hidden_block_stripping_keeps_final_answer(self) -> None:
        raw = "internal chain of thought<channel|>Here is the real answer."
        self.assertEqual(strip_hidden_blocks(raw), "Here is the real answer.")
        self.assertEqual(strip_hidden_blocks("<think>secret</think>Visible"), "Visible")
        pango = markdown_to_pango('Check [docs](https://example.com/?a="1")')
        self.assertIn('href="https://example.com/?a=%221%22"', pango)

    def test_tier5_ask_user_persists_pending_task_without_crashing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(Path(tmp) / "settings.json")
            cfg.set_all_permissions(True)
            tk = LinuxSystemToolkit(cfg)
            engine = TchikoAgentEngine(cfg, tk)

            clar = ClarificationRequest(
                id="clarify_1234",
                question="Which port?",
                options=["8080", "9000"],
                context="Need target port",
                original_prompt="open port",
            )
            pt = PendingTask(
                id=clar.id,
                original_prompt="open port",
                question=clar.question,
                options=list(clar.options),
                context=clar.context,
            )
            self.assertEqual(pt.id, "clarify_1234")
            self.assertEqual(pt.context, "Need target port")

            # Native tool call quoting escapes quotes cleanly
            tag = engine._native_call_to_tag("grep", {"pattern": 'foo"bar', "path": "/tmp"})
            self.assertIn("&quot;", tag)

    def test_fresh_and_tracked_config_use_supervised_policy(self) -> None:
        expected = supervised_permissions_template()
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(Path(tmp) / "settings.json")
            perms = cfg.data["permissions"]
            self.assertFalse(perms["approve_all_system_permissions"])
            self.assertEqual(perms["tool_execution_policy"], expected["tool_execution_policy"])
            self.assertTrue(perms["terminal_sandbox"])
            self.assertNotIn("*", perms.get("command_allowlist", []))
            self.assertTrue(cfg.requires_manual_review("touch /tmp/example"))
        if CONFIG_PATH.is_file():
            tracked = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            tperms = tracked.get("permissions", {})
            self.assertFalse(tperms.get("approve_all_system_permissions"))
            self.assertEqual(tperms.get("tool_execution_policy"), "request-review")
            self.assertNotIn("*", tperms.get("command_allowlist", []))
            ws = str(tracked.get("agent", {}).get("workspace_dir", ""))
            self.assertNotIn("level-78", ws)

    def test_corrupt_settings_recovery_is_supervised_not_permissive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text("{not valid json", encoding="utf-8")
            cfg = ConfigManager(path)
            perms = cfg.data["permissions"]
            self.assertFalse(perms["approve_all_system_permissions"])
            self.assertNotIn("*", perms.get("command_allowlist", []))
            self.assertEqual(perms["tool_execution_policy"], "request-review")

    def test_config_manager_rbac_and_thread_safe_save(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(Path(tmp) / "settings.json")
            cfg.set_all_permissions(False)
            cfg.data["permissions"]["non_workspace_file_access"] = "deny"
            cfg.data["agent"]["workspace_dir"] = tmp
            cfg.save(notify=False)

            # /etc/sudoers.d/ writes must be blocked
            ok, _ = cfg.is_path_allowed("/etc/sudoers.d/99-test", write=True)
            self.assertFalse(ok)

            # systemctl stop status must NOT classify as SAFE_READONLY
            tier, _ = ConfigManager.classify_command("systemctl stop status")
            self.assertNotEqual(tier, "SAFE_READONLY")
            tier_ro, _ = ConfigManager.classify_command("systemctl --no-pager status sshd")
            self.assertEqual(tier_ro, "SAFE_READONLY")

            # awk with system() must NOT classify as SAFE_READONLY
            tier_awk, _ = ConfigManager.classify_command("awk 'BEGIN{system(\"id\")}'")
            self.assertNotEqual(tier_awk, "SAFE_READONLY")

            # list_directory and grep_files respect non_workspace_file_access=deny
            tk = LinuxSystemToolkit(cfg)
            res_ls = tk.list_directory("/etc")
            self.assertFalse(res_ls.ok)
            res_grep = tk.grep_files("root", "/etc/hostname")
            self.assertFalse(res_grep.ok)

            # Concurrent saves from multiple threads do not collide
            errors = []

            def _saver(i: int) -> None:
                try:
                    cfg.data["ghost_widget"]["size"] = 100 + (i % 50)
                    cfg.save(notify=False)
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=_saver, args=(i,)) for i in range(12)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(errors, [])

    def test_risk_classifier_separators_and_mutating_subcommands(self) -> None:
        """Supervised mode must not treat mutating or chained commands as SAFE_READONLY."""
        mutating = (
            "ls & rm x",
            "ls & touch /tmp/x",
            "ls\nrm x",
            "ip link set eth0 down",
            "ip route del default",
            "date -s '2020-01-01'",
            "hostname newname",
            "journalctl --vacuum-time=1s",
            "journalctl --rotate",
            "find . -fprint /tmp/x",
            "find . -fls /tmp/x",
            "find . -fprintf /tmp/x '%p'",
            "git branch -D main",
            "git branch newbranch",
            "echo $(rm x)",
            "echo `rm x`",
            "cat <(touch /tmp/x)",
            "ls > /tmp/x",
            "ls >> /tmp/x",
            "ls 2>/tmp/x",
            "ls | tee /tmp/x",
            "env touch /tmp/x",
            "echo hi >& /tmp/owned",
            "ls >& /tmp/x",
            "env -S 'touch /tmp/pwned'",
            "awk 'BEGIN{system (\"id\")}'",
            "git diff --output=/tmp/pwned",
            "ip --batch=/tmp/evil",
            "date -us'2020-01-01 00:00:00'",
            "hostname -F/etc/hostname",
            "openssl x509 -out /tmp/x",
            "journalctl --cursor-file=/tmp/c",
            "git branch -Dmain",
            "rg --pre touch pattern",
            "env LD_PRELOAD=/tmp/hook.so ls",
            "/tmp/ls",
            "touch /tmp/approval-e2e && echo approval-e2e-pass",
            "ss --kill",
            "resolvectl flush-caches",
            "nvidia-smi -r",
            "awk -f /tmp/prog",
            "env -iS'touch /tmp/x'",
            "ip -b/tmp/cmds",
            "openssl s_client -keylogfile /tmp/k",
            "env LD_DEBUG_OUTPUT=/tmp/x ls",
            "ss -tK",
            "awk -E/tmp/prog",
            "nvidia-smi -f /tmp/out",
            "resolvectl -4 flush-caches",
            "env $'PATH=/tmp/evil' ls",
            "env GIT_TRACE=/tmp/trace git status",
            "env FOO=1 ls",
            "awk -i inplace '{print}' file",
            "awk -l mlib '{print}'",
            "awk 'BEGIN{f=\"system\"; @f(\"id\")}'",
            "echo payload >&2owned",
            "echo pwned 1>&2.log",
            "nvidia-smi -q -f=/tmp/pwned",
            "awk --inc=inplace '{print}' file",
            "awk -W include=inplace '{print}' file",
            "awk -W load=lib '{print}'",
            "awk -e 'BEGIN{print}' -f /tmp/prog",
            "awk --source 'BEGIN{print}' -i inplace file",
            "echo 'BEGIN{system(\"id\")}' | awk",
            "awk < ./payload",
            "hostname -bF/path",
            "git branch --color pwned-branch",
            "date --iso-8601 01020800",
            "date --rfc-email 01020800",
            "date --rfc-3339 seconds 01020800",
            "date -sI2020-01-01",
            "date -usI2020-01-01",
            "awk \"BEGIN{syste\\\nm(\\\"id\\\")}\"",
        )
        readonly = (
            "ip addr show",
            "ip route",
            "ip -s link",
            "date",
            "date +%F",
            "hostname",
            "hostname -I",
            "journalctl -u ssh -n 50",
            "find . -name '*.log'",
            "git branch",
            "git branch -a",
            "git branch --list",
            "ls -la | grep foo",
            "git status && df -h",
            "systemctl --no-pager status sshd",
            "ls |& grep foo",
            "ls 2>&1",
            "ls 2>/dev/null",
            "find . -name '*.log' 2>/dev/null",
            "git diff",
            "rg pattern",
            "date -Is",
            "date -Ins",
            "ss -tulnp",
            "resolvectl status",
            "nvidia-smi --query-gpu=name --format=csv",
            "nvidia-smi -i 0",
            "openssl x509 -noout -in cert.pem",
            "resolvectl -i eth0 query example.com",
            "resolvectl -4 query example.com",
            "env ls",
            "awk '{print}' file",
            "awk -F: '{print $1}' /etc/passwd",
            "awk -Fi '{print}'",
            "awk -vlimit=10 '{print}'",
            "awk -e 'BEGIN{print}' file",
            "git branch --color=always",
            "date --iso-8601",
            "date --rfc-email",
            "hostname -I",
            "date --rfc-3339 seconds",
            "date --rfc-3339=seconds",
            "awk -W source='{print}'",
            "date -Is",
            "date -uIs",
        )
        mutating_tiers = {"MUTATING_LOCAL", "PRIVILEGED_DESTRUCTIVE"}
        for cmd in mutating:
            tier, reason = ConfigManager.classify_command(cmd)
            self.assertIn(tier, mutating_tiers, f"{cmd!r} classified {tier}: {reason}")
        for cmd in readonly:
            tier, reason = ConfigManager.classify_command(cmd)
            self.assertEqual(tier, "SAFE_READONLY", f"{cmd!r} classified {tier}: {reason}")

        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(Path(tmp) / "settings.json")
            cfg.set_all_permissions(False)
            cfg.data["permissions"]["tool_execution_policy"] = "request-review"
            self.assertTrue(cfg.requires_manual_review("ls & touch /tmp/x"))
            self.assertTrue(cfg.requires_manual_review("git branch -D main"))
            self.assertFalse(cfg.requires_manual_review("ip addr show"))
            self.assertFalse(cfg.requires_manual_review("git branch --list"))

            cfg.data["permissions"]["command_allowlist"] = ["ls", "echo", "df"]
            allowed, reason = cfg.is_command_allowed("ls & rm x")
            self.assertFalse(allowed, reason)
            self.assertIn("command_allowlist", reason)

    def test_chat_sessions_get_messages_returns_latest_in_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = PerSessionMem0Store(Path(tmp) / "sessions.db")
            sess = store.create_session("Long chat")
            for i in range(10):
                store.append_message(sess.session_id, "user", f"msg-{i}")
            latest = store.get_messages(sess.session_id, limit=3)
            self.assertEqual([m["content"] for m in latest], ["msg-7", "msg-8", "msg-9"])

    def test_experience_ast_catches_direct_subprocess_import_and_multistep_rollback(self) -> None:
        code = "from subprocess import run\ndef run_me():\n    run('rm -rf /', shell=True)\n"
        rep = ExperienceValidator.validate_script(code)
        self.assertFalse(rep.ok)

        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(Path(tmp) / "settings.json")
            reg = ExperienceRegistry(Path(tmp) / "exps", cfg, seed_starters=False)
            script = (
                "import argparse, json, sys\n"
                "def run(params, dry_run=False):\n"
                "    return {'ok': True, 'summary': 'vNUM', 'details': 'ok'}\n"
                "if __name__ == '__main__':\n"
                "    print(json.dumps(run({})))\n"
            )
            for v in (1, 2, 3):
                reg.save_experience(
                    slug="multi-rb",
                    title='Quote "Test"',
                    description="test",
                    code=script.replace("vNUM", f"v{v}"),
                    triggers=["multi"],
                    auto_promote=False,
                )
            ok1, _ = reg.rollback_version("multi-rb")
            self.assertTrue(ok1)
            self.assertIn("v2", reg.get_script_source("multi-rb"))
            ok2, _ = reg.rollback_version("multi-rb")
            self.assertTrue(ok2)
            self.assertIn("v1", reg.get_script_source("multi-rb"))

    def test_rc_update_config_validation_and_malformed_numbers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(Path(tmp) / "settings.json")
            tk = LinuxSystemToolkit(cfg)
            eng = TchikoAgentEngine(cfg, tk)
            svc = RemoteControlService(
                cfg, tk, eng, port=0, use_tls=False, pair_store_path=Path(tmp) / "pair.json"
            )
            # Malformed size/opacity & invalid policy should not crash or corrupt schema
            svc._apply_config_patch(
                {
                    "permissions": {"tool_execution_policy": "INVALID_ENUM"},
                    "ghost_widget": {"size": "not-an-int", "opacity": "nan-ish"},
                }
            )
            self.assertEqual(cfg.validate_config(), [])
            svc.stop()


if __name__ == "__main__":
    unittest.main()
