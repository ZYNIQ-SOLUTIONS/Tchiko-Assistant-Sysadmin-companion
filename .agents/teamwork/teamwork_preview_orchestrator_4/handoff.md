# Soft Handoff — `teamwork_preview_orchestrator_4` (Generation 4 → Generation 5)

**Handoff Type:** Soft (Succession at 16/16 spawns)  
**Timestamp:** `2026-12-26T11:05:30Z`  
**Parent Conversation ID (PASS THROUGH TO GEN 5):** `c608378d-d1ae-441d-a2e7-32f660d1ab85`  
**Predecessor:** `teamwork_preview_orchestrator_3`  
**Successor:** `teamwork_preview_orchestrator_5` (working dir: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_orchestrator_5`)

---

## Milestone State

| Milestone | Scope | Status | Evidence |
|---|---|---|---|
| **E2E Suite** | 222 4-tier E2E tests (`tests/e2e_live/`) | **DONE** | `TEST_READY.md` |
| **M1** | STT, VAD, Coalescing & Probe Cache | **DONE** (Wave 1 Gate PASS) | `reviewer_w1_r2_1` APPROVE, `challenger_w1_r2_1` APPROVE, `auditor_w1_r2_1` CLEAN |
| **M2** | Warm Antigravity, `live_direct`, Config Isolation | **DONE** (Wave 1 Gate PASS) | `reviewer_w1_r2_2` APPROVE, `challenger_w1_r2_2` APPROVE, `auditor_w1_r2_1` CLEAN |
| **M3 — RC Parity** | `tchiko/remote/service.py` (incl. R6 `on_tchiko_response` isolation), `tests/test_remote_live_fast_path.py` | **IMPLEMENTED & REVIEWED** (re-verify in M3 Gate 7) | `worker_m3_r6_desktop`, `reviewer_m3_r6_1` APPROVE, `reviewer_m3_r6_2` APPROVE, `challenger_m3_r6_1` `2A`/`2B` PASS |
| **M3 — Desktop/Cursor/GTK** | `main.py`, `tchiko/agent_engine.py`, `tchiko/assistant_window.py`, `tchiko/live_mode.py`, `tchiko/live_upgrade.py`, `tchiko/desktop_agent.py`, `tchiko/virtual_cursor.py` | **IN_PROGRESS (Iteration 7 needed)** — Iter 5 & 6 fixed all real-engine overlapping attribution, `2A`/`2B` stream resurrection, `6B` GUI+RC `<tchiko_response>` leak, `_on_live_mode_state("off")` post-reg cleanup, `submit_live_prompt_off_gtk` cleanup, and `agent_engine.py` double-complete; 2 pre-registration races remain in `main.py` (`1D`/`1D-bis` & `3A`/`3A-bis`) | `reviewer_m3_r6_1` **APPROVE**, `reviewer_m3_r6_2` **APPROVE**, `challenger_m3_r6_1` **REQUEST_CHANGES** |
| **M4** | Reproducible Benchmark (`benchmarks/bench_live_mode_e2e.py`) & Audit Report (`docs/LIVE_MODE_LATENCY_AUDIT.md`) | **PLANNED** | `PROJECT.md` |
| **M5** | Final Milestone: Sequential 100% E2E Tiers 1–4 + Tier 5 Adversarial Hardening (2 Challengers) + Full Regression Suites + `py_compile` + `antigravity.yaml` intact | **PLANNED** | `PROJECT.md`, `ORIGINAL_REQUEST.md` |

---

## Active Subagents
None — all 16 subagents spawned by Generation 4 have completed and delivered their `handoff.md` reports. Heartbeat cron `65ed4270-c8b9-4611-a154-1dfcb8ca2e6f/task-18` has been killed (`manage_task(Action="list")` confirmed 0 running tasks).

---

## Verified State & Exact Remaining M3 Gap Entering Generation 5

1. **Everything Verified Solid in M3 Iterations 5 & 6**:
   - **Per-turn attribution (`tchiko/agent_engine.py`, `tchiko/assistant_window.py`, `main.py`)**: `_ACTIVE_TURN_CAPTURE` `ContextVar` + task-local `turn_captured_resp` + eager `turn_capture` binding at all 3 `TchikoResponseStreamFilter` sites; `_task_done_callbacks[tid]` + `submit_live_prompt_off_gtk -> tid`; `_BOUND_VOICE_TURN` + per-turn closures; `1E-i`..`1E-iii`, `Scenarios 1..8`, `review_m3_r4_real_engine_flip.py`, `review_m3_r5_adversarial.py`, `challenge_m3_r5_concurrency.py` (8/8), `challenge_m3_rc_r3.py`, `challenge_m3_r5_pool_and_guardrails.py`, `review_m3_r6_1_adversarial.py` ALL pass!
   - **Post-registration `2A`/`2B` stream cancellation (`main.py`)**: `_voice_stream_cancel_epoch`, `stream_cancelled`, `speech_muted`, `mute_pending=True/False` — `1A–1C` in `/tmp/challenge_m3_r6_edge.py` all pass.
   - **`6B` GUI + RC `<tchiko_response>` isolation (`tchiko/assistant_window.py`, `tchiko/remote/service.py`, `main.py`)**: `on_tchiko_response=lambda _r: None` gated via `inspect.signature` + `from_voice=False` guards in `main.py` — `2A–2B` in `/tmp/challenge_m3_r6_edge.py` pass across both `silent_actions=True` and `False`.
   - **Lifecycle/cleanup (`assistant_window.py`, `agent_engine.py`, `main.py`)**: `_aborted_live_tids` + `_cleanup_failed_live_task` + `_destroyed` guards (`4A–4B` pass), `TchikoAgentEngine` single `on_complete` guard (`5A–5B` pass), blank transcript rejection (`5C` pass), `TchikoApplication.__new__` safety (`3B` pass).
   - **Suites & `antigravity.yaml`**: 247 core unit tests (+ 8 subtests), 208/208 F01–F15 E2E tests, 3/3 sequential 76-test Desktop E2E runs, 18/18 RC E2E tests, `py_compile`, `ruff check`, `--validate-config`, and `antigravity.yaml` SHA-256 (`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`) all passed.
   - *(Note on `tests/test_live_monitor.py`: has 1 pre-existing host Ollama `127.0.0.1:11434` failure `test_unreachable_speech_and_vision_servers_show_down`, 35 passed, and backs up/restores `antigravity.yaml` so never run it in parallel with other pytest processes.)*

2. **Remaining 2 Pre-Registration Concurrency Races (`challenger_m3_r6_1`, `REQUEST_CHANGES`)**:
   Reproduced in `/tmp/challenge_m3_r6_edge.py` (`1D`/`1D-bis` and `3A`/`3A-bis`):
   - **`[MEDIUM]` `3A` / `3A-bis` (`_on_live_mode_state("off" | "" | "stopped")` at `main.py:786-818`)**:
     Does NOT bump `_live_voice_turn` (and `_dispatch_live_prompt_to_agent` / `intent=="talk"` do not check `live_mode.is_active`). An in-flight turn between `_bump_live_voice_turn()` (`main.py:953`) and `_register_voice_turn_brief_state()` (`main.py:1208`) still dispatches to `TchikoAgentEngine`, calls `set_agent_busy(True)` after `"off"` set `False`, opens a `VoiceStreamSession`, and speaks after Live Mode is OFF.
     - *Mitigation*: Under `_get_brief_state_lock()` in `_on_live_mode_state("off" | "" | "stopped")`, bump `self._live_voice_turn = int(getattr(self, "_live_voice_turn", 0)) + 1` and reset `self._voice_speech_mute_turn = 0` (also reset in `quit()`), AND check `if getattr(getattr(self, "live_mode", None), "is_active", True) is False: return` right before registering/dispatching in `_dispatch_live_prompt_to_agent` and before `intent == "talk"` stream/speak. (**Verify**: make sure unit/E2E tests calling `_dispatch_live_prompt_to_agent` directly with `live_mode.is_active == False` vs missing `live_mode` are checked by Explorers before applying!)
   - **`[MEDIUM]` `1D` / `1D-bis` (`"stop talking"` at `main.py:893-896, 760-780`)**:
     `_cancel_active_voice_stream(mute_pending=True)` mutes only turns already inside `_voice_turns`, without recording a mute watermark. An in-flight pre-registration turn later registers with `speech_muted=False` and speaks after `"stop talking"`.
     - *Mitigation*: Under `_get_brief_state_lock()` in `_cancel_active_voice_stream(mute_pending=True)`, set `self._voice_speech_mute_turn = max(int(getattr(self, "_voice_speech_mute_turn", 0)), int(getattr(self, "_live_voice_turn", 0)))`; in `_register_voice_turn_brief_state` under `_get_brief_state_lock()`, set `muted = int(turn_id) <= int(getattr(self, "_voice_speech_mute_turn", 0))` for `entry["speech_muted"] = muted` and `entry["stream_cancelled"] = muted` (and in `intent == "talk"`, check `int(turn_id) <= int(getattr(self, "_voice_speech_mute_turn", 0))` under lock before starting stream or speaking).

---

## Remaining Work (Concrete Next Steps for Generation 5)

1. **M3 Iteration 7 & Final M3 Gate**:
   - Run 3 Explorers (`main.py` `1D`/`3A` pre-registration race + test compatibility check for `live_mode.is_active` across `tests/test_live_direct_action.py`, `tests/test_live_mode_speed.py`, `tests/e2e_live/`) -> `worker_m3_r7_desktop` (exclusive write ownership: `main.py`, `tests/test_live_direct_action.py`).
   - Verify `/tmp/challenge_m3_r6_edge.py` exits `0` (all scenarios including `1D`/`1D-bis` & `3A`/`3A-bis` pass!), all prior `/tmp/` scripts exit `0`, 247+ unit tests pass, 208/208 F01–F15 E2E pass, 3x 76-test Desktop E2E pass.
   - Run M3 Gate 7 (Reviewer x2, Challenger x2, Auditor x1 `demo` mode) -> once all `APPROVE` + `CLEAN`, update `PROJECT.md` M3 -> `DONE`!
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
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_orchestrator_4/BRIEFING.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_orchestrator_4/GATE_STATUS.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_orchestrator_4/progress.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/worker_m3_r6_desktop/handoff.md`
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/reviewer_m3_r6_1/handoff.md` (Iter 6 APPROVE)
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/reviewer_m3_r6_2/handoff.md` (Iter 6 APPROVE)
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/challenger_m3_r6_1/handoff.md` (Iter 6 REQUEST_CHANGES + `/tmp/challenge_m3_r6_edge.py`)
