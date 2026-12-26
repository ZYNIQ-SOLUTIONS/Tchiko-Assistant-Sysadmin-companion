# Handoff Report — `explorer_m3_r9_3` (Hard Handoff)

**Summary:** Confirmed `Probe 6C` in `tchiko/assistant_window.py:1766-1792` & `1833-1845` (plus the post-abort discard gap in `1313-1320`, `1345-1349`, `1426-1437`): `_on_tool_update` falls back to unbound `self.on_tool_progress` whenever `_task_tool_callbacks.get(tid)` is `None` after completion or abort cleanup. Designed a `__new__`-safe, bounded-memory (`OrderedDict` capped at `512`) fix using `_get_task_seq_lock()`, `_live_bound_tids`, and `_live_submitted_tids` that preserves non-live `on_tool_progress` and existing `_aborted_live_tids == set()` test invariants 100%.

---

## 1. Observation

### 1.1 `TchikoAssistantWindow` Tool Progress & Task Lifecycle (`tchiko/assistant_window.py`)

1. **`__init__` task state (`tchiko/assistant_window.py:155-161`)**:
   ```python
   self._task_seq = 0
   self._task_seq_lock = threading.Lock()
   self._active_tasks: Dict[int, _ReplyTask] = {}
   self._task_done_callbacks: Dict[int, Callable[[str, str, bool], None]] = {}
   self._aborted_live_tids: set[int] = set()
   self._destroyed = False
   ```
   `_task_tool_callbacks` is not initialized in `__init__`; it is created lazily in `submit_live_prompt_off_gtk` (`1390-1392`) and read via `getattr(self, "_task_tool_callbacks", None)`.

2. **`submit_live_prompt_off_gtk` (`tchiko/assistant_window.py:1361-1461`)**:
   - Registers per-turn `on_response_done` in `self._task_done_callbacks[tid]` (`1385-1388`) and per-turn `on_tool_progress` in `self._task_tool_callbacks[tid]` (`1389-1392`) under `with self._task_seq_lock:`.
   - Defines `_abort_queued_task()` (`1426-1437`): under `with self._task_seq_lock:`, pops `tid` from `_task_done_callbacks` and `_task_tool_callbacks`, adds `tid` to `self._aborted_live_tids`, and queues `GLib.idle_add(self._cleanup_failed_live_task, tid)`.
   - Invokes `self.engine.process_prompt_async(..., on_tool_call=lambda name, args, _id=tid: GLib.idle_add(self._on_tool_update, _id, name, args), on_complete=lambda _full, _id=tid: GLib.idle_add(self._on_response_complete, _id, _full), ...)` (`1444-1457`).

3. **`_on_tool_update` (`tchiko/assistant_window.py:1766-1792`)**:
   ```python
   def _on_tool_update(self, tid: int, name: str, args: str) -> bool:
       if getattr(self, "_destroyed", False):
           return False
       tool_cb: Optional[Callable[[str, str], None]] = None
       tool_callbacks = getattr(self, "_task_tool_callbacks", None)
       aborted = getattr(self, "_aborted_live_tids", None)
       if tool_callbacks is not None or aborted is not None:
           with self._task_seq_lock:
               if aborted is not None and tid in aborted:
                   return False
               if tool_callbacks is not None:
                   tool_cb = tool_callbacks.get(tid)
       task = self._active_tasks.get(tid)
       ...
       self._refresh_multi_status("executing", f"Running {name}…")
       resolved_tool_cb = tool_cb if tool_cb is not None else self.on_tool_progress
       if resolved_tool_cb is not None:
           try:
               resolved_tool_cb(name, args)
           except Exception:
               pass
   ```
   - `self.on_tool_progress` is bound in `main.py:455` to `self._on_agent_tool_progress` (with `turn_entry=None, turn_id=None`, causing `main.py:767-770` to read `getattr(self, "_live_voice_turn", 0)`).

