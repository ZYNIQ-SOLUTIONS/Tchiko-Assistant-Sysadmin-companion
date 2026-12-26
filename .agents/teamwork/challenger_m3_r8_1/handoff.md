# Handoff Report — `challenger_m3_r8_1` (Hard Handoff)

**Verdict: `REQUEST_CHANGES`**

## 1. Observation

### 1.1 Prior Probes & Pytest Suites (All Passed)

1. **`/tmp/challenge_m3_r7_edge.py`** (`TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r7_edge.py`, Exit `0`):
   ```
   === PROBE 3: T1 blocked between register->set_agent_busy and set_agent_busy->submit_live_prompt_off_gtk ===
     between_reg_and_busy: handled=[], turns=[], busy=[False, False], streams=0, spoken=[]
     between_busy_and_aborted_check: handled=[], turns=[], busy=[True, False, False], streams=0, spoken=[]
     between_aborted_check_and_submit: handled=[], turns=[], busy=[True, False, False], streams=1, spoken=[]
   ...
   === PROBE 7: _speak_done (tchiko-voice-done) thread race with 'stop talking' / 'off' / 2B / quit ===
     Probe 7 (stop_talking): spoken=[]
     Probe 7 (live_off): spoken=[]
     Probe 7 (supersede_2b): spoken=[('T2 cpu summary!', False)]
     Probe 7 (quit): spoken=[]

   === M3 R7 EDGE SUMMARY ===
   ALL M3 R7 EDGE PROBES PASSED
   ```

2. **`/tmp/challenge_m3_r6_edge.py`** (`TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r6_edge.py`, Exit `0`):
   ```
   === SUMMARY ===
   ALL M3 R6 EDGE PROBES PASSED
   ```

3. **All 7 prior `/tmp/` scripts** (Exit `0`):
   - `/tmp/challenge_m3_r5_concurrency.py`: `ALL M3 R5 CONCURRENCY PROBES PASSED`
   - `/tmp/review_m3_r6_1_adversarial.py`: `ALL M3 R6 REVIEWER ADVERSARIAL PROBES PASSED`
   - `/tmp/review_m3_r4_real_engine_flip.py`: `Real-engine T2-first result: done_prompts=['restart nginx service', 'give me a brief on disk usage'], spoken=['Disk is 42% full.']`
   - `/tmp/challenge_m3_r3_real_engine.py`: `Real-engine overlap result: done_prompts=['give me a brief on disk usage', 'restart nginx service'], spoken=['Disk is 42% full.']`
   - `/tmp/review_m3_r5_adversarial.py`: `ALL R5 ADVERSARIAL PROBES PASSED`
   - `/tmp/challenge_m3_r5_pool_and_guardrails.py`: `ALL M3 R5 POOL, GUARDRAIL PARITY & VIRTUAL CURSOR PROBES PASSED!`
   - `/tmp/challenge_m3_rc_r3.py`: `ALL R3 DEEP E2EE & CONCURRENCY PROBES PASSED!`

4. **Pytest suites** (`.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_live_mode_speed.py -v --tb=short`, Exit `0`):
   ```
   =================== 122 passed, 26 subtests passed in 12.39s ===================
   ```

5. **`antigravity.yaml` integrity** (`sha256sum antigravity.yaml`):
   ```
   57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml
   ```

---

### 1.2 New M3 R8 Adversarial Edge Probes (`/tmp/challenge_m3_r8_edge.py`)

Command: `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r8_edge.py` (Exit `1`):

