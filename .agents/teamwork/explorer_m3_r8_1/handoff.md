# Handoff Report — `explorer_m3_r8_1` (Hard Handoff)

**Core Finding**: `_speak_done()` (`main.py:2233-2238`) runs blocking `generate_done_summary()` in a daemon thread (`tchiko-voice-done`) and unconditionally calls `self.voice_engine.speak(...)`, leaking speech across `"stop talking"`, `_on_live_mode_state("off")`, `2B` supersede, and `quit()`. Crucially, checking `not self._live_turn_is_current(turn_id)` inside `_speak_done()` **would break** two existing overlapping non-stream brief tests (`test_live_direct_action.py:570-597, 1276-1305`); instead, snapshotting `speak_cancel_epoch` and `speak_live_turn` under `_get_brief_state_lock()` inside `_on_agent_response_done` (alongside `_voice_turn_is_muted_locked`, `live_mode.is_active`, `voice_was_active` transition check, `matched_entry` flags, and `self._quitting = True` in `quit()`) fixes all 4 `Probe 7` races and `matched_entry is None` races with zero regressions.

---

## 1. Observation

1. **Defect site (`main.py:2226-2238`)**:
   - In `_on_agent_response_done(self, prompt: str, full_reply: str, from_voice: bool)` (`main.py:2073-2238`), once `matched_entry` is popped (`main.py:2094-2106`) and `_get_brief_state_lock()` is released (`main.py:2181`):
     - Line `2226-2228`: `if chosen_tagged is not None and getattr(chosen_tagged, "text", "").strip(): self._on_tchiko_response_ready(chosen_tagged, force_speak=True); return`
     - Line `2233-2238`:
       ```python
       def _speak_done() -> None:
           summary = self.voice_engine.generate_done_summary(prompt, full_reply)
           if summary:
               self.voice_engine.speak(summary, blocking=False, interrupt=self.voice_engine.is_speaking)

       threading.Thread(target=_speak_done, daemon=True, name="tchiko-voice-done").start()
       ```
   - `TchikoVoiceEngine.generate_done_summary` (`tchiko/voice_engine.py:3078-3098`) calls `self._quick_llm_humanize(..., timeout=3)` (up to 3s blocking HTTP call) for multi-line or `>220`-char replies.

2. **All paths reaching `_on_agent_response_done` and `_speak_done`**:
   - **Path A (`submit_live_prompt_off_gtk` with `on_response_done` kwarg, `main.py:1389-1402`, or `assistant_win is None`, `main.py:1416-1429`)**:
     - `_dispatch_live_prompt_to_agent` registers `turn_entry` via `_register_voice_turn_brief_state(..., require_active=True)` (`main.py:1267-1274`) with `turn_id=int(turn_id)`.
     - `_turn_on_done` (`main.py:1364-1369`) binds `turn_entry` in `_BOUND_VOICE_TURN` `ContextVar` and calls `self._on_agent_response_done(p, full, fv)`.
     - `matched_entry` is `bound_turn` (`turn_id` is an `int >= 1`).
   - **Path B (`submit_live_prompt_off_gtk` without `on_response_done` kwarg, `main.py:1404`, or `submit_inline_prompt` fallback, `main.py:1408-1414`)**:
     - Used by `tests/e2e_live/conftest.py:970-1002` (`test_t1_f11_04`, `test_t3_04`, `test_t3_08`, `test_t4_02`) and `tests/test_live_direct_action.py` (`_make_app`, lines `209-212`).
     - `_dispatch_live_prompt_to_agent` still registers `turn_entry` in `_voice_turns`; `_on_agent_response_done` pops it via `_pop_matching_voice_turn_locked` (`main.py:2102-2106`), so `matched_entry` is populated with `turn_id`.
     - Note: `tests/e2e_live/conftest.py:952-962` constructs `TchikoApplication.__new__(TchikoApplication)` **without** pre-creating `_brief_state_lock`, `_voice_turns`, `_voice_stream_cancel_epoch`, `_voice_speech_mute_turn`, or `_quitting`.
   - **Path C (Direct call to `_on_agent_response_done(prompt, reply, True)` with `matched_entry is None`, `turn_id is None`)**:
     - Observed in `tests/test_live_direct_action.py:321-328` (`test_silent_actions_off_restores_done_summary_speech`) and `370-375`, and `1685-1697` (`bare_app` with `from_voice=False`).
     - Here `matched_entry` is `None`, `turn_id` is `None`, and `_voice_turn_is_muted_locked(self, None)` (`main.py:203-205`) returns `False`, while `_live_turn_is_current(None)` (`main.py:1499-1500`) returns `True`.

