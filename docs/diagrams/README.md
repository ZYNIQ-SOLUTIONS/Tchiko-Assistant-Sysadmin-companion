# Tchiko Assistant — Codebase Schemas, Flowcharts & Diagrams

Visual reference for **Tchiko Assistant v2.1.1** (`Tchiko-Assistant-Sysadmin-companion`), generated directly from the current source tree (`config.py`, `main.py`, `tchiko/`, `rc/`, `scripts/`, `tchiko-landing/`, `compose.yaml`, `db.docker-compose.yaml`, and `.github/workflows/`).

> All Mermaid diagrams render natively on GitHub, GitLab, VS Code, and Obsidian.

## Diagram Index

| File | Contents | Diagram Types |
| --- | --- | --- |
| [`01-system-architecture.md`](01-system-architecture.md) | High-level system architecture, full internal Python module dependency graph, and `main.py` dual-mode (GTK / headless RC) boot flow | `flowchart` |
| [`02-agent-and-prompt-flow.md`](02-agent-and-prompt-flow.md) | Full `_handle_prompt()` dispatch flowchart, `ResilientAgentLoop` state machine, GTK thread-isolation sequence, and `<ask_user>` / `<tchiko_response>` flow | `flowchart`, `stateDiagram-v2`, `sequenceDiagram` |
| [`03-live-mode-and-desktop-control.md`](03-live-mode-and-desktop-control.md) | Live Voice & early-start pipeline, visual OS control loop, 3-tier `LiveRouter` state machine, 13-tool Desktop MCP surface, optional NOCA / Gemini speech flow, and Live Monitor probe matrix | `flowchart`, `stateDiagram-v2` |
| [`04-data-and-storage-schemas.md`](04-data-and-storage-schemas.md) | ER diagram for all 4 SQLite databases, filesystem persistence map, `settings.json` / `EnvStore` config schema, core Python dataclass class diagram, and `action_schema.py` coordinate normalization | `erDiagram`, `classDiagram`, `flowchart` |
| [`05-brain-and-experiences.md`](05-brain-and-experiences.md) | `AdaptiveBrain` 6-source consolidation & 6-pillar XP pipeline, `Experience` maturity lifecycle state machine, and distillation/invocation sequence | `flowchart`, `stateDiagram-v2`, `sequenceDiagram` |
| [`06-remote-control-and-security.md`](06-remote-control-and-security.md) | Tchiko RC ECDH P-256 + AES-256-GCM pairing handshake, Optical Sigil binary/ring layout, complete WebSocket protocol catalog (34 inbound / 42 outbound), 3-tier RBAC shell risk classifier, and `rc/` PWA module architecture | `sequenceDiagram`, `flowchart` |
| [`07-deployment-and-ci.md`](07-deployment-and-ci.md) | Local desktop, Docker Compose + Cloudflare Tunnel, and optional DB/Mem0 topologies; CI/CD & release workflows; `tchiko-landing/` release-sync bot; and `SystemWatchdog` loop | `flowchart` |

## Snapshot Metrics (Current Codebase)

| Area | Count / Detail |
| --- | --- |
| Package version | `2.1.1` (`pyproject.toml`, `tchiko/__init__.py`) |
| Config schema version | `2.0.0` (`CURRENT_CONFIG_VERSION` in `tchiko/config_manager.py`) |
| Core Python (`config.py`, `main.py`, `tchiko/**/*.py`) | 59 files, 41,649 lines |
| Tchiko RC frontend (`rc/js/*.js` + `rc/sw.js`) | 10 JS files (5,408 lines total including service worker) |
| SQLite databases | 4 (`chat_sessions.db`, `environment.sqlite`, `live_telemetry.sqlite`, `live_semantic.sqlite`) |
| `EnvStore` typed fields | 15 (`2` API keys, `1` token, `12` service URLs) |
| Desktop MCP tools (`tchiko/desktop_mcp.py`) | 13 tools (`stdio` / `streamable-http`) |
| Slash commands (`tchiko/agent_engine.py`) | 37 command tokens (including aliases such as `/exps`, `/df`, `/docker`, `/ports`) |
| Tchiko RC WebSocket messages | 34 inbound client→server, 42 outbound server→client |
| Runbook skills (`skills/*.md`) | 14 Markdown YAML-frontmatter runbooks |
| Experience directories (`experiences/*/`) | 30 directories (3 seeded starters: `port-socket-inspector`, `systemd-service-doctor`, `disk-space-auditor`) |
| CI/CD workflows (`.github/workflows/`) | 3 (`ci.yml`, `release.yml`, `pages.yml`) |

## Related Documentation

- [`docs/ARCHITECTURE.md`](../ARCHITECTURE.md) — Engineering specification & design rationale
- [`docs/API.md`](../API.md) — Python API reference & RBAC approval contract
- [`docs/LIVE_MODE.md`](../LIVE_MODE.md) — Live Mode setup & local server commands
- [`docs/NOCA_LIVE_MODE.md`](../NOCA_LIVE_MODE.md) — Optional NVIDIA NOCA & Gemini speech experiment
- [`docs/DEPLOYMENT.md`](../DEPLOYMENT.md) — Systemd, Docker Compose, TLS, and Cloudflare Tunnel guide
- [`docs/TROUBLESHOOTING.md`](../TROUBLESHOOTING.md) — Operational runbook
