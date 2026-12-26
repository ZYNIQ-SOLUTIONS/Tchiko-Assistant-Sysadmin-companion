# BRIEFING — 2026-12-26T11:37:00Z

## Mission
Investigate the `[LOW]` pre-submit TOCTOU defect (`between_aborted_check_and_submit` in `main.py:1374-1429` and `submit_live_prompt_off_gtk` in `tchiko/assistant_window.py:1355-1446`) plus `reviewer_m3_r7_1`'s minor caveat (`main.py:813-836`), and design a clean, backward-compatible fix.

## 🔒 My Identity
- Archetype: teamwork_preview_explorer
- Roles: explorer, synthesizer
- Working directory: /home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r8_2
- Original parent: 20f0511c-3e4e-4e32-80b5-1575e59d1540
- Milestone: m3_r8

## 🔒 Key Constraints
- Read-only investigation — do NOT modify any repository files
- Update `progress.md` in working directory
- Write `handoff.md` in working directory and notify parent `20f0511c-3e4e-4e32-80b5-1575e59d1540` via `send_message`

## Current Parent
- Conversation ID: 20f0511c-3e4e-4e32-80b5-1575e59d1540
- Updated: 2026-12-26T11:37:00Z

## Investigation State
- **Explored paths**: `ORIGINAL_REQUEST.md`, `PROJECT.md`, `challenger_m3_r7_1/handoff.md`, `reviewer_m3_r7_1/handoff.md`, `/tmp/challenge_m3_r7_edge.py`, `/tmp/challenge_m3_r6_edge.py`, `/tmp/challenge_m3_r2_probes.py`, `/tmp/challenge_m3_r2_extra.py`, `main.py` (`170-250`, `780-900`, `1045-1145`, `1200-1500`, `1770-1855`, `2220-2300`), `tchiko/assistant_window.py` (`580-630`, `1290-1520`, `1730-1830`), `tests/test_live_direct_action.py`, `tests/test_gtk_responsiveness.py`
- **Key findings**:
  1. `main.py:1374-1429` releases `_get_brief_state_lock()` at `1378` before `off_gtk_submit(...)` (`1392`/`1404`), `GLib.idle_add(submit_inline_prompt, ...)` (`1411`), and `engine.process_prompt_async(...)` (`1419`), and `assistant_window.py:1355-1446` only checks `_destroyed`, not Live Mode abort.
  2. Test stubs in `tests/test_live_direct_action.py:419,643` and `/tmp/challenge_m3_r2_extra.py:79` return `None` from `submit_live_prompt_off_gtk`, so `main.py:1405` MUST NOT treat every `None` return as abort; checking `res is False or getattr(assistant_win, "_destroyed", False) or (res is None and _should_abort_submit())` preserves all stubs while rolling back aborts.
  3. `should_abort` must be checked OUTSIDE `_task_seq_lock` in `submit_live_prompt_off_gtk` (at entry `1368` and inside `try:` before `process_prompt_async` at `1424`) to prevent lock-order inversion with `_brief_state_lock`.
  4. `_on_live_mode_state("off")` (`main.py:813-836`) can capture `extra_stream = getattr(self, "_active_voice_stream", None)` before clearing it at `830` and cancel `extra_stream` outside the lock, matching `quit()` (`2263-2275`).
- **Unexplored areas**: None within scoped objective.

## Key Decisions Made
- Designed backward-compatible fix across `main.py` and `tchiko/assistant_window.py` using `_callable_accepts_kwargs(..., "should_abort")`, `(res is None and _should_abort_submit())`, leaf-lock isolation, and `extra_stream` cleanup in `_on_live_mode_state`.

## Artifact Index
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r8_2/DISPATCH.md` — Dispatch log
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r8_2/BRIEFING.md` — Working memory
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r8_2/progress.md` — Liveness heartbeat
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r8_2/handoff.md` — Final 5-component exploration & design handoff report
