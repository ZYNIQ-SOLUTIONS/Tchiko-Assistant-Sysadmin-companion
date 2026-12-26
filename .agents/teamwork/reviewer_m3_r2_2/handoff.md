# Handoff Report — `reviewer_m3_r2_2` (Hard Handoff: Overall M3 Integration Review & Adversarial Audit)

## Review Summary

**Verdict**: **REQUEST_CHANGES**

All Desktop M3 changes (`main.py`, `tchiko/live_mode.py`, `tchiko/live_upgrade.py`, `tchiko/assistant_window.py`, `tchiko/desktop_agent.py`, `tchiko/virtual_cursor.py`) and all executed build, lint, unit, regression, and E2E suites pass cleanly (`py_compile`, `ruff check`, `185` M3/RC unit tests, `92` M1/M2 regression tests, `208/208` F01–F15 E2E tests, and intact `antigravity.yaml` SHA-256 `57f14a94...`), with **zero integrity violations**.

However, adversarial parity testing of `tchiko/remote/service.py` uncovered **1 Major safety-guardrail parity gap** analogous to the `main.py` `_confirmed_destructive` leak fixed in `worker_m3_r2`: `RemoteControlService._process_live_voice_utterance` (`tchiko/remote/service.py:1497-1520`) eagerly calls `da.confirm_destructive()` before `guard_action(..., kill=kill_switch)` and without scoping/cleanup when `desktop_agent.run_goal()` is never executed. We empirically reproduced this allowing a subsequent unconfirmed destructive `desktop_agent.run_goal("delete /tmp/other_secret_file")` to bypass `VerbalConfirmGate` (`exit_code=0` instead of `409`).

---

## 1. Observation

### 1.1 Independent Verification Command Results (Exact, Executed by `reviewer_m3_r2_2`)

1. **`py_compile`, `ruff check`, `--validate-config`, and `antigravity.yaml` SHA-256**:
   ```bash
   .venv/bin/python -m py_compile main.py tchiko/live_mode.py tchiko/live_upgrade.py tchiko/assistant_window.py tchiko/desktop_agent.py tchiko/virtual_cursor.py tchiko/remote/service.py && echo "PY_COMPILE_OK" && ruff check main.py tchiko/live_mode.py tchiko/live_upgrade.py tchiko/assistant_window.py tchiko/desktop_agent.py tchiko/virtual_cursor.py tchiko/remote/service.py tests/test_remote_live_fast_path.py && echo "RUFF_OK" && .venv/bin/python main.py --validate-config && sha256sum antigravity.yaml
   ```
   Output (exit code `0`):
   ```
   PY_COMPILE_OK
   All checks passed!
   RUFF_OK
   ✅ Configuration valid (/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/config/settings.json, version=2.0.0)
   57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml
   ```

2. **M3 & Remote Control Unit/Integration Suites (12 files)**:
   ```bash
   .venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_mode_speed.py tests/test_desktop_agent.py tests/test_gtk_responsiveness.py tests/test_remote_live_fast_path.py tests/test_noca_live.py tests/test_remote_e2e.py tests/test_remote_crypto.py tests/test_remote_experiences.py tests/test_security_and_enhancements.py -v --tb=short
   ```
   Output (exit code `0`):
   ```
   =================== 185 passed, 6 subtests passed in 10.36s ====================
   ```

3. **M1/M2 Regression Suites (4 files)**:
   ```bash
   .venv/bin/python -m pytest tests/test_antigravity_fast_execution.py tests/test_live_config.py tests/test_conversation.py tests/test_voice_engine.py -v --tb=short
   ```
   Output (exit code `0`):
   ```
   ============================= 92 passed in 10.29s ==============================
   ```

4. **Full E2E F01–F15 Suite (all 208 tests excluding only M4)**:
   ```bash
   .venv/bin/python -m pytest tests/e2e_live/ -k "not (f16 or t3_19 or t4_10)" -v --tb=short
   ```
   Output (exit code `0`):
   ```
   =============== 208 passed, 14 deselected, 2 warnings in 40.70s ================
   ```