4. **`_on_response_complete` (`tchiko/assistant_window.py:1833-1904`)**:
   - Under `with self._task_seq_lock:` (`1838-1842`), pops `tid` from `_task_done_callbacks` and `_task_tool_callbacks`.
   - Line `1843`: `task = self._active_tasks.pop(tid, None)`; line `1844-1845`: `if task is None: return False`.
   - Because `tid` is popped from `_task_tool_callbacks` and `_active_tasks` with no record that `tid` was live-bound, any subsequent `_on_tool_update(tid, ...)` sees `tool_cb is None` and `tid not in aborted` and falls back to unbound `self.on_tool_progress` (`/tmp/challenge_m3_r8_edge.py:668-705`, `Probe 6C`).

5. **Abort cleanup (`tchiko/assistant_window.py:1313-1320`, `1342-1350`, `1426-1437`)**:
   - `_abort_queued_task()` pops `tid` from `_task_tool_callbacks` and adds `tid` to `_aborted_live_tids`.
   - Shortly thereafter on the GTK main loop, `_attach_live_task_ui` (`1347-1349`) or `_cleanup_failed_live_task` (`1318-1320`) calls `aborted.discard(tid)`.
   - Once `aborted.discard(tid)` runs, `tid` is no longer in `_aborted_live_tids` or `_task_tool_callbacks`; any late `_on_tool_update(tid, ...)` arriving afterwards would likewise fall back to `self.on_tool_progress`.

6. **Destroy cleanup (`tchiko/assistant_window.py:587-616`)**:
   - `_on_live_monitor_destroy` sets `self._destroyed = True`, cancels flush timers, clears `_active_tasks`, and under `self._task_seq_lock` clears `_task_done_callbacks`, `_task_tool_callbacks`, and `_aborted_live_tids`.

7. **Non-live chat path (`_dispatch_prompt`, `tchiko/assistant_window.py:1506-1564`)**:
   - Allocates `tid` under `_task_seq_lock` (`1514-1518`), creates `_ReplyTask` in `_active_tasks[tid]` (`1522`), and passes `on_tool_call=lambda name, args, _id=tid: GLib.idle_add(self._on_tool_update, _id, name, args)` (`1551`) without populating `_task_tool_callbacks` or `_task_done_callbacks`. Relies on `self.on_tool_progress` fallback in `_on_tool_update`.

### 1.2 Other Callbacks (`_on_error`, `_on_stream_chunk`, `_append_token`, `_on_thought_update`, etc.)

1. **No `_on_error` or `_on_stream_chunk` methods exist in `TchikoAssistantWindow`**:
   - Verified via `grep_search` across the repository: `0` matches for `_on_error` and `_on_stream_chunk`.
   - In `tchiko/agent_engine.py:718-723`, exceptions inside `process_prompt_async` invoke `on_state_change("alert")`, `on_token(f"\n⚠️ Error: {exc}\n")`, and `if not completed: on_complete(f"Error: {exc}")` (routed to `_on_response_complete`, which returns `False` at `1844-1845` if `task is None`). Synchronous errors in `submit_live_prompt_off_gtk` / `_dispatch_prompt` invoke `_abort_queued_task()` / `_cleanup_failed_live_task(tid)`.
2. **Token streaming (`tchiko/assistant_window.py:1395-1410`, `1807-1831`, `main.py:2207-2265`)**:
   - `_on_tok_fast` binds `tok_cb = on_response_token if on_response_token is not None else self.on_response_token` in a closure at submission time (no post-completion fallback to `self.on_response_token`). In `main.py:2227-2236`, `_on_agent_response_token` checks `turn_entry.get("completed")`, `stream_cancelled`, `speech_muted`, and `_voice_turn_is_muted_locked`.
   - `_append_token` (`1807-1816`) and `_flush_stream` (`1818-1831`) check `task = self._active_tasks.get(tid); if task is None: return False`.
