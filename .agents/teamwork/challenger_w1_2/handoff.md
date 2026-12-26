# Handoff Report — Challenger Wave 1 #2 (Empirical & Adversarial Verification of M2)

## Challenge Summary

**Overall risk assessment**: **HIGH** (4 of 12 F08 E2E tests fail empirically, including 2 genuine functional bugs in `tchiko/agent_engine.py`, plus filename regex false positives in `tchiko/live_config.py`; `WarmAgySession` concurrency and `ConfigManager` YAML isolation are robust.)

---

## 1. Observation

1. **Unit tests & repo state**:
   - `.venv/bin/pytest -v tests/test_live_config.py tests/test_antigravity_fast_execution.py`: **`25 passed in 0.48s`**.
   - `sha256sum antigravity.yaml`: **`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`** before and after all runs.
2. **E2E F07 / F08 / F09 suite results**:
   - `.venv/bin/pytest -v tests/e2e_live/test_tier1_features.py -k "f07 or f09"`: **`12 passed, 84 deselected in 0.23s`**.
   - `.venv/bin/pytest -v tests/e2e_live/test_tier2_boundaries.py -k "f07 or f09"`: **`12 passed, 84 deselected in 0.14s`**.
   - `.venv/bin/pytest -v tests/e2e_live/test_tier1_features.py -k f08`: **`3 failed, 3 passed, 90 deselected in 1.02s`**:
     - `test_t1_f08_03_wants_live_brief_or_followup_opts_out_of_fast_path` FAILED at `tests/e2e_live/test_tier1_features.py:1028`: `AssertionError: let's chat` (`wants_live_brief_or_followup("let's chat")` returned `False`).
     - `test_t1_f08_04_live_direct_turn1_prompt_is_lean_with_silent_and_pointer_directives` FAILED at `tests/e2e_live/test_tier1_features.py:1051`: `assert '[LIVE MODE FAST EXECUTION]' in sent_prompt` (`tchiko/agent_engine.py:344` emits `[LIVE MODE DIRECT EXECUTION]:` instead of `[LIVE MODE FAST EXECUTION]:`).
     - `test_t1_f08_06_live_direct_respects_cli_vs_mouse_execution_mode` FAILED at `tests/e2e_live/test_tier1_features.py:1092`: `assert '[LIVE MODE EXECUTION DIRECTIVE]' in desktop_live_harness.fake_agy.prompts[0]` (`tchiko/agent_engine.py:885-889` only appends `[LIVE MODE EXECUTION DIRECTIVE]` in the `HAS_ANTIGRAVITY_SDK` branch, never in `_build_agy_prompt` / `_build_context_brief` for Tier 4B `agy` CLI).
   - `.venv/bin/pytest -v tests/e2e_live/test_tier2_boundaries.py -k f08`: **`1 failed, 5 passed, 90 deselected in 1.00s`**:
     - `test_t2_f08_01_empty_or_whitespace_prompt_with_live_direct_safe` FAILED at `tests/e2e_live/test_tier2_boundaries.py:780`: `AssertionError: assert ['You are Tch...r request:\n'] == []` (`tchiko/agent_engine.py:695-712` has no empty-prompt guard, so `"   "` strips to `""` and invokes `agy` CLI).
