"""Google Antigravity SDK, NDJSON Stream Bridge & 5-Tier Autonomous Linux Agent Engine.

Architectural Overview (`tchiko/agent_engine.py`):
--------------------------------------------------
Orchestrates prompt dispatch across five prioritized execution tiers on a dedicated
daemon worker thread while marshaling UI updates (`on_thought`, `on_tool_call`,
`on_token`, `on_complete`, `on_state_change`) back to the GTK3 main loop:

- **Tier 1 (`_try_handle_slash_commands`)**: Zero-latency built-in operator commands
  (`/doctor`, `/sysinfo`, `/procs`, `/files`, `/memory`, `/permissions`, `/run`).
- **Tier 2 (`_try_contextual_followup`)**: Anaphoric & stateful follow-up resolution
  (`"copy it"`, `"retry"`, `"where did you save it?"`, `"cd <dir>"`, `"remember ..."`),
  backed by `config/agent_memory.json`.
- **Tier 3 (`_try_autonomous_linux_action`)**: Deterministic sysadmin & DevOps planners:
  - 6-Step Autonomous IDE & Application Crash Doctor (`_run_ide_crash_doctor`)
  - 5-Point Ubuntu System Health Audit (`_run_system_doctor`)
  - OpenSSH (`ed25519` / `rsa`) Keypair & `~/.ssh/config` Lifecycle Manager
  - Port & Process Reaper (`ss -tulnp` / `lsof -i`) and Git Repository Scaffolder
- **Tier 4A / 4B (`google.antigravity` SDK & `_run_agy_cli_stream_json`)**:
  - Streams real-time NDJSON events (`init`, `step_update`, `result`) from
    `agy -p --output-format stream-json --dangerously-skip-permissions`, preserving
    multi-turn session state via `agy_conversation_id`.
- **Tier 5 (`_try_external_llm_with_tools`)**: 8-step Multi-Tool ReAct Loop for
  Gemini 2.5 Flash REST API and Local Ollama (`gemma4:e4b`, `qwen2.5-coder:1.5b`,
  `llama3.2:latest`, `lfm2.5:8b`) supporting `<view_file>`, `<grep>`, `<patch_file>`,
  `<write_file>`, and `<bash>` with `<think>...</think>` chain-of-thought isolation.
"""

from __future__ import annotations

import asyncio
import contextvars
import html
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import config

from .agent_loop import ResilientAgentLoop
from .brain import AdaptiveBrain
from .chat_sessions import CHAT_DB_PATH, PerSessionMem0Store
from .config_manager import (
    ConfigManager,
    PROJECT_ROOT,
    local_backend_preference,
    ollama_base_urls,
    vllm_api_key,
    vllm_base_urls,
)
from .conversation import (
    AskUserStreamFilter,
    ClarificationRequest,
    ConversationAnalyzer,
    LIVE_RESPONSE_TAG_INSTRUCTION,
    PendingTask,
    TchikoResponse,
    TchikoResponseStreamFilter,
    extract_suggested_command,
    is_anaphoric_run_target,
    parse_ask_user_tag,
    parse_tchiko_response_tag,
    strip_ask_user_tags,
    strip_tchiko_response_tags,
)
from .desktop_agent import DesktopVisionAgent, try_instant_desktop_action, try_smart_app_or_url_launch
from .live_config import direct_execute_enabled, should_speak_live_action, should_use_virtual_red_cursor
from .live_mode import detect_execution_mode, strip_execution_mode_hint
from .antigravity_runtime import (
    Agent,
    AgyLaunchSpec,
    CapabilitiesConfig,
    HAS_ANTIGRAVITY_SDK,
    LocalAgentConfig,
    WarmAgySession,
    WarmSdkAgent,
    build_sdk_config,
    resolve_agy_model,
    resolve_cli_effort,
    resolve_thinking_level,
)
from .experiences import EXPERIENCES_DIR, ExperienceRegistry
from .skills_loader import SkillsLoader
from .system_tools import LinuxSystemToolkit, ToolResult


_ACTIVE_TURN_CAPTURE: contextvars.ContextVar[Optional[Callable[[TchikoResponse], None]]] = (
    contextvars.ContextVar("tchiko_active_turn_capture", default=None)
)

MEMORY_FILE = PROJECT_ROOT / "config" / "agent_memory.json"

# An `agy` conversation is resumed only while it is this fresh; older ones start
# over with a full context briefing so stale topics never colour a new request.
AGY_SESSION_MAX_IDLE_SEC = 45 * 60
# Longest silence tolerated between two `agy` stream events (a long install emits nothing).
AGY_EVENT_IDLE_TIMEOUT_SEC = 900.0
# Shell timeout for commands issued by the local-LLM tool loop (installs, clones, builds).
LLM_TOOL_BASH_TIMEOUT_SEC = 300
LLM_MAX_TOOL_STEPS = 14

OPERATING_RULES = (
    "How to work:\n"
    "- You are Tchiko, a warm, perceptive, natural-sounding desktop companion. Talk like a helpful human "
    "sysadmin colleague — concise, clear, and honest.\n"
    "- The user types fast, often casually or with typos. If their intent is clear, carry the task through "
    "end to end in this turn. If a request is ambiguous, has an unrecognized/misspelled target, or involves "
    "a choice that materially changes what you would do (e.g. destructive cleanup, install source, ambiguous "
    "service/file), pause and ask 1–2 brief clarifying questions using `<ask_user question=\"...\"><option>...</option></ask_user>` "
    "instead of guessing.\n"
    "- If the user is just chatting or asking a conceptual question, answer warmly and naturally without running unnecessary tools.\n"
    "- Look before acting (is it already installed, which version, does the path exist) and verify "
    "after (run it, check the exit code or version). Report only what you observed; never invent "
    "command output.\n"
    "- When a command fails, read the error carefully, adapt your strategy (e.g. `pkexec` for root, check locks/paths/releases), "
    "and avoid repeating the exact same failing command.\n"
    "- For root actions prefer `pkexec` inside `<bash>pkexec ...</bash>`, which shows a graphical password dialog; "
    "plain `sudo` has no terminal to prompt on here.\n"
    "- Reuse matching learned Python Experience tools (`<experience name=\"...\" params='...' />`) whenever they fit.\n"
    "- Start long-running services in the background and confirm they are listening instead of blocking on them.\n"
    "- Skip session-start routines such as inbox watchers or listeners and go straight to the request.\n"
    "- Keep the reply short: what you did, the result, and the next step if there is one. Use only "
    "`###` headings, `-` bullets, **bold** and fenced code blocks; that is all the UI renders."
)

# Commands safe to run instantly when the whole prompt is clearly a shell command.
DIRECT_SHELL_COMMANDS = frozenset((
    "ls", "pwd", "whoami", "id", "uptime", "df", "du", "free", "ps", "top",
    "ip", "ss", "netstat", "ping", "dig", "curl", "wget", "git", "docker",
    "systemctl", "journalctl", "ufw", "lsb_release", "uname", "cat", "head",
    "tail", "grep", "find", "which", "whereis", "env", "lsblk", "lspci", "lsusb",
))
DIRECT_SHELL_SUBCOMMANDS = {
    "git": {"status", "log", "diff", "branch", "remote", "pull", "fetch", "stash", "show"},
    "docker": {"ps", "images", "logs", "stats", "info", "version", "compose"},
    "systemctl": {"status", "list-units", "is-active", "is-enabled"},
    "ip": {"a", "addr", "address", "r", "route", "link"},
    "ufw": {"status"},
}


