# Handoff Report — `reviewer_m3_r9_1` (Hard Handoff)

**Verdict: `REQUEST_CHANGES`**

---

## Review Summary

**Verdict**: `REQUEST_CHANGES`

The production fixes in `main.py` and `tchiko/assistant_window.py` for M3 Iteration 8's `Probe 6A`, `Probe 6B`, and `Probe 6C` are correct, backward-compatible, `__new__`-safe, and strictly leaf-lock safe, and all three `/tmp/challenge_m3_r{8,7,6}_edge.py` probes pass. However, the required regression pytest command **failed** (`1 failed, 160 passed, 36 subtests passed in 17.64s`) on the newly added `test_probe_6c_late_tool_update_and_bounded_tid_tracking_preserve_non_live_and_new` in `tests/test_live_direct_action.py:2882` due to a teardown race (`OSError: [Errno 39] Directory not empty: '/tmp/tmpm4tgqxty'`) caused by 554 un-stubbed/un-joined `TchikoAgentEngine.process_prompt_async` worker threads writing `chat.db` during `TemporaryDirectory` cleanup (and writing to unpatched `MEMORY_FILE`).

---

## 1. Observation

### 1.1 Production Code Inspection (`main.py` & `tchiko/assistant_window.py`)

1. **`main.py` (`_on_tchiko_response_ready` lines `2070-2267`, `_on_agent_response_done` lines `2513-2519`)**:
   - `_on_tchiko_response_ready` adds keyword-only `expected_live_turn: Optional[int] = None` and `expected_cancel_epoch: Optional[int] = None` (`main.py:2076-2077`), preserving backward compatibility for all callers that omit them.
   - Lock block 1 (`main.py:2088-2190`) acquires `self._get_brief_state_lock()`, snapshots `voice_was_active` and `entry_live_turn`, rejects/retires `resp` on `_quitting`, `live_mode.is_active is False`, `expected_live_turn` mismatch, `expected_cancel_epoch` mismatch, `bound_mode` / `active_turn` cancel/mute/completed checks, and `active_turn is None` mute checks (`_voice_turn_is_muted_locked` on both `entry_live_turn` and `expected_mute_tid`).
   - `turn_stream.cancel()` / `stream.cancel()` and `ack_ev.set()` run outside `_get_brief_state_lock()` (`main.py:2191-2226`), wrapped in `try ... except Exception: pass`.
   - Lock block 2 (`main.py:2227-2264`) re-checks `_quitting`, `live_mode.is_active is False`, `voice_was_active and not voice_engine.is_active`, `expected_live_turn`, `expected_cancel_epoch`, and mute/cancel state (`bound_mode` checks `stream_cancelled`, `speech_muted`, and `_voice_turn_is_muted_locked` while intentionally permitting `completed=True` overlap; `active_turn` checks `stream_cancelled`, `speech_muted`, and `_voice_turn_is_muted_locked`; `active_turn is None` checks `_voice_turn_is_muted_locked` for `entry_live_turn` and `cur_live_turn` plus `cur_live_turn != entry_live_turn`).
   - `_on_agent_response_done` (`main.py:2513-2519`) passes `expected_live_turn=speak_live_turn` and `expected_cancel_epoch=speak_cancel_epoch` (captured under `_get_brief_state_lock()` at `2387-2388`) into `_on_tchiko_response_ready(chosen_tagged, force_speak=True, ...)`.
   - Zero stream, voice, GTK, or controller calls occur inside any `with self._get_brief_state_lock():` block.