3. **Adversarial script (`/tmp/challenge_m2.py`) & real `agy` 1.6.4 execution**:
   - `WarmAgySession` races (mocked 25x stress + real `/home/level-78/.local/bin/agy` 1.6.4):
     - 25/25 `prewarm_async` + immediate `try_run_turn`: all `('done', '', 1)`, 1 spawn, 0 `"busy"`.
     - Real `agy` `prewarm_async` + 0ms immediate `try_run_turn`: `out='done' err='' em=1 dt=4201.5ms`.
     - `prewarm_async` + `reset()` mid-init (both during `popen_factory` and during `line_q.get` wait, plus real `agy` at 20ms): cleanly kills subprocess, sets `_warm_done_event`, clears `_warming`, recovers on subsequent `try_run_turn` (`real agy mid-init reset: warming=False alive=False dt=424.5ms`).
     - Failed prewarm cleanup (`RuntimeError` in `popen_factory`, `exit_on_start=1`, and `RuntimeError` inside `poll()`): `_warm_done_event` always set, `_warming` cleared, `_init_lock` released.
     - Concurrent `try_run_turn` & `prewarm_async` during active turn: returns `("busy", "warm session busy", 0)` and `False` respectively.
   - `live_config` edge phrases:
     - `"check brief log"` -> `brief=False, fast=True` (PASS)
     - `"give me a brief"` -> `brief=True, fast=False` (PASS)
     - `"explain this error"` -> `brief=True, fast=False` (PASS)
     - `"check nginx status"` -> `brief=False, fast=True` (PASS)
     - `"run summary.py"` -> `brief=True, fast=False` (**DIFF**: `\bsummary\b` matches before `.py`)
     - `"check recap.md"` -> `brief=True, fast=False` (**DIFF**: `\brecap\b` matches before `.md`)
     - `"let's chat"` -> `brief=False, casual=True, fast=False` (**DIFF vs `T1-F08-03`**)
   - `TchikoAgentEngine` non-Live & RBAC:
     - Under `supervised_permissions_template()` + `live_direct=True`: `spec.skip_permissions` is `False` (no `--dangerously-skip-permissions`), and Tier 6 mutating fallback (`touch <marker>`) is blocked without `on_approval_needed`.
     - Under `live_direct=False`: `casual_chat` (`"hi"`), `ConversationAnalyzer`, `PendingTask` creation (`"clean up"`), and `cancel_pending` (`"cancel"`) work intact.
     - Confirmed `T2-F08-01` & `T1-F08-04/06` repros via `_warm_agy` capture: `"   "` spawned 1 prompt; `"check memory via command line"` lacked both `[LIVE MODE FAST EXECUTION]` and `[LIVE MODE EXECUTION DIRECTIVE]`.
   - `ConfigManager._sync_antigravity_yaml()` isolation:
     - Concurrent multi-temp-dir `ConfigManager` saves, patched `CONFIG_PATH` with `config_path=None`, and patched `ANTIGRAVITY_YAML_PATH` to a nested non-existent path all wrote to their isolated targets while repo `antigravity.yaml` stayed at SHA-256 `57f14a94...`.

---

## 2. Logic Chain

1. Observation 3 proves `WarmAgySession` (`tchiko/antigravity_runtime.py`) and `ConfigManager._sync_antigravity_yaml()` (`tchiko/config_manager.py`) satisfy their M2 concurrency, cleanup, and isolation contracts under both mocked race stress and real `agy` 1.6.4 execution.
2. Observation 2 and Observation 3 prove `TchikoAgentEngine` (`tchiko/agent_engine.py`) preserves RBAC and non-Live chat (`live_direct=False`), **but** has 2 functional defects and 1 directive-tag mismatch on `live_direct=True`:
   - No empty/whitespace guard before dispatching to `agy` (`T2-F08-01` fails).
   - `[LIVE MODE EXECUTION DIRECTIVE]` for `detect_execution_mode(prompt) == "cli"` is only wired in the SDK branch (lines 885-889) and omitted in Tier 4B `agy` CLI (`_build_context_brief` / `_build_agy_prompt`), causing `T1-F08-06` to fail.
   - `_build_context_brief(live_direct=True)` uses `[LIVE MODE DIRECT EXECUTION]:` instead of `[LIVE MODE FAST EXECUTION]:`, failing `T1-F08-04`.
3. Observation 2 and Observation 3 prove `tchiko/live_config.py` handles `"check brief log"` vs `"give me a brief"` and `"explain this error"` vs `"check nginx status"`, **but** fails `T1-F08-03` on `"let's chat"` (`wants_live_brief_or_followup("let's chat") == False`, though `should_use_direct_live_fast_path` returns `False`) and falsely matches filename stems like `summary.py` and `recap.md` via bare `\bsummary\b` / `\brecap\b`.

---

## Challenges

### [High] Challenge 1 — Empty/whitespace prompt dispatches to `agy` under `live_direct=True` (`T2-F08-01`)
- **Assumption challenged**: `ConversationAnalyzer` or downstream layers filter out blank prompts before `agy` runs.
- **Attack scenario**: Call `engine.process_prompt_async("   ", ..., live_direct=True)`. `user_text = prompt.strip()` becomes `""`, `if not live_direct:` is skipped, and `_run_agy_cli_stream_json` sends `User request:\n` to `agy` (reproduced: `spawned_prompts count = 1`; `T2-F08-01` failed).
- **Blast radius**: Wastes an `agy` turn / LLM call on empty or silence-artifact transcripts in Live Mode and breaks `T2-F08-01`.
- **Mitigation**: Guard `if not prompt:` (after `.strip()` in `_handle_prompt`) to immediately call `on_state_change("idle")` and `on_complete("")` and `return`.

