# Handoff Report — `challenger_m3_r6_1` (Hard Handoff)

**Verdict: `REQUEST_CHANGES`**

## 1. Observation

### 1.1 Existing `/tmp/` Probes, Unit Suites & `antigravity.yaml` SHA-256 (Verbatim Results)

1. **All 7 prior `/tmp/` verification probes**:
   ```
   for s in /tmp/challenge_m3_r5_concurrency.py /tmp/review_m3_r6_1_adversarial.py /tmp/review_m3_r4_real_engine_flip.py /tmp/challenge_m3_r3_real_engine.py /tmp/review_m3_r5_adversarial.py /tmp/challenge_m3_r5_pool_and_guardrails.py /tmp/challenge_m3_rc_r3.py; do echo "=== RUN $s ==="; TCHIKO_LIVE_NOCA=0 .venv/bin/python "$s" || exit 1; done
   ```
   Exit code: `0`. Verbatim summaries:
   - `ALL M3 R5 CONCURRENCY PROBES PASSED` (including `2A`, `2B`, `6B` from R5)
   - `ALL M3 R6 REVIEWER ADVERSARIAL PROBES PASSED`
   - `Real-engine T2-first result: done_prompts=['restart nginx service', 'give me a brief on disk usage'], spoken=['Disk is 42% full.']`
   - `Real-engine overlap result: done_prompts=['give me a brief on disk usage', 'restart nginx service'], spoken=['Disk is 42% full.']`
   - `ALL R5 ADVERSARIAL PROBES PASSED`
   - `ALL M3 R5 POOL, GUARDRAIL PARITY & VIRTUAL CURSOR PROBES PASSED!`
   - `ALL R3 DEEP E2EE & CONCURRENCY PROBES PASSED!`

2. **6 requested unit suites**:
   ```
   .venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_antigravity_fast_execution.py tests/test_conversation.py tests/test_gtk_responsiveness.py tests/test_remote_live_fast_path.py tests/test_security_and_enhancements.py -v --tb=short
   ```
   Exit code: `0`. Output: `127 passed, 8 subtests passed in 6.08s`.

3. **`antigravity.yaml` SHA-256**:
   ```
   sha256sum antigravity.yaml
   ```
   Output: `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml` (unmodified; zero repo files modified by this challenger).

---

### 1.2 New Adversarial Edge Probe (`/tmp/challenge_m3_r6_edge.py`)

Command: `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r6_edge.py` (Exit code: `1`; `1A–1C`, `2A–2B`, `3B`, `4A–4B`, `5A–5C` all PASSED; 2 distinct pre-registration concurrency races reproduced in `1D`/`1D-bis` and `3A`/`3A-bis`):

| Probe | Scenario | Verbatim Result | Status |
|---|---|---|---|
| `1A` | `2A` (`"stop talking"`) post-registration across all 4 `(stream_tts, prefer_tag)` combinations | `1A (4 matrix combos for 2A) checked` (zero speech, streams cancelled, `_voice_turns=[]`) | **PASS** |
| `1B` | `2A` & `2B` racing directly inside `voice_engine.start_stream_session()` lock gap (`_voice_stream_cancel_epoch`) | `1B (start_stream_session lock gap races) checked` (stale `S1` cancelled, zero `LATE_T1` leak into `S2`, zero speech) | **PASS** |
| `1C` | `2B` (supersede `T1` by `T2`) across all 4 `(stream_tts, prefer_tag)` combinations | `1C (4 matrix combos for 2B) checked` | **PASS** |
| `1D` / `1D-bis` | Pre-registration `"stop talking"` (`ctrl == "mute_speech"`) while `T1` is in-flight between `_bump_live_voice_turn()` (`main.py:953`) and `_register_voice_turn_brief_state()` (`main.py:1208`) — both `direct_execute=False` (`classify_voice_turn`) and `direct_execute=True` (`"give me a brief..."` in `tchiko-voice-router`) | `1D (pre-registration 'stop talking' during classify_voice_turn): spoken=[('Spoke after stop talking!', False)]`; `1D-bis (pre-registration 'stop talking' brief, direct_execute=True): spoken=[('Brief spoke after stop talking!', False)]` | **FAIL [MEDIUM]** |
| `2A` | `6B` typed GUI chat + `RemoteControlService._handle_remote_prompt` emitting `<tchiko_response>` concurrently with active desktop voice brief (`silent_actions=True` and `silent_actions=False, speak_completions=True`) | `2A (6B GUI + RC concurrent with voice brief, silent_actions=True/False) checked` (only `Voice Disk 42%.` spoken) | **PASS** |
| `2B` | Typed GUI chat + `RemoteControlService._handle_remote_prompt` emitting tokens + `<tchiko_response>` + `on_complete` concurrently with active `intent == "talk"` streaming | `2B (GUI + RC concurrent with intent=='talk') checked` (talk stream uninterrupted & unpolluted) | **PASS** |
| `3A` / `3A-bis` | Pre-registration `_on_live_mode_state("off", "Stopped")` while `T1` is in-flight in `tchiko-voice-router` before `_register_voice_turn_brief_state()` — both `direct_execute=False` (`"check disk usage"`) and `direct_execute=True` (`"give me a brief on disk usage"`) | `3A (pre-registration Live Mode 'off' race): spoken=[], streams=1, busy=[False, True]`; `3A-bis (pre-registration brief Live Mode 'off' race): spoken=[('Brief spoke after Live Mode OFF!', False)]` | **FAIL [MEDIUM]** |
| `3B` | `TchikoApplication.__new__` bare-instance safety on `_on_live_mode_state("off")`, `_cancel_active_voice_stream(mute_pending=True)`, `_on_agent_response_token`, `_on_agent_response_done` | `3B (TchikoApplication.__new__ safety) checked` | **PASS** |
| `4A` / `4B` | `submit_live_prompt_off_gtk` raising mid-dispatch (`_dispatch_live_prompt_to_agent` rollback) and `assistant_win.destroy()` mid-submit (inside `inspect.signature`) | `4A & 4B (submit_live_prompt_off_gtk error & mid-submit destroy) checked` (`_active_tasks={}`, `_task_done_callbacks={}`, `_aborted_live_tids=set()`, `_voice_turns=[]`) | **PASS** |
| `5A` / `5B` / `5C` | `TchikoAgentEngine` single `on_complete` guard when `on_complete` raises (`5A`) or `_handle_prompt` raises after `on_complete` (`5B`), plus blank/whitespace transcript rejection (`5C`) | `5A, 5B & 5C checked` | **PASS** |