5. **Empirical Reproduction of RC `_confirmed_destructive` Safety Leak**:
   Executed against `RemoteControlService._process_live_voice_utterance` + real `DesktopVisionAgent` (`tchiko/remote/service.py:1497-1520` & `tchiko/desktop_agent.py:1669-1671, 2113-2134`):
   - **Case 1** (confirming `"delete /tmp/foo.log"` via RC Live Voice, executed by `process_prompt_async` without invoking `da.run_goal`, followed by unconfirmed `da.run_goal("delete /tmp/other_secret_file")`):
     ```
     Case 1 (non-desktop destructive confirmed) da._confirmed_destructive: True
     Subsequent unconfirmed da.run_goal exit_code: 0 title: Live Desktop Control (mock · 4239ms)
     ```
   - **Case 2** (`KillSwitch.trip("hotkey")` active when RC Live Voice receives `"yes"`):
     ```
     Case 2 (kill_switch abort after confirm) da._confirmed_destructive: True
     ```

### 1.2 Code & Interface Contract Inspection Observations

1. **M1 ↔ M3 Contracts**:
   - `tchiko/voice_engine.py:1153-1161`: `set_direct_execute_mode` and config-backed `_is_direct_execute_mode()` honor `live_mode.direct_execute` (default `True`).
   - `main.py:756, 823` and `tchiko/remote/service.py:1441, 1533` invoke `detect_instant_voice_control` and `matched_live_desktop_command` before any classifier or Antigravity call.
2. **M2 ↔ M3 Contracts**:
   - `main.py:852` and `tchiko/remote/service.py:1543` call `should_use_direct_live_fast_path(self.config.data, transcript)` (and check `wants_live_brief_or_followup`, `is_live_casual_talk`, `direct_execute_enabled`, `noca_experiment_enabled()` / `command_path == "noca"`).
   - `main.py:1050, 1061` and `tchiko/assistant_window.py:1348` and `tchiko/remote/service.py:2227-2246` pass `live_direct` to `TchikoAgentEngine.process_prompt_async(..., *, live_direct: bool = False)`.
   - `tchiko/live_mode.py:322` overlaps `self._trigger_warm_agent()` before `upgrade.start()` and `voice_engine.start_live()`; `tchiko/remote/service.py:1403-1408` triggers `warm_antigravity_session()` during RC utterance handling.
3. **Desktop (`main.py`, `assistant_window.py`, `desktop_agent.py`, `virtual_cursor.py`, `live_mode.py`)**:
   - `_StandbyWorker` / `_StandbyDispatchPool` (`main.py:181-264`): `done.set()` precedes `_return_worker`, `event.clear()` occurs only upon waking in `_run`, and `shutdown()` sets `_closed = True` under `self._lock` before waking idle workers.
   - `main.py:791-805, 833, 1168, 1250-1251, 1276-1277`: Desktop `confirm_destructive()` is scoped strictly inside `_run_matched_live_desktop` after re-checking `_live_turn_is_current` and `_cancel_seq_is_current`, with `finally:` cleanup.
   - `main.py:1013-1022, 1322-1330`: `_pending_brief_prompts` preserves active brief speech flags across unrelated silent or non-voice completions.
   - `tchiko/assistant_window.py:582-616, 1192-1207, 1308-1350`: `_tick_avatars` guards `get_visible()`, `get_mapped()`, and `_destroyed`, throttling `sleepy` to `33_000 µs`; `submit_live_prompt_off_gtk` orders `_task_seq` and `GLib.idle_add(self._attach_live_task_ui, ...)` under `_task_seq_lock`; `_on_live_monitor_destroy` clears timer IDs, `_active_tasks`, and subscriptions.
   - `tchiko/desktop_agent.py:131-226, 745-858, 1063-1099`: TTL-cached screen/desktop sizes using `Gdk.Display` monitor geometry (no deprecated `Gdk.Screen.get_width`), `GLib.MainContext.default().acquire()` short-circuit in `_read_gdk_pointer_xy_on_main`, `_uinput` fast pointer restore skipping `xdotool`, `hop = 0.0` when `preserve_system_pointer` is `True`, and `should_use_virtual_red_cursor` enforcement in `live_mode.py` and `desktop_agent.py`.
   - `tchiko/virtual_cursor.py:66-70, 266-296, 330-469`: `_destroyed` guards prevent late background events from recreating `_win` or `GLib` timers; `destroy()` runs `_do_destroy()` synchronously on `threading.main_thread()`.
   - Non-Live chat (`main.py:510-512`, `assistant_window.py:1394-1429`, `tchiko/remote/service.py:2102-2106`): keeps `live_direct=False`.
