# Handoff Report — `reviewer_m3_1` (Hard Handoff)

## Review Summary

**Verdict**: `REQUEST_CHANGES`
**Overall adversarial risk assessment**: `MEDIUM` (functional correctness, safety guardrails, cursor/GTK optimizations, and integrity are solid; one Major latency-stability issue on the `<5ms` p95 fast-path dispatch gate requires tightening before M5 sequential E2E gating).

---

## 1. Observation

### Code & Diff Inspection
1. **`main.py`**:
   - Lines `26-33`: Imports `is_live_casual_talk`, `should_speak_casual_talk`, `should_speak_live_action`, `should_use_direct_live_fast_path`, `silent_actions_enabled`, `wants_live_brief_or_followup` from `tchiko.live_config`.
   - Line `276`: Initializes `self._live_brief_requested = False`.
   - Lines `658-717`: Guardrail ordering in `_route_voice_transcript`:
     - Uses `getattr(self, "assistant_win", None) is not None` (line `658`).
     - `detect_instant_voice_control` (`mute_speech`, `stop_desktop`, `repeat_last`) runs synchronously at lines `662-677`.
     - `upgrade.observe_correction(transcript)` cancels desktop control and speaks undo acknowledgement (lines `682-687`).
     - `upgrade.confirm.resolve(transcript)` handles `"deny"` (`"Cancelled."`) and `"confirm"` (`take_confirmed()`, sets `confirmed_destructive = True`, lines `688-696`).
     - Guard check (lines `697-710`): calls `upgrade.check_guard(transcript, confirmed=True)` with `TypeError` fallback checking `upgrade.kill.tripped` for 1-arg test lambdas; returns early on `"confirm"` or `"abort"`.
   - Lines `729-754`: `self.engine.desktop_agent.confirm_destructive()` is called ONLY inside `if self.live_mode.is_active and matched_live_desktop_command(transcript):` when `confirmed_destructive` is True.
   - Lines `758-766`: When `should_use_direct_live_fast_path(self.config.data, transcript)` is True, spawns `threading.Thread(target=self._dispatch_live_prompt_to_agent, ..., kwargs={"live_direct": True, "speak_done_override": False}, name="tchiko-voice-direct").start()` with zero `classify_voice_turn` and zero `try_noca_live_command` calls.
   - Lines `768-873`: `_maybe_noca_then_route` invokes `try_noca_live_command` only when `live_mode.command_path == "noca"` or `noca_experiment_enabled()`; `_route_and_execute` routes `wants_live_brief_or_followup` straight to `"task"` (`live_direct=False, speak_done_override=True`) and `is_live_casual_talk` straight to `"talk"`, calling `classify_voice_turn` only when `direct_execute=False` or NOCA is active.
   - Lines `875-967` (`_dispatch_live_prompt_to_agent`): Checks `early._fired_plan is not None or early._in_flight_key` before claiming/settling early-start; calls `upgrade_rt.speech_timer.mark_planner()`, sets `self._live_brief_requested = bool(speak_done_override)`, calls `self.voice_engine.set_agent_busy(True)`, then dispatches via `assistant_win.submit_live_prompt_off_gtk(..., from_voice=True, live_direct=live_direct)` when callable, else `self.GLib.idle_add(assistant_win.submit_inline_prompt, transcript, True)`, else `self.engine.process_prompt_async(..., live_direct=live_direct)`.
   - Lines `1152-1225` (`_on_tchiko_response_ready`, `_on_agent_response_done`): Adds `force_speak` and `brief_requested = bool(from_voice and wants_live_brief_or_followup(prompt))`, resetting `self._live_brief_requested = False` at entry of `_on_agent_response_done`.
2. **`tchiko/live_mode.py`**:
   - Lines `320-322`: `self._trigger_warm_agent()` is called in `_start_locked` immediately after the post-save `_startup_interrupted` check and probe-cache reset, before `self.upgrade.start()` and `self.voice_engine.start_live()`. Also called on `_on_speech_onset()` (line `513`).
   - Lines `491-495`: `_stop_locked` resets `preserve_system_pointer` and hides cursor only when `not should_use_virtual_red_cursor(self.config.data)`.