### [High] Challenge 2 — Tier 4B `agy` CLI ignores `detect_execution_mode(prompt) == "cli"` (`T1-F08-06`)
- **Assumption challenged**: CLI-vs-mouse mode directives added in the Antigravity SDK branch (`agent_engine.py:885-889`) apply to all Antigravity backends.
- **Attack scenario**: When `HAS_ANTIGRAVITY_SDK` is `False` (the active runtime on this machine), run `"check memory via command line"` with `live_direct=True`. `_build_agy_prompt` calls `_build_context_brief(live_direct=True)` without checking `detect_execution_mode(prompt) == "cli"`, so `[LIVE MODE EXECUTION DIRECTIVE]` is absent from the prompt sent to `agy` (`T1-F08-06` failed).
- **Blast radius**: Spoken commands explicitly requesting command-line execution via `agy` CLI lack the CLI-only directive in both `live_direct=True` and `live_direct=False`.
- **Mitigation**: Append `[LIVE MODE EXECUTION DIRECTIVE]` in `_build_agy_prompt` (or `_build_context_brief`) whenever `self._is_live_mode_active()` and `detect_execution_mode(prompt_hint) == "cli"`.

### [Medium] Challenge 3 — Turn-1 directive tag mismatch `[LIVE MODE DIRECT EXECUTION]` vs `[LIVE MODE FAST EXECUTION]` (`T1-F08-04`)
- **Assumption challenged**: Turn-1 lean brief directive label matches the existing Live Mode directive contract.
- **Attack scenario**: `T1-F08-04` checks `"[LIVE MODE FAST EXECUTION]" in sent_prompt` (which `live_direct=False` emits at `agent_engine.py:420`), whereas `_build_context_brief(live_direct=True)` at `agent_engine.py:344` emits `[LIVE MODE DIRECT EXECUTION]:`.
- **Blast radius**: Breaks `T1-F08-04` and diverges between `live_direct=True` and `live_direct=False` prompt tags.
- **Mitigation**: Change `[LIVE MODE DIRECT EXECUTION]:` at `tchiko/agent_engine.py:344` to `[LIVE MODE FAST EXECUTION]:` (or include both if desired).

### [Medium] Challenge 4 — `live_config.py` `T1-F08-03` mismatch & filename false positives (`summary.py`, `recap.md`)
- **Assumption challenged**: Word-boundary regexes `\bsummary\b` / `\brecap\b` only match brief requests, and `wants_live_brief_or_followup` covers all phrases tested by `T1-F08-03`.
- **Attack scenario**:
  1. `T1-F08-03` asserts `wants_live_brief_or_followup("let's chat") is True`; `live_config.py` puts `"let's chat"` in `_LIVE_EXPLICIT_CASUAL_RE`, so `wants_live_brief_or_followup` returns `False`.
  2. `"run summary.py"` and `"check recap.md"` match `\bsummary\b` and `\brecap\b` because `.` is a word boundary, falsely returning `should_use_direct_live_fast_path == False`.
- **Blast radius**: Action commands referencing files named `summary.*` or `recap.*` unnecessarily fall off the direct fast path, and `T1-F08-03` fails.
- **Mitigation**: Exclude `.ext` suffixes (`(?!\.[a-z0-9]{1,5}\b)`) on bare nouns like `summary`/`recap` in `_LIVE_BRIEF_OR_FOLLOWUP_RE`, and resolve the `T1-F08-03` `"let's chat"` contract between `live_config.py` and `tests/e2e_live/test_tier1_features.py:1027-1028`.

---

## Stress Test Results