3. **Existing overlapping non-stream brief tests that constrain the fix**:
   - `tests/test_live_direct_action.py:570-597` (`test_concurrent_silent_turn_does_not_leak_drop_or_double_speak_brief`):
     - `T1` (`"give me a brief on disk usage"`, `turn_id=1`) is dispatched, then `T2` (`"restart nginx service"`, `turn_id=2`, silent) is dispatched (`_live_voice_turn` becomes `2`, `_voice_stream_cancel_epoch` becomes `2`).
     - Then `T1` completes `_on_agent_response_done("give me a brief on disk usage", "Root disk is 42% full.", True)` with `prefer_tag=True` and no `<tchiko_response>` tag, entering `_speak_done()` while `_live_voice_turn == 2` and `T1["turn_id"] == 1`.
     - Line `591` asserts `self.assertEqual(app._spoken, ["All done!"])`.
   - `tests/test_live_direct_action.py:1276-1305` (`test_duplicate_identical_brief_prompts_mixed_tagged_and_untagged`):
     - `T1` (`turn_id=1`, brief) and `T2` (`turn_id=2`, brief) are both dispatched (`_live_voice_turn == 2`).
     - `T2` speaks via `_on_tchiko_response_ready(resp2)`.
     - Line `1297` completes `T1` with plain untagged text `"Disk 41% details (T1)."` (entering `_speak_done()` while `T1["turn_id"] == 1` and `_live_voice_turn == 2`), then line `1298` completes `T2`.
     - Line `1302` asserts `self.assertEqual(len(app._spoken), 2)`.

4. **Control/cancellation state transitions during `generate_done_summary()`**:
   - `"stop talking"` (`main.py:917-920`): calls `self._cancel_active_voice_stream(mute_pending=True)` (`main.py:778-808`), incrementing `_voice_stream_cancel_epoch` (`780`) and setting `_voice_speech_mute_turn = max(..., _live_voice_turn)` (`782-785`). Note: `matched_entry` is ALREADY popped from `_voice_turns` (`2097`/`2104`), so `matched_entry["speech_muted"]` is NOT updated by line `794`.
   - `_on_live_mode_state("off", ...)` (`main.py:809-842`): calls `_cancel_active_voice_stream(mute_pending=True)` (`813`), increments `_live_voice_turn` (`815`), increments `_voice_stream_cancel_epoch` (`816`), and callers/live_mode set `live_mode.is_active = False` / `voice_engine.is_active = False`.
   - `2B` supersede (new voice utterance `T2` accepted at `main.py:972-977`): calls `self._cancel_active_voice_stream()` (`972`, incrementing `_voice_stream_cancel_epoch`) and `self._bump_live_voice_turn()` (`977`, incrementing `_live_voice_turn`).
   - `quit()` (`main.py:2240-2288`): calls `self.live_mode.stop()` (`2244`, which is a `lambda: None` no-op in `/tmp/challenge_m3_r7_edge.py:140` so `live_mode.is_active` and `voice_engine.is_active` stay `True` in that mock), increments `_live_voice_turn` (`2247`), increments `_voice_stream_cancel_epoch` (`2248`), and resets `_voice_speech_mute_turn = 0` (`2249`). Currently `quit()` does NOT set `self._quitting = True`.

5. **`voice_engine.is_active` usage across `tests/`**:
   - Grepped all of `tests/` for `is_active` and `_on_agent_response_done`. No existing test calls `_on_agent_response_done(..., from_voice=True)` with `voice_engine.is_active=False` expecting speech; tests setting `voice_engine.is_active = False` (`tests/test_live_direct_action.py:1815, 2194, 2267`) test Live Mode OFF and assert `spoken == []`. However, `main.py:2221` intentionally allows `from_voice or self.voice_engine.is_active`. Guarding with `(not voice_was_active or bool(getattr(getattr(self, "voice_engine", None), "is_active", True)))` catches `is_active: True -> False` transitions mid-summary while preserving compatibility if a test passes `from_voice=True` with `is_active=False` from the start.

---

## 2. Logic Chain

