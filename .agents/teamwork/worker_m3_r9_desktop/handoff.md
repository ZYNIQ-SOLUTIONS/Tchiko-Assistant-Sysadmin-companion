# Handoff Report — `worker_m3_r9_desktop` (Hard Handoff)

## 1. Observation

### 1.1 Changes Applied

1. **`main.py` (`Probe 6A` & `Probe 6B`)**:
   - `_on_tchiko_response_ready` (`main.py:2070-2267`):
     - Added keyword-only parameters `expected_live_turn: Optional[int] = None` and `expected_cancel_epoch: Optional[int] = None` (`main.py:2076-2077`).
     - Under the first `with self._get_brief_state_lock():` (`main.py:2088-2104`), snapshotted `voice_was_active` and `entry_live_turn = int(getattr(self, "_live_voice_turn", 0) or 0) or None`, and rejected (retiring `resp` via `self._retire_resp_locked(resp)` and returning) if `_quitting`, `live_mode.is_active is False`, `expected_live_turn` mismatches `_live_voice_turn`, or `expected_cancel_epoch` mismatches `_voice_stream_cancel_epoch`.
     - In the `active_turn is None` fallback (`main.py:2178-2186`), checked both `_voice_turn_is_muted_locked(self, entry_live_turn)` and `_voice_turn_is_muted_locked(self, expected_mute_tid)` where `expected_mute_tid = (int(expected_live_turn) or None) if expected_live_turn is not None else entry_live_turn`.
     - Wrapped `stream.cancel()` (`main.py:2214-2217`) and `turn_stream.cancel()` (`main.py:2219-2222`) in `try ... except Exception: pass`.
     - In the post-`stream.cancel()` `with self._get_brief_state_lock():` block (`main.py:2227-2264`, before `ghost_win.show_speech_bubble` and `voice_engine.speak` at `main.py:2265-2267`), rejected and returned if `_quitting`, `live_mode.is_active is False`, `voice_was_active and not voice_engine.is_active`, `expected_live_turn` mismatches `_live_voice_turn`, or `expected_cancel_epoch` mismatches `_voice_stream_cancel_epoch`; then:
       - If `bound_mode`: rejected on `turn_entry.get("stream_cancelled")`, `turn_entry.get("speech_muted")`, or `_voice_turn_is_muted_locked(self, turn_entry.get("turn_id"))` (intentionally NOT rejecting solely on `completed`).
       - `elif active_turn is not None`: rejected on `active_turn.get("stream_cancelled")`, `active_turn.get("speech_muted")`, or `_voice_turn_is_muted_locked(self, active_turn.get("turn_id"))`.
       - `else` (`active_turn is None`): rejected on `_voice_turn_is_muted_locked(self, entry_live_turn)`, `_voice_turn_is_muted_locked(self, cur_live_turn)`, or `cur_live_turn != entry_live_turn`.
   - `_on_agent_response_done` (`main.py:2513-2519`):
     - Updated `chosen_tagged` call to `self._on_tchiko_response_ready(chosen_tagged, force_speak=True, expected_live_turn=speak_live_turn, expected_cancel_epoch=speak_cancel_epoch)`.
   - All `_get_brief_state_lock()` blocks remain strictly leaf locks (no stream/voice/GTK/controller calls inside lock).