---

### 1.3 Exact Source Locations of Reproduced Defects

1. **`[MEDIUM]` `_on_live_mode_state("off" | "" | "stopped")` does not invalidate already-accepted pre-registration voice turns (`3A`, `3A-bis`)**:
   - **`main.py:786-818`** (`_on_live_mode_state`): when `state in ("off", "", "stopped")`, it cancels `_active_voice_stream`, clears `_voice_turns` (which is still `[]` while `tchiko-voice-router` or `_StandbyDispatchPool` is pre-registration), and calls `ve.set_agent_busy(False)`, **without bumping `_live_voice_turn`**.
   - **`main.py:953, 1150, 1167, 1208, 1219, 1244`**: `_route_voice_transcript` bumps `turn_id = self._bump_live_voice_turn()` and immediately releases `_voice_transcript_guard()` upon spawning `tchiko-voice-router` / submitting to `_direct_dispatch_pool`. When that thread later enters `_dispatch_live_prompt_to_agent`, `_live_turn_is_current(turn_id)` (`main.py:1167`) is still `True` and `live_mode.is_active` is never checked. As a result, `T1` registers a new `turn_entry` in `_voice_turns`, calls `set_agent_busy(True)` after `"off"` set `False`, opens a new `VoiceStreamSession` (`streams=1`), runs `TchikoAgentEngine`, and speaks brief replies out loud after Live Mode was turned OFF (`spoken=[('Brief spoke after Live Mode OFF!', False)]`, because `_on_tchiko_response_ready` at `main.py:1803` and `_on_agent_response_done` at `main.py:2097` allow speaking when `brief_active`/`from_voice` is `True`).

2. **`[MEDIUM]` `"stop talking"` (`ctrl == "mute_speech"`) does not mute already-accepted pre-registration voice turns (`1D`, `1D-bis`)**:
   - **`main.py:893-896`** and **`main.py:760-780`** (`_cancel_active_voice_stream(mute_pending=True)`): sets `item["speech_muted"] = True` only on entries *already inside* `_voice_turns` at that instant, without recording a mute-turn watermark.
   - **`main.py:1208, 1678-1695`** (`_register_voice_turn_brief_state`): when an in-flight turn (`turn_id` bumped at `main.py:953` before `"stop talking"` arrived) reaches `_register_voice_turn_brief_state`, it is created with `speech_muted=False, stream_cancelled=False`, and `stream_cancel_epoch` (`main.py:1239`) is read *after* `_cancel_active_voice_stream` already bumped it. Consequently, `T1` speaks out loud after the user said `"stop talking"` (`1D`, `1D-bis`).

---

## 2. Logic Chain

