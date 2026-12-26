# Handoff Report — `explorer_m3_r5_3` (Hard Handoff)

**Core Summary:** Per-turn attribution across `main.py`, `tchiko/assistant_window.py`, and `tchiko/agent_engine.py` eliminates all real-engine overlapping silent/brief `<tchiko_response>` leaks, `VoiceStreamSession` token cross-feeding, and duplicate-prompt swaps while preserving 100% compatibility with 2-arg `submit_inline_prompt` (`desktop_live_harness`), 3-arg `submit_live_prompt_off_gtk` test lambdas, 3-arg `_spy_done` wrappers, and 11-arg monkeypatched `_fake_handle_prompt` hooks via `inspect.signature` gating and `contextvars.ContextVar` scoping. Increasing `_StandbyDispatchPool` to `prewarm=4, max_idle=12` with worker-ready synchronization in `__init__` eliminates the synchronous OS thread-spawn spike (`9.582ms`) observed in `test_t1_f11_02_dispatch_latency_under_5ms_p95`.

---

## 1. Observation

### 1.1 `_StandbyDispatchPool` & `test_t1_f11_02_dispatch_latency_under_5ms_p95`
- **`main.py:187-318`**:
  - `_StandbyWorker.__init__` (`main.py:192-201`) starts `threading.Thread(target=self._run, daemon=True, name="tchiko-voice-direct")` without waiting for the thread to reach `self.event.wait()` (`main.py:205`).
  - `_StandbyDispatchPool.__init__` (`main.py:244-251`) defaults to `prewarm: int = 2, max_idle: int = 8`.
  - `_StandbyDispatchPool._dispatch` (`main.py:260-271`) pops from `self._idle` or synchronously constructs `_StandbyWorker(self)` (`threading.Thread(...).start()` inside `with self._lock:`) at `main.py:263`.
  - `_StandbyWorker._run` (`main.py:224-238`) returns `self` to `self.pool._idle` (`main.py:236`) **only after** `fn(*args, **kwargs)` (`_dispatch_live_prompt_to_agent`), `skip_events` setting, and `self.done.set()` finish.
  - `TchikoApplication.__init__` (`main.py:422`) and `_ensure_direct_dispatch_pool` (`main.py:731-740`) pass `prewarm=2`. `_route_voice_transcript` (`main.py:913`) passes `prewarm=0` (`self._ensure_direct_dispatch_pool(prewarm=0).submit_handover(...)`).
- **`main.py:1133-1214`** (`_dispatch_live_prompt_to_agent`):
  - `_pre_dispatch_event.set()` runs at `main.py:1134`, `submit_inline_prompt` runs at `main.py:1147`, and `_handover_event.set()` runs in `finally:` at `main.py:1167` — **before** `upgrade_rt.speech_timer.mark_planner()` (`main.py:1195`), `self.ghost_win.show_speech_bubble(...)` (`main.py:1207`), and `_StandbyWorker`'s `self.pool._idle.append(self)` (`main.py:236`).
- **`tests/e2e_live/conftest.py:952-1030` & `tests/e2e_live/test_tier1_features.py:1324-1350`**:
  - `desktop_live_harness` creates `app = TchikoApplication.__new__(TchikoApplication)` (`conftest.py:952`, without `_direct_dispatch_pool`). `h.live_mode.start()` (`test_tier1_features.py:1326`) triggers `_on_live_mode_state` -> `_ensure_direct_dispatch_pool(prewarm=2)`, while also launching `LiveUpgradeRuntime` (`ScreenStream` background `mss` capture), `TchikoVoiceEngine.start_live()`, and `WarmAgySession.prewarm_async()` (spawning `fake_agy_bin`).
  - `test_t1_f11_02` runs a tight 40-iteration loop (`test_tier1_features.py:1337-1342`) calling `h.app._on_voice_transcript(...)` and waiting on `dispatched.wait()`, which unblocks inside `_timed_submit` (`test_tier1_features.py:1332-1333`) before worker post-handover cleanup (`show_speech_bubble`, `_idle.append`).
  - `reviewer_m3_r4_1/handoff.md:30-35, 71-73` observed `AssertionError: Dispatch p95 too high: 9.582ms` in Run 2 of 3 consecutive 76-test E2E runs (`10/10` standalone passed).

