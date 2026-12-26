"""Optional NVIDIA NOCA path for unmatched Live Mode commands.

NOCA (NVIDIA Open Computer Agent) is a computer-use CLI and sandboxed agent.
It does not provide speech-to-text, text-to-speech, or a Live Mode voice loop.

This module talks only to documented ``noca`` commands. The path stays off
unless Settings ``live_mode.command_path`` is ``noca`` or ``TCHIKO_LIVE_NOCA``
is truthy. When it is off, or when NOCA cannot run a task, callers keep the
existing Antigravity / engine path.

Environment:

- ``TCHIKO_LIVE_NOCA`` — enable the experiment (``1``, ``true``, ``yes``, ``on``)
- ``TCHIKO_NOCA_BIN`` — optional path to the ``noca`` executable
- ``TCHIKO_NOCA_SANDBOX`` — linked sandbox name required by ``noca task start``
- ``TCHIKO_NOCA_TASK_TIMEOUT`` — seconds to wait for a started task (default 120)
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import signal
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence

import config

_log = logging.getLogger("tchiko.noca_live")

_TRUTHY = {"1", "true", "yes", "on"}
_TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_DOCUMENTED_COMMANDS = (
    "noca version",
    "noca gateway start",
    "noca gateway status",
    "noca sandbox list",
    "noca task start <sandbox> --task-id <id> --query <text>",
    "noca task status <sandbox> --task-id <id>",
    "noca task result <sandbox> --task-id <id>",
    "noca task events <sandbox> --task-id <id>",
    "noca task stop <sandbox> --task-id <id>",
)
_TERMINAL_STATES = {"completed", "succeeded", "failed", "stopped"}
_APPROVAL_STATES = {"awaiting_feedback", "awaiting_input", "waiting", "requires_action"}
_OCCUPIED_STATES = {"paused", "interrupted"}
_PROBE_READY_TTL_SEC = 60.0
_PROBE_MISSING_TTL_SEC = 15.0
_SETTINGS_TTL_SEC = 2.0
_settings_cache: Dict[str, Any] = {"path": "", "mtime": -1.0, "expires": 0.0, "value": "current"}
_probe_cache: Dict[str, Any] = {"key": None, "expires": 0.0, "value": None}


def invalidate_noca_settings_cache() -> None:
    """Clear cached NOCA settings command_path without wiping runtime probe cache."""
    _settings_cache["path"] = ""
    _settings_cache["mtime"] = -1.0
    _settings_cache["expires"] = 0.0


def invalidate_noca_probe_cache() -> None:
    """Clear cached NOCA runtime probe and settings command_path."""
    invalidate_noca_settings_cache()
    _probe_cache["key"] = None
    _probe_cache["expires"] = 0.0
    _probe_cache["value"] = None


def _env_flag(name: str) -> bool:
    return (config.get_env(name, "") or "").strip().lower() in _TRUTHY


def _settings_command_path() -> str:
    """Return ``live_mode.command_path`` from settings (TTL + mtime cached), or ``current``."""
    try:
        from .config_manager import CONFIG_PATH

        path_str = str(CONFIG_PATH)
        now = time.monotonic()
        if _settings_cache["path"] == path_str and now < float(_settings_cache.get("expires", 0.0)):
            return str(_settings_cache["value"])
        st = CONFIG_PATH.stat()
        mtime = float(st.st_mtime)
        if _settings_cache["path"] == path_str and _settings_cache["mtime"] == mtime:
            _settings_cache["expires"] = now + _SETTINGS_TTL_SEC
            return str(_settings_cache["value"])
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        live = data.get("live_mode") if isinstance(data, dict) else None
        val = str(live.get("command_path") or "current").strip().lower() if isinstance(live, dict) else "current"
        _settings_cache["path"] = path_str
        _settings_cache["mtime"] = mtime
        _settings_cache["expires"] = now + _SETTINGS_TTL_SEC
        _settings_cache["value"] = val
        return val
    except Exception:
        return "current"


def noca_experiment_enabled() -> bool:
    """Return True when Settings or ``TCHIKO_LIVE_NOCA`` selects the NOCA path."""
    if _env_flag("TCHIKO_LIVE_NOCA"):
        return True
    return _settings_command_path() == "noca"


def noca_bin() -> Optional[str]:
    """Return the NOCA CLI path from ``TCHIKO_NOCA_BIN`` or ``PATH``."""
    override = (config.get_env("TCHIKO_NOCA_BIN", "") or "").strip()
    if override:
        return override if os.path.isfile(override) and os.access(override, os.X_OK) else None
    return shutil.which("noca")


def noca_sandbox() -> str:
    """Return the configured sandbox name, or an empty string."""
    return (config.get_env("TCHIKO_NOCA_SANDBOX", "") or "").strip()


def _docker_host() -> str:
    """Return Docker host from the environment store or ``DOCKER_HOST``."""
    try:
        from .env_store import docker_host

        return docker_host()
    except Exception:
        return (config.get_env("DOCKER_HOST", "") or "").strip()


def _task_timeout_seconds() -> float:
    raw = (config.get_env("TCHIKO_NOCA_TASK_TIMEOUT", "120") or "120").strip()
    try:
        value = float(raw)
    except ValueError:
        return 120.0
    return max(5.0, min(value, 600.0))


class _NocaCallCancelled(Exception):
    """Raised when a live turn is superseded during a blocking NOCA CLI call."""


def _run_noca(
    args: Sequence[str],
    timeout: float = 20.0,
    should_continue: Optional[Callable[[], bool]] = None,
) -> subprocess.CompletedProcess[str]:
    binary = noca_bin()
    if not binary:
        raise FileNotFoundError("noca CLI is not installed")
    command = [binary, *args]
    child_env = os.environ.copy()
    docker_endpoint = _docker_host()
    if docker_endpoint:
        child_env["DOCKER_HOST"] = docker_endpoint
    if should_continue is None:
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=child_env,
        )

    proc = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
        env=child_env,
    )

    def _kill_group() -> None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            proc.kill()

    deadline = time.monotonic() + timeout
    try:
        while True:
            if not should_continue():
                _kill_group()
                stdout, stderr = proc.communicate()
                raise _NocaCallCancelled()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _kill_group()
                stdout, stderr = proc.communicate()
                raise subprocess.TimeoutExpired(command, timeout, output=stdout, stderr=stderr)
            try:
                stdout, stderr = proc.communicate(timeout=min(0.2, remaining))
                return subprocess.CompletedProcess(command, proc.returncode or 0, stdout, stderr)
            except subprocess.TimeoutExpired:
                continue
    finally:
        if proc.poll() is None:
            _kill_group()
            proc.communicate()


def probe_noca_runtime(*, use_cache: bool = True) -> Dict[str, Any]:
    """Inspect whether this host can run documented NOCA commands.

    Does not start a gateway, create a VM, or call a model provider.
    Caches results briefly (15s when unavailable, 60s when ready) so live
    voice commands never pay repeated subprocess probe latency.
    """
    enabled = noca_experiment_enabled()
    binary = noca_bin()
    sandbox = noca_sandbox()
    cache_key = (enabled, binary or "", sandbox)
    now = time.monotonic()
    if use_cache and _probe_cache["key"] == cache_key and now < float(_probe_cache["expires"]) and _probe_cache["value"] is not None:
        return dict(_probe_cache["value"])

    missing: List[str] = []
    version = ""
    if not binary:
        missing.append("noca CLI (install from NVIDIA/NOCA releases)")
    else:
        try:
            proc = _run_noca(["version"], timeout=10.0)
            version = (proc.stdout or proc.stderr or "").strip()
            if proc.returncode != 0:
                missing.append("noca version failed")
        except (OSError, subprocess.TimeoutExpired) as exc:
            missing.append(f"noca version failed: {exc}")

    if shutil.which("docker") is None:
        missing.append("docker CLI and a reachable Linux Docker engine")
    elif not os.path.exists("/var/run/docker.sock") and not _docker_host().startswith(
        "unix://"
    ):
        missing.append("Docker Unix socket (NOCA gateway requires an absolute unix:// endpoint)")

    cosign_paths = ("/usr/bin/cosign", "/usr/local/bin/cosign", "/opt/homebrew/bin/cosign")
    if not any(os.path.isfile(path) for path in cosign_paths) and not (
        config.get_env("NOCA_COSIGN_BIN", "") or ""
    ).strip():
        missing.append("cosign at /usr/bin/cosign, /usr/local/bin/cosign, or NOCA_COSIGN_BIN")

    if not sandbox:
        missing.append("TCHIKO_NOCA_SANDBOX (linked sandbox name for noca task start)")

    gateway_status = ""
    if binary:
        try:
            proc = _run_noca(["gateway", "status"], timeout=10.0)
            gateway_status = (proc.stdout or proc.stderr or "").strip()
            if proc.returncode != 0 or "connected" not in gateway_status.lower():
                missing.append("NOCA OpenShell gateway is not connected (`noca gateway start`)")
        except (OSError, subprocess.TimeoutExpired) as exc:
            missing.append(f"noca gateway status failed: {exc}")

    result = {
        "enabled": enabled,
        "cli": binary or "",
        "version": version,
        "sandbox": sandbox,
        "gateway_status": gateway_status,
        "ready": enabled and not missing,
        "missing": missing,
        "documented_commands": list(_DOCUMENTED_COMMANDS),
        "speech": "NOCA has no STT or TTS API",
    }
    ttl = _PROBE_READY_TTL_SEC if result["ready"] else _PROBE_MISSING_TTL_SEC
    _probe_cache["key"] = cache_key
    _probe_cache["expires"] = now + ttl
    _probe_cache["value"] = result
    return dict(result)


@dataclass
class NocaTaskOutcome:
    """Result of an optional NOCA handoff for one Live Mode transcript."""

    handled: bool
    output: str = ""
    reason: str = ""
    task_id: str = ""
    missing: List[str] = field(default_factory=list)


def _new_task_id() -> str:
    task_id = f"tchiko-{uuid.uuid4().hex[:16]}"
    if not _TASK_ID_RE.match(task_id):
        return "tchiko-live"
    return task_id


def _parse_cli_payload(text: str) -> Dict[str, Any]:
    blob = (text or "").strip()
    if not blob:
        return {}
    try:
        data = json.loads(blob)
        return data if isinstance(data, dict) else {"text": blob}
    except json.JSONDecodeError:
        return {"text": blob}


def _task_state(payload: Dict[str, Any], raw: str) -> str:
    for key in ("state", "status", "cli_state"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().lower()
    data = payload.get("data")
    if isinstance(data, dict):
        for key in ("state", "status", "cli_state"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip().lower()
    lowered = (raw or "").lower()
    for token in (
        "awaiting_feedback",
        "awaiting_input",
        "completed",
        "succeeded",
        "failed",
        "stopped",
        "waiting",
        "requires_action",
        "paused",
        "interrupted",
    ):
        if token in lowered:
            return token
    return ""


def _stop_noca_task(sandbox: str, task_id: str) -> None:
    try:
        _run_noca(["task", "stop", sandbox, "--task-id", task_id], timeout=15.0)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        _log.debug("NOCA task stop failed", exc_info=True)


def _started_outcome(
    task_id: str,
    reason: str,
    output: str = "",
) -> NocaTaskOutcome:
    text = (output or "").strip()
    if not text or text.startswith("{") or text.startswith("["):
        text = f"NOCA task {task_id} {reason}."
    return NocaTaskOutcome(handled=True, output=text, reason=reason, task_id=task_id)


def _result_text(payload: Dict[str, Any], raw: str) -> str:
    for key in ("result", "output", "answer", "text"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    data = payload.get("data")
    if isinstance(data, dict):
        for key in ("result", "output", "answer", "text"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return (raw or "").strip()


def try_noca_live_command(
    query: str,
    should_continue: Optional[Callable[[], bool]] = None,
) -> NocaTaskOutcome:
    """Run one unmatched Live Mode command through documented NOCA task commands.

    Returns ``handled=False`` only when the experiment is off, the runtime is
    not ready, or ``noca task start`` itself fails. Once start succeeds, later
    status, result, timeout, approval, or cancel outcomes stay ``handled=True``
    so the caller does not run the same transcript again.
    """
    text = (query or "").strip()
    if not noca_experiment_enabled():
        return NocaTaskOutcome(handled=False, reason="TCHIKO_LIVE_NOCA is off")
    if not text:
        return NocaTaskOutcome(handled=False, reason="empty query")

    probe = probe_noca_runtime()
    if probe["missing"]:
        _log.info("NOCA experiment unavailable: %s", "; ".join(probe["missing"]))
        return NocaTaskOutcome(
            handled=False,
            reason="NOCA cannot run on this host",
            missing=list(probe["missing"]),
        )

    sandbox = noca_sandbox()
    task_id = _new_task_id()
    if should_continue is not None and not should_continue():
        return NocaTaskOutcome(handled=False, reason="live turn superseded", task_id=task_id)

    try:
        start = _run_noca(
            ["task", "start", sandbox, "--task-id", task_id, "--query", text],
            timeout=30.0,
            should_continue=should_continue,
        )
    except _NocaCallCancelled:
        _stop_noca_task(sandbox, task_id)
        return _started_outcome(task_id, "live turn superseded")
    except subprocess.TimeoutExpired:
        _stop_noca_task(sandbox, task_id)
        return _started_outcome(task_id, "noca task start timed out")
    except OSError as exc:
        return NocaTaskOutcome(handled=False, reason=f"noca task start failed: {exc}", task_id=task_id)

    if start.returncode != 0:
        detail = (start.stderr or start.stdout or "noca task start failed").strip()
        return NocaTaskOutcome(handled=False, reason=detail, task_id=task_id)

    deadline = time.monotonic() + _task_timeout_seconds()
    last_status = ""
    while time.monotonic() < deadline:
        if should_continue is not None and not should_continue():
            _stop_noca_task(sandbox, task_id)
            return _started_outcome(task_id, "live turn superseded")
        try:
            status_proc = _run_noca(
                ["-o", "json", "task", "status", sandbox, "--task-id", task_id],
                timeout=15.0,
                should_continue=should_continue,
            )
        except _NocaCallCancelled:
            _stop_noca_task(sandbox, task_id)
            return _started_outcome(task_id, "live turn superseded")
        except (OSError, subprocess.TimeoutExpired) as exc:
            _stop_noca_task(sandbox, task_id)
            return _started_outcome(
                task_id,
                f"noca task status failed: {exc}",
            )
        if status_proc.returncode != 0:
            _stop_noca_task(sandbox, task_id)
            return _started_outcome(
                task_id,
                f"noca task status exited {status_proc.returncode}",
            )
        raw_status = (status_proc.stdout or "").strip()
        payload = _parse_cli_payload(raw_status)
        last_status = _task_state(payload, raw_status)
        if last_status in _TERMINAL_STATES:
            break
        if last_status in _APPROVAL_STATES or last_status in _OCCUPIED_STATES:
            _stop_noca_task(sandbox, task_id)
            if last_status in _APPROVAL_STATES:
                message = (
                    "NOCA is waiting for an approval or response. "
                    "Live Mode cannot approve tools, so the task was stopped."
                )
            else:
                message = (
                    f"NOCA task {task_id} is {last_status} and still occupies the sandbox. "
                    "The task was stopped."
                )
            return NocaTaskOutcome(
                handled=True,
                output=message,
                reason=last_status,
                task_id=task_id,
            )
        time.sleep(1.0)
    else:
        _stop_noca_task(sandbox, task_id)
        return _started_outcome(
            task_id,
            f"noca task timed out in state {last_status or 'unknown'}",
        )

    if should_continue is not None and not should_continue():
        return _started_outcome(task_id, "live turn superseded")

    try:
        result_proc = _run_noca(
            ["-o", "json", "task", "result", sandbox, "--task-id", task_id],
            timeout=15.0,
            should_continue=should_continue,
        )
    except _NocaCallCancelled:
        _stop_noca_task(sandbox, task_id)
        return _started_outcome(task_id, "live turn superseded")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return _started_outcome(
            task_id,
            f"noca task result failed: {exc}",
        )
    if result_proc.returncode != 0:
        return _started_outcome(
            task_id,
            f"noca task result exited {result_proc.returncode}",
        )
    raw_result = (result_proc.stdout or "").strip()
    output = _result_text(_parse_cli_payload(raw_result), raw_result) or last_status or "Done."
    if last_status in {"failed", "stopped"}:
        return NocaTaskOutcome(handled=True, output=output, reason=last_status, task_id=task_id)
    return NocaTaskOutcome(handled=True, output=output, reason="completed", task_id=task_id)


def main() -> int:
    """Print a JSON probe of the optional NOCA Live Mode path."""
    print(json.dumps(probe_noca_runtime(), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
