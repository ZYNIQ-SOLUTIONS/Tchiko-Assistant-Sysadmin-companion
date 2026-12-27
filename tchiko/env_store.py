"""Encrypted environment store for tokens, URLs, and API keys.

Values live in a SQLite database next to ``settings.json``. Secret values
(tokens and API keys) are encrypted at rest with AES-256-GCM so the app can
decrypt them for outbound calls. The UI is told only whether a secret is set.

The database file is ``environment.sqlite``. The AES key is stored beside it
in ``environment.key`` (mode 0600). Neither file belongs in git.
"""

from __future__ import annotations

import fcntl
import logging
import os
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urlparse

from .remote.crypto import CryptoError, make_aead

PROJECT_ROOT = Path(__file__).resolve().parent.parent

_log = logging.getLogger("tchiko.env_store")

KIND_TOKEN = "token"
KIND_URL = "url"
KIND_API_KEY = "api_key"
KIND_MODEL = "model"
SECRET_KINDS = frozenset({KIND_TOKEN, KIND_API_KEY})

DB_NAME = "environment.sqlite"
KEY_NAME = "environment.key"
KEY_LOCK_NAME = "environment.key.lock"

_NONCE_LEN = 12
_KEY_LEN = 32
_GEMINI_DEFAULT_HOST = "https://generativelanguage.googleapis.com"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


@dataclass(frozen=True)
class EnvField:
    """One environment value shown in the Environment window."""

    name: str
    kind: str
    label: str
    description: str
    env_vars: Tuple[str, ...] = ()
    config_path: Tuple[str, ...] = ()
    aliases: Tuple[str, ...] = ()


