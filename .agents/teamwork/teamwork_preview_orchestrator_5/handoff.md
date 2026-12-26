# Soft Handoff — `teamwork_preview_orchestrator_5` (Generation 5 → Generation 6)

**Handoff Type:** Soft (Succession at 16/16 spawns)  
**Timestamp:** `2026-12-26T12:00:00Z`  
**Parent Conversation ID (PASS THROUGH TO GEN 6):** `c608378d-d1ae-441d-a2e7-32f660d1ab85`  
**Predecessor:** `teamwork_preview_orchestrator_4`  
**Successor:** `teamwork_preview_orchestrator_6` (working dir: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_orchestrator_6`)

---

## Milestone State

| Milestone | Scope | Status | Evidence |
|---|---|---|---|
| **E2E Suite** | 222 4-tier E2E tests (`tests/e2e_live/`) | **DONE** | `TEST_READY.md` |
| **M1** | STT, VAD, Coalescing & Probe Cache | **DONE** (Wave 1 Gate PASS) | `reviewer_w1_r2_1` APPROVE, `challenger_w1_r2_1` APPROVE, `auditor_w1_r2_1` CLEAN |
| **M2** | Warm Antigravity, `live_direct`, Config Isolation | **DONE** (Wave 1 Gate PASS) | `reviewer_w1_r2_2` APPROVE, `challenger_w1_r2_2` APPROVE, `auditor_w1_r2_1` CLEAN |
| **M3 — RC Parity** | `tchiko/remote/service.py`, `tests/test_remote_live_fast_path.py` | **IMPLEMENTED & REVIEWED** (re-verify in M3 Gate 9) | `challenger_m3_r7_2` APPROVE, `auditor_m3_r8_1` CLEAN, 18/18 RC E2E + `challenge_m3_rc_r3.py` PASS |
| **M3 — Desktop/Cursor/GTK** | `main.py`, `tchiko/assistant_window.py`, `tchiko/agent_engine.py`, `tchiko/live_mode.py`, `tchiko/live_upgrade.py`, `tchiko/desktop_agent.py`, `tchiko/virtual_cursor.py` | **IN_PROGRESS (Iteration 9 needed)** — Gen 5 Iter 7 & 8 fixed `1D`/`1D-bis`, `3A`/`3A-bis`, `Probe 3` gap 3 (`should_abort` in `submit_live_prompt_off_gtk`, `else:`, `_run_inline_idle`), `Probe 7` (`_speak_done`), `speak_ack`, `_on_agent_tool_progress`, `_on_desktop_step_narrate`, `_greet_live`, `_quitting`, `config.unsubscribe`, `_voice_zero_turn_muted`, and `extra_stream.cancel()`. 3 micro-races remain in `Probe 6` of `/tmp/challenge_m3_r8_edge.py` (`6A`, `6B`, `6C`). | `reviewer_m3_r8_1` **APPROVE**, `auditor_m3_r8_1` **CLEAN**, `challenger_m3_r8_1` **REQUEST_CHANGES** |
| **M4** | Reproducible Benchmark (`benchmarks/bench_live_mode_e2e.py`) & Audit Report (`docs/LIVE_MODE_LATENCY_AUDIT.md`) | **PLANNED** | `PROJECT.md` |
| **M5** | Final Milestone: Sequential 100% E2E Tiers 1–4 + Tier 5 Adversarial Hardening (2 Challengers) + Full Regression Suites + `py_compile` + `antigravity.yaml` intact | **PLANNED** | `PROJECT.md`, `ORIGINAL_REQUEST.md` |

---

## Active Subagents
None — all 16 subagents spawned by Generation 5 have completed and delivered their `handoff.md` reports. Heartbeat cron `20f0511c-3e4e-4e32-80b5-1575e59d1540/task-16` has been killed.

---

## Verified State & Exact Remaining M3 Gap Entering Generation 6

1. **Everything Verified Solid in M3 Iterations 7 & 8**:
   - `/tmp/challenge_m3_r6_edge.py` (`1A–5C`, `1D`/`1D-bis`, `3A`/`3A-bis`): **PASS** (exit `0`).
   - `/tmp/challenge_m3_r7_edge.py` (Probes 1–7, incl. `Probe 3` `between_aborted_check_and_submit` & `Probe 7` `_speak_done` 4 cases + real-engine overlap): **PASS** (exit `0`).
   - `/tmp/challenge_m3_r8_edge.py` Probes 1–5 (Window B `should_abort`, `_run_inline_idle` abort, `speak_ack` 180ms abort, `_on_agent_tool_progress` & `_on_desktop_step_narrate`, `_on_tchiko_response_ready` & `_on_agent_response_done` `force_speak=True` on `"off"`/`"stop talking"`/`quit()`): **PASS**.
   - All 7 prior `/tmp/` scripts (`challenge_m3_r5_concurrency.py`, `review_m3_r6_1_adversarial.py`, `review_m3_r4_real_engine_flip.py`, `challenge_m3_r3_real_engine.py`, `review_m3_r5_adversarial.py`, `challenge_m3_r5_pool_and_guardrails.py`, `challenge_m3_rc_r3.py`): **PASS** (exit `0`).
   - 11 unit suites: `245 passed, 26 subtests passed in 17.88s` (`reviewer_m3_r8_1`).
   - F01–F15 E2E: `208 passed, 14 deselected` (`worker_m3_r8_desktop`), 3×60 F10–F14 stress E2E (`worker_m3_r8_desktop`), 72/72 F10–F15 E2E (`auditor_m3_r8_1` Run 2 — note Run 1 had a transient `test_t2_f12_04` `TimeoutError` from cross-event-loop test scheduling under concurrent pytest load, passed standalone in `0.41s` and Run 2 `72/72`).
   - `antigravity.yaml` SHA-256: `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2` (`mode: autonomous`, `tool_execution_policy: always-proceed`).

2. **Remaining 3 Micro-Races (`challenger_m3_r8_1`, `REQUEST_CHANGES` — `/tmp/challenge_m3_r8_edge.py` Probe 6)**:
   - **`[MEDIUM]` `Probe 6A` (`main.py:2168-2205`, `_on_tchiko_response_ready`)**:
     After releasing `_get_brief_state_lock()` (`2168`) and cancelling `turn_stream` / `stream` (`2170-2199`), the post-cancel lock block (`2200-2202`) checks `_quitting` and `live_mode.is_active is False`, **but omits `_voice_turn_is_muted_locked` and `speech_muted`/`stream_cancelled`**. If `"stop talking"` runs during `stream.cancel()`, line `2205` still calls `self.voice_engine.speak(...)`.
     - *Fix*: In `main.py:2200-2202` under `_get_brief_state_lock()`, also reject if `(bound_mode and (turn_entry.get("speech_muted") or turn_entry.get("stream_cancelled") or _voice_turn_is_muted_locked(self, turn_entry.get("turn_id"))))`, `(not bound_mode and active_turn is not None and (active_turn.get("speech_muted") or active_turn.get("stream_cancelled") or _voice_turn_is_muted_locked(self, active_turn.get("turn_id"))))`, or `(not bound_mode and active_turn is None and _voice_turn_is_muted_locked(self, getattr(self, "_live_voice_turn", 0) or None))`.
   - **`[LOW]` `Probe 6B` (`main.py:2447-2453` + `2070-2205`, `chosen_tagged` `2B` race)**:
     `_on_agent_response_done` validates `_can_speak_done_locked()` (`2447-2449`), releases `_get_brief_state_lock()`, and calls `self._on_tchiko_response_ready(chosen_tagged, force_speak=True)` (`2452`) without passing `speak_live_turn`. If `T2` supersedes `T1` (`2B`) right after lock release (`2449`), `T1` still speaks via `force_speak=True`.
     - *Fix*: Add optional `expected_live_turn: Optional[int] = None` to `_on_tchiko_response_ready` (passed as `expected_live_turn=speak_live_turn` from `main.py:2452`), and reject under lock at `2087` and `2201` if `expected_live_turn is not None and int(getattr(self, "_live_voice_turn", 0) or 0) != int(expected_live_turn)`.
   - **`[LOW]` `Probe 6C` (`tchiko/assistant_window.py:1766-1792`, `_on_tool_update`)**:
     When `_on_response_complete` pops `tid` from `_task_tool_callbacks` and `_active_tasks` (`1841-1843`), a late `_on_tool_update(tid, name, args)` sees `tool_cb is None` and falls back to unbound `self.on_tool_progress(name, args)`, which reads the newer `T2`'s `_live_voice_turn` and narrates completed muted `T1`'s tool call.
     - *Fix*: In `TchikoAssistantWindow` (`tchiko/assistant_window.py`), track live-bound `tid`s (e.g., `_live_bound_tids: set[int]` or `_completed_live_tids: set[int]` / `tid <= self._task_seq`) under `_task_seq_lock`, and skip `self.on_tool_progress` fallback in `_on_tool_update` when `task is None` and `tid` was a live-bound task (`submit_live_prompt_off_gtk`) whose callback already completed/aborted!

---

## Remaining Work (Concrete Next Steps for Generation 6)

1. **M3 Iteration 9 & Final M3 Gate 9**:
   - Run 3 Explorers (`main.py` `6A`/`6B`, `tchiko/assistant_window.py` `6C` + verify test compatibility in `tests/test_gtk_responsiveness.py` & `tests/test_live_direct_action.py`) -> `worker_m3_r9_desktop` (exclusive write ownership: `main.py`, `tchiko/assistant_window.py`, `tests/test_live_direct_action.py`).
   - Verify `/tmp/challenge_m3_r8_edge.py` exits `0` (all Probes 1–6 pass!), `/tmp/challenge_m3_r7_edge.py`, `/tmp/challenge_m3_r6_edge.py`, all 7 prior `/tmp/` scripts, 11+ unit suites, 208/208 F01–F15 E2E, and 3x F10–F14 E2E stress pass.
   - Run M3 Gate 9 (Reviewer x2, Challenger x2, Auditor x1 `demo` mode) -> once all `APPROVE` + `CLEAN`, update `PROJECT.md` M3 -> `DONE`!
2. **Milestone M4 (Reproducible Benchmark & Written Audit Report)**:
   - Run 3 Explorers/spec_miner -> Worker (`worker_m4`) for `benchmarks/bench_live_mode_e2e.py` and `docs/LIVE_MODE_LATENCY_AUDIT.md`.
   - Verify all 14 M4 E2E tests (`f16 or t3_19 or t4_10`) pass (`222/222` total E2E!).
   - Run M4 Gate (Reviewer x2, Challenger x2, Auditor x1) -> update `PROJECT.md` M4 -> `DONE`!
3. **Milestone M5 (Final Milestone)**:
   - Phase 1: Sequential 100% pass across all 222 E2E tests (`Tier 1 -> Tier 2 -> Tier 3 -> Tier 4`).
   - Phase 2: Adversarial Coverage Hardening (Tier 5): 2 Challengers audit white-box coverage against source + existing tests; loop Worker -> Reviewer -> Challenger until Challengers report no remaining gaps.
   - Final Checks: `py_compile` cleanly on every added/modified `.py` file, all required regression suites (`ORIGINAL_REQUEST.md`), `antigravity.yaml` SHA-256 `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2` (`mode: autonomous`, `tool_execution_policy: always-proceed`).
   - Write final `handoff.md` and send completion report to Sentinel (`c608378d-d1ae-441d-a2e7-32f660d1ab85`).

---

## Key Artifacts
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/PROJECT.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/TEST_READY.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_orchestrator_5/BRIEFING.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_orchestrator_5/GATE_STATUS.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_orchestrator_5/progress.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/worker_m3_r8_desktop/handoff.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/reviewer_m3_r8_1/handoff.md` (Iter 8 APPROVE)
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/auditor_m3_r8_1/handoff.md` (Iter 8 CLEAN)
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/challenger_m3_r8_1/handoff.md` (Iter 8 REQUEST_CHANGES + `/tmp/challenge_m3_r8_edge.py`)
