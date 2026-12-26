# Handoff Report — `explorer_m3_r10_1` (Hard Handoff)

**Summary**: The `[HIGH]` RC Live Mode parity gap occurs because M2 gated `try_smart_app_or_url_launch` behind `if not live_direct` (`tchiko/agent_engine.py:1107`) assuming callers would intercept `matched_live_desktop_command` before `process_prompt_async` (as `main.py:1053` does), whereas `tchiko/remote/service.py:1533,1671` still routes matched commands through `_handle_remote_prompt` → `process_prompt_async(..., live_direct=True)` — and existing RC unit tests explicitly assert `_handle_remote_prompt` and `process_prompt_async` are called for matched commands (`"open firefox"`, `"click delete button"`). The `[LOW]` `live_voice_stage: "idle"` gap affects `on_complete("")` (`service.py:2230`), empty/errored TTS summaries (`2245-2258`), `_handle_remote_prompt` exceptions/cancellations (`2291-2295`), `_process_live_voice_utterance` mid-flight exceptions (`1410-1681`), and `live_stop_control` (`1982-1992`).

---

## 1. Observation

### 1.1 Desktop vs. Remote Control Deterministic Desktop Routing

1. **Desktop matcher definition (`tchiko/voice_engine.py:315-330`)**:
   `matched_live_desktop_command(text)` returns `True` iff any of three conditions matches:
   - `try_instant_desktop_action(clean) is not None` (`scroll down`, `type ...`, hotkeys)
   - `try_smart_app_or_url_launch(clean) is not None` (`open calculator`, `open firefox`, `navigate to github.com`, `open <browser> and navigate to <site>`)
   - `detect_execution_mode(clean) == "mouse"` (`click delete button`, `click on Save using my mouse`)

2. **Desktop Live Mode (`main.py:1053-1078, 1803-1899`)**:
   - After instant voice controls (`990-1003`) and guardrails (`1006-1043`), `main.py:1053` checks `if self.live_mode.is_active and matched_live_desktop_command(transcript):`, settles any `EarlyStart` hit, and spawns `_run_matched_live_desktop` (`1071-1077`), returning before `should_use_direct_live_fast_path` (`1082`) or `process_prompt_async`.
   - `_run_matched_live_desktop` (`1803-1899`) arms `self.engine.desktop_agent.confirm_destructive()` if `confirmed_destructive` (`1857-1858`), invokes `self.engine.desktop_agent.run_goal(transcript, ..., cancel_seq=cancel_seq)` (`1859-1864`), clears `_confirmed_destructive` in `finally:` (`1892-1893`), and records turns (`1889-1890`).
   - Inside `DesktopVisionAgent.run_goal` (`tchiko/desktop_agent.py:2054-2250`), RBAC (`2080`), `VirtualRedCursor` / `preserve_system_pointer` (`2097-2100`), `KillSwitch` / `VerbalConfirmGate` (`2109-2133`), Tier 1A `try_smart_app_or_url_launch` (`2191-2247`), and Tier 1B `try_instant_desktop_action` (`2250+`) all execute locally with `agy_calls == []`.

3. **Remote Control Live Mode (`tchiko/remote/service.py:1533-1681, 2073-2295`)**:
   - `_process_live_voice_utterance` (`1376-1681`) runs instant voice controls (`1441-1468`) and guardrails (`1473-1520`), then computes `is_matched = matched_live_desktop_command(text)` (`1533`) and `use_direct = should_use_direct_live_fast_path(self.config.data, text)` (`1543`, `True` by default; `False` if `noca_opt_in` or `direct_execute=False` or `wants_brief`/`explicit_casual`).
   - `is_matched` suppresses `classify_voice_turn` (`1548`: `if not is_matched:`) and NOCA (`1590`: `and not is_matched`), then falls through to `await self._handle_remote_prompt(..., live_direct=use_direct, wants_brief=wants_brief, confirmed_destructive=confirmed_destructive)` (`1671-1681`).
   - `_handle_remote_prompt` (`2091-2295`) sets `self._busy = True` synchronously (`2132`), emits `live_voice_stage` `"thinking"` (`2146`), calls `da.confirm_destructive()` only when `confirmed_destructive and self._can_invoke_desktop_run_goal(prompt, live_direct=eff_live_direct)` (`2274-2276`), and dispatches `self.engine.process_prompt_async(..., live_direct=eff_live_direct)` (`2278-2290`).
   - `_can_invoke_desktop_run_goal` (`2073-2090`) explicitly excludes `try_smart_app_or_url_launch` when `live_direct=True`:
     ```python
     2082:         if not matched_live_desktop_command(clean):
     2083:             return False
     2084:         if not live_direct:
     2085:             return True
     2086:         from ..desktop_agent import try_instant_desktop_action
     2087:         from ..live_mode import detect_execution_mode
     2088: 
     2089:         return detect_execution_mode(clean) == "mouse" or try_instant_desktop_action(clean) is not None
     ```

