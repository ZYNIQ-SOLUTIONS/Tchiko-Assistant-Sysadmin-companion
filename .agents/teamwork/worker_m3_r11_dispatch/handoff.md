# Handoff Report — `worker_m3_r11_dispatch` (Hard Handoff)

**Summary**: Implemented all M3 Iteration 11 fixes across the 5 exclusively owned files (`main.py`, `tchiko/noca_live.py`, `tchiko/config_manager.py`, `tchiko/agent_engine.py`, `tests/e2e_live/conftest.py`) and verified zero thread leaks, 13/13 `/tmp/` probe passes, 5/5 consecutive E2E F10–F14+`t4_09` passes (`61 passed` x 5), and 14/14 unit suite passes with `-W error::pytest.PytestUnhandledThreadExceptionWarning`.

---

## 1. Observation

### 1.1 Files Modified (`git diff --stat`)
```text
 main.py                    | 247 ++++++++++++++++++++++++++++++---------------
 tchiko/agent_engine.py     |  39 ++++++-
 tchiko/config_manager.py   |   6 ++
 tchiko/noca_live.py        |  20 +++-
 tests/e2e_live/conftest.py |  39 +++++++
 5 files changed, 263 insertions(+), 88 deletions(-)
```

1. **`main.py`**:
   - **Lines 39-40**: Hoisted `from tchiko.voice_engine import detect_instant_voice_control, matched_live_desktop_command` to module top-level and removed the per-utterance local imports inside `_route_voice_transcript`.
   - **Lines 229-388 (`_StandbyWorker` & `_StandbyDispatchPool`)**:
     - Added `_thread` slot/attribute on `_StandbyWorker`.
     - Updated `_StandbyDispatchPool._dispatch`: pops from `self._idle` under `self._lock` when non-empty; when `self._idle` is empty, releases `self._lock`, spawns `_StandbyWorker(self)` outside the lock, then re-acquires `self._lock` and re-checks `self._closed` (if closed while creating worker, wakes `w` with `fn=None` to exit and returns `None`) before registering `w` in `self._in_flight` and setting `w.event.set()`.
     - Guarded `submit` (`if handover_sec > 0.0 and not w.done.is_set():`) and `submit_handover` (`if pre_timeout_sec > 0.0 and not pre_event.is_set():`, `if handover_sec > 0.0 and not handover_event.is_set():`) while keeping `submit_handover` and `_pre_dispatch_event`/`_handover_event` signatures intact.
     - Updated `_StandbyDispatchPool.shutdown()` to also join exited idle `workers` within the bounded `0.05s` deadline alongside `in_flight` workers.
   - **Lines 860-876 (`_ensure_direct_dispatch_pool`)**: Added lazy per-instance `_direct_dispatch_pool_lock` (initialized via `_BRIEF_STATE_INIT_LOCK` so `TchikoApplication.__new__` harnesses are safe). During initial verification (`task-86`), `tchiko-live-arm` (`tchiko/live_mode.py:392`) and `MainThread` (`tchiko/live_mode.py:401`) concurrently triggered `_on_live_mode_state`, double-instantiating `_StandbyDispatchPool` and orphaning 4 `tchiko-voice-direct` threads per test; locking `_ensure_direct_dispatch_pool` eliminated the leak (`4 -> 0`).
   - **Lines 1111-1169 (`_route_voice_transcript`) & 1351-1435 (`_dispatch_live_prompt_to_agent`)**:
     - Computes `has_early`, `assistant_win`, `off_gtk_submit`, and `pool = self._ensure_direct_dispatch_pool(prewarm=4)`.
     - Executes `self._dispatch_live_prompt_to_agent(..., live_direct=True, speak_done_override=False)` inline when `not has_early and assistant_win is not None and not callable(off_gtk_submit) and silent_actions_enabled(self.config.data)`.
     - Otherwise dispatches via `pool.submit(..., handover_sec=0.0, live_direct=True, speak_done_override=False, _turn_entry=pre_entry)`. When `not has_early` and `transcript.strip()`, `pre_entry` is registered synchronously via `_register_voice_turn_brief_state(..., require_active=True)` before `pool.submit`, and `_dispatch_live_prompt_to_agent` accepts `_turn_entry: Optional[dict[str, Any]] = None` (rolling back on blank transcript, `assistant_win._destroyed`, `_quitting`, or `live_mode.is_active is False`, while not dropping already-registered rapid 0ms-spaced `live_direct=True` turns via `_live_turn_is_current`).

