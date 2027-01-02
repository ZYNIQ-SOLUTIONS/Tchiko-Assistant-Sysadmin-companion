# Changelog

All notable changes to **Tchiko Assistant (`Tchiko-Assistant-Sysadmin-companion`)** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [Unreleased]

### Added
- **Environment window**: Tokens, URLs, and API keys are edited in one tabbed window. Secrets are encrypted at rest in `config/environment.sqlite` with a local `config/environment.key`. The UI shows whether a secret is set and does not print it. Existing env vars and settings keep working as fallbacks.
- **Tchiko RC home screen**: Android and iOS can add Tchiko RC to the home screen with the Tchiko icon. The web app ships PNG icons, an Apple touch icon, a standalone manifest, and a service worker, plus an install card on the pairing screen.
- **Tchiko RC chat preview**: Assistant replies sit in a readable card, and chat type is larger and higher contrast on phones.
- Optional Live Mode NOCA experiment behind `TCHIKO_LIVE_NOCA`, with the current command path unchanged when the flag is off. Gemini STT/TTS helpers stay behind `TCHIKO_LIVE_GEMINI_SPEECH` and skip the API when `GEMINI_API_KEY` is missing. See `docs/NOCA_LIVE_MODE.md`.
- Settings and Tchiko RC Live Mode can choose the NVIDIA NOCA command path and the Gemini STT/TTS speech path.

### Changed
- **Settings Live Mode tab**: Desktop Settings now keeps Live Mode voice, speech, command-path, vision, and desktop-control parameters on their own tab, separate from Companion coat and size. Tchiko RC already uses that split. Existing controls and saved values stay in place, including the NOCA command path and Gemini speech path.

### Fixed
- **Shell risk classifier**: Supervised Review now inspects background `&`, newlines, `|&`, substitution, process substitution, file redirects, and `tee`. Argument-sensitive commands such as `ip`, `date`, `hostname`, `journalctl`, `find`, and `git branch` stay `SAFE_READONLY` only for recognized read-only forms. Desktop and Tchiko RC approvals use the same classifier.
- **Tracked supervised defaults**: Shipped `config/settings.json` again starts with Supervised Review, sandboxing, and ask-on-access file/network policies.
- **Sandbox workspace under `/tmp`**: Read-only `bwrap` sessions remount the active workspace after the `/tmp` tmpfs overlay so commands can still `chdir` there.
- **CI Python deps**: The Ubuntu test job installs `python3-dotenv` and `gnome-calculator`, which the suite and desktop-launch tests expect.
- **Environment recovery saves**: A save after a temporary store read failure keeps the encrypted secret and stored service URL. A cleared secret is not written back to `settings.json` or restored from the store.
- **Environment store fallbacks**: Empty stored URLs no longer hide environment variables. Clearing a URL stays cleared. An unreadable `environment.key` is not replaced while encrypted rows exist. A corrupt key with no stored secrets can be replaced. Store lookups do not recreate a deleted config directory. A later settings save does not delete a secret that could not be decrypted or that was unread after a store failure. Shipped default URLs are not stored over environment overrides. Legacy secrets, including values that differ from the store, are stripped from `settings.json` on startup. A failed capture does not write secrets into `settings.json`. A failed capture still writes unrelated settings, keeps a newly entered secret in memory, and reports the failure. A scheme-less Gemini URL, including a host and port, is not redirected to the public API host. An inaccessible environment store is not treated as empty, and a recovery save keeps pending secret and URL edits. A corrupt environment database no longer blocks startup.
- **Tchiko app icon**: Desktop, tray, installer, and Tchiko RC home-screen icons now load the Tchiko BoopFace logo. The desktop entry named `tchiko-assistant` had no matching icon file, GTK windows never set an icon, and the RC install icons were a generic robot mark.
- **Optional NOCA Live Mode**: Casual talk stays on the current voice path. A started NOCA task is not run again by the local router. Superseded live turns stop the task and skip the reply. CLI status/result failures are not treated as completion. The documented `awaiting_feedback` state is recognized. Tchiko RC Live Mode voice uses the same unmatched NOCA path, skips matched desktop commands, respects the busy guard, and can interrupt a blocking NOCA CLI call.
- **Live Mode coalescer**: A delayed transcript from an earlier session no longer clears the speaking flag or flushes a newer buffered turn while the user is still talking.
- **Tchiko RC Live Mode**: The RC Live tab and Settings → Live Mode panel now show and talk to the existing encrypted Live Mode protocol (hold-to-talk, host Live Mode, screen stream, and voice replies). Those controls were present in the HTML but never wired in `rc/js/app.js`.

