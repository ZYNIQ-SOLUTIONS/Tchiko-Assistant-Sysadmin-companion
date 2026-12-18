id: S13
depends_on: [S03, S04, S05, S06, S07, S08, S09, S10, S11, S12]
# S13: Full e2e_verify & double-green gate (vertical)

**Acceptance criteria:** AC-009
**Journeys:** J-05
**Layers:** scripts/e2e_verify.sh · CI orchestration · Makefile · release verification

## Context (read only these)
- 06-quality-and-tests.md, 00-master-goal.md (J-05, AC-009)
- `scripts/e2e_verify.sh`, `.github/workflows/ci.yml`, `Makefile`

## Tasks
- [ ] Complete `scripts/e2e_verify.sh`: lint, unit, self-test, desktop smoke, RC health, Node E2EE, Playwright RC smoke, landing check; ordered fail-fast
- [ ] Implement **two consecutive** full-suite passes in one invocation (`AC-009`) with clear logging between runs
- [ ] Add CI job or workflow step running `bash scripts/e2e_verify.sh` on Ubuntu 24.04 with xvfb, Node, Chromium deps
- [ ] Expose `make e2e-verify` target mirroring script for maintainers
- [ ] Record verification evidence path for sign-off (`verify-record` in release_state) in release notes template

## Verification
- `bash scripts/e2e_verify.sh` (local Ubuntu; two consecutive green)
- `python3 -m unittest discover -s tests` inside script twice without failure
- `python3 /home/level-78/.cursor/skills/release/scripts/release_state.py validate` on repo root

## Definition of Done
All tasks ticked, AC-009 pass locally and in CI, review APPROVE.