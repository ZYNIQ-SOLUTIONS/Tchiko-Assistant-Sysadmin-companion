# Handoff Report — `reviewer_m3_r7_1` (Hard Handoff)

**Verdict: `APPROVE`**

## 1. Observation

### 1.1 Inspected Changes (`main.py`, `tests/test_live_direct_action.py`)

1. **`_voice_speech_mute_turn` watermark & `turn_id=0` safety (`main.py:203-211, 454, 781-785, 1502-1505, 1814-1816`)**:
   - Initialized `self._voice_speech_mute_turn = 0` in `TchikoApplication.__init__` (`main.py:454`) and always read via `int(getattr(..., "_voice_speech_mute_turn", 0) or 0)`.
   - `_cancel_active_voice_stream(mute_pending=True)` (`main.py:781-785`) raises `_voice_speech_mute_turn = max(current_mute_turn, current_live_turn)` monotonically under `_get_brief_state_lock()`.
   - `_voice_turn_is_muted_locked(app, turn_id)` (`main.py:203-205`) and `_is_voice_turn_muted(self, turn_id)` (`main.py:1502-1505`) enforce `turn_id is not None and mute_turn > 0 and int(turn_id) <= mute_turn`, so `turn_id=0` and `turn_id=None` are never falsely muted when `_voice_speech_mute_turn == 0`.
   - Module-level helpers `_voice_turn_is_muted_locked`, `_voice_turn_is_muted`, and `_talk_is_stopped` (`main.py:203-217`) avoid breaking partial `SimpleNamespace` stubs (e.g. `/tmp/challenge_m3_r5_pool_and_guardrails.py:250-283`).

2. **`_on_live_mode_state("off" | "" | "stopped")` & `off -> on` persistence (`main.py:809-846`, `tchiko/live_mode.py:438, 498-499`)**:
   - Calls `self._cancel_active_voice_stream(mute_pending=True)` (`main.py:813`), then under `_get_brief_state_lock()` (`main.py:814-836`) bumps `_live_voice_turn`, bumps `_voice_stream_cancel_epoch`, marks/clears `_voice_turns`, clears suppressed/retired refs, clears `_active_voice_stream`, and cancels `_ack_cancel_event`, **without** resetting `_voice_speech_mute_turn` to `0`.
   - In `LiveModeController.stop()` (`tchiko/live_mode.py:438, 498-499`), `self._active = False` and `self.voice_engine.stop_live()` run before `_emit_unified_state()` calls `_on_live_mode_state("off", ...)`.

3. **Registration & `_dispatch_live_prompt_to_agent` TOCTOU guards + rollback (`main.py:1205-1492, 1786-1841`)**:
   - `_register_voice_turn_brief_state(..., require_active=True)` (`main.py:1792, 1808-1816`) atomically returns `None` under `_get_brief_state_lock()` if `not self._live_turn_is_current(turn_id)` or `live_mode.is_active is False`, and initializes `speech_muted` and `stream_cancelled` from `_voice_turn_is_muted_locked(self, turn_id)`.
   - `_dispatch_live_prompt_to_agent` checks active state at entry (`1220`), post-early-start (`1247-1261`), via `require_active=True` (`1267-1274`), before `set_agent_busy(True)` (`1281-1287`), around `start_stream_session()` (`1301-1359`), and right before dispatch (`1374-1380`), while preserving `2B` supersede semantics (checking `turn_entry.get("completed")` / `live_mode.is_active is False`, not `stream_cancelled`).
   - On any abort/exception/destroy before `dispatched = True`, `finally:` (`1433-1463`) calls `_rollback_voice_turn_brief_state(turn_entry)`, cancels `turn_stream` / `_active_voice_stream`, sets `ack_cancel`, and calls `set_agent_busy(False)` when `not has_remaining`.

4. **`intent == "talk"`, NOCA, matched desktop / early-start, `quit()` (`main.py:1045-1140, 1175-1196, 1591-1731, 2240-2287`)**:
   - `intent == "talk"` (`1045-1140`) checks `_live_turn_is_current(turn_id)`, `_talk_is_stopped(self)` (`live_mode.is_active is False and not voice_engine.is_active`), `_voice_turn_is_muted_locked(self, turn_id)`, and `talk_cancel_epoch` at entry, post-`start_stream_session()`, in `_on_talk_tok`, in `was_cancelled`, and in `post_finish_cancelled`. Preserves `tests/test_noca_live.py:228, 252-271` (`live_mode.is_active=False`, `voice_engine.is_active=True`).
   - `_maybe_noca_then_route` (`1176, 1184-1193`) gates bubble/record on `_live_turn_is_current(turn_id)` and `speak` on `self.voice_engine.is_active and self._live_turn_is_current(turn_id) and not _voice_turn_is_muted(self, turn_id)` (preserving `tests/test_noca_live.py:273-312`).
   - `_finish_covered_early_start` (`1595-1635`) and `_run_matched_live_desktop` (`1647-1731`) check `live_mode.is_active is False` and gate `speak` on `not _voice_turn_is_muted(self, turn_id) and self._live_turn_is_current(turn_id) and live_mode.is_active is not False`.
   - `quit()` (`2246-2287`) bumps `_live_voice_turn`, bumps `_voice_stream_cancel_epoch`, resets `_voice_speech_mute_turn = 0`, marks/clears `_voice_turns`, cancels `_active_voice_stream` outside the lock, shuts down `_direct_dispatch_pool`, and calls `engine.shutdown()`.

