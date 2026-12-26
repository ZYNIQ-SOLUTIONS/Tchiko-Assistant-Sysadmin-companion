# Handoff Report — Worker M2 (Antigravity Warm Execution, Agent Fast Path & Config Isolation)

## 1. Observation

- **Files modified / created (strictly within Exclusive Write Ownership)**:
  - `tchiko/live_config.py` (lines 5–137): Added `_LIVE_BRIEF_OR_FOLLOWUP_RE`, `_LIVE_EXPLICIT_CASUAL_RE`, `direct_execute_enabled()`, `wants_live_brief_or_followup()`, `is_live_casual_talk()`, and `should_use_direct_live_fast_path()`.
  - `tchiko/config_manager.py` (lines 39–43, 248–256, 321–322, 1078–1099): Added `REPO_SETTINGS_PATH` and `REPO_ANTIGRAVITY_YAML_PATH`; updated `DEFAULT_SETTINGS["live_mode"]` to `"direct_execute": True` and `"command_path": "current"`; changed `ConfigManager.__init__` to resolve `CONFIG_PATH` at instantiation time (`config_path: Optional[Path] = None`); isolated `_sync_antigravity_yaml()` so non-repo `ConfigManager` instances write sibling `<dir>/antigravity.yaml` while honoring explicit `ANTIGRAVITY_YAML_PATH` patching.
  - `tchiko/antigravity_runtime.py` (lines 246–506): Added `self._init_lock`, `self._warm_done_event`, `self._warm_spec`, and `self._generation`; refactored `_ensure_started_locked` into `_ensure_started` / `_ensure_started_under_init_lock` (releasing `_state_lock` across `popen_factory` and `line_q.get` polling); updated `reset()`, `prewarm_async()`, and `try_run_turn()` so `try_run_turn` waits on an in-progress `prewarm_async` event (`_warm_done_event`) rather than returning `"busy"`.
  - `tchiko/agent_engine.py` (lines 328–432, 591–1098, 1962–2056, 2158–2206, 2573–2605): Added `*, live_direct: bool = False` across `process_prompt_async`, `_handle_prompt`, `_run_agy_cli_stream_json`, `_agy_turn`, `_build_agy_prompt`, `_build_context_brief`, and `_try_external_llm_with_tools`. Preserved Tier 1 slash commands, Tier 3C `VirtualRedCursor` (`detect_execution_mode == "mouse"`), and RBAC checks; guarded Tiers 1B (`ConversationAnalyzer.analyze`), 2, 3, 3B, and 4A-Fallback under `if not live_direct:`. Forwarded `live_direct=True` via `**({"live_direct": True} if live_direct else {})` to internal methods so `live_direct=False` preserves exact call signatures for existing test mocks.
  - `pyproject.toml` (lines 87–89): Added `[tool.pytest.ini_options]` with `pythonpath = ["."]` and `testpaths = ["tests"]`.
  - `tests/conftest.py` (new, lines 1–66): Added `PROJECT_ROOT` `sys.path` guard and autouse `_isolate_global_test_state` fixture restoring `env_store.bind_store_dir(...)`, resetting probe caches (`invalidate_model_probe_cache`, `invalidate_noca_probe_cache`, `reset_gemini_speech_backoff`), and asserting/restoring repo `antigravity.yaml`.
  - `tests/test_live_config.py` (lines 5–107): Added tests for `direct_execute_enabled`, `wants_live_brief_or_followup`, `is_live_casual_talk`, and `should_use_direct_live_fast_path`.
  - `tests/test_antigravity_fast_execution.py` (lines 17–32, 71–175, 263–290, 404–477, 628–756): Added tests for `DEFAULT_SETTINGS["live_mode"]`, `ConfigManager` YAML isolation, `prewarm_async` + immediate `try_run_turn` wait without `"busy"`, concurrent in-flight turn `"busy"` behavior, and `TchikoAgentEngine` `live_direct=True` vs `live_direct=False` behavior.
  - `antigravity.yaml`: Restored to HEAD (`mode: autonomous`, `tool_execution_policy: always-proceed`, SHA-256 `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).

- **Before vs. After Measurements (real `/home/level-78/.local/bin/agy` 1.6.4, prompt `"Reply with exactly OK"` in `/tmp`, isolated temp config)**:

  | Measurement | Before (`m2_plan.md`) | After (Verified) | Delta / Outcome |
  |---|---:|---:|---|
  | `prewarm_async(spec)` + 50 ms + `try_run_turn` | `0.03 ms` → `('busy', 'warm session busy', 0)` (forced 5,340.3 ms duplicate cold `agy -p`) | **`3,868.3 ms`** (`outcome='done'`, `emitted=1`, `reply='OK\n'`) | Eliminated `"busy"` race & duplicate cold spawn (**-1,472 ms** vs 5,340.3 ms fallback) |
  | Turn 2 warm reuse `try_run_turn` | `1,549.9 ms` | **`1,599.2 ms`** (`ttft_ms=1,598.9`, `outcome='done'`, `reply='OK\n'`) | Single warm process reused across Turn 1 & Turn 2 |
  | `_build_context_brief(..., live_direct=False)` | `4,801 chars`, `614.551 ms` cold (`~57 ms` warm) | `3,774 chars`, `1.622 ms` (cached `_machine_profile_cache`) | Preserved intact for non-Live-Mode chat |
  | `_build_context_brief(..., live_direct=True)` | N/A | **`841 chars`**, **`0.024 ms`** | **-77.7% prompt size**, zero subprocess/DB/Mem0 I/O |

- **Verification Command Outputs**:
  - `.venv/bin/python -m py_compile tchiko/live_config.py tchiko/config_manager.py tchiko/antigravity_runtime.py tchiko/agent_engine.py tests/conftest.py tests/test_live_config.py tests/test_antigravity_fast_execution.py`: exit code `0`.
  - `.venv/bin/pytest -v tests/test_live_config.py tests/test_antigravity_fast_execution.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_live_direct_action.py tests/test_conversation.py tests/test_app_icon.py tests/test_engine_and_tools.py tests/test_supervised_rbac_approval.py tests/test_config_disk_merge.py`: **`114 passed, 6 subtests passed in 8.27s`** (0 failures, 0 warnings).
  - `.venv/bin/pytest -v tests/test_maintainer_self_test.py`: **`1 passed, 1 failed`**:
    - `test_maintainer_catalog_self_check_rejects_enabled_draft`: `PASSED`.
    - `test_run_self_test_does_not_escalate_supervised_permissions`: `FAILED` at `main.py:102` (`AssertionError`).
  - `git diff antigravity.yaml`: empty.
  - `sha256sum antigravity.yaml`: `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.

## 2. Logic Chain

1. From Observation 1 (`live_config.py`), `should_use_direct_live_fast_path(config_data, transcript)` provides the single source of truth for M3 callers (`main.py`, `tchiko/remote/service.py`): returning `True` by default for actionable commands, while cleanly returning `False` when `live_mode.direct_execute` is `False`, `command_path == "noca"`, `noca_experiment_enabled()` is `True`, or the transcript explicitly asks for a brief/follow-up/explanation or casual conversation.
2. From Observation 1 (`config_manager.py`, `tests/conftest.py`), resolving `CONFIG_PATH` at `ConfigManager.__init__` time fixes monkeypatched `CONFIG_PATH` callers (`main.py`, `test_maintainer_self_test.py`), while checking `REPO_SETTINGS_PATH` and `REPO_ANTIGRAVITY_YAML_PATH` inside `_sync_antigravity_yaml()` ensures temp-dir tests never mutate repo `antigravity.yaml`. `tests/conftest.py` enforces this globally and isolates `env_store` and probe caches across tests.
3. From Observation 1 (`antigravity_runtime.py`) and Observation 2 (real `agy` benchmark), separating `_init_lock` from `_turn_lock` and signaling prewarm completion via `_warm_done_event` eliminates the race where `prewarm_async` caused an immediate `try_run_turn` to return `"busy"` and spawn a duplicate cold `agy -p` (5.34s). Meanwhile, concurrent `try_run_turn` calls during an active turn still immediately receive `"busy"` so parallel turns fall back to one-shot `agy -p`.
4. From Observation 1 (`agent_engine.py`) and Observation 3 (114 passed), guarding Tiers 1B/2/3/3B/4A-Fallback under `if not live_direct:` and returning an 841-char, 0.024 ms directive in `_build_context_brief(live_direct=True)` removes `ConversationAnalyzer` stalls and Turn-1 context bloat while preserving slash commands, `VirtualRedCursor` mouse routing, RBAC checks, and 100% of `live_direct=False` behavior.

## 3. Caveats

- **`tests/test_maintainer_self_test.py::TestMaintainerSelfTest::test_run_self_test_does_not_escalate_supervised_permissions` pre-existing `bwrap` failure**:
  - Previously, `ConfigManager.__init__(config_path=CONFIG_PATH)` ignored `mock.patch("tchiko.config_manager.CONFIG_PATH", cfg_path)` and loaded repo `config/settings.json` (which currently fails `_assert_tracked_supervised_policy` in `main.py:63`).
  - Now that `ConfigManager()` honors patched `CONFIG_PATH` and loads `tmp/settings.json` (which has `permissions.terminal_sandbox = True` and `agent.workspace_dir = str(Path(tmp))`), stage 1 (`_assert_tracked_supervised_policy`) passes, and execution reaches stage 2 (`main.py:98`): `toolkit.run_shell_command("echo 'Tchiko Linux Execution OK'", bypass_check=False)`.
  - In `tchiko/system_tools.py:187-188`, `_build_exec_argv` constructs: `bwrap --ro-bind / / --dev /dev --proc /proc --tmpfs /tmp --chdir /tmp/tmpXXXXXX ...`. Because `--tmpfs /tmp` shadows `/tmp/tmpXXXXXX`, `bwrap` exits `1` with `bwrap: Can't chdir to /tmp/tmpXXXXXX: No such file or directory`.
  - `tchiko/system_tools.py`, `main.py`, and `tests/test_maintainer_self_test.py` are outside Worker M2's Exclusive Write Ownership, so this pre-existing sandbox/test interaction was left untouched and is documented here for M3/QA.
- **Linter**: `ruff` is not installed in `.venv`; `py_compile` was run instead and passed with 0 errors.

## 4. Conclusion

Milestone M2 is complete within Exclusive Write Ownership:
- `WarmAgySession` prewarm/turn lock contention is fixed and verified against real `agy` 1.6.4 (`prewarm_async` + 50 ms + `try_run_turn` completes cleanly in `3,868.3 ms` on the single prewarmed process instead of returning `"busy"`).
- `TchikoAgentEngine` exposes `live_direct: bool = False` with an `841`-char, `0.024 ms` Turn-1 direct execution brief, skipping `ConversationAnalyzer`/Turn-1 bloat when `live_direct=True` while preserving 100% of non-Live-Mode chat (`live_direct=False`), slash commands, RBAC, and `VirtualRedCursor`.
- `tchiko/live_config.py` provides `should_use_direct_live_fast_path()` and `wants_live_brief_or_followup()`, `DEFAULT_SETTINGS["live_mode"]["command_path"]` is `"current"` with `"direct_execute": True`, `pyproject.toml` sets `pythonpath = ["."]`, `tests/conftest.py` isolates global test state, and `antigravity.yaml` remains clean at SHA-256 `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.

## 5. Verification Method

Run from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:

```bash
.venv/bin/python -m py_compile tchiko/live_config.py tchiko/config_manager.py tchiko/antigravity_runtime.py tchiko/agent_engine.py tests/conftest.py tests/test_live_config.py tests/test_antigravity_fast_execution.py

.venv/bin/pytest -v tests/test_live_config.py tests/test_antigravity_fast_execution.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_live_direct_action.py tests/test_conversation.py tests/test_app_icon.py tests/test_engine_and_tools.py tests/test_supervised_rbac_approval.py tests/test_config_disk_merge.py

git diff antigravity.yaml
sha256sum antigravity.yaml
# Expected: 57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2
```

**Invalidation conditions**:
- Any diff in `antigravity.yaml` or SHA-256 != `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2` after test execution.
- `prewarm_async` + immediate `try_run_turn` returning `"busy"` or spawning >1 `agy` process.
- `live_direct=False` skipping `ConversationAnalyzer` or altering non-Live-Mode chat signatures.
