# Handoff Report — `challenger_m3_r4_1` (Hard Handoff)

**Verdict: `REQUEST_CHANGES`**

## 1. Observation

### Baseline, Existing Stress Scripts & Regression Suites (Verbatim Results)
1. **Re-run of all 7 existing challenge/stress scripts (`TCHIKO_LIVE_NOCA=0`)**:
   ```
   TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_deep.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r2_probes.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r2_extra.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/review_m3_r2_stress.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r3_probes.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r3_real_engine.py
   ```
   Exit code: `0`. Key outputs:
   - `TEST 5`: `Caller unblock ms: p50=1.278, p95=2.613, max=4.524`; `E2E -> process_prompt_async ms: p50=0.223, p95=0.662, max=1.397`
   - `PROBE 2`: `T4-09 race with 3ms pre-submit jitter: raced_failures=0/10 (prompts_seen=['check kernel logs', 'check memory pressure'])`
   - `PROBE 3`: `3A`–`3D` all passed
   - `review_m3_r2_stress.py`: `PASS test_standby_pool_stress (burst p95=1.361ms)`, `ALL STRESS TESTS PASSED`
   - `PROBE R3-1`: `1A: 60-thread burst submit_handover completed=60, p95=14.309ms, max=14.827ms`; `1B: 500ms slow blocking mock caller p95=1.607ms, max=5.511ms (<5ms PASS)`; `1C` & `1D` passed (`0 post-shutdown executions`)
   - `PROBE R3-2`: `Case 2A`: `spoken=['Disk is 42% full.']`; `Case 2B`: `spoken=['CPU is at 12%.']`
   - `PROBE R3-3`: `spoken=['Disk is 42% full (turn 2).', 'Disk is 41% full (turn 1).']`
   - `PROBE R3-4`: `4A`: `spoken=['Disk is 42% full.']`; `4B` & `4C` passed
   - `PROBE R3-5`: `fed=['Disk is ', '42% full.'], cancelled=[]`
   - `challenge_m3_r3_real_engine.py`: `done_prompts=['give me a brief on disk usage', 'restart nginx service'], spoken=['Disk is 42% full.']`

2. **Desktop Unit Suites (158 tests)**:
   ```
   .venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_mode_speed.py tests/test_desktop_agent.py tests/test_gtk_responsiveness.py tests/test_noca_live.py -v --tb=short
   ```
   Exit code: `0`. Output: `158 passed, 6 subtests passed in 8.86s`.

3. **E2E `test_t1_f11_02` + `test_t4_09` (3 consecutive runs)**:
   ```
   for i in 1 2 3; do .venv/bin/python -m pytest tests/e2e_live/ -k "test_t1_f11_02 or test_t4_09" -v --tb=short || exit 1; done
   ```
   Exit code: `0`. Output: 3/3 passed (`2 passed, 220 deselected` in `0.95s`, `0.78s`, `0.93s`).

4. **`antigravity.yaml` SHA-256**:
   ```
   sha256sum antigravity.yaml
   ```
   Output: `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml` (exact match).

---

### New Iteration 4 Adversarial Probes (`/tmp/challenge_m3_r4_probes.py`)

Command: `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r4_probes.py` (Exit code: `1`, 11 failures across 3 distinct defect classes):

