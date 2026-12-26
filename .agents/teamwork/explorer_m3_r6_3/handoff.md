# Handoff Report — `explorer_m3_r6_3` (Hard Handoff)

**Summary:** Beyond the two defects already reproduced by `challenger_m3_r5_1` (`2A`/`2B` cancelled `VoiceStreamSession` resurrection and `6B` typed chat `<tchiko_response>` hijacking), static audit of `main.py`, `tchiko/assistant_window.py`, `tchiko/agent_engine.py`, and `tchiko/live_mode.py` uncovered concrete remaining concurrency/cleanup gaps: (1) in `main.py`, `_on_agent_response_done` (`1865-1970`) does not gate `suppressed`/`engine_resp` reconciliation or `speak` on `from_voice` (and line `1933` finishes an active `intent == "talk"` stream when `_voice_turns` is empty), `_on_live_mode_state("off", ...)` (`774-780`) performs no cleanup of `_voice_turns`, `_active_voice_stream`, or `brief_requested` (allowing in-flight briefs to speak after Live Mode stops), and `_dispatch_live_prompt_to_agent` (`1221`) can leak on blank prompts or un-completed rolled-back `turn_entry`; (2) in `tchiko/assistant_window.py`, `submit_live_prompt_off_gtk` (`1340-1390`) leaks a zombie task in `_active_tasks` if `process_prompt_async` raises and has a TOCTOU window with `destroy()`; and (3) `tchiko/remote/service.py:2276` also omits `on_tchiko_response`, sharing the same `6B` `<tchiko_response>` leak vector into desktop `app._on_tchiko_response_ready`.

---

## 1. Observation

### 1.1 `main.py` — `_on_agent_response_done` with `from_voice=False`, Rollback, and `_on_live_mode_state`

1. **`from_voice=False` concurrency in `_on_agent_response_done` (`main.py:1816-1971`) & `_on_agent_response_token` (`main.py:1774-1814`)**:
   - `_pop_matching_voice_turn_locked` is only called under `elif from_voice and turns:` (`main.py:1841`), so `from_voice=False` never pops an entry from `_voice_turns`.
   - `has_remaining_turns = bool(turns)` (`main.py:1848`) remains `True` when `_voice_turns` is non-empty, so line `1933` (`elif bound_turn is None and (from_voice or not has_remaining_turns):`) is skipped when `from_voice=False` and `turns` is non-empty.
   - **However**, at `main.py:1865-1917`:
     ```python
     1865:             if bound_turn is None:
     1866:                 suppressed = self._get_suppressed_resp_refs_locked()
     1867:                 retired = self._get_retired_resp_refs_locked()
     1868:
     1869:                 will_speak = (
     1870:                     not already_spoken
     1871:                     and (from_voice or self.voice_engine.is_active)
     1872:                     and (brief_requested or should_speak_live_action(self.config.data, "speak_completions"))
     1873:                 )
     ```
     `if bound_turn is None:` executes **even when `from_voice=False`**. When `self.voice_engine.is_active` is `True` and `should_speak_live_action(self.config.data, "speak_completions")` is `True` (`silent_actions=False`), `will_speak` is `True` for a typed chat (`from_voice=False`). If that typed chat has no `<tchiko_response>` (`chosen_tagged is None`), lines `1898-1917` read `engine_resp` (`self.engine.last_tchiko_response`) or `suppressed.popleft()` (belonging to an active voice turn in `turns`), retire it via `self._retire_resp_locked(...)`, and speak it via `self._on_tchiko_response_ready(chosen_tagged, force_speak=True)` (`main.py:1959`) — or speak `generate_done_summary` (`main.py:1966-1968`). Even when `will_speak` is `False`, lines `1876-1882` inspect `engine_resp` and `suppressed` for `from_voice=False`.
   - At `main.py:1933-1948`:
     ```python
     1933:         elif bound_turn is None and (from_voice or not has_remaining_turns):
     ...
     1941:             if not has_remaining_turns:
     1942:                 with self._get_brief_state_lock():
     1943:                     stream = getattr(self, "_active_voice_stream", None)
     1944:                     if stream is not None:
     1945:                         self._active_voice_stream = None
     1946:                         self._active_voice_stream_turn_id = None
     1947:             if stream is not None and stream.finish():
     1948:                 return
     ```
     Because `_route_and_execute` (`main.py:980-1006`) for `intent == "talk"` sets `self._active_voice_stream = stream` **without** registering in `_voice_turns`, `turns` is empty (`has_remaining_turns == False`). A typed chat (`from_voice=False`) finishing concurrently satisfies `not has_remaining_turns`, clears `self._ack_cancel_event`, calls `self.voice_engine.set_agent_busy(False)`, clears `self._active_voice_stream`, and calls `stream.finish()` (`main.py:1947`), prematurely closing the active `talk` stream.
   - At `main.py:1783-1812` (`_on_agent_response_token`): `if not (from_voice or self.voice_engine.is_active): return` allows `from_voice=False` into `elif tid` / `else: stream = active_stream` (`1811`) if `tid == 0` and `voice_engine.is_active=True`.

