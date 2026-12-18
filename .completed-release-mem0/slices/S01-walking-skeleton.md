id: S01
depends_on: []
status: done
# adversarial-review pass 1/2: parallel test barrier mock; e2e ruff fail-closed; compileall+benchmarks
# S01: Walking skeleton & unit gate (vertical)

**Acceptance criteria:** AC-008
**Journeys:** J-05
**Layers:** CI workflow · Makefile · unittest · release memory validate

## Context (read only these)
- 06-quality-and-tests.md, 02-infrastructure-and-config.md (CI section)
- `.github/workflows/ci.yml`, `Makefile`, `pyproject.toml`, `main.py`

## Tasks
- [x] Confirm CI job `test-and-lint` matches documented commands: `compileall`, `xvfb-run` unittest, `xvfb-run main.py --self-test`, ruff (`06-quality-and-tests.md`)
- [x] Fix any failing or flaky unit tests under `tests/` so `python3 -m unittest discover -s tests -v` passes on Ubuntu 24.04 with documented skips only
- [x] Add `scripts/e2e_verify.sh` skeleton: stages for `compileall`, `ruff check`, and `unittest discover` (full implementation of desktop/RC/browser stages deferred to S13)
- [x] Document skip conditions for Node RC tests in `scripts/e2e_verify.sh` header when `node` absent
- [x] Ensure `.completed-release-mem0/index.yaml` lists this slice after implementation ticks; run `python3 …/release_state.py validate` green

## Verification
- `python3 -m compileall -q main.py tchiko tests`
- `ruff check main.py tchiko tests benchmarks`
- `xvfb-run -a python3 -m unittest discover -s tests -v`
- `bash scripts/e2e_verify.sh` (unit/lint stages only until S13)

## Definition of Done
All tasks ticked, AC-008 demonstrably pass, CI workflow unchanged or improved, review APPROVE.