4. **`TchikoAgentEngine._handle_prompt` (`tchiko/agent_engine.py:731-1160, 3495-3542`)**:
   - Line `756` calls `_try_handle_slash_commands`, which at `3495-3507` intercepts `/desktop `, `/use `, and `not has_pending_clar and (exec_mode == "mouse" or try_instant_desktop_action(prompt) is not None)` (`has_pending_clar = bool(self.memory.get("pending_task"))` at `3495`). It does **not** check `try_smart_app_or_url_launch`.
   - Line `769` (`if not live_direct:`) skips `ConversationAnalyzer` and Tiers 2/3/3B when `live_direct=True`.
   - Line `907` (`if self._is_live_mode_active() and detect_execution_mode(prompt) == "mouse":`) only catches `mouse` when `_is_live_mode_active()` is True.
   - Line `925` (`if HAS_ANTIGRAVITY_SDK and ...`) precedes line `1107`.
   - Line `1107` gates `try_smart_app_or_url_launch` behind `if not live_direct and detect_execution_mode(prompt) != "mouse":`.
   - Rationale recorded in `.agents/teamwork/explorer_m2/m2_plan.md:362`: M2 assumed `matched_live_desktop_command` would run *before* `process_prompt_async(..., live_direct=True)`.
   - Consequently, on RC Live Mode with a real `TchikoAgentEngine`, `"open calculator"` and `"navigate to github.com"` bypass `_try_handle_slash_commands` (`3497`), skip line `1107` because `live_direct=True`, and enter `_run_agy_cli_stream_json` (`1128-1143`).

### 1.2 Existing RC Test Expectations Around `matched_live_desktop_command`

1. **`tests/test_live_direct_action.py:943-970` (`test_rc_matched_desktop_skips_classify`)**:
   - Replaces `svc._handle_remote_prompt = _prompt`, sends `"open firefox"` (`try_smart_app_or_url_launch` hit), and asserts `self.assertEqual(classified, [])` and `self.assertEqual(prompts, ["open firefox"])`.
2. **`tests/test_noca_live.py:420-454` (`test_rc_matched_command_and_empty_talk_skip_noca`)**:
   - Replaces `service._handle_remote_prompt = _prompt`, sends `"open firefox"` with NOCA enabled, and asserts `mocked.call_count == 0` and `self.assertEqual(prompts, ["open firefox", "how are you"])`.
3. **`tests/test_remote_live_fast_path.py:406-453` (`test_confirmed_mouse_destructive_arms_then_resets_even_if_unconsumed_or_error`)**:
   - Spies `svc.engine.process_prompt_async`, sends `"click delete button"` (note: `"click delete button"` matches `_EXPLICIT_MOUSE_RE` `click\s+` at `tchiko/live_mode.py:37` → `matched_live_desktop_command == True`), confirms `"yes"`, and asserts:
     - `self.assertEqual(rec["agent_calls"], [{"prompt": "click delete button", "live_direct": True}])` (`429`)
     - `self.assertEqual(observed_flag_during_dispatch, [True])` (`430`)
   - Then replaces `svc.engine.process_prompt_async = _boom` (`437`), sends `"click delete button"` + `"yes"`, and asserts `with self.assertRaises(RuntimeError):` (`444-448`) and `self.assertFalse(da._confirmed_destructive)` / `self.assertFalse(svc._busy)` (`451-452`).
4. **`tests/e2e_live/` (`F12`, `F13`, `T3-*`, `T4-*`)**:
   - `test_tier1_features.py:1447-1713`, `test_tier2_boundaries.py:1139-1322`, `test_tier3_pairwise.py:221-246,281-308,473-500`, `test_tier4_scenarios.py:197-302` cover `live_voice_utterance` direct-execute, instant controls, `wav_b64`, brief opt-in, NOCA opt-in, `VerbalConfirmGate`, `live_screen_input` RBAC + `VirtualRedCursor`, `live_tts_interrupt`, and `antigravity.yaml` isolation. None currently exercise `"open calculator"` / `"navigate to github.com"` through `remote_live_harness`, and none forbid `process_prompt_async(..., live_direct=True)` from handling `try_smart_app_or_url_launch`.