### 1.2 Per-Turn Attribution Gaps Across `main.py`, `assistant_window.py`, and `agent_engine.py`
- **`tchiko/agent_engine.py:172-173, 313-326, 603-695, 715, 932, 978, 2102`**:
  - `TchikoAgentEngine` permits 4 concurrent tasks (`self._task_semaphore = threading.Semaphore(4)`, `agent_engine.py:186`), yet uses shared `self.last_tchiko_response` and a single global `self._on_tchiko_response` callback (`agent_engine.py:172-173, 317-326`).
  - `_handle_prompt` resets `self.last_tchiko_response = None` at entry (`agent_engine.py:715`).
  - `_wrapped_complete` inside `process_prompt_async._worker` (`agent_engine.py:634-638`) checks `if parsed_resp is not None and self.last_tchiko_response is None:` before `_capture_tchiko_response`, then executes `final_text = strip_tchiko_response_tags(final_text)`. When a concurrent Silent Turn 2 finishes first and populates `self.last_tchiko_response`, Brief Turn 1's `_wrapped_complete` skips `_capture_tchiko_response` and strips `<tchiko_response>` to `""` (`review_m3_r4_real_engine_flip.py`: `spoken=[]`; `challenge_m3_r4_probes.py` `1E-i`: `spoken=[]`).
  - `TchikoResponseStreamFilter(on_response=self._capture_tchiko_response)` (`agent_engine.py:932, 978, 2102`) also lacks per-turn attribution (`1E-iii`).
- **`tchiko/assistant_window.py:86-105, 1308-1350, 1689-1750`**:
  - `submit_live_prompt_off_gtk(self, prompt, *, from_voice=True, live_direct=True) -> None` (`assistant_window.py:1308-1314`) allocates `tid` under `self._task_seq_lock` (`1322-1327`) and passes `_id` to `self.on_response_token(_id, tok, _fv)` (`1332`), but returns `None`, does not accept per-turn `on_response_token` / `on_response_done` / `on_tchiko_response`, and calls `self.on_response_done(task.prompt, full_raw, task.from_voice)` (`1737`) without `tid` or turn identity.
- **`main.py:872-875, 1090-1161, 1474-1769`**:
  - `_dispatch_live_prompt_to_agent` registers `turn_entry` (`main.py:1090-1094`) with `turn_id`, `prompt`, `brief_requested`, `spoken`, `spoken_text`, `spoken_resp`, `stream`, `ack_cancel`, then calls `off_gtk_submit(transcript, from_voice=True, live_direct=live_direct)` (`main.py:1140`), `GLib.idle_add(assistant_win.submit_inline_prompt, transcript, True)` (`main.py:1147`), or `engine.process_prompt_async(..., on_token=lambda tok: self._on_agent_response_token(0, tok, True), ...)` (`main.py:1152-1160`, hardcoded `0`).
  - `_on_tchiko_response_ready` (`main.py:1560-1625`) attributes every `resp` to `active_turn = turns[-1]` (`main.py:1575`). This causes:
    - Silent Turn 2 emitting `<tchiko_response>` while Brief Turn 3 is `turns[-1]` to speak Silent Turn 2's response and set `T3["spoken"] = True`, dropping T3 (`ADVERSARIAL 3`, `1D`, `1E-iii`).
    - Out-of-order brief/silent tag recovery heuristics in `_on_agent_response_done` (`main.py:1691-1721`) swapping/leaking `<tchiko_response>` (`ADVERSARIAL 1A`, `1B`, `2`; `1A`, `1B`, `1C`).
  - `_on_agent_response_token(self, _tid: int, token: str, from_voice: bool)` (`main.py:1627-1635`) ignores `_tid` and feeds `self._active_voice_stream` unconditionally (`ADVERSARIAL 5`, `2A` silent tokens injected into brief stream; `2B` old brief tokens injected into new brief stream).
  - `_pop_matching_voice_turn_locked` (`main.py:1544-1547`) matches `turns[idx].get("spoken_resp") is engine_resp` even when `reply_stripped` is non-empty and `tagged_in_reply is None`, causing an untagged duplicate brief turn completing first to pop the already-spoken tagged turn (`ADVERSARIAL 4`, `3C`).
  - `_route_voice_transcript` (`main.py:816-818, 872-874`) cancels `self._active_voice_stream` without clearing `item["stream"] = None` on the owning `_voice_turns` entry.
  - `_bump_live_voice_turn` (`main.py:1216-1219`) increments `self._live_voice_turn` without a lock.

