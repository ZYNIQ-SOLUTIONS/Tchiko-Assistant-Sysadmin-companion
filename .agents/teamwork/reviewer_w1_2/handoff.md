# Handoff Report — Reviewer Wave 1 #2 (Milestone M2 & E2E F7-F9)

## 1. Observation

- **Repository & Integrity Checks**:
  - `.venv/bin/python -m py_compile tchiko/live_config.py tchiko/config_manager.py tchiko/antigravity_runtime.py tchiko/agent_engine.py tests/conftest.py tests/test_live_config.py tests/test_antigravity_fast_execution.py` exited with code `0`.
  - `sha256sum antigravity.yaml` returned `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`; `git diff antigravity.yaml` returned empty (exit `0`).
  - `.venv/bin/pytest -v tests/test_live_config.py tests/test_antigravity_fast_execution.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_live_direct_action.py tests/test_conversation.py tests/test_app_icon.py tests/test_engine_and_tools.py tests/test_supervised_rbac_approval.py tests/test_config_disk_merge.py` output: `114 passed, 6 subtests passed in 10.78s`.
  - `.venv/bin/pytest -v tests/test_maintainer_self_test.py` output: `1 passed, 1 failed` (`AssertionError` at `main.py:102`, because `tchiko/system_tools.py:187-188` passes `--tmpfs /tmp --chdir /tmp/tmp...` to `bwrap`, causing `bwrap` to fail when `workspace_dir` is a temp dir under `/tmp`).
  - `.venv/bin/pytest -v -k "f07 or f09" tests/e2e_live/` output: `24 passed, 198 deselected in 0.37s`.
  - `.venv/bin/pytest -v -k "f08" tests/e2e_live/` output: `4 failed, 8 passed, 210 deselected in 1.67s`:
    - `test_t1_f08_03_wants_live_brief_or_followup_opts_out_of_fast_path` (`tests/e2e_live/test_tier1_features.py:1028`): `AssertionError: let's chat` (`wants_live_brief_or_followup("let's chat")` returned `False`).
    - `test_t1_f08_04_live_direct_turn1_prompt_is_lean_with_silent_and_pointer_directives` (`tests/e2e_live/test_tier1_features.py:1051`): `AssertionError: assert '[LIVE MODE FAST EXECUTION]' in ...` (actual prompt contained `[LIVE MODE DIRECT EXECUTION]`).
    - `test_t1_f08_06_live_direct_respects_cli_vs_mouse_execution_mode` (`tests/e2e_live/test_tier1_features.py:1092`): `AssertionError: assert '[LIVE MODE EXECUTION DIRECTIVE]' in ...` (prompt sent to `fake_agy` for `"check memory via command line"` omitted `[LIVE MODE EXECUTION DIRECTIVE]`).
    - `test_t2_f08_01_empty_or_whitespace_prompt_with_live_direct_safe` (`tests/e2e_live/test_tier2_boundaries.py:780`): `AssertionError: assert ['You are Tch...User request:\n'] == []` (whitespace prompt `"   "` with `live_direct=True` dispatched a turn to `fake_agy`).

