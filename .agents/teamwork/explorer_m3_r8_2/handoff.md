# Handoff Report — `explorer_m3_r8_2` (Hard Handoff)

**Core Summary**: The `[LOW]` pre-submit TOCTOU in `main.py:1374-1429` (`Probe 3` `between_aborted_check_and_submit`) is cleanly closed by adding `should_abort: Optional[Callable[[], bool]] = None` to `TchikoAssistantWindow.submit_live_prompt_off_gtk` (`tchiko/assistant_window.py:1355-1446`) gated via `_callable_accepts_kwargs`, rolling back in `main.py` on `res is False or getattr(assistant_win, "_destroyed", False) or (res is None and _should_abort_submit())` (preserving `None`-returning test mocks), and re-checking `_should_abort_submit()` right before `submit_inline_prompt` and `engine.process_prompt_async`. In addition, capturing and cancelling any late `extra_stream` outside `_get_brief_state_lock()` in `_on_live_mode_state("off")` (`main.py:813-836`) resolves `reviewer_m3_r7_1`'s minor caveat.

---

## 1. Observation

### 1.1 Pre-Submit TOCTOU in `main.py:1374-1429`
- In `_dispatch_live_prompt_to_agent` (`main.py:1374-1380`), `aborted` is checked under `with self._get_brief_state_lock():`:
  ```python
  with self._get_brief_state_lock():
      aborted = bool(
          turn_entry.get("completed")
          or getattr(getattr(self, "live_mode", None), "is_active", True) is False
      )
  if aborted:
      return
  ```
- After releasing `_get_brief_state_lock()` at line `1378`, three dispatch branches run without re-checking `aborted`:
  1. `off_gtk_submit` (`main.py:1386-1407`): checks `_destroyed`, calls `_callable_accepts_kwargs(off_gtk_submit, "on_response_token", "on_response_done", "on_tchiko_response")` (`inspect.signature`), invokes `off_gtk_submit(...)`, and sets `dispatched = True` unless `res is False or getattr(assistant_win, "_destroyed", False)`.
  2. `elif assistant_win is not None:` (`main.py:1408-1414`): calls `self.GLib.idle_add(assistant_win.submit_inline_prompt, transcript, True)`.
  3. `else:` (`main.py:1415-1429`): checks `_callable_accepts_kwargs(self.engine.process_prompt_async, "on_tchiko_response")` and invokes `self.engine.process_prompt_async(...)` with no abort re-check after line `1378`.
- Note that `aborted` intentionally checks ONLY `turn_entry.get("completed") or live_mode.is_active is False` (not `not self._live_turn_is_current(turn_id)`), because `2B` supersede (`T2` superseding already-registered `T1`) must still execute `T1` on the engine while suppressing `T1`'s stream/speech.

### 1.2 `TchikoAssistantWindow.submit_live_prompt_off_gtk` (`tchiko/assistant_window.py:1355-1446`)
- Currently accepts `(self, prompt, *, from_voice=True, live_direct=True, on_response_token=None, on_response_done=None, on_tchiko_response=None) -> Optional[int]`.
- At `1366-1367` and `1373-1374`, it checks `getattr(self, "_destroyed", False)` and returns `None` before allocating `tid` or queueing `GLib.idle_add(self._attach_live_task_ui, ...)`.
- Under `with self._task_seq_lock:` (`1372-1381`), it increments `self._task_seq`, stores `self._task_done_callbacks[tid] = on_response_done`, and queues `GLib.idle_add(self._attach_live_task_ui, tid, cmd, bool(from_voice), ts)` first to preserve GTK FIFO ordering (`tests/test_gtk_responsiveness.py:328-380`).
- Lines `1400-1412` run `inspect.signature(self.engine.process_prompt_async)` to check `on_tchiko_response`.
- Lines `1414-1426` define `_abort_queued_task()` (which under `self._task_seq_lock` pops `tid` from `_task_done_callbacks`, adds `tid` to `_aborted_live_tids`, and queues `GLib.idle_add(self._cleanup_failed_live_task, tid)`) and check `if getattr(self, "_destroyed", False): _abort_queued_task(); return None` right before `self.engine.process_prompt_async(...)` (`1429`).
- On exception in `process_prompt_async(...)` (`1443-1445`), `_abort_queued_task()` runs and re-raises; on success (`1446`), `tid` (`int >= 1`) is returned.

