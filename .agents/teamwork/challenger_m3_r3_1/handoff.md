# Handoff Report — `challenger_m3_r3_1` (Hard Handoff)

**Verdict: `REQUEST_CHANGES`**

## 1. Observation

### Baseline, Existing Stress Scripts & Regression Suites (Verbatim Results)
1. **Re-run of all 5 prior stress/review scripts (`TCHIKO_LIVE_NOCA=0`)**:
   ```
   TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_deep.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r2_probes.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r2_extra.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/review_m3_r2_stress.py
   ```
   Exit code: `0`. Key outputs:
   - `TEST 5`: `Caller unblock ms: p50=1.301, p95=2.400, max=12.516`; `E2E -> process_prompt_async ms: p50=0.213, p95=0.474, max=3.060`
   - `PROBE 1`: `1A: 120 concurrent burst completed=120, idle_count=8`; `1B` & `1C` passed
   - `PROBE 2`: `T4-09 race with 3ms pre-submit jitter: raced_failures=0/10 (prompts_seen=['check kernel logs', 'check memory pressure'])`
   - `PROBE 3`: `3A: spoken=['Summary for: give me a brief on disk usage'], silent_leaked=[]`; `3A-ii: spoken2=['Summary for: give me a brief on disk usage']`; `3B: spoken3=['Disk is 42% full.']`; `3C: _pending_brief_prompts=[], _live_brief_requested=False, spoken4=[]`; `3C-ii: _pending_brief_prompts=[], _live_brief_requested=False`; `3D: spoken5=['Summary for: give me a brief on disk usage']`
   - `PROBE 4`, `PROBE 5`, `PROBE 6`: all passed
   - `EXTRA 1`: `count=4/30 (note: non-blocking shutdown doesn't join active workers)`; `EXTRA 2`: `len(_pending_brief_prompts)=8, _live_brief_requested=True`
   - `review_m3_r2_stress.py`: `PASS test_standby_pool_stress (burst p95=1.401ms)`, `ALL STRESS TESTS PASSED`
2. **Desktop Unit Suites (154 tests)**:
   ```
   .venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_mode_speed.py tests/test_desktop_agent.py tests/test_gtk_responsiveness.py tests/test_noca_live.py -v --tb=short
   ```
   Output: `154 passed, 6 subtests passed in 8.75s` (exit code `0`).
3. **E2E `test_t1_f11_02` + `test_t4_09` (3 consecutive runs)**:
   ```
   for i in 1 2 3; do .venv/bin/python -m pytest tests/e2e_live/ -k "test_t1_f11_02 or test_t4_09" -v --tb=short || exit 1; done
   ```
   Output: 3/3 runs exited `0` (`2 passed, 220 deselected` in `0.94s`, `0.81s`, `0.76s`).
4. **`antigravity.yaml` SHA-256**:
   ```
   sha256sum antigravity.yaml
   ```
   Output: `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml` (exact match).

### New Iteration 3 Targeted Adversarial Probes (`/tmp/challenge_m3_r3_probes.py`, `/tmp/challenge_m3_r3_real_engine.py`)

| Probe | Script | Observed Output | Status |
|---|---|---|---|
| `_StandbyDispatchPool.submit_handover` 60-thread burst, 500ms slow mock (`T1-F11-06`), worker exceptions, 50x `submit_handover`+`shutdown()` race | `challenge_m3_r3_probes.py` (`probe_r3_1`) | `1A: 60-thread burst submit_handover completed=60, p95=10.059ms, max=11.008ms`; `1B: 500ms slow blocking mock caller p95=1.786ms, max=5.659ms (<5ms PASS)`; `1C: Worker exceptions didn't hang (max=0.114ms) and pool remained healthy.`; `1D: Concurrent submit_handover() + shutdown() (50 trials): 0 post-shutdown executions.` | **PASS** |
| **Brief `<tchiko_response>` suppressed by overlapping later silent turn under real `TchikoAgentEngine` tag stripping** | `challenge_m3_r3_probes.py` (`probe_r3_2`), `challenge_m3_r3_real_engine.py` | `Case 2A (tag-only brief reply, real engine strip): spoken=[]`; `Case 2B (tag+body brief reply, real engine strip): spoken=['All done for: give me a brief on cpu usage']`; `Real-engine overlap result: done_prompts=['give me a brief on disk usage', 'restart nginx service'], spoken=[]` | **FAIL [HIGH]** |
| **Duplicate prompt strings + reverse-order completion** | `challenge_m3_r3_probes.py` (`probe_r3_3`) | `After Turn 2 <tchiko_response>: spoken=['Disk is 42% full (turn 2).']`; `After Turn 2 done (popped idx 0 -> turn1 spoken=False!): spoken=['Disk is 42% full (turn 2).', 'Disk is 42% full (turn 2).']`; `After Turn 1 done (popped turn2 spoken=True!): spoken=['Disk is 42% full (turn 2).', 'Disk is 42% full (turn 2).']` | **FAIL [MEDIUM]** |
| Rollback on `submit_live_prompt_off_gtk` returning `False`, mid-call `_destroyed=True`, and real destroyed `TchikoAssistantWindow` | `challenge_m3_r3_probes.py` (`probe_r3_4` `4B`, `4C`) | `4B: Rollback on return False and mid-call _destroyed=True verified clean.`; `4C: Real destroyed TchikoAssistantWindow left _voice_turns=[] and _live_brief_requested=False.` | **PASS** |
| `_MAX_PENDING_VOICE_TURNS = 8` eviction of active already-spoken brief turn | `challenge_m3_r3_probes.py` (`probe_r3_4` `4A`) | `4A (brief turn evicted at cap=8 after speaking): spoken=['Disk is 42% full.', 'Disk is 42% full.']` | **FAIL [LOW]** |
| **`_active_voice_stream` clobbered when silent turn dispatches during streaming brief turn** | `challenge_m3_r3_probes.py` (`probe_r3_5`) | `5A (silent turn clobbered _active_voice_stream?): stream_after_silent=None, fed=['Disk is '], cancelled=[]` | **FAIL [MEDIUM]** |