3. **`tchiko/assistant_window.py`**:
   - Lines `156, 189, 193, 576-585`: Adds `_task_seq_lock`, tracks `_telemetry_timer_id` and `_live_monitor_timer_id`, and removes integer timer IDs `> 0` via `GLib.source_remove` in `_on_live_monitor_destroy`.
   - Lines `1150-1164`: `_tick_avatars` checks `not self.get_visible() or (callable(get_mapped) and not get_mapped())`, resets `_avatar_frame_us = 0`, and throttles `state == "sleepy"` to `33_000 µs` (`15_000 µs` otherwise).
   - Lines `1248-1297, 1348-1350`: Adds `_attach_live_task_ui`, `submit_live_prompt_off_gtk` (FIFO `GLib.idle_add(_attach_live_task_ui, ...)` before `process_prompt_async(..., live_direct=live_direct)`), and locks `_task_seq` in both `submit_live_prompt_off_gtk` and `_dispatch_prompt`.
4. **`tchiko/desktop_agent.py`**:
   - Lines `131-226`: `5.0s` TTL cache (`_SIZE_CACHE_TTL_SEC`) and `10.0s` `xrandr` cooldown + headless skip in `get_screen_size` / `get_desktop_size`; replaces deprecated `screen.get_width()`/`get_height()` with `display.get_n_monitors()` / `display.get_monitor(idx).get_geometry()`.
   - Lines `745-859`: `_read_gdk_pointer_xy_on_main` short-circuits when `Gdk.Display.get_default() is None` or `GLib.MainContext.default().acquire()` succeeds (no active main loop), uses `GLib.PRIORITY_HIGH` + `0.08s` timeout + `2.0s` cooldown; `_query_pointer_norm` skips `xdotool` in headless mode and applies `5.0s` failure cooldown; `_restore_pointer_silent` skips `xdotool mousemove` when `self.backend == "uinput"` and `_uinput` is active (`_fd is not None` or test double).
   - Line `1207`: `ydotool` drag uses `settle = 0.015 if self.preserve_system_pointer else 0.04`.
5. **`tchiko/virtual_cursor.py`**:
   - Lines `49, 60-63, 134-150`: Caches `_rgb`, `_GLib`, and `_screen_size_cache` (`5.0s` TTL).
   - Lines `261-345, 410-433`: Caches `_GLib` in `_schedule`, adds `_cancel_timers(include_reticle=True)`, cancels `_reticle_timer_id` on non-reticle events in `_apply_event_on_main`, tracks `_reticle_timer_id` in `_flash_reticle_on_main`, and cancels all timers in `_hide_on_main` and `destroy`.
6. **Tests & Integrity Check**:
   - `git diff` on `tests/test_desktop_agent.py`, `tests/test_live_mode_enhancements.py`, plus full read of `tests/test_live_direct_action.py` and `tests/test_gtk_responsiveness.py`: all additions/updates are genuine unit/integration tests; zero weakened tests, zero hardcoded outputs, zero facade implementations, zero edits outside M3 Desktop Exclusive Write Ownership.

### Independent Verification Command Results (Verbatim)
1. `py_compile`, `--validate-config`, `sha256sum antigravity.yaml`:
   ```
   .venv/bin/python -m py_compile main.py tchiko/live_mode.py tchiko/assistant_window.py tchiko/desktop_agent.py tchiko/virtual_cursor.py tests/test_live_direct_action.py tests/test_live_mode_enhancements.py tests/test_desktop_agent.py tests/test_gtk_responsiveness.py && .venv/bin/python main.py --validate-config && sha256sum antigravity.yaml
   ```
   Output:
   ```
   ✅ Configuration valid (/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/config/settings.json, version=2.0.0)
   57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml
   ```
   Exit code: `0`.

2. Desktop Unit/Integration Suites (including `test_noca_live.py`):
   ```
   .venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_mode_speed.py tests/test_desktop_agent.py tests/test_gtk_responsiveness.py tests/test_noca_live.py -v --tb=short
   ```
   Result: `145 passed, 6 subtests passed in 18.58s` (exit code `0`).

