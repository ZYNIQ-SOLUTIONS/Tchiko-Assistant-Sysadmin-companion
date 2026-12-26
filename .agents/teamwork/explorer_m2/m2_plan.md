# Milestone M2 Implementation Plan — Antigravity Warm Execution, Agent Fast Path & Config Isolation

**Author:** Explorer M2 (`2026-12-26T08:08:51Z`)  
**Scope (Exclusive M2 Write Ownership):**
- `tchiko/live_config.py`
- `tchiko/config_manager.py`
- `tchiko/antigravity_runtime.py`
- `tchiko/agent_engine.py`
- `pyproject.toml`
- `tests/conftest.py` (new)
- `tests/test_live_config.py`
- `tests/test_antigravity_fast_execution.py`

*(Note: `tchiko/noca_live.py` was inspected and already defaults to `"current"` cleanly; no edits required there.)*

---

## 1. Captured Before-Baseline Measurements

All measurements were executed read-only via `.venv/bin/python` on this host (`agy` CLI `1.6.4` at `/home/level-78/.local/bin/agy`, `HAS_ANTIGRAVITY_SDK == False`), using safe prompt `"Reply with exactly OK"` in `/tmp` without mutating any repository file.

### 1.1 Real `agy` 1.6.4 Latency & Prewarm Collision

| Measurement | `init_ms` | `ttft_ms` | `total_ms` | Outcome / Notes |
|---|---:|---:|---:|---|
| One-shot `agy -p` (`--effort low --disable-slash-commands`) | 2,736.6 | 4,461.2 | **5,340.3** | `rc=0`, `reply='OK\n'` |
| `WarmAgySession.try_run_turn` (Turn 1 cold) | 1,952.3 | 3,430.9 | **3,456.6** | `outcome='done'`, `emitted=1`, `reply='OK\n'` |
| `WarmAgySession.try_run_turn` (Turn 2 warm reuse) | **0.0** | 1,549.8 | **1,549.9** | Saves **1,906.7 ms** vs Turn 1 and **3,790.4 ms** vs one-shot |
| `prewarm_async(spec)` + 50 ms + `try_run_turn` | — | — | **0.03 ms** | Returned `('busy', 'warm session busy', 0)` → forces duplicate 5,340.3 ms one-shot `agy -p`! |

### 1.2 Local `TchikoAgentEngine` Overhead (Isolated Temp Config)

| Measurement | Result | Notes |
|---|---|---|
| `ConversationAnalyzer.analyze("check disk usage", ...)` | `kind='clear_task'`, `1.212 ms` | |
| `ConversationAnalyzer.analyze("clean up", ...)` | `kind='needs_clarification'`, `0.022 ms` | **Stalls** direct voice commands with `<ask_user>` card |
| `ConversationAnalyzer.analyze("hi", ...)` (live_enabled=True) | `kind='casual_chat'` | Spawns `TchikoVoiceEngine` + `stream_casual_reply(..., timeout=1.5)` |
| `_build_agy_prompt(..., already_briefed=False)` | **4,801 chars**, **614.551 ms** (first call waiting on `_machine_profile` / `nvidia-smi`; ~57 ms warm incl. `search_memories` 36.9 ms) | Bloats Turn-1 prompt with 2.2 KB `OPERATING_RULES` + SQLite/Mem0 + Brain |
| `_build_agy_prompt(..., already_briefed=True)` | **21 chars**, **0.002 ms** | Lean Turn 2+ |

### 1.3 Test Runner & `antigravity.yaml` State

- `.venv/bin/pytest tests/test_live_config.py` → `rc=2` (`ModuleNotFoundError: No module named 'tchiko'`) due to missing `pythonpath = ["."]` in `pyproject.toml`.
- `.venv/bin/python -m pytest -q tests/test_live_config.py` → `3 passed in 0.20s`.
- `antigravity.yaml` SHA-256 at start and end of Explorer M2 session: `5887b8b822cbf38a7808909bcc7df298ee4ca58d51b1284f5531901cfe8a881e` (`mode: supervised`, already mutated prior to M2 start). **M2 implementer must restore `antigravity.yaml` (`57f14a94...`) via `git checkout -- antigravity.yaml` AFTER applying the `_sync_antigravity_yaml()` guard + `tests/conftest.py`.**

