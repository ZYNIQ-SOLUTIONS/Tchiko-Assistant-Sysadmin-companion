# Handoff Report — `challenger_m3_r5_1` (Hard Handoff)

**Verdict: `REQUEST_CHANGES`**

## 1. Observation

### 1.1 Existing `/tmp/` Scripts, Unit Suites & `antigravity.yaml` SHA-256 (Verbatim Results)

1. **Prior real-engine & adversarial `/tmp/` scripts**:
   ```
   TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/review_m3_r4_real_engine_flip.py && \
   TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r3_real_engine.py && \
   TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/review_m3_r5_adversarial.py
   ```
   Exit code: `0`. Verbatim output:
   - `Real-engine T2-first result: done_prompts=['restart nginx service', 'give me a brief on disk usage'], spoken=['Disk is 42% full.']`
   - `Real-engine overlap result: done_prompts=['give me a brief on disk usage', 'restart nginx service'], spoken=['Disk is 42% full.']`
   - `ALL R5 ADVERSARIAL PROBES PASSED` (`1A` WarmSdkAgent bare thread, `1B` `_agy_turn` warm + one-shot busy fallback, `2A` sync dispatch exception cleanup, `2B` async `_handle_prompt` exception cleanup, `3` non-live chat & legacy `_on_tchiko_response`).

2. **`/tmp/challenge_m3_r4_probes.py`**:
   ```
   TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r4_probes.py
   ```
   Exit code: `1` (5 mock-only failures in `1A`–`1D`; ALL real-engine & remaining probes passed):
   - **PASS**: `1E-i` (`spoken=['CPU is at 12%.', 'Disk is 42% full.']`), `1E-ii` (`spoken=['Disk is 42% full.', 'CPU is at 12%.']`), `1E-iii` (`spoken=['CPU is at 12%.', 'Disk is 42% full.']`), `2A`–`2C`, `3A`–`3D`, `4A`–`4C`.
   - **Confirmed `1A`–`1D` stub artifact**: `_make_app()` in `/tmp/challenge_m3_r4_probes.py:64-72` sets `app.assistant_win` to a `SimpleNamespace` whose `submit_live_prompt_off_gtk` takes `(text, from_voice=True, live_direct=True)` and drops per-turn callbacks (`_callable_accepts_kwargs` in `main.py:1205-1220` falls back to 3-arg call), then lines `133-139, 169-170, 194-195, 220-227` manually invoke `app._on_tchiko_response_ready(resp)` and `app._on_agent_response_done(...)` with bare objects carrying zero turn identity.

3. **Unit suites & `antigravity.yaml` SHA-256**:
   ```
   .venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_antigravity_fast_execution.py tests/test_conversation.py tests/test_gtk_responsiveness.py tests/test_security_and_enhancements.py -v --tb=short && sha256sum antigravity.yaml
   ```
   Exit code: `0`. Output:
   - `105 passed, 6 subtests passed in 3.63s`
   - `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml`

---

### 1.2 New Adversarial Concurrency Stress Probe (`/tmp/challenge_m3_r5_concurrency.py`)

Command: `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r5_concurrency.py` (Exit code: `1`; 6/8 scenarios passed, 2 distinct defects reproduced across `2A`/`2B` and `6B`):