## [2.1.1] - 2026-12-24

Patch release since v2.1.0. Spec latency figures remain unmeasured targets until a local machine run.

### Added
- **Chat Live Mode monitor (`tchiko/live_monitor.py`, `tchiko/assistant_window.py`)**: The Chat window shows whether Live Mode services are actually up and streams the real Live Mode step log.
- **Landing maintainer agent (`tchiko-landing/`)**: Agent SDK project that keeps the public landing page aligned with the current release.

### Changed
- **Published experience catalog**: The repository now ships the three starter experiences only. Updating a checkout that tracked the removed learned tools will delete those tracked files. Copy any tool you still need before pulling this change. New learned tools are gitignored.
- **Docs**: README and `docs/` now describe Live Mode, the Chat monitor, and how to start the local stack. README clone instructions use HTTPS, live GitHub badges, and top-of-page Quick Start, model-backend, and Safety-by-Default notes.
- **Tracked Cloudflare tunnel token**: `config/settings.json` now ships `remote.cloudflare_tunnel.tunnel_token` as an empty string, with the tunnel disabled and mode set to `quick` so a blank token cannot auto-start a named tunnel. Maintainers should revoke or rotate any previously committed tunnel token in Cloudflare.

### Fixed
- **Live Mode hardening**: Settings Live Mode now keeps `live_mode.enabled` aligned with the toggle. Stopping Live Mode no longer loses a race with a late ScreenCast arm. Desktop cancel/kill-switch survives the vision-loop reset and stops macro, instant, and AT-SPI actions between steps. A stop during Live Mode startup no longer restarts voice or vision, and a settings notification during that stop cannot deadlock the Live Mode toggle. A desktop stop that arrives before a queued command starts now aborts that command, and a stopped listener closes a recorder spawned after shutdown. Mic recorder death marks listening inactive. Serve scripts bind loopback by default. Incomplete Hugging Face `config.json` snapshots are not treated as cached, while CosyVoice3 snapshots that use `.pt`/`.onnx` weights and `cosyvoice3.yaml` still count as cached. RC TTS URL writes the key the voice engine actually reads.
- **Release workflow dependencies (`.github/workflows/release.yml`)**: The tag verify job now installs the same Pillow and mss packages as PR CI, so vision tests that import `PIL` can run during a release.
- **Settings toggles and Live Mode UI**: Settings switches persist immediately, Live Mode stays aligned with the voice toggle, and idle ghost animation is lighter. External `settings.json` edits are preserved on save, ghost-edge peek is throttled, and radio-button settings write through.
- **Live Mode monitor probes**: Chat monitor probes and log updates match the services Live Mode actually uses.

## [2.1.0] - 2026-12-20

Live Mode upgrade since v2.0.0. Spec latency figures remain unmeasured targets until a local machine run.

### Changed
- **Live Mode speech-to-action path**: Matched live voice commands call `run_goal` without waiting for an Antigravity plan. Complete actionable transcripts skip coalescer grace. STT and vision `/v1/models` probes are cached for the live session. Early-start uses the same matchers as `run_goal`, waits for two agreeing partials, and can cancel a tracked launch. Vision steps skip the settle wait when the ring hash already changed. Spec latency figures remain unmeasured targets until a local machine run.
- **Live Mode default stack**: Replaced the Ollama `lfm3-audio:2b` live-mode default with vLLM streaming STT (`granite-speech` / `parakeet`), Silero VAD, CosyVoice3 clone TTS, a diff-gated vision ring, LFM2.5-VL grounding, telemetry routing, and destructive-action confirmation. See `docs/LIVE_MODE.md`. Spec latency targets are not claimed as measured on this tree.
- **Live Mode review fixes**: Early-start now requires an active Live Mode session, the desktop-automation capability, and a clear kill-switch. Outcome telemetry honors `live_mode.telemetry` and redacts secrets in stored intents. Vision prompts treat on-screen text as untrusted UI data. Docs note voice-clone consent and the DSpark LFM Open License v1.0 revenue threshold.
- **Live Mode follow-up**: Early-start refuses launches unless the upgrade runtime is started, and stop serializes with the final launch check. Outcome verification uses the original intent; secrets, including JWTs, are redacted only when storing or reading telemetry and semantic memory. Barge-in corrections still stop desktop control when telemetry is off.
- **Live Mode load path (`tchiko/vision_ring.py`, `run_tchiko.sh`)**: The vision ring skips unchanged frames to cut capture CPU. `run_tchiko.sh` starts already-cached live services instead of leaving them for a later manual start.

