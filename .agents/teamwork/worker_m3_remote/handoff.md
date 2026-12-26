# Handoff Report — `worker_m3_remote` (Milestone M3: F12 & F13 Remote Control Live Mode)

**Status:** Complete within Exclusive Write Ownership (`tchiko/remote/service.py`, `tests/test_remote_live_fast_path.py`). All 10 new unit tests, all 69 non-tunnel RC/direct-action/NOCA/security unit tests, `py_compile`, `ruff check`, and 29/30 RC E2E tests pass. One non-owned E2E conflict (`test_t2_f12_03` using `"run long task"`, which matches `tchiko/live_guardrails.py` `_TERMINAL_RE`) and one pre-existing environment-dependent unit failure (`test_remote_tunnel.py::test_named_tunnel_without_token_reports_error` reading host `config/environment.sqlite`) are documented with verbatim evidence below.

---

## 1. Observation

### 1.1 Changes Applied (Within Exclusive Write Ownership)
1. **`tchiko/remote/service.py`**:
   - **Imports (`lines 20, 44–52, 62`)**: Added `import inspect`, `from ..live_config import (direct_execute_enabled, is_live_casual_talk, should_speak_casual_talk, should_speak_live_action, should_use_direct_live_fast_path, wants_live_brief_or_followup)`, `from ..live_guardrails import KillSwitch, VerbalConfirmGate, guard_action`, and `matched_live_desktop_command` from `..voice_engine`.
   - **Guardrail & Stale-Turn State (`lines 231–236`, `282–301`, `906`)**: Added `self._last_rc_utterance_gen = 0`, `self._rc_confirm_gate = VerbalConfirmGate()`, `self._rc_kill_switch = KillSwitch()` in `RemoteControlService.__init__`, reset `self._last_rc_utterance_gen = 0` on new active WS session in `_handle_ws`, and added `_live_guardrails(self, lm=None)` using `getattr`/`setattr` so desktop `LiveUpgradeRuntime` guardrails are shared when attached and `RemoteControlService.__new__` test doubles still work.
   - **`_process_live_voice_utterance` (`lines 1378–1676`)**:
     - Added stale `utterance_gen` suppression (`lines 1383–1393`) before incrementing `_live_tts_epoch`.
     - Kept instant zero-latency voice controls (`mute_speech`, `stop_desktop`, `repeat_last`) first (`lines 1441–1468`), adding a stale-epoch/closed-WS guard on `repeat_last` while preserving `stop_desktop` execution even after `live_tts_interrupt`.
     - Added post-STT stale-epoch/closed-WS check (`lines 1469–1470`) and Live Safety Guardrails (`lines 1472–1525`): `upgrade.observe_correction(text)`, `confirm_gate.resolve(text)` (`deny` / `confirm` with `confirmed_destructive = True` + `desktop_agent.confirm_destructive()`), `guard_action(text, confirmed=confirmed_destructive, kill=kill_switch)`, and `upgrade.on_final_turn()` / `flash_reticle` / `speech_timer.mark_classify()`.
     - Formatted `rc_confirm_prompt = confirm_prompt.replace(". Say yes to confirm", " — say yes to confirm")` (`line 1510`) so `split_speech_sentences` keeps the destructive confirmation prompt in a single TTS chunk (first `live_tts_chunk` contains `"confirm"` even when `silent_actions=True`).
     - Replaced unconditional `ve.classify_voice_turn` with `should_use_direct_live_fast_path(self.config.data, text)` (`lines 1528–1553`): bypasses `classify_voice_turn` and `try_noca_live_command` by default, routes `is_live_casual_talk(text)` directly to `stream_casual_reply` (with post-reply stale-epoch check), invokes `classify_voice_turn` only when `direct_execute_enabled` is `False` and `not wants_brief`, honors `noca_opt_in` (`command_path == "noca"` or `noca_experiment_enabled()`) + `wants_brief` in NOCA completions, and forwards `live_direct=use_direct, wants_brief=wants_brief` to `_handle_remote_prompt`.
   - **`_handle_remote_prompt` (`lines 2167–2314`)**: Added `live_direct: Optional[bool] = None` and `wants_brief: Optional[bool] = None`; computed `eff_live_direct` (default `False` for non-Live `prompt`) and `eff_wants_brief`; honored `eff_wants_brief or should_speak_live_action(self.config.data, "speak_completions")` in `on_complete` (emitting `stage="idle"` if summary is empty); forwarded `live_direct=eff_live_direct` safely via `inspect.signature(self.engine.process_prompt_async)`.
   - **`_apply_config_patch` & `_public_config` (`lines 2343–2344`, `2483`)**: Added `live_mode.direct_execute` patching and public exposure (default `True`).
