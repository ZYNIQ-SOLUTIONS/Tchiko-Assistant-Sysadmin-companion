"""Encrypted environment store: secrets stay off disk JSON and out of logs."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tchiko.config_manager import ConfigManager, ollama_base_urls, vllm_api_key
from tchiko.env_store import (
    FIELDS_BY_NAME,
    KIND_API_KEY,
    KIND_TOKEN,
    KIND_URL,
    bind_store_dir,
    fields_for_kind,
    gemini_api_key,
    gemini_base_url,
    get_store,
    reset_store_cache,
    stored_or_env,
)
from tchiko.streaming_stt import stt_base_urls
from tchiko.gemini_speech import gemini_api_key as speech_gemini_api_key
from tchiko.remote.tunnel import resolve_tunnel_token


class TestEnvStore(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg_path = self.root / "settings.json"
        reset_store_cache()
        bind_store_dir(self.root)
        self.cfg = ConfigManager(config_path=self.cfg_path)

    def tearDown(self) -> None:
        reset_store_cache()
        self.tmp.cleanup()

    def test_catalog_covers_tokens_urls_and_api_keys(self) -> None:
        self.assertTrue(fields_for_kind(KIND_TOKEN))
        self.assertTrue(fields_for_kind(KIND_URL))
        self.assertTrue(fields_for_kind(KIND_API_KEY))
        for name in (
            "cloudflare_tunnel_token",
            "ollama_host",
            "vllm_base_url",
            "stt_base_url",
            "tts_base_url",
            "cosyvoice_url",
            "vlm_base_url",
            "gemini_base_url",
            "docker_host",
            "gemini_api_key",
            "vllm_api_key",
        ):
            self.assertIn(name, FIELDS_BY_NAME)

    def test_secrets_are_encrypted_at_rest_and_round_trip(self) -> None:
        secret = "super-secret-gemini-key-value"
        store = self.cfg.env_store
        store.set("gemini_api_key", secret)
        raw = store.ciphertext_for("gemini_api_key")
        self.assertTrue(raw)
        self.assertNotIn(secret, raw)
        db_bytes = store.db_path.read_bytes()
        self.assertNotIn(secret.encode("utf-8"), db_bytes)
        self.assertEqual(store.get("gemini_api_key"), secret)
        self.assertTrue(store.is_set("gemini_api_key"))

    def test_save_strips_secrets_from_settings_json(self) -> None:
        self.cfg.data.setdefault("agent", {})["vllm_api_key"] = "vllm-secret-key"
        self.cfg.data.setdefault("remote", {}).setdefault("cloudflare_tunnel", {})[
            "tunnel_token"
        ] = "cf-secret-token"
        self.cfg.save(notify=False)
        disk = json.loads(self.cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(disk.get("agent", {}).get("vllm_api_key", ""), "")
        self.assertEqual(
            disk.get("remote", {}).get("cloudflare_tunnel", {}).get("tunnel_token", ""),
            "",
        )
        dumped = self.cfg_path.read_text(encoding="utf-8")
        self.assertNotIn("vllm-secret-key", dumped)
        self.assertNotIn("cf-secret-token", dumped)
        self.assertEqual(self.cfg.env_store.get("vllm_api_key"), "vllm-secret-key")
        self.assertEqual(self.cfg.env_store.get("cloudflare_tunnel_token"), "cf-secret-token")

        reloaded = ConfigManager(config_path=self.cfg_path)
        self.assertEqual(vllm_api_key(reloaded.data), "vllm-secret-key")
        self.assertEqual(resolve_tunnel_token(""), "cf-secret-token")

    def test_legacy_settings_secret_is_imported_then_stripped_on_save(self) -> None:
        payload = {
            "agent": {"vllm_api_key": "legacy-vllm-key"},
            "remote": {"cloudflare_tunnel": {"tunnel_token": "legacy-tunnel-token"}},
        }
        self.cfg_path.write_text(json.dumps(payload), encoding="utf-8")
        reset_store_cache()
        cfg = ConfigManager(config_path=self.cfg_path)
        self.assertEqual(cfg.env_store.get("vllm_api_key"), "legacy-vllm-key")
        cfg.save(notify=False)
        disk = self.cfg_path.read_text(encoding="utf-8")
        self.assertNotIn("legacy-vllm-key", disk)
        self.assertNotIn("legacy-tunnel-token", disk)

    def test_environment_fallback_still_works_when_store_is_empty(self) -> None:
        with patch.dict(os.environ, {"GEMINI_API_KEY": "env-gemini-key", "OLLAMA_HOST": "http://ollama.test:11434"}):
            self.assertEqual(gemini_api_key(), "env-gemini-key")
            self.assertEqual(speech_gemini_api_key(), "env-gemini-key")
            self.assertEqual(ollama_base_urls(), ["http://ollama.test:11434"])

    def test_store_overrides_environment_for_runtime_readers(self) -> None:
        self.cfg.env_store.set("gemini_api_key", "stored-gemini-key")
        self.cfg.env_store.set("ollama_host", "http://stored-ollama:11434")
        self.cfg.env_store.set("vllm_api_key", "stored-vllm-key")
        with patch.dict(os.environ, {"GEMINI_API_KEY": "env-gemini-key", "VLLM_API_KEY": "env-vllm"}):
            self.assertEqual(stored_or_env("gemini_api_key"), "stored-gemini-key")
            self.assertEqual(speech_gemini_api_key(), "stored-gemini-key")
            self.assertEqual(vllm_api_key({}), "stored-vllm-key")
            self.assertEqual(ollama_base_urls(), ["http://stored-ollama:11434"])

    def test_database_lives_beside_settings(self) -> None:
        self.assertEqual(self.cfg.env_store.db_path, self.root / "environment.sqlite")
        self.assertTrue(self.cfg.env_store.db_path.exists())
        get_store(self.root).set("mcp_server_url", "http://127.0.0.1:7860/mcp")
        self.assertEqual(get_store(self.root).get("mcp_server_url"), "http://127.0.0.1:7860/mcp")

    def test_empty_stored_url_does_not_block_environment_fallback(self) -> None:
        self.cfg.env_store.set("rc_public_url", "")
        self.assertTrue(self.cfg.env_store.has("rc_public_url"))
        self.assertEqual(self.cfg.env_store.get("rc_public_url"), "")
        with patch.dict(os.environ, {"TCHIKO_RC_PUBLIC_URL": "https://rc.example.test"}):
            self.assertEqual(stored_or_env("rc_public_url"), "https://rc.example.test")

    def test_clearing_a_url_then_saving_keeps_environment_fallback(self) -> None:
        self.cfg.env_store.set("stt_base_url", "http://stored-stt.test")
        self.cfg.env_store.clear("stt_base_url")
        self.cfg.env_store.drop_from_config(self.cfg.data, "stt_base_url")
        self.cfg.save(notify=False)
        self.assertFalse(self.cfg.env_store.has("stt_base_url"))
        with patch.dict(os.environ, {"TCHIKO_STT_URL": "http://env-stt.test"}):
            self.assertEqual(stored_or_env("stt_base_url"), "http://env-stt.test")

    def test_unreadable_key_is_not_replaced_when_secrets_exist(self) -> None:
        self.cfg.env_store.set("gemini_api_key", "stored-gemini-key")
        key_path = self.cfg.env_store.key_path
        key_path.write_bytes(b"short")
        reset_store_cache()
        store = get_store(self.root)
        self.assertEqual(store.get("gemini_api_key"), "")
        self.assertEqual(key_path.read_bytes(), b"short")
        with patch.dict(os.environ, {"GEMINI_API_KEY": "env-gemini-key"}):
            self.assertEqual(stored_or_env("gemini_api_key"), "env-gemini-key")

    def test_store_lookup_does_not_recreate_a_deleted_directory(self) -> None:
        import shutil

        shutil.rmtree(self.root)
        self.assertEqual(stored_or_env("ollama_host"), "")
        self.assertFalse(self.root.exists())
        reset_store_cache()
        self.assertEqual(stored_or_env("ollama_host"), "")
        self.assertFalse(self.root.exists())
        self.root.mkdir()

    def test_save_does_not_delete_an_undecryptable_secret(self) -> None:
        self.cfg.env_store.set("gemini_api_key", "stored-gemini-key")
        self.cfg.env_store.key_path.write_bytes(b"short")
        reset_store_cache()
        reloaded = ConfigManager(config_path=self.cfg_path)
        self.assertEqual(reloaded.env_store.get("gemini_api_key"), "")
        self.assertTrue(reloaded.env_store.has("gemini_api_key"))
        reloaded.save(notify=False)
        self.assertTrue(reloaded.env_store.has("gemini_api_key"))
        self.assertTrue(reloaded.env_store.ciphertext_for("gemini_api_key"))

    def test_legacy_secrets_are_stripped_from_settings_on_load(self) -> None:
        payload = {"agent": {"gemini_api_key": "legacy-plain-gemini"}}
        self.cfg_path.write_text(json.dumps(payload), encoding="utf-8")
        reset_store_cache()
        cfg = ConfigManager(config_path=self.cfg_path)
        disk = self.cfg_path.read_text(encoding="utf-8")
        self.assertNotIn("legacy-plain-gemini", disk)
        self.assertEqual(cfg.env_store.get("gemini_api_key"), "legacy-plain-gemini")

    def test_corrupt_database_does_not_block_startup(self) -> None:
        self.cfg.env_store.db_path.write_bytes(b"not a database")
        reset_store_cache()
        cfg = ConfigManager(config_path=self.cfg_path)
        self.assertIsInstance(cfg.data, dict)
        with patch.dict(os.environ, {"GEMINI_API_KEY": "env-gemini-key"}):
            self.assertEqual(gemini_api_key(), "env-gemini-key")

    def test_unknown_field_names_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.cfg.env_store.set("custom_api_key", "plain-secret-value")
        raw = self.cfg.env_store.db_path.read_bytes()
        self.assertNotIn(b"plain-secret-value", raw)

    def test_existing_key_is_restricted_to_owner(self) -> None:
        self.cfg.env_store.set("gemini_api_key", "stored-gemini-key")
        os.chmod(self.cfg.env_store.key_path, 0o644)
        reset_store_cache()
        store = get_store(self.root)
        self.assertEqual(store.get("gemini_api_key"), "stored-gemini-key")
        self.assertEqual(store.key_path.stat().st_mode & 0o777, 0o600)

    def test_concurrent_first_secret_writes_share_one_key(self) -> None:
        import threading

        if self.cfg.env_store.key_path.exists():
            self.cfg.env_store.key_path.unlink()
        errors: list[str] = []

        def _write(field: str, value: str) -> None:
            try:
                get_store(self.root).set(field, value)
            except Exception as exc:
                errors.append(type(exc).__name__)

        threads = [
            threading.Thread(target=_write, args=("gemini_api_key", "gemini-secret")),
            threading.Thread(target=_write, args=("vllm_api_key", "vllm-secret")),
            threading.Thread(target=_write, args=("cloudflare_tunnel_token", "tunnel-secret")),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        store = get_store(self.root)
        self.assertEqual(store.get("gemini_api_key"), "gemini-secret")
        self.assertEqual(store.get("vllm_api_key"), "vllm-secret")
        self.assertEqual(store.get("cloudflare_tunnel_token"), "tunnel-secret")

    def test_shipped_default_urls_do_not_hide_environment_overrides(self) -> None:
        self.cfg.save(notify=False)
        self.assertFalse(self.cfg.env_store.has("stt_base_url"))
        with patch.dict(os.environ, {"TCHIKO_STT_URL": "http://env-stt.test"}):
            self.assertEqual(stored_or_env("stt_base_url"), "http://env-stt.test")

    def test_stored_stt_url_is_normalized(self) -> None:
        self.cfg.env_store.set("stt_base_url", "127.0.0.1:8002/v1")
        self.assertEqual(stt_base_urls(None)[0], "http://127.0.0.1:8002")

    def test_gemini_http_host_is_rejected_unless_loopback(self) -> None:
        self.cfg.env_store.set("gemini_base_url", "http://gemini.example.test")
        self.assertEqual(gemini_base_url(), "https://generativelanguage.googleapis.com")
        self.cfg.env_store.set("gemini_base_url", "http://127.0.0.1:8080")
        self.assertEqual(gemini_base_url(), "http://127.0.0.1:8080")

    def test_scheme_less_gemini_url_is_not_sent_to_the_public_host(self) -> None:
        self.cfg.env_store.set("gemini_base_url", "gemini.example.test")
        self.assertEqual(gemini_base_url(), "https://gemini.example.test")
        self.cfg.env_store.set("gemini_base_url", "127.0.0.1:8080")
        self.assertEqual(gemini_base_url(), "http://127.0.0.1:8080")
        self.cfg.env_store.set("gemini_base_url", "localhost:8080")
        self.assertEqual(gemini_base_url(), "http://localhost:8080")
        self.cfg.env_store.set("gemini_base_url", "gemini.example.test:443")
        self.assertEqual(gemini_base_url(), "https://gemini.example.test:443")

    def test_unreadable_store_does_not_delete_secrets_on_later_save(self) -> None:
        self.cfg.env_store.set("gemini_api_key", "stored-gemini-key")
        self.cfg.save(notify=False)
        db_path = self.cfg.env_store.db_path
        os.chmod(db_path, 0)
        reset_store_cache()
        try:
            reloaded = ConfigManager(config_path=self.cfg_path)
            self.assertEqual(reloaded.env_store.get("gemini_api_key"), "")
        finally:
            os.chmod(db_path, 0o600)
        reloaded.save(notify=False)
        reset_store_cache()
        store = get_store(self.root)
        self.assertTrue(store.has("gemini_api_key"))
        self.assertEqual(store.get("gemini_api_key"), "stored-gemini-key")

    def test_inaccessible_store_is_not_treated_as_readable(self) -> None:
        self.cfg.env_store.set("gemini_api_key", "stored-gemini-key")
        self.cfg.data.setdefault("voice", {})["stt_base_url"] = "http://stored-stt.test"
        self.cfg.env_store.set("stt_base_url", "http://stored-stt.test")
        self.cfg.save(notify=False)
        os.chmod(self.root, 0)
        reset_store_cache()
        reloaded = None
        try:
            reloaded = ConfigManager(config_path=self.cfg_path)
            self.assertFalse(reloaded._secrets_readable)
            self.assertFalse(reloaded.env_store.can_read())
        finally:
            os.chmod(self.root, 0o700)
        self.assertIsNotNone(reloaded)
        reloaded.save(notify=False)
        reset_store_cache()
        store = get_store(self.root)
        self.assertEqual(store.get("gemini_api_key"), "stored-gemini-key")
        self.assertEqual(store.get("stt_base_url"), "http://stored-stt.test")

    def test_recovery_save_keeps_a_pending_secret_edit(self) -> None:
        self.cfg.env_store.set("gemini_api_key", "stored-gemini-key")
        self.cfg.env_store.set("stt_base_url", "http://stored-stt.test")
        self.cfg.save(notify=False)
        db_path = self.cfg.env_store.db_path
        os.chmod(db_path, 0)
        reset_store_cache()
        try:
            reloaded = ConfigManager(config_path=self.cfg_path)
            self.assertFalse(reloaded._secrets_readable)
        finally:
            os.chmod(db_path, 0o600)
        reloaded.data.setdefault("agent", {})["gemini_api_key"] = "edited-gemini-key"
        reloaded.data.setdefault("voice", {})["stt_base_url"] = "http://edited-stt.test"
        reloaded.save(notify=False)
        self.assertEqual(reloaded.env_store.get("gemini_api_key"), "edited-gemini-key")
        self.assertEqual(reloaded.env_store.get("stt_base_url"), "http://edited-stt.test")

    def test_recovery_save_keeps_a_cleared_or_reset_url(self) -> None:
        self.cfg.env_store.set("stt_base_url", "http://stored-stt.test")
        self.cfg.env_store.set("rc_public_url", "https://stored-rc.test")
        self.cfg.data.setdefault("voice", {})["stt_base_url"] = "http://stored-stt.test"
        self.cfg.data.setdefault("remote", {}).setdefault("cloudflare_tunnel", {})[
            "public_url"
        ] = "https://stored-rc.test"
        self.cfg.save(notify=False)
        db_path = self.cfg.env_store.db_path
        os.chmod(db_path, 0)
        reset_store_cache()
        try:
            reloaded = ConfigManager(config_path=self.cfg_path)
            self.assertFalse(reloaded._secrets_readable)
            self.assertEqual(reloaded.data.get("voice", {}).get("stt_base_url"), "http://stored-stt.test")
        finally:
            os.chmod(db_path, 0o600)
        reloaded.data.setdefault("voice", {})["stt_base_url"] = "http://127.0.0.1:8002"
        reloaded.data.setdefault("remote", {}).setdefault("cloudflare_tunnel", {})["public_url"] = ""
        reloaded.save(notify=False)
        self.assertEqual(reloaded.data.get("voice", {}).get("stt_base_url"), "http://127.0.0.1:8002")
        self.assertEqual(
            reloaded.data.get("remote", {}).get("cloudflare_tunnel", {}).get("public_url"),
            "",
        )
        self.assertFalse(reloaded.env_store.has("stt_base_url"))
        self.assertFalse(reloaded.env_store.has("rc_public_url"))

    def test_failed_capture_does_not_write_plaintext_secrets(self) -> None:
        self.cfg.env_store.set("gemini_api_key", "stored-gemini-key")
        self.cfg.env_store.overlay_config(self.cfg.data)
        with patch.object(self.cfg.env_store, "capture_config", side_effect=OSError("capture failed")):
            self.cfg.save(notify=False)
        disk = self.cfg_path.read_text(encoding="utf-8")
        self.assertNotIn("stored-gemini-key", disk)
        self.assertEqual(self.cfg.env_store.get("gemini_api_key"), "stored-gemini-key")
        self.assertEqual(self.cfg.data.get("agent", {}).get("gemini_api_key"), "stored-gemini-key")

    def test_failed_secret_capture_still_stores_a_url_edit(self) -> None:
        self.cfg.env_store.set("vllm_base_url", "http://old-vllm.test")
        self.cfg.data.setdefault("agent", {})["vllm_base_url"] = "http://old-vllm.test"
        self.cfg.save(notify=False)
        self.cfg.data["agent"]["vllm_base_url"] = "http://new-vllm.test"
        real_capture = self.cfg.env_store.capture_config

        def _capture(config_data, include_secrets=True):
            if include_secrets:
                raise OSError("capture failed")
            return real_capture(config_data, include_secrets=False)

        with patch.object(self.cfg.env_store, "capture_config", side_effect=_capture):
            self.cfg.save(notify=False)
        self.assertFalse(self.cfg.secrets_captured())
        self.assertTrue(self.cfg.urls_stored())
        self.assertEqual(self.cfg.env_store.get("vllm_base_url"), "http://new-vllm.test")
        reset_store_cache()
        reloaded = ConfigManager(config_path=self.cfg_path)
        self.assertEqual(reloaded.data.get("agent", {}).get("vllm_base_url"), "http://new-vllm.test")
        self.assertEqual(reloaded.env_store.get("vllm_base_url"), "http://new-vllm.test")

    def test_failed_url_capture_keeps_a_legacy_tts_alias(self) -> None:
        self.cfg_path.write_text(
            json.dumps({"voice": {"vllm_tts_url": "http://legacy-tts.test"}}),
            encoding="utf-8",
        )
        reset_store_cache()
        cfg = ConfigManager(config_path=self.cfg_path)
        self.assertEqual(cfg.data.get("voice", {}).get("vllm_tts_url"), "http://legacy-tts.test")
        self.assertFalse(cfg.env_store.is_set("vllm_tts_base_url"))
        continued = False
        with patch.object(cfg.env_store, "capture_config", side_effect=OSError("capture failed")):
            cfg.save(notify=False)
            continued = True
        self.assertTrue(continued)
        self.assertFalse(cfg.urls_stored())
        disk = json.loads(self.cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(disk.get("voice", {}).get("vllm_tts_url"), "http://legacy-tts.test")
        self.assertEqual(disk.get("voice", {}).get("vllm_tts_base_url"), "http://legacy-tts.test")
        reset_store_cache()
        reloaded = ConfigManager(config_path=self.cfg_path)
        self.assertEqual(reloaded.data.get("voice", {}).get("vllm_tts_url"), "http://legacy-tts.test")
        self.assertEqual(reloaded.data.get("voice", {}).get("vllm_tts_base_url"), "http://legacy-tts.test")

    def test_failed_url_capture_keeps_an_explicit_default_tts_url(self) -> None:
        self.cfg_path.write_text(
            json.dumps(
                {
                    "voice": {
                        "vllm_tts_base_url": "http://127.0.0.1:8003",
                        "vllm_tts_url": "http://legacy-tts.test",
                    }
                }
            ),
            encoding="utf-8",
        )
        reset_store_cache()
        cfg = ConfigManager(config_path=self.cfg_path)
        self.assertEqual(cfg.data.get("voice", {}).get("vllm_tts_base_url"), "http://127.0.0.1:8003")
        continued = False
        with patch.object(cfg.env_store, "capture_config", side_effect=OSError("capture failed")):
            cfg.save(notify=False)
            continued = True
        self.assertTrue(continued)
        self.assertFalse(cfg.urls_stored())
        disk = json.loads(self.cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(disk.get("voice", {}).get("vllm_tts_base_url"), "http://127.0.0.1:8003")
        reset_store_cache()
        reloaded = ConfigManager(config_path=self.cfg_path)
        self.assertEqual(reloaded.data.get("voice", {}).get("vllm_tts_base_url"), "http://127.0.0.1:8003")

    def test_failed_url_capture_keeps_a_cleared_url_cleared(self) -> None:
        self.cfg.env_store.set("stt_base_url", "http://stored-stt.test")
        self.cfg.env_store.overlay_config(self.cfg.data)
        self.cfg.save(notify=False)
        self.cfg.env_store.clear("stt_base_url")
        self.cfg.env_store.drop_from_config(self.cfg.data, "stt_base_url")
        continued = False
        with patch.object(self.cfg.env_store, "capture_config", side_effect=OSError("capture failed")):
            self.cfg.save(notify=False)
            continued = True
        self.assertTrue(continued)
        self.assertFalse(self.cfg.urls_stored())
        disk = json.loads(self.cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(disk.get("voice", {}).get("stt_base_url"), "")
        self.assertFalse(self.cfg.env_store.is_set("stt_base_url"))
        reset_store_cache()
        reloaded = ConfigManager(config_path=self.cfg_path)
        self.assertEqual(reloaded.data.get("voice", {}).get("stt_base_url"), "")
        self.assertFalse(reloaded.env_store.is_set("stt_base_url"))

    def test_failed_url_capture_does_not_leave_a_settings_url_the_store_lacks(self) -> None:
        self.cfg.env_store.set("vllm_base_url", "http://old-vllm.test")
        self.cfg.data.setdefault("agent", {})["vllm_base_url"] = "http://old-vllm.test"
        self.cfg.save(notify=False)
        self.cfg.data["agent"]["vllm_base_url"] = "http://new-vllm.test"
        with patch.object(self.cfg.env_store, "capture_config", side_effect=OSError("capture failed")):
            self.cfg.save(notify=False)
        self.assertFalse(self.cfg.urls_stored())
        disk = json.loads(self.cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(disk.get("agent", {}).get("vllm_base_url"), "http://old-vllm.test")
        self.assertEqual(self.cfg.env_store.get("vllm_base_url"), "http://old-vllm.test")
        reset_store_cache()
        reloaded = ConfigManager(config_path=self.cfg_path)
        self.assertEqual(reloaded.env_store.get("vllm_base_url"), "http://old-vllm.test")
        self.assertEqual(reloaded.data.get("agent", {}).get("vllm_base_url"), "http://old-vllm.test")

    def test_failed_unrelated_save_keeps_service_urls_for_restart(self) -> None:
        self.cfg.env_store.set("vllm_base_url", "http://kept-vllm.test")
        self.cfg.env_store.overlay_config(self.cfg.data)
        self.cfg.save(notify=False)
        self.cfg.data.setdefault("permissions", {})["tool_execution_policy"] = "strict"
        continued = False
        with patch.object(self.cfg.env_store, "capture_config", side_effect=OSError("capture failed")):
            self.cfg.save(notify=False)
            continued = True
        self.assertTrue(continued)
        self.assertFalse(self.cfg.urls_stored())
        self.assertTrue(self.cfg.service_urls_survive_restart())
        reset_store_cache()
        reloaded = ConfigManager(config_path=self.cfg_path)
        self.assertEqual(reloaded.data.get("agent", {}).get("vllm_base_url"), "http://kept-vllm.test")
        self.assertEqual(reloaded.env_store.get("vllm_base_url"), "http://kept-vllm.test")

    def test_unreadable_store_does_not_count_as_a_surviving_url(self) -> None:
        self.cfg.env_store.set("vllm_base_url", "http://stored-vllm.test")
        self.cfg.env_store.overlay_config(self.cfg.data)
        self.cfg.save(notify=False)
        disk = json.loads(self.cfg_path.read_text(encoding="utf-8"))
        disk.setdefault("agent", {})["vllm_base_url"] = "http://settings-vllm.test"
        self.cfg_path.write_text(json.dumps(disk), encoding="utf-8")
        db_path = self.cfg.env_store.db_path
        os.chmod(db_path, 0)
        reset_store_cache()
        try:
            cfg = ConfigManager(config_path=self.cfg_path)
            self.assertEqual(cfg.data.get("agent", {}).get("vllm_base_url"), "http://settings-vllm.test")
            self.assertIsNone(cfg.stored_text("vllm_base_url"))
            cfg.data.setdefault("permissions", {})["tool_execution_policy"] = "strict"
            continued = False
            cfg.save(notify=False)
            continued = True
            self.assertTrue(continued)
            self.assertFalse(cfg.urls_stored())
            self.assertFalse(cfg.service_urls_survive_restart())
        finally:
            os.chmod(db_path, 0o600)
        reset_store_cache()
        reloaded = ConfigManager(config_path=self.cfg_path)
        self.assertEqual(reloaded.data.get("agent", {}).get("vllm_base_url"), "http://stored-vllm.test")
        self.assertEqual(reloaded.env_store.get("vllm_base_url"), "http://stored-vllm.test")

    def test_unreadable_store_is_not_reported_as_an_empty_secret(self) -> None:
        self.cfg.env_store.set("cloudflare_tunnel_token", "stored-tunnel-token")
        db_path = self.cfg.env_store.db_path
        os.chmod(db_path, 0)
        try:
            self.assertIsNone(self.cfg.stored_text("cloudflare_tunnel_token"))
            self.assertEqual(self.cfg.env_store.get("cloudflare_tunnel_token"), "")
        finally:
            os.chmod(db_path, 0o600)
        self.assertEqual(self.cfg.stored_text("cloudflare_tunnel_token"), "stored-tunnel-token")

    def test_failed_capture_keeps_a_newly_entered_secret(self) -> None:
        self.cfg.env_store.set("gemini_api_key", "stored-gemini-key")
        self.cfg.env_store.overlay_config(self.cfg.data)
        self.cfg.data.setdefault("agent", {})["gemini_api_key"] = "edited-gemini-key"
        continued = False
        with patch.object(self.cfg.env_store, "capture_config", side_effect=OSError("capture failed")):
            self.cfg.save(notify=False)
            continued = True
        self.assertTrue(continued)
        self.assertFalse(self.cfg.secrets_captured())
        self.assertFalse(self.cfg.secret_is_stored("gemini_api_key", "edited-gemini-key"))
        disk = self.cfg_path.read_text(encoding="utf-8")
        self.assertNotIn("edited-gemini-key", disk)
        self.assertNotIn("stored-gemini-key", disk)
        self.assertEqual(self.cfg.data.get("agent", {}).get("gemini_api_key"), "edited-gemini-key")
        self.assertEqual(self.cfg.env_store.get("gemini_api_key"), "stored-gemini-key")

    def test_failed_capture_still_writes_unrelated_settings(self) -> None:
        self.cfg_path.write_text(
            json.dumps({"agent": {"gemini_api_key": "legacy-plain-gemini"}}),
            encoding="utf-8",
        )
        db_path = self.cfg.env_store.db_path
        os.chmod(db_path, 0)
        reset_store_cache()
        try:
            cfg = ConfigManager(config_path=self.cfg_path)
            cfg.data.setdefault("permissions", {})["tool_execution_policy"] = "strict"
            cfg.save(notify=False)
        finally:
            os.chmod(db_path, 0o600)
        disk = json.loads(self.cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(disk.get("permissions", {}).get("tool_execution_policy"), "strict")
        self.assertEqual(disk.get("agent", {}).get("gemini_api_key"), "legacy-plain-gemini")

    def test_corrupt_key_is_replaced_when_no_secrets_exist(self) -> None:
        key_path = self.cfg.env_store.key_path
        key_path.write_bytes(b"short")
        reset_store_cache()
        store = get_store(self.root)
        store.set("gemini_api_key", "fresh-gemini-key")
        self.assertEqual(store.get("gemini_api_key"), "fresh-gemini-key")
        self.assertEqual(len(key_path.read_bytes()), 32)

    def _store_secret_and_url(self) -> None:
        self.cfg.env_store.set("cloudflare_tunnel_token", "stored-tunnel-token")
        self.cfg.env_store.set("gemini_api_key", "stored-gemini-key")
        self.cfg.env_store.set("stt_base_url", "http://stored-stt.test")
        self.cfg.env_store.overlay_config(self.cfg.data)
        self.cfg.save(notify=False)

    def test_unrelated_save_does_not_need_the_environment_writer_lock(self) -> None:
        self._store_secret_and_url()
        store = self.cfg.env_store
        notifications = []
        self.cfg.subscribe(lambda data: notifications.append(data["ghost_widget"]["size"]))
        connect = store._connect

        def no_wait(**kwargs):
            conn = connect(**kwargs)
            conn.execute("PRAGMA busy_timeout=0")
            return conn

        # A second process can reserve the writer while readers still work.
        writer = sqlite3.connect(store.db_path)
        try:
            writer.execute("BEGIN IMMEDIATE")
            with patch.object(store, "_connect", side_effect=no_wait):
                self.cfg.data["ghost_widget"]["size"] = 123
                self.cfg.save()
                self.assertTrue(self.cfg.secrets_captured())
                self.assertTrue(self.cfg.urls_stored())
        finally:
            writer.close()
        self.assertEqual(notifications, [123])
        self.assertEqual(json.loads(self.cfg_path.read_text())["ghost_widget"]["size"], 123)

    def test_url_edit_does_not_reencrypt_unchanged_secrets(self) -> None:
        self._store_secret_and_url()
        store = self.cfg.env_store
        before = store.ciphertext_for("gemini_api_key")
        self.cfg.data["voice"]["stt_base_url"] = "http://edited-stt.test"
        self.cfg.save(notify=False)
        self.assertEqual(store.get("stt_base_url"), "http://edited-stt.test")
        self.assertEqual(store.ciphertext_for("gemini_api_key"), before)

    def test_failed_capture_does_not_restore_a_cleared_secret(self) -> None:
        self.cfg_path.write_text(
            json.dumps({"agent": {"gemini_api_key": "legacy-plain-gemini"}}),
            encoding="utf-8",
        )
        self.cfg.env_store.clear("gemini_api_key")
        self.cfg.data.setdefault("agent", {})["gemini_api_key"] = ""
        continued = False
        with patch.object(self.cfg.env_store, "capture_config", side_effect=OSError("capture failed")):
            self.cfg.save(notify=False)
            continued = True
        self.assertTrue(continued)
        self.assertFalse(self.cfg.secrets_captured())
        disk = self.cfg_path.read_text(encoding="utf-8")
        self.assertNotIn("legacy-plain-gemini", disk)
        reset_store_cache()
        reloaded = ConfigManager(config_path=self.cfg_path)
        self.assertNotEqual(reloaded.env_store.get("gemini_api_key"), "legacy-plain-gemini")
        self.assertNotIn("legacy-plain-gemini", self.cfg_path.read_text(encoding="utf-8"))

    def test_recovery_save_does_not_undo_a_secret_clear(self) -> None:
        self._store_secret_and_url()
        db_path = self.cfg.env_store.db_path
        os.chmod(db_path, 0)
        reset_store_cache()
        try:
            reloaded = ConfigManager(config_path=self.cfg_path)
            self.assertFalse(reloaded._secrets_readable)
            self.assertEqual(
                reloaded.data.get("remote", {}).get("cloudflare_tunnel", {}).get("tunnel_token"),
                "",
            )
        finally:
            os.chmod(db_path, 0o600)
        reloaded.note_secret_cleared("cloudflare_tunnel_token")
        reloaded.data.setdefault("remote", {}).setdefault("cloudflare_tunnel", {})["tunnel_token"] = ""
        reloaded.save(notify=False)
        self.assertTrue(reloaded.secrets_captured())
        self.assertEqual(reloaded.env_store.get("cloudflare_tunnel_token"), "")
        self.assertEqual(
            reloaded.data.get("remote", {}).get("cloudflare_tunnel", {}).get("tunnel_token"),
            "",
        )
        self.assertEqual(reloaded.env_store.get("gemini_api_key"), "stored-gemini-key")

    def test_recovery_save_keeps_a_stored_custom_url(self) -> None:
        self._store_secret_and_url()
        payload = json.loads(self.cfg_path.read_text(encoding="utf-8"))
        payload.setdefault("voice", {})["stt_base_url"] = "http://settings-stt.test"
        self.cfg_path.write_text(json.dumps(payload), encoding="utf-8")
        db_path = self.cfg.env_store.db_path
        os.chmod(db_path, 0)
        reset_store_cache()
        try:
            reloaded = ConfigManager(config_path=self.cfg_path)
            self.assertFalse(reloaded._secrets_readable)
            self.assertEqual(reloaded.data.get("voice", {}).get("stt_base_url"), "http://settings-stt.test")
        finally:
            os.chmod(db_path, 0o600)
        reloaded.data.setdefault("permissions", {})["tool_execution_policy"] = "strict"
        reloaded.save(notify=False)
        self.assertTrue(reloaded.secrets_captured())
        self.assertEqual(reloaded.env_store.get("stt_base_url"), "http://stored-stt.test")
        self.assertEqual(reloaded.data.get("voice", {}).get("stt_base_url"), "http://stored-stt.test")

    def test_recovery_save_does_not_overwrite_a_stored_secret(self) -> None:
        self._store_secret_and_url()
        self.cfg_path.write_text(
            json.dumps({"agent": {"gemini_api_key": "other-plain-gemini"}}),
            encoding="utf-8",
        )
        db_path = self.cfg.env_store.db_path
        os.chmod(db_path, 0)
        reset_store_cache()
        try:
            reloaded = ConfigManager(config_path=self.cfg_path)
            self.assertFalse(reloaded._secrets_readable)
            self.assertEqual(reloaded.data.get("agent", {}).get("gemini_api_key"), "other-plain-gemini")
        finally:
            os.chmod(db_path, 0o600)
        reloaded.data.setdefault("permissions", {})["tool_execution_policy"] = "strict"
        reloaded.save(notify=False)
        self.assertTrue(reloaded.secrets_captured())
        self.assertEqual(reloaded.env_store.get("gemini_api_key"), "stored-gemini-key")
        self.assertEqual(reloaded.env_store.get("cloudflare_tunnel_token"), "stored-tunnel-token")
        disk = self.cfg_path.read_text(encoding="utf-8")
        self.assertNotIn("other-plain-gemini", disk)
        self.assertNotIn("stored-gemini-key", disk)

    def test_mismatched_legacy_secret_is_stripped_without_replacing_store(self) -> None:
        self.cfg.env_store.set("gemini_api_key", "stored-gemini-key")
        payload = {"agent": {"gemini_api_key": "other-plain-gemini"}}
        self.cfg_path.write_text(json.dumps(payload), encoding="utf-8")
        reset_store_cache()
        cfg = ConfigManager(config_path=self.cfg_path)
        disk = self.cfg_path.read_text(encoding="utf-8")
        self.assertNotIn("other-plain-gemini", disk)
        self.assertNotIn("stored-gemini-key", disk)
        self.assertEqual(cfg.env_store.get("gemini_api_key"), "stored-gemini-key")

    @patch.dict(os.environ, {"GEMINI_API_KEY": ""})
    def test_secret_lookup_does_not_recreate_a_deleted_directory(self) -> None:
        import shutil

        self.cfg.env_store.set("gemini_api_key", "stored-gemini-key")
        shutil.rmtree(self.root)
        self.assertEqual(self.cfg.env_store.get("gemini_api_key"), "")
        self.assertFalse(self.root.exists())
        reset_store_cache()
        self.assertEqual(stored_or_env("gemini_api_key"), "")
        self.assertFalse(self.root.exists())
        self.root.mkdir()


def _gtk_ready() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk

        return bool(Gtk.init_check()[0] if hasattr(Gtk, "init_check") else True)
    except Exception:
        return False


@unittest.skipUnless(_gtk_ready(), "GTK display is required")
class TestEnvironmentWindow(unittest.TestCase):
    def test_immediate_settings_actions_consume_pending_edits(self) -> None:
        from tchiko.settings_window import TchikoSettingsWindow

        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(config_path=Path(tmp) / "settings.json")
            win = TchikoSettingsWindow(cfg)
            try:
                for action in (
                    win._on_save_cf_tunnel,
                    win._on_clear_cf_tunnel,
                    lambda: win.master_switch.set_active(not win.master_switch.get_active()),
                ):
                    with self.subTest(action=action), patch.object(cfg, "save", wraps=cfg.save) as save:
                        win.size_scale.set_value(win.size_scale.get_value() + 1)
                        self.assertTrue(win._save_timer_id)
                        action()
                        self.assertFalse(win._save_timer_id)
                        save.assert_called_once_with(notify=True)
            finally:
                win.destroy()

    def test_settings_close_flushes_only_a_pending_edit_and_cancels_timer(self) -> None:
        from gi.repository import GLib
        from tchiko.settings_window import TchikoSettingsWindow

        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(config_path=Path(tmp) / "settings.json")
            win = TchikoSettingsWindow(cfg)
            try:
                with patch.object(cfg, "save", wraps=cfg.save) as save:
                    win.vllm_model_entry.set_text("pending-edit")
                    timer = win._save_timer_id
                    self.assertTrue(timer)
                    win._on_delete_event(win, None)
                    self.assertIsNone(GLib.MainContext.default().find_source_by_id(timer))
                    win._on_delete_event(win, None)
                    save.assert_called_once_with(notify=True)
            finally:
                win.destroy()

    def test_window_has_three_tabs_and_hides_secrets(self) -> None:
        from tchiko.env_window import TchikoEnvironmentWindow

        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(config_path=Path(tmp) / "settings.json")
            cfg.env_store.set("gemini_api_key", "window-secret-key")
            win = TchikoEnvironmentWindow(cfg)
            try:
                notebook = None
                for child in win.get_children():
                    notebook = _find_notebook(child)
                    if notebook is not None:
                        break
                self.assertIsNotNone(notebook)
                labels = [notebook.get_tab_label_text(notebook.get_nth_page(i)) for i in range(notebook.get_n_pages())]
                self.assertEqual(labels, ["Tokens", "URLs", "API keys"])
                win.refresh()
                entry = win._secret_entries["gemini_api_key"]
                self.assertEqual(entry.get_text(), "")
                self.assertEqual(win._secret_status["gemini_api_key"].get_text(), "Set")
                self.assertNotIn("window-secret-key", entry.get_text())
            finally:
                win.destroy()

    def test_settings_does_not_claim_a_token_was_saved_when_capture_fails(self) -> None:
        from tchiko.settings_window import TchikoSettingsWindow

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "settings.json"
            cfg = ConfigManager(config_path=cfg_path)
            win = TchikoSettingsWindow(cfg)
            try:
                win.cf_token_entry.set_text("new-tunnel-token-value")
                with patch.object(cfg.env_store, "capture_config", side_effect=OSError("capture failed")):
                    win._on_save_cf_tunnel()
                self.assertNotEqual(win.cf_save_btn.get_label(), "Saved!")
                self.assertIn("not stored", win.cf_feedback_lbl.get_text().lower())
                self.assertNotEqual(cfg.env_store.get("cloudflare_tunnel_token"), "new-tunnel-token-value")
                self.assertEqual(cfg.data.get("remote", {}).get("cloudflare_tunnel", {}).get("tunnel_token"), "new-tunnel-token-value")
                disk = cfg_path.read_text(encoding="utf-8")
                self.assertNotIn("new-tunnel-token-value", disk)
            finally:
                win.destroy()
            reset_store_cache()
            reloaded = ConfigManager(config_path=cfg_path)
            self.assertNotEqual(reloaded.env_store.get("cloudflare_tunnel_token"), "new-tunnel-token-value")

    def test_environment_window_reports_a_failed_secret_write(self) -> None:
        from tchiko.env_window import TchikoEnvironmentWindow

        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(config_path=Path(tmp) / "settings.json")
            win = TchikoEnvironmentWindow(cfg)
            try:
                win._secret_entries["gemini_api_key"].set_text("typed-gemini-key")
                with patch.object(cfg.env_store, "set", side_effect=OSError("store write failed")):
                    win._save_secret("gemini_api_key")
                self.assertEqual(win._secret_status["gemini_api_key"].get_text(), "Not saved")
                self.assertEqual(win._secret_entries["gemini_api_key"].get_text(), "typed-gemini-key")
                self.assertFalse(cfg.env_store.is_set("gemini_api_key"))
            finally:
                win.destroy()

    def test_environment_window_keeps_a_secret_written_before_save_fails(self) -> None:
        from tchiko.env_window import TchikoEnvironmentWindow

        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(config_path=Path(tmp) / "settings.json")
            win = TchikoEnvironmentWindow(cfg)
            try:
                win._secret_entries["gemini_api_key"].set_text("typed-gemini-key")
                with patch.object(cfg.env_store, "capture_config", side_effect=OSError("capture failed")):
                    win._save_secret("gemini_api_key")
                self.assertEqual(cfg.env_store.get("gemini_api_key"), "typed-gemini-key")
                self.assertEqual(win._secret_status["gemini_api_key"].get_text(), "Set")
                self.assertEqual(win._secret_entries["gemini_api_key"].get_text(), "")
            finally:
                win.destroy()

    @patch.dict(os.environ, {"GEMINI_API_KEY": ""})
    def test_environment_clear_does_not_say_retained_when_the_secret_is_gone(self) -> None:
        from tchiko.env_window import TchikoEnvironmentWindow

        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(config_path=Path(tmp) / "settings.json")
            cfg.env_store.set("gemini_api_key", "stored-gemini-key")
            win = TchikoEnvironmentWindow(cfg)
            try:
                with patch.object(cfg, "save", side_effect=OSError("settings write failed")):
                    win._clear_value("gemini_api_key")
                self.assertFalse(cfg.env_store.is_set("gemini_api_key"))
                self.assertNotEqual(win._secret_status["gemini_api_key"].get_text(), "Not cleared")
                self.assertEqual(win._secret_status["gemini_api_key"].get_text(), "Not set")
            finally:
                win.destroy()

    def test_settings_clear_does_not_treat_an_unreadable_store_as_cleared(self) -> None:
        from tchiko.settings_window import TchikoSettingsWindow

        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(config_path=Path(tmp) / "settings.json")
            cfg.env_store.set("cloudflare_tunnel_token", "stored-tunnel-token")
            win = TchikoSettingsWindow(cfg)
            db_path = cfg.env_store.db_path
            try:
                os.chmod(db_path, 0)
                win._on_clear_cf_tunnel()
                self.assertIn("not cleared", win.cf_feedback_lbl.get_text().lower())
            finally:
                os.chmod(db_path, 0o600)
                win.destroy()
            self.assertEqual(cfg.env_store.get("cloudflare_tunnel_token"), "stored-tunnel-token")

    def test_settings_reports_a_url_that_was_not_stored(self) -> None:
        from tchiko.settings_window import TchikoSettingsWindow

        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(config_path=Path(tmp) / "settings.json")
            cfg.env_store.set("vllm_base_url", "http://old-vllm.test")
            cfg.data.setdefault("agent", {})["vllm_base_url"] = "http://old-vllm.test"
            cfg.save(notify=False)
            win = TchikoSettingsWindow(cfg)
            try:
                win.vllm_url_entry.set_text("http://new-vllm.test")
                with patch.object(cfg.env_store, "capture_config", side_effect=OSError("capture failed")):
                    win._persist_config_now()
                self.assertIn("not stored", win.status_lbl.get_text().lower())
                self.assertEqual(cfg.env_store.get("vllm_base_url"), "http://old-vllm.test")
            finally:
                win.destroy()

    def test_settings_does_not_claim_an_unchanged_url_was_lost(self) -> None:
        from tchiko.settings_window import TchikoSettingsWindow

        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(config_path=Path(tmp) / "settings.json")
            cfg.env_store.set("vllm_base_url", "http://kept-vllm.test")
            cfg.env_store.overlay_config(cfg.data)
            cfg.save(notify=False)
            win = TchikoSettingsWindow(cfg)
            try:
                cfg.data.setdefault("permissions", {})["tool_execution_policy"] = "strict"
                with patch.object(cfg.env_store, "capture_config", side_effect=OSError("capture failed")):
                    win._persist_config_now()
                self.assertFalse(cfg.urls_stored())
                self.assertTrue(cfg.service_urls_survive_restart())
                self.assertNotIn("not stored", win.status_lbl.get_text().lower())
                self.assertEqual(cfg.env_store.get("vllm_base_url"), "http://kept-vllm.test")
            finally:
                win.destroy()
            reset_store_cache()
            reloaded = ConfigManager(config_path=Path(tmp) / "settings.json")
            self.assertEqual(reloaded.data.get("agent", {}).get("vllm_base_url"), "http://kept-vllm.test")


def _find_notebook(widget: object) -> object:
    from gi.repository import Gtk

    if isinstance(widget, Gtk.Notebook):
        return widget
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            found = _find_notebook(child)
            if found is not None:
                return found
    return None


if __name__ == "__main__":
    unittest.main()
