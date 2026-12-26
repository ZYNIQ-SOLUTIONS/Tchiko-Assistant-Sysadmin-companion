# DISPATCH — `explorer_m3_3`

- **Agent**: `explorer_m3_3` (`teamwork_preview_explorer`)
- **Working Directory**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_3`
- **Authoritative Request**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md`
- **Scope**: `PROJECT.md` M3 (F14, F15 — `VirtualRedCursor`, pointer preserve/restore optimization, and GTK `_tick_avatars` visibility guard)

## Task
Read `ORIGINAL_REQUEST.md`, `PROJECT.md`, and `TEST_INFRA.md`. Investigate (read-only):
- `tchiko/desktop_agent.py` (pointer query/restore overhead, `preserve_system_pointer`, instant `0.0s` drag hop, `should_use_virtual_red_cursor`)
- `tchiko/virtual_cursor.py`
- `tchiko/assistant_window.py` (`_tick_avatars` idle/hidden CPU/timer overhead and `T1-F15-04` failure)
- Existing tests: `tests/test_desktop_agent.py`, `tests/test_gtk_responsiveness.py`, `tests/e2e_live/test_tier1_features.py` (`T1-F14-*`, `T1-F15-04`).
Produce a precise implementation plan (without modifying any source files) specifying exact changes needed in `tchiko/desktop_agent.py`, `tchiko/virtual_cursor.py`, and `tchiko/assistant_window.py` to pass all F14/F15 requirements and optimize pointer restore & hidden GTK avatar ticking.
Write `handoff.md` in your working directory and notify `07736691-a568-4e63-aa98-265722fc558b`.
