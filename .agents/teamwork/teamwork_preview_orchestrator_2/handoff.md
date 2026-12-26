# Soft Handoff — `teamwork_preview_orchestrator_2` (Generation 2 → Generation 3)

**Handoff Type:** Soft (Self-Succession at 16/16 spawns)  
**Timestamp:** `2026-12-26T09:16:00Z`  
**Parent Conversation ID (PASS THROUGH TO GEN 3):** `c608378d-d1ae-441d-a2e7-32f660d1ab85`  
**Predecessor:** `teamwork_preview_orchestrator_1`  
**Successor:** `teamwork_preview_orchestrator_3` (working dir: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_orchestrator_3`)

---

## Milestone State

| Milestone | Scope | Status | Evidence |
|---|---|---|---|
| **E2E Suite** | 222 4-tier E2E tests (`tests/e2e_live/`) | **DONE** (`T1-F08-03` & `T2-F12-03` aligned) | `TEST_READY.md`, `test_writer_f08_align/handoff.md`, `test_writer_f12_align/handoff.md` |
| **M1** | STT, VAD, Coalescing & Probe Cache | **DONE** (Wave 1 Gate PASS) | `reviewer_w1_r2_1` APPROVE, `challenger_w1_r2_1` APPROVE, `auditor_w1_r2_1` CLEAN |
| **M2** | Warm Antigravity, `live_direct`, Config Isolation | **DONE** (Wave 1 Gate PASS) | `reviewer_w1_r2_2` APPROVE, `challenger_w1_r2_2` APPROVE, `auditor_w1_r2_1` CLEAN |
| **M3** | Desktop & RC Live Mode Fast Dispatch, Guardrails, `VirtualRedCursor`, GTK | **IN_PROGRESS** (Gate Iter 1 FAIL -> Remediation needed) | `worker_m3_desktop/handoff.md`, `worker_m3_remote/handoff.md`, `reviewer_m3_2` **APPROVE**, `auditor_m3_1` **CLEAN** (208/208 E2E F01–F15!), `reviewer_m3_1` **REQUEST_CHANGES**, `challenger_m3_1` **REQUEST_CHANGES**, `challenger_m3_2` deferred to Gen 3 |
| **M4** | Reproducible Benchmark (`benchmarks/bench_live_mode_e2e.py`) & Written Audit Report (`docs/LIVE_MODE_LATENCY_AUDIT.md`) | **PLANNED** | `PROJECT.md` |
| **M5** | Final Milestone: Sequential 100% E2E Tiers 1–4 + Tier 5 Adversarial Hardening (2 Challengers) + Full Regression Suites + `py_compile` + `antigravity.yaml` intact | **PLANNED** | `PROJECT.md`, `ORIGINAL_REQUEST.md` |

---

## Active Subagents
None — all 16 subagents spawned by Generation 2 have completed and delivered their `handoff.md` reports. Heartbeat cron `07736691-a568-4e63-aa98-265722fc558b/task-23` has been cancelled prior to succession.

---

## Pending Decisions & Findings Requiring Remediation (M3 Gate Iteration 1)

M3 Remote Control parity (`tchiko/remote/service.py`) is **APPROVED** (`reviewer_m3_2` APPROVE) and M3 passed Forensic Audit (**CLEAN**, `auditor_m3_1`, 208/208 E2E F01–F15 passing). Only **M3 Desktop/Cursor/GTK** (`main.py`, `tchiko/assistant_window.py`, `tchiko/virtual_cursor.py`) has 4 concrete findings from `reviewer_m3_1` and `challenger_m3_1` to remediate:

1. **`[Major / Reviewer M3 #1]` Intermittent `test_t1_f11_02_dispatch_latency_under_5ms_p95` failure (`5.202ms` sequential, `5.787ms` under load)** (`main.py:758-766, 875-955`):
   - Per-utterance `threading.Thread(... name="tchiko-voice-direct").start()` + synchronous pre-dispatch bookkeeping (`upgrade_rt.speech_timer.mark_planner()`, `set_agent_busy(True)`, `noca_experiment_enabled()` `Path.stat()`) ran before dispatching `off_gtk_submit` / `submit_inline_prompt` / `process_prompt_async`.
   - Fix: On the direct fast path, minimize pre-dispatch overhead and dispatch `submit_live_prompt_off_gtk` / `GLib.idle_add(submit_inline_prompt, ...)` / `process_prompt_async` *before* `set_agent_busy(True)` / bubble / timer bookkeeping (or reuse a persistent worker / avoid redundant thread spawn when preconditions hold, while still keeping `_on_voice_transcript` `<5ms` non-blocking for `T1-F11-06`). Verify with **multiple consecutive sequential runs** of the 76-test Desktop E2E suite.
2. **`[High / Challenger M3 #1]` `confirm_destructive()` safety leak on superseded matched desktop turn** (`main.py:727-754, 1096-1098`):
   - `self.engine.desktop_agent.confirm_destructive()` was called on the routing thread before `_run_matched_live_desktop` checked `_live_turn_is_current(turn_id)`. If superseded before `run_goal`, `_confirmed_destructive = True` leaked to the next unconfirmed `run_goal`, bypassing `VerbalConfirmGate` (`exit_code == 0` instead of `409`).
   - Fix: Pass `confirmed_destructive` into `_run_matched_live_desktop` and call `confirm_destructive()` only inside `_run_matched_live_desktop` right before `run_goal` (under turn-currency guard, or clear `_confirmed_destructive` on supersede/abort).
3. **`[Medium / Challenger M3 #1]` `submit_live_prompt_off_gtk` FIFO ordering & post-destroy `Gtk-CRITICAL`** (`tchiko/assistant_window.py:1248-1297, 1621-1677`):
   - `GLib.idle_add(self._attach_live_task_ui, tid, cmd, bool(from_voice), ts)` was called *outside* `with self._task_seq_lock:`, allowing concurrent threads to interleave `tid` attachment out of order (`[2,4,6,1,3,5]`).
   - Also `_attach_live_task_ui` and `_on_response_complete` lacked destroyed-window guards, emitting `Gtk-CRITICAL: gtk_range_get_adjustment`.
   - Fix: Move `GLib.idle_add(self._attach_live_task_ui, ...)` *inside* `with self._task_seq_lock:`, and guard `_attach_live_task_ui` / `_on_response_complete` (and related idle UI callbacks) against destroyed window state (`getattr(self, "_destroyed", False)` / `on_destroy`).
4. **`[Low-Medium / Challenger M3 #1]` `VirtualRedCursor` lacks `_destroyed` guard** (`tchiko/virtual_cursor.py:245-306, 420-433`):
   - Late `handle_cursor_event` calls after `destroy()` invoked `_ensure_gtk_window()` and resurrected a `Gtk.Window` and timers.
   - Fix: Track `self._destroyed = True` in `VirtualRedCursor.destroy()` (ignoring subsequent `handle_cursor_event` / `_apply_event_on_main` / `_flash_reticle_on_main` calls, and cancelling timers synchronously when already on main thread).

---

## Remaining Work (Concrete Next Steps for Generation 3)

1. **M3 Remediation (`worker_m3_r2`)**:
   - Dispatch a fresh `teamwork_preview_worker` (`worker_m3_r2`) with exclusive ownership of `main.py`, `tchiko/assistant_window.py`, `tchiko/virtual_cursor.py`, `tests/test_live_direct_action.py`, `tests/test_desktop_agent.py`, `tests/test_gtk_responsiveness.py` to fix all 4 findings above and add regression unit tests.
   - Require `worker_m3_r2` to re-run `/tmp/challenge_m3.py`, `/tmp/challenge_m3_deep.py`, Desktop unit suites, and **repeated consecutive sequential runs** of Desktop E2E (`T1-F11-02` reliably `<5ms` p95).
2. **M3 Gate Iteration 2**:
   - Dispatch **Reviewer x2** (`reviewer_m3_r2_1` on Desktop/Cursor/GTK remediation, `reviewer_m3_r2_2` confirming overall M3 integration), **Challenger x2** (`challenger_m3_r2_1` re-challenging Desktop/Cursor/GTK + `/tmp/challenge_m3*.py`, AND `challenger_m3_r2_2` empirically challenging `tchiko/remote/service.py` RC parity since `challenger_m3_2` was deferred to Gen 3), and **Auditor x1** (`auditor_m3_r2_1` — non-skippable!).
   - When all 5 pass (all `APPROVE` + `CLEAN`), update `PROJECT.md` M3 -> `DONE`.
3. **Milestone M4 (Reproducible Benchmark & Written Audit Report)**:
   - Explore (if needed) and dispatch `worker_m4` to implement:
     - `benchmarks/bench_live_mode_e2e.py` (offline/mocked STT + routing `<5ms` p95 with zero classifier/NOCA calls + probe cache zero redundant `/v1/models` on warm sessions + real `agy` warm vs cold TTFT & completion timings when `agy` is reachable).
     - `docs/LIVE_MODE_LATENCY_AUDIT.md` (full codebase & Live Mode audit report summarizing every bottleneck found across (a) mic/VAD/STT, (b) transcript-to-agent dispatch, (c) agent execution, (d) GTK/UI and Remote Control handoffs, which ones were fixed, measured before/after numbers, and remaining external/hardware-bound limits).
   - Run M4 Gate (Reviewer x2, Challenger x2, Auditor x1) + verify E2E `f16 or t3_19 or t4_10` pass (`222/222` E2E!). Update `PROJECT.md` M4 -> `DONE`.
4. **Milestone M5 (Final Milestone: Tiers 1–4 Sequential Pass + Tier 5 Adversarial Hardening + Full Regressions)**:
   - Phase 1: Verify sequential Tier 1 -> Tier 2 -> Tier 3 -> Tier 4 100% pass (`222/222` in `tests/e2e_live`).
   - Phase 2: Adversarial Coverage Hardening (Tier 5): `2` Challenger(s) perform white-box coverage audit on implementation source + existing tests (`T1-T4` + unit tests); if gaps found, Worker integrates tests / fixes bugs -> Reviewer verifies -> loop until Challengers report no remaining gaps.
   - Final checks:
     - `py_compile` on all added/modified `.py` files
     - All required existing regression suites from `ORIGINAL_REQUEST.md` (`test_antigravity_fast_execution.py`, `test_live_direct_action.py`, `test_live_mode.py`, `test_live_mode_speed.py`, `test_live_mode_enhancements.py`, `test_live_config.py`, `test_desktop_agent.py`, `test_noca_live.py`, `test_conversation.py`, `test_voice_engine.py`, `test_gtk_responsiveness.py`, plus `test_remote_live_fast_path.py`, `test_gemini_speech.py`, etc. — document any pre-existing env-dependent failures like `test_maintainer_self_test.py` or `test_remote_tunnel.py` explicitly without weakening tests).
     - Verify `antigravity.yaml` SHA-256 is `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2` (`mode: autonomous`, `tool_execution_policy: always-proceed`).
   - Write final `handoff.md` and send completion report to `c608378d-d1ae-441d-a2e7-32f660d1ab85`.

---

## Key Artifacts
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/PROJECT.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/TEST_INFRA.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/TEST_READY.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_orchestrator_2/BRIEFING.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_orchestrator_2/GATE_STATUS.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_orchestrator_2/progress.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/reviewer_m3_1/handoff.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/reviewer_m3_2/handoff.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/challenger_m3_1/handoff.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/auditor_m3_1/handoff.md`
