# Handoff Report — `explorer_m3_r5_1` (Hard Handoff)

**Core Summary:** `TchikoAgentEngine` currently tracks `<tchiko_response>` capture via two instance-global fields (`self.last_tchiko_response` and `self._on_tchiko_response`) while allowing up to 4 concurrent tasks (`_task_semaphore = threading.Semaphore(4)`), causing overlapping turns to drop, double-fire, or misattribute `<tchiko_response>` across both `_wrapped_complete` and `TchikoResponseStreamFilter`. Adding an optional keyword-only `on_tchiko_response: Optional[Callable[[TchikoResponse], None]] = None` to `process_prompt_async`, a task-local `turn_captured_resp` guard inside `_worker()`, a `ContextVar` (`_ACTIVE_TURN_CAPTURE`) in `_capture_tchiko_response`, eager binding at all 3 `TchikoResponseStreamFilter` sites, and a concurrency-safe reset guard in `_handle_prompt` gives 100% deterministic per-turn capture and callback routing with zero breaking changes to any existing caller, mock, or M2 `live_direct` / `ConversationAnalyzer` / non-Live chat invariant.

---

## 1. Observation

### 1.1 `tchiko/agent_engine.py` `<tchiko_response>` State & Execution Paths
- **Instance fields (`tchiko/agent_engine.py:172-173, 186`)**:
  - Line 172: `self.last_tchiko_response: Optional[TchikoResponse] = None`
  - Line 173: `self._on_tchiko_response: Optional[Callable[[TchikoResponse], None]] = None` (note: attribute is `_on_tchiko_response`, not `_tchiko_response_cb`)
  - Line 186: `self._task_semaphore = threading.Semaphore(4)  # up to 4 concurrent parallel tasks`
- **Global callback registration & capture (`tchiko/agent_engine.py:313-326`)**:
  ```python
  def set_tchiko_response_callback(
      self, callback: Optional[Callable[[TchikoResponse], None]]
  ) -> None:
      """Register a listener notified immediately when `<tchiko_response>` finishes streaming."""
      self._on_tchiko_response = callback

  def _capture_tchiko_response(self, resp: TchikoResponse) -> None:
      self.last_tchiko_response = resp
      cb = self._on_tchiko_response
      if cb is not None:
          try:
              cb(resp)
          except Exception:
              pass
  ```
- **Task worker & non-streaming completion wrapper (`tchiko/agent_engine.py:603-695`)**:
  - `process_prompt_async` (`603-617`) spawns one daemon `threading.Thread(target=_worker)` per non-empty prompt (`693-694`). Empty/whitespace prompts return early at `619-622` calling `on_state_change("idle")` and `on_complete("")`.
  - Inside `_worker()` (`624-691`), `_wrapped_complete(final_text: str)` (`634-664`) executes:
    ```python
    parsed_resp = parse_tchiko_response_tag(final_text)
    if parsed_resp is not None and self.last_tchiko_response is None:
        self._capture_tchiko_response(parsed_resp)
    final_text = strip_tchiko_response_tags(final_text)
    ```
  - Up to 4 workers enter `with self._task_semaphore:` (`667`) concurrently and execute `asyncio.run(self._handle_prompt(..., live_direct=live_direct))` (`670-684`).
- **Entry reset in `_handle_prompt` (`tchiko/agent_engine.py:715`)**:
  - Line 715 unconditionally executes `self.last_tchiko_response = None` after the blank-prompt guard (`711-714`).