class TchikoAgentEngine:
    """Orchestrates Antigravity SDK sessions, persistent memory, resilient loops, and learned Experiences."""

    def __init__(
        self,
        config: ConfigManager,
        toolkit: LinuxSystemToolkit,
        experiences_dir: Optional[Path] = None,
    ) -> None:
        self.config = config
        self.toolkit = toolkit
        self.skills = SkillsLoader()
        self.experiences = ExperienceRegistry(
            experiences_dir=experiences_dir or EXPERIENCES_DIR,
            config=self.config,
        )
        self.brain = AdaptiveBrain(
            config=self.config,
            experiences=self.experiences,
            skills=self.skills,
            toolkit=self.toolkit,
        )
        self.conversation = ConversationAnalyzer()
        self.desktop_agent = DesktopVisionAgent(self.config, self.toolkit)
        self._on_desktop_active: Optional[Callable[[bool, str], None]] = None
        self._on_desktop_narrate: Optional[Callable[[str], None]] = None
        self.last_tchiko_response: Optional[TchikoResponse] = None
        self._on_tchiko_response: Optional[Callable[[TchikoResponse], None]] = None
        self.last_episode: Optional[Dict[str, Any]] = None
        _local_agy = os.path.expanduser("~/.local/bin/agy")
        self.agy_bin = shutil.which("agy") or (_local_agy if os.path.exists(_local_agy) else None)
        self.memory: Dict[str, Any] = self._load_memory()
        self.sessions = PerSessionMem0Store(db_path=CHAT_DB_PATH)
        sess = self.sessions.ensure_session(
            self.memory.get("active_session_id"),
            cwd=str(self.memory.get("cwd") or Path.home()),
        )
        self.active_session_id: str = sess.session_id
        self.memory["active_session_id"] = self.active_session_id
        self._memory_lock = threading.RLock()
        self._task_semaphore = threading.Semaphore(4)  # up to 4 concurrent parallel tasks
        self._active_tasks: Dict[int, Dict[str, Any]] = {}
        self._task_seq = 0
        self._prompt_lock = threading.Lock()  # kept for backward compatibility
        self._machine_profile_cache: Optional[str] = None
        self._tls_backend_notes = threading.local()  # per-worker thread isolation under concurrency
        self._warm_agy = WarmAgySession(event_idle_timeout_sec=AGY_EVENT_IDLE_TIMEOUT_SEC)
        self._warm_sdk = WarmSdkAgent(agent_factory=lambda cfg: Agent(cfg))
        # Warm the machine profile off-thread so the very first prompt does not pay for it.
        threading.Thread(target=self._machine_profile, daemon=True).start()
        # Start periodic Adaptive Brain consolidation scheduler (runs initial warm sync off-thread).
        self.brain.start_scheduler(initial_delay_sec=1.5)

    @property
    def _backend_notes(self) -> List[str]:
        notes = getattr(self._tls_backend_notes, "notes", None)
        if notes is None:
            notes = []
            self._tls_backend_notes.notes = notes
        return notes

    @_backend_notes.setter
    def _backend_notes(self, value: List[str]) -> None:
        self._tls_backend_notes.notes = list(value)

    # ── Context briefing: what every AI backend is told before the first request ──
    def _machine_profile(self) -> str:
        """One-line-per-fact description of this machine, gathered once per session."""
        if self._machine_profile_cache is not None:
            return self._machine_profile_cache
        t = self.toolkit.get_system_telemetry()
        lines = [
            f"- Host `{t.get('hostname', 'localhost')}`, {t.get('distro', 'Linux')}, kernel {t.get('os', '')}",
            f"- {t.get('cpu_cores', '?')} CPU cores, {t.get('ram_total_gb', '?')} GB RAM, "
            f"home disk {t.get('disk_percent', '?')}% used of {t.get('disk_total_gb', '?')} GB",
        ]
        gpu = ""
        if shutil.which("nvidia-smi"):
            try:
                gpu = subprocess.run(
                    ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
                    capture_output=True, text=True, timeout=4,
                ).stdout.strip().replace("\n", "; ")
            except Exception:
                gpu = ""
        if gpu:
            lines.append(f"- GPU: {gpu}")
        shell = os.path.basename(config.get_env("SHELL", "") or "bash")
        desktop = config.get_env("XDG_CURRENT_DESKTOP", "") or ""
        session = config.get_env("XDG_SESSION_TYPE", "") or ""
        lines.append(
            f"- User `{config.get_env('USER', '')}`, home `{Path.home()}`, login shell `{shell}` "
            f"(rc file `~/.{shell}rc`)" + (f", desktop {desktop} on {session}" if desktop else "")
        )
        present = [
            n for n in (
                "apt", "snap", "flatpak", "docker", "uv", "pipx", "pip3", "node", "npm",
                "git", "ollama", "code", "pkexec",
            ) if shutil.which(n)
        ]
        if present:
            lines.append(f"- Available tools: {', '.join(present)}")
        self._machine_profile_cache = "\n".join(lines)
        return self._machine_profile_cache

    def _is_live_mode_active(self) -> bool:
        return bool(
            self.config.data.get("live_mode", {}).get("enabled", False)
            or self.config.data.get("voice", {}).get("enabled", False)
        )

    def _should_append_live_response_tag(self) -> bool:
        return self._is_live_mode_active() and should_speak_live_action(
            self.config.data, "speak_completions"
        )

    def _build_agy_launch_spec(
        self,
        resume_conv_id: str = "",
        *,
        live_direct: Optional[bool] = None,
    ) -> Optional[AgyLaunchSpec]:
        if not self.agy_bin or not os.path.exists(self.agy_bin):
            return None
        active_cwd = self.memory.get("cwd", str(Path.home()))
        if not os.path.isdir(active_cwd):
            active_cwd = str(Path.home())
        skip_perms = bool(
            self.config.is_all_permissions_approved() or not self.config.requires_manual_review()
        )
        live_active = self._is_live_mode_active()
        eff_live_direct = (
            bool(live_active and direct_execute_enabled(self.config.data))
            if live_direct is None
            else bool(live_direct)
        )
        thinking = resolve_thinking_level(self.config.data, live_mode=live_active)
        effort = resolve_cli_effort(thinking)
        model = resolve_agy_model(self.config.data)
        return AgyLaunchSpec(
            agy_bin=str(self.agy_bin),
            cwd=active_cwd,
            skip_permissions=skip_perms,
            model=model,
            effort=effort,
            resume_conv_id=resume_conv_id,
            disable_slash_commands=True,
            live_direct=eff_live_direct,
            live_mode=bool(live_active or eff_live_direct),
        )

    def _agy_mode_key(self, *, live_direct: Optional[bool] = None) -> str:
        live_active = self._is_live_mode_active()
        eff_direct = (
            bool(live_active and direct_execute_enabled(self.config.data))
            if live_direct is None
            else bool(live_direct)
        )
        return "live" if (live_active or eff_direct) else "chat"

    def warm_antigravity_session(self) -> bool:
        """Pre-warm the persistent Antigravity CLI session off-thread for fast Live Mode dispatch."""
        agent_cfg = self.config.data.get("agent", {})
        if not bool(agent_cfg.get("warm_session", True)):
            return False
        if HAS_ANTIGRAVITY_SDK and bool(agent_cfg.get("use_antigravity_sdk", True)):
            return False
        if not bool(agent_cfg.get("use_agy_cli_fallback", True)):
            return False
        prev_conv_id = str(self.memory.get("agy_conversation_id", "") or "")
        last_used = float(self.memory.get("agy_conversation_ts", 0) or 0)
        prev_mode = str(self.memory.get("agy_conversation_mode", "") or "")
        mode_ok = not prev_mode or prev_mode == self._agy_mode_key()
        resumable = bool(prev_conv_id) and mode_ok and (time.time() - last_used) < AGY_SESSION_MAX_IDLE_SEC
        spec = self._build_agy_launch_spec(resume_conv_id=prev_conv_id if resumable else "")
        if spec is None:
            return False
        return self._warm_agy.prewarm_async(spec)

    def shutdown(self) -> None:
        """Stop persistent warm Antigravity runtime sessions and background schedulers cleanly."""
        try:
            self.brain.stop_scheduler()
            sched_t = getattr(self.brain, "_scheduler_thread", None)
            if sched_t is not None and sched_t.is_alive():
                sched_t.join(timeout=0.5)
        except Exception:
            pass
        try:
            self._warm_agy.shutdown()
        except Exception:
            pass
        try:
            self._warm_sdk.shutdown()
        except Exception:
            pass
        try:
            self.desktop_agent.shutdown()
        except Exception:
            pass

    def set_tchiko_response_callback(
        self, callback: Optional[Callable[[TchikoResponse], None]]
    ) -> None:
        """Register a listener notified immediately when `<tchiko_response>` finishes streaming."""
        self._on_tchiko_response = callback

    def _capture_tchiko_response(self, resp: TchikoResponse) -> None:
        turn_capture = _ACTIVE_TURN_CAPTURE.get()
        if turn_capture is not None:
            turn_capture(resp)
            return
        self.last_tchiko_response = resp
        cb = self._on_tchiko_response
        if cb is not None:
            try:
                cb(resp)
            except Exception:
                pass

    def _build_context_brief(
        self,
        include_history: bool = True,
        prompt_hint: str = "",
        *,
        live_direct: bool = False,
    ) -> str:
        """Persona + machine facts + user memory + matching Experiences + working rules."""
        if live_direct:
            exec_mode = detect_execution_mode(prompt_hint)
            parts: List[str] = [
                "You are Tchiko, an autonomous Ubuntu Linux companion and sysadmin agent.",
                f"Current working directory: `{self.memory.get('cwd', str(Path.home()))}`",
            ]
            if self._machine_profile_cache:
                parts.append("This machine:\n" + self._machine_profile_cache)
            parts.append(
                "[LIVE MODE FAST EXECUTION]: Execute the user's spoken order immediately end-to-end "
                "using the fastest safe approach (CLI/bash first; `<desktop goal=\"...\" />` only for "
                "open GUI elements; `<screen question=\"...\" />` for screen queries). Do not ask "
                "clarifying questions unless blocked by missing input or dangerous ambiguity. Keep your "
                "final reply brief."
            )
            if self._should_append_live_response_tag():
                parts.append(LIVE_RESPONSE_TAG_INSTRUCTION)
            if exec_mode == "cli":
                parts.append(
                    "[LIVE MODE EXECUTION DIRECTIVE]: The user explicitly requested command-line execution. "
                    "Use shell/CLI commands only (e.g. bash); do NOT use visual mouse/cursor control."
                )
            elif should_use_virtual_red_cursor(self.config.data):
                parts.append(
                    "[LIVE DESKTOP POINTER]: Tchiko drives a red second cursor overlay (VirtualRedCursor). "
                    "Do NOT run xdotool, ydotool, wmctrl mouse moves, pyautogui, or other CLI pointer tools — "
                    "those steal the user's system cursor. Always use `<desktop goal=\"...\" />` so Tchiko's "
                    "red companion cursor moves and clicks while the user's normal pointer stays put."
                )
            return "\n\n".join(parts)

        persona = (self.config.data.get("agent", {}).get("system_instructions", "") or "").strip()
        parts = []
        if persona:
            parts.append(persona)
        parts.append("This machine:\n" + self._machine_profile())
        parts.append(f"Current working directory: `{self.memory.get('cwd', str(Path.home()))}`")
        notes = self.memory.get("notes", {})
        if notes:
            parts.append(
                "Things the user asked you to remember:\n"
                + "\n".join(f"- {k}: {v}" for k, v in notes.items())
            )
        try:
            brain_ctx = self.brain.build_prompt_context(prompt_hint)
            if brain_ctx:
                parts.append(brain_ctx)
        except Exception:
            pass
        if prompt_hint:
            matched_exps = self.experiences.match_experiences(prompt_hint, max_matches=3)
            if matched_exps:
                exp_lines = [
                    f"- `{e.slug}` (v{e.version}, {e.maturity}, script `{e.script_path}`): {e.description} "
                    f"(params: {json.dumps(e.parameters)})"
                    for e in matched_exps
                ]
                parts.append(
                    "Learned Python Experiences available for this request:\n" + "\n".join(exp_lines)
                )
        if include_history:
            # history[-1] is the request being handled right now, so leave it out.
            earlier = self.memory.get("history", [])[:-1][-4:]
            if earlier:
                parts.append(
                    "Earlier in this chat (for continuity; may be unrelated to the new request):\n"
                    + "\n".join(
                        f"- {t.get('role', 'user')}: {' '.join(str(t.get('content', '')).split())[:280]}"
                        for t in earlier
                    )
                )
        # Inject per-session Mem0 memories for the active chat window
        try:
            recent_user = ""
            for turn in reversed(self.memory.get("history", [])):
                if turn.get("role") == "user":
                    recent_user = str(turn.get("content") or "")
                    break
            recalled = self.sessions.search_memories(self.active_session_id, recent_user or "recent context", limit=5)
            if recalled:
                mem_lines = "\n".join(f"- {f}" for f in recalled)
                parts.append(f"## Chat Session Memory (Mem0 · {self.sessions.backend_name})\n{mem_lines}")
        except Exception:
            pass
        parts.append(OPERATING_RULES)
        if self._is_live_mode_active():
            exec_mode = detect_execution_mode(prompt_hint)
            if self._should_append_live_response_tag():
                parts.append(LIVE_RESPONSE_TAG_INSTRUCTION)
            else:
                parts.append(
                    "[LIVE MODE FAST EXECUTION]: Silent action mode is active. Execute immediately with the "
                    "fastest approach, skip narration tags, and keep your final reply brief."
                )
            if exec_mode == "cli":
                parts.append(
                    "[LIVE MODE EXECUTION DIRECTIVE]: The user explicitly requested command-line execution. "
                    "Use shell/CLI commands only (e.g. bash); do NOT use visual mouse/cursor control."
                )
            elif should_use_virtual_red_cursor(self.config.data):
                parts.append(
                    "[LIVE DESKTOP POINTER]: Tchiko drives a red second cursor overlay (VirtualRedCursor). "
                    "Do NOT run xdotool, ydotool, wmctrl mouse moves, pyautogui, or other CLI pointer tools — "
                    "those steal the user's system cursor. Always use `<desktop goal=\"...\" />` so Tchiko's "
                    "red companion cursor moves and clicks while the user's normal pointer stays put."
                )
        return "\n\n".join(parts)

    def set_desktop_callbacks(
        self,
        on_active: Optional[Callable[[bool, str], None]] = None,
        on_narrate: Optional[Callable[[str], None]] = None,
    ) -> None:
        """Register UI/voice callbacks for live Visual Desktop Control."""
        self._on_desktop_active = on_active
        self._on_desktop_narrate = on_narrate

    def stop_desktop_control(self) -> None:
        """Emergency stop for any active Visual Desktop Control session."""
        self.desktop_agent.cancel()

    def new_session(self, title: str = "New chat") -> str:
        """Create a fresh chat session with its own isolated Mem0 memory."""
        cwd = str(self.memory.get("cwd") or Path.home())
        sess = self.sessions.create_session(title=title, cwd=cwd)
        with self._memory_lock:
            self.active_session_id = sess.session_id
            self.memory["active_session_id"] = sess.session_id
            self.memory["agy_conversation_id"] = ""
            self.memory["agy_conversation_ts"] = 0
            self.memory["history"] = []
            self.memory["pending_task"] = None
            self.memory["last_suggested_command"] = ""
            self._save_memory()
        self._warm_agy.reset()
        self._warm_sdk.reset()
        return sess.session_id

    def switch_session(self, session_id: str) -> List[Dict[str, Any]]:
        """Switch to a previous chat session, restoring its transcript, cwd, and Mem0 memory scope."""
        sess = self.sessions.get_session(session_id)
        if sess is None:
            return []
        msgs = self.sessions.get_messages(session_id)
        with self._memory_lock:
            self.active_session_id = session_id
            self.memory["active_session_id"] = session_id
            if sess.cwd and os.path.isdir(sess.cwd):
                self.memory["cwd"] = sess.cwd
            self.memory["agy_conversation_id"] = ""
            self.memory["agy_conversation_ts"] = 0
            self.memory["pending_task"] = None
            self.memory["history"] = [
                {"role": m["role"], "content": m["content"][:1200], "ts": int(m["ts"])}
                for m in msgs[-24:]
            ]
            self._save_memory()
        self._warm_agy.reset()
        self._warm_sdk.reset()
        return msgs

    def reset_conversation(self) -> None:
        """Start a fresh chat session (previous chat & its Mem0 memory remain saved in the sidebar)."""
        self.new_session()

    def _resolve_user_path(self, raw_path: str) -> str:
        """Expand `~` and `$VARS`, and anchor relative paths to the agent's working directory."""
        expanded = os.path.expanduser(os.path.expandvars(raw_path.strip().strip("'\"")))
        if not os.path.isabs(expanded):
            expanded = os.path.join(self.memory.get("cwd", str(Path.home())), expanded)
        return os.path.normpath(expanded)

    @staticmethod
    def _looks_like_direct_shell_command(prompt: str) -> bool:
        """True only when the prompt is unmistakably a shell command, not a sentence starting with one."""
        tokens = prompt.strip().split()
        if not tokens or tokens[0] not in DIRECT_SHELL_COMMANDS or prompt.strip().endswith("?"):
            return False
        if len(tokens) == 1:
            return True
        subcommands = DIRECT_SHELL_SUBCOMMANDS.get(tokens[0])
        if subcommands is not None:
            return tokens[1] in subcommands or tokens[1].startswith("-")
        return any(tok[0] in "-/~." or "." in tok for tok in tokens[1:])

    def _load_memory(self) -> Dict[str, Any]:
        default_mem: Dict[str, Any] = {
            "cwd": str(Path.home()),
            "last_command": "",
            "last_output": "",
            "last_artifact_path": "",
            "last_artifact_content": "",
            "notes": {},
            "history": [],
        }
        if MEMORY_FILE.exists():
            try:
                loaded = json.loads(MEMORY_FILE.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    default_mem.update(loaded)
            except Exception:
                pass
        if not os.path.isdir(default_mem.get("cwd", "")):
            default_mem["cwd"] = str(Path.home())
        return default_mem

    def _save_memory(self) -> None:
        with self._memory_lock:
            try:
                MEMORY_FILE.parent.mkdir(parents=True, exist_ok=True)
                # Keep last 24 conversation turns
                if len(self.memory.get("history", [])) > 24:
                    self.memory["history"] = self.memory["history"][-24:]
                tmp = MEMORY_FILE.with_name(f".{MEMORY_FILE.name}.{os.getpid()}.{threading.get_ident()}.tmp")
                tmp.write_text(json.dumps(self.memory, indent=2), encoding="utf-8")
                os.replace(tmp, MEMORY_FILE)
            except Exception:
                pass

    def record_turn(self, role: str, content: str) -> None:
        with self._memory_lock:
            hist = self.memory.setdefault("history", [])
            hist.append({"role": role, "content": content[:1200], "ts": int(time.time())})
            self._save_memory()

    def active_task_count(self) -> int:
        with self._memory_lock:
            return len(self._active_tasks)

    def list_active_tasks(self) -> List[Dict[str, Any]]:
        with self._memory_lock:
            now = time.monotonic()
            return [
                {
                    "id": tid,
                    "prompt": info["prompt"],
                    "elapsed_sec": round(now - info["started"], 1),
                }
                for tid, info in self._active_tasks.items()
            ]

    @staticmethod
    def copy_to_system_clipboard(text: str) -> bool:
        """Copy text to X11/Wayland clipboard if possible."""
        if not text:
            return False
        for cmd in (
            ["xclip", "-selection", "clipboard"],
            ["xsel", "--clipboard", "--input"],
            ["wl-copy"],
        ):
            if shutil.which(cmd[0]):
                try:
                    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, close_fds=True)
                    proc.communicate(input=text.encode("utf-8"), timeout=2)
                    return proc.returncode == 0
                except Exception:
                    pass
        return False

    def get_engine_status_label(self) -> str:
        """Return a concise description of the active Antigravity runtime."""
        sdk_status = "Antigravity Python SDK" if HAS_ANTIGRAVITY_SDK else "Tchiko Autonomous Linux Engine"
        agy_status = " + agy CLI" if self.agy_bin else ""
        perms = "ALL PERMISSIONS GRANTED" if self.config.is_all_permissions_approved() else "REVIEW MODE"
        return f"{sdk_status}{agy_status} • {perms}"

    def process_prompt_async(
        self,
        prompt: str,
        on_thought: Callable[[str], None],
        on_tool_call: Callable[[str, str], None],
        on_token: Callable[[str], None],
        on_complete: Callable[[str], None],
        on_state_change: Callable[[str], None],
        on_approval_needed: Optional[Callable[[str, Callable[[], None], Callable[[], None]], None]] = None,
        on_clarification_needed: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_experience_event: Optional[Callable[[str, Dict[str, Any]], None]] = None,
        on_phase: Optional[Callable[[str, str], None]] = None,
        *,
        live_direct: bool = False,
        on_tchiko_response: Optional[Callable[[TchikoResponse], None]] = None,
    ) -> None:
        """Run prompt handling on a background thread with streaming UI callbacks."""
        if not (prompt or "").strip():
            on_state_change("idle")
            on_complete("")
            return

        def _worker() -> None:
            sid_for_task = self.active_session_id
            completed = False
            with self._memory_lock:
                self._task_seq += 1
                tid = self._task_seq
                self._active_tasks[tid] = {"prompt": prompt.strip()[:120], "started": time.monotonic()}
            try:
                user_text = prompt.strip()
                self.sessions.append_message(sid_for_task, "user", user_text)
                turn_captured_resp: Optional[TchikoResponse] = None
                turn_capture_lock = threading.Lock()

                def _capture_for_this_turn(resp: TchikoResponse) -> None:
                    nonlocal turn_captured_resp
                    with turn_capture_lock:
                        turn_captured_resp = resp
                    self.last_tchiko_response = resp
                    cb = on_tchiko_response if on_tchiko_response is not None else self._on_tchiko_response
                    if cb is not None:
                        try:
                            cb(resp)
                        except Exception:
                            pass

                def _wrapped_complete(final_text: str) -> None:
                    nonlocal completed
                    parsed_resp = parse_tchiko_response_tag(final_text)
                    with turn_capture_lock:
                        already_captured = turn_captured_resp is not None
                    if parsed_resp is not None and not already_captured:
                        _capture_for_this_turn(parsed_resp)
                    final_text = strip_tchiko_response_tags(final_text)
                    self.record_turn("assistant", final_text)
                    self.sessions.append_message(sid_for_task, "assistant", final_text)
                    # Store distilled per-session Mem0 memory off-thread (0ms added latency)
                    threading.Thread(
                        target=self.sessions.add_turn_memory,
                        args=(sid_for_task, user_text, final_text),
                        daemon=True,
                        name="tchiko-mem0-add",
                    ).start()
                    # Feed live interaction signal into the Adaptive Brain (0ms added latency)
                    try:
                        matched_sk = [s.name for s in self.skills.match_skills(user_text, max_matches=2)]
                        self.brain.record_interaction(
                            user_prompt=user_text,
                            assistant_reply=final_text,
                            mode="chat",
                            matched_skills=matched_sk,
                        )
                    except Exception:
                        pass
                    suggested = extract_suggested_command(final_text)
                    if suggested:
                        with self._memory_lock:
                            self.memory["last_suggested_command"] = suggested
                            self._save_memory()
                    completed = True
                    on_complete(final_text)

                # Allow up to 4 concurrent tasks in parallel (bounded by semaphore)
                with self._task_semaphore:
                    self.record_turn("user", user_text)
                    self._backend_notes = []
                    ctx_tok = _ACTIVE_TURN_CAPTURE.set(_capture_for_this_turn)
                    try:
                        asyncio.run(
                            self._handle_prompt(
                                user_text,
                                on_thought,
                                on_tool_call,
                                on_token,
                                _wrapped_complete,
                                on_state_change,
                                on_approval_needed,
                                on_clarification_needed,
                                on_experience_event,
                                on_phase,
                                live_direct=live_direct,
                            )
                        )
                    finally:
                        _ACTIVE_TURN_CAPTURE.reset(ctx_tok)
            except Exception as exc:
                on_state_change("alert")
                on_token(f"\n⚠️ Error: {exc}\n")
                if not completed:
                    completed = True
                    on_complete(f"Error: {exc}")
            finally:
                with self._memory_lock:
                    self._active_tasks.pop(tid, None)

        thread = threading.Thread(target=_worker, daemon=True)
        thread.start()

    async def _handle_prompt(
        self,
        prompt: str,
        on_thought: Callable[[str], None],
        on_tool_call: Callable[[str, str], None],
        on_token: Callable[[str], None],
        on_complete: Callable[[str], None],
        on_state_change: Callable[[str], None],
        on_approval_needed: Optional[Callable[[str, Callable[[], None], Callable[[], None]], None]],
        on_clarification_needed: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_experience_event: Optional[Callable[[str, Dict[str, Any]], None]] = None,
        on_phase: Optional[Callable[[str, str], None]] = None,
        *,
        live_direct: bool = False,
    ) -> None:
        if not (prompt or "").strip():
            on_state_change("idle")
            on_complete("")
            return
        with self._memory_lock:
            if len(self._active_tasks) <= 1:
                self.last_tchiko_response = None
        on_state_change("thinking")

        # 1. Check built-in Slash Commands (/doctor, /experiences, /learn, /memory, /sysinfo, /run, etc.)
        slash_handled = await self._try_handle_slash_commands(
            prompt,
            on_thought,
            on_tool_call,
            on_token,
            on_complete,
            on_state_change,
            on_approval_needed,
            on_experience_event=on_experience_event,
            live_direct=live_direct,
        )
        if slash_handled:
            return

        if not live_direct:
            # 1B. Humanized Conversation & Clarification Gate (casual chat, pending clarification, anaphora, ambiguity)
            ask_ambig = bool(self.config.data.get("learning", {}).get("ask_before_ambiguous", True))
            conv = self.conversation.analyze(prompt, self.memory, ask_before_ambiguous=ask_ambig)

            if conv.kind == "casual_chat":
                live_reply: Optional[str] = None
                live_enabled = bool(
                    self.config.data.get("live_mode", {}).get("enabled", False)
                    or self.config.data.get("voice", {}).get("enabled", False)
                )
                if live_enabled:
                    from .voice_engine import TchikoVoiceEngine

                    ve = TchikoVoiceEngine(self.config)
                    live_reply = await asyncio.to_thread(
                        ve.stream_casual_reply,
                        prompt,
                        on_token,
                        self.memory.get("history", []),
                        1.5,
                    )
                if live_reply:
                    on_state_change("happy")
                    on_complete(live_reply)
                    return
                await self._stream_markdown(conv.reply_text, on_token)
                on_state_change("happy")
                on_complete(conv.reply_text)
                return

            if conv.kind == "cancel_pending":
                self.memory["pending_task"] = None
                self._save_memory()
                await self._stream_markdown(conv.reply_text, on_token)
                on_state_change("idle")
                on_complete(conv.reply_text)
                return

            if conv.kind == "needs_clarification" and conv.clarification is not None:
                clar = conv.clarification
                self.memory["pending_task"] = PendingTask(
                    id=clar.id,
                    original_prompt=clar.original_prompt or prompt,
                    question=clar.question,
                    options=list(clar.options),
                    context=clar.context,
                ).to_dict()
                self._save_memory()
                if on_phase is not None:
                    on_phase("ASK_USER", clar.question[:120])
                md = clar.format_markdown()
                await self._stream_markdown(md, on_token)
                if on_clarification_needed is not None:
                    try:
                        on_clarification_needed(clar.to_dict())
                    except Exception:
                        pass
                on_state_change("thinking")
                on_complete(md)
                return

            if conv.kind == "anaphora_command" and conv.suggested_command:
                on_thought(f"Resolved reference to suggested command: `{conv.suggested_command}`")
                await self._run_and_report(
                    f"Running the suggested command (`{conv.suggested_command}`):",
                    conv.suggested_command,
                    on_thought,
                    on_tool_call,
                    on_token,
                    on_complete,
                    on_state_change,
                    on_approval_needed,
                )
                return

            if conv.kind == "clarification_reply":
                self.memory["pending_task"] = None
                self._save_memory()
                prompt = conv.resolved_prompt
                on_thought("Merged your clarification into the pending task; proceeding...")
                # Check if the user selected a built-in slash shortcut inside the option text
                m_slash_opt = re.search(r"(/[a-z][a-z0-9_-]*)", prompt.splitlines()[-1].lower())
                if m_slash_opt and m_slash_opt.group(1) in ("/doctor", "/procs", "/net", "/disk", "/gpu", "/experiences"):
                    if await self._try_handle_slash_commands(
                        m_slash_opt.group(1),
                        on_thought,
                        on_tool_call,
                        on_token,
                        on_complete,
                        on_state_change,
                        on_approval_needed,
                        on_experience_event=on_experience_event,
                    ):
                        return

            # 2. Check Contextual Memory & Follow-up Actions ("copy it", "remember ...", "cd ...")
            context_handled = await self._try_contextual_followup(
                prompt,
                on_thought,
                on_tool_call,
                on_token,
                on_complete,
                on_state_change,
                on_approval_needed,
            )
            if context_handled:
                return

            # 3. Check Autonomous Natural-Language Linux Action Planner (SSH keys, Doctor, Ports, Files, DevOps)
            action_handled = await self._try_autonomous_linux_action(
                prompt,
                on_thought,
                on_tool_call,
                on_token,
                on_complete,
                on_state_change,
                on_approval_needed,
            )
            if action_handled:
                return

            # 3B. A prompt that is plainly a shell command ("df -h", "git status") runs instantly
            #     instead of waiting on an AI backend to decide to run it.
            if self._looks_like_direct_shell_command(prompt):
                await self._execute_command_with_policy(
                    prompt,
                    on_thought,
                    on_tool_call,
                    on_token,
                    on_complete,
                    on_state_change,
                    on_approval_needed,
                )
                return

        # 3C. Live Mode mouse/GUI goals use Tchiko's red cursor + local vision,
        # not a fresh Antigravity spawn (that path hijacks the system pointer).
        if self._is_live_mode_active() and detect_execution_mode(prompt) == "mouse":
            on_thought("Using Tchiko's red companion cursor…")
            on_state_change("executing")
            on_tool_call("desktop_control", f"{{'goal': {prompt!r}}}")
            cancel_seq = self.desktop_agent._cancel_seq
            dres = await asyncio.to_thread(
                self.desktop_agent.run_goal,
                prompt,
                lambda _i, _k, n: self._on_desktop_narrate and n and self._on_desktop_narrate(n),
                self._on_desktop_active,
                cancel_seq=cancel_seq,
            )
            await self._stream_markdown(dres.output, on_token)
            on_state_change("happy" if dres.ok else "alert")
            on_complete(dres.output)
            return

        # 3D. Live Mode deterministic app/URL launch before SDK/agy (keeps live_direct=False SDK path intact)
        if live_direct and detect_execution_mode(prompt) != "mouse":
            smart_launch = try_smart_app_or_url_launch(prompt)
            if smart_launch is not None:
                _narr, argv = smart_launch
                on_thought(f"Fast-launching via CLI (`{' '.join(argv)}`)...")
                on_state_change("executing")
                on_tool_call("run_shell_command", f"{{'command': {' '.join(argv)!r}}}")
                cancel_seq = self.desktop_agent._cancel_seq
                res = await asyncio.to_thread(
                    self.desktop_agent.run_goal,
                    prompt,
                    None,
                    self._on_desktop_active,
                    cancel_seq=cancel_seq,
                )
                await self._stream_markdown(res.output, on_token)
                on_state_change("happy" if res.ok else "alert")
                on_complete(res.output)
                return

        # 4. If Google Antigravity Python SDK is installed & enabled, run via SDK!
        if HAS_ANTIGRAVITY_SDK and self.config.data.get("agent", {}).get("use_antigravity_sdk", True):
            agent_cfg = self.config.data.get("agent", {})
            live_active = self._is_live_mode_active()
            all_perms = self.config.is_all_permissions_approved()
            caps_enabled = all_perms or (
                self.config.data.get("permissions", {}).get("tool_execution_policy") == "always-proceed"
            )
            thinking_lvl = resolve_thinking_level(self.config.data, live_mode=live_active)
            sdk_model = resolve_agy_model(self.config.data)
            use_warm_sdk = bool(agent_cfg.get("warm_session", True))
            on_thought(
                f"Dispatching via warm Google Antigravity SDK (thinking={thinking_lvl})..."
                if use_warm_sdk
                else f"Initializing Google Antigravity SDK (thinking={thinking_lvl})..."
            )
            exec_mode = detect_execution_mode(prompt)
            sys_instructions = self._build_context_brief(prompt_hint=prompt, live_direct=live_direct)
            if exec_mode == "cli":
                if "[LIVE MODE EXECUTION DIRECTIVE]" not in sys_instructions:
                    sys_instructions += (
                        "\n\n[LIVE MODE EXECUTION DIRECTIVE]: The user explicitly requested command-line execution. "
                        "Use shell/CLI commands only (e.g. bash); do NOT use visual mouse/cursor control."
                    )
            else:
                sys_instructions += (
                    "\n\n[LIVE MODE FAST-ACTION ROUTING]: You are running in Tchiko Live Mode with both CLI/bash "
                    "and visual desktop control (<desktop goal=\"...\" />) + live screen vision (<screen question=\"...\" />). "
                    "ALWAYS choose the FASTEST approach:\n"
                    "- For opening apps or navigating to websites (e.g. 'open firefox and navigate to facebook'), "
                    "use a fast non-blocking CLI command (e.g. `nohup firefox https://www.facebook.com >/dev/null 2>&1 &` or `xdg-open`) "
                    "instead of slow mouse clicking.\n"
                    "- Use <desktop goal=\"...\" /> ONLY when the task requires interacting with an already-open GUI element.\n"
                    "- Use <screen question=\"...\" /> when the user asks what is on their screen."
                )

            sdk_config = build_sdk_config(
                system_instructions=sys_instructions,
                caps_enabled=caps_enabled,
                thinking_level=thinking_lvl,
                model_name=sdk_model,
                local_config_cls=LocalAgentConfig,
                capabilities_cls=CapabilitiesConfig,
            )
            ask_filter = AskUserStreamFilter()
            turn_capture = _ACTIVE_TURN_CAPTURE.get() or self._capture_tchiko_response
            resp_filter = TchikoResponseStreamFilter(on_response=turn_capture)
            sdk_reply = ""
            ran_warm = False
            if use_warm_sdk:
                fingerprint = (
                    self.active_session_id,
                    str(self.memory.get("cwd", "")),
                    bool(caps_enabled),
                    bool(live_active),
                    bool(live_direct),
                    thinking_lvl,
                    sdk_model,
                    exec_mode,
                )

                warm_emitted = False

                def _on_warm_tok(tok_str: str) -> None:
                    nonlocal warm_emitted
                    warm_emitted = True
                    visible_chunk = resp_filter.feed(ask_filter.feed(tok_str))
                    if visible_chunk:
                        on_token(visible_chunk)

                ran_warm, warm_text, warm_err = await asyncio.to_thread(
                    self._warm_sdk.try_run_turn,
                    fingerprint=fingerprint,
                    sdk_config=sdk_config,
                    prompt=prompt,
                    on_thought=on_thought,
                    on_tool_call=on_tool_call,
                    on_token_raw=_on_warm_tok,
                    on_state_change=on_state_change,
                )
                if ran_warm and (warm_err is None or (warm_emitted and (warm_text or "").strip())):
                    sdk_reply = warm_text
                    rem_chunk = resp_filter.feed(ask_filter.flush()) + resp_filter.flush()
                    if rem_chunk:
                        on_token(rem_chunk)
                    if warm_err is not None:
                        err_note = f"\n\n⚠️ **The agent stopped before finishing:** {warm_err}\n"
                        on_token(err_note)
                        sdk_reply = (sdk_reply + err_note).strip()
                elif ran_warm and warm_err is not None:
                    on_thought(f"Warm SDK session reset ({warm_err}); retrying cleanly...")
                    ran_warm = False

            if not ran_warm:
                full_text: list[str] = []
                ask_filter = AskUserStreamFilter()
                turn_capture = _ACTIVE_TURN_CAPTURE.get() or self._capture_tchiko_response
                resp_filter = TchikoResponseStreamFilter(on_response=turn_capture)
                async with Agent(sdk_config) as agent:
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

                    async for token in response:
                        tok_str = str(token)
                        full_text.append(tok_str)
                        visible_chunk = resp_filter.feed(ask_filter.feed(tok_str))
                        if visible_chunk:
                            on_token(visible_chunk)

                    rem_chunk = resp_filter.feed(ask_filter.flush()) + resp_filter.flush()
                    if rem_chunk:
                        on_token(rem_chunk)

                    await asyncio.gather(thought_task, tool_task, return_exceptions=True)

                sdk_reply = "".join(full_text)
            # Execute any <desktop .../> or <screen .../> action tags chosen by the Antigravity SDK
            sdk_actions = [
                a for a in self._extract_tool_actions(sdk_reply) if a.get("tool") in ("desktop", "screen")
            ]
            if sdk_actions:
                sdk_reply = re.sub(
                    r"(<screen[^>]*/?>|<desktop.*?</desktop>|<desktop[^>]*/?>)",
                    "",
                    sdk_reply,
                    flags=re.DOTALL | re.IGNORECASE,
                ).strip()
                extra_parts: list[str] = []
                for act in sdk_actions:
                    if act.get("tool") == "screen":
                        q = act.get("question") or "Describe what is on my screen."
                        on_tool_call("analyze_screen", f"{{'question': {q!r}}}")
                        live_jpg = (
                            self.desktop_agent.screen_stream.get_latest_jpeg(wait_sec=0.3)
                            if self.desktop_agent.screen_stream.is_running
                            else None
                        )
                        sres = await asyncio.to_thread(self.toolkit.analyze_screen, q, live_jpg)
                        extra_parts.append(sres.output)
                    elif act.get("tool") == "desktop":
                        dgoal = act.get("goal") or prompt
                        on_state_change("executing")
                        on_tool_call("desktop_control", f"{{'goal': {dgoal!r}}}")
                        cancel_seq = self.desktop_agent._cancel_seq
                        dres = await asyncio.to_thread(
                            self.desktop_agent.run_goal,
                            dgoal,
                            lambda _i, _k, n: self._on_desktop_narrate and n and self._on_desktop_narrate(n),
                            self._on_desktop_active,
                            cancel_seq=cancel_seq,
                        )
                        extra_parts.append(dres.output)
                if extra_parts:
                    extra_md = "\n\n" + "\n\n".join(extra_parts)
                    await self._stream_markdown(extra_md, on_token)
                    sdk_reply += extra_md

            sdk_clean, sdk_clar = await self._finalize_clarification_turn(
                raw_text=sdk_reply,
                original_prompt=prompt,
                on_token=on_token,
                on_clarification_needed=on_clarification_needed,
                on_phase=on_phase,
            )
            if sdk_clar is not None:
                on_state_change("thinking")
                on_complete(sdk_clean)
                return

            on_state_change("idle")
            on_complete(sdk_clean)
            return

        # 4A-Fallback: Deterministic instant app/URL launcher when Antigravity SDK is unavailable
        if not live_direct and detect_execution_mode(prompt) != "mouse":
            smart_launch = try_smart_app_or_url_launch(prompt)
            if smart_launch is not None:
                narr, argv = smart_launch
                on_thought(f"Fast-launching via CLI (`{' '.join(argv)}`)...")
                on_state_change("executing")
                on_tool_call("run_shell_command", f"{{'command': {' '.join(argv)!r}}}")
                cancel_seq = self.desktop_agent._cancel_seq
                res = await asyncio.to_thread(
                    self.desktop_agent.run_goal,
                    prompt,
                    None,
                    self._on_desktop_active,
                    cancel_seq=cancel_seq,
                )
                await self._stream_markdown(res.output, on_token)
                on_state_change("happy" if res.ok else "alert")
                on_complete(res.output)
                return

        # 4B. If Antigravity CLI (`agy`) is installed & enabled, run via `agy -p --output-format stream-json`!
        if self.agy_bin and self.config.data.get("agent", {}).get("use_agy_cli_fallback", True):
            extra_kw: Dict[str, Any] = {"live_direct": True} if live_direct else {}
            agy_handled = await self._run_agy_cli_stream_json(
                prompt,
                on_thought,
                on_tool_call,
                on_token,
                on_complete,
                on_state_change,
                on_clarification_needed=on_clarification_needed,
                on_experience_event=on_experience_event,
                on_phase=on_phase,
                **extra_kw,
            )
            if agy_handled:
                return

        # 5. Try Optional Gemini API / Local Ollama LLM with Resilient Do->Try/Catch->Verify Loop
        extra_llm_kw: Dict[str, Any] = {"live_direct": True} if live_direct else {}
        llm_reply = await self._try_external_llm_with_tools(
            prompt,
            on_thought,
            on_tool_call,
            on_token,
            on_complete,
            on_state_change,
            on_approval_needed,
            on_clarification_needed=on_clarification_needed,
            on_experience_event=on_experience_event,
            on_phase=on_phase,
            **extra_llm_kw,
        )
        if llm_reply:
            return

        # 6. Smart Shell Heuristic: if the prompt looks like a valid Linux command directly (e.g. "ls -la", "git status", "df -h", "uname -a")
        first_token = prompt.split()[0] if prompt.split() else ""
        if first_token in DIRECT_SHELL_COMMANDS:
            await self._execute_command_with_policy(
                prompt,
                on_thought,
                on_tool_call,
                on_token,
                on_complete,
                on_state_change,
                on_approval_needed,
            )
            return

        # 7. Helpful fallback with active context summary
        telemetry = self.toolkit.get_system_telemetry()
        cwd = self.memory.get("cwd", str(Path.home()))
        notes_count = len(self.memory.get("notes", {}))
        why = "\n".join(f"- {n}" for n in self._backend_notes) or "- No AI backend is configured."
        reply = (
            f"### ⚠️ I could not get an AI backend to answer that\n"
            f"{why}\n\n"
            f"### 🐾 Tchiko (`{telemetry['hostname']}`)\n"
            f"- **Working Dir:** `{cwd}` • **Memory Notes:** `{notes_count}`\n\n"
            f"These still work without an AI backend:\n"
            f"- **🔑 SSH & Remote Servers:** *\"create an ssh key for my hetzner server in OpenSSH format\"* or *\"add hetzner server 95.216.1.2 to ssh config\"*\n"
            f"- **🩺 System Doctor:** Type `/doctor` or *\"diagnose my system\"* for a 5-point Ubuntu health audit\n"
            f"- **⚙️ Ports & Processes:** *\"what is using port 8000\"*, *\"kill port 3000\"*, *\"what is eating my RAM\"*\n"
            f"- **📂 Files & Scaffolding:** *\"create a folder on Desktop named api and init git\"*, *\"find *.py in ~/Desktop\"*\n"
            f"- **🧠 Context & Memory:** *\"remember my hetzner ip is 95.216.10.20\"*, *\"copy it\"*, *\"retry\"*, or `/memory`\n"
            f"- **💻 Direct Bash:** Type `$ <command>` or `/run <command>`"
        )
        await self._stream_markdown(reply, on_token)
        on_state_change("alert")
        on_complete(reply)

    async def _try_contextual_followup(
        self,
        prompt: str,
        on_thought: Callable[[str], None],
        on_tool_call: Callable[[str, str], None],
        on_token: Callable[[str], None],
        on_complete: Callable[[str], None],
        on_state_change: Callable[[str], None],
        on_approval_needed: Optional[Callable[[str, Callable[[], None], Callable[[], None]], None]],
    ) -> bool:
        """Handle contextual follow-ups using Tchiko's persistent memory."""
        lower = prompt.lower().strip()

        # 1. "copy it" / "copy the key" / "copy last output"
        if lower in (
            "copy", "copy it", "copy that", "copy the key", "copy ssh key",
            "copy public key", "copy output", "copy last output",
        ):
            content = self.memory.get("last_artifact_content") or self.memory.get("last_output", "")
            if not content:
                msg = "⚠️ I don't have a recent key or command output in memory yet to copy."
            else:
                self.copy_to_system_clipboard(content)
                msg = (
                    f"### 📋 Copied to Clipboard!\n"
                    f"```text\n{content}\n```"
                )
            await self._stream_markdown(msg, on_token)
            on_state_change("happy")
            on_complete(msg)
            return True

        # 2. "retry" / "run it again" / "repeat"
        if lower in ("retry", "run it again", "run again", "repeat", "repeat last command"):
            last_cmd = self.memory.get("last_command", "")
            if not last_cmd:
                msg = "⚠️ No previous command recorded in memory yet."
                await self._stream_markdown(msg, on_token)
                on_state_change("idle")
                on_complete(msg)
                return True
            await self._run_and_report(
                f"Re-running previous command (`{last_cmd}`):",
                last_cmd,
                on_thought,
                on_tool_call,
                on_token,
                on_complete,
                on_state_change,
                on_approval_needed,
            )
            return True

        # 3. "where did you save it?" / "where is it?" / "show last file"
        if lower in ("where is it", "where is it?", "where did you save it", "where did you save it?", "show last file"):
            art_path = self.memory.get("last_artifact_path", "")
            art_content = self.memory.get("last_artifact_content", "")
            if art_path:
                msg = f"### 📍 Last Saved Artifact\n- **Path:** `{art_path}`\n"
                if art_content:
                    msg += f"```text\n{art_content}\n```"
            else:
                msg = f"📍 Current working directory is `{self.memory.get('cwd', str(Path.home()))}`."
            await self._stream_markdown(msg, on_token)
            on_state_change("idle")
            on_complete(msg)
            return True

        # 4. Change working directory: "cd <path>" or "go to <path>"
        m_cd = re.match(r"^(?:cd|go\s+to\s+folder|go\s+to|change\s+directory\s+to)\s+(.+)$", prompt.strip(), re.IGNORECASE)
        if m_cd:
            raw_target = m_cd.group(1).strip().strip("'\"")
            expanded = os.path.expanduser(raw_target)
            if not os.path.isabs(expanded):
                expanded = os.path.abspath(os.path.join(self.memory.get("cwd", str(Path.home())), expanded))
            if os.path.isdir(expanded):
                self.memory["cwd"] = expanded
                self._save_memory()
                res = self.toolkit.list_directory(expanded)
                msg = f"### 📂 Changed Working Directory to `{expanded}`\n```text\n{res.output}\n```"
                await self._stream_markdown(msg, on_token)
                on_state_change("happy")
                on_complete(msg)
            else:
                msg = f"⚠️ Directory does not exist: `{expanded}`"
                await self._stream_markdown(msg, on_token)
                on_state_change("alert")
                on_complete(msg)
            return True

        # 5. Persistent user notes: "remember that <key> is <val>" or "remember <note>"
        m_rem = re.match(r"^(?:tchiko\s+)?remember\s+(?:that\s+)?(.+)$", prompt.strip(), re.IGNORECASE)
        if m_rem:
            note_text = m_rem.group(1).strip()
            notes = self.memory.setdefault("notes", {})
            if " is " in note_text:
                k, v = note_text.split(" is ", 1)
                notes[k.strip()] = v.strip()
            else:
                notes[f"note_{len(notes) + 1}"] = note_text
            self._save_memory()
            msg = (
                f"### 🧠 Saved to Tchiko Memory!\n"
                f"- **Remembered:** `{note_text}`\n"
                f"- Type `/memory` anytime to inspect or clear your saved notes."
            )
            await self._stream_markdown(msg, on_token)
            on_state_change("happy")
            on_complete(msg)
            return True

        if any(q in lower for q in ("what do you remember", "show memory", "my notes")):
            return await self._try_handle_slash_commands(
                "/memory", on_thought, on_tool_call, on_token, on_complete, on_state_change, on_approval_needed
            )

        return False

    async def _try_autonomous_linux_action(
        self,
        prompt: str,
        on_thought: Callable[[str], None],
        on_tool_call: Callable[[str, str], None],
        on_token: Callable[[str], None],
        on_complete: Callable[[str], None],
        on_state_change: Callable[[str], None],
        on_approval_needed: Optional[Callable[[str, Callable[[], None], Callable[[], None]], None]],
    ) -> bool:
        """Parse single or multi-step natural-language Linux tasks and execute them directly on Ubuntu."""
        lower = prompt.lower()

        # ── A0. ANTIGRAVITY CODE IDE / VSCODE / APP CRASH DOCTOR & AUTO-HEAL ──
        if any(k in lower for k in ("antigravity", "agy", "code ide", "vscode", "vs code", "claude-desktop", "claude desktop")) and any(
            w in lower for w in ("crash", "crashing", "not working", "fix", "broken", "error", "won't start", "why")
        ):
            return await self._run_ide_crash_doctor(
                prompt, on_thought, on_tool_call, on_token, on_complete, on_state_change
            )

        # ── A1. APPLICATION & SYSTEM PACKAGE UPDATE / UPGRADE ─────────────────
        if any(w in lower for w in ("update", "upgrade", "reinstall")):
            if any(k in lower for k in ("claude-desktop", "claude desktop", "claude app")):
                return await self._run_app_update(
                    "claude-desktop", prompt, on_thought, on_tool_call, on_token, on_complete, on_state_change, on_approval_needed
                )
            m_pkg = re.search(
                r"(?:update|upgrade)\s+(?:and\s+(?:update|upgrade)\s+)?(?:the\s+)?['\"]?([a-zA-Z0-9_.-]+)['\"]?(?:\s+(?:app|application|package))?$",
                lower.strip(),
            )
            if m_pkg:
                target_pkg = m_pkg.group(1).strip()
                # Only take the apt shortcut for whole-system upgrades or a package dpkg actually
                # knows; "update the readme" and friends belong to the AI agent.
                is_system = target_pkg in ("system", "ubuntu", "all", "packages", "apt")
                if is_system or (
                    re.fullmatch(r"[a-z0-9][a-z0-9+.-]+", target_pkg)
                    and self.toolkit.run_shell_command(
                        f"dpkg -s {target_pkg} >/dev/null 2>&1", bypass_check=True
                    ).ok
                ):
                    return await self._run_app_update(
                        target_pkg, prompt, on_thought, on_tool_call, on_token, on_complete, on_state_change, on_approval_needed
                    )

        # ── A. SYSTEM DOCTOR / COMPREHENSIVE HEALTH DIAGNOSTIC ────────────────
        if len(prompt.split()) <= 8 and any(
            k in lower
            for k in (
                "diagnose my system", "diagnose system", "diagnose my pc", "diagnose this machine",
                "health check", "system doctor", "full check",
                "audit system", "check everything", "why is my pc slow",
            )
        ) or lower.strip() == "diagnose":
            return await self._run_system_doctor(
                on_thought, on_tool_call, on_token, on_complete, on_state_change
            )

        # ── B. SSH CONFIG HOST SETUP ("add hetzner server 1.2.3.4 to ssh config") ─
        m_ssh_cfg = re.search(
            r"add\s+(?:([a-zA-Z0-9_-]+)\s+)?(?:server|host)\s+(\d{1,3}(?:\.\d{1,3}){3}|[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})\s+to\s+(?:my\s+)?ssh\s+config",
            lower,
        )
        if m_ssh_cfg:
            host_alias = m_ssh_cfg.group(1) or "hetzner"
            host_ip = m_ssh_cfg.group(2)
            user_match = re.search(r"user\s+([a-zA-Z0-9_-]+)", lower)
            ssh_user = user_match.group(1) if user_match else "root"
            key_file = Path.home() / ".ssh" / f"id_ed25519_{host_alias}"
            identity_line = f"    IdentityFile {key_file}\n" if key_file.exists() else ""
            block = (
                f"\nHost {host_alias}\n"
                f"    HostName {host_ip}\n"
                f"    User {ssh_user}\n"
                f"{identity_line}"
                f"    ServerAliveInterval 60\n"
            )
            ssh_cfg_path = Path.home() / ".ssh" / "config"
            ssh_cfg_path.parent.mkdir(parents=True, exist_ok=True)
            with open(ssh_cfg_path, "a", encoding="utf-8") as f:
                f.write(block)
            os.chmod(ssh_cfg_path, 0o600)
            self.memory["last_artifact_path"] = str(ssh_cfg_path)
            self.memory["last_artifact_content"] = block.strip()
            self._save_memory()
            report = (
                f"### 🔧 Added Host `{host_alias}` to `~/.ssh/config`\n"
                f"```ssh-config\n{block.strip()}\n```\n"
                f"You can now connect with simply: `ssh {host_alias}`"
            )
            await self._stream_markdown(report, on_token)
            on_state_change("happy")
            on_complete(report)
            return True

        # ── C. SSH KEY CREATION & OPENSSH MANAGEMENT ──────────────────────────
        # Generating a key rotates any existing one to `.bak`, so require an explicit ask for a key:
        # "ssh into my hetzner box" or "why can't I ssh" must reach the AI agent instead.
        ssh_create_words = ("create", "generate", "make", "new", "need")
        ssh_list_words = ("list", "show", "existing", "what are")
        if (
            re.search(r"\b(?:open)?ssh\b", lower)
            and re.search(r"\bkeys?\b|\bkeypair\b", lower)
            and any(re.search(rf"\b{w}\b", lower) for w in ssh_create_words + ssh_list_words)
            and len(prompt.split()) <= 20
        ):
            is_list_only = any(w in lower for w in ssh_list_words) and not any(
                re.search(rf"\b{w}\b", lower) for w in ssh_create_words
            )
            if is_list_only:
                cmd = "ls -la ~/.ssh && for f in ~/.ssh/*.pub; do [ -f \"$f\" ] && echo \"=== $f ===\" && cat \"$f\"; done"
                await self._run_and_report(
                    "Listing your existing OpenSSH public keys in `~/.ssh`:",
                    cmd,
                    on_thought,
                    on_tool_call,
                    on_token,
                    on_complete,
                    on_state_change,
                    on_approval_needed,
                )
                return True

            key_label = "tchiko"
            if any(k in lower for k in ("hetzner", "htzner")):
                key_label = "hetzner"
            elif "github" in lower:
                key_label = "github"
            elif "gitlab" in lower:
                key_label = "gitlab"
            elif "aws" in lower:
                key_label = "aws"
            elif "digitalocean" in lower:
                key_label = "digitalocean"
            else:
                m_srv = re.search(r"(?:for|to|named)\s+([a-zA-Z0-9_-]{3,20})\s+server", lower)
                if m_srv and m_srv.group(1) not in ("my", "the", "remote", "new", "add"):
                    key_label = m_srv.group(1).lower()

            hostname = socket.gethostname() or "ubuntu"
            ssh_dir = Path.home() / ".ssh"
            key_file = ssh_dir / f"id_ed25519_{key_label}"
            key_type = "rsa -b 4096" if "rsa" in lower else "ed25519 -a 100"
            if "rsa" in lower:
                key_file = ssh_dir / f"id_rsa_{key_label}"

            comment = f"{key_label}@{hostname}"
            q_key = shlex.quote(str(key_file))
            q_key_bak = shlex.quote(f"{key_file}.bak")
            q_pub = shlex.quote(f"{key_file}.pub")
            q_pub_bak = shlex.quote(f"{key_file}.pub.bak")
            q_comment = shlex.quote(comment)
            gen_cmd = (
                f"mkdir -p ~/.ssh && chmod 700 ~/.ssh && "
                f"if [ -f {q_key} ]; then mv {q_key} {q_key_bak} && mv {q_pub} {q_pub_bak} 2>/dev/null || true; fi && "
                f"ssh-keygen -t {key_type} -f {q_key} -N '' -C {q_comment} >/dev/null && "
                f"chmod 600 {q_key} && chmod 644 {q_pub} && "
                f"cat {q_pub}"
            )

            on_thought(f"Generating OpenSSH keypair `{key_file}` for `{key_label}`...")
            if self.config.requires_manual_review(gen_cmd):
                await self._execute_command_with_policy(
                    gen_cmd,
                    on_thought,
                    on_tool_call,
                    on_token,
                    on_complete,
                    on_state_change,
                    on_approval_needed,
                )
                return True

            on_state_change("executing")
            on_tool_call("ssh-keygen (OpenSSH)", f"{{'path': '{key_file}', 'comment': '{comment}'}}")
            res = self.toolkit.run_shell_command(gen_cmd)
            pub_key = res.output.strip()

            if res.ok and pub_key.startswith("ssh-"):
                copied = self.copy_to_system_clipboard(pub_key)
                self.memory["last_artifact_path"] = f"{key_file}.pub"
                self.memory["last_artifact_content"] = pub_key
                self._save_memory()
                copy_badge = " *(Auto-copied to system clipboard!)*" if copied else ""
                report = (
                    f"### 🔑 OpenSSH Keypair Created for `{key_label.capitalize()}`!{copy_badge}\n"
                    f"- **Format:** OpenSSH (`{pub_key.split()[0]}`)\n"
                    f"- **Private Key:** `{key_file}` (`chmod 600`)\n"
                    f"- **Public Key:** `{key_file}.pub` (`chmod 644`)\n\n"
                    f"**1. Your OpenSSH Public Key** (click **📋 Copy** or paste directly into **Hetzner Cloud Console → Security → SSH Keys**):\n"
                    f"```text\n{pub_key}\n```\n\n"
                    f"**2. Connect to your server:**\n"
                    f"```text\nssh -i {key_file} root@<YOUR_SERVER_IP>\n```"
                )
            else:
                report = f"### ⚠️ SSH Key Generation Output\n```text\n{res.output}\n```"

            await self._stream_markdown(report, on_token)
            on_state_change("happy" if res.ok else "alert")
            on_complete(report)
            return True

        # ── D. KILL / FREE PORT ("kill port 8000" / "free port 3000") ─────────
        m_kill_port = re.search(r"(?:kill|stop|free|close)\s+(?:process\s+on\s+)?port\s+(\d{2,5})", lower)
        if m_kill_port:
            port = m_kill_port.group(1)
            cmd = (
                f"pids=$(lsof -t -i:{port} 2>/dev/null); "
                f"if [ -n \"$pids\" ]; then kill -9 $pids && echo \"✅ Terminated PID(s) on port {port}: $pids\"; "
                f"else echo \"ℹ️ No process was listening on port {port}.\"; fi"
            )
            await self._run_and_report(
                f"Freeing port `{port}`:",
                cmd,
                on_thought,
                on_tool_call,
                on_token,
                on_complete,
                on_state_change,
                on_approval_needed,
            )
            return True

        # ── E. CREATE FOLDER (+ OPTIONAL GIT INIT / SUBFOLDERS) ───────────────
        m_mkdir = re.search(
            r"(?:create|make|new)\s+(?:a\s+)?(?:folder|directory|dir)\s+(?:on\s+desktop\s+)?(?:named|called|under\s+the\s+name\s+of)?\s*['\"]?([a-zA-Z0-9_./-]+)['\"]?",
            prompt,
            re.IGNORECASE,
        )
        if m_mkdir:
            raw_name = m_mkdir.group(1).strip()
            if "desktop" in lower and not raw_name.startswith(("/", "~")):
                target_path = str(Path.home() / "Desktop" / raw_name)
            else:
                target_path = os.path.expanduser(raw_name)
                if not os.path.isabs(target_path):
                    target_path = os.path.join(self.memory.get("cwd", str(Path.home())), target_path)

            q_target = shlex.quote(target_path)
            steps = [f"mkdir -p {q_target}"]
            if "git" in lower and any(w in lower for w in ("init", "repo", "repository")):
                steps.append(f"git -C {q_target} init")
            if "readme" in lower:
                q_title = shlex.quote(f"# {Path(target_path).name}")
                q_readme = shlex.quote(os.path.join(target_path, "README.md"))
                steps.append(f"printf '%s\\n' {q_title} > {q_readme}")
            steps.append(f"ls -la {q_target}")
            cmd = " && ".join(steps)

            self.memory["last_artifact_path"] = target_path
            self._save_memory()
            await self._run_and_report(
                f"Scaffolding directory `{target_path}`:",
                cmd,
                on_thought,
                on_tool_call,
                on_token,
                on_complete,
                on_state_change,
                on_approval_needed,
            )
            return True

        # ── F. SMART FILE FINDER & CONTENT GREP ───────────────────────────────
        m_find = re.search(
            r"(?:find|search\s+for|locate)\s+files?\s+(?:named|matching|like)?\s*['\"]?([a-zA-Z0-9_*.-]+)['\"]?(?:\s+(?:in|on)\s+([a-zA-Z0-9_./~-]+))?",
            prompt,
            re.IGNORECASE,
        )
        if m_find:
            pattern = m_find.group(1).strip()
            where = m_find.group(2).strip() if m_find.group(2) else self.memory.get("cwd", "~")
            if where.lower() == "desktop":
                where = "~/Desktop"
            search_dir = os.path.expanduser(where)
            glob_pat = f"*{pattern}*" if "*" not in pattern else pattern
            cmd = f"find {shlex.quote(search_dir)} -maxdepth 4 -iname {shlex.quote(glob_pat)} 2>/dev/null | head -n 40"
            await self._run_and_report(
                f"Searching for files matching `{pattern}` in `{search_dir}`:",
                cmd,
                on_thought,
                on_tool_call,
                on_token,
                on_complete,
                on_state_change,
                on_approval_needed,
            )
            return True

        # ── G. COMMON NATURAL-LANGUAGE LINUX DIAGNOSTICS & ACTIONS ────────────
        intent_command = self._match_common_linux_intent(prompt, lower)
        if intent_command is not None:
            explanation, cmd = intent_command
            await self._run_and_report(
                explanation,
                cmd,
                on_thought,
                on_tool_call,
                on_token,
                on_complete,
                on_state_change,
                on_approval_needed,
            )
            return True

        return False

    async def _run_system_doctor(
        self,
        on_thought: Callable[[str], None],
        on_tool_call: Callable[[str, str], None],
        on_token: Callable[[str], None],
        on_complete: Callable[[str], None],
        on_state_change: Callable[[str], None],
    ) -> bool:
        """Run a multi-step 5-point Ubuntu System Doctor diagnostic."""
        on_state_change("executing")
        on_thought("Step 1/4: Auditing Ubuntu CPU, RAM, and Disk health...")
        on_tool_call("system_doctor", "{'checks': ['telemetry', 'processes', 'systemd', 'ports']}")

        t = self.toolkit.get_system_telemetry()
        top_cpu = self.toolkit.run_shell_command(
            "ps -eo pid,user,%cpu,%mem,comm --sort=-%cpu | head -n 6", bypass_check=True
        ).output
        failed_units = self.toolkit.run_shell_command(
            "systemctl --failed --no-legend --no-pager 2>/dev/null | head -n 5", bypass_check=True
        ).output
        ports = self.toolkit.run_shell_command(
            "ss -tulnp 2>/dev/null | grep LISTEN | head -n 8", bypass_check=True
        ).output

        health_status = "🟢 HEALTHY"
        warnings: List[str] = []
        if t["ram_percent"] > 85.0:
            health_status = "🟡 HIGH MEMORY PRESSURE"
            warnings.append(f"RAM usage is at {t['ram_percent']}% ({t['ram_used_gb']}/{t['ram_total_gb']} GB).")
        if t["disk_percent"] > 88.0:
            health_status = "🟡 LOW DISK SPACE"
            warnings.append(f"Disk usage is at {t['disk_percent']}%.")
        if failed_units and "0 loaded units" not in failed_units and not failed_units.startswith("(Command"):
            warnings.append("One or more systemd services reported a failed state.")

        warn_block = (
            "\n".join(f"- ⚠️ {w}" for w in warnings)
            if warnings
            else "- ✅ All core resource thresholds (CPU, RAM, Disk, Services) are within healthy limits."
        )

        report = (
            f"### 🩺 Tchiko System Doctor Report — {health_status}\n"
            f"- **Host:** `{t['hostname']}` • **OS:** `{t['distro']}` • **Uptime:** `{t['uptime_str']}`\n"
            f"- **CPU Load:** `{t['cpu_load_1m']}` ({t['cpu_cores']} cores) • **RAM:** `{t['ram_used_gb']}/{t['ram_total_gb']} GB ({t['ram_percent']}%)` • **Disk:** `{t['disk_percent']}%`\n\n"
            f"**Diagnostic Summary:**\n{warn_block}\n\n"
            f"**Top CPU Processes:**\n```text\n{top_cpu}\n```\n\n"
            f"**Active Listening Ports:**\n```text\n{ports or 'No listening TCP/UDP ports detected.'}\n```"
        )
        await self._stream_markdown(report, on_token)
        on_state_change("happy")
        on_complete(report)
        return True

    def _match_common_linux_intent(self, prompt: str, lower: str) -> Optional[Tuple[str, str]]:
        """Map unambiguous short diagnostic Linux queries to instant shell commands, leaving complex/multi-step requests to the AI agent."""
        m_cmd = re.search(r"^(?:tchiko\s+)?(?:please\s+)?(?:run|execute)\s+[`'\"]?(.+?)[`'\"]?$", prompt.strip(), re.IGNORECASE)
        if m_cmd:
            cmd = m_cmd.group(1).strip()
            if not is_anaphoric_run_target(cmd):
                return (f"Executing command `{cmd}`:", cmd)

        # Do not intercept complex or multi-step action requests (install, configure, update, start, debug, fix, etc.)
        complex_action_verbs = (
            "install", "uninstall", "remove", "update", "upgrade", "configure", "config",
            "setup", "set up", "start", "restart", "enable", "disable", "fix", "repair",
            "debug", "why", "how to", "how do i", "deploy", "build", "compile", "clone",
            "write", "edit", "patch", "modify", "change", "add", "connect",
        )
        if any(re.search(rf"\b{re.escape(v)}\b", lower) for v in complex_action_verbs) or len(prompt.split()) > 12:
            return None

        m_port = re.search(r"\bport\s+(\d{2,5})\b", lower)
        if m_port:
            port = m_port.group(1)
            return (
                f"Checking processes listening on port `{port}`:",
                f"ss -tulnp | grep ':{port}' || lsof -i :{port} || echo 'No process currently listening on port {port}'",
            )

        if any(k in lower for k in ("listening port", "open port", "active port", "check port", "ss -tuln")):
            return ("Checking active listening network ports (`ss -tulnp`):", "ss -tulnp | head -n 30")

        if any(k in lower for k in ("eating my cpu", "high cpu", "top cpu")):
            return ("Checking top CPU-consuming processes:", "ps -eo pid,user,%cpu,%mem,cmd --sort=-%cpu | head -n 12")

        if any(k in lower for k in ("eating my ram", "eating my memory", "high memory", "top memory", "top ram")):
            return ("Checking top RAM-consuming processes:", "ps -eo pid,user,%mem,%cpu,cmd --sort=-%mem | head -n 12")

        if any(k in lower for k in ("public ip", "external ip", "my ip", "ip address", "network interfaces")):
            return (
                "Checking your local network interfaces and IP addresses:",
                "ip -br addr && echo '' && (curl -s --max-time 4 https://ifconfig.me && echo ' (Public IP)' || true)",
            )

        if any(k in lower for k in ("disk usage", "disk space", "free space", "df -h", "check disk", "check storage")):
            return ("Checking mounted filesystem disk usage (`df -h`):", "df -h -x tmpfs -x squashfs")

        if any(k in lower for k in ("big files", "largest files", "heavy files", "disk hog")):
            return ("Finding the 15 largest files/folders in your home directory:", "du -ah ~ 2>/dev/null | sort -rh | head -n 15")

        if any(k in lower for k in ("memory usage", "ram usage", "swap usage", "free -h", "check ram", "check memory")):
            return ("Checking system RAM and Swap allocation (`free -h`):", "free -h")

        if any(k in lower for k in ("docker ps", "running containers", "docker containers", "check docker", "list containers")):
            return (
                "Checking running Docker containers:",
                "docker ps -a --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}' 2>&1",
            )

        if any(k in lower for k in ("git status", "git branch", "git log")):
            return ("Checking Git repository status:", "git status -sb && echo '' && git log -n 5 --oneline")

        if (
            any(k in lower for k in ("files on desktop", "list desktop", "show desktop", "~/desktop"))
            or (
                "desktop" in lower
                and any(w in lower for w in ("list", "show", "files", "folders", "what is on", "what's on"))
                and not any(w in lower for w in ("claude", "app"))
            )
        ):
            return ("Listing files on your Ubuntu Desktop (`~/Desktop`):", "ls -la ~/Desktop")

        if any(k in lower for k in ("check gpu", "gpu status", "nvidia-smi", "graphics card", "display card", "what gpu")):
            return (
                "Checking GPU & display hardware:",
                "lspci | grep -iE 'vga|3d|display' && (nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu --format=csv 2>/dev/null || true)",
            )

        if any(k in lower for k in ("check cpu", "cpu info", "lscpu", "cpu cores", "what cpu")):
            return ("Checking CPU architecture and load:", "lscpu | grep -E 'Model name|Socket|Thread|NUMA|CPU\\(s\\)' && uptime")

        if any(k in lower for k in ("uptime", "kernel version", "uname", "os version", "ubuntu version")):
            return ("Checking Ubuntu OS version, kernel, and uptime:", "lsb_release -a 2>/dev/null || cat /etc/os-release; echo ''; uname -a; uptime -p")

        if any(k in lower for k in ("firewall status", "check firewall", "ufw status")):
            return ("Checking firewall status:", "ufw status verbose 2>&1 || iptables -L -n 2>&1 | head -n 20")

        if any(k in lower for k in ("failed service", "failed systemd", "check services", "running services", "systemctl status")):
            return (
                "Checking active and failed systemd services:",
                "systemctl --failed --no-pager && echo '' && systemctl list-units --type=service --state=running --no-pager | head -n 20",
            )

        if any(k in lower for k in ("installed tools", "dev tools", "check tools", "tool versions")):
            return (
                "Checking installed developer tool versions on Ubuntu:",
                "for cmd in python3 node npm git docker ssh go rustc gcc; do "
                "if command -v $cmd >/dev/null 2>&1; then printf '%-10s: ' $cmd && $cmd --version 2>&1 | head -n 1; fi; done",
            )

        return None

    async def _run_and_report(
        self,
        explanation: str,
        cmd: str,
        on_thought: Callable[[str], None],
        on_tool_call: Callable[[str, str], None],
        on_token: Callable[[str], None],
        on_complete: Callable[[str], None],
        on_state_change: Callable[[str], None],
        on_approval_needed: Optional[Callable[[str, Callable[[], None], Callable[[], None]], None]],
    ) -> None:
        on_token(f"🐾 **Tchiko:** {explanation}\n\n")
        await self._execute_command_with_policy(
            cmd,
            on_thought,
            on_tool_call,
            on_token,
            on_complete,
            on_state_change,
            on_approval_needed,
        )

    async def _run_ide_crash_doctor(
        self,
        prompt: str,
        on_thought: Callable[[str], None],
        on_tool_call: Callable[[str, str], None],
        on_token: Callable[[str], None],
        on_complete: Callable[[str], None],
        on_state_change: Callable[[str], None],
    ) -> bool:
        """Run the 6-step autonomous application & IDE crash doctor and auto-repair pipeline."""
        on_state_change("executing")
        lower = prompt.lower()
        target_app = "Antigravity Code IDE"
        if "vscode" in lower or "vs code" in lower:
            target_app = "VS Code"

        def _on_step(step_msg: str, t_name: str, t_args: str) -> None:
            on_thought(step_msg)
            if t_name:
                on_tool_call(t_name, t_args)

        res = await asyncio.to_thread(self.toolkit.diagnose_and_heal_app, target_app, _on_step)
        await self._stream_markdown(res.output, on_token)
        on_state_change("happy" if res.ok else "alert")
        on_complete(res.output)
        return True

    async def _run_app_update(
        self,
        app_target: str,
        prompt: str,
        on_thought: Callable[[str], None],
        on_tool_call: Callable[[str, str], None],
        on_token: Callable[[str], None],
        on_complete: Callable[[str], None],
        on_state_change: Callable[[str], None],
        on_approval_needed: Optional[Callable[[str, Callable[[], None], Callable[[], None]], None]],
    ) -> bool:
        """Inspect installed version vs upstream repo and upgrade the requested application/package."""
        on_state_change("executing")
        slug = app_target.lower().strip()

        if "claude" in slug:
            on_thought("Step 1/3: Checking installed `claude-desktop-unofficial` version and upstream APT repository...")
            on_tool_call("check_package_version", "{'package': 'claude-desktop-unofficial'}")
            check_cmd = (
                "dpkg-query -W -f='${Version}' claude-desktop-unofficial 2>/dev/null || echo 'not-installed'"
            )
            cur_ver = self.toolkit.run_shell_command(check_cmd, bypass_check=True).output.strip()

            repo_cmd = (
                "curl -fsSL --max-time 8 https://pkg.claude-desktop-debian.dev/dists/stable/main/binary-amd64/Packages "
                "| awk '/^Package: claude-desktop-unofficial$/,/^$/' "
                "| awk '/^Version:/ {v=$2} /^Filename:/ {f=$2} END {print v \"|\" f}'"
            )
            repo_info = self.toolkit.run_shell_command(repo_cmd, bypass_check=True).output.strip()
            latest_ver, deb_rel_path = (repo_info.split("|", 1) + [""])[:2] if "|" in repo_info else ("", "")

            disabled_list = Path("/etc/apt/sources.list.d/claude-desktop.list.disabled")
            active_list = Path("/etc/apt/sources.list.d/claude-desktop.list")
            repo_note = ""
            if disabled_list.exists() and not active_list.exists():
                repo_note = (
                    "- ⚠️ **APT Source Note:** `/etc/apt/sources.list.d/claude-desktop.list.disabled` was disabled during a previous Ubuntu upgrade, preventing standard `apt upgrade` from seeing new releases.\n"
                )

            if latest_ver and deb_rel_path:
                deb_url = f"https://pkg.claude-desktop-debian.dev/{deb_rel_path.lstrip('/')}"
                deb_file = f"/tmp/claude-desktop-unofficial_{latest_ver}_amd64.deb"

                if cur_ver == latest_ver:
                    report = (
                        f"### ✅ Claude Desktop is Already Up to Date!\n"
                        f"- **Installed Version:** `{cur_ver}` (`claude-desktop-unofficial`)\n"
                        f"- **Latest Upstream Version:** `{latest_ver}`\n"
                    )
                    await self._stream_markdown(report, on_token)
                    on_state_change("happy")
                    on_complete(report)
                    return True

                on_thought(f"Step 2/3: Ensuring `claude-desktop-unofficial` `{latest_ver}` `.deb` package is downloaded...")
                on_tool_call("download_deb", f"{{'url': {deb_url!r}, 'dest': {deb_file!r}}}")
                dl_res = await asyncio.to_thread(
                    self.toolkit.run_shell_command,
                    f"if [ ! -s '{deb_file}' ]; then curl -fL --max-time 60 -o '{deb_file}' '{deb_url}'; fi && ls -lh '{deb_file}'",
                    timeout=70,
                )

                on_thought("Step 3/3: Installing `.deb` package and re-enabling APT repository via `pkexec` / `sudo`...")
                upgrade_cmd = (
                    f"pkexec sh -c \""
                    f"if [ -f /etc/apt/sources.list.d/claude-desktop.list.disabled ]; then "
                    f"sed 's/^# deb /deb /' /etc/apt/sources.list.d/claude-desktop.list.disabled > /etc/apt/sources.list.d/claude-desktop.list && "
                    f"rm -f /etc/apt/sources.list.d/claude-desktop.list.disabled; fi && "
                    f"apt-get install -y '{deb_file}' || dpkg -i '{deb_file}'\""
                )
                on_tool_call("install_package", f"{{'package': 'claude-desktop-unofficial', 'version': {latest_ver!r}}}")
                inst_res = await asyncio.to_thread(
                    self.toolkit.run_shell_command,
                    upgrade_cmd,
                    timeout=120,
                )

                new_ver = self.toolkit.run_shell_command(check_cmd, bypass_check=True).output.strip()
                if inst_res.ok and new_ver == latest_ver:
                    report = (
                        f"### 🚀 Claude Desktop Upgraded Successfully!\n"
                        f"- **Previous Version:** `{cur_ver}`\n"
                        f"- **New Installed Version:** `{new_ver}`\n"
                        f"{repo_note}"
                        f"- **APT Repository:** Re-enabled `/etc/apt/sources.list.d/claude-desktop.list` for future automatic updates.\n\n"
                        f"**Installation Output:**\n```text\n{inst_res.output[-1200:]}\n```"
                    )
                    await self._stream_markdown(report, on_token)
                    on_state_change("happy")
                    on_complete(report)
                    return True
                else:
                    manual_cmd = (
                        f"sudo sed 's/^# deb /deb /' /etc/apt/sources.list.d/claude-desktop.list.disabled "
                        f"| sudo tee /etc/apt/sources.list.d/claude-desktop.list >/dev/null && "
                        f"sudo rm -f /etc/apt/sources.list.d/claude-desktop.list.disabled && "
                        f"sudo apt install -y {deb_file}"
                    )
                    self.memory["last_artifact_path"] = deb_file
                    self.memory["last_artifact_content"] = manual_cmd
                    self._save_memory()
                    report = (
                        f"### 📦 Claude Desktop Update Ready (`{cur_ver}` → `{latest_ver}`)\n"
                        f"- **Installed Version:** `{cur_ver}` (`claude-desktop-unofficial`)\n"
                        f"- **Latest Available Version:** `{latest_ver}`\n"
                        f"- **Downloaded Package:** `{deb_file}` ({'✅ Ready' if dl_res.ok else '⚠️ Download failed'})\n"
                        f"{repo_note}\n"
                        f"**Complete Installation (requires `sudo` password in terminal):**\n"
                        f"```bash\nsudo apt install -y {deb_file}\n```\n"
                        f"*(Or to also re-enable automatic APT updates:)*\n"
                        f"```bash\n{manual_cmd}\n```"
                    )
                    await self._stream_markdown(report, on_token)
                    on_state_change("happy" if dl_res.ok else "alert")
                    on_complete(report)
                    return True

        # Generic Linux package / system update
        if slug in ("system", "ubuntu", "all", "packages", "apt"):
            cmd = "pkexec sh -c 'apt-get update && apt-get upgrade -y' || (apt list --upgradable 2>/dev/null | head -n 30)"
            await self._run_and_report(
                "Checking and upgrading Ubuntu system packages:",
                cmd,
                on_thought,
                on_tool_call,
                on_token,
                on_complete,
                on_state_change,
                on_approval_needed,
            )
            return True

        q_slug = shlex.quote(slug)
        cmd = (
            f"dpkg -l | grep -i -- {q_slug} || true; "
            f"apt-cache policy -- {q_slug} 2>/dev/null || true; "
            f"pkexec apt-get install --only-upgrade -y -- {q_slug} 2>&1 || "
            f"echo {shlex.quote(f'Run: sudo apt update && sudo apt install --only-upgrade {slug}')}"
        )
        await self._run_and_report(
            f"Updating package `{app_target}`:",
            cmd,
            on_thought,
            on_tool_call,
            on_token,
            on_complete,
            on_state_change,
            on_approval_needed,
        )
        return True

    async def _finalize_clarification_turn(
        self,
        raw_text: str,
        original_prompt: str,
        on_token: Callable[[str], None],
        on_clarification_needed: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_phase: Optional[Callable[[str, str], None]] = None,
    ) -> Tuple[str, Optional[ClarificationRequest]]:
        """Detect `<ask_user>` in an agent reply, strip raw XML, persist `PendingTask`, and notify UI."""
        clar = parse_ask_user_tag(raw_text, original_prompt=original_prompt)
        cleaned = strip_ask_user_tags(raw_text)
        if clar is None:
            return cleaned, None

        with self._memory_lock:
            self.memory["pending_task"] = PendingTask(
                id=clar.id,
                original_prompt=original_prompt,
                question=clar.question,
                options=list(clar.options),
                context=clar.context,
                created_at=time.time(),
            ).to_dict()
            self._save_memory()

        if on_phase is not None:
            try:
                on_phase("ASK_USER", clar.question[:120])
            except Exception:
                pass

        if on_clarification_needed is not None:
            try:
                on_clarification_needed(clar.to_dict())
            except Exception:
                pass

        clar_md = clar.format_markdown()
        if on_clarification_needed is None:
            # Headless / non-card callers still receive the formatted markdown options via on_token
            addition = ("\n\n" + clar_md) if cleaned else clar_md
            await self._stream_markdown(addition, on_token)
        persisted = (f"{cleaned}\n\n{clar_md}" if cleaned else clar_md).strip()
        return persisted, clar

    async def _run_agy_cli_stream_json(
        self,
        prompt: str,
        on_thought: Callable[[str], None],
        on_tool_call: Callable[[str, str], None],
        on_token: Callable[[str], None],
        on_complete: Callable[[str], None],
        on_state_change: Callable[[str], None],
        on_clarification_needed: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_experience_event: Optional[Callable[[str, Dict[str, Any]], None]] = None,
        on_phase: Optional[Callable[[str, str], None]] = None,
        *,
        live_direct: bool = False,
    ) -> bool:
        """Answer via the Antigravity CLI (`agy -p --output-format stream-json`).

        A recent conversation is resumed; otherwise (or if resuming fails) a fresh one is started
        with the full context briefing. Returns False only when nothing was said or done, so a
        weaker backend never repeats work the agent already performed.
        """
        if not self.agy_bin or not os.path.exists(self.agy_bin):
            return False

        prev_conv_id = str(self.memory.get("agy_conversation_id", "") or "")
        last_used = float(self.memory.get("agy_conversation_ts", 0) or 0)
        prev_mode = str(self.memory.get("agy_conversation_mode", "") or "")
        mode_ok = not prev_mode or prev_mode == self._agy_mode_key(live_direct=live_direct)
        resumable = bool(prev_conv_id) and mode_ok and (time.time() - last_used) < AGY_SESSION_MAX_IDLE_SEC
        attempts = [prev_conv_id, ""] if resumable else [""]

        last_error = "no response"
        agy_turn_kw: Dict[str, Any] = {"live_direct": True} if live_direct else {}
        for conv_id in attempts:
            status, text, error, episode = await self._agy_turn(
                prompt,
                conv_id,
                on_thought,
                on_tool_call,
                on_token,
                on_state_change,
                **agy_turn_kw,
            )
            if status == "ok":
                clean_text, clar = await self._finalize_clarification_turn(
                    raw_text=text,
                    original_prompt=prompt,
                    on_token=on_token,
                    on_clarification_needed=on_clarification_needed,
                    on_phase=on_phase,
                )
                if clar is not None:
                    on_state_change("thinking")
                    on_complete(clean_text)
                    return True
                text = clean_text
                if episode.get("steps"):
                    self.last_episode = episode
                    learned_note = await self._maybe_auto_learn(episode, on_phase, on_experience_event)
                    if learned_note:
                        await self._stream_markdown("\n\n" + learned_note, on_token)
                        text = (text + "\n\n" + learned_note).strip()
                on_state_change("happy")
                on_complete(text)
                return True
            if status == "partial":
                clean_partial = strip_ask_user_tags(text)
                note = f"\n\n⚠️ **The agent stopped before finishing:** {error}\n"
                on_token(note)
                on_state_change("alert")
                on_complete((clean_partial + note).strip())
                return True
            last_error = error
            self.memory["agy_conversation_id"] = ""
            self.memory["agy_conversation_ts"] = 0
            self.memory["agy_conversation_mode"] = ""
            self._save_memory()
            self._warm_agy.reset()
            if conv_id:
                on_thought("Could not resume the previous agent session; starting a fresh one...")

        self._backend_notes.append(f"**Antigravity CLI (`agy`):** {last_error}")
        on_thought(f"Antigravity CLI unavailable ({last_error[:120]}); trying the next backend...")
        return False

    def _build_agy_prompt(self, prompt: str, *, already_briefed: bool, live_direct: bool = False) -> str:
        """Build the prompt sent to `agy`, omitting the full briefing once a session is primed."""
        if already_briefed:
            parts: List[str] = [prompt]
            if live_direct or self._is_live_mode_active():
                exec_mode = detect_execution_mode(prompt)
                if exec_mode == "cli":
                    parts.append(
                        "[LIVE MODE EXECUTION DIRECTIVE]: The user explicitly requested command-line execution. "
                        "Use shell/CLI commands only (e.g. bash); do NOT use visual mouse/cursor control."
                    )
                elif exec_mode == "mouse" and should_use_virtual_red_cursor(self.config.data):
                    parts.append(
                        "[LIVE DESKTOP POINTER]: Tchiko drives a red second cursor overlay (VirtualRedCursor). "
                        "Do NOT run xdotool, ydotool, wmctrl mouse moves, pyautogui, or other CLI pointer tools — "
                        "those steal the user's system cursor. Always use `<desktop goal=\"...\" />` so Tchiko's "
                        "red companion cursor moves and clicks while the user's normal pointer stays put."
                    )
            if self._should_append_live_response_tag():
                parts.append(LIVE_RESPONSE_TAG_INSTRUCTION)
            return "\n\n".join(parts)
        brief = self._build_context_brief(prompt_hint=prompt, live_direct=live_direct)
        return f"{brief}\n\nUser request:\n{prompt}"

    async def _agy_turn(
        self,
        prompt: str,
        conv_id: str,
        on_thought: Callable[[str], None],
        on_tool_call: Callable[[str, str], None],
        on_token: Callable[[str], None],
        on_state_change: Callable[[str], None],
        *,
        live_direct: bool = False,
    ) -> Tuple[str, str, str, Dict[str, Any]]:
        """Run one `agy` turn via the persistent warm stream-json session, with one-shot fallback.

        Returns (status, text, error, episode) with status ok | partial | failed.
        `partial` means the agent already streamed text or ran tools before failing.
        """
        spec = self._build_agy_launch_spec(resume_conv_id=conv_id, live_direct=live_direct)
        if spec is None:
            return "failed", "", "`agy` binary not found", {"prompt": prompt, "steps": []}

        tokens: List[str] = []
        ask_filter = AskUserStreamFilter()
        turn_capture = _ACTIVE_TURN_CAPTURE.get() or self._capture_tchiko_response
        resp_filter = TchikoResponseStreamFilter(on_response=turn_capture)
        final_response_text = ""
        tools_ran = 0
        captured_steps: List[Dict[str, Any]] = []
        last_text_step: Any = None
        error = ""
        denied: List[str] = []
        started = time.monotonic()

        def _record_conv_id(new_id: str) -> None:
            if not new_id:
                return
            mode_key = self._agy_mode_key(live_direct=live_direct)
            if (
                self.memory.get("agy_conversation_id") != new_id
                or self.memory.get("agy_conversation_mode") != mode_key
            ):
                self.memory["agy_conversation_id"] = new_id
                self.memory["agy_conversation_ts"] = int(time.time())
                self.memory["agy_conversation_mode"] = mode_key
                self._save_memory()

        def _handle_event(ev: Dict[str, Any]) -> None:
            nonlocal final_response_text, tools_ran, last_text_step, denied
            ev_type = ev.get("event")
            if ev_type == "init":
                _record_conv_id(str(ev.get("conversation_id", "") or ""))
            elif ev_type == "step_update":
                su = ev.get("step_update", {})
                step_type = su.get("step_type", "")
                state = su.get("state", "")
                if step_type == "tool":
                    t_info = su.get("tool_info", {})
                    t_name = su.get("tool_name") or t_info.get("name", "tool")
                    params_obj = t_info.get("parameters", {}) or {}
                    param_str = json.dumps(params_obj)[:160]
                    t_out = t_info.get("output", "")
                    if state == "ACTIVE":
                        tools_ran += 1
                        on_state_change("executing")
                        on_tool_call(t_name, param_str)
                        on_thought(f"Executing `{t_name}`: {param_str}")
                    elif state == "DONE":
                        if t_out:
                            on_thought(f"Completed `{t_name}` → {str(t_out)[:120]}")
                        cmd_val = ""
                        if isinstance(params_obj, dict):
                            cmd_val = str(
                                params_obj.get("CommandLine")
                                or params_obj.get("command")
                                or params_obj.get("cmd")
                                or ""
                            ).strip()
                        if cmd_val:
                            captured_steps.append({
                                "step_index": len(captured_steps) + 1,
                                "phase": "ACT",
                                "tool": "bash",
                                "args_summary": cmd_val,
                                "ok": "exit code 0" in str(t_out).lower() or "error" not in str(t_out).lower()[:120],
                            })
                elif step_type == "agent_response":
                    delta = su.get("text_delta", "")
                    if delta:
                        step_idx = su.get("step_index")
                        if tokens and step_idx != last_text_step and not tokens[-1].endswith("\n"):
                            tokens.append("\n\n")
                            vis_sep = resp_filter.feed(ask_filter.feed("\n\n"))
                            if vis_sep:
                                on_token(vis_sep)
                        last_text_step = step_idx
                        tokens.append(delta)
                        vis_delta = resp_filter.feed(ask_filter.feed(delta))
                        if vis_delta:
                            on_token(vis_delta)
            elif ev_type == "result":
                res_obj = ev.get("result", {})
                final_response_text = res_obj.get("response", "") or ""
                denied = [
                    str(d.get("display_name") or d.get("action") or "tool")
                    for d in res_obj.get("denied_actions", []) or []
                ]

        # Fast path: reuse persistent warm `agy --input-format stream-json` process (0ms init on turn 2+).
        use_warm = bool(self.config.data.get("agent", {}).get("warm_session", True))
        if use_warm:
            is_warm_hit = self._warm_agy.is_compatible(spec)
            on_thought(
                f"Dispatching to warm Antigravity agent (effort={spec.effort})..."
                if is_warm_hit
                else f"Starting warm Antigravity agent (effort={spec.effort})..."
            )
            outcome, warm_err, emitted = await asyncio.to_thread(
                self._warm_agy.try_run_turn,
                spec=spec,
                prompt_builder=lambda briefed: self._build_agy_prompt(
                    prompt, already_briefed=briefed, live_direct=live_direct
                ),
                on_init=_record_conv_id,
                on_event=_handle_event,
            )
            if outcome == "done" or (outcome == "failed" and emitted):
                error = warm_err
                rem_vis = resp_filter.feed(ask_filter.flush()) + resp_filter.flush()
                if rem_vis:
                    on_token(rem_vis)
                if not error and denied:
                    error = (
                        f"permission denied for {', '.join(sorted(set(denied)))} — Tchiko is in review mode; "
                        "enable 'Grant All System Permissions' in Settings (or `/grant-all`) to let the agent act"
                    )
                combined = "".join(tokens).strip() or final_response_text.strip()
                episode = {
                    "prompt": prompt,
                    "steps": captured_steps,
                    "succeeded": bool(combined and not error),
                    "verified": bool(combined and not error and len(captured_steps) >= 2),
                    "recoveries_succeeded": 0,
                    "duration_ms": int((time.monotonic() - started) * 1000),
                }
                if combined and not error:
                    if not tokens:
                        clean_fallback = strip_ask_user_tags(final_response_text)
                        if clean_fallback:
                            await self._stream_markdown(clean_fallback, on_token)
                    self.memory["agy_conversation_ts"] = int(time.time())
                    self._save_memory()
                    return "ok", combined, "", episode
                if combined or tools_ran:
                    return "partial", combined, error or "it returned no final answer", episode
                return "failed", "", error or "it returned an empty response", episode
            if conv_id and outcome == "failed":
                return (
                    "failed",
                    "",
                    warm_err or "could not resume previous conversation",
                    {"prompt": prompt, "steps": captured_steps},
                )
            # Warm session was busy (concurrent turn) or failed before emitting anything: fall back to one-shot.
            if outcome == "busy":
                on_thought("Warm agent busy; running parallel Antigravity turn...")
            elif warm_err:
                on_thought(f"Warm agent unavailable ({warm_err[:100]}); falling back to one-shot...")

        agent_prompt = self._build_agy_prompt(prompt, already_briefed=bool(conv_id), live_direct=live_direct)
        cmd_args = [
            spec.agy_bin, "-p", agent_prompt,
            "--output-format", "stream-json",
            "--add-dir", spec.cwd,
        ]
        if spec.disable_slash_commands:
            cmd_args.append("--disable-slash-commands")
        if spec.skip_permissions:
            cmd_args.append("--dangerously-skip-permissions")
        if spec.model:
            cmd_args.extend(["--model", spec.model])
        if spec.effort:
            cmd_args.extend(["--effort", spec.effort])
        if conv_id:
            cmd_args.extend(["--conversation", conv_id])

        on_thought("Continuing with the Antigravity agent..." if conv_id else "Briefing the Antigravity agent...")
        proc = None
        stderr_task: Optional["asyncio.Task[bytes]"] = None
        started = time.monotonic()

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd_args,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=spec.cwd,
                limit=32 * 1024 * 1024,  # tool-output events can be far larger than the 64 KB default
            )
            assert proc.stdout is not None and proc.stderr is not None
            stderr_task = asyncio.create_task(proc.stderr.read())

            while True:
                line_bytes = await asyncio.wait_for(
                    proc.stdout.readline(), timeout=AGY_EVENT_IDLE_TIMEOUT_SEC
                )
                if not line_bytes:
                    break
                line = line_bytes.decode("utf-8", errors="replace").strip()
                if not line.startswith("{"):
                    continue
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                _handle_event(ev)

            await asyncio.wait_for(proc.wait(), timeout=15.0)
        except asyncio.TimeoutError:
            error = f"no activity from `agy` for {int(AGY_EVENT_IDLE_TIMEOUT_SEC // 60)} minutes, so it was stopped"
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        finally:
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                    await proc.wait()
                except Exception:
                    pass

        rem_vis = resp_filter.feed(ask_filter.flush()) + resp_filter.flush()
        if rem_vis:
            on_token(rem_vis)

        stderr_text = ""
        if stderr_task is not None:
            try:
                stderr_text = (await asyncio.wait_for(stderr_task, timeout=5.0)).decode("utf-8", errors="replace")
            except Exception:
                stderr_task.cancel()
        stderr_tail = next((ln.strip() for ln in reversed(stderr_text.splitlines()) if ln.strip()), "")[:400]

        if not error and proc is not None and proc.returncode not in (0, None):
            error = stderr_tail or f"`agy` exited with code {proc.returncode}"
        if not error and denied:
            error = (
                f"permission denied for {', '.join(sorted(set(denied)))} — Tchiko is in review mode; "
                "enable 'Grant All System Permissions' in Settings (or `/grant-all`) to let the agent act"
            )

        combined = "".join(tokens).strip() or final_response_text.strip()
        episode = {
            "prompt": prompt,
            "steps": captured_steps,
            "succeeded": bool(combined and not error),
            "verified": bool(combined and not error and len(captured_steps) >= 2),
            "recoveries_succeeded": 0,
            "duration_ms": int((time.monotonic() - started) * 1000),
        }
        if combined and not error:
            if not tokens:
                clean_fallback = strip_ask_user_tags(final_response_text)
                if clean_fallback:
                    await self._stream_markdown(clean_fallback, on_token)
            self.memory["agy_conversation_ts"] = int(time.time())
            self._save_memory()
            return "ok", combined, "", episode
        if combined or tools_ran:
            return "partial", combined, error or stderr_tail or "it returned no final answer", episode
        return "failed", "", error or stderr_tail or "it returned an empty response", episode

    async def _maybe_auto_learn(
        self,
        episode: Dict[str, Any],
        on_phase: Optional[Callable[[str, str], None]] = None,
        on_experience_event: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Optional[str]:
        """Distill a verified multi-step episode into a reusable Python Experience when auto-learning is enabled."""
        learning_cfg = self.config.data.get("learning", {})
        if not bool(learning_cfg.get("auto_learn_experiences", True)):
            return None
        exp, msg = await asyncio.to_thread(self.experiences.learn_from_episode, episode)
        if exp is None:
            return None
        if on_phase is not None:
            try:
                on_phase("LEARN", f"Distilled Python experience `{exp.slug}` v{exp.version} ({exp.maturity})")
            except Exception:
                pass
        if on_experience_event is not None:
            try:
                on_experience_event({
                    "event": "learned",
                    "slug": exp.slug,
                    "title": exp.title,
                    "version": exp.version,
                    "maturity": exp.maturity,
                    "risk_tier": exp.risk_tier,
                    "message": msg,
                })
            except Exception:
                pass
        return (
            f"🧠 **Learned Reusable Experience:** `{exp.slug}` `v{exp.version}` "
            f"[{exp.maturity}] — saved as Python tool in `experiences/{exp.slug}/tool.py`. "
            f"Inspect or run it anytime in the **Experiences** tab or via `/exp run {exp.slug}`."
        )

    @staticmethod
    def _strip_think_blocks(raw_text: str) -> Tuple[str, List[str]]:
        """Extract <think>...</think> and <channel|> blocks cleanly so internal reasoning or hallucinated <output> tags never leak into chat output."""
        thoughts: List[str] = []
        text = raw_text
        if "<channel|>" in text:
            parts = text.split("<channel|>", 1)
            if parts[0].strip():
                thoughts.append(parts[0].strip())
            text = parts[1]
        for m in re.finditer(r"<think>(.*?)</think>", text, flags=re.DOTALL | re.IGNORECASE):
            t_body = m.group(1).strip()
            if t_body:
                thoughts.append(t_body)
        cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE)
        if "<think>" in cleaned.lower():
            idx = cleaned.lower().find("<think>")
            tail_thought = cleaned[idx + 7 :].strip()
            if tail_thought:
                thoughts.append(tail_thought)
            cleaned = cleaned[:idx]
        # Strip hallucinated <output>...</output> blocks that some local models emit instead of waiting for real tool execution
        cleaned = re.sub(r"<output>.*?</output>", "", cleaned, flags=re.DOTALL | re.IGNORECASE)
        return cleaned.strip(), thoughts

    @staticmethod
    def _extract_valid_bash_commands(clean_text: str) -> List[str]:
        """Extract executable bash commands from <bash>...</bash> outside <think> blocks, ignoring placeholders."""
        commands: List[str] = []
        placeholders = {
            "command", "your_command", "your_command_here", "<command>",
            "bash_command", "cmd", "ls /path/to/...",
        }
        for m in re.finditer(r"<bash>(.*?)</bash>", clean_text, flags=re.DOTALL | re.IGNORECASE):
            cmd = m.group(1).strip()
            if not cmd or cmd.lower() in placeholders:
                continue
            commands.append(cmd)
        return commands

    @classmethod
    def _extract_tool_actions(cls, clean_text: str) -> List[Dict[str, Any]]:
        """Extract multi-tool calls (`view_file`, `grep`, `patch_file`, `write_file`, `experience`, `bash`, etc.) from LLM output."""
        actions: List[Dict[str, Any]] = []

        # 1. <view_file path="..." start="1" end="120" /> or <view_file path="...">
        for m in re.finditer(
            r'<view_file\s+path=["\']([^"\']+)["\'](?:\s+start=["\']?(\d+)["\']?)?(?:\s+end=["\']?(\d+)["\']?)?\s*/?>',
            clean_text,
            flags=re.IGNORECASE,
        ):
            actions.append(
                {
                    "tool": "view_file",
                    "path": m.group(1),
                    "start": int(m.group(2) or 1),
                    "end": int(m.group(3) or 120),
                }
            )

        # 2. <grep pattern="..." path="..." />
        for m in re.finditer(
            r'<grep\s+pattern=["\']([^"\']+)["\'](?:\s+path=["\']([^"\']+)["\'])?\s*/?>',
            clean_text,
            flags=re.IGNORECASE,
        ):
            actions.append(
                {
                    "tool": "grep",
                    "pattern": m.group(1),
                    "path": m.group(2) or "~",
                }
            )

        # 3. <patch_file path="..."><search>...</search><replace>...</replace></patch_file>
        for m in re.finditer(
            r'<patch_file\s+path=["\']([^"\']+)["\']>\s*<search>(.*?)</search>\s*<replace>(.*?)</replace>\s*</patch_file>',
            clean_text,
            flags=re.DOTALL | re.IGNORECASE,
        ):
            actions.append(
                {
                    "tool": "patch_file",
                    "path": m.group(1),
                    "search": m.group(2),
                    "replace": m.group(3),
                }
            )

        # 4. <write_file path="...">...</write_file>
        for m in re.finditer(
            r'<write_file\s+path=["\']([^"\']+)["\']>(.*?)</write_file>',
            clean_text,
            flags=re.DOTALL | re.IGNORECASE,
        ):
            actions.append(
                {
                    "tool": "write_file",
                    "path": m.group(1),
                    "content": m.group(2).strip("\n"),
                }
            )

        # 5. <containers target="..." />
        for m in re.finditer(
            r'<containers(?:\s+target=["\']([^"\']*)["\'])?\s*/?>',
            clean_text,
            flags=re.IGNORECASE,
        ):
            actions.append({"tool": "containers", "target": (m.group(1) or "").strip()})

        # 6. <systemd unit="..." lines="40" />
        for m in re.finditer(
            r'<systemd(?:\s+unit=["\']([^"\']*)["\'])?(?:\s+lines=["\']?(\d+)["\']?)?\s*/?>',
            clean_text,
            flags=re.IGNORECASE,
        ):
            actions.append(
                {
                    "tool": "systemd",
                    "unit": (m.group(1) or "").strip(),
                    "lines": int(m.group(2) or 40),
                }
            )

        # 7. <network_audit />
        if re.search(r'<network_audit\s*/?>', clean_text, flags=re.IGNORECASE):
            actions.append({"tool": "network_audit"})

        # 8. <disk />
        if re.search(r'<disk\s*/?>', clean_text, flags=re.IGNORECASE):
            actions.append({"tool": "disk"})

        # 9. <gpu />
        if re.search(r'<gpu\s*/?>', clean_text, flags=re.IGNORECASE):
            actions.append({"tool": "gpu"})

        # 10. <tls host="..." />
        for m in re.finditer(
            r'<tls\s+host=["\']([^"\']+)["\']\s*/?>',
            clean_text,
            flags=re.IGNORECASE,
        ):
            actions.append({"tool": "tls", "host": m.group(1).strip()})

        # 11. <git path="..." />
        for m in re.finditer(
            r'<git(?:\s+path=["\']([^"\']*)["\'])?\s*/?>',
            clean_text,
            flags=re.IGNORECASE,
        ):
            actions.append({"tool": "git", "path": (m.group(1) or ".").strip()})

        # 11b. <k8s namespace="..." />
        for m in re.finditer(
            r'<k8s(?:\s+namespace=["\']([^"\']*)["\'])?\s*/?>',
            clean_text,
            flags=re.IGNORECASE,
        ):
            actions.append({"tool": "k8s", "namespace": (m.group(1) or "").strip()})

        # 11c. <logs action="audit|vacuum|rotate" max_size="500M" dry_run="true" />
        for m in re.finditer(
            r'<logs(?:\s+action=["\']([^"\']*)["\'])?(?:\s+max_size=["\']([^"\']*)["\'])?(?:\s+dry_run=["\']([^"\']*)["\'])?\s*/?>',
            clean_text,
            flags=re.IGNORECASE,
        ):
            actions.append(
                {
                    "tool": "logs",
                    "action": (m.group(1) or "audit").strip().lower(),
                    "max_size": (m.group(2) or "500M").strip(),
                    "dry_run": (m.group(3) or "true").strip().lower() != "false",
                }
            )

        # 11d. <pkg action="search|install|remove|update" name="..." dry_run="true" />
        for m in re.finditer(
            r'<pkg\s+action=["\']([^"\']+)["\'](?:\s+name=["\']([^"\']*)["\'])?(?:\s+dry_run=["\']([^"\']*)["\'])?\s*/?>',
            clean_text,
            flags=re.IGNORECASE,
        ):
            actions.append(
                {
                    "tool": "pkg",
                    "action": m.group(1).strip().lower(),
                    "name": (m.group(2) or "").strip(),
                    "dry_run": (m.group(3) or "true").strip().lower() != "false",
                }
            )

        # 11e. <screen question="..." />
        for m in re.finditer(
            r'<screen(?:\s+question=["\']([^"\']*)["\'])?\s*/?>',
            clean_text,
            flags=re.IGNORECASE,
        ):
            actions.append({"tool": "screen", "question": (m.group(1) or "").strip()})

        # 11f. <desktop goal="..." />
        for m in re.finditer(
            r'<desktop\s+goal=["\']([^"\']+)["\']\s*/?>',
            clean_text,
            flags=re.IGNORECASE,
        ):
            actions.append({"tool": "desktop", "goal": m.group(1).strip()})

        # 12. <experience name="slug" params='{"k":"v"}' /> or <experience name="slug">{...}</experience>
        for m in re.finditer(
            r'<experience\s+name=["\']([^"\']+)["\'](?:\s+params=(?:"([^"]*)"|\'([^\']*)\'))?\s*(?:/>|>(.*?)</experience>)',
            clean_text,
            flags=re.DOTALL | re.IGNORECASE,
        ):
            raw_params = (m.group(2) or m.group(3) or m.group(4) or "").strip()
            parsed_params: Dict[str, Any] = {}
            if raw_params:
                try:
                    loaded = json.loads(raw_params)
                    if isinstance(loaded, dict):
                        parsed_params = loaded
                except Exception:
                    parsed_params = {}
            actions.append({"tool": "experience", "name": m.group(1).strip(), "params": parsed_params})

        # 13. <bash>...</bash>
        for cmd in cls._extract_valid_bash_commands(clean_text):
            actions.append({"tool": "bash", "command": cmd})

        return actions

    async def _try_external_llm_with_tools(
        self,
        prompt: str,
        on_thought: Callable[[str], None],
        on_tool_call: Callable[[str, str], None],
        on_token: Callable[[str], None],
        on_complete: Callable[[str], None],
        on_state_change: Callable[[str], None],
        on_approval_needed: Optional[Callable[[str, Callable[[], None], Callable[[], None]], None]],
        on_clarification_needed: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_experience_event: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_phase: Optional[Callable[[str, str], None]] = None,
        *,
        live_direct: bool = False,
    ) -> bool:
        """Run the resilient Do -> Observe -> Try/Catch & Recover -> Verify loop against Gemini or Ollama."""
        matched_skills = [] if live_direct else self.skills.match_skills(prompt)
        skills_block = ""
        if matched_skills:
            skills_block = "\n\nRelevant Runbooks:\n" + "\n\n".join(
                f"### Skill: {s.name}\n{s.body}" for s in matched_skills
            )

        sys_prompt = (
            self._build_context_brief(include_history=False, prompt_hint=prompt, live_direct=live_direct)
            + skills_block
            + "\n\n"
            "Tools. To act, end your message with tool tags, then stop and wait. "
            "Read-only tools can be batched together; mutating tools run one at a time.\n"
            "- Run a shell command: <bash>ls -la ~/.config</bash> (use `<bash>pkexec ...</bash>` for root, never `<pkexec>`)\n"
            "- Run a learned Python Experience tool: <experience name=\"port-socket-inspector\" params='{\"port\": 8000}' />\n"
            "- Ask the user a concise clarifying question before acting (when ambiguous/underspecified):\n"
            "  <ask_user question=\"Which target should I operate on?\" reason=\"Short reason\"><option>Option A</option><option>Option B</option></ask_user>\n"
            "- View file lines: <view_file path=\"/path/to/file\" start=\"1\" end=\"120\" />\n"
            "- Search logs/code: <grep pattern=\"error\" path=\"/path/to/dir\" />\n"
            "- Patch a file (snapshot saved for /undo): <patch_file path=\"/path/to/file\"><search>old</search><replace>new</replace></patch_file>\n"
            "- Write a file: <write_file path=\"/path/to/file\">content</write_file>\n"
            "- Inspect containers: <containers target=\"\" />\n"
            "- Inspect systemd unit: <systemd unit=\"\" lines=\"40\" />\n"
            "- Network & firewall audit: <network_audit />\n"
            "- Disk & inode audit: <disk />\n"
            "- GPU & Ollama/vLLM health: <gpu />\n"
            "- DNS & TLS cert check: <tls host=\"example.com\" />\n"
            "- Git repo status: <git path=\".\" />\n\n"
            "Tool & Recovery rules:\n"
            "- Use real values, never placeholders, and never place tool tags inside <think> blocks.\n"
            "- Never write a command's output yourself (no <output> blocks, no pretend logs). Only tool results are real.\n"
            "- If a tool returns a `[TRY/CATCH]` error block, follow its recovery guidance instead of repeating the same command.\n"
            "- After making a change, run a quick read-only verification check before declaring success.\n"
            "- Use absolute paths or paths starting with `~`.\n"
            "- When the task is finished or cannot proceed, reply with a short summary and no tool tag."
        )

        # Real multi-turn context: earlier chat turns, then the current request (history[-1]).
        messages: List[Dict[str, str]] = []
        for turn in self.memory.get("history", [])[:-1][-6:]:
            role = "assistant" if turn.get("role") == "assistant" else "user"
            content = str(turn.get("content", "")).strip()
            if not content:
                continue
            if messages and messages[-1]["role"] == role:
                messages[-1]["content"] += "\n\n" + content
            else:
                messages.append({"role": role, "content": content})
        if messages and messages[-1]["role"] == "user":
            messages[-1]["content"] += "\n\n" + prompt
        else:
            messages.append({"role": "user", "content": prompt})

        agent_cfg = self.config.data.get("agent", {})
        learning_cfg = self.config.data.get("learning", {})
        from .env_store import gemini_api_key as stored_gemini_api_key

        gemini_key = (
            stored_gemini_api_key()
            or config.get_env("GEMINI_API_KEY", "")
            or agent_cfg.get("gemini_api_key", "")
        ).strip()
        has_gemini = bool(gemini_key) and gemini_key != "your_gemini_api_key_here"
        backend_pref = local_backend_preference(self.config.data)
        api_key = vllm_api_key(self.config.data)
        vllm_target: List[Any] = []    # [base_url, model] once a vLLM server has been found
        ollama_target: List[Any] = []  # [base_url, model] once an Ollama server has been found

        async def _query_llm(cur_messages: List[Dict[str, str]]) -> Optional[str]:
            if has_gemini:
                on_thought("Thinking with Gemini 2.5 Flash...")
                res_txt = await asyncio.to_thread(self._call_gemini_rest, gemini_key, sys_prompt, cur_messages)
                if res_txt:
                    return res_txt
                self._backend_notes.append("**Gemini API:** request failed or returned nothing.")

            # 1. vLLM OpenAI-compatible server (when backend is 'vllm' or 'auto')
            if backend_pref in ("vllm", "auto"):
                if not vllm_target:
                    for base_url in vllm_base_urls(self.config.data):
                        v_models = await asyncio.to_thread(self._list_vllm_models, base_url, api_key)
                        v_model = self._pick_vllm_model(v_models, str(agent_cfg.get("vllm_model", "")))
                        if v_model:
                            vllm_target.extend([base_url, v_model])
                            break
                if vllm_target:
                    v_url, v_model = vllm_target
                    on_thought(f"Thinking with local vLLM model `{v_model}`...")
                    res_txt = await asyncio.to_thread(
                        self._call_local_vllm, v_url, v_model, sys_prompt, cur_messages, api_key
                    )
                    if res_txt:
                        return res_txt
                    self._backend_notes.append(f"**Local vLLM (`{v_model}`):** no reply (timed out or errored).")
                elif backend_pref == "vllm":
                    self._backend_notes.append(
                        "**vLLM:** no server with a chat model at "
                        + ", ".join(vllm_base_urls(self.config.data))
                        + " (run `vllm serve <model> --port 8001` or switch Local Backend to Ollama/Auto in Settings)."
                    )
                    return None

            # 2. Ollama local server (when backend is 'ollama' or 'auto' fallback)
            if backend_pref in ("ollama", "auto"):
                if not ollama_target:
                    for base_url in ollama_base_urls():
                        models = await asyncio.to_thread(self._list_ollama_models, base_url)
                        model = self._pick_ollama_model(models, str(agent_cfg.get("ollama_model", "")))
                        if model:
                            ollama_target.extend([base_url, model])
                            break
                if not ollama_target:
                    self._backend_notes.append(
                        "**Ollama:** no server with a chat model at "
                        + ", ".join(ollama_base_urls())
                        + " (run `ollama serve`, or set `OLLAMA_HOST`)."
                    )
                    return None
                base_url, model = ollama_target
                on_thought(f"Thinking with local Ollama model `{model}`...")
                res_txt = await asyncio.to_thread(self._call_local_ollama, base_url, model, sys_prompt, cur_messages)
                if not res_txt:
                    self._backend_notes.append(f"**Local Ollama (`{model}`):** no reply (timed out or errored).")
                return res_txt
            return None

        async def _run_single_action(act: Dict[str, Any]) -> Tuple[str, ToolResult]:
            cwd_snap = self.memory.get("cwd", str(Path.home()))
            tk = act["tool"]
            if tk == "view_file":
                path = self._resolve_user_path(act["path"])
                on_tool_call("view_file", f"{{'path': {path!r}, 'lines': '{act['start']}-{act['end']}'}}")
                return tk, await asyncio.to_thread(self.toolkit.view_file_lines, path, act["start"], act["end"])
            if tk == "grep":
                path = self._resolve_user_path(act["path"])
                on_tool_call("grep_files", f"{{'pattern': {act['pattern']!r}, 'path': {path!r}}}")
                return tk, await asyncio.to_thread(self.toolkit.grep_files, act["pattern"], path)
            if tk == "patch_file":
                path = self._resolve_user_path(act["path"])
                on_tool_call("patch_file_content", f"{{'path': {path!r}}}")
                return tk, await asyncio.to_thread(
                    self.toolkit.patch_file_content, path, act["search"], act["replace"], True
                )
            if tk == "write_file":
                path = self._resolve_user_path(act["path"])
                on_tool_call("write_file_content", f"{{'path': {path!r}}}")
                return tk, await asyncio.to_thread(self.toolkit.write_file_content, path, act["content"], True)
            if tk == "containers":
                on_tool_call("diagnose_containers", f"{{'target': {act['target']!r}}}")
                return tk, await asyncio.to_thread(self.toolkit.diagnose_containers, act["target"])
            if tk == "systemd":
                on_tool_call("inspect_systemd_unit", f"{{'unit': {act['unit']!r}, 'lines': {act['lines']}}}")
                return tk, await asyncio.to_thread(self.toolkit.inspect_systemd_unit, act["unit"], act["lines"])
            if tk == "network_audit":
                on_tool_call("audit_network_security", "{}")
                return tk, await asyncio.to_thread(self.toolkit.audit_network_security)
            if tk == "disk":
                on_tool_call("audit_disk_and_inodes", "{}")
                return tk, await asyncio.to_thread(self.toolkit.audit_disk_and_inodes)
            if tk == "gpu":
                on_tool_call("diagnose_gpu_and_ai", "{}")
                return tk, await asyncio.to_thread(self.toolkit.diagnose_gpu_and_ai)
            if tk == "tls":
                on_tool_call("diagnose_dns_and_tls", f"{{'host': {act['host']!r}}}")
                return tk, await asyncio.to_thread(self.toolkit.diagnose_dns_and_tls, act["host"])
            if tk == "git":
                path = self._resolve_user_path(act["path"])
                on_tool_call("inspect_git_repo", f"{{'path': {path!r}}}")
                return tk, await asyncio.to_thread(self.toolkit.inspect_git_repo, path)
            if tk == "k8s":
                ns = act.get("namespace", "")
                on_tool_call("diagnose_kubernetes", f"{{'namespace': {ns!r}}}")
                return tk, await asyncio.to_thread(self.toolkit.diagnose_kubernetes, ns)
            if tk == "logs":
                sub_act = act.get("action", "audit")
                on_tool_call("manage_logs", f"{{'action': {sub_act!r}}}")
                if sub_act == "vacuum":
                    return tk, await asyncio.to_thread(
                        self.toolkit.vacuum_journald, act.get("max_size", "500M"), "", bool(act.get("dry_run", True))
                    )
                if sub_act == "rotate":
                    return tk, await asyncio.to_thread(self.toolkit.rotate_logs, "/etc/logrotate.conf", bool(act.get("dry_run", True)))
                return tk, await asyncio.to_thread(self.toolkit.audit_log_sizes)
            if tk == "pkg":
                sub_act = act.get("action", "search")
                pkg_name = act.get("name", "")
                dry = bool(act.get("dry_run", True))
                on_tool_call("package_manager", f"{{'action': {sub_act!r}, 'name': {pkg_name!r}, 'dry_run': {dry}}}")
                pm = self.toolkit.packages
                if sub_act == "install":
                    return tk, await asyncio.to_thread(pm.install, pkg_name, dry)
                if sub_act == "remove":
                    return tk, await asyncio.to_thread(pm.remove, pkg_name, dry)
                if sub_act == "update":
                    return tk, await asyncio.to_thread(pm.update, dry)
                return tk, await asyncio.to_thread(pm.search, pkg_name)
            if tk == "screen":
                q = act.get("question") or "Describe what is on my screen and highlight any errors or issues."
                on_tool_call("analyze_screen", f"{{'question': {q!r}}}")
                live_jpg = (
                    self.desktop_agent.screen_stream.get_latest_jpeg(wait_sec=0.3)
                    if self.desktop_agent.screen_stream.is_running
                    else None
                )
                return tk, await asyncio.to_thread(self.toolkit.analyze_screen, q, live_jpg)
            if tk == "desktop":
                g = act.get("goal") or ""
                on_tool_call("desktop_control", f"{{'goal': {g!r}}}")
                cancel_seq = self.desktop_agent._cancel_seq
                res_d = await asyncio.to_thread(
                    self.desktop_agent.run_goal,
                    g,
                    lambda step, kind, narr: (
                        on_thought(f"Step {step} [{kind}]: {narr}"),
                        self._on_desktop_narrate(narr) if self._on_desktop_narrate else None,
                    ),
                    self._on_desktop_active,
                    cancel_seq=cancel_seq,
                )
                return tk, res_d
            if tk == "experience":
                exp_slug = act["name"]
                exp_params = act.get("params") or {}
                exp = self.experiences.get_experience(exp_slug)
                if exp is None:
                    return tk, ToolResult(
                        ok=False,
                        title="Experience Not Found",
                        output=f"No experience named `{exp_slug}` exists.",
                        exit_code=127,
                    )
                needs_review = (
                    exp.risk_tier != "SAFE_READONLY"
                    and not self.config.is_all_permissions_approved()
                    and self.config.data.get("permissions", {}).get("tool_execution_policy") != "always-proceed"
                )
                if needs_review:
                    label = f"experience:{exp.slug} ({exp.risk_tier})"
                    if on_approval_needed is None:
                        self.toolkit._append_audit_entry(
                            "bash_blocked",
                            label,
                            exit_code=126,
                            ok=False,
                            risk_tier=exp.risk_tier,
                            detail="Experience requires approval but no approval handler is connected",
                        )
                        return tk, ToolResult(
                            ok=False,
                            title="Approval Required",
                            output=f"Experience `{exp.slug}` requires user approval before running.",
                            exit_code=126,
                        )
                    loop = asyncio.get_running_loop()
                    approval_fut: asyncio.Future[bool] = loop.create_future()
                    on_state_change("thinking")
                    on_token(f"🔒 **Approval Required** for Python Experience `{exp.slug}` (`{exp.risk_tier}`)...\n")

                    def _approve_exp() -> None:
                        if not approval_fut.done():
                            loop.call_soon_threadsafe(approval_fut.set_result, True)

                    def _deny_exp() -> None:
                        if not approval_fut.done():
                            loop.call_soon_threadsafe(approval_fut.set_result, False)

                    on_approval_needed(label, _approve_exp, _deny_exp)
                    if not await approval_fut:
                        return tk, ToolResult(
                            ok=False,
                            title="Experience Cancelled",
                            output=f"User denied execution of experience `{exp.slug}`.",
                            exit_code=126,
                        )
                    on_state_change("executing")

                on_tool_call("run_experience", f"{{'slug': {exp.slug!r}, 'params': {exp_params!r}}}")
                res_exp = await asyncio.to_thread(self.experiences.run_experience, exp.slug, exp_params)
                if on_experience_event is not None:
                    try:
                        updated_exp = self.experiences.get_experience(exp.slug) or exp
                        on_experience_event({
                            "event": "used",
                            "slug": updated_exp.slug,
                            "title": updated_exp.title,
                            "version": updated_exp.version,
                            "maturity": updated_exp.maturity,
                            "ok": res_exp.ok,
                        })
                    except Exception:
                        pass
                return tk, res_exp

            cmd = act["command"]
            if self.config.requires_manual_review(cmd):
                if on_approval_needed is None:
                    tier, _ = self.config.classify_command(cmd)
                    self.toolkit._append_audit_entry(
                        "bash_blocked",
                        cmd,
                        exit_code=126,
                        ok=False,
                        risk_tier=tier,
                        detail="Manual approval required but no approval handler is connected",
                    )
                    return tk, ToolResult(
                        ok=False,
                        title="Approval Required",
                        output=f"Command blocked until approved: `{cmd}`",
                        exit_code=126,
                    )
                loop = asyncio.get_running_loop()
                approval_fut = loop.create_future()
                on_state_change("thinking")
                on_token(f"🔒 **Approval Required** for `{cmd}`...\n")

                def _approve() -> None:
                    if not approval_fut.done():
                        loop.call_soon_threadsafe(approval_fut.set_result, True)

                def _deny() -> None:
                    if not approval_fut.done():
                        loop.call_soon_threadsafe(approval_fut.set_result, False)

                on_approval_needed(cmd, _approve, _deny)
                approved = await approval_fut
                if not approved:
                    return tk, ToolResult(
                        ok=False,
                        title="Command Cancelled",
                        output=f"User denied execution of `{cmd}`.",
                        exit_code=126,
                    )
                on_state_change("executing")
                res_cmd = await asyncio.to_thread(
                    self.toolkit.run_shell_command, cmd, cwd_snap, LLM_TOOL_BASH_TIMEOUT_SEC, True
                )
            else:
                on_tool_call("run_shell_command", f"{{'command': {cmd!r}, 'cwd': {cwd_snap!r}}}")
                res_cmd = await asyncio.to_thread(
                    self.toolkit.run_shell_command, cmd, cwd_snap, LLM_TOOL_BASH_TIMEOUT_SEC
                )
            self.memory["last_command"] = cmd
            self.memory["last_output"] = res_cmd.output
            self._save_memory()
            return tk, res_cmd

        agent_loop = ResilientAgentLoop(
            query_llm=_query_llm,
            strip_think=self._strip_think_blocks,
            extract_actions=self._extract_tool_actions,
            execute_action=_run_single_action,
            rollback_tx=self.toolkit.rollback_transaction,
            on_thought=on_thought,
            on_token=on_token,
            on_state_change=on_state_change,
            on_phase=on_phase,
            stream_markdown=self._stream_markdown,
            max_steps=int(learning_cfg.get("max_loop_steps", LLM_MAX_TOOL_STEPS) or LLM_MAX_TOOL_STEPS),
            auto_rollback=bool(learning_cfg.get("auto_rollback_on_failure", False)),
        )
        handled, trace = await agent_loop.run(prompt, messages)
        if not handled:
            return False

        # Save structured episode for manual `/learn` or automatic Experience distillation
        episode = trace.to_episode_dict()
        self.last_episode = episode

        if trace.asked_user is not None:
            clar = trace.asked_user
            self.memory["pending_task"] = PendingTask(
                id=clar.id,
                original_prompt=prompt,
                question=clar.question,
                options=list(clar.options),
                context=clar.context,
                created_at=time.time(),
            ).to_dict()
            self._save_memory()
            if on_clarification_needed is not None:
                try:
                    on_clarification_needed(clar.to_dict())
                except Exception:
                    pass
            on_complete(trace.final_text)
            return True

        final_summary = trace.final_text or "Completed."
        if trace.succeeded:
            learned_note = await self._maybe_auto_learn(episode, on_phase, on_experience_event)
            if learned_note:
                await self._stream_markdown("\n\n" + learned_note, on_token)
                final_summary = (final_summary + "\n\n" + learned_note).strip()

        on_complete(final_summary)
        return True

    @staticmethod
    def _native_tool_declarations() -> List[Dict[str, Any]]:
        """OpenAI/Ollama & Gemini compatible native function-calling tool schemas."""
        return [
            {
                "name": "bash",
                "description": "Execute a Linux bash command on the host machine.",
                "parameters": {
                    "type": "object",
                    "properties": {"command": {"type": "string", "description": "Shell command to run"}},
                    "required": ["command"],
                },
            },
            {
                "name": "view_file",
                "description": "Read a slice of a file with line numbers.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "start": {"type": "integer"},
                        "end": {"type": "integer"},
                    },
                    "required": ["path"],
                },
            },
            {
                "name": "grep",
                "description": "Search files for a text pattern.",
                "parameters": {
                    "type": "object",
                    "properties": {"pattern": {"type": "string"}, "path": {"type": "string"}},
                    "required": ["pattern"],
                },
            },
            {
                "name": "diagnose_kubernetes",
                "description": "Inspect Kubernetes nodes, pods, warning events, quotas, and CRDs.",
                "parameters": {
                    "type": "object",
                    "properties": {"namespace": {"type": "string"}},
                },
            },
        ]

    @staticmethod
    def _native_call_to_tag(name: str, args: Dict[str, Any]) -> str:
        """Convert a native Gemini/Ollama functionCall object into Tchiko's canonical ReAct tag."""
        n = str(name or "").strip().lower()
        if n == "bash" and args.get("command"):
            return f"<bash>{args['command']}</bash>"
        if n == "view_file" and args.get("path"):
            s = int(args.get("start", 1) or 1)
            e = int(args.get("end", 120) or 120)
            p_esc = html.escape(str(args["path"]), quote=True)
            return f'<view_file path="{p_esc}" start="{s}" end="{e}" />'
        if n == "grep" and args.get("pattern"):
            pat_esc = html.escape(str(args["pattern"]), quote=True)
            p_esc = html.escape(str(args.get("path", ".")), quote=True)
            return f'<grep pattern="{pat_esc}" path="{p_esc}" />'
        if n in ("diagnose_kubernetes", "k8s"):
            ns_esc = html.escape(str(args.get("namespace", "")), quote=True)
            return f'<k8s namespace="{ns_esc}" />'
        return ""

    @classmethod
    def _call_gemini_rest(
        cls,
        api_key: str,
        sys_prompt: str,
        messages: List[Dict[str, str]],
        use_native_tools: bool = True,
    ) -> Optional[str]:
        """Call Gemini REST `streamGenerateContent` with native function calling support."""
        from .env_store import gemini_base_url

        url = f"{gemini_base_url()}/v1beta/models/gemini-2.5-flash:streamGenerateContent?alt=sse"
        payload: Dict[str, Any] = {
            "system_instruction": {"parts": [{"text": sys_prompt}]},
            "contents": [
                {"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                for m in messages
            ],
        }
        if use_native_tools:
            payload["tools"] = [{"functionDeclarations": cls._native_tool_declarations()}]
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                method="POST",
            )
            out_parts: List[str] = []
            with urllib.request.urlopen(req, timeout=60) as resp:
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data:"):
                        continue
                    chunk_str = line[5:].strip()
                    if not chunk_str or chunk_str == "[DONE]":
                        continue
                    try:
                        chunk = json.loads(chunk_str)
                    except Exception:
                        continue
                    for cand in chunk.get("candidates", []):
                        for part in cand.get("content", {}).get("parts", []):
                            if "text" in part and part["text"]:
                                out_parts.append(part["text"])
                            elif "functionCall" in part:
                                fc = part["functionCall"]
                                tag = cls._native_call_to_tag(fc.get("name", ""), fc.get("args") or {})
                                if tag:
                                    out_parts.append("\n" + tag + "\n")
            return "".join(out_parts) or None
        except Exception:
            return None

    _VLLM_MODELS_CACHE: Dict[str, Tuple[float, List[str]]] = {}

    @classmethod
    def _list_vllm_models(cls, base_url: str, api_key: str = "") -> List[str]:
        now = time.monotonic()
        cached = cls._VLLM_MODELS_CACHE.get(base_url)
        if cached is not None and (now - cached[0]) < 20.0:
            return cached[1]
        headers: Dict[str, str] = {}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        try:
            req = urllib.request.Request(f"{base_url}/v1/models", headers=headers, method="GET")
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                ids = [str(m.get("id", "")).strip() for m in (data.get("data") or []) if m.get("id")]
                cls._VLLM_MODELS_CACHE[base_url] = (now, ids)
                return ids
        except Exception:
            return []

    @staticmethod
    def _pick_vllm_model(models: List[str], override: str = "") -> Optional[str]:
        """Choose the active vLLM chat model (explicit override if served, else first non-ASR/embed model)."""
        if not models:
            return None
        if override and override in models:
            return override
        chat = [
            m
            for m in models
            if not any(tok in m.lower() for tok in ("embed", "whisper", "asr", "rerank", "tts"))
        ]
        return chat[0] if chat else models[0]

    @classmethod
    def _call_local_vllm(
        cls,
        base_url: str,
        model_name: str,
        sys_prompt: str,
        messages: List[Dict[str, str]],
        api_key: str = "",
        on_chunk: Optional[Callable[[str], None]] = None,
        use_native_tools: bool = False,
    ) -> Optional[str]:
        """Call a local vLLM OpenAI-compatible `/v1/chat/completions` endpoint with SSE streaming."""
        payload: Dict[str, Any] = {
            "model": model_name,
            "stream": True,
            "temperature": 0.2,
            "messages": [{"role": "system", "content": sys_prompt}] + messages,
        }
        if use_native_tools:
            payload["tools"] = [
                {"type": "function", "function": decl}
                for decl in cls._native_tool_declarations()
            ]
        headers: Dict[str, str] = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        try:
            req = urllib.request.Request(
                f"{base_url}/v1/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            chunks: List[str] = []
            pending_calls: Dict[int, Dict[str, str]] = {}
            with urllib.request.urlopen(req, timeout=240) as c_resp:
                for raw_line in c_resp:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line or not line.startswith("data:"):
                        continue
                    body = line[5:].strip()
                    if body == "[DONE]":
                        break
                    try:
                        c_data = json.loads(body)
                    except Exception:
                        continue
                    choices = c_data.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    text_part = delta.get("content") or ""
                    if text_part:
                        chunks.append(text_part)
                        if on_chunk is not None:
                            on_chunk(text_part)
                    for tc in delta.get("tool_calls") or []:
                        idx = int(tc.get("index", 0) or 0)
                        fn = tc.get("function") or {}
                        entry = pending_calls.setdefault(idx, {"name": "", "arguments": ""})
                        if fn.get("name"):
                            entry["name"] += str(fn["name"])
                        if fn.get("arguments"):
                            entry["arguments"] += str(fn["arguments"])
            for idx in sorted(pending_calls):
                entry = pending_calls[idx]
                try:
                    args = json.loads(entry["arguments"] or "{}")
                except Exception:
                    args = {}
                tag = cls._native_call_to_tag(entry["name"], args)
                if tag:
                    chunks.append("\n" + tag + "\n")
            return "".join(chunks) or None
        except Exception:
            return None

    _OLLAMA_MODELS_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}

    @classmethod
    def _list_ollama_models(cls, base_url: str) -> List[Dict[str, Any]]:
        now = time.monotonic()
        cached = cls._OLLAMA_MODELS_CACHE.get(base_url)
        if cached is not None and (now - cached[0]) < 60.0:
            return cached[1]
        try:
            with urllib.request.urlopen(f"{base_url}/api/tags", timeout=2.0) as resp:
                models = list(json.loads(resp.read().decode("utf-8")).get("models", []))
                cls._OLLAMA_MODELS_CACHE[base_url] = (now, models)
                return models
        except Exception:
            return []

    @staticmethod
    def _pick_ollama_model(models: List[Dict[str, Any]], override: str = "") -> Optional[str]:
        """Choose the local chat model: explicit `agent.ollama_model`, then the known-good list,
        then the largest tool-capable model that fits comfortably in memory (never an embedding
        or speech model just because it happens to be listed first)."""
        chat = []
        for m in models:
            name = m.get("name", "")
            caps = m.get("capabilities") or []
            if not name or "embed" in name or (caps and "completion" not in caps):
                continue
            chat.append(m)
        names = [m["name"] for m in chat]
        if override and override in names:
            return override
        for pref in ("gemma4:e4b", "qwen2.5:14b", "lfm2.5:8b", "llama3.2:latest", "qwen2.5-coder:1.5b"):
            if pref in names:
                return pref
        if not chat:
            return None
        max_bytes = 12 * 1024**3
        fits = [m for m in chat if 0 < int(m.get("size", 0) or 0) <= max_bytes]
        if fits:
            best = max(fits, key=lambda m: ("tools" in (m.get("capabilities") or []), int(m.get("size", 0))))
            return str(best["name"])
        return str(min(chat, key=lambda m: int(m.get("size", 0) or 0))["name"])

    @classmethod
    def _call_local_ollama(
        cls,
        base_url: str,
        model_name: str,
        sys_prompt: str,
        messages: List[Dict[str, str]],
        on_chunk: Optional[Callable[[str], None]] = None,
        use_native_tools: bool = False,
    ) -> Optional[str]:
        payload: Dict[str, Any] = {
            "model": model_name,
            "stream": True,
            "keep_alive": "15m",
            # Ollama's default context window silently truncates the briefing plus tool results.
            "options": {"num_ctx": 16384},
            "messages": [{"role": "system", "content": sys_prompt}] + messages,
        }
        if use_native_tools:
            payload["tools"] = [
                {"type": "function", "function": decl}
                for decl in cls._native_tool_declarations()
            ]
        try:
            req = urllib.request.Request(
                f"{base_url}/api/chat",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            # Generous: the first call may have to load the model into memory.
            chunks: List[str] = []
            with urllib.request.urlopen(req, timeout=240) as c_resp:
                for raw_line in c_resp:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    try:
                        c_data = json.loads(line)
                    except Exception:
                        continue
                    msg = c_data.get("message", {}) or {}
                    delta = msg.get("content", "")
                    if delta:
                        chunks.append(delta)
                        if on_chunk is not None:
                            on_chunk(delta)
                    for tc in msg.get("tool_calls") or []:
                        fn = tc.get("function") or {}
                        args = fn.get("arguments") or {}
                        if isinstance(args, str):
                            try:
                                args = json.loads(args)
                            except Exception:
                                args = {}
                        tag = cls._native_call_to_tag(fn.get("name", ""), args)
                        if tag:
                            chunks.append("\n" + tag + "\n")
                    if c_data.get("done"):
                        break
            return "".join(chunks) or None
        except Exception:
            return None

    async def _try_handle_slash_commands(
        self,
        prompt: str,
        on_thought: Callable[[str], None],
        on_tool_call: Callable[[str, str], None],
        on_token: Callable[[str], None],
        on_complete: Callable[[str], None],
        on_state_change: Callable[[str], None],
        on_approval_needed: Optional[Callable[[str, Callable[[], None], Callable[[], None]], None]],
        on_experience_event: Optional[Callable[[Dict[str, Any]], None]] = None,
        *,
        live_direct: bool = False,
    ) -> bool:
        lower = prompt.lower().strip()

        if lower in ("/help", "help"):
            help_text = (
                "### 🐾 Tchiko Autonomous Agent — Reference\n"
                "- **Natural Language & DevOps:**\n"
                "  - *\"create an ssh key for my hetzner server in OpenSSH format\"* *(auto-copies `.pub` key!)*\n"
                "  - *\"add hetzner server 95.216.1.2 to ssh config\"*\n"
                "  - *\"create a folder on Desktop named my-app and init git\"*\n"
                "  - *\"what is using port 8000\"* or *\"kill port 8000\"*\n"
                "  - *\"find files named *.py in ~/Desktop\"*\n"
                "- **Context & Memory:**\n"
                "  - *\"remember my hetzner ip is 95.216.10.20\"*, *\"copy it\"*, *\"retry\"*, *\"cd ~/Desktop\"*\n"
                "- **Learning & Python Experiences:**\n"
                "  - `/experiences` — List all learned Python Experience tools & maturity stats\n"
                "  - `/exp run <slug> [json]` — Run a learned Python Experience script\n"
                "  - `/exp test <slug>` — Dry-run / self-test an Experience without mutating the host\n"
                "  - `/exp show <slug>` — View an Experience's Python script & manifest\n"
                "  - `/learn [name]` — Distill the last completed task into a reusable Python Experience\n"
                "- **Slash Commands:**\n"
                "  - `/doctor` — Run 5-point Ubuntu System Doctor diagnostic\n"
                "  - `/containers [name]` — Inspect Docker/Podman containers & crash logs\n"
                "  - `/systemd [unit]` — Inspect failed systemd units or unit journal logs\n"
                "  - `/net` — Audit listening sockets, established TCP & UFW/nftables firewall\n"
                "  - `/disk` — Audit filesystem space, inodes, journald & `~` usage\n"
                "  - `/gpu` — Check NVIDIA/AMD GPU VRAM & local Ollama/vLLM servers\n"
                "  - `/tls <host>` — Audit DNS resolution & TLS certificate expiry\n"
                "  - `/git [path]` — Inspect Git branch, status, commits & remotes\n"
                "  - `/k8s [namespace]` — Inspect Kubernetes nodes, pods, events, quotas & CRDs\n"
                "  - `/logs [audit|vacuum|rotate]` — Audit `/var/log` & journald sizes or vacuum/rotate\n"
                "  - `/pkg <search|install|remove|update> [name]` — Cross-distro package manager (dry-run by default)\n"
                "  - `/screen [question]` — Capture & analyze your desktop screen with local Ollama vision\n"
                "  - `/desktop <goal>` — Visually control mouse & keyboard on your desktop like a human\n"
                "  - `/tasks` — List currently running parallel tasks\n"
                "  - `/audit-log [limit]` — View append-only security audit log of shell & file actions\n"
                "  - `/skills [name]` — List or inspect loaded `skills/*.md` runbooks\n"
                "  - `/undo` / `/rollback [id|list]` — Roll back file patches or writes\n"
                "  - `/memory` — Inspect or clear Tchiko's persistent memory & notes\n"
                "  - `/new` — Start a fresh conversation (keeps saved notes)\n"
                "  - `/sysinfo` — Live Ubuntu CPU, RAM, Disk & Uptime report\n"
                "  - `/run <command>` or `$ <command>` — Execute any Linux bash command\n"
                "  - `/procs` — List top CPU/Memory processes\n"
                "  - `/files [path]` — Inspect directory contents\n"
                "  - `/open <app-or-url>` — Launch an Ubuntu desktop app, folder, or URL\n"
                "  - `/permissions` — View current Antigravity & Linux permission state"
            )
            on_thought("Formatting Tchiko command reference...")
            await self._stream_markdown(help_text, on_token)
            on_state_change("idle")
            on_complete(help_text)
            return True

        if lower in ("/new", "/reset", "new chat", "start over"):
            self.reset_conversation()
            msg = "🧼 **Fresh start.** Previous conversation context cleared; saved notes are kept."
            await self._stream_markdown(msg, on_token)
            on_state_change("idle")
            on_complete(msg)
            return True

        if lower in ("/experiences", "/exp", "/exps"):
            out = self.experiences.format_experiences_index()
            await self._stream_markdown(out, on_token)
            on_state_change("idle")
            on_complete(out)
            return True

        if lower in ("/desktop lessons", "/desktop rules"):
            lessons = self.desktop_agent.recorder.list_lessons(limit=30)
            out = (
                "### 🧠 Learned Desktop Control Rules\n" + "\n".join(f"- {r}" for r in lessons)
                if lessons
                else "No desktop lessons recorded yet. Teach one with `/desktop teach <rule>`."
            )
            await self._stream_markdown(out, on_token)
            on_state_change("idle")
            on_complete(out)
            return True

        if lower.startswith("/desktop teach "):
            rule = prompt.strip()[len("/desktop teach "):].strip()
            self.desktop_agent.recorder.record_lesson(rule, goal="user_taught")
            out = f"✅ **Learned desktop rule:** {rule}"
            await self._stream_markdown(out, on_token)
            on_state_change("happy")
            on_complete(out)
            return True

        has_pending_clar = (not live_direct) and bool(self.memory.get("pending_task"))
        exec_mode = detect_execution_mode(prompt)
        if (
            lower.startswith("/desktop ")
            or lower.startswith("/use ")
            or (
                not has_pending_clar
                and (
                    exec_mode == "mouse"
                    or try_instant_desktop_action(prompt) is not None
                )
            )
        ):
            if lower.startswith("/desktop "):
                goal = prompt.strip()[9:].strip()
            elif lower.startswith("/use "):
                goal = prompt.strip()[5:].strip()
            elif exec_mode == "mouse":
                goal = strip_execution_mode_hint(prompt)
            else:
                goal = prompt.strip()
            force_vis = exec_mode == "mouse"
            on_thought(f"Starting visual desktop control: {goal}")
            on_state_change("executing")
            on_tool_call("desktop_control", f"{{'goal': {goal!r}}}")

            def _on_dstep(step_i: int, kind: str, narr: str) -> None:
                on_thought(f"Step {step_i} [{kind}]: {narr}")
                if self._on_desktop_narrate is not None and narr:
                    try:
                        self._on_desktop_narrate(narr)
                    except Exception:
                        pass

            cancel_seq = self.desktop_agent._cancel_seq
            res = await asyncio.to_thread(
                self.desktop_agent.run_goal,
                goal,
                _on_dstep,
                self._on_desktop_active,
                None,
                force_vis,
                cancel_seq=cancel_seq,
            )
            await self._stream_markdown(res.output, on_token)
            on_state_change("happy" if res.ok else "alert")
            on_complete(res.output)
            return True

        if lower == "/screen" or lower.startswith("/screen ") or exec_mode == "screen":
            q = prompt.strip()[7:].strip() if lower.startswith("/screen") else prompt.strip()
            q = q or "Describe what is on my screen and highlight any errors or issues."
            on_thought("Capturing your screen and analyzing it with local Ollama vision...")
            on_state_change("executing")
            on_tool_call("analyze_screen", f"{{'question': {q!r}}}")
            live_jpg = (
                self.desktop_agent.screen_stream.get_latest_jpeg(wait_sec=0.3)
                if self.desktop_agent.screen_stream.is_running
                else None
            )
            res = await asyncio.to_thread(self.toolkit.analyze_screen, q, live_jpg)
            await self._stream_markdown(res.output, on_token)
            on_state_change("happy" if res.ok else "alert")
            on_complete(res.output)
            return True

        if lower in ("/tasks", "/jobs"):
            running = self.list_active_tasks()
            if not running:
                out = "No other background tasks are currently running."
            else:
                rows = [f"- **Task #{t['id']}** (`{t['elapsed_sec']}s`): `{t['prompt']}`" for t in running]
                out = f"### ⚡ Active Parallel Tasks ({len(running)})\n" + "\n".join(rows)
            await self._stream_markdown(out, on_token)
            on_state_change("idle")
            on_complete(out)
            return True

        if lower == "/audit-log" or lower.startswith("/audit-log "):
            lim_str = prompt.strip()[len("/audit-log"):].strip()
            limit = int(lim_str) if lim_str.isdigit() else 25
            res = self.toolkit.get_audit_log(limit=limit)
            await self._stream_markdown(res.output, on_token)
            on_state_change("idle")
            on_complete(res.output)
            return True

        if lower == "/k8s" or lower.startswith("/k8s "):
            ns = prompt.strip()[4:].strip()
            on_thought(f"Auditing Kubernetes cluster ({ns or 'all namespaces'})...")
            on_state_change("executing")
            on_tool_call("diagnose_kubernetes", f"{{'namespace': {ns!r}}}")
            res = await asyncio.to_thread(self.toolkit.diagnose_kubernetes, ns)
            await self._stream_markdown(res.output, on_token)
            on_state_change("happy" if res.ok else "alert")
            on_complete(res.output)
            return True

        if lower == "/logs" or lower.startswith("/logs "):
            arg = prompt.strip()[5:].strip().lower()
            on_state_change("executing")
            if arg.startswith("vacuum"):
                parts = arg.split()
                size = parts[1] if len(parts) > 1 and parts[1] != "--apply" else "500M"
                dry = "--apply" not in parts
                on_tool_call("vacuum_journald", f"{{'max_size': {size!r}, 'dry_run': {dry}}}")
                res = await asyncio.to_thread(self.toolkit.vacuum_journald, size, "", dry)
            elif arg.startswith("rotate"):
                dry = "--apply" not in arg
                on_tool_call("rotate_logs", f"{{'dry_run': {dry}}}")
                res = await asyncio.to_thread(self.toolkit.rotate_logs, "/etc/logrotate.conf", dry)
            else:
                on_tool_call("audit_log_sizes", "{}")
                res = await asyncio.to_thread(self.toolkit.audit_log_sizes)
            await self._stream_markdown(res.output, on_token)
            on_state_change("happy" if res.ok else "alert")
            on_complete(res.output)
            return True

        if lower.startswith("/pkg "):
            parts = prompt.strip()[5:].strip().split()
            sub = parts[0].lower() if parts else "search"
            dry = "--apply" not in parts
            clean_args = [p for p in parts[1:] if p != "--apply"]
            pkg_name = clean_args[0] if clean_args else ""
            pm = self.toolkit.packages
            on_state_change("executing")
            on_tool_call("package_manager", f"{{'backend': {pm.backend!r}, 'action': {sub!r}, 'pkg': {pkg_name!r}, 'dry_run': {dry}}}")
            if sub == "install":
                res = await asyncio.to_thread(pm.install, pkg_name, dry)
            elif sub == "remove":
                res = await asyncio.to_thread(pm.remove, pkg_name, dry)
            elif sub == "update":
                res = await asyncio.to_thread(pm.update, dry)
            else:
                res = await asyncio.to_thread(pm.search, pkg_name)
            out = f"### 📦 Package Manager (`{pm.backend}`)\n```text\n{res.output}\n```"
            await self._stream_markdown(out, on_token)
            on_state_change("happy" if res.ok else "alert")
            on_complete(out)
            return True

        if lower.startswith("/exp "):
            rest = prompt.strip()[5:].strip()
            parts = rest.split(None, 2)
            sub = parts[0].lower() if parts else ""
            slug = parts[1].strip() if len(parts) > 1 else ""
            extra = parts[2].strip() if len(parts) > 2 else ""

            if sub in ("run", "test", "dry-run") and slug:
                dry = sub in ("test", "dry-run")
                params: Dict[str, Any] = {}
                if extra:
                    try:
                        loaded = json.loads(extra)
                        if isinstance(loaded, dict):
                            params = loaded
                    except Exception:
                        pass
                on_thought(f"{'Dry-running' if dry else 'Running'} Python Experience `{slug}`...")
                on_state_change("executing")
                on_tool_call("run_experience", f"{{'slug': {slug!r}, 'dry_run': {dry}}}")
                res = await asyncio.to_thread(self.experiences.run_experience, slug, params, dry)
                if not dry and on_experience_event is not None:
                    exp_obj = self.experiences.get_experience(slug)
                    if exp_obj is not None:
                        try:
                            on_experience_event({
                                "event": "used",
                                "slug": exp_obj.slug,
                                "title": exp_obj.title,
                                "version": exp_obj.version,
                                "maturity": exp_obj.maturity,
                                "ok": res.ok,
                            })
                        except Exception:
                            pass
                icon = "✅" if res.ok else "⚠️"
                out = f"{icon} **{res.title}** (`exit={res.exit_code}`, `{res.duration_ms}ms`)\n```text\n{res.output}\n```"
                await self._stream_markdown(out, on_token)
                on_state_change("happy" if res.ok else "alert")
                on_complete(out)
                return True

            if sub == "show" and slug:
                exp = self.experiences.get_experience(slug)
                if exp is None:
                    out = f"⚠️ Experience `{slug}` not found."
                else:
                    code = self.experiences.get_script_source(slug)
                    out = (
                        f"### 🧠 Experience: `{exp.slug}` `v{exp.version}` [{exp.maturity}]\n"
                        f"- **Title:** {exp.title}\n"
                        f"- **Description:** {exp.description}\n"
                        f"- **Category:** `{exp.category}` · **Risk Tier:** `{exp.risk_tier}`\n"
                        f"- **Stats:** `{exp.runs}` runs, `{int(round(exp.success_rate * 100))}%` success, `{exp.recoveries}` recoveries\n"
                        f"- **Triggers:** {', '.join(f'`{t}`' for t in exp.triggers)}\n\n"
                        f"```python\n{code[:4000]}\n```"
                    )
                await self._stream_markdown(out, on_token)
                on_state_change("idle")
                on_complete(out)
                return True

            if sub == "approve" and slug:
                exp = self.experiences.approve_experience(slug)
                out = (
                    f"✅ Approved Experience `{exp.slug}` -> `{exp.maturity}`."
                    if exp
                    else f"⚠️ Experience `{slug}` not found."
                )
                await self._stream_markdown(out, on_token)
                on_state_change("happy" if exp else "alert")
                on_complete(out)
                return True

            if sub == "rollback" and slug:
                ok_rb, msg_rb = self.experiences.rollback_version(slug)
                out = ("↩️ " if ok_rb else "⚠️ ") + msg_rb
                await self._stream_markdown(out, on_token)
                on_state_change("happy" if ok_rb else "alert")
                on_complete(out)
                return True

            out = "Usage: `/exp run <slug> [json]`, `/exp test <slug>`, `/exp show <slug>`, `/exp approve <slug>`, `/exp rollback <slug>`"
            await self._stream_markdown(out, on_token)
            on_state_change("idle")
            on_complete(out)
            return True

        if lower == "/learn" or lower.startswith("/learn "):
            custom_name = prompt.strip()[6:].strip()
            ep = self.last_episode
            if not ep and self.memory.get("last_command"):
                ep = {
                    "prompt": custom_name or self.memory.get("last_command", "learned-command"),
                    "steps": [
                        {
                            "tool": "bash",
                            "args_summary": self.memory.get("last_command", ""),
                            "ok": True,
                        }
                    ],
                    "succeeded": True,
                    "verified": True,
                    "recoveries_succeeded": 0,
                }
            if not ep:
                out = "⚠️ No recent completed task to learn from yet. Run a task first, then call `/learn [name]`."
                await self._stream_markdown(out, on_token)
                on_state_change("idle")
                on_complete(out)
                return True

            on_thought("Distilling last task into a validated Python Experience tool...")
            exp, msg = await asyncio.to_thread(self.experiences.learn_from_episode, ep, custom_name, True)
            if exp is None:
                out = f"⚠️ Could not create Experience: {msg}"
                await self._stream_markdown(out, on_token)
                on_state_change("alert")
                on_complete(out)
                return True

            if on_experience_event is not None:
                try:
                    on_experience_event({
                        "event": "learned",
                        "slug": exp.slug,
                        "title": exp.title,
                        "version": exp.version,
                        "maturity": exp.maturity,
                        "risk_tier": exp.risk_tier,
                        "message": msg,
                    })
                except Exception:
                    pass
            out = (
                f"🧠 **Experience Saved:** `{exp.slug}` `v{exp.version}` [{exp.maturity}]\n"
                f"- **Script:** `experiences/{exp.slug}/tool.py`\n"
                f"- **Risk Tier:** `{exp.risk_tier}`\n"
                f"- **Run anytime:** `/exp run {exp.slug}` or open the **Experiences** tab."
            )
            await self._stream_markdown(out, on_token)
            on_state_change("happy")
            on_complete(out)
            return True

        if lower in ("/doctor", "doctor"):
            return await self._run_system_doctor(
                on_thought, on_tool_call, on_token, on_complete, on_state_change
            )

        if lower.startswith(("/containers", "/docker")):
            target = prompt.strip().split(None, 1)[1] if len(prompt.strip().split(None, 1)) > 1 else ""
            on_thought("Inspecting Docker/Podman containers and recent logs...")
            on_state_change("executing")
            on_tool_call("diagnose_containers", f"{{'target': {target!r}}}")
            res = await asyncio.to_thread(self.toolkit.diagnose_containers, target)
            await self._stream_markdown(res.output, on_token)
            on_state_change("happy" if res.ok else "alert")
            on_complete(res.output)
            return True

        if lower.startswith(("/systemd", "/service")):
            unit = prompt.strip().split(None, 1)[1] if len(prompt.strip().split(None, 1)) > 1 else ""
            on_thought(f"Inspecting systemd unit {unit or '(failed units)'}...")
            on_state_change("executing")
            on_tool_call("inspect_systemd_unit", f"{{'unit': {unit!r}}}")
            res = await asyncio.to_thread(self.toolkit.inspect_systemd_unit, unit)
            await self._stream_markdown(res.output, on_token)
            on_state_change("happy" if res.ok else "alert")
            on_complete(res.output)
            return True

        if lower in ("/net", "/ports", "/firewall"):
            on_thought("Auditing listening sockets, established connections & firewall rules...")
            on_state_change("executing")
            on_tool_call("audit_network_security", "{}")
            res = await asyncio.to_thread(self.toolkit.audit_network_security)
            await self._stream_markdown(res.output, on_token)
            on_state_change("happy" if res.ok else "alert")
            on_complete(res.output)
            return True

        if lower in ("/disk", "/df"):
            on_thought("Auditing filesystem space, inodes, and journald usage...")
            on_state_change("executing")
            on_tool_call("audit_disk_and_inodes", "{}")
            res = await asyncio.to_thread(self.toolkit.audit_disk_and_inodes)
            await self._stream_markdown(res.output, on_token)
            on_state_change("happy" if res.ok else "alert")
            on_complete(res.output)
            return True

        if lower in ("/gpu", "/vram"):
            on_thought("Checking GPU VRAM, thermals, and local Ollama/vLLM endpoints...")
            on_state_change("executing")
            on_tool_call("diagnose_gpu_and_ai", "{}")
            res = await asyncio.to_thread(self.toolkit.diagnose_gpu_and_ai)
            await self._stream_markdown(res.output, on_token)
            on_state_change("happy" if res.ok else "alert")
            on_complete(res.output)
            return True

        if lower.startswith("/tls "):
            host = prompt.strip().split(None, 1)[1]
            on_thought(f"Auditing DNS & TLS certificate for `{host}`...")
            on_state_change("executing")
            on_tool_call("diagnose_dns_and_tls", f"{{'host': {host!r}}}")
            res = await asyncio.to_thread(self.toolkit.diagnose_dns_and_tls, host)
            await self._stream_markdown(res.output, on_token)
            on_state_change("happy" if res.ok else "alert")
            on_complete(res.output)
            return True

        if lower == "/git" or lower.startswith("/git "):
            arg = prompt.strip().split(None, 1)[1] if len(prompt.strip().split(None, 1)) > 1 else self.memory.get("cwd", ".")
            repo_path = self._resolve_user_path(arg)
            on_thought(f"Inspecting Git repository at `{repo_path}`...")
            on_state_change("executing")
            on_tool_call("inspect_git_repo", f"{{'path': {repo_path!r}}}")
            res = await asyncio.to_thread(self.toolkit.inspect_git_repo, repo_path)
            await self._stream_markdown(res.output, on_token)
            on_state_change("happy" if res.ok else "alert")
            on_complete(res.output)
            return True

        if lower == "/skills" or lower.startswith("/skills "):
            arg = prompt.strip().split(None, 1)[1] if len(prompt.strip().split(None, 1)) > 1 else ""
            if arg:
                skill = self.skills.get_skill(arg)
                out = f"### 🧩 Skill: `{skill.name}`\n{skill.body}" if skill else f"⚠️ Skill `{arg}` not found."
            else:
                out = self.skills.format_skills_index()
            await self._stream_markdown(out, on_token)
            on_state_change("idle")
            on_complete(out)
            return True

        if (
            lower == "/brain"
            or lower.startswith("/brain ")
            or re.fullmatch(
                r"(?:please\s+)?(?:update|sync|refresh|consolidate)\s+(?:your\s+)?(?:brain|knowledge|learning)(?:\s+now)?[!?.]*",
                lower,
            )
            or re.fullmatch(
                r"what\s+have\s+you\s+learned\s+(?:about\s+me|so\s+far)[!?.]*",
                lower,
            )
        ):
            if lower.startswith("/brain"):
                parts = prompt.strip().split(None, 2)
                sub = parts[1].lower() if len(parts) > 1 else ""
                rest = parts[2].strip() if len(parts) > 2 else ""
            elif "what have you learned" in lower:
                sub, rest = "profile", ""
            else:
                sub, rest = "sync", ""

            if sub in ("sync", "update", "consolidate", "refresh"):
                on_thought("Consolidating chats, commands, memory, skills, experiences, and system signals...")
                on_state_change("executing")
                on_tool_call("brain_consolidate", "{'reason': 'user_order'}")
                res = await asyncio.to_thread(self.brain.consolidate, "user_order")
                out = (
                    f"### 🧠 Brain Updated\n"
                    f"{res.summary_text()}\n\n"
                    f"- **Sources Scanned:** "
                    + ", ".join(f"`{k}`: {v}" for k, v in res.sources_scanned.items())
                    + "\n\nOpen the **Brain** tab to explore your updated learning curve and knowledge graph."
                )
                await self._stream_markdown(out, on_token)
                on_state_change("happy")
                on_complete(out)
                return True

            if sub == "teach":
                if not rest:
                    out = "Usage: `/brain teach <rule, preference, or fact>` — e.g. `/brain teach Always prefer uv over pip in Python projects`"
                else:
                    item = await asyncio.to_thread(self.brain.teach, rest)
                    out = (
                        f"### 🧠 Learned & Pinned\n"
                        f"- **Title:** {item.title}\n"
                        f"- **ID:** `{item.id}` · **Confidence:** `100%` (pinned)\n"
                        f"- Tchiko will apply this immediately in future responses."
                    )
                await self._stream_markdown(out, on_token)
                on_state_change("happy")
                on_complete(out)
                return True

            if sub == "forget":
                if not rest:
                    out = "Usage: `/brain forget <knowledge-id or keyword>`"
                else:
                    removed = await asyncio.to_thread(self.brain.delete_item, rest)
                    out = (
                        f"🧹 Removed Brain knowledge item **{removed.title}** (`{removed.id}`)."
                        if removed
                        else f"⚠️ No Brain knowledge item matched `{rest}`."
                    )
                await self._stream_markdown(out, on_token)
                on_state_change("idle")
                on_complete(out)
                return True

            if sub == "profile":
                m = self.brain.brain_metrics()
                up = m["user_profile"]
                sp = m["system_profile"]
                doms = ", ".join(f"`{d['name']}` ({d['count']})" for d in (up.get("top_domains") or [])[:6]) or "learning…"
                cmds = ", ".join(
                    f"`{c['name']}` ({c['count']}x · {c['success_rate']}%)"
                    for c in (up.get("favorite_commands") or [])[:6]
                ) or "learning…"
                ws = ", ".join(f"`{w['path']}`" for w in (up.get("active_workspaces") or [])[:3]) or "learning…"
                out = (
                    f"### 🧬 Tchiko Adaptive User & System Profile\n"
                    f"- **Communication Style:** `{up.get('communication_style', 'adaptive')}` "
                    f"(avg `{up.get('avg_prompt_words', 0)}` words/prompt)\n"
                    f"- **Top Domains:** {doms}\n"
                    f"- **Favorite Commands:** {cmds}\n"
                    f"- **Active Workspaces:** {ws}\n"
                    f"- **Host:** `{sp.get('hostname', 'localhost')}` · {sp.get('distro', 'Linux')} · "
                    f"`{sp.get('shell', 'bash')}` · {len(sp.get('toolchains') or [])} detected toolchains\n\n"
                    f"Run `/brain sync` to refresh or `/brain teach <rule>` to add a permanent preference."
                )
                await self._stream_markdown(out, on_token)
                on_state_change("idle")
                on_complete(out)
                return True

            out = self.brain.format_brain_report()
            await self._stream_markdown(out, on_token)
            on_state_change("idle")
            on_complete(out)
            return True

        if lower == "/undo" or lower.startswith("/rollback"):
            arg = prompt.strip().split(None, 1)[1] if len(prompt.strip().split(None, 1)) > 1 else ""
            if arg.lower() == "list":
                res = await asyncio.to_thread(self.toolkit.list_transactions)
            else:
                res = await asyncio.to_thread(self.toolkit.rollback_transaction, arg)
            await self._stream_markdown(res.output, on_token)
            on_state_change("happy" if res.ok else "alert")
            on_complete(res.output)
            return True

        if lower.startswith("/memory"):
            if "clear" in lower:
                self.memory["notes"] = {}
                self.memory["history"] = []
                self._save_memory()
                msg = "🧹 **Cleared Tchiko's saved notes and conversation history.**"
            else:
                notes = self.memory.get("notes", {})
                notes_lines = (
                    "\n".join(f"  - **{k}:** `{v}`" for k, v in notes.items())
                    if notes
                    else "  - *(No custom notes saved yet — try saying: `remember my server ip is 1.2.3.4`)*"
                )
                msg = (
                    f"### 🧠 Tchiko Persistent Agent Memory\n"
                    f"- **Active Working Directory (`cwd`):** `{self.memory.get('cwd')}`\n"
                    f"- **Last Command:** `{self.memory.get('last_command') or 'None'}`\n"
                    f"- **Last Artifact:** `{self.memory.get('last_artifact_path') or 'None'}`\n"
                    f"- **Conversation Turns Stored:** `{len(self.memory.get('history', []))}`\n"
                    f"- **Saved User Notes:**\n{notes_lines}\n"
                )
            await self._stream_markdown(msg, on_token)
            on_state_change("idle")
            on_complete(msg)
            return True

        if lower in ("/sysinfo", "sysinfo", "system status", "status", "health"):
            on_thought("Reading `/proc/meminfo`, `/proc/uptime`, and disk telemetry...")
            on_state_change("executing")
            on_tool_call("get_system_telemetry", "{}")
            report = self.toolkit.format_telemetry_report()
            await self._stream_markdown(report, on_token)
            on_state_change("idle")
            on_complete(report)
            return True

        if lower in ("/permissions", "permissions"):
            perms = self.config.data.get("permissions", {})
            all_ok = self.config.is_all_permissions_approved()
            caps = perms.get("capabilities", {})
            cap_lines = "\n".join(
                f"  - `{k}`: {'✅ Allowed' if (all_ok or v) else '🔒 Blocked'}"
                for k, v in caps.items()
            )
            msg = (
                f"### 🛡️ Tchiko Permission Policy\n"
                f"- **Master Approval (All System Permissions):** {'🟢 ENABLED' if all_ok else '🟡 DISABLED'}\n"
                f"- **Tool Execution Policy:** `{perms.get('tool_execution_policy')}`\n"
                f"- **Terminal Sandbox:** `{'Enabled' if perms.get('terminal_sandbox') else 'Disabled (Full Host Access)'}`\n"
                f"- **Non-Workspace File Access:** `{perms.get('non_workspace_file_access')}`\n"
                f"- **Internet Access Policy:** `{perms.get('internet_access_policy')}`\n"
                f"- **Capabilities:**\n{cap_lines}\n"
            )
            await self._stream_markdown(msg, on_token)
            on_state_change("idle")
            on_complete(msg)
            return True

        if lower == "/grant-all":
            self.config.set_all_permissions(True)
            msg = "🟢 **All Linux System Permissions Granted!** Tchiko can now interact with your Ubuntu system autonomously."
            await self._stream_markdown(msg, on_token)
            on_state_change("idle")
            on_complete(msg)
            return True

        if lower == "/revoke-all":
            self.config.set_all_permissions(False)
            msg = "🟡 **Switched to Supervised Review Mode.** Tchiko will ask for confirmation before running system commands."
            await self._stream_markdown(msg, on_token)
            on_state_change("idle")
            on_complete(msg)
            return True

        if lower.startswith("/procs") or lower in ("processes", "top processes", "show processes"):
            on_thought("Inspecting running Linux processes via `ps`...")
            on_state_change("executing")
            on_tool_call("list_top_processes", "{'limit': 12}")
            res = self.toolkit.list_top_processes(12)
            formatted = f"### ⚙️ Top Running Processes\n```text\n{res.output}\n```"
            await self._stream_markdown(formatted, on_token)
            on_state_change("idle" if res.ok else "alert")
            on_complete(formatted)
            return True

        stripped = prompt.strip()
        if lower.startswith("/files"):
            arg = stripped[6:].strip() or self.memory.get("cwd", "~")
            on_thought(f"Listing directory contents for `{arg}`...")
            on_state_change("executing")
            on_tool_call("list_directory", f"{{'path': '{arg}'}}")
            res = self.toolkit.list_directory(arg)
            formatted = f"### 📂 {res.title}\n```text\n{res.output}\n```"
            await self._stream_markdown(formatted, on_token)
            on_state_change("idle" if res.ok else "alert")
            on_complete(formatted)
            return True

        if lower.startswith("/open "):
            target = stripped[6:].strip()
            on_thought(f"Launching desktop target `{target}`...")
            on_state_change("executing")
            on_tool_call("launch_application", f"{{'target': '{target}'}}")
            res = self.toolkit.launch_application(target)
            await self._stream_markdown(res.output, on_token)
            on_state_change("idle" if res.ok else "alert")
            on_complete(res.output)
            return True

        if lower.startswith("/run ") or stripped.startswith("$ "):
            cmd = stripped[5:].strip() if lower.startswith("/run ") else stripped[2:].strip()
            await self._execute_command_with_policy(
                cmd,
                on_thought,
                on_tool_call,
                on_token,
                on_complete,
                on_state_change,
                on_approval_needed,
            )
            return True

        return False

    async def _execute_command_with_policy(
        self,
        cmd: str,
        on_thought: Callable[[str], None],
        on_tool_call: Callable[[str, str], None],
        on_token: Callable[[str], None],
        on_complete: Callable[[str], None],
        on_state_change: Callable[[str], None],
        on_approval_needed: Optional[Callable[[str, Callable[[], None], Callable[[], None]], None]],
    ) -> None:
        """Execute a shell command in the agent's active cwd, recording memory and enforcing policy."""
        active_cwd = self.memory.get("cwd", str(Path.home()))
        on_thought(f"Executing in `{active_cwd}`: `{cmd}`")

        if self.config.requires_manual_review(cmd):
            if on_approval_needed is None:
                tier, _ = self.config.classify_command(cmd)
                self.toolkit._append_audit_entry(
                    "bash_blocked",
                    cmd,
                    exit_code=126,
                    ok=False,
                    risk_tier=tier,
                    detail="Manual approval required but no approval handler is connected",
                )
                out = (
                    f"\n🔒 **Blocked** — `request-review` policy requires approval before running:\n"
                    f"`{cmd}`\n"
                )
                on_token(out)
                on_state_change("idle")
                on_complete(out)
                return

            on_state_change("thinking")
            on_token(
                f"🔒 **Approval Required** (Tool Policy is `request-review`).\n"
                f"Command queued: `{cmd}`\n"
            )

            loop = asyncio.get_running_loop()
            decision_fut: asyncio.Future[bool] = loop.create_future()

            def _approve() -> None:
                if not decision_fut.done():
                    loop.call_soon_threadsafe(decision_fut.set_result, True)

            def _deny() -> None:
                if not decision_fut.done():
                    loop.call_soon_threadsafe(decision_fut.set_result, False)

            on_approval_needed(cmd, _approve, _deny)
            approved = await decision_fut
            if not approved:
                out = f"\n❌ **Cancelled execution of** `{cmd}`.\n"
                on_token(out)
                on_state_change("idle")
                on_complete(out)
                return

            on_state_change("executing")
            on_tool_call("run_shell_command", f"{{'command': {cmd!r}, 'cwd': {active_cwd!r}}}")
            res = await asyncio.to_thread(
                self.toolkit.run_shell_command, cmd, cwd=active_cwd, bypass_check=True
            )
            with self._memory_lock:
                self.memory["last_command"] = cmd
                self.memory["last_output"] = res.output
            self._save_memory()
            out = f"\n✅ **Approved & Executed** (`{cmd}` — {res.duration_ms}ms):\n```text\n{res.output}\n```\n"
            on_token(out)
            on_state_change("idle" if res.ok else "alert")
            on_complete(out)
            return

        on_state_change("executing")
        on_tool_call("run_shell_command", f"{{'command': {cmd!r}, 'cwd': {active_cwd!r}}}")
        res = self.toolkit.run_shell_command(cmd, cwd=active_cwd)
        self.memory["last_command"] = cmd
        self.memory["last_output"] = res.output
        self._save_memory()

        status_icon = "✅" if res.ok else "⚠️"
        formatted = (
            f"{status_icon} **{res.title}** (`exit={res.exit_code}`, `{res.duration_ms}ms`)\n"
            f"```text\n{res.output}\n```"
        )
        await self._stream_markdown(formatted, on_token)
        on_state_change("idle" if res.ok else "alert")
        on_complete(formatted)

    @staticmethod
    async def _stream_markdown(text: str, on_token: Callable[[str], None]) -> None:
        """Stream tokens snappily into the active chat card."""
        chunk_size = 96
        for i in range(0, len(text), chunk_size):
            on_token(text[i : i + chunk_size])
            await asyncio.sleep(0.001)
        on_token("\n")
