# BRIEFING — 2026-12-26T10:43:00Z

## Mission
Investigate Scenario `6B` (concurrent typed non-live chat `from_voice=False` leaking `<tchiko_response>` into an active live voice brief turn) across `tchiko/assistant_window.py`, `main.py`, and `tchiko/agent_engine.py`, and propose an exact zero-regression fix.

## 🔒 My Identity
- Archetype: Explorer (Read-Only)
- Roles: Explorer, Synthesizer
- Working directory: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r6_2`
- Original parent: `65ed4270-c8b9-4611-a154-1dfcb8ca2e6f`
- Milestone: M3 Iteration 6

## 🔒 Key Constraints
- Read-only investigation — do NOT implement or modify repo files
- Write only to `.agents/teamwork/explorer_m3_r6_2/` (`progress.md`, `handoff.md`, `BRIEFING.md`, `DISPATCH.md`)
- Do not leave `antigravity.yaml` mutated

## Current Parent
- Conversation ID: `65ed4270-c8b9-4611-a154-1dfcb8ca2e6f`
- Updated: 2026-12-26T10:43:00Z

## Investigation State
- **Explored paths**:
  - `tchiko/assistant_window.py:122-220, 1294-1471, 1600-1799`
  - `main.py:421-470, 589-592, 713-742, 1130-1300, 1521-1990`
  - `tchiko/agent_engine.py:256-450, 612-780, 960-1020, 2130-2170`
  - `tchiko/live_config.py`, `/tmp/challenge_m3_r5_concurrency.py`
  - `tests/test_gtk_responsiveness.py`, `tests/test_live_direct_action.py`, `tests/test_live_mode_enhancements.py`, `tests/test_live_monitor.py`, `tests/test_noca_live.py`, `tests/e2e_live/conftest.py`
- **Key findings**:
  1. `_dispatch_prompt` (`assistant_window.py:1460-1471`) omits `on_tchiko_response`, so typed GUI chat (`from_voice=False`) falls back to `engine._on_tchiko_response` (`app._on_tchiko_response_ready`, `main.py:458`) -> `turn_entry=None` branch (`main.py:1699-1738`) hijacks `turns[-1]` (Scenario 6B).
  2. Passing `on_tchiko_response=lambda _r: None` (gated via `inspect.signature`) ONLY when `not from_voice` blocks typed chat leaks while preserving fallback `submit_inline_prompt(..., from_voice=True)`.
  3. Secondary concurrency hazards found in `main.py`: `_on_agent_response_token` (`1783-1814`) can match `tid` (`_task_seq`) against `item["turn_id"]` (`_live_voice_turn`) or `active_stream` when `from_voice=False`; `_on_agent_response_done` (`1824, 1865-1970`) can speak typed chat (`last_tchiko_response` / `generate_done_summary`) or touch `suppressed` when `silent_actions=False` & `speak_completions=True` because it checks `(from_voice or self.voice_engine.is_active)`.
- **Unexplored areas**: None within M3 Scenario 6B scope.

## Key Decisions Made
- Recommend primary fix in `tchiko/assistant_window.py` (`_dispatch_prompt` and defensive symmetry in `submit_live_prompt_off_gtk`) plus companion guards in `main.py` (`_on_agent_response_token` and `_on_agent_response_done`) for `turn_entry is None and not from_voice` / `bound_turn is None and not from_voice`.

## Artifact Index
- `.agents/teamwork/explorer_m3_r6_2/DISPATCH.md` — Dispatch log
- `.agents/teamwork/explorer_m3_r6_2/BRIEFING.md` — Persistent working memory
- `.agents/teamwork/explorer_m3_r6_2/progress.md` — Liveness heartbeat
- `.agents/teamwork/explorer_m3_r6_2/handoff.md` — Final 5-component report
