# Repository Survey Report — Survey Explorer 3

**Scope:** Full repository layout (`tchiko/`, `tests/`, `scripts/`, `config/`, `benchmarks/`, `docs/`), non-Live-Mode chat workflows & GTK3 UI responsiveness, baseline `py_compile` + `pytest` results across all 41 test modules, and `antigravity.yaml` mutation audit.

**Executive Summary:**
- The codebase comprises **60 Python source files** at root + `tchiko/` (42,566 lines), **44 test files** under `tests/` (13,124 lines), **3 shell scripts** in `scripts/`, **2 benchmarks** in `benchmarks/`, **16 runtime/config files** in `config/`, and **15 documentation/diagram files** in `docs/`.
- `py_compile` passes cleanly on all Python files. Running `.venv/bin/pytest` directly fails collection (`ModuleNotFoundError: No module named 'tchiko'`) due to missing `[tool.pytest.ini_options] pythonpath = ["."]` in `pyproject.toml`, whereas `.venv/bin/python -m pytest` collects and runs all suites.
- On the 11 priority suites from `ORIGINAL_REQUEST.md`, `.venv/bin/python -m pytest` yielded **201 passed, 1 failed** (the single failure, `test_scheduled_partial_keeps_the_generation_of_its_audio`, passes standalone in `0.05s` and fails in-suite due to `model_probe_cache` 10s negative backoff leaked by an earlier test `test_live_lfm3_audio_tts_stt_and_humanized_flow`). Across all 41 `tests/test_*.py` files run individually, **34 files pass completely** and **7 files have 1 failure each** (all 7 root-caused to host environment state, uncommitted `config/settings.json`, or in-process probe cache leakage).
- **Critical finding:** **14 existing test files** silently overwrite `PROJECT_ROOT/antigravity.yaml` from `mode: autonomous` (`57f14a94...`) to `mode: supervised` (`5887b8b8...`) because `ConfigManager(tmp / "settings.json")._sync_antigravity_yaml()` writes to the module-level `ANTIGRAVITY_YAML_PATH` unless patched. `antigravity.yaml` was restored cleanly (`57f14a94...`) after verification.

---

## 1. Full Repository Structure & Module Map

### 1.1 Root Files & Top-Level Directories

| Path | Lines / Count | Role |
|---|---:|---|
| `main.py` | 1,471 | Entrypoint (`TchikoApplication`, CLI flags `--self-test`, `--smoke-desktop`, `--remote`, `--validate-config`, Live Mode transcript router, global hotkey & tray) |
| `config.py` | 43 | Loads `.env` (`override=False`), sets `GDK_BACKEND="x11,wayland"`, `DISPLAY=":0"`, `OPENBLAS_NUM_THREADS="1"` before GTK imports |
| `antigravity.yaml` | 17 | Active Antigravity policy (`mode: autonomous`, `tool_execution_policy: always-proceed`, SHA-256 `57f14a94...`) |
| `pyproject.toml` | 86 | Packaging (`tchiko-assistant` v2.1.1), optional extras (`desktop`, `sdk`, `remote`, `memory`, `desktop-mcp`, `screenenv`, `dev`), ruff & mypy config |
| `IMPROVEMENTS.md` | 161 | Historical roadmap (many items like Watchdog, Experience Ledger, Risk Classifier, Drag-and-Drop, Hotkey/Tray are now implemented) |
| `Makefile` | 87 | Convenience targets (`run`, `chat`, `settings`, `remote`, `self-test`, `test`, `e2e-verify`, `lint`, `typecheck`) |
| `run_tchiko.sh` | ~400 | Desktop launcher & local vLLM/CosyVoice/Ollama service supervisor |
| `tchiko/` | 58 `.py` files | Core application package (50 top-level + 8 in `tchiko/remote/`) |
| `tests/` | 44 files | Automated unit/integration suites (41 `test_*.py` + 3 files in `tests/rc/`) |
| `scripts/` | 3 files | `e2e_verify.sh` (154L), `serve_live_stack.sh` (127L), `serve_vllm_minicpm.sh` (71L) |
| `benchmarks/` | 2 `.py` files | `bench_voice_latency.py` (107L), `run_learning_benchmark.py` (642L) |
| `config/` | 16 files | Runtime data & secrets (`settings.json`, `agent_memory.json`, `audit_log.jsonl`, `chat_sessions.db`, `environment.sqlite`, `environment.key`, `live_telemetry.sqlite`, `live_semantic.sqlite`, `brain_knowledge.json`, `brain_history.jsonl`, `rc_pair.json`, `desktop_macros.json`, `live_reflection_rules.json`, `screencast_token.txt`, `voice_sample.wav`, `environment.key.lock`) |
| `docs/` | 15 files | `API.md`, `ARCHITECTURE.md`, `DEPLOYMENT.md`, `LIVE_MODE.md`, `NOCA_LIVE_MODE.md`, `TROUBLESHOOTING.md`, plus `docs/diagrams/` (9 files) |