2. **`tchiko/assistant_window.py` (`Probe 6C`)**:
   - Imported `OrderedDict` (`tchiko/assistant_window.py:19`) and defined `_MAX_TRACKED_LIVE_TIDS = 512` and `_TASK_SEQ_INIT_LOCK = threading.Lock()` (`tchiko/assistant_window.py:86-87`).
   - Initialized `_task_tool_callbacks`, `_live_submitted_tids`, and `_live_bound_tids` in `__init__` (`tchiko/assistant_window.py:163-165`), and added `__new__`-safe `_get_task_seq_lock()`, `_record_bounded_tid()`, `_mark_live_submitted_tid_locked()`, and `_mark_live_bound_tid_locked()` (`tchiko/assistant_window.py:201-231`).
   - Replaced all `self._task_seq_lock` usages with `self._get_task_seq_lock()` (`tchiko/assistant_window.py:645, 1358, 1388, 1422, 1467, 1571, 1832, 1903`) and cleared `_live_submitted_tids` / `_live_bound_tids` in `_on_live_monitor_destroy` (`tchiko/assistant_window.py:654-659`).
   - In `submit_live_prompt_off_gtk` (`tchiko/assistant_window.py:1429-1437`), recorded `tid` in `_live_bound_tids` when `on_tool_progress is not None` or `_live_submitted_tids` when `on_tool_progress is None`.
   - In `_abort_queued_task` (`tchiko/assistant_window.py:1467-1482`), `_cleanup_failed_live_task` (`tchiko/assistant_window.py:1358-1372`), and `_on_response_complete` (`tchiko/assistant_window.py:1902-1912`), popped `tid` from `_task_tool_callbacks` and `_live_submitted_tids`, and marked `tid` in `_live_bound_tids` if either had been present. Preserved `_aborted_live_tids` draining in `_attach_live_task_ui` and `_cleanup_failed_live_task`.
   - In `_on_tool_update` (`tchiko/assistant_window.py:1823-1855`), if `tool_cb is None` and `tid in live_bound`, returned `False` instead of falling back to unbound `self.on_tool_progress` (while preserving non-live `_dispatch_prompt` and fake-`tid` callers 100%).

3. **`tests/test_live_direct_action.py`**:
   - Added 3 regression test methods (11 subtests) on `TestLiveStreamCancellationAndIsolation`:
     - `test_probe_6a_stop_talking_during_stream_cancel_suppresses_bubble_and_speech` (`tests/test_live_direct_action.py:2759-2841`)
     - `test_probe_6b_chosen_tagged_force_speak_aborts_on_supersede_and_stop_talking` (`tests/test_live_direct_action.py:2843-2874`)
     - `test_probe_6c_late_tool_update_and_bounded_tid_tracking_preserve_non_live_and_new` (`tests/test_live_direct_action.py:2876-3043`)

### 1.2 Verification Results

1. `py_compile`: `.venv/bin/python -m py_compile main.py tchiko/assistant_window.py tests/test_live_direct_action.py` -> Exit `0`.
2. `/tmp/challenge_m3_r8_edge.py`: `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r8_edge.py` -> Exit `0`, `ALL M3 R8 EDGE PROBES PASSED` (`6A: spoken=[]`, `6B: spoken=[]`, `6C: narrated=[]`).
3. `/tmp/challenge_m3_r7_edge.py` & `/tmp/challenge_m3_r6_edge.py` -> Exit `0`, `ALL M3 R7 EDGE PROBES PASSED`, `ALL M3 R6 EDGE PROBES PASSED`.
4. All 7 prior `/tmp/` scripts (`challenge_m3_r5_concurrency.py`, `review_m3_r6_1_adversarial.py`, `review_m3_r4_real_engine_flip.py`, `challenge_m3_r3_real_engine.py`, `review_m3_r5_adversarial.py`, `challenge_m3_r5_pool_and_guardrails.py`, `challenge_m3_rc_r3.py`) -> All Exit `0`.
5. All 12 unit suites (`tests/test_live_direct_action.py` through `tests/test_remote_live_fast_path.py`) -> Exit `0`, `285 passed, 37 subtests passed in 29.12s`.
6. F01–F15 E2E: `.venv/bin/python -m pytest tests/e2e_live -k "not f16 and not t3_19 and not t4_10" -v --tb=short` -> Exit `0`, `208 passed, 14 deselected, 2 warnings in 40.10s`.
7. `sha256sum antigravity.yaml` -> `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml`.

---

## 2. Logic Chain

