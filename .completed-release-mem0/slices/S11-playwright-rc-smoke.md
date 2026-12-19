id: S11
depends_on: [S06]
# S11: Playwright RC pair+chat CI smoke (vertical)

**Acceptance criteria:** AC-010
**Journeys:** J-05
**Layers:** Playwright harness · headless Chromium · CI job · rc/ SPA shell

## Context (read only these)
- 06-quality-and-tests.md, 07-completeness-gaps.md (RC UI E2E)
- `.staible-version-mem0/06-e2e-test-plan.md` Flow 2, `rc/index.html`, `rc/js/app.js`
- `.github/workflows/ci.yml`, `pyproject.toml` (optional playwright dep / uv.lock)

## Tasks
- [x] Add minimal Playwright test under `tests/` (e.g. `tests/rc/playwright_pair_chat.spec.ts` or Python playwright) launching headless RC and completing pair+chat happy path (`AC-010`)
- [x] Capture browser console errors; fail test on unexpected errors on RC shell
- [x] Install Chromium + Playwright in CI job (Ubuntu 24.04); document local run in `06-quality-and-tests.md`
- [x] Wire into `scripts/e2e_verify.sh` stage with skip flag for environments without Playwright
- [x] Keep test runtime bounded for CI (< few minutes)

## Verification
- `npx playwright test` or documented `python3 -m playwright install chromium` + test command
- CI workflow dry-run locally with `act` optional; otherwise rely on workflow edit review

## Definition of Done
All tasks ticked, AC-010 pass in CI, review APPROVE.