# DISPATCH — `explorer_m3_r7_3`

- **Parent**: `teamwork_preview_orchestrator_5` (`20f0511c-3e4e-4e32-80b5-1575e59d1540`)
- **Working Directory**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r7_3`
- **Scope**: Check test compatibility & any other pre-registration/lifecycle edge cases across `main.py`, `tests/test_live_direct_action.py`, `tests/test_live_mode_speed.py`, `tests/e2e_live/`, and `/tmp/challenge_m3_r6_edge.py`.
- **Required Reading**:
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md`
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/PROJECT.md`
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/challenger_m3_r6_1/handoff.md`

## 2026-12-26T11:06:25Z
You are `explorer_m3_r7_3` (read-only `teamwork_preview_explorer`).
Parent: `20f0511c-3e4e-4e32-80b5-1575e59d1540`.
OBJECTIVE:
Audit test compatibility, regression risk, and any adjacent pre-registration/cancellation/shutdown edge cases across `main.py`, `tests/test_live_direct_action.py`, `tests/test_live_mode_speed.py`, `tests/test_live_mode_enhancements.py`, and `tests/e2e_live/`:
1. Inspect how `tests/test_live_direct_action.py`, `tests/test_live_mode_speed.py`, and `tests/e2e_live/` (`test_tier1_features.py`, `test_tier2_boundaries.py`, `test_tier3_pairwise.py`, `test_tier4_scenarios.py`, `conftest.py`) stub `TchikoApplication`, `live_mode`, `_route_voice_transcript`, `_dispatch_live_prompt_to_agent`, `_on_live_mode_state`, and `_cancel_active_voice_stream`.
2. Verify whether checking `live_mode.is_active is False` or bumping `_live_voice_turn` in `_on_live_mode_state("off")` or checking `_voice_speech_mute_turn` could break ANY existing unit or E2E test (e.g., tests that toggle `live_mode.is_active` or test `TchikoApplication.__new__` without `live_mode`).
3. Check if there are any other pre-registration races in `main.py` similar to `1D` and `3A`: e.g. `stop_desktop` instant voice control, `EarlyStartController` pre-execution vs `"off"`/`"stop talking"`, `quit()` vs in-flight `tchiko-voice-router` thread, or `turn_id` supersede (`2B`) before `_register_voice_turn_brief_state`.
4. Also note what unit tests should be added to `tests/test_live_direct_action.py` to permanently lock down `1D`/`1D-bis` and `3A`/`3A-bis` (without touching `antigravity.yaml`).