2. **`tchiko/assistant_window.py`**:
   - Module constants `_MAX_TRACKED_LIVE_TIDS = 512` and `_TASK_SEQ_INIT_LOCK = threading.Lock()` (`86-87`); `__init__` initializes `_task_tool_callbacks`, `_live_submitted_tids: OrderedDict[int, bool]`, `_live_bound_tids: OrderedDict[int, bool]`, `_aborted_live_tids` (`163-166`).
   - `__new__`-safe `_get_task_seq_lock()` (`205-214`) and bounded `OrderedDict` helpers `_record_bounded_tid`, `_mark_live_submitted_tid_locked`, `_mark_live_bound_tid_locked` (`216-235`).
   - All 8 `with self._get_task_seq_lock():` critical sections (`645`, `1358`, `1396`, `1431`, `1481`, `1571`, `1832`, `1903`) perform only in-memory dict/set/`OrderedDict`/int operations (plus `GLib.idle_add` at `1447` for FIFO UI attachment ordering, with `should_abort()` strictly outside the lock at `1425` and `1497`). No stream/voice/GTK/controller calls or `_get_brief_state_lock()` acquisitions happen inside `_get_task_seq_lock()`.
   - `submit_live_prompt_off_gtk` (`1440-1446`) marks `tid` in `_live_bound_tids` (when `on_tool_progress is not None`) or `_live_submitted_tids` (when `None`).
   - `_cleanup_failed_live_task` (`1358-1370`), `_abort_queued_task` (`1481-1493`), and `_on_response_complete` (`1902-1909`) pop `tid` from `_task_tool_callbacks` and `_live_submitted_tids` and mark `tid` in `_live_bound_tids` if either was present.
   - `_on_tool_update` (`1823-1856`) returns `False` if `tid in aborted` or (`tool_cb is None and tid in live_bound`), while preserving fallback to `self.on_tool_progress` for non-live `_dispatch_prompt` and fake-`tid` callers.
   - `_on_live_monitor_destroy` (`645-660`) clears `_live_submitted_tids` and `_live_bound_tids` under `_get_task_seq_lock()`.

### 1.2 Sequential Command Verification Results

Executed sequentially from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:

1. **`.venv/bin/python -m py_compile main.py tchiko/assistant_window.py tests/test_live_direct_action.py`** -> **Exit `0`** (no stdout/stderr).
2. **`TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r8_edge.py`** -> **Exit `0`**:
   ```
   === PROBE 6: Adversarial micro-races (6A stream.cancel->stop talking, 6B chosen_tagged 2B, 6C late _on_tool_update) ===
     6A (stop talking during turn_stream.cancel in _on_tchiko_response_ready): spoken=[]
     6B (2B supersede before force_speak=True): spoken=[]
     6C (late _on_tool_update after _on_response_complete): narrated=[]

   === M3 R8 EDGE SUMMARY ===
   ALL M3 R8 EDGE PROBES PASSED
   ```
3. **`TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r7_edge.py`** -> **Exit `0`**:
   `ALL M3 R7 EDGE PROBES PASSED`
4. **`TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r6_edge.py`** -> **Exit `0`**:
   `ALL M3 R6 EDGE PROBES PASSED`
5. **`.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_live_mode_speed.py tests/test_live_mode.py tests/test_live_mode_enhancements.py -v --tb=short`** -> **Exit `1`**:
   ```
   =================================== FAILURES ===================================
   _ TestLiveStreamCancellationAndIsolation.test_probe_6c_late_tool_update_and_bounded_tid_tracking_preserve_non_live_and_new _
   tests/test_live_direct_action.py:2882: in test_probe_6c_late_tool_update_and_bounded_tid_tracking_preserve_non_live_and_new
       with tempfile.TemporaryDirectory() as tmp:
   ...
   /usr/lib/python3.13/shutil.py:658: in _rmtree_safe_fd
       os.rmdir(name, dir_fd=dirfd)
   E   OSError: [Errno 39] Directory not empty: '/tmp/tmpm4tgqxty'
   =========================== short test summary info ============================
   FAILED tests/test_live_direct_action.py::TestLiveStreamCancellationAndIsolation::test_probe_6c_late_tool_update_and_bounded_tid_tracking_preserve_non_live_and_new
   ============== 1 failed, 160 passed, 36 subtests passed in 17.64s ==============
   ```
   - Inspecting the leftover directory: `ls -la /tmp/tmpm4tgqxty` showed `-rw-r--r-- 1 level-78 level-78 4096 Dec 26 16:14 chat.db`.
   - Re-running standalone (`.venv/bin/python -m pytest tests/test_live_direct_action.py -k test_probe_6c -v --tb=short`) passed (`1 passed, 53 deselected, 6 subtests passed in 0.27s`), confirming a load/timing-dependent teardown race.
6. **`sha256sum antigravity.yaml`** -> **Exit `0`**:
   `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml` (matches expected hash).

---

## Findings

### [Major] Finding 1: `test_probe_6c` spawns 554 un-stubbed/un-joined `process_prompt_async` threads that race `TemporaryDirectory` cleanup (`OSError: [Errno 39] Directory not empty`)

