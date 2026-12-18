# System Overview & End-to-End Wiring

- **Last Updated**: 2026-12-18 14:52:00 +04

## Purpose & Scope

Tchiko Assistant (`v2.0.0`, `pyproject.toml`, `tchiko/__init__.py`) is an autonomous Linux sysadmin desktop companion (Python 3.10+, GTK3/Cairo) with a headless **Tchiko RC** HTTPS/WSS web app (`rc/`), optional Google Antigravity SDK/CLI backends (`antigravity.yaml`), local Ollama/vLLM fallbacks, self-learning **Experiences** (`experiences/`), and static marketing sites (`landing/`, root `index.html`). **193** git-tracked files (`git ls-files | wc -l`).

## Directory & Key File Map

| Path | Responsibility | Key entrypoints |
| :--- | :------------- | :-------------- |
| `main.py` | CLI, GTK bootstrap, headless RC, self-test | `main()`, `TchikoApplication`, `run_remote_headless()`, `run_self_test()` |
| `tchiko/` | Agent engine, toolkit, UI, voice, brain, remote | `TchikoAgentEngine`, `LinuxSystemToolkit`, `ConfigManager` |
| `tchiko/remote/` | Stdlib HTTPS/WSS + E2EE RC service | `RemoteHttpWsServer`, `RemoteControlService` |
| `rc/` | Vanilla ES-module RC PWA | `rc/index.html`, `rc/js/app.js`, `rc/js/channel.js` |
| `experiences/` | AST-validated automation tools | `experiences/index.json`, `<slug>/manifest.json`, `tool.py` |
| `config/` | Runtime settings & local state (many gitignored) | `config/settings.json` (tracked template) |
| `skills/` | Markdown runbooks | `skills/*.md` |
| `tests/` | `unittest` + Node RC channel tests | `tests/test_*.py`, `tests/rc/*.test.mjs` |

## Wiring & Data Flow

```text
GTK UI / Voice / RC prompt
  -> TchikoAgentEngine.process_prompt_async()  (main.py:TchikoApplication)
  -> Tier 1 slash -> Tier 2 memory -> Tier 3 deterministic -> Tier 4 Antigravity SDK/agy -> Tier 5 ReAct (agent_engine.py)
  -> LinuxSystemToolkit + ExperienceRegistry + DesktopVisionAgent
  -> GLib.idle_add (desktop) or encrypted WS frames (tchiko/remote/service.py)
```

- **RC path**: Browser `rc/js/channel.js` -> `GET /ws` -> `RemoteControlService` -> same engine/toolkit as desktop.
- **Config fan-out**: `ConfigManager` observers -> settings UI, ghost widget, RC `config_updated` (`tchiko/config_manager.py`).

## Ports & Services

| Service | Default | Config |
| :------ | :------ | :----- |
| Tchiko RC HTTPS/WSS | `0.0.0.0:8765` | `--rc-port`, `TCHIKO_RC_PORT` |
| Ollama (optional) | `http://127.0.0.1:11434` | `OLLAMA_HOST`, `config_manager.ollama_base_urls()` |
| vLLM (optional) | `http://127.0.0.1:8001` | `agent.vllm_base_url` in `config/settings.json` |
| Desktop MCP (optional) | CLI via `run_tchiko.sh --mcp` | `tchiko/desktop_mcp.py` |

## Boot, Stop & Health

| Action | Command |
| :----- | :------ |
| Desktop UI | `./run_tchiko.sh` or `make run` (`run_tchiko.sh` -> `.venv` + `main.py`) |
| Headless RC | `python3 main.py --remote` / `make remote-headless` |
| Docker RC | `docker compose up -d` (`compose.yaml` -> port `8765`) |
| Validate config | `python3 main.py --validate-config` |
| Self-test | `python3 main.py --self-test` |
| Unit tests | `python3 -m unittest discover -s tests -v` / `make test` |
| RC health | `GET https://<host>:8765/health` -> `200 {"ok":true}` (`tchiko/remote/server.py` ~L544) |
| Container health | `docker/healthcheck.py` (`Dockerfile` HEALTHCHECK) |
| Stop desktop | Close windows or SIGINT; RC: `service.stop()` / container SIGTERM via `tini` |

**Logs**: `logs/tchiko.log` (`run_tchiko.sh`), `config/audit_log.jsonl` (gitignored at runtime), headless stdout/stderr.

## Known Fragile Areas

- Desktop requires system `python3-gi` / Cairo; `run_tchiko.sh` uses `--system-site-packages` and warns if GTK missing.
- `GDK_BACKEND=x11,wayland` set in `main.py:L20-21` and launcher for positioning on Ubuntu Wayland.
- Headless/container path avoids Gtk import via lazy Cairo in `tchiko/__init__.py:L32-42`.