# Tokens, URLs, and API keys the app currently reads from env, settings, or config.
ENV_FIELDS: Tuple[EnvField, ...] = (
    EnvField(
        name="cloudflare_tunnel_token",
        kind=KIND_TOKEN,
        label="Cloudflare tunnel token",
        description="Named Cloudflare Zero Trust tunnel token for Tchiko RC.",
        env_vars=("CLOUDFLARE_TUNNEL_TOKEN", "TCHIKO_CF_TUNNEL_TOKEN", "TUNNEL_TOKEN"),
        config_path=("remote", "cloudflare_tunnel", "tunnel_token"),
    ),
    EnvField(
        name="ollama_host",
        kind=KIND_URL,
        label="Ollama host",
        description="Ollama server, matching OLLAMA_HOST (host, host:port, or URL).",
        env_vars=("OLLAMA_HOST",),
    ),
    EnvField(
        name="vllm_base_url",
        kind=KIND_URL,
        label="vLLM / OpenAI-compatible URL",
        description="Base URL for the local vLLM or OpenAI-compatible server.",
        env_vars=("VLLM_BASE_URL", "OPENAI_BASE_URL"),
        config_path=("agent", "vllm_base_url"),
    ),
    EnvField(
        name="stt_base_url",
        kind=KIND_URL,
        label="Speech-to-text URL",
        description="Live Mode STT server.",
        env_vars=("TCHIKO_STT_URL",),
        config_path=("voice", "stt_base_url"),
    ),
    EnvField(
        name="speaches_url",
        kind=KIND_URL,
        label="Speaches URL",
        description="Optional Speaches STT fallback.",
        env_vars=("TCHIKO_SPEACHES_URL",),
        config_path=("voice", "speaches_url"),
    ),
    EnvField(
        name="tts_base_url",
        kind=KIND_URL,
        label="TTS URL",
        description="Primary text-to-speech server.",
        env_vars=("TCHIKO_TTS_URL",),
        config_path=("voice", "tts_base_url"),
    ),
    EnvField(
        name="vllm_tts_base_url",
        kind=KIND_URL,
        label="vLLM TTS URL",
        description="CosyVoice / OpenAI-style TTS server used by Live Mode.",
        config_path=("voice", "vllm_tts_base_url"),
        aliases=("vllm_tts_url",),
    ),
    EnvField(
        name="cosyvoice_url",
        kind=KIND_URL,
        label="CosyVoice URL",
        description="Optional CosyVoice TTS endpoint used by Live Mode.",
        config_path=("voice", "cosyvoice_url"),
    ),
    EnvField(
        name="vlm_base_url",
        kind=KIND_URL,
        label="Vision model URL",
        description="Desktop-control vision server.",
        env_vars=("TCHIKO_VLM_URL",),
        config_path=("desktop_control", "vlm_base_url"),
    ),
    EnvField(
        name="mcp_server_url",
        kind=KIND_URL,
        label="Desktop MCP URL",
        description="Streamable HTTP MCP endpoint for desktop control.",
        config_path=("desktop_control", "mcp_server_url"),
    ),
    EnvField(
        name="rc_public_url",
        kind=KIND_URL,
        label="Tchiko RC public URL",
        description="Public hostname used in pairing links and tunnel QR codes.",
        env_vars=("TCHIKO_RC_PUBLIC_URL",),
        config_path=("remote", "cloudflare_tunnel", "public_url"),
    ),
    EnvField(
        name="gemini_base_url",
        kind=KIND_URL,
        label="Gemini API URL",
        description="Gemini REST host used by chat and Gemini speech.",
        env_vars=("TCHIKO_GEMINI_BASE_URL",),
    ),
    EnvField(
        name="docker_host",
        kind=KIND_URL,
        label="Docker host",
        description="Docker endpoint used when probing the optional NOCA gateway.",
        env_vars=("DOCKER_HOST",),
    ),
    EnvField(
        name="gemini_api_key",
        kind=KIND_API_KEY,
        label="Gemini API key",
        description="Gemini REST chat and Gemini STT/TTS.",
        env_vars=("GEMINI_API_KEY",),
        config_path=("agent", "gemini_api_key"),
    ),
    EnvField(
        name="vllm_api_key",
        kind=KIND_API_KEY,
        label="vLLM API key",
        description="Optional Bearer token for the local vLLM server.",
        env_vars=("VLLM_API_KEY",),
        config_path=("agent", "vllm_api_key"),
    ),
    EnvField(
        name="vllm_model",
        kind=KIND_MODEL,
        label="vLLM model override",
        description="Leave empty to automatically use the active model served by vLLM.",
        config_path=("agent", "vllm_model"),
    ),
    EnvField(
        name="gemini_live_duplex_model",
        kind=KIND_MODEL,
        label="Gemini Live Duplex model",
        description="Full-duplex Gemini Live model override.",
        env_vars=("MODEL_GEMINI_LIVE_DUPLEX",),
        config_path=("voice", "gemini_live_duplex_model"),
    ),
    EnvField(
        name="gemini_live_model",
        kind=KIND_MODEL,
        label="Gemini Live model",
        description="Realtime Gemini Live model override.",
        env_vars=("MODEL_GEMINI_LIVE",),
        config_path=("voice", "gemini_live_model"),
    ),
    EnvField(
        name="gemini_tts_model",
        kind=KIND_MODEL,
        label="Gemini TTS model",
        description="Speech synthesis model override for Gemini TTS.",
        env_vars=("MODEL_GEMINI_TTS",),
        config_path=("voice", "gemini_tts_model"),
    ),
)

FIELDS_BY_NAME: Dict[str, EnvField] = {field.name: field for field in ENV_FIELDS}

_PLACEHOLDER_SECRETS = frozenset({"", "your_gemini_api_key_here"})

_lock = threading.RLock()
_stores: Dict[str, "EnvStore"] = {}
_active_dir: Path = PROJECT_ROOT / "config"
_default_urls: Optional[Dict[str, str]] = None


def fields_for_kind(kind: str) -> List[EnvField]:
    """Return catalog fields for one Environment window tab."""
    return [field for field in ENV_FIELDS if field.kind == kind]


def bind_store_dir(directory: Path) -> None:
    """Point process-wide getters at the store next to a settings file."""
    global _active_dir
    with _lock:
        _active_dir = Path(directory)


def active_store_dir() -> Path:
    with _lock:
        return _active_dir


