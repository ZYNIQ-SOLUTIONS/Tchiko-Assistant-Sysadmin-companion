# Project: Tchiko Assistant — Live Mode Latency Audit & Direct-Execute Fast Path

## Architecture
Tchiko Assistant is a GTK3 + Python Linux companion and autonomous sysadmin agent (`main.py`, `tchiko/`). In Live Mode, audio flows from PipeWire/ALSA mic capture (`pw-record`/`arecord`) through `SileroVAD` and `TchikoVoiceEngine` to STT (`streaming_stt.py` `/v1/realtime` or `/v1/audio/transcriptions`, `sherpa_onnx`, `gemini_speech`, or vLLM/Ollama fallback), then through instant controls / guardrails / deterministic desktop matching, and into `TchikoAgentEngine` (`WarmAgySession` CLI `agy --input-format stream-json --output-format stream-json --disable-slash-commands --effort low`) or `DesktopVisionAgent` (`VirtualRedCursor` + `/dev/uinput`/`ydotool`/`xdotool`). Remote Control (`tchiko/remote/service.py`) mirrors this pipeline over an E2EE WebSocket bridge.

### Uncommitted Baseline Improvements to Preserve
The working tree already contains active uncommitted improvements across 26 tracked files and 4 untracked files (`tchiko/antigravity_runtime.py`, `tests/test_antigravity_fast_execution.py`, `tests/test_live_direct_action.py`, `tests/test_gtk_responsiveness.py`) that MUST be preserved or superseded only by strictly faster, verified equivalents:
- `tchiko/antigravity_runtime.py`: `WarmAgySession`, `WarmSdkAgent`, effort resolution (`low`), `prewarm_async()`.
- `tchiko/live_config.py`: `silent_actions_enabled()` (default `True`), `should_speak_live_action()`, `should_speak_casual_talk()`, `should_use_virtual_red_cursor()`.
- `tchiko/model_probe_cache.py`: Thread-safe model list cache and negative-probe cooldown backoff (`10s`).
- `tchiko/noca_live.py`: Mtime-cached `_settings_command_path()` and TTL-cached `probe_noca_runtime()` (`60s`/`15s`).
- `tchiko/gemini_speech.py`: Mtime-cached speech path and circuit-breaker backoff (`15s`/`60s`).
- `tchiko/silero_vad.py` & `config.py`: Single-thread non-spinning Silero ONNX (`intra_op=1`, `inter_op=1`, `allow_spinning="0"`), `OPENBLAS_NUM_THREADS=1`, `TCHIKO_LIVE_GEMINI_SPEECH="0"`.
- `tchiko/live_mode.py`, `tchiko/live_upgrade.py`, `main.py`, `tchiko/remote/service.py`: Background start/stop, `on_warm_agent`, `silent_actions` enforcement, `VirtualRedCursor` enforcement (`preserve_system_pointer`, instant `0.0s` drag hop).
- `antigravity.yaml`: Currently `mode: autonomous`, `tool_execution_policy: always-proceed` (SHA-256 `57f14a94...`). Must remain unmodified after all test runs.

## Code Layout
- `main.py` — Desktop application entrypoint (`TchikoApplication`), hotkey/tray, Live Mode transcript router.
- `config.py`, `antigravity.yaml`, `config/settings.json` — Environment defaults, Antigravity policy, persisted user settings.
- `tchiko/` — Core package (58 `.py` files):
  - Audio/VAD/STT/TTS: `voice_engine.py`, `streaming_stt.py`, `silero_vad.py`, `gemini_speech.py`, `tts_runtime.py`, `model_probe_cache.py`.
  - Live Mode & Safety: `live_mode.py`, `live_config.py`, `live_upgrade.py`, `live_guardrails.py`, `live_action_timer.py`, `live_monitor.py`, `live_router.py`, `live_telemetry.py`, `live_verify.py`, `live_reflection.py`, `early_start.py`, `noca_live.py`.
  - Agent & Config: `antigravity_runtime.py`, `agent_engine.py`, `agent_loop.py`, `conversation.py`, `chat_sessions.py`, `config_manager.py`, `system_tools.py`, `experiences.py`, `brain.py`, `env_store.py`, `skills_loader.py`, `watchdog.py`.
  - Desktop & UI: `desktop_agent.py`, `virtual_cursor.py`, `screen_stream.py`, `vision_ring.py`, `vlm_runtime.py`, `ui_grounding.py`, `action_schema.py`, `semantic_memory.py`, `desktop_mcp.py`, `assistant_window.py`, `ghost_widget.py`, `settings_window.py`, `brain_view.py`, `experiences_view.py`, `env_window.py`, `ui_theme.py`, `svg_ghost_renderer.py`, `mood_names.py`.
  - Remote Control: `tchiko/remote/{service,server,crypto,sigil,qr,tunnel,pair_window,__init__}.py`.