5. **Regression Tests (`tests/test_live_direct_action.py:1920-2299`)**:
   - `test_pre_registration_stop_talking_mutes_in_flight_classify_and_brief_turns` covers `1D`, `1D-bis` across both `(False, True)` and `(True, False)`, follow-up `T2` unmuted, `intent == "talk"` muted + follow-up talk unmuted, and `_is_voice_turn_muted(0) is False` / `_is_voice_turn_muted(None) is False`.
   - `test_pre_registration_live_mode_off_aborts_in_flight_classify_and_brief_turns` covers `3A`, `3A-bis`, `"off"` -> `"on"` restart `T2`, monotonic `_voice_speech_mute_turn` persistence across `"off"` -> `"on"`, and `quit()` reset.

### 1.2 Independent Verification Outputs (Verbatim)

1. **`TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r6_edge.py`** (exit `0`):
   ```
   === PROBE 1: 2A & 2B across all (stream_tts, prefer_tag) combos + start_stream_session() lock gap ===
     1A (4 matrix combos for 2A) checked
     1B (start_stream_session lock gap races) checked
     1C (4 matrix combos for 2B) checked
     1D (pre-registration 'stop talking' during classify_voice_turn): spoken=[]
     1D-bis (pre-registration 'stop talking' brief, direct_execute=True): spoken=[]

   === PROBE 2: 6B Typed GUI + RC RemoteControlService concurrent with voice brief & intent=='talk' ===
     2A (6B GUI + RC concurrent with voice brief, silent_actions=True/False) checked
     2B (GUI + RC concurrent with intent=='talk') checked

   === PROBE 3: _on_live_mode_state('off') cleanup, pre-registration race, and __new__ safety ===
     3A (pre-registration Live Mode 'off' race): spoken=[], streams=0, busy=[False]
     3A-bis (pre-registration brief Live Mode 'off' race): spoken=[]
     3B (TchikoApplication.__new__ safety) checked

   === PROBE 4: submit_live_prompt_off_gtk mid-dispatch error & destroy() race cleanup ===
     4A & 4B (submit_live_prompt_off_gtk error & mid-submit destroy) checked

   === PROBE 5: TchikoAgentEngine single on_complete guard + blank transcript rejection ===
     5A, 5B & 5C checked

   === SUMMARY ===
   ALL M3 R6 EDGE PROBES PASSED
   ```

2. **All 7 prior `/tmp/` scripts sequentially** (exit `0`):
   - `/tmp/challenge_m3_r5_concurrency.py`: `ALL M3 R5 CONCURRENCY PROBES PASSED` (`Scenario 8 completed=8/8, spoken=[], leftover_turns=0`)
   - `/tmp/review_m3_r6_1_adversarial.py`: `ALL M3 R6 REVIEWER ADVERSARIAL PROBES PASSED`
   - `/tmp/review_m3_r4_real_engine_flip.py`: `Real-engine T2-first result: done_prompts=['restart nginx service', 'give me a brief on disk usage'], spoken=['Disk is 42% full.']`
   - `/tmp/challenge_m3_r3_real_engine.py`: `Real-engine overlap result: done_prompts=['give me a brief on disk usage', 'restart nginx service'], spoken=['Disk is 42% full.']`
   - `/tmp/review_m3_r5_adversarial.py`: `ALL R5 ADVERSARIAL PROBES PASSED`
   - `/tmp/challenge_m3_r5_pool_and_guardrails.py`: `ALL M3 R5 POOL, GUARDRAIL PARITY & VIRTUAL CURSOR PROBES PASSED!`
   - `/tmp/challenge_m3_rc_r3.py`: `ALL R3 DEEP E2EE & CONCURRENCY PROBES PASSED!`

3. **10 Unit Suites** (exit `0`):
   ```
   .venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_noca_live.py tests/test_live_mode_speed.py tests/test_live_mode_enhancements.py tests/test_live_mode.py tests/test_gtk_responsiveness.py tests/test_antigravity_fast_execution.py tests/test_conversation.py tests/test_remote_live_fast_path.py tests/test_security_and_enhancements.py -v --tb=short
   =================== 225 passed, 8 subtests passed in 13.72s ====================
   ```