def get_store(directory: Optional[Path] = None) -> "EnvStore":
    """Return a cached store for ``directory`` (default: the active config dir)."""
    target = Path(directory) if directory is not None else active_store_dir()
    try:
        key = str(target.resolve())
    except OSError:
        key = str(target)
    with _lock:
        store = _stores.get(key)
        if store is None:
            store = EnvStore(target)
            _stores[key] = store
        return store


def reset_store_cache() -> None:
    """Drop cached stores. Tests use this after swapping directories."""
    with _lock:
        _stores.clear()


def _nested_has(data: Dict[str, Any], path: Sequence[str]) -> bool:
    cur: Any = data
    for part in path:
        if not isinstance(cur, dict) or part not in cur:
            return False
        cur = cur[part]
    return True


def _nested_get(data: Dict[str, Any], path: Sequence[str]) -> str:
    cur: Any = data
    for part in path:
        if not isinstance(cur, dict):
            return ""
        cur = cur.get(part)
    if cur is None:
        return ""
    return str(cur).strip()


def _nested_set(data: Dict[str, Any], path: Sequence[str], value: str) -> None:
    if not path:
        return
    cur: Dict[str, Any] = data
    for part in path[:-1]:
        nxt = cur.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            cur[part] = nxt
        cur = nxt
    cur[path[-1]] = value


def _clean_secret(value: str) -> str:
    text = (value or "").strip()
    if text in _PLACEHOLDER_SECRETS:
        return ""
    return text


def _shipped_default_urls() -> Dict[str, str]:
    """Return built-in URL defaults so an unchanged default is not treated as stored."""
    global _default_urls
    if _default_urls is not None:
        return _default_urls
    defaults: Dict[str, str] = {}
    try:
        from .config_manager import DEFAULT_SETTINGS
    except Exception:
        _default_urls = defaults
        return defaults
    for field in ENV_FIELDS:
        if field.kind != KIND_URL or not field.config_path:
            continue
        defaults[field.name] = _nested_get(DEFAULT_SETTINGS, field.config_path)
    _default_urls = defaults
    return defaults


def normalize_service_url(raw: str) -> str:
    """Add a scheme and drop a trailing slash or ``/v1`` suffix."""
    text = (raw or "").strip().rstrip("/")
    if not text:
        return ""
    if text.endswith("/v1"):
        text = text[:-3].rstrip("/")
    if not (text.startswith("http://") or text.startswith("https://")):
        text = "http://" + text
    return text