### 1.2 `tchiko/` Package Module Map (58 Modules)

#### A. Core Agent, Memory, Conversation & System Tools
| Module | Lines | Responsibility |
|---|---:|---|
| `tchiko/__init__.py` | 42 | Public package exports (`ConfigManager`, `LinuxSystemToolkit`, `TchikoAgentEngine`, `ToolResult`, lazy Cairo exports) |
| `tchiko/agent_engine.py` | 4,083 | 5-tier prompt dispatch engine, warm SDK/`agy` routing, ReAct tool loop, slash commands, contextual memory, session management |
| `tchiko/agent_loop.py` | 780 | `ResilientAgentLoop`: `PLAN -> ACT -> OBSERVE -> RECOVER -> VERIFY` state machine, `FailureClassifier`, tag repair, rollback trigger |
| `tchiko/antigravity_runtime.py` | 690 | `WarmAgySession` (`agy --input-format stream-json --output-format stream-json`), `WarmSdkAgent`, `build_sdk_config`, model/effort resolution |
| `tchiko/conversation.py` | 966 | `ConversationAnalyzer` (casual chat, anaphora, underspecified pre-flight gate), `PendingTask`, `AskUserStreamFilter`, `TchikoResponseStreamFilter` |
| `tchiko/chat_sessions.py` | 475 | `PerSessionMem0Store`: SQLite (`config/chat_sessions.db`) + optional `mem0ai` / Ollama `nomic-embed-text` semantic recall |
| `tchiko/config_manager.py` | 1,090 | Thread-safe `config/settings.json` store, RBAC capability & 3-tier shell risk classifier, `antigravity.yaml` sync, secret/URL overlay |
| `tchiko/env_store.py` | 974 | AES-256-GCM encrypted SQLite store (`config/environment.sqlite` + `environment.key`) for API keys, tokens, and URLs |
| `tchiko/system_tools.py` | 1,719 | `LinuxSystemToolkit`: `/proc` telemetry, bash execution, file read/grep/patch/write with snapshot ledger, Crash Doctor, Docker/systemd/net/k8s/pkg tools |
| `tchiko/experiences.py` | 1,452 | `ExperienceRegistry` & `ExperienceValidator`: AST-validated reusable Python 3 CLI tools (`DRAFT` -> `VERIFIED` -> `HARDENED`) |
| `tchiko/brain.py` | 1,657 | `AdaptiveBrain`: periodic & on-demand distillation across chats, audit logs, memory, skills, experiences, and host profile |
| `tchiko/skills_loader.py` | 127 | Discovers & matches YAML-frontmatter Markdown runbooks in `skills/` |
| `tchiko/watchdog.py` | 269 | `SystemWatchdog`: periodic `/proc` + `systemd` + `journalctl -f` anomaly daemon with cooldown deduplication |

#### B. Live Mode, Voice, Speech & Guardrails
| Module | Lines | Responsibility |
|---|---:|---|
| `tchiko/live_mode.py` | 541 | `LiveModeController`: coordinates Voice + Screen Stream + Vision Ring + `LiveUpgradeRuntime`, `detect_execution_mode()` |
| `tchiko/live_config.py` | 63 | Live Mode & voice flag alignment (`want_live_runtime`, `silent_actions_enabled`, `should_speak_live_action`, `should_use_virtual_red_cursor`) |
| `tchiko/live_upgrade.py` | 438 | `LiveUpgradeRuntime`: wires Silero VAD, early-start, 3-tier `LiveRouter`, `LiveTelemetryStore`, `SemanticMemory`, `VerbalConfirmGate`, `KillSwitch` |
| `tchiko/live_models.py` | 143 | Model catalog & defaults (Granite Speech / Parakeet / Qwen3-ASR / Voxtral STT, CosyVoice3 / Kokoro TTS, LFM2.5-VL / SmolVLM2 VLM) |
| `tchiko/live_monitor.py` | 1,109 | `LIVE_LOG` ring buffer + `probe_live_requirements()` for mic, playback, VAD, STT, TTS, clone sample, screen, ring, VLM, verifier, input |
| `tchiko/live_router.py` | 105 | `LiveRouter`: 3-tier rolling success-rate routing (Tier 1 macro/CLI -> Tier 2 guided VLM -> Tier 3 exploration) |
| `tchiko/live_guardrails.py` | 201 | `KillSwitch`, `VerbalConfirmGate`, `is_destructive_intent`, `is_barge_in_correction` |
| `tchiko/live_action_timer.py` | 117 | `SpeechToActionTimer`: monotonic stage marks (`speech_onset` -> `end_of_speech` -> `final_stt` -> `coalescer` -> `classify` -> `planner` -> action) |
| `tchiko/live_telemetry.py` | 220 | SQLite outcome store (`config/live_telemetry.sqlite`) for Live Mode self-improvement |
| `tchiko/live_reflection.py` | 126 | Offline failure clustering & JSONL export (`config/live_reflection_rules.json`) |
| `tchiko/live_verify.py` | 96 | Post-action verification via perceptual hash diff, VLM check, and barge-in correction window |
| `tchiko/early_start.py` | 418 | `EarlyStartController`: two-partial agreement speculative execution for safe instant/app-launch actions |
| `tchiko/noca_live.py` | 502 | Optional `noca` CLI Live Mode command bridge & probe cache |
| `tchiko/voice_engine.py` | 2,937 | `TchikoVoiceEngine`: PipeWire/ALSA mic capture, VAD endpointing, coalescing, instant controls, STT dispatch, TTS streaming, `classify_voice_turn` |
| `tchiko/streaming_stt.py` | 542 | vLLM `/v1/audio/transcriptions` & `/v1/realtime` STT client, sherpa-onnx local fallback, partial windowing |
| `tchiko/tts_runtime.py` | 227 | CosyVoice3 / Kokoro / OpenAI-style TTS client runtime |
| `tchiko/gemini_speech.py` | 317 | Optional Gemini Interactions API (`gemini-transcribe-1`, `gemini-3.8-flash-lite-tts`) with circuit breaker & cached speech_path |
| `tchiko/silero_vad.py` | 206 | `SileroVAD`: `silero_vad.onnx` via `onnxruntime` (1-thread, no spinning) with deterministic RMS energy fallback |
| `tchiko/model_probe_cache.py` | 84 | Process-wide thread-safe cache & failure backoff (`10s` default) for `/v1/models` probes |

