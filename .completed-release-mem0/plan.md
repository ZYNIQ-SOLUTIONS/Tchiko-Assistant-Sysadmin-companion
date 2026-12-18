# Release Plan — Tchiko Assistant v2.0.x Hardening

| Order | Slice | Title | Depends on | ACs | Risk |
|---:|---|---|---|---|---|
| 1 | S01 | Walking skeleton & unit gate | — | AC-008 | Low |
| 2 | S02 | Supervised RBAC config template | S01 | AC-001, AC-003, AC-014 | High |
| 3 | S03 | Maintainer self-test | S02 | AC-002 | Medium |
| 4 | S04 | Desktop GTK/Xvfb smoke | S01 | AC-004 | Medium |
| 5 | S05 | RC health & security headers | S01 | AC-005 | Medium |
| 6 | S06 | RC E2EE Node channel E2E | S05 | AC-006 | High |
| 7 | S07 | Supervised RBAC & approval gate | S02, S06 | AC-007 | High |
| 8 | S08 | Experience catalog hygiene | S03 | AC-012 | Medium |
| 9 | S09 | Docker headless RC + DEPLOYMENT.md | S02, S05 | AC-011 | Medium |
| 10 | S10 | Landing canonical site | S01 | AC-013 | Low |
| 11 | S11 | Playwright RC pair+chat CI | S06 | AC-010 | High |
| 12 | S12 | Optional Antigravity/mem0 degrade | S03 | AC-015 | Low |
| 13 | S13 | Full e2e_verify & double-green gate | S03–S12 | AC-009 | High |

## Dependency Graph

```mermaid
flowchart LR
  S01 --> S02 --> S03
  S01 --> S04
  S01 --> S05 --> S06
  S02 --> S07
  S06 --> S07
  S03 --> S08
  S02 --> S09
  S05 --> S09
  S01 --> S10
  S06 --> S11
  S03 --> S12
  S03 --> S13
  S04 --> S13
  S05 --> S13
  S06 --> S13
  S07 --> S13
  S08 --> S13
  S09 --> S13
  S10 --> S13
  S11 --> S13
  S12 --> S13
```

## AC Coverage Matrix

| AC | Slices |
|---|---|
| AC-001 | S02 |
| AC-002 | S03 |
| AC-003 | S02 |
| AC-004 | S04 |
| AC-005 | S05 |
| AC-006 | S06 |
| AC-007 | S07 |
| AC-008 | S01 |
| AC-009 | S13 |
| AC-010 | S11 |
| AC-011 | S09 |
| AC-012 | S08 |
| AC-013 | S10 |
| AC-014 | S02 |
| AC-015 | S12 |

**Coverage:** all 15 acceptance criteria mapped (AC-001 … AC-015).

## Risks & Mitigations

| Risk | Mitigation |
|---|---|
| Supervised `settings.json` breaks contributor workflows | Document migration in `DEPLOYMENT.md`; entrypoint already seeds supervised in Docker (S02/S09) |
| Playwright + RC E2EE flakes in CI | Bounded timeouts; reuse Node E2EE coverage (S06); allow skip only outside CI (S11) |
| `scripts/e2e_verify.sh` missing today blocks AC-009 | S01 scaffold + S13 integration; align with existing `.github/workflows/ci.yml` stages |
| Untracked `open-chrome-chrome-browser` drifts index | Commit in S08 before container image relies on COPY |
| GTK/Xvfb desktop smoke fragile on Wayland | Force Xvfb + `GDK_BACKEND` in script (S04); match CI apt packages |