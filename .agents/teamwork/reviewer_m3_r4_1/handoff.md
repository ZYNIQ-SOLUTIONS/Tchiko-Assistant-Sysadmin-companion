# Handoff Report — `reviewer_m3_r4_1` (Hard Handoff)

## Review Summary

**Verdict**: `REQUEST_CHANGES`
**Overall risk assessment**: `HIGH`
**Integrity check**: **CLEAN** — No hardcoded test outputs, dummy/facade implementations, weakened tests, or fabricated logs detected; `antigravity.yaml` SHA-256 remained untouched (`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).

---

## 1. Observation

### Verification Commands (Verbatim Results)
1. **Compile, Lint, Config & `antigravity.yaml` SHA-256**:
   - Command: `.venv/bin/python -m py_compile main.py tests/test_live_direct_action.py && ruff check main.py tests/test_live_direct_action.py && .venv/bin/python main.py --validate-config && sha256sum antigravity.yaml`
   - Exit code: `0`
   - Output:
     - `All checks passed!`
     - `✅ Configuration valid (/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/config/settings.json, version=2.0.0)`
     - `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml`
2. **Desktop Unit Suites (158 tests)**:
   - Command: `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_mode_speed.py tests/test_desktop_agent.py tests/test_gtk_responsiveness.py tests/test_noca_live.py -v --tb=short`
   - Exit code: `0` — `158 passed, 6 subtests passed in 8.42s`.
3. **Full E2E F01–F15 Suite (208 tests)**:
   - Command: `.venv/bin/python -m pytest tests/e2e_live/ -k "not (f16 or t3_19 or t4_10)" -v --tb=short`
   - Exit code: `0` — `208 passed, 14 deselected, 2 warnings in 38.83s`.
4. **3 Consecutive Sequential Runs of 76-Test Desktop E2E Suite**:
   - Attempt 1 (`task-44`):
     - Run 1: `76 passed, 146 deselected, 2 warnings in 16.43s`
     - Run 2: **FAILED** (`1 failed, 75 passed` in `18.36s`):
       ```
       FAILED tests/e2e_live/test_tier1_features.py::test_t1_f11_02_dispatch_latency_under_5ms_p95
       AssertionError: Dispatch p95 too high: 9.582ms
       ```
   - Standalone stability check of `test_t1_f11_02_dispatch_latency_under_5ms_p95` (10 runs): `10/10` passed (`0.37s–0.79s`).
   - Attempt 2 (`task-61`, 3 consecutive runs): `3/3` passed (`76 passed` each, Run 3 in `20.66s`), `antigravity.yaml` SHA-256 unchanged (`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).
5. **Re-run of All 7 Prior Challenge/Stress Scripts (`TCHIKO_LIVE_NOCA=0`)**:
   - Command: `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3.py && ... && /tmp/challenge_m3_r3_real_engine.py`
   - Exit code: `0`. All 7 prior scripts passed (`probe_r3_2` `2A`/`2B` spoke `['Disk is 42% full.']` / `['CPU is at 12%.']`, `probe_r3_3` spoke both duplicate turns once each, `probe_r3_4` `4A`–`4C` passed, `probe_r3_5` `fed=['Disk is ', '42% full.'], cancelled=[]`, `challenge_m3_r3_real_engine.py` T1-first `spoken=['Disk is 42% full.']`).

### New Adversarial Reproductions (`/tmp/review_m3_r4_real_engine_flip.py`, `/tmp/review_m3_r4_adversarial.py`)