### 1.3 `Probe 3` (`/tmp/challenge_m3_r7_edge.py:397-507`), `4A`/`4B` (`/tmp/challenge_m3_r6_edge.py:887-980`), and Existing Tests
- In `/tmp/challenge_m3_r7_edge.py:449-456`, `Probe 3` (`between_aborted_check_and_submit`) wraps `app.assistant_win.submit_live_prompt_off_gtk` with `_hook_submit(*a, **kw)`:
  - `_hook_submit` uses `**kw`, so `_callable_accepts_kwargs(_hook_submit, ...)` returns `True` and forwards `should_abort=_should_abort_submit` into `orig_submit(*a, **kw)`.
  - `_hook_submit` blocks on `release.wait(timeout=3.0)`, the test sets `app.live_mode.is_active = False` and calls `app._on_live_mode_state("off", "Stopped")`, then releases `_hook_submit`.
  - Without `should_abort`, `orig_submit` executes `engine._handle_prompt` (`handled=['give me a brief on disk usage']`, failing `Probe 3`).
- In `/tmp/challenge_m3_r6_edge.py:891-980`:
  - `4A` raises `RuntimeError("engine exploded")` from `engine.process_prompt_async` inside `_dispatch_live_prompt_to_agent`, verifying `_active_tasks == {}`, `_task_done_callbacks == {}`, `_aborted_live_tids == set()`, `_voice_turns == []`, `streams[0].cancelled`, `_active_voice_stream is None`, `busy_calls[-1] is False`.
  - `4B` hooks `assistant_window.inspect.signature` to call `app.assistant_win.destroy()` mid-`submit_live_prompt_off_gtk`, verifying `submit_live_prompt_off_gtk` returns `None` and cleans up `_active_tasks`, `_task_done_callbacks`, `_aborted_live_tids`.
- In existing tests, multiple `submit_live_prompt_off_gtk` stubs return `None` when **not** aborted:
  - `tests/test_live_direct_action.py:419-423`: `lambda prompt, from_voice=True, live_direct=True: off_gtk_calls.append(...)` (3 args, returns `None`).
  - `tests/test_live_direct_action.py:643-658`: `lambda *_a, **_k: None` (accepts `**kwargs`, returns `None`; expects `_pending_brief_prompts` to stay bounded at `<= 8`, not unconditionally rolled back).
  - `/tmp/challenge_m3_r2_extra.py:79-99` and `/tmp/challenge_m3_r2_probes.py:278-282`: `lambda *_a, **_k: None` expects `dispatched = True` when Live Mode is active.
  - `tests/test_gtk_responsiveness.py:317,365,399`: calls `chat.submit_live_prompt_off_gtk(...)` directly without `should_abort`.

### 1.4 `reviewer_m3_r7_1` Minor Caveat (`main.py:809-846`)
- `_on_live_mode_state("off" | "" | "stopped")` calls `self._cancel_active_voice_stream(mute_pending=True)` at `main.py:813`, which acquires and releases `_get_brief_state_lock()` (`779-802`) and cancels `stream` outside the lock (`803-807`).
- Then line `814` re-acquires `_get_brief_state_lock()`, and line `830` sets `self._active_voice_stream = None` and `self._active_voice_stream_turn_id = None` without capturing/cancelling any stream assigned to `self._active_voice_stream` in the gap between line `803` and line `814` (unlike `quit()` at `main.py:2263-2275`).

---

## 2. Logic Chain

1. **Why `res is None` alone cannot trigger rollback in `main.py:1405` (Obs 1.3)**:
   Because `tests/test_live_direct_action.py:419,643`, `/tmp/challenge_m3_r2_extra.py:79`, and `/tmp/challenge_m3_r2_probes.py:278` stub `submit_live_prompt_off_gtk` to return `None` on successful mock dispatch, changing `main.py:1405` to `if res is None:` would silently roll back mocked dispatches. Instead, checking `res is False or getattr(assistant_win, "_destroyed", False) or (res is None and _should_abort_submit())` distinguishes a real abort (`res is None` while `_should_abort_submit()` is `True`) from a `None`-returning mock (`_should_abort_submit()` is `False`).
