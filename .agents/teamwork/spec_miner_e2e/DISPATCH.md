# Dispatch — Spec Miner E2E (4-Tier Opaque-Box Test Specification)

- **Orchestrator ID**: `410c015f-dcd1-43eb-9955-8a0c566e047b`
- **Working directory**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/spec_miner_e2e`
- **Project root**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`
- **Mandatory reading**:
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md`
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/PROJECT.md`
- **Scope**: Specify the complete 4-tier opaque-box E2E test suite (`TEST_INFRA.md` + `tests/e2e_live/`) covering all 16 features F1–F16 and R1–R4.
- **Constraints**: Read-only! Do NOT modify any repository files.

## 2026-12-26T08:04:23Z

You are Spec Miner E2E (requirement-driven opaque-box E2E test specification designer).
1. First read ORIGINAL_REQUEST.md and PROJECT.md.
2. Working directory: `.agents/teamwork/spec_miner_e2e`. Maintain `progress.md`, write `e2e_spec.md` and `handoff.md` there. Do NOT modify any repository files.
3. Inspect public entry points and configuration schemas in `main.py`, `tchiko/live_mode.py`, `tchiko/voice_engine.py`, `tchiko/streaming_stt.py`, `tchiko/remote/service.py`, `tchiko/agent_engine.py`, `tchiko/desktop_agent.py`, `tchiko/virtual_cursor.py`, `tchiko/live_config.py`, `tchiko/live_guardrails.py`, `tchiko/config_manager.py`.
4. Design the complete 4-tier E2E test specification (`e2e_spec.md`) ready for `teamwork_preview_test_writer` to implement into `TEST_INFRA.md`, `tests/e2e_live/`, and `TEST_READY.md`:
   - Cover ALL 16 features F1–F16 and ALL R1–R4 & Acceptance Criteria.
   - Tier 1 >= 80 (>=5/feature), Tier 2 >= 80 (>=5/feature), Tier 3 >= 16, Tier 4 >= 8, Total >= 184.
   - Local/mocked harness fixtures; real `agy` optional/gated; strict `antigravity.yaml` isolation; deterministic timing assertions.
5. Write `e2e_spec.md` and `handoff.md`, then `send_message` to `410c015f-dcd1-43eb-9955-8a0c566e047b`.