| Probe | Scenario | Verbatim Output | Status |
|---|---|---|---|
| `R4-1` (`1A`) | 4 interleaved turns (`T1 brief -> T2 silent -> T3 brief -> T4 silent`), `T1` & `T3` emit `<tchiko_response>`, `T3` finishes first (stripped `""`) | `1A (4-turn interleaved, T3 finishes first): after_T3=['Disk is 42% full.'], final=['Disk is 42% full.', 'CPU is at 12%.']` | **FAIL [HIGH]** (`T3` spoke `T1`'s brief) |
| `R4-1` (`1B`) | `T1 brief` emits suppressed `resp1`, `T2 silent` finishes first with `""` | `1B (T2 silent finishes with '' before T1 brief): spoken=[]` | **FAIL [HIGH]** (`T1` brief killed) |
| `R4-1` (`1C`) | `T1 brief` + `T2 silent`; `T2` emits `<tchiko_response>Nginx restarted.</tchiko_response>` before `T1` finishes with body text | `1C (T2 silent emits tag before T1 brief finishes): spoken=['Nginx restarted.']` | **FAIL [HIGH]** (silent `<tchiko_response>` leaked) |
| `R4-1` (`1D`) | 3 interleaved turns (`T1 brief -> T2 silent -> T3 brief`); `T2 silent` emits `<tchiko_response>` while `T3 brief` is `turns[-1]` | `1D (brief -> silent -> brief, silent emits tag): spoken=['Nginx restarted.', 'Disk is 42% full.']` | **FAIL [HIGH]** (silent leaked + `T3` brief lost) |
| `R4-1` (`1E-i`) | Real `TchikoAgentEngine` + `TchikoAssistantWindow` + `TchikoApplication`, 4 interleaved turns (`T2->T3->T4->T1`), `_wrapped_complete` path | `1E-i (real engine _wrapped_complete T2->T3->T4->T1): done=['restart nginx', 'give me a brief on cpu usage', 'check memory', 'give me a brief on disk usage'], spoken=[]` | **FAIL [HIGH]** (both brief replies lost) |
| `R4-1` (`1E-ii`) | Real `TchikoAgentEngine` + `TchikoResponseStreamFilter`, 4 interleaved turns (`T1->T3->T2->T4`) | `1E-ii (real engine stream filter T1->T3->T2->T4): spoken=['Disk is 42% full.', 'CPU is at 12%.']` | **PASS** |
| `R4-1` (`1E-iii`) | Real `TchikoAgentEngine` + `TchikoResponseStreamFilter`, 3 interleaved turns (`T1 brief -> T2 silent -> T3 brief`), order `T2->T3->T1` | `1E-iii (real engine stream filter 3-turn T2->T3->T1): done=['restart nginx', 'give me a brief on cpu usage', 'give me a brief on disk usage'], spoken=['Nginx restarted.', 'Disk is 42% full.']` | **FAIL [HIGH]** (silent `<tchiko_response>` leaked & `T3` brief lost) |
| `R4-2` (`2A`) | `VoiceStreamSession` active on `T1 brief`; `T2 silent` emits tokens and completes | `2A (silent tokens during brief stream): s1.fed=['Disk ', '[SILENT_TOKEN]', '42% full.'], cancelled=False, finished=True` | **FAIL [MEDIUM]** (silent turn tokens fed into brief stream) |
| `R4-2` (`2B`) | `T1 brief` (`s1`) superseded by `T2 brief` (`s2`); `T1` emits late tokens and completes | `2B (old brief completes over new brief): s2.fed=['[OLD_BRIEF_TOKEN]', 'CPU 12%.'], s2_active_after_t1=True, s2_fin_after_t1=False, s2_canc_after_t1=False` | **FAIL [MEDIUM]** (old brief turn tokens fed into new brief stream) |
| `R4-2` (`2C`) | 2 concurrent threads racing `start_stream_session` | `2C (concurrent brief stream race): active=S1, uncancelled=['S1']` | **PASS** (1 active, 1 cancelled) |
| `R4-3` (`3A`, `3B`, `3D`) | Duplicate identical brief prompts (in-order stripped `""`, out-of-order stripped `""`, empty no-tag) | `3A: spoken=['Disk 41% (T1).', 'Disk 42% (T2).']`; `3B: spoken=['Disk 41% (T1).', 'Disk 42% (T2).']`; `3D: spoken=[], turns=[], brief_req=False` | **PASS** |
| `R4-3` (`3C`) | Duplicate brief prompts: `T2` speaks via `<tchiko_response>`, `T1` finishes first with untagged body `"Disk 41% details (T1)."` | `3C (duplicate T2 tagged, T1 untagged finishes first): spoken=['Disk 42% (T2).']` | **FAIL [MEDIUM]** (`T1` untagged brief dropped) |
| `R4-4` (`4A`, `4B`, `4C`) | Eviction stress > `_MAX_PENDING_VOICE_TURNS = 8` (10 silent + 2 brief; 9 brief + 1 silent; 12 concurrent threaded turns) | `4A: spoken=['Disk 42%.', 'CPU 12%.'], turns=[], brief_req=False`; `4B: remaining=['give me a brief 1', 'give me a brief 4', ..., 'silent cmd 1']`; `4C: errors=[], spoken=['Brief 0.', 'Brief 3.', 'Brief 9.', 'Brief 6.'], leftover_turns=0` | **PASS** |

---

### Exact Source Locations of Reproduced Defects

1. **`main.py:1574-1601, 1691-1721` & `tchiko/agent_engine.py:635-638`** (Interleaved-turn silent `<tchiko_response>` leak, cross-turn brief swap, and brief suppression):
   - **`main.py:1575`** attributes any `_on_tchiko_response_ready(resp)` call to `active_turn = turns[-1]`. In `1D` / `1E-iii` (`brief -> silent -> brief`), when Silent Turn 2 emits `<tchiko_response>Nginx restarted.</tchiko_response>` while Brief Turn 3 is `turns[-1]`, `_on_tchiko_response_ready` speaks Silent Turn 2's response immediately and sets `T3["spoken"] = True`, dropping `T3`'s real brief.
   - **`main.py:1707-1710`**: When 2 brief turns have suppressed tags (`suppressed = [resp1, resp3]`, `engine_resp = resp3`) and `T3` completes first with tag-only stripped `""`, `suppressed.popleft()` pops `resp1` instead of `resp3`, speaking `T1`'s brief during `T3` (`1A`).
   - **`main.py:1691-1695`**: When `T1(brief)` has suppressed `resp1` (`engine_resp is resp1`) and `T2(silent)` finishes first with `""`, `any(r is engine_resp for r in suppressed)` is `True` and retires `resp1`, causing `T1` to speak `[]` (`1B`).
   - **`main.py:1712-1714`**: When `T2(silent)` emits `resp_s` into `suppressed` (`engine.last_tchiko_response = resp_s`) and `T1(brief)` completes first with untagged/body text, `chosen_tagged` falls back to `engine_resp` (`resp_s`), speaking Silent Turn 2's `<tchiko_response>` (`1C`).
   - **`tchiko/agent_engine.py:635-638`**: `TchikoAgentEngine` allows up to 4 concurrent tasks (`_task_semaphore`), yet `_wrapped_complete` checks `if parsed_resp is not None and self.last_tchiko_response is None:`. Once Silent Turn 2 sets `self.last_tchiko_response`, concurrent Brief Turns 1 & 3 skip `_capture_tchiko_response` and have `<tchiko_response>` stripped to `""`, producing `spoken=[]` (`1E-i`).

2. **`main.py:1627-1634` & `tchiko/assistant_window.py:1329-1332`** (`VoiceStreamSession` token cross-leakage):
   - `_on_agent_response_token(self, _tid: int, token: str, from_voice: bool)` ignores `_tid` and unconditionally feeds `self._active_voice_stream.feed(token)`. Under concurrent silent turns (`2A`) or superseded old brief turns (`2B`), tokens from non-owning turns leak directly into the active brief `VoiceStreamSession`.

3. **`main.py:1544-1547`** (Duplicate brief prompt misattribution on untagged reply):
   - In `_pop_matching_voice_turn_locked`, when duplicate brief prompts (`T1`, `T2`) overlap and `T2` has already spoken via `<tchiko_response>` (`T2["spoken_resp"] is engine_resp`), `T1` finishing first with untagged body text (`"Disk 41% details (T1)."`) matches `turns[idx].get("spoken_resp") is engine_resp` on `T2`, popping `T2` (`already_spoken=True`) and dropping `T1`'s response (`3C`).

---

## 2. Logic Chain

1. All 7 prior stress scripts, 158 unit tests, 3x E2E checks (`test_t1_f11_02`, `test_t4_09`), and `antigravity.yaml` SHA-256 verification passed, confirming zero regressions on previously tested Iteration 1–3 scenarios (including `4A` cap eviction and `3A`/`3B` single-pair duplicate stripping).
2. However, the Iteration 4 implementation in `main.py` still correlates asynchronous `<tchiko_response>` callbacks, `on_token` streams, and `on_complete` completions using shared global state (`turns[-1]`, `engine.last_tchiko_response`, `_suppressed_tchiko_resp_refs` deque order, `_active_voice_stream`, and `prompt`-string matching) rather than per-turn identity (`turn_id` / per-turn closures).
3. As empirically reproduced in `/tmp/challenge_m3_r4_probes.py`, 3+ interleaved turns (`brief -> silent -> brief -> silent` / `brief -> silent -> brief`), concurrent token streaming, and mixed tagged/untagged duplicate prompts break these heuristic correlations—causing silent `<tchiko_response>` leakage (`1C`, `1D`, `1E-iii`), lost or swapped briefs (`1A`, `1B`, `1D`, `1E-i`, `1E-iii`, `3C`), and cross-turn token injection into `VoiceStreamSession` (`2A`, `2B`).

---

## 3. Caveats

- No repository files were modified by this challenger; only `/tmp/challenge_m3_r4_probes.py` was created. `antigravity.yaml` SHA-256 remained `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.
- Note on Finding 1 (`1E-i` specifically): `tchiko/agent_engine.py` was outside `worker_m3_r4_desktop`'s M3 exclusive write ownership (`main.py`, `tests/test_live_direct_action.py`), so fixing `agent_engine.py:636` (and adding per-turn `on_tchiko_response` / `turn_id` attribution across `agent_engine.py` + `assistant_window.py` + `main.py`) may require orchestrator permission or cross-file coordination.

---

## 4. Conclusion

**Verdict: `REQUEST_CHANGES`**

Before M3 Desktop sign-off, address the 3 empirically reproduced concurrency bugs:
1. **`[HIGH]` Per-turn `<tchiko_response>` attribution (`main.py:1560-1758`, and `tchiko/agent_engine.py:635-638` / `tchiko/assistant_window.py` if authorized)**: Replace global `turns[-1]` + `last_tchiko_response` + `suppressed` deque guessing with per-turn attribution (e.g., pass per-turn `on_tchiko_response` / `turn_id` or `contextvars` through `process_prompt_async` and capture `parsed_resp` per-turn in `_wrapped_complete` regardless of other concurrent tasks) so silent `<tchiko_response>` tags never leak and brief `<tchiko_response>` tags are never dropped or swapped across 3+ interleaved turns (`1A`–`1E`).
2. **`[MEDIUM]` Per-turn `VoiceStreamSession` token routing (`main.py:1627-1634`, `tchiko/assistant_window.py:1329-1332`)**: Route `_on_agent_response_token(tid, token, from_voice)` by `tid` (matching the owning turn's `stream`) rather than feeding `self._active_voice_stream` blindly, preventing silent turns (`2A`) and superseded brief turns (`2B`) from injecting tokens into an active `VoiceStreamSession`.
3. **`[MEDIUM]` Per-turn completion matching for duplicate prompts (`main.py:1521-1558`)**: Bind completion callbacks by `tid` / turn entry (or guard `spoken_resp is engine_resp` matching so an untagged non-empty reply never pops an already-spoken tagged duplicate turn `3C`).

---

## 5. Verification Method

Run from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. Reproduce the Iteration 4 adversarial failures:
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r4_probes.py`
2. Re-run all 7 prior stress scripts, Desktop unit suites, E2E checks, and `antigravity.yaml` SHA-256:
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_deep.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r2_probes.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r2_extra.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/review_m3_r2_stress.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r3_probes.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r3_real_engine.py`
   - `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_mode_speed.py tests/test_desktop_agent.py tests/test_gtk_responsiveness.py tests/test_noca_live.py -v --tb=short`
   - `for i in 1 2 3; do .venv/bin/python -m pytest tests/e2e_live/ -k "test_t1_f11_02 or test_t4_09" -v --tb=short || exit 1; done`
   - `sha256sum antigravity.yaml` (must equal `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).

**Invalidation conditions**: M3 Desktop Polish can be approved once `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r4_probes.py` exits `0` (`ALL R4 PROBES PASSED`) alongside all 7 prior stress scripts, 158+ Desktop unit tests, 3x `test_t1_f11_02` + `test_t4_09`, and unchanged `antigravity.yaml` SHA-256.
