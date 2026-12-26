# 01 — System Architecture, Module Dependencies & Boot Flow

## 1. High-Level System Architecture

```mermaid
flowchart TB
    subgraph UI["User-Facing Surfaces"]
        Ghost["FloatingGhostWidget<br/>(tchiko/ghost_widget.py)<br/>PyCairo 28 FPS + Input Shape"]
        Chat["TchikoAssistantWindow<br/>(tchiko/assistant_window.py)<br/>Chat + Live Monitor + Brain + Exp"]
        Settings["TchikoSettingsWindow<br/>(tchiko/settings_window.py)"]
        EnvWin["TchikoEnvironmentWindow<br/>(tchiko/env_window.py)"]
        PairWin["TchikoPairWindow<br/>(tchiko/remote/pair_window.py)"]
        Cursor["VirtualRedCursor<br/>(tchiko/virtual_cursor.py)"]
        RCPWA["Tchiko RC PWA Browser<br/>(rc/index.html, rc/js/*.js, rc/sw.js)"]
    end

    subgraph Core["Orchestration & Core Engine"]
        Main["TchikoApplication / CLI<br/>(main.py, config.py)"]
        Engine["TchikoAgentEngine<br/>(tchiko/agent_engine.py)"]
        Loop["ResilientAgentLoop<br/>(tchiko/agent_loop.py)"]
        Conv["ConversationAnalyzer<br/>(tchiko/conversation.py)"]
        Brain["AdaptiveBrain<br/>(tchiko/brain.py)"]
        Exp["ExperienceRegistry<br/>(tchiko/experiences.py)"]
        Skills["SkillsLoader<br/>(tchiko/skills_loader.py)"]
        Cfg["ConfigManager<br/>(tchiko/config_manager.py)"]
        EnvStore["EnvStore<br/>(tchiko/env_store.py)"]
        Tools["LinuxSystemToolkit<br/>(tchiko/system_tools.py)"]
        Watchdog["SystemWatchdog<br/>(tchiko/watchdog.py)"]
    end

    subgraph Live["Live Mode, Audio & Desktop Vision"]
        LiveCtrl["LiveModeController<br/>(tchiko/live_mode.py)"]
        LiveUp["LiveUpgradeRuntime<br/>(tchiko/live_upgrade.py)"]
        Voice["TchikoVoiceEngine<br/>(tchiko/voice_engine.py)"]
        Screen["LiveScreenStream<br/>(tchiko/screen_stream.py)"]
        Ring["DiffGatedRingBuffer<br/>(tchiko/vision_ring.py)"]
        DeskAgent["DesktopVisionAgent<br/>(tchiko/desktop_agent.py)"]
        MCP["MCPDesktopClient / FastMCP<br/>(tchiko/desktop_mcp.py)"]
        Monitor["Live Mode Monitor<br/>(tchiko/live_monitor.py)"]
    end

    subgraph Remote["Encrypted Remote Control"]
        RCService["RemoteControlService<br/>(tchiko/remote/service.py)"]
        RCServer["RemoteHttpWsServer<br/>(tchiko/remote/server.py)<br/>HTTPS + RFC 6455 WS"]
        Crypto["crypto.py<br/>ECDH P-256 + HKDF + AES-256-GCM"]
        Sigil["sigil.py / qr.py<br/>24B RS GF(256) Optical Sigil"]
        Tunnel["CloudflareTunnelManager<br/>(tchiko/remote/tunnel.py)"]
    end

    subgraph Store["Local Persistence"]
        SettingsJSON["config/settings.json<br/>+ antigravity.yaml"]
        ChatDB["config/chat_sessions.db"]
        EnvDB["config/environment.sqlite<br/>+ environment.key (0600)"]
        AgentMem["config/agent_memory.json"]
        Audit["config/audit_log.jsonl (0600)<br/>+ action_ledger.json + snapshots/"]
        BrainFiles["config/brain_knowledge.json<br/>+ brain_history.jsonl"]
        LiveDB["config/live_telemetry.sqlite<br/>+ live_semantic.sqlite"]
        ExpDir["experiences/*/ + skills/*.md"]
        PairFile["config/rc_pair.json (0600)<br/>+ ~/.config/tchiko/rc-*.pem"]
    end

    subgraph Backends["External & Local AI / Agent Backends"]
        Agy["Google Antigravity SDK<br/>or agy CLI stream-json"]
        Gemini["Gemini REST / Interactions<br/>(chat + gemini_speech.py)"]
        VLLM["vLLM / SGLang Servers<br/>STT :8002 | TTS :8003<br/>VLM :8004 | Verify :8005"]
        Ollama["Ollama (:11434 / :11435)<br/>+ Legacy Audio"]
        NOCA["NVIDIA NOCA CLI<br/>(tchiko/noca_live.py)"]
    end

    subgraph Host["Linux Host OS"]
        Display["X11 / XWayland / Wayland<br/>(mss, grim, xdotool, ydotool, wtype, uinput)"]
        Audio["PipeWire / ALSA<br/>(pw-record, arecord, pw-play)"]
        Systemd["systemd / journalctl / /proc<br/>bwrap / firejail"]
    end

    Ghost --> Main
    Chat --> Main
    Chat --> Engine
    Chat --> Monitor
    Settings --> Cfg
    EnvWin --> EnvStore
    PairWin --> RCService
    RCPWA <-->|"WSS E2EE + HTTPS"| RCServer
    RCPWA <-.->|"Optional public edge"| Tunnel

    Main --> Engine
    Main --> LiveCtrl
    Main --> RCService
    Main --> Watchdog
    Main --> Cursor

    RCService --> RCServer
    RCService --> Crypto
    RCService --> Sigil
    RCService --> Tunnel
    RCService --> Engine
    RCService --> LiveCtrl

    Engine --> Conv
    Engine --> Loop
    Engine --> Brain
    Engine --> Exp
    Engine --> Skills
    Engine --> Tools
    Engine --> DeskAgent
    Engine --> Agy
    Engine --> Gemini
    Engine --> VLLM
    Engine --> Ollama

    LiveCtrl --> LiveUp
    LiveCtrl --> Voice
    LiveCtrl --> DeskAgent
    LiveCtrl --> Monitor
    LiveUp --> Ring
    LiveUp --> LiveDB
    Voice --> VLLM
    Voice --> Gemini
    Voice --> Ollama
    Voice --> Audio
    DeskAgent --> Screen
    DeskAgent --> MCP
    DeskAgent --> VLLM
    DeskAgent --> Display
    Screen --> Display
    RCService -.->|"Unmatched optional"| NOCA

    Cfg --> SettingsJSON
    EnvStore --> EnvDB
    Engine --> ChatDB
    Engine --> AgentMem
    Tools --> Audit
    Tools --> Systemd
    Watchdog --> Tools
    Brain --> BrainFiles
    Exp --> ExpDir
    Skills --> ExpDir
    RCService --> PairFile
```

