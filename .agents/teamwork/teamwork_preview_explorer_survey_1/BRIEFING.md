# BRIEFING — 2026-12-26T07:56:37Z

## Mission
Audit STT, audio capture, VAD, Desktop Live Mode (`voice_engine`, `streaming_stt`, `gemini_speech`, `live_mode`, `main.py`, `silero_vad`, `model_probe_cache`, `benchmarks/`, config files), and uncommitted diffs to produce `survey_report.md` and `handoff.md`.

## 🔒 My Identity
- Archetype: Teamwork Explorer (Survey Explorer 1)
- Roles: Read-only investigation, synthesis
- Working directory: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_explorer_survey_1`
- Original parent: `410c015f-dcd1-43eb-9955-8a0c566e047b`
- Milestone: Codebase & Latency Survey (Live Mode / STT)

## 🔒 Key Constraints
- Read-only investigation — do NOT modify any repository files
- Write deliverables (`progress.md`, `survey_report.md`, `handoff.md`, `BRIEFING.md`) only in own working directory
- Catalog all active uncommitted improvements so none are lost

## Current Parent
- Conversation ID: `410c015f-dcd1-43eb-9955-8a0c566e047b`
- Updated: 2026-12-26T07:59:00Z

## Investigation State
- **Explored paths**: `tchiko/voice_engine.py`, `tchiko/streaming_stt.py`, `tchiko/gemini_speech.py`, `tchiko/silero_vad.py`, `tchiko/model_probe_cache.py`, `tchiko/live_mode.py`, `tchiko/live_config.py`, `tchiko/live_upgrade.py`, `tchiko/early_start.py`, `tchiko/live_action_timer.py`, `tchiko/tts_runtime.py`, `tchiko/config_manager.py`, `tchiko/noca_live.py`, `tchiko/live_guardrails.py`, `tchiko/assistant_window.py`, `tchiko/ghost_widget.py`, `main.py`, `config.py`, `config/settings.json`, `benchmarks/bench_voice_latency.py`, `benchmarks/run_learning_benchmark.py`, `run_tchiko.sh`, `tests/test_live_mode_speed.py`, `tests/test_live_direct_action.py`
- **Key findings**: Cataloged 14 concrete latency bottlenecks across routing (`classify_voice_turn` LLM call + uncached `_find_vllm_models()`, GTK `GLib.idle_add` hop before `process_prompt_async`, `config_manager.py` `command_path: "noca"` default mismatch) and STT/VAD/coalescing (`UtteranceTurnCoalescer` 250–1550 ms hold on unmatched tasks/talk, `_adaptive_silence_chunks` / `SileroVAD.end_of_turn` 240–520 ms wait, zero HTTP/WS connection reuse, `transcribe_realtime` full-timeout stall on unrecognized event kinds, `transcribe_live` clearing all STT cache/backoffs on failure, uncached `tts_runtime.probe_tts_models`, `sherpa_onnx` reload per call, `_stt_sem(1)` drop). Cataloged all uncommitted improvements across 14 files.
- **Unexplored areas**: Remote Control (`tchiko/remote/service.py`) and deep Antigravity runtime internals (`tchiko/antigravity_runtime.py`, `tchiko/agent_engine.py`) outside Survey Explorer 1 scope.

## Key Decisions Made
- Delivered full feature inventory, ranked bottlenecks, uncommitted diff catalog, benchmark inventory, and interface contracts in `survey_report.md`.
- Kept all repository files untouched (read-only).

## Artifact Index
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_explorer_survey_1/DISPATCH.md` — Dispatch log
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_explorer_survey_1/progress.md` — Liveness heartbeat
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_explorer_survey_1/survey_report.md` — Complete Survey Explorer 1 technical report
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_explorer_survey_1/handoff.md` — Final 5-component handoff report