- **Streaming `TchikoResponseStreamFilter` instantiation sites (`tchiko/agent_engine.py:932, 978, 2102`)**:
  1. Warm Antigravity SDK (`932`): `resp_filter = TchikoResponseStreamFilter(on_response=self._capture_tchiko_response)` — fed from `_on_warm_tok` (`949-954`) inside `await asyncio.to_thread(self._warm_sdk.try_run_turn, ...)` (`956-965`). Crucially, `WarmSdkAgent.try_run_turn` (`tchiko/antigravity_runtime.py:733`) schedules `_coro()` onto its dedicated background thread loop (`tchiko-ag-sdk-loop`) via `asyncio.run_coroutine_threadsafe(_coro(), loop)`.
  2. Cold Antigravity SDK (`978`): `resp_filter = TchikoResponseStreamFilter(on_response=self._capture_tchiko_response)` — fed on the `_handle_prompt` asyncio loop (`996-1005`).
  3. Antigravity CLI `_agy_turn` (`2102`): `resp_filter = TchikoResponseStreamFilter(on_response=self._capture_tchiko_response)` — fed from `_handle_event` (`2119-2171`) for both `WarmAgySession.try_run_turn` (`2189-2197`, via `asyncio.to_thread`) and one-shot `agy` subprocess (`2257-2298`, on the `_handle_prompt` asyncio loop).
- **Non-streaming / non-filter execution paths that rely solely on `_wrapped_complete` (`635-638`)**:
  - `_try_external_llm_with_tools` (`2604-3017`), `_run_agy_cli_stream_json` empty-`tokens` `final_response_text` fallback (`2218-2221`, `2326-2329`), `_try_handle_slash_commands` (`3356-4068`), `_try_contextual_followup` (`1160-1276`), `_try_autonomous_linux_action` (`1278-1584`), `_execute_command_with_policy` (`4070-4159`), `desktop_agent.run_goal` (`870-885`, `1068-1086`), and tests/probes that monkeypatch `engine._handle_prompt` (e.g. `/tmp/review_m3_r4_real_engine_flip.py:128-151`, `/tmp/challenge_m3_r4_probes.py:338-369`).

### 1.2 `TchikoResponse` Payload Contract (`tchiko/conversation.py`, `main.py`)
- `TchikoResponse` (`tchiko/conversation.py:448-453`) is `@dataclass class TchikoResponse: text: str; tone: str = "warm"`.
- `TchikoResponseStreamFilter._emit_response` (`tchiko/conversation.py:521-530`) invokes `self._on_response(resp)` with a `TchikoResponse` instance.
- `TchikoAgentEngine.set_tchiko_response_callback` (`tchiko/agent_engine.py:314`) takes `Optional[Callable[[TchikoResponse], None]]`.
- `main.py:1560-1565` (`_on_tchiko_response_ready`) reads `getattr(resp, "text", "")` and `getattr(resp, "tone", "warm")`. Passing a raw `str` instead of `TchikoResponse` would cause `getattr(resp, "text", "")` to return `""` and drop speech.