2. **Confirmed `2A`/`2B` stream cancellation gap (`main.py:759-772, 905-907, 1164-1180, 1689-1697, 1850-1970`)**:
   - `_cancel_active_voice_stream()` (`main.py:759-772`, invoked on `"mute_speech"` at `852` and on every accepted transcript at `906`) and stream-supersede (`main.py:1165-1168`) set `item["stream"] = None` without marking `item["stream_cancelled"] = True` (or `item["spoken"] = True`).
   - Consequently, a cancelled or superseded brief turn (whether interrupted by `"stop talking"`, a newer brief turn, or even a newer silent command hitting `main.py:906`) later finds `turn_stream is None` and `already_spoken is False` in `_on_agent_response_done`, falling through to `generate_done_summary` + `self.voice_engine.speak(..., interrupt=...)` (`main.py:1966-1968`).

3. **`submit_live_prompt_off_gtk` rollback (`main.py:1122-1280, 1608-1616`)**:
   - When `res is False`, `getattr(assistant_win, "_destroyed", False)` is `True`, or `off_gtk_submit` raises, `dispatched` stays `False`. The `finally:` block (`main.py:1252-1279`) calls `self._rollback_voice_turn_brief_state(turn_entry)`, cancels `turn_stream` and clears `_active_voice_stream` if it matches `turn_stream`, clears `_ack_cancel_event` if it matches `ack_cancel`, and when `not has_remaining`, cancels any remaining `_active_voice_stream` and calls `self.voice_engine.set_agent_busy(False)`.
   - **Gap A (blank prompt `None` return)**: `TchikoAssistantWindow.submit_live_prompt_off_gtk` (`tchiko/assistant_window.py:1327-1329`) returns `None` (not `False`) when `not prompt.strip()`. `_dispatch_live_prompt_to_agent` does not check `if not (transcript or "").strip(): return` before `_register_voice_turn_brief_state` (`main.py:1126`) and `set_agent_busy(True)` (`1137`), and `main.py:1221` (`if res is False or getattr(assistant_win, "_destroyed", False):`) treats `res=None` (when not `_destroyed`) as `dispatched = True` (needed for `SimpleNamespace` mocks). A whitespace-only transcript would permanently leak `turn_entry` in `_voice_turns`, `set_agent_busy(True)`, and `turn_stream`.
   - **Gap B (rolled-back `turn_entry` flags)**: `_rollback_voice_turn_brief_state` (`main.py:1608-1616`) removes `entry` from `turns` without setting `entry["completed"] = True` and `entry["stream"] = None`. If `destroy()` occurred after `process_prompt_async` started (`assistant_window.py:1371`) before `main.py:1221` rolled back, any closure holding `turn_entry` does not see `completed=True`.

