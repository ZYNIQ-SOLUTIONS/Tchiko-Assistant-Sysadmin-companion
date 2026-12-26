# BRIEFING — 2026-12-26T11:38:00Z

## Mission
Investigate the `[MEDIUM]` defect in `main.py:2233-2238` (`_speak_done` / `tchiko-voice-done`) and surrounding `_on_agent_response_done` logic, verify all edge cases across unit and E2E tests, and produce an exact, minimal fix spec for `main.py` and unit test spec for `tests/test_live_direct_action.py`.

## 🔒 My Identity
- Archetype: explorer (`teamwork_preview_explorer`)
- Roles: Investigation, Synthesis
- Working directory: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r8_1`
- Original parent: `20f0511c-3e4e-4e32-80b5-1575e59d1540`
- Milestone: M3 (Iteration 8)

## 🔒 Key Constraints
- Read-only investigation — do NOT modify any repository files.
- Update `progress.md` and write `handoff.md` in working directory; notify parent `20f0511c-3e4e-4e32-80b5-1575e59d1540` via `send_message`.
- Do not break existing unit/E2E tests (including `TchikoApplication.__new__` bare instances, `submit_inline_prompt` fallback, direct `_on_agent_response_done` calls with `matched_entry=None` or `voice_engine.is_active=False`).

## Current Parent
- Conversation ID: `20f0511c-3e4e-4e32-80b5-1575e59d1540`
- Updated: 2026-12-26T11:38:00Z

## Investigation State
- **Explored paths**: `ORIGINAL_REQUEST.md`, `PROJECT.md`, `challenger_m3_r7_1/handoff.md`, `/tmp/challenge_m3_r7_edge.py`, `main.py:1-2350`, `tchiko/assistant_window.py:1300-1890`, `tchiko/voice_engine.py:1298-1360,3075-3099`, `tchiko/live_mode.py:140-380`, `tchiko/remote/service.py:2200-2280`, `tests/test_live_direct_action.py`, `tests/e2e_live/conftest.py`, `tests/e2e_live/test_tier1_features.py`, `tests/e2e_live/test_tier3_pairwise.py`, `tests/e2e_live/test_tier4_scenarios.py`, `tests/test_live_mode_speed.py`.
- **Key findings**:
  1. `_speak_done` (`main.py:2233-2238`) runs `generate_done_summary()` off-lock without re-checking mute/cancel/supersede/live_mode/quit before `speak()`.
  2. Crucial subtlety: checking `not self._live_turn_is_current(turn_id)` inside `_speak_done()` WOULD BREAK `test_concurrent_silent_turn_does_not_leak_drop_or_double_speak_brief` (`tests/test_live_direct_action.py:570-591`) and `test_duplicate_identical_brief_prompts_mixed_tagged_and_untagged` (`1276-1304`) where `T2` was already dispatched before `T1` completed (`turn_id=1 != _live_voice_turn=2`).
  3. Snapshotting `speak_cancel_epoch` and `speak_live_turn` under `_get_brief_state_lock()` inside `_on_agent_response_done` (alongside `speak_turn_id`, `voice_was_active`, `live_mode.is_active`, `_quitting = True` in `quit()`, and `matched_entry` flags) catches all 4 `Probe 7` failures AND `matched_entry=None` races without breaking any overlapping non-stream brief tests or bare `__new__` tests.
- **Unexplored areas**: None within scope (`Probe 3` gap 3 `[LOW]` noted as separate).

## Key Decisions Made
- Recommend epoch/live-turn snapshot (`speak_cancel_epoch`, `speak_live_turn`) rather than `self._live_turn_is_current(turn_id)` to preserve overlapping non-stream brief turns.
- Recommend `self._quitting = True` in `quit()` so mocked `live_mode.stop()` no-ops still abort in-flight `_speak_done`.

## Artifact Index
- `.agents/teamwork/explorer_m3_r8_1/BRIEFING.md` — Persistent working memory
- `.agents/teamwork/explorer_m3_r8_1/progress.md` — Liveness heartbeat
- `.agents/teamwork/explorer_m3_r8_1/handoff.md` — Final 5-component report
