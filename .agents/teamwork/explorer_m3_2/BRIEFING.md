# BRIEFING — 2026-12-26T08:54:00Z

## Mission
Design an exact, line-referenced implementation plan for `tchiko/remote/service.py` (Milestone M3: F12, F13) so Remote Control Live Mode mirrors Desktop Live Mode direct-execute fast path, optional brief/follow-up/NOCA opt-in, instant voice controls, deterministic desktop matches, guardrail/RBAC parity, and `silent_actions` enforcement.

## 🔒 My Identity
- Archetype: teamwork_preview_explorer
- Roles: explorer_m3_2
- Working directory: /home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_2
- Original parent: 07736691-a568-4e63-aa98-265722fc558b
- Milestone: M3 (F12, F13)

## 🔒 Key Constraints
- Read-only investigation — do NOT implement or modify source files
- Write only to `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_2`
- Do NOT modify `antigravity.yaml`
- Reference exact file paths and line numbers for all findings and proposed changes

## Current Parent
- Conversation ID: 07736691-a568-4e63-aa98-265722fc558b
- Updated: 2026-12-26T08:54:00Z

## Investigation State
- **Explored paths**:
  - `tchiko/remote/service.py` (lines 1-2358)
  - `tchiko/remote/server.py` (lines 1-674)
  - `tchiko/live_guardrails.py` (lines 1-202)
  - `tchiko/live_config.py` (lines 1-132)
  - `tchiko/live_mode.py` (lines 1-542)
  - `tchiko/live_upgrade.py` (lines 1-439)
  - `tchiko/agent_engine.py` (lines 320-370, 575-1360, 1980-2220)
  - `tchiko/desktop_agent.py` (lines 1765-1900, 2010-2130)
  - `tchiko/voice_engine.py` (lines 270-360, 2030-2120)
  - `tchiko/noca_live.py` (lines 1-250)
  - `tchiko/conversation.py` (lines 1-260, 450-967)
  - `main.py` (lines 580-1280)
  - `tests/e2e_live/{conftest.py,test_tier1_features.py,test_tier2_boundaries.py,test_tier3_pairwise.py,test_tier4_scenarios.py}`
  - `tests/{test_live_direct_action.py,test_noca_live.py,test_remote_e2e.py}`
- **Key findings**:
  - Baseline F12/F13 E2E run: 24 passed, 8 failed (`T1-F12-01,03,04,05`, `T1-F13-01,02`, `T2-F12-03`, `T4-06`).
  - `service.py:1426` unconditionally calls `ve.classify_voice_turn` for non-matched utterances (causing local LLM `"TALK"` misclassifications and classifier spy failures).
  - `service.py:2072` calls `engine.process_prompt_async` without `live_direct=...` (causing `ConversationAnalyzer` stalls in Live Mode).
  - `service.py:2054` ignores `wants_live_brief_or_followup(prompt)` when `silent_actions=True`.
  - `service.py:1340-1561` lacks `VerbalConfirmGate`, `KillSwitch`, `CorrectionWindow`, and post-STT stale-turn epoch suppression.
  - `service.py:2170-2181, 2315-2319` omits `live_mode.direct_execute` in `_apply_config_patch` and `_public_config`.
  - Note: Desktop `main.py:692` (out of `service.py` scope, in `explorer_m3_1` scope) fails `T1-F13-02` because `upgrade.check_guard(transcript)` lacks `confirmed=True`.
- **Unexplored areas**: None within M3 F12/F13 scope.

## Key Decisions Made
- Completed exact line-referenced implementation plan for `tchiko/remote/service.py` preserving all existing unit tests (`test_live_direct_action.py`, `test_noca_live.py`, `test_remote_e2e.py`) and resolving all F12/F13 RC E2E failures.

## Artifact Index
- `.agents/teamwork/explorer_m3_2/BRIEFING.md` — Working memory
- `.agents/teamwork/explorer_m3_2/progress.md` — Liveness heartbeat
- `.agents/teamwork/explorer_m3_2/handoff.md` — Final 5-component handoff report
