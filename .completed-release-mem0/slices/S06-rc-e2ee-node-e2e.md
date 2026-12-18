id: S06
depends_on: [S05]
# S06: RC E2EE Node channel E2E (vertical)

**Acceptance criteria:** AC-006
**Journeys:** J-03
**Layers:** RC WS service · rc/js/channel.js · Node test harness · Python test driver · CI Node 22

## Context (read only these)
- 04-api-data-and-contracts.md, 06-quality-and-tests.md (RC E2E)
- `tests/test_remote_e2e.py`, `tests/rc/e2e_channel.test.mjs`, `rc/js/channel.js`, `tchiko/remote/service.py`

## Tasks
- [ ] Ensure `tests/test_remote_e2e.py` spawns server and runs `node tests/rc/e2e_channel.test.mjs` covering pairing, ping, telemetry, command, config update, approval, unpair (`AC-006`)
- [ ] Fix regressions in `rc/js/channel.js` or `RemoteControlService` dispatch if Node test fails under supervised config
- [ ] Wire test into `scripts/e2e_verify.sh` with skip when `node` missing; CI must install Node 22 (`.github/workflows/ci.yml`)
- [ ] Document Safety Code / Sigil assumptions in test README or `docs/API.md` pointer if behavior changes
- [ ] Keep E2EE crypto tests green: `tests/test_remote_crypto.py`, `tests/test_remote_sigil.py`

## Verification
- `python3 -m unittest tests.test_remote_e2e -v`
- `node --test tests/rc/e2e_channel.test.mjs` (when server wired per test helper)

## Definition of Done
All tasks ticked, AC-006 Node channel full success, CI Node job green, review APPROVE.