def gemini_host_allowed(url: str) -> bool:
    """Return True when a Gemini host may receive the API key."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" and host:
        return True
    return parsed.scheme == "http" and host in _LOOPBACK_HOSTS


def _path_state(path: Path) -> str:
    """Return present, missing, or unreadable without treating permission errors as absence."""
    try:
        path.stat()
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "unreadable"
    return "present"


def normalize_gemini_base_url(raw: str) -> str:
    """Add HTTPS, or HTTP on loopback, when a Gemini host has no scheme."""
    text = (raw or "").strip().rstrip("/")
    if not text:
        return ""
    # urlparse treats ``localhost:8080`` as scheme ``localhost``. Only ``://`` is a scheme.
    if "://" in text:
        return text
    http_candidate = "http://" + text
    if gemini_host_allowed(http_candidate):
        return http_candidate
    return "https://" + text


class EnvStore:
    """SQLite-backed environment values with AES-256-GCM secrets."""

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)
        self.db_path = self.directory / DB_NAME
        self.key_path = self.directory / KEY_NAME
        self._lock = threading.RLock()
        self._schema_ready = False
        self._unavailable = False

    def ensure_ready(self) -> None:
        """Create the database schema when the config directory already exists."""
        try:
            if _path_state(self.directory) != "present" or not self.directory.is_dir():
                return
        except OSError:
            return
        try:
            self._ensure_schema()
        except (OSError, sqlite3.Error):
            return

    def _connect(self, *, write: bool = False, create: bool = False) -> sqlite3.Connection:
        # Readers must not recreate a deleted database or config directory.
        # Background Live Mode probes can run while tests delete temp dirs.
        try:
            directory_ready = _path_state(self.directory) == "present" and self.directory.is_dir()
        except OSError as exc:
            raise FileNotFoundError(
                f"Environment store directory is unreadable: {self.directory}"
            ) from exc
        if not directory_ready:
            raise FileNotFoundError(f"Environment store directory is missing: {self.directory}")
        if create:
            conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        else:
            if _path_state(self.db_path) != "present":
                raise FileNotFoundError(f"Environment database is missing: {self.db_path}")
            mode = "rw" if write else "ro"
            conn = sqlite3.connect(
                self.db_path.resolve().as_uri() + f"?mode={mode}",
                uri=True,
                timeout=10.0,
            )
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _restrict_owner_only(self, path: Path) -> None:
        """Restrict a key or database file to the owner. Raise if it stays readable."""
        try:
            os.chmod(path, 0o600)
        except OSError as exc:
            _log.warning(
                "Could not restrict permissions on %s (%s).",
                path.name,
                type(exc).__name__,
            )
        try:
            mode = path.stat().st_mode
        except OSError as exc:
            raise OSError("environment file permissions are unreadable") from exc
        if mode & 0o077:
            raise OSError("environment file is readable by group or others")

    def _ensure_directory(self) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)

    def _database_readable(self) -> bool:
        """Return True when an existing database can be opened and queried."""
        try:
            conn = self._connect()
            try:
                conn.execute("SELECT 1 FROM entries LIMIT 1").fetchone()
            finally:
                conn.close()
        except (OSError, sqlite3.Error):
            return False
        return True

    def _ensure_schema(self) -> None:
        if self._unavailable:
            if not self._database_readable():
                raise sqlite3.DatabaseError("environment database is unavailable")
            self._unavailable = False
            self._schema_ready = False
        if self._schema_ready and self.db_path.exists():
            return
        with self._lock:
            if self._unavailable:
                if not self._database_readable():
                    raise sqlite3.DatabaseError("environment database is unavailable")
                self._unavailable = False
                self._schema_ready = False
            if self._schema_ready and self.db_path.exists():
                return
            try:
                conn = self._connect(create=True)
                try:
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS entries (
                            name TEXT PRIMARY KEY,
                            kind TEXT NOT NULL,
                            secret INTEGER NOT NULL,
                            payload TEXT NOT NULL,
                            updated_at REAL NOT NULL
                        )
                        """
                    )
                    conn.commit()
                finally:
                    conn.close()
                self._restrict_owner_only(self.db_path)
            except (OSError, sqlite3.Error) as exc:
                self._unavailable = True
                _log.warning("Environment database is unavailable (%s).", type(exc).__name__)
                raise
            self._schema_ready = True

    def _prepare_read(self) -> bool:
        """Return True when the database can be read. Never creates a missing directory."""
        try:
            if _path_state(self.directory) != "present" or not self.directory.is_dir():
                return False
        except OSError:
            return False
        if _path_state(self.db_path) != "present":
            return False
        try:
            self._ensure_schema()
        except (OSError, sqlite3.Error):
            return False
        return not self._unavailable

    def can_read(self) -> bool:
        """Return True when stored rows can be read, or when no database exists yet."""
        directory_state = _path_state(self.directory)
        if directory_state == "unreadable":
            return False
        db_state = _path_state(self.db_path)
        if db_state == "missing" and directory_state != "unreadable":
            return True
        if db_state != "present":
            return False
        return self._prepare_read()

    def _prepare_write(self) -> None:
        self._ensure_directory()
        self._unavailable = False
        self._ensure_schema()

    def _has_encrypted_rows(self) -> bool:
        if not self._prepare_read():
            return False
        try:
            conn = self._connect()
        except (OSError, sqlite3.Error):
            return False
        try:
            row = conn.execute("SELECT 1 FROM entries WHERE secret = 1 LIMIT 1").fetchone()
        except sqlite3.Error:
            return False
        finally:
            conn.close()
        return row is not None

    def _read_key_file(self) -> Optional[bytes]:
        if not self.key_path.exists():
            return None
        raw = self.key_path.read_bytes()
        if len(raw) != _KEY_LEN:
            return None
        self._restrict_owner_only(self.key_path)
        return raw

    def _load_key(self) -> bytes:
        """Read the existing key. Never creates a directory, lock file, or key."""
        if not self.directory.is_dir() or not self.key_path.is_file():
            raise OSError("environment key is missing")
        existing = self._read_key_file()
        if existing is None:
            raise OSError("environment key is unreadable")
        return existing

    def _encrypted_rows_block_new_key(self) -> bool:
        """Return True when a new key would make stored secrets unreadable."""
        if not self.db_path.exists():
            return False
        if not self._prepare_read():
            return True
        return self._has_encrypted_rows()

    def _load_or_create_key(self) -> bytes:
        if not self.directory.is_dir():
            self._ensure_directory()
        lock_path = self.directory / KEY_LOCK_NAME
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            self._restrict_owner_only(lock_path)
            fcntl.flock(fd, fcntl.LOCK_EX)
            existing = self._read_key_file()
            if existing is not None:
                return existing
            if self.key_path.exists():
                if self._encrypted_rows_block_new_key():
                    _log.warning(
                        "Environment key file is unreadable; stored secrets were left unchanged."
                    )
                    raise OSError("environment key is unreadable")
                _log.warning("Environment key file is unreadable; generating a new key.")
                try:
                    self.key_path.unlink()
                except FileNotFoundError:
                    # The unreadable key is already gone; continue and create a new one.
                    pass
            elif self._encrypted_rows_block_new_key():
                _log.warning("Environment key file is missing; stored secrets were left unchanged.")
                raise OSError("environment key is missing")
            key = os.urandom(_KEY_LEN)
            flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
            try:
                key_fd = os.open(str(self.key_path), flags, 0o600)
            except FileExistsError:
                existing = self._read_key_file()
                if existing is None:
                    raise OSError("environment key is unreadable") from None
                return existing
            try:
                os.write(key_fd, key)
            finally:
                os.close(key_fd)
            self._restrict_owner_only(self.key_path)
            return key
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def _encrypt(self, name: str, plaintext: str) -> str:
        import base64

        key = self._load_or_create_key()
        nonce = os.urandom(_NONCE_LEN)
        aead = make_aead(key)
        sealed = aead.encrypt(nonce, plaintext.encode("utf-8"), name.encode("utf-8"))
        return base64.b64encode(nonce + sealed).decode("ascii")

    def _decrypt(self, name: str, payload: str) -> str:
        import base64

        try:
            blob = base64.b64decode(payload.encode("ascii"))
        except Exception:
            _log.warning("Could not decode stored environment value %s.", name)
            return ""
        if len(blob) < _NONCE_LEN + 16:
            _log.warning("Stored environment value %s is truncated.", name)
            return ""
        nonce, sealed = blob[:_NONCE_LEN], blob[_NONCE_LEN:]
        try:
            key = self._load_key()
            plain = make_aead(key).decrypt(nonce, sealed, name.encode("utf-8"))
        except (CryptoError, OSError, ValueError):
            _log.warning("Could not decrypt stored environment value %s.", name)
            return ""
        try:
            return plain.decode("utf-8")
        except UnicodeDecodeError:
            _log.warning("Stored environment value %s is not valid text.", name)
            return ""

    def _require_field(self, name: str) -> EnvField:
        field = FIELDS_BY_NAME.get(name)
        if field is None:
            raise ValueError(f"Unknown environment field: {name}")
        return field

    def has(self, name: str) -> bool:
        """Return True when the store has a row for ``name`` (including empty)."""
        if name not in FIELDS_BY_NAME or not self._prepare_read():
            return False
        with self._lock:
            try:
                conn = self._connect()
                try:
                    row = conn.execute("SELECT 1 FROM entries WHERE name = ?", (name,)).fetchone()
                finally:
                    conn.close()
            except (OSError, sqlite3.Error):
                return False
        return row is not None

    def is_set(self, name: str) -> bool:
        """Return True when a non-empty value is stored, without returning secrets."""
        return bool(self.get(name))

    def get(self, name: str) -> str:
        """Return the decrypted value, or an empty string when unset."""
        value = self.read_text(name)
        return "" if value is None else value

    def read_text(self, name: str) -> Optional[str]:
        """Return the stored value, or None when the store cannot be read."""
        field = FIELDS_BY_NAME.get(name)
        if field is None:
            return None
        if not self._prepare_read():
            if self.can_read() and _path_state(self.db_path) == "missing":
                return ""
            return None
        with self._lock:
            try:
                conn = self._connect()
                try:
                    row = conn.execute(
                        "SELECT secret, payload FROM entries WHERE name = ?",
                        (name,),
                    ).fetchone()
                finally:
                    conn.close()
            except (OSError, sqlite3.Error):
                return None
        if not row:
            return ""
        return self._decode_value(field, int(row[0]), str(row[1] or ""))

    def _decode_value(self, field: EnvField, secret: int, payload: str) -> Optional[str]:
        if secret or field.kind in SECRET_KINDS:
            decrypted = self._decrypt(field.name, payload)
            if not decrypted and payload:
                # A stored secret that cannot be decrypted is not an empty slot.
                return None
            return decrypted
        return payload

    def _config_values(
        self, conn: sqlite3.Connection, *, include_secrets: bool = True
    ) -> Dict[str, Optional[str]]:
        """Read the settings overlay in one query, preserving unreadable rows as None."""
        values = {}
        for name, secret, payload in conn.execute("SELECT name, secret, payload FROM entries"):
            field = FIELDS_BY_NAME.get(name)
            if not field or not field.config_path:
                continue
            if not include_secrets and field.kind in SECRET_KINDS:
                continue
            values[name] = self._decode_value(field, int(secret), str(payload or ""))
        return values

    def _write_row(self, conn: sqlite3.Connection, name: str, value: str) -> None:
        field = self._require_field(name)
        secret = field.kind in SECRET_KINDS
        text = _clean_secret(value) if secret else (value or "").strip()
        payload = self._encrypt(name, text) if secret else text
        import time

        conn.execute(
            """
            INSERT INTO entries (name, kind, secret, payload, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                kind = excluded.kind,
                secret = excluded.secret,
                payload = excluded.payload,
                updated_at = excluded.updated_at
            """,
            (name, field.kind, 1 if secret else 0, payload, time.time()),
        )

    def set(self, name: str, value: str) -> None:
        """Store ``value``. Secrets are encrypted; empty string clears the row payload."""
        self._require_field(name)
        with self._lock:
            self._prepare_write()
            conn = self._connect(write=True)
            try:
                self._write_row(conn, name, value)
                conn.commit()
            finally:
                conn.close()

    def clear(self, name: str) -> None:
        """Remove a stored value."""
        self._require_field(name)
        if not self.directory.is_dir() or not self.db_path.exists():
            return
        with self._lock:
            self._prepare_write()
            conn = self._connect(write=True)
            try:
                conn.execute("DELETE FROM entries WHERE name = ?", (name,))
                conn.commit()
            finally:
                conn.close()

    def ciphertext_for(self, name: str) -> str:
        """Return the raw DB payload for tests. Secrets must not be plaintext."""
        if not self._prepare_read():
            return ""
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT payload FROM entries WHERE name = ?", (name,)).fetchone()
            finally:
                conn.close()
        return str(row[0]) if row else ""

    def import_legacy(self, config_data: Optional[Dict[str, Any]] = None) -> None:
        """Copy missing keys from settings.json. Environment variables stay a runtime fallback."""
        data = config_data if isinstance(config_data, dict) else {}
        defaults = _shipped_default_urls()
        for field in ENV_FIELDS:
            if self.has(field.name):
                continue
            value = ""
            if field.config_path:
                value = _nested_get(data, field.config_path)
            if not value and field.name == "vllm_tts_base_url":
                voice = data.get("voice") if isinstance(data.get("voice"), dict) else {}
                value = str((voice or {}).get("vllm_tts_url") or "").strip()
            if field.kind in SECRET_KINDS:
                value = _clean_secret(value)
            elif value and value == defaults.get(field.name, ""):
                continue
            if value:
                self.set(field.name, value)

    def overlay_config(self, config_data: Dict[str, Any]) -> None:
        """Write stored values into an in-memory settings dict for existing readers."""
        if not isinstance(config_data, dict) or not self._prepare_read():
            return
        try:
            with self._lock:
                conn = self._connect()
                try:
                    values = self._config_values(conn)
                finally:
                    conn.close()
        except (OSError, sqlite3.Error):
            return
        for name, value in values.items():
            if not value:
                # An empty stored URL must not hide settings or environment fallbacks.
                continue
            field = FIELDS_BY_NAME[name]
            _nested_set(config_data, field.config_path, value)
            if field.name == "vllm_tts_base_url":
                voice = config_data.setdefault("voice", {})
                if isinstance(voice, dict):
                    voice["vllm_tts_url"] = value

    def fill_empty_config(
        self,
        config_data: Dict[str, Any],
        loaded_urls: Optional[Dict[str, str]] = None,
        loaded_secrets: Optional[Dict[str, str]] = None,
        cleared_secrets: Optional[Iterable[str]] = None,
    ) -> None:
        """Restore stored values, leaving edits made after the failed read alone."""
        if not isinstance(config_data, dict):
            return
        defaults = _shipped_default_urls()
        cleared = set(cleared_secrets or ())
        for field in ENV_FIELDS:
            if not field.config_path:
                continue
            current = _nested_get(config_data, field.config_path)
            if field.name == "vllm_tts_base_url" and not current:
                voice = config_data.get("voice") if isinstance(config_data.get("voice"), dict) else {}
                current = str((voice or {}).get("vllm_tts_url") or "").strip()
            if field.kind in SECRET_KINDS:
                if field.name in cleared:
                    # Settings can clear a secret by blanking memory before save.
                    _nested_set(config_data, field.config_path, "")
                    continue
                if loaded_secrets is not None:
                    loaded = str(loaded_secrets.get(field.name, "") or "").strip()
                    if current != loaded:
                        # The secret changed after the failed read.
                        continue
                    # Unchanged memory is the unread settings value. The store wins,
                    # matching a normal load that ignores a differing legacy secret.
                elif current:
                    continue
            else:
                if loaded_urls is not None:
                    loaded = str(loaded_urls.get(field.name, "") or "").strip()
                    if current != loaded:
                        # The URL changed after load, including a clear or a reset to the default.
                        continue
                    # An unchanged settings URL yields to the store, matching a normal load.
                elif current and current != defaults.get(field.name, ""):
                    # Without a load snapshot, a custom URL already in memory is a pending edit.
                    continue
            if not self.has(field.name):
                continue
            value = self.get(field.name)
            if not value:
                continue
            _nested_set(config_data, field.config_path, value)
            if field.name == "vllm_tts_base_url":
                voice = config_data.setdefault("voice", {})
                if isinstance(voice, dict):
                    voice["vllm_tts_url"] = value

    def capture_config(self, config_data: Dict[str, Any], include_secrets: bool = True) -> None:
        """Persist URL and secret fields from an in-memory settings dict."""
        if not isinstance(config_data, dict):
            return
        if _path_state(self.db_path) != "missing" and not self._prepare_read():
            raise sqlite3.OperationalError("environment store is unreadable")
        defaults = _shipped_default_urls()
        pending: List[Tuple[str, Optional[str]]] = []
        for field in ENV_FIELDS:
            if not field.config_path or not _nested_has(config_data, field.config_path):
                if field.name == "vllm_tts_base_url":
                    voice = config_data.get("voice") if isinstance(config_data.get("voice"), dict) else {}
                    if not (isinstance(voice, dict) and "vllm_tts_url" in voice):
                        continue
                else:
                    continue
            value = _nested_get(config_data, field.config_path) if field.config_path else ""
            if field.name == "vllm_tts_base_url" and not value:
                voice = config_data.get("voice") if isinstance(config_data.get("voice"), dict) else {}
                if isinstance(voice, dict) and "vllm_tts_base_url" not in voice:
                    value = str(voice.get("vllm_tts_url") or "").strip()
            if field.kind in SECRET_KINDS:
                if not include_secrets:
                    continue
                cleaned = _clean_secret(value)
                if cleaned:
                    pending.append((field.name, cleaned))
                elif value == "":
                    pending.append((field.name, None))
            elif value and value != defaults.get(field.name, ""):
                pending.append((field.name, value))
            else:
                # Empty URLs and unchanged shipped defaults are not authoritative.
                pending.append((field.name, None))
        if not pending:
            return
        with self._lock:
            self._prepare_write()
            conn = self._connect(write=True)
            try:
                # GTK saves switches immediately. Don't acquire SQLite's writer
                # lock (or re-encrypt tokens) for an unrelated settings change.
                current = self._config_values(conn, include_secrets=include_secrets)
                for name, value in pending:
                    if value is None:
                        if name not in current:
                            continue
                        if FIELDS_BY_NAME[name].kind in SECRET_KINDS and not current[name]:
                            # An empty setting must not erase unreadable ciphertext.
                            continue
                        conn.execute("DELETE FROM entries WHERE name = ?", (name,))
                    elif value != current.get(name):
                        self._write_row(conn, name, value)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def drop_from_config(self, config_data: Dict[str, Any], name: str) -> None:
        """Blank a catalog field in an in-memory settings dict after a store clear."""
        field = FIELDS_BY_NAME.get(name)
        if field is None or not field.config_path or not isinstance(config_data, dict):
            return
        _nested_set(config_data, field.config_path, "")
        if name == "vllm_tts_base_url":
            voice = config_data.get("voice")
            if isinstance(voice, dict):
                voice["vllm_tts_url"] = ""

    def strip_secrets(self, config_data: Dict[str, Any]) -> None:
        """Remove secret values from a settings dict before it is written to disk."""
        if not isinstance(config_data, dict):
            return
        for field in ENV_FIELDS:
            if field.kind in SECRET_KINDS and field.config_path:
                _nested_set(config_data, field.config_path, "")

    def disk_has_plaintext_secrets(self, config_data: Dict[str, Any]) -> bool:
        """Return True when settings still contain a plaintext secret."""
        if not isinstance(config_data, dict):
            return False
        for field in ENV_FIELDS:
            if field.kind not in SECRET_KINDS or not field.config_path:
                continue
            if _clean_secret(_nested_get(config_data, field.config_path)):
                return True
        return False