- `benchmarks/` — `bench_voice_latency.py`, `run_learning_benchmark.py`, and new `bench_live_mode_e2e.py`.
- `docs/` — Documentation & new `LIVE_MODE_LATENCY_AUDIT.md`.
- `tests/` — 41 Python unit/integration suites + 3 `tests/rc/` assets + new `conftest.py` and E2E suites.

## Feature Inventory
Every feature discovered in the Phase 0 Survey (Explorers 1, 2, 3) is assigned to a milestone below:

| # | Feature | Description | Milestone | Source |
|---|---------|-------------|-----------|--------|
| F1 | Hands-Free Mic Capture & Adaptive VAD | 20ms PCM capture (`pw-record`/`arecord`), Silero ONNX + RMS/ZCR VAD, onset guard, adaptive silence cutoff | M1 | Survey 1 |
| F2 | Barge-In & Self-Echo Suppression | `BargeInDetector` TTS abort (`<15ms`), post-speak echo guard, `_is_self_echo` | M1 | Survey 1 |
| F3 | Streaming & Fallback STT Pipeline | `streaming_stt` (`/v1/realtime` WS, `/v1/audio/transcriptions`), `sherpa_onnx`, `gemini_speech`, vLLM/Ollama fallback, `model_probe_cache` | M1 | Survey 1 |
| F4 | Mid-Utterance Partial STT & Early-Start | 480ms partial probes (`should_probe_partial`), `EarlyStartController` 2-agreeing-partial execution & settlement | M1 | Survey 1 |
| F5 | Wake-Word & Utterance Turn Coalescing | `wake_word_only` gate, `UtteranceTurnCoalescer`, `is_complete_actionable_live_transcript`, direct-execute bypass | M1 | Survey 1 |
| F6 | Streaming PCM TTS & Probe Caching | `VoiceStreamSession`, `tts_runtime` CosyVoice/Kokoro/Omni/Ollama probe caching & negative backoff | M1 | Survey 1 |
| F7 | Persistent Warm Antigravity Execution | `WarmAgySession` (`agy` stream-json) & `WarmSdkAgent`, lock-safe prewarm without duplicate cold spawn | M2 | Survey 2 |
| F8 | Live Mode Direct-Execute Agent Path | `TchikoAgentEngine` `live_direct` fast path skipping `ConversationAnalyzer`/Turn-1 bloat unless brief/follow-up requested | M2 | Survey 2, 3 |
| F9 | Config Defaults, Opt-In NOCA & YAML Isolation | Reconcile `command_path="current"` default; isolate `ConfigManager._sync_antigravity_yaml()` & `tests/conftest.py` | M2 | Survey 1, 2, 3 |
| F10 | Instant Voice Controls & Deterministic Desktop Match | `<1ms` `detect_instant_voice_control` (`mute_speech`, `stop_desktop`, `repeat_last`) & `matched_live_desktop_command` | M3 | Survey 1, 2 |
| F11 | Desktop Live Mode Direct-Execute & Off-GTK Dispatch | Bypass `classify_voice_turn`/NOCA by default; dispatch `process_prompt_async` off GTK thread; overlap warm agent startup | M3 | Survey 1, 2 |
| F12 | Remote Control Live Mode Direct-Execute & Parity | Bypass `classify_voice_turn`/NOCA by default in `remote/service.py`; preserve optional brief/follow-up/NOCA | M3 | Survey 2 |
| F13 | Live Safety Guardrails & RC Guardrail Parity | `VerbalConfirmGate`, `KillSwitch`, `CorrectionWindow`, stale-turn suppression, RBAC across Desktop & RC Live Mode | M3 | Survey 2 |
| F14 | `VirtualRedCursor` & Pointer Preservation | `should_use_virtual_red_cursor`, `preserve_system_pointer`, instant `0.0s` drag hop, fast pointer query/restore | M3 | Survey 1, 2 |
| F15 | Non-Live-Mode Chat & GTK UI Responsiveness | Preserve Tiers 1-5 chat, `ConversationAnalyzer`, `PendingTask`, `casual_chat`, and gate hidden `_tick_avatars` | M2 / M3 | Survey 3 |
| F16 | Reproducible Latency Benchmark & Written Audit Report | Offline/mocked STT + routing `<5ms` + probe cache + real `agy` warm/cold benchmark & `docs/LIVE_MODE_LATENCY_AUDIT.md` | M4 | Survey 1, 2 |