#### C. Desktop Control & Screen Vision
| Module | Lines | Responsibility |
|---|---:|---|
| `tchiko/desktop_agent.py` | 2,465 | `DesktopVisionAgent`: AT-SPI-first + VLM loop, `/dev/uinput`/`ydotool`/`xdotool` input, instant actions, smart app/URL launcher, `VirtualRedCursor` pointer preservation |
| `tchiko/desktop_mcp.py` | 660 | Streamable HTTP MCP client (`ScreenEnvSandbox`) & `fastmcp` host Ubuntu desktop MCP server |
| `tchiko/screen_stream.py` | 401 | Persistent PipeWire `ScreenCast` -> GStreamer `appsink` rolling JPEG buffer & frame-diff settle detector |
| `tchiko/vision_ring.py` | 335 | 2–5 FPS `mss` diff-gated perceptual-hash screen ring buffer |
| `tchiko/vlm_runtime.py` | 268 | VLM grounding & verification runtime (`LFM2.5-VL-3B`, `Qwen2.5-VL`, `SmolVLM2`, `moondream`) |
| `tchiko/ui_grounding.py` | 248 | `DesktopUITree`: AT-SPI2 accessibility tree extraction & background native action invocation |
| `tchiko/action_schema.py` | 227 | Strict JSON desktop-action schema parser & normalized `[0,1]`/`0..1000` coordinate validation |
| `tchiko/semantic_memory.py` | 157 | Local semantic memory (`chromadb` / `sqlite-vec` / hashed SQLite) for VLM prompt retrieval |
| `tchiko/virtual_cursor.py` | 386 | Click-through Cairo overlay window rendering Tchiko's red second cursor + click ripples + reticle |

#### D. GTK3 Desktop UI & Procedural Rendering
| Module | Lines | Responsibility |
|---|---:|---|
| `tchiko/assistant_window.py` | 1,704 | Main Chat, System, Brain & Activity studio window (`TchikoAssistantWindow`) |
| `tchiko/ghost_widget.py` | 1,249 | Floating transparent companion (`FloatingGhostWidget`), speech bubble, hover micro-dock, quick input pill, edge peek, DnD |
| `tchiko/settings_window.py` | 1,182 | 5-page Preferences window (`Access`, `Agent`, `Live Mode`, `Companion`, `Tchiko RC`) with debounced save & disk-merge caret restore |
| `tchiko/brain_view.py` | 1,004 | Adaptive Brain GTK3 dashboard (`Overview`, `Knowledge`, `Profile`, `Skills`, embedded `ExperiencesView`) + `BrainCurveChart` |
| `tchiko/experiences_view.py` | 763 | Experiences library UI, `LearningCurveChart` (PyCairo), Python code inspector, dry-run/run/approve/rollback controls |
| `tchiko/env_window.py` | 258 | Tabbed `Tchiko Environment` window for encrypted Tokens, URLs, and API keys |
| `tchiko/ui_theme.py` | 1,132 | Unified CSS theme, design tokens, `AvatarImage`, `RingGauge`, Markdown -> Pango renderer |
| `tchiko/svg_ghost_renderer.py` | 812 | Procedural BoopFace PyCairo/SVG renderer with spring-jelly physics |
| `tchiko/mood_names.py` | 14 | Shared Cairo-free mood ID registry |

