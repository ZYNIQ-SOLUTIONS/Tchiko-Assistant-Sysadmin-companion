"""Local Live Mode service launcher (`tchiko/live_services.py`).

Lets Tchiko start down local Live Mode services (Ollama, STT, TTS, VLM,
verifier, and MCP desktop input) directly from the Live Monitor sidebar,
reusing the same launch rules and log directory as ``run_tchiko.sh``.

Commands are built as explicit ``argv`` lists (never ``shell=True``), only
bind to loopback hosts, and never download missing Hugging Face weights.
"""

from __future__ import annotations

import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, IO, List, Optional, Sequence, Tuple
from urllib.parse import urlparse

from .config_manager import PROJECT_ROOT, local_backend_preference, ollama_base_urls
from .desktop_mcp import DEFAULT_MCP_URL
from .live_models import (
    DEFAULT_STT_MODEL,
    DEFAULT_TTS_MODEL,
    DEFAULT_VERIFIER,
    DEFAULT_VLM_MODEL,
    LEGACY_VISION_MODELS,
    LEGACY_VOICE_MODELS,
)
from .live_monitor import RequirementStatus, STATE_DOWN, record_live_step
from .streaming_stt import stt_base_urls
from .tts_runtime import default_voice_sample_path, tts_base_urls
from .vlm_runtime import vlm_base_urls

_log = logging.getLogger("tchiko.live_services")

LOG_DIR = PROJECT_ROOT / "logs"

STARTABLE_SERVICE_KEYS: Tuple[str, ...] = (
    "ollama",
    "stt",
    "tts",
    "vlm",
    "verifier",
    "input",
)

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "0.0.0.0"})
_WEIGHT_EXTS = frozenset({".safetensors", ".bin", ".gguf", ".pt", ".onnx"})
_MIN_WEIGHT_BYTES = 10 * 1024 * 1024
_DEFAULT_PORTS: Dict[str, int] = {
    "ollama": 11434,
    "stt": 8002,
    "tts": 8003,
    "vlm": 8004,
    "verifier": 8005,
    "input": 7860,
}
_LOG_NAMES: Dict[str, str] = {
    "ollama": "ollama.log",
    "stt": "live-stt.log",
    "tts": "live-tts.log",
    "vlm": "live-vlm.log",
    "verifier": "live-verify.log",
    "input": "live-mcp.log",
}
_SERVICE_LABELS: Dict[str, str] = {
    "ollama": "Ollama",
    "stt": "Speech-to-text",
    "tts": "Voice TTS",
    "vlm": "Vision model",
    "verifier": "Verifier",
    "input": "Desktop MCP",
}


@dataclass(frozen=True)
class ServiceLaunchSpec:
    """Resolved launch plan for one local Live Mode service."""

    key: str
    label: str
    command: Tuple[str, ...] = ()
    host: str = "127.0.0.1"
    port: int = 0
    log_path: Optional[Path] = None
    env: Dict[str, str] = field(default_factory=dict)
    summary: str = ""
    can_start: bool = False
    reason: str = ""
    is_gpu: bool = False


@dataclass(frozen=True)
class ServiceLaunchResult:
    """Outcome of attempting to start a service from Tchiko."""

    key: str
    ok: bool
    state: str  # "starting" | "already_running" | "error"
    message: str
    pid: Optional[int] = None
    log_path: Optional[Path] = None


@dataclass
class _ManagedProcess:
    key: str
    proc: subprocess.Popen[bytes]
    log_path: Path
    log_file: Optional[IO[bytes]]
    host: str
    port: int
    started_at: float
    exit_code: Optional[int] = None


_PROCESS_LOCK = threading.Lock()
_PROCESSES: Dict[str, _ManagedProcess] = {}