- **What**: During the required full pytest run, `test_probe_6c_late_tool_update_and_bounded_tid_tracking_preserve_non_live_and_new` failed on `TemporaryDirectory` exit with `OSError: [Errno 39] Directory not empty: '/tmp/tmpm4tgqxty'`, leaving `chat.db` behind.
- **Where**: `tests/test_live_direct_action.py:2882-3016` (specifically `2899`, `2909-2918`, and `3000-3012`), interacting with `tchiko/agent_engine.py:634-715`.
- **Why**:
  1. `test_probe_6c` stubs `engine._handle_prompt = _noop_handle` (`line 2899`), leaving `engine.process_prompt_async` real for `after_complete` (`2` calls) and `bounded_eviction` (`_MAX_TRACKED_LIVE_TIDS + 40 = 552` calls at `3001-3009`).
  2. Each `process_prompt_async` call spawns a daemon `_worker` thread (`tchiko/agent_engine.py:634`) that calls `self.sessions.append_message(...)` (`sqlite3.connect(root / "chat.db")` at `643`), `self.record_turn("user", user_text)` (`697`), and `asyncio.run(self._handle_prompt(...))` under `self._task_semaphore` (concurrency 4).
  3. The test calls `app.assistant_win._on_response_complete(tid_i, "ok")` directly and waits only for `not app.assistant_win._active_tasks` (`line 3010`), and `engine.shutdown()` does not join `_worker` threads. Under suite load, straggler threads recreate `chat.db` inside `/tmp/tmp...` while `shutil.rmtree` is running at `TemporaryDirectory.__exit__()`, failing the test deterministically/flakily.
- **Suggestion**: In `test_probe_6c` (around `line 2896`), stub `engine.process_prompt_async = lambda **_kw: None` (temporarily overriding it only in `after_abort_and_cleanup` where `RuntimeError("boom")` is tested, and keeping it stubbed in `non_live_and_fake_tid` and `bounded_eviction`), OR await completion of all spawned workers before `_cleanup_real_app`. Stubbing `process_prompt_async` directly tests `TchikoAssistantWindow` `tid` tracking and bounded eviction without spawning 554 SQLite/asyncio threads.

### [Minor] Finding 2: `test_probe_6c` invokes `process_prompt_async` after `patch.object(agent_engine, "MEMORY_FILE", ...)` has exited

- **What**: `TestPerTurnAttributionAndPool._build_real_app` (`tests/test_live_direct_action.py:1019-1026`) patches `agent_engine.MEMORY_FILE` only during construction, so `engine.process_prompt_async` -> `self.record_turn("user", ...)` -> `self._save_memory()` writes to the live `config/agent_memory.json` (and leaves `config/.agent_memory.json.<pid>.<tid>.tmp` files on concurrent writes).
- **Where**: `tests/test_live_direct_action.py:2887-3016` (and note `git status --short` shows `config/.agent_memory.json.*.tmp` untracked files).
- **Why**: Unisolated unit tests should not touch repository `config/agent_memory.json` on disk.
- **Suggestion**: Stubbing `engine.process_prompt_async` as recommended in Finding 1 (and/or wrapping the test body in `with patch.object(agent_engine, "MEMORY_FILE", root / "memory.json"):`, matching `test_real_engine_interleaved_brief_and_silent_both_orders` at `line 1132`) prevents any live `config/agent_memory.json` writes.

---

## Verified Claims

- `py_compile` clean on `main.py`, `tchiko/assistant_window.py`, `tests/test_live_direct_action.py` → verified via `.venv/bin/python -m py_compile ...` → **PASS**
- `/tmp/challenge_m3_r8_edge.py` passes Probes 1–6 (including `6A`, `6B`, `6C`) → verified via `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r8_edge.py` → **PASS** (`spoken=[]`, `narrated=[]`)
- `/tmp/challenge_m3_r7_edge.py` & `/tmp/challenge_m3_r6_edge.py` pass → verified via sequential execution → **PASS**
- Leaf-lock safety in `main.py` (`_get_brief_state_lock()`) and `tchiko/assistant_window.py` (`_get_task_seq_lock()`) → verified via code inspection of all lock sites → **PASS**
- `__new__` safety and backward compatibility (`expected_live_turn=None`, `expected_cancel_epoch=None`, non-live `_dispatch_prompt`, fake `tid` callers) → verified via code inspection & `test_probe_6c` subtest `new_without_init` / `non_live_and_fake_tid` → **PASS**
- `antigravity.yaml` SHA-256 unchanged (`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`) → verified via `sha256sum antigravity.yaml` → **PASS**
- Pytest regression suite (`tests/test_live_direct_action.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_live_mode_speed.py tests/test_live_mode.py tests/test_live_mode_enhancements.py -v --tb=short`) → verified via pytest run → **FAIL** (`1 failed, 160 passed, 36 subtests passed`: `test_probe_6c` `OSError: [Errno 39] Directory not empty`)

