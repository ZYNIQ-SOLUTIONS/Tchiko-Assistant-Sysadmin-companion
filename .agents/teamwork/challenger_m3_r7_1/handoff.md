# Handoff Report — `challenger_m3_r7_1` (Hard Handoff)

**Verdict: `REQUEST_CHANGES`**

## 1. Observation

### 1.1 Regression Verification (All Existing Probes & Core Unit Suites Passed)

1. **`/tmp/challenge_m3_r6_edge.py`** (`TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r6_edge.py`, exit `0`):
   - `1A (4 matrix combos for 2A) checked`
   - `1B (start_stream_session lock gap races) checked`
   - `1C (4 matrix combos for 2B) checked`
   - `1D (pre-registration 'stop talking' during classify_voice_turn): spoken=[]`
   - `1D-bis (pre-registration 'stop talking' brief, direct_execute=True): spoken=[]`
   - `2A (6B GUI + RC concurrent with voice brief, silent_actions=True/False) checked`
   - `2B (GUI + RC concurrent with intent=='talk') checked`
   - `3A (pre-registration Live Mode 'off' race): spoken=[], streams=0, busy=[False]`
   - `3A-bis (pre-registration brief Live Mode 'off' race): spoken=[]`
   - `3B (TchikoApplication.__new__ safety) checked`
   - `4A & 4B (submit_live_prompt_off_gtk error & mid-submit destroy) checked`
   - `5A, 5B & 5C checked`
   - `ALL M3 R6 EDGE PROBES PASSED`

2. **All 7 prior `/tmp/` verification probes** (exit `0`):
   - `/tmp/challenge_m3_r5_concurrency.py`: `ALL M3 R5 CONCURRENCY PROBES PASSED`
   - `/tmp/review_m3_r6_1_adversarial.py`: `ALL M3 R6 REVIEWER ADVERSARIAL PROBES PASSED`
   - `/tmp/review_m3_r4_real_engine_flip.py`: `Real-engine T2-first result: done_prompts=['restart nginx service', 'give me a brief on disk usage'], spoken=['Disk is 42% full.']`
   - `/tmp/challenge_m3_r3_real_engine.py`: `Real-engine overlap result: done_prompts=['give me a brief on disk usage', 'restart nginx service'], spoken=['Disk is 42% full.']`
   - `/tmp/review_m3_r5_adversarial.py`: `ALL R5 ADVERSARIAL PROBES PASSED`
   - `/tmp/challenge_m3_r5_pool_and_guardrails.py`: `ALL M3 R5 POOL, GUARDRAIL PARITY & VIRTUAL CURSOR PROBES PASSED!`
   - `/tmp/challenge_m3_rc_r3.py`: `ALL R3 DEEP E2EE & CONCURRENCY PROBES PASSED!`

3. **4 Core Unit Suites** (`.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_noca_live.py tests/test_live_mode_speed.py tests/test_gtk_responsiveness.py -v --tb=short`, exit `0`):
   - `119 passed, 8 subtests passed in 10.01s`

4. **`antigravity.yaml` SHA-256** (`sha256sum antigravity.yaml`):
   - `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml` (unmodified; zero repository files modified by this challenger).

---

### 1.2 New M3 Iter 7 Adversarial Corner-Case Probe (`/tmp/challenge_m3_r7_edge.py`)

Command: `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r7_edge.py` (Exit code: `1`):

