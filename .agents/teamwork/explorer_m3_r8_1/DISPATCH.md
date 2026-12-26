# DISPATCH — `explorer_m3_r8_1`

- **Parent**: `teamwork_preview_orchestrator_5` (`20f0511c-3e4e-4e32-80b5-1575e59d1540`)
- **Working Directory**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r8_1`
- **Scope**: Investigate `tchiko-voice-done` (`_speak_done` at `main.py:2233-2238`) and `_on_agent_response_done` speech paths (`Probe 7` in `/tmp/challenge_m3_r7_edge.py`).
- **Required Reading**:
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md`
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/PROJECT.md`
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/challenger_m3_r7_1/handoff.md`

## 2026-12-26T11:33:38Z
Received objective from parent `20f0511c-3e4e-4e32-80b5-1575e59d1540`:
1. Trace every path reaching `_speak_done()` (`main.py:2135-2250`), including `matched_entry` present vs `None` (mock `assistant_win` / `submit_inline_prompt` fallback), `turn_id` present vs `None`, `TchikoApplication.__new__` bare instances (`tests/test_live_direct_action.py:1685`), `"stop talking"`, `_on_live_mode_state("off")`, `2B` supersede, and `quit()`.
2. Check subtle edge cases (`T1`/`T2` in `generate_done_summary()`, `matched_entry is None`, `quit()`, `voice_engine.is_active`).
3. Produce an exact, minimal fix spec for `main.py` and unit test spec for `tests/test_live_direct_action.py`.