3. M1/M2 Regression Suites:
   ```
   .venv/bin/python -m pytest tests/test_antigravity_fast_execution.py tests/test_live_config.py tests/test_conversation.py tests/test_voice_engine.py -v --tb=short
   ```
   Result: `92 passed in 10.21s` (exit code `0`).

4. Desktop E2E Suite (exact command from `worker_m3_desktop/handoff.md` run 3 times):
   ```
   .venv/bin/python -m pytest tests/e2e_live/ -k "f10 or f11 or (f13 and not f13_01) or f14 or f15 or t3_01 or t3_02 or t3_03 or t3_04 or t3_07 or t3_08 or t3_10 or t3_11 or t3_13 or t3_16 or t3_18 or t4_01 or t4_02 or t4_03 or t4_04 or t4_05 or t4_07 or t4_09" -v --tb=short
   ```
   - **Run 1 (`task-52`, concurrent with `task-51`)**: `1 failed, 75 passed, 146 deselected, 2 warnings in 16.53s` (exit code `1`):
     ```
     FAILED tests/e2e_live/test_tier1_features.py::test_t1_f11_02_dispatch_latency_under_5ms_p95
     E   AssertionError: Dispatch p95 too high: 5.787ms
     ```
   - **Run 2 (`task-65`, sequential, no concurrent tasks)**: `1 failed, 75 passed, 146 deselected, 2 warnings in 17.10s` (exit code `1`):
     ```
     FAILED tests/e2e_live/test_tier1_features.py::test_t1_f11_02_dispatch_latency_under_5ms_p95
     E   AssertionError: Dispatch p95 too high: 5.202ms
     ```
   - **Run 3 (`task-89`, sequential, no concurrent tasks)**: `76 passed, 146 deselected, 2 warnings in 16.93s` (exit code `0`).
   - Standalone/subset checks:
     - `test_t1_f11_02` alone: `1 passed in 0.38s`
     - `f10 or f11` (12 tests): `12 passed in 3.29s`
     - `f10 or f11 or (f13 and not f13_01) or f14 or f15` (58 tests): `58 passed in 8.35s`
     - `f10 or test_t1_f11_02` x5 (`task-76`): `5/5 passed`

5. Diagnostic profiling of `_on_voice_transcript` dispatch (40 iterations):
   - Without `live_mode.start()` (`ring` / `_arm_vision` inactive): `min: 0.103ms, p50: 0.174ms, p95: 2.208ms, max: 3.14ms`.
   - With `live_mode.start()` and `arm_live_vision` mocked: `min: 0.128ms, p50: 0.273ms, p95: 1.422ms, max: 2.701ms`.

---

## Findings (Quality Review)

### [Major] Finding 1 — Intermittent `test_t1_f11_02_dispatch_latency_under_5ms_p95` failure (`5.202ms` sequential, `5.787ms` under load)
- **What**: In 2 out of 3 executions of the full 76-test Desktop E2E suite (`task-52` concurrent and `task-65` sequential), `test_t1_f11_02_dispatch_latency_under_5ms_p95` failed with `Dispatch p95 too high: 5.787ms` and `5.202ms` (limit `< 5.0ms`).
- **Where**: `main.py:758-766` and `main.py:875-955` (`_route_voice_transcript` -> `tchiko-voice-direct` thread -> `_dispatch_live_prompt_to_agent`).
- **Why**: Every direct-path transcript spawns a brand-new OS thread (`threading.Thread(target=self._dispatch_live_prompt_to_agent, ...).start()`) and inside that thread runs `upgrade_rt.speech_timer.mark_planner()`, `self.voice_engine.set_agent_busy(True)`, and `self._active_voice_stream` setup *before* calling `assistant_win.submit_live_prompt_off_gtk` / `submit_inline_prompt`. Additionally, `_route_voice_transcript` runs `matched_live_desktop_command` and `should_use_direct_live_fast_path` (which invokes `noca_experiment_enabled()` -> `Path.stat()` in `tchiko/noca_live.py`) synchronously on every turn. When background `DiffGatedRingBuffer` (`mss` screen capture started by `live_mode.start()`) and `_arm_vision` contend for the GIL/CPU, 2 of 40 iterations exceed `5.0ms`, threatening Milestone M5's sequential 100% E2E pass gate.
- **Suggestion**:
  1. In `_dispatch_live_prompt_to_agent`, dispatch `assistant_win.submit_live_prompt_off_gtk` / `GLib.idle_add(assistant_win.submit_inline_prompt, ...)` / `engine.process_prompt_async` *before* `self.voice_engine.set_agent_busy(True)` (and only check `early` when `early._fired_plan is not None or early._in_flight_key`).
  2. When `callable(off_gtk_submit)` or when `early` has no active plan and `speak_ack` is False (`silent_actions=True`), consider avoiding a redundant extra `tchiko-voice-direct` OS thread spawn per turn (or using a pre-warmed worker / calling `off_gtk_submit` directly since `process_prompt_async` already spawns its own background thread and `_on_voice_transcript` is already off-GTK). Note: keep `_on_voice_transcript` returning `<5ms` for `test_t1_f11_06` when `submit_inline_prompt` is a synchronous mock in `desktop_live_harness`.