---

## Adversarial Challenge Summary

**Overall risk assessment**: `MEDIUM` (for test stability / repo-state isolation; `LOW` for production `main.py` & `tchiko/assistant_window.py` code).

- **Challenged assumptions**:
  1. *Does `bound_mode` omitting `completed` check in `_on_tchiko_response_ready` lock block 2 allow any mute or stop-talking leak?* → **Safe.** Lock block 2 checks `_quitting`, `live_mode.is_active is False`, `voice_was_active and not voice_engine.is_active`, `expected_live_turn`, `expected_cancel_epoch`, `stream_cancelled`, `speech_muted`, and `_voice_turn_is_muted_locked`.
  2. *What if `T1` starts at `_live_voice_turn == 0` (`active_turn is None`), `"stop talking"` sets `_voice_zero_turn_muted = True`, and `T2` bumps `_live_voice_turn` to `1` (clearing `_voice_zero_turn_muted`) during `stream.cancel()`?* → **Safe.** Lock block 2 checks `cur_live_turn != entry_live_turn` (`1 != None`) and rejects `T1`.
  3. *What if `TemporaryDirectory` in `test_probe_6c` exits before 552 `process_prompt_async` worker threads finish?* → **Confirmed failure (`OSError: [Errno 39] Directory not empty` on `chat.db`)** when running the 6-file pytest suite!

---

## 2. Logic Chain

1. Direct inspection of `main.py:2070-2267`, `main.py:2513-2519`, and `tchiko/assistant_window.py:86-87, 163-166, 205-235, 645-660, 1357-1495, 1823-1856, 1897-1913` confirms all three M3 R8 defects (`Probe 6A`, `Probe 6B`, `Probe 6C`) are fixed cleanly with strict leaf-lock discipline, `__new__` safety, and backward compatibility.
2. Sequential execution of `py_compile`, `challenge_m3_r8_edge.py`, `challenge_m3_r7_edge.py`, `challenge_m3_r6_edge.py`, and `sha256sum antigravity.yaml` all pass.
3. However, sequential execution of the dispatch pytest command failed (`1 failed, 160 passed`) in `test_probe_6c_late_tool_update_and_bounded_tid_tracking_preserve_non_live_and_new` (`tests/test_live_direct_action.py:2882`) because `bounded_eviction` (`3001-3009`) and `after_complete` (`2909-2918`) trigger 554 real `TchikoAgentEngine.process_prompt_async` worker threads touching `root / "chat.db"` (and unpatched `MEMORY_FILE`) without awaiting them or stubbing `process_prompt_async`.
4. Therefore, `REQUEST_CHANGES` is required to fix `test_probe_6c` in `tests/test_live_direct_action.py` before approval.

---

## 3. Caveats

- No repository files, tests, or `antigravity.yaml` were modified during this review.
- `tests/e2e_live` and the 7 older `/tmp/` scripts were not part of the dispatch command list and were not re-run in this review.

---

## 4. Conclusion

**Verdict: `REQUEST_CHANGES`**

Production changes in `main.py` and `tchiko/assistant_window.py` are solid and pass all edge probes, leaf-lock checks, `__new__` checks, and `py_compile`. Fix the flaky `TemporaryDirectory` / un-stubbed `process_prompt_async` thread race (and unpatched `MEMORY_FILE` window) in `tests/test_live_direct_action.py::TestLiveStreamCancellationAndIsolation::test_probe_6c_late_tool_update_and_bounded_tid_tracking_preserve_non_live_and_new`, then re-run the pytest regression command.

---

## 5. Verification Method

Run sequentially from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. `.venv/bin/python -m py_compile main.py tchiko/assistant_window.py tests/test_live_direct_action.py`
2. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r8_edge.py`
3. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r7_edge.py`
4. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r6_edge.py`
5. `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_live_mode_speed.py tests/test_live_mode.py tests/test_live_mode_enhancements.py -v --tb=short` (must exit `0` across repeated runs; confirm `test_probe_6c` does not spawn un-joined `process_prompt_async` threads or write to `config/agent_memory.json`)
6. `sha256sum antigravity.yaml` (must equal `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`)
