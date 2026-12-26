# Handoff Report — `worker_m3_r4_desktop` (Hard Handoff)

## 1. Observation

### Changes Made (Exclusive Ownership: `main.py`, `tests/test_live_direct_action.py`)

1. **`[HIGH]` Suppressed brief `<tchiko_response>` recovery under real `TchikoAgentEngine` tag stripping (`main.py:420-421, 1439-1463, 1560-1778, 1799`)**:
   - Separated temporary suppression (`_suppressed_tchiko_resp_refs`, `deque(maxlen=16)`) from permanent retirement (`_retired_tchiko_resp_refs`, `deque(maxlen=16)`, managed via `_retire_resp_locked` in `main.py:1446-1463`).
   - In `_on_tchiko_response_ready` (`main.py:1560-1625`), when `turns[-1]` is silent (`not can_speak`) or when `active_turn["spoken"]` is already `True` for a different `resp` object, `resp` is queued in `_suppressed_tchiko_resp_refs` (instead of permanently banning it from `engine.last_tchiko_response`). When a `resp` is spoken, `_retire_resp_locked(resp)` marks it consumed so it is not reused.
   - In `_on_agent_response_done` (`main.py:1636-1778`), silent turns (`not will_speak`) retire their own suppressed/`engine_resp` entries (by matching `<tchiko_response>` text, or `engine_resp` / `suppressed[-1]` when `from_voice and not reply_stripped`), while speaking/brief turns (`will_speak`) recover an unretired `engine.last_tchiko_response` or (when `not reply_stripped`) an older unretired entry in `_suppressed_tchiko_resp_refs` even if `TchikoAgentEngine._wrapped_complete` already stripped `<tchiko_response>` from `full_reply`.
   - `force_speak=True` invocations from `_on_agent_response_done` skip cancelling other turns' `_active_voice_stream` / `_ack_cancel_event` (`main.py:1610-1622`).
   - `quit()` clears `_retired_tchiko_resp_refs` alongside `_suppressed_tchiko_resp_refs` (`main.py:1796-1802`).

2. **`[MEDIUM]` Per-turn `_active_voice_stream` / `_ack_cancel_event` ownership (`main.py:1096-1188, 1488-1489, 1599-1622, 1663-1755`)**:
   - In `_dispatch_live_prompt_to_agent` (`main.py:1096-1188`), silent turns (`not (speak_ack or speak_done)`) and non-streaming turns no longer clear `self._active_voice_stream` or `self._ack_cancel_event`. When a turn starts a `turn_stream`, `turn_entry["stream"]` and `turn_entry["ack_cancel"]` record ownership under `_brief_state_lock`, and if an older stream is replaced, that older turn's `"stream"` field is cleared (`main.py:1124-1127`). Rollback `try/finally` also wraps setup (`set_agent_busy`, `start_stream_session`) and only cancels/clears `turn_stream`/`ack_cancel` owned by the failing turn (and `set_agent_busy(False)` only when no remaining turns exist).
   - In `_on_agent_response_done` (`main.py:1735-1755`), only the completing turn's own `turn_ack` and `turn_stream` are signalled/finished, and `set_agent_busy(False)` is called only when `not has_remaining_turns` (with legacy fallback preserved when `matched_entry is None` and `not has_remaining_turns`).

3. **`[MEDIUM]` Duplicate prompt strings & out-of-order completion (`main.py:1521-1558, 1599-1601`)**:
   - `_on_tchiko_response_ready` records `active_turn["spoken_text"] = text` and `active_turn["spoken_resp"] = resp` (`main.py:1599-1601`).
   - `_pop_matching_voice_turn_locked` (`main.py:1521-1558`) matches duplicate prompts by `spoken_text` (or unspoken entry when a different `<tchiko_response>` tag arrives), then `spoken_resp is engine_resp` / `engine_resp.text` (or unspoken entry when `not reply_stripped`), falling back to FIFO only when indistinguishable.

4. **`[LOW]` Brief-preserving cap eviction under `_MAX_PENDING_VOICE_TURNS = 8` (`main.py:1494-1507`)**:
   - `_register_voice_turn_brief_state` evicts the oldest non-brief entry (`not item["brief_requested"]`) before evicting unspoken brief turns (`not item["spoken"]`), only evicting oldest spoken brief turns if all entries exceed the cap.

5. **Regression tests (`tests/test_live_direct_action.py:730-900`)**:
   - Added `test_suppressed_brief_tchiko_response_recovered_after_real_engine_tag_strip`, `test_active_voice_stream_preserved_across_concurrent_silent_turn`, `test_duplicate_brief_prompts_complete_in_reverse_order_without_swap`, and `test_pending_voice_turns_eviction_preserves_active_brief_turn`.