### Added
- **Live Voice Interaction (`tchiko/voice_engine.py`)**: Hands-free continuous voice mode with optional **"Hey Tchiko" wake-word gating**, **instant barge-in interruption**, echo suppression, warm start acknowledgements, live spoken progress briefs during actions, and spoken completion summaries. Toggleable directly from Tchiko's floating companion hover dock, clickable listening pill, right-click menu, chat composer, Settings, and system tray.
- **Screen Vision + Voice (`tchiko/system_tools.py`, `tchiko/agent_engine.py`, `tchiko/ghost_widget.py`)**: Added `/screen [question]`, `<screen>` ReAct tag, natural-language *"look at my screen"* trigger, and companion context-menu action using local Ollama vision models (`gemma4:e4b` / `lfm3-omni:2b`).
- **Tchiko RC Mobile/Web Voice (`rc/index.html`, `rc/js/app.js`, `rc/css/rc.css`)**: Added a microphone button in the Tchiko RC composer with browser SpeechRecognition dictation and automatic spoken `speechSynthesis` replies.
- **Upgraded BoopFace Companion & Desktop UI (`tchiko/svg_ghost_renderer.py`, `tchiko/ghost_widget.py`, `tchiko/ui_theme.py`, `tchiko/assistant_window.py`, `tchiko/settings_window.py`)**: Layered metallic/porcelain chassis with recessed glossy OLED visor, side ear-pods, glowing antenna halo, soft radial ground shadow, cheek blushes, voice equalizer, listening ripple ring, rock-steady pet screen anchoring when the speech bubble opens, Cairo bubble tail, hover micro-dock, centered Chat/Settings windows, animation speed slider, and Reset Position button.
- **P0 Security Hardening (`tchiko/config_manager.py`, `tchiko/system_tools.py`)**: Hardcoded catastrophic command regex guard, `re:` regex & normalized denylist, non-wildcard allowlist enforcement, workspace path-traversal & read-only protection, automatic secret redaction across tool outputs & sensitive files (`.env`, `~/.ssh/config`), append-only security audit log (`config/audit_log.jsonl`, `/audit-log`), optional `bwrap`/`firejail` sandboxing with `PR_SET_NO_NEW_PRIVS`, and safe supervised fallback + `--validate-config` schema validation.
- **P1 Sysadmin Toolkit & Real-Time Watchdog (`tchiko/system_tools.py`, `tchiko/watchdog.py`, `tchiko/agent_engine.py`)**: Added Kubernetes diagnostics (`/k8s`, `<k8s>`), log/journald audit/vacuum/rotate (`/logs`, `<logs>`), unified cross-distro `PackageManager` (`apt`/`dnf`/`pacman`/`apk`, `/pkg`, `<pkg>`), native structured tool calling for Gemini `streamGenerateContent` & Ollama `/api/chat`, real-time `journalctl -f` OOM/crash streaming, inode/zombie/TLS monitoring, and 1-click **⚡ Auto-Diagnose & Fix** from watchdog alerts.
- **P2/P3 Desktop, RC & Ops (`main.py`, `tchiko/remote/`, `tchiko.service`, `docs/`)**: Global summon hotkey (`Super+Shift+T`), `AyatanaAppIndicator3`/`AppIndicator3` system tray, custom/Let's Encrypt TLS cert flags (`--rc-tls-cert`, `--rc-tls-key`), per-IP pairing rate limiting, `revoke_pairing_session()`, systemd user service (`tchiko.service`), and `docs/API.md`, `docs/DEPLOYMENT.md`, `docs/TROUBLESHOOTING.md`.
- **Live Mode docs and stack scripts (`docs/LIVE_MODE.md`, `scripts/serve_live_stack.sh`)**: Document the default live stack, local server start commands, clone-voice consent, telemetry redaction, and the speech-to-action timer. Spec latency figures are listed as targets, not measurements.

### Fixed
- Eliminated `TypeError: Couldn't find foreign struct converter for 'cairo.Context'` on systems without `python3-gi-cairo` by routing Cairo widgets (`_BubbleTail`, `LearningCurveChart`, `RingGauge`, `SvgGhostRenderer`) through `ui_theme.surface_to_pixbuf()`.
- Fixed `SystemWatchdog` telemetry key lookup (`ram_percent` / `disk_percent`).
- Headless Live Mode imports no longer require Cairo. Swallowed live-voice errors are logged.

