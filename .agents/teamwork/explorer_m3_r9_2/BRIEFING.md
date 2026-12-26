# BRIEFING — 2026-12-26T12:03:57Z

## Mission
Investigate Probe 6B (`_on_agent_response_done` -> `_on_tchiko_response_ready` turn-currency / cancel-epoch TOCTOU) and all callers of `_on_tchiko_response_ready` to recommend a safe, backwards-compatible fix.

## 🔒 My Identity
- Archetype: teamwork_preview_explorer
- Roles: Explorer / Synthesis (read-only investigation)
- Working directory: /home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r9_2
- Original parent: e640e6f4-2ec3-45f0-a7d1-74ec91397fcc
- Milestone: M3 R9

## 🔒 Key Constraints
- Read-only investigation — do NOT modify any repository source files or tests
- Write progress.md and handoff.md in working directory
- Report completion via send_message to parent e640e6f4-2ec3-45f0-a7d1-74ec91397fcc

## Current Parent
- Conversation ID: e640e6f4-2ec3-45f0-a7d1-74ec91397fcc
- Updated: 2026-12-26T12:03:57Z

## Investigation State
- **Explored paths**:
  - `main.py` (`_voice_turn_is_muted_locked`, `_cancel_active_voice_stream`, `_on_live_mode_state`, `_route_voice_transcript`, `_dispatch_live_prompt_to_agent`, `_bump_live_voice_turn`, `_on_tchiko_response_ready`, `_on_agent_response_token`, `_on_agent_response_done`, `quit`)
  - `tchiko/agent_engine.py`, `tchiko/assistant_window.py`, `tchiko/voice_engine.py`
  - `tests/test_live_direct_action.py`, `tests/test_gtk_responsiveness.py`, `tests/test_noca_live.py`, `tests/test_live_mode_speed.py`, `tests/e2e_live/conftest.py`
  - `/tmp/challenge_*.py` & `/tmp/review_*.py`
- **Key findings**:
  - `main.py:2447-2453` releases `_get_brief_state_lock()` after `_can_speak_done_locked()` and calls `self._on_tchiko_response_ready(chosen_tagged, force_speak=True)` without `expected_live_turn` or `expected_cancel_epoch`.
  - `_voice_stream_cancel_epoch` is bumped without incrementing `_live_voice_turn` in `_cancel_active_voice_stream` (`main.py:845`, called on `"stop talking"` at `992` and in `_route_voice_transcript` at `1046` before `_bump_live_voice_turn()` at `1051`).
  - `_on_tchiko_response_ready` (`main.py:2070-2205`) also releases `_get_brief_state_lock()` at `2168` and re-acquires at `2200` without re-checking `expected_live_turn`, `expected_cancel_epoch`, or mute flags (Probe 6A/6B).
  - All callers across `main.py`, `tests/`, and `/tmp/` are 100% compatible with adding optional keyword-only `expected_live_turn: Optional[int] = None, expected_cancel_epoch: Optional[int] = None`.
- **Unexplored areas**: None within scope.

## Key Decisions Made
- Recommend passing both `expected_live_turn=speak_live_turn` and `expected_cancel_epoch=speak_cancel_epoch` at `main.py:2452`, and checking both at `main.py:2087` and `main.py:2201` (alongside Probe 6A mute checks).

## Artifact Index
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r9_2/DISPATCH.md` — dispatch log
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r9_2/BRIEFING.md` — situational awareness
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r9_2/progress.md` — liveness heartbeat
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r9_2/handoff.md` — 5-component investigation report