## Milestones

| # | Name | Scope & Exclusive Write Ownership | Dependencies | Status |
|---|------|-----------------------------------|--------------|--------|
| M1 | STT, VAD, Coalescing & Probe Cache Optimization | Optimize R2 audio/VAD/STT/TTS-probe latency (`tchiko/voice_engine.py`, `tchiko/streaming_stt.py`, `tchiko/silero_vad.py`, `tchiko/gemini_speech.py`, `tchiko/model_probe_cache.py`, `tchiko/tts_runtime.py`, `tests/test_voice_engine.py`, `tests/test_gemini_speech.py`). | none | DONE (Wave 1 Gate PASS: 91 unit + 72 E2E F01-F06 passed, Auditor CLEAN) |
| M2 | Antigravity Warm Execution, Agent Fast Path & Config Isolation | Fix `WarmAgySession` prewarm/turn lock contention, add `live_direct` fast path in `TchikoAgentEngine` & brief/follow-up detection in `live_config.py`, align `command_path="current"`, isolate `_sync_antigravity_yaml` (`tchiko/antigravity_runtime.py`, `tchiko/agent_engine.py`, `tchiko/config_manager.py`, `tchiko/noca_live.py`, `tchiko/live_config.py`, `tests/conftest.py`, `tests/test_antigravity_fast_execution.py`, `tests/test_live_config.py`). | none | DONE (Wave 1 Gate PASS: 118 unit + 36 E2E F07-F09 passed, Auditor CLEAN) |
| M3 | Desktop & RC Live Mode Fast Dispatch, Guardrails & Cursor/GTK | Direct-execute STT->Antigravity fast path in `main.py` and `tchiko/remote/service.py` (with optional brief/follow-up/NOCA), off-GTK dispatch, RC `live_guardrails` parity, `live_mode.py` prewarm order, `desktop_agent.py` pointer restore optimization, `assistant_window.py` `_tick_avatars` visibility guard (`main.py`, `tchiko/live_mode.py`, `tchiko/live_upgrade.py`, `tchiko/remote/service.py`, `tchiko/desktop_agent.py`, `tchiko/assistant_window.py`, `tchiko/virtual_cursor.py`, `tchiko/noca_live.py`, `tchiko/config_manager.py`, `tchiko/agent_engine.py`, `tests/e2e_live/conftest.py`, `tests/test_live_direct_action.py`, `tests/test_live_mode_enhancements.py`, `tests/test_remote_live_fast_path.py`). | M1, M2 | DONE (Gate 11 PASS: 14 unit suites `307 passed, 37 subtests`, 208/208 F01-F15 E2E, 5/5 61/61 F10-F14+t4_09, `f11_02` `p95=0.039ms`, 0 leaked threads, Auditor CLEAN) |
| M4 | Reproducible Benchmark & Audit Report | Deliver `benchmarks/bench_live_mode_e2e.py` and `docs/LIVE_MODE_LATENCY_AUDIT.md` with measured before/after metrics, `<5ms` p95 dispatch proof, zero classifier/probe verification, warm vs cold `agy` numbers, and external/hardware bounds. | M1, M2, M3 | BLOCKED: M4 Gate 1 FAIL (`challenger_m4_1` REQUEST_CHANGES: `CHAT_DB_PATH` isolation & `_LocalMockSttServer` thread leak; M4 Iter 2 in progress) |
| M5 | Final Milestone: E2E Tiers 1-4 Pass & Tier 5 Hardening | Wait for `TEST_READY.md`, pass 100% of E2E Tiers 1-4 sequentially, run Tier 5 adversarial coverage hardening (2 Challengers), verify full regression suite, `py_compile`, and clean `antigravity.yaml`. | M4, E2E Track | PLANNED |
| E2E | E2E Testing Track (Parallel) | Opaque-box, requirement-driven 4-tier E2E test suite (`TEST_INFRA.md`, `tests/e2e_live/`, `TEST_READY.md`) covering F1-F16 & R1-R4. | none | DONE (222 tests ready; `TEST_READY.md` published) |

