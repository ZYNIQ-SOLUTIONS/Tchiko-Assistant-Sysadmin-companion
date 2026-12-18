id: S03
depends_on: [S02]
# S03: Maintainer self-test (vertical)

**Acceptance criteria:** AC-002
**Journeys:** J-01
**Layers:** main.py self-test · experiences smoke · config · CI xvfb stage

## Context (read only these)
- 01-overview-and-wiring.md (Boot section), 06-quality-and-tests.md
- `main.py` (`run_self_test`), `tchiko/experiences.py`, `experiences/index.json`

## Tasks
- [ ] Audit `run_self_test()` stages in `main.py`; fix failures under supervised `config/settings.json` from S02
- [ ] Ensure experience registry self-checks respect VERIFIED-only enablement policy (coordinate with S08 if ordering blocks)
- [ ] Wire `xvfb-run python3 main.py --self-test` into `scripts/e2e_verify.sh` stage (stub ok until S13 orchestration)
- [ ] Update `.github/workflows/ci.yml` self-test step if env/display flags need adjustment for Ubuntu 24.04
- [ ] Add or update unittest coverage for self-test entrypoint smoke where missing (`tests/`)

## Verification
- `xvfb-run -a python3 main.py --self-test`
- `python3 -m unittest discover -s tests -v` (no new failures)

## Definition of Done
All tasks ticked, AC-002 exit 0 on clean clone, CI self-test green, review APPROVE.