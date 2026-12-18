# APIs, Protocols & Data Contracts

- **Last Updated**: 2026-12-18 05:11:22 +04

## Purpose & Scope
Covers the Tchiko RC HTTP/HTTPS & RFC 6455 WebSocket server, E2EE ECDH/HKDF/AES-256-GCM framing, Optical Sigil & QR pairing protocol, client/server message schemas, and local SQLite/JSON data models.

## Directory & Key File Map
| Path | Responsibility | Key Entrypoints / Symbols |
| :--- | :------------- | :------------------------ |
| `tchiko/remote/server.py` | Stdlib asyncio HTTP/1.1 + TLS 1.2+ static & WebSocket server, self-signed & custom TLS cert mgmt | `RemoteHttpWsServer`, `WebSocketConnection`, `ensure_tls_cert()` |
| `tchiko/remote/service.py` | Pairing sessions, single-device E2EE session manager, rate limiting, message dispatch to engine/toolkit/experiences | `RemoteControlService`, `PairingSession`, `PairedDevice` |
| `tchiko/remote/crypto.py` | Ephemeral P-256 ECDH, HKDF-SHA256, HMAC-SHA256, AES-256-GCM framing (native + pure-Python fallback) | `EncryptedChannel`, `derive_session_keys()`, `safety_code()` |
| `tchiko/remote/sigil.py` | 24-byte (16B payload + CRC-16 + 6B RS) circular Optical Sigil encoder & SVG renderer | `encode_sigil_payload()`, `render_sigil_svg()` |
| `tchiko/remote/qr.py` | Pure-Python ISO/IEC 18004 QR code encoder (v1-v10) for Web App URL | `encode_qr()`, `render_qr_svg()` |

## HTTP & WebSocket Endpoints
- `GET /health` -> `200 OK` `{"ok":true}`
- `GET /` and `GET /<static>` -> serves `rc/` with strict CSP, `nosniff`, `DENY`, `no-store`, path-traversal protection
- `GET /ws` (`Upgrade: websocket`) -> Origin-checked RFC 6455 WebSocket:
  1. Server -> Client plaintext JSON `hello` (`server_pub`, `server_nonce`, `host`, `v: 1`)
  2. Client -> Server plaintext JSON `auth` (`mode`: `"pair"` | `"resume"`, `client_pub`, `client_nonce`, `proof`, `device_name`, `session_id` | `device_id`)
  3. Server -> Client plaintext JSON `auth_ok` (`proof`, `safety_code`, `host`) or `auth_error` (`code`, `message`)
  4. Post-auth: strictly binary AES-256-GCM frames (`uint64be(ctr) || ciphertext || tag`), monotonic counter enforced; initial encrypted `paired` (on pair) + `state_sync`.

## Application Messages (Encrypted JSON)
- **Client -> Server**: `ping`, `request_telemetry`, `prompt`, `clarification_reply`, `approval_response`, `new_chat`, `clear_activity`, `trigger_mood`, `update_config`, `experiences_list`, `experience_run`, `experience_test`, `experience_approve`, `experience_toggle`, `experience_rollback`, `experience_delete`, `experience_learn`, `unpair`.
- **Server -> Client**: `paired`, `state_sync`, `pong`, `telemetry`, `config_updated`, `experiences_sync`, `experience_result`, `experience_event`, `clarification_needed`, `phase`, `chat_user`, `reply_start`, `thought`, `tool_call`, `token`, `reply_complete`, `agent_state`, `approval_needed`, `approval_resolved`, `chat_reset`, `activity_cleared`, `watchdog_alert`, `error`, `replaced`, `kicked`.

## Data Models (`config/chat_sessions.db`)
- `sessions(id TEXT PK, title TEXT, created_at REAL, updated_at REAL, cwd TEXT)`
- `messages(id INTEGER PK, session_id TEXT FK, role TEXT, content TEXT, ts REAL, tools_count INT, elapsed_sec REAL)`
- `memories(id INTEGER PK, session_id TEXT FK, fact TEXT, embedding_json TEXT, created_at REAL)`

## Known Fragile Areas / Notes
- Pairing rate limiting (`6 / 60s`, close `4029`) and SHA-256 `device_fingerprint` are active in `_authenticate()`.
- `WebSocketConnection.recv()` guards all mid-frame reads and validates RFC 6455 control frames (`fin=True`, `len<=125`) and `Sec-WebSocket-Version: 13`.
- `_apply_config_patch()` and `trigger_mood` validate enums, moods, and numeric ranges safely; active client disconnect cancels orphaned approvals and resets `_busy`.
- `RemoteControlService.stop()` unsubscribes config and experience listeners; missing custom TLS cert/key files emit a warning to stderr before falling back.
- `docs/ARCHITECTURE.md` handshake diagram is synchronized with the live `hello` -> `auth` -> `auth_ok` -> encrypted `paired` protocol.
