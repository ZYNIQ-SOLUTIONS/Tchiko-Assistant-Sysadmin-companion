# Handoff Report — `challenger_m3_r9_1` (Hard Handoff)

**Verdict: `REQUEST_CHANGES`**

## 1. Observation

### 1.1 Existing `/tmp/` Challenge & Review Probes (All 8 Passed)

Command:
```bash
for s in /tmp/challenge_m3_r8_edge.py /tmp/challenge_m3_r7_edge.py /tmp/challenge_m3_r6_edge.py /tmp/challenge_m3_r5_concurrency.py /tmp/review_m3_r6_1_adversarial.py /tmp/review_m3_r4_real_engine_flip.py /tmp/challenge_m3_r3_real_engine.py /tmp/review_m3_r5_adversarial.py; do
  TCHIKO_LIVE_NOCA=0 .venv/bin/python "$s" || exit 1
done
```
Exit `0`:
- `/tmp/challenge_m3_r8_edge.py`: `ALL M3 R8 EDGE PROBES PASSED` (`6A`: `spoken=[]`, `6B`: `spoken=[]`, `6C`: `narrated=[]`)
- `/tmp/challenge_m3_r7_edge.py`: `ALL M3 R7 EDGE PROBES PASSED`
- `/tmp/challenge_m3_r6_edge.py`: `ALL M3 R6 EDGE PROBES PASSED`
- `/tmp/challenge_m3_r5_concurrency.py`: `ALL M3 R5 CONCURRENCY PROBES PASSED`
- `/tmp/review_m3_r6_1_adversarial.py`: `ALL M3 R6 REVIEWER ADVERSARIAL PROBES PASSED`
- `/tmp/review_m3_r4_real_engine_flip.py`: `Real-engine T2-first result: done_prompts=['restart nginx service', 'give me a brief on disk usage'], spoken=['Disk is 42% full.']`
- `/tmp/challenge_m3_r3_real_engine.py`: `Real-engine overlap result: done_prompts=['give me a brief on disk usage', 'restart nginx service'], spoken=['Disk is 42% full.']`
- `/tmp/review_m3_r5_adversarial.py`: `ALL R5 ADVERSARIAL PROBES PASSED`

### 1.2 Fresh M3 R9 Adversarial Edge Probes (`/tmp/challenge_m3_r9_edge.py`)

Command: `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r9_edge.py` (Exit `0`):
```
=== R9 PROBE 6A: Double-race ('stop talking' + T2 turn bump during stream.cancel) ===
  bound=True order=stop_then_t2 (t1=1, t2=2): spoken=[], bubbles=[]
  bound=True order=t2_then_stop (t1=1, t2=2): spoken=[], bubbles=[]
  bound=False order=stop_then_t2 (t1=1, t2=2): spoken=[], bubbles=[]
  bound=False order=t2_then_stop (t1=1, t2=2): spoken=[], bubbles=[]
  active_turn=None T2 stream hijack check: s2.cancelled=True, spoken=[], bubbles=[]
  NOTE: Unbound active_turn=None path cancelled T2's _active_voice_stream (s2.cancelled=True)

=== R9 PROBE 6B: cancel_epoch / 2B supersede across all boundaries ===
  bound=True race=stop_talking_cancel_epoch: spoken=[], bubbles=[]
  bound=True race=supersede_2b: spoken=[], bubbles=[]
  bound=False race=stop_talking_cancel_epoch: spoken=[], bubbles=[]
  bound=False race=supersede_2b: spoken=[], bubbles=[]
  during_stream_cancel race=stop_talking_cancel_epoch: spoken=[], bubbles=[]
  during_stream_cancel race=supersede_2b: spoken=[], bubbles=[]
  force_speak lock1->lock2 gap race=stop_talking_cancel_epoch: spoken=[], bubbles=[]
  force_speak lock1->lock2 gap race=supersede_2b: spoken=[], bubbles=[]

=== R9 PROBE 6C: assistant_window late _on_tool_update variants ===
  abort with_cb=True: res_before=False, res_after=False, narrated=[], t2=2
  abort with_cb=False: res_before=False, res_after=False, narrated=[], t2=4
  complete with_cb=True: res_comp=False, narrated=[]
  complete with_cb=False: res_comp=False, narrated=[]
  non-live & fake tid preserved: narrated=[('run_bash', 'uptime')]
  __new__ instance: bound=[('run_bash', 'active')], unbound=[('run_bash', 'fake')]

=== R9 PROBE 4: Real-engine interleaved brief & silent turns (both orders) ===
  stream_filter=False order=('t2', 't3', 't4', 't1'): spoken=['CPU is at 12%.', 'Disk is 42% full.']
  stream_filter=True order=('t1', 't3', 't2', 't4'): spoken=['CPU is at 12%.', 'Disk is 42% full.']
  stream_filter=True order=('t2', 't3', 't4', 't1'): spoken=['CPU is at 12%.', 'Disk is 42% full.']

=== M3 R9 EDGE SUMMARY ===
ALL M3 R9 EDGE PROBES PASSED
```