3. **Completion & other per-`tid` handlers (`tchiko/assistant_window.py:1636-1668`, `1794-1805`, `1833-1904`)**:
   - `_on_response_complete` (`1843-1845`) returns `False` when `task is None` (before line `1888` `resolved_done`), so a duplicate/post-abort `_on_response_complete` never falls back to `self.on_response_done`.
   - `_on_thought_update` (`1639`), `_on_phase_update` (`1649`), `_on_clarification_needed` (`1657`), `_on_experience_event` (`1665`), `_on_engine_state` (`1797`) perform no voice/tool callbacks when `task is None`.

### 1.3 Test Suite Constraints (`__new__`, Fake `tid`s, Cleanup Assertions)

1. **`TchikoAssistantWindow.__new__` tests**:
   - `tests/e2e_live/test_tier1_features.py:1911`, `tests/e2e_live/test_tier2_boundaries.py:1448`, and `tests/e2e_live/test_tier3_pairwise.py:432` instantiate `win = TchikoAssistantWindow.__new__(TchikoAssistantWindow)` without calling `__init__` (no `_task_seq_lock`, `_active_tasks`, `_task_tool_callbacks`, `_aborted_live_tids`, etc.).
   - Using `_get_task_seq_lock()` (modeled on `main.py:185, 1903-1912` `_BRIEF_STATE_INIT_LOCK` / `_get_brief_state_lock()`) and `getattr(self, ...)` in `_on_tool_update`, `_on_response_complete`, `_cleanup_failed_live_task`, `_attach_live_task_ui`, etc. prevents `AttributeError` if any test exercises these methods on a `__new__` instance.
2. **Existing unit/edge test assertions on cleanup state**:
   - `tests/test_live_direct_action.py:2500-2513` and `/tmp/challenge_m3_r8_edge.py:278-297` pump GTK until `not app.assistant_win._active_tasks and not app.assistant_win._aborted_live_tids` and assert:
     - `_active_tasks == {}`
     - `_task_done_callbacks == {}`
     - `getattr(..., "_task_tool_callbacks", {}) == {}`
     - `_aborted_live_tids == set()`
   - Therefore `_aborted_live_tids` MUST continue to be drained by `_attach_live_task_ui` and `_cleanup_failed_live_task` rather than used for long-term retired-`tid` tracking.
3. **`tests/test_gtk_responsiveness.py:317, 365, 399` and direct fake-`tid` callers**:
   - `test_gtk_responsiveness.py` calls `submit_live_prompt_off_gtk(..., from_voice=True, live_direct=True)` without passing `on_tool_progress` (`None`).
   - Direct non-live calls like `_on_tool_update(999, "run_bash", "ls")` with fake `tid`s (not submitted via `submit_live_prompt_off_gtk` and never in `_task_tool_callbacks`) must still invoke `self.on_tool_progress`.

---

## 2. Logic Chain