| Probe | Scenario | Verbatim Output / Result | Status |
|---|---|---|---|
| `Probe 1` | `T1 (turn_id=1)` pre-registration (`direct_false_classify`, `direct_true_router`, `talk_intent`) → `"stop talking"` → `_on_live_mode_state("off")` → `"on"` → `T1` unblocks + `T2` starts | `Probe 1 checked` (`T1` remained muted/aborted, `T2` spoke cleanly, `_voice_turns=[]`) | **PASS** |
| `Probe 2` | `intent == "talk"` pre-registration `"stop talking"` (both `in_classify` and `after_classify_before_lock`) + `T2` `intent == "talk"` across `stream_tts=(False, True)` | `Probe 2 checked` (`T1` muted/dropped, `T2` spoke cleanly) | **PASS** |
| `Probe 3` (gaps 1 & 2) | `T1` blocked `between_reg_and_busy` (`main.py:1267-1288`) and `between_busy_and_aborted_check` (`main.py:1288-1374`) when `_on_live_mode_state("off")` fires | `between_reg_and_busy: handled=[], turns=[], busy=[False, False], streams=0, spoken=[]`; `between_busy_and_aborted_check: handled=[], turns=[], busy=[True, False, False], streams=0, spoken=[]` | **PASS** |
| `Probe 3` (gap 3) | `T1` blocked `between_aborted_check_and_submit` (`main.py:1378-1392`) when `_on_live_mode_state("off")` fires | `between_aborted_check_and_submit: handled=['give me a brief on disk usage'], turns=[], busy=[True, False, False], streams=1, spoken=[]` → `FAIL: Probe 3 (between_aborted_check_and_submit) [BUG]: engine._handle_prompt executed AFTER _on_live_mode_state('off')!` | **FAIL [LOW]** |
| `Probe 4` | `T1` blocked right at `_register_voice_turn_brief_state(..., require_active=True)` boundary when `T2` supersedes (`2B`) | `Probe 4 checked` (`T1` dropped cleanly, zero resurrection, `T2` spoke) | **PASS** |
| `Probe 5` | `quit()` with in-flight `tchiko-voice-router` (`talk`) and `_direct_dispatch_pool` (`_dispatch_live_prompt_to_agent`), after `"stop talking"` | `Probe 5 checked` (zero crash, zero speech, `_voice_speech_mute_turn=0`, `_direct_dispatch_pool._closed=True`, `_voice_turns=[]`) | **PASS** |
| `Probe 6` | Real `TchikoAgentEngine._handle_prompt` + `WarmAgySession` + fallback one-shot `agy` + `ConversationAnalyzer` overlapping brief + direct + typed GUI chat (`2A`, `2B`, `6B`, `3A`) | `Probe 6 checked` (all real-engine overlap, `2A`, `2B`, `6B`, and `3A` checks passed) | **PASS** |
| `Probe 7` | `tchiko-voice-done` (`_speak_done`) daemon thread (`main.py:2233-2238`) while `voice_engine.generate_done_summary` is in-flight and `"stop talking"`, `_on_live_mode_state("off")`, `2B` supersede (`T2`), or `quit()` fires | `Probe 7 (stop_talking): spoken=[('Delayed T1 summary!', False)]`; `Probe 7 (live_off): spoken=[('Delayed T1 summary!', False)]`; `Probe 7 (supersede_2b): spoken=[('T2 cpu summary!', False), ('Delayed T1 summary!', False)]`; `Probe 7 (quit): spoken=[('Delayed T1 summary!', False)]` | **FAIL [MEDIUM]** |

---

### 1.3 Exact Source Locations of Reproduced Defects

1. **`[MEDIUM]` `tchiko-voice-done` (`_speak_done`) speaks unconditionally after blocking `generate_done_summary()` (`main.py:2233-2238`)**:
   - In `_on_agent_response_done` (`main.py:2233-2238`), when `already_spoken` is `False` and `chosen_tagged` is `None` (e.g. `prefer_tchiko_response_tag=False` or an untagged multi-line / `>220`-char reply), a background thread `tchiko-voice-done` runs:
     ```python
     def _speak_done() -> None:
         summary = self.voice_engine.generate_done_summary(prompt, full_reply)
         if summary:
             self.voice_engine.speak(summary, blocking=False, interrupt=self.voice_engine.is_speaking)
     ```
   - In production (`tchiko/voice_engine.py:3086-3095`), `generate_done_summary()` invokes `self._quick_llm_humanize(..., timeout=3)` (a multi-hundred-millisecond to 3-second blocking HTTP call).
   - `_speak_done()` neither captures `turn_id` / `matched_entry` / `_voice_stream_cancel_epoch` nor checks `_voice_turn_is_muted`, `_live_turn_is_current`, `live_mode.is_active`, or shutdown state before calling `self.voice_engine.speak(...)`.
   - Empirically reproduced in `/tmp/challenge_m3_r7_edge.py` (`Probe 7`): `"stop talking"`, `_on_live_mode_state("off")`, `2B` supersede (stale `T1` speaking after `T2` already spoke), and `quit()` all allow `T1` to speak out loud after cancellation/shutdown.

2. **`[LOW]` Micro-TOCTOU between `aborted` lock release (`main.py:1374-1380`) and `submit_live_prompt_off_gtk` / `engine.process_prompt_async` (`main.py:1385-1429`)**:
   - `_dispatch_live_prompt_to_agent` checks `turn_entry.get("completed") or live_mode.is_active is False` under `_get_brief_state_lock()` (`main.py:1374-1380`) and releases the lock before calling `off_gtk_submit(...)` (`main.py:1392`) / `self.engine.process_prompt_async(...)` (`main.py:1419`), and `submit_live_prompt_off_gtk` (`tchiko/assistant_window.py:1355-1446`) has no abort check before `self.engine.process_prompt_async(...)`.
   - Empirically reproduced in `/tmp/challenge_m3_r7_edge.py` (`Probe 3`, `between_aborted_check_and_submit`): when `_on_live_mode_state("off")` fires after line `1380` and before `submit_live_prompt_off_gtk` dispatches, `engine._handle_prompt` still executes (`handled=['give me a brief on disk usage']`) after Live Mode is OFF (though speech remains muted, `_voice_turns == []`, and `busy` ends `False`).

---

## 2. Logic Chain