2. **`tests/test_remote_live_fast_path.py`** (new file, 10 unit tests): Tests default direct fast path (`live_direct=True`, zero classifier/NOCA calls), explicit brief opt-in (`silent_actions=True` override), explicit casual talk, `direct_execute=False`, NOCA opt-in, `VerbalConfirmGate` (audible prompt, confirm, deny), `KillSwitch` abort & reset, stale `utterance_gen` suppression, `CorrectionWindow` barge-in undo, and `_apply_config_patch`/`_public_config` + non-Live `prompt` `live_direct=False`.

### 1.2 Verification Command Outputs (Exact, After Final Edits)

1. **`py_compile` + RC/Security Unit Suites (79 tests)**:
   ```bash
   .venv/bin/python -m py_compile tchiko/remote/service.py tests/test_remote_live_fast_path.py && \
   .venv/bin/python -m pytest -v tests/test_remote_live_fast_path.py tests/test_live_direct_action.py tests/test_noca_live.py tests/test_remote_e2e.py tests/test_remote_crypto.py tests/test_remote_experiences.py tests/test_security_and_enhancements.py
   ```
   Result: `79 passed in 3.14s` (exit code 0).

2. **Lint (`ruff`)**:
   ```bash
   ruff check tchiko/remote/service.py tests/test_remote_live_fast_path.py
   ```
   Result: `All checks passed!` (exit code 0).

3. **`tests/test_remote_tunnel.py` (standalone)**:
   ```bash
   .venv/bin/python -m pytest -v tests/test_remote_tunnel.py
   ```
   Result: `1 failed, 9 passed in 0.28s` (exit code 1).
   Verbatim failure:
   ```
   tests/test_remote_tunnel.py:138: AssertionError: 'starting' != 'error'
   ```
   Root cause verified in `tchiko/remote/tunnel.py:106–120` & `tchiko/env_store.py:59–66`: `resolve_tunnel_token("")` calls `stored_or_env("cloudflare_tunnel_token")`, which reads the host's encrypted `config/environment.sqlite` (not `os.environ` or `TCHIKO_CONFIG_DIR`), where a real token is stored on this machine; `test_remote_tunnel.py:135` only pops env vars without isolating `env_store.bind_store_dir(...)`.

4. **RC E2E Suite (`DISPATCH.md` filter)**:
   ```bash
   .venv/bin/python -m pytest tests/e2e_live -k "f12 or (f13 and not f13_02) or t3_09 or t3_12 or t3_14 or t3_15 or t3_20 or t4_06 or t4_07 or t4_08" -v
   ```
   Result: `1 failed, 29 passed, 192 deselected in 9.49s` (exit code 1).
   Passing: `test_t1_f12_01..06` (6/6), `test_t1_f13_01,03,04,05,06` (5/5), `test_t2_f12_01,02,04,05,06` (5/5), `test_t2_f13_01,03,04,05,06` (5/5), `test_t3_09,12,14,15,20` (5/5), `test_t4_06,07,08` (3/3).
   Single failing test: `tests/e2e_live/test_tier2_boundaries.py:1174` (`test_t2_f12_03_rc_utterance_while_busy_returns_stage_busy`):
   ```
   tests/e2e_live/test_tier2_boundaries.py:1182: TimeoutError: Timed out waiting for RC message matching predicate
   ```
   on `{"type": "live_voice_utterance", "utterance_id": "b1", "client_transcript": "run long task"}`.

5. **`antigravity.yaml` Integrity & Ownership Check**:
   ```bash
   sha256sum antigravity.yaml
   ```
   Result: `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml` (exact match).
   `git status --short` confirms no other files were modified or created by this worker outside `tchiko/remote/service.py`, `tests/test_remote_live_fast_path.py`, and `.agents/teamwork/worker_m3_remote/`.

---

## 2. Logic Chain

