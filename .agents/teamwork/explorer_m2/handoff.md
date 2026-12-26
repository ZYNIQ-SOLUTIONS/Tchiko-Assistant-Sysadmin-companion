# Handoff Report — Explorer M2 (Antigravity, Agent Fast Path & Config Isolation)

**Handoff Type:** Hard (Read-Only Investigation & Design Complete)  
**Timestamp:** `2026-12-26T08:08:51Z`  
**Core Summary:** Inspected all M2 target modules and tests, captured real `agy` 1.6.4 cold/warm baseline timings (`5,340.3 ms` one-shot vs `3,456.6 ms` warm Turn 1 vs `1,549.9 ms` warm Turn 2) and reproduced the `prewarm_async` → `"busy"` lock collision (`0.03 ms` busy return), and authored a concrete, rollback-safe implementation plan in `.agents/teamwork/explorer_m2/m2_plan.md`.

---

## 1. Observation

1. **Real `agy` CLI 1.6.4 baseline on `/home/level-78/.local/bin/agy`** (trivial safe prompt `"Reply with exactly OK"`, `cwd="/tmp"`, `effort="low"`, `--disable-slash-commands`):
   - `HAS_ANTIGRAVITY_SDK`: `False` (`.venv/bin/python -c "import importlib.util; print(importlib.util.find_spec('google.antigravity') is not None)"`).
   - One-shot `agy -p`: `rc=0`, `init_ms=2736.6`, `ttft_ms=4461.2`, `total_ms=5340.3`, `reply='OK\n'`.
   - `WarmAgySession.try_run_turn` Turn 1 (cold): `outcome='done'`, `emitted=1`, `init_ms=1952.3`, `ttft_ms=3430.9`, `total_ms=3456.6`, `reply='OK\n'`.
   - `WarmAgySession.try_run_turn` Turn 2 (warm reuse): `outcome='done'`, `emitted=1`, `init_ms=0.0`, `ttft_ms=1549.8`, `total_ms=1549.9`, `reply='OK\n'`.
   - `WarmAgySession.prewarm_async(spec)` + `50 ms` sleep + `try_run_turn(...)`: `prewarm_started=True`, `try_run_turn=('busy', 'warm session busy', 0)`, `elapsed_ms=0.03`.
   - Root cause observed in `tchiko/antigravity_runtime.py:438-451, 470-471`: `_warm()` acquires `self._turn_lock` across `_ensure_started_locked(spec)` (which also holds `self._state_lock` across `line_q.get()` for ~1.95s–3.3s), causing `try_run_turn` (`self._turn_lock.acquire(blocking=False)`) to return `"busy"` and `TchikoAgentEngine._agy_turn` (`tchiko/agent_engine.py:2148-2183`) to spawn a second cold `agy -p`.
2. **Default config discrepancy & `antigravity.yaml` mutation**:
   - `tchiko/config_manager.py:252` sets `DEFAULT_SETTINGS["live_mode"]["command_path"] = "noca"` whereas `config/settings.json:74` has `"command_path": "current"` and `tchiko/noca_live.py:84` defaults to `"current"`.
   - `ConfigManager.__init__` (`tchiko/config_manager.py:318`) binds `config_path: Path = CONFIG_PATH` at import time (causing `tests/test_maintainer_self_test.py:68-78` to load repo `config/settings.json` instead of the patched `cfg_path`).
   - `ConfigManager._sync_antigravity_yaml()` (`tchiko/config_manager.py:1076-1080`) unconditionally writes to module-global `ANTIGRAVITY_YAML_PATH` (`PROJECT_ROOT / "antigravity.yaml"`), causing temp-dir tests (`ConfigManager(Path(tmp) / "settings.json")`) to overwrite repo `antigravity.yaml`.
   - Observed `sha256sum antigravity.yaml` at session start and end: `5887b8b822cbf38a7808909bcc7df298ee4ca58d51b1284f5531901cfe8a881e` (`mode: supervised`, already mutated prior to M2; left untouched by Explorer M2).
