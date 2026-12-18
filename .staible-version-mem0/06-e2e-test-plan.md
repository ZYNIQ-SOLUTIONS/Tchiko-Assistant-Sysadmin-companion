# Real-User E2E Test Plan

- **Last Updated**: 2026-12-18 04:55:06 +04

## Purpose & Scope
Defines repeatable, real-user end-to-end test flows executed against the live running Tchiko stack (CLI, headless Tchiko RC HTTPS/WSS server + real browser UI, GTK3 desktop startup/windows, and static landing page) with full backend + frontend/browser log inspection.

## Preconditions
- System Python (`/usr/bin/python3`) with `PyGObject`, `pycairo`, `cryptography`.
- Node.js (`v24+`) and headless Chrome / Playwright or CDP browser harness available.
- Clean config validation (`python3 main.py --validate-config`).

## Test Flows

### Flow 1: CLI, Config Validation, Self-Test & Automated Test Suite
- **Steps**:
  1. Run `python3 main.py --validate-config`.
  2. Run `python3 -m compileall -q main.py tchiko tests`.
  3. Run `python3 main.py --self-test` (verifies ConfigManager, Toolkit, Engine, Cairo/GdkPixbuf & SVG exports).
  4. Run `python3 -m unittest discover -s tests -v` (includes Python+Node E2E channel & Sigil CV tests).
- **Expected**: Exit code 0, zero warnings/errors, all tests green.
- **Logs to inspect**: stdout/stderr.

### Flow 2: Headless Tchiko RC Server & Live Browser E2E (`rc/`)
- **Steps**:
  1. Boot `python3 main.py --remote --rc-port <test_port> --rc-no-tls` (capturing stdout/stderr to a log file) and verify `GET /health` returns `200 {"ok":true}` + security headers.
  2. Open the printed One-Step Link (`http://127.0.0.1:<test_port>/#pair=<token>`) in a real headless Chromium browser while capturing `console` (errors/warnings), `pageerror`, and `response` (4xx/5xx / failed fetches / WS errors).
  3. Verify automatic E2EE pairing completes, `#app-shell` displays, safety code & host populate, and `#pair-screen` is hidden.
  4. **Chat flow**: Submit a slash command (`/sysinfo`, `/help`) and verify streaming reply, markdown rendering, composer re-enables (`busy=false`). Test error recovery (e.g., invalid/edge prompt or server error) leaves composer responsive.
  5. **Navigation across all 5 tabs**: Switch through `Chat`, `System` (verify CPU/RAM/Disk gauges & telemetry refresh), `Experiences` (verify KPIs, SVG chart, select experience, run Dry-Run and check output), `Activity` (verify filter chips All/Tools/Thoughts & log entries), `Settings` (verify all 4 sub-tabs, toggle a setting and verify `config_updated` without flooding).
  6. **Reload / Resume flow**: Reload the page (`http://127.0.0.1:<test_port>/`) and verify automatic E2EE `resume` reconnects cleanly from `localStorage` without errors.
  7. **Session Modal & Unpair flow**: Open `#session-modal`, verify safety code & latency, click Unpair, verify clean return to `#pair-screen` with no stale red error banner and no uncaught errors.
  8. **Rate-limit / Protocol hardening check**: Send malformed WS / config patch / abrupt mid-frame disconnect to confirm server stays healthy with zero uncaught tracebacks.
- **Expected**: All UI flows succeed, zero browser console errors/warnings, zero uncaught page errors, zero unexpected 4xx/5xx responses, zero backend tracebacks.
- **Logs to inspect**: Headless server stdout/stderr log, browser console/pageerror/network log.

### Flow 3: GTK3 Desktop Application Startup & Window Verification
- **Steps**:
  1. Launch `/usr/bin/python3 main.py --open-chat --open-settings --open-remote --rc-port <test_port>` against live display (or Xvfb if needed) for a short verification window, capturing stdout/stderr.
  2. Verify all 4 windows (`FloatingGhostWidget`, `TchikoAssistantWindow`, `TchikoSettingsWindow`, `TchikoPairWindow`) construct and render cleanly.
  3. Inspect stdout/stderr for any `Gtk-WARNING`, `Pango`, `Gdk`, `TypeError`, or Python tracebacks.
  4. Send clean `SIGTERM`/`SIGINT` and confirm clean shutdown.
- **Expected**: Zero `Gtk-WARNING` (including Pango markup warnings), zero Python tracebacks, clean shutdown.
- **Logs to inspect**: Captured desktop stdout/stderr and `logs/tchiko.log`.

### Flow 4: Static Landing Page (`landing/index.html`) Browser Verification
- **Steps**:
  1. Serve `landing/` via local HTTP server and open in real headless Chromium.
  2. Verify `<boop-face>` renders, no missing assets (404s), interact with skin/roundness controls and quick prompt box.
- **Expected**: Zero console errors, zero pageerrors, zero failed network requests.
- **Logs to inspect**: Browser console/pageerror/network log.
