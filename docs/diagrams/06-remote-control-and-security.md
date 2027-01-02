# 06 — Tchiko RC Protocol, Cryptography, Security & PWA

## 1. Pairing & End-to-End Encrypted Handshake Sequence

Covers [`tchiko/remote/service.py`](../../tchiko/remote/service.py), [`tchiko/remote/crypto.py`](../../tchiko/remote/crypto.py), [`tchiko/remote/sigil.py`](../../tchiko/remote/sigil.py), [`tchiko/remote/server.py`](../../tchiko/remote/server.py), and [`rc/js/channel.js`](../../rc/js/channel.js).

```mermaid
sequenceDiagram
    autonumber
    participant Desk as Tchiko Desktop / Headless<br/>(remote/service.py)
    participant Sigil as Optical Sigil / QR<br/>(sigil.py / sigil.js)
    participant RC as Tchiko RC Browser<br/>(rc/js/channel.js)

    Desk->>Sigil: Generate 24B codeword (120s TTL)<br/>16B payload + CRC-16 + 6B RS GF(256)
    RC->>Sigil: Scan camera / drop image / #pair= URL fragment<br/>(adaptive threshold -> Berlekamp-Massey decode)
    RC->>Desk: Open WSS /ws (TLS + IP rate limit 12 fails / 60s)
    Desk->>RC: hello (ephemeral ECDH P-256 server_pub, server_nonce, host)
    Note over Desk,RC: Derive directional AES-256-GCM keys via HKDF-SHA256<br/>and compute matching 6-digit Safety Code
    RC->>Desk: auth (mode=pair|resume, client_pub, client_nonce, HMAC client_proof)
    Desk->>Desk: Validate curve point, proof & sigil TTL (or resume_secret)
    alt Auth fails
        Desk-->>RC: Close 4001/4003/4008/4029
    else Auth succeeds
        Desk->>Desk: Burn 120s sigil, evict prior WS client (close 4009)
        Desk->>RC: auth_ok (HMAC server_proof, safety_code, host)
        Desk-->>RC: [AES-256-GCM] paired (device_id + resume_secret -> config/rc_pair.json 0600)
        Desk-->>RC: [AES-256-GCM] state_sync
        Note over Desk,RC: Bidirectional binary AEAD frames (96-bit nonce, 128-bit tag)<br/>Strict monotonic 64-bit counter per direction (replay closes 4002)
    end
```

### WebSocket Close Codes (`tchiko/remote/service.py`)

| Code | Meaning |
| --- | --- |
| `4001` | Malformed auth / invalid key / unknown mode / handshake error |
| `4002` | Channel integrity failure (AEAD / counter replay / out-of-order) |
| `4003` | Sigil expired / sigil used / invalid proof / device unpaired / resume proof failed |
| `4008` | Handshake timeout |
| `4009` | Replaced by new authenticated connection (single-device rule) |
| `4029` | Rate limit / too many pairing or auth attempts / server busy |

## 2. Optical Tchiko Sigil Binary & Ring Layout (`tchiko/remote/sigil.py`)

```mermaid
flowchart LR
    subgraph Codeword["24-Byte (192-Bit) Codeword"]
        V["Byte 0<br/>version (1) / flags"]
        SID["Bytes 1–3<br/>session_id (3 B)"]
        SEC["Bytes 4–15<br/>pairing_secret (12 B)"]
        CRC["Bytes 16–17<br/>CRC-16/CCITT (2 B)"]
        RS["Bytes 18–23<br/>Reed-Solomon GF(256)<br/>6 parity B (fixes up to 3 bytes)"]
    end

    V --> SID --> SEC --> CRC --> RS

    subgraph Geometry["Concentric Ring SVG Geometry"]
        Face["Center BoopFace<br/>FACE_RADIUS = 0.40"]
        R3["Inner Ring: 56 cells (r=0.525)"]
        R2["Middle Ring: 64 cells (r=0.645)"]
        R1["Outer Ring: 72 cells (r=0.765)"]
        Loc["Solid Locator Ring<br/>0.88–1.00 (card half = 1.22)"]
    end

    RS --> Geometry
```

## 3. Tchiko RC WebSocket Protocol Surface (`tchiko/remote/service.py`)

HTTP endpoints on `RemoteHttpWsServer` (`tchiko/remote/server.py`): `GET /health`, `GET /ws` (WebSocket upgrade), and static `rc/` asset serving with CSP `default-src 'self'` and `X-Frame-Options: DENY`.