2. **`tchiko/noca_live.py` & `tchiko/config_manager.py`**:
   - `tchiko/noca_live.py:55-97`: Added `_SETTINGS_TTL_SEC = 2.0`, `"expires"` key in `_settings_cache`, `invalidate_noca_settings_cache()` (clearing only `_settings_cache`, preserving `_probe_cache`), and monotonic TTL fast-path in `_settings_command_path()` so repeated calls within 2s on the same `str(CONFIG_PATH)` return from RAM without calling `CONFIG_PATH.stat()`.
   - `tchiko/config_manager.py:641-646`: In `ConfigManager.save()`, safely calls `invalidate_noca_settings_cache()` after `self._note_config_mtime()`.

3. **`tchiko/agent_engine.py` & `tests/e2e_live/conftest.py`**:
   - `tchiko/agent_engine.py:307-321`: Updated `TchikoAgentEngine.shutdown()` to call `self.brain.stop_scheduler()` (joining `self.brain._scheduler_thread` up to `0.5s` if alive) and `self.desktop_agent.shutdown()` alongside `self._warm_agy.shutdown()` and `self._warm_sdk.shutdown()`.
   - `tests/e2e_live/conftest.py:130-185`: Isolated `AdaptiveBrain.__init__.__defaults__` in `isolated_tchiko_env` so E2E tests never read/write `PROJECT_ROOT/config` brain files.
   - `tests/e2e_live/conftest.py:934-942, 1093-1121`: In `desktop_live_harness`, disabled `learning.brain_auto_consolidate`, stubbed `engine.desktop_agent.arm_live_vision` / `disarm_live_vision`, and updated `finally:` teardown to set `app._quitting = True`, call `app._cancel_active_voice_stream(mute_pending=True)`, `live_mode.stop()`, `app._direct_dispatch_pool.shutdown()`, wait up to `2.0s` for `engine.active_task_count() == 0`, call `engine.brain.stop_scheduler()`, and `engine.shutdown()`.

### 1.2 Verification Results (All Sequential)
1. **`py_compile`**:
   - `.venv/bin/python -m py_compile main.py tchiko/noca_live.py tchiko/config_manager.py tchiko/agent_engine.py tests/e2e_live/conftest.py` -> Exit `0`.
2. **Thread-leak check (`task-175`, post-final edit)**:
   - `pytest.main(['tests/e2e_live', '-k', 'f10 or f11 or f12 or f13 or f14', '-q'])` -> `60 passed, 162 deselected in 9.81s` (`RC=0`), `ALIVE_COUNT=2` (`Thread-25 (process_request_thread): 1`, `Thread-64 (_machine_profile): 1`), `FINAL_THREAD_LEAK_CHECK=PASS` (zero `tchiko-voice-direct`, `tchiko-brain-scheduler`, or `tchiko-live-arm` threads alive).
3. **13 `/tmp/` probes (`task-159`)**:
   - `/tmp/challenge_m3_deep.py` -> Exit `0`
   - `/tmp/challenge_m3_r2_probes.py` -> Exit `0`
   - `/tmp/challenge_m3_r3_probes.py` -> Exit `0`
   - `/tmp/challenge_m3_r3_real_engine.py` -> Exit `0`
   - `/tmp/review_m3_r4_real_engine_flip.py` -> Exit `0`
   - `/tmp/challenge_m3_r5_pool_and_guardrails.py` -> Exit `0`
   - `/tmp/challenge_m3_r5_concurrency.py` -> Exit `0`
   - `/tmp/challenge_m3_r6_edge.py` -> Exit `0`
   - `/tmp/challenge_m3_r7_edge.py` -> Exit `0`
   - `/tmp/challenge_m3_r8_edge.py` -> Exit `0`
   - `/tmp/challenge_m3_r10_edge.py` -> Exit `0`
   - `/tmp/challenge_m3_r10_rc.py` -> Exit `0`
   - `/tmp/challenge_m3_rc_r3.py` -> Exit `0`
   - Result: `ALL_PROBES_PASSED=1`.
