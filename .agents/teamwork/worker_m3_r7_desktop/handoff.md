# Handoff Report — `worker_m3_r7_desktop` (Hard Handoff)

## 1. Observation

### 1.1 Files Modified (Strictly Within Exclusive Write Ownership)
1. **`main.py`**:
   - **Lines 203-218**: Added module-level helpers `_voice_turn_is_muted_locked(app, turn_id)`, `_voice_turn_is_muted(app, turn_id)`, and `_talk_is_stopped(app)` (so partial `SimpleNamespace` stubs that bind only a subset of `TchikoApplication` methods, such as `/tmp/challenge_m3_r5_pool_and_guardrails.py:250-283`, do not raise `AttributeError`).
   - **Line 454 (`TchikoApplication.__init__`)**: Initialized `self._voice_speech_mute_turn = 0` alongside `_voice_stream_cancel_epoch = 0` (always read via `getattr(..., 0)` for `TchikoApplication.__new__` safety).
   - **Lines 778-785 (`_cancel_active_voice_stream`)**: Under `with self._get_brief_state_lock():` when `mute_pending=True`, set `self._voice_speech_mute_turn = max(int(getattr(self, "_voice_speech_mute_turn", 0) or 0), int(getattr(self, "_live_voice_turn", 0) or 0))`.
   - **Lines 809-810 (`_on_live_mode_state`)**: In the `off | "" | stopped` branch under `with self._get_brief_state_lock():` (after `_cancel_active_voice_stream(mute_pending=True)`), bumped `self._live_voice_turn = int(getattr(self, "_live_voice_turn", 0) or 0) + 1`, intentionally **not** resetting `_voice_speech_mute_turn` to `0`.
   - **Lines 1045-1135 (`_route_and_execute`, `intent == "talk"`)**: Under `self._get_brief_state_lock()`, enforced `not self._live_turn_is_current(turn_id) or _talk_is_stopped(self) or _voice_turn_is_muted_locked(self, turn_id)` at entry, post-`start_stream_session()` (cancelling any created `stale_talk_stream` and returning even when `stream is None` via `aborted_talk`), inside `_on_talk_tok`, in `was_cancelled` (clearing `_active_voice_stream` and cancelling `stream`), and in `post_finish_cancelled` (skipping `speak`, `show_speech_bubble`, and `record_turn`). Preserves `tests/test_noca_live.py:228, 252-271` where `live_mode.is_active=False` with `voice_engine.is_active=True`.
   - **Lines 1179-1187 (`_maybe_noca_then_route`)**: Gated NOCA `voice_engine.speak(spoken, blocking=False)` on `self._live_turn_is_current(turn_id) and not _voice_turn_is_muted(self, turn_id)` (preserving `test_noca_live.py:273-312` where `live_mode.is_active=False`).
   - **Lines 1203-1370 (`_dispatch_live_prompt_to_agent`)**:
     - Guarded entry (`1203`) and post-early-start (`1229-1239`) with `not self._live_turn_is_current(turn_id) or getattr(getattr(self, "live_mode", None), "is_active", True) is False`; changed `getattr(self.live_mode, "upgrade", None)` to `getattr(getattr(self, "live_mode", None), "upgrade", None)`.
     - Passed `require_active=True` to `_register_voice_turn_brief_state(...)` and returned cleanly if `turn_entry is None`.
     - Re-checked under `_get_brief_state_lock()` right before `set_agent_busy(True)` (`1264-1271`), inside `1280-1315` (`can_start_stream` and post-`start_stream_session`), and right before `_pre_dispatch_event.set()` / dispatch (`1357-1366`) so `turn_entry.get("completed")` or `live_mode.is_active is False` aborts cleanly via `finally:` rollback (while `2B` supersede only cancels stream/speech without dropping an already-registered turn's execution).
   - **Lines 1502-1505 (`_is_voice_turn_muted`)**: Added helper returning `turn_id is not None and mute_turn > 0 and int(turn_id) <= mute_turn` under `self._get_brief_state_lock()` (strictly `mute_turn > 0` so `turn_id=0` is never falsely muted).
   - **Lines 1587-1718 (`_finish_covered_early_start`, `_run_matched_live_desktop`)**: Enforced `getattr(getattr(self, "live_mode", None), "is_active", True) is False` at entry/before `run_goal`, and gated `voice_engine.speak(...)` on `not _voice_turn_is_muted(self, turn_id) and self._live_turn_is_current(turn_id) and getattr(getattr(self, "live_mode", None), "is_active", True) is not False`.
   - **Lines 1796-1816 (`_register_voice_turn_brief_state`)**: Added `require_active: bool = False` returning `Optional[dict[str, Any]]`; under `self._get_brief_state_lock()`, returns `None` if `require_active and (not self._live_turn_is_current(turn_id) or getattr(getattr(self, "live_mode", None), "is_active", True) is False)`, and initializes `speech_muted` and `stream_cancelled` from `_voice_turn_is_muted_locked(self, turn_id)`.
   - **Lines 2226-2276 (`quit`)**: Invalidates active turns/streams/ack under `_get_brief_state_lock()` (bumping `_live_voice_turn`, bumping `_voice_stream_cancel_epoch`, resetting `_voice_speech_mute_turn = 0`, marking/clearing `_voice_turns`, clearing suppressed/retired refs, setting `_ack_cancel_event`), cancels any active stream outside the lock, and shuts down `_direct_dispatch_pool` before `engine.shutdown()`.

2. **`tests/test_live_direct_action.py`**:
   - **Lines 1920-2299**: Added two regression tests inside `TestConcurrentSpeechAndLifecycle`:
     - `test_pre_registration_stop_talking_mutes_in_flight_classify_and_brief_turns`: locks down `1D` (`direct_execute=False`), `1D-bis` (`direct_execute=True` across both `(stream_tts=False, prefer_tag=True)` and `(stream_tts=True, prefer_tag=False)`), follow-up `T2` unmuted, `intent == "talk"` muted + follow-up talk unmuted, and `_is_voice_turn_muted(0) is False`.
     - `test_pre_registration_live_mode_off_aborts_in_flight_classify_and_brief_turns`: locks down `3A` (`direct_execute=False`), `3A-bis` (`direct_execute=True`), restart `"off"` -> `"on"` `T2` speaking normally, monotonic `_voice_speech_mute_turn` persistence across `"off"` -> `"on"`, and `quit()` reset of `_voice_speech_mute_turn = 0`.

### 1.2 Untouched Files Verification
- `git status --short main.py tests/test_live_direct_action.py tchiko/remote/service.py tchiko/voice_engine.py tchiko/assistant_window.py antigravity.yaml`: only `main.py` and `tests/test_live_direct_action.py` were modified by this worker (`service.py`, `voice_engine.py`, `assistant_window.py` are pre-existing baseline uncommitted files; `antigravity.yaml` is clean).
- `sha256sum antigravity.yaml`: `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml` (exact match).

### 1.3 Verbatim Verification Outputs
1. **Edge concurrency probe (`TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r6_edge.py`)**:
   Exit `0`:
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

2. **All 7 prior `/tmp/` scripts sequentially**:
   Exit `0`:
   - `/tmp/challenge_m3_r5_concurrency.py`: `ALL M3 R5 CONCURRENCY PROBES PASSED` (Scenarios 1–8 including `Scenario 8 completed=8/8, spoken=[], leftover_turns=0`)
   - `/tmp/review_m3_r6_1_adversarial.py`: `ALL M3 R6 REVIEWER ADVERSARIAL PROBES PASSED`
   - `/tmp/review_m3_r4_real_engine_flip.py`: `Real-engine T2-first result: done_prompts=['restart nginx service', 'give me a brief on disk usage'], spoken=['Disk is 42% full.']`
   - `/tmp/challenge_m3_r3_real_engine.py`: `Real-engine overlap result: done_prompts=['give me a brief on disk usage', 'restart nginx service'], spoken=['Disk is 42% full.']`
   - `/tmp/review_m3_r5_adversarial.py`: `ALL R5 ADVERSARIAL PROBES PASSED`
   - `/tmp/challenge_m3_r5_pool_and_guardrails.py`: `ALL M3 R5 POOL, GUARDRAIL PARITY & VIRTUAL CURSOR PROBES PASSED!`
   - `/tmp/challenge_m3_rc_r3.py`: `ALL R3 DEEP E2EE & CONCURRENCY PROBES PASSED!`

3. **10 Unit Suites**:
   `225 passed, 8 subtests passed in 14.93s` (exit `0`).

4. **F01-F15 E2E Tests**:
   `.venv/bin/python -m pytest tests/e2e_live -k "not f16 and not t3_19 and not t4_10" -v --tb=short`:
   `208 passed, 14 deselected, 2 warnings in 38.00s` (exit `0`).

5. **3x Desktop E2E Stress Loop**:
   `.venv/bin/python -m pytest tests/e2e_live -k "f10 or f11 or f13 or f14" -q --tb=short` x3:
   - Loop 1: `48 passed, 174 deselected, 2 warnings in 7.60s`
   - Loop 2: `48 passed, 174 deselected, 2 warnings in 8.05s`
   - Loop 3: `48 passed, 174 deselected, 2 warnings in 7.76s`

6. **Compile & Hygiene**:
   - `.venv/bin/python -m py_compile main.py tests/test_live_direct_action.py`: exit `0`.
   - `sha256sum antigravity.yaml`: `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml`.

---

## 2. Logic Chain

1. From **Observation 1.1**, `_voice_speech_mute_turn` is raised monotonically (`max(current_mute_turn, _live_voice_turn)`) under `_get_brief_state_lock()` whenever `_cancel_active_voice_stream(mute_pending=True)` runs, and is **not** reset on `_on_live_mode_state("off")`. Because `_register_voice_turn_brief_state`, `intent == "talk"`, NOCA, and matched-desktop/early-start all check `mute_turn > 0 and int(turn_id) <= mute_turn` under `_get_brief_state_lock()`, any turn `T1` accepted prior to `"stop talking"` is muted even if it has not yet registered (`1D`/`1D-bis`), while `T2` (`turn_id > mute_turn`) speaks normally and `turn_id=0` is never falsely muted.
2. From **Observation 1.1**, bumping `_live_voice_turn` in `_on_live_mode_state("off" | "" | "stopped")` under `_get_brief_state_lock()`, enforcing `require_active=True` (`_live_turn_is_current(turn_id)` and `live_mode.is_active is not False`) atomically inside `_register_voice_turn_brief_state` under lock, and re-checking `turn_entry.get("completed")` / `live_mode.is_active is False` before `set_agent_busy(True)` and before dispatch closes the `3A`/`3A-bis` TOCTOU windows while preserving `2B` supersede semantics (stream cancelled, execution preserved once registered) and `tests/test_noca_live.py` stubs (`_talk_is_stopped` + NOCA check).
3. Using module-level helpers (`_voice_turn_is_muted_locked`, `_voice_turn_is_muted`, `_talk_is_stopped`) avoids binding-list breakage on `SimpleNamespace` partial-method stubs (`challenge_m3_r5_pool_and_guardrails.py`), and hardening `quit()` prevents post-shutdown dispatch or epoch `0` collisions.
4. All 8 `/tmp/` edge/concurrency probes, 225 unit tests (+8 subtests), 208 F01-F15 E2E tests, and 3x48 Desktop E2E stress runs passed sequentially with `antigravity.yaml` untouched (**Observation 1.2–1.3**).

---

## 3. Caveats

- `ruff` is not installed in `.venv` (`no ruff`); syntax verification was performed via `.venv/bin/python -m py_compile main.py tests/test_live_direct_action.py`.
- `tests/e2e_live` excluded `f16`, `t3_19`, and `t4_10` as specified by the dispatch verification command (M4/benchmark scope).

---

## 4. Conclusion

The `1D`/`1D-bis` (`_voice_speech_mute_turn` watermark) and `3A`/`3A-bis` (`_on_live_mode_state("off"|" "|"stopped")` turn invalidation + TOCTOU closure) pre-registration concurrency races, adjacent speech/shutdown paths (`intent == "talk"`, NOCA, matched desktop/early-start, `quit()`), and unit regression tests in `tests/test_live_direct_action.py` are implemented and verified cleanly across all probes, unit suites, and E2E suites.

---

## 5. Verification Method

Run sequentially from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r6_edge.py`
2. `for s in /tmp/challenge_m3_r5_concurrency.py /tmp/review_m3_r6_1_adversarial.py /tmp/review_m3_r4_real_engine_flip.py /tmp/challenge_m3_r3_real_engine.py /tmp/review_m3_r5_adversarial.py /tmp/challenge_m3_r5_pool_and_guardrails.py /tmp/challenge_m3_rc_r3.py; do TCHIKO_LIVE_NOCA=0 .venv/bin/python "$s" || exit 1; done`
3. `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_noca_live.py tests/test_live_mode_speed.py tests/test_live_mode_enhancements.py tests/test_live_mode.py tests/test_gtk_responsiveness.py tests/test_antigravity_fast_execution.py tests/test_conversation.py tests/test_remote_live_fast_path.py tests/test_security_and_enhancements.py -v --tb=short`
4. `.venv/bin/python -m pytest tests/e2e_live -k "not f16 and not t3_19 and not t4_10" -v --tb=short`
5. `for i in 1 2 3; do .venv/bin/python -m pytest tests/e2e_live -k "f10 or f11 or f13 or f14" -q --tb=short || exit 1; done`
6. `.venv/bin/python -m py_compile main.py tests/test_live_direct_action.py && sha256sum antigravity.yaml`

**Invalidation conditions**: Invalidated if any probe/test above fails or if `antigravity.yaml` SHA-256 differs from `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.
