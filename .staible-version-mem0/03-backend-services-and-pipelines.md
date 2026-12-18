# Backend Services & Processing Pipelines

- **Last Updated**: 2026-12-18 05:11:22 +04

## Purpose & Scope
Documents the core backend runtime: 5-tier agent engine, resilient XML/native tool execution loop, Linux sysadmin toolkit, self-learning experiences pipeline, SQLite/Mem0 chat sessions, AT-SPI2/PipeWire desktop vision agent, live voice engine, and proactive watchdog.

## Directory & Key File Map
| Path | Responsibility | Key Entrypoints / Symbols |
| :--- | :------------- | :------------------------ |
| `tchiko/agent_engine.py` | 5-tier prompt router, up to 4 concurrent tasks, `agy`/SDK/Gemini/Ollama backends, XML & native tool parser | `TchikoAgentEngine`, `process_prompt_async()`, `_handle_prompt()`, `_try_external_llm_with_tools()` |
| `tchiko/agent_loop.py` | Do->Observe->Recover->Verify loop, tag repair, failure classifier, parallel RO batching, auto-rollback | `ResilientAgentLoop`, `FailureClassifier`, `LoopTrace`, `KNOWN_TOOL_TAGS` |
| `tchiko/conversation.py` | Casual chat detection, anaphora (`run it`), pre-flight ambiguity gating, `<ask_user>` parsing | `ConversationAnalyzer`, `PendingTask`, `ClarificationRequest` |
| `tchiko/system_tools.py` | Sandboxed bash exec, `/proc` telemetry, file/grep/patch tools, snapshot/rollback ledger, IDE & sysadmin doctors, screen vision, pkg mgr | `LinuxSystemToolkit`, `PackageManager`, `ToolResult`, `redact_secrets()` |
| `tchiko/experiences.py` | AST-validated self-learned Python tools, maturity lifecycle, hybrid retrieval, episode distillation | `ExperienceRegistry`, `ExperienceValidator`, `Experience` |
| `tchiko/chat_sessions.py` | SQLite chat session & per-session semantic memory store (`mem0ai` + Ollama embeddings fallback) | `PerSessionMem0Store`, `ChatSession` |
| `tchiko/skills_loader.py` | Loads & matches YAML-frontmatter Markdown runbooks from `skills/` | `SkillsLoader`, `Skill` |
| `tchiko/desktop_agent.py` | 3-tier desktop automation (instant/URL launch, AT-SPI2, PipeWire/portal vision + `uinput`/`xdotool`) | `DesktopVisionAgent`, `DesktopInputController`, `DesktopActionRecorder` |
| `tchiko/screen_stream.py` | Persistent Wayland ScreenCast Portal -> GStreamer `pipewiresrc` -> JPEG RAM buffer | `LiveScreenStream`, `compute_frame_diff()` |
| `tchiko/ui_grounding.py` | AT-SPI2 active window & interactive widget tree extraction | `DesktopUITree`, `UIElement` |
| `tchiko/voice_engine.py` | Live `pw-record`/`arecord` VAD + barge-in, Ollama `lfm3-audio:2b` STT/TTS, humanized ack/progress/done | `TchikoVoiceEngine`, `VOICE_CHOICES` |
| `tchiko/watchdog.py` | Periodic host resource/systemd/TLS monitor + `journalctl -f` real-time error watcher | `SystemWatchdog` |

## Wiring & Dependencies
- **Upstream callers**: `main.py`, `tchiko/assistant_window.py`, `tchiko/remote/service.py`, `tchiko/experiences_view.py`.
- **Downstream dependencies**: `/bin/bash`, `bwrap`/`firejail` (optional), `ollama` HTTP API (`127.0.0.1:11434`), Gemini REST API, `agy` CLI, `journalctl`, `pw-record`/`pw-play`, `xdotool`/`/dev/uinput`, XDG Desktop Portal D-Bus, GStreamer, AT-SPI2.
- **Configuration / Env vars**: `config/settings.json` (`agent`, `permissions`, `learning`, `voice`, `desktop_control`), `OLLAMA_HOST`, `GEMINI_API_KEY`.

## Runtime, Commands & Log Locations
- **Self-test**: `python3 main.py --self-test`
- **Doctor CLI**: `make doctor`
- **Tests**: `python3 -m unittest discover -s tests -v`
- **Logs**: stdout/stderr (`logs/tchiko.log`), `config/audit_log.jsonl`

## Known Fragile Areas / Notes
- All critical/high backend hardening items from Iteration 0/1 have been resolved and verified with regression tests in `tests/test_stabilization_hardening.py`:
  - Tier 5 `<ask_user>` passes `id=clar.id` and `context=clar.context` to `PendingTask`.
  - `_TX_ID_RE` matches both `tx-` and `tx_` IDs; `ResilientAgentLoop` handles `k8s`, `logs`, `pkg`, `screen`, `desktop` cleanly.
  - `LinuxSystemToolkit` enforces path/command policies on `list_directory`, `grep_files`, `launch_application` and uses `shlex.quote()`.
  - `PerSessionMem0Store.get_messages()` returns the latest N messages in chronological order under WAL + foreign-key mode.
  - `ExperienceRegistry` supports multi-step rollback, direct/aliased subprocess AST checks, escaped titles, full-history curve accumulation, and `unsubscribe()`.
  - `LiveScreenStream` & `DesktopVisionAgent` use thread-safe `ctx.acquire()` D-Bus waiting, cached `get_screen_size()`, and complete `xdotool`/`ydotool` handlers.
  - `TchikoVoiceEngine` exits cleanly on recorder EOF, avoids re-entrant config saves, and reaps terminated audio players.