1. From **Obs 1.1.3–1.1.5**, `_on_tool_update` currently relies solely on `_aborted_live_tids` (which is temporary and drained on cleanup) and `_task_tool_callbacks.get(tid)` (which is popped on completion/abort). Once a live-bound task completes or finishes abort cleanup, `_on_tool_update` sees `tool_cb is None` and `tid not in aborted` and falls through to `self.on_tool_progress`, triggering `Probe 6C`.
2. From **Obs 1.2**, `_on_tool_update` is the only callback handler in `TchikoAssistantWindow` with a post-completion/post-abort fallback leak; `_on_response_complete` already gates `resolved_done` behind `if task is None: return False`, token callbacks bind `tok_cb` in a closure and gate on `task is None` / `turn_entry`, and no `_on_error` / `_on_stream_chunk` handlers exist.
3. From **Obs 1.3.2**, retired live `tid`s cannot be retained in `_aborted_live_tids` because existing tests assert `_aborted_live_tids == set()`. A separate bounded structure is required.
4. Tracking two `OrderedDict[int, bool]` structures capped at `_MAX_TRACKED_LIVE_TIDS = 512` (with FIFO eviction via `popitem(last=False)`) under `_get_task_seq_lock()`:
   - `_live_bound_tids`: records every `tid` that either had an explicit `on_tool_progress` registered in `_task_tool_callbacks` (at submission or if injected manually) or came from `submit_live_prompt_off_gtk` and subsequently completed/aborted.
   - `_live_submitted_tids`: tracks in-flight `tid`s from `submit_live_prompt_off_gtk` where `on_tool_progress is None`, moving them into `_live_bound_tids` on `_on_response_complete`, `_abort_queued_task`, or `_cleanup_failed_live_task`.
   This guarantees:
   - Live-bound `tid`s (with `on_tool_progress`) **never** fall back to `self.on_tool_progress` (before attach, while active, after complete, or after abort).
   - Live `tid`s without `on_tool_progress` preserve active behavior if needed, then never fall back after complete/abort.
   - Non-live `_dispatch_prompt` tasks and direct fake-`tid` calls to `_on_tool_update` are **never** added to `_live_submitted_tids` or `_live_bound_tids`, preserving non-live `on_tool_progress` 100%.
   - Returning `False` early in `_on_tool_update` when `tool_cb is None and tid in _live_bound_tids` also prevents a stale completed/aborted live task from overwriting a newer active task's status chip/status bar (`_refresh_multi_status`).
   - Memory is strictly `O(1)`-bounded (`<= 512` ints) over arbitrarily long sessions and cleared in `_on_live_monitor_destroy`.
   - `_get_task_seq_lock()` + `getattr` guards preserve 100% `__new__` compatibility.

---

## 3. Caveats

- Read-only investigation: no files in the repository were modified and no tests were executed by this explorer (`challenger_m3_r8_1/handoff.md` and `/tmp/challenge_m3_r8_edge.py` were inspected directly).
- If a session ran >512 subsequent live tasks *between* task `T1` completing and a rogue GTK idle callback for `T1` firing, `T1`'s `tid` would have been FIFO-evicted from `_live_bound_tids` (negligible in practice since GTK idle callbacks drain within milliseconds, and `512` can be raised if desired).
- In `_on_tool_update`, returning `False` when `tool_cb is None and suppress_unbound_fallback` also skips `_append_activity("tool", ...)` and `_refresh_multi_status(...)` for that late stale callback (matching `_aborted_live_tids` at line `1775`). If a hypothetical test ever expected `_append_activity` to still run for a completed live task, one would instead set `resolved_tool_cb = None` and skip `_refresh_multi_status` when `task is None`; however, suppressing the stale callback outright (returning `False`) is cleaner and avoids polluting the Activity log and active task status bar.

---

## 4. Conclusion & Proposed Fix (`tchiko/assistant_window.py`)

Apply the following localized changes in `tchiko/assistant_window.py` (exact line numbers from current file):

1. **Imports & constants (`lines 19, 84`)**:
   - Import `OrderedDict` from `collections`.
   - Add module-level `_MAX_TRACKED_LIVE_TIDS = 512` and `_TASK_SEQ_INIT_LOCK = threading.Lock()`.

2. **`__init__` (`lines 155-161`) & helpers on `TchikoAssistantWindow` (right after `__init__` or before `_cleanup_failed_live_task`)**:
   - Initialize in `__init__`:
     ```python
     self._task_tool_callbacks: Dict[int, Callable[[str, str], None]] = {}
     self._live_submitted_tids: OrderedDict[int, bool] = OrderedDict()
     self._live_bound_tids: OrderedDict[int, bool] = OrderedDict()
     ```
   - Add `__new__`-safe lock & bounded-tracking helpers:
     ```python
     def _get_task_seq_lock(self) -> threading.Lock:
         lock = getattr(self, "_task_seq_lock", None)
         if lock is not None:
             return lock
         with _TASK_SEQ_INIT_LOCK:
             lock = getattr(self, "_task_seq_lock", None)
             if lock is None:
                 lock = threading.Lock()
                 self._task_seq_lock = lock
             return lock

     @staticmethod
     def _record_bounded_tid(store: OrderedDict[int, bool], tid: int) -> None:
         store[tid] = True
         store.move_to_end(tid)
         while len(store) > _MAX_TRACKED_LIVE_TIDS:
             store.popitem(last=False)

     def _mark_live_submitted_tid_locked(self, tid: int) -> None:
         submitted = getattr(self, "_live_submitted_tids", None)
         if submitted is None:
             submitted = OrderedDict()
             self._live_submitted_tids = submitted
         self._record_bounded_tid(submitted, tid)

     def _mark_live_bound_tid_locked(self, tid: int) -> None:
         bound = getattr(self, "_live_bound_tids", None)
         if bound is None:
             bound = OrderedDict()
             self._live_bound_tids = bound
         self._record_bounded_tid(bound, tid)
     ```