2. **Why `should_abort` must be checked twice in `submit_live_prompt_off_gtk`, and strictly outside `_task_seq_lock` (Obs 1.1, 1.2)**:
   - Checking `should_abort()` at entry (`1368`) before `_task_seq_lock` short-circuits immediately when `_on_live_mode_state("off")` fired right before `submit_live_prompt_off_gtk` (e.g. `Probe 3` `between_aborted_check_and_submit` blocking in `_hook_submit`), avoiding `_task_seq` increment, `_task_done_callbacks` entry, and `GLib.idle_add(_attach_live_task_ui, ...)`.
   - Checking `should_abort()` a second time inside `try:` right before `self.engine.process_prompt_async(...)` (`1424`) closes the window between `_task_seq_lock` release (`1381`) and `process_prompt_async` (`1429`) (e.g., during `inspect.signature` at `1406`, analogous to `4B`), calling `_abort_queued_task()` to clean up `_task_done_callbacks`, `_aborted_live_tids`, and `_active_tasks` and returning `None`.
   - Keeping `should_abort()` (which acquires `self._get_brief_state_lock()`) outside `self._task_seq_lock` preserves strict leaf-lock discipline on both locks (zero lock nesting / deadlock risk).
   - Wrapping `1424-1442` inside `try: ... except Exception: _abort_queued_task(); raise` ensures even an exception in `should_abort()` cleans up `tid`.
3. **Why `_callable_accepts_kwargs(off_gtk_submit, "should_abort")` and pre-call checks in all 3 branches close the remaining gaps (Obs 1.1, 1.3)**:
   - Gating `should_abort` with `_callable_accepts_kwargs(off_gtk_submit, "should_abort")` preserves compatibility with 3-arg stubs (`tests/test_live_direct_action.py:419`).
   - Re-checking `_should_abort_submit()` right before calling `off_gtk_submit(...)` (after `_callable_accepts_kwargs`), right before `self.GLib.idle_add(assistant_win.submit_inline_prompt, ...)` in `elif assistant_win is not None:`, and right before `self.engine.process_prompt_async(...)` in `else:` closes pre-call TOCTOU across all 3 branches while leaving `_pre_dispatch_event` (`1382`) intact.
4. **Why `Probe 3` passes for both `off_gtk_submit` timing windows (Obs 1.1–1.3)**:
   - **Window A (`_on_live_mode_state("off")` fires before `orig_submit`, as in `Probe 3` `_hook_submit`)**: `orig_submit` checks `should_abort()` at `1368` -> returns `None` immediately (`engine._handle_prompt` never runs); `main.py` sees `res is None and _should_abort_submit()` -> returns without setting `dispatched = True` -> `finally:` rolls back `turn_entry`, cancels `turn_stream`, clears `_active_voice_stream` / `_ack_cancel_event`, and calls `set_agent_busy(False)`.
   - **Window B (`_on_live_mode_state("off")` fires inside `orig_submit` before `process_prompt_async`)**: `orig_submit` checks `should_abort()` at `1424` -> calls `_abort_queued_task()` (`_task_done_callbacks.pop(tid)`, `_aborted_live_tids.add(tid)`, `GLib.idle_add(_cleanup_failed_live_task, tid)`) and returns `None`; `main.py` rolls back via `finally:`, and GTK idle drain leaves `_active_tasks == {}`, `_task_done_callbacks == {}`, `_aborted_live_tids == set()`.
5. **Why `reviewer_m3_r7_1`'s caveat is resolved cleanly (Obs 1.4)**:
   - Capturing `extra_stream = getattr(self, "_active_voice_stream", None)` inside `with self._get_brief_state_lock():` before `self._active_voice_stream = None` (`main.py:830`) and calling `extra_stream.cancel()` outside the lock mirrors `quit()` (`2263-2275`) and preserves leaf-lock discipline and `TchikoApplication.__new__` safety.

---

## 3. Proposed Changes (Before -> After Snippets)

### Change 1: `tchiko/assistant_window.py` (`1355-1446`)
```python
# Before (1355-1370):
    def submit_live_prompt_off_gtk(
        self,
        prompt: str,
        *,
        from_voice: bool = True,
        live_direct: bool = True,
        on_response_token: Optional[Callable[[int, str, bool], None]] = None,
        on_response_done: Optional[Callable[[str, str, bool], None]] = None,
        on_tchiko_response: Optional[Callable[[Any], None]] = None,
    ) -> Optional[int]:
        """Dispatch a live voice prompt to the engine immediately off the GTK main thread."""
        if getattr(self, "_destroyed", False):
            return None

# After:
    def submit_live_prompt_off_gtk(
        self,
        prompt: str,
        *,
        from_voice: bool = True,
        live_direct: bool = True,
        on_response_token: Optional[Callable[[int, str, bool], None]] = None,
        on_response_done: Optional[Callable[[str, str, bool], None]] = None,
        on_tchiko_response: Optional[Callable[[Any], None]] = None,
        should_abort: Optional[Callable[[], bool]] = None,
    ) -> Optional[int]:
        """Dispatch a live voice prompt to the engine immediately off the GTK main thread."""
        if getattr(self, "_destroyed", False) or (should_abort is not None and should_abort()):
            return None
```
And at lines `1424-1445`:
```python
# Before (1424-1446):
        if getattr(self, "_destroyed", False):
            _abort_queued_task()
            return None

        try:
            self.engine.process_prompt_async(
                ...
            )
        except Exception:
            _abort_queued_task()
            raise
        return tid

# After:
        try:
            if getattr(self, "_destroyed", False) or (should_abort is not None and should_abort()):
                _abort_queued_task()
                return None

            self.engine.process_prompt_async(
                ...
            )
        except Exception:
            _abort_queued_task()
            raise
        return tid
```

