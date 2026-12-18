# Backend Services & Processing Pipelines

- **Last Updated**: 2026-12-18 14:52:00 +04

## Purpose & Scope

Agent dispatch, tool execution, experiences learning, chat/memory, desktop automation, voice, watchdog, and RC message bridging.

## Directory & Key File Map

| Module | Responsibility |
| :----- | :------------- |
| `tchiko/agent_engine.py` | 5-tier router; Antigravity SDK flag `HAS_ANTIGRAVITY_SDK`; Gemini/Ollama/vLLM; XML tool tags |
| `tchiko/agent_loop.py` | `ResilientAgentLoop`: Do-Observe-Recover-Verify, parallel read-only batches, rollback hooks |
| `tchiko/conversation.py` | Casual chat, anaphora, `<ask_user>` / `ClarificationRequest` |
| `tchiko/system_tools.py` | Sandboxed `run_shell_command`, file tools, doctors, k8s/logs/pkg, `redact_secrets` |
| `tchiko/brain.py`, `tchiko/brain_view.py` | Long-term knowledge consolidation UI + storage (`config/brain_*.json` gitignored) |
| `tchiko/experiences.py` | Registry, AST validation, maturity lifecycle, run/rollback |
| `tchiko/chat_sessions.py` | SQLite sessions + optional `mem0ai` embeddings |
| `tchiko/skills_loader.py` | YAML-frontmatter skills from `skills/` |
| `tchiko/desktop_agent.py`, `ui_grounding.py`, `screen_stream.py` | AT-SPI2, PipeWire capture, input injection |
| `tchiko/voice_engine.py` | Ollama audio / vLLM STT-TTS, wake word, barge-in |
| `tchiko/live_mode.py` | Hands-free loop tying voice + screen + engine |
| `tchiko/watchdog.py` | Resource thresholds + `journalctl -f` anomaly push to UI/RC |
| `tchiko/remote/service.py` | WS dispatch: prompt, approvals, experiences_*, config patches |
| `tchiko/desktop_mcp.py` | FastMCP server entry (`tchiko-desktop-mcp` script) |

## Pipeline Summary

1. **Ingress**: `process_prompt_async()` (`agent_engine.py`) — worker thread, concurrency capped (semaphore).
2. **Policy**: `ConfigManager.is_command_allowed()` / `is_path_allowed()` before mutating toolkit calls.
3. **Execution**: `LinuxSystemToolkit` + `ExperienceRegistry.run_experience()` + optional `DesktopVisionAgent`.
4. **Streaming**: `on_token`, `on_thought`, `on_tool_call` callbacks; RC maps to WS message types (`04-api-data-and-contracts.md`).

## External Dependencies (runtime)

- `/bin/bash`, optional `bwrap`/`firejail`
- `agy` CLI when `use_agy_cli_fallback` enabled
- `google.antigravity` when optional SDK installed
- `ollama` HTTP, `journalctl`, GStreamer/PipeWire stack for vision/voice on desktop

## Error Handling

- Tool results use `ToolResult.ok` / structured markdown output (`system_tools.py`).
- RC sends `error`, `approval_needed`, `clarification_needed` frames (`tchiko/remote/service.py`).
- Audit append-only `config/audit_log.jsonl` on shell/file mutations when configured.

## Tests Touching Backend

- `tests/test_engine_and_tools.py`, `tests/test_stabilization_hardening.py`, `tests/test_experiences.py`, `tests/test_remote_*.py`, `tests/test_voice_engine.py`, `tests/test_vllm_backend.py`.

## Known Gaps vs Roadmap

`IMPROVEMENTS.md` documents aspirational work (native JSON tool calling, full SSE streaming, transaction ledger `/undo`, expanded Docker/systemd toolkit) — not all implemented; see `07-completeness-gaps.md`.