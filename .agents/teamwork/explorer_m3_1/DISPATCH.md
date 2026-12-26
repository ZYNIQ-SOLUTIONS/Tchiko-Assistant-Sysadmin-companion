# DISPATCH — `explorer_m3_1`

- **Agent**: `explorer_m3_1` (`teamwork_preview_explorer`)
- **Working Directory**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_1`
- **Authoritative Request**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md`
- **Scope**: `PROJECT.md` M3 (F10, F11, F13 — Desktop Live Mode router, off-GTK dispatch, guardrails)

## Task
Read `ORIGINAL_REQUEST.md`, `PROJECT.md`, and `TEST_INFRA.md`. Investigate (read-only):
- `main.py` (Live Mode transcript routing, `classify_voice_turn`, `try_noca_live_command`, `process_prompt_async`, `VerbalConfirmGate`, `KillSwitch`, `CorrectionWindow`, stale-turn suppression, GTK thread vs worker thread dispatch)
- `tchiko/live_mode.py`, `tchiko/live_upgrade.py`, `tchiko/live_guardrails.py`, `tchiko/early_start.py`
- Existing tests: `tests/test_live_direct_action.py`, `tests/test_live_mode.py`, `tests/test_live_mode_enhancements.py`, and failing E2E tests for F11 & F13 (`T1-F11-01,02,04,06`, `T1-F13-01,02`, and related T3/T4 failures).
Produce a precise implementation plan (without modifying any source files) specifying exact line-level changes needed in `main.py`, `tchiko/live_mode.py`, `tchiko/live_upgrade.py` (respecting M3 exclusive write ownership) to pass all F10/F11/F13 requirements and E2E tests while preserving safety guardrails and non-Live chat.
Write `handoff.md` in your working directory and notify `07736691-a568-4e63-aa98-265722fc558b`.