- **Direct Code Observations**:
  - `tchiko/agent_engine.py:336-359`: `_build_context_brief(..., live_direct=True)` emits `"[LIVE MODE DIRECT EXECUTION]: ..."` at line 344 and unconditionally appends `"[LIVE DESKTOP POINTER]: ..."` when `should_use_virtual_red_cursor(self.config.data)` is True (lines 352-358), without checking `detect_execution_mode(prompt_hint)`.
  - `tchiko/agent_engine.py:420`: `_build_context_brief(..., live_direct=False)` emits `"[LIVE MODE FAST EXECUTION]: Silent action mode is active..."`.
  - `tchiko/agent_engine.py:883-900`: `[LIVE MODE EXECUTION DIRECTIVE]` is appended ONLY inside Tier 4A (`HAS_ANTIGRAVITY_SDK`), NOT in Tier 4B (`_build_agy_prompt` at lines 2044-2053 or `_build_context_brief` at lines 328-430).
  - `tchiko/agent_engine.py:615, 695-712`: `process_prompt_async` strips `"   "` to `""` and calls `_handle_prompt("", ..., live_direct=True)`, which checks `_try_handle_slash_commands`, skips `if not live_direct:`, and dispatches `""` to Tier 4B `agy` CLI (`_run_agy_cli_stream_json`).
  - `tchiko/live_config.py:8-31, 98-131`: `_LIVE_BRIEF_OR_FOLLOWUP_RE` matches brief/follow-up/status-update/explanation phrases; `_LIVE_EXPLICIT_CASUAL_RE` matches `"let's chat"` and anchored greetings/thanks; `should_use_direct_live_fast_path` checks `not direct_execute_enabled`, `command_path == "noca"`, `noca_experiment_enabled()`, `wants_live_brief_or_followup`, and `is_live_casual_talk`.
  - `tchiko/antigravity_runtime.py:246-536`: `WarmAgySession` separates `_state_lock` (`RLock`), `_init_lock` (`Lock`), and `_turn_lock` (`Lock`); `_ensure_started_under_init_lock` releases `_state_lock` during `popen_factory` and `line_q.get`; `prewarm_async` creates `_warm_done_event` and `try_run_turn` waits on `warm_ev.wait(timeout=self._init_timeout_sec + 1.0)` before acquiring `_turn_lock(blocking=False)`.
  - `tchiko/config_manager.py:39-43, 321-322, 1078-1099`: `ConfigManager.__init__` resolves `CONFIG_PATH` at instantiation time and `_sync_antigravity_yaml()` writes `<config_path.parent>/antigravity.yaml` unless `self.config_path.resolve() == REPO_SETTINGS_PATH.resolve()` or `ANTIGRAVITY_YAML_PATH` is explicitly patched away from `REPO_ANTIGRAVITY_YAML_PATH`.
  - `tests/conftest.py:37-66`: Autouse `_isolate_global_test_state` restores `env_store.bind_store_dir`, resets model/NOCA/Gemini probe caches, and asserts/restores `REPO_ANTIGRAVITY_YAML_PATH`.

## 2. Logic Chain

1. **Review Verdict & Quality Assessment**:
   - **F7 (`tchiko/antigravity_runtime.py`) & F9 (`tchiko/config_manager.py`, `tchiko/live_config.py`, `tests/conftest.py`, `pyproject.toml`)** are well-engineered: all 24 E2E F07/F09 tests and 114 unit/regression tests pass, `WarmAgySession` lock separation eliminates the `prewarm_async` -> `"busy"` race without deadlocks while preserving `"busy"` on concurrent turns, `ConfigManager` and `tests/conftest.py` cleanly isolate `antigravity.yaml` (`57f14a94...` unchanged), RBAC (`--dangerously-skip-permissions` gating at `agent_engine.py:268-270`, `caps_enabled` at `871-874`, `LinuxSystemToolkit` enforcement) is preserved, and `live_direct=False` preserves 100% of non-Live-Mode chat (`ConversationAnalyzer`, `OPERATING_RULES`, full Turn-1 brief).
   - **F8 (`tchiko/agent_engine.py`, `tchiko/live_config.py`)** has **2 genuine M2 bugs/gaps** and **1 directive-tag mismatch** causing 3 of the 4 F08 E2E failures, plus 1 E2E test mismatch:
     - **`T1-F08-06` -> M2 Bug/Gap (`tchiko/agent_engine.py:336-359, 2044-2053`)**: On this host (`HAS_ANTIGRAVITY_SDK == False`), `agy` CLI (Tier 4B) is the primary Antigravity runtime. Because `[LIVE MODE EXECUTION DIRECTIVE]` was only added in Tier 4A SDK (`agent_engine.py:885-889`), `agy` CLI never receives the CLI-only constraint when `detect_execution_mode(prompt) == "cli"` (`"check memory via command line"`), and `_build_context_brief(live_direct=True)` even sends `[LIVE DESKTOP POINTER]` (`Always use <desktop goal="..." />`) on `"cli"` prompts.
     - **`T2-F08-01` -> M2 Bug/Gap (`tchiko/agent_engine.py:615, 695-712`)**: Whitespace-only input `"   "` strips to `""` and falls all the way through `_handle_prompt` into `_run_agy_cli_stream_json`, spawning/driving an `agy` turn on an empty `"User request:\n"` prompt.
     - **`T1-F08-04` (and `test_tier4_scenarios.py:76`) -> M2 Directive Tag Mismatch (`tchiko/agent_engine.py:344` & `tests/test_antigravity_fast_execution.py:702`)**: M2 introduced `"[LIVE MODE DIRECT EXECUTION]"` in the `live_direct=True` branch instead of keeping the pre-existing `"[LIVE MODE FAST EXECUTION]"` marker (`agent_engine.py:420`, `sub_orch_m2/DISPATCH.md:27`, `tests/e2e_live/test_tier1_features.py:1051`, `tests/e2e_live/test_tier4_scenarios.py:76`).
     - **`T1-F08-03` -> E2E Test Mismatch (`tests/e2e_live/test_tier1_features.py:1027-1028`)**: `PROJECT.md:74` defines `wants_live_brief_or_followup(transcript)` as detecting brief / follow-up / explanation requests so callers can opt into brief narration, while `should_use_direct_live_fast_path` (line 72) ALSO excludes conversational chat (`is_live_casual_talk("let's chat") -> True`, so `should_use_direct_live_fast_path(cfg.data, "let's chat") -> False`). Having `wants_live_brief_or_followup("let's chat")` return `False` is consistent with `PROJECT.md:74`; `test_t1_f08_03` conflated the two predicates on `"let's chat"`.