4. **`_on_live_mode_state` cleanup on Live Mode stop (`main.py:774-781` & `tchiko/live_mode.py:182-207`)**:
   - `LiveModeController._emit_unified_state()` (`tchiko/live_mode.py:191-206`) emits `"off"` (not `"stopped"` or `"idle"`) when Live Mode stops.
   - `main.py:774-780`:
     ```python
     774:     def _on_live_mode_state(self, state: str, detail: str) -> None:
     775:         if state not in ("off", ""):
     776:             self._ensure_direct_dispatch_pool(prewarm=4)
     777:         if hasattr(self, "ghost_win"):
     778:             self.ghost_win.set_voice_state(state, detail)
     779:         if hasattr(self, "assistant_win"):
     780:             self.GLib.idle_add(self.assistant_win.set_voice_active, state not in ("off", ""))
     ```
   - Stopping Live Mode (`state == "off"`, or `"stopped"` if passed by a caller) does **not**:
     - cancel `self._active_voice_stream` (note `VoiceStreamSession.finish()` at `tchiko/voice_engine.py:1030-1041` does NOT check `self._epoch != self._engine._speak_epoch`);
     - mark/clear `self._voice_turns`, `_suppressed_tchiko_resp_refs`, `_retired_tchiko_resp_refs`, `_pending_brief_prompts`, `_live_brief_requested`, or `_ack_cancel_event`;
     - reset `self.voice_engine.set_agent_busy(False)`;
     - shut down `self._direct_dispatch_pool` (only `app.quit()` at `main.py:1985-1996` cleans these up).
   - **Observed consequence**: Because `_on_tchiko_response_ready` (`main.py:1683-1686`) and `_on_agent_response_done` (`main.py:1953-1956`) check `(brief_requested or self.voice_engine.is_active)` and `(from_voice or self.voice_engine.is_active)`, an in-flight brief turn (`brief_requested=True, from_voice=True`) that finishes **after** Live Mode is turned OFF (`voice_engine.is_active == False`) still calls `self.voice_engine.speak(...)`!
   - Also note `tests/test_gtk_responsiveness.py:129-139` creates `app = TchikoApplication.__new__(TchikoApplication)` with `app.live_mode = LiveModeController(..., app._on_live_mode_state)` and `self.addCleanup(app.live_mode.stop)` **without** initializing `app._brief_state_lock` or `app._voice_turns` — so any cleanup in `_on_live_mode_state` MUST use the lazy `_get_brief_state_lock()` / `_get_voice_turns_locked()` / `_get_*` helpers and guard `hasattr(self, "voice_engine")`.

---

### 1.2 `tchiko/assistant_window.py` — `_on_tok_fast`, `_on_response_complete`, `_task_done_callbacks`, `destroy()`

1. **Zombie `_active_tasks[tid]` on `process_prompt_async` exception (`tchiko/assistant_window.py:1340, 1370-1391`)**:
   - `GLib.idle_add(self._attach_live_task_ui, tid, cmd, bool(from_voice), ts)` runs inside `with self._task_seq_lock:` at `1340`, **before** `self.engine.process_prompt_async(...)` at `1371`.
   - If `process_prompt_async` raises (`1385-1390`), `task_callbacks.pop(tid, None)` cleans `_task_done_callbacks`, **but** `_attach_live_task_ui` is already queued in GLib and will still execute on the GTK thread, inserting a permanent `"Thinking…"` spinner task into `self._active_tasks[tid]` whose `_on_response_complete` will never run.
   - Same in `_dispatch_prompt` (`1448-1471`): `self._active_tasks[tid] = task` (`1448`) is inserted before `self.engine.process_prompt_async(...)` (`1460`) with no `try/except` cleanup.

2. **TOCTOU window between `_task_seq_lock` release (`1340`) and `process_prompt_async` (`1371`) on `destroy()`**:
   - `_destroyed` is checked at `1325` and `1332` (under `_task_seq_lock`), then the lock is released at `1340`.
   - If `_on_live_monitor_destroy()` (`584-607`) runs on the GTK main thread between `1340` and `1371`, `submit_live_prompt_off_gtk` still invokes `self.engine.process_prompt_async(...)` (`1371`) and returns `tid` (an `int`), even though `_on_live_monitor_destroy` already set `_destroyed = True` and cleared `_active_tasks` and `_task_done_callbacks`. (`main.py:1221` catches `_destroyed` after return and rolls back `_voice_turns`, though the background agent turn still launched.)

3. **Mid-flight `destroy()` drops `_task_done_callbacks` (`tchiko/assistant_window.py:595-607, 1731-1739`)**:
   - When `_on_live_monitor_destroy()` clears `_active_tasks` (`603`) and `_task_done_callbacks` (`607`), any already-running turn whose `GLib.idle_add(self._on_response_complete, tid, _full)` later fires hits `if task is None: return False` (`1738`) and silently drops `done_cb` (`app._on_agent_response_done`). In normal app operation `delete-event` hides rather than destroys (`199-201`), and `destroy()` occurs at `app.quit()` or in tests; however, if `assistant_win.destroy()` were ever called while `app` stayed alive, `app._voice_turns` would not be notified.