| Probe | Scenario | Observed Output | Expected Output | Status |
|---|---|---|---|---|
| Real `TchikoAgentEngine` + `TchikoAssistantWindow` (`review_m3_r4_real_engine_flip.py`) | Brief Turn 1 + Silent Turn 2, **Turn 2 finishes FIRST** (common fast-command case) | `done_prompts=['restart nginx service', 'give me a brief on disk usage'], spoken=[]` | `spoken=['Disk is 42% full.']` | **FAIL [HIGH]** |
| `ADVERSARIAL 1A` (`review_m3_r4_adversarial.py`) | Brief (T1) + Silent (T2), T2 emits `<tchiko_response>` before T1, T1 finishes first (tag-only stripped) | `spoken=['Nginx restarted.']` | `spoken=['Disk is 42% full.']` | **FAIL [HIGH]** |
| `ADVERSARIAL 1B` (`review_m3_r4_adversarial.py`) | Same emission order, T2 finishes first (tag-only stripped), then T1 finishes | `spoken=['Memory ok.']` | `spoken=['CPU is 12%.']` | **FAIL [HIGH]** |
| `ADVERSARIAL 2` (`review_m3_r4_adversarial.py`) | Brief T1 has tag+body, Silent T2 emits `<tchiko_response>` before T1 finishes (`reply_stripped` non-empty) | `spoken=['Nginx restarted.']` | `spoken=['Disk is 42% full.']` | **FAIL [HIGH]** |
| `ADVERSARIAL 3` (`review_m3_r4_adversarial.py`) | Silent T1 precedes Brief T2 (`_voice_turns=[T1, T2]`), T1 emits `<tchiko_response>` first | `spoken=['Nginx restarted silently.']` | `spoken=['Disk is 42% full.']` | **FAIL [MEDIUM]** |
| `ADVERSARIAL 4` (`review_m3_r4_adversarial.py`) | Duplicate brief prompts, T2 speaks tag, T1 finishes first with plain/stripped body | `spoken=['Disk is 42% full (turn 2).']` (T1 dropped) | Both T2 and T1 spoken | **FAIL [MEDIUM]** |
| `ADVERSARIAL 5` (`review_m3_r4_adversarial.py`) | Brief T1 streaming (`stream_tts=True, prefer_tchiko_response_tag=False`), concurrent Silent T2 calls `on_token` | `fed=['Disk is ', '[SILENT: nginx restarted] ', '42% full.']` | `fed=['Disk is ', '42% full.']` | **FAIL [MEDIUM]** |

### Exact Source Locations of Findings