### 1.3 Legacy / Mock Contracts & Test Hooks Observed
| Caller / Test | Interface Provided | Constraints to Preserve |
|---|---|---|
| `desktop_live_harness` (`tests/e2e_live/conftest.py:970-1002`) | `assistant_win.submit_inline_prompt(prompt, from_voice)` (2-arg); `app.GLib.idle_add` synchronous; calls `_on_agent_response_token(0, tok, from_voice)` & `_on_agent_response_done(prompt, full_text, from_voice)` | Keep 2-arg `submit_inline_prompt` fallback; keep `tid <= 0` fallback in `_on_agent_response_token` and prompt-matching fallback when no bound turn exists. |
| `tests/test_live_direct_action.py:420, 630, 643` + `/tmp/challenge_m3_r4_probes.py:69` + `/tmp/review_m3_r4_adversarial.py:65` | `submit_live_prompt_off_gtk = lambda prompt, from_voice=True, live_direct=True: ...` (strictly 3 args, **no `**kwargs`**) | Must inspect signature before passing `on_response_token` / `on_response_done` / `on_tchiko_response`; return value `None` must not trigger `res is False` rollback (`main.py:1141`). |
| `tests/test_live_direct_action.py:548-903` + `/tmp/challenge_m3_r4_probes.py:564-619` | Direct calls to `app._on_tchiko_response_ready(resp)`, `app._on_agent_response_token(tid, tok, True)` with `tid == turn_id`, `app._on_agent_response_done(prompt, reply, True)` | Route `_on_agent_response_token(tid, ...)` by `win_tid` (if present) or `turn_id` when `tid > 0`, falling back to `_active_voice_stream` only when `tid <= 0`. |
| `tests/test_gtk_responsiveness.py:317-400` | Calls `chat.submit_live_prompt_off_gtk("...", from_voice=True, live_direct=True)` on real `TchikoAssistantWindow` with `MagicMock` `engine` | New callback params on `submit_live_prompt_off_gtk` must be optional keyword-only defaulting to `None`; `process_prompt_async` kwargs gated via `inspect.signature` (`MagicMock` accepts `VAR_KEYWORD`). |
| `/tmp/review_m3_r4_real_engine_flip.py:121-151` + `/tmp/challenge_m3_r4_probes.py:331-504` (`1E-i`–`1E-iii`) | Monkeypatches `app._on_agent_response_done = _spy_done(p, f, fv)` & `app.assistant_win.on_response_done = _spy_done` (3-arg!); monkeypatches `engine._handle_prompt` (11-arg, **no `on_tchiko_response` kwarg**); `1E-ii`/`1E-iii` call `TchikoResponseStreamFilter(on_response=engine._capture_tchiko_response)` | Bind `turn_entry` via `contextvars.ContextVar` in `main.py` around `self._on_agent_response_done(p, f, fv)` so 3-arg `_spy_done` runs normally without `TypeError`; bind `on_tchiko_response` in `agent_engine.py` via `contextvars.ContextVar` around `asyncio.run(self._handle_prompt(...))` so monkeypatched `_handle_prompt` (11-arg) and `engine._capture_tchiko_response` both route per-turn! |
| `tchiko/remote/service.py:2262-2288` | Calls `engine.process_prompt_async(..., **extra_kwargs)` without `on_tchiko_response` | Keep `on_tchiko_response=None` optional; RC path remains 100% unchanged. |

---

## 2. Logic Chain