#### E. Tchiko RC (`tchiko/remote/` — 8 Modules)
| Module | Lines | Responsibility |
|---|---:|---|
| `tchiko/remote/__init__.py` | 15 | Package marker / exports |
| `tchiko/remote/service.py` | 2,357 | `RemoteControlService`: pairing, E2EE session lifecycle, RPC dispatch for Chat/Live Mode/Voice/Experiences/Brain/Approvals |
| `tchiko/remote/server.py` | 673 | Zero-dependency `asyncio` HTTPS + RFC 6455 WebSocket server with TLS SAN certs, CSP, rate-limiting |
| `tchiko/remote/crypto.py` | 425 | Ephemeral ECDH P-256, HKDF-SHA256, HMAC-SHA256, AES-256-GCM with monotonic 64-bit sequence counters |
| `tchiko/remote/sigil.py` | 236 | 24-byte Reed-Solomon GF(256) optical pairing sigil encoder & SVG generator |
| `tchiko/remote/qr.py` | 351 | QR code matrix generator for one-step pairing links |
| `tchiko/remote/tunnel.py` | 530 | `CloudflareTunnelManager` (`quick` TryCloudflare & `named` Zero Trust `cloudflared` supervisor) |
| `tchiko/remote/pair_window.py` | 502 | GTK3 pairing & remote connection status window (`TchikoPairWindow`) |

### 1.3 `tests/` Inventory (44 Files)
- **41 `tests/test_*.py` modules** (12,699 lines) covering: Agent loop (`test_agent_loop.py`), Antigravity fast execution (`test_antigravity_fast_execution.py`), App icon (`test_app_icon.py`), Brain (`test_brain.py`), Chat sessions (`test_chat_sessions.py`), Config disk merge (`test_config_disk_merge.py`), Conversation (`test_conversation.py`), Desktop agent (`test_desktop_agent.py`), Desktop smoke CLI (`test_desktop_smoke_cli.py`), Engine & tools (`test_engine_and_tools.py`), Env store (`test_env_store.py`), Experiences (`test_experiences.py`), Gemini speech (`test_gemini_speech.py`), Ghost edge peek (`test_ghost_edge_peek.py`), GTK responsiveness (`test_gtk_responsiveness.py`), Landing canonical (`test_landing_canonical.py`), Live config (`test_live_config.py`), Live direct action (`test_live_direct_action.py`), Live mode (`test_live_mode.py`), Live mode enhancements (`test_live_mode_enhancements.py`), Live mode speed (`test_live_mode_speed.py`), Live monitor (`test_live_monitor.py`), Live upgrade (`test_live_upgrade.py`), Maintainer self-test (`test_maintainer_self_test.py`), NOCA live (`test_noca_live.py`), Optional backends degrade (`test_optional_backends_degrade.py`), RC live UI (`test_rc_live_ui.py`), RC Playwright smoke (`test_rc_playwright_smoke.py`), RC PWA (`test_rc_pwa.py`), Remote crypto (`test_remote_crypto.py`), Remote E2E (`test_remote_e2e.py`), Remote experiences (`test_remote_experiences.py`), Remote QR (`test_remote_qr.py`), Remote sigil (`test_remote_sigil.py`), Remote tunnel (`test_remote_tunnel.py`), Security & enhancements (`test_security_and_enhancements.py`), Settings caret restore (`test_settings_caret_restore.py`), Stabilization hardening (`test_stabilization_hardening.py`), Supervised RBAC approval (`test_supervised_rbac_approval.py`), vLLM backend (`test_vllm_backend.py`), Voice engine (`test_voice_engine.py`).
- **3 `tests/rc/` assets/JS tests**: `e2e_channel.test.mjs` (208L), `sigil_decode.test.mjs` (137L), `render_sigils.py` (76L).

---

## 2. Non-Live-Mode Chat Workflows & GTK3 UI Responsiveness

### 2.1 Non-Live-Mode Chat Workflow (Must Not Break)
1. **Entry Points**:
   - **Chat Window (`TchikoAssistantWindow._on_send_clicked` / `submit_external_command`)** (`tchiko/assistant_window.py:1233, 1254`)
   - **Floating Ghost Quick-Input / DnD / Clipboard (`FloatingGhostWidget._on_quick_entry_activate` / `_on_drag_data_received` / `_diagnose_clipboard`)** (`tchiko/ghost_widget.py:748, 1200, 1213`) -> `main.py:418` (`run_inline_prompt`) -> `assistant_win.submit_inline_prompt(prompt)` (`assistant_window.py:1227`).
   - **Concurrent Dispatch (`_dispatch_prompt`, `assistant_window.py:1276`)**: Creates an isolated `_ReplyTask` card with spinner chip, streams tokens into `task.stream_label`, mirrors to `ghost_win` speech bubble, and calls `engine.process_prompt_async(...)` bounded by `self._task_semaphore = threading.Semaphore(4)` (`agent_engine.py:186`).
