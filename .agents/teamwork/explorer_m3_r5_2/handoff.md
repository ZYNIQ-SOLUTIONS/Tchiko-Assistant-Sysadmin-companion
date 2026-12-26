# Handoff Report — `explorer_m3_r5_2` (Hard Handoff)

**Summary:** `TchikoAssistantWindow.submit_live_prompt_off_gtk` (`tchiko/assistant_window.py:1308-1350`) can cleanly support per-turn attribution by returning `Optional[int]` (`tid`) and accepting optional keyword-only per-turn `on_response_token`, `on_response_done`, and `on_tchiko_response` callbacks—storing `on_response_done` in a lock-protected `_task_done_callbacks[tid]` map (preserving `_attach_live_task_ui`'s 4-arg signature and `on_response_done`'s 3-arg signature) and forwarding `on_tchiko_response` to `self.engine.process_prompt_async` only when `inspect.signature` confirms support—while `main.py` checks `inspect.signature(off_gtk_submit)` so every existing caller, `SimpleNamespace` mock, `FakeWindow`, and `/tmp/` stress script continues to work 100% identically.

---

## 1. Observation

### 1.1 `tchiko/assistant_window.py` Current Implementation & Guards
- **Constructor & task state (`tchiko/assistant_window.py:121-158`)**:
  - Window-level callbacks are stored at lines `130-144`:
    - `self.on_response_done: Optional[Callable[[str, str, bool], None]]` (`line 130, 142`) — strictly 3 args `(prompt, full_raw, from_voice)`.
    - `self.on_tool_progress: Optional[Callable[[str, str], None]]` (`line 131, 143`).
    - `self.on_response_token: Optional[Callable[[int, str, bool], None]]` (`line 132, 144`) — 3 args `(tid, token, from_voice)`.
  - Concurrency & lifecycle fields (`lines 155-158`):
    ```python
    self._task_seq = 0
    self._task_seq_lock = threading.Lock()
    self._active_tasks: Dict[int, _ReplyTask] = {}
    self._destroyed = False
    ```
  - `import inspect` is not currently imported in `tchiko/assistant_window.py:17-26`.
- **Destroy cleanup (`_on_live_monitor_destroy`, `tchiko/assistant_window.py:582-616`)**:
  - Sets `self._destroyed = True` (`line 583`), cancels `_telemetry_timer_id`, `_live_monitor_timer_id`, and `task.flush_id` for every `_ReplyTask`, clears `self._active_tasks` (`line 601`), and unsubscribes `LIVE_LOG`, `_live_mode`, and `self.config`.
- **UI guards (`_tick_avatars` & `_attach_live_task_ui`)**:
  - `_tick_avatars` (`lines 1192-1207`): returns `False` on `getattr(self, "_destroyed", False)` (`lines 1193-1194`), returns `True` without stepping when hidden or unmapped (`lines 1195-1198`), and throttles `sleepy` state to `33_000 µs` vs `15_000 µs` (`lines 1199-1203`).
  - `_attach_live_task_ui(self, tid: int, prompt: str, from_voice: bool, ts: str) -> bool` (`lines 1294-1306`): checks `if getattr(self, "_destroyed", False): return False`, creates `_ReplyTask` in `self._active_tasks[tid]`, and returns `False`.
