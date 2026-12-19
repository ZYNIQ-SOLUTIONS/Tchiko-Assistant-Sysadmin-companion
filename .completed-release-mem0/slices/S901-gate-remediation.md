id: S901
depends_on: [S13]
# S901: Gate round-1 remediation (vertical)

**Acceptance criteria:** AC-009, AC-010, AC-011, AC-012
**Journeys:** J-05, J-06, J-07
**Layers:** Docker headless RC · Playwright CI · e2e_verify fail-closed · experience catalog · to_do sync

Gate round 1 (Architect + Product Owner) **REQUEST_CHANGES**. Fix the blocking findings below. Do **not** weaken tests or add skip flags to make CI green.

## Context (read only these)

- `00-master-goal.md` AC-009, AC-010, AC-011, AC-012 (locked; do not edit)
- `.completed-release-mem0/gates/round-1-architect.md`
- `.completed-release-mem0/gates/round-1-po.md`
- `tchiko/remote/service.py`, `tchiko/mood_names.py`, `tchiko/svg_ghost_renderer.py`, `tchiko/__init__.py`
- `Dockerfile`, `compose.yaml`, `docker/healthcheck.py`, `.github/workflows/ci.yml`
- `scripts/e2e_verify.sh`, `tests/test_rc_playwright_smoke.py`, `tests/test_remote_e2e.py`
- `experiences/index.json`, `tchiko/experiences.py`
- `.completed-release-mem0/to_do.md`

## Blocking findings to close

### AC-011 / J-06 [CRITICAL] Docker RC crash loop (`cairo`)

PO: `docker compose up` restart loop, `ModuleNotFoundError: No module named 'cairo'` when importing `tchiko.remote.service` (via `svg_ghost_renderer`). Image must start **without** pycairo/GTK.

- Keep RC emotion names on `tchiko.mood_names` (no Cairo). Audit **all** `--remote` import edges (`desktop_agent`, `live_mode`, `voice_engine`, `main.py` headless path) so `python3 -I -c "import sys; sys.modules['cairo']=None; sys.modules['gi']=None; import main; import tchiko.remote.service"` succeeds.
- Add/extend a unit test that proves headless import with cairo/gi stubbed out.
- Rebuild the local image and prove: container stays up, `GET /health` 200 `{"ok":true}`, `docker/healthcheck.py` / `tchiko-healthcheck` exit 0. Use a free host port if `8765` is busy (`-p 8768:8765` is fine). Tear the container down when done.

### AC-010 / J-05 [HIGH] Playwright pair+chat actually runs

PO + Architect: Playwright skipped locally (`playwright not installed`) and previously skipped in CI via `ALLOW_SKIP_PLAYWRIGHT=1`. CI currently installs Playwright — keep that, do **not** set `ALLOW_SKIP_PLAYWRIGHT` in CI.

- Expand `tests/test_rc_playwright_smoke.py` so the happy path is **pair + chat** (not only “page contains Tchiko”). Fail on unexpected RC-shell console errors. Keep runtime bounded.
- `scripts/e2e_verify.sh` `run_playwright_rc_smoke`: missing Playwright is **fail-closed** unless `ALLOW_SKIP_PLAYWRIGHT=1` (local-only). Do not silently skip.
- Local: if Playwright/Chromium can be installed with pip user-site, install it and run the test. If install is blocked, leave the fail-closed script and CI install in place and note that in the report.

### AC-009 / J-05 [HIGH] e2e_verify fidelity (no silent skips)

Architect: Node E2E must not skip silently when `node` is missing. Sign-off must not rely on `ALLOW_SKIP_LINT` / `ALLOW_SKIP_DESKTOP_SMOKE` / `ALLOW_SKIP_PLAYWRIGHT`.

- Keep Node E2E fail-closed unless `ALLOW_SKIP_NODE_E2E=1`.
- Keep ruff fail-closed unless `ALLOW_SKIP_LINT=1`.
- Keep desktop smoke fail-closed without xvfb unless `ALLOW_SKIP_DESKTOP_SMOKE=1` **or** a real `DISPLAY` is present (this host may have a display; `--smoke-desktop` already passed without xvfb — if you add a DISPLAY fallback, document it).
- Do **not** record a skip-flagged run as the sign-off evidence.

### AC-012 / J-07 [HIGH] Catalog enablement matches locked AC

Locked AC-012: entries **not marked VERIFIED** are disabled. Catalog currently enables `now-turn-fans-light` with maturity `HARDENED`.

- Set `enabled: false` on every catalog item whose maturity is not exactly `VERIFIED` (including HARDENED/DRAFT/NEEDS_REPAIR). Leave `open-chrome-chrome-browser` VERIFIED + enabled; keep `tool.py --self-test` ok.
- Align `ExperienceRegistry.maintainer_self_check` / tests with **VERIFIED-only enablement** (HARDENED may still *run* if a user later enables it; default catalog must not enable it).
- Do not edit `00-master-goal.md`.

### NFR-03 [MEDIUM] `to_do.md` sync

S01–S13 are `done` in `state.json`. `to_do.md` still lists them as Open. Move S01–S13 to Done, keep S901 as the in-progress remediation, record gate round 1 REQUEST_CHANGES in the Gate Log.

## Tasks

- [ ] Cairo-free headless RC import path + unittest; Docker rebuild + healthcheck green (AC-011)
- [ ] Playwright pair+chat smoke; CI keeps Playwright install; e2e_verify fail-closed without skip flag (AC-010)
- [ ] e2e_verify Node/ruff/desktop stages fail-closed without skip flags (AC-009)
- [ ] Catalog: only VERIFIED entries enabled; self-test + experience tests (AC-012)
- [ ] Sync `to_do.md` + `index.yaml` last_updated; `release_state.py touch`

## Verification

- `python3 -I -c "import sys; sys.modules['cairo']=None; sys.modules['gi']=None; import main; import tchiko.remote.service"`
- `python3 -m unittest tests.test_optional_backends_degrade tests.test_rc_playwright_smoke tests.test_experiences tests.test_maintainer_self_test -v`
- Docker: rebuild + run + `curl` `/health` + healthcheck (tear down after)
- `python3 experiences/open-chrome-chrome-browser/tool.py --self-test` (ok)
- `python3 main.py --self-test` (exit 0)

## Definition of Done

All tasks ticked, AC-009/010/011/012 remediations demonstrable without skip-flagged e2e, review APPROVE.
