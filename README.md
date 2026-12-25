# Tchiko-Assistant-Sysadmin-companion

<div align="center">
  <img src="assets/tchiko-logo.svg" alt="Tchiko Assistant Official Vector Logo" width="210" height="210" />

  # TCHIKO ASSISTANT
  **Autonomous Linux Systems Agent, 5-Tier DevOps Engine & BoopFace Cairo/SVG Desktop Companion**

  [![Release](https://img.shields.io/github/v/release/ZYNIQ-SOLUTIONS/Tchiko-Assistant-Sysadmin-companion)](https://github.com/ZYNIQ-SOLUTIONS/Tchiko-Assistant-Sysadmin-companion/releases)
  [![CI](https://img.shields.io/github/actions/workflow/status/ZYNIQ-SOLUTIONS/Tchiko-Assistant-Sysadmin-companion/ci.yml?branch=main&label=CI)](https://github.com/ZYNIQ-SOLUTIONS/Tchiko-Assistant-Sysadmin-companion/actions/workflows/ci.yml)
  [![Stars](https://img.shields.io/github/stars/ZYNIQ-SOLUTIONS/Tchiko-Assistant-Sysadmin-companion?style=flat)](https://github.com/ZYNIQ-SOLUTIONS/Tchiko-Assistant-Sysadmin-companion/stargazers)
  [![License: MIT](https://img.shields.io/github/license/ZYNIQ-SOLUTIONS/Tchiko-Assistant-Sysadmin-companion)](LICENSE)

  [![Google Antigravity SDK](https://img.shields.io/badge/Google_Antigravity-SDK_%2B_CLI_Stream--JSON-ef4444?style=for-the-badge)](antigravity.yaml)
  [![Runtime](https://img.shields.io/badge/Python-3.10%2B_%7C_Asyncio-38bdf8?style=for-the-badge)](pyproject.toml)
  [![Graphics](https://img.shields.io/badge/GTK3_%2B_PyCairo-BoopFace_SVG_Engine-10b981?style=for-the-badge)](tchiko/svg_ghost_renderer.py)
  [![Platform](https://img.shields.io/badge/Ubuntu_Linux-X11_%26_XWayland-0f172a?style=for-the-badge)](main.py)
  [![Open Source Helpers](https://www.codetriage.com/zyniq-solutions/tchiko-assistant-sysadmin-companion/badges/users.svg)](https://www.codetriage.com/zyniq-solutions/tchiko-assistant-sysadmin-companion)

  **[Architecture (`docs/ARCHITECTURE.md`)](docs/ARCHITECTURE.md)** • **[Live Mode (`docs/LIVE_MODE.md`)](docs/LIVE_MODE.md)** • **[API Reference (`docs/API.md`)](docs/API.md)** • **[Deployment (`docs/DEPLOYMENT.md`)](docs/DEPLOYMENT.md)** • **[Troubleshooting (`docs/TROUBLESHOOTING.md`)](docs/TROUBLESHOOTING.md)** • **[Security Policy (`SECURITY.md`)](SECURITY.md)**
</div>

---

## Quick Start

```bash
git clone https://github.com/ZYNIQ-SOLUTIONS/Tchiko-Assistant-Sysadmin-companion.git
cd Tchiko-Assistant-Sysadmin-companion
python3 main.py --self-test
./run_tchiko.sh
```

Full Ubuntu packages, CLI flags, and the headless container image are in [section 8](#8-installation-self-test--usage).

## Model backends

Desktop chat can use the Google Antigravity SDK / `agy` CLI, Gemini 2.5 Flash REST (`GEMINI_API_KEY` or the Environment window), or a local Ollama server. Live Mode needs an NVIDIA GPU and vLLM for the default speech, TTS, and vision servers. The headless container image supports Gemini REST and Ollama. Details: [Live Mode](#4-live-mode--voice-screen-vision--desktop-control) and [`docs/LIVE_MODE.md`](docs/LIVE_MODE.md).

## Safety-by-Default

Tracked defaults keep supervised review on: `approve_all_system_permissions` is `false` and `tool_execution_policy` is `request-review`. Mutating or privileged commands pause for approval. See [section 10](#10-security--permission-governance-configmanager) and [`SECURITY.md`](SECURITY.md).

## Table of Contents

- [Quick Start](#quick-start)
- [Model backends](#model-backends)
- [Safety-by-Default](#safety-by-default)
1. [Executive Summary](#1-executive-summary)
2. [System Architecture & Execution Pipeline](#2-system-architecture--execution-pipeline)
3. [Tchiko RC — Encrypted Remote Control & Tchiko Sigil](#3-tchiko-rc--encrypted-remote-control--tchiko-sigil)
4. [Live Mode — Voice, Screen Vision & Desktop Control](#4-live-mode--voice-screen-vision--desktop-control)
5. [Repository Structure](#5-repository-structure)
6. [Deep-Dive: Core Engineering Subsystems](#6-deep-dive-core-engineering-subsystems)
7. [Desktop Interaction Matrix](#7-desktop-interaction-matrix)
8. [Installation, Self-Test & Usage](#8-installation-self-test--usage)
9. [Built-In Slash Commands & Natural-Language Sysadmin Playbook](#9-built-in-slash-commands--natural-language-sysadmin-playbook)
10. [Security & Permission Governance (`ConfigManager`)](#10-security--permission-governance-configmanager)
11. [Contributing, Governance & License](#11-contributing-governance--license)

---

## 1. Executive Summary

**Tchiko Assistant** (`Tchiko-Assistant-Sysadmin-companion`) is an open-source, autonomous Linux systems engineering agent and floating desktop companion for **Ubuntu Linux**. Inspired by the mythical six-legged, four-winged **Dijiang (Hundun)** and built on the **Google Antigravity SDK & CLI (`agy`)**, Tchiko combines:

1. **A 5-Tier Autonomous Agent Engine (`tchiko/agent_engine.py`)** capable of multi-step root-cause investigation, log & stack-trace analysis, X.509 certificate auditing, automated binary/source patching with `.bak` rollback safety, OpenSSH key lifecycle management, and real-time NDJSON IPC streaming with `agy`.
2. **A Deterministic & ReAct Linux System Toolkit (`tchiko/system_tools.py`)** providing direct `/proc` telemetry, line-numbered file inspection (`view_file_lines`), minified-bundle-aware regex search (`grep_files`), atomic file patching (`patch_file_content`), and a 6-step **Autonomous Application Crash Doctor (`diagnose_and_heal_app`)**.
3. **A Parametric Cairo Vector & Spring-Jelly Physics Renderer (`tchiko/svg_ghost_renderer.py`)** that renders Tchiko procedurally using closed cubic Bézier splines with squash-and-stretch dynamics (`squish_x`, `squish_y`). The GTK overlay ticks about every 36 ms and draws fewer frames when idle. The same renderer exports standalone SVG assets.
4. **Tchiko RC (`rc/`, `tchiko/remote/`)**: A pure HTML5/CSS/vanilla JS remote control web app that brings full Tchiko Desktop parity (including mobile voice dictation & spoken replies) to any browser or phone over an end-to-end encrypted channel (`ECDH P-256 + HKDF + HMAC + AES-256-GCM` with 6-digit visual Safety Code), paired in one step via the circular **Tchiko Sigil** pattern or one-step link, with custom/Let's Encrypt TLS support (`--rc-tls-cert`, `--rc-tls-key`).
5. **Live Mode (`tchiko/live_mode.py`, `tchiko/voice_engine.py`)**: Hands-free voice, live screen capture, and desktop control on one toggle. Default servers are vLLM speech-to-text on port 8002, CosyVoice3 TTS on 8003, `LFM2.5-VL-3B` grounding on 8004, and SmolVLM2 verification on 8005. The Chat window shows a Live Mode monitor for those services. Ollama `lfm3-audio:2b` is a legacy option. See [section 4](#4-live-mode--voice-screen-vision--desktop-control) and [`docs/LIVE_MODE.md`](docs/LIVE_MODE.md).
6. **Hardened Security & Expanded Sysadmin Toolkit**: Regex denylist & catastrophic command guards, secret redaction across tool outputs & `.env`/`~/.ssh/config`, append-only audit log (`/audit-log`), optional `bwrap`/`firejail` sandboxing with `PR_SET_NO_NEW_PRIVS`, Kubernetes diagnostics (`/k8s`), log/journald management (`/logs`), unified `PackageManager` (`/pkg`), real-time `journalctl -f` watchdog with 1-click Auto-Diagnose & Fix, and `--validate-config`.

---

## 2. System Architecture & Execution Pipeline

```mermaid
flowchart TD
    subgraph UI["GTK3 Desktop Layer (X11 / XWayland Composited RGBA)"]
        GW["FloatingGhostWidget\n(tchiko/ghost_widget.py)\n• 28 FPS Cairo + GdkPixbuf Overlay\n• Middle-Click Quick Input Pill\n• Live Pango Speech Bubble"]
        AW["TchikoAssistantWindow\n(tchiko/assistant_window.py)\n• Card-Based Streaming Chat\n• Live CPU/RAM/Disk Studio\n• Real-Time Tool & Thought Feed"]
        SW["TchikoSettingsWindow\n(tchiko/settings_window.py)\n• RBAC & Capability Switches\n• Coat Palette & Physics Tuning"]
    end

    subgraph CORE["Autonomous Agent Core (tchiko/agent_engine.py)"]
        AE["TchikoAgentEngine\nAsync Worker Thread + GLib.idle_add Bridge"]
        MEM[("Persistent Context Store\nconfig/agent_memory.json\n• Active cwd & history[24]\n• Last command & artifact\n• agy_conversation_id")]
    end

    subgraph TIERS["5-Tier Dispatch & Reasoning Pipeline"]
        T1["Tier 1: Built-in Slash Router\n(/doctor, /sysinfo, /procs, /memory, /run)"]
        T2["Tier 2: Contextual Memory Resolver\n('copy it', 'retry', 'cd ...', 'remember ...')"]
        T3["Tier 3: Deterministic Sysadmin Planner\n• 6-Step IDE/App Crash Doctor\n• OpenSSH ed25519/RSA + ~/.ssh/config\n• Port/PID Reaper & Repo Scaffolder"]
        T4["Tier 4A/4B: Google Antigravity Runtime\n• Python SDK (google.antigravity.Agent)\n• agy CLI NDJSON Bridge (--output-format stream-json)"]
        T5["Tier 5: 8-Step Multi-Tool ReAct Loop\n• Gemini 2.5 Flash REST / Local Ollama\n• <view_file> <grep> <patch_file> <write_file> <bash>\n• <think> Block Sanitizer"]
    end

    subgraph TOOLS["Ubuntu Host Execution Layer (tchiko/system_tools.py)"]
        TK["LinuxSystemToolkit"]
        CM["ConfigManager\n(config/settings.json ↔ antigravity.yaml)"]
    end

    GW <-->|"Prompt / Live Speech Bubble"| AW
    AW -->|"process_prompt_async()"| AE
    SW -->|"Pub/Sub Observer"| CM
    AE <--> MEM
    AE --> T1 --> T2 --> T3 --> T4 --> T5
    T1 & T2 & T3 & T4 & T5 --> TK
    CM -.->|"Policy Enforcement"| TK
```

### Multi-Step Autonomous Investigation Sequence

When asked to diagnose and fix a failing Linux application (for example: *"can you check why antigravity code ide is not working and crashing fix it"*), Tchiko executes a structured 6-stage engineering workflow:

```mermaid
sequenceDiagram
    autonumber
    actor Eng as Engineer
    participant UI as FloatingGhostWidget / Chat UI
    participant Engine as TchikoAgentEngine
    participant Toolkit as LinuxSystemToolkit
    participant Host as Ubuntu Filesystem & Logs

    Eng->>UI: "check why antigravity code ide is crashing and fix it"
    UI->>Engine: process_prompt_async(prompt)
    Engine->>UI: on_state_change("executing")

    Engine->>Toolkit: Step 1 — find_binaries(["antigravity", "agy", "code"])
    Toolkit->>Host: Resolve PATH, ~/.local/bin symlinks & .desktop entries
    Engine->>UI: on_thought("Step 1/6: Locating binaries & symlinks...")

    Engine->>Toolkit: Step 2 — inspect_config_locks(~/.config/Antigravity)
    Toolkit->>Host: Audit SingletonLock symlinks & Crashpad/*.dmp reports

    Engine->>Toolkit: Step 3 — scan_crash_logs(logs/<latest>/**/*.log)
    Toolkit->>Host: Extract ConnectError / TLS handshake / segfault traces

    Engine->>Toolkit: Step 4 — audit_certificates(resources/app/**/*.pem)
    Toolkit->>Host: Run openssl x509 -noout -subject -dates -checkend 0

    Engine->>Toolkit: Step 5 — patch_file_content(main.js, extension.js)
    Toolkit->>Host: Create .bak backups & patch localhost HTTP/2 nodeOptions

    Engine->>Toolkit: Step 6 — verify_fix()
    Toolkit-->>Engine: Structured Root-Cause, Evidence & Auto-Repair Report
    Engine->>UI: Stream Markdown report + transition to "happy" state
```

---

## 3. Tchiko RC — Encrypted Remote Control & Tchiko Sigil

**Tchiko RC** (`rc/`, `tchiko/remote/`) is a pure HTML5, CSS, and vanilla ES-module **Tele-Command Link** web application styled as a **Tactile Cyber-Physical Instrumentation Console**, allowing you to control Tchiko Desktop remotely from any smartphone, tablet, or browser on your local network with **full desktop parity**.

```text
┌─────────────────────────────────┐           WebSocket / TLS           ┌─────────────────────────────────┐
│         Tchiko Desktop          │  ◄────────────────────────────────► │            Tchiko RC            │
│       (tchiko/remote/)          │     ECDH P-256 + HKDF + HMAC       │         (rc/ pure JS)           │
│  • HTTPS/WSS asyncio server     │         AES-256-GCM Frames          │  • Zero-framework web app       │
│  • Single-use Tchiko Sigil (120s│      Monotonic 64-bit Counters      │  • Tchiko Sigil camera scanner  │
│  • Single active client rule    │       6-Digit Visual Safety Code    │  • WebCrypto SubtleChannel      │
└─────────────────────────────────┘                                     └─────────────────────────────────┘
```

### Key Engineering Features
1. **One-Step Optical Tchiko Sigil Pairing**: A 192-bit circular 3-ring data pattern (`72 / 64 / 56` cells) drawn around the Tchiko specimen (`SYS.01` CRT frame) encoding a 16-byte payload + CRC-16 + 6-byte `GF(256)` Reed-Solomon parity that repairs up to 3 corrupted bytes. Pair by scanning with your camera, dropping/pasting a screenshot, or opening the `#pair=<token>` one-step link.
2. **Zero-Trust End-to-End Encryption** ([Security Policy](SECURITY.md#tchiko-rc-transport--pairing-security-tchikoremote-rc)):
   - Ephemeral **ECDH P-256** key exchange on every connection (with explicit curve-point validation).
   - **HKDF-SHA256** session key derivation with mutual HMAC-SHA256 transcript binding.
   - **AES-256-GCM** authenticated framing with strict monotonic 64-bit per-direction counters (replays, drops, and reordering instantly terminate the session).
   - **6-Digit Visual Safety Code** displayed simultaneously on both the desktop window and remote client to verify against MITM attacks.
3. **Single Active Client Enforcement**: Strictly **one** client can be connected at a time. Authenticating a new client immediately disconnects the previous one with close code `4009`, and paired resume credentials are stored in `config/rc_pair.json` (`0600`). Unpairing on desktop or remote invalidates saved credentials permanently.
4. **Full Feature Parity**: Real-time streaming Chat with inline **Privileged Command Authorization** (`Authorize` / `Authorize All` / `Deny`), live `/proc` CPU/RAM/Disk telemetry with SVG ring gauges, Activity timeline, RBAC permissions sync, and an animated SVG BoopFace companion matching all desktop coat themes and moods.
5. **Desktop & Headless Server Modes**: Launch the pairing window with `make remote` (`./run_tchiko.sh --open-remote`) or run on headless Linux servers via `make remote-headless` (`python3 main.py --remote --rc-port 8765`).
6. **Home screen app**: On a phone, open Tchiko RC over HTTPS and add it to the home screen. Android Chrome can use the install card or **Install app**. On iPhone and iPad, use Share → **Add to Home Screen**. The shortcut uses the Tchiko icon and opens without browser chrome.

---

## 4. Live Mode — Voice, Screen Vision & Desktop Control

**Live Mode** is one toggle for hands-free voice, live screen capture, and desktop control. Turn it on from **Settings → Live Mode**, the chat microphone button, the companion hover dock, the right-click menu, or the system tray.

### Chat window monitor

The Chat page includes a **Live Mode** panel under the conversation (`tchiko/live_monitor.py`). It probes the requirements Live Mode actually uses and marks each row **Up**, **Down**, **Idle**, or **Fallback**:

| Row | What the probe checks |
| :--- | :--- |
| Microphone | `pw-record` or `arecord`, and whether live listening is running |
| Playback | `pw-cat`, `pw-play`, `aplay`, or `spd-say` |
| VAD | Silero ONNX, or the energy fallback |
| Speech-to-text | vLLM / Speaches / sherpa-onnx, or legacy Ollama |
| Voice TTS | CosyVoice3 or another configured TTS server, or legacy Ollama |
| Clone sample | `config/voice_sample.wav` or `TCHIKO_VOICE_SAMPLE` |
| Screen stream | PipeWire ScreenCast, or a fallback capture backend |
| Vision ring | Diff-gated `mss` capture ring |
| Vision model | Grounding VLM on the configured URL |
| Verifier | SmolVLM2 / moondream verifier |
| Desktop input | `/dev/uinput`, `xdotool`, `ydotool`, `wtype`, pyautogui, or MCP |

The log under those rows is the real Live Mode step stream: voice state, partial and final transcripts, screen stream, desktop narration, and Live Mode logger messages.

### Run the local stack

Live Mode servers need an NVIDIA GPU and vLLM. `./run_tchiko.sh` starts the four default servers only when the matching Hugging Face weights are already cached; it does not download models. `./scripts/serve_live_stack.sh` calls `vllm serve` directly, so an uncached model can be downloaded. Each serve command stays in the foreground, so start them in separate terminals:

```bash
./scripts/serve_live_stack.sh stt      # granite-speech on :8002
./scripts/serve_live_stack.sh tts      # CosyVoice3 on :8003
./scripts/serve_live_stack.sh vlm      # LFM2.5-VL-3B on :8004
./scripts/serve_live_stack.sh verify   # SmolVLM2 on :8005
```

Those serve commands bind `LIVE_HOST` (default `127.0.0.1`). Set `LIVE_HOST=0.0.0.0` only when you intend to expose the servers beyond loopback. Missing servers are reported; Tchiko still starts.

Place a clean 10–30 s WAV of a voice you own, or of a speaker who has consented to cloning, at `config/voice_sample.wav`. Optional Silero weights can live at `models/silero_vad.onnx`.

Parakeet can also be served by Speaches (`voice.speaches_url` or `TCHIKO_SPEACHES_URL`) or a local sherpa-onnx directory (`voice.sherpa_model_dir` or `TCHIKO_SHERPA_MODEL_DIR`). An optional MiniCPM-o path is in [`scripts/serve_vllm_minicpm.sh`](scripts/serve_vllm_minicpm.sh). Full stack notes, consent, telemetry, and hardware are in [`docs/LIVE_MODE.md`](docs/LIVE_MODE.md).

---

## 5. Repository Structure

```text
Tchiko-Assistant-Sysadmin-companion/
├── main.py                        # CLI entry: desktop UI, --self-test, --remote, tunnel flags
├── run_tchiko.sh                  # Launcher: .venv, requirements.txt, cached Live Mode servers
├── pyproject.toml                 # Package metadata and optional extras
├── Makefile                       # run, test, remote, docker, lint, self-test
├── requirements.txt               # Desktop / Live Mode Python packages installed by the launcher
├── antigravity.yaml               # Antigravity agent policy synced by ConfigManager
├── config/settings.json           # Runtime settings and RBAC defaults
├── config/environment.sqlite      # Encrypted tokens, URLs, and API keys (created at runtime)
├── tchiko/                        # Application package, including Live Mode and Tchiko RC
│   ├── agent_engine.py
│   ├── live_mode.py
│   ├── live_monitor.py
│   ├── voice_engine.py
│   └── remote/
├── rc/                            # Tchiko RC web app
├── experiences/                   # Three tracked starters; newly learned tools are gitignored
├── skills/                        # Markdown sysadmin runbooks
├── scripts/                       # serve_live_stack.sh, serve_vllm_minicpm.sh, e2e_verify.sh
├── docs/                          # ARCHITECTURE, LIVE_MODE, API, DEPLOYMENT, TROUBLESHOOTING
├── tests/                         # Unit, Live Mode, RC, and landing checks
├── docker/, Dockerfile, compose.yaml
├── assets/, landing/              # Desktop SVGs and the static marketing site
└── tchiko-landing/                # Agent SDK project that maintains landing/
```

`config/agent_memory.json`, `config/rc_pair.json`, telemetry databases, and `config/voice_sample.wav` are local runtime files and are gitignored.

---

## 6. Deep-Dive: Core Engineering Subsystems

### 6.1. Antigravity CLI (`agy`) Real-Time NDJSON Stream Bridge
When `~/.local/bin/agy` (or `agy` in `PATH`) is available, [`TchikoAgentEngine._run_agy_cli_stream_json()`](tchiko/agent_engine.py) spawns a non-blocking subprocess:

```bash
agy -p "<prompt>" --output-format stream-json --add-dir "<cwd>" --dangerously-skip-permissions --conversation "<id>"
```

It consumes the newline-delimited JSON (`NDJSON`) stream over `asyncio.subprocess.PIPE`:
- **`{"event": "init"}`**: Captures and persists `conversation_id` into `config/agent_memory.json` (`agy_conversation_id`) so subsequent prompts maintain full multi-turn context across the 48+ native Antigravity tools.
- **`{"event": "step_update", "step_update": {"step_type": "tool"}}`**: Transitions Tchiko's desktop avatar into the `"executing"` state (`Ten-Rings Overdrive`) and streams the active tool name and JSON arguments into both the **Activity log** and **Tchiko's floating desktop speech bubble**.
- **`{"event": "step_update", "step_update": {"step_type": "agent_response"}}`**: Streams `text_delta` chunks directly into the GTK chat card and desktop bubble with sub-10ms latency.

### 6.2. 8-Step Multi-Tool ReAct Loop & `<think>` Sanitizer (Offline / REST Mode)
When running against **Local Ollama** (`gemma4:e4b`, `qwen2.5-coder:1.5b`, `llama3.2:latest`, `lfm2.5:8b`) or the **Gemini 2.5 Flash REST API**, [`TchikoAgentEngine._try_external_llm_with_tools()`](tchiko/agent_engine.py) executes up to **8 autonomous reasoning-and-action turns**:

1. **Reasoning Isolation (`_strip_think_blocks`)**: Extracts `<think>...</think>` blocks (including truncated unclosed blocks) *before* tool parsing. Reasoning summaries are routed to `on_thought()`, preventing internal chain-of-thought examples (such as `<bash>COMMAND</bash>`) from ever leaking into command execution or chat output.
2. **Structured XML Tool Protocol (`_extract_tool_actions`)**:
   - `<view_file path="/path/to/file" start="1" end="120" />` → [`LinuxSystemToolkit.view_file_lines()`](tchiko/system_tools.py)
   - `<grep pattern="ConnectError" path="~/.config/Antigravity/logs" />` → [`LinuxSystemToolkit.grep_files()`](tchiko/system_tools.py) (includes an automatic byte-window fallback for single-line minified JS bundles like `main.js`)
   - `<patch_file path="/path/to/file"><search>...</search><replace>...</replace></patch_file>` → [`LinuxSystemToolkit.patch_file_content()`](tchiko/system_tools.py) (creates an automatic `.bak` backup prior to atomic replacement)
   - `<write_file path="/path/to/file">...</write_file>` → [`LinuxSystemToolkit.write_file_content()`](tchiko/system_tools.py)
   - `<bash>...</bash>` → [`LinuxSystemToolkit.run_shell_command()`](tchiko/system_tools.py)
3. **Closed-Loop Observation Feedback**: After each tool execution, `stdout`/`stderr`, exit codes, and file diffs are fed back into the rolling prompt until the root cause is resolved.

### 6.3. Parametric Cairo Vector & Spring-Jelly Physics Engine
Unlike sprite-based desktop pets that rely on static PNG frames, [`SvgGhostRenderer`](tchiko/svg_ghost_renderer.py) is a vector engine:
- **Damped Harmonic Oscillator Squash & Stretch**:
  $$\ddot{s}_x = -k (s_x - \hat{s}_x) - c \dot{s}_x, \qquad s_y \approx \frac{1}{s_x}$$
  where $k = 18.0$ is the spring stiffness and $c = 0.72$ is the damping factor, preserving cross-sectional area during boops, drags, and hover petting.
- **32-Puff Closed Cubic Bézier Silhouette**: Computes 32 radial anchor points modulated by polar harmonic waves ($\cos(6\theta)$, $\sin(3\theta)$) to form a seamless body with zero sharp vertices.
- **Dual-Surface Pipeline**: The same `_draw_scene(ctx, width, height, theme_name, opacity)` method renders to `cairo.ImageSurface` for the GTK overlay and to `cairo.SVGSurface` for `.svg` export. The overlay timer is 36 ms; idle drawing is slower than that tick.

---

## 7. Desktop Interaction Matrix

| Input / Gesture | Target Surface | System Behavior |
| :--- | :--- | :--- |
| **Middle-Click (Scroll-Wheel Click)** | Floating Tchiko Avatar | Toggles the inline **Quick Input Pill (`Ask Tchiko... ↵`)** directly underneath Tchiko and grabs keyboard focus. |
| **`Enter` (`↵`) in Quick Input** | Quick Input Pill | Dispatches the prompt to `TchikoAgentEngine`, hides the input pill, and streams live tool progress & markdown replies into the **Talking Speech Bubble** above Tchiko. |
| **Single Left-Click** | Floating Tchiko Avatar | Toggles the full **Tchiko Chat & System Studio** window (`💬 Chat`, `⚡ System Studio`, `🧠 Activity`), plus triggers a squishy boop impulse (`squish_x = 1.24, squish_y = 0.78`). |
| **Left-Click + Drag** | Floating Tchiko Avatar | Repositions Tchiko across the X11/XWayland root window with velocity-coupled leg-dangle physics and persists `(position_x, position_y)` to `config/settings.json`. |
| **Cursor Hover / Rubbing** | Floating Tchiko Avatar | Accumulates `_pet_rub_energy`; transitions Tchiko into the `love` state with musical chirp particles (`♪`) once rub threshold is reached. |
| **Scroll Wheel Up / Down** | Floating Tchiko Avatar | Cycles deterministically through all procedural emotion states. |
| **Double Left-Click / Right-Click** | Floating Tchiko Avatar | Opens **Tchiko Settings & System Permissions** (`⚙️`), **Remote Control (Tchiko RC)…**, **Diagnose Clipboard**, or the quick sysadmin context menu. |
| **Drag & Drop (File / Dir / Text)** | Floating Tchiko Avatar | Dropping a `.log`/`.dmp` analyzes crash traces; dropping a script audits it; dropping a directory switches `cwd`. |

---

## 8. Installation, Self-Test & Usage

### 8.1. System Requirements (Ubuntu 22.04 / 24.04 / 25.10)
Tchiko uses Ubuntu's native `python3-gi` and Cairo bindings. The launcher also installs the Python packages in [`requirements.txt`](requirements.txt).

```bash
sudo apt update && sudo apt install -y \
    python3 python3-venv python3-gi python3-gi-cairo gir1.2-gtk-3.0 \
    gir1.2-atspi-2.0 gir1.2-gstreamer-1.0 gstreamer1.0-pipewire \
    pipewire-bin alsa-utils speech-dispatcher \
    xclip wl-clipboard
```

Optional desktop-input packages: `xdotool` and `scrot` on X11; `ydotool`, `wtype`, and `grim` on Wayland.

### 8.2. Clone, Verify & Launch

```bash
git clone https://github.com/ZYNIQ-SOLUTIONS/Tchiko-Assistant-Sysadmin-companion.git
cd Tchiko-Assistant-Sysadmin-companion

python3 main.py --self-test
python3 -m unittest discover -s tests -v

./run_tchiko.sh
```

On first run, `./run_tchiko.sh` creates `.venv` with `--system-site-packages`, installs `requirements.txt`, checks the desktop environment, and starts already-cached Live Mode servers when vLLM and an NVIDIA GPU are available. Use `./run_tchiko.sh --check` to set up the environment without launching the UI.

### 8.3. Command-Line Interface Flags

```bash
python3 main.py --help
#   --self-test              Self-test and SVG export, no GUI
#   --smoke-desktop          Boot the GTK UI briefly and exit (CI / Xvfb)
#   --open-chat              Open the Chat window on startup
#   --open-settings          Open Settings on startup
#   --open-remote            Open the Tchiko RC pairing window on startup
#   --remote                 Headless Tchiko RC server
#   --rc-port PORT           Tchiko RC listen port (default: 8765)
#   --rc-no-tls              Plain HTTP/WS in --remote mode (localhost or TLS proxy only)
#   --rc-public-url URL      Pairing-link base URL (env: TCHIKO_RC_PUBLIC_URL)
#   --rc-tls-cert PATH       Custom TLS certificate (env: TCHIKO_RC_TLS_CERT)
#   --rc-tls-key PATH        Custom TLS key (env: TCHIKO_RC_TLS_KEY)
#   --rc-tunnel              Expose Tchiko RC through Cloudflare Tunnel
#   --rc-tunnel-token TOKEN  Named Cloudflare tunnel token
#   --rc-tunnel-install      Install cloudflared into ~/.local/bin and exit
#   --sigil-out PATH         Write the Tchiko Sigil SVG in --remote mode
#   --validate-config        Validate config/settings.json and exit
```

`./run_tchiko.sh --mcp` starts the Direct Host Desktop MCP server.

### 8.4. Container Image (Headless Tchiko RC)

Every release publishes a multi-arch (`linux/amd64`, `linux/arm64`) image of the **headless Tchiko RC server** to GHCR, with an SBOM and build-provenance attestation. The image runs `main.py --remote` with no GTK, as non-root user `tchiko` (UID `10001`) under `tini`. You pair a phone or laptop browser with it over the end-to-end encrypted Tchiko RC channel.

```bash
# LLM backend: pass GEMINI_API_KEY, or use an Ollama on the Docker host with
#   -e OLLAMA_HOST=http://host.docker.internal:11434 --add-host=host.docker.internal:host-gateway
# (the host's Ollama must then listen beyond 127.0.0.1, e.g. OLLAMA_HOST=0.0.0.0 in its systemd unit)
docker run -d --name tchiko -p 8765:8765 \
  -e TCHIKO_RC_PUBLIC_URL=https://<docker-host-ip>:8765 \
  -e GEMINI_API_KEY="$GEMINI_API_KEY" \
  -v tchiko-config:/app/config \
  -v tchiko-experiences:/app/experiences \
  -v tchiko-tls:/home/tchiko/.config/tchiko \
  ghcr.io/zyniq-solutions/tchiko-assistant:2.1.1

docker logs -f tchiko   # copy the "One-Step Link" into your browser
```

Or use the bundled [`compose.yaml`](compose.yaml): `docker compose up -d && docker compose logs -f tchiko`. To build locally, run `make docker-build && make docker-run`. `docker-run` passes `TCHIKO_RC_PUBLIC_URL`, `GEMINI_API_KEY` and `OLLAMA_HOST` through from your shell, so export them first.

The optional database and memory services are defined in [`db.docker-compose.yaml`](db.docker-compose.yaml). Set `POSTGRES_PASSWORD`, `MEM0_JWT_SECRET` and `OPENAI_API_KEY` in your environment or `.env`, then run `docker compose -f db.docker-compose.yaml up -d`. MongoDB, ChromaDB, PostgreSQL and Mem0 are connected to the `tchiko-network` bridge; their host ports are bound to localhost (`27017`, `8000`, `5432` and `8888`, respectively). Mem0 uses PostgreSQL/pgvector as its backend; MongoDB and ChromaDB are available as separate services.

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `TCHIKO_RC_PUBLIC_URL` | auto-detected | Base URL printed in pairing links. Inside a container the detected address is the bridge IP, so set this to the host address your device uses. |
| `TCHIKO_RC_SANS` | public URL host | Comma-separated TLS certificate names (IPs / DNS). When set, container IPs are left out, so the certificate stays stable across container re-creation. |
| `TCHIKO_RC_PORT` | `8765` | Listen port inside the container. |
| `TCHIKO_RC_TLS` | `1` | `0` serves plain HTTP/WS. Use it only behind a TLS-terminating reverse proxy that forwards the original `Host` header plus `Upgrade`/`Connection`. |
| `TCHIKO_PERMISSIONS` | `supervised` | Applied only when the config volume has no readable `settings.json` (first start, or an unreadable file, which is backed up first). `supervised` means agent shell commands that are not read-only diagnostics need approval in Tchiko RC. `autonomous` lets them run without review. |
| `GEMINI_API_KEY` | none | Gemini REST LLM backend. The desktop Environment window can store this key encrypted. |
| `OLLAMA_HOST` | `127.0.0.1:11434/11435` | Ollama server, e.g. `http://host.docker.internal:11434`. |

| Volume | Contents |
| :--- | :--- |
| `/app/config` | `settings.json`, agent memory, undo ledger & snapshots, paired-device record (`rc_pair.json`) |
| `/app/experiences` | Learned Python experiences. Starters are seeded into a new, empty volume only. |
| `/home/tchiko/.config/tchiko` | Self-signed TLS certificate & key |

Things to know:

- **Pairing:** the one-step link is single-use and valid for 120 s. While no device is paired, the server prints a fresh link whenever the previous one expires or the device is unpaired. After pairing, the device reconnects with the credential stored in `/app/config/rc_pair.json`. To pair a different device, tap **Unpair** in the Tchiko RC web app. You can also delete that file, but that only takes effect after `docker restart tchiko`. Pairing links appear in container logs, so treat those logs as sensitive.
- **TLS:** the certificate is self-signed. With `TCHIKO_RC_PUBLIC_URL` set, it is issued for that host (plus `localhost`), and it persists in the TLS volume until it is renewed after 300 days. Browsers still warn because it is self-signed: accept it once per device, or put a reverse proxy with a real certificate in front and set `TCHIKO_RC_TLS=0`. That proxy must forward the original `Host` header plus `Upgrade`/`Connection`.
- **Supervised mode** gates agent tool commands through the shell risk classifier. Built-in shortcuts such as the app-update helper can still run their own commands. `terminal_sandbox` is a recorded preference, not an isolation layer, so the container boundary and the non-root user are the real sandbox.
- **Scope:** agent commands run **inside the container**. `/doctor`, `/net`, `/disk` and similar tools describe the container, not the Docker host. `systemctl`, `journalctl`, GPU and desktop tools are not available. Host inspection needs extra privileges (`--pid=host`, `--network=host`, host mounts), and each of those widens what a paired device can reach.
- The `agy` CLI and the Antigravity SDK are not bundled. The supported LLM backends are Gemini REST and Ollama.

---

## 9. Built-In Slash Commands & Natural-Language Sysadmin Playbook

| Command / Natural Prompt | Execution Tier | Action Performed |
| :--- | :--- | :--- |
| `/doctor` or *"diagnose my system"* | Tier 1 / Tier 3 | Runs a 5-point Ubuntu health audit (`/proc` CPU/RAM/Disk thresholds, top CPU processes, failed `systemd` units, listening TCP/UDP sockets). |
| *"check why antigravity code ide is crashing and fix it"* | Tier 3 (`diagnose_and_heal_app`) | Runs the 6-step IDE Crash Doctor: resolves binaries/symlinks, inspects `SingletonLock` & `Crashpad`, scans `main.log`/`exthost.log`, audits X.509 `.pem` expiry via `openssl`, and patches `main.js`/`extension.js` with `.bak` backups. |
| *"create an ssh key for my hetzner server in OpenSSH format"* | Tier 3 (SSH Lifecycle) | Generates `~/.ssh/id_ed25519_hetzner` (`-a 100`), sets `0600`/`0644` permissions, backs up any prior key, and auto-copies the `.pub` key to the X11/Wayland clipboard. |
| *"add hetzner server 95.216.10.20 to ssh config user ubuntu"* | Tier 3 (SSH Config) | Appends a `Host hetzner` stanza with `IdentityFile` and `ServerAliveInterval 60` to `~/.ssh/config` (`0600`). |
| *"what is using port 8000"* / *"kill port 3000"* | Tier 3 (Port Doctor) | Inspects listening sockets via `ss -tulnp` / `lsof -i` or reaps processes bound to the target port. |
| *"remember my staging ip is 10.10.0.42"* / `/memory` | Tier 2 (Context Store) | Persists key-value facts into `config/agent_memory.json` and injects them into all subsequent LLM/Antigravity prompts. |
| *"copy it"* / *"retry"* / *"where did you save it?"* | Tier 2 (Follow-Up Resolver) | Copies `last_artifact_content` to clipboard, re-executes `last_command`, or displays `last_artifact_path`. |
| `/sysinfo`, `/procs`, `/files [path]`, `/permissions` | Tier 1 (Slash Router) | Direct zero-latency inspection of `/proc` telemetry, top processes, directory listings, and RBAC state. |
| `/containers [name]`, `/systemd [unit]`, `/net` | Tier 1 (Toolkit) | Inspect Docker/Podman containers & crash logs, failed systemd units & journald logs, listening sockets & UFW/nftables. |
| `/disk`, `/gpu`, `/tls <host>`, `/git [path]` | Tier 1 (Toolkit) | Audit disk/inode usage, NVIDIA/AMD GPU & Ollama/vLLM health, DNS + TLS cert expiry, and Git repo status. |
| `/skills [name]` | Tier 1 (Skills) | List loaded `skills/*.md` runbooks or inspect a specific runbook (auto-matched into ReAct prompts). |
| `/undo`, `/rollback [tx_id\|list]` | Tier 1 (Ledger) | Roll back file patches/writes using pre-edit snapshots stored in `action_ledger.json`. |
| `$ <cmd>` or `/run <cmd>` | Tier 1 (Direct Shell) | Executes `<cmd>` in the agent's persistent working directory (`cwd`) governed by `ConfigManager` policy. |

---

## 10. Security & Permission Governance (`ConfigManager`)

All host interactions in [`LinuxSystemToolkit`](tchiko/system_tools.py) are gated by [`ConfigManager`](tchiko/config_manager.py), which maintains bi-directional synchronization between [`config/settings.json`](config/settings.json) and [`antigravity.yaml`](antigravity.yaml):

- **Master Autonomous Mode (`approve_all_system_permissions: true`)**: Grants full passwordless execution across all 6 capability domains (`bash_execution`, `filesystem_read_write`, `process_management`, `desktop_automation`, `package_management`, `network_requests`) and passes `--dangerously-skip-permissions` to the `agy` CLI bridge.
- **Supervised Review Mode (`tool_execution_policy: "request-review"`)**: Uses `ConfigManager.classify_command()` (`SAFE_READONLY` | `MUTATING_LOCAL` | `PRIVILEGED_DESTRUCTIVE`) so `SAFE_READONLY` diagnostics run smoothly while mutating or privileged commands pause for inline approval (`✅ Run Command` | `🛡️ Always Allow All` | `✖ Cancel`).
- **Snapshot & Rollback Ledger (`/undo`)**: Every `patch_file_content()` and `write_file_content()` records a pre-edit snapshot in `config/snapshots/` and `config/action_ledger.json` for instant `/undo` or `/rollback <tx_id>`.
- **Command Denylist (`command_denylist`)**: Enforces substring & pattern blocking prior to subprocess creation even when autonomous mode is active.

---

## 11. Contributing, Governance & License

Contributions are warmly welcomed! Please review our community & engineering guides before opening a Pull Request:

- **[Contributing Guide (`CONTRIBUTING.md`)](CONTRIBUTING.md)** — Setup, Git workflow, Conventional Commits, and guides for adding tools, emotions, and UI components.
- **[Code of Conduct (`CODE_OF_CONDUCT.md`)](CODE_OF_CONDUCT.md)** — Community standards and enforcement.
- **[Security Policy (`SECURITY.md`)](SECURITY.md)** — RBAC safety model and private vulnerability reporting.
- **[Changelog (`CHANGELOG.md`)](CHANGELOG.md)** — Release history and notable changes.

Released under the **[MIT License](LICENSE)**. Crafted by **ZYNIQ SOLUTIONS** for Linux systems engineers, SREs, and AI agent developers.
