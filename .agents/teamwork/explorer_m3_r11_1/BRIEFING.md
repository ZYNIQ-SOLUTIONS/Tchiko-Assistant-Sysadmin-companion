# BRIEFING — 2026-12-26T13:17:00Z

## Mission
Investigate `main.py` `_StandbyDispatchPool.submit_handover` blocking latency (`pre_event.wait(0.02)` / `handover_event.wait(0.001)`), verify all invariants it enforces, and design a `<1ms` p95 non-blocking replacement preserving all tests & `/tmp/challenge_m3_*` concurrency invariants.

## 🔒 My Identity
- Archetype: explorer
- Roles: teamwork_preview_explorer
- Working directory: /home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r11_1
- Original parent: 524f8352-8d2b-4f9e-918d-ff3ab8dcc03d
- Milestone: M3 Iteration 11

## 🔒 Key Constraints
- Read-only investigation — do NOT edit repository code or tests
- Maintain `progress.md` (`Last visited: ...`) and write `handoff.md` with verified `file:line` evidence chains
- Send concise completion message via `send_message` to `524f8352-8d2b-4f9e-918d-ff3ab8dcc03d`

## Current Parent
- Conversation ID: 524f8352-8d2b-4f9e-918d-ff3ab8dcc03d
- Updated: 2026-12-26T13:17:00Z

## Investigation State
- **Explored paths**: `main.py` (`228-363`, `400-520`, `729-1721`, `1903-2612`), `tchiko/assistant_window.py` (`1356-1526`), `tchiko/live_upgrade.py`, `tchiko/live_mode.py`, `tchiko/live_config.py`, `tchiko/voice_engine.py`, `tchiko/agent_engine.py`, `tests/test_live_direct_action.py`, `tests/e2e_live/conftest.py`, `tests/e2e_live/test_tier1_features.py`, `tests/e2e_live/test_tier4_scenarios.py`, `/tmp/challenge_m3_{deep,r2_probes,r3_probes,r5_pool_and_guardrails,r6_edge,r7_edge,r10_edge}.py`
- **Key findings**:
  1. `submit_handover` (`main.py:325-343, 1085-1098`) was introduced in M3 R3 to fix `Probe 2` / `test_t4_09` (`completion_event.clear()` inside `submit_inline_prompt` racing `set_agent_busy` 3ms pre-submit jitter in `tests/test_live_direct_action.py:702-725`).
  2. Empirical profiling (`task-94`, `task-106`, `task-121`) proves BOTH: (a) `pre_event.wait(0.02)` causes `3.6ms–17.6ms` `after_preset_wake_caller` stalls even when worker runs in `0.012ms`, AND (b) pure `pre_timeout_sec=0.0, handover_sec=0.0` STILL fails `test_t1_f11_02` (`6.455ms` in `task-121` Run 1) due to `MainThread -> Worker -> MainThread` wakeup jitter (`5.1–15.3ms` `wake` spikes) AND breaks `tests/test_live_direct_action.py:702-725` (`3ms` jitter in `set_agent_busy`).
  3. Dual-mode replacement in `main.py:1082-1099`: run `_dispatch_live_prompt_to_agent` inline (zero thread hop) ONLY when `not has_early and assistant_win is not None and not callable(off_gtk_submit) and silent_actions_enabled(self.config.data)`, and use `_ensure_direct_dispatch_pool(prewarm=4).submit(..., handover_sec=0.0)` for all other cases (`has_early`, `callable(off_gtk_submit)`, `assistant_win is None`, or non-silent). Keep `_StandbyDispatchPool.submit_handover` intact for direct callers/probes.
- **Unexplored areas**: None within M3 R11 scope.

## Key Decisions Made
- Recommended dual-mode replacement in `main.py:1082-1099` while keeping `_StandbyDispatchPool.submit_handover` method and `_pre_dispatch_event`/`_handover_event` kwargs intact for probe/unit compatibility.

## Artifact Index
- `.agents/teamwork/explorer_m3_r11_1/DISPATCH.md` — Dispatch record
- `.agents/teamwork/explorer_m3_r11_1/progress.md` — Liveness heartbeat
- `.agents/teamwork/explorer_m3_r11_1/handoff.md` — Final 5-component investigation report