4. **5x consecutive E2E stress gate (`task-164`)**:
   - `.venv/bin/python -m pytest tests/e2e_live -k "f10 or f11 or f12 or f13 or f14 or t4_09" -v --tb=short` x 5:
     - Run 1: `61 passed, 161 deselected, 2 warnings in 10.15s`
     - Run 2: `61 passed, 161 deselected, 2 warnings in 10.02s`
     - Run 3: `61 passed, 161 deselected, 2 warnings in 10.49s`
     - Run 4: `61 passed, 161 deselected, 2 warnings in 10.60s`
     - Run 5: `61 passed, 161 deselected, 2 warnings in 10.53s`
     - Result: `ALL_5_E2E_RUNS_PASSED=1` (`0` failures on `test_t1_f11_02` or `test_t1_f11_06`).
5. **14-suite sequential unit regression (`task-169`, `-W error::pytest.PytestUnhandledThreadExceptionWarning`)**:
   - `tests/test_live_direct_action.py`: `56 passed, 31 subtests passed in 6.95s`
   - `tests/test_remote_live_fast_path.py`: `17 passed in 0.36s`
   - `tests/test_live_config.py`: `7 passed in 0.03s`
   - `tests/test_noca_live.py`: `21 passed in 1.55s`
   - `tests/test_desktop_agent.py`: `17 passed in 0.88s`
   - `tests/test_gtk_responsiveness.py`: `11 passed, 6 subtests passed in 1.17s`
   - `tests/test_live_mode.py`: `17 passed in 2.47s`
   - `tests/test_antigravity_fast_execution.py`: `22 passed in 0.66s`
   - `tests/test_conversation.py`: `20 passed in 0.16s`
   - `tests/test_live_mode_speed.py`: `39 passed in 1.68s`
   - `tests/test_live_mode_enhancements.py`: `19 passed in 0.20s`
   - `tests/test_voice_engine.py`: `43 passed in 9.56s`
   - `tests/test_brain.py`: `5 passed in 0.45s`
   - `tests/test_security_and_enhancements.py`: `13 passed in 0.59s`
   - Result: `ALL_14_UNIT_SUITES_PASSED=1` (307 passed, 37 subtests passed, 0 unhandled thread exceptions).
6. **Lint & Repo Integrity**:
   - `ruff check main.py tchiko/noca_live.py tchiko/config_manager.py tchiko/agent_engine.py`: 0 errors (`tests/e2e_live/conftest.py` has 4 pre-existing F401 unused imports untouched).
   - `ls -la config/ | grep -cE '\.tmp$'`: `0`.
   - `sha256sum antigravity.yaml`: `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2` (intact).

---

## 2. Logic Chain

1. **Eliminating `submit_handover` caller stalls & worker wakeup jitter (`main.py`)**:
   - Inline execution of the non-blocking `GLib.idle_add` (`submit_inline_prompt`) branch when `not has_early and assistant_win is not None and not callable(off_gtk_submit) and silent_actions_enabled(self.config.data)` avoids cross-thread OS wakeup hops in `test_t1_f11_02` while preserving synchronous `set_agent_busy` -> `completion_event.clear()` ordering for `tests/test_live_direct_action.py:702-725`, `Probe 2`, and `test_t4_09`.
   - Offloading `callable(off_gtk_submit)` (`TchikoAssistantWindow`, `TEST 5`, `Probe R3-1 1B`), `has_early`, `assistant_win is None`, and non-silent turns via `pool.submit(..., handover_sec=0.0, _turn_entry=pre_entry)` keeps the caller `<1ms` even under 500ms slow mocks, while synchronous `pre_entry` registration prevents `0ms`-spaced rapid `live_direct` bursts (`Scenario 7` & `Scenario 8` of `/tmp/challenge_m3_r5_concurrency.py`) from being dropped by `_live_turn_is_current(turn_id)` before worker wakeup.
   - Locking `_ensure_direct_dispatch_pool` prevents concurrent `_on_live_mode_state` emissions from `tchiko-live-arm` and `MainThread` from creating and orphaning duplicate pools, and joining exited idle workers in `shutdown()` ensures clean thread exit.