### [Minor] Finding 2 — Cross-turn shared boolean `self._live_brief_requested` in `main.py`
- **What**: `self._live_brief_requested = bool(speak_done_override)` (`main.py:926`) is stored as a single attribute on `TchikoApplication` rather than scoped per-turn.
- **Where**: `main.py:276, 926, 1158, 1188-1189`.
- **Why**: If a voice brief turn sets `_live_brief_requested = True` and a concurrent non-voice chat prompt emits `<tchiko_response>` before `_on_agent_response_done` resets `_live_brief_requested = False`, `_on_tchiko_response_ready` would speak the non-voice response. Conversely, a quick follow-up silent voice command resetting `_live_brief_requested = False` suppresses streaming `<tchiko_response>` on the prior brief turn (though `_on_agent_response_done` still catches up via `wants_live_brief_or_followup(prompt)`).
- **Suggestion**: Low blast radius in normal single-user Live Mode, but tracking brief intent per prompt/task or clearing on turn completion is cleaner.

### Verified Claims
- `py_compile` clean on all 9 modified/added M3 files → verified directly → **PASS**.
- Unit/integration suites (`145 passed, 6 subtests passed`) and M1/M2 regression suites (`92 passed`) → verified directly → **PASS**.
- `should_use_direct_live_fast_path` bypasses `classify_voice_turn` and `try_noca_live_command` on default path, honors `wants_live_brief_or_followup` (including speaking summaries when `silent_actions=True`), `is_live_casual_talk`, `direct_execute=False`, and NOCA opt-in → verified via code + `test_live_direct_action.py` + E2E F11 → **PASS**.
- `VerbalConfirmGate` `confirmed=True` fix (`T1-F13-02`), `KillSwitch` abort after confirmation, `CorrectionWindow`, stale-turn suppression, and `desktop_agent.confirm_destructive()` scoping → verified via code + `test_live_direct_action.py:377-415` + E2E F13 → **PASS**.
- `live_mode.py` `_trigger_warm_agent()` prewarm ordering before `upgrade.start()` and `voice_engine.start_live()` → verified via code + E2E `T1-F11-05` / `T3-07` → **PASS**.
- `assistant_window.py` `submit_live_prompt_off_gtk` + `_task_seq_lock` + `_tick_avatars` visibility/mapped guard + sleepy 30Hz throttle + `_telemetry_timer_id`/`_live_monitor_timer_id` destroy cleanup → verified via code + `test_gtk_responsiveness.py` + E2E `T1-F15-04`, `T2-F15-04`, `T3-18` → **PASS**.
- `desktop_agent.py` `uinput` silent restore skipping `xdotool` subprocess, `_read_gdk_pointer_xy_on_main` `MainContext.default().acquire()` headless short-circuit, `5s` TTL size caches with monitor-geometry bounding box, and `VirtualRedCursor` timer cleanup → verified via code + `test_desktop_agent.py` + E2E F14 → **PASS**.
- `main.py --validate-config` (`exit 0`) and `sha256sum antigravity.yaml` (`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`) → verified directly → **PASS**.
- Desktop E2E 76-test suite (`test_t1_f11_02` `<5ms` p95 gate) → **INTERMITTENT FAIL** (failed `5.787ms` in `task-52` and `5.202ms` in `task-65`, passed in `task-89`).