| Scenario | Description | Verbatim Output | Status |
|---|---|---|---|
| `Scenario 1` | Real `TchikoAgentEngine` + `TchikoAssistantWindow` + `TchikoApplication` + GLib pump: 4-turn `T4->T2->T3->T1`, `T2->T1->T4->T3`, and 6-turn `T4->T2->T6->T3->T1->T5` mixing 5-char chunked `TchikoResponseStreamFilter` and `_wrapped_complete` | `perm_4_T4_T2_T3_T1: spoken=['CPU 12%.', 'Disk 42%.'], leftover_turns=0`; `perm_4_T2_T1_T4_T3: spoken=['Sockets 18.', 'Swap 0%.'], leftover_turns=0`; `perm_6_mixed: spoken=['Alpha 1.', 'Epsilon 5.', 'Gamma 3.'], leftover_turns=0` | **PASS** |
| `Scenario 2A` | Brief `T1` (`stream_tts=True, prefer_tag=False`) actively streaming (`s1.spoken_any=True`), user barges in with `"stop talking"` (`mute_speech`), `T1` emits late tokens & completes | `2A (barge-in 'stop talking' during stream): s1.fed=['Disk usage is 42 percent. '], spoken_after_barge=[('Summary(give me a brief on disk ): Disk usage is 42 percent. Late token aft', False)]` | **FAIL [MEDIUM]** |
| `Scenario 2B` | Brief `T1` superseded by Brief `T2` (`stream_tts=True, prefer_tag=False`); `T2` (`s2`) actively speaking (`is_speaking=True`); `T1` emits late tokens & completes | `2B (T1 superseded by T2): s2.fed=['CPU is ', '12 percent.'], spoken_interrupts=[('Summary(give me a brief on disk ): Disk is 42 percent. [LATE_T1]', True)]` | **FAIL [MEDIUM]** |
| `Scenario 3` | 4 rapid duplicate identical brief prompts (`2 StreamFilter + 1 _wrapped_complete + 1 untagged`) completing `T4->T3->T2->T1` | `Scenario 3 spoken (in completion order): ['Summary(give me a brief on disk ): Dup plain 3.', 'Dup WC 2.', 'Dup SF 1.', 'Dup SF 0.']` | **PASS** |
| `Scenario 4` | Real `WarmSdkAgent` (`asyncio.run_coroutine_threadsafe` onto `tchiko-ag-sdk-loop` thread) + concurrent one-shot `Agent` fallback finishing out of order | `Scenario 4 (WarmSdkAgent + concurrent OneShot): done=['restart custom-widget-beta', 'give me a brief on widget alpha'], spoken=['WarmSDK Brief OK.']` | **PASS** |
| `Scenario 5` | Headless (`assistant_win=None`) 4 interleaved + duplicate turns finishing `T4->T3->T2->T1` | `Scenario 5 (headless): spoken=['Headless Disk 1.', 'Headless Disk 2.'], leftover_turns=0` | **PASS** |
| `Scenario 6A` | M2 `live_direct=False` concurrent non-live chat via `assistant_win._dispatch_prompt` | `6A (non-live concurrent chat): replies=[('status chat', 'Reply for status.', False), ('hello chat', 'Reply for hello.', False)], task_done_cbs={}` | **PASS** |
| `Scenario 6B` | Live voice brief `T1` in flight while user concurrently submits typed non-live chat `T2` (`assistant_win._dispatch_prompt(..., from_voice=False)`) emitting `<tchiko_response>` | `6B (typed chat during voice brief): spoken_after_typed=[('TYPED CHAT RESPONSE.', False)], final_spoken=['TYPED CHAT RESPONSE.']` | **FAIL [MEDIUM]** |
| `Scenario 7` | Eviction > `_MAX_PENDING_VOICE_TURNS = 8` (11 overlapping turns: 2 brief + 9 silent) on real engine | `Scenario 7 spoken=['Brief CPU 1.', 'Brief Disk 0.'], leftover_turns=0` | **PASS** |
| `Scenario 8` | 8 rapid back-to-back `live_direct=True` turns with 0ms sleep between transcripts | `Scenario 8 completed=8/8, spoken=[], leftover_turns=0` | **PASS** |

---

### 1.3 Exact Source Locations of Reproduced Defects

1. **`[MEDIUM]` Cancelled/Superseded `VoiceStreamSession` resurrects `generate_done_summary` + `voice_engine.speak(interrupt=...)` on completion (`Scenario 2A`, `Scenario 2B`)**:
   - **`main.py:759-772`** (`_cancel_active_voice_stream` called on `"stop talking"` at `main.py:852` and on new transcripts at `main.py:906`) and **`main.py:1165-1180`** (when a newer brief turn supersedes `prev_stream`): both cancel `s1` and set `item["stream"] = None`.
   - **`main.py:1850-1970`** (`_on_agent_response_done`): when cancelled/superseded `T1` later completes, `turn_stream` is `None` (so `turn_stream.finish()` is skipped even if `s1.spoken_any` was `True`) and `already_spoken` is `False`, so `T1` falls through to `generate_done_summary` + `self.voice_engine.speak(summary, blocking=False, interrupt=self.voice_engine.is_speaking)` (`main.py:1968`). This speaks a post-mortem summary after `"stop talking"` (`2A`) and calls `speak(..., interrupt=True)` over an active superseding `T2` stream (`2B`).

2. **`[MEDIUM]` Concurrent typed non-live chat (`from_voice=False`) leaks `<tchiko_response>` into an active live voice brief turn (`Scenario 6B`)**:
   - **`tchiko/assistant_window.py:1436-1471`** (`_dispatch_prompt`): typed GUI prompts (`from_voice=False`) call `self.engine.process_prompt_async(...)` without passing `on_tchiko_response`.
   - **`tchiko/agent_engine.py:651`**: `_capture_for_this_turn` falls back to `self._on_tchiko_response`, which is `app._on_tchiko_response_ready` while Live Mode is active.
   - **`main.py:1700-1738`** (`_on_tchiko_response_ready` when `turn_entry is None`): attributes the typed chat's `<tchiko_response>` to `active_turn = turns[-1]` (the in-flight live voice brief `T1`), speaks `"TYPED CHAT RESPONSE."` out loud, marks `T1["spoken"] = True`, and drops `T1`'s real voice brief (`"Voice Disk 42%."`) when `T1` completes.