```
=== PROBE 1: submit_live_prompt_off_gtk Window B mid-submit should_abort() ===
  idle_not_yet_pumped: processed=[], done_cbs={}, tool_cbs={}, aborted=set(), active={}, turns=[], busy=[True, False, False]
  attach_ui_already_pumped: processed=[], done_cbs={}, tool_cbs={}, aborted=set(), active={}, turns=[], busy=[True, False, False]
  quit_mid_submit: processed=[], done_cbs={}, tool_cbs={}, aborted=set(), active={}, turns=[], busy=[True, False]

=== PROBE 2: _run_inline_idle (submit_inline_prompt fallback) abort & T2 isolation ===
  off_before_idle: idle_res=False, submitted=[], turns=0, busy=[True, False, False]
  stop_is_active_only_before_idle: idle_res=False, submitted=[], turns=0, busy=[True, False]
  quit_before_idle: idle_res=False, submitted=[], turns=0, busy=[True, False]
  off_then_on_t2_before_idle: idle_res=False, submitted=[], turns=1, busy=[True, False]

=== PROBE 3: speak_ack during 180ms wait aborted by 2B / stop talking / off / stop() / quit() ===
  supersede_2b: acks=[], elapsed=0.5ms
  stop_talking: acks=[], elapsed=5.1ms
  live_off: acks=[], elapsed=0.4ms
  live_stop_only: acks=[], elapsed=180.6ms
  quit: acks=[], elapsed=0.8ms

=== PROBE 4: _on_agent_tool_progress & _on_desktop_step_narrate (silent_actions=False, speak_progress=True) ===
  stop_talking: narrated=[], spoken=[]
  live_stop_before_off: narrated=[], spoken=[]
  live_off: narrated=[], spoken=[]
  quit: narrated=[], spoken=[]
  supersede_2b: narrated=[], spoken=[]
  zero_turn_muted -> T1: narrated=[('run_bash', 'echo hi')], spoken=[('Clicked OK', False)]

=== PROBE 5: _on_tchiko_response_ready & _on_agent_response_done (force_speak=True / matched_entry is None) ===
  stop_talking_turn0: spoken=[]
  stop_talking_turn1: spoken=[]
  live_stop_only: spoken=[]
  live_off: spoken=[]
  quit: spoken=[]

=== PROBE 6: Adversarial micro-races (6A stream.cancel->stop talking, 6B chosen_tagged 2B, 6C late _on_tool_update) ===
  6A (stop talking during turn_stream.cancel in _on_tchiko_response_ready): spoken=[('Should be muted!', False)]
  6B (2B supersede before force_speak=True): spoken=[('T1 stale brief.', False)]
  6C (late _on_tool_update after _on_response_complete): narrated=[('run_bash', 'rm -rf /tmp/x')]

=== M3 R8 EDGE SUMMARY ===
FAIL: Probe 6A [BUG]: _on_tchiko_response_ready spoke AFTER 'stop talking' during turn_stream.cancel(): [('Should be muted!', False)]
FAIL: Probe 6B [BUG]: T1 chosen_tagged spoke via force_speak=True after 2B supersede: [('T1 stale brief.', False)]
FAIL: Probe 6C [BUG]: late _on_tool_update for completed muted T1 fell back to unbound on_tool_progress and narrated during T2: [('run_bash', 'rm -rf /tmp/x')]
```

---

### 1.3 Exact Source Locations of Reproduced Defects

1. **`[MEDIUM]` `_on_tchiko_response_ready` post-`stream.cancel()` re-check misses mute state (`main.py:2168-2205`)**:
   - In `_on_tchiko_response_ready`, `_get_brief_state_lock()` is released at `main.py:2168`, `turn_stream.cancel()` / `stream.cancel()` runs outside the lock at `main.py:2170-2199` (in production, `VoiceStreamSession.cancel()` at `tchiko/voice_engine.py:1043-1050` acquires `self._lock` and queues a sentinel), and then `main.py:2200-2202` re-acquires `_get_brief_state_lock()`:
     ```python
     with self._get_brief_state_lock():
         if getattr(self, "_quitting", False) or getattr(getattr(self, "live_mode", None), "is_active", True) is False:
             return
     if hasattr(self, "ghost_win"):
         self.ghost_win.show_speech_bubble(text, is_markup=False, auto_hide_sec=10)
     self.voice_engine.speak(text, blocking=False, interrupt=self.voice_engine.is_speaking, tone=tone)
     ```
   - Line `2201` checks `_quitting` and `live_mode.is_active is False`, but omits `_voice_turn_is_muted_locked(...)` and `turn_entry["speech_muted"]` / `active_turn["speech_muted"]`.
   - When `"stop talking"` arrives while `stream.cancel()` is running, `stop_speaking()` finishes and `_voice_speech_mute_turn` / `speech_muted` are set, yet line `2205` still calls `self.voice_engine.speak(...)` (`Probe 6A`).

2. **`[LOW]` `chosen_tagged` `2B` supersede race before `_on_tchiko_response_ready(..., force_speak=True)` (`main.py:2447-2453` + `2070-2205`)**:
   - In `_on_agent_response_done`, `_can_speak_done_locked()` enforces `int(getattr(self, "_live_voice_turn", 0) or 0) == speak_live_turn` (`main.py:2439`).
   - While `_speak_done` re-checks `_can_speak_done_locked()` after `generate_done_summary()`, the `chosen_tagged` path releases `_get_brief_state_lock()` at `main.py:2449` and calls `self._on_tchiko_response_ready(chosen_tagged, force_speak=True)` at `main.py:2452` without passing `speak_live_turn` or re-checking turn currency under lock in `_on_tchiko_response_ready`. If `T2` supersedes `T1` (`2B`) in that window, `T1`'s `chosen_tagged` reply still speaks (`Probe 6B`).