3. **Replace all `self._task_seq_lock` uses (`lines 607, 1314, 1345, 1380, 1427, 1514, 1773, 1838`) with `self._get_task_seq_lock()`**.

4. **`_on_live_monitor_destroy` (`lines 607-616`)**:
   - Under `with self._get_task_seq_lock():`, also clear `_live_submitted_tids` and `_live_bound_tids` via `getattr`.

5. **`submit_live_prompt_off_gtk` (`lines 1380-1394` & `_abort_queued_task` `1426-1437`)**:
   - Under `with self._get_task_seq_lock():` (`1380`):
     - If `on_tool_progress is not None`: store `self._task_tool_callbacks[tid] = on_tool_progress` AND call `self._mark_live_bound_tid_locked(tid)`.
     - Else: call `self._mark_live_submitted_tid_locked(tid)`.
   - In `_abort_queued_task()` (`1427-1437`):
     ```python
     with self._get_task_seq_lock():
         task_callbacks = getattr(self, "_task_done_callbacks", None)
         if task_callbacks is not None:
             task_callbacks.pop(tid, None)
         tool_callbacks = getattr(self, "_task_tool_callbacks", None)
         popped_tool_cb = tool_callbacks.pop(tid, None) if tool_callbacks is not None else None
         live_submitted = getattr(self, "_live_submitted_tids", None)
         was_live_submitted = bool(live_submitted.pop(tid, False)) if live_submitted is not None else False
         if popped_tool_cb is not None or was_live_submitted:
             self._mark_live_bound_tid_locked(tid)
         if not hasattr(self, "_aborted_live_tids"):
             self._aborted_live_tids = set()
         self._aborted_live_tids.add(tid)
     ```

6. **`_cleanup_failed_live_task` (`lines 1313-1321`)**:
   ```python
   with self._get_task_seq_lock():
       task_callbacks = getattr(self, "_task_done_callbacks", None)
       if task_callbacks is not None:
           task_callbacks.pop(tid, None)
       tool_callbacks = getattr(self, "_task_tool_callbacks", None)
       popped_tool_cb = tool_callbacks.pop(tid, None) if tool_callbacks is not None else None
       live_submitted = getattr(self, "_live_submitted_tids", None)
       was_live_submitted = bool(live_submitted.pop(tid, False)) if live_submitted is not None else False
       if popped_tool_cb is not None or was_live_submitted:
           self._mark_live_bound_tid_locked(tid)
       aborted = getattr(self, "_aborted_live_tids", None)
       if aborted is not None:
           aborted.discard(tid)
   active_tasks = getattr(self, "_active_tasks", None)
   task = active_tasks.pop(tid, None) if active_tasks is not None else None
   ```

7. **`_on_response_complete` (`lines 1833-1845`)**:
   ```python
   done_cb: Optional[Callable[[str, str, bool], None]] = None
   task_callbacks = getattr(self, "_task_done_callbacks", None)
   tool_callbacks = getattr(self, "_task_tool_callbacks", None)
   live_submitted = getattr(self, "_live_submitted_tids", None)
   if task_callbacks is not None or tool_callbacks is not None or live_submitted is not None:
       with self._get_task_seq_lock():
           if task_callbacks is not None:
               done_cb = task_callbacks.pop(tid, None)
           popped_tool_cb = tool_callbacks.pop(tid, None) if tool_callbacks is not None else None
           was_live_submitted = bool(live_submitted.pop(tid, False)) if live_submitted is not None else False
           if popped_tool_cb is not None or was_live_submitted:
               self._mark_live_bound_tid_locked(tid)
   active_tasks = getattr(self, "_active_tasks", None)
   task = active_tasks.pop(tid, None) if active_tasks is not None else None
   if task is None:
       return False
   ```