- **`submit_live_prompt_off_gtk` (`tchiko/assistant_window.py:1308-1350`)**:
  - Current signature: `def submit_live_prompt_off_gtk(self, prompt: str, *, from_voice: bool = True, live_direct: bool = True) -> None:` (`lines 1308-1314`).
  - Guards `getattr(self, "_destroyed", False)` at entry (`line 1316`) and again inside `with self._task_seq_lock:` (`line 1323`), and returns `None` if `not cmd` (`line 1319-1320`).
  - Inside `with self._task_seq_lock:` (`lines 1322-1327`): increments `self._task_seq`, captures `tid`, and queues `GLib.idle_add(self._attach_live_task_ui, tid, cmd, bool(from_voice), ts)` under the lock to guarantee FIFO UI attachment order.
  - Defines `_on_tok_fast(tok: str, _id: int = tid, _fv: bool = bool(from_voice))` (`lines 1329-1335`), which calls `self.on_response_token(_id, tok, _fv)` directly off-GTK (swallowing exceptions) and schedules `GLib.idle_add(self._append_token, _id, tok)`. Note `_on_tok_fast` does not check `_destroyed` before calling `self.on_response_token` or `GLib.idle_add`.
  - Calls `self.engine.process_prompt_async(...)` (`lines 1337-1349`) passing `prompt=cmd`, `on_thought`, `on_tool_call`, `on_token=_on_tok_fast`, `on_complete=lambda _full, _id=tid: GLib.idle_add(self._on_response_complete, _id, _full)`, `on_state_change`, `on_approval_needed`, `on_clarification_needed`, `on_experience_event`, `on_phase`, and `live_direct=live_direct`. Does not forward `on_tchiko_response`, and returns `None`.
- **`_on_response_complete` (`tchiko/assistant_window.py:1689-1750`)**:
  - Pops `task = self._active_tasks.pop(tid, None)` (`line 1690`), cancels `task.flush_id`, returns `False` if `task is None` or `getattr(self, "_destroyed", False)` (`lines 1691-1700`).
  - Computes `full_raw = strip_ask_user_tags(streamed_raw) if streamed_raw else strip_ask_user_tags(final_text)` (`line 1706`).
  - Calls `self.on_response_done(task.prompt, full_raw, task.from_voice)` (`lines 1735-1739`) on the GTK main thread.

### 1.2 All Callers & Mocks of `submit_live_prompt_off_gtk` and Related Methods