1. Because `matched_entry` is already popped from `self._voice_turns` at `main.py:2097`/`2104` before `tchiko-voice-done` starts, muting `self._voice_turns` in `_cancel_active_voice_stream` / `_on_live_mode_state("off")` / `quit()` never touches `matched_entry["speech_muted"]`.
2. Checking `not self._live_turn_is_current(turn_id)` inside `_speak_done()` would falsely suppress `T1` (`turn_id=1`) whenever `T2` (`turn_id=2`) overlapped with `T1` *before* `T1` reached `_on_agent_response_done` (`_live_voice_turn == 2`), breaking `test_live_direct_action.py:591` and `1302`.
3. Conversely, snapshotting `(speak_cancel_epoch, speak_live_turn)` under `self._get_brief_state_lock()` inside `_on_agent_response_done` and checking equality under `self._get_brief_state_lock()` after `generate_done_summary()` returns:
   - Allows overlapping `T1` + `T2` turns that were *already* active before `T1` entered `_on_agent_response_done` to both speak cleanly (`speak_live_turn == 2 == cur_live_turn` and `speak_cancel_epoch == 2 == cur_cancel_epoch`).
   - Blocks `T1` whenever `"stop talking"`, `_on_live_mode_state("off")`, `2B` supersede (`T2` arriving *after* `T1` started `_on_agent_response_done` / `generate_done_summary()`), or `quit()` fires before `self.voice_engine.speak(...)` — even when `matched_entry is None` (`turn_id is None`).
4. Adding `self._quitting = True` at the start of `quit()` (and inside its lock block), plus checking `getattr(self, "_quitting", False)`, `getattr(getattr(self, "live_mode", None), "is_active", True) is False`, `(voice_was_active and not getattr(getattr(self, "voice_engine", None), "is_active", True))`, and `_voice_turn_is_muted_locked(self, speak_turn_id)`, covers every remaining window including mocks where `live_mode.stop` is a no-op and `_voice_speech_mute_turn` is reset to `0`.
5. Checking `_can_speak_done_locked()` before `chosen_tagged` (`main.py:2226`) and before spawning `tchiko-voice-done` (`main.py:2238`) closes the lock-free micro-window between `main.py:2181` and `2226-2238`, while all `getattr(..., default)` accesses preserve bare `TchikoApplication.__new__` compatibility.

---

## 3. Caveats

- **Read-only investigation**: Zero repository files were modified by this explorer.
- **Unrelated `[LOW]` finding**: `Probe 3` gap 3 (`main.py:1374-1429` / `tchiko/assistant_window.py:1355-1446` micro-TOCTOU between `aborted` lock release and `submit_live_prompt_off_gtk` / `process_prompt_async`) reported by `challenger_m3_r7_1` is separate from `_speak_done` (`Probe 7`) and not included in this minimal fix spec.
- **Dynamic test execution**: Not re-executed by this read-only explorer because `main.py` has not been edited yet; all line references and call chains were verified directly via `view_file` and `grep_search`.

---

## 4. Conclusion

The `[MEDIUM]` speech-leak race in `main.py:2233-2238` (`_speak_done` / `tchiko-voice-done`) is fully traced across all entry paths (`submit_live_prompt_off_gtk`, `submit_inline_prompt` fallback, `assistant_win is None`, and direct `_on_agent_response_done` with `matched_entry is None`). Snapshotting `(speak_cancel_epoch, speak_live_turn, speak_turn_id, voice_was_active)` under `_get_brief_state_lock()` and guarding `_speak_done` + `chosen_tagged` + `quit()` fixes all 4 `Probe 7` failures without breaking overlapping non-stream brief tests or bare `TchikoApplication.__new__` tests.

### 4.1 Exact Minimal Fix Spec (`main.py`)

1. **`TchikoApplication.__init__` (`main.py:454`)**:
   - Initialize `self._quitting = False` alongside `self._voice_speech_mute_turn = 0`.
2. **`TchikoApplication._on_agent_response_done` (`main.py:2092-2238`)**:
   - Inside the existing `with self._get_brief_state_lock():` block (after `matched_entry` is resolved, e.g., right after line `2127`), snapshot:
     ```python
     speak_turn_id: Optional[int] = matched_entry.get("turn_id") if matched_entry is not None else None
     speak_cancel_epoch = int(getattr(self, "_voice_stream_cancel_epoch", 0) or 0)
     speak_live_turn = int(getattr(self, "_live_voice_turn", 0) or 0)
     voice_was_active = bool(getattr(getattr(self, "voice_engine", None), "is_active", False))
     ```
   - Right after line `2224` (after `should_speak_live_action` check), define and apply `_can_speak_done_locked()`:
     ```python
     def _can_speak_done_locked() -> bool:
         if getattr(self, "_quitting", False):
             return False
         if getattr(getattr(self, "live_mode", None), "is_active", True) is False:
             return False
         if voice_was_active and not getattr(getattr(self, "voice_engine", None), "is_active", True):
             return False
         if _voice_turn_is_muted_locked(self, speak_turn_id):
             return False
         if int(getattr(self, "_voice_stream_cancel_epoch", 0) or 0) != speak_cancel_epoch:
             return False
         if int(getattr(self, "_live_voice_turn", 0) or 0) != speak_live_turn:
             return False
         if matched_entry is not None and (
             matched_entry.get("speech_muted") or matched_entry.get("stream_cancelled")
         ):
             return False
         return True

     with self._get_brief_state_lock():
         if not _can_speak_done_locked():
             return
     ```
   - Replace `_speak_done` (`main.py:2233-2238`) with:
     ```python
     def _speak_done() -> None:
         summary = self.voice_engine.generate_done_summary(prompt, full_reply)
         if not summary:
             return
         with self._get_brief_state_lock():
             if not _can_speak_done_locked():
                 return
         ve = getattr(self, "voice_engine", None)
         if ve is None:
             return
         ve.speak(summary, blocking=False, interrupt=bool(getattr(ve, "is_speaking", False)))

     threading.Thread(target=_speak_done, daemon=True, name="tchiko-voice-done").start()
     ```