## Interface Contracts

### M1 (`voice_engine.py`, `streaming_stt.py`, `model_probe_cache.py`) ↔ M3 (`main.py`, `remote/service.py`)
- `TchikoVoiceEngine.set_direct_execute_mode(enabled: bool) -> None` (or config-backed check `direct_execute_enabled(config.data)`): when True in Live Mode, `UtteranceTurnCoalescer` flushes completed utterances immediately (`0ms` timer wait) unless `wake_word_only` bare wake phrase is pending or a genuine mid-sentence pause/continuation marker is present.
- `streaming_stt.transcribe_live(...)` & `probe_models(...)`: never wipes healthy/backed-off entries globally on transient errors; uses targeted `store_probe_failure("stt", base_url)` and HTTP keep-alive / persistent WS reuse; `transcribe_realtime` breaks immediately on clean WS close/EOF without losing `final`.
- `model_probe_cache`: `_find_vllm_models()` and `tts_runtime.probe_tts_models()` honor `get_cached_models` / `is_probe_in_backoff` / `store_probe_failure`.

### M2 (`live_config.py`, `antigravity_runtime.py`, `agent_engine.py`, `config_manager.py`) ↔ M3 (`main.py`, `remote/service.py`)
- `live_config.should_use_direct_live_fast_path(config_data, transcript="") -> bool`:
  - Returns `False` if NOCA is explicitly active (`noca_experiment_enabled()`) or if `transcript` explicitly requests a brief, follow-up, status explanation, or conversational chat (e.g., `"give me a brief"`, `"explain"`, `"follow up"`, `"status update"`, `"let's chat"`, `"talk to me"`), or if user explicitly disables direct fast path (`live_mode.direct_execute == False`).
  - Returns `True` by default for Live Mode commands so unmatched transcripts bypass `classify_voice_turn` and `try_noca_live_command`.
- `live_config.wants_live_brief_or_followup(transcript: str) -> bool`: helper detecting explicit brief / follow-up / explanation requests so caller can opt into spoken brief / follow-up narration even when `silent_actions` is True.
- `TchikoAgentEngine.process_prompt_async(prompt, ..., *, live_direct: bool = False)`:
  - Default `live_direct=False` preserves 100% of existing non-Live-Mode chat behavior (`ConversationAnalyzer`, `PendingTask`, `casual_chat`, full Turn-1 brief).
  - When `live_direct=True`: skips `ConversationAnalyzer.analyze` (no `casual_chat` 1.5s engine spawn or `needs_clarification` stall), keeps Turn-1 context brief lean, and routes straight to warm Antigravity execution (`WarmAgySession` / `WarmSdkAgent` / fallback).
- `WarmAgySession`: `prewarm_async` does not cause `try_run_turn` to immediately return `"busy"` and duplicate a cold `agy -p` spawn; `try_run_turn` waits briefly (e.g., up to `init_timeout_sec` or uses an init event) for an already-warming session to become ready, or initializes once under a startup lock.
- `ConfigManager._sync_antigravity_yaml()`: only writes `PROJECT_ROOT / "antigravity.yaml"` when `self.config_path.resolve() == CONFIG_PATH.resolve()` (or when `ANTIGRAVITY_YAML_PATH` was explicitly patched away from `PROJECT_ROOT / "antigravity.yaml"`).
