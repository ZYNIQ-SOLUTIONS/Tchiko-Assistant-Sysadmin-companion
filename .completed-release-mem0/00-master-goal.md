# Master Goal — Tchiko Assistant v2.0.x Hardening

**Release type:** v2.0.x hardening   **Locked:** (pending user confirmation)   **Owner:** project maintainer

## Vision (2–3 sentences)

Ship a **production-ready hardening release** of Tchiko Assistant for **Ubuntu desktop sysadmins** with **LAN/mobile control via Tchiko RC**. Default host policy is **supervised RBAC**, experiences and tooling are **safe-by-default**, and **CI proves** core desktop, RC E2EE, and minimal browser smoke paths without requiring optional AI backends.

## Users & Roles

- **Desktop operator:** Runs GTK companion locally; expects safe mutations, clear approvals, and reliable `--validate-config` / `--self-test`.
- **Remote operator (RC):** Pairs phone/browser over E2EE; chats, runs approved slash commands, views telemetry; must not bypass host RBAC.
- **Maintainer / contributor:** Clones repo; gets supervised defaults in `config/settings.json`, green CI, and documented deploy/UAT path.

## User Journeys

- **J-01** Maintainer clones repo, runs `--validate-config` and `--self-test`, and sees green checks.
- **J-02** Desktop operator starts Tchiko (`run_tchiko.sh` or `main.py`); floating ghost and chat window load without fatal GTK errors on Ubuntu + X11/XWayland.
- **J-03** Remote operator pairs RC via Sigil/Safety Code, sends ping/chat, and receives responses over E2EE WebSocket.
- **J-04** Remote operator invokes a supervised action (e.g. `/sysinfo`); approval gate applies when policy requires it.
- **J-05** Maintainer runs full unit suite + RC Node E2E + `scripts/e2e_verify.sh` locally or in CI; two consecutive green runs before sign-off.
- **J-06** Maintainer deploys **headless RC** via Docker on LAN with health check and supervised config seed.
- **J-07** Maintainer audits experience catalog: only **VERIFIED** tools enabled; `open-chrome-chrome-browser` tracked and passes `--self-test`.

## Acceptance Criteria

- **AC-001** (J-01) Given a fresh clone with Python 3.10+, when `python3 main.py --validate-config`, then exit code is 0 and output indicates valid configuration.
- **AC-002** (J-01) When `python3 main.py --self-test`, then all documented self-test stages pass with exit code 0.
- **AC-003** (J-01) Given tracked `config/settings.json`, when loaded by `ConfigManager`, then default capabilities match **supervised** policy (risky mutations require approval) as documented in release notes.
- **AC-004** (J-02) Given a display (or CI Xvfb per `scripts/e2e_verify.sh`), when desktop entrypoint starts, then process stays up for the smoke window and emits no unhandled exception; Gtk fatals fail the smoke.
- **AC-005** (J-03) Given headless RC on default or configured port, when `GET /health`, then HTTP 200 with JSON `{"ok": true}` and security headers (CSP, `X-Frame-Options`, nosniff) on static/health routes.
- **AC-006** (J-03) When `tests/test_remote_e2e.py` runs, then Node channel test reports full pairing, ping, telemetry, command, config update, approval, and unpair success.
- **AC-007** (J-04) Given supervised RBAC, when a privileged toolkit operation is requested without approval, then execution is blocked or queued per `ConfigManager` rules and audit log records the decision.
- **AC-008** (J-05) When `python3 -m unittest discover -s tests` runs, then suite passes (known skips documented) without failures.
- **AC-009** (J-05) When CI (or maintainer) runs `scripts/e2e_verify.sh`, then lint/unit stages pass and full E2E suite passes **twice consecutively**.
- **AC-010** (J-05) When minimal Playwright RC smoke runs in CI, then pair+chat happy path completes without console errors on RC shell.
- **AC-011** (J-06) Given `docker compose` / documented Docker run, when container starts with supervised env defaults, then `docker/healthcheck.py` reports healthy against configured RC port/TLS mode.
- **AC-012** (J-07) Given `experiences/index.json`, when catalog is loaded, then entries not marked VERIFIED are disabled; `open-chrome-chrome-browser` is present in git and `tool.py --self-test` returns ok.
- **AC-013** (J-07) Given `landing/` as canonical site, when root duplicate `index.html` exists, then it is removed or redirects to `landing/` without broken asset links.
- **AC-014** (NFR) Given invalid JSON in user settings, when app loads, then it falls back to supervised defaults with logged warning (no silent permissive escalation).
- **AC-015** (NFR) When Antigravity SDK or mem0 is absent, then desktop/RC degrade gracefully with clear Settings/status messaging (no crash loop).

## Non-Functional Requirements

- **NFR-01** No secrets in git; credentials via env vars and local files excluded by `.gitignore`.
- **NFR-02** RC channel uses documented E2EE (ECDH P-256, HKDF, HMAC, AES-256-GCM); path traversal on static routes blocked (covered by tests).
- **NFR-03** Release memory (`.completed-release-mem0/`) stays in sync with code changes; `release_state.py validate` passes after each phase.
- **NFR-04** Append-only audit log remains available for supervised actions when enabled in config.
- **NFR-05** Documented operator guides: `DEPLOYMENT.md` (created in release phase) and existing `docs/*` remain accurate for RC port/TLS and Docker health env vars.

## Out of Scope (explicit)

- ReAct engine upgrades and journald watchdog UX from `IMPROVEMENTS.md` (deferred to v2.1+).
- Mandatory Google Antigravity SDK or mem0ai install on desktop.
- Production deploy to user infrastructure (pipeline stops at `CLEARED_FOR_UAT`).
- Strict `mypy` gate in CI.
- Multi-tenant cloud hosting or centralized user accounts.

## Deployment Target

- **Primary:** Ubuntu Linux desktop (GTK3) with optional **LAN Tchiko RC** (`:8765` default, TLS optional).
- **Secondary:** Docker headless RC image for same LAN use case.
- Production deploy requires **explicit user go-ahead** after UAT.

## Waivers

- None at lock time.