2. **Eliminating `CONFIG_PATH.stat()` GIL preemption (`tchiko/noca_live.py`, `tchiko/config_manager.py`)**:
   - A 2.0s monotonic TTL in `_settings_command_path()` keeps hot-path `should_use_direct_live_fast_path()` checks in-memory with zero GIL-releasing `stat()` syscalls, while `ConfigManager.save()` calls `invalidate_noca_settings_cache()` so settings changes take effect immediately without wiping `_probe_cache`.
3. **Eliminating background thread leaks (`tchiko/agent_engine.py`, `tests/e2e_live/conftest.py`)**:
   - `TchikoAgentEngine.shutdown()` stops and joins `brain._scheduler_thread` and shuts down `desktop_agent`.
   - `isolated_tchiko_env` isolates `AdaptiveBrain.__init__.__defaults__` and `desktop_live_harness` stubs `arm_live_vision`/`disarm_live_vision` and shuts down `app._direct_dispatch_pool` and `engine` cleanly, dropping post-suite leaked worker/scheduler/arm threads from `131` to `0`.

---

## 3. Caveats

- `tests/e2e_live/conftest.py` has 4 pre-existing `ruff` `F401` unused imports (`subprocess`, `urllib.parse`, `MagicMock`, `config as app_config`) outside the modified sections; left untouched per minimal-change discipline.
- `tests/test_live_monitor.py` was not included in the 14-suite list in dispatch; all 14 specified unit suites, 13 `/tmp/` probes, and 5x E2E stress runs passed sequentially.

---

## 4. Conclusion

All M3 Iteration 11 latency, GIL-syscall, and thread-leak defects are fixed within the 5 exclusively owned files, with zero regressions across 5 consecutive E2E runs (`61 passed` x 5), 14 unit suites (`307 passed`), 13 `/tmp/` adversarial probes, thread-leak verification (`0` leaked pool/brain/arm threads), and repo/config integrity checks.

---

## 5. Verification Method

Run sequentially from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. `.venv/bin/python -m py_compile main.py tchiko/noca_live.py tchiko/config_manager.py tchiko/agent_engine.py tests/e2e_live/conftest.py`
2. Thread-leak check: `.venv/bin/python -c "import threading, pytest; rc = pytest.main(['tests/e2e_live', '-k', 'f10 or f11 or f12 or f13 or f14', '-q']); alive = [t.name for t in threading.enumerate() if t is not threading.main_thread()]; assert rc == 0 and not any(n.startswith(('tchiko-voice-direct', 'tchiko-brain-scheduler', 'tchiko-live-arm')) for n in alive), alive"`
3. Sequential `/tmp/` probes (`challenge_m3_deep.py`, `r2_probes`, `r3_probes`, `r3_real_engine`, `r4_real_engine_flip`, `r5_pool_and_guardrails`, `r5_concurrency`, `r6_edge`, `r7_edge`, `r8_edge`, `r10_edge`, `r10_rc`, `rc_r3`) with `TCHIKO_LIVE_NOCA=0`.
4. 5x sequential `.venv/bin/python -m pytest tests/e2e_live -k "f10 or f11 or f12 or f13 or f14 or t4_09" -v --tb=short`.
5. Sequential 14-suite unit regression with `-W error::pytest.PytestUnhandledThreadExceptionWarning`.
6. `ls -la config/ | grep -E '\.tmp$'` (empty) and `sha256sum antigravity.yaml` (`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).
