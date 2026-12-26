# BRIEFING — 2026-12-26T13:47:00Z

## Mission
Catalog all Live Mode bottlenecks, implemented M1–M3 optimizations (before vs after with exact `file:line` evidence), remaining external/hardware-bound limits, `benchmarks/bench_voice_latency.py` conventions, and recommend the exact structure for `docs/LIVE_MODE_LATENCY_AUDIT.md`.

## 🔒 My Identity
- Archetype: explorer (`teamwork_preview_explorer`)
- Roles: investigation, synthesis
- Working directory: /home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m4_1
- Original parent: 524f8352-8d2b-4f9e-918d-ff3ab8dcc03d
- Milestone: M4

## 🔒 Key Constraints
- Read-only investigation — do NOT implement or edit repo files
- Write only to `.agents/teamwork/explorer_m4_1/`
- Verify every `file:line` directly in current code
- Keep `antigravity.yaml` untouched

## Current Parent
- Conversation ID: 524f8352-8d2b-4f9e-918d-ff3ab8dcc03d
- Updated: 2026-12-26T13:47:00Z

## Investigation State
- **Explored paths**:
  - Domain (a): `tchiko/voice_engine.py`, `tchiko/streaming_stt.py`, `tchiko/silero_vad.py`, `tchiko/gemini_speech.py`, `tchiko/model_probe_cache.py`, `tchiko/tts_runtime.py`, `tchiko/live_models.py`, `config.py`
  - Domain (b): `main.py`, `tchiko/live_config.py`, `tchiko/noca_live.py`, `tchiko/early_start.py`, `tchiko/live_guardrails.py`, `tchiko/config_manager.py`
  - Domain (c): `tchiko/antigravity_runtime.py`, `tchiko/agent_engine.py`, `tchiko/conversation.py`, `tchiko/brain.py`
  - Domain (d): `tchiko/assistant_window.py`, `tchiko/live_mode.py`, `tchiko/live_upgrade.py`, `tchiko/remote/service.py`, `tchiko/desktop_agent.py`, `tchiko/virtual_cursor.py`, `tchiko/screen_stream.py`, `tchiko/live_action_timer.py`
  - Benchmarks/Docs/Tests: `benchmarks/bench_voice_latency.py`, `docs/LIVE_MODE.md`, `tests/e2e_live/test_tier{1,2,3,4}*.py` (F16/T3-19/T4-10), M1–M3 handoffs for before-baseline cross-check.
- **Key findings**:
  - Cataloged 22+ concrete bottlenecks fixed across M1–M3 with verified current `file:line` and before/after latency deltas.
  - Cataloged 10 external/hardware-bound limits across PipeWire/ALSA, Silero VAD cutoff, local/cloud STT/TTS/VLM inference, `agy` CLI TTFT/model inference, Wayland GDK pointer query & XDG ScreenCast D-Bus portal, and RC WebSocket/AES-GCM network RTT.
  - Captured `benchmarks/bench_voice_latency.py` conventions + F16/T3-19/T4-10 JSON/audit invariants (`dispatch_p95_ms < 5.0`, `classifier_calls == 0`, `noca_probe_calls == 0`, `warm_models_probes == 0`, `cold_ms`/`warm_ms`, no `TBD`/`TODO`/`FIXME`).
- **Unexplored areas**: None within M4 scope.

## Key Decisions Made
- Synthesized every M1–M3 fix into a 4-domain before/after table + external limits table + exact section-by-section outline for `docs/LIVE_MODE_LATENCY_AUDIT.md`.

## Artifact Index
- `.agents/teamwork/explorer_m4_1/DISPATCH.md` — Dispatch context
- `.agents/teamwork/explorer_m4_1/BRIEFING.md` — Working memory
- `.agents/teamwork/explorer_m4_1/progress.md` — Liveness heartbeat
- `.agents/teamwork/explorer_m4_1/handoff.md` — Final 5-component investigation report