### Exact Source Locations of Reproduced Iteration 3 Defects
1. **`main.py:1476-1490, 1566-1573` + `tchiko/agent_engine.py:319-326, 634-638`** (Brief `<tchiko_response>` dropped during overlap):
   - In `tchiko/agent_engine.py:635-638`, `TchikoAgentEngine._wrapped_complete` calls `self._capture_tchiko_response(parsed_resp)` (setting `self.last_tchiko_response = parsed_resp` and invoking `app._on_tchiko_response_ready(parsed_resp)`), and then runs **`final_text = strip_tchiko_response_tags(final_text)`** before invoking `on_complete(final_text)`.
   - When Brief Turn 1 emits `<tchiko_response>` while a later Silent Turn 2 is at `turns[-1]` (`main.py:1477-1490`), `_on_tchiko_response_ready` suppresses it and appends `resp` to `_suppressed_tchiko_resp_refs`.
   - When Brief Turn 1 then finishes `_on_agent_response_done`, `parse_tchiko_response_tag(full_reply)` (`main.py:1566`) returns `None` (already stripped by `agent_engine.py:638`), and `engine.last_tchiko_response` (`main.py:1568-1570`) is rejected because it is in `suppressed_refs`. Thus, tag-only brief replies become completely silent (`spoken=[]`), and tag+body replies lose the `<tchiko_response>` brief and fall back to generic `generate_done_summary`.
   - This directly invalidates `worker_m3_r3_desktop/handoff.md` Caveat line 64 ("the brief is spoken once upon the brief turn's `_on_agent_response_done` completion").
2. **`main.py:1108-1116, 1552-1556`** (`_active_voice_stream` clobbered by concurrent silent turn):
   - `_dispatch_live_prompt_to_agent` (`main.py:1114-1116`) unconditionally executes `self._active_voice_stream = None` whenever `not (speak_ack or speak_done)`, clobbering any active brief `VoiceStreamSession` mid-stream without cancelling or finishing it (`PROBE R3-5`: `fed=['Disk is ']` dropped `'42% full.'`). Similarly, `_on_agent_response_done` (`main.py:1552-1556`) steals `self._active_voice_stream` even when a silent turn completes.
3. **`main.py:1525-1530`** (Duplicate prompt strings + reverse-order completion):
   - `_on_agent_response_done` pops `turns` by `item["prompt"] == prompt_key` (first match, `idx=0`). When two identical brief prompts run concurrently and Turn 2 speaks via `<tchiko_response>` (`turn2["spoken"]=True`) and completes before Turn 1, Turn 2 pops `turn1` (`spoken=False`) and speaks twice, while Turn 1 later pops `turn2` (`spoken=True`) and is dropped (`PROBE R3-3`).
4. **`main.py:1449-1450`** (`_MAX_PENDING_VOICE_TURNS = 8` FIFO eviction):
   - Evicting `turns[0]` unconditionally when `len(turns) > 8` drops `spoken=True` from a still-running brief turn that already spoke via `<tchiko_response>`, causing `_on_agent_response_done` to double-speak (`PROBE R3-4` `4A`).

---

## 2. Logic Chain