| Location | Pattern / Signature Assumed | Return Value / Side Effects Expected |
|---|---|---|
| `main.py:1136-1143` | `off_gtk_submit = getattr(assistant_win, "submit_live_prompt_off_gtk", None)`; calls `off_gtk_submit(transcript, from_voice=True, live_direct=live_direct)` | Aborts & rolls back if `res is False or getattr(assistant_win, "_destroyed", False)`; otherwise sets `dispatched = True` |
| `main.py:1144-1150` | Fallback when `submit_live_prompt_off_gtk` absent: `self.GLib.idle_add(assistant_win.submit_inline_prompt, transcript, True)` | 2 positional args `(prompt, from_voice)` |
| `main.py:1151-1161` | Fallback when `assistant_win is None`: `self.engine.process_prompt_async(...)` | Uses `on_token=lambda tok: self._on_agent_response_token(0, tok, True)` and `on_complete=lambda full: self._on_agent_response_done(transcript, full, True)` |
| `tests/e2e_live/conftest.py:970-1002` | `app.assistant_win = SimpleNamespace(record_live_log=..., submit_inline_prompt=_submit_inline)` (no `submit_live_prompt_off_gtk`, no `_destroyed`) | `_submit_inline(prompt, from_voice=False)` invokes `engine.process_prompt_async` with `on_token=lambda tok: app._on_agent_response_token(0, tok, from_voice)` and `app._on_agent_response_done(prompt, full_text, from_voice)` |
| `tests/test_gtk_responsiveness.py:317, 365, 399` | Calls `chat.submit_live_prompt_off_gtk("check disk space", from_voice=True, live_direct=True)` and via `threading.Thread(..., args=(f"cmd-{i}",), kwargs={"from_voice": True, "live_direct": True})` | Asserts `engine.process_prompt_async.call_args.kwargs["live_direct"]` and `["prompt"]` (`lines 318-320`); ignores return value |
| `tests/test_gtk_responsiveness.py:349-358` | Monkeypatches `chat._attach_live_task_ui = spy_attach` with `def spy_attach(tid, prompt, fv, ts):` | **Strictly 4 positional args** `(tid, prompt, fv, ts)` |
| `tests/test_gtk_responsiveness.py:391-395, 415-416` | `deferred_process(**kwargs)` captures `on_token` and `on_complete`; invokes them after `chat.destroy()` | Expects 0 `Gtk-CRITICAL`s (`line 425`) |
| `tests/test_live_direct_action.py:419-423` | `lambda prompt, from_voice=True, live_direct=True: off_gtk_calls.append(...)` | **No `**kwargs`**; returns `None`; expects `(prompt, True, True/False)` |
| `tests/test_live_direct_action.py:630, 643` | `lambda *_a, **_k: (...).throw(RuntimeError("dispatch boom"))` and `lambda *_a, **_k: None` | Expects exception propagation for rollback; returns `None` |
| `tests/test_live_direct_action.py:808-827` | Calls `app._on_agent_response_token(1, "Disk is ", True)` and `app._on_agent_response_done(prompt, reply, True)` directly | Uses `tid=1` (`_bump_live_voice_turn()`) and 3-arg `_on_agent_response_done` |
| `/tmp/challenge_m3_r2_probes.py:71`, `/tmp/review_m3_r2_stress.py:90`, `/tmp/challenge_m3_r3_probes.py:71`, `/tmp/challenge_m3_r4_probes.py:69`, `/tmp/review_m3_r4_adversarial.py:65` | `SimpleNamespace(submit_live_prompt_off_gtk=lambda text, from_voice=True, live_direct=True: submitted.append(...))` | **No `**kwargs`**; returns `None` |
| `/tmp/challenge_m3_r3_probes.py:347, 358` | `lambda *_a, **_k: False` and `def _destroy_mid(*_a, **_k): app2.assistant_win._destroyed = True` | Expects `res is False` or `_destroyed == True` to trigger `main.py` rollback |
| `/tmp/review_m3_r4_real_engine_flip.py:121-126` & `/tmp/challenge_m3_r4_probes.py:331-336` | Wraps `app._on_agent_response_done = _spy_done` and `app.assistant_win.on_response_done = _spy_done` where `def _spy_done(prompt, full_reply, from_voice):` | **Strictly 3 positional args** `(prompt, full_reply, from_voice)` — no `tid` arg and no `**kwargs` |
| `/tmp/challenge_m3.py`, `/tmp/challenge_m3_r2_probes.py:430-490`, `/tmp/challenge_m3_e2e_wire.py` | Real `TchikoAssistantWindow.submit_live_prompt_off_gtk` (`spy_attach(tid, prompt, fv, ts)` in `challenge_m3.py` / `r2`) + real `TchikoAgentEngine` (`e2e_wire`) | Baseline verified: `tests/test_gtk_responsiveness.py` ran `11 passed, 6 subtests passed in 1.04s` |

### 1.3 Engine Callback Context (`tchiko/agent_engine.py:603-695`)
- `TchikoAgentEngine.process_prompt_async` (`lines 603-617`) currently accepts `(prompt, on_thought, on_tool_call, on_token, on_complete, on_state_change, on_approval_needed=None, on_clarification_needed=None, on_experience_event=None, on_phase=None, *, live_direct: bool = False)` and spawns a daemon `threading.Thread` (`lines 693-694`).
- Inside `_worker()` (`lines 634-638`), `_wrapped_complete` currently checks `self.last_tchiko_response is None` and calls `self._capture_tchiko_response(parsed_resp)` (invoking shared `self._on_tchiko_response`), then strips `<tchiko_response>` tags before `on_complete(final_text)`.

---

## 2. Logic Chain

1. **Why `submit_live_prompt_off_gtk` should BOTH accept optional per-turn callbacks (`on_response_token`, `on_response_done`, `on_tchiko_response`) AND return `Optional[int]` (`tid`)**:
   - Because `self.engine.process_prompt_async(...)` spawns a background thread (or in mocks like `fast_process`, executes synchronously) **inside** `submit_live_prompt_off_gtk` before `submit_live_prompt_off_gtk` returns, relying solely on the returned `tid` to register turn ownership in `main.py` *after* `submit_live_prompt_off_gtk` returns would create a race where `on_token` / `on_tchiko_response` / `on_complete` fire before `main.py` records `assistant_tid`.
   - Passing per-turn closures (`on_response_token`, `on_response_done`, `on_tchiko_response`) directly into `submit_live_prompt_off_gtk` binds turn ownership *before* `process_prompt_async` starts—eliminating the race completely—while returning `tid: int` (`None` on `_destroyed` / empty prompt) gives callers/tests an explicit task identifier when needed.
   - Returning `None` (not `False`) on `_destroyed` / empty prompt keeps `Optional[int]` clean (`isinstance(False, int)` is `True` in Python), and `main.py:1141` (`if res is False or getattr(assistant_win, "_destroyed", False): return`) already handles both mock `False` returns and `_destroyed=True`.

