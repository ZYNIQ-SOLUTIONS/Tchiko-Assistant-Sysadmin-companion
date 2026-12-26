# DISPATCH — `explorer_m3_2`

- **Agent**: `explorer_m3_2` (`teamwork_preview_explorer`)
- **Working Directory**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_2`
- **Authoritative Request**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md`
- **Scope**: `PROJECT.md` M3 (F12, F13 — Remote Control Live Mode direct-execute fast path & guardrail/RBAC parity)

## Task
Read `ORIGINAL_REQUEST.md`, `PROJECT.md`, and `TEST_INFRA.md`. Investigate (read-only):
- `tchiko/remote/service.py` (and `tchiko/remote/server.py`, `tchiko/live_guardrails.py`)
- Compare Remote Control Live Mode transcript routing against Desktop Live Mode and M2 `live_config.should_use_direct_live_fast_path` / `wants_live_brief_or_followup` / `agent_engine.process_prompt_async(..., live_direct=...)`.
- Inspect failing E2E tests for F12 & F13 (`T1-F12-01,03,04,05`, `T2-F12-03`, `T1-F13-01,02`, and related T3/T4 failures).
Produce a precise implementation plan (without modifying any source files) specifying exact changes needed in `tchiko/remote/service.py` (including direct-execute bypass of `classify_voice_turn`/NOCA by default, optional brief/follow-up/NOCA opt-in, instant voice controls & deterministic desktop matches, `VerbalConfirmGate` / `KillSwitch` / stale-turn / RBAC parity, and `silent_actions` enforcement).
Write `handoff.md` in your working directory and notify `07736691-a568-4e63-aa98-265722fc558b`.
