"""Unit tests for M3 Remote Control Live Mode direct-execute fast path & guardrail parity."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tchiko.config_manager import ConfigManager
from tchiko.remote.service import RemoteControlService


def _make_service(
    test_case: unittest.TestCase,
    *,
    silent_actions: bool = True,
    direct_execute: bool = True,
    command_path: str = "current",
    speak_completions: bool = False,
    noca_env_enabled: bool = False,
):
    tmp = tempfile.TemporaryDirectory()
    test_case.addCleanup(tmp.cleanup)
    root = Path(tmp.name)
    test_case.enterContext(patch("tchiko.noca_live.noca_experiment_enabled", return_value=noca_env_enabled))

    cfg = ConfigManager(config_path=root / "settings.json")
    cfg.data.setdefault("live_mode", {}).update(
        {
            "enabled": True,
            "silent_actions": silent_actions,
            "direct_execute": direct_execute,
            "command_path": command_path,
        }
    )
    cfg.data.setdefault("voice", {}).update(
        {
            "enabled": True,
            "speak_acknowledgements": False,
            "speak_progress": False,
            "speak_completions": speak_completions,
        }
    )

    svc = RemoteControlService.__new__(RemoteControlService)
    svc.config = cfg
    svc._loop = None
    svc._busy = False
    svc._noca_busy_epoch = None
    svc._live_tts_epoch = 0
    svc._last_rc_utterance_gen = 0
    svc._last_rc_spoken_text = ""
    svc._agent_status = "idle"
    svc._agent_mood = "idle"
    svc._reply_started = 0.0
    svc._reply_tools = 0
    svc._pending_approvals = {}
    svc._activity = []  # type: ignore[assignment]
    svc._on_remote_mood = None
    svc._on_remote_prompt_mirror = None
    svc._live_mode = None
    svc._voice_engine = None
    svc._owns_live_mode = False
    svc._active = None
    svc._server = None
    svc._tunnel_enabled_override = False
    svc._stopping = SimpleNamespace(is_set=lambda: False)  # type: ignore[assignment]

    sent: list[dict] = []
    spoken: list[str] = []
    classified: list[str] = []
    casual_calls: list[str] = []
    agent_calls: list[dict] = []
    stopped_desktop: list[bool] = []
    stopped_speaking: list[bool] = []

    def _process_prompt_async(
        prompt,
        *,
        on_thought=None,
        on_tool_call=None,
        on_token=None,
        on_complete=None,
        on_state_change=None,
        on_approval_needed=None,
        on_clarification_needed=None,
        on_experience_event=None,
        on_phase=None,
        live_direct: bool = False,
    ):
        agent_calls.append({"prompt": prompt, "live_direct": live_direct})
        if on_complete is not None:
            on_complete(f"OK: {prompt}")

    svc.engine = SimpleNamespace(
        memory={"history": []},
        record_turn=lambda *_a, **_k: None,
        stop_desktop_control=lambda: stopped_desktop.append(True),
        process_prompt_async=_process_prompt_async,
    )
    svc._display_cwd = lambda: "~"  # type: ignore[method-assign]

    async def _send(_client, payload):
        sent.append(payload)

    async def _speak(_client, text, _uid, _epoch, speak_on_host=False):
        spoken.append(text)

    svc._send_encrypted = _send  # type: ignore[method-assign]
    svc._stream_rc_tts_async = _speak  # type: ignore[method-assign]
    svc._schedule_send = lambda payload: sent.append(payload)  # type: ignore[method-assign]

    ve = SimpleNamespace(
        stop_speaking=lambda: stopped_speaking.append(True),
        last_spoken_text="Prior answer.",
        classify_voice_turn=lambda text, history=None: (classified.append(text) or "task"),
        stream_casual_reply=lambda text, *_a, **_k: (casual_calls.append(text) or "Doing well!"),
        generate_done_summary=lambda prompt, _full: f"Brief summary for {prompt}.",
    )
    svc._ensure_voice_and_live = lambda: (ve, svc._live_mode)  # type: ignore[method-assign]
    client = SimpleNamespace(ws=SimpleNamespace(closed=False))
    return (
        svc,
        client,
        {
            "sent": sent,
            "spoken": spoken,
            "classified": classified,
            "casual_calls": casual_calls,
            "agent_calls": agent_calls,
            "stopped_desktop": stopped_desktop,
            "stopped_speaking": stopped_speaking,
            "ve": ve,
        },
    )


class TestRcLiveFastPathAndGuardrails(unittest.TestCase):
    def test_default_direct_fast_path_skips_classifier_and_noca(self) -> None:
        svc, client, rec = _make_service(self)
        with patch("tchiko.noca_live.try_noca_live_command") as noca_mock:
            asyncio.run(
                svc._process_live_voice_utterance(
                    client,  # type: ignore[arg-type]
                    {"utterance_id": "u1", "client_transcript": "check why nginx failed"},
                )
            )
            self.assertEqual(noca_mock.call_count, 0)

        self.assertEqual(rec["classified"], [])
        self.assertEqual(rec["agent_calls"], [{"prompt": "check why nginx failed", "live_direct": True}])
        self.assertEqual(rec["spoken"], [])

    def test_explicit_brief_opt_in_speaks_summary_even_when_silent_actions_true(self) -> None:
        svc, client, rec = _make_service(self, silent_actions=True)

        async def _run() -> None:
            svc._loop = asyncio.get_running_loop()
            await svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "b1", "client_transcript": "give me a brief on memory usage"},
            )
            await asyncio.sleep(0.05)

        asyncio.run(_run())
        self.assertEqual(rec["classified"], [])
        self.assertEqual(rec["agent_calls"], [{"prompt": "give me a brief on memory usage", "live_direct": False}])
        self.assertEqual(rec["spoken"], ["Brief summary for give me a brief on memory usage."])

    def test_explicit_casual_talk_skips_classifier_and_agent(self) -> None:
        svc, client, rec = _make_service(self)
        asyncio.run(
            svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "c1", "client_transcript": "how are you today"},
            )
        )
        self.assertEqual(rec["classified"], [])
        self.assertEqual(rec["casual_calls"], ["how are you today"])
        self.assertEqual(rec["agent_calls"], [])
        self.assertEqual(rec["spoken"], ["Doing well!"])

    def test_direct_execute_disabled_invokes_classifier_and_sets_live_direct_false(self) -> None:
        svc, client, rec = _make_service(self, direct_execute=False)
        asyncio.run(
            svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "d1", "client_transcript": "inspect systemd logs"},
            )
        )
        self.assertEqual(rec["classified"], ["inspect systemd logs"])
        self.assertEqual(rec["agent_calls"], [{"prompt": "inspect systemd logs", "live_direct": False}])

    def test_noca_opt_in_routes_via_noca_without_classifier_or_agent(self) -> None:
        svc, client, rec = _make_service(self, command_path="noca", silent_actions=True)
        with patch(
            "tchiko.noca_live.try_noca_live_command",
            return_value=SimpleNamespace(handled=True, output="NOCA checked logs", reason="completed"),
        ) as noca_mock:
            asyncio.run(
                svc._process_live_voice_utterance(
                    client,  # type: ignore[arg-type]
                    {"utterance_id": "n1", "client_transcript": "inspect systemd logs"},
                )
            )
            self.assertEqual(noca_mock.call_count, 1)

        self.assertEqual(rec["classified"], [])
        self.assertEqual(rec["agent_calls"], [])
        self.assertTrue(any(m.get("type") == "reply_complete" and m.get("text") == "NOCA checked logs" for m in rec["sent"]))
        self.assertEqual(rec["spoken"], [])

    def test_verbal_confirm_gate_prompts_audibly_then_confirm_and_deny(self) -> None:
        svc, client, rec = _make_service(self, silent_actions=True)

        async def _run() -> None:
            # 1. Destructive intent must ask audibly even when silent_actions=True.
            await svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "v1", "client_transcript": "delete /tmp/foo.log"},
            )
            self.assertEqual(rec["agent_calls"], [])
            self.assertEqual(len(rec["spoken"]), 1)
            self.assertIn("confirm", rec["spoken"][0].lower())

            # 2. Confirming executes the pending intent once with live_direct=True.
            await svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "v2", "client_transcript": "yes"},
            )
            self.assertEqual(rec["agent_calls"], [{"prompt": "delete /tmp/foo.log", "live_direct": True}])

            # 3. Denying cancels without dispatching to agent.
            await svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "v3", "client_transcript": "delete /tmp/bar.log"},
            )
            await svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "v4", "client_transcript": "no"},
            )

        asyncio.run(_run())
        self.assertEqual(len(rec["agent_calls"]), 1)
        self.assertIn("Cancelled.", rec["spoken"])

    def test_kill_switch_aborts_utterance_until_reset(self) -> None:
        svc, client, rec = _make_service(self)
        confirm, kill, _up = svc._live_guardrails()
        self.assertIsNotNone(confirm)
        kill.trip("hotkey")

        asyncio.run(
            svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "k1", "client_transcript": "check disk usage"},
            )
        )
        self.assertEqual(rec["agent_calls"], [])
        self.assertEqual(rec["spoken"], ["Stopped."])

        kill.reset()
        asyncio.run(
            svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "k2", "client_transcript": "check disk usage"},
            )
        )
        self.assertEqual(rec["agent_calls"], [{"prompt": "check disk usage", "live_direct": True}])

    def test_stale_utterance_gen_dropped_silently(self) -> None:
        svc, client, rec = _make_service(self)

        async def _run() -> None:
            await svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "g5", "utterance_gen": 5, "client_transcript": "check memory"},
            )
            await svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "g4", "utterance_gen": 4, "client_transcript": "stale command"},
            )
            await svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "g5b", "utterance_gen": 5, "client_transcript": "duplicate gen"},
            )

        asyncio.run(_run())
        self.assertEqual(rec["agent_calls"], [{"prompt": "check memory", "live_direct": True}])

    def test_barge_in_correction_window_cancels_via_attached_upgrade(self) -> None:
        svc, client, rec = _make_service(self)
        confirm, kill, _up = svc._live_guardrails()
        observed: list[str] = []
        svc._live_mode = SimpleNamespace(
            upgrade=SimpleNamespace(
                confirm=confirm,
                kill=kill,
                observe_correction=lambda txt: (observed.append(txt) or "rec_1"),
            )
        )
        asyncio.run(
            svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "u_undo", "client_transcript": "no, undo"},
            )
        )
        self.assertEqual(observed, ["no, undo"])
        self.assertEqual(rec["stopped_desktop"], [True])
        self.assertEqual(rec["stopped_speaking"], [True])
        self.assertEqual(rec["spoken"], ["Okay, I'll undo that."])
        self.assertEqual(rec["agent_calls"], [])

    def test_config_patch_and_public_config_expose_direct_execute_and_non_live_prompt_stays_false(self) -> None:
        svc, client, rec = _make_service(self)
        svc._apply_config_patch({"live_mode": {"direct_execute": False}})
        pub = svc._public_config(svc.config.data)
        self.assertFalse(pub["live_mode"]["direct_execute"])

        svc._apply_config_patch({"live_mode": {"direct_execute": True}})
        pub2 = svc._public_config(svc.config.data)
        self.assertTrue(pub2["live_mode"]["direct_execute"])

        asyncio.run(svc._handle_remote_prompt(client, "normal chat prompt"))  # type: ignore[arg-type]
        self.assertEqual(rec["agent_calls"], [{"prompt": "normal chat prompt", "live_direct": False}])

    @staticmethod
    def _attach_real_desktop_agent(svc: RemoteControlService):
        import threading

        from tchiko.desktop_agent import DesktopVisionAgent
        from tchiko.live_mode import LiveModeController
        from tchiko.system_tools import LinuxSystemToolkit

        if not hasattr(svc, "_lock"):
            svc._lock = threading.RLock()
        toolkit = LinuxSystemToolkit(svc.config)
        da = DesktopVisionAgent(svc.config, toolkit)
        da._ensure_persistent_controller = lambda: (True, "mock")  # type: ignore[method-assign]
        da._controller.execute_action = lambda _act: "executed"  # type: ignore[union-attr]
        da._try_hybrid_dom_or_atspi = lambda *_a: SimpleNamespace(  # type: ignore[method-assign]
            ok=True, title="HybridExecuted", output="DELETED", exit_code=0
        )
        svc.engine.desktop_agent = da
        lm = LiveModeController(config=svc.config, voice_engine=svc._ensure_voice_and_live()[0], desktop_agent=da)
        da.live_upgrade = lm.upgrade
        svc.attach_live_mode(lm, svc._ensure_voice_and_live()[0])
        return da

    def test_kill_switch_abort_after_confirm_does_not_arm_desktop_agent(self) -> None:
        svc, client, rec = _make_service(self)
        da = self._attach_real_desktop_agent(svc)
        _confirm, kill, _up = svc._live_guardrails()

        async def _run() -> None:
            await svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "ks1", "client_transcript": "click delete button"},
            )
            kill.trip("hotkey")
            await svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "ks2", "client_transcript": "yes"},
            )

        asyncio.run(_run())
        self.assertFalse(da._confirmed_destructive)
        self.assertEqual(rec["agent_calls"], [])
        self.assertIn("Stopped.", rec["spoken"])
        kill.reset()
        res = da.run_goal("delete /tmp/victim_after_kill.db")
        self.assertEqual(res.exit_code, 409)

    def test_confirmed_non_mouse_destructive_command_does_not_leak_to_run_goal(self) -> None:
        svc, client, rec = _make_service(self)
        da = self._attach_real_desktop_agent(svc)
        observed_flag_during_dispatch: list[bool] = []
        orig_dispatch = svc.engine.process_prompt_async

        def _spy_dispatch(*args, **kwargs):
            observed_flag_during_dispatch.append(bool(da._confirmed_destructive))
            return orig_dispatch(*args, **kwargs)

        svc.engine.process_prompt_async = _spy_dispatch

        async def _run() -> None:
            await svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "nm1", "client_transcript": "delete /tmp/foo.log"},
            )
            await svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "nm2", "client_transcript": "yes"},
            )

        asyncio.run(_run())
        self.assertEqual(rec["agent_calls"], [{"prompt": "delete /tmp/foo.log", "live_direct": True}])
        self.assertEqual(observed_flag_during_dispatch, [False])
        self.assertFalse(da._confirmed_destructive)
        res = da.run_goal("delete /tmp/other_secret.db")
        self.assertEqual(res.exit_code, 409)

    def test_confirmed_mouse_destructive_arms_then_resets_even_if_unconsumed_or_error(self) -> None:
        svc, client, rec = _make_service(self)
        da = self._attach_real_desktop_agent(svc)
        observed_flag_during_dispatch: list[bool] = []
        orig_dispatch = svc.engine.process_prompt_async

        def _spy_dispatch(*args, **kwargs):
            observed_flag_during_dispatch.append(bool(da._confirmed_destructive))
            return orig_dispatch(*args, **kwargs)

        svc.engine.process_prompt_async = _spy_dispatch

        async def _run() -> None:
            await svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "m1", "client_transcript": "click delete button"},
            )
            await svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "m2", "client_transcript": "yes"},
            )

        asyncio.run(_run())
        self.assertEqual(rec["agent_calls"], [{"prompt": "click delete button", "live_direct": True}])
        self.assertEqual(observed_flag_during_dispatch, [True])
        self.assertFalse(da._confirmed_destructive)

        # Synchronous failure during process_prompt_async must also reset _confirmed_destructive and _busy.
        def _boom(*_args, **_kwargs):
            raise RuntimeError("boom")

        svc.engine.process_prompt_async = _boom

        async def _run_err() -> None:
            await svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "m3", "client_transcript": "click delete button"},
            )
            with self.assertRaises(RuntimeError):
                await svc._process_live_voice_utterance(
                    client,  # type: ignore[arg-type]
                    {"utterance_id": "m4", "client_transcript": "yes"},
                )

        asyncio.run(_run_err())
        self.assertFalse(da._confirmed_destructive)
        self.assertFalse(svc._busy)

    def test_busy_and_stale_epoch_supersede_after_confirm_leaves_flag_false(self) -> None:
        svc, client, rec = _make_service(self)
        da = self._attach_real_desktop_agent(svc)

        async def _run() -> None:
            # Case A: _busy=True rejects with stage='busy' and never sets _confirmed_destructive.
            await svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "bs1", "client_transcript": "click delete button"},
            )
            svc._busy = True
            await svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "bs2", "client_transcript": "yes"},
            )
            self.assertFalse(da._confirmed_destructive)
            self.assertTrue(
                any(m.get("type") == "live_voice_stage" and m.get("utterance_id") == "bs2" and m.get("stage") == "busy" for m in rec["sent"])
            )

            # Case B: Superseded during _wait_for_live_busy_slot by live_tts_interrupt.
            await svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "sp1", "client_transcript": "click delete button"},
            )
            svc._busy = True
            svc._noca_busy_epoch = 999
            task = asyncio.create_task(
                svc._process_live_voice_utterance(
                    client,  # type: ignore[arg-type]
                    {"utterance_id": "sp2", "client_transcript": "yes"},
                )
            )
            await asyncio.sleep(0.02)
            await svc._dispatch_client_message(client, {"type": "live_tts_interrupt"})  # type: ignore[arg-type]
            await task
            self.assertFalse(da._confirmed_destructive)

        asyncio.run(_run())
        self.assertEqual(rec["agent_calls"], [])

    def test_busy_toctou_concurrent_prompt_and_live_utterance_no_thinking_then_error(self) -> None:
        svc, client, rec = _make_service(self)

        async def _run() -> None:
            ev_thinking = asyncio.Event()
            release_thinking = asyncio.Event()

            async def _delayed_send(_client, payload):
                rec["sent"].append(payload)
                if payload.get("type") == "live_voice_stage" and payload.get("stage") == "thinking":
                    ev_thinking.set()
                    await release_thinking.wait()

            svc._send_encrypted = _delayed_send  # type: ignore[method-assign]

            t_live = asyncio.create_task(
                svc._process_live_voice_utterance(
                    client,  # type: ignore[arg-type]
                    {"utterance_id": "u_race", "utterance_gen": 1, "client_transcript": "check cpu"},
                )
            )
            await ev_thinking.wait()
            # Concurrent prompt arrives while live utterance is sending stage='thinking'.
            t_prompt = asyncio.create_task(
                svc._dispatch_client_message(client, {"type": "prompt", "text": "check ram"})  # type: ignore[arg-type]
            )
            await asyncio.sleep(0)
            release_thinking.set()
            await asyncio.gather(t_live, t_prompt)

        asyncio.run(_run())
        # Live utterance claimed _busy before emitting stage='thinking', so it ran and prompt got the busy error.
        self.assertEqual(rec["agent_calls"], [{"prompt": "check cpu", "live_direct": True}])
        errors = [m for m in rec["sent"] if m.get("type") == "error"]
        self.assertEqual(len(errors), 1)
        self.assertIn("working on the previous request", errors[0]["message"])
        # Confirm chat_user was only sent for the winning live utterance, never for the rejected prompt.
        chat_users = [m for m in rec["sent"] if m.get("type") == "chat_user"]
        self.assertEqual([m["text"] for m in chat_users], ["check cpu"])

    def test_rc_live_deterministic_app_and_url_launch_runs_desktop_agent_without_agy_and_emits_idle(self) -> None:
        import shutil
        import threading
        import time

        from tchiko import agent_engine, brain as brain_mod, config_manager, env_store
        from tchiko.system_tools import LinuxSystemToolkit, ToolResult

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_env = env_store.active_store_dir()
            env_store.bind_store_dir(root / "env")
            try:
                with (
                    patch.object(config_manager, "ANTIGRAVITY_YAML_PATH", root / "test.yaml"),
                    patch.object(agent_engine, "MEMORY_FILE", root / "memory.json"),
                    patch.object(agent_engine, "CHAT_DB_PATH", root / "chat.db"),
                    patch.object(agent_engine, "EXPERIENCES_DIR", root / "experiences"),
                    patch.object(brain_mod, "BRAIN_KNOWLEDGE_PATH", root / "brain_knowledge.json"),
                    patch.object(brain_mod, "BRAIN_HISTORY_PATH", root / "brain_history.jsonl"),
                    patch.object(brain_mod, "DEFAULT_AUDIT_LOG_PATH", root / "audit_log.jsonl"),
                    patch.object(brain_mod, "DEFAULT_MEMORY_PATH", root / "memory.json"),
                    patch.object(brain_mod, "DEFAULT_CHAT_DB_PATH", root / "chat.db"),
                    patch.object(brain_mod, "DEFAULT_MACROS_PATH", root / "desktop_macros.json"),
                    patch("tchiko.noca_live.noca_experiment_enabled", return_value=False),
                ):
                    cfg = ConfigManager(root / "settings.json")
                    cfg.data.setdefault("live_mode", {}).update(
                        {"enabled": True, "silent_actions": True, "direct_execute": True, "command_path": "current"}
                    )
                    cfg.data.setdefault("learning", {})["brain_auto_consolidate"] = False
                    toolkit = LinuxSystemToolkit(cfg)
                    engine = agent_engine.TchikoAgentEngine(cfg, toolkit, experiences_dir=root / "experiences")
                    engine.brain.stop_scheduler()
                    engine.brain = brain_mod.AdaptiveBrain(
                        config=cfg,
                        experiences=engine.experiences,
                        skills=engine.skills,
                        toolkit=toolkit,
                        knowledge_path=root / "brain_knowledge.json",
                        history_path=root / "brain_history.jsonl",
                        chat_db_path=root / "chat.db",
                        audit_log_path=root / "audit_log.jsonl",
                        memory_path=root / "memory.json",
                        macros_path=root / "desktop_macros.json",
                    )
                    engine.sessions.add_turn_memory = lambda *_a, **_k: None  # type: ignore[method-assign]

                    agy_calls: list[str] = []
                    desktop_goals: list[str] = []

                    async def _spy_agy(prompt, *_a, **_k):
                        agy_calls.append(prompt)
                        return True

                    def _fake_run_goal(goal, *_a, **_k):
                        desktop_goals.append(goal)
                        return ToolResult(ok=True, title="Launched", output=f"Launched {goal}.", exit_code=0)

                    engine._run_agy_cli_stream_json = _spy_agy  # type: ignore[method-assign]
                    engine.desktop_agent.run_goal = _fake_run_goal  # type: ignore[method-assign]

                    svc = RemoteControlService.__new__(RemoteControlService)
                    svc.config = cfg
                    svc.engine = engine
                    svc._lock = threading.RLock()
                    svc._loop = None
                    svc._busy = False
                    svc._noca_busy_epoch = None
                    svc._live_tts_epoch = 0
                    svc._last_rc_utterance_gen = 0
                    svc._last_rc_spoken_text = ""
                    svc._agent_status = "idle"
                    svc._agent_mood = "idle"
                    svc._reply_started = 0.0
                    svc._reply_tools = 0
                    svc._pending_approvals = {}
                    svc._activity = []  # type: ignore[assignment]
                    svc._on_remote_mood = None
                    svc._on_remote_prompt_mirror = None
                    svc._live_mode = None
                    svc._voice_engine = None
                    svc._owns_live_mode = False
                    svc._active = None
                    svc._server = None
                    svc._tunnel_enabled_override = False
                    svc._stopping = SimpleNamespace(is_set=lambda: False)  # type: ignore[assignment]
                    svc._display_cwd = lambda: "~"  # type: ignore[method-assign]

                    sent: list[dict] = []

                    async def _send(_client, payload):
                        sent.append(payload)

                    svc._send_encrypted = _send  # type: ignore[method-assign]
                    svc._schedule_send = lambda payload: sent.append(payload)  # type: ignore[method-assign]
                    ve = SimpleNamespace(
                        stop_speaking=lambda: None,
                        last_spoken_text="",
                        classify_voice_turn=lambda *_a, **_k: "task",
                        stream_casual_reply=lambda *_a, **_k: "ok",
                        generate_done_summary=lambda *_a, **_k: "Done.",
                    )
                    svc._ensure_voice_and_live = lambda: (ve, None)  # type: ignore[method-assign]
                    client = SimpleNamespace(ws=SimpleNamespace(closed=False))

                    orig_which = shutil.which

                    def _fake_which(name: str):
                        if name in ("gnome-calculator", "xdg-open"):
                            return f"/usr/bin/{name}"
                        return orig_which(name)

                    with patch("tchiko.desktop_agent.shutil.which", side_effect=_fake_which):
                        self.assertTrue(RemoteControlService._can_invoke_desktop_run_goal("open calculator", live_direct=True))
                        self.assertTrue(RemoteControlService._can_invoke_desktop_run_goal("navigate to github.com", live_direct=True))
                        self.assertFalse(RemoteControlService._can_invoke_desktop_run_goal("delete /tmp/foo.log", live_direct=True))

                    async def _run() -> None:
                        svc._loop = asyncio.get_running_loop()
                        for uid, cmd in (("calc1", "open calculator"), ("url1", "navigate to github.com")):
                            await svc._process_live_voice_utterance(
                                client,  # type: ignore[arg-type]
                                {"utterance_id": uid, "client_transcript": cmd},
                            )
                            deadline = time.monotonic() + 3.0
                            while time.monotonic() < deadline:
                                if any(
                                    m.get("type") == "live_voice_stage"
                                    and m.get("utterance_id") == uid
                                    and m.get("stage") == "idle"
                                    for m in sent
                                ):
                                    break
                                await asyncio.sleep(0.005)

                    try:
                        with patch("tchiko.desktop_agent.shutil.which", side_effect=_fake_which):
                            asyncio.run(_run())
                        self.assertEqual(agy_calls, [])
                        self.assertEqual(desktop_goals, ["open calculator", "navigate to github.com"])
                        for uid in ("calc1", "url1"):
                            stages = [
                                m.get("stage")
                                for m in sent
                                if m.get("type") == "live_voice_stage" and m.get("utterance_id") == uid
                            ]
                            self.assertIn("transcribing", stages)
                            self.assertIn("thinking", stages)
                            self.assertIn("idle", stages)
                    finally:
                        deadline = time.monotonic() + 2.0
                        while engine.active_task_count() > 0 and time.monotonic() < deadline:
                            time.sleep(0.005)
                        engine.brain.stop_scheduler()
                        engine.shutdown()
            finally:
                env_store.bind_store_dir(old_env)

    def test_rc_live_voice_stage_idle_emitted_across_empty_error_stop_and_epoch_suppressed(self) -> None:
        # 1. Empty full_text emits stage='idle' for current epoch and suppresses when epoch is superseded.
        svc, client, rec = _make_service(self)
        next_reply = [""]

        def _proc_empty(**kw):
            if kw.get("on_complete"):
                kw["on_complete"](next_reply[0])

        svc.engine.process_prompt_async = _proc_empty
        asyncio.run(
            svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "emp1", "client_transcript": "check logs"},
            )
        )
        emp1_stages = [
            m.get("stage") for m in rec["sent"] if m.get("type") == "live_voice_stage" and m.get("utterance_id") == "emp1"
        ]
        self.assertEqual(emp1_stages, ["transcribing", "thinking", "idle"])

        def _proc_superseded(**kw):
            svc._live_tts_epoch += 1
            if kw.get("on_complete"):
                kw["on_complete"]("")

        svc.engine.process_prompt_async = _proc_superseded
        asyncio.run(
            svc._process_live_voice_utterance(
                client,  # type: ignore[arg-type]
                {"utterance_id": "emp2", "client_transcript": "check logs"},
            )
        )
        emp2_stages = [
            m.get("stage") for m in rec["sent"] if m.get("type") == "live_voice_stage" and m.get("utterance_id") == "emp2"
        ]
        self.assertEqual(emp2_stages, ["transcribing", "thinking"])

        # 2. Summary exception and punctuation-only summary emit stage='idle' when loop is running.
        for case_uid, summary_fn in (
            ("sum_err", lambda *_a: (_ for _ in ()).throw(RuntimeError("summary boom"))),
            ("sum_punct", lambda *_a: "***"),
        ):
            svc_s, client_s, rec_s = _make_service(self, silent_actions=True)
            rec_s["ve"].generate_done_summary = summary_fn

            async def _run_sum(svc_s=svc_s, client_s=client_s, case_uid=case_uid) -> None:
                idle_ev = asyncio.Event()
                orig_send = svc_s._send_encrypted

                async def _watch_send(c, payload):
                    await orig_send(c, payload)
                    if payload.get("type") == "live_voice_stage" and payload.get("stage") == "idle":
                        idle_ev.set()

                svc_s._send_encrypted = _watch_send  # type: ignore[method-assign]
                svc_s._loop = asyncio.get_running_loop()
                await svc_s._process_live_voice_utterance(
                    client_s,  # type: ignore[arg-type]
                    {"utterance_id": case_uid, "client_transcript": "give me a brief on cpu"},
                )
                await asyncio.wait_for(idle_ev.wait(), timeout=2.0)

            asyncio.run(_run_sum())
            self.assertEqual(rec_s["spoken"], [])
            stages = [
                m.get("stage")
                for m in rec_s["sent"]
                if m.get("type") == "live_voice_stage" and m.get("utterance_id") == case_uid
            ]
            self.assertEqual(stages, ["transcribing", "thinking", "idle"])

        # 3. Synchronous process_prompt_async error emits stage='idle' AND preserves RuntimeError propagation.
        svc_e, client_e, rec_e = _make_service(self)
        svc_e.engine.process_prompt_async = lambda **_kw: (_ for _ in ()).throw(RuntimeError("dispatch failed"))

        async def _run_err() -> None:
            with self.assertRaisesRegex(RuntimeError, "dispatch failed"):
                await svc_e._process_live_voice_utterance(
                    client_e,  # type: ignore[arg-type]
                    {"utterance_id": "err1", "client_transcript": "check disk"},
                )

        asyncio.run(_run_err())
        self.assertFalse(svc_e._busy)
        err1_stages = [
            m.get("stage")
            for m in rec_e["sent"]
            if m.get("type") == "live_voice_stage" and m.get("utterance_id") == "err1"
        ]
        self.assertEqual(err1_stages, ["transcribing", "thinking", "idle"])

        # 4. Mid-flight classify_voice_turn failure in _process_live_voice_utterance emits stage='idle' and re-raises.
        svc_c, client_c, rec_c = _make_service(self, direct_execute=False)
        rec_c["ve"].classify_voice_turn = lambda *_a, **_k: (_ for _ in ()).throw(ValueError("classify failed"))

        async def _run_cls_err() -> None:
            with self.assertRaisesRegex(ValueError, "classify failed"):
                await svc_c._process_live_voice_utterance(
                    client_c,  # type: ignore[arg-type]
                    {"utterance_id": "cls1", "client_transcript": "inspect logs"},
                )

        asyncio.run(_run_cls_err())
        cls1_stages = [
            m.get("stage")
            for m in rec_c["sent"]
            if m.get("type") == "live_voice_stage" and m.get("utterance_id") == "cls1"
        ]
        self.assertEqual(cls1_stages, ["transcribing", "idle"])

        # 5. live_stop_control emits live_voice_stage stage='idle'.
        svc_stop, client_stop, rec_stop = _make_service(self)
        svc_stop._build_live_snapshot = lambda: {"enabled": True}  # type: ignore[method-assign]
        asyncio.run(svc_stop._dispatch_client_message(client_stop, {"type": "live_stop_control"}))  # type: ignore[arg-type]
        self.assertTrue(
            any(
                m.get("type") == "live_voice_stage" and m.get("stage") == "idle" and m.get("detail") == "Stopped"
                for m in rec_stop["sent"]
            )
        )


if __name__ == "__main__":
    unittest.main()