4. **Missing `_destroyed` guards on UI/dispatch methods callable via `GLib.idle_add`**:
   - `submit_inline_prompt` (`1294-1298`), `_dispatch_prompt` (`1436-1471`, including its `_on_tok_fast` at `1452-1458`), `set_voice_active` (`1284-1292`), and `set_remote_connected` (`275-287`) do not check `getattr(self, "_destroyed", False)` (while `main.py:583, 780, 1227` schedule them via `GLib.idle_add`).
   - `_dispatch_prompt` (`1460-1471`) omits `on_tchiko_response` (Challenger `6B`); additionally, `tchiko/remote/service.py:2262-2288` calls `self.engine.process_prompt_async(...)` without `on_tchiko_response`, sharing the exact same fallback to `engine._on_tchiko_response` (`app._on_tchiko_response_ready`) when RC and desktop Live Mode share `self.engine` (`main.py:387, 458`).

---

### 1.3 `tchiko/agent_engine.py` — `_worker`, `_capture_for_this_turn`, `_ACTIVE_TURN_CAPTURE`, `_handle_prompt`

1. **Blank prompt early return (`tchiko/agent_engine.py:629-632, 741-744`)**:
   - `if not (prompt or "").strip():` at `629-632` returns before spawning `_worker` or touching `_task_semaphore`, synchronously invoking `on_state_change("idle")` and `on_complete("")` on the caller thread.
   - Inside `_handle_prompt` (`741-744`), the same check runs inside `_worker` under `with self._task_semaphore:` (`693`) and `try...finally: _ACTIVE_TURN_CAPTURE.reset(ctx_tok)` (`696-714`), releasing both cleanly.

2. **`_wrapped_complete` + `except Exception:` double `on_complete` risk (`tchiko/agent_engine.py:658-690, 698-719`)**:
   - `_wrapped_complete` calls `on_complete(final_text)` at `690`. If `on_complete` raises or anything in `_handle_prompt` raises after `on_complete` ran, `except Exception as exc:` (`715-718`) runs `on_state_change("alert")`, `on_token(f"\n⚠️ Error: {exc}\n")`, and **`on_complete(f"Error: {exc}")` a second time**.

3. **`_capture_for_this_turn` & `_ACTIVE_TURN_CAPTURE` (`tchiko/agent_engine.py:96-98, 324-335, 643-664, 696-714, 964-1012, 2136-2137`)**:
   - `_capture_for_this_turn` acquires `turn_capture_lock` only around `turn_captured_resp = resp`, releasing it before invoking `cb(resp)` (no deadlock on re-entry).
   - All 3 `TchikoResponseStreamFilter` sites (`964-965`, `1011-1012`, `2136-2137`) resolve `turn_capture = _ACTIVE_TURN_CAPTURE.get() or self._capture_tchiko_response` on the asyncio loop thread before `asyncio.to_thread` / `WarmSdkAgent` (`tchiko-ag-sdk-loop`) / `agy` reader threads, so cross-thread token emission never loses per-turn binding.
   - **Fallback vector (`651`)**: `cb = on_tchiko_response if on_tchiko_response is not None else self._on_tchiko_response` still falls back to the global callback whenever a caller (`assistant_window._dispatch_prompt` or `remote/service.py:2276`) omits `on_tchiko_response`.
   - **Shared `self.last_tchiko_response` (`650, 745-747`)**: Under concurrent turns (`_task_semaphore(4)`), `self.last_tchiko_response` is overwritten by whichever turn emits `<tchiko_response>` most recently (safe for bound desktop turns because `main.py:1824` sets `engine_resp = None` when `bound_turn is not None`, but unsafe for legacy unbound callers).
   - **Unlocked `self.memory` mutations under `_task_semaphore(4)` (`2088-2091, 2149-2152, 2257-2258, 2365-2366`)**: Concurrent workers read/write `self.memory["agy_conversation_id"]` and `self.memory["agy_conversation_ts"]` outside `self._memory_lock` (`_save_memory` acquires `_memory_lock`, not the preceding read/write).

---

## 2. Logic Chain