2. **Adversarial / Critic Findings**:
   - **High — CLI vs GUI Execution Mode Split (`tchiko/agent_engine.py:352-358, 883-900, 2044-2053`)**: Sending `[LIVE DESKTOP POINTER]` (`Always use <desktop goal="..." />`) on an explicit CLI command (`detect_execution_mode(prompt) == "cli"`) without `[LIVE MODE EXECUTION DIRECTIVE]` invites the `agy` model to emit `<desktop>` tags when the user explicitly asked for CLI execution.
   - **Medium — Empty/Whitespace Prompt Dispatch (`tchiko/agent_engine.py:615, 695-712`)**: Silences/noise from VAD/STT or whitespace UI submissions with `live_direct=True` trigger an empty LLM turn and record blank user/assistant turns in session DB/memory (`agent_engine.py:616, 652`).
   - **Low — `WarmAgySession.shutdown()` vs unscheduled `_warm` thread (`tchiko/antigravity_runtime.py:488-512`)**: `_warm` captures `start_gen` inside `_ensure_started_under_init_lock` rather than at `prewarm_async` call time; if `shutdown()` runs between `prewarm_async()` returning and `_warm` acquiring `_init_lock`, `_warm` can still launch one `agy` process after `shutdown()`.
   - **Low — `WarmAgySession` effort-downgrade wait budget (`tchiko/antigravity_runtime.py:532`)**: `warm_ev.wait(timeout=self._init_timeout_sec + 1.0)` covers a single `init_timeout_sec`, so if `prewarm_async` hits a full `init_timeout_sec` timeout before a second effort attempt (`"none"` -> `"low"`), `try_run_turn` may time out waiting and return `"busy"`. (Low blast radius since default effort is `"low"`.)

## 3. Caveats

- `tests/test_maintainer_self_test.py::TestMaintainerSelfTest::test_run_self_test_does_not_escalate_supervised_permissions` fails due to a pre-existing `bwrap` sandbox argument conflict in `tchiko/system_tools.py:187-188` (`--tmpfs /tmp --chdir /tmp/tmpXXXXXX`), outside M2 ownership.
- `ruff` is not installed in `.venv`; syntax/compile check was verified via `.venv/bin/python -m py_compile`.
- Real `agy` 1.6.4 binary latency numbers reported in `worker_m2/handoff.md` were not re-run live in this review; behavioral correctness of `WarmAgySession` and `TchikoAgentEngine` was verified via unit tests and the E2E `desktop_live_harness`.

## 4. Conclusion

### Review Summary

**Verdict**: `REQUEST_CHANGES`

### Findings

1. **[Major] Missing `[LIVE MODE EXECUTION DIRECTIVE]` (and conflicting `[LIVE DESKTOP POINTER]`) on Tier 4B `agy` CLI path (`T1-F08-06` M2 bug)**
   - **Where**: `tchiko/agent_engine.py:336-359` (`_build_context_brief`), `tchiko/agent_engine.py:2044-2053` (`_build_agy_prompt`), vs `tchiko/agent_engine.py:883-900` (SDK path).
   - **Why**: `detect_execution_mode(prompt) == "cli"` is only handled in the Tier 4A SDK branch (`HAS_ANTIGRAVITY_SDK`), leaving `agy` CLI (the active runtime on this host) without `[LIVE MODE EXECUTION DIRECTIVE]` and still receiving `[LIVE DESKTOP POINTER]` when the user explicitly requests CLI execution.
   - **Suggestion**: Check `detect_execution_mode(prompt_hint)` in `_build_context_brief` (or `_build_agy_prompt`): when `exec_mode == "cli"`, include `"[LIVE MODE EXECUTION DIRECTIVE]: The user explicitly requested command-line execution. Use shell/CLI commands only (e.g. bash); do NOT use visual mouse/cursor control."` and omit `[LIVE DESKTOP POINTER]` for that turn.