3. **`TchikoAgentEngine` dispatch & Turn-1 briefing overhead**:
   - `tchiko/agent_engine.py:678-770`: `ConversationAnalyzer.analyze` classifies `"clean up"` as `needs_clarification` (`0.022 ms`), and classifies `"hi"` as `casual_chat` (`live_enabled=True` instantiates `TchikoVoiceEngine(self.config)` at line 689 and calls `stream_casual_reply` with `1.5s` timeout).
   - `tchiko/agent_engine.py:328-399, 1993-2001`: `_build_agy_prompt(..., already_briefed=False)` produced `4,801` chars in `614.551 ms` (waiting on `_machine_profile` + `search_memories` `36.9 ms` + `OPERATING_RULES` 2.2 KB), compared to `21` chars in `0.002 ms` for `already_briefed=True`.
4. **Pytest `sys.path` behavior**:
   - `pyproject.toml:1-86` has no `[tool.pytest.ini_options]`.
   - `.venv/bin/pytest tests/test_live_config.py` exits with `RC=2` (`ModuleNotFoundError: No module named 'tchiko'`).
   - `.venv/bin/python -m pytest -q tests/test_live_config.py` passes (`3 passed in 0.20s`).
5. **`tests/test_live_config.py` & `tchiko/live_config.py:1-64`**:
   - `live_config.py` currently has `want_live_runtime`, `apply_voice_enabled`, `silent_actions_enabled`, `should_speak_live_action`, `should_speak_casual_talk`, `should_use_virtual_red_cursor`, and lacks `direct_execute_enabled`, `wants_live_brief_or_followup`, `should_use_direct_live_fast_path`.

---

## 2. Logic Chain

1. From Observation 1: `prewarm_async` holding `_turn_lock` causes `try_run_turn` to immediately fail with `"busy"` (`0.03 ms`) and fall back to cold one-shot `agy -p` (`5,340.3 ms` vs `3,456.6 ms` Turn 1 / `1,549.9 ms` Turn 2). Separating startup (`_init_lock` + `_warm_done_event`) from active turn execution (`_turn_lock`) and polling `line_q` outside `_state_lock` lets `try_run_turn` wait cleanly for an in-flight prewarm while preserving non-blocking `"busy"` fallback when an actual turn is mid-execution.
2. From Observation 2: Changing `DEFAULT_SETTINGS["live_mode"]["command_path"]` to `"current"`, adding `"direct_execute": True`, resolving `CONFIG_PATH` inside `ConfigManager.__init__` (`config_path: Optional[Path] = None`), guarding `_sync_antigravity_yaml()` against `REPO_SETTINGS_PATH` / `REPO_ANTIGRAVITY_YAML_PATH`, and adding `tests/conftest.py` + `[tool.pytest.ini_options] pythonpath = ["."]` in `pyproject.toml` eliminates NOCA default probes, fixes `test_maintainer_self_test.py`, fixes `.venv/bin/pytest` collection, and prevents any test from mutating `PROJECT_ROOT / "antigravity.yaml"` (while keeping `test_gtk_responsiveness.py` `ANTIGRAVITY_YAML_PATH` patching working).
3. From Observation 3: Adding `*, live_direct: bool = False` to `TchikoAgentEngine.process_prompt_async` / `_handle_prompt` / `_build_agy_prompt` / `_build_context_brief` skips `ConversationAnalyzer.analyze` (no `casual_chat` 1.5s spawn or `needs_clarification` stall) and Tier 2/3 interceptors while keeping Tier 1 slash commands, Tier 3C `VirtualRedCursor` mouse execution, RBAC checks, and 100% of `live_direct=False` non-Live-Mode chat behavior intact.
4. From Observation 5: Adding `direct_execute_enabled`, `wants_live_brief_or_followup`, `is_live_casual_talk`, and `should_use_direct_live_fast_path` in `tchiko/live_config.py` gives M3 (`main.py` and `tchiko/remote/service.py`) a single verified routing predicate that bypasses classifier/NOCA for default spoken commands (including `"check nginx status"` / `"git status"`) while routing explicit brief/follow-up/status-update/casual-talk requests and NOCA-enabled runs away from direct-only bypass.

---

## 3. Caveats

