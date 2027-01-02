"""Configuration and Permission Policy Manager for Tchiko Assistant.

Manages `config/settings.json` and synchronizes with `antigravity.yaml` so that
Tchiko's permissions, Antigravity SDK `CapabilitiesConfig`, and Floating Ghost
preferences stay in sync across all windows.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import shlex
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import config

_log = logging.getLogger("tchiko.config")

# Regex patterns that are ALWAYS blocked regardless of allowlist to prevent catastrophic host damage.
HARDCODED_DANGEROUS_PATTERNS: Tuple[Tuple[str, str], ...] = (
    (r"(?:^|[;&|\s])rm\s+(?:-[a-zA-Z]*[rf][a-zA-Z]*\s+)*(?:--no-preserve-root\s+)?/\s*(?:$|[;&|])", "Recursive deletion of root filesystem"),
    (r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:", "Shell fork bomb"),
    (r"\bdd\b[^;&|]*\bof=/dev/(?:sd[a-z]|nvme\d+n\d+|vd[a-z]|hd[a-z])\b", "Raw block-device overwrite via dd"),
    (r"(?:^|[;&|\s])mkfs(?:\.[a-z0-9]+)?\s+/dev/(?:sd[a-z]|nvme\d+n\d+|vd[a-z])", "Filesystem format on raw block device"),
    (r">\s*/dev/(?:sd[a-z]|nvme\d+n\d+|vd[a-z])\b", "Direct write redirection to block device"),
    (r"\bchmod\s+(?:-R\s+)?0?777\s+/\s*(?:$|[;&|])", "Recursive world-writable root chmod"),
)

VALID_TOOL_POLICIES = ("always-proceed", "request-review", "proceed-in-sandbox", "strict")
VALID_ACCESS_POLICIES = ("allow", "ask", "deny")
CURRENT_CONFIG_VERSION = "2.0.0"


PROJECT_ROOT = Path(__file__).resolve().parent.parent
REPO_SETTINGS_PATH = PROJECT_ROOT / "config" / "settings.json"
REPO_ANTIGRAVITY_YAML_PATH = PROJECT_ROOT / "antigravity.yaml"
CONFIG_PATH = REPO_SETTINGS_PATH
ANTIGRAVITY_YAML_PATH = REPO_ANTIGRAVITY_YAML_PATH


def ollama_base_urls() -> List[str]:
    """Ollama endpoints to try, in order.

    `OLLAMA_HOST` (the variable the Ollama CLI itself honours) selects the server, e.g.
    `http://host.docker.internal:11434` from inside a container. Without it, or when it is a
    server bind address with no explicit port (`0.0.0.0`, `:`), the local default ports 11434
    and 11435 are probed on loopback. Parsing follows the Ollama CLI: a bare host means
    `http://<host>:11434`, `:PORT` means loopback, and a bare IPv6 address is bracketed.
    """
    defaults = ["http://127.0.0.1:11434", "http://127.0.0.1:11435"]
    raw = ""
    try:
        from .env_store import stored_or_env

        raw = stored_or_env("ollama_host")
    except Exception:
        raw = (config.get_env("OLLAMA_HOST", "") or "").strip()
    if not raw:
        raw = (config.get_env("OLLAMA_HOST", "") or "").strip()
    if not raw:
        return defaults
    scheme, sep, rest = raw.partition("://")
    if not sep:
        scheme, rest = "http", raw
    scheme = scheme.lower() or "http"
    hostport, slash, path = rest.partition("/")
    path = (slash + path).rstrip("/")
    host, port = hostport, ""
    if hostport.startswith("["):  # [v6] or [v6]:port
        host, _, tail = hostport[1:].partition("]")
        port = tail[1:] if tail.startswith(":") else ""
    elif hostport.count(":") == 1:  # host:port or :port
        host, port = hostport.split(":")
    # else: plain host, or an unbracketed IPv6 address (several colons) treated as a host
    if port and not port.isdigit():
        return defaults
    if host in ("", "0.0.0.0", "::"):
        if not port:
            return defaults
        host = "127.0.0.1"
    if not port and scheme == "http":
        port = "11434"
    if ":" in host:
        host = f"[{host}]"
    return [f"{scheme}://{host}{':' + port if port else ''}{path}"]


LOCAL_AI_BACKENDS = (
    ("auto", "Auto (vLLM first, Ollama fallback)"),
    ("vllm", "vLLM (OpenAI-compatible server)"),
    ("ollama", "Ollama (Local)"),
)


def vllm_base_urls(config_data: Optional[Dict[str, Any]] = None) -> List[str]:
    """vLLM OpenAI-compatible endpoints to probe, in priority order.

    Honors `agent.vllm_base_url` from settings, then `VLLM_BASE_URL` / `OPENAI_BASE_URL`,
    falling back to loopback ports 8000 and 8001. Always returns URLs without trailing `/v1`
    or `/` so callers can append `/v1/models`, `/v1/chat/completions`, etc.
    """
    candidates: List[str] = []

    def _norm(raw: str) -> Optional[str]:
        s = (raw or "").strip().rstrip("/")
        if not s:
            return None
        if s.endswith("/v1"):
            s = s[:-3].rstrip("/")
        if not (s.startswith("http://") or s.startswith("https://")):
            s = "http://" + s
        return s

    if isinstance(config_data, dict):
        cfg_url = _norm(str(config_data.get("agent", {}).get("vllm_base_url", "")))
        if cfg_url:
            candidates.append(cfg_url)

    try:
        from .env_store import stored_or_env

        stored_url = _norm(stored_or_env("vllm_base_url"))
        if stored_url and stored_url not in candidates:
            candidates.append(stored_url)
    except Exception as exc:
        _log.warning("Could not read stored vLLM URL (%s); using environment fallback.", type(exc).__name__)

    for env_key in ("VLLM_BASE_URL", "OPENAI_BASE_URL"):
        env_url = _norm(config.get_env(env_key, "") or "")
        if env_url and env_url not in candidates:
            candidates.append(env_url)

    for default_url in ("http://127.0.0.1:8099", "http://127.0.0.1:8001", "http://127.0.0.1:8000"):
        if default_url not in candidates:
            candidates.append(default_url)
    return candidates


def vllm_api_key(config_data: Optional[Dict[str, Any]] = None) -> str:
    """Return optional Bearer API key for vLLM (`agent.vllm_api_key` or `VLLM_API_KEY`)."""
    if isinstance(config_data, dict):
        k = str(config_data.get("agent", {}).get("vllm_api_key", "") or "").strip()
        if k:
            return k
    try:
        from .env_store import stored_or_env

        stored = stored_or_env("vllm_api_key")
        if stored:
            return stored
    except Exception as exc:
        _log.warning("Could not read stored vLLM API key (%s); using environment fallback.", type(exc).__name__)
    return (config.get_env("VLLM_API_KEY", "") or "").strip()


def local_backend_preference(config_data: Optional[Dict[str, Any]] = None) -> str:
    """Return preferred local inference backend: 'auto' (vLLM -> Ollama), 'vllm', or 'ollama'."""
    val = ""
    if isinstance(config_data, dict):
        val = str(config_data.get("agent", {}).get("local_backend", "") or "").strip().lower()
    if val in ("vllm", "ollama", "auto"):
        return val
    return "auto"

def supervised_permissions_template() -> Dict[str, Any]:
    """RBAC defaults for fresh installs, corrupt-config recovery, and tracked settings.json (AC-003, AC-014)."""
    return {
        "approve_all_system_permissions": False,
        "tool_execution_policy": "request-review",
        "terminal_sandbox": True,
        "non_workspace_file_access": "ask",
        "internet_access_policy": "ask",
        "artifact_review_mode": "request-review",
        "capabilities": {
            "bash_execution": True,
            "filesystem_read_write": True,
            "process_management": True,
            "desktop_automation": True,
            "package_management": True,
            "network_requests": True,
        },
        "command_allowlist": [],
        "command_denylist": [],
    }


DEFAULT_SETTINGS: Dict[str, Any] = {
    "app_name": "Tchiko Assistant",
    "version": "2.0.0",
    "permissions": supervised_permissions_template(),
    "agent": {
        "model": "gemini-2.5-pro",
        "workspace_dir": str(Path.home()),
        "system_instructions": (
            "You are Tchiko, a friendly, powerful floating ghost AI assistant "
            "living on the user's Ubuntu Linux desktop. Powered by the Google "
            "Antigravity SDK, you can inspect and control the Linux system, "
            "run shell commands, manage files, launch applications, and assist "
            "with coding and daily tasks whenever permissions are enabled in "
            "the Tchiko Settings window."
        ),
        "use_antigravity_sdk": True,
        "use_agy_cli_fallback": True,
        "thinking_level": "low",
        "live_thinking_level": "low",
        "agy_model": "",
        "warm_session": True,
        "local_backend": "auto",
        "vllm_base_url": "http://127.0.0.1:8001",
        "vllm_api_key": "",
        "vllm_model": "",
    },
    "ghost_widget": {
        "size": 140,
        "opacity": 0.96,
        "always_on_top": True,
        "stick_all_workspaces": True,
        "theme": "phantom_cyan",
        "animation_speed": 1.0,
        "show_speech_bubble": True,
        "show_permission_badge": True,
        "auto_hide_edge": True,
        "auto_hide_delay": 15,
        "position_x": 1120,
        "position_y": 140,
    },
    "ui": {
        "theme_mode": "dark",
        "notifications_enabled": True,
        "keep_awake": False,
    },
    "learning": {
        "auto_learn_experiences": True,
        "auto_promote_verified": True,
        "ask_before_ambiguous": True,
        "max_loop_steps": 14,
        "auto_rollback_on_failure": False,
        "brain_auto_consolidate": True,
        "brain_consolidate_interval_min": 15,
        "brain_inject_adaptation": True,
        "brain_max_prompt_items": 6,
    },
    "live_mode": {
        "enabled": False,
        "early_start": True,
        "silent_actions": True,
        "direct_execute": True,
        "vision_fps": 4,
        "telemetry": True,
        "command_path": "current",
    },
    "voice": {
        "enabled": False,
        "backend": "auto",
        "model": "ibm-granite/granite-speech-5.0-470m-turboctc",
        "stt_model": "ibm-granite/granite-speech-5.0-470m-turboctc",
        "stt_runtime": "transcriptions",
        "stt_base_url": "http://127.0.0.1:8002",
        "speaches_url": "",
        "sherpa_model_dir": "",
        "vllm_stt_model": "ibm-granite/granite-speech-5.0-470m-turboctc",
        "tts_model": "FunAudioLLM/Fun-CosyVoice3-0.5B-2512",
        "ack_tts_model": "hexgrad/Kokoro-82M",
        "tts_base_url": "http://127.0.0.1:8003",
        "clone_sample_wav": "config/voice_sample.wav",
        "vllm_tts_base_url": "http://127.0.0.1:8003",
        "vad": "silero",
        "voice": "female-american-english",
        "wake_word_only": False,
        "barge_in": True,
        "speak_acknowledgements": False,
        "speak_progress": False,
        "speak_completions": False,
        "vad_sensitivity": 1.0,
        "silence_cutoff_ms": 350,
        "turn_combine_ms": 250,
        "incomplete_wait_ms": 850,
        "stream_tts": True,
        "llm_acks": False,
        "prefer_tchiko_response_tag": True,
        "speech_path": "local",
        "gemini_live_duplex_model": "",
        "gemini_live_model": "",
        "gemini_tts_model": "",
    },
    "desktop_control": {
        "enabled": True,
        "vision_model": "LiquidAI/LFM2.5-VL-3B",
        "vlm_drafter": "LFM2.5-VL-DSpark",
        "vlm_fallback": "Qwen/Qwen2.5-VL-7B-Instruct",
        "verifier_model": "HuggingFaceTB/SmolVLM2-256M-Video-Instruct",
        "vlm_base_url": "http://127.0.0.1:8004",
        "use_single_model": False,
        "single_model": "LiquidAI/LFM3-Omni-2B",
        "use_playwright": False,
        "vllm_vision_model": "LiquidAI/LFM2.5-VL-3B",
        "max_steps": 10,
        "backend": "auto",
        "mcp_server_url": "",
        "use_atspi_invoke": False,
        "show_virtual_cursor": False,
        "virtual_cursor_color": "#ff2d3d",
    },
    "remote": {
        "cloudflare_tunnel": {
            "enabled": False,
            "mode": "quick",
            "tunnel_token": "",
            "public_url": "",
            "protocol": "auto",
        },
    },
}


class ConfigManager:
    """Thread-safe configuration and Antigravity permission manager."""

    def __init__(self, config_path: Optional[Path] = None) -> None:
        self.config_path = CONFIG_PATH if config_path is None else config_path
        self._lock = threading.RLock()
        self.data: Dict[str, Any] = copy.deepcopy(DEFAULT_SETTINGS)
        self._listeners: List[Callable[[Dict[str, Any]], None]] = []
        self._last_save_mtime: float = 0.0
        self._secrets_readable = False
        self._secrets_captured = True
        self._urls_stored = True
        self._loaded_urls: Dict[str, str] = {}
        self._loaded_secrets: Dict[str, str] = {}
        self._cleared_secrets: Set[str] = set()
        from .env_store import bind_store_dir, get_store

        bind_store_dir(self.config_path.parent)
        self.env_store = get_store(self.config_path.parent)
        self.load()
        self._sanitize_legacy_secrets()
        self._note_config_mtime()

    def load(self) -> Dict[str, Any]:
        """Load configuration from disk, merging missing keys with defaults and migrating versions."""
        with self._lock:
            try:
                self.config_path.parent.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                _log.warning(
                    "Configuration directory is unavailable (%s).",
                    type(exc).__name__,
                )
            try:
                self.env_store.ensure_ready()
            except Exception as exc:
                _log.warning("Environment store is unavailable (%s).", type(exc).__name__)
            settings_state = self._settings_file_state()
            if settings_state == "present":
                try:
                    loaded = json.loads(self.config_path.read_text(encoding="utf-8"))
                    if not isinstance(loaded, dict):
                        raise ValueError("settings.json root must be a JSON object")
                    self._deep_merge(self.data, loaded)
                    self.migrate_config()
                    self._sync_env_store()
                except Exception as exc:
                    # Never silently fall back to permissive defaults on a corrupted/truncated config!
                    _log.warning(
                        "Failed to parse %s (%s); falling back to safe supervised defaults.",
                        self.config_path,
                        exc,
                    )
                    self.data = copy.deepcopy(DEFAULT_SETTINGS)
                    self.data["permissions"] = supervised_permissions_template()
            elif settings_state == "missing":
                self._remember_loaded_values()
                try:
                    self.save(notify=False)
                except OSError as exc:
                    _log.warning("Initial settings save failed (%s).", type(exc).__name__)
            else:
                # An inaccessible settings file is not a missing file. Do not rewrite it.
                _log.warning("Cannot read %s; leaving the file unchanged.", self.config_path)
            self._sync_env_store()
            self._remember_loaded_values()
            return self.data

    def _remember_loaded_values(self) -> None:
        """Record URL and secret values present after load for a later recovery save."""
        from .env_store import ENV_FIELDS, KIND_URL, SECRET_KINDS, _clean_secret, _nested_get

        loaded_urls: Dict[str, str] = {}
        loaded_secrets: Dict[str, str] = {}
        for field in ENV_FIELDS:
            if not field.config_path:
                continue
            current = _nested_get(self.data, field.config_path)
            if field.name == "vllm_tts_base_url" and not current:
                voice = self.data.get("voice") if isinstance(self.data.get("voice"), dict) else {}
                current = str((voice or {}).get("vllm_tts_url") or "").strip()
            if field.kind == KIND_URL:
                loaded_urls[field.name] = current
            elif field.kind in SECRET_KINDS:
                loaded_secrets[field.name] = _clean_secret(current)
        self._loaded_urls = loaded_urls
        self._loaded_secrets = loaded_secrets

    def _settings_file_state(self) -> str:
        """Return present, missing, or unreadable. Permission errors are not absence."""
        from .env_store import _path_state

        return _path_state(self.config_path)

    def _preserve_unimported_disk_secrets(self, disk_payload: Dict[str, Any]) -> None:
        """Keep a legacy plaintext secret on disk when the store does not hold it yet."""
        if self._settings_file_state() != "present" or not isinstance(disk_payload, dict):
            return
        try:
            loaded = json.loads(self.config_path.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(loaded, dict):
            return
        from .env_store import ENV_FIELDS, SECRET_KINDS, _clean_secret, _nested_get, _nested_set

        for field in ENV_FIELDS:
            if field.kind not in SECRET_KINDS or not field.config_path:
                continue
            disk_value = _clean_secret(_nested_get(loaded, field.config_path))
            memory_value = _clean_secret(_nested_get(self.data, field.config_path))
            if field.name in self._cleared_secrets or not memory_value:
                # An explicit clear must not put the previous settings secret back.
                continue
            if disk_value and not self.env_store.get(field.name):
                _nested_set(disk_payload, field.config_path, disk_value)

    def _sanitize_legacy_secrets(self) -> None:
        """Rewrite settings.json after legacy secrets have been copied into the store."""
        if self._settings_file_state() != "present":
            return
        try:
            loaded = json.loads(self.config_path.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(loaded, dict):
            return
        if self.env_store.disk_has_plaintext_secrets(loaded):
            try:
                self.save(notify=False)
            except OSError as exc:
                _log.warning("Could not strip legacy secrets yet (%s).", type(exc).__name__)

    def _sync_env_store(self) -> None:
        """Import legacy settings values, then overlay the encrypted store into memory."""
        try:
            self.env_store.import_legacy(self.data)
            self.env_store.overlay_config(self.data)
        except Exception as exc:
            _log.warning("Environment store sync failed (%s).", type(exc).__name__)
        self._secrets_readable = self.env_store.can_read()

    def _note_config_mtime(self) -> None:
        try:
            self._last_save_mtime = float(self.config_path.stat().st_mtime)
        except OSError:
            self._last_save_mtime = 0.0

    def merge_disk_if_externally_modified(self) -> bool:
        """Merge newer on-disk settings into memory (e.g. Tchiko RC) before a local save."""
        with self._lock:
            try:
                mtime = float(self.config_path.stat().st_mtime)
            except OSError:
                return False
            if mtime <= self._last_save_mtime + 1e-3:
                return False
            if self._settings_file_state() != "present":
                return False
            try:
                loaded = json.loads(self.config_path.read_text(encoding="utf-8"))
            except Exception:
                return False
            if not isinstance(loaded, dict):
                return False
            self._deep_merge(self.data, loaded)
            self._sync_env_store()
            self._remember_loaded_values()
            self._note_config_mtime()
            return True

    def migrate_config(self) -> bool:
        """Upgrade older config schemas to CURRENT_CONFIG_VERSION. Returns True if modified."""
        changed = False
        ver = str(self.data.get("version") or "1.0.0")
        if ver != CURRENT_CONFIG_VERSION:
            self.data["version"] = CURRENT_CONFIG_VERSION
            changed = True
        # Ensure newly added nested keys exist
        for section in ("permissions", "agent", "ghost_widget", "ui", "learning", "live_mode", "voice", "desktop_control", "remote"):
            if not isinstance(self.data.get(section), dict):
                self.data[section] = copy.deepcopy(DEFAULT_SETTINGS[section])
                changed = True
        remote = self.data.get("remote")
        if isinstance(remote, dict) and not isinstance(remote.get("cloudflare_tunnel"), dict):
            remote["cloudflare_tunnel"] = copy.deepcopy(DEFAULT_SETTINGS["remote"]["cloudflare_tunnel"])
            changed = True
        voice = self.data.get("voice")
        if isinstance(voice, dict):
            backend = str(voice.get("backend") or "auto").strip().lower()
            model = str(voice.get("model") or "").strip()
            if backend != "ollama" and model in ("lfm3-audio:2b", "lfm3-omni:2b", ""):
                voice["model"] = DEFAULT_SETTINGS["voice"]["model"]
                voice.setdefault("stt_model", DEFAULT_SETTINGS["voice"]["stt_model"])
                changed = True
        desktop = self.data.get("desktop_control")
        if isinstance(desktop, dict):
            vmodel = str(desktop.get("vision_model") or "").strip()
            if vmodel in ("lfm3-vl:2b", "lfm3-omni:2b", ""):
                desktop["vision_model"] = DEFAULT_SETTINGS["desktop_control"]["vision_model"]
                changed = True
        return changed

    def validate_config(self) -> List[str]:
        """Validate settings schema and return a list of human-readable error strings (empty = valid)."""
        errors: List[str] = []
        if not isinstance(self.data, dict):
            return ["Root configuration must be a JSON object."]

        perms = self.data.get("permissions")
        if not isinstance(perms, dict):
            errors.append("Missing or invalid 'permissions' object.")
        else:
            pol = perms.get("tool_execution_policy")
            if pol not in VALID_TOOL_POLICIES:
                errors.append(f"permissions.tool_execution_policy must be one of {VALID_TOOL_POLICIES}, got {pol!r}.")
            for k in ("non_workspace_file_access", "internet_access_policy"):
                v = perms.get(k)
                if v not in VALID_ACCESS_POLICIES:
                    errors.append(f"permissions.{k} must be one of {VALID_ACCESS_POLICIES}, got {v!r}.")
            for k in ("command_allowlist", "command_denylist"):
                if not isinstance(perms.get(k, []), list):
                    errors.append(f"permissions.{k} must be a list of strings.")

        ghost = self.data.get("ghost_widget")
        if isinstance(ghost, dict):
            size = ghost.get("size", 140)
            if not isinstance(size, (int, float)) or not (48 <= size <= 400):
                errors.append(f"ghost_widget.size must be between 48 and 400, got {size!r}.")
            opacity = ghost.get("opacity", 0.96)
            if not isinstance(opacity, (int, float)) or not (0.2 <= opacity <= 1.0):
                errors.append(f"ghost_widget.opacity must be between 0.2 and 1.0, got {opacity!r}.")
            speed = ghost.get("animation_speed", 1.0)
            if not isinstance(speed, (int, float)) or not (0.1 <= speed <= 5.0):
                errors.append(f"ghost_widget.animation_speed must be between 0.1 and 5.0, got {speed!r}.")
            auto_hide_delay = ghost.get("auto_hide_delay", 15)
            if not isinstance(auto_hide_delay, (int, float)) or isinstance(auto_hide_delay, bool) or not (3 <= auto_hide_delay <= 300):
                errors.append(f"ghost_widget.auto_hide_delay must be between 3 and 300, got {auto_hide_delay!r}.")

        learning = self.data.get("learning")
        if isinstance(learning, dict):
            steps = learning.get("max_loop_steps", 14)
            if not isinstance(steps, int) or not (1 <= steps <= 50):
                errors.append(f"learning.max_loop_steps must be an int between 1 and 50, got {steps!r}.")

        remote = self.data.get("remote")
        if isinstance(remote, dict):
            cf = remote.get("cloudflare_tunnel")
            if cf is not None and not isinstance(cf, dict):
                errors.append("remote.cloudflare_tunnel must be a JSON object.")
            elif isinstance(cf, dict):
                mode = cf.get("mode", "quick")
                if mode not in ("quick", "named"):
                    errors.append(f"remote.cloudflare_tunnel.mode must be 'quick' or 'named', got {mode!r}.")
                proto = cf.get("protocol", "auto")
                if proto not in ("auto", "http2", "quic"):
                    errors.append(f"remote.cloudflare_tunnel.protocol must be 'auto', 'http2', or 'quic', got {proto!r}.")
                pub = str(cf.get("public_url") or "").strip()
                if pub and not (pub.startswith("https://") or pub.startswith("http://")):
                    errors.append(f"remote.cloudflare_tunnel.public_url must start with https:// or http://, got {pub!r}.")

        return errors

    def save(self, notify: bool = True) -> None:
        """Persist configuration to `config/settings.json` and `antigravity.yaml`."""
        with self._lock:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            if not self._secrets_readable:
                # A failed startup read left store values unread. Restore those,
                # and leave a pending edit, including an explicit secret clear.
                try:
                    self.env_store.import_legacy(self.data)
                    self.env_store.fill_empty_config(
                        self.data,
                        self._loaded_urls,
                        self._loaded_secrets,
                        self._cleared_secrets,
                    )
                except Exception as exc:
                    _log.warning("Environment store recovery failed (%s).", type(exc).__name__)
                self._secrets_readable = self.env_store.can_read()
            # Atomic replace with PID + thread ID so concurrent saves never collide on the same tmp file.
            tmp_path = self.config_path.with_name(
                f".{self.config_path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
            )
            disk_payload = copy.deepcopy(self.data)
            captured = True
            urls_stored = True
            try:
                self.env_store.capture_config(disk_payload)
            except Exception as exc:
                captured = False
                _log.warning("Environment store capture failed (%s).", type(exc).__name__)
                try:
                    # Secrets stay out of this retry. A URL edit still needs the store,
                    # or the next load would overlay the previous stored URL.
                    self.env_store.capture_config(disk_payload, include_secrets=False)
                except Exception as url_exc:
                    urls_stored = False
                    _log.warning("Environment URL capture failed (%s).", type(url_exc).__name__)
                    self._keep_stored_urls_on_disk(disk_payload)
            # Never write a newly entered token or API key to settings.json.
            self.env_store.strip_secrets(disk_payload)
            if not captured:
                # A legacy secret that never reached the store is still the only copy.
                self._preserve_unimported_disk_secrets(disk_payload)
            tmp_path.write_text(
                json.dumps(disk_payload, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            os.replace(tmp_path, self.config_path)
            if captured:
                self.env_store.overlay_config(self.data)
                self._secrets_readable = self.env_store.can_read()
                self._remember_loaded_values()
                self._cleared_secrets.clear()
            else:
                # A clear that did not reach the store must not delete the secret on a later save.
                for name in list(self._cleared_secrets):
                    stored = self.stored_text(name)
                    if stored:
                        self._cleared_secrets.discard(name)
            self._note_config_mtime()
            try:
                from .noca_live import invalidate_noca_settings_cache

                invalidate_noca_settings_cache()
            except Exception:
                pass
            self._sync_antigravity_yaml()
            listeners = list(self._listeners) if notify else []
            data_ref = self.data
        for callback in listeners:
            try:
                callback(data_ref)
            except Exception:
                pass
        self._secrets_captured = captured
        self._urls_stored = urls_stored
        if not captured:
            # Unrelated settings are already on disk. Raising here would skip
            # caller follow-up such as a tunnel start or a Live Mode change.
            _log.warning("Environment secrets could not be stored.")

    def secrets_captured(self) -> bool:
        """Return True when the last save wrote environment values to the store."""
        return self._secrets_captured

    def urls_stored(self) -> bool:
        """Return True when the last save wrote service URLs to the store."""
        return self._urls_stored

    def service_urls_survive_restart(self) -> bool:
        """Return True when each in-memory service URL is what the next load would restore."""
        from .env_store import (
            ENV_FIELDS,
            KIND_URL,
            _nested_has,
            _shipped_default_urls,
        )

        disk: Dict[str, Any] = {}
        if self._settings_file_state() == "present":
            try:
                loaded = json.loads(self.config_path.read_text(encoding="utf-8"))
            except Exception:
                loaded = None
            if isinstance(loaded, dict):
                disk = loaded
        defaults = _shipped_default_urls()
        for field in ENV_FIELDS:
            if field.kind != KIND_URL or not field.config_path:
                continue
            intended = self._catalog_url(self.data, field)
            stored = self.stored_text(field.name)
            if stored is None:
                # An unreadable store is not an empty store. The next load can
                # overlay a stored URL that differs from settings.json.
                return False
            if stored:
                kept = stored
            elif disk and (
                _nested_has(disk, field.config_path)
                or (
                    field.name == "vllm_tts_base_url"
                    and isinstance(disk.get("voice"), dict)
                    and "vllm_tts_url" in disk["voice"]
                )
            ):
                kept = self._catalog_url(disk, field)
            else:
                kept = defaults.get(field.name, "")
            if intended != kept:
                return False
        return True

    def stored_text(self, name: str) -> Optional[str]:
        """Return a stored value, or None when the encrypted store cannot be read."""
        try:
            return self.env_store.read_text(name)
        except Exception:
            return None

    @staticmethod
    def _catalog_url(data: Dict[str, Any], field: Any) -> str:
        """Return a catalog URL, including the legacy vLLM TTS alias."""
        from .env_store import _nested_get, _nested_has

        if not isinstance(data, dict) or not field.config_path:
            return ""
        value = _nested_get(data, field.config_path)
        if field.name != "vllm_tts_base_url":
            return value

        # Readers use the legacy alias only when the base key is empty or absent.
        # A present shipped default is an explicit URL, not a missing one.
        if value or _nested_has(data, field.config_path):
            return value
        voice = data.get("voice") if isinstance(data.get("voice"), dict) else {}
        return str((voice or {}).get("vllm_tts_url") or "").strip()

    @staticmethod
    def _write_catalog_url(data: Dict[str, Any], field: Any, value: str) -> None:
        """Write a catalog URL and keep the legacy vLLM TTS alias in step."""
        from .env_store import _nested_set

        _nested_set(data, field.config_path, value)
        if field.name == "vllm_tts_base_url":
            voice = data.setdefault("voice", {})
            if isinstance(voice, dict):
                voice["vllm_tts_url"] = value

    def _keep_stored_urls_on_disk(self, disk_payload: Dict[str, Any]) -> None:
        """Keep settings.json URLs aligned with the store when a URL edit was not saved."""
        from .env_store import ENV_FIELDS, KIND_URL

        previous: Dict[str, Any] = {}
        if self._settings_file_state() == "present":
            try:
                loaded = json.loads(self.config_path.read_text(encoding="utf-8"))
            except Exception:
                loaded = None
            if isinstance(loaded, dict):
                previous = loaded
        for field in ENV_FIELDS:
            if field.kind != KIND_URL or not field.config_path:
                continue
            stored = self.stored_text(field.name)
            if stored:
                self._write_catalog_url(disk_payload, field, stored)
                continue
            current = self._catalog_url(disk_payload, field)
            if stored == "" and not current:
                # The store is readable and has no row. An Environment clear already
                # deleted that row, so the previous settings URL must stay cleared.
                self._write_catalog_url(disk_payload, field, "")
                continue
            previous_value = self._catalog_url(previous, field) if previous else ""
            self._write_catalog_url(disk_payload, field, previous_value)

    def note_secret_cleared(self, name: str) -> None:
        """Remember that the caller cleared a secret before the next save."""
        self._cleared_secrets.add(name)

    def secret_is_stored(self, name: str, value: str) -> bool:
        """Return True when the encrypted store holds this exact secret."""
        from .env_store import _clean_secret

        expected = _clean_secret(value)
        if not expected:
            return False
        try:
            return self.env_store.get(name) == expected
        except Exception:
            return False

    def subscribe(self, callback: Callable[[Dict[str, Any]], None]) -> None:
        """Register a listener invoked whenever settings are updated."""
        with self._lock:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def unsubscribe(self, callback: Callable[[Dict[str, Any]], None]) -> None:
        """Remove a previously registered settings listener."""
        with self._lock:
            try:
                self._listeners.remove(callback)
            except ValueError:
                pass

    def is_all_permissions_approved(self) -> bool:
        """Return True if the user approved all Linux system permissions."""
        perms = self.data.get("permissions", {})
        return bool(perms.get("approve_all_system_permissions", False))

    def set_all_permissions(self, approved: bool) -> None:
        """Toggle master full-system permission state and sync granular policies."""
        perms = self.data.setdefault("permissions", {})
        perms["approve_all_system_permissions"] = bool(approved)
        caps = perms.setdefault("capabilities", {})
        if approved:
            perms["tool_execution_policy"] = "always-proceed"
            perms["terminal_sandbox"] = False
            perms["non_workspace_file_access"] = "allow"
            perms["internet_access_policy"] = "allow"
            perms["artifact_review_mode"] = "always-proceed"
            for key in (
                "bash_execution",
                "filesystem_read_write",
                "process_management",
                "desktop_automation",
                "package_management",
                "network_requests",
            ):
                caps[key] = True
        else:
            perms["tool_execution_policy"] = "request-review"
            perms["terminal_sandbox"] = True
        self.save(notify=True)

    def can_execute_capability(self, capability_name: str) -> bool:
        """Check whether a specific system capability is permitted."""
        perms = self.data.get("permissions", {})
        if perms.get("approve_all_system_permissions", False):
            return True
        if perms.get("tool_execution_policy") == "strict":
            return False
        caps = perms.get("capabilities", {})
        return bool(caps.get(capability_name, False))

    def requires_manual_review(self, command: str = "") -> bool:
        """Check whether tool calls require interactive user approval before running."""
        perms = self.data.get("permissions", {})
        if perms.get("approve_all_system_permissions", False):
            return False
        needs_review = perms.get("tool_execution_policy", "request-review") == "request-review"
        if needs_review and command.strip():
            tier, _ = self.classify_command(command)
            if tier == "SAFE_READONLY":
                return False
        return needs_review

    _SAFE_READONLY_BINS = frozenset({
        "ls", "pwd", "whoami", "id", "uname", "df", "du",
        "free", "ps", "uptime", "cat", "head", "tail", "wc", "grep", "rg",
        "which", "readlink", "stat", "file", "lsof",
        "dig", "nslookup", "ping",
        "echo", "printf", "printenv", "lsblk", "lscpu",
    })
    _FIND_WRITE_PREDICATES = frozenset({
        "-delete", "-exec", "-execdir", "-ok", "-okdir",
        "-fprint", "-fprint0", "-fprintf", "-fls",
    })
    _GIT_READONLY_SUBCOMMANDS = frozenset({"status", "log", "diff", "show", "rev-parse"})
    _GIT_BRANCH_MUTATING_FLAGS = frozenset({
        "-d", "-D", "--delete", "-m", "-M", "--move", "-c", "-C", "--copy",
        "-f", "--force", "-u", "--set-upstream", "--set-upstream-to",
        "--unset-upstream", "--edit-description", "-t", "--track", "--no-track",
    })
    _GIT_BRANCH_VALUE_FLAGS = frozenset({
        "--contains", "--no-contains", "--merged", "--no-merged", "--points-at",
        "--format", "--sort",
    })
    _IP_READONLY_VERBS = frozenset({"show", "list", "get", "help"})
    _JOURNALCTL_MUTATING_PREFIXES = (
        "--rotate", "--vacuum-time", "--vacuum-size", "--vacuum-files",
        "--flush", "--sync", "--relinquish-var", "--smart-relinquish-var",
        "--setup-keys", "--update-catalog",
    )
    _DATE_VALUE_FLAGS = frozenset({
        "-d", "--date", "-r", "--reference", "-f", "--file",
    })
    _HOSTNAME_MUTATING_FLAGS = frozenset({"-F", "--file", "-b", "--boot"})
    _ENV_VALUE_FLAGS = frozenset({"-u", "--unset", "-C", "--chdir"})
    _ENV_UNSAFE_ASSIGNMENTS = frozenset({"LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT", "PATH"})

    @staticmethod
    def _strip_line_continuations(command: str) -> str:
        """Remove bash backslash-newline continuations outside single quotes."""
        out: List[str] = []
        i = 0
        quote: Optional[str] = None
        while i < len(command):
            ch = command[i]
            if quote == "'":
                out.append(ch)
                if ch == "'":
                    quote = None
                i += 1
                continue
            if ch == "\\" and i + 1 < len(command) and command[i + 1] == "\n":
                i += 2
                continue
            if ch in ("'", '"'):
                quote = None if quote == ch else (ch if quote is None else quote)
            out.append(ch)
            i += 1
        return "".join(out)

    @staticmethod
    def _split_shell_segments(command: str) -> List[str]:
        """Split a command on unquoted shell separators, including `&`, `|&`, and newlines."""
        segments: List[str] = []
        buf: List[str] = []
        i = 0
        n = len(command)
        quote: Optional[str] = None

        def _flush() -> None:
            piece = "".join(buf).strip()
            if piece:
                segments.append(piece)
            buf.clear()

        while i < n:
            ch = command[i]
            if quote == "'":
                buf.append(ch)
                if ch == "'":
                    quote = None
                i += 1
                continue
            if quote == '"':
                buf.append(ch)
                if ch == "\\" and i + 1 < n:
                    buf.append(command[i + 1])
                    i += 2
                    continue
                if ch == '"':
                    quote = None
                i += 1
                continue
            if ch in ("'", '"'):
                quote = ch
                buf.append(ch)
                i += 1
                continue
            if ch == "\\" and i + 1 < n:
                buf.append(ch)
                buf.append(command[i + 1])
                i += 2
                continue
            if command.startswith("&&", i) or command.startswith("||", i) or command.startswith("|&", i):
                _flush()
                i += 2
                continue
            if ch in (";", "\n", "\r", "|"):
                _flush()
                i += 1
                continue
            if ch == "&":
                prev = next((c for c in reversed(buf) if not c.isspace()), "")
                nxt = command[i + 1] if i + 1 < n else ""
                # Keep fd redirects such as `2>&1`, `<&0`, and `&>file` inside the segment.
                if prev in (">", "<") or nxt == ">":
                    buf.append(ch)
                    i += 1
                    continue
                _flush()
                i += 1
                continue
            buf.append(ch)
            i += 1
        _flush()
        return segments

    @staticmethod
    def _shell_has_unsafe_features(command: str) -> bool:
        """Return True when substitution, process substitution, or a file redirect is present."""
        i = 0
        n = len(command)
        quote: Optional[str] = None
        while i < n:
            ch = command[i]
            if quote == "'":
                if ch == "'":
                    quote = None
                i += 1
                continue
            if ch == "\\" and quote != "'" and i + 1 < n:
                i += 2
                continue
            if quote == '"':
                if ch == '"':
                    quote = None
                    i += 1
                    continue
                if command.startswith("$(", i) or ch == "`":
                    return True
                i += 1
                continue
            if ch in ("'", '"'):
                quote = ch
                i += 1
                continue
            if command.startswith("$(", i) or ch == "`" or command.startswith("<(", i) or command.startswith(">(", i):
                return True
            if ch == "&" and command.startswith(">", i + 1):
                # `&>file` / `&>>file` write stdout and stderr to a file.
                target = ConfigManager._redirect_target(command, i + 2)
                if target != "/dev/null":
                    return True
            if ch == ">":
                j = i + 1
                if j < n and command[j] == ">":
                    j += 1
                while j < n and command[j].isspace():
                    j += 1
                if j < n and command[j] == "&":
                    k = j + 1
                    while k < n and command[k].isspace():
                        k += 1
                    # `>&1` / `2>&1` / `>&-` duplicate or close a descriptor.
                    # A word is an fd only when it is all digits or `-`.
                    if ConfigManager._redirect_word_is_fd(command, k):
                        i += 1
                        continue
                    target = ConfigManager._redirect_target(command, j + 1)
                    if target != "/dev/null":
                        return True
                else:
                    target = ConfigManager._redirect_target(command, j)
                    if target != "/dev/null":
                        return True
            i += 1
        return False

    @staticmethod
    def _redirect_target(command: str, start: int) -> str:
        """Return the unquoted redirect target starting at `start`, or empty if missing."""
        i = start
        n = len(command)
        while i < n and command[i].isspace():
            i += 1
        if i >= n:
            return ""
        quote = command[i] if command[i] in ("'", '"') else ""
        if quote:
            i += 1
            buf: List[str] = []
            while i < n and command[i] != quote:
                buf.append(command[i])
                i += 1
            return "".join(buf)
        buf = []
        while i < n and not command[i].isspace() and command[i] not in ";&|<>":
            buf.append(command[i])
            i += 1
        return "".join(buf)

    @staticmethod
    def _awk_option_loads_program(option: str) -> bool:
        name = option.split("=", 1)[0].lstrip("-")
        return name in {"f", "file", "E", "exec", "i", "include", "inc", "l", "load", "loa"} or name.startswith(
            ("include", "load", "file", "exec")
        )

    @staticmethod
    def _awk_is_readonly(args: List[str], segment: str) -> bool:
        i = 0
        saw_program = False
        while i < len(args):
            tok = args[i]
            if tok == "--":
                if i + 1 < len(args):
                    saw_program = True
                break
            if tok == "-W" or tok.startswith("-W"):
                payload = tok[2:] if tok != "-W" else (args[i + 1] if i + 1 < len(args) else "")
                if ConfigManager._awk_option_loads_program(payload):
                    return False
                if payload == "source" or payload.startswith("source="):
                    saw_program = True
                i += 1 if tok != "-W" else 2
                continue
            if tok.startswith("--"):
                if ConfigManager._awk_option_loads_program(tok):
                    return False
                name = tok.split("=", 1)[0]
                if name == "--source":
                    saw_program = True
                if name in ("--source", "--assign", "--field-separator") and "=" not in tok:
                    i += 2
                    continue
                i += 1
                continue
            if tok.startswith("-") and tok != "-":
                j = 1
                takes_next = False
                while j < len(tok):
                    ch = tok[j]
                    if ch in "filE":
                        return False
                    if ch in "Fve":
                        # The rest of the token, or the next argument, is the value.
                        if ch == "e":
                            saw_program = True
                        takes_next = j == len(tok) - 1
                        break
                    j += 1
                i += 2 if takes_next else 1
                continue
            if tok in ("<", "0<") or tok.startswith("<"):
                # Input redirection is not the awk program.
                i += 1 if tok not in ("<", "0<") else 2
                continue
            # The first non-option operand is the program when it is not loaded from a file.
            saw_program = True
            i += 1
        # A program read from stdin or a pipe is not visible to the classifier.
        if not saw_program:
            return False
        # `@name(...)` is a GNU awk indirect function call.
        return (
            "@" not in segment
            and not re.search(r"\bsystem\s*\(", segment)
            and not any(kw in segment for kw in ("getline", "|", ">"))
        )

    @staticmethod
    def _redirect_word_is_fd(command: str, start: int) -> bool:
        """Return True when the redirect word at `start` is a descriptor or `-`."""
        if start >= len(command):
            return False
        if command[start] == "-":
            end = start + 1
        elif command[start].isdigit():
            end = start
            while end < len(command) and command[end].isdigit():
                end += 1
        else:
            return False
        return end >= len(command) or command[end].isspace() or command[end] in ";&|<>"

    @staticmethod
    def _tokens_are_readonly(tokens: List[str], segment: str, depth: int = 0) -> bool:
        """Return True only when this argv is a recognized read-only diagnostic."""
        if not tokens:
            return True
        # Explicit paths are not treated as the system diagnostic of the same basename.
        if "/" in tokens[0]:
            return False
        head = os.path.basename(tokens[0])
        args = tokens[1:]

        if head == "rg":
            return not any(tok == "--pre" or tok.startswith("--pre=") for tok in args)
        if head in ConfigManager._SAFE_READONLY_BINS:
            return True
        if head == "awk":
            return ConfigManager._awk_is_readonly(args, segment)
        if head == "ss":
            return not any(
                tok in ("-K", "--kill")
                or tok.startswith("--kill=")
                or (tok.startswith("-") and not tok.startswith("--") and "K" in tok[1:])
                for tok in args
            )
        if head == "resolvectl":
            return ConfigManager._resolvectl_is_readonly(args)
        if head == "nvidia-smi":
            return ConfigManager._nvidia_smi_is_readonly(args)
        if head == "find":
            return not any(tok in ConfigManager._FIND_WRITE_PREDICATES for tok in args)
        if head == "git":
            return ConfigManager._git_is_readonly(args)
        if head == "systemctl":
            subcmd = next((t for t in args if not t.startswith("-")), "")
            return subcmd in ("status", "list-units", "is-active", "is-enabled", "show") or (
                "--failed" in args and subcmd in ("", "list-units")
            )
        if head in ("docker", "podman"):
            return len(args) >= 1 and args[0] in ("ps", "logs", "images", "inspect", "version")
        if head == "openssl":
            if len(args) < 1 or args[0] not in ("x509", "s_client", "version"):
                return False
            return not any(ConfigManager._openssl_flag_writes(tok) for tok in args[1:])
        if head == "ip":
            return ConfigManager._ip_is_readonly(args)
        if head == "date":
            return ConfigManager._date_is_readonly(args)
        if head == "hostname":
            return ConfigManager._hostname_is_readonly(args)
        if head == "journalctl":
            return ConfigManager._journalctl_is_readonly(args)
        if head == "env":
            return ConfigManager._env_is_readonly(args, depth)
        return False

    @staticmethod
    def _git_is_readonly(args: List[str]) -> bool:
        if not args:
            return False
        sub = args[0]
        if sub in ConfigManager._GIT_READONLY_SUBCOMMANDS:
            return not any(tok == "--output" or tok.startswith("--output=") for tok in args[1:])
        if sub != "branch":
            return False
        branch_args = args[1:]
        if any(ConfigManager._git_branch_flag_is_mutating(tok) for tok in branch_args):
            return False
        listing = any(tok in ("-l", "--list") or tok.startswith("--list=") for tok in branch_args)
        i = 0
        while i < len(branch_args):
            tok = branch_args[i]
            if tok == "--":
                return listing or i == len(branch_args) - 1
            if tok.startswith("-"):
                flag = tok.split("=", 1)[0]
                if flag in ConfigManager._GIT_BRANCH_VALUE_FLAGS and "=" not in tok and i + 1 < len(branch_args):
                    i += 2
                    continue
                i += 1
                continue
            # A bare name creates a branch unless this is a --list pattern.
            return listing
        return True

    @staticmethod
    def _openssl_flag_writes(tok: str) -> bool:
        name = tok.split("=", 1)[0]
        if name in ("-outform", "-noout"):
            return False
        write_flags = ("-out", "-keyout", "-sess_out", "-keylogfile", "-msgfile", "-writerand")
        return name in write_flags or any(tok.startswith(flag) and tok != flag for flag in write_flags)

    @staticmethod
    def _nvidia_smi_is_readonly(args: List[str]) -> bool:
        # `-f` writes the query to a file, so it is not read-only.
        value_flags = {
            "-i", "--id", "-l", "--loop",
            "--query-gpu", "--query-compute-apps", "--format",
        }
        bare_flags = {"-h", "--help", "--version", "-L", "--list-gpus", "-q", "--query"}
        i = 0
        while i < len(args):
            tok = args[i]
            name = tok.split("=", 1)[0]
            if tok in bare_flags or name in bare_flags and "=" not in tok:
                i += 1
                continue
            if name in value_flags or name.startswith("--query-") or name.startswith("--format"):
                if "=" in tok or name.startswith("--query-gpu=") or name.startswith("--format="):
                    i += 1
                    continue
                if i + 1 >= len(args):
                    return False
                i += 2
                continue
            if tok.startswith("--query-") or tok.startswith("--format="):
                i += 1
                continue
            return False
        return True

    @staticmethod
    def _resolvectl_is_readonly(args: List[str]) -> bool:
        value_flags = {
            "-i", "--interface", "-p", "--protocol", "-t", "--type",
            "-c", "--class", "--family",
        }
        bare_flags = {"-4", "-6", "--legend=no", "--legend=yes"}
        i = 0
        while i < len(args):
            tok = args[i]
            name = tok.split("=", 1)[0]
            if name in value_flags and "=" not in tok and not tok.startswith("--") and len(tok) > 2:
                i += 1
                continue
            if name in value_flags and "=" not in tok:
                i += 2
                continue
            if tok in bare_flags or tok.startswith("-"):
                i += 1
                continue
            return tok in ("status", "query", "statistics", "service", "openpgp", "tlsa")
        return True

    @staticmethod
    def _git_branch_flag_is_mutating(tok: str) -> bool:
        if tok in ConfigManager._GIT_BRANCH_MUTATING_FLAGS or tok.split("=", 1)[0] in ConfigManager._GIT_BRANCH_MUTATING_FLAGS:
            return True
        # Attached short options such as `-Dmain` or `-dtopic`.
        if tok.startswith("-") and not tok.startswith("--") and len(tok) > 2 and tok[1] in "dDmMcC":
            return True
        return False

    @staticmethod
    def _ip_is_readonly(args: List[str]) -> bool:
        for tok in args:
            if (
                tok in ("-b", "-batch", "--batch")
                or tok.startswith("--batch=")
                or tok.startswith("-batch")
                or (tok.startswith("-b") and not tok.startswith("-br"))
            ):
                return False
        i = 0
        while i < len(args) and args[i].startswith("-"):
            i += 1
        if i >= len(args):
            return True
        rest = args[i + 1 :]
        verb = next((t for t in rest if not t.startswith("-")), "")
        return verb in ("", *ConfigManager._IP_READONLY_VERBS)

    @staticmethod
    def _date_is_readonly(args: List[str]) -> bool:
        i = 0
        while i < len(args):
            tok = args[i]
            if tok in ("-s", "--set") or tok.startswith("--set="):
                return False
            # GNU date clusters short options, so `-us` still sets the clock.
            # `-Is` / `-Ins` are ISO output forms, where `s` is the precision after `I`.
            # `-sI...` is `--set` with an attached argument, because `s` comes first.
            if tok.startswith("-") and not tok.startswith("--") and "s" in tok[1:]:
                body = tok[1:]
                iso_at = body.find("I")
                set_at = body.find("s")
                if iso_at == -1 or set_at < iso_at:
                    return False
            if tok in ConfigManager._DATE_VALUE_FLAGS:
                i += 2
                continue
            # `--rfc-3339` takes a separate timespec; a later operand still sets the clock.
            if tok == "--rfc-3339" and i + 1 < len(args) and args[i + 1] in ("date", "seconds", "ns"):
                i += 2
                continue
            if any(tok.startswith(flag + "=") for flag in ConfigManager._DATE_VALUE_FLAGS if flag.startswith("--")):
                i += 1
                continue
            if tok.startswith("-"):
                i += 1
                continue
            if tok.startswith("+"):
                i += 1
                continue
            # POSIX `date [MMDDhhmm[[CC]YY][.ss]]` sets the clock.
            return False
        return True

    @staticmethod
    def _hostname_is_readonly(args: List[str]) -> bool:
        for tok in args:
            if tok in ConfigManager._HOSTNAME_MUTATING_FLAGS or tok.startswith("--file=") or tok.startswith("-F"):
                return False
            # Clustered short options such as `-bF/path` still read a hostname file.
            if tok.startswith("-") and not tok.startswith("--") and any(flag in tok[1:] for flag in "Fb"):
                return False
            if not tok.startswith("-"):
                return False
        return True

    @staticmethod
    def _journalctl_is_readonly(args: List[str]) -> bool:
        for tok in args:
            flag = tok.split("=", 1)[0]
            if (
                flag in ConfigManager._JOURNALCTL_MUTATING_PREFIXES
                or tok in ConfigManager._JOURNALCTL_MUTATING_PREFIXES
                or flag == "--cursor-file"
                or tok.startswith("--cursor-file=")
            ):
                return False
        return True

    @staticmethod
    def _env_is_readonly(args: List[str], depth: int) -> bool:
        if depth >= 3:
            return False
        i = 0
        while i < len(args):
            tok = args[i]
            if tok == "--":
                i += 1
                break
            clustered_split = (
                tok.startswith("-")
                and not tok.startswith("--")
                and "S" in tok[1:]
            )
            if tok in ("-S", "--split-string") or tok.startswith("--split-string=") or clustered_split:
                if tok in ("-S", "--split-string"):
                    if i + 1 >= len(args):
                        return False
                    payload = args[i + 1]
                    rest = args[i + 2 :]
                elif tok.startswith("--split-string="):
                    payload = tok.split("=", 1)[1]
                    rest = args[i + 1 :]
                else:
                    split_at = tok.index("S")
                    payload = tok[split_at + 1 :]
                    rest = args[i + 1 :]
                    if not payload:
                        if i + 1 >= len(args):
                            return False
                        payload = args[i + 1]
                        rest = args[i + 2 :]
                if rest:
                    return False
                return ConfigManager._env_payload_is_readonly(payload, depth)
            if tok in ConfigManager._ENV_VALUE_FLAGS:
                i += 2
                continue
            if tok.startswith("-"):
                i += 1
                continue
            # Any assignment can change loader, PATH, or helper behavior.
            # `$` also covers ANSI-C quoting that shlex leaves as `$NAME=...`.
            if "=" in tok or "$" in tok:
                return False
            break
        if i >= len(args):
            return True
        inner = args[i:]
        try:
            rebuilt = shlex.join(inner)
        except Exception:
            return False
        if ConfigManager._shell_has_unsafe_features(rebuilt):
            return False
        inner_segments = ConfigManager._split_shell_segments(rebuilt)
        if len(inner_segments) != 1:
            return False
        try:
            inner_tokens = shlex.split(inner_segments[0])
        except ValueError:
            return False
        return ConfigManager._tokens_are_readonly(inner_tokens, inner_segments[0], depth + 1)

    @staticmethod
    def _env_payload_is_readonly(payload: str, depth: int) -> bool:
        if depth >= 3 or not payload.strip():
            return False
        if ConfigManager._shell_has_unsafe_features(payload):
            return False
        segments = ConfigManager._split_shell_segments(payload)
        if len(segments) != 1:
            return False
        try:
            tokens = shlex.split(segments[0])
        except ValueError:
            return False
        return ConfigManager._tokens_are_readonly(tokens, segments[0], depth + 1)

    @staticmethod
    def classify_command(command: str) -> tuple[str, str]:
        """Classify a shell command into SAFE_READONLY, MUTATING_LOCAL, or PRIVILEGED_DESTRUCTIVE."""
        cmd = ConfigManager._strip_line_continuations(command).strip()
        if not cmd:
            return "SAFE_READONLY", "Empty command"

        destructive_patterns = (
            r"(?:^|[;&|\s])(?:sudo|pkexec)\b",
            r"\brm\s+-[a-zA-Z]*[rf][a-zA-Z]*\b",
            r"\bmkfs(?:\.[a-z0-9]+)?\b",
            r"\bdd\s+if=",
            r"\bchmod\s+-R\b",
            r"\bchown\b",
            r"\bkill\s+-9\b",
            r"\bpkill\b",
            r"\bsystemctl\s+(?:stop|disable|mask|reboot|poweroff)\b",
            r"\b(?:ufw|iptables|nft)\b",
            r"\b(?:curl|wget)\b[^|]*\|\s*(?:ba)?sh\b",
        )
        for pat in destructive_patterns:
            if re.search(pat, cmd, flags=re.IGNORECASE):
                return "PRIVILEGED_DESTRUCTIVE", f"Matches privileged/destructive pattern: {pat}"

        if ConfigManager._shell_has_unsafe_features(cmd):
            return "MUTATING_LOCAL", "Command uses substitution, process substitution, or file redirection"

        segments = ConfigManager._split_shell_segments(cmd)
        if not segments:
            return "MUTATING_LOCAL", "No recognizable read-only segments"

        for seg in segments:
            try:
                tokens = shlex.split(seg)
            except ValueError:
                return "MUTATING_LOCAL", "Unbalanced shell quotes"
            if not tokens:
                continue
            if not ConfigManager._tokens_are_readonly(tokens, seg):
                return "MUTATING_LOCAL", "Command performs local state or file modifications"

        return "SAFE_READONLY", "All pipeline segments are read-only diagnostics"

    @staticmethod
    def _normalize_command(command: str) -> str:
        """Collapse whitespace and strip trivial shell escape obfuscation (e.g. `r\\m`, `''`)."""
        s = re.sub(r"\\([a-zA-Z0-9_/-])", r"\1", command)
        s = re.sub(r"''|\"\"", "", s)
        s = re.sub(r"\s+", " ", s).strip()
        return s

    def is_path_allowed(self, path_str: str, write: bool = False) -> Tuple[bool, str]:
        """Prevent path traversal and enforce workspace / read-only / critical-file policies."""
        perms = self.data.get("permissions", {})
        if write and (perms.get("tool_execution_policy") == "strict" or perms.get("read_only_mode", False)):
            return False, "Read-only mode is active; file modifications are blocked."

        raw = os.path.expanduser(os.path.expandvars(path_str.strip()))
        try:
            resolved = Path(raw).resolve()
        except Exception as exc:
            return False, f"Invalid path '{path_str}': {exc}"

        # Block writes to critical credential/system files unless explicitly overridden
        if write:
            protected = ("/etc/shadow", "/etc/gshadow", "/etc/sudoers")
            resolved_str = str(resolved)
            if (
                resolved_str in protected
                or resolved_str.startswith("/etc/sudoers.d/")
                or resolved_str.startswith("/boot/")
            ):
                return False, f"Writing to protected system path '{resolved}' is blocked."

        if perms.get("approve_all_system_permissions", False):
            return True, "Allowed by full permissions"

        non_ws = perms.get("non_workspace_file_access", "allow")
        if non_ws == "deny":
            ws_raw = self.data.get("agent", {}).get("workspace_dir") or str(Path.home())
            ws = Path(os.path.expanduser(ws_raw)).resolve()
            try:
                resolved.relative_to(ws)
            except ValueError:
                return False, f"Path traversal outside workspace '{ws}' is blocked by non_workspace_file_access=deny."

        return True, "Path allowed"

    def is_command_allowed(self, command: str) -> tuple[bool, str]:
        """Validate a shell command against hardcoded safety regexes, denylist, allowlist, and capabilities."""
        perms = self.data.get("permissions", {})
        cmd_stripped = command.strip()
        cmd_norm = self._normalize_command(cmd_stripped)

        # 1. User-configured denylist (supports `re:<regex>` and normalized substring)
        denylist = perms.get("command_denylist", [])
        for denied in denylist:
            if not denied:
                continue
            rule = str(denied).strip()
            if rule.startswith("re:"):
                try:
                    if re.search(rule[3:], cmd_norm, flags=re.IGNORECASE):
                        return False, f"Command blocked by denylist regex: '{rule}'"
                except re.error:
                    pass
                continue
            norm_rule = self._normalize_command(rule)
            if rule in cmd_stripped or norm_rule in cmd_norm:
                return False, f"Command blocked by denylist rule: '{denied}'"

        # 2. Hardcoded catastrophic command guard (always enforced)
        for pat, desc in HARDCODED_DANGEROUS_PATTERNS:
            if re.search(pat, cmd_norm, flags=re.IGNORECASE):
                return False, f"Command blocked by safety policy ({desc})"

        # 3. Allowlist enforcement when not wildcard "*"
        allowlist = perms.get("command_allowlist", ["*"])
        if allowlist and "*" not in allowlist:
            segments = ConfigManager._split_shell_segments(cmd_stripped)
            for seg in segments:
                try:
                    tokens = shlex.split(seg)
                except ValueError:
                    return False, "Command blocked: unbalanced shell quotes"
                if not tokens:
                    continue
                head = os.path.basename(tokens[0])
                matched = False
                for entry in allowlist:
                    e = str(entry).strip()
                    if e.startswith("re:"):
                        try:
                            if re.search(e[3:], seg, flags=re.IGNORECASE):
                                matched = True
                                break
                        except re.error:
                            pass
                    elif head == e or seg.startswith(e + " ") or seg == e:
                        matched = True
                        break
                if not matched:
                    return False, f"Command '{head}' is not in command_allowlist"

        # 4. Read-only strict mode blocks mutating commands
        if perms.get("tool_execution_policy") == "strict" or perms.get("read_only_mode", False):
            # Classify the original text so newline/background separators are preserved.
            tier, _ = self.classify_command(cmd_stripped)
            if tier != "SAFE_READONLY":
                return False, "Read-only strict policy blocks mutating shell commands."

        if perms.get("approve_all_system_permissions", False):
            return True, "Approved via Master System Permissions"

        if not self.can_execute_capability("bash_execution"):
            return (
                False,
                "Bash execution is disabled in Tchiko Settings. Open Settings (⚙️) to approve permissions.",
            )

        return True, "Permitted by capability policy"

    def _sync_antigravity_yaml(self) -> None:
        """Write `antigravity.yaml` reflecting the current permission state."""
        perms = self.data.get("permissions", {})
        all_ok = bool(perms.get("approve_all_system_permissions", False))
        policy = perms.get("tool_execution_policy", "always-proceed" if all_ok else "request-review")
        sandbox = bool(perms.get("terminal_sandbox", not all_ok))
        file_access = perms.get("non_workspace_file_access", "allow" if all_ok else "ask")
        net_access = perms.get("internet_access_policy", "allow" if all_ok else "ask")
        caps = perms.get("capabilities", {})

        mode = "autonomous" if (all_ok or policy == "always-proceed") else "supervised"
        yaml_text = (
            f"mode: {mode}\n"
            f"permissions:\n"
            f"  approve_all_system_permissions: {str(all_ok).lower()}\n"
            f"  tool_execution_policy: {policy}\n"
            f"  sandbox_mode: {str(sandbox).lower()}\n"
            f"  non_workspace_file_access: {file_access}\n"
            f"  internet_access_policy: {net_access}\n"
            f"  tools:\n"
            f"    bash:\n"
            f"      auto_approve: {str(all_ok or (policy == 'always-proceed' and bool(caps.get('bash_execution', False)))).lower()}\n"
            f"    file_system:\n"
            f"      auto_approve: {str(all_ok or (policy == 'always-proceed' and bool(caps.get('filesystem_read_write', False)))).lower()}\n"
            f"    browser:\n"
            f"      auto_approve: {str(all_ok or (policy == 'always-proceed' and bool(caps.get('network_requests', False)))).lower()}\n"
            f"    system_control:\n"
            f"      auto_approve: {str(all_ok or (policy == 'always-proceed' and bool(caps.get('desktop_automation', False)))).lower()}\n"
        )
        try:
            target_yaml = Path(ANTIGRAVITY_YAML_PATH)
            try:
                is_patched_yaml = target_yaml.resolve() != REPO_ANTIGRAVITY_YAML_PATH.resolve()
            except OSError:
                is_patched_yaml = True
            if is_patched_yaml:
                dest_yaml = target_yaml
            else:
                try:
                    is_repo_settings = Path(self.config_path).resolve() == REPO_SETTINGS_PATH.resolve()
                except OSError:
                    is_repo_settings = False
                dest_yaml = target_yaml if is_repo_settings else Path(self.config_path).with_name("antigravity.yaml")

            dest_yaml.parent.mkdir(parents=True, exist_ok=True)
            tmp_yaml = dest_yaml.with_name(
                f".{dest_yaml.name}.{os.getpid()}.{threading.get_ident()}.tmp"
            )
            tmp_yaml.write_text(yaml_text, encoding="utf-8")
            os.replace(tmp_yaml, dest_yaml)
        except Exception:
            pass

    @staticmethod
    def _deep_merge(target: Dict[str, Any], source: Dict[str, Any]) -> None:
        for k, v in source.items():
            if isinstance(v, dict) and isinstance(target.get(k), dict):
                ConfigManager._deep_merge(target[k], v)
            else:
                target[k] = v