---

## 2. Exact Code Changes

### Change (a): `tchiko/live_config.py`

**Goal:** Add `direct_execute_enabled`, `wants_live_brief_or_followup`, `is_live_casual_talk`, and `should_use_direct_live_fast_path`.

**Anchor (`tchiko/live_config.py:1-64`):** Append after `should_use_virtual_red_cursor` (line 63) and import `re`:

```python
import re
from typing import Any, Dict

_LIVE_BRIEF_OR_FOLLOWUP_RE = re.compile(
    r"(?:"
    r"\b(?:give\s+me\s+a\s+brief|brief\s+me|quick\s+brief|full\s+brief|summary|summarize|recap)\b|"
    r"\b(?:follow[\s-]?up|status\s+update|status\s+report|progress\s+update|progress\s+report|"
    r"what(?:'s|\s+is)\s+the\s+status|how(?:'s|\s+is)\s+it\s+going|what\s+happened|"
    r"did\s+(?:it|that)\s+(?:work|finish|succeed|fail))\b|"
    r"\b(?:explain|elaborate|tell\s+me\s+more|walk\s+me\s+through|talk\s+me\s+through|"
    r"(?:give\s+me\s+|more\s+)details|ask\s+me\s+first|clarify\s+first)\b"
    r")",
    re.IGNORECASE,
)

_LIVE_EXPLICIT_CASUAL_RE = re.compile(
    r"(?:"
    r"\b(?:let'?s\s+chat|chat\s+with\s+me|talk\s+to\s+me|just\s+(?:chat|chatting|talking))\b|"
    r"^(?:hi+|hey+|hello+|yo+|hiya|sup|what'?s\s+up|good\s+(?:morning|afternoon|evening|night)|"
    r"how\s+are\s+you(?:\s+doing)?|how'?s\s+(?:it\s+going|everything)|"
    r"thanks?(?:\s+you)?(?:\s+(?:so\s+much|a\s+lot|buddy|tchiko))?|"
    r"haha+|lol|nice|cool|awesome|great|good\s+job|well\s+done|okay|ok|got\s+it|alright|bye|goodbye|"
    r"who\s+are\s+you|what\s+can\s+you\s+do|tell\s+me\s+a\s+joke|are\s+you\s+(?:there|listening|awake|ready))"
    r"(?:\s+tchiko)?[\s!?.]*$"
    r")",
    re.IGNORECASE,
)


def direct_execute_enabled(config_data: Dict[str, Any]) -> bool:
    """Return True when Live Mode should dispatch spoken commands straight to Antigravity."""
    live_cfg = (config_data or {}).get("live_mode") or {}
    return bool(live_cfg.get("direct_execute", True))


def wants_live_brief_or_followup(transcript: str) -> bool:
    """Return True when the user explicitly requests a brief, follow-up, status update, or explanation."""
    text = (transcript or "").strip()
    if not text:
        return False
    return bool(_LIVE_BRIEF_OR_FOLLOWUP_RE.search(text))


def is_live_casual_talk(transcript: str) -> bool:
    """Return True when the user explicitly initiates casual chat rather than a system command."""
    text = (transcript or "").strip()
    if not text:
        return False
    return bool(_LIVE_EXPLICIT_CASUAL_RE.search(text))


def should_use_direct_live_fast_path(config_data: Dict[str, Any], transcript: str = "") -> bool:
    """Return True when a Live Mode transcript should bypass classifier/NOCA/briefing layers."""
    if not direct_execute_enabled(config_data):
        return False
    live_cfg = (config_data or {}).get("live_mode") or {}
    if str(live_cfg.get("command_path") or "").strip().lower() == "noca":
        return False
    try:
        from .noca_live import noca_experiment_enabled

        if noca_experiment_enabled():
            return False
    except Exception:
        pass
    if transcript:
        if wants_live_brief_or_followup(transcript) or is_live_casual_talk(transcript):
            return False
    return True
```