---

## [2.0.0] - 2026-11-27

First stable open-source release.

### Added
- **Container image (`Dockerfile`, `docker/`, `compose.yaml`)**: Multi-arch (`linux/amd64`, `linux/arm64`) headless Tchiko RC image published to `ghcr.io/zyniq-solutions/tchiko-assistant`. It runs as non-root user `tchiko` (UID 10001) under `tini`, with an HTTPS `/health` healthcheck, persistent volumes for config, experiences and TLS material, and **supervised permissions on first start** (`TCHIKO_PERMISSIONS`).
- **Web app QR code in the Tchiko RC window (`tchiko/remote/qr.py`, `tchiko/remote/pair_window.py`)**: The pairing window shows the web app address as a QR code instead of a text link, so a phone camera opens Tchiko RC directly. The QR encoder is dependency-free (byte mode, versions 1-10, levels L/M/Q/H, standard mask penalty scoring). It matches the `qrcode` reference library module-for-module and decodes correctly with ZXing.
- **Release pipeline (`.github/workflows/release.yml`)**: A `vX.Y.Z` tag runs a version guard against `pyproject.toml`, `tchiko/__init__.py` and `CHANGELOG.md`, then the tests, self-test and ruff. It builds and smoke-tests the image **before** anything is pushed, then pushes the multi-arch image with SBOM and build-provenance attestation and publishes a GitHub Release built from the matching changelog section. Only the highest stable tag moves `:latest` and the "Latest" release, so re-running an older tag never downgrades users.
- **CI container job**: Every push builds the image and checks `/health`, the web app, the pairing link, supervised defaults and the non-root UID. A new CI step verifies that headless mode imports without GTK or Cairo.
- **`OLLAMA_HOST` support**: The agent engine and the GPU & Local AI Doctor honour `OLLAMA_HOST` (for example `http://host.docker.internal:11434`) instead of probing loopback only.
- **`--rc-public-url` / `TCHIKO_RC_PUBLIC_URL`**: Sets the externally reachable base URL printed in headless pairing links (for NAT, Docker and reverse proxies).
- **Headless pairing renewal**: `--remote` prints a fresh single-use pairing link whenever the previous one expires or the device is unpaired. It no longer prints a link while a paired device is on record.
- **`TCHIKO_RC_SANS`**: Explicit TLS certificate names (IPs or DNS names). The container derives it from `TCHIKO_RC_PUBLIC_URL`, so the certificate matches the address clients use and is not reissued when the container IP changes. Persisted certificates are renewed after 300 days, before their 365-day expiry.
- `make docker-build` / `make docker-run` targets and a `remote` extra (`cryptography`) in `pyproject.toml`.
- **Natural conversation & clarification gate (`tchiko/conversation.py`)**: Casual chat handling, `<ask_user>` interactive pauses, scoped ambiguity detection and anaphora resolution.
- **Resilient agentic loop (`tchiko/agent_loop.py`)**: Typed `FailureClass` recovery (including `NETWORK_TRANSIENT`), malformed tag repair, duplicate-failure guard and transactional auto-rollback.
- **Hardened Python Experiences (`tchiko/experiences.py`, `experiences/`)**: AST and secret security validation, episode distillation, maturity progression (`DRAFT -> VERIFIED -> HARDENED / NEEDS_REPAIR`), versioning and rollback, synonym retrieval, and three starter experiences (`disk-space-auditor`, `port-socket-inspector`, `systemd-service-doctor`).
- **Visual Experiences & Learning Studio (`tchiko/experiences_view.py`)**: Cairo learning-curve chart, maturity metrics, search and filter, dry-run/run/approve/rollback/delete controls, synced to Tchiko RC.
- **Learning benchmark suite (`benchmarks/run_learning_benchmark.py`)** plus tests for conversation, agent loop, experiences and the remote experiences protocol.
- **Landing page editions**: The site now presents Tchiko Community (open source, MIT) and Tchiko Pro (paid).
- **Tchiko RC — Encrypted Remote Control (`tchiko/remote/`, `rc/`)**: Zero-dependency `asyncio` HTTPS + RFC 6455 WebSocket server with self-signed SAN TLS certificates (`~/.config/tchiko/`), paired with a pure HTML/CSS/vanilla ES-module **Tele-Command Link** web app offering full desktop parity (streaming chat, inline **Privileged Command Authorization**, `/proc` SVG ring gauges, live activity timeline, RBAC settings sync, and BoopFace companion).
- **One-Step Optical Tchiko Sigil (`tchiko/remote/sigil.py`, `rc/js/sigil.js`, `rc/js/scanner.js`)**: 192-bit circular 3-ring data pattern (`72 / 64 / 56` cells) with CRC-16/CCITT and 6-byte `GF(256)` Reed-Solomon parity (correcting up to 3 corrupted bytes), decoded in-browser via affine locator fitting, rotation search, and Berlekamp-Massey from live camera video, dropped/pasted screenshots, or `#pair=<token>` fragments.
- **Zero-Trust E2E Protocol (`tchiko/remote/crypto.py`, `rc/js/channel.js`)**: Ephemeral ECDH P-256 + HKDF-SHA256 + mutual HMAC-SHA256 transcript proof + AES-256-GCM frames with monotonic 64-bit counters, 6-digit visual Safety Code MITM check, single active client enforcement (`4009` eviction), and `0600` `config/rc_pair.json` resume credentials.
- **Headless & Remote CLI Targets (`main.py`, `Makefile`)**: Added `--open-remote`, `--remote`, `--rc-port`, `--rc-no-tls`, and `--sigil-out`, plus `make remote` and `make remote-headless`.
- **Tchiko RC & Sigil Test Suites (`tests/test_remote_crypto.py`, `tests/test_remote_sigil.py`, `tests/test_remote_e2e.py`, `tests/rc/`)**: Unit and full-stack Node.js WebCrypto E2E tests plus 14-case warped/rotated/noisy optical sigil decoding verification.
- Open-source community & governance documentation: `LICENSE` (MIT), `CODE_OF_CONDUCT.md`, `SECURITY.md`, and `CHANGELOG.md`.
- GitHub Issue templates (`.github/ISSUE_TEMPLATE/bug_report.yml`, `feature_request.yml`, `config.yml`), Pull Request template (`.github/pull_request_template.md`), and CI workflow (`.github/workflows/ci.yml`).
- Expanded `CONTRIBUTING.md` with fork/branch workflow, Conventional Commits, quality gates, and step-by-step guides for adding tools, emotions, coats, and UI styles.
- `Makefile` targets for `lint`, `typecheck`, and `install-desktop`.
- **3-Tier Shell Risk Classifier (`ConfigManager.classify_command`)**: Classifies commands into `SAFE_READONLY`, `MUTATING_LOCAL`, and `PRIVILEGED_DESTRUCTIVE`, auto-allowing `SAFE_READONLY` diagnostics in Supervised Review mode.
- **Snapshot & Rollback Ledger (`/undo`, `/rollback`)**: Immutable pre-edit snapshots for `patch_file_content()` and `write_file_content()`.
- **Pluggable Skills System (`tchiko/skills_loader.py`, `skills/*.md`)**: Added `/skills` and built-in runbooks (`nginx-tls-audit`, `postgres-doctor`, `gpu-cuda-doctor`, `git-recovery`).
- **Expanded Sysadmin Toolkit**: Added `/containers`, `/systemd`, `/net`, `/disk`, `/gpu`, `/tls <host>`, and `/git [path]` tools with RBAC gating and ReAct XML tags.
- **Next-Gen ReAct Engine**: Parallel read-only tool execution (`asyncio.gather`), mid-loop `asyncio.Future` approval resumption, and Ollama NDJSON streaming.
- **Proactive Desktop UX**: Background `SystemWatchdog` (`tchiko/watchdog.py`), GTK3 drag-and-drop file/dir analyzer, and **Diagnose Clipboard** context menu action.
- **BoopFace Visual Redesign & GitHub Pages / Netlify**: Replaced legacy mascot with `CX-ArtLab/BoopFace` across both the GTK3 desktop app (`SvgGhostRenderer`) and `landing/` (`<boop-face>`).