1. **Question 1 (`main.py`)**:
   - `_pop_matching_voice_turn_locked` is already safe against `from_voice=False` (`1841`), and `has_remaining_turns` protects `_voice_turns` cleanup (`1933`) *as long as `turns` is non-empty*.
   - However, because `main.py:1865` (`if bound_turn is None:`) and `1953` (`if not (from_voice or self.voice_engine.is_active):`) do not isolate `from_voice=False` from voice-turn `suppressed`/`retired`/`engine_resp` state, a concurrent typed chat under `speak_completions=True` can steal an in-flight voice turn's `<tchiko_response>`. And when `turns` is empty, `1933` (`or not has_remaining_turns`) allows `from_voice=False` to prematurely `.finish()` a concurrent `intent == "talk"` `_active_voice_stream`.
   - In `submit_live_prompt_off_gtk` rollback (`1215-1280`), existing error/`_destroyed`/`res is False` paths work cleanly except for whitespace-only transcripts (`submit_live_prompt_off_gtk` returns `None`, treated as `dispatched=True`) and leaving `completed=False` on rolled-back `turn_entry`.
   - In `_on_live_mode_state` (`774-780`), stopping Live Mode emits `"off"` (`tchiko/live_mode.py:191-206`) with zero cleanup of `_active_voice_stream`, `_voice_turns`, `_suppressed_tchiko_resp_refs`, or `brief_requested` — allowing already-dispatched brief turns to speak after Live Mode is off.
2. **Question 2 (`tchiko/assistant_window.py`)**:
   - `_on_tok_fast` (`1350`) and `_on_live_monitor_destroy` (`584-607`) properly guard against post-destroy GTK calls, except for `submit_inline_prompt`/`_dispatch_prompt`/`set_voice_active`/`set_remote_connected`, the `_attach_live_task_ui` (`1340`) zombie leak on `process_prompt_async` exception (`1385`), the `1340-1371` TOCTOU window with `destroy()`, and missing `on_tchiko_response` in `_dispatch_prompt` (`1460`) and `remote/service.py` (`2276`).
3. **Question 3 (`tchiko/agent_engine.py`)**:
   - `_ACTIVE_TURN_CAPTURE`, `_capture_for_this_turn`, `_task_semaphore`, and blank-prompt early return (`629-632`) are structurally sound; remaining edge cases are double `on_complete` if an exception occurs after `_wrapped_complete` (`690`/`718`), synchronous `on_complete("")` on blank prompt (`631`), fallback to `self._on_tchiko_response` when `on_tchiko_response=None` (`651`), and unlocked `self.memory` updates across `_task_semaphore(4)` workers.

---

## 3. Caveats

- This audit was strictly read-only source inspection; no repository files were modified and no new runtime probes were executed during this turn (prior test/probe results cited in `challenger_m3_r5_1/handoff.md` and `tests/test_live_direct_action.py`, `tests/test_gtk_responsiveness.py` were inspected).
- **Important test-compatibility constraint for any M3 Iteration 6 fixes**:
  - `tests/test_gtk_responsiveness.py:129-139` creates `TchikoApplication.__new__(TchikoApplication)` with `app.live_mode = LiveModeController(..., app._on_live_mode_state)` and `self.addCleanup(app.live_mode.stop)` without initializing `_brief_state_lock`, `_voice_turns`, `_active_voice_stream`, etc. Any cleanup added to `_on_live_mode_state` must use lazy `_get_*` accessors and `getattr`/`hasattr` checks.
  - `tests/test_live_direct_action.py:558` and `SimpleNamespace` mocks rely on `main.py:1220-1223` treating `None` return from a 3-arg mock `submit_live_prompt_off_gtk` as `dispatched = True`; therefore blank-prompt filtering should happen at the top of `_dispatch_live_prompt_to_agent` (`if not (transcript or "").strip(): return`), not by treating `res is None` as failure in `main.py:1221`.

---

## 4. Conclusion

Actionable M3 Iteration 6 hardening targets (prioritized):

