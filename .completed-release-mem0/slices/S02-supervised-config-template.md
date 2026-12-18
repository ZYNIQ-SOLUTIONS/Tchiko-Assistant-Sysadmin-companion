id: S02
depends_on: [S01]
# S02: Supervised RBAC config template (vertical)

**Acceptance criteria:** AC-001, AC-003, AC-014
**Journeys:** J-01
**Layers:** config schema · ConfigManager · validate-config CLI · tests · release notes

## Context (read only these)
- 02-infrastructure-and-config.md, 07-completeness-gaps.md (Security & Configuration)
- `config/settings.json`, `docker/entrypoint.sh`, `tchiko/config_manager.py`, `main.py`
- `tests/test_stabilization_hardening.py`, `tests/test_security_and_enhancements.py`

## Tasks
- [ ] Replace tracked `config/settings.json` with **supervised** defaults (no `approve_all_system_permissions`, no `command_allowlist: ["*"]`, safe `workspace_dir`; align with `docker/entrypoint.sh` supervised seed)
- [ ] Implement or verify invalid JSON fallback in `ConfigManager`/`migrate_config()` logs warning and applies supervised defaults without permissive escalation (`AC-014`)
- [ ] Extend unit tests in `tests/test_stabilization_hardening.py` (or adjacent) for supervised capability flags and corrupt-settings recovery
- [ ] Ensure `python3 main.py --validate-config` exit 0 and prints clear valid-configuration messaging (`AC-001`)
- [ ] Document supervised default policy in `.completed-release-mem0/` release notes section or `interview.md` cross-reference for maintainers

## Verification
- `python3 main.py --validate-config`
- `python3 -m unittest tests.test_stabilization_hardening -v` (and related security tests)
- Manual: temporarily corrupt user settings copy; confirm supervised fallback with logged warning

## Definition of Done
All tasks ticked, AC-001/003/014 pass, `config/settings.json` safe for fresh clones, review APPROVE.