2. **Engine Pipeline (`TchikoAgentEngine._handle_prompt`, `tchiko/agent_engine.py:646-1096`)**:
   - **Tier 1 (`_try_handle_slash_commands`)**: Immediate local handling of `/doctor`, `/brain`, `/experiences`, `/exp`, `/learn`, `/undo`, `/rollback`, `/sysinfo`, `/procs`, `/net`, `/disk`, `/gpu`, `/tls`, `/git`, `/k8s`, `/logs`, `/pkg`, `/screen`, `/memory`, `/permissions`, `/run`, `$ <cmd>`.
   - **Tier 1B (`ConversationAnalyzer.analyze`, `tchiko/conversation.py:650`)**:
     - Resolves active `PendingTask` clarification replies (including ordinal `"1"`/`"first"` or `"cancel"`), or detects topic switches.
     - Matches `casual_chat` greetings/thanks/banter. When `live_mode.enabled` and `voice.enabled` are `False`, it **skips** `TchikoVoiceEngine.stream_casual_reply` completely (`agent_engine.py:682-704`) and streams `conv.reply_text` locally.
     - Resolves anaphora (`"run it"`, `"execute that"`) against `memory["last_suggested_command"]` or history fenced code blocks (`sudo ` -> `pkexec `).
     - Runs pre-flight underspecification detection when `learning.ask_before_ambiguous` is `True`, emitting `ClarificationRequest` cards (`_render_clarification_card`, `assistant_window.py:1418`).
   - **Tier 2 (`_try_contextual_followup`, `agent_engine.py:1097`)**: `"copy it"`, `"retry"`, `"where did you save it?"`, `"cd <dir>"`, `"remember ..."`.
   - **Tier 3 (`_try_autonomous_linux_action`) & Tier 3B (`_looks_like_direct_shell_command`)**: Deterministic planners & instant safe shell commands (`ls`, `df -h`, `git status`, `ss -tulnp`, etc.) with `ConfigManager` RBAC + inline approval bar (`_prompt_inline_approval`, `assistant_window.py:1649`).
   - **Tier 4A / 4A-Fallback / 4B (`agent_engine.py:831-1043`)**: Antigravity SDK (when installed) -> `try_smart_app_or_url_launch` -> `agy` CLI (`_run_agy_cli_stream_json`).
   - **Tier 5 (`_try_external_llm_with_tools`, `agent_engine.py:2523`)**: Gemini REST / Ollama / vLLM ReAct loop (`LLM_MAX_TOOL_STEPS = 14`) via `ResilientAgentLoop`.
   - **Completion (`_wrapped_complete`, `agent_engine.py:585-615`)**: Strips `<tchiko_response>`, saves to `PerSessionMem0Store` (`config/chat_sessions.db`), spawns daemon `tchiko-mem0-add` thread (`0ms` added latency), updates `AdaptiveBrain`, extracts `last_suggested_command`, and notifies UI via `GLib.idle_add`.

### 2.2 GTK3 UI Responsiveness Assessment & Bottlenecks
**Strong patterns already in place (verified by `tests/test_gtk_responsiveness.py`):**
- `TchikoSettingsWindow` (`settings_window.py:156-160`) sets `stack.set_homogeneous(False)` and `stack.set_no_show_all(True)`, avoiding measuring/styling all 5 pages on open, and defers `find_cloudflared` to a worker thread only when opening `"remote"`.
- `TchikoAssistantWindow` (`assistant_window.py:597-620, 1025-1038`) skips `/proc` telemetry and Live Mode HTTP/device probes whenever the window is hidden (`not self.get_visible()`), and runs probes off-thread.
- `LIVE_LOG` bursts coalesce via `_log_sync_pending` (`assistant_window.py:656-712`) and reuse surviving `ListBoxRow` widgets on rollover instead of rebuilding all rows.
- `FloatingGhostWidget` (`ghost_widget.py:1102-1106`) debounces single-click chat toggle by `gtk-double-click-time` so double-click opens Settings without opening Chat.

**Minor GTK/UI responsiveness bottlenecks observed:**
1. **`TchikoAssistantWindow._tick_avatars` renders when hidden (`tchiko/assistant_window.py:1140-1155`)**: `self.add_tick_callback(self._tick_avatars)` runs at ~66 Hz (`15_000 µs` interval) without checking `self.get_visible()`. While `_welcome_avatar.refresh` checks `stack.get_visible_child_name() == "chat"`, `self.mini_avatar_img.refresh(34, theme)` still calls `queue_draw()` on every 15ms tick even while the Chat window is hidden.
2. **Streaming re-parse overhead (`tchiko/assistant_window.py:1537-1552`)**: `_flush_stream` fires every `35ms` while tokens arrive and calls `ui.streaming_markup("".join(task.tokens))` (full regex re-parse of the entire accumulated reply) + `_mirror_to_bubble(current)` (which triggers a second `ui.streaming_markup(raw_text, compact=True)` on `FloatingGhostWidget` via `GLib.idle_add`). For multi-KB streaming outputs this performs `O(N)` Pango re-parsing twice every 35ms.
3. **Session switch / New chat locked during active tasks (`tchiko/assistant_window.py:806, 1242`)**: `_on_session_row_selected` and `_on_new_chat` silently `return` if `self._active_tasks` is non-empty, which can feel unresponsive during a long-running background task.
4. **Main-thread `ConfigManager.save()` disk/SQLite I/O**: `settings_window._on_field_changed` debounces `Gtk.Scale`/`Gtk.Entry` (`380ms`), but switches/combos call `_persist_config_now()` synchronously on the GTK main thread (including SQLite `env_store.capture_config`, atomic JSON write, and `antigravity.yaml` write).