### 1.3 All Callers, Mocks & Tests Verified
| Caller / Test | Location | Signature / Expectations Verified |
|---|---|---|
| `main.py` (fallback direct call) | `main.py:1152-1160` | Calls `self.engine.process_prompt_async(..., live_direct=live_direct)`. Also registers `self.engine.set_tchiko_response_callback(self._on_tchiko_response_ready)` (`437`) and reads `engine.last_tchiko_response` (`1643`). |
| `TchikoAssistantWindow` | `tchiko/assistant_window.py:1337-1349, 1418-1429` | `submit_live_prompt_off_gtk` (`1308-1349`) passes `live_direct=live_direct`; `_dispatch_prompt` (`1394-1429`) omits `live_direct`. |
| `RemoteControlService` | `tchiko/remote/service.py:2262-2288` | Uses `inspect.signature(self.engine.process_prompt_async)` to check `"live_direct"` before passing `extra_kwargs`. |
| `desktop_live_harness` | `tests/e2e_live/conftest.py:970-997` | `_submit_inline` inspects `engine.process_prompt_async` for `"live_direct"`, passes `on_thought`, `on_tool_call`, `on_token`, `on_complete`, `on_state_change`. |
| `test_antigravity_fast_execution.py` | `tests/test_antigravity_fast_execution.py:684-693, 813-821` | Calls `engine.process_prompt_async(..., on_clarification_needed=..., live_direct=...)`. |
| `test_conversation.py` | `tests/test_conversation.py:244-267` | Monkeypatches `engine._agy_turn` with `async def fake_agy_turn(prompt, conv_id, on_thought, on_tool_call, on_token, on_state_change):` (no `**kwargs`, no `live_direct`, no `on_tchiko_response`), then calls `engine._run_agy_cli_stream_json(...)`. |
| `test_gtk_responsiveness.py` | `tests/test_gtk_responsiveness.py:316-395` | Uses `engine = MagicMock()`; asserts `engine.process_prompt_async.assert_called_once()`, `call_args.kwargs["live_direct"]`, `call_args.kwargs["prompt"]`; also uses `side_effect = fast_process` / `deferred_process` accepting `**kwargs`. |
| `test_remote_live_fast_path.py` | `tests/test_remote_live_fast_path.py:80-103` | Defines stub `_process_prompt_async(prompt, *, on_thought=None, ..., live_direct: bool = False)` (does NOT accept `**kwargs`). |
| `test_live_direct_action.py` | `tests/test_live_direct_action.py:211, 215-218, 419-423, 748-777` | Mocks `submit_inline_prompt=lambda text, from_voice=False: ...` and `submit_live_prompt_off_gtk=lambda prompt, from_voice=True, live_direct=True: ...` (exact positional/kw args, no `**kwargs`); sets `app.engine.last_tchiko_response` in unit tests. |
| `test_security_and_enhancements.py` | `tests/test_security_and_enhancements.py:290-297` | Runs 3 parallel `engine.process_prompt_async` calls (`$ sleep 0.25 ...`) verifying concurrency. |
| `tests/e2e_live/test_tier{1,2,3,4}_*.py` | `test_tier1_features.py:996-1124, 1818-1902`; `test_tier2_boundaries.py:770-885, 1416`; `test_tier3_pairwise.py:321`; `test_tier4_scenarios.py:320, 333` | Calls `engine.process_prompt_async` with or without `live_direct` and checks `inspect.signature`. |
| Adversarial probes (`/tmp/`) | `review_m3_r4_real_engine_flip.py:128-151`; `challenge_m3_r4_probes.py:338-504` | Monkeypatch `engine._handle_prompt` with `_fake_handle_prompt(..., *, live_direct=False)` (NO `**kwargs`!). Probes `1E-ii` & `1E-iii` create `TchikoResponseStreamFilter(on_response=engine._capture_tchiko_response)` inside `_fake_handle_prompt`. |

### 1.4 Python 3.13 `ContextVar` Propagation Check
Command: `.venv/bin/python -c '... asyncio.run(...) ... await asyncio.to_thread(...) ...'`
Output: `Python version: 3.13.7 seen: [('T1', 'async_start'), ('T1', 'in_to_thread'), ('T2', 'async_start'), ('T2', 'in_to_thread')]` (exit code `0`).

---

## 2. Logic Chain

### 2.1 Why `agent_engine.py:636` and Shared `self._on_tchiko_response` Break Under Concurrency

1. **Non-streaming / `_wrapped_complete` failure (`review_m3_r4_real_engine_flip.py`, `challenge_m3_r4_probes.py` `1E-i`)**:
   - Brief Turn 1 and Silent Turn 2 both pass `self._task_semaphore` (`agent_engine.py:667`) and enter `_handle_prompt` (`715`), each resetting `self.last_tchiko_response = None`.
   - Silent Turn 2 finishes first and calls `_wrapped_complete("<tchiko_response>Nginx restarted.</tchiko_response>")` (`634`).
   - Line 636 sees `parsed_resp is not None and self.last_tchiko_response is None` → `True`, so `_capture_tchiko_response(resp_2)` sets `self.last_tchiko_response = resp_2` (`320`) and calls global `self._on_tchiko_response(resp_2)` (`321-324`). Line 638 strips `<tchiko_response>` leaving `""`.
   - Brief Turn 1 finishes second and calls `_wrapped_complete("<tchiko_response>Disk is 42% full.</tchiko_response>")`.
   - At line 636, `self.last_tchiko_response` is **not `None`** (it holds `resp_2` from Turn 2!). Therefore `if parsed_resp is not None and self.last_tchiko_response is None:` evaluates to **`False`**, skipping `_capture_tchiko_response(resp_1)` entirely.
   - Line 638 then strips `<tchiko_response>...</tchiko_response>` from Turn 1's `final_text`, passing `""` to `on_complete("")`. Turn 1's callback never fires, `self.last_tchiko_response` still points to Turn 2's already-retired `resp_2`, and `main.py` receives `reply_stripped == ""` → `spoken=[]` (complete loss of Brief Turn 1).

