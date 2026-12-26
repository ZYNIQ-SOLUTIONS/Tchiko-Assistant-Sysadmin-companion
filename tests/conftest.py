"""Pytest global isolation fixtures for Tchiko Assistant test suite."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from typing import Iterator, Optional

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _reset_probe_caches() -> None:
    try:
        from tchiko.model_probe_cache import invalidate_model_probe_cache

        invalidate_model_probe_cache()
    except Exception:
        pass
    try:
        from tchiko.noca_live import invalidate_noca_probe_cache

        invalidate_noca_probe_cache()
    except Exception:
        pass
    try:
        from tchiko.gemini_speech import reset_gemini_speech_backoff

        reset_gemini_speech_backoff()
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _isolate_global_test_state() -> Iterator[None]:
    """Isolate DB/log/runtime globals, restore env_store, clear probe caches, and protect repo antigravity.yaml."""
    from tchiko import (
        agent_engine,
        brain,
        chat_sessions,
        config_manager,
        desktop_agent,
        env_store,
        experiences,
        live_reflection,
        live_telemetry,
        screen_stream,
        semantic_memory,
        system_tools,
    )
    from tchiko.remote.service import RemoteControlService

    orig_store_dir = env_store.active_store_dir()
    yaml_path = config_manager.REPO_ANTIGRAVITY_YAML_PATH
    had_yaml = yaml_path.exists()
    before_yaml: Optional[bytes] = yaml_path.read_bytes() if had_yaml else None

    orig_engine_db_path = agent_engine.CHAT_DB_PATH
    orig_sessions_db_path = chat_sessions.CHAT_DB_PATH
    orig_audit_path = system_tools.AUDIT_LOG_PATH
    orig_mem_file = agent_engine.MEMORY_FILE
    orig_macros_path = desktop_agent.MACROS_PATH
    orig_tel_db_path = live_telemetry.DEFAULT_DB_PATH
    orig_sem_mem_path = semantic_memory.DEFAULT_MEM_PATH
    orig_refl_rules = live_reflection.DEFAULT_RULES
    orig_refl_export = live_reflection.DEFAULT_EXPORT
    orig_token_path = screen_stream.RESTORE_TOKEN_PATH
    orig_exp_dir = experiences.EXPERIENCES_DIR
    orig_engine_exp_dir = agent_engine.EXPERIENCES_DIR
    orig_rc_pair_path = RemoteControlService.DEFAULT_PAIR_STORE_PATH
    orig_rc_cert_dir = RemoteControlService.DEFAULT_CERT_DIR
    orig_brain_paths = (
        brain.BRAIN_KNOWLEDGE_PATH,
        brain.BRAIN_HISTORY_PATH,
        brain.DEFAULT_AUDIT_LOG_PATH,
        brain.DEFAULT_MEMORY_PATH,
        brain.DEFAULT_CHAT_DB_PATH,
        brain.DEFAULT_MACROS_PATH,
    )

    orig_mem0_defaults = chat_sessions.PerSessionMem0Store.__init__.__defaults__
    orig_rec_defaults = desktop_agent.DesktopActionRecorder.__init__.__defaults__
    orig_brain_defaults = brain.AdaptiveBrain.__init__.__defaults__
    orig_tel_defaults = live_telemetry.LiveTelemetryStore.__init__.__defaults__
    orig_sem_defaults = semantic_memory.SemanticMemory.__init__.__defaults__
    orig_screen_defaults = screen_stream.LiveScreenStream.__init__.__defaults__
    orig_exp_defaults = experiences.ExperienceRegistry.__init__.__defaults__
    orig_export_defaults = live_reflection.maybe_export_jsonl.__defaults__
    orig_refl_kwdefaults = dict(live_reflection.run_reflection.__kwdefaults__ or {})

    tmp_ctx: Optional[tempfile.TemporaryDirectory[str]] = None
    try:
        tmp_ctx = tempfile.TemporaryDirectory(prefix="tchiko_pytest_")
        tmp_path = Path(tmp_ctx.name)
        db_path = tmp_path / "chat_sessions.db"
        audit_path = tmp_path / "audit_log.jsonl"
        mem_path = tmp_path / "agent_memory.json"
        macros_path = tmp_path / "desktop_macros.json"
        telemetry_path = tmp_path / "live_telemetry.sqlite"
        semantic_path = tmp_path / "live_semantic.sqlite"
        brain_knowledge_path = tmp_path / "brain_knowledge.json"
        brain_history_path = tmp_path / "brain_history.jsonl"
        reflect_rules_path = tmp_path / "live_reflection_rules.json"
        reflect_export_path = tmp_path / "live_lora_export.jsonl"
        screencast_token_path = tmp_path / "screencast_token.txt"
        experiences_dir = tmp_path / "experiences"
        rc_pair_path = tmp_path / "rc_pair.json"
        rc_cert_dir = tmp_path / "rc_cert"

        env_store.bind_store_dir(tmp_path)
        env_store.reset_store_cache()

        agent_engine.CHAT_DB_PATH = db_path
        chat_sessions.CHAT_DB_PATH = db_path
        system_tools.AUDIT_LOG_PATH = audit_path
        agent_engine.MEMORY_FILE = mem_path
        desktop_agent.MACROS_PATH = macros_path
        live_telemetry.DEFAULT_DB_PATH = telemetry_path
        semantic_memory.DEFAULT_MEM_PATH = semantic_path
        live_reflection.DEFAULT_RULES = reflect_rules_path
        live_reflection.DEFAULT_EXPORT = reflect_export_path
        screen_stream.RESTORE_TOKEN_PATH = screencast_token_path
        experiences.EXPERIENCES_DIR = experiences_dir
        agent_engine.EXPERIENCES_DIR = experiences_dir
        RemoteControlService.DEFAULT_PAIR_STORE_PATH = rc_pair_path
        RemoteControlService.DEFAULT_CERT_DIR = rc_cert_dir
        brain.BRAIN_KNOWLEDGE_PATH = brain_knowledge_path
        brain.BRAIN_HISTORY_PATH = brain_history_path
        brain.DEFAULT_AUDIT_LOG_PATH = audit_path
        brain.DEFAULT_MEMORY_PATH = mem_path
        brain.DEFAULT_CHAT_DB_PATH = db_path
        brain.DEFAULT_MACROS_PATH = macros_path

        chat_sessions.PerSessionMem0Store.__init__.__defaults__ = (db_path, True)
        desktop_agent.DesktopActionRecorder.__init__.__defaults__ = (macros_path,)
        brain.AdaptiveBrain.__init__.__defaults__ = (
            None,
            None,
            None,
            brain_knowledge_path,
            brain_history_path,
            db_path,
            audit_path,
            mem_path,
            macros_path,
        )
        live_telemetry.LiveTelemetryStore.__init__.__defaults__ = (telemetry_path,)
        semantic_memory.SemanticMemory.__init__.__defaults__ = (semantic_path,)
        screen_stream.LiveScreenStream.__init__.__defaults__ = (
            960,
            72,
            screencast_token_path,
            None,
        )
        experiences.ExperienceRegistry.__init__.__defaults__ = (experiences_dir, None, True)
        live_reflection.maybe_export_jsonl.__defaults__ = (reflect_export_path,)
        if live_reflection.run_reflection.__kwdefaults__ is not None:
            live_reflection.run_reflection.__kwdefaults__["rules_path"] = reflect_rules_path
            live_reflection.run_reflection.__kwdefaults__["export_path"] = reflect_export_path

        _reset_probe_caches()
        yield
    finally:
        if live_reflection.run_reflection.__kwdefaults__ is not None:
            live_reflection.run_reflection.__kwdefaults__.clear()
            live_reflection.run_reflection.__kwdefaults__.update(orig_refl_kwdefaults)
        live_reflection.maybe_export_jsonl.__defaults__ = orig_export_defaults
        experiences.ExperienceRegistry.__init__.__defaults__ = orig_exp_defaults
        screen_stream.LiveScreenStream.__init__.__defaults__ = orig_screen_defaults
        semantic_memory.SemanticMemory.__init__.__defaults__ = orig_sem_defaults
        live_telemetry.LiveTelemetryStore.__init__.__defaults__ = orig_tel_defaults
        brain.AdaptiveBrain.__init__.__defaults__ = orig_brain_defaults
        desktop_agent.DesktopActionRecorder.__init__.__defaults__ = orig_rec_defaults
        chat_sessions.PerSessionMem0Store.__init__.__defaults__ = orig_mem0_defaults

        (
            brain.BRAIN_KNOWLEDGE_PATH,
            brain.BRAIN_HISTORY_PATH,
            brain.DEFAULT_AUDIT_LOG_PATH,
            brain.DEFAULT_MEMORY_PATH,
            brain.DEFAULT_CHAT_DB_PATH,
            brain.DEFAULT_MACROS_PATH,
        ) = orig_brain_paths
        RemoteControlService.DEFAULT_CERT_DIR = orig_rc_cert_dir
        RemoteControlService.DEFAULT_PAIR_STORE_PATH = orig_rc_pair_path
        agent_engine.EXPERIENCES_DIR = orig_engine_exp_dir
        experiences.EXPERIENCES_DIR = orig_exp_dir
        screen_stream.RESTORE_TOKEN_PATH = orig_token_path
        live_reflection.DEFAULT_EXPORT = orig_refl_export
        live_reflection.DEFAULT_RULES = orig_refl_rules
        semantic_memory.DEFAULT_MEM_PATH = orig_sem_mem_path
        live_telemetry.DEFAULT_DB_PATH = orig_tel_db_path
        desktop_agent.MACROS_PATH = orig_macros_path
        agent_engine.MEMORY_FILE = orig_mem_file
        system_tools.AUDIT_LOG_PATH = orig_audit_path
        chat_sessions.CHAT_DB_PATH = orig_sessions_db_path
        agent_engine.CHAT_DB_PATH = orig_engine_db_path

        _reset_probe_caches()
        try:
            env_store.bind_store_dir(orig_store_dir)
            env_store.reset_store_cache()
        except Exception:
            pass
        if tmp_ctx is not None:
            try:
                tmp_ctx.cleanup()
            except Exception:
                pass

        if had_yaml:
            after_yaml = yaml_path.read_bytes() if yaml_path.exists() else None
            if after_yaml != before_yaml and before_yaml is not None:
                yaml_path.write_bytes(before_yaml)
                raise AssertionError(
                    f"Test unexpectedly mutated repo {yaml_path}; restored original bytes."
                )
        elif yaml_path.exists():
            yaml_path.unlink()
            raise AssertionError(f"Test unexpectedly created repo {yaml_path}; removed.")
