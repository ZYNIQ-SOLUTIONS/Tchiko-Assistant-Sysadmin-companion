# 07 — Deployment Topologies, CI/CD, Landing Bot & Watchdog

## 1. Deployment Topologies

Covers [`tchiko.service`](../../tchiko.service), [`run_tchiko.sh`](../../run_tchiko.sh), [`scripts/serve_live_stack.sh`](../../scripts/serve_live_stack.sh), [`scripts/serve_vllm_minicpm.sh`](../../scripts/serve_vllm_minicpm.sh), [`compose.yaml`](../../compose.yaml), and [`db.docker-compose.yaml`](../../db.docker-compose.yaml).

```mermaid
flowchart TB
    subgraph Desktop["A. Local Ubuntu Desktop (systemd --user tchiko.service)"]
        RunSh["run_tchiko.sh<br/>(venv + GDK_BACKEND=wayland,x11<br/>+ auto-start cached local servers)"]
        AppGUI["main.py (GTK3 GUI + RC :8765)"]
        subgraph LocalGPU["Optional Local GPU Servers (127.0.0.1)"]
            STT["STT :8002 (granite-speech)"]
            TTS["TTS :8003 (CosyVoice3)"]
            VLM["VLM :8004 (LFM2.5-VL-3B)"]
            VER["Verifier :8005 (SmolVLM2)"]
            Mini["MiniCPM-o (:8099 / :8001)"]
            Oll["Ollama (:11434)"]
        end
        RunSh --> AppGUI
        AppGUI -.-> LocalGPU
    end

    subgraph Headless["B. Headless Container (compose.yaml)"]
        Ctr["tchiko (UID 10001, non-root)<br/>main.py --remote :8765 (TLS)<br/>/health check every 30s"]
        Vols["Named Volumes:<br/>tchiko-config -> /app/config<br/>tchiko-experiences -> /app/experiences<br/>tchiko-tls -> /home/tchiko/.config/tchiko"]
        CF["cloudflared sidecar<br/>(profile: tunnel)<br/>quick trycloudflare or TUNNEL_TOKEN"]
        Ctr --- Vols
        CF -.->|"HTTPS / loopback :8766"| Ctr
    end

    subgraph OptDB["C. Optional External Memory/DB Stack (db.docker-compose.yaml)"]
        Mongo["mongo:8.0 (:27017)"]
        Chroma["chromadb/chroma (:8000)"]
        PG["pgvector/pgvector:pg17 (:5432)"]
        Mem0["mem0 server (:8888 -> :8000)"]
        Mem0 --> PG
    end
```

## 2. CI/CD & Release Workflows (`.github/workflows/`)

```mermaid
flowchart LR
    subgraph CI["ci.yml (push/PR to main)"]
        C1["compileall + unittest (xvfb)"] --> C2["main.py --self-test"]
        C2 --> C3["Headless import check<br/>(no gi / cairo)"]
        C3 --> C4["ruff==0.17.6 check"]
        C4 --> C5["scripts/e2e_verify.sh<br/>(double-pass + Node RC E2E +<br/>Playwright smoke)"]
        C6["docker build & /health smoke<br/>(verify UID 10001 & supervised perms)"]
    end

    subgraph REL["release.yml (tag vX.Y.Z)"]
        R1["Verify tag == pyproject.toml<br/>== tchiko/__init__.py + CHANGELOG"] --> R2["Full test, self-test, headless & ruff"]
        R2 --> R3["Build & smoke-test amd64 image"]
        R3 --> R4["Push multi-arch (amd64, arm64)<br/>to GHCR + SBOM + provenance"]
        R4 --> R5["Publish GitHub Release<br/>(notes from CHANGELOG.md)"]
    end

    subgraph PAGES["pages.yml (landing/** changes)"]
        P1["Upload landing/ artifact"] --> P2["Deploy to GitHub Pages"]
    end
```

## 3. Release-Sync Landing Bot (`tchiko-landing/`)

Standalone TypeScript agent (`@grok/agent-sdk` + `zod`) that keeps `landing/` synchronized with published releases.

```mermaid
flowchart LR
    Event["GitHub release.published<br/>(channels/github.ts)"] --> Wake["lib/wake.ts<br/>Trigger agent run"]
    Wake --> Agent["bot/agent.ts<br/>(instructions.md + skills:<br/>release-sync.md, unslop-landing.md)"]
    Agent --> T1["tools/read_release.ts"]
    Agent --> T2["tools/read_landing.ts"]
    Agent --> T3["tools/open_landing_pr.ts"]
    T3 --> PR["Pull Request updating landing/"]
```

## 4. Proactive System Watchdog Loop (`tchiko/watchdog.py`)

```mermaid
flowchart LR
    subgraph Monitors["Background Monitoring"]
        Poll["Periodic Poll (default 45s)<br/>- RAM >= 90%<br/>- Disk >= 90%<br/>- Inodes >= 90%<br/>- Zombie procs >= 10<br/>- Failed systemd units<br/>- TLS expiry <= 14d"]
        Journal["Real-time Stream<br/>journalctl -f -p err..emerg -o json<br/>(OOM-kill, segfault, kernel panic,<br/>core dumped, unit failed)"]
    end

    Poll --> Dedup{"Cooldown dedup<br/>(default 600s per key)"}
    Journal --> Dedup
    Dedup -->|"New / expired cooldown"| Trace["Capture last_trace context"]
    Trace --> Alert["on_anomaly callback<br/>-> Ghost alert / Chat banner<br/>-> RC watchdog_alert"]
    Dedup -->|"Within cooldown"| Skip(["Suppress duplicate"])
```