### 1.3 Pytest Suite & Empirical Failure Reproduction in New R9 Test

1. **First run of Objective #3 pytest suite** (`.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_live_mode_speed.py -v --tb=short`, Exit `1`):
   ```
   FAILED tests/test_live_direct_action.py::TestLiveStreamCancellationAndIsolation::test_probe_6c_late_tool_update_and_bounded_tid_tracking_preserve_non_live_and_new
   ...
   tests/test_live_direct_action.py:2882: in test_probe_6c_late_tool_update_and_bounded_tid_tracking_preserve_non_live_and_new
       with tempfile.TemporaryDirectory() as tmp:
   ...
   /usr/lib/python3.13/shutil.py:658: in _rmtree_safe_fd
       os.rmdir(name, dir_fd=dirfd)
   E   OSError: [Errno 39] Directory not empty: '/tmp/tmppax9rnwc'
   ============== 1 failed, 124 passed, 36 subtests passed in 16.17s ==============
   ```
   Inspecting `/tmp/tmppax9rnwc` showed `chat.db` (`4096 bytes`) left behind inside the temporary directory.

2. **Second (standalone) run** of the same pytest command (Exit `0`):
   ```
   ============= 125 passed, 1 warning, 37 subtests passed in 14.95s ==============
   ```
   (Warning observed in `test_2a_barge_in_stop_talking_suppresses_late_stream_tokens_and_summary`: `PytestUnhandledThreadExceptionWarning: Exception in thread tchiko-brain-turn-sync ... FileNotFoundError: .../config/brain_knowledge.json.tmp -> .../config/brain_knowledge.json`.)

3. **Standalone 10x stress loop** on the new R9 test (`for i in 1..10; do .venv/bin/python -m pytest tests/test_live_direct_action.py -k test_probe_6c -q --tb=short || exit 1; done`, Exit `1` on iteration 3):
   ```
   --- iter 3 ---
   FAILED tests/test_live_direct_action.py::TestLiveStreamCancellationAndIsolation::test_probe_6c_late_tool_update_and_bounded_tid_tracking_preserve_non_live_and_new
   /usr/lib/python3.13/shutil.py:658: in _rmtree_safe_fd
       os.rmdir(name, dir_fd=dirfd)
   E   OSError: [Errno 39] Directory not empty: '/tmp/tmp0ugr3y8h'
   1 failed, 53 deselected, 5 subtests passed in 0.33s
   ```
   Inspecting `/tmp/tmp0ugr3y8h` showed:
   ```
   -rw-r--r-- 1 level-78 level-78  4096 Dec 26 16:15 chat.db
   -rw-r--r-- 1 level-78 level-78 32768 Dec 26 16:15 chat.db-shm
   -rw-r--r-- 1 level-78 level-78     0 Dec 26 16:15 chat.db-wal
   ```

### 1.4 `antigravity.yaml` Integrity

`sha256sum antigravity.yaml`:
```
57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml
```

---

## 2. Logic Chain

1. **R9 production fixes in `main.py` and `tchiko/assistant_window.py` hold up against all R9 adversarial races**:
   - In `main.py:2070-2267` (`_on_tchiko_response_ready`) and `main.py:2513-2519` (`_on_agent_response_done`), all tested double-races (`"stop talking"` + `T2` turn bump in both orders during `turn_stream.cancel()` / `stream.cancel()`), `cancel_epoch`-only changes, `2B` supersedes across `_on_agent_response_done` lock release -> `_on_tchiko_response_ready(..., force_speak=True)` and lock1->lock2 / `stream.cancel()`, and real-engine interleaved brief + silent turns in both orders pass with `spoken=[]` / `bubbles=[]` on suppressed turns and exact brief speech on brief turns.
   - In `tchiko/assistant_window.py:201-236, 1357-1495, 1823-1910`, late `_on_tool_update` calls after `_abort_queued_task` (both before and after `_cleanup_failed_live_task`) and after `_on_response_complete` (with or without `on_tool_progress`) return `False` without falling back to `self.on_tool_progress`, while `__new__`-constructed instances, non-live `_dispatch_prompt`, and fake `tid` (`999`) callers are preserved.

