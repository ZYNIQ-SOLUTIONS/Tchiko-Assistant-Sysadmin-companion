"""Fast, persistent Antigravity runtime managers for Tier 4A (SDK) & Tier 4B (`agy` CLI).

Eliminates per-turn cold-start latency across both execution paths:
- **SDK (`google.antigravity`)**: Configures `ThinkingLevel` / `GeminiModelOptions`
  when supported by the installed SDK and reuses a persistent warm `Agent` session
  on a dedicated background event loop.
- **CLI (`agy`)**: Keeps a single persistent headless process alive via
  `--input-format stream-json --output-format stream-json --disable-slash-commands`
  (with `--effort low` by default, auto-downgrading unsupported `none`/`minimal`
  effort flags to `low`), cutting ~2.6-3.3s of process startup from every turn.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import queue
import re
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

_log = logging.getLogger("tchiko.antigravity_runtime")

# ── Verified optional imports from the official Google Antigravity Python SDK ──
try:
    from google.antigravity import Agent, CapabilitiesConfig, LocalAgentConfig  # type: ignore

    HAS_ANTIGRAVITY_SDK = True
except Exception:
    Agent = None  # type: ignore
    CapabilitiesConfig = None  # type: ignore
    LocalAgentConfig = None  # type: ignore
    HAS_ANTIGRAVITY_SDK = False

try:
    from google.antigravity import (  # type: ignore
        GeminiAPIEndpoint,
        GeminiModelOptions,
        ModelTarget,
        ModelType,
        ThinkingLevel,
    )
except Exception:
    GeminiAPIEndpoint = None  # type: ignore
    GeminiModelOptions = None  # type: ignore
    ModelTarget = None  # type: ignore
    ModelType = None  # type: ignore
    ThinkingLevel = None  # type: ignore

_VALID_CLI_EFFORTS = frozenset(("none", "low", "medium", "high", "xhigh", "max"))
_UNSUPPORTED_EFFORT_RE = re.compile(
    r'has no ["\']?(none|minimal|low|medium|high|xhigh|max)["\']? effort',
    re.IGNORECASE,
)


def resolve_thinking_level(config_data: Dict[str, Any], *, live_mode: bool = False) -> str:
    """Return the configured thinking/effort level, defaulting to ``"low"`` for fast response."""
    agent_cfg = (config_data or {}).get("agent") or {}
    key = "live_thinking_level" if live_mode else "thinking_level"
    raw = str(agent_cfg.get(key) or agent_cfg.get("thinking_level") or "low").strip().lower()
    if raw in ("minimal", "min"):
        return "minimal"
    if raw in _VALID_CLI_EFFORTS:
        return raw
    return "low"


def resolve_cli_effort(thinking_level: str) -> str:
    """Map a configured thinking level onto a valid ``agy --effort`` flag value."""
    lvl = (thinking_level or "low").strip().lower()
    if lvl in ("minimal", "min"):
        return "low"
    if lvl in _VALID_CLI_EFFORTS:
        return lvl
    return "low"


def resolve_agy_model(config_data: Dict[str, Any]) -> str:
    """Return an explicit ``agy --model`` override (empty string uses the CLI default)."""
    agent_cfg = (config_data or {}).get("agent") or {}
    return str(agent_cfg.get("agy_model") or "").strip()


def resolve_sdk_thinking_enum(level: str, thinking_enum_cls: Any = None) -> Any:
    """Resolve a ``ThinkingLevel`` enum value, safely falling back from MINIMAL to LOW."""
    enum_cls = thinking_enum_cls if thinking_enum_cls is not None else ThinkingLevel
    if enum_cls is None:
        return None
    lvl = (level or "low").strip().lower()
    candidates = {
        "minimal": ("MINIMAL", "LOW"),
        "none": ("MINIMAL", "LOW"),
        "low": ("LOW", "MEDIUM"),
        "medium": ("MEDIUM", "LOW"),
        "high": ("HIGH", "MEDIUM"),
        "xhigh": ("EXTRA", "HIGH"),
        "max": ("EXTRA", "HIGH"),
    }.get(lvl, ("LOW", "MEDIUM"))
    for name in candidates:
        val = getattr(enum_cls, name, None)
        if val is not None:
            return val
    return None


def build_sdk_config(
    *,
    system_instructions: str,
    caps_enabled: bool,
    thinking_level: str = "low",
    model_name: str = "",
    local_config_cls: Any = None,
    capabilities_cls: Any = None,
) -> Any:
    """Build a ``LocalAgentConfig`` tuned for low-latency execution.

    Uses ``ThinkingLevel`` + ``GeminiModelOptions`` + ``ModelTarget`` only when
    the installed SDK exposes them and a model name is explicitly provided, so
    default SDK authentication and older SDK wheels continue working seamlessly.
    """
    cfg_cls = local_config_cls if local_config_cls is not None else LocalAgentConfig
    cap_cls = capabilities_cls if capabilities_cls is not None else CapabilitiesConfig
    kwargs: Dict[str, Any] = {
        "system_instructions": system_instructions,
        "capabilities": cap_cls() if (caps_enabled and cap_cls is not None) else None,
    }
    clean_model = (model_name or "").strip()
    if (
        clean_model
        and ModelTarget is not None
        and GeminiAPIEndpoint is not None
        and GeminiModelOptions is not None
        and ThinkingLevel is not None
    ):
        tl = resolve_sdk_thinking_enum(thinking_level, ThinkingLevel)
        if tl is not None:
            try:
                endpoint = GeminiAPIEndpoint(options=GeminiModelOptions(thinking_level=tl))
                target_kwargs: Dict[str, Any] = {"name": clean_model, "endpoint": endpoint}
                if ModelType is not None and hasattr(ModelType, "TEXT"):
                    target_kwargs["types"] = [ModelType.TEXT]
                target = ModelTarget(**target_kwargs)
                kwargs["models"] = [target]
            except Exception as exc:
                _log.debug("Optional SDK thinking/model target skipped (%s)", exc)
    return cfg_cls(**kwargs)


def _kill_process_group(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.terminate()
        except Exception:
            pass
    try:
        proc.wait(timeout=2.0)
        return
    except Exception:
        pass
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except Exception:
            pass
    try:
        proc.wait(timeout=1.0)
    except Exception:
        pass


@dataclass(frozen=True)
class AgyLaunchSpec:
    """Configuration fingerprint determining when a warm ``agy`` process can be reused."""

    agy_bin: str
    cwd: str
    skip_permissions: bool
    model: str = ""
    effort: str = "low"
    resume_conv_id: str = ""
    disable_slash_commands: bool = True
    live_direct: bool = False
    live_mode: bool = False

    def compatible_with(self, other: "AgyLaunchSpec") -> bool:
        """True when an existing live process matches runtime flags (ignoring initial resume id)."""
        return (
            self.agy_bin == other.agy_bin
            and self.cwd == other.cwd
            and self.skip_permissions == other.skip_permissions
            and self.model == other.model
            and self.effort == other.effort
            and self.disable_slash_commands == other.disable_slash_commands
            and self.live_mode == other.live_mode
        )

    def to_cmd(self, *, effort_override: Optional[str] = None) -> List[str]:
        cmd = [
            self.agy_bin,
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--add-dir", self.cwd,
        ]
        if self.disable_slash_commands:
            cmd.append("--disable-slash-commands")
        if self.skip_permissions:
            cmd.append("--dangerously-skip-permissions")
        if self.model:
            cmd.extend(["--model", self.model])
        eff = effort_override if effort_override is not None else self.effort
        if eff:
            cmd.extend(["--effort", eff])
        if self.resume_conv_id:
            cmd.extend(["--conversation", self.resume_conv_id])
        return cmd


class WarmAgySession:
    """Persistent headless ``agy`` subprocess speaking NDJSON over stdin/stdout.

    Thread-safe: ``try_acquire()`` guarantees at most one turn drives the pipe at
    a time; concurrent turns fall back to one-shot subprocesses instead of
    blocking or interleaving events.
    """

    def __init__(
        self,
        *,
        popen_factory: Optional[Callable[..., subprocess.Popen[str]]] = None,
        init_timeout_sec: float = 15.0,
        event_idle_timeout_sec: float = 900.0,
    ) -> None:
        self._popen_factory = popen_factory or subprocess.Popen
        self._init_timeout_sec = float(init_timeout_sec)
        self._event_idle_timeout_sec = float(event_idle_timeout_sec)
        self._state_lock = threading.RLock()
        self._init_lock = threading.Lock()
        self._turn_lock = threading.Lock()
        self._proc: Optional[subprocess.Popen[str]] = None
        self._spec: Optional[AgyLaunchSpec] = None
        self._conv_id = ""
        self._briefed = False
        self._line_q: "queue.Queue[Optional[str]]" = queue.Queue()
        self._reader_thread: Optional[threading.Thread] = None
        self._stderr_thread: Optional[threading.Thread] = None
        self._stderr_lines: List[str] = []
        self._effort_override: Optional[str] = None
        self._warming = False
        self._warm_done_event: Optional[threading.Event] = None
        self._warm_spec: Optional[AgyLaunchSpec] = None
        self._generation = 0

    @property
    def conv_id(self) -> str:
        with self._state_lock:
            return self._conv_id

    @property
    def is_alive(self) -> bool:
        with self._state_lock:
            return self._proc is not None and self._proc.poll() is None

    @property
    def is_briefed(self) -> bool:
        with self._state_lock:
            return self._briefed and self.is_alive

    def mark_briefed(self) -> None:
        with self._state_lock:
            self._briefed = True

    def is_compatible(self, spec: AgyLaunchSpec) -> bool:
        with self._state_lock:
            return self._spec is not None and self._spec.compatible_with(spec) and self.is_alive

    def _effective_effort(self, spec: AgyLaunchSpec) -> str:
        if self._effort_override and spec.effort in ("none", "minimal"):
            return self._effort_override
        return spec.effort

    def _detach_proc_locked(self) -> Optional[subprocess.Popen[str]]:
        proc = self._proc
        self._proc = None
        self._spec = None
        self._conv_id = ""
        self._briefed = False
        self._line_q = queue.Queue()
        self._stderr_lines = []
        return proc

    def reset(self) -> None:
        """Terminate the warm process so the next turn starts a clean conversation."""
        with self._state_lock:
            self._generation += 1
            proc = self._detach_proc_locked()
        if proc is not None:
            _kill_process_group(proc)

    def shutdown(self) -> None:
        """Alias for ``reset()`` used during application exit."""
        self.reset()

    def _start_readers_locked(self, proc: subprocess.Popen[str]) -> Tuple["queue.Queue[Optional[str]]", List[str]]:
        line_q: "queue.Queue[Optional[str]]" = queue.Queue()
        stderr_lines: List[str] = []

        def _read_stdout() -> None:
            try:
                assert proc.stdout is not None
                for ln in proc.stdout:
                    line_q.put(ln)
            except Exception:
                pass
            finally:
                line_q.put(None)

        def _read_stderr() -> None:
            try:
                assert proc.stderr is not None
                for ln in proc.stderr:
                    s = ln.strip()
                    if s:
                        stderr_lines.append(s)
                        if len(stderr_lines) > 40:
                            del stderr_lines[:20]
            except Exception:
                pass

        t_out = threading.Thread(target=_read_stdout, daemon=True, name="tchiko-agy-stdout")
        t_err = threading.Thread(target=_read_stderr, daemon=True, name="tchiko-agy-stderr")
        t_out.start()
        t_err.start()
        self._reader_thread = t_out
        self._stderr_thread = t_err
        self._line_q = line_q
        self._stderr_lines = stderr_lines
        return line_q, stderr_lines

    def _ensure_started(self, spec: AgyLaunchSpec) -> Tuple[bool, str]:
        """Acquire ``_init_lock`` and ensure a compatible warm ``agy`` process is ready."""
        with self._init_lock:
            return self._ensure_started_under_init_lock(spec)

    def _ensure_started_under_init_lock(
        self,
        spec: AgyLaunchSpec,
        *,
        expected_gen: Optional[int] = None,
    ) -> Tuple[bool, str]:
        """Start or reuse the persistent ``agy`` process without holding ``_state_lock`` across I/O."""
        with self._state_lock:
            if expected_gen is not None and self._generation != expected_gen:
                return False, "warm session reset"
            if (
                self._proc is not None
                and self._proc.poll() is None
                and self._spec is not None
                and self._spec.compatible_with(spec)
                and (not spec.resume_conv_id or self._conv_id == spec.resume_conv_id)
            ):
                return True, ""
            start_gen = self._generation
            old_proc = self._detach_proc_locked()
            effort_to_use = self._effective_effort(spec)
        if old_proc is not None:
            _kill_process_group(old_proc)

        attempts = [effort_to_use]
        if effort_to_use in ("none", "minimal"):
            attempts.append("low")

        last_err = "failed to start warm agy session"
        for attempt_effort in attempts:
            cmd = spec.to_cmd(effort_override=attempt_effort)
            try:
                proc = self._popen_factory(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    bufsize=1,
                    cwd=spec.cwd,
                    start_new_session=True,
                )
            except Exception as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                continue

            with self._state_lock:
                if self._generation != start_gen:
                    aborted = True
                else:
                    aborted = False
                    self._proc = proc
                    self._spec = spec
                    self._briefed = bool(spec.resume_conv_id)
                    line_q, stderr_lines = self._start_readers_locked(proc)
            if aborted:
                _kill_process_group(proc)
                return False, "warm session reset"

            deadline = time.monotonic() + self._init_timeout_sec
            saw_init = False
            init_conv_id = ""
            while time.monotonic() < deadline:
                with self._state_lock:
                    if self._generation != start_gen:
                        if self._proc is proc:
                            self._detach_proc_locked()
                        aborted = True
                    else:
                        aborted = False
                if aborted:
                    _kill_process_group(proc)
                    return False, "warm session reset"

                remaining = max(0.05, deadline - time.monotonic())
                try:
                    raw = line_q.get(timeout=min(0.2, remaining))
                except queue.Empty:
                    if proc.poll() is not None:
                        break
                    continue
                if raw is None:
                    break
                s = raw.strip()
                if not s.startswith("{"):
                    continue
                try:
                    ev = json.loads(s)
                except Exception:
                    continue
                if ev.get("event") == "init":
                    init_conv_id = str(ev.get("conversation_id") or spec.resume_conv_id or "")
                    saw_init = True
                    break

            if saw_init and proc.poll() is None:
                with self._state_lock:
                    if self._generation != start_gen or self._proc is not proc:
                        if self._proc is proc:
                            self._detach_proc_locked()
                        aborted = True
                    else:
                        aborted = False
                        self._conv_id = init_conv_id
                        if attempt_effort != spec.effort:
                            self._effort_override = attempt_effort
                if aborted:
                    _kill_process_group(proc)
                    return False, "warm session reset"
                return True, ""

            err_tail = stderr_lines[-1] if stderr_lines else f"exit code {proc.poll()}"
            last_err = err_tail or "warm agy init timed out"
            with self._state_lock:
                if self._proc is proc:
                    self._detach_proc_locked()
                aborted = self._generation != start_gen
            _kill_process_group(proc)
            if aborted:
                return False, "warm session reset"
            if _UNSUPPORTED_EFFORT_RE.search(last_err) and attempt_effort != "low":
                with self._state_lock:
                    self._effort_override = "low"
                if "low" not in attempts:
                    attempts.append("low")
                _log.info("agy rejected --effort %s; downgrading warm session to --effort low", attempt_effort)
                continue
            break

        return False, last_err

    def prewarm_async(self, spec: AgyLaunchSpec) -> bool:
        """Spawn and initialize the warm ``agy`` process on a background thread.

        Returns False if a session is already warm, warming, or executing a turn.
        """
        with self._state_lock:
            if self._warming or self.is_compatible(spec) or self._turn_lock.locked():
                return False
            warm_ev = threading.Event()
            self._warming = True
            self._warm_done_event = warm_ev
            self._warm_spec = spec
            expected_gen = self._generation

        def _warm() -> None:
            acquired = self._init_lock.acquire(blocking=False)
            if not acquired:
                with self._state_lock:
                    self._warming = False
                    if self._warm_done_event is warm_ev:
                        self._warm_done_event = None
                        self._warm_spec = None
                warm_ev.set()
                return
            try:
                if not self._turn_lock.locked():
                    ok, err = self._ensure_started_under_init_lock(spec, expected_gen=expected_gen)
                    if not ok:
                        _log.debug("Warm agy prewarm failed: %s", err)
            finally:
                self._init_lock.release()
                with self._state_lock:
                    self._warming = False
                    if self._warm_done_event is warm_ev:
                        self._warm_done_event = None
                        self._warm_spec = None
                warm_ev.set()

        threading.Thread(target=_warm, daemon=True, name="tchiko-agy-prewarm").start()
        return True

    def try_run_turn(
        self,
        *,
        spec: AgyLaunchSpec,
        prompt_builder: Callable[[bool], str],
        on_init: Callable[[str], None],
        on_event: Callable[[Dict[str, Any]], None],
    ) -> Tuple[str, str, int]:
        """Run one NDJSON turn on the warm process if free.

        Returns ``(outcome, error_detail, tools_or_tokens_flag)`` where ``outcome``
        is ``"busy"`` | ``"done"`` | ``"failed"``. When ``"busy"`` or ``"failed"``
        with zero streamed activity, callers should fall back to a one-shot run.
        """
        with self._state_lock:
            warm_ev = self._warm_done_event if self._warming else None
        if warm_ev is not None:
            if not warm_ev.wait(timeout=self._init_timeout_sec + 1.0):
                return "busy", "warm session initializing", 0

        if not self._turn_lock.acquire(blocking=False):
            return "busy", "warm session busy", 0

        emitted_activity = 0
        try:
            ok, err = self._ensure_started(spec)
            if not ok:
                return "failed", err, 0
            with self._state_lock:
                if self._proc is None or self._proc.poll() is not None:
                    return "failed", err or "warm session stopped", 0
                proc = self._proc
                line_q = self._line_q
                stderr_lines = self._stderr_lines
                conv_id = self._conv_id
                already_briefed = self._briefed

            assert proc is not None and proc.stdin is not None
            if conv_id:
                on_init(conv_id)

            content = prompt_builder(already_briefed)
            payload = json.dumps({"event": "user", "message": {"role": "user", "content": content}}) + "\n"
            try:
                proc.stdin.write(payload)
                proc.stdin.flush()
            except Exception as exc:
                self.reset()
                return "failed", f"{type(exc).__name__}: {exc}", 0

            with self._state_lock:
                self._briefed = True

            last_event_ts = time.monotonic()
            while True:
                if time.monotonic() - last_event_ts > self._event_idle_timeout_sec:
                    self.reset()
                    return (
                        "failed",
                        f"no activity from `agy` for {int(self._event_idle_timeout_sec // 60)} minutes, so it was stopped",
                        emitted_activity,
                    )
                try:
                    raw = line_q.get(timeout=0.5)
                except queue.Empty:
                    if proc.poll() is not None:
                        tail = stderr_lines[-1] if stderr_lines else f"`agy` exited with code {proc.poll()}"
                        self.reset()
                        return "failed", tail, emitted_activity
                    continue
                if raw is None:
                    tail = stderr_lines[-1] if stderr_lines else f"`agy` closed stdout (exit {proc.poll()})"
                    self.reset()
                    return "failed", tail, emitted_activity
                last_event_ts = time.monotonic()
                s = raw.strip()
                if not s.startswith("{"):
                    continue
                try:
                    ev = json.loads(s)
                except Exception:
                    continue
                ev_type = ev.get("event")
                if ev_type == "init":
                    new_id = str(ev.get("conversation_id") or "")
                    if new_id:
                        with self._state_lock:
                            self._conv_id = new_id
                        on_init(new_id)
                    continue
                if ev_type == "step_update":
                    su = ev.get("step_update") or {}
                    if su.get("step_type") in ("tool", "agent_response"):
                        if su.get("step_type") == "tool" and su.get("state") == "ACTIVE":
                            emitted_activity = 1
                        elif su.get("step_type") == "agent_response" and su.get("text_delta"):
                            emitted_activity = 1
                on_event(ev)
                if ev_type == "result":
                    res_obj = ev.get("result") or {}
                    status_str = str(res_obj.get("status") or "").upper()
                    err_str = str(res_obj.get("error") or "").strip()
                    if status_str == "ERROR":
                        return "failed", (err_str or "agy returned ERROR status"), emitted_activity
                    return "done", "", emitted_activity
        finally:
            self._turn_lock.release()


class WarmSdkAgent:
    """Reuses a persistent ``google.antigravity.Agent`` on a dedicated asyncio loop thread."""

    def __init__(self, *, agent_factory: Optional[Callable[[Any], Any]] = None) -> None:
        self._agent_factory = agent_factory or (lambda cfg: Agent(cfg))
        self._state_lock = threading.RLock()
        self._turn_lock = threading.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._agent_cm: Any = None
        self._agent: Any = None
        self._fingerprint: Optional[Tuple[Any, ...]] = None
        self._active_fut: Any = None

    def _ensure_loop_locked(self) -> asyncio.AbstractEventLoop:
        if self._loop is not None and not self._loop.is_closed() and self._thread is not None and self._thread.is_alive():
            return self._loop
        loop = asyncio.new_event_loop()
        ready = threading.Event()

        def _runner() -> None:
            asyncio.set_event_loop(loop)
            ready.set()
            try:
                loop.run_forever()
            finally:
                try:
                    pending = asyncio.all_tasks(loop)
                    for task in pending:
                        task.cancel()
                    if pending:
                        loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                    # Drain queued call_soon done-callbacks (e.g. run_coroutine_threadsafe _chain_future).
                    loop.run_until_complete(asyncio.sleep(0))
                except Exception:
                    pass
                try:
                    loop.close()
                except Exception:
                    pass

        t = threading.Thread(target=_runner, daemon=True, name="tchiko-ag-sdk-loop")
        t.start()
        ready.wait(timeout=2.0)
        self._loop = loop
        self._thread = t
        return loop

    async def _close_agent_async(self, agent_cm: Any) -> None:
        if agent_cm is not None:
            try:
                await agent_cm.__aexit__(None, None, None)
            except Exception:
                _log.debug("Warm SDK agent close failed", exc_info=True)

    async def _ensure_agent_async(self, fingerprint: Tuple[Any, ...], sdk_config: Any) -> Any:
        if self._agent is not None and self._fingerprint == fingerprint:
            return self._agent
        if self._agent_cm is not None:
            await self._close_agent_async(self._agent_cm)
            self._agent_cm = None
            self._agent = None
            self._fingerprint = None
        cm = self._agent_factory(sdk_config)
        agent = await cm.__aenter__()
        self._agent_cm = cm
        self._agent = agent
        self._fingerprint = fingerprint
        return agent

    def try_run_turn(
        self,
        *,
        fingerprint: Tuple[Any, ...],
        sdk_config: Any,
        prompt: str,
        on_thought: Callable[[str], None],
        on_tool_call: Callable[[str, str], None],
        on_token_raw: Callable[[str], None],
        on_state_change: Callable[[str], None],
        timeout_sec: float = 300.0,
    ) -> Tuple[bool, str, Optional[Exception]]:
        """Run one turn on the warm SDK agent if idle.

        Returns ``(ran, full_text, error)``. ``ran=False`` with ``error=None``
        signals the warm agent is busy so the caller can run a one-shot agent.
        """
        if not self._turn_lock.acquire(blocking=False):
            return False, "", None
        chunks: List[str] = []
        fut = None
        try:
            async def _coro() -> str:
                agent = await self._ensure_agent_async(fingerprint, sdk_config)
                response = await agent.chat(prompt)

                async def _stream_thoughts() -> None:
                    if hasattr(response, "thoughts"):
                        async for thought in response.thoughts:
                            on_thought(str(thought))

                async def _stream_tools() -> None:
                    if hasattr(response, "tool_calls"):
                        async for call in response.tool_calls:
                            on_state_change("executing")
                            on_tool_call(getattr(call, "name", "tool"), str(getattr(call, "args", "")))

                thought_task = asyncio.create_task(_stream_thoughts())
                tool_task = asyncio.create_task(_stream_tools())
                try:
                    async for token in response:
                        tok = str(token)
                        chunks.append(tok)
                        on_token_raw(tok)
                finally:
                    for t in (thought_task, tool_task):
                        if not t.done():
                            t.cancel()
                    await asyncio.gather(thought_task, tool_task, return_exceptions=True)
                return "".join(chunks)

            with self._state_lock:
                loop = self._ensure_loop_locked()
                fut = asyncio.run_coroutine_threadsafe(_coro(), loop)
                self._active_fut = fut
            return True, fut.result(timeout=timeout_sec), None
        except Exception as exc:
            self.reset()
            return True, "".join(chunks), exc
        finally:
            with self._state_lock:
                if self._active_fut is fut:
                    self._active_fut = None
            self._turn_lock.release()

    def reset(self) -> None:
        with self._state_lock:
            loop = self._loop
            cm = self._agent_cm
            self._agent_cm = None
            self._agent = None
            self._fingerprint = None
        if loop is not None and not loop.is_closed() and cm is not None:
            try:
                fut = asyncio.run_coroutine_threadsafe(self._close_agent_async(cm), loop)
                fut.result(timeout=3.0)
            except Exception:
                pass

    def shutdown(self) -> None:
        with self._state_lock:
            fut = self._active_fut
            loop = self._loop
        if fut is not None and not fut.done():
            try:
                fut.cancel()
            except Exception:
                pass
        if loop is not None and not loop.is_closed():
            def _cancel_tasks() -> None:
                for task in asyncio.all_tasks(loop):
                    if not task.done():
                        task.cancel()

            try:
                loop.call_soon_threadsafe(_cancel_tasks)
            except Exception:
                pass
        self.reset()
        with self._state_lock:
            loop = self._loop
            thread = self._thread
            self._loop = None
            self._thread = None
            self._active_fut = None
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(loop.stop)
            except Exception:
                pass
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.5)
