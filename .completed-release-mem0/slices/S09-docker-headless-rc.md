id: S09
depends_on: [S02, S05]
# S09: Docker headless RC deploy (vertical)

**Acceptance criteria:** AC-011
**Journeys:** J-06
**Layers:** Dockerfile · compose · entrypoint · healthcheck · CI container job · DEPLOYMENT.md

## Context (read only these)
- 02-infrastructure-and-config.md, 06-quality-and-tests.md (container job)
- `Dockerfile`, `compose.yaml`, `docker/entrypoint.sh`, `docker/healthcheck.py`, `.github/workflows/ci.yml`

## Tasks
- [ ] Verify `docker compose up` seeds supervised config via `TCHIKO_PERMISSIONS` / entrypoint (`docker/entrypoint.sh`)
- [ ] Ensure `docker/healthcheck.py` succeeds against configured RC port and TLS mode (`AC-011`)
- [ ] Align CI `container` job assertions with supervised defaults in container config volume
- [ ] Create repo-root `DEPLOYMENT.md` (NFR-05): LAN RC, env table, Docker health env vars, production go-live approval callout; cross-link `docs/DEPLOYMENT.md`
- [ ] Include tracked `experiences/` in image build so VERIFIED tools exist in container (`Dockerfile` COPY)

## Verification
- `docker build -t tchiko-rc:local .` && `docker run --rm -p 8765:8765 tchiko-rc:local` + health probe
- `docker compose up -d` + `docker/healthcheck.py` inside container
- CI container job equivalent locally if possible

## Definition of Done
All tasks ticked, AC-011 pass, `DEPLOYMENT.md` accurate, review APPROVE.