---

## 3. Baseline `py_compile` & `.venv/bin/python -m pytest` Results

### 3.1 Syntax / Compile Check
- `.venv/bin/python -m py_compile main.py config.py tchiko/*.py tchiko/remote/*.py benchmarks/*.py` → **exit 0 (`py_compile OK`)**.
- `.venv/bin/python -m py_compile tests/*.py tests/rc/render_sigils.py` → **exit 0 (`tests py_compile OK`)**.

### 3.2 Important Test Runner Note (`pytest` vs `python -m pytest`)
- Running `.venv/bin/pytest` directly **fails collection** on all files (`rc=2`, 11 collection errors: `ModuleNotFoundError: No module named 'tchiko'`) because `pyproject.toml` does not configure `[tool.pytest.ini_options] pythonpath = ["."]` and `tchiko` is not editable-installed in `.venv` (or `.venv/bin/pytest` omits CWD from `sys.path`).
- Running `.venv/bin/python -m pytest` adds CWD to `sys.path` and collects cleanly.

### 3.3 Core 11 Suites (Combined Run)
Command: `.venv/bin/python -m pytest -v` on the 11 suites listed in `ORIGINAL_REQUEST.md`:
`test_antigravity_fast_execution.py`, `test_live_direct_action.py`, `test_live_mode.py`, `test_live_mode_speed.py`, `test_live_mode_enhancements.py`, `test_live_config.py`, `test_desktop_agent.py`, `test_noca_live.py`, `test_conversation.py`, `test_voice_engine.py`, `test_gtk_responsiveness.py`
- **Result:** **201 passed, 1 failed**, 2 deprecation warnings (`Gdk.Screen.get_width/get_height` in `tchiko/desktop_agent.py:187-188`), 6 subtests passed, in **27.85s**.
- **Failure:** `tests/test_voice_engine.py::TestUtteranceGenerationHooks::test_scheduled_partial_keeps_the_generation_of_its_audio` (AssertionError: `done.wait(2.0)` returned `False` at `tests/test_voice_engine.py:524`).
- **Mutation:** `antigravity.yaml` was overwritten to `mode: supervised` (`5887b8b8...`) during this run (restored via `git checkout -- antigravity.yaml`).

### 3.4 Complete Per-File Baseline (All 41 `tests/test_*.py` Modules)
Each file was run standalone via `.venv/bin/python -m pytest -q <file>` with `antigravity.yaml` SHA-256 checked before/after (and restored if mutated):

