# Soft Handoff — `teamwork_preview_orchestrator_3` (Generation 3 → Generation 4)

**Handoff Type:** Soft (Succession at 16/16 spawns)  
**Timestamp:** `2026-12-26T10:07:30Z`  
**Parent Conversation ID (PASS THROUGH TO GEN 4):** `c608378d-d1ae-441d-a2e7-32f660d1ab85`  
**Predecessor:** `teamwork_preview_orchestrator_2`  
**Successor:** `teamwork_preview_orchestrator_4` (working dir: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_orchestrator_4`)

---

## Milestone State

| Milestone | Scope | Status | Evidence |
|---|---|---|---|
| **E2E Suite** | 222 4-tier E2E tests (`tests/e2e_live/`) | **DONE** | `TEST_READY.md` |
| **M1** | STT, VAD, Coalescing & Probe Cache | **DONE** (Wave 1 Gate PASS) | `reviewer_w1_r2_1` APPROVE, `challenger_w1_r2_1` APPROVE, `auditor_w1_r2_1` CLEAN |
| **M2** | Warm Antigravity, `live_direct`, Config Isolation | **DONE** (Wave 1 Gate PASS) | `reviewer_w1_r2_2` APPROVE, `challenger_w1_r2_2` APPROVE, `auditor_w1_r2_1` CLEAN |
| **M3 — RC Parity** | `tchiko/remote/service.py`, `tests/test_remote_live_fast_path.py` | **APPROVED** (Gate Iter 3 PASS) | `worker_m3_r3_remote/handoff.md`, `reviewer_m3_r3_2` **APPROVE**, `challenger_m3_r3_2` **APPROVE**, `auditor_m3_r3_1` **CLEAN** |
| **M3 — Desktop/Cursor/GTK** | `main.py`, `tchiko/live_mode.py`, `tchiko/assistant_window.py`, `tchiko/desktop_agent.py`, `tchiko/virtual_cursor.py` | **IN_PROGRESS** (Iter 4 fixes verified; 3 remaining interleaved-turn attribution bugs need `main.py` + `agent_engine.py` + `assistant_window.py`) | `worker_m3_r2`, `worker_m3_r3_desktop`, `worker_m3_r4_desktop`, `reviewer_m3_r4_1` **REQUEST_CHANGES**, `challenger_m3_r4_1` **REQUEST_CHANGES** |
| **M4** | Reproducible Benchmark (`benchmarks/bench_live_mode_e2e.py`) & Written Audit Report (`docs/LIVE_MODE_LATENCY_AUDIT.md`) | **PLANNED** | `PROJECT.md` |
| **M5** | Final Milestone: Sequential 100% E2E Tiers 1–4 + Tier 5 Adversarial Hardening (2 Challengers) + Full Regression Suites + `py_compile` + `antigravity.yaml` intact | **PLANNED** | `PROJECT.md`, `ORIGINAL_REQUEST.md` |

---

## Active Subagents
None — all 16 subagents spawned by Generation 3 have completed and delivered their `handoff.md` reports. Heartbeat cron `bdf81517-8ae4-45a0-939f-4a9cce50c9e4/task-20` has been killed (`manage_task(Action="list")` confirmed 0 running tasks).

---

## Key Decisions & Verified State Entering Generation 4

1. **What Is Already Solid & Approved in M3**:
   - **Remote Control (`tchiko/remote/service.py`)**: 100% approved in Gate Iteration 3 (`reviewer_m3_r3_2` APPROVE, `challenger_m3_r3_2` APPROVE, `auditor_m3_r3_1` CLEAN). Zero `_confirmed_destructive` leaks, zero `_busy` TOCTOU, 39/39 RC unit + 32/32 RC E2E passing. **Do NOT modify `tchiko/remote/service.py`.**
   - **Desktop Baseline & Iter 1–3 Fixes**:
     - `confirm_destructive()` scoping in `_run_matched_live_desktop` (`da._confirmed_destructive = False` on supersede/exception) — verified.
     - `submit_live_prompt_off_gtk` FIFO ordering inside `_task_seq_lock` & `_destroyed` guards (`tchiko/assistant_window.py`) — verified.
     - `VirtualRedCursor` `_destroyed` guard & synchronous main-thread cleanup (`tchiko/virtual_cursor.py`) — verified.
     - `_StandbyDispatchPool` atomic `_dispatch()`, `shutdown()` in-flight join, and `submit_handover()` (`main.py`) — verified (`probe_2` 0/10 failures, `T1-F11-06` non-blocking `<5ms` p95, `0` post-shutdown executions).
     - All 7 prior `/tmp/` stress scripts, 158 Desktop unit tests (`+ 6 subtests`), 208/208 E2E F01–F15 tests, and `antigravity.yaml` SHA-256 (`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`) passed in Iteration 4.

2. **Pending Defects Requiring M3 Iteration 5 (`worker_m3_r5_desktop`)**:
   Both `reviewer_m3_r4_1` and `challenger_m3_r4_1` independently converged on why `main.py` heuristic attribution failed `/tmp/challenge_m3_r4_probes.py`, `/tmp/review_m3_r4_real_engine_flip.py`, and `/tmp/review_m3_r4_adversarial.py`:
   - **`[HIGH]` Interleaved-turn `<tchiko_response>` leak, swap, & real-engine drop (`main.py:1560-1758`, `tchiko/agent_engine.py:634-638, 715`)**:
     - In `tchiko/agent_engine.py:636`, `_wrapped_complete` checks `if parsed_resp is not None and self.last_tchiko_response is None:`. When a faster silent Turn 2 finishes first and populates `self.last_tchiko_response`, overlapping brief Turn 1 skips `_capture_tchiko_response` and strips `<tchiko_response>`, leaving `spoken=[]` (`review_m3_r4_real_engine_flip.py`, `1E-i`).
     - In `main.py:1575, 1691-1721`, attributing `_on_tchiko_response_ready(resp)` to `turns[-1]` and pulling from shared `suppressed` / `engine.last_tchiko_response` causes silent tags to leak (`1C`, `1D`, `1E-iii`, `ADVERSARIAL 1A`/`1B`/`2`/`3`) or brief turns to be dropped/swapped (`1A`, `1B`).
   - **`[MEDIUM]` `VoiceStreamSession` token cross-leakage (`main.py:1627-1635`, `tchiko/assistant_window.py:1329-1335`)**:
     - `_on_agent_response_token(self, _tid: int, token: str, from_voice: bool)` ignores `_tid` and feeds `self._active_voice_stream` blindly, letting concurrent silent turns (`2A`, `ADVERSARIAL 5`) or superseded brief turns (`2B`) inject tokens into an active brief stream. Note `submit_live_prompt_off_gtk` already allocates `tid` (`_id`) and passes it to `on_response_token(_id, tok, _fv)` — it just needs to return `tid` (or accept a `turn_id`/per-turn callbacks) and `main.py` needs to route by `tid`/turn ownership!
   - **`[MEDIUM]` Duplicate identical brief prompts (`main.py:1544-1557`)**:
     - When Turn 2 speaks via `<tchiko_response>` and Turn 1 finishes first with untagged body text (`3C`, `ADVERSARIAL 4`), `_pop_matching_voice_turn_locked` pops Turn 2 (`spoken=True`) and drops Turn 1. Per-turn `tid`/callback attribution eliminates this completely.
   - **`[LOW]` Occasional `test_t1_f11_02` single-run spike (`9.582ms` in Attempt 1 Run 2 of `reviewer_m3_r4_1`)**:
     - Monitor/keep `_StandbyDispatchPool` prewarm clean (`prewarm=2` or `3` if needed, fast path lean) so `test_t1_f11_02` and `test_t4_01` stay reliably `<5ms` p95 across consecutive sequential runs.

3. **Authorized Solution Pattern for `worker_m3_r5_desktop`**:
   - Grant exclusive write ownership of **`main.py`**, **`tchiko/agent_engine.py`**, **`tchiko/assistant_window.py`**, and **`tests/test_live_direct_action.py`** (explicitly preserving all M2 `live_direct` / `ConversationAnalyzer` / non-Live chat contracts in `agent_engine.py`!).
   - Replace heuristic guessing with **true per-turn attribution (`tid` / per-turn callbacks or `contextvars` / task-local `captured_resp`)**:
     - In `tchiko/agent_engine.py`: capture `parsed_resp` per task inside `_wrapped_complete` regardless of `self.last_tchiko_response` (keep `self.last_tchiko_response` updated for backwards compatibility, AND pass/invoke a per-call `on_tchiko_response` callback or `task_token` if provided, or store task-local response without skipping capture when `self.last_tchiko_response is not None`!).
     - In `tchiko/assistant_window.py`: have `submit_live_prompt_off_gtk` return `tid` (or accept optional per-turn `on_response_token` / `on_response_done` / `on_tchiko_response` or pass `tid` cleanly) and forward `on_tchiko_response` per task into `process_prompt_async` while keeping existing callers & `test_gtk_responsiveness.py` 100% compatible!
     - In `main.py`: attribute `<tchiko_response>`, `on_response_token(tid, ...)`, and `on_response_done` strictly by `tid` / per-turn closure, and keep fallback support for legacy mocks (e.g., `desktop_live_harness` or `FakeEngine` that don't accept extra kwargs or only call `app._on_tchiko_response_ready(resp)`).

---

## Remaining Work (Concrete Next Steps for Generation 4)

1. **M3 Iteration 5 (`worker_m3_r5_desktop`)**:
   - Dispatch `worker_m3_r5_desktop` with exclusive write ownership of `main.py`, `tchiko/agent_engine.py`, `tchiko/assistant_window.py`, `tests/test_live_direct_action.py`.
   - Must pass ALL 9 `/tmp/` challenge/review scripts:
     - `/tmp/challenge_m3.py`, `/tmp/challenge_m3_deep.py`, `/tmp/challenge_m3_r2_probes.py`, `/tmp/challenge_m3_r2_extra.py`, `/tmp/review_m3_r2_stress.py`, `/tmp/challenge_m3_r3_probes.py`, `/tmp/challenge_m3_r3_real_engine.py`, `/tmp/challenge_m3_r4_probes.py`, `/tmp/review_m3_r4_real_engine_flip.py`, `/tmp/review_m3_r4_adversarial.py`
   - Plus M1/M2 regressions (`test_antigravity_fast_execution.py`, `test_live_config.py`, `test_conversation.py`, `test_voice_engine.py` — especially verifying `agent_engine.py` changes break zero M2 tests!), Desktop + GTK unit suites, 3 consecutive sequential 76-test Desktop E2E runs, and `208/208` E2E F01–F15.
2. **M3 Gate Iteration 5 (Final M3 Sign-off)**:
   - Dispatch fresh Reviewer x2 + Challenger x2 (covering Desktop R5 + confirming full M3 integration) + Forensic Auditor x1 (`demo` mode, non-skippable).
   - Once all pass (`APPROVE` + `CLEAN`), update `PROJECT.md` M3 -> `DONE`.
3. **Milestone M4 (Reproducible Benchmark & Written Audit Report)**:
   - Run Survey/Exploration (3 Explorers or spec_miner + workers per Project Pattern) -> Worker (`worker_m4`) for:
     - `benchmarks/bench_live_mode_e2e.py` (offline/mocked STT + routing `<5ms` p95 with zero classifier/NOCA calls + probe cache zero redundant `/v1/models` on warm sessions + real `agy` warm vs cold TTFT & completion timings when `agy` is reachable).
     - `docs/LIVE_MODE_LATENCY_AUDIT.md` (comprehensive audit report across (a) mic/VAD/STT, (b) transcript-to-agent dispatch, (c) agent execution, (d) GTK/UI and Remote Control handoffs, before/after measured numbers, remaining external/hardware bounds).
   - Verify all 14 M4 E2E tests (`f16 or t3_19 or t4_10`) pass (`222/222` total E2E!).
   - Run M4 Gate (Reviewer x2, Challenger x2, Auditor x1) -> update `PROJECT.md` M4 -> `DONE`.
4. **Milestone M5 (Final Milestone)**:
   - Phase 1: Sequential 100% pass across all 222 E2E tests (`Tier 1 -> Tier 2 -> Tier 3 -> Tier 4`).
   - Phase 2: Adversarial Coverage Hardening (Tier 5): 2 Challengers audit white-box coverage against implementation source + existing tests (`T1-T4` + unit tests); if gaps found, Worker integrates tests / fixes bugs -> Reviewer verifies -> loop until Challengers report no remaining gaps.
   - Final Checks:
     - `py_compile` cleanly on every added/modified `.py` file
     - All required existing regression suites from `ORIGINAL_REQUEST.md` (`test_antigravity_fast_execution.py`, `test_live_direct_action.py`, `test_live_mode.py`, `test_live_mode_speed.py`, `test_live_mode_enhancements.py`, `test_live_config.py`, `test_desktop_agent.py`, `test_noca_live.py`, `test_conversation.py`, `test_voice_engine.py`, `test_gtk_responsiveness.py`, plus `test_remote_live_fast_path.py`, `test_gemini_speech.py`, etc. — explicitly document any pre-existing env-dependent failures like `test_remote_tunnel.py` or `test_live_lfm3_audio_tts_stt_and_humanized_flow` without weakening tests)
     - Verify `antigravity.yaml` SHA-256 is `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2` (`mode: autonomous`, `tool_execution_policy: always-proceed`).
   - Write final `handoff.md` and send completion report to Sentinel (`c608378d-d1ae-441d-a2e7-32f660d1ab85`).

---

## Key Artifacts
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/PROJECT.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/TEST_READY.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_orchestrator_3/BRIEFING.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_orchestrator_3/GATE_STATUS.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_orchestrator_3/progress.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/reviewer_m3_r3_2/handoff.md` (RC M3 APPROVE)
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/challenger_m3_r3_2/handoff.md` (RC M3 APPROVE)
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/auditor_m3_r3_1/handoff.md` (M3 Gate 3 Audit CLEAN)
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/reviewer_m3_r4_1/handoff.md` (Desktop R4 findings + `/tmp/review_m3_r4_*.py`)
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/challenger_m3_r4_1/handoff.md` (Desktop R4 findings + `/tmp/challenge_m3_r4_probes.py`)
