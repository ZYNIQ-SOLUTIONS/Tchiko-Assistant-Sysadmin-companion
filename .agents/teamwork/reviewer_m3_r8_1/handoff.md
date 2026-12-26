**Verdict: `APPROVE`**

# Handoff Report — `reviewer_m3_r8_1` (Hard Handoff)

## 1. Observation

### 1.1 Leaf-Lock Discipline (`_get_brief_state_lock()` and `_task_seq_lock`)
- **`tchiko/assistant_window.py` (`_task_seq_lock`)**:
  - Inspected all 8 `with self._task_seq_lock:` blocks (`lines 607, 1314, 1345, 1380, 1427, 1514, 1773, 1838`).
  - In `submit_live_prompt_off_gtk` (`lines 1361-1461`), `should_abort()` is evaluated strictly OUTSIDE `_task_seq_lock`: at entry (`line 1374`) before acquiring `_task_seq_lock` (`line 1380`), and in `try:` (`line 1440`) after releasing `_task_seq_lock` and right before `self.engine.process_prompt_async(...)` (`line 1444`).
  - `_task_tool_callbacks[tid]` is stored under `_task_seq_lock` (`lines 1389-1392`), looked up under `_task_seq_lock` in `_on_tool_update` (`lines 1769-1777`, checking `_aborted_live_tids` first), and invoked OUTSIDE `_task_seq_lock` (`lines 1784-1789`). Cleanup occurs under `_task_seq_lock` in `_on_response_complete` (`lines 1838-1842`, invoked outside lock at `lines 1888-1893`), `_cleanup_failed_live_task` (`lines 1314-1320`), `_abort_queued_task` (`lines 1427-1436`), and `_on_live_monitor_destroy` (`lines 607-616`).
- **`main.py` (`_get_brief_state_lock()`)**:
  - Inspected all `with self._get_brief_state_lock():` blocks (`lines 217, 730, 760, 808, 844, 882, 1120, 1135, 1161, 1174, 1197, 1372, 1378, 1382, 1398, 1419, 1440, 1475, 1498, 1536, 1609, 1626, 1640, 1658, 1667, 1978, 2015, 2086, 2179, 2188, 2196, 2200, 2223, 2288, 2391, 2411, 2447, 2462, 2473, 2487`).
  - Strictly leaf-lock: never nests `_task_seq_lock`, and never holds `_get_brief_state_lock()` across `stream.cancel()`, `stream.feed()`, `stream.finish()`, `voice_engine.speak()`, `narrate_action()`, `set_agent_busy()`, `ack_cancel.wait()`, `submit_live_prompt_off_gtk()`, or `process_prompt_async()`.

### 1.2 `_speak_done` / `_can_speak_done_locked` / Response Callbacks / Overlapping Briefs / `__new__` Safety
- **`_on_agent_response_done` (`main.py:2269-2470`)**:
  - Snapshots `(speak_turn_id, speak_cancel_epoch, speak_live_turn, voice_was_active)` under `_get_brief_state_lock()` (`lines 2324-2327`).
  - `_can_speak_done_locked()` (`lines 2427-2445`) verifies `not _quitting`, `live_mode.is_active is not False`, `(not voice_was_active or voice_engine.is_active)`, `not _voice_turn_is_muted_locked(self, mute_check_tid)`, `_voice_stream_cancel_epoch == speak_cancel_epoch`, `_live_voice_turn == speak_live_turn`, and `(matched_entry is None or not (speech_muted or stream_cancelled))`.
  - Checked before `chosen_tagged` (`force_speak=True`) / spawning `tchiko-voice-done` (`lines 2447-2453`) AND re-checked inside `_speak_done()` after `generate_done_summary(prompt, full_reply)` returns (`lines 2458-2468`).
  - Because `speak_cancel_epoch` and `speak_live_turn` are snapshotted when `_on_agent_response_done` begins rather than requiring `_live_turn_is_current(turn_id)`, overlapping brief turns where T2 started before T1 completed remain unaffected (`tests/test_live_direct_action.py:569, 837, 1101, 1276`).
- **`_on_tchiko_response_ready` (`main.py:2070-2205`) & `_on_agent_response_token` (`main.py:2207-2267`)**:
  - Guarded on `_quitting`, `live_mode.is_active is False`, and `_voice_turn_is_muted_locked` across both bound and unbound (`else:`) branches.
- **`TchikoApplication.__new__` safety**:
  - `_quitting`, `_voice_zero_turn_muted`, `_voice_speech_mute_turn`, `_live_voice_turn`, `_voice_stream_cancel_epoch`, `_active_voice_stream`, `_active_voice_stream_turn_id`, `_ack_cancel_event`, `_direct_dispatch_pool`, `live_mode`, `voice_engine`, `ghost_win`, `assistant_win`, `config`, and `Gtk` are read safely via `getattr` / `hasattr` / `_get_brief_state_lock()`.