8. **`_on_tool_update` (`lines 1766-1792`)**:
   ```python
   def _on_tool_update(self, tid: int, name: str, args: str) -> bool:
       if getattr(self, "_destroyed", False):
           return False
       tool_cb: Optional[Callable[[str, str], None]] = None
       suppress_unbound_fallback = False
       tool_callbacks = getattr(self, "_task_tool_callbacks", None)
       aborted = getattr(self, "_aborted_live_tids", None)
       live_bound = getattr(self, "_live_bound_tids", None)
       if tool_callbacks is not None or aborted is not None or live_bound is not None:
           with self._get_task_seq_lock():
               if aborted is not None and tid in aborted:
                   return False
               if tool_callbacks is not None:
                   tool_cb = tool_callbacks.get(tid)
               if tool_cb is None and live_bound is not None and tid in live_bound:
                   suppress_unbound_fallback = True
       if tool_cb is None and suppress_unbound_fallback:
           return False
       active_tasks = getattr(self, "_active_tasks", None)
       task = active_tasks.get(tid) if active_tasks is not None else None
       if task is not None:
           task.tools += 1
       self._append_activity("tool", f"{name}  {args}")
       self._set_task_chip(task, f"Running {name}…")
       self._refresh_multi_status("executing", f"Running {name}…")
       resolved_tool_cb = tool_cb if tool_cb is not None else getattr(self, "on_tool_progress", None)
       if resolved_tool_cb is not None:
           try:
               resolved_tool_cb(name, args)
           except Exception:
               pass
       if task is not None and not task.tokens:
           self._mirror_to_bubble(f"*Running `{name}`…*")
       return False
   ```

---

## 5. Verification Method

After applying the fix in `tchiko/assistant_window.py` (and regression unit tests in `tests/test_live_direct_action.py`):

1. `py_compile` check:
   `.venv/bin/python -m py_compile tchiko/assistant_window.py`
2. Verify `Probe 6C` (along with the rest of `/tmp/challenge_m3_r8_edge.py` once `6A`/`6B` are also fixed):
   `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r8_edge.py`
   (Specifically `Probe 6C` must report `narrated=[]`.)
3. Run unit & responsiveness suites:
   `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_live_mode_speed.py -v --tb=short`
4. Verify E2E `__new__` tests remain green:
   `.venv/bin/python -m pytest tests/e2e_live/test_tier1_features.py -k test_t1_f15_04 tests/e2e_live/test_tier2_boundaries.py -k test_t2_f15_04 tests/e2e_live/test_tier3_pairwise.py -k test_t3_18 -v --tb=short`
5. Add/run targeted checks verifying:
   - Late `_on_tool_update(tid1, ...)` after `_on_response_complete(tid1)` AND after `_abort_queued_task()` + `_cleanup_failed_live_task(tid1)` does not invoke `self.on_tool_progress`.
   - Non-live `_dispatch_prompt` and direct fake-`tid` `_on_tool_update(999, ...)` still invoke `self.on_tool_progress`.
   - `TchikoAssistantWindow.__new__(TchikoAssistantWindow)` with `_task_tool_callbacks = {1: cb}` (no `__init__`) works cleanly across `_on_tool_update` / `_on_response_complete`.
   - Submitting `> 512` live tasks keeps `len(_live_bound_tids) <= 512` and `len(_live_submitted_tids) <= 512`.
6. Confirm `antigravity.yaml` integrity:
   `sha256sum antigravity.yaml` == `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`
