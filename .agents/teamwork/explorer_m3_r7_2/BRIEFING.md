# BRIEFING — 2026-12-26T11:10:00Z

## Mission
Investigate `[MEDIUM]` pre-registration race `1D` / `1D-bis` (`"stop talking"` / `ctrl == "mute_speech"` vs pre-registration voice turns) in `main.py`, `voice_engine.py`, and `assistant_window.py`, and propose an exact, clean fix.

## 🔒 My Identity
- Archetype: teamwork_preview_explorer
- Roles: explorer, synthesizer
- Working directory: /home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r7_2
- Original parent: 20f0511c-3e4e-4e32-80b5-1575e59d1540
- Milestone: m3_r7

## 🔒 Key Constraints
- Read-only investigation — do NOT implement or modify any repository files
- Only write metadata/reports to own working directory

## Current Parent
- Conversation ID: 20f0511c-3e4e-4e32-80b5-1575e59d1540
- Updated: 2026-12-26T11:10:00Z

## Investigation State
- **Explored paths**:
  - `.agents/teamwork/ORIGINAL_REQUEST.md`, `PROJECT.md`, `.agents/teamwork/challenger_m3_r6_1/handoff.md`
  - `/tmp/challenge_m3_r6_edge.py` (reproduced `1D`, `1D-bis`, `3A`, `3A-bis` failures locally)
  - `main.py` (`__init__`, `_cancel_active_voice_stream`, `_on_live_mode_state`, `_on_voice_transcript`, `_route_voice_transcript`, `_dispatch_live_prompt_to_agent`, `_bump_live_voice_turn`, `_finish_covered_early_start`, `_run_matched_live_desktop`, `_register_voice_turn_brief_state`, `_on_tchiko_response_ready`, `_on_agent_response_token`, `_on_agent_response_done`, `quit`)
  - `tchiko/voice_engine.py` (`VoiceStreamSession`, `detect_instant_voice_control`, `start_stream_session`, `speak`, `speak_ack`, `stop_speaking`, `stream_casual_reply`)
  - `tchiko/assistant_window.py` (`submit_live_prompt_off_gtk`, `_dispatch_prompt`, `_on_response_complete`)
  - `tchiko/live_mode.py`, `tchiko/remote/service.py`, `tests/test_live_direct_action.py`, `tests/test_live_mode_speed.py`, `tests/test_gtk_responsiveness.py`, `tests/e2e_live/conftest.py`
- **Key findings**:
  - `ctrl == "mute_speech"` (`main.py:893-896`) does NOT bump `_live_voice_turn`; `_cancel_active_voice_stream(mute_pending=True)` (`main.py:760-784`) only mutes existing `_voice_turns` entries, missing pre-registration turns (`1D`, `1D-bis`).
  - `_voice_speech_mute_turn` watermark (`max(_voice_speech_mute_turn, _live_voice_turn)` under `_get_brief_state_lock()`) + checking `turn_id <= _voice_speech_mute_turn` inside `_register_voice_turn_brief_state` fixes `_dispatch_live_prompt_to_agent`, preserving `T2` (`2 > 1`) unmuted after `"stop talking"` on `T1` (`1 <= 1`).
  - Subtle gap found: `intent == "talk"` (`main.py:1021-1092`), NOCA (`main.py:1136-1140`), and matched-desktop/early-start (`main.py:1516-1530, 1590-1603`) bypass `_register_voice_turn_brief_state` and would still speak after pre-registration `"stop talking"` unless also gated by `turn_id <= _voice_speech_mute_turn`!
  - Subtle interaction found: `_on_live_mode_state("off")` (`main.py:789-818`) MUST NOT reset `_voice_speech_mute_turn = 0` (only `quit()` should reset it alongside `_live_voice_turn = 0`), otherwise toggling Live Mode off-then-on while `T1` is pre-registration could unmute `T1`.
  - No changes needed in `tchiko/voice_engine.py` or `tchiko/assistant_window.py`; `main.py` alone suffices cleanly.
- **Unexplored areas**: None within scope.

## Key Decisions Made
- Completed full read-only trace and synthesized concrete `main.py`-only fix recommendation in `handoff.md`.

## Artifact Index
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r7_2/DISPATCH.md` — recorded dispatch
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r7_2/BRIEFING.md` — working memory
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r7_2/progress.md` — liveness heartbeat
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r7_2/handoff.md` — 5-component investigation & fix specification