### Coverage Gaps
- Live Wayland compositor + physical `/dev/uinput` kernel pointer restoration timing (hardware/session-bound; verified via unit mocks and E2E `FakeUInput` harness). Risk level: Low (accept risk for offline/CI gate; verify on real desktop if hardware tests are run).

---

## Adversarial Challenge Report

**Overall risk assessment**: `MEDIUM`

### Challenges
1. **[High] Challenge 1 — Fast-path `<5ms` p95 dispatch jitter under background capture contention**
   - **Assumption challenged**: Spawning a fresh `threading.Thread` (`tchiko-voice-direct`) per utterance plus running `set_agent_busy(True)` and `noca_experiment_enabled()` `Path.stat()` before dispatch always completes in `<5ms` p95.
   - **Attack scenario**: Running 40 consecutive utterances immediately after `live_mode.start()` while `DiffGatedRingBuffer` (`mss` capture) and `_arm_vision` contend for Python's GIL and OS thread scheduler (`task-65` sequential run: `p95 = 5.202ms`; `task-52` concurrent: `p95 = 5.787ms`).
   - **Blast radius**: Intermittent failure of `test_t1_f11_02_dispatch_latency_under_5ms_p95` during M5 sequential 222-test E2E run.
   - **Mitigation**: Dispatch `off_gtk_submit` / `submit_inline_prompt` before `set_agent_busy(True)` and minimize synchronous work before handoff (or reuse a persistent dispatch worker instead of spawning a new OS thread per utterance when `silent_actions=True`).

2. **[Low] Challenge 2 — `_live_brief_requested` shared mutable state across overlapping turns**
   - **Assumption challenged**: Only one prompt can emit `<tchiko_response>` at a time while `_live_brief_requested` is set.
   - **Attack scenario**: User speaks a brief command (`_live_brief_requested = True`), then triggers a UI prompt or second voice command before the first finishes.
   - **Blast radius**: Minor — extra spoken `<tchiko_response>` or missed streaming `<tchiko_response>` (non-streaming fallback in `_on_agent_response_done` still checks `wants_live_brief_or_followup(prompt)`).
   - **Mitigation**: Bind brief/speak flag per task ID rather than a single attribute on `self`.

3. **[Low] Challenge 3 — `VirtualRedCursor` / `assistant_window` GTK idle callbacks racing with `destroy()`**
   - **Assumption challenged**: Queued `GLib.idle_add(self._attach_live_task_ui, ...)` always runs before `destroy()`.
   - **Attack scenario**: Application quits immediately after `submit_live_prompt_off_gtk` queues `_attach_live_task_ui`.
   - **Blast radius**: Low — occurs only during app teardown (`Gtk.main_quit()` exits main loop).
   - **Mitigation**: Guard `_attach_live_task_ui` with a `_destroyed` flag if teardown races ever surface.

### Stress Test Results
- `VerbalConfirmGate` + `KillSwitch` tripped after `"yes"` → `"Stopped."` abort, zero execution → **PASS**.
- `MainContext.default().acquire()` without GTK main loop → immediate `None` return, zero `idle_add` leak, zero 80ms stall → **PASS**.
- `_uinput` silent pointer restore → zero `xdotool` subprocess invocations, `_cur_x/_cur_y` updated → **PASS**.
- `VirtualRedCursor` `_hide_on_main` and `destroy` → all `_anim_timer_id`, `_ripple_timer_id`, `_reticle_timer_id` cancelled via `source_remove` → **PASS**.
- 76-test Desktop E2E under sequential execution (`task-65`) → `test_t1_f11_02` hit `5.202ms > 5.0ms` → **FAIL (intermittent: 2/3 fails, 1/3 pass)**.

---

## 2. Logic Chain