- `WarmAgySession` 25x `prewarm_async` + immediate `try_run_turn` → 0 `"busy"`, 1 spawn each → **PASS**
- `WarmAgySession` `prewarm_async` + `reset()` mid-init (both `popen_factory` and `line_q.get`) → kills proc, sets `_warm_done_event`, recovers → **PASS**
- `WarmAgySession` real `agy` 1.6.4 `prewarm_async` + immediate `try_run_turn` → `('done', '', 1)` in `4201.5ms` → **PASS**
- `WarmAgySession` real `agy` 1.6.4 `prewarm_async` + 20ms `reset()` → `warming=False, alive=False` in `424.5ms` → **PASS**
- `WarmAgySession` failed prewarm (`RuntimeError`, `exit 1`, `poll()` exception) → `_warm_done_event` set, `_init_lock` released → **PASS**
- `WarmAgySession` concurrent `try_run_turn` during active turn → returns `("busy", "warm session busy", 0)` → **PASS**
- `TchikoAgentEngine` `live_direct=True` + supervised RBAC → `skip_permissions=False`, mutating fallback blocked → **PASS**
- `TchikoAgentEngine` `live_direct=False` → `casual_chat`, `ConversationAnalyzer`, `PendingTask`, `cancel_pending` preserved → **PASS**
- `TchikoAgentEngine` `"   "` with `live_direct=True` → expected 0 `agy` calls → actually 1 `agy` call (`T2-F08-01`) → **FAIL**
- `TchikoAgentEngine` `"check memory via command line"` (`agy` CLI) → expected `[LIVE MODE EXECUTION DIRECTIVE]` → missing (`T1-F08-06`) → **FAIL**
- `TchikoAgentEngine` Turn-1 `live_direct=True` prompt → expected `[LIVE MODE FAST EXECUTION]` → got `[LIVE MODE DIRECT EXECUTION]` (`T1-F08-04`) → **FAIL**
- `live_config.wants_live_brief_or_followup("let's chat")` → expected `True` (`T1-F08-03`) → got `False` → **FAIL**
- `live_config` `"run summary.py"` / `"check recap.md"` → expected fast path `True` → got `False` → **FAIL**
- `ConfigManager._sync_antigravity_yaml()` concurrent isolation + `CONFIG_PATH` & `ANTIGRAVITY_YAML_PATH` patches → repo `antigravity.yaml` SHA-256 unchanged → **PASS**

## Unchallenged Areas

- `WarmSdkAgent` with the live `google.antigravity` Python SDK (`google-antigravity` is not installed in `.venv`).

---

## 3. Caveats

- All adversarial scripts were executed externally via `/tmp/challenge_m2.py` and `python -c`; **zero repository files were modified** (`antigravity.yaml` remains untouched at SHA-256 `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).
- For `T1-F08-03` (`"let's chat"`), `PROJECT.md` line 72-74 separates `wants_live_brief_or_followup` (brief/follow-up/explanation) from casual chat (`should_use_direct_live_fast_path` returns `False` for `"let's chat"` via `is_live_casual_talk`), whereas the E2E test `T1-F08-03` explicitly asserts `wants_live_brief_or_followup("let's chat") is True`. Either `live_config.py` or E2E `T1-F08-03` needs alignment before M5.

## 4. Conclusion

**VERDICT: REQUEST_CHANGES**

While `WarmAgySession` concurrency/race handling, `ConfigManager._sync_antigravity_yaml()` isolation, RBAC enforcement, and `live_direct=False` chat preservation are verified solid, M2 currently fails **4/12 F08 E2E tests** (`T1-F08-03`, `T1-F08-04`, `T1-F08-06`, `T2-F08-01`) due to real bugs in `tchiko/agent_engine.py` (empty prompt dispatched to `agy`, missing `[LIVE MODE EXECUTION DIRECTIVE]` on `agy` CLI, and `[LIVE MODE DIRECT EXECUTION]` vs `[LIVE MODE FAST EXECUTION]` tag mismatch) plus filename false positives (`summary.py`, `recap.md`) and the `T1-F08-03` contract mismatch in `tchiko/live_config.py`.

## 5. Verification Method

Run from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:

```bash
# 1. Confirm F08 E2E failures
.venv/bin/pytest -v tests/e2e_live/test_tier1_features.py -k f08
.venv/bin/pytest -v tests/e2e_live/test_tier2_boundaries.py -k f08

# 2. Run adversarial harness
.venv/bin/python /tmp/challenge_m2.py

# 3. Verify repo antigravity.yaml integrity
sha256sum antigravity.yaml
# Expected: 57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2
```

**Invalidation conditions**: All 4 F08 E2E tests (`T1-F08-03`, `T1-F08-04`, `T1-F08-06`, `T2-F08-01`) pass, `"run summary.py"` / `"check recap.md"` return `should_use_direct_live_fast_path == True`, and `WarmAgySession` / `ConfigManager` / `antigravity.yaml` checks continue to pass.