2. **`[MEDIUM]` Flaky R9 unit test (`tests/test_live_direct_action.py:2878-3016`)**:
   - In `test_probe_6c_late_tool_update_and_bounded_tid_tracking_preserve_non_live_and_new`, the `bounded_eviction` subtest (`tests/test_live_direct_action.py:3000-3012`) invokes `app.assistant_win.submit_live_prompt_off_gtk(...)` `_MAX_TRACKED_LIVE_TIDS + 40 = 552` times while `engine.process_prompt_async` is still the real `TchikoAgentEngine.process_prompt_async` (`tchiko/agent_engine.py:612-729`, only `engine._handle_prompt` was mocked at line 2899).
   - Each call spawns a daemon `_worker` thread that calls `self.sessions.append_message(...)` (`tchiko/agent_engine.py:643`, writing SQLite WAL files `chat.db`, `chat.db-wal`, `chat.db-shm` into `root`) and queues onto `self._task_semaphore`.
   - The test calls `app.assistant_win._on_response_complete(tid_i, "ok")` synchronously and exits `with tempfile.TemporaryDirectory() as tmp:` immediately after `_pump_until(Gtk, lambda: not app.assistant_win._active_tasks)` and `engine.shutdown()` (`tchiko/agent_engine.py:307-316`, which does not join `_worker` threads).
   - Consequently, background `_worker` threads continue creating/writing `chat.db`/`chat.db-wal`/`chat.db-shm` inside `tmp` while `TemporaryDirectory.__exit__` runs `shutil.rmtree(tmp)`, causing intermittent `OSError: [Errno 39] Directory not empty` (empirically reproduced twice: in the full pytest run and at iteration 3 of the 10x `-k test_probe_6c` stress loop).
   - Fix: Stub `engine.process_prompt_async = lambda **_kw: None` during `bounded_eviction` (matching `non_live_and_fake_tid` at lines 2987-2992) and/or wait for active worker threads before `TemporaryDirectory` cleanup.

3. **`[LOW]` Unbound `active_turn is None` stream hijack (`main.py:2208-2217`)**:
   - In `_on_tchiko_response_ready`, when `force_speak=False` and `active_turn is None`, after lock 1 is released at `main.py:2190`, lines `2209-2217` acquire `_get_brief_state_lock()` and unconditionally pop and cancel `self._active_voice_stream` without verifying that `_active_voice_stream_turn_id == entry_live_turn` or `int(getattr(self, "_live_voice_turn", 0) or 0) == (entry_live_turn or 0)`.
   - As empirically shown by `active_turn=None T2 stream hijack check` in `/tmp/challenge_m3_r9_edge.py`, if `T2` starts in that window and registers `s2` (`_active_voice_stream_turn_id = 2`), stale `T1` still cancels `T2`'s `s2` (`s2.cancelled=True`) right before `T1` itself is aborted at `main.py:2262`.
   - Fix: Guard `main.py:2209-2212` so it only pops/cancels `_active_voice_stream` when `int(getattr(self, "_live_voice_turn", 0) or 0) == (entry_live_turn or 0)` and `getattr(self, "_active_voice_stream_turn_id", None) in (None, entry_live_turn)`.

---

## 3. Caveats

- No repository files or `antigravity.yaml` were modified (`antigravity.yaml` SHA-256 verified unchanged at `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).
- New probe script was written outside the repo at `/tmp/challenge_m3_r9_edge.py` and leftover temporary dirs from failed `pytest` runs were inspected and removed (`/tmp/tmppax9rnwc` cleaned? Note: `/tmp/tmp0ugr3y8h` was removed; `/tmp/tmppax9rnwc` was not removed if still present, harmless in `/tmp`).
- Notice also pre-existing `PytestUnhandledThreadExceptionWarning` in `test_2a_barge_in_stop_talking_suppresses_late_stream_tokens_and_summary` (`tchiko-brain-turn-sync` writing `config/brain_knowledge.json.tmp` without `brain` isolation); this is outside R9's diff.

---

## 4. Conclusion

**Verdict: `REQUEST_CHANGES`**

All R9 production concurrency fixes (`Probe 6A`, `Probe 6B`, `Probe 6C`, and real-engine interleaved brief+silent turns) pass every adversarial probe in `/tmp/challenge_m3_r8_edge.py` and `/tmp/challenge_m3_r9_edge.py`. However, the newly added R9 regression test `test_probe_6c_late_tool_update_and_bounded_tid_tracking_preserve_non_live_and_new` (`tests/test_live_direct_action.py:2878-3016`) has a `[MEDIUM]` flaky teardown race that fails ~1 in 3 runs (`OSError: [Errno 39] Directory not empty` on `chat.db` / `chat.db-wal` / `chat.db-shm`) due to 552 unstubbed/unjoined `engine.process_prompt_async` threads in `bounded_eviction` (`lines 3000-3012`). Additionally, `main.py:2208-2217` has a `[LOW]` `active_turn is None` TOCTOU where a stale `T1` can cancel a newly started `T2`'s `_active_voice_stream` before `T1` is rejected at `main.py:2262`.

---

## 5. Verification Method

Run from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. Reproduce the flaky R9 test failure before fix:
   `for i in $(seq 1 10); do .venv/bin/python -m pytest tests/test_live_direct_action.py -k test_probe_6c -q --tb=short || break; done`
2. After fixing `bounded_eviction` (`tests/test_live_direct_action.py:3000-3012`) and optionally guarding `main.py:2209-2212`:
   - Re-run the 10x `-k test_probe_6c` stress loop (must pass 10/10).
   - Run `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_live_mode_speed.py -v --tb=short` (exit `0`).
   - Run `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r9_edge.py` (exit `0`, and `s2.cancelled=False` if `main.py:2209-2212` is guarded).
   - Run `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r8_edge.py` and the 7 prior `/tmp/` scripts (exit `0`).
   - Verify `sha256sum antigravity.yaml` == `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.