1. **Standby pool & Iteration 2 fixes verified solid**: Re-running all 5 prior scripts (`challenge_m3.py`, `challenge_m3_deep.py`, `challenge_m3_r2_probes.py`, `challenge_m3_r2_extra.py`, `review_m3_r2_stress.py`), 154 Desktop unit tests, 3x `test_t1_f11_02` + `test_t4_09`, plus new `probe_r3_1` (`1A`–`1D`) and `probe_r3_4` (`4B`–`4C`) empirically confirms that `_StandbyDispatchPool.submit_handover` fixes both the `T4-09` `3ms`-jitter race (`0/10` failures) and `submit`/`shutdown` post-shutdown execution races (`0` post-shutdown executions across 50 trials), keeps `T1-F11-06` slow blocking mocks non-blocking (`1.786ms` p95), and cleanly rolls back brief state on exceptions and destroyed `TchikoAssistantWindow`.
2. **However, Iteration 3's per-turn brief tracking has a critical interaction gap with real `TchikoAgentEngine`**: Because `worker_m3_r3_desktop`'s unit test `test_concurrent_silent_turn_does_not_leak_drop_or_double_speak_brief` simulated `_on_agent_response_done` without calling `_on_tchiko_response_ready` for Turn 1 and without `TchikoAgentEngine._wrapped_complete`'s `strip_tchiko_response_tags(final_text)`, it missed that real `TchikoAgentEngine` strips `<tchiko_response>` before `on_complete` and pushes `resp` into `last_tchiko_response`. Under real overlap (`probe_r3_2` and `challenge_m3_r3_real_engine.py`), Turn 1's `<tchiko_response>` is suppressed into `_suppressed_tchiko_resp_refs` and then rejected in `_on_agent_response_done`, leaving `spoken=[]` (violating R3 brief-preservation).
3. **Additional concurrency flaws**: Concurrent silent dispatch clobbers `_active_voice_stream` (`probe_r3_5`), identical prompts completing out of order swap `spoken` flags (`probe_r3_3`), and cap eviction can evict a still-running spoken brief turn (`probe_r3_4` `4A`).

---

## 3. Caveats

- All scratch test scripts were written exclusively in `/tmp/` (`/tmp/challenge_m3_r3_probes.py`, `/tmp/challenge_m3_r3_real_engine.py`); no repository files were modified by this challenger, and `antigravity.yaml` SHA-256 remained unchanged (`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).
- In `probe_r3_1` (`1A`), 60 threads hitting a simultaneous `threading.Barrier(60)` with `1ms` worker sleep + 58 fresh OS thread creations produced `p95=10.059ms` due to barrier-synchronized thread creation + `pre_timeout_sec=0.02`; under realistic sequential voice-turn dispatches (`1B`, `TEST 5`), p95 remained `<2.5ms`.

---

## 4. Conclusion

**Verdict: `REQUEST_CHANGES`**

`_StandbyDispatchPool.submit_handover` and Iteration 2 rollback/shutdown fixes are verified solid, **but** `worker_m3_r3_desktop` must resolve the following before M3 Desktop sign-off:
1. **`[HIGH]` `main.py:1476-1490, 1566-1573` (and `tchiko/assistant_window.py` if needed for per-turn attribution)**: Do not lose a brief turn's `<tchiko_response>` when it is suppressed during an overlapping silent turn and `TchikoAgentEngine` has already stripped `<tchiko_response>` from `full_reply`.
   - *Suggested mitigation*: Attach turn/speech ownership per dispatched turn (e.g., pass/store per-turn `brief_requested` / captured `TchikoResponse` or bind a per-turn callback/token through `submit_live_prompt_off_gtk` / `process_prompt_async`, or avoid discarding a suppressed `TchikoResponse` if it matches a still-pending brief turn when no silent `<tchiko_response>` attribution ambiguity exists; full per-turn `turn_id` attribution cleanly solves both Finding 1 and Finding 3!).
2. **`[MEDIUM]` `main.py:1108-1116, 1552-1556`**: Do not let a silent turn overwrite or finish an active brief turn's `_active_voice_stream` / `_ack_cancel_event` (scope stream/ack state per speaking turn, or guard clearing/finishing on whether the current turn owns the stream).
3. **`[MEDIUM]` `main.py:1525-1530`**: Avoid misattributing `spoken` across duplicate prompt strings completing out of order (use per-turn token/id or LIFO/bound completion callback rather than `prompt`-string first-match alone).
4. **`[LOW]` `main.py:1449-1450`**: Under `_MAX_PENDING_VOICE_TURNS = 8`, prefer evicting silent (`not brief_requested`) entries before evicting an active brief turn so `spoken=True` is not lost mid-flight.

---

## 5. Verification Method

Run from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. Reproduce Iteration 3 failures & standby pool stress checks:
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r3_probes.py`
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r3_real_engine.py`
2. Re-run prior stress scripts, Desktop unit suites, and E2E checks:
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_deep.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r2_probes.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r2_extra.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/review_m3_r2_stress.py`
   - `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_mode_speed.py tests/test_desktop_agent.py tests/test_gtk_responsiveness.py tests/test_noca_live.py -v --tb=short`
   - `for i in 1 2 3; do .venv/bin/python -m pytest tests/e2e_live/ -k "test_t1_f11_02 or test_t4_09" -v --tb=short || exit 1; done`
   - `sha256sum antigravity.yaml` (must equal `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).

**Invalidation conditions**: Fix is confirmed when `challenge_m3_r3_real_engine.py` speaks `['Disk is 42% full.']`, `probe_r3_2` Case 2A & 2B speak the `<tchiko_response>` brief once, `probe_r3_3` speaks each duplicate prompt once, `probe_r3_5` does not drop tokens from `FakeStream`, `probe_r3_4` `4A` does not double-speak after cap eviction, and all prior probes, 154+ unit tests, and 3x `test_t1_f11_02` + `test_t4_09` continue to pass with `antigravity.yaml` unchanged.