1. **`[HIGH]` Overlapping brief + silent turns still lose briefs or speak silent `<tchiko_response>` as the brief (`main.py:1574-1589, 1691-1721` + `tchiko/agent_engine.py:634-638, 715`)**:
   - **Real-engine T2-first drop (`review_m3_r4_real_engine_flip.py`)**: In `tchiko/agent_engine.py:636`, `_wrapped_complete` checks `if parsed_resp is not None and self.last_tchiko_response is None:`. When Silent Turn 2 finishes first and captures `resp_2` into shared `self.last_tchiko_response`, Brief Turn 1's `_wrapped_complete` sees `self.last_tchiko_response is not None`, skips `_capture_tchiko_response(parsed_resp)`, and strips `<tchiko_response>` (`agent_engine.py:638`), leaving `spoken=[]` in `main.py`.
   - **Tag+body silent hijacking (`ADVERSARIAL 2`, `main.py:1712-1714`)**: When T1 has `<tchiko_response>Disk is 42% full.</tchiko_response>\n/dev/sda1 is at 42%.` (stripped to non-empty `reply_stripped`) and Silent T2 emits `resp_s` (`"Nginx restarted."`) before T1 finishes, `main.py:1707` (`if not reply_stripped ...`) is skipped and `main.py:1712` (`if chosen_tagged is None and engine_resp is not None and not any(r is engine_resp for r in retired):`) selects `engine_resp` (`resp_s`, Turn 2's silent response!) instead of `resp_b` (`suppressed[0]`). Even if T1 had no `<tchiko_response>` tag at all, T1 steals T2's suppressed `resp_s`.
   - **Out-of-order emission misattribution (`ADVERSARIAL 1A`/`1B`, `main.py:1691-1711`)**: When T2 emits its `<tchiko_response>` before T1 emits its `<tchiko_response>` (`suppressed = [resp_s, resp_b]`, `engine_resp = resp_b`):
     - If T1 completes first (`1A`), `main.py:1707-1708` assumes FIFO emission (`suppressed.popleft()`) and speaks `resp_s` (`"Nginx restarted."`) for T1.
     - If T2 completes first (`1B`), `main.py:1692-1695` retires `engine_resp` (`resp_b`, T1's brief response!), leaving `resp_s` (`"Memory ok."`) in `suppressed` for T1 to speak.

2. **`[MEDIUM]` Concurrent silent turn `on_token` feeds into active brief `VoiceStreamSession` (`main.py:1156, 1627-1635` + `tchiko/assistant_window.py:1329-1335`)**:
   - `_on_agent_response_token(self, _tid: int, token: str, from_voice: bool)` reads `self._active_voice_stream` unconditionally without checking which turn owns the stream. Although `TchikoAssistantWindow.submit_live_prompt_off_gtk` (`tchiko/assistant_window.py:1332`) already passes its task `_id` to `on_response_token(_id, tok, _fv)`, `submit_live_prompt_off_gtk` returns `None` (`main.py:1140`), `main.py:1156` passes hardcoded `0`, and `_on_agent_response_token` ignores `_tid` (`ADVERSARIAL 5`: silent turn tokens injected into brief TTS stream).

3. **`[MEDIUM]` Silent Turn 1 preceding Brief Turn 2 leaks silent speech and drops Brief Turn 2 (`main.py:1574-1608`)**:
   - `_on_tchiko_response_ready` checks `active_turn = turns[-1]` without per-turn callback/ID attribution (`ADVERSARIAL 3`). When Silent T1 emits `<tchiko_response>` while Brief T2 is `turns[-1]`, `main.py` speaks T1's silent response and marks T2 `spoken=True`, causing T2's actual brief to be dropped at `main.py:1748`.

4. **`[MEDIUM]` Duplicate brief prompts swap/drop when Turn 1 completes first without tag (`main.py:1544-1557`)**:
   - When two identical `"give me a brief on disk usage"` turns are in flight and Turn 2 speaks `<tchiko_response>` (`Turn 2["spoken_resp"] = resp_2`), if Turn 1 completes first with plain text (or stripped tag when `engine.last_tchiko_response` was `resp_2`), `_pop_matching_voice_turn_locked` (`main.py:1546`) matches `turns[1]["spoken_resp"] is engine_resp` and pops Turn 2 (`spoken=True`) for Turn 1, dropping Turn 1 (`ADVERSARIAL 4`).

5. **`[LOW]` Intermittent >5ms p95 spike in `test_t1_f11_02_dispatch_latency_under_5ms_p95` (`main.py:913-926`, `tests/e2e_live/test_tier1_features.py:1337-1348`)**:
   - Observed once in Run 2 of Attempt 1 (`9.582ms > 5.0ms`; passed Run 1, passed 3/3 in Attempt 2, passed 10/10 standalone). In the 40-iteration tight loop, `dispatched.wait()` unblocks inside `submit_inline_prompt` before the worker completes `show_speech_bubble` and returns to `_StandbyDispatchPool._idle` (`prewarm=2`), occasionally triggering fresh thread creation / OS scheduler jitter. (Pre-existing standby pool behavior, not introduced by `worker_m3_r4_desktop`.)

---

## 2. Logic Chain

1. **Iteration 3 targeted fixes verified**: Re-running all 7 prior scripts (`challenge_m3.py` .. `challenge_m3_r3_real_engine.py`), 158 unit tests, 208 F01–F15 E2E tests, and 3/3 sequential 76-test E2E runs confirms `worker_m3_r4_desktop` resolved all 4 specific probes from `challenger_m3_r3_1` (`probe_r3_2` `2A`/`2B`, `probe_r3_3`, `probe_r3_4` `4A`, `probe_r3_5`, `challenge_m3_r3_real_engine.py` T1-first) with zero regressions to guardrails, early-start, `VirtualRedCursor`, or non-Live chat.
2. **Why `REQUEST_CHANGES` is required**:
   - First, even within `main.py` alone, `ADVERSARIAL 2` (`main.py:1712`) actively misattributes a later silent turn's suppressed `engine_resp` to an earlier brief turn whose `reply_stripped` is non-empty, speaking `"Nginx restarted."` instead of the disk brief.
   - Second, `review_m3_r4_real_engine_flip.py` and `ADVERSARIAL 1A`/`1B`/`3`/`4`/`5` prove that heuristic guessing in `main.py` (`_suppressed_tchiko_resp_refs`, `turns[-1]`, global `engine.last_tchiko_response`, ignored `_tid` in `_on_agent_response_token`) fundamentally breaks when the faster silent turn emits or finishes before the slower brief turn on real `TchikoAgentEngine` + `TchikoAssistantWindow` (`spoken=[]` or wrong turn's response spoken or silent tokens fed into TTS stream).
   - As both `challenger_m3_r3_1` (`handoff.md:82-85`) and `worker_m3_r4_desktop` (`handoff.md:95`) noted, `tchiko/agent_engine.py` and `tchiko/assistant_window.py` are M3-owned files (`PROJECT.md:58`) whose shared `self.last_tchiko_response` / unattributed `_tchiko_response_cb(resp)` / `-> None` `submit_live_prompt_off_gtk` prevent `main.py` from reliably attributing `<tchiko_response>` and `on_token` per turn.

### Verified Claims (`worker_m3_r4_desktop/handoff.md`)
- `py_compile` & `ruff check` pass → **PASS**
- `--validate-config` & `antigravity.yaml` SHA-256 `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2` → **PASS**
- 158 Desktop unit tests pass → **PASS** (`158 passed, 6 subtests passed in 8.42s`)
- 208 E2E F01–F15 tests pass → **PASS** (`208 passed, 14 deselected in 38.83s`)
- 7 prior `/tmp/` challenge scripts pass → **PASS**
- 3 consecutive sequential 76-test Desktop E2E runs pass → **PASS with flake observation** (Attempt 1 Run 2 hit `9.582ms` in `test_t1_f11_02_dispatch_latency_under_5ms_p95`; Attempt 2 passed 3/3; standalone passed 10/10)
- Claim that overlapping brief + silent turns recover `<tchiko_response>` under real `TchikoAgentEngine` → **PARTIAL / FAIL on T2-first & T2-emits-first schedules** (`review_m3_r4_real_engine_flip.py`: `spoken=[]`; `ADVERSARIAL 1A`/`1B`/`2`: speaks silent turn's response)

### Coverage Gaps
- Real live audio / GPU STT & real `agy` process execution (mocked/local engine hooks used per M3 test harness design; M4 covers real `agy` benchmarks).

---

## 3. Caveats

- All adversarial scripts created during this review were placed strictly in `/tmp/` (`/tmp/review_m3_r4_adversarial.py`, `/tmp/review_m3_r4_real_engine_flip.py`). No repository files were modified.
- `worker_m3_r4_desktop` was restricted to `main.py` and `tests/test_live_direct_action.py`; fixing Findings 1 (real-engine T2-first), 2, 3, and 4 cleanly requires unlocking `tchiko/agent_engine.py` and `tchiko/assistant_window.py` (both in M3 scope per `PROJECT.md:58`) so each dispatched turn carries its own `turn_id` / per-turn callbacks (`on_tchiko_response`, `on_token`, `on_complete`) rather than relying on shared `engine.last_tchiko_response` and heuristics in `main.py`.

---

## 4. Conclusion

**Verdict: `REQUEST_CHANGES`**

`worker_m3_r4_desktop`'s Iteration 4 changes fix all 4 specific probes from `challenger_m3_r3_1` cleanly with zero regressions to guardrails, early-start, `VirtualRedCursor`, or non-Live chat, **but** fail under realistic overlapping brief + silent schedules:
1. **`[HIGH]`** Under real `TchikoAgentEngine` + `TchikoAssistantWindow`, when a faster silent turn finishes before an overlapping brief turn (`review_m3_r4_real_engine_flip.py`), the brief is completely lost (`spoken=[]`). Additionally, when a silent turn emits `<tchiko_response>` while a brief turn is active (`ADVERSARIAL 1A`/`1B`/`2`), `main.py:1691-1721` speaks the silent turn's response as the brief.
2. **`[MEDIUM]`** Concurrent silent turn `on_token` feeds into an active brief `VoiceStreamSession` (`main.py:1627-1635`, `ADVERSARIAL 5`); silent Turn 1 + brief Turn 2 leaks silent speech and drops the brief (`main.py:1574-1608`, `ADVERSARIAL 3`); duplicate brief prompts swap/drop when Turn 1 finishes first without a tag (`main.py:1545`, `ADVERSARIAL 4`).

**Recommended fix direction (expand M3 Desktop worker scope to include `tchiko/agent_engine.py` and `tchiko/assistant_window.py` alongside `main.py`)**:
1. In `tchiko/agent_engine.py`: replace global `self.last_tchiko_response` / `_capture_tchiko_response` attribution during concurrent turns with task-local `captured_resp` inside `_worker()` / `_handle_prompt` (passing `on_tchiko_response` per `process_prompt_async` call or passing `(task_id, resp)` so `last_tchiko_response` from Turn 2 cannot block `_wrapped_complete` of Turn 1 at `agent_engine.py:636` or overwrite Turn 1's response).
2. In `tchiko/assistant_window.py` + `main.py`: pass/bind a per-turn callback or `turn_id` through `submit_live_prompt_off_gtk` (`on_response_token` / `on_response_done` / `on_tchiko_response`) so `main.py` attributes `<tchiko_response>`, streaming tokens (`_on_agent_response_token`), and completions (`_on_agent_response_done`) strictly by turn identity rather than heuristic queue guessing, and only feeds `_active_voice_stream` for the owning speaking turn.

---

## 5. Verification Method

Run from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. Reproduce the failing real-engine and adversarial cases:
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/review_m3_r4_real_engine_flip.py`
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/review_m3_r4_adversarial.py`
2. Re-run all verification commands:
   - `.venv/bin/python -m py_compile main.py tests/test_live_direct_action.py && ruff check main.py tests/test_live_direct_action.py`
   - `.venv/bin/python main.py --validate-config && sha256sum antigravity.yaml`
   - `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_mode_speed.py tests/test_desktop_agent.py tests/test_gtk_responsiveness.py tests/test_noca_live.py -v --tb=short`
   - `.venv/bin/python -m pytest tests/e2e_live/ -k "not (f16 or t3_19 or t4_10)" -v --tb=short`
   - `for run in 1 2 3; do .venv/bin/python -m pytest tests/e2e_live/ -k "f10 or f11 or (f13 and not f13_01) or f14 or f15 or t3_01 or t3_02 or t3_03 or t3_04 or t3_07 or t3_08 or t3_10 or t3_11 or t3_13 or t3_16 or t3_18 or t4_01 or t4_02 or t4_03 or t4_04 or t4_05 or t4_07 or t4_09" -v --tb=short || exit 1; done`

**Invalidation conditions**: Fix is verified when `review_m3_r4_real_engine_flip.py` outputs `spoken=['Disk is 42% full.']`, `review_m3_r4_adversarial.py` passes all 5 cases (`1A`=`['Disk is 42% full.']`, `1B`=`['CPU is 12%.']`, `2`=`['Disk is 42% full.']`, `3`=`['Disk is 42% full.']`, `4` speaks both turns once each, `5` feeds only `['Disk is ', '42% full.']`), all prior 7 challenge scripts + 158+ unit tests + 208 E2E tests + 3x sequential 76-test E2E runs pass, and `antigravity.yaml` SHA-256 remains `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.
