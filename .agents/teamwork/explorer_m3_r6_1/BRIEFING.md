# BRIEFING — 2026-12-26T10:38:32Z

## Mission
Investigate `main.py` and `/tmp/challenge_m3_r5_concurrency.py` Scenarios 2A and 2B (cancelled/superseded `VoiceStreamSession` resurrection on turn completion) and propose minimal, race-free state flag(s) and guards.

## 🔒 My Identity
- Archetype: explorer
- Roles: explorer, synthesizer
- Working directory: /home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r6_1
- Original parent: 65ed4270-c8b9-4611-a154-1dfcb8ca2e6f
- Milestone: M3 Iteration 6

## 🔒 Key Constraints
- Read-only investigation — do NOT implement
- Write only to working directory (`progress.md`, `handoff.md`, `BRIEFING.md`, `DISPATCH.md`)
- Must check existing tests (`test_live_direct_action.py`, `test_tier1_features.py`, `test_tier2_boundaries.py`, `test_tier4_scenarios.py`) and `challenge_m3_r4_probes.py` so proposed fix does not break existing expectations

## Current Parent
- Conversation ID: 65ed4270-c8b9-4611-a154-1dfcb8ca2e6f
- Updated: 2026-12-26T10:42:00Z

## Investigation State
- **Explored paths**:
  - `main.py` (lines 160-290, 350-500, 680-1660, 1650-2000)
  - `/tmp/challenge_m3_r5_concurrency.py` (full Scenario 1-6)
  - `/tmp/challenge_m3_r4_probes.py` (full probe_r4_1..4)
  - `tchiko/voice_engine.py` (`VoiceStreamSession`), `tchiko/assistant_window.py`, `tchiko/remote/service.py`
  - `tests/test_live_direct_action.py`, `tests/test_live_mode_speed.py`, `tests/e2e_live/conftest.py`, `tests/e2e_live/test_tier1_features.py`, `tests/e2e_live/test_tier2_boundaries.py`, `tests/e2e_live/test_tier4_scenarios.py`
- **Key findings**:
  - Root cause of 2A/2B: clearing `item["stream"] = None` in `_cancel_active_voice_stream()` (`main.py:767`) and `_dispatch_live_prompt_to_agent()` (`main.py:1168`), plus rejecting `stale_stream` (`main.py:1161-1162`), erases cancellation/supersede state so `_on_agent_response_done` (`main.py:1850-1970`) sees `turn_stream is None` and `already_spoken is False` and falls through to `generate_done_summary` + `voice_engine.speak(interrupt=...)`.
  - Critical distinction: `Scenario 1/3/5/7`, `1E-i..iii`, `3A..3C`, and `test_live_direct_action.py` rely on overlapping non-streaming (`stream_tts=False` or `prefer_tag=True`) brief turns still speaking when a newer transcript arrives at `main.py:906`. Therefore `mute_pending=False` on new transcripts must ONLY mark turns whose `VoiceStreamSession` was actually cancelled/superseded (`stream_cancelled=True`), whereas `"stop talking"` (`mute_speech`, `main.py:852`) passes `mute_pending=True` to set `speech_muted=True` on all currently in-flight `_voice_turns` entries regardless of `(stream_tts, prefer_tag)`.
  - `_voice_stream_cancel_epoch` closes the lock-gap race while `start_stream_session()` executes outside `_get_brief_state_lock()`.
  - Bare `TchikoApplication.__new__` tests (`test_live_mode_speed.py`, `test_live_direct_action.py`) require `getattr(self, "_voice_stream_cancel_epoch", 0)` safe access.
- **Unexplored areas**: None within scope.

## Key Decisions Made
- Recommended dual per-turn flags (`stream_cancelled`, `speech_muted`) + `_voice_stream_cancel_epoch` in `main.py`.

## Artifact Index
- `.agents/teamwork/explorer_m3_r6_1/DISPATCH.md` — Dispatch log
- `.agents/teamwork/explorer_m3_r6_1/BRIEFING.md` — Situational awareness index
- `.agents/teamwork/explorer_m3_r6_1/progress.md` — Liveness heartbeat
- `.agents/teamwork/explorer_m3_r6_1/handoff.md` — Final 5-component analysis report