2. **Why per-turn closures are strictly safer than adding `tid` to `on_response_done` or correlating `tid` globally**:
   - Changing `self.on_response_done(task.prompt, full_raw, task.from_voice)` to 4 args `(tid, ...)` would immediately break `def _spy_done(prompt, full_reply, from_voice):` in `/tmp/review_m3_r4_real_engine_flip.py:121` and `/tmp/challenge_m3_r4_probes.py:331` (and any 3-arg `on_response_done` passed to `TchikoAssistantWindow.__init__`), with `except Exception: pass` (`assistant_window.py:1738`) silently swallowing the `TypeError`!
   - Furthermore, `TchikoAssistantWindow._task_seq` (`tid`) increments on both UI `_dispatch_prompt` (`line 1401`) and live voice `submit_live_prompt_off_gtk` (`line 1325`), so it is a different integer space from `main.py._live_voice_turn`, and `FakeWindow` in `tests/e2e_live/conftest.py:993` passes hardcoded `0` to `_on_agent_response_token(0, tok, from_voice)`. Per-turn closures avoid cross-module ID mismatches entirely.

3. **Why `_attach_live_task_ui` MUST keep its 4-arg signature `(tid, prompt, from_voice, ts)`**:
   - `tests/test_gtk_responsiveness.py:349` (and `/tmp/challenge_m3.py`, `/tmp/challenge_m3_r2_probes.py`) monkeypatches `chat._attach_live_task_ui` with `def spy_attach(tid, prompt, fv, ts):`. Adding a 5th arg to `GLib.idle_add(self._attach_live_task_ui, ...)` would fail `test_submit_live_prompt_off_gtk_fifo_ordering_under_concurrency`.
   - Storing `on_response_done` in `self._task_done_callbacks[tid]` under `self._task_seq_lock` (and popping it in `_on_response_complete` and clearing it in `_on_live_monitor_destroy`) achieves per-turn completion routing with zero signature change to `_attach_live_task_ui`.

4. **Why `on_tchiko_response` forwarding and `main.py`'s `off_gtk_submit` call must both use `inspect.signature`**:
   - In `tchiko/assistant_window.py`: when `on_tchiko_response is None` (e.g., `tests/test_gtk_responsiveness.py:317`), `extra_kwargs` is empty so `process_prompt_async` receives identical kwargs. When `on_tchiko_response` is provided, checking `inspect.signature(self.engine.process_prompt_async)` ensures a mock `FakeEngine` without `on_tchiko_response` / `**kwargs` does not raise `TypeError`, while `TchikoAgentEngine` and `MagicMock()` receive `on_tchiko_response`.
   - In `main.py`: `tests/test_live_direct_action.py:420` and 5 `/tmp/` scripts mock `assistant_win.submit_live_prompt_off_gtk = lambda prompt, from_voice=True, live_direct=True: ...` (no `**kwargs`). Inspecting `inspect.signature(off_gtk_submit)` in `main.py` before passing `on_response_token` / `on_response_done` / `on_tchiko_response` keeps every mock 100% compatible.
   - Additionally, in `main.py`, having the per-turn `on_response_done` closure route through `self._on_agent_response_done(prompt, full_reply, from_voice)` (passing `turn_entry` via a `threading.local()` rather than an extra kwarg) ensures `/tmp/review_m3_r4_real_engine_flip.py:125` and `/tmp/challenge_m3_r4_probes.py:335` (`_spy_done(prompt, full_reply, from_voice)`) continue to intercept completions cleanly.

