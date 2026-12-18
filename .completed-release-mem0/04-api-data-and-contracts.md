# APIs, Protocols & Data Contracts

- **Last Updated**: 2026-12-18 14:52:00 +04

## Purpose & Scope

Tchiko RC HTTP/WebSocket surface, E2EE framing, pairing (Sigil/QR/link), WS application messages, CLI flags, and local data models.

## HTTP / WebSocket (`tchiko/remote/server.py`, `service.py`)

| Endpoint | Behavior |
| :------- | :------- |
| `GET /health` | `200` JSON `{"ok":true}` |
| `GET /`, static under `rc/` | CSP, `nosniff`, `DENY` framing; traversal blocked (tests in `tests/test_remote_e2e.py`) |
| `GET /ws` | RFC 6455; Origin check; max message 5 MiB |

**Handshake (plaintext JSON, then AES-256-GCM binary frames)**:

1. Server `hello` (`server_pub`, `server_nonce`, `v`)
2. Client `auth` (`mode`: `pair` \| `resume`, keys, proof, device metadata)
3. Server `auth_ok` or `auth_error`
4. Encrypted: `paired`, `state_sync`, then app traffic

Crypto: `tchiko/remote/crypto.py` — ECDH P-256, HKDF-SHA256, HMAC, monotonic counters.

Pairing UX: `tchiko/remote/sigil.py`, `qr.py`; client `rc/js/sigil.js`, `scanner.js`; `#pair=<token>` fragment.

## WebSocket Application Messages (encrypted JSON)

**Client → Server** (representative): `ping`, `prompt`, `approval_response`, `clarification_reply`, `new_chat`, `update_config`, `experiences_list`, `experience_run`, `experience_learn`, `unpair`, …

**Server → Client**: `pong`, `telemetry`, `token`, `thought`, `tool_call`, `reply_complete`, `approval_needed`, `watchdog_alert`, `experiences_sync`, `error`, `replaced`, …

Full lists documented inline in `.staible-version-mem0/04-api-and-contracts.md` parity with `tchiko/remote/service.py` dispatch table.

## CLI Contract (`main.py`)

| Flag | Effect |
| :--- | :----- |
| `--self-test` | Subsystem checks + SVG export |
| `--validate-config` | Schema validation exit code |
| `--remote` | Headless RC only |
| `--rc-port`, `--rc-no-tls`, `--rc-public-url` | Server bind/TLS/URL |
| `--rc-tls-cert`, `--rc-tls-key` | Custom TLS |
| `--rc-tunnel`, `--rc-tunnel-token`, `--rc-tunnel-install` | Cloudflare Tunnel |
| `--open-chat`, `--open-settings`, `--open-remote` | Desktop window toggles |

Console entry points: `pyproject.toml` scripts `tchiko`, `tchiko-desktop-mcp`.

## Local Data Models

**SQLite** (`tchiko/chat_sessions.py`): tables `sessions`, `messages`, `memories` (WAL, FK enforced).

**JSON**: `config/settings.json` schema v2.0.0; `config/agent_memory.json` turn context; `experiences/index.json` catalog; per-experience `manifest.json` + `tool.py`.

**Experience manifest fields** (typical): `slug`, `title`, `category`, `risk_tier`, `maturity`, `triggers`, `version`.

## Python Public API

Documented in `docs/API.md` — `ConfigManager`, `LinuxSystemToolkit`, remote TLS helpers, watchdog.

## Known Fragile Areas

- Pairing rate limit and single active client enforced in `RemoteControlService._authenticate`.
- Custom TLS env paths warn and fall back to self-signed if files missing (`server.py:L137-141`).
- Node harness `tests/rc/e2e_channel.test.mjs` is the reference client for crypto interop.