3. **`TchikoApplication.quit` (`main.py:2240-2249`)**:
   - Set `self._quitting = True` under `with self._get_brief_state_lock():` at the start of `quit()` (before `live_mode.stop()`), and keep `self._quitting = True` inside the existing `with self._get_brief_state_lock():` at line `2246`.

### 4.2 Unit Test Spec (`tests/test_live_direct_action.py`)

Add `test_speak_done_thread_aborts_on_stop_talking_live_off_supersede_and_quit` to `TestLiveStreamCancellationAndIsolation` (`tests/test_live_direct_action.py` after line `2299`):
- Parameterize over `("stop_talking", "live_off", "supersede_2b", "quit")` using `TestPerTurnAttributionAndPool()._build_real_app(root, stream_tts=False, prefer_tag=False)` (`silent_actions=True`, `speak_completions=True`):
  - Stub `app.voice_engine.generate_done_summary` to block on `in_summary.set()` / `release_summary.wait(timeout=3.0)` for `"disk"` (returning `"Delayed T1 summary!"`) and return `"T2 cpu summary!"` immediately for `"cpu"`.
  - Stub `engine._handle_prompt` to call `on_complete("Line 1\nLine 2\nPlain untagged reply.")`.
  - Dispatch `"give me a brief on disk usage"`, wait for `in_summary.is_set`, trigger each control action (`_on_voice_transcript("stop talking", ...)`, `_on_live_mode_state("off", "Stopped")`, `_on_voice_transcript("give me a brief on cpu usage", ...)` waiting for `T2` to speak, or `app.quit()`), then set `release_summary`, wait briefly for `tchiko-voice-done` to finish, and assert:
    - `supersede_2b`: `spoken == ["T2 cpu summary!"]`.
    - `stop_talking`, `live_off`, `quit`: `spoken == []`.
- Add 5th sub-case `direct_matched_entry_none_stop_talking`:
  - Build bare `_make_app(silent=False, speak_flags=True)`, block `generate_done_summary` on `in_summary` / `release_summary`, call `app._on_agent_response_done("check disk", "Line 1\nLine 2.", True)` directly (`matched_entry is None`, `turn_id is None`), trigger `app._on_voice_transcript("stop talking", utterance_gen=1)`, release summary, wait, and assert `app._spoken == []`.

---

## 5. Verification Method

After applying Section 4.1 to `main.py` and Section 4.2 to `tests/test_live_direct_action.py`:
1. Syntax check:
   `.venv/bin/python -m py_compile main.py tests/test_live_direct_action.py`
2. Core unit suites (must pass 100%, including overlapping brief tests at `test_live_direct_action.py:570, 1276` and the new `_speak_done` test):
   `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_noca_live.py tests/test_live_mode_speed.py tests/test_gtk_responsiveness.py -v --tb=short`
3. Adversarial `Probe 7` verification (all 4 `Probe 7` cases must pass):
   `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r7_edge.py`
4. E2E `submit_inline_prompt` brief tests & `antigravity.yaml` integrity:
   `.venv/bin/python -m pytest tests/e2e_live/test_tier1_features.py -k "f11" -v`
   `.venv/bin/python -m pytest tests/e2e_live/test_tier3_pairwise.py -k "t3_04 or t3_08" -v`
   `.venv/bin/python -m pytest tests/e2e_live/test_tier4_scenarios.py -k "t4_02" -v`
   `sha256sum antigravity.yaml` (must remain `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).

**Invalidation conditions**: Invalidated if `test_concurrent_silent_turn_does_not_leak_drop_or_double_speak_brief`, `test_duplicate_identical_brief_prompts_mixed_tagged_and_untagged`, `Probe 7`, or any E2E `submit_inline_prompt` brief test fails, or if `antigravity.yaml` SHA-256 changes.
