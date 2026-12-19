id: S07
depends_on: [S02, S06]
# S07: Supervised RBAC & approval gate (vertical)

**Acceptance criteria:** AC-007
**Journeys:** J-04
**Layers:** ConfigManager policy · system_tools · agent loop · RC approval frames · audit log · tests

## Context (read only these)
- 03-backend-and-pipelines.md (Policy), 04-api-data-and-contracts.md
- `tchiko/config_manager.py`, `tchiko/system_tools.py`, `tchiko/remote/service.py`, `config/audit_log.jsonl` pattern

## Tasks
- [x] Verify privileged toolkit operations without approval are blocked or queued per `ConfigManager` under supervised defaults (`AC-007`)
- [x] Ensure RC `approval_needed` / approval response path matches desktop gate (`tchiko/remote/service.py`)
- [x] Confirm append-only audit records decision when audit enabled in supervised template (`config/settings.json`)
- [x] Extend `tests/test_stabilization_hardening.py` and/or `tests/test_remote_e2e.py` for block-without-approval and audit line presence
- [x] Document operator flow for RC `/sysinfo` or equivalent privileged slash under supervision in `docs/` or release notes

## Verification
- `python3 -m unittest tests.test_stabilization_hardening tests.test_security_and_enhancements -v`
- `python3 -m unittest tests.test_remote_e2e -v` (approval branch)

## Definition of Done
All tasks ticked, AC-007 enforced locally and via RC, review APPROVE.