2. **[Major] Empty/whitespace prompt dispatches `agy` turn (`T2-F08-01` M2 bug)**
   - **Where**: `tchiko/agent_engine.py:615` (`process_prompt_async`) and `tchiko/agent_engine.py:695-712` (`_handle_prompt`).
   - **Why**: `"   "` strips to `""` and bypasses all guards when `live_direct=True`, invoking `agy` with an empty `User request:` prompt.
   - **Suggestion**: Return cleanly at the top of `_handle_prompt` (and guard empty `user_text` before recording blank history turns in `process_prompt_async`) via `if not prompt.strip(): on_state_change("idle"); on_complete(""); return`.

3. **[Major] Turn-1 directive tag changed from `[LIVE MODE FAST EXECUTION]` to `[LIVE MODE DIRECT EXECUTION]` (`T1-F08-04` & `T4` M2 mismatch)**
   - **Where**: `tchiko/agent_engine.py:344` and `tests/test_antigravity_fast_execution.py:702`.
   - **Why**: `sub_orch_m2/DISPATCH.md:27`, `tchiko/agent_engine.py:420`, `tests/e2e_live/test_tier1_features.py:1051`, and `tests/e2e_live/test_tier4_scenarios.py:76` all rely on `"[LIVE MODE FAST EXECUTION]"`.
   - **Suggestion**: Use `"[LIVE MODE FAST EXECUTION]"` at `tchiko/agent_engine.py:344` and update `tests/test_antigravity_fast_execution.py:702` accordingly.

4. **[Info / E2E Test Mismatch — No M2 code bug] `T1-F08-03` expects `wants_live_brief_or_followup("let's chat") == True`**
   - **Where**: `tests/e2e_live/test_tier1_features.py:1027-1028` vs `tchiko/live_config.py:98-131`.
   - **Why**: `should_use_direct_live_fast_path(cfg.data, "let's chat")` already returns `False` via `is_live_casual_talk("let's chat")`, while `wants_live_brief_or_followup` stays scoped to brief/follow-up/explanation per `PROJECT.md:74`. Recommend updating `test_t1_f08_03` rather than polluting `wants_live_brief_or_followup` with casual chat.

5. **[Minor / Adversarial] `WarmAgySession.shutdown()` race with unscheduled `_warm` thread**
   - **Where**: `tchiko/antigravity_runtime.py:302-306, 480-513`.
   - **Suggestion**: Capture `expected_gen = self._generation` in `prewarm_async` and abort `_ensure_started_under_init_lock` if `self._generation != expected_gen` at entry.

### Verified Claims

- `py_compile` passes cleanly on all 7 M2 Python files → verified via `.venv/bin/python -m py_compile ...` → **PASS** (exit 0).
- M2 & regression suites (`114 passed, 6 subtests passed`) → verified via `.venv/bin/pytest -v ...` → **PASS** (`114 passed, 6 subtests passed in 10.78s`).
- `antigravity.yaml` unchanged → verified via `sha256sum` (`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`) & `git diff antigravity.yaml` → **PASS**.
- E2E F07 & F09 pass → verified via `.venv/bin/pytest -v -k "f07 or f09" tests/e2e_live/` → **PASS** (`24 passed`).
- `test_maintainer_self_test.py` failure is pre-existing `bwrap` `--tmpfs /tmp` shadowing `/tmp/tmp...` in `tchiko/system_tools.py:187-188` → verified via `.venv/bin/pytest -v tests/test_maintainer_self_test.py` and reading `tchiko/system_tools.py:171-195` & `main.py:45-103` → **PASS** (claim verified).

## 5. Verification Method

After Worker M2 applies fixes to `tchiko/agent_engine.py` and `tests/test_antigravity_fast_execution.py`:

```bash
.venv/bin/python -m py_compile tchiko/live_config.py tchiko/config_manager.py tchiko/antigravity_runtime.py tchiko/agent_engine.py tests/conftest.py tests/test_live_config.py tests/test_antigravity_fast_execution.py

.venv/bin/pytest -v tests/test_live_config.py tests/test_antigravity_fast_execution.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_live_direct_action.py tests/test_conversation.py tests/test_app_icon.py tests/test_engine_and_tools.py tests/test_supervised_rbac_approval.py tests/test_config_disk_merge.py

.venv/bin/pytest -v -k "f07 or f08 or f09" tests/e2e_live/

sha256sum antigravity.yaml
# Expected: 57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2
```

**Invalidation conditions**:
- Any remaining failure in `T1-F08-04`, `T1-F08-06`, `T2-F08-01`, or `f07`/`f09` E2E tests.
- Any regression in the 114 unit/regression tests or `antigravity.yaml` SHA-256 mismatch.