### Verification Results (Verbatim)

1. **Compile & Lint**:
   ```
   .venv/bin/python -m py_compile main.py tests/test_live_direct_action.py && ruff check main.py tests/test_live_direct_action.py
   ```
   Exit code `0`, output: `All checks passed!`.

2. **All 7 Challenge / Stress Scripts (`TCHIKO_LIVE_NOCA=0`)**:
   ```
   TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_deep.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r2_probes.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r2_extra.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/review_m3_r2_stress.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r3_probes.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r3_real_engine.py
   ```
   Exit code `0`. Key outputs:
   - `TEST 5`: `Caller unblock ms: p50=1.327, p95=2.832, max=3.688`; `E2E -> process_prompt_async ms: p50=0.229, p95=0.935, max=2.587`
   - `PROBE 2`: `T4-09 race with 3ms pre-submit jitter: raced_failures=0/10 (prompts_seen=['check kernel logs', 'check memory pressure'])`
   - `PROBE 3`: `3A: spoken=['Summary for: give me a brief on disk usage'], silent_leaked=[]`; `3A-ii: spoken2=['Summary for: give me a brief on disk usage']`; `3B: spoken3=['Disk is 42% full.']`; `3C: _pending_brief_prompts=[], _live_brief_requested=False, spoken4=[]`; `3C-ii: _pending_brief_prompts=[], _live_brief_requested=False`; `3D: spoken5=['Summary for: give me a brief on disk usage']`
   - `EXTRA 2`: `len(_pending_brief_prompts)=8, _live_brief_requested=True`
   - `review_m3_r2_stress.py`: `PASS test_standby_pool_stress (burst p95=1.389ms)`, `ALL STRESS TESTS PASSED`
   - `PROBE R3-1`: `1A: 60-thread burst submit_handover completed=60, p95=15.277ms, max=16.232ms`; `1B: 500ms slow blocking mock caller p95=1.414ms, max=5.622ms (<5ms PASS)`; `1C` & `1D` passed (`0 post-shutdown executions`)
   - `PROBE R3-2`: `Case 2A (tag-only brief reply, real engine strip): spoken=['Disk is 42% full.']`; `Case 2B (tag+body brief reply, real engine strip): spoken=['CPU is at 12%.']`
   - `PROBE R3-3`: `After Turn 2 <tchiko_response>: spoken=['Disk is 42% full (turn 2).']`; `After Turn 2 done: spoken=['Disk is 42% full (turn 2).']`; `After Turn 1 done: spoken=['Disk is 42% full (turn 2).', 'Disk is 41% full (turn 1).']`
   - `PROBE R3-4`: `4A (brief turn evicted at cap=8 after speaking): spoken=['Disk is 42% full.']`; `4B` & `4C` passed
   - `PROBE R3-5`: `5A (silent turn clobbered _active_voice_stream?): stream_after_silent=<...FakeStream...>, fed=['Disk is ', '42% full.'], cancelled=[]`
   - `challenge_m3_r3_real_engine.py`: `Real-engine overlap result: done_prompts=['give me a brief on disk usage', 'restart nginx service'], spoken=['Disk is 42% full.']`

3. **Desktop Unit Suites**:
   ```
   .venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_mode_speed.py tests/test_desktop_agent.py tests/test_gtk_responsiveness.py tests/test_noca_live.py -v --tb=short
   ```
   Result: `158 passed, 6 subtests passed in 8.58s` (exit code `0`).

4. **M1/M2 Regression Suites**:
   ```
   .venv/bin/python -m pytest tests/test_antigravity_fast_execution.py tests/test_live_config.py tests/test_conversation.py tests/test_voice_engine.py -v --tb=short
   ```
   Result: `92 passed in 10.26s` (exit code `0`).

5. **3 Consecutive Sequential 76-Test Desktop E2E Runs**:
   ```
   for run in 1 2 3; do .venv/bin/python -m pytest tests/e2e_live/ -k "f10 or f11 or (f13 and not f13_01) or f14 or f15 or t3_01 or t3_02 or t3_03 or t3_04 or t3_07 or t3_08 or t3_10 or t3_11 or t3_13 or t3_16 or t3_18 or t4_01 or t4_02 or t4_03 or t4_04 or t4_05 or t4_07 or t4_09" -v --tb=short || exit 1; done
   ```
   Result (exit code `0`):
   - Run 1: `76 passed, 146 deselected, 2 warnings in 15.76s`
   - Run 2: `76 passed, 146 deselected, 2 warnings in 16.13s`
   - Run 3: `76 passed, 146 deselected, 2 warnings in 16.57s`