def _voice_cfg(config_data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    return (config_data or {}).get("voice") or {}


def _desktop_cfg(config_data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    return (config_data or {}).get("desktop_control") or {}


def _voice_backend(config_data: Optional[Dict[str, Any]]) -> str:
    voice = _voice_cfg(config_data)
    backend = str(voice.get("backend") or "auto").strip().lower()
    model = str(voice.get("model") or "").strip()
    if backend in ("ollama", "legacy", "lfm3") or model in LEGACY_VOICE_MODELS:
        return "ollama"
    if backend == "vllm":
        return "vllm"
    pref = local_backend_preference(config_data)
    if pref == "ollama":
        return "ollama"
    if pref == "vllm":
        return "vllm"
    return "auto"


def _parse_loopback_host_port(url: str, default_port: int) -> Optional[Tuple[str, int]]:
    raw = (url or "").strip()
    if not raw:
        return ("127.0.0.1", default_port)
    parsed = urlparse(raw if "://" in raw else f"http://{raw}")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return ("127.0.0.1", parsed.port or default_port)
    if host not in _LOOPBACK_HOSTS:
        return None
    norm_host = "127.0.0.1" if host in ("localhost", "0.0.0.0") else host
    port = int(parsed.port or default_port)
    return (norm_host, port)


def _first_loopback(urls: Sequence[str], default_port: int) -> Optional[Tuple[str, int]]:
    if not urls:
        return ("127.0.0.1", default_port)
    for url in urls:
        parsed = _parse_loopback_host_port(url, default_port)
        if parsed is not None:
            return parsed
    return None


def _resolve_target(configured_url: str, fallback_urls: Sequence[str], default_port: int) -> Optional[Tuple[str, int]]:
    """Resolve loopback ``(host, port)``; refuse if an explicitly configured URL is remote."""
    explicit = (configured_url or "").strip()
    if explicit:
        return _parse_loopback_host_port(explicit, default_port)
    return _first_loopback(fallback_urls, default_port)


def _resolve_sample_path(config_data: Optional[Dict[str, Any]]) -> Path:
    raw = default_voice_sample_path(config_data)
    path = Path(raw)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path


def _is_hf_repo_id(model_id: str) -> bool:
    clean = (model_id or "").strip()
    return bool(clean and "/" in clean and ":" not in clean)


def _has_model_config(snap: Path) -> bool:
    cfg = snap / "config.json"
    if cfg.is_file():
        try:
            if cfg.stat().st_size > 8:
                text = cfg.read_text(encoding="utf-8", errors="ignore")
                if any(tok in text for tok in ("model_type", "architectures", "model_name")):
                    return True
        except OSError:
            pass
    for alt in ("cosyvoice3.yaml", "config.yaml", "params.json"):
        if (snap / alt).is_file():
            return True
    return False


def _snap_has_weights(snap: Path) -> bool:
    base_depth = len(snap.parts)
    try:
        for dirpath, dirnames, filenames in os.walk(snap, followlinks=True):
            cur = Path(dirpath)
            depth = len(cur.parts) - base_depth
            if depth >= 3:
                dirnames[:] = []
            for fname in filenames:
                fpath = cur / fname
                if fpath.suffix.lower() not in _WEIGHT_EXTS:
                    continue
                try:
                    if fpath.stat().st_size > _MIN_WEIGHT_BYTES:
                        return True
                except OSError:
                    continue
    except OSError:
        return False
    return False


def hf_model_cached(repo: str) -> bool:
    """True when Hugging Face weights for ``repo`` are already present on disk."""
    clean = (repo or "").strip()
    if not clean:
        return False
    slug = f"models--{clean.replace('/', '--')}"
    roots: List[Path] = []
    for env_name in ("HF_HOME", "HUGGINGFACE_HUB_CACHE"):
        val = (os.environ.get(env_name) or "").strip()
        if val:
            roots.append(Path(val))
    roots.append(Path.home() / ".cache" / "huggingface" / "hub")
    roots.append(Path.home() / ".cache" / "huggingface")
    seen: set[Path] = set()
    for root in roots:
        if root in seen or not root.is_dir():
            continue
        seen.add(root)
        for snaps_dir in (root / slug / "snapshots", root / "hub" / slug / "snapshots"):
            if not snaps_dir.is_dir():
                continue
            try:
                children = list(snaps_dir.iterdir())
            except OSError:
                continue
            for snap in children:
                if snap.is_dir() and _has_model_config(snap) and _snap_has_weights(snap):
                    return True
    return False


def _port_open(host: str, port: int, timeout: float = 0.25) -> bool:
    if port <= 0:
        return False
    sock = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect((host, port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def _offline_env(model: str) -> Dict[str, str]:
    if _is_hf_repo_id(model):
        return {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
    return {}


def _ollama_launch_spec(config_data: Optional[Dict[str, Any]], key: str = "ollama") -> ServiceLaunchSpec:
    label = _SERVICE_LABELS.get(key, "Ollama")
    target = _first_loopback(ollama_base_urls(), _DEFAULT_PORTS["ollama"])
    log_path = LOG_DIR / _LOG_NAMES["ollama"]
    if target is None:
        return ServiceLaunchSpec(
            key=key,
            label=label,
            log_path=log_path,
            can_start=False,
            reason="Remote Ollama URL cannot be started locally.",
        )
    host, port = target
    ollama_bin = shutil.which("ollama")
    if not ollama_bin:
        return ServiceLaunchSpec(
            key=key,
            label=label,
            host=host,
            port=port,
            log_path=log_path,
            can_start=False,
            reason="ollama binary is not installed.",
        )
    return ServiceLaunchSpec(
        key=key,
        label=label,
        command=(ollama_bin, "serve"),
        host=host,
        port=port,
        log_path=log_path,
        summary=f"ollama serve (:{port})",
        can_start=True,
        is_gpu=False,
    )


def _stt_launch_spec(config_data: Optional[Dict[str, Any]]) -> ServiceLaunchSpec:
    if _voice_backend(config_data) == "ollama":
        return _ollama_launch_spec(config_data, key="stt")
    voice = _voice_cfg(config_data)
    configured_url = str(voice.get("stt_base_url") or "").strip()
    target = _resolve_target(configured_url, stt_base_urls(config_data), _DEFAULT_PORTS["stt"])
    log_path = LOG_DIR / _LOG_NAMES["stt"]
    if target is None:
        return ServiceLaunchSpec(
            key="stt",
            label=_SERVICE_LABELS["stt"],
            log_path=log_path,
            can_start=False,
            reason="Remote STT URL cannot be started locally.",
        )
    host, port = target
    raw_model = str(voice.get("stt_model") or voice.get("vllm_stt_model") or voice.get("model") or "").strip()
    if not raw_model or raw_model in LEGACY_VOICE_MODELS or not _is_hf_repo_id(raw_model):
        model = DEFAULT_STT_MODEL
    else:
        model = raw_model
    granite_bin = shutil.which("granite-stt-server")
    vllm_bin = shutil.which("vllm")
    is_granite = "granite-speech" in model.lower()
    if not hf_model_cached(model):
        return ServiceLaunchSpec(
            key="stt",
            label=_SERVICE_LABELS["stt"],
            host=host,
            port=port,
            log_path=log_path,
            summary=f":{port}",
            can_start=False,
            reason=f"Weights for {model} are not cached locally.",
            is_gpu=True,
        )
    if granite_bin and is_granite:
        return ServiceLaunchSpec(
            key="stt",
            label=_SERVICE_LABELS["stt"],
            command=(granite_bin, "--model", model, "--host", host, "--port", str(port)),
            host=host,
            port=port,
            log_path=log_path,
            env=_offline_env(model),
            summary=f"granite-stt-server :{port}",
            can_start=True,
            is_gpu=True,
        )
    if vllm_bin and (not is_granite or os.environ.get("TCHIKO_ENABLE_VLLM_STT") == "1"):
        return ServiceLaunchSpec(
            key="stt",
            label=_SERVICE_LABELS["stt"],
            command=(
                vllm_bin,
                "serve",
                model,
                "--host",
                host,
                "--port",
                str(port),
                "--enable-prefix-caching",
                "--trust-remote-code",
                "--gpu-memory-utilization",
                "0.12",
            ),
            host=host,
            port=port,
            log_path=log_path,
            env=_offline_env(model),
            summary=f"vllm serve :{port}",
            can_start=True,
            is_gpu=True,
        )
    reason = (
        "granite-stt-server is not installed (GraniteSpeech5ForCTC is incompatible with vLLM)."
        if is_granite
        else "vllm is not installed."
    )
    return ServiceLaunchSpec(
        key="stt",
        label=_SERVICE_LABELS["stt"],
        host=host,
        port=port,
        log_path=log_path,
        summary=f":{port}",
        can_start=False,
        reason=reason,
        is_gpu=True,
    )


def _tts_launch_spec(config_data: Optional[Dict[str, Any]]) -> ServiceLaunchSpec:
    if _voice_backend(config_data) == "ollama":
        return _ollama_launch_spec(config_data, key="tts")
    voice = _voice_cfg(config_data)
    configured_url = str(voice.get("tts_base_url") or voice.get("vllm_tts_base_url") or voice.get("vllm_tts_url") or "").strip()
    target = _resolve_target(configured_url, tts_base_urls(config_data), _DEFAULT_PORTS["tts"])
    log_path = LOG_DIR / _LOG_NAMES["tts"]
    if target is None:
        return ServiceLaunchSpec(
            key="tts",
            label=_SERVICE_LABELS["tts"],
            log_path=log_path,
            can_start=False,
            reason="Remote TTS URL cannot be started locally.",
        )
    host, port = target
    raw_model = str(voice.get("tts_model") or DEFAULT_TTS_MODEL).strip()
    if not raw_model or raw_model in LEGACY_VOICE_MODELS or not _is_hf_repo_id(raw_model):
        model = DEFAULT_TTS_MODEL
    else:
        model = raw_model
    cosy_bin = shutil.which("cosyvoice-server")
    vllm_bin = shutil.which("vllm")
    is_cosy = "cosyvoice" in model.lower()
    if not hf_model_cached(model):
        return ServiceLaunchSpec(
            key="tts",
            label=_SERVICE_LABELS["tts"],
            host=host,
            port=port,
            log_path=log_path,
            summary=f":{port}",
            can_start=False,
            reason=f"Weights for {model} are not cached locally.",
            is_gpu=True,
        )
    if cosy_bin and is_cosy:
        cmd: List[str] = [cosy_bin, "--model", model, "--host", host, "--port", str(port)]
        sample = _resolve_sample_path(config_data)
        if sample.is_file():
            cmd.extend(["--prompt-wav", str(sample)])
        return ServiceLaunchSpec(
            key="tts",
            label=_SERVICE_LABELS["tts"],
            command=tuple(cmd),
            host=host,
            port=port,
            log_path=log_path,
            env=_offline_env(model),
            summary=f"cosyvoice-server :{port}",
            can_start=True,
            is_gpu=True,
        )
    if vllm_bin and not is_cosy:
        return ServiceLaunchSpec(
            key="tts",
            label=_SERVICE_LABELS["tts"],
            command=(
                vllm_bin,
                "serve",
                model,
                "--host",
                host,
                "--port",
                str(port),
                "--trust-remote-code",
                "--gpu-memory-utilization",
                "0.20",
            ),
            host=host,
            port=port,
            log_path=log_path,
            env=_offline_env(model),
            summary=f"vllm serve :{port}",
            can_start=True,
            is_gpu=True,
        )
    reason = (
        "cosyvoice-server is not installed (vLLM cannot load Fun-CosyVoice3)."
        if is_cosy
        else "vllm is not installed."
    )
    return ServiceLaunchSpec(
        key="tts",
        label=_SERVICE_LABELS["tts"],
        host=host,
        port=port,
        log_path=log_path,
        summary=f":{port}",
        can_start=False,
        reason=reason,
        is_gpu=True,
    )


def _vlm_launch_spec(config_data: Optional[Dict[str, Any]], *, role: str) -> ServiceLaunchSpec:
    dc = _desktop_cfg(config_data)
    if role == "verifier":
        key = "verifier"
        raw_url = str(dc.get("verifier_base_url") or "").strip()
        target = _parse_loopback_host_port(raw_url, _DEFAULT_PORTS["verifier"])
        raw_model = str(dc.get("verifier_model") or DEFAULT_VERIFIER).strip()
        model = raw_model if _is_hf_repo_id(raw_model) else DEFAULT_VERIFIER
        gpu_util = "0.10"
        extra: Tuple[str, ...] = ("--max-model-len", "2048", "--enforce-eager")
    else:
        key = "vlm"
        configured_url = str(dc.get("vlm_base_url") or "").strip()
        target = _resolve_target(configured_url, vlm_base_urls(config_data), _DEFAULT_PORTS["vlm"])
        raw_model = str(dc.get("vision_model") or DEFAULT_VLM_MODEL).strip()
        if (
            not raw_model
            or raw_model in LEGACY_VISION_MODELS
            or raw_model in ("lfm3-vl:2b", "lfm3-omni:2b")
            or not _is_hf_repo_id(raw_model)
        ):
            model = DEFAULT_VLM_MODEL
        else:
            model = raw_model
        gpu_util = "0.45"
        extra = ("--max-model-len", "2048", "--enforce-eager", "--enable-prefix-caching")
    log_path = LOG_DIR / _LOG_NAMES[key]
    label = _SERVICE_LABELS[key]
    if target is None:
        return ServiceLaunchSpec(
            key=key,
            label=label,
            log_path=log_path,
            can_start=False,
            reason=f"Remote {label} URL cannot be started locally.",
        )
    host, port = target
    vllm_bin = shutil.which("vllm")
    if not vllm_bin:
        return ServiceLaunchSpec(
            key=key,
            label=label,
            host=host,
            port=port,
            log_path=log_path,
            summary=f":{port}",
            can_start=False,
            reason="vllm is not installed.",
            is_gpu=True,
        )
    if not hf_model_cached(model):
        return ServiceLaunchSpec(
            key=key,
            label=label,
            host=host,
            port=port,
            log_path=log_path,
            summary=f":{port}",
            can_start=False,
            reason=f"Weights for {model} are not cached locally.",
            is_gpu=True,
        )
    return ServiceLaunchSpec(
        key=key,
        label=label,
        command=(
            vllm_bin,
            "serve",
            model,
            "--host",
            host,
            "--port",
            str(port),
            "--trust-remote-code",
            "--gpu-memory-utilization",
            gpu_util,
            *extra,
        ),
        host=host,
        port=port,
        log_path=log_path,
        env=_offline_env(model),
        summary=f"vllm serve :{port}",
        can_start=True,
        is_gpu=True,
    )


def _mcp_launch_spec(config_data: Optional[Dict[str, Any]]) -> ServiceLaunchSpec:
    dc = _desktop_cfg(config_data)
    mode = str(dc.get("backend") or "auto").strip().lower() or "auto"
    log_path = LOG_DIR / _LOG_NAMES["input"]
    if mode not in ("mcp", "screenenv"):
        return ServiceLaunchSpec(
            key="input",
            label=_SERVICE_LABELS["input"],
            log_path=log_path,
            can_start=False,
            reason=f"Desktop input backend '{mode}' is not a startable daemon.",
        )
    mcp_url = str(dc.get("mcp_server_url") or DEFAULT_MCP_URL).strip()
    target = _parse_loopback_host_port(mcp_url, _DEFAULT_PORTS["input"])
    if target is None:
        return ServiceLaunchSpec(
            key="input",
            label=_SERVICE_LABELS["input"],
            log_path=log_path,
            can_start=False,
            reason="Remote MCP server URL cannot be started locally.",
        )
    host, port = target
    return ServiceLaunchSpec(
        key="input",
        label=_SERVICE_LABELS["input"],
        command=(sys.executable, "-m", "tchiko.desktop_mcp", "--host", host, "--port", str(port)),
        host=host,
        port=port,
        log_path=log_path,
        summary=f"desktop_mcp :{port}",
        can_start=True,
        is_gpu=False,
    )


def resolve_service_launch_spec(key: str, config_data: Optional[Dict[str, Any]] = None) -> ServiceLaunchSpec:
    """Return the launch spec (or reason it cannot be started) for ``key``."""
    norm = (key or "").strip().lower()
    if norm == "ollama":
        return _ollama_launch_spec(config_data, key="ollama")
    if norm == "stt":
        return _stt_launch_spec(config_data)
    if norm == "tts":
        return _tts_launch_spec(config_data)
    if norm == "vlm":
        return _vlm_launch_spec(config_data, role="vlm")
    if norm == "verifier":
        return _vlm_launch_spec(config_data, role="verifier")
    if norm == "input":
        return _mcp_launch_spec(config_data)
    return ServiceLaunchSpec(
        key=norm,
        label=norm or "Service",
        can_start=False,
        reason="Not a locally startable background service.",
    )


def can_start_service(key: str, config_data: Optional[Dict[str, Any]] = None) -> bool:
    """True if ``key`` maps to a local daemon Tchiko can attempt to launch."""
    norm = (key or "").strip().lower()
    if norm not in STARTABLE_SERVICE_KEYS:
        return False
    if norm == "input":
        mode = str(_desktop_cfg(config_data).get("backend") or "auto").strip().lower()
        return mode in ("mcp", "screenenv")
    return True


def _close_log_file(entry: _ManagedProcess) -> None:
    lf = entry.log_file
    entry.log_file = None
    if lf is not None:
        try:
            lf.close()
        except OSError:
            pass


def _refresh_process_locked(key: str) -> Optional[_ManagedProcess]:
    entry = _PROCESSES.get(key)
    if entry is None:
        return None
    rc = entry.proc.poll()
    if rc is not None and entry.exit_code is None:
        entry.exit_code = int(rc)
        _close_log_file(entry)
    return entry


def get_managed_service_state(key: str) -> Tuple[str, str]:
    """Return ``(state, detail)`` for a process started by this Tchiko session.

    ``state`` is one of ``""`` (none), ``"starting"``, or ``"failed"``.
    """
    with _PROCESS_LOCK:
        entry = _refresh_process_locked(key)
        if entry is None:
            return "", ""
        if entry.exit_code is None:
            if entry.port and _port_open(entry.host, entry.port, timeout=0.05):
                return "", ""
            return "starting", f"Starting (pid {entry.proc.pid})"
        if entry.exit_code == 0:
            return "", ""
        return "failed", f"Exited ({entry.exit_code}) — see logs/{entry.log_path.name}"


def start_service(key: str, config_data: Optional[Dict[str, Any]] = None) -> ServiceLaunchResult:
    """Launch one local Live Mode service in the background with output logged."""
    spec = resolve_service_launch_spec(key, config_data)
    if not spec.can_start or not spec.command:
        msg = spec.reason or f"{spec.label} cannot be started from Tchiko."
        record_live_step("SERVICE", f"Cannot start {spec.label}: {msg}")
        return ServiceLaunchResult(
            key=spec.key,
            ok=False,
            state="error",
            message=msg,
            log_path=spec.log_path,
        )

    with _PROCESS_LOCK:
        existing = _refresh_process_locked(spec.key)
        if existing is not None and existing.exit_code is None:
            return ServiceLaunchResult(
                key=spec.key,
                ok=True,
                state="already_running",
                message=f"{spec.label} is already starting (pid {existing.proc.pid}).",
                pid=existing.proc.pid,
                log_path=existing.log_path,
            )

        log_path = spec.log_path or (LOG_DIR / f"{spec.key}.log")
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_file = open(log_path, "ab")
        except OSError as exc:
            msg = f"Cannot open log {log_path}: {exc}"
            record_live_step("SERVICE", f"Failed to start {spec.label}: {msg}")
            return ServiceLaunchResult(key=spec.key, ok=False, state="error", message=msg, log_path=log_path)

        env = os.environ.copy()
        env.update(spec.env)
        try:
            proc = subprocess.Popen(
                list(spec.command),
                stdout=log_file,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                env=env,
                cwd=str(PROJECT_ROOT),
                start_new_session=True,
                close_fds=True,
            )
        except OSError as exc:
            try:
                log_file.close()
            except OSError:
                pass
            msg = f"Launch failed: {exc}"
            record_live_step("SERVICE", f"Failed to start {spec.label}: {msg}")
            return ServiceLaunchResult(key=spec.key, ok=False, state="error", message=msg, log_path=log_path)

        _PROCESSES[spec.key] = _ManagedProcess(
            key=spec.key,
            proc=proc,
            log_path=log_path,
            log_file=log_file,
            host=spec.host,
            port=spec.port,
            started_at=time.monotonic(),
        )

    record_live_step("SERVICE", f"Starting {spec.label} ({spec.summary}, pid {proc.pid}) -> logs/{log_path.name}")
    _log.info("Started %s pid=%s cmd=%s log=%s", spec.key, proc.pid, spec.command, log_path)
    return ServiceLaunchResult(
        key=spec.key,
        ok=True,
        state="starting",
        message=f"Starting {spec.label} (pid {proc.pid})…",
        pid=proc.pid,
        log_path=log_path,
    )


def _wait_for_port_or_exit(
    host: str,
    port: int,
    pid_proc: subprocess.Popen[bytes],
    *,
    timeout_sec: float = 45.0,
    stop_event: Optional[threading.Event] = None,
) -> None:
    """Wait until ``port`` opens, the process exits, or ``timeout_sec`` elapses."""
    deadline = time.monotonic() + max(0.0, timeout_sec)
    while time.monotonic() < deadline:
        if stop_event is not None and stop_event.is_set():
            return
        if pid_proc.poll() is not None:
            return
        if port > 0 and _port_open(host, port, timeout=0.2):
            return
        if stop_event is not None:
            if stop_event.wait(0.5):
                return
        else:
            threading.Event().wait(0.5)


def start_all_down_services(
    statuses: Sequence[RequirementStatus],
    config_data: Optional[Dict[str, Any]] = None,
    *,
    stagger_timeout_sec: float = 45.0,
    stop_event: Optional[threading.Event] = None,
) -> List[ServiceLaunchResult]:
    """Start every down, locally startable service sequentially (staggering GPU launches)."""
    results: List[ServiceLaunchResult] = []
    seen_commands: set[Tuple[str, ...]] = set()
    prev_gpu: Optional[_ManagedProcess] = None
    for status in statuses:
        if status.state != STATE_DOWN:
            continue
        if not can_start_service(status.key, config_data):
            continue
        spec = resolve_service_launch_spec(status.key, config_data)
        if spec.command and spec.command in seen_commands:
            continue
        if spec.is_gpu and prev_gpu is not None and prev_gpu.exit_code is None:
            _wait_for_port_or_exit(
                prev_gpu.host,
                prev_gpu.port,
                prev_gpu.proc,
                timeout_sec=stagger_timeout_sec,
                stop_event=stop_event,
            )
        res = start_service(status.key, config_data)
        results.append(res)
        if res.ok and spec.command:
            seen_commands.add(spec.command)
            if spec.is_gpu:
                with _PROCESS_LOCK:
                    prev_gpu = _PROCESSES.get(spec.key)
    return results


def reset_managed_services() -> None:
    """Clear tracked process metadata and close any open log handles (for tests)."""
    with _PROCESS_LOCK:
        for entry in _PROCESSES.values():
            _close_log_file(entry)
        _PROCESSES.clear()