### 1.3 Pre-Submit TOCTOU, Inline Fallback, Delayed Narration, and Lifecycle Cleanup
- **`_dispatch_live_prompt_to_agent` (`main.py:1283-1654`)**:
  - `_should_abort_submit()` (`lines 1497-1503`) checks `completed`, `_quitting`, and `live_mode.is_active is False` under `_get_brief_state_lock()`.
  - `should_abort` and `on_tool_progress` are gated via independent `_callable_accepts_kwargs` checks (`lines 1518-1519`).
  - Rolls back cleanly when `res is False or getattr(assistant_win, "_destroyed", False) or (res is None and _should_abort_submit())` (`lines 1550-1555`), preserving `None`-returning mock compatibility.
  - `submit_inline_prompt` fallback is wrapped in `_run_inline_idle()` (`lines 1562-1574`), checking `_destroyed` and `_should_abort_submit()` at idle execution and calling `_cleanup_aborted_turn()` on abort.
  - `else:` headless branch re-checks `_should_abort_submit()` immediately before `self.engine.process_prompt_async(...)` (`lines 1579-1580`).
- **`speak_ack` (`main.py:1596-1638`) & `_cancel_active_voice_stream` (`main.py:843-874`)**:
  - `_cancel_active_voice_stream` sets `item["ack_cancel"]` and `_ack_cancel_event` even on supersede (`mute_pending=False`) and tracks `_voice_zero_turn_muted` when `cur_live == 0` (cleared by `_bump_live_voice_turn` at `line 1660` and `quit()` at `line 2492`).
  - `speak_ack` verifies `_quitting`, `live_mode.is_active`, `voice_engine.is_active`, `_live_turn_is_current`, `_voice_turn_is_muted_locked`, and entry flags both before and after `ack_cancel.wait(timeout=0.18)`.
- **`_on_agent_tool_progress` (`main.py:751-784`) & `_on_desktop_step_narrate` (`main.py:798-823`, `1861`)**:
  - Both guard speech/narration under `_get_brief_state_lock()` using `_quitting`, `live_mode.is_active`, `voice_engine.is_active`, `_voice_turn_is_muted_locked`, and `_live_turn_is_current(turn_id)` (with `turn_id=turn_id` passed from `_run_matched_live_desktop`).
- **Lifecycle (`quit`, `_greet_live`, `_deliver_watchdog_alert`, `_on_voice_config_sync`, `_on_live_mode_state("off")`)**:
  - `quit()` (`main.py:2472-2531`) sets `_quitting = True` under lock, calls `config.unsubscribe(self._on_voice_config_sync)`, stops `live_mode`, clears/cancels turns and streams, shuts down `_direct_dispatch_pool`, and guards `Gtk.main_quit()`.
  - `_on_live_mode_state("off" | "" | "stopped")` (`main.py:876-920`) captures `extra_stream` under lock, clears `_active_voice_stream`, cancels `extra_stream` outside lock, and guards `ghost_win` / `assistant_win`.
  - `_greet_live` (`lines 729-738`), `_deliver_watchdog_alert` (`lines 714-719`), and `_on_voice_config_sync` (`lines 825-834`) all enforce `_quitting` / mute / active checks.

### 1.4 Independent Sequential Verification Results (Verbatim)
1. **`py_compile`**:
   `.venv/bin/python -m py_compile main.py tchiko/assistant_window.py tests/test_live_direct_action.py`
   Exit `0` (empty stdout/stderr).
2. **`/tmp/challenge_m3_r7_edge.py`**:
   `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r7_edge.py`
   Exit `0`:
   ```
   between_reg_and_busy: handled=[], turns=[], busy=[False, False], streams=0, spoken=[]
   between_busy_and_aborted_check: handled=[], turns=[], busy=[True, False, False], streams=0, spoken=[]
   between_aborted_check_and_submit: handled=[], turns=[], busy=[True, False, False], streams=1, spoken=[]
   ...
   Probe 7 (stop_talking): spoken=[]
   Probe 7 (live_off): spoken=[]
   Probe 7 (supersede_2b): spoken=[('T2 cpu summary!', False)]
   Probe 7 (quit): spoken=[]

   === M3 R7 EDGE SUMMARY ===
   ALL M3 R7 EDGE PROBES PASSED
   ```
3. **`/tmp/challenge_m3_r6_edge.py`**:
   `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r6_edge.py`
   Exit `0`: `ALL M3 R6 EDGE PROBES PASSED`.
4. **All 7 prior `/tmp/` probe scripts (sequential)**:
   - `/tmp/challenge_m3_r5_concurrency.py` → `ALL M3 R5 CONCURRENCY PROBES PASSED` (Exit `0`)
   - `/tmp/review_m3_r6_1_adversarial.py` → `ALL M3 R6 REVIEWER ADVERSARIAL PROBES PASSED` (Exit `0`)
   - `/tmp/review_m3_r4_real_engine_flip.py` → `Real-engine T2-first result: done_prompts=['restart nginx service', 'give me a brief on disk usage'], spoken=['Disk is 42% full.']` (Exit `0`)
   - `/tmp/challenge_m3_r3_real_engine.py` → `Real-engine overlap result: done_prompts=['give me a brief on disk usage', 'restart nginx service'], spoken=['Disk is 42% full.']` (Exit `0`)
   - `/tmp/review_m3_r5_adversarial.py` → `ALL R5 ADVERSARIAL PROBES PASSED` (Exit `0`)
   - `/tmp/challenge_m3_r5_pool_and_guardrails.py` → `ALL M3 R5 POOL, GUARDRAIL PARITY & VIRTUAL CURSOR PROBES PASSED!` (Exit `0`)
   - `/tmp/challenge_m3_rc_r3.py` → `ALL R3 DEEP E2EE & CONCURRENCY PROBES PASSED!` (Exit `0`)