6. **Config Validation & `antigravity.yaml` SHA-256**:
   ```
   .venv/bin/python main.py --validate-config && sha256sum antigravity.yaml
   ```
   Result (exit code `0`):
   - `✅ Configuration valid (/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/config/settings.json, version=2.0.0)`
   - `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml`

---

## 2. Logic Chain

1. From **Observation (Change #1 & Verification #2)**: Distinguishing temporary suppression (`_suppressed_tchiko_resp_refs`) from permanent retirement (`_retired_tchiko_resp_refs`) ensures that a brief turn whose `<tchiko_response>` arrived during silent-turn overlap is suppressed during streaming (preventing `3A` silent leaks) and recovered at `_on_agent_response_done` even after `TchikoAgentEngine._wrapped_complete` strips `<tchiko_response>` from `full_reply` (`probe_r3_2` `2A`/`2B` and `challenge_m3_r3_real_engine.py`), while silent completions retire their own suppressed/engine responses (`3A`, `3A-ii`).
2. From **Observation (Change #2 & Verification #2)**: Scoping `turn_entry["stream"]` and `turn_entry["ack_cancel"]` per speaking turn prevents concurrent silent dispatches and completions from clearing or prematurely finishing an active brief `VoiceStreamSession` (`probe_r3_5`: `fed=['Disk is ', '42% full.']`).
3. From **Observation (Change #3 & Verification #2)**: Recording `spoken_text`/`spoken_resp` on the speaking turn entry and matching duplicate prompts in `_pop_matching_voice_turn_locked` prevents reverse-order completion from popping the wrong turn entry (`probe_r3_3`: both duplicate prompts spoken once each).
4. From **Observation (Change #4 & Verification #2)**: Prioritizing non-brief eviction in `_register_voice_turn_brief_state` preserves active brief turns and their `spoken` state under `_MAX_PENDING_VOICE_TURNS = 8` (`probe_r3_4` `4A`: single spoken brief, while `extra_2` remains capped at `8`).

---

## 3. Caveats

- Because `TchikoAgentEngine.set_tchiko_response_callback` passes only `resp` (without a task ID or prompt, and `tchiko/agent_engine.py` is outside our exclusive write ownership), if an untagged brief turn and a silent turn emit `<tchiko_response>` concurrently on `TchikoAgentEngine`, `engine.last_tchiko_response` reflects the latest engine capture; our silent-turn retirement and empty-reply suppressed-queue fallback minimize misattribution under all observed real-engine and mock schedules.
- No files outside `main.py` and `tests/test_live_direct_action.py` were modified by this worker.

---

## 4. Conclusion

All 4 overlapping-turn Desktop findings from `challenger_m3_r3_1` are fixed in `main.py` and covered by 4 new regression tests in `tests/test_live_direct_action.py`, with clean `py_compile`, `ruff check`, all 7 M3 challenge/stress scripts, 158 Desktop unit tests, 92 M1/M2 regression tests, 3/3 sequential 76-test Desktop E2E runs, `--validate-config`, and unchanged `antigravity.yaml` SHA-256.

---

## 5. Verification Method

Run from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. `.venv/bin/python -m py_compile main.py tests/test_live_direct_action.py && ruff check main.py tests/test_live_direct_action.py`
2. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_deep.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r2_probes.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r2_extra.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/review_m3_r2_stress.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r3_probes.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r3_real_engine.py`
3. `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_mode_speed.py tests/test_desktop_agent.py tests/test_gtk_responsiveness.py tests/test_noca_live.py -v --tb=short`
4. `.venv/bin/python -m pytest tests/test_antigravity_fast_execution.py tests/test_live_config.py tests/test_conversation.py tests/test_voice_engine.py -v --tb=short`
5. `for run in 1 2 3; do .venv/bin/python -m pytest tests/e2e_live/ -k "f10 or f11 or (f13 and not f13_01) or f14 or f15 or t3_01 or t3_02 or t3_03 or t3_04 or t3_07 or t3_08 or t3_10 or t3_11 or t3_13 or t3_16 or t3_18 or t4_01 or t4_02 or t4_03 or t4_04 or t4_05 or t4_07 or t4_09" -v --tb=short || exit 1; done`
6. `.venv/bin/python main.py --validate-config && sha256sum antigravity.yaml`

**Invalidation conditions**: Any failure in `py_compile`, `ruff check`, any of the 7 challenge scripts (`probe_r3_2` `2A`/`2B`, `probe_r3_3`, `probe_r3_4` `4A`–`4C`, `probe_r3_5`, `challenge_m3_r3_real_engine.py`, `3A`–`3D`, `probe_2`), unit/E2E suites, `--validate-config`, or change to `antigravity.yaml` SHA-256 (`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).
