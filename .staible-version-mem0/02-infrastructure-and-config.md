# Infrastructure, Containers & Configuration

- **Last Updated**: 2026-12-18 05:11:22 +04

## Purpose & Scope
Covers container builds, systemd user service, Netlify static deployment, environment variables, configuration schema/migration (`config/settings.json`), persistent local storage (`config/`, `experiences/`), and log outputs.

## Directory & Key File Map
| Path | Responsibility | Key Entrypoints / Symbols |
| :--- | :------------- | :------------------------ |
| `Dockerfile` | Headless RC container (`python:3.12-slim-bookworm`, non-root `tchiko` UID 10001, `tini`) | `EXPOSE 8765`, `HEALTHCHECK` |
| `compose.yaml` | Local Docker Compose with named volumes (`tchiko-config`, `tchiko-experiences`, `tchiko-tls`) | Service `tchiko` |
| `docker/entrypoint.sh` | Seeds supervised defaults on first start/corrupt JSON; derives SANs from `TCHIKO_RC_PUBLIC_URL` | `exec python /app/main.py --remote ...` |
| `docker/healthcheck.py` | Reads `/proc/*/cmdline` for live `--rc-port`/`--rc-no-tls` and checks `GET /health` | `effective_endpoint()` |
| `run_tchiko.sh` | Desktop launcher streaming stdout/stderr via `tee -a logs/tchiko.log` with `GDK_BACKEND=x11,wayland` | `exec /usr/bin/python3 main.py "$@"` |
| `tchiko.service` | User systemd unit targeting `graphical-session.target` | `ExecStart=.../run_tchiko.sh` |
| `netlify.toml` | Publishes `landing/` static site | `[build] publish = "landing"` |
| `pyproject.toml` | Package metadata (`tchiko-assistant==2.0.0`), optional deps, `ruff` & `mypy` config | `tchiko = "main:main"` |
| `tchiko/config_manager.py` | Schema v2.0.0 validation, migration, atomic save, `antigravity.yaml` sync, RBAC policy engine | `ConfigManager`, `ollama_base_urls()` |

## Wiring & Dependencies
- **Configuration / Env vars**:
  - `OLLAMA_HOST`: Ollama base URL (fallback `http://127.0.0.1:11434`, `http://127.0.0.1:11435`).
  - `GEMINI_API_KEY`: Enables Gemini REST LLM fallback.
  - `TCHIKO_RC_PORT` (default `8765`), `TCHIKO_RC_TLS` (`1`/`0`), `TCHIKO_RC_PUBLIC_URL`, `TCHIKO_RC_SANS`, `TCHIKO_RC_TLS_CERT`, `TCHIKO_RC_TLS_KEY`.
  - `TCHIKO_PERMISSIONS` (`supervised` | `autonomous` in Docker entrypoint).
  - `TCHIKO_LOG_FILE` (override for `logs/tchiko.log`).
  - `GDK_BACKEND` (default `x11,wayland`), `DISPLAY` (default `:0`), `WAYLAND_DISPLAY`.
- **Persistent Files**:
  - `config/settings.json`: App & RBAC settings (v2.0.0).
  - `config/agent_memory.json`: CWD, recent turns (last 24), `agy_conversation_id`, `pending_task`, `active_session_id`.
  - `config/chat_sessions.db` (`0600`): SQLite tables `sessions`, `messages`, `memories`.
  - `config/audit_log.jsonl` (`0600`): Append-only JSONL security audit trail.
  - `config/rc_pair.json` (`0600`): Persisted single paired RC device (`device_id`, `resume_secret`, `device_name`).
  - `config/desktop_macros.json`: Recorded desktop macros and learned desktop lessons.
  - `config/screencast_token.txt`: Wayland ScreenCast portal restore token.
  - `~/.config/tchiko/rc-cert.pem` & `rc-key.pem` (`0600`): Self-signed EC P-256 TLS cert.
  - `antigravity.yaml`: Mirrored Antigravity policy config.

## Runtime, Commands & Log Locations
- **Start / Build command**: `make docker-build`, `make remote-headless`, `./run_tchiko.sh`
- **Health check**: `python3 docker/healthcheck.py` or `python3 main.py --validate-config`
- **Logs**: `logs/tchiko.log`, `config/audit_log.jsonl`

## Known Fragile Areas / Notes
- `ConfigManager` is hardened with `threading.RLock`, `unsubscribe()`, and atomic PID+TID temp replaces for `settings.json` and `antigravity.yaml`.
- `is_path_allowed()` protects `/etc/shadow`, `/etc/gshadow`, `/etc/sudoers`, `/etc/sudoers.d/*`, and `/boot/*`; `classify_command()` guards `awk` (`system`/`getline`/`|`/`>`) and checks the actual `systemctl` subcommand.
- `PerSessionMem0Store` (`config/chat_sessions.db`) uses `PRAGMA journal_mode=WAL`, `PRAGMA synchronous=NORMAL`, and `PRAGMA foreign_keys=ON`.
