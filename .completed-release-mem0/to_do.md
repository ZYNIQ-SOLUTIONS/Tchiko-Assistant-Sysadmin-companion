Last Updated: 2026-12-19 17:58:36 +04

# Release To-Do

**Current Phase:** SIGNOFF

## Open / To Do

- [ ] [High] S03 — Maintainer self-test (`slices/S03-self-test-stages.md`)
- [ ] [Medium] S04 — Desktop GTK/Xvfb smoke (`slices/S04-desktop-gtk-smoke.md`)
- [ ] [High] S05 — RC health & security headers (`slices/S05-rc-health-security.md`)
- [ ] [High] S06 — RC E2EE Node channel E2E (`slices/S06-rc-e2ee-node-e2e.md`)
- [ ] [High] S07 — Supervised RBAC & approval gate (`slices/S07-supervised-rbac-approval.md`)
- [ ] [Medium] S08 — Experience catalog hygiene (`slices/S08-experience-catalog-hygiene.md`)
- [ ] [Medium] S09 — Docker headless RC + DEPLOYMENT.md (`slices/S09-docker-headless-rc.md`)
- [ ] [Low] S10 — Landing canonical site (`slices/S10-landing-canonical.md`)
- [ ] [High] S11 — Playwright RC pair+chat CI (`slices/S11-playwright-rc-smoke.md`)
- [ ] [Medium] S12 — Optional Antigravity/mem0 degrade (`slices/S12-optional-backends-degrade.md`)
- [ ] [High] S13 — Full e2e_verify & double-green gate (`slices/S13-full-e2e-verify-gate.md`)
- [ ] [Process] Parent: `register-slices`, `validate`, `advance GATE_SETUP` after plan review

## In Progress

## Blocked / Needs User Decision

- [ ] Confirm `00-master-goal.md` **Locked** timestamp via `lock-goal` if still pending

## Done

- [x] S01 — Walking skeleton & unit gate — evidence: `scripts/e2e_verify.sh`, 151 tests OK (1 skip); AR pass 1: parallel barrier test, ruff fail-closed, compileall benchmarks
- [x] S02 — Supervised RBAC config template — evidence: `config/settings.json`, `supervised_permissions_template()`, `--validate-config` OK, stabilization/security tests
- [x] Phase-1 discovery docs 01–07 + index — evidence: `.completed-release-mem0/`
- [x] Phase-2 interview.md with accepted defaults
- [x] Phase-4 plan.md + slices S01–S13 — evidence: `plan.md`, `slices/`

## Gate Log

| Round | Architect | Product Owner | Notes |
|---|---|---|---|
| 1 | REQUEST_CHANGES | REQUEST_CHANGES | rejected @ 2026-12-19 17:51:35 +04 |