### Change 2: `main.py` (`1374-1429`)
```python
# Before (1374-1429):
                with self._get_brief_state_lock():
                    aborted = bool(
                        turn_entry.get("completed")
                        or getattr(getattr(self, "live_mode", None), "is_active", True) is False
                    )
                if aborted:
                    return

                if _pre_dispatch_event is not None:
                    _pre_dispatch_event.set()

                off_gtk_submit = getattr(assistant_win, "submit_live_prompt_off_gtk", None)
                if callable(off_gtk_submit):
                    if getattr(assistant_win, "_destroyed", False):
                        return
                    if _callable_accepts_kwargs(
                        off_gtk_submit, "on_response_token", "on_response_done", "on_tchiko_response"
                    ):
                        res = off_gtk_submit(
                            transcript,
                            from_voice=True,
                            live_direct=live_direct,
                            on_response_token=_turn_on_token,
                            on_response_done=_turn_on_done,
                            on_tchiko_response=_turn_on_tchiko_resp,
                        )
                        if isinstance(res, int) and not isinstance(res, bool):
                            with self._get_brief_state_lock():
                                turn_entry["win_tid"] = res
                    else:
                        res = off_gtk_submit(transcript, from_voice=True, live_direct=live_direct)
                    if res is False or getattr(assistant_win, "_destroyed", False):
                        return
                    dispatched = True
                elif assistant_win is not None:
                    if getattr(assistant_win, "_destroyed", False):
                        return
                    self.GLib.idle_add(assistant_win.submit_inline_prompt, transcript, True)
                    if getattr(assistant_win, "_destroyed", False):
                        return
                    dispatched = True
                else:
                    extra_kwargs: dict[str, Any] = {}
                    if _callable_accepts_kwargs(self.engine.process_prompt_async, "on_tchiko_response"):
                        extra_kwargs["on_tchiko_response"] = _turn_on_tchiko_resp
                    self.engine.process_prompt_async(
                        ...
                    )
                    dispatched = True

# After:
                def _should_abort_submit() -> bool:
                    with self._get_brief_state_lock():
                        return bool(
                            turn_entry.get("completed")
                            or getattr(getattr(self, "live_mode", None), "is_active", True) is False
                        )

                if _should_abort_submit():
                    return

                if _pre_dispatch_event is not None:
                    _pre_dispatch_event.set()

                off_gtk_submit = getattr(assistant_win, "submit_live_prompt_off_gtk", None)
                if callable(off_gtk_submit):
                    if getattr(assistant_win, "_destroyed", False) or _should_abort_submit():
                        return
                    accepts_callbacks = _callable_accepts_kwargs(
                        off_gtk_submit, "on_response_token", "on_response_done", "on_tchiko_response"
                    )
                    accepts_abort = _callable_accepts_kwargs(off_gtk_submit, "should_abort")
                    if getattr(assistant_win, "_destroyed", False) or _should_abort_submit():
                        return
                    if accepts_callbacks:
                        submit_kwargs: dict[str, Any] = {
                            "from_voice": True,
                            "live_direct": live_direct,
                            "on_response_token": _turn_on_token,
                            "on_response_done": _turn_on_done,
                            "on_tchiko_response": _turn_on_tchiko_resp,
                        }
                        if accepts_abort:
                            submit_kwargs["should_abort"] = _should_abort_submit
                        res = off_gtk_submit(transcript, **submit_kwargs)
                        if isinstance(res, int) and not isinstance(res, bool):
                            with self._get_brief_state_lock():
                                turn_entry["win_tid"] = res
                    else:
                        if accepts_abort:
                            res = off_gtk_submit(
                                transcript,
                                from_voice=True,
                                live_direct=live_direct,
                                should_abort=_should_abort_submit,
                            )
                        else:
                            res = off_gtk_submit(transcript, from_voice=True, live_direct=live_direct)
                    if (
                        res is False
                        or getattr(assistant_win, "_destroyed", False)
                        or (res is None and _should_abort_submit())
                    ):
                        return
                    dispatched = True
                elif assistant_win is not None:
                    if getattr(assistant_win, "_destroyed", False) or _should_abort_submit():
                        return
                    self.GLib.idle_add(assistant_win.submit_inline_prompt, transcript, True)
                    if getattr(assistant_win, "_destroyed", False):
                        return
                    dispatched = True
                else:
                    extra_kwargs: dict[str, Any] = {}
                    if _callable_accepts_kwargs(self.engine.process_prompt_async, "on_tchiko_response"):
                        extra_kwargs["on_tchiko_response"] = _turn_on_tchiko_resp
                    if _should_abort_submit():
                        return
                    self.engine.process_prompt_async(
                        ...
                    )
                    dispatched = True
```