---

## 2. Logic Chain

1. Core M3 Iteration 5 per-turn attribution (`_ACTIVE_TURN_CAPTURE` + task-local `turn_captured_resp` in `tchiko/agent_engine.py`, `_task_done_callbacks[tid]` + `inspect.signature` forwarding in `tchiko/assistant_window.py`, `_BOUND_VOICE_TURN` + per-turn closures in `main.py`, and `_StandbyDispatchPool(prewarm=4, max_idle=12)`) passes all real-engine overlapping permutation, duplicate, `WarmSdkAgent` cross-thread, headless, eviction, and non-live concurrent chat tests (`Scenarios 1, 3, 4, 5, 6A, 7, 8`, plus `1E-i`–`1E-iii`, `2A`–`2C`, `3A`–`3D`, `4A`–`4C`, and `105` unit tests).
2. However, two real-engine concurrency gaps remain in M3 Iteration 5:
   - Clearing `item["stream"] = None` on `_cancel_active_voice_stream()` / stream supersede discards cancellation state, causing `_on_agent_response_done` to treat a cancelled/superseded `VoiceStreamSession` as unspoken and interrupt active speech (`2A`, `2B`).
   - Omitting `on_tchiko_response` on non-voice `_dispatch_prompt` causes typed GUI chat turns to share the global `engine._on_tchiko_response` fallback with legacy voice paths, hijacking `turns[-1]` while a live voice brief is running (`6B`).

---

## 3. Caveats

- **No repository files were modified** by this challenger; only `/tmp/challenge_m3_r5_concurrency.py` was created. `antigravity.yaml` SHA-256 remained `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.
- The full `tests/e2e_live/` suite was not re-run by this challenger (already documented in `worker_m3_r5_desktop/handoff.md`); verification focused on adversarial concurrency stress testing and the requested unit/tmp suites.
- Suggested mitigations (within existing M3 write ownership):
  - **For `2A`/`2B` (`main.py`)**: Mark `item["stream_cancelled"] = True` (or set `item["spoken"] = True` when `mute_speech` cancels a stream, or when a newer stream/turn supersedes an active `VoiceStreamSession` or `getattr(stream, "spoken_any", False)` is `True`) whenever clearing `item["stream"] = None` in `_cancel_active_voice_stream` (`main.py:765-767`) and `_dispatch_live_prompt_to_agent` (`main.py:1166-1168`), and skip completion speech in `_on_agent_response_done` / `_on_tchiko_response_ready` when `stream_cancelled` is set.
  - **For `6B` (`tchiko/assistant_window.py`)**: In `_dispatch_prompt(prompt, from_voice=False)` (`tchiko/assistant_window.py:1460-1471`), when `not from_voice`, pass `on_tchiko_response=lambda _r: None` (gated via `inspect.signature` just like `submit_live_prompt_off_gtk`) so typed non-live chat never triggers `app._on_tchiko_response_ready` or touches `app._voice_turns`.

---

## 4. Conclusion

**Verdict: `REQUEST_CHANGES`**

Core per-turn attribution (`1E-i`–`1E-iii`, `Scenarios 1, 3, 4, 5, 6A, 7, 8`) is solid, and `challenge_m3_r4_probes.py` `1A`–`1D` are confirmed `SimpleNamespace` stub artifacts. However, `/tmp/challenge_m3_r5_concurrency.py` empirically reproduced two real-engine concurrency defects (`2A`/`2B` cancelled `VoiceStreamSession` resurrection + interrupt, and `6B` typed non-live chat `<tchiko_response>` hijacking an active voice brief) that should be fixed before M3 Desktop sign-off.

---

## 5. Verification Method

Run from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. Reproduce the 2 M3 Iteration 5 failures (expected: `2A`, `2B`, `6B` fail before fix; `0` failures after fix):
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r5_concurrency.py`
2. Re-run prior real-engine & unit checks + `antigravity.yaml` SHA-256:
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/review_m3_r4_real_engine_flip.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r3_real_engine.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/review_m3_r5_adversarial.py`
   - `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_antigravity_fast_execution.py tests/test_conversation.py tests/test_gtk_responsiveness.py tests/test_security_and_enhancements.py -v --tb=short`
   - `sha256sum antigravity.yaml` (must equal `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).

**Invalidation conditions**: Invalidated if `antigravity.yaml` SHA-256 changes or if any passing scenario in `/tmp/challenge_m3_r5_concurrency.py` (`1, 3, 4, 5, 6A, 7, 8`) regresses.