5. **11 Unit Suites**:
   `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_noca_live.py tests/test_live_mode_speed.py tests/test_live_mode_enhancements.py tests/test_live_mode.py tests/test_gtk_responsiveness.py tests/test_antigravity_fast_execution.py tests/test_conversation.py tests/test_remote_live_fast_path.py tests/test_security_and_enhancements.py tests/test_desktop_agent.py -v --tb=short`
   Exit `0`: `245 passed, 26 subtests passed in 17.88s` (all overlapping-brief tests at `569, 837, 1101, 1276` and all 3 new regression tests at `2300, 2408, 2613` passed).
6. **`antigravity.yaml` SHA-256**:
   `sha256sum antigravity.yaml` → `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml`.

---

## 2. Logic Chain

1. All previously reproduced M3 Iter 7 concurrency defects (`Probe 3` gap 3 pre-submit TOCTOU and `Probe 7` `_speak_done` post-mute/off/supersede/quit speech leak) plus all sibling delayed-callback and lifecycle gaps (`_quitting`, `config.unsubscribe`, `extra_stream`, `_greet_live`, `_deliver_watchdog_alert`, `submit_inline_prompt` idle fallback, `speak_ack`, `_on_agent_tool_progress`, `_on_desktop_step_narrate`, `_voice_zero_turn_muted`) were verified directly in `main.py`, `tchiko/assistant_window.py`, and `tests/test_live_direct_action.py`.
2. Leaf-lock discipline holds across both `_get_brief_state_lock()` (`main.py`) and `_task_seq_lock` (`tchiko/assistant_window.py`): no external callback, `should_abort()`, stream/voice I/O, or cross-lock nesting occurs inside either lock.
3. All 6 independent sequential verification stages (`py_compile`, R7 edge, R6 edge, 7 prior `/tmp/` scripts, 245 unit tests + 26 subtests, and `antigravity.yaml` SHA-256) passed with zero failures and zero modifications by this reviewer.

---

## 3. Caveats

- Read-only review: no repository files were modified.
- `tests/test_live_monitor.py` was excluded per dispatch rules.
- Non-blocking observation: in `_on_agent_response_done` (`main.py:2451-2452`), `chosen_tagged` invokes `_on_tchiko_response_ready(chosen_tagged, force_speak=True)` immediately after releasing `_get_brief_state_lock()` without passing `turn_id` (unlike `_speak_done`, there is no slow HTTP call between lock release and speak, and `_on_tchiko_response_ready` re-checks `_quitting`, `live_mode.is_active is False`, and `_voice_turn_is_muted_locked`).

---

## 4. Conclusion

**Verdict: `APPROVE`**

`worker_m3_r8_desktop` cleanly resolved both `Probe 7` (`_speak_done` / `tchiko-voice-done`) and `Probe 3` gap 3 (`between_aborted_check_and_submit`) as well as all delayed-callback and shutdown lifecycle gaps while maintaining strict leaf-lock discipline, `TchikoApplication.__new__` safety, overlapping-brief turn behavior, and clean `antigravity.yaml`.

---

## 5. Verification Method

Run sequentially from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. `.venv/bin/python -m py_compile main.py tchiko/assistant_window.py tests/test_live_direct_action.py`
2. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r7_edge.py`
3. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r6_edge.py`
4. `for s in /tmp/challenge_m3_r5_concurrency.py /tmp/review_m3_r6_1_adversarial.py /tmp/review_m3_r4_real_engine_flip.py /tmp/challenge_m3_r3_real_engine.py /tmp/review_m3_r5_adversarial.py /tmp/challenge_m3_r5_pool_and_guardrails.py /tmp/challenge_m3_rc_r3.py; do TCHIKO_LIVE_NOCA=0 .venv/bin/python "$s" || exit 1; done`
5. `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_noca_live.py tests/test_live_mode_speed.py tests/test_live_mode_enhancements.py tests/test_live_mode.py tests/test_gtk_responsiveness.py tests/test_antigravity_fast_execution.py tests/test_conversation.py tests/test_remote_live_fast_path.py tests/test_security_and_enhancements.py tests/test_desktop_agent.py -v --tb=short`
6. `sha256sum antigravity.yaml` (must equal `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).

**Invalidation conditions**: Invalidated if `antigravity.yaml` SHA-256 diverges or any probe/unit test above regresses.