**Routing verification:**
- `"check disk usage"`, `"check nginx status"`, `"git status"`, `"show docker containers"`, `"fix my nginx config"`, `"clean up"`, `""` → `should_use_direct_live_fast_path(...) == True`.
- `"give me a brief"`, `"explain why nginx failed"`, `"follow up"`, `"status update"`, `"let's chat"`, `"talk to me"`, `"how are you today"` → `False`.
- `config_data={"live_mode": {"direct_execute": False}}` → `False`.
- `config_data={"live_mode": {"command_path": "noca"}}` or `noca_experiment_enabled() == True` → `False`.

---

### Change (b): `tchiko/config_manager.py`, `pyproject.toml`, `tests/conftest.py`

1. **`tchiko/config_manager.py:39-42`** — keep canonical repo paths explicit alongside patchable module globals:
   ```python
   PROJECT_ROOT = Path(__file__).resolve().parent.parent
   REPO_SETTINGS_PATH = PROJECT_ROOT / "config" / "settings.json"
   REPO_ANTIGRAVITY_YAML_PATH = PROJECT_ROOT / "antigravity.yaml"
   CONFIG_PATH = REPO_SETTINGS_PATH
   ANTIGRAVITY_YAML_PATH = REPO_ANTIGRAVITY_YAML_PATH
   ```

2. **`tchiko/config_manager.py:246-253`** — reconcile `command_path` to `"current"` and add `"direct_execute": True`:
   ```python
    "live_mode": {
        "enabled": False,
        "early_start": True,
        "silent_actions": True,
        "direct_execute": True,
        "vision_fps": 4,
        "telemetry": True,
        "command_path": "current",
    },
   ```

3. **`tchiko/config_manager.py:318-319`** — resolve default `CONFIG_PATH` at instantiation time (not import time), which also fixes `tests/test_maintainer_self_test.py::test_run_self_test_does_not_escalate_supervised_permissions`:
   ```python
    def __init__(self, config_path: Optional[Path] = None) -> None:
        self.config_path = CONFIG_PATH if config_path is None else config_path
   ```

4. **`tchiko/config_manager.py:1075-1082`** — guard `_sync_antigravity_yaml()` so temporary test configs never overwrite `PROJECT_ROOT / "antigravity.yaml"`, while honoring explicit `ANTIGRAVITY_YAML_PATH` patching:
   ```python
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

            tmp_yaml = dest_yaml.with_name(
                f".{dest_yaml.name}.{os.getpid()}.{threading.get_ident()}.tmp"
            )
            tmp_yaml.write_text(yaml_text, encoding="utf-8")
            os.replace(tmp_yaml, dest_yaml)
        except Exception:
            pass
   ```
   - `test_gtk_responsiveness.py` patches `ANTIGRAVITY_YAML_PATH` → `is_patched_yaml=True` → writes `root / "test.yaml"`.
   - `test_live_monitor.py` uses `ConfigManager(Path(tmp) / "settings.json")` → writes `Path(tmp) / "antigravity.yaml"`; repo `antigravity.yaml` untouched.
   - `test_maintainer_self_test.py` patches `CONFIG_PATH` to `tmp/settings.json` → `ConfigManager()` loads `tmp/settings.json` and `is_repo_settings=False` → writes `tmp/antigravity.yaml`; repo `antigravity.yaml` untouched.
   - Real app `ConfigManager()` → `is_repo_settings=True` → writes `PROJECT_ROOT / "antigravity.yaml"`.

5. **`pyproject.toml`** — append pytest configuration after `[tool.mypy]`:
   ```toml
   [tool.pytest.ini_options]
   pythonpath = ["."]
   testpaths = ["tests"]
   ```

6. **`tests/conftest.py` (new)** — provide belt-and-suspenders test isolation:
   - Ensure `PROJECT_ROOT` is in `sys.path`.
   - `autouse=True` function fixture that:
     1. Snapshots `env_store.active_store_dir()` before each test and restores `env_store.bind_store_dir(orig)` after, preventing temp-dir `ConfigManager` instances from leaking deleted `env_store` dirs into subsequent tests.
     2. Calls `invalidate_model_probe_cache()`, `invalidate_noca_probe_cache()`, and `reset_gemini_speech_backoff()` before & after each test (fixing cross-test probe-cache leakage such as `test_voice_engine.py::test_scheduled_partial_keeps_the_generation_of_its_audio`).
     3. Snapshots `antigravity.yaml` bytes (if present) and asserts/restores if any test unexpectedly mutates it directly.

