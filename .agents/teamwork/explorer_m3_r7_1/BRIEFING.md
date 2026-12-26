# BRIEFING — 2026-12-26T11:10:00Z

## Mission
Investigate `[MEDIUM]` pre-registration race `3A` / `3A-bis` (`_on_live_mode_state("off" | "" | "stopped")` in `main.py`) and verify fix safety, lock ordering, and test compatibility across `tests/`.

## 🔒 My Identity
- Archetype: teamwork_preview_explorer
- Roles: explorer, synthesizer
- Working directory: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r7_1`
- Original parent: `20f0511c-3e4e-4e32-80b5-1575e59d1540`
- Milestone: M3 (Iteration 7)

## 🔒 Key Constraints
- Read-only investigation — do NOT modify any repository files.
- Write `progress.md` and `handoff.md` in working directory with exact `file:line` citations and minimal fix spec for `worker_m3_r7_desktop`.

## Current Parent
- Conversation ID: `20f0511c-3e4e-4e32-80b5-1575e59d1540`
- Updated: 2026-12-26T11:10:00Z

## Investigation State
- **Explored paths**: `main.py:1-2250`, `tchiko/live_mode.py`, `tchiko/voice_engine.py`, `tchiko/assistant_window.py`, `tchiko/ghost_widget.py`, `tchiko/live_config.py`, `tests/test_live_direct_action.py`, `tests/test_live_mode_speed.py`, `tests/test_live_mode_enhancements.py`, `tests/test_noca_live.py`, `tests/test_gtk_responsiveness.py`, `tests/test_live_mode.py`, `tests/e2e_live/*`, `/tmp/challenge_m3_r6_edge.py`
- **Key findings**:
  1. `_brief_state_lock` is a strict leaf lock; bumping `_live_voice_turn` + resetting `_voice_speech_mute_turn = 0` under `_get_brief_state_lock()` in `_on_live_mode_state("off" | "" | "stopped")` and `quit()` introduces zero deadlocks.
  2. TOCTOU race window exists if `_live_turn_is_current(turn_id)` / `live_mode.is_active` is only checked *before* `_register_voice_turn_brief_state` — must ALSO check under `_get_brief_state_lock()` inside `_register_voice_turn_brief_state` AND right before `set_agent_busy(True)` and dispatch in `_dispatch_live_prompt_to_agent`.
  3. **Test compatibility catch**: `tests/test_noca_live.py:228, 252-271` (`TestDesktopNocaRouting.test_casual_speech_does_not_start_noca`) sets `app.live_mode = SimpleNamespace(is_active=False, upgrade=None)` and `app.voice_engine.is_active = True`, and calls `app._route_voice_transcript("how are you today")` expecting `intent == "talk"` to run and record a turn. An unconditional `live_mode.is_active is False` check in `intent == "talk"` would break that test; checking `_live_turn_is_current(turn_id)` + `(live_mode.is_active is False and not voice_engine.is_active)` in `intent == "talk"` closes `LiveModeController.stop()` while preserving `test_noca_live.py`.
- **Unexplored areas**: None within assigned scope.

## Key Decisions Made
- Recommend atomic check inside `_register_voice_turn_brief_state` + post-registration re-checks in `_dispatch_live_prompt_to_agent`, and `(live_mode.is_active is False and not voice_engine.is_active)` + `_live_turn_is_current` in `intent == "talk"`.

## Artifact Index
- `.agents/teamwork/explorer_m3_r7_1/BRIEFING.md` — Persistent working memory
- `.agents/teamwork/explorer_m3_r7_1/progress.md` — Liveness heartbeat
- `.agents/teamwork/explorer_m3_r7_1/handoff.md` — Final investigation report and fix spec