## 2. Internal Python Module Dependency Graph

Derived from AST analysis of imports across `config.py`, `main.py`, and all 57 files in `tchiko/`. Arrows point from importer to imported module.

```mermaid
flowchart LR
    subgraph Entry["Entry & GTK UI"]
        main["main.py"]
        ghost["ghost_widget.py"]
        win["assistant_window.py"]
        setwin["settings_window.py"]
        envwin["env_window.py"]
        pairwin["remote/pair_window.py"]
        bview["brain_view.py"]
        eview["experiences_view.py"]
        theme["ui_theme.py"]
        sgr["svg_ghost_renderer.py"]
        vcur["virtual_cursor.py"]
        mood["mood_names.py"]
    end

    subgraph Agent["Agent, Brain & Learning"]
        eng["agent_engine.py"]
        aloop["agent_loop.py"]
        conv["conversation.py"]
        brain["brain.py"]
        exp["experiences.py"]
        skills["skills_loader.py"]
        csess["chat_sessions.py"]
        wdog["watchdog.py"]
    end

    subgraph LiveMod["Live Mode, Audio & Self-Improvement"]
        lmode["live_mode.py"]
        lup["live_upgrade.py"]
        lcfg["live_config.py"]
        lmon["live_monitor.py"]
        lmod["live_models.py"]
        ltel["live_telemetry.py"]
        lref["live_reflection.py"]
        lrt["live_router.py"]
        lver["live_verify.py"]
        lgrd["live_guardrails.py"]
        ltim["live_action_timer.py"]
        estart["early_start.py"]
        voice["voice_engine.py"]
        vad["silero_vad.py"]
        sstt["streaming_stt.py"]
        ttsr["tts_runtime.py"]
        gspeech["gemini_speech.py"]
        sem["semantic_memory.py"]
        noca["noca_live.py"]
        mcache["model_probe_cache.py"]
    end

    subgraph Vision["Desktop Control & Vision"]
        dagent["desktop_agent.py"]
        dmcp["desktop_mcp.py"]
        aschema["action_schema.py"]
        sstream["screen_stream.py"]
        vring["vision_ring.py"]
        vlm["vlm_runtime.py"]
        uigr["ui_grounding.py"]
    end

    subgraph RemoteMod["Remote Control & Crypto"]
        rsvc["remote/service.py"]
        rsrv["remote/server.py"]
        rcry["remote/crypto.py"]
        rsig["remote/sigil.py"]
        rqr["remote/qr.py"]
        rtun["remote/tunnel.py"]
    end

    subgraph CoreMod["Foundation"]
        rootcfg["config.py"]
        cfgmgr["config_manager.py"]
        envst["env_store.py"]
        stools["system_tools.py"]
    end

    main --> eng
    main --> win
    main --> ghost
    main --> setwin
    main --> envwin
    main --> pairwin
    main --> rsvc
    main --> rtun
    main --> lmode
    main --> voice
    main --> wdog
    main --> vcur
    main --> sgr

    win --> eng
    win --> bview
    win --> lmon
    win --> sgr
    bview --> brain
    bview --> eview
    eview --> exp
    ghost --> sgr
    ghost --> voice
    sgr --> mood
    theme --> conv
    pairwin --> rsvc

    eng --> aloop
    eng --> conv
    eng --> brain
    eng --> exp
    eng --> skills
    eng --> csess
    eng --> dagent
    eng --> lmode
    eng --> voice
    eng --> stools
    aloop --> conv
    aloop --> stools
    brain --> exp
    brain --> skills
    exp --> stools
    wdog --> stools

    lmode --> lup
    lmode --> lcfg
    lmode --> lmon
    lmode --> voice
    lmode --> dagent
    lmode --> gspeech
    lup --> estart
    lup --> ltim
    lup --> lgrd
    lup --> lref
    lup --> lrt
    lup --> ltel
    lup --> lver
    lup --> sem
    lup --> vring
    lver --> lgrd
    lver --> vring
    lver --> vlm
    lref --> ltel
    estart --> dagent
    estart --> lgrd
    estart --> voice

    voice --> vad
    voice --> sstt
    voice --> ttsr
    voice --> gspeech
    voice --> dagent
    voice --> lmon
    voice --> lmod
    voice --> mcache
    sstt --> lmod
    sstt --> mcache
    ttsr --> lmod

    dagent --> aschema
    dagent --> dmcp
    dagent --> sstream
    dagent --> uigr
    dagent --> vlm
    dagent --> lgrd
    dagent --> ltel
    dmcp --> dagent
    dmcp --> uigr
    vlm --> aschema
    vlm --> lmod
    vlm --> mcache
    sstream --> lmon

    rsvc --> rsrv
    rsvc --> rcry
    rsvc --> rsig
    rsvc --> rtun
    rsvc --> eng
    rsvc --> lmode
    rsvc --> dagent
    rsvc --> voice
    rsvc --> noca
    rsvc --> ttsr
    rsvc --> mood
    rsvc --> stools
    envst --> rcry

    cfgmgr --> rootcfg
    cfgmgr --> envst
    stools --> cfgmgr
    stools --> dagent
    eng --> cfgmgr
    eng --> envst
    csess --> cfgmgr
    ltel --> cfgmgr
    ltel --> stools
    sem --> cfgmgr
    sem --> stools
    lmon --> dagent
    lmon --> dmcp
    lmon --> vad
    lmon --> sstt
    lmon --> ttsr
    lmon --> vlm
```