```mermaid
flowchart LR
    Client["Tchiko RC Browser"] -->|"34 Inbound Message Types"| InGroup
    OutGroup -->|"42 Outbound Message Types"| Client

    subgraph InGroup["Inbound (client -> server)"]
        I1["Session: ping, unpair, clear_activity,<br/>new_chat, request_telemetry, trigger_mood"]
        I2["Agent & Approvals: prompt,<br/>clarification_reply, approval_response"]
        I3["Config: update_config"]
        I4["Brain: brain_get, brain_consolidate,<br/>brain_teach, brain_toggle, brain_pin,<br/>brain_delete, brain_promote_skill"]
        I5["Experiences: experiences_list, experience_learn,<br/>experience_test, experience_approve,<br/>experience_toggle, experience_rollback, experience_delete"]
        I6["Live Mode: live_mode_toggle, live_voice_utterance,<br/>live_tts_interrupt, live_test_voice,<br/>live_screen_subscribe/unsubscribe/snapshot/input,<br/>live_vision_arm, live_stop_control"]
    end

    subgraph OutGroup["Outbound (server -> client)"]
        O1["Auth & Lifecycle: hello, auth_ok, auth_error,<br/>paired, state_sync, pong, kicked, replaced, error"]
        O2["Agent Streaming: agent_state, phase, chat_user,<br/>chat_reset, reply_start, thought, token,<br/>tool_call, reply_complete, activity_cleared"]
        O3["Approvals & Alerts: clarification_needed,<br/>approval_needed, approval_resolved,<br/>watchdog_alert, telemetry, config_updated, tunnel_status"]
        O4["Brain & Exp: brain_sync, brain_result,<br/>experiences_sync, experience_event, experience_result"]
        O5["Live Mode: live_state, live_voice_stage,<br/>live_voice_transcript, live_tts_chunk/done/stop,<br/>live_screen_frame/unavailable,<br/>live_input_ack, live_narration, live_vision_result"]
    end
```

## 4. Shell Risk Classifier & Supervised RBAC Approval Flow

Covers [`tchiko/config_manager.py`](../../tchiko/config_manager.py) and [`tchiko/system_tools.py`](../../tchiko/system_tools.py).

```mermaid
flowchart TD
    Cmd(["Proposed Shell Command"]) --> Hard{"Matches HARDCODED_DANGEROUS_PATTERNS?<br/>(rm -rf /, fork bomb, dd/mkfs/redirect raw dev,<br/>chmod -R 777 /)"}
    Hard -->|"Yes"| Block(["ALWAYS BLOCKED"])

    Hard -->|"No"| Policy{"is_command_allowed()<br/>denylist / allowlist /<br/>read-only / capability toggles"}
    Policy -->|"Denied"| Block
    Policy -->|"Allowed"| Classify["classify_command()<br/>Split on && || ; | |& & newline"]

    Classify --> T1["SAFE_READONLY<br/>(no redirect/subshell; argument-checked diagnostics)"]
    Classify --> T2["MUTATING_LOCAL<br/>(writes, packages, builds, redirects)"]
    Classify --> T3["PRIVILEGED_DESTRUCTIVE<br/>(sudo, pkexec, rm -rf, mkfs, ufw, curl|sh)"]

    T1 --> ExecRead["Run immediately<br/>(inside bwrap/firejail if terminal_sandbox=true)"]
    T2 & T3 --> Mode{"permissions.tool_execution_policy"}

    Mode -->|"always-proceed"| ExecWrite["Snapshot (action_ledger.json)<br/>& execute + PR_SET_NO_NEW_PRIVS"]
    Mode -->|"proceed-in-sandbox"| Sandbox["Run in sandbox or prompt if privileged"]
    Mode -->|"strict"| Block
    Mode -->|"request-review (default)"| Handler{"Approval handler wired?<br/>(Desktop GTK or Tchiko RC)"}

    Handler -->|"No (headless)"| HeadlessBlock["Return exit 126<br/>Append bash_blocked to audit_log.jsonl"]
    Handler -->|"Yes"| Prompt["Inline Approval Card<br/>(Desktop + RC approval_needed)"]
    Prompt -->|"Denied"| HeadlessBlock
    Prompt -->|"Approved"| ExecWrite

    ExecRead & Sandbox & ExecWrite --> Redact["redact_secrets() + append<br/>config/audit_log.jsonl (0600)"]
```

## 5. Tchiko RC Progressive Web App (`rc/`)

6 top-level views in `rc/index.html`: `view-chat`, `view-live`, `view-system`, `view-brain` (contains `#brain-panel-experiences` subpanel), `view-activity`, and `view-settings`.

```mermaid
flowchart TB
    SW["rc/sw.js<br/>Service Worker (network-first shell cache v3)<br/>+ rc/manifest.webmanifest"] --> HTML["rc/index.html + rc/css/rc.css"]
    HTML --> App["rc/js/app.js (2,969 lines)<br/>State store, 6 views, Brain/Exp SVG charts"]

    App --> Channel["rc/js/channel.js<br/>WebCrypto ECDH P-256 + AES-256-GCM WS"]
    App --> Sigil["rc/js/sigil.js<br/>Berlekamp-Massey Optical Sigil decoder"]
    App --> Scanner["rc/js/scanner.js<br/>Camera / image drop scanner"]
    App --> Audio["rc/js/live_audio.js<br/>PCM / TTS playback & hold-to-talk"]
    App --> Face["rc/js/boopface.js<br/>SVG BoopFace mood/coat renderer"]
    App --> MD["rc/js/markdown.js<br/>XSS-safe DOM Markdown renderer"]
    App --> PWA["rc/js/pwa.js<br/>Install prompt & standalone lifecycle"]
    App --> UI["rc/js/ui.js<br/>Toast, modals & SVG RingGauge helpers"]
```