### 1.3 RC `live_voice_stage: "idle"` Paths (`tchiko/remote/service.py` & `rc/js/app.js`)

1. **RC frontend (`rc/js/app.js:2774-2796`)**:
   - `_onLiveVoiceStage` (`2774-2782`) sets `is-thinking` when `stage === 'thinking' || stage === 'transcribing'`, and clears `is-thinking` only when `stage === 'empty' || stage === 'idle' || stage === 'busy'`. It does **not** filter by `msg.utterance_id`. `reply_complete` (`1203-1209`) does not clear `is-thinking` or update `_setLiveStatus`.
2. **All `stage: "thinking"` / `"transcribing"` exit paths in `tchiko/remote/service.py`**:
   - **`on_complete` empty `full_text` (`2230`)**: `if from_live_voice and full_text.strip():` skips emitting `live_voice_stage: "idle"` whenever `full_text` is `""` or whitespace.
   - **`_speak_summary` (`2245-2258`)**:
     - `ve.generate_done_summary(prompt, full_text)` (`2245`) is unguarded; if it raises, `_speak_summary` aborts silently without emitting `"idle"`.
     - If `summary` is non-empty punctuation/markdown where `prepare_speech_text(summary, max_chars=420)` or `split_speech_sentences(clean)` is empty (`1322-1332`), `_stream_rc_tts_async` returns early without sending `"speaking"`, `live_tts_done`, or `"idle"`.
   - **`_handle_remote_prompt` `except` (`2291-2295`)**:
     - Catches `Exception` (not `asyncio.CancelledError`), clears `_confirmed_destructive` / `_busy` / `_agent_status`, and re-raises without emitting `live_voice_stage: "idle"` after line `2146` already emitted `"thinking"`.
   - **`_process_live_voice_utterance` (`1401-1681`, launched via `asyncio.create_task` at `2002`)**:
     - Emits `"transcribing"` at `1401`, then has no `try/except` around `_transcribe_rc_wav_sync` (`1417`), `classify_voice_turn` (`1553`), or `stream_casual_reply` (`1562`). If any raises, the task dies silently stuck in `"transcribing"` or `"thinking"`.
     - In `offer_noca` (`1623-1658`), if `record_turn` / `_send_encrypted` raises inside `try:` before line `1646`, `except Exception: pass` (`1655`) returns without clearing `"transcribing"` to `"idle"`.
   - **`live_stop_control` (`1982-1992`)**: Increments `_live_tts_epoch` (so any in-flight `on_complete` suppresses `"idle"`), sends `live_tts_stop` and `live_state`, but does not emit `live_voice_stage: "idle"`.

---

## 2. Logic Chain

1. **Why deterministic app/URL launch fails on RC Live Mode**:
   - By Observation 1.1.3 and 1.1.4, RC dispatches `matched_live_desktop_command` utterances via `_handle_remote_prompt(..., live_direct=True)` into `TchikoAgentEngine._handle_prompt`. `_try_handle_slash_commands` (`3497-3507`) only catches `/desktop `, `/use `, `mouse`, and `try_instant_desktop_action`, while `try_smart_app_or_url_launch` at `1107` is disabled by `if not live_direct`. Therefore `"open calculator"` and `"navigate to github.com"` fall through to `_run_agy_cli_stream_json` (`1130`).
2. **Why bypassing `_handle_remote_prompt` or `process_prompt_async` in `service.py` is unsafe**:
   - By Observation 1.2.1 and 1.2.2, `tests/test_live_direct_action.py:960-970` and `tests/test_noca_live.py:420-454` explicitly mock `_handle_remote_prompt` and assert `"open firefox"` is passed to it.
   - By Observation 1.2.3, `tests/test_remote_live_fast_path.py:406-453` explicitly spies/mocks `engine.process_prompt_async` for `"click delete button"` (`matched_live_desktop_command == True`) and asserts `live_direct=True` and `RuntimeError` propagation.
   - Therefore, RC MUST continue routing `is_matched` through `_handle_remote_prompt` → `process_prompt_async(..., live_direct=eff_live_direct)`, and `TchikoAgentEngine` itself must execute `try_smart_app_or_url_launch` deterministically via `desktop_agent.run_goal` even when `live_direct=True`.