---

### Change (c): `tchiko/antigravity_runtime.py`

**Goal:** Eliminate `prewarm_async` holding `_turn_lock` across cold startup (and eliminate holding `_state_lock` during `init` polling) so `try_run_turn` waits cleanly on an in-progress prewarm instead of returning `"busy"`.

**Changes in `WarmAgySession` (`tchiko/antigravity_runtime.py:236-555`):**
1. Add synchronization fields in `__init__` (around lines 246-258):
   ```python
        self._state_lock = threading.RLock()
        self._init_lock = threading.Lock()
        self._turn_lock = threading.Lock()
        ...
        self._warming = False
        self._warm_done_event: Optional[threading.Event] = None
        self._warm_spec: Optional[AgyLaunchSpec] = None
        self._generation = 0
   ```
2. Update `_stop_proc_locked` / `reset` (`lines 287-302`):
   Increment `self._generation += 1` inside `reset()` (under `_state_lock`) before `_stop_proc_locked()` so an in-flight `_ensure_started()` aborts cleanly.
3. Refactor `_ensure_started_locked` → `_ensure_started(self, spec: AgyLaunchSpec) -> Tuple[bool, str]` (`lines 343-424`):
   - Acquire `self._init_lock` (NOT `_state_lock` across I/O!).
   - Under `_state_lock`: fast-path return `(True, "")` if already compatible & alive; otherwise record `start_gen = self._generation`, call `self._stop_proc_locked()`, read `effort_to_use = self._effective_effort(spec)`.
   - Spawn `proc = self._popen_factory(...)` outside `_state_lock`.
   - Under `_state_lock`: if `self._generation != start_gen`, `_kill_process_group(proc)` and return `False, "warm session reset"`; else assign `self._proc = proc`, `self._spec = spec`, `self._briefed = bool(spec.resume_conv_id)`, and call `self._start_readers_locked(proc)`.
   - Poll `line_q.get(timeout=min(0.2, remaining))` outside `_state_lock`, checking `if self._generation != start_gen` each tick.
   - Once `saw_init` and `proc.poll() is None`: under `_state_lock` verify `self._generation == start_gen`, set `self._conv_id` and `self._effort_override`, return `True, ""`.
   - On failure: under `_state_lock`, only call `self._stop_proc_locked()` if `self._proc is proc`.
4. Update `prewarm_async(self, spec)` (`lines 425-455`):
   ```python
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
                    ok, err = self._ensure_started_under_init_lock(spec)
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
   ```
   *(Helper `_ensure_started(spec)` acquires `_init_lock` and calls `_ensure_started_under_init_lock(spec)`, avoiding recursive lock on `_init_lock`.)*
5. Update `try_run_turn(self, ...)` (`lines 456-485`):
   - Before acquiring `_turn_lock`:
     ```python
        with self._state_lock:
            warm_ev = self._warm_done_event if self._warming else None
        if warm_ev is not None:
            if not warm_ev.wait(timeout=self._init_timeout_sec + 1.0):
                return "busy", "warm session initializing", 0
        if not self._turn_lock.acquire(blocking=False):
            return "busy", "warm session busy", 0
     ```
   - Inside `try:`: call `ok, err = self._ensure_started(spec)` (outside `_state_lock`), then under `_state_lock` snapshot `proc`, `line_q`, `stderr_lines`, `conv_id`, `already_briefed` (and verify `proc is not None`).

**Why this is optimal:**
- `prewarm_async` + immediate `try_run_turn` waits cleanly for the in-progress `init` (~1.9s total) and immediately writes the turn onto that single warm process instead of returning `"busy"` and spawning a second cold `agy -p` (5.34s).
- Two concurrent `try_run_turn` calls while Turn 1 is actively executing still see `_turn_lock.acquire(blocking=False) == False` and immediately return `"busy"` so Turn 2 falls back to parallel one-shot `agy -p`.
- `reset()` / `shutdown()` never block behind `init_timeout_sec` (`15s`).

---

### Change (d): `tchiko/agent_engine.py`