4. **Remote Control (`tchiko/remote/service.py:1497-1520`)**:
   - Line `1502` calls `da.confirm_destructive()` immediately inside `if resolved == "confirm":`, **prior to** line `1506` (`guard_action(text, confirmed=confirmed_destructive, kill=kill_switch)`), **prior to** `offer_noca` (`lines 1591-1663`), **prior to** `_wait_for_live_busy_slot` / `my_epoch != self._live_tts_epoch` / `client.ws.closed` / `self._busy` (`lines 1666-1680`), and even when `_handle_remote_prompt` (`line 1686`) executes via Antigravity CLI without ever calling `da.run_goal()`.

---

## 2. Logic Chain

1. From Observations 1.1.1–1.1.4 and 1.2.1–1.2.3, Desktop M3 (`main.py`, `tchiko/live_mode.py`, `tchiko/live_upgrade.py`, `tchiko/assistant_window.py`, `tchiko/desktop_agent.py`, `tchiko/virtual_cursor.py`) satisfies all M1/M2 interface contracts, non-Live chat preservation, `<5ms` p95 fast-path dispatch, GTK lifecycle safety, `VirtualRedCursor` enforcement, and `antigravity.yaml` integrity.
2. From Observation 1.2.4 and `tchiko/desktop_agent.py:1669-1671, 2113-2134`, `DesktopVisionAgent._confirmed_destructive` is a persistent boolean attribute on the shared `self.engine.desktop_agent` singleton that is only cleared inside `DesktopVisionAgent.run_goal()`.
3. From Observation 1.1.5 and `tchiko/remote/service.py:1497-1520`, calling `da.confirm_destructive()` inside `if resolved == "confirm":` leaves `da._confirmed_destructive = True` whenever (a) `KillSwitch` trips and `guard_action` returns `"abort"`, (b) a confirmed destructive RC command (e.g., `"delete /tmp/foo.log"`) runs via Antigravity CLI or NOCA rather than `desktop_agent.run_goal`, or (c) the RC utterance exits early due to busy slot, stale epoch, or closed WebSocket.
4. From Step 2 and Step 3, any subsequent unconfirmed destructive `desktop_agent.run_goal(...)` call (whether from Desktop Live Mode, `EarlyStartController`, `agent_engine.py`, or RC) reads `self._confirmed_destructive == True` and bypasses `VerbalConfirmGate` (`exit_code=0` instead of `409`), violating Requirement R4 (Desktop ↔ RC safety guardrail parity).

---

## 3. Findings & Adversarial Challenge

**Overall Risk Assessment**: **HIGH** (1 Major safety parity flaw in `tchiko/remote/service.py`; Desktop M3 is **LOW** risk).

### [Major] `da._confirmed_destructive` leaks in `tchiko/remote/service.py` and bypasses `VerbalConfirmGate` on subsequent desktop actions
- **What**: `RemoteControlService._process_live_voice_utterance` calls `da.confirm_destructive()` unconditionally on `resolved == "confirm"` before `guard_action(..., kill=kill_switch)` and without scoping to actual `desktop_agent.run_goal` execution or clearing on abort/non-desktop completion.
- **Where**: `tchiko/remote/service.py:1497-1520` (and `_handle_remote_prompt` completion path `lines 2172-2247`).
- **Why**: Empirically verified (Observation 1.1.5) that both (1) a confirmed non-desktop destructive RC command (`"delete /tmp/foo.log"`) and (2) a `KillSwitch`-aborted confirmation leave `da._confirmed_destructive == True`, causing the next unrelated, unconfirmed `da.run_goal("delete /tmp/other_secret_file")` to execute (`exit_code=0`) instead of requiring verbal confirmation (`exit_code=409`).
- **Suggestion**:
  1. Remove `da.confirm_destructive()` from `if resolved == "confirm":` (`tchiko/remote/service.py:1500-1502`).
  2. Only after `guard_action(...) == "allow"`, NOCA check, busy/epoch/WS checks pass, and right before `self._handle_remote_prompt(...)` (when `confirmed_destructive` is `True` and the prompt can invoke `desktop_agent.run_goal` — e.g., `matched_live_desktop_command(text)` or `detect_execution_mode(text) == "mouse"` or scoped to the `_handle_remote_prompt` lifetime), call `da.confirm_destructive()`, AND always clear `da._confirmed_destructive = False` if not consumed (e.g., in `on_complete` / error handler when `self.engine.process_prompt_async` finishes or raises, and if `_handle_remote_prompt` returns early on `_busy`).
  3. Add regression tests in `tests/test_remote_live_fast_path.py` covering (a) `KillSwitch` abort after `"yes"` confirmation does not set `da._confirmed_destructive = True`, and (b) confirmed non-desktop destructive RC command does not leave `da._confirmed_destructive == True` for a subsequent unconfirmed `da.run_goal(...)`.

