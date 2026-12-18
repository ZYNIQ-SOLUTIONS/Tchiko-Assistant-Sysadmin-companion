# System Overview & End-to-End Wiring

- **Last Updated**: 2026-12-18 05:11:22 +04

## Purpose & Scope
Tchiko Assistant (`v2.0.0`) is an autonomous Linux Sysadmin & DevOps desktop companion built in Python 3 (GTK3 + Cairo) paired with a zero-dependency E2EE HTTPS/WSS Remote Control web app (`rc/`), self-learning Experience tool registry (`experiences/`), visual desktop automation (`PipeWire` + `AT-SPI2` + `uinput`), and live voice engine (`lfm3-audio:2b` via Ollama).

## Directory & Key File Map
| Path | Responsibility | Key Entrypoints / Symbols |
| :--- | :------------- | :------------------------ |
| `main.py` | CLI & GTK desktop bootstrap, headless RC server, self-test | `main()`, `TchikoApplication`, `run_remote_headless()`, `run_self_test()` |
| `tchiko/` | Core backend engine, toolkit, desktop UI, voice, vision, memory | `ConfigManager`, `LinuxSystemToolkit`, `TchikoAgentEngine`, `ResilientAgentLoop` |
| `tchiko/remote/` | HTTPS/WSS server, E2EE channel, Optical Sigil/QR pairing | `RemoteHttpWsServer`, `RemoteControlService`, `TchikoPairWindow` |
| `rc/` | Vanilla ES-module PWA served by `RemoteHttpWsServer` | `rc/index.html`, `rc/js/app.js`, `rc/js/channel.js`, `rc/js/sigil.js`, `rc/js/markdown.js` |
| `landing/` & `index.html` | Static marketing & interactive demo landing site | `landing/index.html`, `index.html`, `landing/boopface/` |
| `config/` | Runtime settings, SQLite sessions/Mem0, audit log, RC pair state | `settings.json`, `chat_sessions.db`, `agent_memory.json`, `audit_log.jsonl`, `rc_pair.json` |
| `experiences/` | Built-in & self-learned Python automation scripts | `index.json`, `<slug>/{manifest.json,tool.py,history.jsonl}` |
| `skills/` | Bundled Markdown runbooks with YAML frontmatter | `git-recovery.md`, `gpu-cuda-doctor.md`, `nginx-tls-audit.md`, `postgres-doctor.md` |
| `tests/` | Python unittest suite + Node.js RC/Sigil E2E tests | `tests/test_*.py`, `tests/rc/*.test.mjs` |

## Wiring & Dependencies
- **Desktop Bootstrap (`main.py:TchikoApplication`)**:
  `ConfigManager` -> `LinuxSystemToolkit` -> `TchikoAgentEngine` -> `RemoteControlService` + `TchikoPairWindow` + `TchikoVoiceEngine` + `TchikoSettingsWindow` + `TchikoAssistantWindow` + `FloatingGhostWidget` + `SystemWatchdog`.
- **Prompt Data Flow**:
  UI / Voice / RC -> `TchikoAgentEngine.process_prompt_async()` (daemon thread, max 4 concurrent via `Semaphore(4)`) -> 5-tier dispatch (Slash commands -> `ConversationAnalyzer` -> Contextual follow-up -> Autonomous Linux action -> Antigravity SDK / `agy` CLI -> Gemini REST / Ollama `ResilientAgentLoop`) -> streaming callbacks marshaled via `GLib.idle_add` (GTK) or encrypted WS frames (RC).
- **Ports & Services**:
  - Tchiko RC HTTPS/WSS server: `0.0.0.0:8765` (configurable via `--rc-port` / `TCHIKO_RC_PORT`).
  - Local Ollama (optional): `http://127.0.0.1:11434` (or `OLLAMA_HOST`).
  - Optional Gemini REST API (`GEMINI_API_KEY`) or `agy` CLI.

## Runtime, Commands & Log Locations
- **Validate config**: `python3 main.py --validate-config`
- **Self-test & SVG export**: `python3 main.py --self-test`
- **Unit & integration tests**: `python3 -m unittest discover -s tests -v`
- **Lint & syntax check**: `make lint` (`python3 -m compileall -q main.py tchiko tests`)
- **Headless RC server**: `python3 main.py --remote --rc-port 8765 [--rc-no-tls]`
- **Desktop GUI**: `./run_tchiko.sh [--open-chat] [--open-settings] [--open-remote]`
- **Health check (RC)**: `GET https://127.0.0.1:8765/health` (or `http://` with `--rc-no-tls`) -> `200 {"ok":true}`
- **Logs**: `logs/tchiko.log` (via `run_tchiko.sh`), stdout/stderr in headless mode, `config/audit_log.jsonl` for command/file audit trail.

## Known Fragile Areas / Notes
- All GTK UI config subscribers (`assistant_window.py`, `ghost_widget.py`, `settings_window.py`) now marshal cross-thread updates via `GLib.idle_add`.
- `run_tchiko.sh` forces `/usr/bin/python3` so system `python3-gi` and `python3-gi-cairo` bindings are available (avoiding `Couldn't find foreign struct converter for 'cairo.Context'`).
- `ConfigManager` uses a re-entrant `RLock` and atomic PID+TID temp files for both `config/settings.json` and `antigravity.yaml`.