3. **Exact composition between `tchiko/remote/service.py` and `tchiko/agent_engine.py`**:
   - In `tchiko/agent_engine.py`:
     - Remove `not live_direct` from `try_smart_app_or_url_launch` and place that deterministic launcher check right after Tier 3C (`923`, before Tier 4 SDK at `925` and Tier 4B `agy` at `1128`), so BOTH `live_direct=True` and `live_direct=False` (and even SDK-installed environments) launch apps/URLs via `desktop_agent.run_goal` with `agy_calls == []`, while preserving `ConversationAnalyzer` before it when `live_direct=False`.
     - Also fix `has_pending_clar` at `3495` (`has_pending_clar = False if live_direct else bool(self.memory.get("pending_task"))`) so leftover non-live `pending_task` never suppresses `try_instant_desktop_action` or `mouse` mode under `live_direct=True`.
   - In `tchiko/remote/service.py`:
     - Update `_can_invoke_desktop_run_goal` (`2073-2090`) to remove the `if not live_direct:` split (`2084-2089`) and return `matched_live_desktop_command(clean)` after `/desktop ` / `/use `, matching `TchikoAgentEngine`'s actual `run_goal` reachability (so `confirmed_destructive` scoping stays 100% accurate and `"delete /tmp/foo.log"` still returns `False`).
     - In `_process_live_voice_utterance` (`1547-1555`), keep `if not is_matched:` skipping `classify_voice_turn` and `offer_noca`, and keep passing `live_direct=use_direct` to `_handle_remote_prompt` (note: even if `is_matched` is combined with `wants_brief`, e.g. `use_direct=False`, `TchikoAgentEngine` still executes `try_smart_app_or_url_launch` without `agy`).
4. **Why `live_voice_stage: "idle"` must be emitted across all completion/error/cancel exits**:
   - By Observation 1.3.1–1.3.2, every path after `"transcribing"` (`1401`) or `"thinking"` (`1558`, `2146`) that neither transitions to `"empty"`/`"busy"`/`"speaking"` nor is superseded by a newer `utterance_id` (`eff_epoch != self._live_tts_epoch`) leaves RC UI stuck in `is-thinking`. Checking `eff_epoch == self._live_tts_epoch and not client.ws.closed` prevents stale turns from clearing a newer turn's `"thinking"` indicator.

---

## 3. Caveats

- Read-only investigation: no source files, test files, or `antigravity.yaml` were modified.
- `tests/test_antigravity_fast_execution.py` and `tests/test_live_mode_speed.py` were inspected via `view_file` and `grep_search`, not executed here; none of their `WarmAgySession` tests pass prompts matching `try_smart_app_or_url_launch` (`open <app>`, `navigate to <url>`).
- Companion `[MEDIUM]` investigation of `tchiko/agent_engine.py:769, 3495-3506` (`pending_task`) and `1107` was dispatched separately to `explorer_m3_r10_2`; exact patches across `service.py` and `agent_engine.py` should be coordinated with its findings.

---

## 4. Conclusion

### 4.1 Proposed Clean Fix — `[HIGH]` RC Deterministic Desktop Parity (`tchiko/remote/service.py` + `tchiko/agent_engine.py`)

1. **`tchiko/remote/service.py:2073-2090`** — Align `_can_invoke_desktop_run_goal` with `TchikoAgentEngine`:
   ```python
   @staticmethod
   def _can_invoke_desktop_run_goal(prompt: str, *, live_direct: bool = False) -> bool:
       """True when TchikoAgentEngine.process_prompt_async can invoke desktop_agent.run_goal."""
       clean = (prompt or "").strip()
       if not clean:
           return False
       low = clean.lower()
       if low.startswith("/desktop ") or low.startswith("/use "):
           return True
       return matched_live_desktop_command(clean)
   ```
   Keep `_process_live_voice_utterance` (`1533-1681`) routing `is_matched` through `_handle_remote_prompt(..., live_direct=use_direct)` so `test_live_direct_action.py:960`, `test_noca_live.py:420`, and `test_remote_live_fast_path.py:406-453` stay intact.

2. **`tchiko/agent_engine.py:923, 1107, 3495`**:
   - Move `try_smart_app_or_url_launch` (`1107-1125`) up to Tier `3D` (immediately after line `923`, before `if HAS_ANTIGRAVITY_SDK:` at `925` and `_run_agy_cli_stream_json` at `1128`), removing `not live_direct` (`if detect_execution_mode(prompt) != "mouse": smart_launch = try_smart_app_or_url_launch(prompt)`).
   - At line `3495`: `has_pending_clar = False if live_direct else bool(self.memory.get("pending_task"))` (threading `live_direct` into `_try_handle_slash_commands`), so leftover non-live `pending_task` never blocks `try_instant_desktop_action` or `mouse` under `live_direct=True`.