**Goal:** Add `live_direct: bool = False` to `process_prompt_async`, `_handle_prompt`, `_run_agy_cli_stream_json`, `_agy_turn`, `_build_agy_prompt`, and `_build_context_brief`.

1. **`_build_context_brief` (`tchiko/agent_engine.py:328-399`):**
   Add `*, live_direct: bool = False`. When `live_direct=True`:
   - Build a lean directive (~500–650 chars, `<0.2ms`) with zero subprocesses, zero SQLite/Mem0 queries, zero `OPERATING_RULES` clarification bloat:
     ```python
     if live_direct:
         parts: List[str] = [
             "You are Tchiko, an autonomous Ubuntu Linux companion and sysadmin agent.",
             f"Current working directory: `{self.memory.get('cwd', str(Path.home()))}`",
         ]
         if self._machine_profile_cache:
             parts.append("This machine:\n" + self._machine_profile_cache)
         parts.append(
             "[LIVE MODE DIRECT EXECUTION]: Execute the user's spoken order immediately end-to-end "
             "using the fastest safe approach (CLI/bash first; `<desktop goal=\"...\" />` only for "
             "open GUI elements; `<screen question=\"...\" />` for screen queries). Do not ask "
             "clarifying questions unless blocked by missing input or dangerous ambiguity. Keep your "
             "final reply brief."
         )
         if self._should_append_live_response_tag():
             parts.append(LIVE_RESPONSE_TAG_INSTRUCTION)
         if should_use_virtual_red_cursor(self.config.data):
             parts.append(
                 "[LIVE DESKTOP POINTER]: Tchiko drives a red second cursor overlay (VirtualRedCursor). "
                 "Do NOT run xdotool, ydotool, wmctrl mouse moves, pyautogui, or other CLI pointer tools — "
                 "those steal the user's system cursor. Always use `<desktop goal=\"...\" />` so Tchiko's "
                 "red companion cursor moves and clicks while the user's normal pointer stays put."
             )
         return "\n\n".join(parts)
     ```
   - When `live_direct=False`: 100% unchanged!

2. **`_build_agy_prompt` (`tchiko/agent_engine.py:1993-2001`):**
   ```python
    def _build_agy_prompt(self, prompt: str, *, already_briefed: bool, live_direct: bool = False) -> str:
        """Build the prompt sent to `agy`, omitting the full briefing once a session is primed."""
        if already_briefed:
            return (
                f"{prompt}\n\n{LIVE_RESPONSE_TAG_INSTRUCTION}"
                if self._should_append_live_response_tag()
                else prompt
            )
        brief = self._build_context_brief(prompt_hint=prompt, live_direct=live_direct)
        return f"{brief}\n\nUser request:\n{prompt}"
   ```

3. **`process_prompt_async` (`tchiko/agent_engine.py:560-644`):**
   Add `*, live_direct: bool = False` and pass `live_direct=live_direct` into `self._handle_prompt(...)`.

4. **`_handle_prompt` (`tchiko/agent_engine.py:646-1096`):**
   Add `live_direct: bool = False`:
   - **Tier 1 (`_try_handle_slash_commands`, line 663):** Always runs (keeps `/doctor`, `/sysinfo`, `/run`, `$ cmd`, `/grant-all`, RBAC intact).
   - **Tier 1B (`ConversationAnalyzer.analyze`, lines 676-770), Tier 2 (`_try_contextual_followup`, lines 771-782), Tier 3 (`_try_autonomous_linux_action`, lines 784-795):**
     Wrap under `if not live_direct:` so `live_direct=True` skips `ConversationAnalyzer.analyze` (no `casual_chat` 1.5s `TchikoVoiceEngine` spawn, no `needs_clarification` `<ask_user>` stall, no `pending_task` trap) and skips brittle Tier 2/3 interceptors, routing straight to Tier 3C / Tier 4!
   - **Tier 3B (`_looks_like_direct_shell_command`, line 799):** Keep if `not live_direct` (or keep? Wait: keeping `if not live_direct and self._looks_like_direct_shell_command(prompt):` ensures spoken commands go to Antigravity unless prefixed with `$` or `/run` in Tier 1, while explicit shell commands in non-live chat remain instant).
   - **Tier 3C (`detect_execution_mode(prompt) == "mouse"`, line 813):** Keep unconditionally when `self._is_live_mode_active()` so explicit mouse goals always use `VirtualRedCursor` (`DesktopVisionAgent.run_goal`, RBAC-checked).
   - **Tier 4A (`HAS_ANTIGRAVITY_SDK`, line 847):** Pass `live_direct=live_direct` to `self._build_context_brief(prompt_hint=prompt, live_direct=live_direct)`.
   - **Tier 4A-Fallback (`try_smart_app_or_url_launch`, line 1009):** Keep when `not live_direct` (or keep — note that in M3 `matched_live_desktop_command` runs before `process_prompt_async`, and if `live_direct=True` is called directly in a test mocking `WarmAgySession`, skipping 4A-Fallback under `not live_direct` guarantees `live_direct=True` reaches `WarmAgySession`!). Let's guard 4A-Fallback with `if not live_direct and detect_execution_mode(prompt) != "mouse":`.
   - **Tier 4B (`_run_agy_cli_stream_json`, line 1031):** Pass `live_direct=live_direct` → `_agy_turn(..., live_direct=live_direct)` → `_build_agy_prompt(..., already_briefed=briefed, live_direct=live_direct)`.
   - **Tier 5 (`_try_external_llm_with_tools`, line 1046):** Pass `live_direct=live_direct` to `_build_context_brief(..., live_direct=live_direct)`.

5. **RBAC Verification:**
   - Tier 1 `/run` and `$ cmd` still call `_execute_command_with_policy` (`ConfigManager.is_command_allowed` / `requires_manual_review` / `on_approval_needed`).
   - `_build_agy_launch_spec` still checks `self.config.is_all_permissions_approved() or not self.config.requires_manual_review()` before setting `--dangerously-skip-permissions`.
   - Tier 3C `DesktopVisionAgent.run_goal` still checks `can_execute_capability("desktop_automation")` and `VerbalConfirmGate`.

---

## 3. Unit Tests to Add/Update in M2

1. **`tests/test_live_config.py`**:
   - Test `direct_execute_enabled()` (default `True`, explicit `False` opt-out).
   - Test `wants_live_brief_or_followup()` positive cases (`"give me a brief"`, `"explain why nginx failed"`, `"follow up"`, `"status update"`, `"what happened"`, `"tell me more"`, `"summarize"`) and negative cases (`"check disk usage"`, `"check nginx status"`, `"git status"`, `"show docker containers"`, `"open firefox"`, `""`).
   - Test `should_use_direct_live_fast_path()`: default `True` for spoken commands; `False` for `direct_execute=False`, `command_path="noca"`, `noca_experiment_enabled()=True`, `wants_live_brief_or_followup` phrases, and explicit casual talk (`"let's chat"`, `"talk to me"`, `"how are you today"`, `"hi"`, `"thanks"`).
2. **`tests/test_antigravity_fast_execution.py`**:
   - Test `DEFAULT_SETTINGS["live_mode"]["command_path"] == "current"` and `DEFAULT_SETTINGS["live_mode"]["direct_execute"] is True`.
   - Test `ConfigManager(Path(tmp) / "settings.json")` + `save()` leaves `PROJECT_ROOT / "antigravity.yaml"` untouched while still honoring `patch.object(config_manager, "ANTIGRAVITY_YAML_PATH", custom_path)`.
   - Test `WarmAgySession.prewarm_async` + immediate `try_run_turn` (with delayed `init`) waits cleanly on the single prewarmed process (`len(spawned) == 1`, `outcome == "done"`) instead of returning `"busy"`.
   - Test concurrent `try_run_turn` during an active in-flight turn still immediately returns `("busy", "warm session busy", 0)`.
   - Test `TchikoAgentEngine.process_prompt_async(..., live_direct=True)` skips `ConversationAnalyzer.analyze` (no `TchikoVoiceEngine` 1.5s spawn on `"hi"`, no clarification stall on `"clean up"`), uses lean Turn-1 prompt (`< 1,200` chars), preserves slash commands (`/sysinfo`), and preserves 100% of `ConversationAnalyzer` + full Turn-1 brief when `live_direct=False`.