3. **`[LOW]` `TchikoAssistantWindow._on_tool_update` falls back to unbound `self.on_tool_progress` after `_on_response_complete` (`tchiko/assistant_window.py:1766-1792`, `1833-1845`)**:
   - `_on_response_complete` pops `tid` from `_task_tool_callbacks` and `_active_tasks` (`1841-1843`).
   - In `_on_tool_update(tid, name, args)` (`1776-1785`), if `tool_callbacks.get(tid)` returns `None` (even when `tid` was a live-bound task that already completed), `resolved_tool_cb = tool_cb if tool_cb is not None else self.on_tool_progress` falls back to the unbound `app._on_agent_tool_progress(name, args)` (no `turn_entry`/`turn_id`), which reads the current `self._live_voice_turn` (belonging to a newer turn `T2`) and narrates the completed muted `T1`'s late tool update (`Probe 6C`).

---

## 2. Logic Chain

1. All M3 R8 fixes verified against R7 regressions (`Probe 3` gap 3, `Probe 7`), R6/R5/RC edge probes, all 122 unit tests, and Probes 1–5 of `/tmp/challenge_m3_r8_edge.py` pass cleanly.
2. However, `_on_tchiko_response_ready` (`main.py:2200-2205`) re-checks abort conditions after releasing the lock for `stream.cancel()` without checking `_voice_turn_is_muted_locked` or `speech_muted`, allowing `"stop talking"` during `stream.cancel()` to leak speech (`Probe 6A`, `[MEDIUM]`).
3. Two additional micro-TOCTOU / stale-callback paths (`Probe 6B` at `main.py:2447-2453` and `Probe 6C` at `tchiko/assistant_window.py:1766-1792`) are also empirically reproducible (`[LOW]`).

---

## 3. Caveats

- No repository files were modified (`antigravity.yaml` SHA-256 unchanged at `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`). Only `/tmp/challenge_m3_r8_edge.py` was written outside `.agents/teamwork/challenger_m3_r8_1/`.
- `tests/test_live_monitor.py` was excluded per dispatch rules.
- Suggested minimal fixes:
  1. **For `Probe 6A` (`main.py:2200-2202`)**: In the post-`stream.cancel()` lock block, also reject if `(bound_mode and (turn_entry.get("speech_muted") or turn_entry.get("stream_cancelled") or _voice_turn_is_muted_locked(self, turn_entry.get("turn_id"))))`, `(not bound_mode and active_turn is not None and (active_turn.get("speech_muted") or active_turn.get("stream_cancelled") or _voice_turn_is_muted_locked(self, active_turn.get("turn_id"))))`, or `(not bound_mode and active_turn is None and _voice_turn_is_muted_locked(self, getattr(self, "_live_voice_turn", 0) or None))`.
  2. **For `Probe 6B` (`main.py:2070-2090, 2452`)**: Pass `expected_live_turn: Optional[int] = None` (default `None` so direct callers are unchanged) from `_on_agent_response_done` (`expected_live_turn=speak_live_turn`) to `_on_tchiko_response_ready(..., force_speak=True, expected_live_turn=speak_live_turn)` and reject at lines `2087` and `2201` if `expected_live_turn is not None and int(getattr(self, "_live_voice_turn", 0) or 0) != int(expected_live_turn)`.
  3. **For `Probe 6C` (`tchiko/assistant_window.py:1766-1792`)**: Track live-bound `tid`s (or skip `self.on_tool_progress` fallback when `task is None` and `tid` was registered via `submit_live_prompt_off_gtk` / `tid <= self._task_seq` with `_task_done_callbacks` / `_task_tool_callbacks`).

---

## 4. Conclusion

**Verdict: `REQUEST_CHANGES`**

M3 R8 cleanly closes R7's `Probe 3` gap 3 and `Probe 7` as well as Window B `_abort_queued_task`, `_run_inline_idle` abort, `speak_ack` 180ms cancel, `_on_agent_tool_progress` / `_on_desktop_step_narrate` gating, and `matched_entry is None` / `force_speak=True` suppression on `"off"` / `"stop talking"` / `quit()`. However, `/tmp/challenge_m3_r8_edge.py` empirically exposes a `[MEDIUM]` speech-leak race in `_on_tchiko_response_ready` (`Probe 6A`, `main.py:2200-2205`) plus two `[LOW]` edge bugs (`Probe 6B`, `Probe 6C`).

---

## 5. Verification Method

Run sequentially from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r8_edge.py` (currently fails on `Probe 6A`, `Probe 6B`, `Probe 6C`; expected exit `0` after fixes).
2. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r7_edge.py` (exit `0`).
3. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r6_edge.py` and the 7 prior `/tmp/` scripts (exit `0`).
4. `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_live_mode_speed.py -v --tb=short` (exit `0`).
5. `sha256sum antigravity.yaml` (must equal `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).