### 4.2 Proposed Clean Fix — `[LOW]` Comprehensive `live_voice_stage: "idle"` Emission (`tchiko/remote/service.py`)

1. **In `_handle_remote_prompt` (`2091-2295`)**:
   - Compute `eff_epoch = self._live_tts_epoch if tts_epoch is None else tts_epoch` once before `try:` (`2144`).
   - Add helper `_emit_live_idle(detail: str = "Done")` that checks `from_live_voice and eff_epoch == self._live_tts_epoch and not client.ws.closed`, and sends `{"type": "live_voice_stage", "utterance_id": utterance_id, "stage": "idle", "detail": detail}` via `asyncio.run_coroutine_threadsafe(self._send_encrypted(client, msg), loop)` when `self._loop` is running (falling back to `self._schedule_send(msg)` when `self._loop` is `None` or not running, preserving `_make_service` unit test compatibility).
   - Replace `if from_live_voice and full_text.strip():` (`2230`) with `if from_live_voice:`:
     - If `not (full_text or "").strip()`: call `_emit_live_idle("Done")` directly (do not call `generate_done_summary`).
     - Else if `loop is not None and loop.is_running() and eff_epoch == self._live_tts_epoch`: run `_speak_summary()`, wrapping `ve.generate_done_summary` in `try/except Exception: summary = ""`, and checking `clean_s = prepare_speech_text(summary, max_chars=420)` + `split_speech_sentences(clean_s)` before calling `_stream_rc_tts_async`; otherwise fall into `elif eff_epoch == self._live_tts_epoch and not client.ws.closed:` and send `stage: "idle"`.
     - Else: call `_emit_live_idle("Done")`.
   - In `except BaseException as exc:` (`2291-2295`): clear `_confirmed_destructive`, reset `_busy = False` and `_agent_status = "idle"`, emit `live_voice_stage: "idle"` (via `self._schedule_send` if `CancelledError`, else best-effort `await self._send_encrypted(...)` wrapped in `try/except Exception: pass`) when `from_live_voice and eff_epoch == self._live_tts_epoch and not client.ws.closed`, then `raise`.
2. **In `_process_live_voice_utterance` (`1410-1681`)**:
   - Wrap lines `1410-1681` (after `"transcribing"` at `1401`) in `try ... except BaseException as exc:` so if `_transcribe_rc_wav_sync`, `classify_voice_turn`, or `stream_casual_reply` raises (outside `_handle_remote_prompt`), it best-effort emits `stage: "idle"` (when `not isinstance(exc, asyncio.CancelledError)`, `my_epoch == self._live_tts_epoch`, `not client.ws.closed`) and re-raises (preserving `test_remote_live_fast_path.py:444`).
   - In NOCA `outcome.handled` `except Exception:` (`1655`), also best-effort emit `stage: "idle"` when `my_epoch == self._live_tts_epoch and not client.ws.closed`.
3. **In `live_stop_control` (`1982-1992`)**:
   - Send `{"type": "live_voice_stage", "utterance_id": "", "stage": "idle", "detail": "Stopped"}` alongside `live_tts_stop` so stopping mid-turn immediately clears `is-thinking` in RC UI.

---

## 5. Verification Method

Run from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion` after applying the fix:
1. `.venv/bin/python -m py_compile tchiko/remote/service.py tchiko/agent_engine.py`
2. `.venv/bin/python -m pytest tests/test_remote_live_fast_path.py tests/test_live_direct_action.py tests/test_noca_live.py tests/test_antigravity_fast_execution.py -v --tb=short`
3. `.venv/bin/python -m pytest tests/e2e_live -k "f10 or f11 or f12 or f13 or f14" -v --tb=short`
4. Targeted RC parity + idle verification (real `RemoteControlService` over `RcTestClient` + real `TchikoAgentEngine` with `_run_agy_cli_stream_json` spied):
   - Send `live_voice_utterance` with `"open calculator"` and `"navigate to github.com"` → assert `agy_calls == []`, `desktop_agent.run_goal` invoked, and `live_voice_stage` transitions `transcribing` → `thinking` → `idle`.
   - Trigger `on_complete("")` (empty `full_text`), `generate_done_summary` exception / punctuation-only summary, and synchronous `process_prompt_async` error for `from_live_voice=True` → assert `live_voice_stage` `"idle"` is emitted for current `eff_epoch` and omitted when superseded (`eff_epoch != self._live_tts_epoch`).
5. `sha256sum antigravity.yaml` equals `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.
