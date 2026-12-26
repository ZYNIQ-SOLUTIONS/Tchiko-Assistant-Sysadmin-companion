# BRIEFING — 2026-12-26T11:39:00Z

## Mission
Audit all remaining delayed callbacks, background threads, and GLib idle closures in `main.py` and `tchiko/assistant_window.py` (plus `tchiko/agent_engine.py` and test compatibility) to ensure no Probe-7-like speech or dispatch leaks remain.

## 🔒 My Identity
- Archetype: teamwork_preview_explorer
- Roles: explorer, synthesizer
- Working directory: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r8_3`
- Original parent: `20f0511c-3e4e-4e32-80b5-1575e59d1540`
- Milestone: M3 (R8)

## 🔒 Key Constraints
- Read-only investigation — do NOT modify any repository files
- Do NOT mutate `antigravity.yaml`
- Write outputs only in `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r8_3`

## Current Parent
- Conversation ID: `20f0511c-3e4e-4e32-80b5-1575e59d1540`
- Updated: 2026-12-26T11:39:00Z

## Investigation State
- **Explored paths**: `ORIGINAL_REQUEST.md`, `PROJECT.md`, `challenger_m3_r7_1/handoff.md`, `/tmp/challenge_m3_r7_edge.py`, `main.py` (full), `tchiko/assistant_window.py` (full), `tchiko/agent_engine.py` (`process_prompt_async`, `_handle_prompt`, desktop narrate hooks), `tchiko/live_mode.py` (full), `tchiko/voice_engine.py` (`speak`, `speak_ack`, `narrate_action`, `generate_done_summary`), `tchiko/config_manager.py` (`unsubscribe`), `tests/test_live_direct_action.py`, `tests/test_gtk_responsiveness.py`, `tests/test_noca_live.py`, `tests/test_live_mode_speed.py`, `tests/e2e_live/*`.
- **Key findings**: Found 7 concrete leak/TOCTOU vectors across `main.py` and `tchiko/assistant_window.py` (plus `_speak_done` Probe 7 and `force_speak=True` sibling leak at `main.py:2227`), and identified critical test-compatibility constraints across `tests/test_live_direct_action.py`, `tests/test_noca_live.py`, `tests/test_gtk_responsiveness.py`, and `tests/e2e_live/`.
- **Unexplored areas**: None within assigned scope.

## Key Decisions Made
- Recommend `spawn_cancel_epoch`/`spawn_live_turn` comparison in `_speak_done` instead of `_live_turn_is_current(turn_id)` so both Probe 7 (`supersede_2b`) and overlapping-brief tests in `tests/test_live_direct_action.py:591,865,1197,1302` pass.
- Preserve `_talk_is_stopped` (`live_mode.is_active is False and not voice_engine.is_active`) for `tests/test_noca_live.py:228`.
- Preserve `assistant_window.submit_live_prompt_off_gtk` default signature and `agent_engine.process_prompt_async` `live_direct` / `prompt` kwargs for `tests/test_gtk_responsiveness.py` and `tests/e2e_live/*`.

## Artifact Index
- `.agents/teamwork/explorer_m3_r8_3/DISPATCH.md` — Dispatch log
- `.agents/teamwork/explorer_m3_r8_3/BRIEFING.md` — Situational awareness
- `.agents/teamwork/explorer_m3_r8_3/progress.md` — Heartbeat log
- `.agents/teamwork/explorer_m3_r8_3/handoff.md` — Final 5-component audit report