1. All M3 Iter 7 pre-registration fixes (`_voice_speech_mute_turn` watermark persistence across `"off"` → `"on"`, `_on_live_mode_state("off")` bumping `_live_voice_turn`, `require_active=True` in `_register_voice_turn_brief_state`, `intent == "talk"` mute checks, pre-`set_agent_busy` / post-`set_agent_busy` `aborted` checks, pre-reg `2B` supersede rejection, and `quit()` invalidation/pool shutdown) passed all targeted tests in `/tmp/challenge_m3_r6_edge.py`, the 7 prior `/tmp/` scripts, 119 unit tests, and `Probe 1, 2, 3 (gaps 1-2), 4, 5, 6` of `/tmp/challenge_m3_r7_edge.py`.
2. However, `_on_agent_response_done` (`main.py:2233-2238`) spawns an unguarded daemon thread (`tchiko-voice-done`) around a blocking up-to-3s `generate_done_summary` call without re-validating turn currency, mute watermark, or Live Mode active state before calling `self.voice_engine.speak(...)`, causing verified post-mute, post-off, post-supersede, and post-quit speech leaks (`Probe 7`).
3. Additionally, releasing `_get_brief_state_lock()` at `main.py:1378` before `submit_live_prompt_off_gtk` / `process_prompt_async` leaves a narrow TOCTOU window (`Probe 3` gap 3) where an order still executes on `TchikoAgentEngine` after `_on_live_mode_state("off")`.

---

## 3. Caveats

- **No repository files were modified** by this challenger; only `/tmp/challenge_m3_r7_edge.py` was created. `antigravity.yaml` SHA-256 remained `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.
- `tests/test_live_monitor.py` was excluded per dispatch rules; full `tests/e2e_live/` was not re-run by this challenger (already verified in `worker_m3_r7_desktop/handoff.md`).
- **Suggested minimal mitigations**:
  1. For **`Probe 7` (`main.py:2233-2238`)**: Capture `turn_id = matched_entry.get("turn_id") if matched_entry is not None else None` and `cancel_epoch = int(getattr(self, "_voice_stream_cancel_epoch", 0))` in `_on_agent_response_done`. Inside `_speak_done()`, after `generate_done_summary(...)` returns `summary`, check under `with self._get_brief_state_lock():` that:
     - `not _voice_turn_is_muted_locked(self, turn_id)`
     - `self._live_turn_is_current(turn_id)`
     - `(turn_id is not None or int(getattr(self, "_voice_stream_cancel_epoch", 0)) == cancel_epoch)`
     - `getattr(getattr(self, "live_mode", None), "is_active", True) is not False`
     - `(matched_entry is None or not (matched_entry.get("speech_muted") or matched_entry.get("stream_cancelled")))`
     before calling `self.voice_engine.speak(...)`.
  2. For **`Probe 3` gap 3 (`main.py:1374-1429`, optional if `assistant_window.py` is touched or via pre-submit guard)**: Re-check `aborted` under `_get_brief_state_lock()` right before calling `self.engine.process_prompt_async(...)` in the `else:` branch, and optionally pass an `abort_check` predicate (or check `live_mode.is_active is False`) inside `submit_live_prompt_off_gtk` right before `self.engine.process_prompt_async(...)`.

---

## 4. Conclusion

**Verdict: `REQUEST_CHANGES`**

All M3 Iter 7 pre-registration `1D`/`1D-bis` and `3A`/`3A-bis` fixes, `intent == "talk"` mute checks, restart `off -> on` monotonicity, pre-reg `2B` supersede, `quit()` pool/router shutdown, real-engine overlap, `/tmp/challenge_m3_r6_edge.py`, all 7 prior `/tmp/` scripts, and 119 core unit tests pass. However, `/tmp/challenge_m3_r7_edge.py` empirically reproduced a `[MEDIUM]` speech-leak race in `main.py:2233-2238` (`_speak_done` / `tchiko-voice-done` speaking after `"stop talking"`, `_on_live_mode_state("off")`, `2B` supersede, and `quit()`) plus a `[LOW]` pre-submit TOCTOU in `main.py:1374-1429`.

---

## 5. Verification Method

Run sequentially from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. Reproduce the M3 Iter 7 failures (expected: `Probe 7` all 4 cases and `Probe 3` gap 3 fail before fix; `ALL M3 R7 EDGE PROBES PASSED` after fix):
   `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r7_edge.py`
2. Re-run `/tmp/challenge_m3_r6_edge.py`, all 7 prior `/tmp/` probes, core unit suites, and `antigravity.yaml` SHA-256:
   `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r6_edge.py`
   `for s in /tmp/challenge_m3_r5_concurrency.py /tmp/review_m3_r6_1_adversarial.py /tmp/review_m3_r4_real_engine_flip.py /tmp/challenge_m3_r3_real_engine.py /tmp/review_m3_r5_adversarial.py /tmp/challenge_m3_r5_pool_and_guardrails.py /tmp/challenge_m3_rc_r3.py; do TCHIKO_LIVE_NOCA=0 .venv/bin/python "$s" || exit 1; done`
   `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_noca_live.py tests/test_live_mode_speed.py tests/test_gtk_responsiveness.py -v --tb=short`
   `sha256sum antigravity.yaml` (must equal `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).

**Invalidation conditions**: Invalidated if `antigravity.yaml` SHA-256 changes or if any passing probe/test above regresses.
