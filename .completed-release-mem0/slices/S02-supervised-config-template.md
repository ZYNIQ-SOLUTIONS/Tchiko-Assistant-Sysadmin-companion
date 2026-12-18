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
- [x] Replace tracked `config/settings.json` with **supervised** defaults (no `approve_all_system_permissions`, no `command_allowlist: ["*"]`, safe `workspace_dir`; align with `docker/entrypoint.sh` supervised seed)
- [x] Implement or verify invalid JSON fallback in `ConfigManager`/`migrate_config()` logs warning and applies supervised defaults without permissive escalation (`AC-014`)
- [x] Extend unit tests in `tests/test_stabilization_hardening.py` (or adjacent) for supervised capability flags and corrupt-settings recovery
- [x] Ensure `python3 main.py --validate-config` exit 0 and prints clear valid-configuration messaging (`AC-001`)
- [x] Document supervised default policy in `.completed-release-mem0/` release notes section or `interview.md` cross-reference for maintainers

## Supervised default policy (release notes)

Tracked `config/settings.json` and `supervised_permissions_template()` in `tchiko/config_manager.py` define the **supervised** host RBAC model (see `interview.md` Q3):

| Field | Supervised value | Effect |
| :--- | :--- | :--- |
| `approve_all_system_permissions` | `false` | No master “approve everything” bypass |
| `tool_execution_policy` | `request-review` | Mutating tools need explicit approval (read-only diagnostics may proceed) |
| `terminal_sandbox` | `true` | Prefer sandboxed shells when available |
| `non_workspace_file_access` / `internet_access_policy` | `ask` | Off-workspace paths and network require consent |
| `command_allowlist` | `[]` (no `"*"`) | No wildcard allow-all list in git defaults |
| Capabilities | enabled individually | Features available but gated by review policy above |

Invalid or corrupt user `settings.json` triggers a logged warning and full reset to these defaults (`ConfigManager.load`), never permissive escalation (`AC-014`). Docker first-boot uses the same policy via `set_all_permissions(False)` when `TCHIKO_PERMISSIONS=supervised` (`docker/entrypoint.sh`).

## Verification
- `python3 main.py --validate-config`
- `python3 -m unittest tests.test_stabilization_hardening -v` (and related security tests)
- Manual: temporarily corrupt user settings copy; confirm supervised fallback with logged warning

## Definition of Done
All tasks ticked, AC-001/003/014 pass, `config/settings.json` safe for fresh clones, review APPROVE.