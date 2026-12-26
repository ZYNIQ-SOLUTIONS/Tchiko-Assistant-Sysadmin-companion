# BRIEFING — 2026-12-26T10:09:11Z

## Mission
Investigate `tchiko/assistant_window.py`, its callers, mocks, and tests to design clean per-turn `tid` / callback forwarding in `submit_live_prompt_off_gtk` and related methods.

## 🔒 My Identity
- Archetype: explorer
- Roles: Read-only explorer, synthesis
- Working directory: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r5_2`
- Original parent: `65ed4270-c8b9-4611-a154-1dfcb8ca2e6f`
- Milestone: M3 Iteration 5

## 🔒 Key Constraints
- Read-only investigation — do NOT modify any repository files
- Write only to `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r5_2` (`progress.md`, `handoff.md`, `BRIEFING.md`, `DISPATCH.md`)
- Update `progress.md` with `Last visited: [UTC timestamp]`

## Current Parent
- Conversation ID: `65ed4270-c8b9-4611-a154-1dfcb8ca2e6f`
- Updated: 2026-12-26T10:09:11Z

## Investigation State
- **Explored paths**: `tchiko/assistant_window.py`, `main.py`, `tchiko/agent_engine.py`, `tchiko/remote/service.py`, `tests/test_gtk_responsiveness.py`, `tests/test_live_direct_action.py`, `tests/test_live_monitor.py`, `tests/e2e_live/conftest.py`, `/tmp/review_m3_r4_real_engine_flip.py`, `/tmp/review_m3_r4_adversarial.py`, `/tmp/challenge_m3_r4_probes.py`, `/tmp/challenge_m3_r3_probes.py`, `/tmp/challenge_m3_e2e_wire.py`
- **Key findings**:
  - `submit_live_prompt_off_gtk` (`assistant_window.py:1308-1350`) allocates `tid` under `_task_seq_lock`, queues 4-arg `_attach_live_task_ui`, passes `tid` to `on_response_token`, and returns `None` without `on_tchiko_response`.
  - `_attach_live_task_ui` MUST stay 4-arg (`test_gtk_responsiveness.py:349`), `on_response_done` MUST stay 3-arg (`review_m3_r4_real_engine_flip.py:121`), and `main.py` MUST inspect `off_gtk_submit` signature because mocks omit `**kwargs` (`test_live_direct_action.py:420`).
  - Baseline `tests/test_gtk_responsiveness.py` passed (`11 passed, 6 subtests passed in 1.04s`).
- **Unexplored areas**: None within assigned scope (`tchiko/agent_engine.py` deep dive is with peer `explorer_m3_r5_1`).

## Key Decisions Made
- Recommend `submit_live_prompt_off_gtk` return `Optional[int]` (`tid` or `None`) and accept optional keyword-only `on_response_token`, `on_response_done`, `on_tchiko_response` callbacks, storing `on_response_done` in `_task_done_callbacks[tid]` and forwarding `on_tchiko_response` via `inspect.signature`.

## Artifact Index
- `.agents/teamwork/explorer_m3_r5_2/progress.md` — liveness heartbeat
- `.agents/teamwork/explorer_m3_r5_2/handoff.md` — final 5-component analysis report