---

## 3. Caveats

- **Read-only scope**: No repository files were modified. `tchiko/agent_engine.py` concurrency changes (replacing shared `self.last_tchiko_response` gating at `agent_engine.py:636` and threading per-turn `on_tchiko_response` through `process_prompt_async` / `_handle_prompt`) are being investigated separately by `explorer_m3_r5_1`.
- **Fallback mocks (`SimpleNamespace`)**: `tests/e2e_live/conftest.py:999-1002` uses `submit_inline_prompt` (no `submit_live_prompt_off_gtk`) and passes `tid=0` to `_on_agent_response_token(0, tok, from_voice)`; `tests/test_live_direct_action.py:814` calls `_on_agent_response_token(1, ...)` directly. `main.py` must therefore keep its `submit_inline_prompt` 2-arg fallback and handle `turn_entry is None` in `_on_agent_response_token` (matching `turn_id == tid` when `tid > 0` and falling back to `_active_voice_stream` only when `tid == 0`).
- **GTK main loop requirement**: `TchikoAssistantWindow._on_response_complete` runs via `GLib.idle_add`, so any caller using real `TchikoAssistantWindow` expects the GTK loop to be running or pumped (as in `test_gtk_responsiveness.py` and `challenge_m3_r4_probes.py`).

---

## 4. Conclusion

### Exact Recommended Changes for `tchiko/assistant_window.py`

1. **Add `import inspect`** (`tchiko/assistant_window.py:22`, alphabetical with `html`, `os`, `threading`, `time`).
2. **Initialize `_task_done_callbacks` in `TchikoAssistantWindow.__init__`** (`tchiko/assistant_window.py:157`):
   ```python
   self._active_tasks: Dict[int, _ReplyTask] = {}
   self._task_done_callbacks: Dict[int, Callable[[str, str, bool], None]] = {}
   ```
3. **Clear `_task_done_callbacks` in `_on_live_monitor_destroy`** (`tchiko/assistant_window.py:601`):
   ```python
   self._active_tasks.clear()
   with self._task_seq_lock:
       task_callbacks = getattr(self, "_task_done_callbacks", None)
       if task_callbacks is not None:
           task_callbacks.clear()
   ```
4. **Update `submit_live_prompt_off_gtk`** (`tchiko/assistant_window.py:1308-1350`):
   ```python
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
       cmd = prompt.strip()
       if not cmd:
           return None
       ts = datetime.now().strftime("%H:%M")
       with self._task_seq_lock:
           if getattr(self, "_destroyed", False):
               return None
           self._task_seq += 1
           tid = self._task_seq
           if on_response_done is not None:
               if not hasattr(self, "_task_done_callbacks"):
                   self._task_done_callbacks = {}
               self._task_done_callbacks[tid] = on_response_done
           GLib.idle_add(self._attach_live_task_ui, tid, cmd, bool(from_voice), ts)

       tok_cb = on_response_token if on_response_token is not None else self.on_response_token

       def _on_tok_fast(
           tok: str,
           _id: int = tid,
           _fv: bool = bool(from_voice),
           _cb: Optional[Callable[[int, str, bool], None]] = tok_cb,
       ) -> None:
           if getattr(self, "_destroyed", False):
               return
           if _cb is not None:
               try:
                   _cb(_id, tok, _fv)
               except Exception:
                   pass
           GLib.idle_add(self._append_token, _id, tok)

       extra_kwargs: Dict[str, Any] = {}
       if on_tchiko_response is not None:
           try:
               sig = inspect.signature(self.engine.process_prompt_async)
               if "on_tchiko_response" in sig.parameters or any(
                   p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
               ):
                   extra_kwargs["on_tchiko_response"] = on_tchiko_response
           except (TypeError, ValueError):
               pass

       try:
           self.engine.process_prompt_async(
               prompt=cmd,
               on_thought=lambda th, _id=tid: GLib.idle_add(self._on_thought_update, _id, th),
               on_tool_call=lambda name, args, _id=tid: GLib.idle_add(self._on_tool_update, _id, name, args),
               on_token=_on_tok_fast,
               on_complete=lambda _full, _id=tid: GLib.idle_add(self._on_response_complete, _id, _full),
               on_state_change=lambda st, _id=tid: GLib.idle_add(self._on_engine_state, _id, st),
               on_approval_needed=lambda c, yes, no: GLib.idle_add(self._prompt_inline_approval, c, yes, no),
               on_clarification_needed=lambda payload, _id=tid: GLib.idle_add(self._on_clarification_needed, _id, payload),
               on_experience_event=lambda payload, _id=tid: GLib.idle_add(self._on_experience_event, _id, payload),
               on_phase=lambda phase, text, _id=tid: GLib.idle_add(self._on_phase_update, _id, phase, text),
               live_direct=live_direct,
               **extra_kwargs,
           )
       except Exception:
           with self._task_seq_lock:
               task_callbacks = getattr(self, "_task_done_callbacks", None)
               if task_callbacks is not None:
                   task_callbacks.pop(tid, None)
           raise
       return tid
   ```