### Verified Claims & Stress-Tested Areas
- `py_compile`, `ruff check`, `--validate-config`, and `antigravity.yaml` SHA-256 (`57f14a94...`) → **PASS** (Observation 1.1.1).
- M3/RC unit & integration suites (`185 passed, 6 subtests`) + M1/M2 regression suites (`92 passed`) → **PASS** (Observations 1.1.2, 1.1.3).
- Full E2E F01–F15 suite (`208 passed`) including `test_t1_f11_02_dispatch_latency_under_5ms_p95` and `test_t2_f12_03` → **PASS** (Observation 1.1.4).
- `_StandbyDispatchPool` concurrency, `submit_live_prompt_off_gtk` FIFO ordering & post-destroy GTK safety, `VirtualRedCursor` timer/destroy resurrection guards, `main.py` `_confirmed_destructive` scoping, and `test_t2_f12_03` non-weakened assertion alignment → **PASS** (Observations 1.2.1–1.2.3).
- Integrity check (no hardcoded outputs, no facade implementations, no weakened assertions, `antigravity.yaml` untouched) → **PASS**.

---

## 4. Caveats

- Pre-existing host-environment failure in `tests/test_remote_tunnel.py::test_named_tunnel_without_token_reports_error` (documented in `worker_m3_remote/handoff.md` and `reviewer_m3_2/handoff.md`: reads host `config/environment.sqlite` token) was not re-run in this pass as `tchiko/remote/tunnel.py` is outside M3 scope.
- Real hardware Wayland/PipeWire audio & portal capture was exercised via the existing mocked/Xvfb GTK + E2E harness (no physical microphone/display hardware interaction in headless CI).

---

## 5. Conclusion

**Verdict: REQUEST_CHANGES.** Desktop M3 integration is ready, but M3 Overall Integration cannot be approved until the confirmed `_confirmed_destructive` safety leak in `tchiko/remote/service.py:1497-1520` is fixed and covered by regression tests in `tests/test_remote_live_fast_path.py`.

---

## 6. Verification Method

Run from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. `.venv/bin/python -m py_compile main.py tchiko/live_mode.py tchiko/live_upgrade.py tchiko/assistant_window.py tchiko/desktop_agent.py tchiko/virtual_cursor.py tchiko/remote/service.py tests/test_remote_live_fast_path.py`
2. `ruff check main.py tchiko/live_mode.py tchiko/live_upgrade.py tchiko/assistant_window.py tchiko/desktop_agent.py tchiko/virtual_cursor.py tchiko/remote/service.py tests/test_remote_live_fast_path.py`
3. `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_mode_speed.py tests/test_desktop_agent.py tests/test_gtk_responsiveness.py tests/test_remote_live_fast_path.py tests/test_noca_live.py tests/test_remote_e2e.py tests/test_remote_crypto.py tests/test_remote_experiences.py tests/test_security_and_enhancements.py -v --tb=short`
4. `.venv/bin/python -m pytest tests/test_antigravity_fast_execution.py tests/test_live_config.py tests/test_conversation.py tests/test_voice_engine.py -v --tb=short`
5. `.venv/bin/python -m pytest tests/e2e_live/ -k "not (f16 or t3_19 or t4_10)" -v --tb=short`
6. `.venv/bin/python main.py --validate-config && sha256sum antigravity.yaml` (must equal `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).
7. Re-run the empirical RC `_confirmed_destructive` leak check (with `KillSwitch` tripped and with a non-desktop destructive RC command followed by `da.run_goal(...)`) and verify `da._confirmed_destructive is False` and subsequent unconfirmed `da.run_goal(...)` returns `exit_code == 409`.

**Invalidation conditions**: Any failure in steps 1–7 or any change to `antigravity.yaml` SHA-256.
