# Gate round 1 — Product Owner

**Verdict: REQUEST_CHANGES**

## [CRITICAL]

- Docker headless RC crash loop: `ModuleNotFoundError: No module named 'cairo'` importing `svg_ghost_renderer` via `remote/service.py` (AC-011).

## [HIGH]

- Playwright RC smoke skipped locally and in CI (AC-010).
- `e2e_verify` sign-off used skip flags; strict run fails without ruff (AC-009).
- Enabled HARDENED `now-turn-fans-light` vs AC-012 VERIFIED-only wording.

## AC summary

AC-001–AC-008, AC-013–AC-015: PASS (evidence in subagent report).  
AC-009, AC-010, AC-011, AC-012: FAIL.

**Verdict: REQUEST_CHANGES**