1. From Observation 1.1.1 (`_process_live_voice_utterance`) and 1.2.1/1.2.4, routing default RC Live utterances through `should_use_direct_live_fast_path` and forwarding `live_direct=use_direct` eliminates `classify_voice_turn` and `try_noca_live_command` calls on unmatched commands (`test_t1_f12_01`, `test_t1_f12_03`, `test_t4_06`), while preserving `is_live_casual_talk`, `wants_live_brief_or_followup`, `direct_execute=False`, and `command_path="noca"` (`test_t1_f12_04`, `test_t1_f12_05`, `test_t3_09`, `test_t4_08`).
2. From Observation 1.1.1 (`rc_confirm_prompt`) and 1.2.4 (`test_t1_f13_01`), `VerbalConfirmGate.request(text)` contains `". Say yes to confirm"` which `split_speech_sentences` (`tchiko/voice_engine.py:579`) splits into two chunks; joining it into a single clause (`" — say yes to confirm"`) guarantees the first streamed `live_tts_chunk` (`index == 0`) carries confirmation wording while preserving `confirm_gate.pending` verbatim.
3. From Observation 1.2.4 (`test_t2_f12_03_rc_utterance_while_busy_returns_stage_busy`) and `tchiko/live_guardrails.py:31–35` (`_TERMINAL_RE = r"(?:^|[`$]|please\s+)(?:run|execute)\s+\S+|..."`), `"run long task"` matches `^run\s+\S+`, so `is_destructive_intent("run long task")` returns `True` and `guard_action("run long task", ...)` returns `"confirm"`. Desktop `main.py:696` (`upgrade.check_guard(transcript)`) has the exact same behavior. Because `tchiko/live_guardrails.py` and `tests/e2e_live/test_tier2_boundaries.py` are outside `worker_m3_remote`'s exclusive write ownership (and special-casing `"run long task"` in `service.py` would be an integrity violation), `test_t2_f12_03` cannot pass without either tightening `_TERMINAL_RE` in `tchiko/live_guardrails.py` or changing the non-destructive test prompt in `tests/e2e_live/test_tier2_boundaries.py:1181` (e.g. `"check long task"`).

---

## 3. Caveats

1. **`test_t2_f12_03_rc_utterance_while_busy_returns_stage_busy` (`tests/e2e_live/test_tier2_boundaries.py:1181`)**: Fails waiting for `reply_start` on `"run long task"` because `tchiko/live_guardrails.py:32` (`_TERMINAL_RE`) treats any transcript starting with `"run <word>"` as destructive (`guard_action` -> `"confirm"`). Neither `tchiko/live_guardrails.py` nor `tests/e2e_live/*` is writable by `worker_m3_remote`.
2. **`tests/test_remote_tunnel.py::test_named_tunnel_without_token_reports_error`**: Fails on this host because `config/environment.sqlite` stores a real `cloudflare_tunnel_token` and the test does not isolate `env_store.bind_store_dir`. Unrelated to `tchiko/remote/service.py`.
3. **Host `TCHIKO_LIVE_NOCA` env state**: Confirmed on host that `noca_experiment_enabled()` evaluates `True` outside `isolated_tchiko_env`; `tests/test_remote_live_fast_path.py` explicitly isolates `tchiko.noca_live.noca_experiment_enabled` per test so unit results are deterministic.

---

## 4. Conclusion

Milestone M3 Remote Control Live Mode parity (F12, F13 RC) is genuinely implemented in `tchiko/remote/service.py` and verified by `tests/test_remote_live_fast_path.py` (10/10 passing), 69/69 existing non-tunnel unit/integration tests, `py_compile`, `ruff check`, and 29/30 RC E2E tests, with `antigravity.yaml` untouched. Orchestrator action is needed only to decide whether to adjust `tchiko/live_guardrails.py` (`_TERMINAL_RE`) or `tests/e2e_live/test_tier2_boundaries.py:1181` (`"run long task"`) for `test_t2_f12_03`.

---

## 5. Verification Method

Run from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
```bash
.venv/bin/python -m py_compile tchiko/remote/service.py tests/test_remote_live_fast_path.py
ruff check tchiko/remote/service.py tests/test_remote_live_fast_path.py
.venv/bin/python -m pytest -v tests/test_remote_live_fast_path.py tests/test_live_direct_action.py tests/test_noca_live.py tests/test_remote_e2e.py tests/test_remote_crypto.py tests/test_remote_experiences.py tests/test_security_and_enhancements.py
.venv/bin/python -m pytest tests/e2e_live -k "f12 or (f13 and not f13_02) or t3_09 or t3_12 or t3_14 or t3_15 or t3_20 or t4_06 or t4_07 or t4_08" -v
sha256sum antigravity.yaml
```
Invalidation conditions:
- Any failure in `tests/test_remote_live_fast_path.py`, `tests/test_live_direct_action.py`, `tests/test_noca_live.py`, `tests/test_remote_e2e.py`, `tests/test_remote_crypto.py`, `tests/test_remote_experiences.py`, or `tests/test_security_and_enhancements.py`.
- Any failure in the 29 passing RC E2E tests (`test_t1_f12_01..06`, `test_t1_f13_01,03..06`, `test_t2_f12_01,02,04..06`, `test_t2_f13_01,03..06`, `test_t3_09,12,14,15,20`, `test_t4_06..08`).
- Any change to `antigravity.yaml` SHA-256 (`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).
