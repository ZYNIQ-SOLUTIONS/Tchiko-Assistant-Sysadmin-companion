# Dispatch — E2E Testing Track Orchestrator

- **Parent Orchestrator ID**: `410c015f-dcd1-43eb-9955-8a0c566e047b`
- **Your Working Directory**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/sub_orch_e2e`
- **Project Root**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`
- **Mandatory Reading**:
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md`
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/PROJECT.md`

## E2E Testing Track Scope
You are the **E2E Testing Orchestrator** for the Dual Track architecture (requirement-driven, opaque-box, independent of implementation internals).
Follow the Project Pattern E2E Testing Track specification in full:
1. Create `TEST_INFRA.md` at project root (`/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/TEST_INFRA.md`) using the `TEST_INFRA.md` template.
2. Cover EVERY feature F1–F16 in `PROJECT.md § Feature Inventory` and all requirements R1–R4 & Acceptance Criteria in `ORIGINAL_REQUEST.md`!
3. Design systematic 4-tier test suite (no external GPU servers required — use local mocks/stubs for STT/LLM/WS/agy where needed, plus real local tests where safe):
   - **Tier 1 — Feature Coverage**: `>= 5` test cases per feature (`>= 80` cases for N=16 features).
   - **Tier 2 — Boundary & Corner Cases**: `>= 5` test cases per feature (`>= 80` cases) — empty inputs, invalid inputs, timeouts, concurrent/stale turns, confirmation denials, barge-in, RBAC rejection, `VirtualRedCursor` coordinates & pointer preservation.
   - **Tier 3 — Cross-Feature Combinations**: pairwise coverage (`>= 16` cases) combining STT/VAD + direct-execute + early-start + guardrails + `VirtualRedCursor` + RC Live Mode + non-Live chat preservation + optional brief/NOCA.
   - **Tier 4 — Real-World Application Scenarios**: `>= 8` realistic end-to-end scenarios exercising multiple features together (e.g., voice sysadmin task -> `<5ms` dispatch -> Antigravity execution; destructive voice command -> confirmation gate -> cancel/confirm; RC voice utterance with barge-in + `VirtualRedCursor` preservation; explicit brief request vs default silent execution; live mode + non-live chat coexistence).
   - **Total minimum**: `~11 * 16 + 8 = 184+` test cases!
4. **Exclusive Write Ownership**:
   - `TEST_INFRA.md`
   - `TEST_READY.md`
   - `tests/e2e_live/` directory (e.g., `tests/e2e_live/conftest.py`, `tests/e2e_live/test_tier1_features.py`, `tests/e2e_live/test_tier2_boundaries.py`, `tests/e2e_live/test_tier3_pairwise.py`, `tests/e2e_live/test_tier4_scenarios.py`)
   - Do NOT modify any implementation code in `tchiko/`, `main.py`, `config/`, or `antigravity.yaml`, and do NOT modify existing `tests/test_*.py` files!
5. **Important Safety & Isolation Rules**:
   - Always invoke pytest via `.venv/bin/python -m pytest`.
   - Ensure your E2E tests patch/isolate `ConfigManager` / `ANTIGRAVITY_YAML_PATH` (or use `tmp_path`) so `antigravity.yaml` at project root is NEVER mutated (`mode: autonomous`, `tool_execution_policy: always-proceed`).
   - Run your own tests against a fresh/mocked harness or current codebase to verify the test suite itself has zero syntax/collection/harness bugs (implementation-dependent assertions for R2/R3 changes expected to pass once M1-M3 land are fine, just ensure test infrastructure is clean and `py_compile` passes!).
6. Publish `TEST_READY.md` at `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/TEST_READY.md` when complete, write `handoff.md` in your working directory, and `send_message` back to `410c015f-dcd1-43eb-9955-8a0c566e047b`.