def stored_or_env(name: str, extra_env: Iterable[str] = ()) -> str:
    """Return a stored value, then environment fallbacks. Never logs the value."""
    stored = ""
    try:
        store = get_store()
        stored = store.get(name)
    except (OSError, sqlite3.Error):
        stored = ""
    if stored:
        return stored
    field = FIELDS_BY_NAME.get(name)
    env_names: List[str] = list(field.env_vars) if field is not None else []
    for env_name in extra_env:
        if env_name not in env_names:
            env_names.append(env_name)
    for env_name in env_names:
        value = (os.environ.get(env_name) or "").strip()
        if field is not None and field.kind in SECRET_KINDS:
            value = _clean_secret(value)
        if value:
            return value
    return ""


def secret_is_set(name: str) -> bool:
    """Return True when a secret is stored or present in the environment."""
    return bool(stored_or_env(name))


def gemini_api_key() -> str:
    """Gemini API key from the encrypted store, settings overlay, or environment."""
    return stored_or_env("gemini_api_key")


def gemini_base_url() -> str:
    """Gemini REST host. Defaults to the public Generative Language API."""
    value = normalize_gemini_base_url(stored_or_env("gemini_base_url"))
    if not value:
        return _GEMINI_DEFAULT_HOST
    if gemini_host_allowed(value):
        return value
    _log.warning("Ignoring a Gemini API URL that is not HTTPS or local loopback.")
    return _GEMINI_DEFAULT_HOST


def docker_host() -> str:
    """Docker host from the store or ``DOCKER_HOST``."""
    return stored_or_env("docker_host")
