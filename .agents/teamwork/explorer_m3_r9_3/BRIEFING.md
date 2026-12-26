# BRIEFING — 2026-12-26T12:04:00Z

## Mission
Investigate Probe 6C (`TchikoAssistantWindow._on_tool_update` fallback to unbound `on_tool_progress` after task completion/error/abort) and design a clean, bounded-memory, `__new__`-safe fix.

## 🔒 My Identity
- Archetype: teamwork_preview_explorer
- Roles: explorer
- Working directory: /home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r9_3
- Original parent: e640e6f4-2ec3-45f0-a7d1-74ec91397fcc
- Milestone: m3_r9

## 🔒 Key Constraints
- Read-only investigation — do NOT implement or modify any repository source files or tests
- Write progress.md (with Last visited) and handoff.md in working directory
- Report completion via send_message to parent e640e6f4-2ec3-45f0-a7d1-74ec91397fcc

## Current Parent
- Conversation ID: e640e6f4-2ec3-45f0-a7d1-74ec91397fcc
- Updated: 2026-12-26T12:04:00Z

## Investigation State
- **Explored paths**:
  - `.agents/teamwork/ORIGINAL_REQUEST.md`, `PROJECT.md`, `.agents/teamwork/challenger_m3_r8_1/handoff.md`, `/tmp/challenge_m3_r8_edge.py`
  - `tchiko/assistant_window.py` (`1-250`, `580-650`, `1150-2007`), `tchiko/agent_engine.py` (`610-730`), `main.py` (`185-230`, `720-800`, `1475-1600`, `1900-1925`, `2207-2360`)
  - `tests/test_gtk_responsiveness.py`, `tests/test_live_direct_action.py`, `tests/test_live_monitor.py`, `tests/e2e_live/test_tier1_features.py`, `test_tier2_boundaries.py`, `test_tier3_pairwise.py`
- **Key findings**:
  - `Probe 6C` root cause confirmed in `tchiko/assistant_window.py:1766-1792` & `1833-1845` (plus abort cleanup gaps in `1313-1320`, `1345-1349`, `1426-1437`): `_on_response_complete` pops `tid` from `_task_tool_callbacks` and `_active_tasks`, and `_cleanup_failed_live_task`/`_attach_live_task_ui` discard `tid` from `_aborted_live_tids`, leaving no memory that `tid` was live-bound; late `_on_tool_update` then falls back to unbound `self.on_tool_progress`.
  - No `_on_error` or `_on_stream_chunk` methods exist on `TchikoAssistantWindow`; engine errors route through `on_state_change("alert")`, `on_token`, and `on_complete` (`_on_response_complete`), while streaming tokens route through `_on_tok_fast` (`main.py:2207-2265`) and `_append_token`/`_flush_stream` (`1807-1831`, guarded by `task is None`).
  - `tests/e2e_live/test_tier{1,2,3}*.py` use `TchikoAssistantWindow.__new__(TchikoAssistantWindow)`; `tests/test_live_direct_action.py:2510-2513` & `/tmp/challenge_m3_r8_edge.py:283-297` assert `_aborted_live_tids == set()`, `_task_tool_callbacks == {}`, `_task_done_callbacks == {}`, `_active_tasks == {}`.
- **Unexplored areas**: None within scope.

## Key Decisions Made
- Recommend bounded `OrderedDict` tracking (`_MAX_TRACKED_LIVE_TIDS = 512`) for `_live_bound_tids` and `_live_submitted_tids` under `_get_task_seq_lock()` (matching `main.py:_get_brief_state_lock()`), preserving `_aborted_live_tids` drain semantics and non-live `on_tool_progress` fallback 100%.

## Artifact Index
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r9_3/DISPATCH.md` — Dispatch log
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r9_3/BRIEFING.md` — Working memory
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r9_3/progress.md` — Heartbeat log
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r9_3/handoff.md` — Final 5-component analysis & fix report
