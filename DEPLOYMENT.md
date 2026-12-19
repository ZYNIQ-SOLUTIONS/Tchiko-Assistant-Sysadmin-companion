# Tchiko Assistant v2.0.x — Deployment (release hardening)

This file is the **operator quick reference** for LAN desktop + headless Tchiko RC. Full narrative (systemd, Cloudflare Tunnel, TLS) lives in [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

**Production go-live requires explicit owner approval** after UAT (`CLEARED_FOR_UAT` from the `/release` pipeline). Do not expose unsupervised RC to the public internet without review.

## Prerequisites

- **Desktop:** Ubuntu with GTK3/Cairo (see README §7).
- **Headless RC:** Linux host or Docker; Python 3.10+ or the published container image.
- Optional: `GEMINI_API_KEY`, `OLLAMA_HOST`, Node 22 (CI / RC channel tests), `xvfb-run` (desktop smoke).

## Environment variables (headless / Docker)

| Name | Purpose | Example | Required |
|------|---------|---------|----------|
| `TCHIKO_RC_PORT` | RC listen port | `8765` | No (default `8765`) |
| `TCHIKO_RC_TLS` | `1` HTTPS/WSS self-signed; `0` plain HTTP (behind TLS proxy) | `1` | No |
| `TCHIKO_RC_PUBLIC_URL` | Pairing link base URL | `https://192.168.1.20:8765` | Recommended (LAN) |
| `TCHIKO_RC_SANS` | TLS certificate SANs (comma-separated) | `192.168.1.20,rc.lan` | No |
| `TCHIKO_PERMISSIONS` | First-start seed: `supervised` (default) or `autonomous` | `supervised` | No |
| `TCHIKO_E2E_RC_PORT` | Local `e2e_verify.sh` RC smoke port | `38765` | Dev/CI only |
| `GEMINI_API_KEY` | Gemini REST tier | `…` | Optional |
| `OLLAMA_HOST` | Ollama URL (Docker: `http://host.docker.internal:11434`) | `http://127.0.0.1:11434` | Optional |
| `ALLOW_SKIP_LINT` | Skip ruff in `e2e_verify.sh` | `1` | Dev only |
| `ALLOW_SKIP_DESKTOP_SMOKE` | Skip GTK smoke without xvfb | `1` | Dev only |
| `ALLOW_SKIP_PLAYWRIGHT` | Skip Playwright RC shell test | `1` | Dev only |

Health probing inside the container uses `docker/healthcheck.py` (`tchiko-healthcheck`), which reads the live `main.py --remote` argv for `--rc-port` / `--rc-no-tls` and falls back to `TCHIKO_RC_PORT` / `TCHIKO_RC_TLS`.

## Build & run (Docker)

```bash
docker build -t tchiko-assistant:local .
docker run -d --name tchiko -p 8765:8765 \
  -e TCHIKO_RC_PUBLIC_URL=https://<host-ip>:8765 \
  -e TCHIKO_PERMISSIONS=supervised \
  -v tchiko-config:/app/config \
  -v tchiko-experiences:/app/experiences \
  -v tchiko-tls:/home/tchiko/.config/tchiko \
  tchiko-assistant:local
docker logs -f tchiko   # one-step pairing link
curl -fsk https://127.0.0.1:8765/health
docker exec tchiko python /usr/local/bin/tchiko-healthcheck
```

Compose:

```bash
TCHIKO_RC_PUBLIC_URL=https://<host>:8765 docker compose up -d
docker compose exec tchiko python /usr/local/bin/tchiko-healthcheck
```

## Python optional extras

```bash
pip install ".[sdk]"    # Google Antigravity SDK (Tier 4A)
pip install ".[memory]" # mem0ai semantic memory
```

Desktop and headless RC start without these; Settings shows backend status when unavailable.

## Verification

```bash
make e2e-verify          # full release gate (two consecutive passes)
python3 main.py --validate-config
python3 main.py --self-test
```

## Rollback

- **Docker:** stop container, restore previous image tag, reattach volumes.
- **Config:** supervised defaults in `config/settings.json`; corrupt JSON recovers via `supervised_permissions_template()` (see S02).

## Monitoring / logs

- Container: `docker logs tchiko`
- Host audit: `config/audit_log.jsonl` (append-only, mode `0600`)
- RC HTTP: `GET /health` → `{"ok":true}`