| Test File | Result | `antigravity.yaml` | Notes |
|---|---|---|---|
| `tests/test_agent_loop.py` | 8 passed (0.03s) | Clean | |
| `tests/test_antigravity_fast_execution.py` | 12 passed (0.25s) | **MUTATED** | Overwrites `antigravity.yaml` |
| `tests/test_app_icon.py` | 6 passed (0.18s) | Clean | |
| `tests/test_brain.py` | 5 passed (0.47s) | **MUTATED** | Overwrites `antigravity.yaml` |
| `tests/test_chat_sessions.py` | 2 passed (0.02s) | Clean | |
| `tests/test_config_disk_merge.py` | 1 passed (0.11s) | **MUTATED** | Overwrites `antigravity.yaml` |
| `tests/test_conversation.py` | 20 passed (0.17s) | **MUTATED** | Overwrites `antigravity.yaml` |
| `tests/test_desktop_agent.py` | 12 passed (1.82s) | Clean | |
| `tests/test_desktop_smoke_cli.py` | 1 passed (0.08s) | Clean | |
| `tests/test_engine_and_tools.py` | 12 passed (6.08s) | Clean | |
| `tests/test_env_store.py` | 55 passed, 3 subtests (2.17s) | **MUTATED** | Overwrites `antigravity.yaml` |
| `tests/test_experiences.py` | 12 passed (2.15s) | Clean | |
| `tests/test_gemini_speech.py` | 4 passed (0.03s) | Clean | |
| `tests/test_ghost_edge_peek.py` | 8 passed (0.09s) | **MUTATED** | Overwrites `antigravity.yaml` |
| `tests/test_gtk_responsiveness.py` | 8 passed, 6 subtests (0.96s) | Clean | Patches `ANTIGRAVITY_YAML_PATH` |
| `tests/test_landing_canonical.py` | 2 passed (0.03s) | Clean | |
| `tests/test_live_config.py` | 3 passed (0.02s) | Clean | |
| `tests/test_live_direct_action.py` | 19 passed (0.42s) | **MUTATED** | Overwrites `antigravity.yaml` |
| `tests/test_live_mode_enhancements.py` | 19 passed, 2 warnings (0.52s) | **MUTATED** | Overwrites `antigravity.yaml` |
| `tests/test_live_mode.py` | 17 passed (3.24s) | Clean | |
| `tests/test_live_mode_speed.py` | 39 passed (2.63s) | **MUTATED** | Overwrites `antigravity.yaml` |
| `tests/test_live_monitor.py` | **1 failed, 35 passed** (11.33s) | Clean (restores) | Explicitly backs up & restores `antigravity.yaml` |
| `tests/test_live_upgrade.py` | **1 failed, 50 passed**, 1 warn (8.46s) | **MUTATED** | Overwrites `antigravity.yaml` |
| `tests/test_maintainer_self_test.py` | **1 failed, 1 passed** (0.05s) | Clean | |
| `tests/test_noca_live.py` | 21 passed (10.38s) | **MUTATED** | Overwrites `antigravity.yaml` |
| `tests/test_optional_backends_degrade.py` | 3 passed (0.14s) | Clean | |
| `tests/test_rc_live_ui.py` | 2 passed (1.16s) | Clean | |
| `tests/test_rc_playwright_smoke.py` | **1 failed** (0.36s) | Clean | |
| `tests/test_rc_pwa.py` | 3 passed (0.44s) | Clean | |
| `tests/test_remote_crypto.py` | 5 passed (0.04s) | Clean | |
| `tests/test_remote_e2e.py` | 3 passed (1.21s) | Clean | |
| `tests/test_remote_experiences.py` | 3 passed (0.64s) | Clean | |
| `tests/test_remote_qr.py` | 6 passed, 1 skipped (0.05s) | Clean | |
| `tests/test_remote_sigil.py` | 3 passed (0.68s) | Clean | |
| `tests/test_remote_tunnel.py` | **1 failed, 9 passed** (0.44s) | **MUTATED** | Overwrites `antigravity.yaml` |
| `tests/test_security_and_enhancements.py` | 13 passed (0.63s) | Clean | |
| `tests/test_settings_caret_restore.py` | 3 passed (0.08s) | Clean | |
| `tests/test_stabilization_hardening.py` | **1 failed, 9 passed** (0.71s) | Clean | |
| `tests/test_supervised_rbac_approval.py` | 2 passed (0.07s) | **MUTATED** | Overwrites `antigravity.yaml` |
| `tests/test_vllm_backend.py` | 5 passed (0.64s) | Clean | |
| `tests/test_voice_engine.py` | **1 failed, 31 passed** (7.23s) | **MUTATED** | Overwrites `antigravity.yaml` |

**Totals (41 files):** **501 passed, 7 failed, 1 skipped** across per-file runs (**34/41 files passed 100%**).

### 3.5 Verified Root Causes for All 7 Baseline Failures
1. **`tests/test_voice_engine.py::TestUtteranceGenerationHooks::test_scheduled_partial_keeps_the_generation_of_its_audio`** (`tests/test_voice_engine.py:524`)
   - **Root cause:** Earlier test `test_live_lfm3_audio_tts_stt_and_humanized_flow` (`tests/test_voice_engine.py:393`) calls real `self.engine.transcribe_wav(wav)` against offline local endpoints (`127.0.0.1:8002/8001/8099/8000`), triggering `store_probe_failure("stt", url, cooldown_sec=10.0)` in `tchiko/model_probe_cache.py`. Because `test_voice_engine.py` never calls `invalidate_model_probe_cache()`, `has_live_stt_candidate()` returns `False` at `tchiko/voice_engine.py:1693` and `_schedule_partial_transcript` exits early before running the mocked `transcribe_live`.
   - **Standalone verification:** `.venv/bin/python -m pytest -v tests/test_voice_engine.py -k test_scheduled_partial_keeps_the_generation_of_its_audio` → **PASSED in 0.05s**.
2. **`tests/test_live_monitor.py::TestLiveRequirementProbe::test_unreachable_speech_and_vision_servers_show_down`** (`tests/test_live_monitor.py:244`)
   - **Root cause:** Environment-dependent host state. Test sets `vlm_base_url = "http://127.0.0.1:1"` and expects `"down"`, but `_vlm_status` (`tchiko/live_monitor.py:882`) falls back to `_ollama_vision_status`, which finds live Ollama on `http://127.0.0.1:11434/api/tags` serving `lfm3-vl:2b` and returns `STATE_FALLBACK` (`"fallback"`).