1. **Why heuristics in `main.py` cannot solve real-engine overlap**: Under `TchikoAgentEngine` (`_task_semaphore = 4`), `agent_engine.py:636` checks global `self.last_tchiko_response is None` in `_wrapped_complete`, and `_handle_prompt` resets `self.last_tchiko_response = None` at entry (`715`). Whenever Silent Turn 2 captures `<tchiko_response>` or finishes before Brief Turn 1, Turn 1's `<tchiko_response>` is either never captured and stripped to `""` (`review_m3_r4_real_engine_flip.py`, `1E-i`), or delivered to a global callback with no turn ID (`1E-iii`). Passing per-turn callbacks (`on_tchiko_response`, `on_response_token`, `on_response_done`) from `main.py` -> `assistant_window.py` -> `agent_engine.py` removes guessing entirely.
2. **Why `ContextVar` is required in both `agent_engine.py` and `main.py`**:
   - In `agent_engine.py`, tests like `review_m3_r4_real_engine_flip.py:128` and `challenge_m3_r4_probes.py:338, 404, 472` replace `engine._handle_prompt` with an 11-arg async function that does not accept `on_tchiko_response`, and `1E-ii`/`1E-iii` construct `TchikoResponseStreamFilter(on_response=engine._capture_tchiko_response)`. Wrapping `asyncio.run(self._handle_prompt(...))` in a `ContextVar` (`_ACTIVE_TURN_CAPTURE`) inside `process_prompt_async._worker` (propagated automatically across `asyncio.to_thread` in Python 3.10+) ensures both `_wrapped_complete` and `engine._capture_tchiko_response` attribute `<tchiko_response>` to the exact task without altering `_handle_prompt`'s signature for monkeypatches.
   - In `main.py`, `review_m3_r4_real_engine_flip.py:125` wraps `app._on_agent_response_done` with a 3-arg `_spy_done(prompt, full_reply, from_voice)`. Having the per-turn `on_response_done` closure bind `turn_entry` into `_BOUND_VOICE_TURN` `ContextVar` and invoke `self._on_agent_response_done(p, f, fv)` preserves 3-arg spies while delivering the exact `turn_entry` to `_on_agent_response_done`.
3. **Why `VoiceStreamSession` leaked tokens in `2A`, `2B`, `ADVERSARIAL 5`**: `_on_agent_response_token` ignored `tid` (`main.py:1627-1634`). Binding `turn_entry` via per-turn `on_response_token` (for real `TchikoAssistantWindow` / headless `process_prompt_async`) and routing by `win_tid` / `turn_id` when `tid > 0` (falling back to `self._active_voice_stream` only when `tid <= 0` for `desktop_live_harness`) guarantees that neither silent turns (`stream=None`) nor superseded brief turns (whose `stream` was cleared to `None` when replaced or cancelled) can feed or finish/cancel another turn's `VoiceStreamSession`.
4. **Why `test_t1_f11_02` spiked to `9.582ms`**: With `prewarm=2` and unawaited thread startup in `_StandbyDispatchPool.__init__`, two back-to-back iterations whose workers have not yet exited `ghost_win.show_speech_bubble` (`main.py:1207`) to reach `self._idle.append(self)` (`main.py:236`) leave `_idle == []` on turn `i+1`. `_dispatch` then spawns a fresh OS thread (`_StandbyWorker(self)`) synchronously under `self._lock` while `ScreenStream`/`FakeAgyFactory` contend for the GIL/CPU, pushing turn latency to `9.582ms`. Prewarming `4` workers and awaiting their `ready` event in `__init__` (during `live_mode.start()`, outside the timed loop) ensures warm parked threads are always available.

---

## 3. Caveats

