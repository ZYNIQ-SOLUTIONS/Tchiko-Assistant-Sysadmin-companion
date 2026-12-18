# Infrastructure, Containers & Configuration

- **Last Updated**: 2026-12-18 15:20:00 +04

## Purpose & Scope

Containers, Compose, CI/CD workflows, systemd desktop unit, static site publishing, environment variable names, `config/settings.json` schema, and persistent volumes.

## Directory & Key File Map

| Path | Role |
| :--- | :--- |
| `Dockerfile` | Headless RC image: Python 3.12 slim, UID `10001`, `cryptography`, `tini`, `EXPOSE 8765` |
| `compose.yaml` | Service `tchiko` + optional `cloudflared` profile `tunnel` |
| `docker/entrypoint.sh` | Seeds supervised permissions on empty/corrupt config; sets `TCHIKO_RC_SANS` from public URL |
| `docker/healthcheck.py` | Probes live `--rc-port` / TLS mode + `GET /health` |
| `run_tchiko.sh` | `.venv` sync from `requirements.txt`, logs via `tee` to `logs/tchiko.log` |
| `tchiko.service` | User systemd unit -> `run_tchiko.sh` |
| `netlify.toml` | Publish `landing/` |
| `.github/workflows/ci.yml` | Ubuntu 24.04: compileall, unittest+xvfb, self-test, ruff, Docker smoke |
| `.github/workflows/release.yml` | Tag `v*.*.*`: version gate, tests, multi-arch GHCR push, GitHub Release |
| `.github/workflows/pages.yml` | GitHub Pages for landing |
| `pyproject.toml` | Package metadata; **core `dependencies = []`**; optional extras `desktop`, `sdk`, `remote`, `memory`, `desktop-mcp`, `screenenv`, `dev` |
| `requirements.txt` | Desktop/MCP stack: `fastmcp`, `mss`, `screenenv`, `Pillow`, `cryptography` (no `google-antigravity`) |
| `antigravity.yaml` | Mirrored Antigravity policy; synced by `ConfigManager` |
| `tchiko/config_manager.py` | Schema v2.0.0, RBAC, atomic saves, `validate_config()`, `migrate_config()` |

## Environment Variables (names only)

| Variable | Purpose |
| :------- | :------ |
| `OLLAMA_HOST` | Ollama API base URL |
| `GEMINI_API_KEY` | Gemini REST for Tier 5 / voice paths |
| `TCHIKO_RC_PORT` | RC listen port (default `8765`) |
| `TCHIKO_RC_TLS` | `1` HTTPS/WSS, `0` plain (proxy only) |
| `TCHIKO_RC_PUBLIC_URL` | Pairing link base URL |
| `TCHIKO_RC_SANS` | Extra TLS SANs (comma-separated) |
| `TCHIKO_RC_TLS_CERT`, `TCHIKO_RC_TLS_KEY` | Custom TLS PEM paths |
| `TCHIKO_RC_TUNNEL`, `CLOUDFLARE_TUNNEL_TOKEN`, `TCHIKO_CF_TUNNEL_TOKEN` | Cloudflare Tunnel |
| `TCHIKO_PERMISSIONS` | Docker first-boot: `supervised` \| `autonomous` (`docker/entrypoint.sh`) |
| `TCHIKO_VENV_DIR`, `TCHIKO_PYTHON`, `TCHIKO_LOG_FILE` | Launcher overrides (`run_tchiko.sh`) |
| `GDK_BACKEND`, `DISPLAY`, `WAYLAND_DISPLAY` | GTK display backend |
| `TCHIKO_TAG` | Compose image tag (`compose.yaml`) |

## Persistent Data (`config/`, volumes)

| Path | Notes |
| :--- | :---- |
| `config/settings.json` | Tracked **supervised** RBAC template (`slices/S02-supervised-config-template.md`); no wildcard allowlist or tunnel secrets in git |
| `config/agent_memory.json`, `chat_sessions.db`, `audit_log.jsonl`, `rc_pair.json` | **gitignored** (`.gitignore`) |
| Docker volumes | `tchiko-config`, `tchiko-experiences`, `tchiko-tls` (`compose.yaml`) |
| TLS material | `~/.config/tchiko/rc-cert.pem`, `rc-key.pem` (container: `/home/tchiko/.config/tchiko`) |

## CI/CD Summary

- **CI** (`.github/workflows/ci.yml`): No `mypy`; Node 22 installed for RC JS tests invoked via Python `tests/test_remote_e2e.py`.
- **Release**: Image `ghcr.io/zyniq-solutions/tchiko-assistant`; tag must match `pyproject.toml` and `tchiko/__init__.py::__version__`.

## Known Fragile Areas

- Docker entrypoint and tracked `config/settings.json` both seed supervised RBAC unless the operator opts into `TCHIKO_PERMISSIONS=autonomous` or enables master permissions in Settings.
- Optional Antigravity SDK not installed by `requirements.txt`; requires `pip install .[sdk]` or manual install for Tier 4.