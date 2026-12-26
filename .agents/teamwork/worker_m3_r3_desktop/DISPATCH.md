# DISPATCH — `worker_m3_r3_desktop`

- **Parent Orchestrator**: `teamwork_preview_orchestrator_3` (`bdf81517-8ae4-45a0-939f-4a9cce50c9e4`)
- **Working Directory**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/worker_m3_r3_desktop`
- **Project Root**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`
- **Mandatory Reads**:
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md`
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/PROJECT.md`
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/challenger_m3_r2_1/handoff.md`
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/reviewer_m3_r2_1/handoff.md`
- **Exclusive Write Ownership**:
  - `main.py`
  - `tests/test_live_direct_action.py`
  (Do NOT modify `tchiko/remote/service.py`, `tchiko/assistant_window.py`, `tchiko/virtual_cursor.py`, `antigravity.yaml`, or any M1/M2 files.)

## 2026-12-26T09:38:26Z

Assigned as `worker_m3_r3_desktop` to remediate the 2 Desktop findings from `challenger_m3_r2_1` (M3 Iteration 3):
1. `[HIGH]` `_pending_brief_prompts` / `_live_brief_requested` / `_tchiko_response_spoken` leak, cross-turn bleed, and speech drop (`main.py:1013-1025, 1287-1365`).
2. `[MEDIUM]` `_StandbyDispatchPool` `handover_sec` & `submit()`/`shutdown()` race (`main.py:237-264, 853`).
3. Add regression tests in `tests/test_live_direct_action.py` and clean unused `MagicMock` import on line 14.

Exclusive Write Ownership: `main.py`, `tests/test_live_direct_action.py`.
