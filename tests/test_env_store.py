"""Encrypted environment store: secrets stay off disk JSON and out of logs."""

from __future__ import annotations

import json
import os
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
    get_store,
    reset_store_cache,
    stored_or_env,
)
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
        self.cfg.save(notify=False)
        self.assertFalse(self.cfg.env_store.has("rc_public_url"))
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