3. **`tests/test_live_upgrade.py::TestSileroFallbackAndTtsClone::test_energy_fallback_scores_speech_above_silence`** (`tests/test_live_upgrade.py:486`)
   - **Root cause:** Environment-dependent host state. Test expects `SileroVAD().backend == "energy"`, but `models/silero_vad.onnx` (2,204,103 bytes) and `onnxruntime` are present on this host, so `SileroVAD()` loads `silero-onnx`.
4. **`tests/test_remote_tunnel.py::TestCloudflareTunnelManager::test_named_tunnel_without_token_reports_error`** (`tests/test_remote_tunnel.py:138`)
   - **Root cause:** Environment-dependent host state. Test pops `CLOUDFLARE_TUNNEL_TOKEN`, `TCHIKO_CF_TUNNEL_TOKEN`, and `TUNNEL_TOKEN` from `os.environ`, but `resolve_tunnel_token()` (`tchiko/remote/tunnel.py:110`) also reads `stored_or_env("cloudflare_tunnel_token")` from `config/environment.sqlite`, which has a stored token on this host (`cf_token_present: True`), causing `mgr.start(..., mode="named", token="")` to return `state == "starting"` instead of `"error"`.
5. **`tests/test_maintainer_self_test.py::TestMaintainerSelfTest::test_run_self_test_does_not_escalate_supervised_permissions`** (`tests/test_maintainer_self_test.py:78` / `main.py:83`)
   - **Root cause:** `main.run_self_test()` calls `ConfigManager()`, whose `__init__(self, config_path: Path = CONFIG_PATH)` binds the default `CONFIG_PATH` at import time (`tchiko/config_manager.py`). Patching `tchiko.config_manager.CONFIG_PATH` after import does not redirect `ConfigManager()`, so it loads the uncommitted `config/settings.json` (which currently has `approve_all_system_permissions: true`), failing `assert cfg.requires_manual_review(...)` at `main.py:83`.
6. **`tests/test_stabilization_hardening.py::TestStabilizationHardening::test_fresh_and_tracked_config_use_supervised_policy`** (`tests/test_stabilization_hardening.py:93`)
   - **Root cause:** Asserts tracked `config/settings.json` has `approve_all_system_permissions == False`, whereas the active uncommitted `config/settings.json` has `approve_all_system_permissions: true`.
7. **`tests/test_rc_playwright_smoke.py::TestRcPlaywrightSmoke::test_rc_shell_loads_without_console_errors`** (`tests/test_rc_playwright_smoke.py:47`)
   - **Root cause:** Missing Playwright browser binary at `/home/level-78/.cache/ms-playwright/chromium_headless_shell-1259/chrome-headless-shell-linux64/chrome-headless-shell`.

---

## 4. `antigravity.yaml` Mutation Audit

- **Original baseline (before tests):**
  - `sha256`: `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`
  - `mode: autonomous`, `approve_all_system_permissions: true`, `tool_execution_policy: always-proceed`, `sandbox_mode: false`, `non_workspace_file_access: allow`, `internet_access_policy: allow`.
- **Mutated state observed after core pytest run:**
  - `sha256`: `5887b8b822cbf38a7808909bcc7df298ee4ca58d51b1284f5531901cfe8a881e`
  - `mode: supervised`, `approve_all_system_permissions: false`, `tool_execution_policy: request-review`, `sandbox_mode: true`, `non_workspace_file_access: ask`, `internet_access_policy: ask`.
- **Why it happens:** `ConfigManager.__init__` / `save()` calls `_sync_antigravity_yaml()` (`tchiko/config_manager.py:1046-1082`), which always writes to the module-global `ANTIGRAVITY_YAML_PATH = PROJECT_ROOT / "antigravity.yaml"`, even when `config_path` is a temporary directory (`Path(tmp.name) / "settings.json"`). Fresh temporary configs default to `supervised_permissions_template()`, overwriting the repo's `antigravity.yaml`!
- **All 14 mutating test files:**
  1. `tests/test_antigravity_fast_execution.py`
  2. `tests/test_brain.py`
  3. `tests/test_config_disk_merge.py`
  4. `tests/test_conversation.py`
  5. `tests/test_env_store.py`
  6. `tests/test_ghost_edge_peek.py`
  7. `tests/test_live_direct_action.py`
  8. `tests/test_live_mode_enhancements.py`
  9. `tests/test_live_mode_speed.py`
  10. `tests/test_live_upgrade.py`
  11. `tests/test_noca_live.py`
  12. `tests/test_remote_tunnel.py`
  13. `tests/test_supervised_rbac_approval.py`
  14. `tests/test_voice_engine.py`
  *(Note: `tests/test_live_monitor.py` also hits `_sync_antigravity_yaml`, but explicitly backs up and restores `antigravity.yaml` in `try/finally` / `tearDown`; `tests/test_gtk_responsiveness.py` patches `config_manager.ANTIGRAVITY_YAML_PATH`.)*
- **Current status:** `antigravity.yaml` was restored via `git checkout -- antigravity.yaml` and verified clean (`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).