1. From **Observation (Code #1–#5)**, all M3 Desktop functional requirements (direct fast path, optional brief/casual/NOCA opt-in, `VerbalConfirmGate` + `KillSwitch` + `confirm_destructive()` scoping, `live_mode.py` prewarm ordering, `assistant_window.py` off-GTK dispatch + `_tick_avatars` visibility guard + timer cleanup, `desktop_agent.py` `uinput` restore + `MainContext.acquire()` + TTL caches, and `VirtualRedCursor` timer cleanup) are cleanly implemented within Exclusive Write Ownership and pass all 145 unit/integration tests and 92 M1/M2 regression tests.
2. From **Observation (Verification #4 & #5)**, even in a clean sequential run with zero competing pytest processes (`task-65`), `test_t1_f11_02_dispatch_latency_under_5ms_p95` breached `<5.0ms` (`5.202ms`, and `5.787ms` in `task-52`) because `main.py:758-766, 887-945` incurs per-turn OS thread creation and pre-dispatch bookkeeping (`set_agent_busy(True)`, `mark_planner()`, `noca_experiment_enabled()` `stat()`) before reaching dispatch while `live_mode.start()` background threads (`DiffGatedRingBuffer`, `_arm_vision`) run concurrently.
3. Because M5 requires 100% sequential pass across all 222 E2E tests and `ORIGINAL_REQUEST.md` mandates `<5ms` p95 dispatch, an intermittent failure observed in 2/3 full Desktop E2E runs warrants `REQUEST_CHANGES` to trim that pre-dispatch overhead before closing M3.

---

## 3. Caveats

- Only M3 Desktop files (`worker_m3_desktop` scope) were reviewed; `tchiko/remote/service.py` (`worker_m3_remote`) and M4 artifacts (`benchmarks/bench_live_mode_e2e.py`, `docs/LIVE_MODE_LATENCY_AUDIT.md`) were not modified or reviewed here.
- Physical Wayland `/dev/uinput` hardware latency could not be measured in this offline test pass; unit/E2E verification used `FakeUInput` / mocks.

---

## 4. Conclusion

**Verdict: `REQUEST_CHANGES`** — Functional implementation, safety guardrails, `VirtualRedCursor`/GTK optimizations, config integrity (`antigravity.yaml` unchanged), and unit/integration coverage (`145 + 92` tests) are high quality with zero integrity violations. However, `test_t1_f11_02_dispatch_latency_under_5ms_p95` intermittently fails (`5.202ms` sequential, `5.787ms` concurrent vs `<5.0ms` threshold) due to per-utterance thread creation and pre-dispatch overhead in `main.py:758-766, 887-945`. Tighten the fast-path dispatch ordering / thread overhead in `main.py` and confirm reliable `<5ms` p95 across repeated sequential E2E runs.

---

## 5. Verification Method

Run sequentially from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. `.venv/bin/python -m py_compile main.py tchiko/live_mode.py tchiko/assistant_window.py tchiko/desktop_agent.py tchiko/virtual_cursor.py tests/test_live_direct_action.py tests/test_live_mode_enhancements.py tests/test_desktop_agent.py tests/test_gtk_responsiveness.py`
2. `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_mode_speed.py tests/test_desktop_agent.py tests/test_gtk_responsiveness.py tests/test_noca_live.py -v`
3. `.venv/bin/python -m pytest tests/e2e_live/ -k "f10 or f11 or (f13 and not f13_01) or f14 or f15 or t3_01 or t3_02 or t3_03 or t3_04 or t3_07 or t3_08 or t3_10 or t3_11 or t3_13 or t3_16 or t3_18 or t4_01 or t4_02 or t4_03 or t4_04 or t4_05 or t4_07 or t4_09" -v` (verify multiple consecutive runs pass `test_t1_f11_02` comfortably under `5.0ms` p95)
4. `.venv/bin/python main.py --validate-config && sha256sum antigravity.yaml` (must equal `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).

**Invalidation conditions**: Any failure in `py_compile`, any unit/E2E test failure (including `test_t1_f11_02` > 5.0ms), or any change to `antigravity.yaml` SHA-256.