| Priority | Location | Issue & Recommended Fix |
|---|---|---|
| **HIGH / MEDIUM** (Confirmed `2A`/`2B`) | `main.py:759-772, 906, 1165-1168, 1689, 1850-1970` | Mark `item["stream_cancelled"] = True` (and `item["spoken"] = True` when appropriate) wherever `item["stream"]` is cleared on cancel/supersede, and skip completion speech when `stream_cancelled` is set. |
| **HIGH / MEDIUM** (Confirmed `6B` + RC parity) | `tchiko/assistant_window.py:1460`, `tchiko/remote/service.py:2262-2288` | Pass `on_tchiko_response=lambda _r: None` (gated via `inspect.signature`) when `not from_voice` in `_dispatch_prompt` and in `RemoteControlService`, so neither non-voice GUI chat nor RC turns trigger desktop `app._on_tchiko_response_ready`. |
| **MEDIUM** | `main.py:1857-1970, 1783-1812` | In `_on_agent_response_done`, skip the `suppressed`/`retired`/`engine_resp` reconciliation block (`1865-1917`), `_tchiko_response_spoken` reset (`1857-1860`), and `1933` stream/busy cleanup (`elif bound_turn is None and from_voice:`) when `not from_voice`; and in `_on_agent_response_token`, guard `from_voice` before touching `active_stream`. |
| **MEDIUM** | `main.py:774-781` | In `_on_live_mode_state`, when `state in ("off", "", "stopped")`, cancel `_active_voice_stream`, mark existing turns `stream_cancelled=True`/`completed=True`/`spoken=True` before clearing `_voice_turns`, `_suppressed_tchiko_resp_refs`, `_retired_tchiko_resp_refs`, `_ack_cancel_event`, and `set_agent_busy(False)` (using lazy `_get_*` helpers for `TchikoApplication.__new__` tests). Optionally shut down `_direct_dispatch_pool` on `"off"` (`_ensure_direct_dispatch_pool` recreates it on restart). |
| **LOW / MEDIUM** | `main.py:1084, 1608-1616`; `tchiko/assistant_window.py:1340-1390, 1284, 1294, 1436, 275` | Guard blank `transcript` at entry to `_dispatch_live_prompt_to_agent` (`if not (transcript or "").strip(): return`) and set `entry["completed"] = True; entry["stream"] = None` in `_rollback_voice_turn_brief_state`. In `assistant_window.py`, track/remove `_attach_live_task_ui` (and clean `_active_tasks`) if `process_prompt_async` raises, re-check `_destroyed` before `1371`, and add `_destroyed` guards to `submit_inline_prompt`, `_dispatch_prompt`, `set_voice_active`, and `set_remote_connected`. |
| **LOW** | `tchiko/agent_engine.py:658-690, 715-718` | Add a `completed` boolean guard in `_wrapped_complete` so `except Exception` (`715`) never calls `on_complete` a second time after `_wrapped_complete` already ran `on_complete` (`690`). |

---

## 5. Verification Method

After applying Iteration 6 fixes, verify from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. Syntax & existing suites + `antigravity.yaml` integrity:
   - `.venv/bin/python -m py_compile main.py tchiko/assistant_window.py tchiko/agent_engine.py tchiko/live_mode.py tchiko/remote/service.py`
   - `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_antigravity_fast_execution.py tests/test_conversation.py tests/test_gtk_responsiveness.py tests/test_security_and_enhancements.py tests/test_remote_live_fast_path.py -v --tb=short`
   - `sha256sum antigravity.yaml` (must remain `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).
2. Existing `/tmp/` adversarial concurrency suite:
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r5_concurrency.py` (all 8 scenarios including `2A`, `2B`, `6B` must pass).
3. New targeted regression checks to add in `tests/test_live_direct_action.py` / `tests/test_gtk_responsiveness.py`:
   - `from_voice=False` completion while `intent == "talk"` `_active_voice_stream` is active and while `voice_engine.is_active=True, speak_completions=True` with an active brief turn in `_voice_turns`.
   - `live_mode.stop()` / `_on_live_mode_state("off", ...)` while a `brief_requested=True` turn is in-flight: verify stream cancelled, `_voice_turns` empty, and post-stop completion does NOT call `voice_engine.speak`.
   - `submit_live_prompt_off_gtk` when `process_prompt_async` raises: verify `_active_tasks` and `_task_done_callbacks` are empty after GLib pump.
   - `RemoteControlService` prompt emitting `<tchiko_response>` while desktop Live Mode has an active brief turn: verify desktop `_on_tchiko_response_ready` is not invoked.

**Invalidation conditions**: Any regression in `tests/test_gtk_responsiveness.py` (`TchikoApplication.__new__` tests), `tests/test_live_direct_action.py`, or any change to `antigravity.yaml` SHA-256 invalidates this handoff.
