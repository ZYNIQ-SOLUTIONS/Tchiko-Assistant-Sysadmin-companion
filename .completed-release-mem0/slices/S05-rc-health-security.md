id: S05
depends_on: [S01]
# S05: RC health endpoint & security headers (vertical)

**Acceptance criteria:** AC-005
**Journeys:** J-03
**Layers:** remote HTTP server · health route · static headers · tests

## Context (read only these)
- 04-api-data-and-contracts.md, 01-overview-and-wiring.md (RC health)
- `tchiko/remote/server.py`, `tchiko/remote/service.py`, `tests/test_security_and_enhancements.py`, `tests/test_remote_tunnel.py`

## Tasks
- [x] Verify `GET /health` returns HTTP 200 and JSON `{"ok": true}` on default `--rc-port` headless path (`main.py --remote`)
- [x] Ensure CSP, `X-Frame-Options`, and `X-Content-Type-Options` on health and static RC routes (`tchiko/remote/server.py`)
- [x] Extend `tests/test_security_and_enhancements.py` (or dedicated test) asserting headers on `/health` and static shell
- [x] Add `scripts/e2e_verify.sh` stage: spawn headless RC briefly and `curl -sf` health (TLS/plain per env)
- [x] Confirm path traversal guards remain covered by existing security tests

## Verification
- `python3 main.py --remote` (background) + `curl -sk https://127.0.0.1:8765/health` or documented plain URL
- `python3 -m unittest tests.test_security_and_enhancements tests.test_remote_tunnel -v`

## Definition of Done
All tasks ticked, AC-005 pass, review APPROVE.