# Original User Request

## Initial Request — 2026-12-26T07:55:26Z

Perform a full codebase and workflow audit of Tchiko Assistant with primary focus on **Live Mode**, maximizing end-to-end execution speed from the moment the user speaks a command (audio capture → STT transcription) through direct dispatch to the Antigravity agent (bypassing classification, NOCA, briefing, and follow-up layers by default so the agent immediately takes the order and executes, while preserving briefs/follow-ups when requested and keeping all safety guardrails and `VirtualRedCursor` behavior intact).

Working directory: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`
Integrity mode: demo (do not copy code from existing open-source projects for core logic)

## Current Context & Uncommitted State
- The repository already contains active uncommitted work from prior sessions, including warm persistent Antigravity execution (`tchiko/antigravity_runtime.py` using `agy --input-format stream-json --output-format stream-json --disable-slash-commands --effort low`), Live Mode pre-warming, `silent_actions`, NOCA probe caching, and `VirtualRedCursor` enforcement during Live Mode. Preserve all of those improvements unless replacing them with a strictly faster, verified equivalent.
- `google-antigravity` Python SDK is optional and not installed in `.venv`; the active local runtime is `agy` CLI 1.6.4 (`/home/level-78/.local/bin/agy`).
- Existing `antigravity.yaml` is intentionally `mode: autonomous` with `tool_execution_policy: always-proceed` — do not leave it overwritten by test runs.
- Existing verification resources in `tests/` include:
  - `tests/test_antigravity_fast_execution.py`
  - `tests/test_live_direct_action.py`
  - `tests/test_live_mode.py`
  - `tests/test_live_mode_speed.py`
  - `tests/test_live_mode_enhancements.py`
  - `tests/test_live_config.py`
  - `tests/test_desktop_agent.py`
  - `tests/test_noca_live.py`
  - `tests/test_conversation.py`
  - `tests/test_voice_engine.py`
  - `tests/test_gtk_responsiveness.py`

## Requirements

### R1. Whole-codebase & Live Mode latency audit
Audit the full application codebase and end-to-end workflows (prioritizing `tchiko/live_mode.py`, `main.py`, `tchiko/noca_live.py`, `tchiko/voice_engine.py`, `tchiko/remote/service.py`, `tchiko/streaming_stt.py`, `tchiko/gemini_speech.py`, `tchiko/agent_engine.py`, and `tchiko/antigravity_runtime.py`). Produce a concise bottleneck report ranking every remaining latency source (with measured or code-backed estimates) across: (a) mic/VAD/STT audio-to-text, (b) transcript-to-agent dispatch, (c) agent execution, and (d) GTK/UI and Remote Control handoffs.

### R2. Fastest STT-to-text pipeline
Optimize the path from spoken user input to finalized transcript text without sacrificing accuracy or safety: minimize avoidable waits in VAD cutoff, coalescing, partial/final transcription dispatch, HTTP/WebSocket connection setup/reuse, probe/backoff overhead, and thread/lock contention on the STT path.

### R3. Direct-execute STT → Antigravity fast path (optional brief/follow-up)
In both desktop Live Mode (`main.py`, `tchiko/live_mode.py`, `tchiko/voice_engine.py`, `tchiko/noca_live.py`) and Remote Control Live Mode (`tchiko/remote/service.py`):
- Keep instant voice controls (`stop talking`, `stop desktop control`, `repeat that`) and deterministic desktop/early-start matches executing immediately with zero LLM delay.
- Send all other completed Live Mode transcripts **directly** to the Antigravity fast path by default so the agent immediately takes the order and executes.
- Skip the LLM talk/task classifier, NOCA handoff, spoken acknowledgements, briefs, and follow-up narration on the default fast path; trigger those layers only when the user explicitly asks for a brief/follow-up/status explanation or explicitly enables NOCA / non-silent mode in settings.
- Preserve ability for users to request follow-ups or status briefs on demand without slowing down default command execution.

### R4. Preserve production safety, `VirtualRedCursor`, and clean rollback
- Keep destructive-action verbal confirmation, kill-switch/barge-in, stale-turn suppression, capability/RBAC enforcement, and `VirtualRedCursor` pointer preservation intact across desktop and Remote Control Live Mode.
- Do not break existing non-Live-Mode chat workflows or leave `antigravity.yaml` mutated.
- Keep all changes clean, focused, rollback-safe, and covered by unit/integration tests.

## Acceptance Criteria

### Benchmarks & Performance Evidence
- [ ] A reproducible benchmark script (no external GPU servers required for mocked/local STT & routing stages; real `agy` timings when available) measures **before vs. after** latency for:
  - End-of-speech / transcript arrival → Antigravity dispatch (must be `<5ms` p95 on mocked/direct path, with zero HTTP classifier calls and zero NOCA probe calls on the default path)
  - STT dispatch pipeline overhead (mocked server round-trip including connection/probe handling, showing zero redundant `/v1/models` probes on warm sessions)
  - Warm vs. cold Antigravity turn execution (TTFT and completion time on the local host using `agy` when reachable)
- [ ] A written audit report summarizes every bottleneck found, which ones were fixed, measured before/after numbers, and any remaining external/hardware-bound limits (e.g., cloud RTT, Wayland pointer restore).

### Routing & Behavioral Correctness
- [ ] Unit/integration tests verify that in default Live Mode (both desktop `main.py` and Remote Control `tchiko/remote/service.py`):
  - Instant voice controls and deterministic desktop commands execute without invoking Antigravity or any classifier.
  - Unmatched spoken commands bypass `classify_voice_turn` (LLM call) and `try_noca_live_command` and go directly to the Antigravity fast path.
  - Commands explicitly asking for a brief/follow-up or status update, or runs with NOCA explicitly enabled, still reach the brief/follow-up/NOCA path as designed.
  - Destructive-action confirmation, stale-turn cancellation, barge-in, and `VirtualRedCursor` (`should_use_virtual_red_cursor`, `preserve_system_pointer`, instant drag hop) all remain enforced.

### Regression & Code Quality
- [ ] `py_compile` passes cleanly for every added or modified Python file.
- [ ] Existing Live Mode, direct-action, speed, `VirtualRedCursor`, `desktop_agent`, `antigravity_fast_execution`, `noca_live`, and `conversation` test suites pass (any pre-existing environment-dependent test failures documented explicitly with root cause and standalone result — never silently skipped or weakened).
- [ ] `antigravity.yaml` remains in `mode: autonomous` / `tool_execution_policy: always-proceed` (not left overwritten by test execution).
- [ ] No existing tests are weakened or deleted to make the suite pass.