## 3. Dual-Mode Boot & CLI Dispatch (`main.py`)

`tchiko/__init__.py` lazy-loads `SvgGhostRenderer`, `THEMES`, and `EMOTION_LIST` so headless modes (`--remote`, Docker image) import without `gi` or `cairo`.

```mermaid
flowchart TD
    Start(["python3 main.py [flags]"]) --> Env["config.set_defaults()<br/>GDK_BACKEND=x11,wayland<br/>DISPLAY=:0<br/>OPENBLAS_NUM_THREADS=1"]
    Env --> Parse["argparse CLI Flags"]

    Parse -->|--validate-config| ValCfg["ConfigManager.validate_config()<br/>Print status & exit"]
    Parse -->|--sigil-out PATH| SigilGen["Render Optical Sigil SVG<br/>(tchiko/remote/sigil.py) & exit"]
    Parse -->|--rc-tunnel-install| TunInst["install_cloudflared()<br/>(tchiko/remote/tunnel.py) & exit"]
    Parse -->|--self-test| SelfTest["run_self_test()<br/>Subsystem E2E checks & exit"]
    Parse -->|--smoke-desktop| Smoke["run_desktop_smoke()<br/>GTK smoke check & exit"]
    Parse -->|--remote| Headless["run_remote_headless()<br/>No GTK / Cairo required"]
    Parse -->|default GUI| GUI["TchikoApplication<br/>GTK3 + X11/XWayland RGBA"]

    Headless --> HeadInit["ConfigManager + EnvStore +<br/>LinuxSystemToolkit + TchikoAgentEngine +<br/>RemoteControlService"]
    HeadInit --> OptionalTun{"--rc-tunnel or<br/>tunnel enabled?"}
    OptionalTun -->|Yes| StartTun["CloudflareTunnelManager.start()"]
    OptionalTun -->|No| PrintLink["Log One-Step Pairing Link<br/>+ serve HTTPS/WSS on :8765"]
    StartTun --> PrintLink

    GUI --> GuiInit["Init GTK3 Theme (ui_theme.py),<br/>FloatingGhostWidget, AssistantWindow,<br/>Settings, Env, PairWindow, Tray,<br/>Keybinder (Super+Shift+T)"]
    GuiInit --> StartBg["Start AdaptiveBrain Scheduler,<br/>SystemWatchdog, RemoteControlService,<br/>optional LiveModeController"]
    StartBg --> OpenFlag{"--open-chat / --open-settings /<br/>--open-remote?"}
    OpenFlag -->|Yes| ShowWin["Present requested window"]
    OpenFlag -->|No| MainLoop["Gtk.main() Event Loop"]
    ShowWin --> MainLoop
```