1. All M3 Iteration 6 fixes for post-registration `2A`/`2B` (`_voice_stream_cancel_epoch`, `stream_cancelled`, `speech_muted`), `6B` (`from_voice=False` & `RemoteControlService` `on_tchiko_response=lambda _r: None` isolation across brief & `talk` streams), `submit_live_prompt_off_gtk` error/destroy cleanup, `TchikoAgentEngine` single `on_complete` guard, blank transcript rejection, and `__new__` bare-instance safety are verified solid (`1A–1C`, `2A–2B`, `3B`, `4A–4B`, `5A–5C`, all 7 prior `/tmp/` probes, and `127` unit tests pass).
2. However, because `_route_voice_transcript` bumps `_live_voice_turn` at `main.py:953` and dispatches asynchronously (`_direct_dispatch_pool` or `tchiko-voice-router`) before `_register_voice_turn_brief_state` (`main.py:1208`), there is an unprotected pre-registration window where `_voice_turns` does not yet contain the turn:
   - `_on_live_mode_state("off")` clears `_voice_turns` without bumping `_live_voice_turn` (and `_dispatch_live_prompt_to_agent` does not check `live_mode.is_active`), allowing the delayed turn to execute, flip `set_agent_busy(True)`, open a `VoiceStreamSession`, and speak after Live Mode is OFF (`3A`, `3A-bis`).
   - `_cancel_active_voice_stream(mute_pending=True)` on `"stop talking"` mutes only existing `_voice_turns` entries without recording a mute watermark (`turn_id <= _voice_speech_mute_turn`), allowing the delayed turn to register unmuted and speak after `"stop talking"` (`1D`, `1D-bis`).

---

## 3. Caveats

- **No repository files were modified** by this challenger; only `/tmp/challenge_m3_r6_edge.py` was created. `antigravity.yaml` SHA-256 remained `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.
- Full `tests/e2e_live/` was not re-run by this challenger (already verified in `worker_m3_r6_desktop/handoff.md`).
- **Suggested minimal mitigations (strictly in `main.py`)**:
  1. **For `3A`/`3A-bis` (`_on_live_mode_state("off")`)**: Inside `_on_live_mode_state` (`main.py:791-812`) under `self._get_brief_state_lock()`, bump `self._live_voice_turn = int(getattr(self, "_live_voice_turn", 0)) + 1` and reset `self._voice_speech_mute_turn = 0` (also reset in `quit()`), and check `if getattr(getattr(self, "live_mode", None), "is_active", True) is False: return` right before registering/dispatching in `_dispatch_live_prompt_to_agent` (and inside `_route_and_execute` before `intent == "talk"` stream/speak).
  2. **For `1D`/`1D-bis` (`"stop talking"`)**: Inside `_cancel_active_voice_stream(mute_pending=True)` (`main.py:761-780`) under `self._get_brief_state_lock()`, set `self._voice_speech_mute_turn = max(int(getattr(self, "_voice_speech_mute_turn", 0)), int(getattr(self, "_live_voice_turn", 0)))`; in `_register_voice_turn_brief_state` (`main.py:1678-1695`) under `self._get_brief_state_lock()`, set `muted = int(turn_id) <= int(getattr(self, "_voice_speech_mute_turn", 0))` for `entry["speech_muted"] = muted` and `entry["stream_cancelled"] = muted` (and in `intent == "talk"`, check `int(turn_id) <= int(getattr(self, "_voice_speech_mute_turn", 0))` under lock before starting `stream` or calling `voice_engine.speak`).

---

## 4. Conclusion

**Verdict: `REQUEST_CHANGES`**

Post-registration stream cancellation/supersede (`1A–1C`, `2A`/`2B` in `challenge_m3_r5_concurrency.py`), `6B` GUI + RC isolation (`2A–2B`), `submit_live_prompt_off_gtk` error/destroy cleanup (`4A–4B`), `TchikoAgentEngine` single `on_complete` guard (`5A–5B`), blank transcript rejection (`5C`), `__new__` safety (`3B`), all 7 existing `/tmp/` scripts, and all 127 unit tests pass. However, `/tmp/challenge_m3_r6_edge.py` empirically reproduced two medium pre-registration concurrency races (`1D`/`1D-bis` `"stop talking"` and `3A`/`3A-bis` `_on_live_mode_state("off")`) in `main.py` that leak speech/busy-state/stream sessions when triggered before `_register_voice_turn_brief_state`.

---

## 5. Verification Method

Run sequentially from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. Reproduce the 2 M3 R6 pre-registration race failures (expected: `1D`, `1D-bis`, `3A`, `3A-bis` fail before fix; `0` failures after fix):
   `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r6_edge.py`
2. Re-run all 7 prior `/tmp/` probes, 6 unit suites, and `antigravity.yaml` SHA-256:
   `for s in /tmp/challenge_m3_r5_concurrency.py /tmp/review_m3_r6_1_adversarial.py /tmp/review_m3_r4_real_engine_flip.py /tmp/challenge_m3_r3_real_engine.py /tmp/review_m3_r5_adversarial.py /tmp/challenge_m3_r5_pool_and_guardrails.py /tmp/challenge_m3_rc_r3.py; do TCHIKO_LIVE_NOCA=0 .venv/bin/python "$s" || exit 1; done`
   `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_antigravity_fast_execution.py tests/test_conversation.py tests/test_gtk_responsiveness.py tests/test_remote_live_fast_path.py tests/test_security_and_enhancements.py -v --tb=short`
   `sha256sum antigravity.yaml` (must equal `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).

**Invalidation conditions**: Invalidated if `antigravity.yaml` SHA-256 changes or if any passing scenario in `/tmp/challenge_m3_r5_concurrency.py`, `/tmp/challenge_m3_r6_edge.py`, or the 6 unit suites regresses.
