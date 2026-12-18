# Frontend Architecture & UI

- **Last Updated**: 2026-12-18 14:52:00 +04

## Purpose & Scope

Three UI surfaces: GTK3 desktop companion, Tchiko RC web app, static landing/demo pages.

## GTK3 Desktop (`tchiko/*.py`)

| Component | File | Role |
| :-------- | :--- | :--- |
| Floating companion | `ghost_widget.py` | `FloatingGhostWidget`: BoopFace render, quick input, edge hide |
| Chat studio | `assistant_window.py` | `TchikoAssistantWindow`: chat, telemetry, activity feed, approvals |
| Settings | `settings_window.py` | RBAC, agent backends, voice, RC tunnel fields |
| Experiences UI | `experiences_view.py` | KPIs, learning curve, run/dry-run |
| Pairing dialog | `remote/pair_window.py` | Sigil SVG, QR, safety code |
| Renderer / theme | `svg_ghost_renderer.py`, `ui_theme.py` | Cairo vector + GTK CSS + markdown→Pango |

**Threading rule**: cross-thread UI updates via `GLib.idle_add` (documented in `docs/ARCHITECTURE.md`, hardened in tests).

## Tchiko RC (`rc/`)

| Asset | Role |
| :---- | :--- |
| `rc/index.html`, `rc/css/rc.css` | Pair screen + 5-tab shell + session modal |
| `rc/js/app.js` | `TchikoRCApp` state, WS dispatcher, voice (Web Speech) |
| `rc/js/channel.js` | WebCrypto E2EE client |
| `rc/js/markdown.js`, `ui.js`, `boopface.js` | Safe markdown, gauges, mascot |

Served statically by `RemoteHttpWsServer`; no bundler — native ES modules.

## Static Marketing

- `landing/index.html` + `landing/boopface/` — Netlify/GitHub Pages target (`netlify.toml`, `.github/workflows/pages.yml`).
- Root `index.html` — duplicate/interactive demo workbench (not the live RC app).

## Build / Deploy

- **No** separate frontend build step for RC or landing (static assets committed).
- Desktop "build" is procedural SVG export via `main.py --self-test`.

## Runtime

- Desktop: `./run_tchiko.sh --open-chat`
- RC UI: browse to RC base URL after `main.py --remote`
- Landing: static server over `landing/` directory

## Known Fragile Areas

- RC and desktop both strip hidden `<channel|>` blocks (`ui_theme.py`, `rc/js/markdown.js`).
- Mobile pairing depends on browser secure context (HTTPS or localhost) for WebCrypto/`getUserMedia` (`tchiko/remote/server.py` header comment).
- Full multi-tab RC browser walkthrough is manual (`06-quality-and-tests.md` Flow 2).