- `antigravity.yaml` in the working tree was already in mutated state `5887b8b8...` (`mode: supervised`) before Explorer M2 started; Explorer M2 did not modify or restore it to adhere strictly to read-only constraints. The M2 implementer should run `git checkout -- antigravity.yaml` after implementing the `_sync_antigravity_yaml()` guard and `tests/conftest.py`, then verify `sha256sum antigravity.yaml` returns `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2` and stays identical across all pytest runs.
- `HAS_ANTIGRAVITY_SDK == False` on this host, so Tier 4A (`WarmSdkAgent`) remains verified only via mocks (`TestWarmSdkAgent`), while Tier 4B (`WarmAgySession` / `agy` 1.6.4) was measured against the real binary.
- `tests/test_app_icon.py` was inspected (`line 194` sets `"command_path": "noca"` explicitly) and is unaffected by changing the default to `"current"`, though the M2 implementer should run `test_app_icon.py`, `test_noca_live.py`, `test_gtk_responsiveness.py`, `test_live_monitor.py`, and `test_maintainer_self_test.py` after edits.

---

## 4. Conclusion

Milestone M2 is fully scoped and ready for immediate implementation per `.agents/teamwork/explorer_m2/m2_plan.md`:
1. **`tchiko/live_config.py`**: Add `direct_execute_enabled`, `wants_live_brief_or_followup`, `is_live_casual_talk`, and `should_use_direct_live_fast_path`.
2. **`tchiko/config_manager.py` + `pyproject.toml` + `tests/conftest.py`**: Set `command_path: "current"` and `direct_execute: True`; bind `CONFIG_PATH` inside `ConfigManager.__init__`; guard `_sync_antigravity_yaml()` so non-repo configs write beside `self.config_path` unless `ANTIGRAVITY_YAML_PATH` is explicitly patched; configure `pythonpath = ["."]` in `pyproject.toml`; isolate `env_store` dir & probe caches in `tests/conftest.py`.
3. **`tchiko/antigravity_runtime.py`**: Replace `_turn_lock` acquisition in `prewarm_async` with `_init_lock` + `_warm_done_event` + `_generation` reset guard, and move `line_q.get()` `init` polling out of `_state_lock` so `try_run_turn` waits cleanly on an in-progress prewarm and reuses the single warm `agy` process.
4. **`tchiko/agent_engine.py`**: Add `*, live_direct: bool = False` to `process_prompt_async` → `_handle_prompt` → `_run_agy_cli_stream_json` / `_agy_turn` → `_build_agy_prompt` / `_build_context_brief`, skipping `ConversationAnalyzer.analyze` and Turn-1 bloat for `live_direct=True` while preserving slash commands, RBAC, `VirtualRedCursor`, and `live_direct=False`.

---

## 5. Verification Method

After M2 implementation (and `git checkout -- antigravity.yaml`):
1. Syntax check:
   `.venv/bin/python -m py_compile tchiko/live_config.py tchiko/config_manager.py tchiko/antigravity_runtime.py tchiko/agent_engine.py tests/conftest.py tests/test_live_config.py tests/test_antigravity_fast_execution.py`
2. Direct `pytest` invocation (validates `pyproject.toml` `pythonpath = ["."]`):
   `.venv/bin/pytest -v tests/test_live_config.py tests/test_antigravity_fast_execution.py tests/test_maintainer_self_test.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_live_direct_action.py tests/test_conversation.py tests/test_app_icon.py`
3. Verify `antigravity.yaml` untouched before & after test runs:
   `sha256sum antigravity.yaml` must equal `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2` both before and after running the full suite.
4. Re-run the `agy` prewarm + immediate `try_run_turn` check with real `/home/level-78/.local/bin/agy` (`Prompt: "Reply with exactly OK"` in `/tmp`):
   Confirm `try_run_turn` no longer returns `('busy', 'warm session busy', 0)` during `prewarm_async`, instead waiting on the warming process and returning `('done', '', 1)` on Turn 1 (~3.4s) and ~1.5s on Turn 2.
5. Invalidation condition: If any existing `live_direct=False` test in `tests/test_conversation.py`, `tests/test_supervised_rbac_approval.py`, or `tests/test_engine_and_tools.py` changes behavior, or if `antigravity.yaml` SHA-256 changes after any test file, M2 isolation/backward-compatibility is invalidated.