1. In `_on_tchiko_response_ready`, releasing `_get_brief_state_lock()` to invoke `turn_stream.cancel()` / `stream.cancel()` leaves `_get_brief_state_lock()` as a strict leaf lock, while the expanded post-cancel re-check (`main.py:2227-2264`) closes `Probe 6A` by suppressing both `ghost_win.show_speech_bubble` and `voice_engine.speak` whenever `"stop talking"`, `"off"`, `quit()`, or `active_turn is None` supersede occurred mid-cancel. Not rejecting on `completed` in `bound_mode` preserves benign concurrent completion overlaps and interleaved brief+silent ordering (`test_real_engine_interleaved_brief_and_silent_both_orders`).
2. Passing `expected_live_turn=speak_live_turn` and `expected_cancel_epoch=speak_cancel_epoch` from `_on_agent_response_done` (`main.py:2513-2519`) into `_on_tchiko_response_ready` and enforcing both in lock blocks 1 and 2 closes `Probe 6B` (both `2B` supersede and `"stop talking"` `cancel_epoch`-only races) with `None` defaults preserving backwards compatibility for all other callers.
3. Tracking live/tool-bound `tid`s in bounded `OrderedDict`s (`_live_submitted_tids`, `_live_bound_tids`, cap 512) under `__new__`-safe `_get_task_seq_lock()` in `tchiko/assistant_window.py` ensures `_on_tool_update` returns `False` for completed or aborted live tasks instead of falling back to unbound `self.on_tool_progress` (`Probe 6C`), while leaving `_aborted_live_tids == set()`, `_task_tool_callbacks == {}`, non-live `_dispatch_prompt`, fake-`tid` callers, and `__new__`-constructed tests intact.

---

## 3. Caveats

- Only `main.py`, `tchiko/assistant_window.py`, and `tests/test_live_direct_action.py` were modified. `antigravity.yaml` and `/tmp/challenge_m3_r8_edge.py` were not modified.
- `ruff` is not installed in `.venv`; syntax/bytecode verification was performed with `py_compile`.
- `_MAX_TRACKED_LIVE_TIDS = 512` bounds memory to O(1) (`<= 512` tracked integers per `OrderedDict`); if more than 512 live tasks were submitted and completed between an old task finishing and a delayed GTK idle `_on_tool_update` firing, the oldest `tid` would be evicted.

---

## 4. Conclusion

All 3 M3 Iteration 8 micro-races (`Probe 6A`, `Probe 6B`, `Probe 6C`) are fixed cleanly with strict leaf-lock safety, covered by 3 new regression unit tests (11 subtests) in `tests/test_live_direct_action.py`, and verified green across all edge probes (`r8`/`r7`/`r6` + 7 prior `/tmp/` scripts), all 12 unit suites (`285 passed, 37 subtests passed`), F01–F15 E2E (`208 passed`), `py_compile`, and `antigravity.yaml` integrity.

---

## 5. Verification Method

Run sequentially from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. `.venv/bin/python -m py_compile main.py tchiko/assistant_window.py tests/test_live_direct_action.py`
2. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r8_edge.py`
3. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r7_edge.py`
4. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r6_edge.py`
5. All 7 prior `/tmp/` scripts (`challenge_m3_r5_concurrency.py`, `review_m3_r6_1_adversarial.py`, `review_m3_r4_real_engine_flip.py`, `challenge_m3_r3_real_engine.py`, `review_m3_r5_adversarial.py`, `challenge_m3_r5_pool_and_guardrails.py`, `challenge_m3_rc_r3.py`)
6. `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_live_mode_speed.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_config.py tests/test_antigravity_fast_execution.py tests/test_desktop_agent.py tests/test_conversation.py tests/test_voice_engine.py tests/test_remote_live_fast_path.py -v --tb=short`
7. `.venv/bin/python -m pytest tests/e2e_live -k "not f16 and not t3_19 and not t4_10" -v --tb=short`
8. `sha256sum antigravity.yaml` (must equal `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`)
