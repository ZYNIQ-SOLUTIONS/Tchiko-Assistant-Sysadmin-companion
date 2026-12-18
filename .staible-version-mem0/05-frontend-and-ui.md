# Frontend Architecture & UI Wiring

- **Last Updated**: 2026-12-18 05:11:22 +04

## Purpose & Scope
Covers the three UI surfaces: (1) Ubuntu GTK3/Cairo desktop windows, (2) Tchiko RC zero-dependency ES-module Web App (`rc/`), and (3) Static marketing/demo landing page (`landing/` and root `index.html`).

## Directory & Key File Map
| Path | Responsibility | Key Entrypoints / Symbols |
| :--- | :------------- | :------------------------ |
| `tchiko/ghost_widget.py` | Frameless RGBA floating companion, anchored speech bubble, quick-input pill, hover dock, DnD, context menu | `FloatingGhostWidget` |
| `tchiko/assistant_window.py` | 4-tab studio window (Chat + Mem0 sidebar, System telemetry gauges, Experiences, Activity) | `TchikoAssistantWindow`, `_ReplyTask` |
| `tchiko/settings_window.py` | 3-page auto-saving Settings window (Access, Agent, Companion/Voice/Desktop) | `TchikoSettingsWindow` |
| `tchiko/experiences_view.py` | Experiences KPIs, PyCairo learning curve chart, inspector & runner | `ExperiencesView`, `LearningCurveChart` |
| `tchiko/remote/pair_window.py` | GTK3 pairing dialog showing Optical Sigil SVG, Web App QR, one-step link & safety code | `TchikoPairWindow` |
| `tchiko/svg_ghost_renderer.py` | Procedural Cairo "BoopFace" renderer + SVG/GdkPixbuf export | `SvgGhostRenderer`, `THEMES`, `EMOTION_LIST` |
| `tchiko/ui_theme.py` | Process-wide GTK3 CSS, widget helpers, HiDPI Cairo->Pixbuf, Markdown-to-Pango renderer | `apply_theme()`, `RingGauge`, `markdown_to_pango()`, `strip_hidden_blocks()` |
| `rc/index.html`, `rc/css/rc.css` | Tchiko RC responsive desktop/mobile SPA shell (Pair screen + 5 tabs + Session modal) | `#pair-screen`, `#app-shell`, `#session-modal` |
| `rc/js/app.js` | RC app controller, state store, WS message dispatcher, DOM rendering, Web Speech voice | `TchikoRCApp` |
| `rc/js/channel.js` | Browser WebCrypto P-256 ECDH / HKDF / AES-256-GCM E2EE WebSocket client | `TchikoChannel`, `decodePairFragment()` |
| `rc/js/sigil.js`, `rc/js/scanner.js` | Pure-JS camera/image Optical Sigil computer-vision & RS decoder + `#pair=` URL consumer | `decodeSigilFromRGBA()`, `SigilCameraScanner`, `consumeHashPairToken()` |
| `rc/js/markdown.js`, `rc/js/ui.js`, `rc/js/boopface.js` | Safe DOM markdown renderer, SVG `RingGauge`/toasts, animated SVG BoopFace mascot | `renderMarkdown()`, `stripHiddenBlocks()`, `BoopFaceAvatar` |
| `landing/index.html`, `index.html` | Static landing site with `<boop-face>` Web Component & interactive workbench | `landing/boopface/boopface.js` |

## Wiring & Dependencies
- **GTK3 Desktop UI**: Uses system `/usr/bin/python3` with `PyGObject` (`Gtk 3.0`, `Gdk`, `GdkPixbuf`, `GLib`) and `pycairo`. All cross-thread UI updates must marshal via `GLib.idle_add`.
- **Tchiko RC Web App**: Served directly by `RemoteHttpWsServer` from `rc/`. Communicates exclusively over `/ws` using `rc/js/channel.js` and persists pairing tokens in `localStorage['tchiko_rc_pair_v1']`.

## Runtime, Commands & Log Locations
- **Desktop GUI**: `./run_tchiko.sh --open-chat` (logs to `logs/tchiko.log`)
- **RC Web App**: `python3 main.py --remote --rc-port 8765 --rc-no-tls` -> open `http://127.0.0.1:8765/`
- **JS/RC Tests**: `python3 -m unittest tests.test_remote_e2e tests.test_remote_sigil -v`

## Known Fragile Areas / Notes
- GTK3 UI hardened: Pango descriptions are `html.escape()`d (`settings_window.py`), full-access calculation respects file/net/sandbox settings, approval requests queue in FIFO order (`assistant_window.py`), `approve`/`learn` run off the main thread (`experiences_view.py`), and SVG `PixbufLoader` is guarded (`pair_window.py`).
- `<channel|>` hidden-block stripping keeps the final answer on both Desktop (`ui_theme.py`) and RC (`rc/js/markdown.js`), and link href quotes are `%22`-escaped.
- RC web app (`rc/js/app.js`, `rc/js/channel.js`): `_sendChain` recovers from errors, composer resets `busy` on server `error`/send failure/disconnect, sliders are debounced, unpair clears `#pair-error` without duplicate toasts, hidden BoopFace RAF loops pause cleanly.
- Landing pages (`landing/index.html`, `index.html`): HTML escaping and clipboard promise error handling hardened.