- **Read-only investigation**: No repository files were modified and no tests were re-executed by this explorer; line numbers and behaviors were verified directly via `view_file` and `grep_search`, and failure outputs were cross-referenced from `reviewer_m3_r4_1/handoff.md`, `challenger_m3_r4_1/handoff.md`, and `/tmp/*.py` scripts.
- **Unattributed direct-mock boundary (`1A`, `1B`, `1C`, `1D`, `ADVERSARIAL 1A`, `1B`, `3`)**: When a test uses a `SimpleNamespace` `assistant_win` whose `submit_live_prompt_off_gtk` drops all callbacks (providing no `turn_id`/closure) and then manually calls `app._on_tchiko_response_ready(resp)` with bare `resp` while multiple overlapping brief/silent turns are in flight (e.g., `T1 brief -> T2 silent -> T3 brief` in `1D`), `resp` contains zero turn identity. Those mock-only scenarios are information-theoretically unattributable without per-turn callbacks (`1E-i`/`1E-ii`/`1E-iii` and `review_m3_r4_real_engine_flip.py` test the real `TchikoAssistantWindow` + `TchikoAgentEngine` wiring where per-turn attribution IS active). However, the mock fallback fixes below DO directly fix `2A`, `2B`, `ADVERSARIAL 5`, `3C`, `ADVERSARIAL 4`, and `ADVERSARIAL 2` even under the `SimpleNamespace` mock!
- **M2/M3 file ownership**: Implementing this design cleanly requires editing `main.py`, `tchiko/assistant_window.py`, `tchiko/agent_engine.py`, and `tests/test_live_direct_action.py` (orchestrator should explicitly grant `tchiko/agent_engine.py` + `tchiko/assistant_window.py` write scope to the Desktop worker, as recommended in `reviewer_m3_r4_1/handoff.md:113`).

---

## 4. Conclusion & Exact Recommended Design

Implement full per-turn attribution with graceful legacy fallback across the 3 production files (`tchiko/agent_engine.py`, `tchiko/assistant_window.py`, `main.py`) plus unit tests in `tests/test_live_direct_action.py`:

### 4.1 `tchiko/agent_engine.py` — Per-Task `<tchiko_response>` Capture (`ContextVar` + Optional Kwarg)
1. Add module-level `ContextVar`:
   ```python
   _ACTIVE_TURN_CAPTURE: contextvars.ContextVar[Optional[Callable[[TchikoResponse], None]]] = (
       contextvars.ContextVar("_tchiko_active_turn_capture", default=None)
   )
   ```
2. Update `_capture_tchiko_response(self, resp: TchikoResponse) -> None` (`agent_engine.py:319-326`):
   - Check `turn_cb = _ACTIVE_TURN_CAPTURE.get(None)`. If `turn_cb is not None`, call `turn_cb(resp)` and `return`.
   - Otherwise keep existing behavior (`self.last_tchiko_response = resp` and invoke `self._on_tchiko_response(resp)`).
3. Update `process_prompt_async` (`agent_engine.py:603-695`) to accept keyword-only `on_tchiko_response: Optional[Callable[[TchikoResponse], None]] = None`.
   - Inside `_worker()` (`624-691`), replace global `self.last_tchiko_response is None` gating with task-local state:
     ```python
     turn_captured = False

     def _capture_for_turn(resp: TchikoResponse) -> None:
         nonlocal turn_captured
         turn_captured = True
         self.last_tchiko_response = resp
         cb = on_tchiko_response if on_tchiko_response is not None else self._on_tchiko_response
         if cb is not None:
             try:
                 cb(resp)
             except Exception:
                 pass
     ```
   - In `_wrapped_complete(final_text: str)` (`634-638`):
     ```python
     parsed_resp = parse_tchiko_response_tag(final_text)
     if parsed_resp is not None and not turn_captured:
         _capture_for_turn(parsed_resp)
     final_text = strip_tchiko_response_tags(final_text)
     ```
   - Wrap `asyncio.run(self._handle_prompt(...))` (`670-684`) with `ctx_tok = _ACTIVE_TURN_CAPTURE.set(_capture_for_turn)` and `try ... finally: _ACTIVE_TURN_CAPTURE.reset(ctx_tok)` — **without** changing `_handle_prompt`'s call signature (preserving compatibility with monkeypatched 11-arg `_fake_handle_prompt` in tests).

### 4.2 `tchiko/assistant_window.py` — Per-Turn Callbacks & Return `tid`
1. Add optional field to `_ReplyTask` (`assistant_window.py:87-105`):
   `on_response_done: Optional[Callable[[str, str, bool], None]] = None`