### Change 3: `main.py` (`813-842`, `reviewer_m3_r7_1` minor caveat)
```python
# Before (813-837):
            self._cancel_active_voice_stream(mute_pending=True)
            with self._get_brief_state_lock():
                ...
                self._active_voice_stream = None
                self._active_voice_stream_turn_id = None
                ...
            ve = getattr(self, "voice_engine", None)

# After:
            self._cancel_active_voice_stream(mute_pending=True)
            extra_stream = None
            with self._get_brief_state_lock():
                ...
                extra_stream = getattr(self, "_active_voice_stream", None)
                self._active_voice_stream = None
                self._active_voice_stream_turn_id = None
                ...
            if extra_stream is not None:
                try:
                    extra_stream.cancel()
                except Exception:
                    pass
            ve = getattr(self, "voice_engine", None)
```

---

## 4. Caveats

- **No repository files were modified** during this read-only exploration.
- **Unavoidable post-dispatch boundary**: Once `self.engine.process_prompt_async(...)` is entered (`assistant_window.py:1429` or `main.py:1419`), any subsequent `_on_live_mode_state("off")` cannot prevent the engine call from starting (that is post-submit, not pre-submit); `_on_live_mode_state("off")` still suppresses all stream/speech output for that turn.
- **Minor pre-existing note in `_cleanup_failed_live_task` (`tchiko/assistant_window.py:1333`)**: `self._refresh_multi_status("idle", "Ready")` sets status to `"idle"` if `len(self._active_tasks) == 1` (another unrelated task running), whereas `"executing", "Working…"` would preserve active-task status when `n == 1` and still show `"idle", "Ready"` when `n == 0`. Left out of scope unless desired.
- **`elif assistant_win is not None:` (`main.py:1408-1414`)**: `GLib.idle_add(assistant_win.submit_inline_prompt, transcript, True)` is used only by `SimpleNamespace` test mocks (real `TchikoAssistantWindow` uses `submit_live_prompt_off_gtk`). Checking `_should_abort_submit()` right before `idle_add` closes the pre-`idle_add` gap without altering `GLib.idle_add` call arguments.

---

## 5. Conclusion

The `[LOW]` pre-submit TOCTOU defect in `main.py:1374-1429` / `tchiko/assistant_window.py:1355-1446` and `reviewer_m3_r7_1`'s minor caveat in `main.py:813-836` have a clean, lock-safe, 100% backward-compatible fix ready for implementation in `main.py`, `tchiko/assistant_window.py`, and `tests/test_live_direct_action.py`.

---

## 6. Verification Method

After applying Changes 1–3 and adding regression unit tests in `tests/test_live_direct_action.py` (covering `Probe 3` pre-`off_gtk_submit` and mid-`submit_live_prompt_off_gtk` aborts, `else:` pre-`process_prompt_async` abort, `None`-returning mock backward compatibility, and `_on_live_mode_state("off")` late `extra_stream` cancel):
1. `py_compile`:
   `.venv/bin/python -m py_compile main.py tchiko/assistant_window.py tests/test_live_direct_action.py`
2. M3 R7 & R6 adversarial probes (combined with the `Probe 7` fix from sibling explorer):
   `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r7_edge.py` (expect `Probe 3` `between_aborted_check_and_submit` to pass with `handled=[]`)
   `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r6_edge.py` (expect `ALL M3 R6 EDGE PROBES PASSED`)
3. Core unit suites:
   `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_live_mode_speed.py -v --tb=short`
4. `antigravity.yaml` integrity:
   `sha256sum antigravity.yaml` must equal `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.

**Invalidation conditions**: Invalidated if any `None`-returning mock (`tests/test_live_direct_action.py:419,643`, `/tmp/challenge_m3_r2_extra.py:79`) rolls back when Live Mode is active, if `_task_seq_lock` is held across `_should_abort_submit()`, or if `antigravity.yaml` SHA-256 changes.