### Changed
- **Tchiko RC web app redesign (`rc/`)**: Mobile-first UX with the Obsidian Glass theme.
- **Landing page (`index.html`, `landing/index.html`)**: Rebuilt with a responsive, mobile-first layout.
- **Headless mode no longer needs Cairo**: `tchiko/__init__.py` and `main.py` load the Cairo renderer lazily, so `main.py --remote` runs on the standard library plus optional `cryptography`.
- CI now runs a pinned ruff (`0.17.6`) as a blocking check, including `benchmarks/`.
- **Tactile Cyber-Physical Instrumentation Console UI (`rc/css/rc.css`, `rc/index.html`, `rc/js/app.js`, `tchiko/ui_theme.py`)**: Redesigned both Tchiko RC and the GTK3 desktop UI with micro-grid basalt/obsidian surfaces, 5–6px beveled keycaps, mechanical rocker switches with phosphor LEDs, `SYS.01` specimen CRT framing for BoopFace, and coded sysadmin action modules (`DIAG // SYS_HEALTH`, `NET // PORT_AUDIT`, `SEC // SSH_KEYSMITH`, `MEM // CONTEXT_LEDGER`).
- Generalized hardcoded developer home paths in documentation and `Tchiko-Assistant.desktop`.
- Updated `README.md`, `docs/ARCHITECTURE.md`, `SECURITY.md`, and the web landing page (`index.html`, `landing/index.html`) to document Tchiko RC, the Optical Sigil protocol, and the new UI architecture.
- `SECURITY.md` supported versions now cover `2.0.x`.

