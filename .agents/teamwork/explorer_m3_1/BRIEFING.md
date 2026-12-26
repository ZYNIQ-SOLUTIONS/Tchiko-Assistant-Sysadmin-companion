# BRIEFING — 2026-12-26T08:55:30Z

## Mission
Design an exact, line-referenced, read-only implementation plan for Milestone M3 (`main.py`, `tchiko/live_mode.py`, `tchiko/live_upgrade.py`, and M3 tests) covering F10, F11, F13 (and F15 chat preservation) so Desktop Live Mode achieves <5ms direct-execute dispatch, off-GTK `process_prompt_async`, optional brief/follow-up/NOCA opt-in, instant voice controls & deterministic desktop matches, and full safety guardrail parity.

## 🔒 My Identity
- Archetype: teamwork_preview_explorer
- Roles: explorer
- Working directory: /home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_1
- Original parent: 07736691-a568-4e63-aa98-265722fc558b
- Milestone: M3 (F10, F11, F13)

## 🔒 Key Constraints
- Read-only investigation — do NOT implement or modify any source files
- Strictly respect M3 exclusive write ownership (`main.py`, `tchiko/live_mode.py`, `tchiko/live_upgrade.py`, `tchiko/remote/service.py`, `tchiko/desktop_agent.py`, `tchiko/assistant_window.py`, `tchiko/virtual_cursor.py`, `tests/test_live_direct_action.py`, `tests/test_live_mode_enhancements.py`)
- My specific exploration scope: `main.py`, `tchiko/live_mode.py`, `tchiko/live_upgrade.py`, `tchiko/live_guardrails.py`, `tchiko/early_start.py`, `tests/test_live_direct_action.py`, `tests/test_live_mode.py`, `tests/test_live_mode_enhancements.py`, and E2E tests for F11/F13/T3/T4
- Preserve safety guardrails (`VerbalConfirmGate`, `KillSwitch`, `CorrectionWindow`, stale-turn suppression, `VirtualRedCursor`) and non-Live chat behavior
- Respect M1 & M2 interface contracts from `PROJECT.md`

## Current Parent
- Conversation ID: 07736691-a568-4e63-aa98-265722fc558b
- Updated: 2026-12-26T08:55:30Z

## Investigation State
- **Explored paths**: `ORIGINAL_REQUEST.md`, `DISPATCH.md`, `PROJECT.md`, `TEST_INFRA.md`, `main.py`, `tchiko/live_mode.py`, `tchiko/live_upgrade.py`, `tchiko/live_guardrails.py`, `tchiko/early_start.py`, `tchiko/live_config.py`, `tchiko/assistant_window.py`, `tchiko/agent_engine.py`, `tchiko/voice_engine.py`, `tchiko/desktop_agent.py`, `tchiko/ghost_widget.py`, `tchiko/live_verify.py`, `tchiko/live_reflection.py`, `tchiko/noca_live.py`, `tests/test_live_direct_action.py`, `tests/test_live_mode.py`, `tests/test_live_mode_enhancements.py`, `tests/test_live_mode_speed.py`, `tests/test_gtk_responsiveness.py`, `tests/e2e_live/{conftest.py,test_tier1_features.py,test_tier2_boundaries.py,test_tier3_pairwise.py,test_tier4_scenarios.py}`.
- **Key findings**:
  1. `main.py:743-878` unconditionally spawns `_maybe_noca_then_route` -> `_route_and_execute` -> `classify_voice_turn()` (slow LLM call that can misclassify sysadmin commands as `"talk"`), never uses M2 `live_config.should_use_direct_live_fast_path` / `wants_live_brief_or_followup` / `is_live_casual_talk`, and dispatches via `GLib.idle_add(self.assistant_win.submit_inline_prompt, ...)` without `live_direct` or off-GTK `process_prompt_async`.
  2. `main.py:692` calls `upgrade.check_guard(transcript)` without `confirmed=True` after `VerbalConfirmGate.take_confirmed()`, causing confirmed destructive commands (`T1-F13-02`, `T3-11`, `T4-03`) to loop back to confirmation prompt instead of executing.
  3. `main.py:1069` & `1115` (`_on_tchiko_response_ready`, `_on_agent_response_done`) block completion speech when `silent_actions` is `True` even if `wants_live_brief_or_followup(prompt)` is `True` (`T1-F11-04`, `T3-04`, `T3-08`, `T4-02`).
  4. `tchiko/live_mode.py:392` calls `_trigger_warm_agent()` after `config.save`, `upgrade.start()`, and `voice_engine.start_live()`; moving it earlier after the post-save `_startup_interrupted` check overlaps `agy` spawn with VAD/mic startup.
  5. `tchiko/live_upgrade.py` requires no changes (`check_guard(..., confirmed=...)` is already implemented).
  6. `tchiko/assistant_window.py` (`submit_live_prompt_off_gtk` + `_attach_live_task_ui`) completes off-GTK `process_prompt_async` in real GTK while preserving `SimpleNamespace` mocks (`submit_inline_prompt`) in E2E/unit harnesses.
- **Unexplored areas**: None within M3 Desktop Live Mode scope.

## Key Decisions Made
- Design complete, exact line-referenced plan in `handoff.md` for `main.py`, `tchiko/live_mode.py`, optional `tchiko/assistant_window.py` hook (`submit_live_prompt_off_gtk`), and `tests/test_live_direct_action.py`.

## Artifact Index
- `.agents/teamwork/explorer_m3_1/BRIEFING.md` — Working memory
- `.agents/teamwork/explorer_m3_1/progress.md` — Liveness heartbeat
- `.agents/teamwork/explorer_m3_1/handoff.md` — Final 5-component handoff report