2. Update `_attach_live_task_ui` (`assistant_window.py:1294-1306`) to accept `on_response_done: Optional[Callable[[str, str, bool], None]] = None` and pass it to `_create_reply_task` / set `task.on_response_done = on_response_done`.
3. Update `submit_live_prompt_off_gtk` (`assistant_window.py:1308-1350`):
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
   ```
   - Return `None` (or `False` if preferred — note `main.py` checks `res is False`, and `None` preserves existing return behavior for `_destroyed`/`not cmd`, while returning `tid: int` on dispatch!).
   - Inside `_task_seq_lock`, pass `on_response_done` to `GLib.idle_add(self._attach_live_task_ui, tid, cmd, bool(from_voice), ts, on_response_done)` (keeping exact FIFO ordering inside `_task_seq_lock`).
   - In `_on_tok_fast`: invoke `tok_cb = on_response_token if on_response_token is not None else self.on_response_token`.
   - When calling `self.engine.process_prompt_async(...)`: pass `on_tchiko_response=on_tchiko_response` ONLY if `on_tchiko_response is not None` and `self.engine.process_prompt_async` accepts it (`inspect.signature` check supporting `VAR_KEYWORD` for `MagicMock` in `test_gtk_responsiveness.py`).
   - Return `tid`.
4. Update `_on_response_complete` (`assistant_window.py:1735-1739`):
   ```python
   done_cb = task.on_response_done if task.on_response_done is not None else self.on_response_done
   if done_cb is not None:
       try:
           done_cb(task.prompt, full_raw, task.from_voice)
       except Exception:
           pass
   ```

### 4.3 `main.py` — Per-Turn Attribution, `VoiceStreamSession` Ownership, Legacy Fallback & Pool Stability
1. **Per-turn `ContextVar` & helper (`main.py`)**:
   - Add `_BOUND_VOICE_TURN: contextvars.ContextVar[Optional[dict[str, Any]]] = contextvars.ContextVar("_tchiko_bound_voice_turn", default=None)` and helper `_callable_accepts_kwargs(fn, *names)`.
   - Lock `_bump_live_voice_turn` (`main.py:1216-1219`) under `self._get_brief_state_lock()`.
2. **`_register_voice_turn_brief_state` (`main.py:1474-1509`)**:
   - Add `"win_tid": None` and `"completed": False` to `entry`.
   - Optimize fast path: only call `_sync_brief_state_attrs_locked(turns)` when `brief_requested` is True or an eviction occurred (`len(turns) > _MAX_PENDING_VOICE_TURNS`).
   - When evicting an entry that still has an active `stream` (`evicted.get("stream") is not None`), leave it harmless (or clear `evicted["stream"] = None` if not `_active_voice_stream`).
3. **`_route_voice_transcript` (`main.py:816-818, 872-874`)**:
   - Whenever cancelling `self._active_voice_stream`, also clear `item["stream"] = None` for any `item` in `self._get_voice_turns_locked()` holding that stream under `_brief_state_lock`, and clear `self._active_voice_stream_turn_id = None`.
4. **`_dispatch_live_prompt_to_agent` (`main.py:1090-1161`)**:
   - Assign `turn_entry = self._register_voice_turn_brief_state(...)` BEFORE calling `off_gtk_submit` / `submit_inline_prompt` / `process_prompt_async`.
   - Protect `turn_stream` / `self._active_voice_stream` swap inside `with self._get_brief_state_lock():` (also tracking `self._active_voice_stream_turn_id`; if a newer `turn_id` already owns `_active_voice_stream`, cancel the stale `turn_stream` immediately and leave `turn_entry["stream"] = None` so `2C` is race-proof even if `start_stream_session` runs out of order!).
   - Build 3 per-turn closures bound to `turn_entry`:
     ```python
     def _turn_on_token(win_tid: int, tok: str, fv: bool) -> None:
         self._on_agent_response_token(win_tid, tok, fv, turn_entry=turn_entry)

     def _turn_on_done(p: str, full: str, fv: bool) -> None:
         tok = _BOUND_VOICE_TURN.set(turn_entry)
         try:
             self._on_agent_response_done(p, full, fv)
         finally:
             _BOUND_VOICE_TURN.reset(tok)

     def _turn_on_tchiko_resp(resp: object) -> None:
         self._on_tchiko_response_ready(resp, turn_entry=turn_entry)
     ```
   - Dispatch branching:
     - If `callable(off_gtk_submit)`:
       - If `_callable_accepts_kwargs(off_gtk_submit, "on_response_token", "on_response_done", "on_tchiko_response")`: pass all three, and if returned `res` is an `int` (not `bool`), store `turn_entry["win_tid"] = res` under `_brief_state_lock`.
       - Else (3-arg mock lambdas): call `off_gtk_submit(transcript, from_voice=True, live_direct=live_direct)`.
     - Elif `assistant_win is not None`:
       - Keep `self.GLib.idle_add(assistant_win.submit_inline_prompt, transcript, True)` (exact 2-arg `desktop_live_harness` contract).
     - Else (headless `engine.process_prompt_async`):
       - Pass `on_token=lambda tok: _turn_on_token(0, tok, True)`, `on_complete=lambda full: _turn_on_done(transcript, full, True)`, and `on_tchiko_response=_turn_on_tchiko_resp` when `_callable_accepts_kwargs(self.engine.process_prompt_async, "on_tchiko_response")`.
5. **`_on_tchiko_response_ready(self, resp, *, force_speak=False, turn_entry=None)` (`main.py:1560-1625`)**:
   - When `turn_entry is not None`:
     - Under `_brief_state_lock`: return if `turn_entry.get("completed")`; compute `brief_active = bool(turn_entry["brief_requested"])` and `can_speak`; if `not can_speak`: return immediately (never append silent turn responses to `_suppressed_tchiko_resp_refs` or touch other turns!); if `turn_entry["spoken"]`: return; else set `spoken=True`, `spoken_text=text`, `spoken_resp=resp`, pop `turn_ack` and `turn_stream`, `_retire_resp_locked(resp)`.
     - Outside lock: signal `turn_ack`, cancel `turn_stream` only if it is `turn_entry`'s stream, show bubble & speak.
   - When `turn_entry is None`: retain existing `_voice_turns[-1]` + `_suppressed_tchiko_resp_refs` fallback for legacy/mock direct calls (`test_live_direct_action.py`, non-Live chat).
6. **`_on_agent_response_token(self, tid: int, token: str, from_voice: bool, *, turn_entry=None)` (`main.py:1627-1635`)**:
   - Return immediately if `not (from_voice or self.voice_engine.is_active)`.
   - Under `_brief_state_lock`:
     - If `turn_entry is not None`: check `not turn_entry.get("completed")` and `stream = turn_entry.get("stream")` and `stream is self._active_voice_stream`.
     - Else if `tid and int(tid) > 0`: find matching entry in `turns` by `win_tid` (if any `win_tid` is set) else `turn_id`; check `not matched.get("completed")` and `stream = matched.get("stream")` and `stream is self._active_voice_stream`.
     - Else (`tid <= 0`, legacy `desktop_live_harness`): `stream = getattr(self, "_active_voice_stream", None)`.
   - Call `stream.feed(token)` outside the lock if `stream is not None`.
7. **`_on_agent_response_done(self, prompt, full_reply, from_voice)` (`main.py:1636-1769`)**:
   - Read `bound_turn = _BOUND_VOICE_TURN.get(None)`.
   - If `bound_turn is not None`: pop `bound_turn` by object identity (`item is bound_turn`) from `turns`, set `bound_turn["completed"] = True`, clear `bound_turn["stream"] = None`, set `matched_entry = bound_turn`. Use `chosen_tagged = tagged_in_reply` (never touching shared `engine.last_tchiko_response` or `_suppressed_tchiko_resp_refs`!).
   - If `bound_turn is None` (legacy fallback):
     - In `_pop_matching_voice_turn_locked` (`main.py:1544-1547`): guard `if engine_resp is not None and not reply_stripped:` before matching `spoken_resp is engine_resp`, fixing `3C` & `ADVERSARIAL 4`.
     - In `_on_agent_response_done` (`main.py:1707-1715`): if `len(suppressed) > 1 and engine_resp is suppressed[-1] and any(not t["brief_requested"] for t in turns)`, recover older unretired `suppressed` entry even when `reply_stripped` is non-empty, fixing `ADVERSARIAL 2`.
   - Ensure `turn_stream` finishing/clearing only touches `self._active_voice_stream` when `self._active_voice_stream is turn_stream` (already guarded at `main.py:1730-1734`), and when `bound_turn is not None`, `matched_entry` is always non-None so it never falls into the `elif from_voice or not has_remaining_turns:` legacy branch (`main.py:1735-1746`)!
8. **`_StandbyDispatchPool` Stabilization (`main.py:187-318, 422, 731-740, 913`)**:
   - Increase default `prewarm` from `2` to `4` and `max_idle` from `8` to `12` in `_StandbyDispatchPool.__init__`, `TchikoApplication.__init__` (`422`), and `_ensure_direct_dispatch_pool` (`731, 740`) (and pass `prewarm=4` at `913`).
   - Add `self.ready = threading.Event()` to `_StandbyWorker`, set `self.ready.set()` at the top of `_run` immediately before `self.event.wait()`, and in `_StandbyDispatchPool.__init__` wait `for w in self._idle: w.ready.wait(timeout=0.05)` so all 4 standby workers are already scheduled and parked on `event.wait()` before any transcript arrives.

---

## 5. Verification Method

After applying the changes to `tchiko/agent_engine.py`, `tchiko/assistant_window.py`, `main.py`, and `tests/test_live_direct_action.py`, run from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:

1. **Syntax, lint, config & `antigravity.yaml` integrity**:
   ```bash
   .venv/bin/python -m py_compile main.py tchiko/assistant_window.py tchiko/agent_engine.py tests/test_live_direct_action.py && \
   ruff check main.py tchiko/assistant_window.py tchiko/agent_engine.py tests/test_live_direct_action.py && \
   .venv/bin/python main.py --validate-config && \
   sha256sum antigravity.yaml
   ```
   Expected `sha256sum`: `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.