4. **`py_compile` & `antigravity.yaml` SHA-256** (exit `0`):
   - `.venv/bin/python -m py_compile main.py tests/test_live_direct_action.py` -> exit `0`
   - `sha256sum antigravity.yaml` -> `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml`

---

## 2. Logic Chain

1. **Lock ordering (`_get_brief_state_lock()`)**: Auditing all 31 `with self._get_brief_state_lock():` sites in `main.py` confirms strict leaf-lock discipline — `_voice_turn_is_muted` (`209`) and `_is_voice_turn_muted` (`1503`) are only invoked outside the lock (`1187`, `1606`, `1698`), `_voice_turn_is_muted_locked` (`203`) and `_live_turn_is_current` (`1499`) acquire no locks, `_cancel_active_voice_stream` (`813`) precedes the lock block (`814`) in `_on_live_mode_state`, and all `stream.cancel()`, `stream.finish()`, `set_agent_busy()`, and engine/pool calls happen outside `_get_brief_state_lock()`.
2. **Pre-registration `1D`/`1D-bis` & `3A`/`3A-bis` closure**: Raising `_voice_speech_mute_turn` monotonically in `_cancel_active_voice_stream(mute_pending=True)` and enforcing `mute_turn > 0 and int(turn_id) <= mute_turn` inside `_register_voice_turn_brief_state`, `intent == "talk"`, NOCA, and matched-desktop/early-start closes `1D`/`1D-bis` without false-muting `turn_id=0` or subsequent `T2` (`turn_id > mute_turn`), and persists safely across `"off"` -> `"on"` toggles. Bumping `_live_voice_turn` in `_on_live_mode_state("off" | "" | "stopped")` plus `require_active=True` and pre-dispatch TOCTOU checks closes `3A`/`3A-bis` with clean rollback while preserving `2B` supersede execution and `tests/test_noca_live.py` stubs.
3. **Adversarial & Integrity Audit**: No hardcoded test results, facade logic, weakened tests, or `TchikoApplication.__new__` / `SimpleNamespace` regressions were found. Independently running `/tmp/challenge_m3_r6_edge.py`, all 7 prior `/tmp/` verification scripts, all 10 unit suites (`225 passed, 8 subtests`), `py_compile`, and `antigravity.yaml` SHA-256 confirmed every claim.

---

## 3. Caveats

- **Non-blocking Minor Observation (`main.py:813-836`)**: In `_on_live_mode_state("off" | "" | "stopped")`, if a caller ever invoked `_on_live_mode_state("off", ...)` directly *before* setting `live_mode.is_active = False` while another thread started a stream in the gap between line `803` and line `814`, line `830` clears `_active_voice_stream = None` without cancelling that stream (unlike `quit()` at `2263-2275`). In production `LiveModeController.stop()` (`tchiko/live_mode.py:438`) always sets `_active = False` first, so this gap is unreachable in normal execution and does not warrant blocking approval.
- `tests/test_live_monitor.py` was not run (explicitly excluded by dispatch rule), and `tests/e2e_live` was not re-run by this reviewer (already verified by `worker_m3_r7_desktop`).
- No repository files were modified during this review.

---

## 4. Conclusion

**Verdict: `APPROVE`**

M3 Iteration 7 cleanly resolves both M3 R6 pre-registration concurrency races (`1D`/`1D-bis` `"stop talking"` and `3A`/`3A-bis` `_on_live_mode_state("off")`), maintains strict `_get_brief_state_lock()` leaf discipline, `TchikoApplication.__new__` / `SimpleNamespace` safety, `turn_id=0` safety, `off -> on` monotonicity, `test_noca_live.py` compatibility, and clean rollback on abort, and passes all 8 `/tmp/` verification probes, 225 unit tests (+8 subtests), `py_compile`, and `antigravity.yaml` SHA-256 verification.

---

## 5. Verification Method

Run sequentially from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r6_edge.py`
2. `for s in /tmp/challenge_m3_r5_concurrency.py /tmp/review_m3_r6_1_adversarial.py /tmp/review_m3_r4_real_engine_flip.py /tmp/challenge_m3_r3_real_engine.py /tmp/review_m3_r5_adversarial.py /tmp/challenge_m3_r5_pool_and_guardrails.py /tmp/challenge_m3_rc_r3.py; do TCHIKO_LIVE_NOCA=0 .venv/bin/python "$s" || exit 1; done`
3. `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_noca_live.py tests/test_live_mode_speed.py tests/test_live_mode_enhancements.py tests/test_live_mode.py tests/test_gtk_responsiveness.py tests/test_antigravity_fast_execution.py tests/test_conversation.py tests/test_remote_live_fast_path.py tests/test_security_and_enhancements.py -v --tb=short`
4. `.venv/bin/python -m py_compile main.py tests/test_live_direct_action.py && sha256sum antigravity.yaml`

**Invalidation conditions**: Invalidated if any probe/test above fails or `antigravity.yaml` SHA-256 differs from `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.