5. **Pop and invoke per-turn `done_cb` in `_on_response_complete`** (`tchiko/assistant_window.py:1689-1740`):
   ```python
   done_cb: Optional[Callable[[str, str, bool], None]] = None
   task_callbacks = getattr(self, "_task_done_callbacks", None)
   if task_callbacks is not None:
       with self._task_seq_lock:
           done_cb = task_callbacks.pop(tid, None)
   task = self._active_tasks.pop(tid, None)
   ```
   And at lines `1735-1739`:
   ```python
   resolved_done = done_cb if done_cb is not None else self.on_response_done
   if resolved_done is not None:
       try:
           resolved_done(task.prompt, full_raw, task.from_voice)
       except Exception:
           pass
   ```

### Companion Caller Guidance (`main.py:1136-1161`)
- Inspect `inspect.signature(off_gtk_submit)` and pass `on_response_token`, `on_response_done`, `on_tchiko_response` only for parameter names present (or when `VAR_KEYWORD` is present) so `lambda prompt, from_voice=True, live_direct=True: ...` mocks never fail with `TypeError`.
- In the per-turn `on_response_done` closure, bind `turn_entry` via `threading.local()` around `self._on_agent_response_done(prompt, full_reply, from_voice)` so 3-arg test spies on `app._on_agent_response_done` continue to work.

---

## 5. Verification Method

Run from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion` after implementing across `tchiko/assistant_window.py`, `tchiko/agent_engine.py`, and `main.py`:

1. **Syntax, lint, and config integrity**:
   - `.venv/bin/python -m py_compile tchiko/assistant_window.py tchiko/agent_engine.py main.py`
   - `ruff check tchiko/assistant_window.py tchiko/agent_engine.py main.py`
   - `sha256sum antigravity.yaml` (must remain `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`)
2. **Unit & GTK responsiveness suites**:
   - `.venv/bin/python -m pytest tests/test_gtk_responsiveness.py tests/test_live_direct_action.py tests/test_live_monitor.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_mode_speed.py tests/test_desktop_agent.py tests/test_noca_live.py -v --tb=short`
3. **Iteration 4 adversarial & real-engine probes + prior 7 scripts**:
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/review_m3_r4_real_engine_flip.py`
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/review_m3_r4_adversarial.py`
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r4_probes.py`
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_e2e_wire.py`
4. **Desktop E2E suite**:
   - `.venv/bin/python -m pytest tests/e2e_live/ -k "not (f16 or t3_19 or t4_10)" -v --tb=short`

**Invalidation conditions**: This design is invalidated if `TchikoAgentEngine.process_prompt_async` uses a different parameter name than `on_tchiko_response`, if any test requires `on_response_done` to take a 4th `tid` argument, or if any caller relies on `submit_live_prompt_off_gtk` returning `None` rather than an integer `tid`.