2. **Real-engine + Adversarial reproduction scripts**:
   ```bash
   TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/review_m3_r4_real_engine_flip.py
   TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/review_m3_r4_adversarial.py
   TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r4_probes.py
   ```
   - `review_m3_r4_real_engine_flip.py` must output `spoken=['Disk is 42% full.']`.
   - `challenge_m3_r4_probes.py` `1E-i`, `1E-ii`, `1E-iii`, `2A`, `2B`, `2C`, `3A`–`3D`, `4A`–`4C` must all pass (and note Caveat above regarding mock-only unattributed `1A`–`1D` / `ADVERSARIAL 1A`/`1B`/`3`; `ADVERSARIAL 2`, `4`, `5` must pass even with mocks, and real-engine `1E-i`/`1E-ii`/`1E-iii` cover the 3- and 4-turn interleaved schedules!).

3. **All 7 prior stress/challenge scripts + unit suites + 3x consecutive 76-test E2E suite**:
   ```bash
   TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3.py && \
   TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_deep.py && \
   TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r2_probes.py && \
   TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r2_extra.py && \
   TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/review_m3_r2_stress.py && \
   TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r3_probes.py && \
   TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r3_real_engine.py
   ```
   ```bash
   .venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_mode_speed.py tests/test_desktop_agent.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_conversation.py tests/test_engine_and_tools.py -v --tb=short
   ```
   ```bash
   for run in 1 2 3; do .venv/bin/python -m pytest tests/e2e_live/ -k "f10 or f11 or (f13 and not f13_01) or f14 or f15 or t3_01 or t3_02 or t3_03 or t3_04 or t3_07 or t3_08 or t3_10 or t3_11 or t3_13 or t3_16 or t3_18 or t4_01 or t4_02 or t4_03 or t4_04 or t4_05 or t4_07 or t4_09" -v --tb=short || exit 1; done
   ```

4. **Invalidation conditions**: Design is invalidated if `test_t1_f11_02_dispatch_latency_under_5ms_p95` still exceeds `5.0ms` p95 across 3 consecutive 76-test runs, if `review_m3_r4_real_engine_flip.py` or `1E-i`/`1E-ii`/`1E-iii` fail, if `test_gtk_responsiveness.py` or `tests/e2e_live/` regress on `submit_inline_prompt` / `submit_live_prompt_off_gtk`, or if `antigravity.yaml` SHA-256 changes.