### Fixed
- Resolved all ruff findings (unused imports, f-string without placeholders, unused loop variable, implicit `zip()` strictness, ambiguous variable name).
- Removed the hardcoded developer path for the `agy` CLI fallback. It now resolves to `~/.local/bin/agy`.
- `--remote` no longer crashes at startup when the Tchiko Sigil SVG path is not writable. It prints the one-step link instead.
- `settings.json` is now written atomically. An interrupted save can no longer leave a truncated file that silently loads the permissive defaults. The container entrypoint also fails closed: it backs up an unreadable `settings.json` and re-seeds the chosen permission mode.
- `OLLAMA_HOST` parsing follows the Ollama CLI (`:PORT`, bare IPv6, `0.0.0.0` bind values).
- The container healthcheck reads the running server's actual `--rc-port` / `--rc-no-tls` arguments.
- `tests/test_remote_sigil.py::test_render_svg_structure` no longer fails about 20% of the time; the arc count depended on a random payload.

### Removed
- A stray, accidentally committed `$HOME/.zshrc` file from the repository root.

---

## [1.2.0]

### Added
- **Unified Design System (`tchiko/ui_theme.py`)**: Centralized graphite & crimson-accent CSS tokens, `RingGauge` telemetry widget, and shared Markdown-to-Pango markup renderer.
- **5-Tier Autonomous Agent Engine (`tchiko/agent_engine.py`)**: Added real-time `agy` CLI NDJSON stream-json bridge (`--output-format stream-json`), persistent `agy_conversation_id` memory, and an 8-step Multi-Tool ReAct loop with `<think>` block sanitization.
- **6-Step Autonomous Crash Doctor (`LinuxSystemToolkit.diagnose_and_heal_app`)**: Automated binary/symlink resolution, `SingletonLock`/`Crashpad` inspection, crash log scanning, OpenSSL X.509 certificate auditing, and atomic `.bak` patching.
- **Engineering Docs & Test Suite**: Added `docs/ARCHITECTURE.md` and `tests/test_engine_and_tools.py`.

---

## [1.1.0]

### Added
- **Parametric Cairo Vector & Spring-Jelly Physics (`tchiko/svg_ghost_renderer.py`)**: 32-puff closed cubic Bézier body, 4 articulated wings, 6 animated paws, 10 procedural emotion states, and 4 coat palettes with lossless SVG export.
- **GTK3 Desktop Companion (`tchiko/ghost_widget.py`, `tchiko/assistant_window.py`, `tchiko/settings_window.py`)**: Frameless RGBA overlay, middle-click Quick Input Pill, live Pango speech bubble, Chat & System Studio, and RBAC permission settings.
- **Interactive Web Showcase (`landing/index.html`)**: 1:1 HTML5 Canvas + SVG port and Netlify deployment configuration (`netlify.toml`).

[Unreleased]: https://github.com/ZYNIQ-SOLUTIONS/Tchiko-Assistant-Sysadmin-companion/compare/v2.1.1...HEAD
[2.1.1]: https://github.com/ZYNIQ-SOLUTIONS/Tchiko-Assistant-Sysadmin-companion/compare/v2.1.0...v2.1.1
[2.1.0]: https://github.com/ZYNIQ-SOLUTIONS/Tchiko-Assistant-Sysadmin-companion/compare/v2.0.0...v2.1.0
[2.0.0]: https://github.com/ZYNIQ-SOLUTIONS/Tchiko-Assistant-Sysadmin-companion/releases/tag/v2.0.0