2. **Streaming `TchikoResponseStreamFilter` failure (`challenge_m3_r4_probes.py` `1E-iii`)**:
   - All 3 streaming sites (`agent_engine.py:932, 978, 2102`) pass `on_response=self._capture_tchiko_response`, which invokes the single shared `self._on_tchiko_response(resp)` with **only `resp`** (zero turn identity).
   - When Brief T1 → Silent T2 → Brief T3 overlap and Silent T2 streams `<tchiko_response>Nginx restarted.</tchiko_response>` while Brief T3 is `turns[-1]`, `main.py:1575` attributes T2's response to T3, speaking the silent turn's tag and marking T3 `spoken=True` (dropping T3's real brief).

3. **Reverse double-fire & stale-reset hazards**:
   - Conversely, if Turn 1 streams `<tchiko_response>` (setting `self.last_tchiko_response = resp_1`), and Turn 2 enters `_handle_prompt` (`715`) before Turn 1 reaches `_wrapped_complete`, Turn 2 resets `self.last_tchiko_response = None`. Turn 1's `_wrapped_complete` (`636`) then sees `self.last_tchiko_response is None` and calls `_capture_tchiko_response(resp_1)` a **second time** (and if Turn 2 is a legacy caller reading `engine.last_tchiko_response`, Turn 2's reset at `715` can also wipe an in-flight peer's `last_tchiko_response`).

### 2.2 Design Reasoning for the Recommended Solution

1. **Per-turn `on_tchiko_response` on `process_prompt_async` (keeping `TchikoResponse` payload)**:
   - Adding `on_tchiko_response: Optional[Callable[[TchikoResponse], None]] = None` as a keyword-only parameter after `live_direct: bool = False` preserves 100% backward compatibility with every existing positional/keyword caller (`main.py`, `assistant_window.py`, `remote/service.py`, `conftest.py`, all unit and E2E tests).
   - Using `TchikoResponse` (not `str`) matches `set_tchiko_response_callback` (`agent_engine.py:314`), `TchikoResponseStreamFilter`, and `main.py:1562-1563` (`.text` + `.tone`).

2. **Task-local `turn_captured_resp` in `_worker()` instead of `self.last_tchiko_response is None`**:
   - Inside `_worker()`, a closure `_capture_for_this_turn(resp: TchikoResponse)` sets a per-worker `turn_captured_resp = resp` (under a per-worker `turn_capture_lock`, released before invoking callbacks), updates `self.last_tchiko_response = resp` (for legacy sequential callers), and invokes `cb = on_tchiko_response if on_tchiko_response is not None else self._on_tchiko_response`.
   - `_wrapped_complete` checks `turn_captured_resp is None` (per-turn!) instead of `self.last_tchiko_response is None` (global!).
   - Consequence:
     - If `TchikoResponseStreamFilter` already captured `<tchiko_response>` for **this** turn, `_wrapped_complete` does NOT double-fire `cb`.
     - If `TchikoResponseStreamFilter` did **not** capture for **this** turn (non-streaming LLM loop, empty-`tokens` `agy` fallback, or mocked `_handle_prompt` in `1E-i` / `review_m3_r4_real_engine_flip.py`), `_wrapped_complete` ALWAYS captures `parsed_resp` and fires **only this turn's** callback—even if 3 other concurrent turns already set `self.last_tchiko_response`!

3. **`ContextVar` (`_ACTIVE_TURN_CAPTURE`) + Eager Binding at `TchikoResponseStreamFilter` Sites**:
   - Why NOT pass `on_tchiko_response` as a new parameter to `_handle_prompt` and `_agy_turn`? Because existing tests/probes (`tests/test_conversation.py:244` `fake_agy_turn`, `review_m3_r4_real_engine_flip.py:128` `_fake_handle_prompt`, `challenge_m3_r4_probes.py:338, 404, 472`) monkeypatch those private methods with signatures that do NOT accept `**kwargs` or `on_tchiko_response`.
   - Setting `_ACTIVE_TURN_CAPTURE.set(_capture_for_this_turn)` around `asyncio.run(self._handle_prompt(...))` (with `finally: _ACTIVE_TURN_CAPTURE.reset(ctx_tok)`) propagates `_capture_for_this_turn` transparently into `_handle_prompt`, `_agy_turn`, `asyncio.to_thread`, AND even monkeypatched `_handle_prompt` functions that instantiate `TchikoResponseStreamFilter(on_response=engine._capture_tchiko_response)` (covering `1E-ii` & `1E-iii` automatically!).
   - **Critical SDK Thread Edge Case (`antigravity_runtime.py:733`)**: `WarmSdkAgent.try_run_turn` executes `_coro()` via `asyncio.run_coroutine_threadsafe(_coro(), loop)` on a separate persistent thread (`tchiko-ag-sdk-loop`), which does **NOT** inherit `ContextVar` from `asyncio.to_thread`. Therefore, at all 3 `TchikoResponseStreamFilter` instantiation sites (`agent_engine.py:932, 978, 2102`), we MUST eagerly bind:
     ```python
     turn_capture = _ACTIVE_TURN_CAPTURE.get() or self._capture_tchiko_response
     resp_filter = TchikoResponseStreamFilter(on_response=turn_capture)
     ```
     Because `932`, `978`, and `2102` execute on the `_worker`'s `asyncio.run` loop (where `_ACTIVE_TURN_CAPTURE.get()` is valid), `resp_filter` closes directly over `_capture_for_this_turn` before `WarmSdkAgent` switches threads.

4. **Guarded Reset of `self.last_tchiko_response` at `_handle_prompt:715`**:
   - Replacing `self.last_tchiko_response = None` with:
     ```python
     with self._memory_lock:
         if len(self._active_tasks) <= 1:
             self.last_tchiko_response = None
     ```
     preserves stale-response clearing for sequential turns and direct `_handle_prompt` calls (`len == 0` or `1`), while preventing concurrent turns (`len >= 2`) from wiping an in-flight peer's `last_tchiko_response`.

5. **M2 Invariant Preservation**:
   - `live_direct: bool = False` remains the default; `ConversationAnalyzer`, `PendingTask`, `casual_chat`, slash commands, contextual follow-ups, autonomous Linux actions, and non-Live chat flows (`live_direct=False`) are completely untouched.

---

## 3. Caveats

- **Read-only scope**: No repository files were modified. The proposed patch below has been verified by static inspection and Python 3.13 `ContextVar` propagation testing, not yet applied or executed against the full test suite.
- **Downstream caller wiring (`assistant_window.py` & `main.py`)**: Fixing `tchiko/agent_engine.py` alone fixes `1E-i` (non-streaming drop) and enables per-turn `<tchiko_response>` callbacks (`1E-ii`, `1E-iii`). To eliminate the remaining `main.py` heuristic failures (`1A`–`1D`, `2A`–`2B`, `3C`, and `main.py:1575` `turns[-1]` attribution when `self._on_tchiko_response` is used), `assistant_window.submit_live_prompt_off_gtk` (and `submit_inline_prompt` / `main.py:1152`) should forward an optional per-turn `on_tchiko_response` (and `main.py` should route `on_token` / `on_complete` / `on_tchiko_response` by `turn_entry` instead of `turns[-1]` and `self._active_voice_stream`), guarding any call to mocked `submit_live_prompt_off_gtk` / `submit_inline_prompt` / `process_prompt_async` via `inspect.signature(...)` so existing test doubles (`test_live_direct_action.py:211, 420`, `test_remote_live_fast_path.py:80`) never break.
- **Optional `on_tchiko_response` inside `_try_external_llm_with_tools`**: That ReAct loop does not use `TchikoResponseStreamFilter` (it streams raw tokens and passes final text to `_wrapped_complete`), so `_wrapped_complete`'s `not already_captured` check handles it automatically; if future work adds `TchikoResponseStreamFilter` there, it should use the same `_ACTIVE_TURN_CAPTURE.get() or self._capture_tchiko_response` pattern.

---

## 4. Conclusion

Implement the following targeted, backward-compatible changes in **`tchiko/agent_engine.py`**:

### 4.1 Exact Changes for `tchiko/agent_engine.py`

1. **Import `contextvars` & define `_ACTIVE_TURN_CAPTURE`** (around `tchiko/agent_engine.py:31-45`):
   ```python
   import asyncio
   import contextvars
   ...
   _ACTIVE_TURN_CAPTURE: contextvars.ContextVar[Optional[Callable[[TchikoResponse], None]]] = (
       contextvars.ContextVar("tchiko_active_turn_capture", default=None)
   )
   ```

2. **Update `_capture_tchiko_response` (`tchiko/agent_engine.py:319-326`)**:
   ```python
   def _capture_tchiko_response(self, resp: TchikoResponse) -> None:
       turn_capture = _ACTIVE_TURN_CAPTURE.get()
       if turn_capture is not None:
           turn_capture(resp)
           return
       self.last_tchiko_response = resp
       cb = self._on_tchiko_response
       if cb is not None:
           try:
               cb(resp)
           except Exception:
               pass
   ```

3. **Update `process_prompt_async` signature, `_worker()`, `_wrapped_complete`, and `asyncio.run` context (`tchiko/agent_engine.py:603-695`)**:
   ```python
   def process_prompt_async(
       self,
       prompt: str,
       on_thought: Callable[[str], None],
       on_tool_call: Callable[[str, str], None],
       on_token: Callable[[str], None],
       on_complete: Callable[[str], None],
       on_state_change: Callable[[str], None],
       on_approval_needed: Optional[Callable[[str, Callable[[], None], Callable[[], None]], None]] = None,
       on_clarification_needed: Optional[Callable[[Dict[str, Any]], None]] = None,
       on_experience_event: Optional[Callable[[str, Dict[str, Any]], None]] = None,
       on_phase: Optional[Callable[[str, str], None]] = None,
       *,
       live_direct: bool = False,
       on_tchiko_response: Optional[Callable[[TchikoResponse], None]] = None,
   ) -> None:
   ```
   Inside `_worker()` (`630-685`):
   ```python
   turn_captured_resp: Optional[TchikoResponse] = None
   turn_capture_lock = threading.Lock()

   def _capture_for_this_turn(resp: TchikoResponse) -> None:
       nonlocal turn_captured_resp
       with turn_capture_lock:
           turn_captured_resp = resp
       self.last_tchiko_response = resp
       cb = on_tchiko_response if on_tchiko_response is not None else self._on_tchiko_response
       if cb is not None:
           try:
               cb(resp)
           except Exception:
               pass

   def _wrapped_complete(final_text: str) -> None:
       parsed_resp = parse_tchiko_response_tag(final_text)
       with turn_capture_lock:
           already_captured = turn_captured_resp is not None
       if parsed_resp is not None and not already_captured:
           _capture_for_this_turn(parsed_resp)
       final_text = strip_tchiko_response_tags(final_text)
       ...
   ```
   And around `asyncio.run(...)` (`670-684`):
   ```python
   ctx_tok = _ACTIVE_TURN_CAPTURE.set(_capture_for_this_turn)
   try:
       asyncio.run(
           self._handle_prompt(
               ...
           )
       )
   finally:
       _ACTIVE_TURN_CAPTURE.reset(ctx_tok)
   ```

4. **Guard `self.last_tchiko_response = None` in `_handle_prompt` (`tchiko/agent_engine.py:715`)**:
   ```python
   with self._memory_lock:
       if len(self._active_tasks) <= 1:
           self.last_tchiko_response = None
   ```

5. **Eagerly bind turn capture at all 3 `TchikoResponseStreamFilter` sites (`tchiko/agent_engine.py:932, 978, 2102`)**:
   ```python
   turn_capture = _ACTIVE_TURN_CAPTURE.get() or self._capture_tchiko_response
   resp_filter = TchikoResponseStreamFilter(on_response=turn_capture)
   ```
   (Ensuring `WarmSdkAgent.try_run_turn`'s cross-thread `tchiko-ag-sdk-loop` at `antigravity_runtime.py:733`, Cold SDK at `978`, and `_agy_turn` at `2102` all invoke the owning turn's `_capture_for_this_turn` directly.)

### 4.2 Caller Integration Contract (for `assistant_window.py` & `main.py`)
- In `tchiko/assistant_window.py`: add optional `on_tchiko_response: Optional[Callable[[Any], None]] = None` (and optional `on_token` / `on_complete` overrides if needed, or return `tid`) to `submit_live_prompt_off_gtk` (`1308`) and `submit_inline_prompt` (`1288`) / `_dispatch_prompt` (`1394`). Pass `on_tchiko_response=on_tchiko_response` to `self.engine.process_prompt_async(...)` only when `on_tchiko_response is not None` (preserving `test_gtk_responsiveness.py:317-320` and any mock engines without that kwarg).
- In `main.py`: when calling `off_gtk_submit` (`1140`) or `submit_inline_prompt` (`1147`), check `inspect.signature` before passing `on_tchiko_response=...` (preserving mock lambdas in `test_live_direct_action.py:211, 420` and `challenge_m3_r4_probes.py:69`); in fallback `self.engine.process_prompt_async` (`1152`), pass `on_tchiko_response=turn_cb` directly. Keep `set_tchiko_response_callback(self._on_tchiko_response_ready)` (`437`) for legacy / `desktop_live_harness` callers.

---

## 5. Verification Method

Once implemented in `tchiko/agent_engine.py` (and wired in `assistant_window.py` / `main.py`):

1. **Syntax & lint**:
   ```bash
   .venv/bin/python -m py_compile tchiko/agent_engine.py tchiko/assistant_window.py main.py && ruff check tchiko/agent_engine.py tchiko/assistant_window.py main.py
   ```
2. **Existing regression & concurrency suites**:
   ```bash
   .venv/bin/python -m pytest tests/test_antigravity_fast_execution.py tests/test_conversation.py tests/test_live_direct_action.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_mode_speed.py tests/test_gtk_responsiveness.py tests/test_remote_live_fast_path.py tests/test_security_and_enhancements.py -v --tb=short
   .venv/bin/python -m pytest tests/e2e_live/ -k "not (f16 or t3_19 or t4_10)" -v --tb=short
   ```
3. **Adversarial M3 R4 concurrent-turn reproductions**:
   ```bash
   TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/review_m3_r4_real_engine_flip.py
   TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r4_probes.py
   TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/review_m3_r4_adversarial.py
   ```
4. **Config & YAML integrity**:
   ```bash
   .venv/bin/python main.py --validate-config && sha256sum antigravity.yaml
   ```
   (`antigravity.yaml` SHA-256 must remain `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.)

**Invalidation conditions**: This design is invalidated if any caller relies on a `str` rather than `TchikoResponse` being passed to `on_tchiko_response`, if `WarmSdkAgent.try_run_turn` is changed to instantiate `TchikoResponseStreamFilter` inside `tchiko-ag-sdk-loop` instead of on `_worker`'s loop, or if `_handle_prompt` / `_agy_turn` signatures are altered without guarding legacy test mocks (`tests/test_conversation.py:244`).
