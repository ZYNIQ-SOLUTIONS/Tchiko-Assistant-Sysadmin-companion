# 4-Tier Opaque-Box E2E Test Specification — Tchiko Assistant Live Mode & Direct-Execute Fast Path

- **Spec Author**: Spec Miner E2E (`.agents/teamwork/spec_miner_e2e`)
- **Authoritative Sources**:
  - `.agents/teamwork/ORIGINAL_REQUEST.md` (Requirements **R1–R4** & Acceptance Criteria)
  - `PROJECT.md` (Feature Inventory **F1–F16**, Code Layout, Uncommitted Baseline, Interface Contracts)
  - Public entry points & configuration schemas verified in `main.py`, `config.py`, `antigravity.yaml`, `tchiko/live_mode.py`, `tchiko/voice_engine.py`, `tchiko/streaming_stt.py`, `tchiko/silero_vad.py`, `tchiko/gemini_speech.py`, `tchiko/model_probe_cache.py`, `tchiko/tts_runtime.py`, `tchiko/early_start.py`, `tchiko/live_upgrade.py`, `tchiko/live_config.py`, `tchiko/live_guardrails.py`, `tchiko/live_verify.py`, `tchiko/antigravity_runtime.py`, `tchiko/agent_engine.py`, `tchiko/noca_live.py`, `tchiko/config_manager.py`, `tchiko/desktop_agent.py`, `tchiko/virtual_cursor.py`, `tchiko/assistant_window.py`, `tchiko/remote/service.py`.
- **Target Deliverables for `teamwork_preview_test_writer`**:
  - `TEST_INFRA.md` (at project root)
  - `tests/e2e_live/conftest.py`
  - `tests/e2e_live/test_tier1_features.py` (96 test cases, 6 per feature F1–F16)
  - `tests/e2e_live/test_tier2_boundaries.py` (96 test cases, 6 per feature F1–F16)
  - `tests/e2e_live/test_tier3_pairwise.py` (20 pairwise cross-feature test cases)
  - `tests/e2e_live/test_tier4_scenarios.py` (10 end-to-end real-world scenarios)
  - `TEST_READY.md` (at project root)
- **Total Specified Test Cases**: **222** (`96 + 96 + 20 + 10`; minimum required `>= 184`).

---

## 1. Verified Public Entry Points & Configuration Schema Inventory

Every test in `tests/e2e_live/` is **requirement-driven and opaque-box**: tests interact exclusively through public entry points, config files/schemas, subprocesses, local HTTP/WS endpoints, and observable callbacks/outputs, never reaching into private business-logic internals beyond fixture wiring or spying on boundary calls (`classify_voice_turn`, `try_noca_live_command`, `/v1/models`).

| Module | Public Entry Points / Classes / Functions | Key Config Keys / Env Vars |
|---|---|---|
| `main.py` | `TchikoApplication`, `run_self_test()`, `run_desktop_smoke()`, `run_remote_headless()`, `main()`, `TchikoApplication.toggle_live_mode()`, `_on_voice_transcript(transcript, utterance_gen, session)`, `_on_agent_response_done(...)`, `_on_tchiko_response_ready(...)`, `quit()` | CLI flags `--self-test`, `--smoke-desktop`, `--validate-config`, `--remote`, `--rc-port`, `--rc-no-tls` |
| `config.py` | `PROJECT_ROOT`, `TCHIKO_LIVE_GEMINI_SPEECH`, `set_defaults()`, `get_env()`, `set_env()`, `copy_env()` | `OPENBLAS_NUM_THREADS="1"`, `TCHIKO_LIVE_GEMINI_SPEECH="0"`, `GDK_BACKEND`, `DISPLAY` |
| `tchiko/config_manager.py` | `ConfigManager(config_path)`, `DEFAULT_SETTINGS`, `PROJECT_ROOT`, `CONFIG_PATH`, `ANTIGRAVITY_YAML_PATH`, `VALID_TOOL_POLICIES`, `VALID_ACCESS_POLICIES`, `supervised_permissions_template()`, `load()`, `save(notify)`, `validate_config()`, `migrate_config()`, `can_execute_capability()`, `requires_manual_review()`, `is_command_allowed()`, `is_path_allowed()`, `set_all_permissions()`, `vllm_base_urls()`, `ollama_base_urls()`, `vllm_api_key()`, `local_backend_preference()` | `live_mode.{enabled, early_start, silent_actions, vision_fps, telemetry, command_path}`, `voice.{enabled, backend, speech_path, stt_model, stt_runtime, stt_base_url, speaches_url, sherpa_model_dir, tts_model, ack_tts_model, tts_base_url, vllm_tts_base_url, wake_word_only, barge_in, speak_acknowledgements, speak_progress, speak_completions, vad_sensitivity, silence_cutoff_ms, turn_combine_ms, incomplete_wait_ms, stream_tts, llm_acks, prefer_tchiko_response_tag}`, `agent.{warm_session, use_antigravity_sdk, use_agy_cli_fallback, thinking_level, live_thinking_level, agy_model, vllm_base_url, vllm_model}`, `desktop_control.{enabled, backend, max_steps, use_atspi_invoke, use_playwright, show_virtual_cursor, virtual_cursor_color}`, `learning.ask_before_ambiguous`, `permissions.*` |
| `tchiko/live_config.py` | `want_live_runtime(data)`, `apply_voice_enabled(data, enabled)`, `silent_actions_enabled(data)`, `should_speak_live_action(data, flag_key)`, `should_speak_casual_talk(data)`, `should_use_virtual_red_cursor(data)`, **M2 contract**: `should_use_direct_live_fast_path(data, transcript="")`, `wants_live_brief_or_followup(transcript)` | `live_mode.silent_actions` (default `True`), `live_mode.direct_execute` (optional opt-out, default `True`), `live_mode.command_path` (target `"current"`), `desktop_control.show_virtual_cursor` |
| `tchiko/live_mode.py` | `LiveModeController(config, voice_engine, desktop_agent, on_state_change, on_warm_agent)`, `start(background, on_started)`, `stop(background)`, `toggle()`, `status_snapshot()`, `subscribe()`, `unsubscribe()`, `on_voice_state_update()`, `on_vision_state_update()`, `on_desktop_control_update()`, `detect_execution_mode(prompt)`, `strip_execution_mode_hint(prompt)` | `live_mode.enabled`, `voice.enabled` |
| `tchiko/voice_engine.py` | `TchikoVoiceEngine(config, on_transcript, on_voice_state)`, `VoiceStreamSession`, `UtteranceTurnCoalescer`, `start_live()`, `stop_live()`, `toggle_live()`, `invalidate_live_session()`, `transcribe_wav()`, `speak()`, `speak_ack()`, `narrate_action()`, `start_stream_session()`, `stop_speaking()`, `classify_voice_turn()`, `stream_casual_reply()`, `generate_start_ack()`, `generate_done_summary()`, `detect_instant_voice_control()`, `matched_live_desktop_command()`, `is_complete_actionable_live_transcript()`, `is_utterance_incomplete()`, `is_bare_wake_phrase()`, `combine_utterance_segments()`, `is_stt_hallucination()`, `has_wake_word()`, `normalize_transcript()`, `prepare_speech_text()`, `split_speech_sentences()`, `pcm16_to_wav_bytes()`, `compute_pcm16_rms()`, `compute_pcm16_zcr()`, `is_voice_like_frame()`, `trim_pcm16_silence()`, **M1 contract**: `set_direct_execute_mode(enabled: bool)` / `direct_execute_enabled` | `voice.*`, `live_mode.*` |
| `tchiko/silero_vad.py` | `SileroVAD(sample_rate, speech_threshold, barge_threshold, min_silence_ms, scorer, onnx_path)`, `BargeInDetector(vad, consecutive_frames)`, `energy_speech_prob()`, `frames_from_pcm()`, `detect_barge_in_sequence()` | `TCHIKO_SILERO_ONNX` |
| `tchiko/streaming_stt.py` | `stt_base_urls()`, `sherpa_model_dir()`, `transcribe_sherpa_onnx()`, `probe_models()`, `has_live_stt_candidate()`, `should_probe_partial()`, `pick_stt_target()`, `transcribe_wav_vllm()`, `transcribe_realtime()`, `transcribe_live()`, `iter_partial_windows()`, `PARTIAL_WINDOW_MS`, `FIRST_PARTIAL_MS` | `TCHIKO_STT_URL`, `TCHIKO_SPEACHES_URL`, `TCHIKO_SHERPA_MODEL_DIR` |
| `tchiko/gemini_speech.py` | `gemini_speech_enabled()`, `gemini_api_key()`, `gemini_speech_ready()`, `gemini_speech_status()`, `is_gemini_speech_in_backoff()`, `reset_gemini_speech_backoff()`, `transcribe_wav()`, `synthesize_wav()` | `TCHIKO_LIVE_GEMINI_SPEECH`, `GEMINI_API_KEY`, `voice.speech_path` |
| `tchiko/model_probe_cache.py` | `get_cached_models(kind, base_url)`, `store_cached_models(kind, base_url, ids)`, `is_probe_in_backoff(kind, base_url)`, `store_probe_failure(kind, base_url, cooldown_sec)`, `clear_probe_failure(kind, base_url)`, `invalidate_model_probe_cache(kind)` | In-memory session cache keyed by `(kind, base_url)` |
| `tchiko/tts_runtime.py` | `tts_base_urls()`, `configured_vllm_tts_url()`, `probe_tts_models()`, `pick_tts_target()`, `synthesize_clone_wav()`, `stream_sentence_wavs()`, `default_voice_sample_path()`, `tts_catalog()` | `TCHIKO_TTS_URL`, `TCHIKO_VOICE_SAMPLE`, `voice.tts_base_url`, `voice.vllm_tts_base_url`, `voice.clone_sample_wav` |
| `tchiko/early_start.py` | `EarlyStartController(launcher, on_reticle, action_runner)`, `classify_early_start(partial)`, `early_start_pair()`, `consider()`, `covers()`, `cancel_fired()`, `wait_for_runner()`, `reset()` | `live_mode.early_start` |
| `tchiko/live_upgrade.py` | `LiveUpgradeRuntime(config, telemetry_path, memory_path, on_reticle)`, `start()`, `stop()`, `begin_utterance()`, `on_speech_onset()`, `on_partial_transcript()`, `finish_utterance()`, `on_final_turn()`, `check_guard()`, `observe_correction()`, `record_outcome()`, `finish_speech_timer()` | `live_mode.vision_fps`, `live_mode.telemetry`, `live_mode.early_start` |
| `tchiko/live_guardrails.py` | `is_destructive_intent()`, `is_verbal_confirmation()`, `is_verbal_denial()`, `is_barge_in_correction()`, `enable_pyautogui_failsafe()`, `KillSwitch`, `VerbalConfirmGate`, `guard_action()`, `bind_kill_hotkey()` | Default confirmation timeout `12.0s`, hotkey `<Super>Escape` |
| `tchiko/live_verify.py` | `CorrectionWindow(window_sec)`, `verify_outcome()`, `visual_diff_signal()`, `CORRECTION_WINDOW_SEC` | `window_sec` clamped `[3.0, 5.0]` |
| `tchiko/antigravity_runtime.py` | `AgyLaunchSpec`, `WarmAgySession`, `WarmSdkAgent`, `build_sdk_config()`, `resolve_thinking_level()`, `resolve_cli_effort()`, `resolve_agy_model()`, `resolve_sdk_thinking_enum()`, `HAS_ANTIGRAVITY_SDK` | `agent.thinking_level`, `agent.live_thinking_level`, `agent.agy_model`, `agent.warm_session` |
| `tchiko/agent_engine.py` | `TchikoAgentEngine(config, toolkit, experiences_dir)`, `process_prompt_async(..., *, live_direct: bool = False)` [M2 contract], `warm_antigravity_session()`, `shutdown()`, `new_session()`, `switch_session()`, `reset_conversation()`, `stop_desktop_control()`, `set_desktop_callbacks()`, `set_tchiko_response_callback()`, `MEMORY_FILE` | `learning.ask_before_ambiguous`, `agent.*`, `live_mode.*` |
| `tchiko/noca_live.py` | `noca_experiment_enabled()`, `probe_noca_runtime()`, `invalidate_noca_probe_cache()`, `try_noca_live_command()`, `NocaTaskOutcome` | `TCHIKO_LIVE_NOCA`, `TCHIKO_NOCA_BIN`, `TCHIKO_NOCA_SANDBOX`, `TCHIKO_NOCA_TASK_TIMEOUT`, `live_mode.command_path` |
| `tchiko/desktop_agent.py` | `DesktopVisionAgent(config, toolkit, on_cursor_event)`, `DesktopInputController`, `DesktopActionRecorder`, `try_smart_app_or_url_launch()`, `try_instant_desktop_action()`, `run_goal()`, `execute_remote_input()`, `arm_live_vision()`, `disarm_live_vision()`, `cancel()`, `confirm_destructive()`, `shutdown()`, `get_screen_size()`, `get_desktop_size()`, `unpack_gdk_pointer_xy()` | `desktop_control.*`, `MACROS_PATH` |
| `tchiko/virtual_cursor.py` | `VirtualRedCursor(is_enabled, color)`, `handle_cursor_event(event, nx, ny, detail)`, `destroy()` | `desktop_control.show_virtual_cursor`, `desktop_control.virtual_cursor_color` |
| `tchiko/assistant_window.py` | `TchikoAssistantWindow`, `submit_inline_prompt(prompt, from_voice)`, `attach_live_mode()`, `_tick_avatars()` | GTK window visibility & stack page (`chat` vs `live`) |
| `tchiko/remote/service.py` | `RemoteControlService`, `PairingSession`, `ActiveClient`, `start()`, `stop()`, `new_pairing_session()`, `revoke_pairing()`, `status_snapshot()`, `attach_live_mode()`, `_public_config()`, `_apply_config_patch()`, `_process_live_voice_utterance()`, `_handle_remote_prompt()` | WSS/WS messages: `live_voice_utterance`, `live_mode_toggle`, `live_stop_control`, `live_tts_interrupt`, `live_screen_input`, `prompt`, `update_config`, `approval_response` |

---

## 2. Test Harness & Isolation Specification (`TEST_INFRA.md` + `tests/e2e_live/conftest.py`)

### 2.1 Zero-Mutation & `antigravity.yaml` Isolation Contract (Critical)
1. **Session-scoped integrity guard (`autouse=True`)**:
   - Before any test runs, record the exact bytes and SHA-256 of `PROJECT_ROOT / "antigravity.yaml"` (expected `mode: autonomous`, `tool_execution_policy: always-proceed`, SHA-256 `57f14a94...`), plus `PROJECT_ROOT / "config" / "settings.json"` if present.
   - At session teardown (and optionally after every test module), assert `PROJECT_ROOT / "antigravity.yaml"` is byte-identical. Fail loudly if mutated.
2. **Per-test filesystem & config isolation (`isolated_tchiko_env` fixture)**:
   - Monkeypatches `tchiko.config_manager.CONFIG_PATH`, `tchiko.config_manager.ANTIGRAVITY_YAML_PATH`, `tchiko.agent_engine.MEMORY_FILE`, `tchiko.desktop_agent.MACROS_PATH`, `tchiko.chat_sessions.CHAT_DB_PATH` (and `tchiko.env_store` store directory via `bind_store_dir(tmp_path)`) to `tmp_path`.
   - Note: `noca_live._settings_command_path()` and `gemini_speech._settings_speech_path()` import `CONFIG_PATH` dynamically from `.config_manager`, so patching `tchiko.config_manager.CONFIG_PATH` + calling `invalidate_noca_probe_cache()`, `reset_gemini_speech_backoff()`, and `invalidate_model_probe_cache()` before and after each test guarantees complete isolation.
   - Sets `TCHIKO_LIVE_GEMINI_SPEECH="0"` and clears `TCHIKO_LIVE_NOCA`, `TCHIKO_STT_URL`, `TCHIKO_TTS_URL`, `VLLM_BASE_URL`, `OPENAI_BASE_URL`, `OLLAMA_HOST`, `GEMINI_API_KEY` unless explicitly set by a test.

### 2.2 Local & Mocked Service Fixtures (Zero External GPU Servers Required)
1. **`mock_stt_tts_server` (local `ThreadingHTTPServer` + RFC6455 WS server on `127.0.0.1:0`)**:
   - Serves:
     - `GET /v1/models` (configurable model list, e.g., `["ibm-granite/granite-speech-5.0-470m-turboctc", "Qwen/Qwen3-0.6B"]`, optional HTTP 500 / timeout / empty list injection).
     - `POST /v1/audio/transcriptions` (parses multipart form, returns configurable JSON `{"text": ...}`, verifies `enable_prefix_caching=true` field).
     - `GET /v1/realtime` (RFC6455 upgrade -> accepts `session.update`, `input_audio_buffer.append`, `input_audio_buffer.commit`; emits configurable `*.partial` frames and `conversation.item.input_audio_transcription.completed` or EOF).
     - `POST /v1/chat/completions` (tracks call count so E2E tests can assert **zero** classifier/chat LLM calls on default Live Mode fast path; supports SSE streaming when testing casual chat).
     - `POST /v1/audio/speech` and `GET /health` (returns 24kHz PCM/RIFF WAV bytes for TTS tests).
   - Exposes `server.requests` list `(method, path, body_preview, headers)` and `server.count(path)` for opaque-box verification (e.g., `/v1/models` count == 1 per warm session; `/v1/chat/completions` count == 0 on default fast path).
2. **`fake_agy_factory` (deterministic NDJSON subprocess stub)**:
   - Implements `Popen`-compatible object (`stdin`, `stdout`, `stderr`, `pid`, `poll()`, `terminate()`, `kill()`, `wait()`).
   - Supports configurable: `init` event with `conversation_id`, `step_update` (`tool` + `agent_response` deltas), `result` (`status: "OK"` or `"ERROR"`), `<tchiko_response tone='warm'>...</tchiko_response>` payloads, `<ask_user>` clarification payloads, `--effort` rejection on first attempt to verify auto-downgrade to `low`, and `init_delay_sec` to simulate warm-vs-cold overlap.
   - Records exact `argv` invocations (`calls: List[List[str]]`) and `stdin` NDJSON prompts (`prompts: List[str]`) so tests verify:
     - `--input-format stream-json --output-format stream-json --disable-slash-commands --effort low`
     - Only **1** process spawned across multi-turn warm conversations (zero duplicate cold spawns during `prewarm_async`).
     - Prompt size / absence of `ConversationAnalyzer` bloat on `live_direct=True`.
3. **`pcm_audio_factory`**:
   - Generates exact 16kHz 16-bit mono PCM frames (`640` bytes / `20ms`):
     - `silence_frames(ms)`: zero/low-RMS (`< 50`) frames.
     - `voice_frames(ms, amp=4000, freq=210)`: sine/harmonic waveform with human voice ZCR (`~0.026`–`0.12`) and RMS (`> 1500`).
     - `impulse_frames(ms)`: high-ZCR (`> 0.7`) non-voice click/keystroke frames to test onset guard & ZCR rejection.
4. **`desktop_live_harness`**:
   - Instantiates isolated `ConfigManager` (with `permissions.approve_all_system_permissions=True` or configurable RBAC), `LinuxSystemToolkit`, `TchikoAgentEngine` (with `agy_bin="/fake/agy"` and patched `WarmAgySession` `popen_factory`, plus `HAS_ANTIGRAVITY_SDK=False` unless SDK test), `TchikoVoiceEngine`, `LiveModeController`, `DesktopVisionAgent` with mocked `_UInputDriver` / `DesktopInputController` recording cursor events (`cursor_events`), pointer queries (`pointer_queries`), pointer restores (`pointer_restores`), and `move_norm` durations (`move_durations`), plus `VirtualRedCursor` in headless-safe mode.
   - Attaches the public Live Mode transcript router (same routing contract as `TchikoApplication._on_voice_transcript`) and spies on `voice_engine.classify_voice_turn` and `noca_live.try_noca_live_command` without replacing them unless verifying spy counts.
5. **`remote_live_harness`**:
   - Starts real `RemoteControlService(host="127.0.0.1", port=0, use_tls=False, ...)` attached to `desktop_live_harness`'s `LiveModeController` and `TchikoVoiceEngine`.
   - Connects a real asyncio WebSocket client performing full ECDH + HKDF + HMAC `pair` or `resume` handshake and AES-256-GCM `SecureChannel` encryption/decryption, capturing all server messages (`live_voice_stage`, `live_voice_transcript`, `chat_user`, `reply_start`, `token`, `reply_complete`, `live_tts_chunk`, `live_tts_done`, `live_tts_stop`, `approval_needed`, `live_input_ack`, `config_updated`).
6. **Gated Optional Markers**:
   - `@pytest.mark.real_agy`: runs only when `shutil.which("agy")` exists AND `os.environ.get("TCHIKO_E2E_REAL_AGY") == "1"` (or benchmark smoke).
   - `@pytest.mark.xvfb`: runs GTK window tests under `DISPLAY` / `xvfb-run` and skips cleanly only when no X display and no `xvfb-run` exist (never silently skipped when `DISPLAY` is set).

---

## 3. Tier 1 — Feature Coverage Specification (96 Test Cases: 6 per Feature F1–F16)

### F1 — Hands-Free Mic Capture & Adaptive VAD (6 cases)
| ID | Scenario / Requirement | Preconditions & Inputs | Expected Observable Behavior |
|---|---|---|---|
| `T1-F01-01` | Speech onset & 400ms pre-speech ring buffer capture | `TchikoVoiceEngine` with fake `pw-record` stdout streaming 400ms silence + 500ms voice PCM (`voice_frames`) + 700ms silence | `_emit_state` transitions `listening` -> `hearing` -> `transcribing` -> `listening`; captured WAV passed to STT includes pre-speech context and active voice frames; `on_speech_onset` fires once. |
| `T1-F01-02` | Silero ONNX single-thread non-spinning initialization | `SileroVAD(onnx_path=...)` with mocked/real `onnxruntime` | `SessionOptions.intra_op_num_threads == 1`, `inter_op_num_threads == 1`, `session.intra_op.allow_spinning == "0"` (or `backend == "energy"` deterministic fallback when ONNX absent). |
| `T1-F01-03` | Adaptive silence cutoff scales with utterance duration | `voice.silence_cutoff_ms = 520`; feed short (`600ms`) vs medium (`2500ms`) vs long (`5000ms`) speech bursts | Short utterance endpoints at `<= 520ms`; long utterance (`> 4500ms`) extends cutoff (`~1.35x`, capped `<= 1800ms`) allowing brief breathing pause without premature split. |
| `T1-F01-04` | Silero `end_of_turn` accelerates cutoff on trailing silence | `SileroVAD(min_silence_ms=360)` with speech followed by `380ms` silence | `end_of_turn(380)` returns `True` and STT worker is dispatched once `speech_chunks >= min_speech_chunks` (`220ms`). |
| `T1-F01-05` | Recorder fallback `pw-record` -> `arecord` | `shutil.which("pw-record")` returns `None`, `shutil.which("arecord")` returns `/usr/bin/arecord` | `start_live()` succeeds, spawns `arecord -q -f S16_LE -r 16000 -c 1 --buffer-time=40000 -t raw -`, and transitions to `listening`. |
| `T1-F01-06` | Silence trimming preserves margin before STT | 16kHz PCM with 1000ms leading silence + 400ms speech + 1000ms trailing silence passed through `trim_pcm16_silence` | Returned PCM retains active speech + `120ms` pad on each side and is strictly shorter than input (`< 50%` original length). |

### F2 — Barge-In & Self-Echo Suppression (6 cases)
| ID | Scenario / Requirement | Preconditions & Inputs | Expected Observable Behavior |
|---|---|---|---|
| `T1-F02-01` | `BargeInDetector` fires after consecutive voice frames | `SileroVAD` + `BargeInDetector(consecutive_frames=3)` while `speaking=True`; feed 3 frames with `speech_prob >= 0.62` | First 2 frames return `False`; 3rd frame returns `True` and resets internal counter. |
| `T1-F02-02` | `stop_speaking()` halts active TTS playback `<15ms` | Active `_PersistentPCMPlayer` + `_active_http_conn` + `VoiceStreamSession`; call `stop_speaking()` | `_speak_epoch` increments, `_is_speaking` becomes `False`, `_playback_rms == 0.0`, active player aborted/closed in `< 15ms` p95. |
| `T1-F02-03` | Live listen loop triggers barge-in during TTS | `voice.barge_in=True`, `_is_speaking=True`, mic emits `120ms` voice frames over playback | `stop_speaking()` called, state emits `hearing` (`"Listening (interrupted)…"`), new utterance captured and transcribed. |
| `T1-F02-04` | Post-speak echo guard suppresses immediate speaker bleed | `stop_speaking()` / TTS ends (`_last_speak_end = now`), `echo_guard_ms=280`; feed frame at `+100ms` | Frame discarded (`pre_buf` cleared, no `hearing` transition) during `280ms` window; voice at `+350ms` is accepted. |
| `T1-F02-05` | `_is_self_echo` drops short transcript matching last TTS tail | `_last_spoken_text = "I checked your disk usage and it is forty percent full."`, `_last_speak_end = now - 0.5`; STT returns `"forty percent full"` | Utterance dropped as self-echo; `on_transcript` is NOT invoked. |
| `T1-F02-06` | `barge_in=False` disables speaker interruption | `voice.barge_in=False`, `_is_speaking=True`, mic receives loud voice frames | `stop_speaking()` is NOT called while TTS is playing. |

### F3 — Streaming & Fallback STT Pipeline (6 cases)
| ID | Scenario / Requirement | Preconditions & Inputs | Expected Observable Behavior |
|---|---|---|---|
| `T1-F03-01` | Local `sherpa-onnx` offline STT takes priority when configured | `voice.sherpa_model_dir` points to existing dir, mocked `sherpa_onnx.transcribe_wav_bytes` returns `"check disk space"` | `transcribe_live()` returns `"check disk space"` with **zero** HTTP requests to `/v1/models` or `/v1/audio/transcriptions`. |
| `T1-F03-02` | vLLM `/v1/audio/transcriptions` with `enable_prefix_caching=true` | `mock_stt_tts_server` serving `ibm-granite/granite-speech-5.0-470m-turboctc`; call `transcribe_live(wav_bytes, cfg)` | `POST /v1/audio/transcriptions` contains `enable_prefix_caching=true` and `model`; returns transcribed text. |
| `T1-F03-03` | `/v1/realtime` WebSocket streaming emits partials & completes on final | `voice.stt_runtime = "realtime"` + `mock_stt_tts_server` WS sending `partial` then `conversation.item.input_audio_transcription.completed` | `on_partial` receives partial text; `transcribe_realtime()` returns final transcript immediately upon completion event without waiting for full timeout. |
| `T1-F03-04` | Warm session probe cache avoids redundant `/v1/models` calls | Call `transcribe_live()` 5 times sequentially on warm session | `mock_stt_tts_server.count("/v1/models") == 1` across all 5 turns; zero repeated model probes. |
| `T1-F03-05` | Targeted probe failure backoff (`10s`) skips dead endpoint fast | Endpoint 1 (`:18002`) fails; Endpoint 2 (`:18001`) succeeds | Endpoint 1 enters `is_probe_in_backoff("stt", url1) == True` without wiping Endpoint 2's cached models; next call resolves in `< 2ms` without hitting `:18002`. |
| `T1-F03-06` | `gemini_speech` remains off by default and degrades cleanly when enabled without key | Default `TCHIKO_LIVE_GEMINI_SPEECH="0"` -> `gemini_speech_enabled() is False`; when `voice.speech_path="gemini"` and no key -> `transcribe_wav()` returns `None` with zero HTTP calls | Zero network calls made when off or missing key; `reset_gemini_speech_backoff()` clears circuit-breaker state. |

### F4 — Mid-Utterance Partial STT & Early-Start (6 cases)
| ID | Scenario / Requirement | Preconditions & Inputs | Expected Observable Behavior |
|---|---|---|---|
| `T1-F04-01` | `should_probe_partial` cadence (`500ms` first, `480ms` periodic, or first silence frame) | Test `(speech_ms=400, silence=0, ms_since=400)` vs `(520, 1, 100)` vs `(1000, 0, 480)` | Returns `False` below `500ms`; `True` on first silence chunk after `>=500ms`; `True` every `480ms` of speech. |
| `T1-F04-02` | `EarlyStartController` requires 2 agreeing partials before launch | `EarlyStartController` with mock `launcher`; feed `"open firefox"` once, then `"open firefox"` second time | 1st partial returns `None` (`launcher` not called); 2nd agreeing partial launches `[".../firefox"]` once and fires `on_reticle`. |
| `T1-F04-03` | Early-start skips duplicate launch on matching final transcript | Early-start fired for `"open firefox"`; final transcript `"Open Firefox and navigate to Facebook"` arrives -> wait: test `"open firefox"` matching `"open firefox"` | `early.covers(final)` returns `True`; final settlement waits for early runner and does NOT spawn a second Firefox process. |
| `T1-F04-04` | Non-matching final cancels fired early-start and executes final | Early-start fired for `"open firefox"`; final transcript is `"open calculator"` | `early.covers("open calculator")` is `False`; `cancel_fired()` stops tracked early process and `"open calculator"` executes. |
| `T1-F04-05` | Destructive partials NEVER early-start | Feed `"rm -rf /tmp/foo"` or `"sudo reboot"` twice to `classify_early_start` / `EarlyStartController` | `classify_early_start` returns `None`; `launcher` and `action_runner` are NEVER called. |
| `T1-F04-06` | `live_mode.early_start=False` or missing `desktop_automation` RBAC disables early-start | `LiveUpgradeRuntime` with `early_start=False` or `capabilities.desktop_automation=False` | `on_partial_transcript` returns `None` and never launches anything. |

### F5 — Wake-Word & Utterance Turn Coalescing (6 cases)
| ID | Scenario / Requirement | Preconditions & Inputs | Expected Observable Behavior |
|---|---|---|---|
| `T1-F05-01` | Bare wake phrase stays awake without firing command | `voice.wake_word_only=True`; STT returns `"Hey Tchiko"`, followed 500ms later by `"check disk space"` | `"Hey Tchiko"` sets `_awake_until`, emits `hearing` (`"Listening for your command…"`), does NOT call `on_transcript`; 2nd segment dispatches `"check disk space"`. |
| `T1-F05-02` | `wake_word_only=True` drops speech outside 20s window without wake word | `wake_word_only=True`, `_awake_until` expired; STT returns `"check disk space"` | Dropped silently; `on_transcript` NOT called. |
| `T1-F05-03` | Complete actionable transcript bypasses coalescer grace timer (`0ms` wait) | `TchikoVoiceEngine` with `direct_execute` active; STT finishes `"check my disk space"` | `is_complete_actionable_live_transcript` is `True`; `on_transcript` fires immediately (`< 50ms`, bypassing `650ms` grace wait). |
| `T1-F05-04` | Incomplete trailing clause waits and merges with continuation | Segment 1 `"open firefox and"`, pause `300ms`, Segment 2 `"go to github"` | Segment 1 held by `UtteranceTurnCoalescer`; merged result `"open firefox and go to github"` flushed once. |
| `T1-F05-05` | Phonetic wake-word normalization (`"Hey Chico"` / `"Hey Tiko"`) | `normalize_transcript("Hey Chico, check port 8000")` | Leading wake phrase stripped -> `"check port 8000"`. |
| `T1-F05-06` | STT hallucination filter rejects noise artifacts | Inputs `"[BLANK_AUDIO]"`, `"(silence)"`, `"Thank you."`, `"Subtitles by XYZ"` | `is_stt_hallucination` returns `True`; `on_transcript` NOT called. |

### F6 — Streaming PCM TTS & Probe Caching (6 cases)
| ID | Scenario / Requirement | Preconditions & Inputs | Expected Observable Behavior |
|---|---|---|---|
| `T1-F06-01` | `VoiceStreamSession` speaks sentence 1 while sentence 2 streams | Feed `"Checking your disk now. "` then `"Everything looks healthy."` into `VoiceStreamSession` | Sentence 1 enqueued & synthesized immediately upon `. ` without waiting for `finish()`; fenced ```` ```bash ... ``` ```` and `<bash>...</bash>` blocks are NOT spoken. |
| `T1-F06-02` | `prepare_speech_text` normalizes markdown, URLs, paths, and units | Input `"### Status\n- **CPU:** `12 ms` on `/var/log/syslog` -> 16 GB RAM https://example.com"` | Output strips markdown/URLs, shortens `/var/log/syslog` to `syslog`, converts `12 ms` -> `12 milliseconds`, `16 GB` -> `16 gigabytes`. |
| `T1-F06-03` | `tts_runtime.pick_tts_target` caches probes & respects negative backoff | Dead `:8003` + live mock TTS server; call `pick_tts_target` 5 times | Dead endpoint backed off cleanly; live endpoint `/v1/models` (or `/health`) probed once per session, zero repeated probes on warm turns. |
| `T1-F06-04` | `synthesize_clone_wav` sends `prompt_wav` / `reference_audio` | Configured `voice.clone_sample_wav` + mock TTS `/v1/audio/speech` returning PCM/WAV | Request payload includes `prompt_wav` & `reference_audio`; returns valid RIFF WAV bytes (`b"RIFF"`). |
| `T1-F06-05` | `tts_runtime` ack model selection (`ack=True` vs `ack=False`) | `ack=True` vs `ack=False` with mock `/v1/models` listing `hexgrad/Kokoro-82M` and `FunAudioLLM/Fun-CosyVoice3-0.5B-2512` | `ack=True` selects `Kokoro-82M`; `ack=False` selects `Fun-CosyVoice3-0.5B-2512`. |
| `T1-F06-06` | `VoiceStreamSession.cancel()` aborts worker immediately | Feed sentence 1, call `cancel()`, then feed sentence 2 | Sentence 2 is ignored; worker terminates cleanly and `spoken_any` reflects only pre-cancel enqueued speech. |

### F7 — Persistent Warm Antigravity Execution (6 cases)
| ID | Scenario / Requirement | Preconditions & Inputs | Expected Observable Behavior |
|---|---|---|---|
| `T1-F07-01` | `WarmAgySession` reuses single persistent process across multiple turns | `WarmAgySession(popen_factory=fake_agy_factory)`; run 3 consecutive `try_run_turn` calls with matching `AgyLaunchSpec` | `popen_factory` called **exactly once**; turn 1 `already_briefed=False`, turns 2–3 `already_briefed=True`; all 3 return `"done"`. |
| `T1-F07-02` | `prewarm_async` followed immediately by `try_run_turn` does NOT fail/duplicate cold spawn | Slow `init_delay_sec=0.15` on fake `agy`; call `prewarm_async(spec)` then `try_run_turn(...)` at `+10ms` | `try_run_turn` waits briefly for the warming session to finish `init` and executes on that same warm process (`popen_factory` called once, outcome `"done"`, not `"busy"`). |
| `T1-F07-03` | `AgyLaunchSpec` emits `--input-format stream-json --output-format stream-json --disable-slash-commands --effort low` | Build spec via `TchikoAgentEngine._build_agy_launch_spec()` with default `live_thinking_level="low"` | `spec.to_cmd()` contains all required flags and `--dangerously-skip-permissions` when permissions approved. |
| `T1-F07-04` | Unsupported `--effort minimal`/`none` auto-downgrades to `low` | Fake `agy` rejects `--effort minimal` on stderr and accepts `--effort low` | `WarmAgySession` retries with `--effort low`, succeeds (`"done"`), and remembers override for subsequent turns. |
| `T1-F07-05` | `resolve_thinking_level` & `resolve_cli_effort` honor `live_thinking_level` | `agent.thinking_level="high"`, `agent.live_thinking_level="low"` | `resolve_thinking_level(cfg, live_mode=True) == "low"`, `live_mode=False == "high"`; `resolve_cli_effort("minimal") == "low"`. |
| `T1-F07-06` | `WarmSdkAgent` reuses persistent SDK agent when fingerprint matches and resets on change | `WarmSdkAgent(agent_factory=fake_sdk_factory)`; 2 turns with same fingerprint, 3rd with different `cwd` | Factory called once for turns 1–2, closed and recreated once on turn 3. |

### F8 — Live Mode Direct-Execute Agent Path (6 cases)
| ID | Scenario / Requirement | Preconditions & Inputs | Expected Observable Behavior |
|---|---|---|---|
| `T1-F08-01` | `live_direct=True` bypasses `ConversationAnalyzer` (`casual_chat` & `needs_clarification` stalls) | `TchikoAgentEngine` with `live_direct=True`, `learning.ask_before_ambiguous=True`; send ambiguous/casual-looking Live Mode command `"check that service"` | `ConversationAnalyzer.analyze` is NOT invoked (or bypassed); no `clarification_needed` stall; command dispatches directly to warm Antigravity (`agy`). |
| `T1-F08-02` | `should_use_direct_live_fast_path(cfg, transcript)` defaults `True` for Live commands | Default `ConfigManager` data + `"restart nginx and check logs"` | Returns `True`. |
| `T1-F08-03` | `wants_live_brief_or_followup(transcript)` & `should_use_direct_live_fast_path` detect explicit brief/follow-up requests | Inputs: `"give me a brief on nginx"`, `"explain what happened"`, `"status update"`, `"let's chat"` | `wants_live_brief_or_followup` returns `True`; `should_use_direct_live_fast_path` returns `False` so brief/follow-up/chat layers handle the turn. |
| `T1-F08-04` | `live_direct=True` keeps Turn-1 context brief lean & silent-action directive | Inspect prompt sent to fake `agy` on Turn 1 with `live_direct=True` and `silent_actions=True` | Prompt includes `[LIVE MODE FAST EXECUTION]` + `[LIVE DESKTOP POINTER]` (when cursor active), omits `<tchiko_response>` tag instruction, and avoids bloated history/Mem0 overhead. |
| `T1-F08-05` | `live_direct=False` (default) preserves full non-Live behavior | Call `engine.process_prompt_async("hi", ...)` without `live_direct=True` | `ConversationAnalyzer.analyze` runs normally and returns `casual_chat` reply without invoking `agy`. |
| `T1-F08-06` | `live_direct=True` respects `detect_execution_mode == "cli"` vs `"mouse"` | Prompt `"check memory via command line"` vs `"click on the settings icon using my mouse"` with `live_direct=True` | `"cli"` adds `[LIVE MODE EXECUTION DIRECTIVE]` CLI-only hint to `agy`; `"mouse"` routes to `DesktopVisionAgent.run_goal` with `VirtualRedCursor`. |

### F9 — Config Defaults, Opt-In NOCA & YAML Isolation (6 cases)
| ID | Scenario / Requirement | Preconditions & Inputs | Expected Observable Behavior |
|---|---|---|---|
| `T1-F09-01` | `DEFAULT_SETTINGS["live_mode"]["command_path"]` is `"current"` (NOCA opt-in) | Fresh `ConfigManager(config_path=tmp_path/"settings.json")` with no env vars | `cfg.data["live_mode"]["command_path"] == "current"`, `noca_experiment_enabled() is False`, `silent_actions_enabled(cfg.data) is True`. |
| `T1-F09-02` | NOCA activates only via explicit setting (`command_path="noca"`) or `TCHIKO_LIVE_NOCA=1` | Set `live_mode.command_path = "noca"` and save to isolated `CONFIG_PATH`, or set `TCHIKO_LIVE_NOCA=1` | `noca_experiment_enabled()` returns `True`. |
| `T1-F09-03` | `ConfigManager` with non-default `config_path` NEVER writes `PROJECT_ROOT / "antigravity.yaml"` | Instantiate `ConfigManager(config_path=tmp_path / "settings.json")`, call `set_all_permissions(False)` and `save()` | `PROJECT_ROOT / "antigravity.yaml"` remains untouched (`mode: autonomous`, `tool_execution_policy: always-proceed`, identical SHA-256). |
| `T1-F09-04` | `probe_noca_runtime()` caches missing (`15s`) and ready (`60s`) states | Mock `noca` CLI in `PATH`; call `probe_noca_runtime()` twice | Subprocess `noca version` / `noca gateway status` invoked only on 1st call; 2nd call hits TTL cache (`0` subprocess calls). |
| `T1-F09-05` | `apply_voice_enabled` & `want_live_runtime` keep `voice.enabled` and `live_mode.enabled` synchronized | Call `apply_voice_enabled(data, True)` then `False` | Both flags toggle together; `want_live_runtime` returns `True` if either flag is `True`. |
| `T1-F09-06` | `main.py --validate-config` and `ConfigManager.validate_config()` validate Live Mode settings | Valid config -> `validate_config() == []`; invalid `tool_execution_policy` -> non-empty error list | Schema validation succeeds cleanly on defaults and catches invalid policy values. |

### F10 — Instant Voice Controls & Deterministic Desktop Match (6 cases)
| ID | Scenario / Requirement | Preconditions & Inputs | Expected Observable Behavior |
|---|---|---|---|
| `T1-F10-01` | `"stop talking"` (`mute_speech`) cancels speech in `<1ms` without invoking Antigravity or classifier | Active TTS stream + desktop Live Mode router; deliver `"stop talking"` | `voice_engine.stop_speaking()` called, active stream cancelled, **0** `agy` calls, **0** `classify_voice_turn` calls, routing `< 1ms`. |
| `T1-F10-02` | `"stop desktop control"` (`stop_desktop`) trips desktop cancel without invoking Antigravity | Active `DesktopVisionAgent`; deliver `"stop desktop control"` | `desktop_agent.cancel()` called (`_cancel_seq` incremented), **0** `agy` calls, **0** `classify_voice_turn` calls. |
| `T1-F10-03` | `"repeat that"` (`repeat_last`) replays `last_spoken_text` without invoking Antigravity | `voice_engine._last_spoken_text = "Disk is 40% used."`; deliver `"repeat that"` | `voice_engine.speak("Disk is 40% used.", ...)` called, **0** `agy` calls, **0** `classify_voice_turn` calls. |
| `T1-F10-04` | Deterministic instant desktop commands (`"scroll down"`, `"new tab"`, `"type hello"`) execute via `DesktopVisionAgent` | Live Mode active + mocked input driver; deliver `"scroll down"` | `matched_live_desktop_command` is `True`; executes via `DesktopVisionAgent.run_goal` with **0** `agy` calls and **0** `classify_voice_turn` calls. |
| `T1-F10-05` | Deterministic smart app/URL launch (`"open firefox and navigate to github"`) launches without Antigravity | `shutil.which("firefox")` mocked; deliver `"open firefox and navigate to github"` | `try_smart_app_or_url_launch` matches; spawns `[firefox, "https://github.com"]` via `run_goal` with **0** `agy` calls and **0** `classify_voice_turn` calls. |
| `T1-F10-06` | Explicit mouse phrasing (`"click on Submit using my mouse"`) bypasses CLI smart-launch and routes to visual `DesktopVisionAgent` | Deliver `"click on Submit using my mouse"` | `detect_execution_mode == "mouse"`, `try_smart_app_or_url_launch` returns `None`, routes to `DesktopVisionAgent.run_goal` with **0** `agy` calls. |

### F11 — Desktop Live Mode Direct-Execute & Off-GTK Dispatch (6 cases)
| ID | Scenario / Requirement | Preconditions & Inputs | Expected Observable Behavior |
|---|---|---|---|
| `T1-F11-01` | Unmatched spoken command bypasses `classify_voice_turn` and `try_noca_live_command` by default | `desktop_live_harness` (default config: `silent_actions=True`, `command_path="current"`, NOCA off); deliver `"check why nginx failed"` | Dispatches directly to `engine.process_prompt_async(..., live_direct=True)` -> `agy`; spy confirms `classify_voice_turn` calls == **0**, `try_noca_live_command` calls == **0**. |
| `T1-F11-02` | Dispatch latency from transcript arrival to `process_prompt_async` is `< 5ms` p95 | Run 50 unmatched transcripts through `desktop_live_harness` transcript router | Measured p95 routing latency `< 5.0ms`; zero HTTP classifier calls; zero NOCA probe calls. |
| `T1-F11-03` | Default `silent_actions=True` suppresses spoken acks, progress narration, and completion speech | Deliver `"list running docker containers"`; fake `agy` emits tool + completion | `speak_ack`, `narrate_action`, and `speak` completion are NOT called (`0` TTS calls), while `agy` executes and bubble/chat receives output. |
| `T1-F11-04` | Explicit brief/follow-up request reaches brief/follow-up speech path even with `silent_actions=True` | Deliver `"give me a brief on disk usage"` or `"explain why the build failed"` | `wants_live_brief_or_followup` is `True`; brief/follow-up path runs and speaks concise summary aloud. |
| `T1-F11-05` | `LiveModeController.start(background=True)` returns immediately and overlaps `on_warm_agent` + vision arming | Slow `arm_live_vision` (`0.25s`) + `on_warm_agent` callback | `start(background=True)` returns in `< 10ms`; `on_warm_agent` is triggered on start and on `_on_speech_onset`; `stop()` during startup cleanly unwinds without leaving vision armed. |
| `T1-F11-06` | `TchikoApplication` / router dispatches `process_prompt_async` off the GTK thread without blocking main loop | Measure main-thread return time of `_on_voice_transcript` while fake `agy` sleeps `0.3s` | `_on_voice_transcript` returns in `< 5ms`; agent execution completes asynchronously on worker thread. |

### F12 — Remote Control Live Mode Direct-Execute & Parity (6 cases)
| ID | Scenario / Requirement | Preconditions & Inputs | Expected Observable Behavior |
|---|---|---|---|
| `T1-F12-01` | RC `live_voice_utterance` unmatched command bypasses `classify_voice_turn` and `try_noca_live_command` by default | `remote_live_harness` (default config); send `{"type": "live_voice_utterance", "utterance_id": "u1", "client_transcript": "check system uptime"}` | `classify_voice_turn` calls == **0**, `try_noca_live_command` calls == **0**; dispatches directly to `engine.process_prompt_async(..., live_direct=True)` and sends `chat_user`, `reply_start`, `reply_complete` over encrypted channel. |
| `T1-F12-02` | RC `live_voice_utterance` instant controls (`"stop talking"`, `"stop desktop control"`, `"repeat that"`) work with zero agent call | Send `"stop talking"`, `"stop desktop control"`, `"repeat that"` over RC WS | Emits `live_tts_stop` / stops desktop control / streams `live_tts_chunk` of `_last_rc_spoken_text`; **0** `process_prompt_async` calls. |
| `T1-F12-03` | RC `live_voice_utterance` with `wav_b64` transcribes via `mock_stt_tts_server` and dispatches directly | Send base64-encoded 16kHz PCM WAV over RC WS | Transcribed via mock STT, emits `live_voice_transcript`, routes directly to Antigravity without classifier/NOCA. |
| `T1-F12-04` | RC `live_voice_utterance` honors explicit brief/follow-up and `silent_actions=False` TTS streaming | Send `"give me a brief on memory usage"` (or patch `silent_actions=False`, `speak_completions=True`) | Streams `live_tts_chunk` + `live_tts_done` to RC client; default silent command sends `live_voice_stage` `idle` with **0** TTS chunks. |
| `T1-F12-05` | RC `live_voice_utterance` with NOCA explicitly enabled (`update_config` `command_path="noca"`) routes via NOCA | Patch `live_mode.command_path="noca"` + mock `noca` CLI; send unmatched utterance | `try_noca_live_command` executes and returns `reply_complete` with NOCA output; Antigravity NOT called twice. |
| `T1-F12-06` | RC `live_mode_toggle` and `update_config` keep `live_mode.enabled`, `voice.enabled`, and `command_path` synced | Send `{"type": "live_mode_toggle", "enabled": true}` then `{"type": "update_config", "patch": {"live_mode": {"silent_actions": false}}}` | Server returns `live_state` + `config_updated` with matching `live_mode` & `voice` flags; `antigravity.yaml` untouched. |

### F13 — Live Safety Guardrails & RC Guardrail Parity (6 cases)
| ID | Scenario / Requirement | Preconditions & Inputs | Expected Observable Behavior |
|---|---|---|---|
| `T1-F13-01` | Destructive command triggers `VerbalConfirmGate` instead of immediate execution (Desktop & RC) | Deliver `"delete /tmp/important.db"` or `"sudo rm -rf /tmp/x"` in Desktop Live Mode and RC Live Mode | `guard_action` returns `"confirm"`, `VerbalConfirmGate.pending` holds intent, spoken/RC confirmation prompt emitted, **0** execution until confirmed. |
| `T1-F13-02` | Verbal confirmation (`"yes"` / `"go ahead"`) executes pending destructive intent once | Pending `"delete /tmp/test"` in `VerbalConfirmGate`; deliver `"yes"` | `resolve("yes") == "confirm"`, `take_confirmed()` returns intent, executes once, and gate clears (`pending is None`). |
| `T1-F13-03` | Verbal denial (`"no"` / `"cancel"`) aborts pending destructive intent | Pending `"reboot now"` in `VerbalConfirmGate`; deliver `"cancel"` | `resolve("cancel") == "deny"`, gate clears, cancelled feedback emitted, **0** execution. |
| `T1-F13-04` | `KillSwitch.trip()` aborts in-flight desktop actions and blocks new actions until `reset()` | Trip `KillSwitch("hotkey")` during `DesktopVisionAgent.run_goal` | `run_goal` returns `ok=False`, `exit_code=130` (`Aborted`), `guard_action` returns `"abort"` until `reset()`. |
| `T1-F13-05` | Barge-in `CorrectionWindow` (`"no, undo"` / `"not that one"`) within 3–5s cancels and flags telemetry | Record outcome `rec_1`; within `2s` deliver `"no, undo"` | `observe_correction` returns `rec_1`, `desktop_agent.cancel()` triggered, telemetry marks `user_correction=True`. |
| `T1-F13-06` | Stale-turn and superseded-session suppression + RC `live_screen_input` RBAC enforcement | (a) Deliver transcript with stale `utterance_gen` or old `session`; (b) Disable `capabilities.desktop_automation` and send RC `live_screen_input` | (a) Stale turn dropped silently (`0` executions); (b) RC returns `live_input_ack` `ok=False` with Settings RBAC message. |

### F14 — `VirtualRedCursor` & Pointer Preservation (6 cases)
| ID | Scenario / Requirement | Preconditions & Inputs | Expected Observable Behavior |
|---|---|---|---|
| `T1-F14-01` | `should_use_virtual_red_cursor` is `True` whenever Live Mode is active | `desktop_control.show_virtual_cursor=False`, `live_mode.enabled=True` | `should_use_virtual_red_cursor(cfg.data) is True`; `LiveModeController.start()` sets `preserve_system_pointer = True` and emits `("show", 0.5, 0.5, "live")`. |
| `T1-F14-02` | `DesktopInputController.execute_action` preserves & restores user system pointer | `preserve_system_pointer=True`, `_query_pointer_norm` returns `(0.2, 0.3)`; execute `{"action": "click", "x": 800, "y": 400}` | Emits `("click", 0.8, 0.4, ...)` to `VirtualRedCursor` and calls `_restore_pointer_silent(0.2, 0.3)` after click. |
| `T1-F14-03` | Instant `0.0s` drag/move hop when `preserve_system_pointer=True` | `uinput` backend with `preserve_system_pointer=True`; execute `move`, `click`, `drag` | `_uinput.move_norm` and `_uinput.drag_norm` receive `duration=0.0` (no slow `0.14s–0.22s` visible system cursor glide). |
| `T1-F14-04` | Pointer query avoids spawning `xdotool` when GDK returns coordinates (and unpacks 2/3/4-tuples) | Test `unpack_gdk_pointer_xy` on `(screen, 100, 200)` and `(100, 200)` plus `execute_action` when GDK returns valid `(x, y)` | `unpack_gdk_pointer_xy` returns `(100.0, 200.0)`; `xdotool getmouselocation` is NOT spawned. |
| `T1-F14-05` | `VirtualRedCursor.handle_cursor_event` handles all events safely in headless mode | Call `handle_cursor_event` for `"show"`, `"move"`, `"click"`, `"right_click"`, `"double_click"`, `"drag"`, `"scroll"`, `"reticle"`, `"hide"` without display | Zero exceptions raised; coordinates clamped to `[0.0, 1.0]`. |
| `T1-F14-06` | `LiveModeController.stop()` restores `preserve_system_pointer` and hides cursor when `show_virtual_cursor=False` | Start Live Mode with `show_virtual_cursor=False`, then `stop()` | `preserve_system_pointer` reverts to `False` and `_emit_cursor("hide", 0.5, 0.5, "")` is emitted. |

### F15 — Non-Live-Mode Chat & GTK UI Responsiveness (6 cases)
| ID | Scenario / Requirement | Preconditions & Inputs | Expected Observable Behavior |
|---|---|---|---|
| `T1-F15-01` | Non-Live slash commands (`/doctor`, `/sysinfo`, `/memory`) execute deterministically | `live_mode.enabled=False`, `voice.enabled=False`; call `engine.process_prompt_async("/sysinfo", ...)` | Tier 1 slash handler completes with host telemetry without invoking `agy` or `ConversationAnalyzer` LLM. |
| `T1-F15-02` | Non-Live `ConversationAnalyzer` casual chat, `PendingTask` clarification, and anaphora preserved | Non-Live engine; send `"hello"` -> casual reply; send ambiguous prompt with `ask_before_ambiguous=True` -> `clarification_needed` + `PendingTask` | Full Tier 1–5 chat flow works identically to pre-optimization baseline. |
| `T1-F15-03` | Non-Live contextual follow-ups (`"remember ..."`, `"cd ..."`, `"retry"`) work | Non-Live engine; `"remember prod ip is 10.0.0.5"` then `"what do you remember"` | Saves note to `MEMORY_FILE` and returns it via `/memory`. |
| `T1-F15-04` | `TchikoApplication` / `TchikoAssistantWindow` `_tick_avatars` skips rendering when window hidden | Mock/headless `TchikoAssistantWindow` with `get_visible() == False` vs `True` (under `@pytest.mark.xvfb` or widget stub) | When hidden/not mapped, `_mini_renderer.step()` and `_update_avatars()` are skipped (zero wasted CPU/Cairo frames). |
| `T1-F15-05` | `LiveModeController.start(background=True)` & `stop(background=True)` never block GTK thread | Time `start(background=True)` and `stop(background=True)` with slow `arm_live_vision` (`0.5s`) and slow `voice_engine.stop_live` (`0.5s`) | Both calls return in `< 15ms` on the caller thread. |
| `T1-F15-06` | `main.py --self-test` and `--smoke-desktop` CLI entry points function cleanly (isolated) | Run `run_self_test()` (with isolated env) / `--validate-config` | Exit code `0`, all 5 `SELF_TEST_STAGES` pass, zero `antigravity.yaml` mutation. |

### F16 — Reproducible Latency Benchmark & Written Audit Report (6 cases)
| ID | Scenario / Requirement | Preconditions & Inputs | Expected Observable Behavior |
|---|---|---|---|
| `T1-F16-01` | `benchmarks/bench_live_mode_e2e.py` exists and runs offline with exit code 0 | Run `.venv/bin/python benchmarks/bench_live_mode_e2e.py --json` (zero external GPU servers) | Exits `0`, emits structured JSON report to stdout/file without requiring vLLM/Ollama/Gemini servers. |
| `T1-F16-02` | Benchmark reports `< 5.0ms` p95 transcript-to-Antigravity dispatch latency | Parse JSON output from `bench_live_mode_e2e.py` | `dispatch_p95_ms < 5.0`, `classifier_calls == 0`, `noca_probe_calls == 0`. |
| `T1-F16-03` | Benchmark measures STT dispatch pipeline overhead & warm-session `/v1/models` probe count | Parse STT section of `bench_live_mode_e2e.py` JSON output | Warm-session `warm_models_probes == 0` (after initial session probe) and reports before-vs-after STT pipeline ms. |
| `T1-F16-04` | Benchmark measures warm vs cold Antigravity execution (mocked or real `agy`) | Run benchmark (fake `agy` in offline mode; real `agy` if `@pytest.mark.real_agy`) | Reports both cold and warm TTFT + completion ms, showing warm session eliminates process startup overhead. |
| `T1-F16-05` | `docs/LIVE_MODE_LATENCY_AUDIT.md` exists and documents all 4 required pipeline stages | Inspect `docs/LIVE_MODE_LATENCY_AUDIT.md` | Covers (a) mic/VAD/STT audio-to-text, (b) transcript-to-agent dispatch, (c) agent execution, (d) GTK/UI and RC handoffs, with before/after measurements and external/hardware bounds. |
| `T1-F16-06` | Benchmark execution never mutates `PROJECT_ROOT/antigravity.yaml` or `config/settings.json` | Record SHA-256 of `antigravity.yaml` before and after running `bench_live_mode_e2e.py` | SHA-256 is identical after benchmark finishes. |

---

## 4. Tier 2 — Boundary & Corner Cases Specification (96 Test Cases: 6 per Feature F1–F16)

### F1 Boundaries (6 cases)
| ID | Boundary / Corner Case | Input / Condition | Expected Behavior |
|---|---|---|---|
| `T2-F01-01` | Empty or half-chunk PCM reads & recorder EOF | Recorder yields `b""` then exits (`returncode=1`), up to 3 restarts | Retries up to 3 times (`restarts < 3`); on 4th failure transitions cleanly to `error` (`"Microphone recorder exited unexpectedly"`), `_active=False`. |
| `T2-F01-02` | Ultra-short noise spike (`< 60ms` / `< 3` onset frames) | 2 voice frames (`40ms`) followed by silence | Rejected by 60ms onset guard; never enters `in_speech` or triggers STT. |
| `T2-F01-03` | High-ZCR non-voice impulse (keyboard click) | 5 frames with high RMS (`3000`) and ZCR `0.78` | `is_voice_like_frame` returns `False` (`zcr > 0.56`); rejected without triggering speech. |
| `T2-F01-04` | Max utterance cap (`14000ms` continuous speech) | Stream `14.5s` of continuous voice frames with 0 silence | Forces endpoint at `max_speech_chunks` (`700` frames) and dispatches STT so audio buffer never grows unbounded. |
| `T2-F01-05` | Extreme `vad_sensitivity` & `silence_cutoff_ms` clamping | `vad_sensitivity=0.01` / `99.0`, `silence_cutoff_ms=10` / `99999` | Clamped safely (`sens in [0.4, 2.5]`, `base_ms in [250, 1800]`, `chunks >= 12`); zero division-by-zero or hang. |
| `T2-F01-06` | `trim_pcm16_silence` on all-silence or tiny (`<= 4` frames) PCM | `b"\x00" * 640 * 3` and `b"\x00" * 640 * 20` | Returns buffer safely without raising `struct.error` or slicing to empty. |

### F2 Boundaries (6 cases)
| ID | Boundary / Corner Case | Input / Condition | Expected Behavior |
|---|---|---|---|
| `T2-F02-01` | Barge-in counter resets on single noisy frame + silence | 2 high-prob frames -> 1 silence frame -> 2 high-prob frames | `BargeInDetector` resets `_hits` on silence frame; does NOT fire false barge-in. |
| `T2-F02-02` | `stop_speaking()` called multiple times concurrently | 5 threads call `stop_speaking()` simultaneously while streaming | Thread-safe, idempotent, zero `BrokenPipeError`/deadlock, `_speak_epoch` advances monotonically. |
| `T2-F02-03` | Echo guard boundary (`echo_guard_ms` clamped `[100, 800]`) | `echo_guard_ms=5` vs `echo_guard_ms=5000` | Clamped to `0.10s` and `0.80s` respectively; never blocks indefinitely. |
| `T2-F02-04` | `_is_self_echo` rejects long (`> 6` words) or stale (`> 2.2s`) user commands | Spoken `"check disk space and list all open ports right now"` at `+0.3s` (`7+` words) | `_is_self_echo` returns `False`; genuine multi-word user command is NOT suppressed. |
| `T2-F02-05` | Odd-byte PCM chunk boundary in `_PersistentPCMPlayer.write_pcm` | Write `3` bytes then `3` bytes | Carries odd trailing byte cleanly so `struct.unpack("<Nh")` never crashes. |
| `T2-F02-06` | `BargeInDetector` with `speaking=False` | Feed 10 high-prob speech frames with `speaking=False` | Always returns `False` and resets `_hits = 0`. |

### F3 Boundaries (6 cases)
| ID | Boundary / Corner Case | Input / Condition | Expected Behavior |
|---|---|---|---|
| `T2-F03-01` | Empty / invalid WAV bytes to `transcribe_live` / `transcribe_wav` | `b""` or `b"not-a-wav"` | Returns `None` gracefully without uncaught exception. |
| `T2-F03-02` | `/v1/realtime` server sends clean close frame (`0x8`) immediately after `partial` | Mock WS sends partial `"open"` then closes (`0x8`) without `completed` frame | `transcribe_realtime()` breaks immediately on EOF/close (does NOT spin for full `12s` timeout) and returns `"open"`. |
| `T2-F03-03` | `/v1/models` returns empty list `{"data": []}` or malformed JSON | Mock server returns `{"data": []}` then `"{bad json"` | `probe_models` returns `[]` and stores targeted failure backoff (`6s`/`10s`); `transcribe_live` returns `None`. |
| `T2-F03-04` | Transient `/v1/audio/transcriptions` error does NOT wipe healthy other endpoints | Endpoint A backed off, Endpoint B healthy; Endpoint B fails once on 503 | Targeted `store_probe_failure("stt", B)` without globally wiping unrelated `"llm"`/`"vision"` caches. |
| `T2-F03-05` | URL normalization edge cases (`host:port/v1`, bare `127.0.0.1:8002`, trailing slashes) | `voice.stt_base_url = "127.0.0.1:8002/v1/"` | Normalized to `"http://127.0.0.1:8002"` without double `/v1/v1`. |
| `T2-F03-06` | `gemini_speech` HTTP 401/403 triggers `60s` auth circuit-breaker | Mock Gemini server returning HTTP 401 with `GEMINI_API_KEY="bad"` | 1st call enters `is_gemini_speech_in_backoff() == True` for `60s`; 2nd call makes **0** HTTP requests. |

### F4 Boundaries (6 cases)
| ID | Boundary / Corner Case | Input / Condition | Expected Behavior |
|---|---|---|---|
| `T2-F04-01` | Incomplete mouse partial (`"click on the"`, `"click settings"`) never early-starts | Feed `"click on the"` x2 and `"click settings using my mouse"` x2 | `classify_early_start` returns `None`; no premature click. |
| `T2-F04-02` | Divergent consecutive partials reset agreement counter | Partial 1 `"open firefox"`, Partial 2 `"open terminal"`, Partial 3 `"open terminal"` | Reset on mismatch; launches `terminal` only after 2nd `"open terminal"`. |
| `T2-F04-03` | Stale partial from older `utterance_gen` after barge-in | `begin_utterance()` advances `gen=1` -> `gen=2`; late partial arrives with `generation=1` | `LiveUpgradeRuntime.on_partial_transcript(..., generation=1)` drops it (`None`), never firing old action. |
| `T2-F04-04` | Out-of-order partial classification arrival | Partial seq 1 classifies slowly, seq 2 arrives and classifies first | Arrival order (`_partial_seq`) prevents slow older partial 1 from overwriting newer partial 2. |
| `T2-F04-05` | Early-start runner failure clears `_fired` so final transcript can retry | `action_runner` returns `ToolResult(ok=False, exit_code=1)` | `_clear_failed_fire` removes key from `_fired`; final transcript retries cleanly. |
| `T2-F04-06` | `EarlyStartController` rejects partial after `stop()` / `KillSwitch.trip()` | Trip `kill` mid-classification before `complete_deferred_launch` | Deferred launch is abandoned; zero process spawn. |

### F5 Boundaries (6 cases)
| ID | Boundary / Corner Case | Input / Condition | Expected Behavior |
|---|---|---|---|
| `T2-F05-01` | Single-word filler (`"um"`, `"wait"`, `"actually"`, `"please"`) held as incomplete | `is_utterance_incomplete("actually.")` | Returns `True`; coalescer waits for continuation. |
| `T2-F05-02` | Delayed older-session transcript arrives while newer session segment buffered | Buffer `session=2` segment, then `add_segment("old", generation=1, session=1)` | Older-session segment (`1 < 2`) is dropped; `session=2` segment stays intact. |
| `T2-F05-03` | Multiple consecutive punctuation / ellipsis (`"open..."` vs `"open firefox."`) | `combine_utterance_segments(["check my disk.", "and ram"])` vs `"check..."` | Trailing single period merged smoothly (`"check my disk and ram"`); ellipsis preserved as incomplete. |
| `T2-F05-04` | Empty / punctuation-only / non-alphanumeric transcript (`"..."`, `"?!?"`, `"   "`) | STT returns `"..."` or `""` | Ignored (`notify_speech_ended_no_text()`), `on_transcript` NOT called. |
| `T2-F05-05` | `UtteranceTurnCoalescer.clear()` cancels pending timer before firing | Add incomplete segment, call `clear()` before wait expires, sleep past wait | `on_flush` is NEVER called. |
| `T2-F05-06` | `notify_speech_started()` pauses timer while user continues talking | Add complete segment, call `notify_speech_started()` before wait expires | Timer cancelled; does NOT flush until speech ends again. |

### F6 Boundaries (6 cases)
| ID | Boundary / Corner Case | Input / Condition | Expected Behavior |
|---|---|---|---|
| `T2-F06-01` | `VoiceStreamSession` caps total spoken characters at `max_spoken_chars` | Feed 1,200 chars of prose with `max_spoken_chars=380` | Stops enqueueing once `_spoken_chars >= 380`; never speaks runaway essay. |
| `T2-F06-02` | Unclosed `<bash>` or ```` ``` ```` code fence does not leak raw commands to TTS | Feed `"Running now. <bash>rm -rf /tmp/a"` or ```` "Here:\n```bash\nls -la" ```` | Commands inside unclosed XML tag or code fence are suppressed from TTS. |
| `T2-F06-03` | Epoch mismatch cancels `VoiceStreamSession` automatically on `feed()` | Start stream at `epoch=1`, call `engine.stop_speaking()` (`epoch=2`), call `stream.feed("Hello.")` | `stream` self-cancels immediately; zero TTS audio produced. |
| `T2-F06-04` | `prepare_speech_text` handles empty string, emojis-only, and long unbroken string | `""`, `"🔥🚀✅"`, `"word " * 100` | Returns `""` for empty/emoji-only; truncates cleanly `<= max_chars + 1` with sentence boundary or `.`. |
| `T2-F06-05` | `split_speech_sentences` splits >150-char clause at natural comma/dash | 240-char single sentence with commas | Split into `<= 150`-char chunks at `, ` / `—` / space boundaries without losing words. |
| `T2-F06-06` | All TTS endpoints offline / non-200 HTTP status | Mock TTS returns 503 on all URLs and `spd-say` absent | `synthesize_clone_wav` returns `None`, `speak()` exits cleanly without raising, `_is_speaking` resets to `False`. |

### F7 Boundaries (6 cases)
| ID | Boundary / Corner Case | Input / Condition | Expected Behavior |
|---|---|---|---|
| `T2-F07-01` | `WarmAgySession` `init` timeout cleans up process group and returns `"failed"` | Fake `agy` hangs without emitting `init` with `init_timeout_sec=0.1` | Kills process group, returns `("failed", ..., 0)`, `is_alive` is `False`. |
| `T2-F07-02` | `WarmAgySession` crash mid-turn (`emitted=1` vs `emitted=0`) | Fake `agy` exits code 1 before emitting activity vs after emitting `text_delta` | Returns `("failed", ..., 0)` before activity (caller falls back to one-shot), `("failed", ..., 1)` after activity (caller reports partial without duplicate run). |
| `T2-F07-03` | `AgyLaunchSpec` incompatibility (`cwd` or `model` or `effort` changed) respawns cleanly | Turn 1 `cwd=/tmp/a`, Turn 2 `cwd=/tmp/b` | `is_compatible` is `False`; terminates old process group and spawns new warm process with `--add-dir /tmp/b`. |
| `T2-F07-04` | Non-JSON stdout noise before `init` or during turn ignored safely | Fake `agy` prints debug banner lines before JSON `init` and malformed JSON mid-stream | Non-JSON lines skipped without crash; `init` and valid NDJSON events processed normally. |
| `T2-F07-05` | `agy` `result` event with `status: "ERROR"` returns `"failed"` with error message | Fake `agy` emits `{"event": "result", "result": {"status": "ERROR", "error": "rate limit"}}` | `try_run_turn` returns `("failed", "rate limit", emitted)`. |
| `T2-F07-06` | `WarmSdkAgent` exception resets agent cleanly and releases `_turn_lock` | Fake SDK `agent.chat` raises `RuntimeError("boom")` | `try_run_turn` returns `(True, "", exc)`, closes agent context, and subsequent turn recovers cleanly. |

### F8 Boundaries (6 cases)
| ID | Boundary / Corner Case | Input / Condition | Expected Behavior |
|---|---|---|---|
| `T2-F08-01` | Empty or whitespace-only prompt with `live_direct=True` | `process_prompt_async("   ", ..., live_direct=True)` | Completes safely without spawning `agy` or raising. |
| `T2-F08-02` | `wants_live_brief_or_followup` does NOT false-positive on normal sysadmin commands | Commands: `"check disk space"`, `"create brief_notes.txt"`, `"explainable"` vs `"give me a brief"`, `"follow up on that"` | Normal commands return `False` (stay on fast path); genuine brief/follow-up requests return `True`. |
| `T2-F08-03` | `live_mode.direct_execute=False` opt-out re-enables full classifier/conversation flow | Set `live_mode.direct_execute=False` in config | `should_use_direct_live_fast_path(cfg.data, "check disk")` returns `False`. |
| `T2-F08-04` | `agy` unavailable + `live_direct=True` falls back cleanly to LLM / direct shell / helpful error | `agy_bin=None`, no external LLM; deliver `"df -h"` vs `"unknown task"` | `"df -h"` executes via Tier 6 direct shell heuristic; unknown prompt completes with informative fallback without crash. |
| `T2-F08-05` | Concurrent `live_direct=True` tasks (`> 1` up to semaphore=4) do not corrupt `_backend_notes` or memory | Launch 3 concurrent `process_prompt_async(..., live_direct=True)` calls | All 3 complete without `RuntimeError` or cross-turn history corruption. |
| `T2-F08-06` | Both `live_direct=True` and `live_direct=False` work on same `TchikoAgentEngine` instance back-to-back | Run Live voice prompt (`live_direct=True`) then typed chat `"hi"` (`live_direct=False`) | Live prompt skips `ConversationAnalyzer`; typed `"hi"` uses `ConversationAnalyzer` casual reply. |

### F9 Boundaries (6 cases)
| ID | Boundary / Corner Case | Input / Condition | Expected Behavior |
|---|---|---|---|
| `T2-F09-01` | Corrupt/truncated `settings.json` falls back to `supervised_permissions_template()` | Write `"{corrupt"` to `tmp_path/settings.json`; instantiate `ConfigManager` | `approve_all_system_permissions == False`, `tool_execution_policy == "request-review"`, `terminal_sandbox == True`. |
| `T2-F09-02` | Legacy `settings.json` missing `live_mode.command_path` migrates cleanly | Load `{"version": "1.0.0", "live_mode": {"enabled": false}}` | `migrate_config()` fills missing sections, keeps `command_path == "current"`, `silent_actions == True`. |
| `T2-F09-03` | `NCHIKO_LIVE_NOCA=0` / `"false"` vs `"1"` / `"true"` overrides settings cleanly | `command_path="current"` + `TCHIKO_LIVE_NOCA="false"` vs `"true"` | `"false"` -> `False`, `"true"` -> `True`. |
| `T2-F09-04` | `NOCA` subprocess cancellation when `should_continue` turns `False` mid-poll | Mock `noca` sleeping; `should_continue` flips `False` after `0.1s` | Kills process group immediately and returns `NocaTaskOutcome(handled=True, reason="live turn superseded")` so caller does NOT re-run in Antigravity. |
| `T2-F09-05` | `NOCA` task entering `awaiting_feedback` / `paused` stops sandbox task safely | Mock `noca task status` returning `{"state": "awaiting_feedback"}` | Calls `noca task stop`, returns `handled=True` with clear approval-not-supported message. |
| `T2-F09-06` | `validate_config()` rejects out-of-range `ghost_widget` & `learning` values | `ghost_widget.size=10`, `opacity=0.05`, `max_loop_steps=99`, `public_url="ftp://bad"` | Returns 4 descriptive validation error strings. |

### F10 Boundaries (6 cases)
| ID | Boundary / Corner Case | Input / Condition | Expected Behavior |
|---|---|---|---|
| `T2-F10-01` | Instant voice controls with polite prefix & trailing punctuation | `"Please stop talking!"`, `"Hands off."`, `"Pardon?"` | Recognized as `mute_speech`, `stop_desktop`, `repeat_last` respectively. |
| `T2-F10-02` | Longer sentence containing `"stop talking"` as substring is NOT misclassified as instant mute | `"Check why chrome stopped talking to localhost"` | `detect_instant_voice_control` returns `None`; routes normally as command. |
| `T2-F10-03` | `"repeat that"` when `last_spoken_text` is empty | `last_spoken_text == ""` | Speaks `"I haven't said anything yet."` cleanly without error. |
| `T2-F10-04` | Typo / alias in browser launch (`"open mozzila and go to youtube"`) | `"open mozzila and go to youtube"` | Normalized to `firefox` + `"https://www.youtube.com"`. |
| `T2-F10-05` | Multi-clause `"open firefox and navigate to facebook and log in"` vs simple `"open firefox and navigate to facebook"` | Check `try_smart_app_or_url_launch` vs full execution | Simple URL launch matches deterministically; `"type hello and press enter"` sets `press_enter=True` and strips suffix. |
| `T2-F10-06` | Unknown app `"open nonexistent_xyz_app"` does not crash smart-launch | `shutil.which("nonexistent_xyz_app")` returns `None` | `try_smart_app_or_url_launch` returns `None`; falls through cleanly to Antigravity fast path. |

### F11 Boundaries (6 cases)
| ID | Boundary / Corner Case | Input / Condition | Expected Behavior |
|---|---|---|---|
| `T2-F11-01` | Rapid `start()` -> `stop()` -> `start()` race on `LiveModeController` | Call `start(background=True)`, `stop(background=True)`, `start(background=True)` within `5ms` | `_arm_token` supersedes stale start/stop; final state matches last call (`active=True`), no orphaned vision stream or mic loop. |
| `T2-F11-02` | Concurrent transcripts: newer turn supersedes older waiting turn | Turn 1 (`gen=1`) and Turn 2 (`gen=2`) arrive; Turn 2 arrives before Turn 1 finishes | `_live_voice_turn` invalidates Turn 1; Turn 1 aborts before running duplicate work. |
| `T2-F11-03` | `_voice_transcript_is_stale` handles `None` and `0` safely vs `gen <= last` | `gen=None`, `gen=0`, `gen=5` when `_last_voice_utterance_gen=5` | `None` and `0` return `False` (accepted); `5 <= 5` returns `True` (dropped as stale). |
| `T2-F11-04` | `LiveModeController.start()` when microphone recorder missing returns `(False, ...)` without crash | `shutil.which("pw-record")` and `arecord` both `None` | Returns `(False, "Microphone recorder unavailable...")` while keeping screen/desktop ready. |
| `T2-F11-05` | Covered early-start settled on turn failure (`retry_matched=True`) vs turn superseded | Early-start fails/uncovered while turn is still current vs after turn superseded | Retries matched desktop only if turn is still current; skips retry if superseded. |
| `T2-F11-06` | `on_warm_agent` raising exception does not break `LiveModeController.start()` | `on_warm_agent` raises `RuntimeError("warm fail")` | Caught & logged; Live Mode continues starting normally. |

### F12 Boundaries (6 cases)
| ID | Boundary / Corner Case | Input / Condition | Expected Behavior |
|---|---|---|---|
| `T2-F12-01` | Empty or hallucinated RC `live_voice_utterance` (`wav_b64=""`, `client_transcript="[BLANK_AUDIO]"`) | Send empty/hallucinated RC utterance | Emits `live_voice_stage` `stage="empty"`, zero `agy` or `process_prompt_async` calls. |
| `T2-F12-02` | Oversized `wav_b64` (`> 6_000_000` chars) rejected safely | Send `6_000_001`-char `wav_b64` with empty `client_transcript` | Skips decoding oversized payload, emits `stage="empty"`, zero memory spike or crash. |
| `T2-F12-03` | RC `live_voice_utterance` while `_busy=True` returns `stage="busy"` without clobbering active task | Trigger long task, immediately send 2nd `live_voice_utterance` | 2nd utterance receives `live_voice_stage` `stage="busy"`, 1st task completes intact. |
| `T2-F12-04` | RC `live_tts_interrupt` cancels in-progress `_stream_rc_tts_async` mid-sentence | Start 3-sentence RC TTS stream, send `{"type": "live_tts_interrupt"}` after chunk 0 | `_live_tts_epoch` advances, `live_tts_stop` emitted, chunks 1–2 suppressed. |
| `T2-F12-05` | RC `live_screen_input` rejects unsupported action or missing `desktop_automation` | Send `{"type": "live_screen_input", "action": "exec_shell"}` | Returns `live_input_ack` `ok=False`, `"Unsupported input action"`. |
| `T2-F12-06` | Single active RC connection eviction & pairing rate limit | Connect 2nd client -> 1st receives `"replaced"` and closes `4009`; >6 pairing attempts in 60s -> `4029` | Enforces strictly 1 active connection and rate-limits brute-force pairing. |

### F13 Boundaries (6 cases)
| ID | Boundary / Corner Case | Input / Condition | Expected Behavior |
|---|---|---|---|
| `T2-F13-01` | `VerbalConfirmGate` expires after `timeout_sec` | `VerbalConfirmGate(timeout_sec=0.05)`; `request("delete foo")`, sleep `0.08s`, `resolve("yes")` | `pending` returns `None`, `resolve("yes")` returns `None` (expired confirmation cannot execute). |
| `T2-F13-02` | Unrelated utterance does not resolve `VerbalConfirmGate` | Pending `"delete foo"`; `resolve("what time is it")` | Returns `None`; pending intent remains intact until yes/no/expiry. |
| `T2-F13-03` | `CorrectionWindow` expires after `window_sec` (clamped `[3.0, 5.0]`) | `CorrectionWindow(window_sec=1.0)` -> clamped to `3.0s`; simulate elapsed `> 3.0s` | `observe_correction("no, undo")` returns `None` after window expires. |
| `T2-F13-04` | Shell-escape obfuscated dangerous command blocked by `ConfigManager.is_command_allowed` | `"r\\m -rf /"`, `":(){ :|:& };:"`, `"dd if=/dev/zero of=/dev/sda"`, `"/etc/shadow"` write | Blocked unconditionally even when `approve_all_system_permissions=True`. |
| `T2-F13-05` | `is_destructive_intent` detects `$ cmd`, `sudo`, `chmod`, `kill -9`, `send email` | Test 6 destructive patterns vs `"check disk space"` | All 6 return `True`; `"check disk space"` returns `False`. |
| `T2-F13-06` | RC disconnect cancels `_pending_approvals` via `deny_cb` | Trigger `approval_needed` on RC, disconnect WS client | `deny_cb` invoked automatically so worker thread never hangs forever. |

### F14 Boundaries (6 cases)
| ID | Boundary / Corner Case | Input / Condition | Expected Behavior |
|---|---|---|---|
| `T2-F14-01` | Out-of-bounds normalized coordinates (`-0.5`, `1.8`, `1500`) clamped safely | `VirtualRedCursor.handle_cursor_event("move", -0.5, 1.8)` & `DesktopInputController._normalize_coord_pair(1500, -10)` | Clamped to `[0.0, 1.0]` without exception or negative pixel move. |
| `T2-F14-02` | Invalid hex color falls back cleanly in `VirtualRedCursor` | `VirtualRedCursor(color="not-hex")` and `color="#f00"` | Valid 3-char hex expands cleanly; invalid string falls back to default red without `ValueError`. |
| `T2-F14-03` | `unpack_gdk_pointer_xy` handles `None`, 1-tuple, non-numeric, and 4-tuple | `None`, `(10,)`, `("bad", 20)`, `(None, 120, 340, 0)` | Invalid inputs return `None`; 4-tuple returns `(120.0, 340.0)`. |
| `T2-F14-04` | `DesktopVisionAgent.run_goal` with `cancel_seq` mismatch aborts before touching cursor | Capture `seq = agent._cancel_seq`, call `agent.cancel()`, then `run_goal("scroll down", cancel_seq=seq)` | Returns `exit_code=130` (`Aborted`) with 0 cursor moves/clicks. |
| `T2-F14-05` | Wayland vs X11 backend fallback order when `/dev/uinput` unavailable | Mock `detect_display_session()` `"wayland"` vs `"x11"` with `/dev/uinput` closed | Wayland prefers `ydotool -> wtype -> xdotool`; X11 prefers `xdotool -> ydotool`. |
| `T2-F14-06` | `_query_pointer_norm` returns `None` cleanly when headless & no `xdotool` -> `execute_action` still works | `_read_gdk_pointer_xy` returns `None`, `shutil.which("xdotool")` is `None`, `preserve_system_pointer=True` | `execute_action` executes click without crashing on missing pointer restore. |

### F15 Boundaries (6 cases)
| ID | Boundary / Corner Case | Input / Condition | Expected Behavior |
|---|---|---|---|
| `T2-F15-01` | `ConfigManager.is_path_allowed` blocks protected paths & `non_workspace_file_access="deny"` traversal | Write `/etc/shadow`, `/etc/sudoers.d/evil`, `/boot/vmlinuz`, or `../../etc/passwd` with `deny` | Returns `(False, ...)` for all protected/traversal paths. |
| `T2-F15-02` | `new_session()` and `switch_session()` isolate Mem0/history & reset warm `agy` | Create session A -> record turn -> `new_session()` -> `switch_session(A)` | Restores session A history; resets warm `agy` process so session A context never leaks into session B. |
| `T2-F15-03` | `main.py --validate-config` returns exit code `1` on invalid config | Isolated settings with invalid `tool_execution_policy: "bogus"` | Returns exit code `1` with descriptive stderr error. |
| `T2-F15-04` | `TchikoAssistantWindow` avatar tick rate throttle (`< 15_000us`) & `stack != "chat"` skip | Frame clock delta `5_000us` vs `20_000us` on non-chat stack page | Skips step below `15ms`; skips welcome avatar refresh when on Live Monitor tab. |
| `T2-F15-05` | Corrupt `agent_memory.json` or `desktop_macros.json` recovers without crash | Write invalid JSON to isolated `MEMORY_FILE` and `MACROS_PATH` | Initializes clean default dict without raising. |
| `T2-F15-06` | `TchikoAgentEngine.shutdown()` terminates warm `agy` & SDK cleanly when never started vs active | Call `shutdown()` twice on idle and active engines | Idempotent, zero exceptions, zero zombie processes. |

### F16 Boundaries (6 cases)
| ID | Boundary / Corner Case | Input / Condition | Expected Behavior |
|---|---|---|---|
| `T2-F16-01` | Benchmark handles unreachable local ports / offline host without crashing | Run `bench_live_mode_e2e.py` with no servers listening on `:8000-:8004` or `:11434` | Completes mocked/offline stages cleanly (`exit 0`) and marks external servers as unavailable/skipped rather than failing. |
| `T2-F16-02` | Benchmark p95 calculation handles outlier protection & deterministic warmup | Inspect benchmark JSON `iterations >= 20` | Reports `min`, `median`, `p95`, `max` in ms; warmup iteration excluded from steady-state stats. |
| `T2-F16-03` | Benchmark runs cleanly when `agy` is missing or `TCHIKO_E2E_REAL_AGY=0` | Override `PATH` without `agy` (or disable real `agy` flag) | Mocked warm-vs-cold `agy` comparison still succeeds; real `agy` section reports `skipped` cleanly. |
| `T2-F16-04` | Benchmark verifies `silent_actions` & zero-classifier invariants explicitly | Inspect benchmark assertions/output fields | Includes explicit boolean/counter assertions for `classifier_calls == 0` and `noca_calls == 0`. |
| `T2-F16-05` | `docs/LIVE_MODE_LATENCY_AUDIT.md` contains no unverified placeholder `TBD`/`TODO` markers | Scan `docs/LIVE_MODE_LATENCY_AUDIT.md` | Contains concrete numbers, file references, and no `TBD`/`FIXME`/`TODO` placeholders. |
| `T2-F16-06` | Running `bench_voice_latency.py` syntax & import smoke (without GPU server) | `py_compile` + `--help`/import check | Compiles cleanly with zero syntax/import errors. |

---

## 5. Tier 3 — Cross-Feature Pairwise Combinations Specification (20 Test Cases)

| ID | Features Combined | Scenario & Assertions |
|---|---|---|
| `T3-01` | F1 (VAD) + F3 (Streaming STT) + F5 (Coalescing bypass) + F11 (Direct-execute) | End-of-speech PCM -> `mock_stt_tts_server` `/v1/audio/transcriptions` -> `is_complete_actionable_live_transcript` flushes immediately (`0ms` timer) -> `< 5ms` dispatch to `agy`, `0` classifier calls, `0` NOCA calls. |
| `T3-02` | F1 (VAD) + F4 (Partial STT + Early-Start) + F10 (Smart launch) + F14 (`VirtualRedCursor`) | Partial audio chunks at `500ms` & `980ms` emit `"open firefox"` x2 -> Early-Start launches Firefox once -> final `"open firefox"` settles without double launch while `VirtualRedCursor` remains active. |
| `T3-03` | F2 (Barge-In) + F6 (Streaming TTS) + F4 (Early-Start gen isolation) | TTS streaming sentence 1; user speaks over TTS (`BargeInDetector` fires `< 15ms` abort) -> new `utterance_gen` opens; any late partial from old gen is rejected. |
| `T3-04` | F2 (Echo Guard / Self-Echo) + F6 (TTS) + F11 (Brief follow-up speech) | User asks `"give me a brief on disk usage"` -> brief spoken aloud -> speaker bleed at `+100ms` & tail echo `"disk usage"` at `+400ms` suppressed -> zero self-trigger loop. |
| `T3-05` | F3 (Probe Cache) + F6 (TTS Probe Cache) + F11 (Warm Live Mode lifecycle) | Start Live Mode -> run 4 voice commands -> verify `/v1/models` probed once for STT & TTS (`0` repeat probes on turns 2–4) -> `stop()` + `start()` invalidates cache so fresh probe occurs on new session. |
| `T3-06` | F5 (Wake-word gate + Coalescing) + F8 (Direct-execute) + F7 (Warm `agy`) | `wake_word_only=True`; `"Hey Tchiko"` opens 20s window without calling `agy` -> `"check nginx and"` + `"restart it"` coalesce -> single turn dispatched to warm `agy`. |
| `T3-07` | F7 (Warm `agy` prewarm) + F11 (Speech onset overlap) + F8 (`live_direct=True`) | `LiveModeController.start(background=True)` triggers `prewarm_async` -> user finishes speaking while `agy` is warming -> `try_run_turn` joins warming session (`1` process total) and completes cleanly. |
| `T3-08` | F8 (`live_direct=True`) + F11 (Brief opt-in) + F6 (`VoiceStreamSession`) | Default command `"list listening ports"` runs silently (`0` TTS); next utterance `"explain what is on port 8000"` triggers `wants_live_brief_or_followup` and speaks concise reply. |
| `T3-09` | F9 (Opt-in NOCA) + F10 (Instant controls) + F12 (RC Live Mode) | `command_path="noca"` enabled via RC `update_config` -> `"stop talking"` still executes locally in `<1ms` (bypasses NOCA), while unmatched `"check logs"` goes to NOCA once. |
| `T3-10` | F10 (Mouse mode) + F14 (`VirtualRedCursor` + Pointer preservation) + F13 (`KillSwitch`) | `"click settings using my mouse"` enters `DesktopVisionAgent` -> `VirtualRedCursor` shows + pointer preserved -> `KillSwitch.trip()` aborts mid-action (`exit_code=130`) and hides/stops cleanly. |
| `T3-11` | F11 (Desktop Live Mode) + F13 (`VerbalConfirmGate`) + F7 (Warm `agy`) | `"delete /tmp/old.log"` held by `VerbalConfirmGate` (zero `agy` execution) -> `"yes"` confirms -> executes once; `"delete /tmp/other.log"` + `"no"` cancels with zero execution. |
| `T3-12` | F12 (RC Live Mode) + F13 (RC RBAC + Guardrails) + F14 (`VirtualRedCursor`) | RC `live_screen_input` click with `desktop_automation=True` emits `VirtualRedCursor` click + preserves host pointer; toggling `desktop_automation=False` via `update_config` blocks subsequent `live_screen_input`. |
| `T3-13` | F11 (Desktop Live Mode) + F15 (Non-Live Chat coexistence) + F8 (`live_direct`) | Live Mode voice command runs with `live_direct=True` (bypasses `ConversationAnalyzer`); immediately afterward, typed non-Live chat `"hello"` / ambiguous prompt runs `ConversationAnalyzer` normally. |
| `T3-14` | F9 (`antigravity.yaml` isolation) + F12 (RC `update_config`) + F13 (RBAC) | Isolated `ConfigManager` + `RemoteControlService` receives `update_config` toggling `approve_all_system_permissions=False`; isolated temp `antigravity.yaml` updates to `supervised` while `PROJECT_ROOT/antigravity.yaml` stays `autonomous`. |
| `T3-15` | F3 (Fallback STT `/v1/realtime` -> `/v1/audio/transcriptions`) + F12 (RC WAV utterance) | WS `/v1/realtime` fails handshake -> `transcribe_live` seamlessly falls back to HTTP `/v1/audio/transcriptions` -> RC receives `live_voice_transcript` and executes directly. |
| `T3-16` | F4 (Early-Start) + F13 (CorrectionWindow `"no, undo"`) + F10 (`stop_desktop`) | Early-start fires `"open firefox"` -> user barges in `"no, undo"` within `4s` -> `CorrectionWindow` flags telemetry `user_correction=True` and `cancel_fired()` stops tracked process. |
| `T3-17` | F7 (Warm `agy` session reset) + F15 (`new_session` / `switch_session`) + F8 (`live_direct`) | Turn 1 on warm `agy` records `conv-1`; `engine.new_session()` resets `_warm_agy` -> Turn 2 spawns clean session without leaking Session 1 conversation state. |
| `T3-18` | F11 (Off-GTK dispatch) + F15 (GTK responsiveness) + F14 (`VirtualRedCursor`) | Slow mock `agy` (`0.4s`) + rapid cursor events while `AssistantWindow` is hidden -> caller thread `< 5ms`, hidden `_tick_avatars` skipped, `VirtualRedCursor` remains responsive. |
| `T3-19` | F16 (Benchmark) + F8 (`live_direct`) + F9 (No NOCA/classifier) + F3 (Probe cache) | Benchmark harness executes full mocked Live Mode dispatch + STT probe pipeline and verifies all SLA assertions (`<5ms` p95, `0` classifier, `0` NOCA, `0` warm `/v1/models`). |
| `T3-20` | F1 (VAD) + F2 (Barge-In) + F12 (RC `live_tts_interrupt` parity) + F6 (Streaming TTS) | RC client streams multi-sentence TTS -> mid-stream `live_tts_interrupt` matches desktop `BargeInDetector` abort semantics, halting both host and RC chunk stream within `< 15ms`. |

---

## 6. Tier 4 — Real-World Application Scenarios Specification (10 Scenarios)

| ID | Scenario Title | End-to-End Flow & Verification Criteria |
|---|---|---|
| `T4-01` | **Hands-Free Sysadmin Investigation (Audio -> Direct Antigravity <5ms -> Silent Action)** | User starts Live Mode (`silent_actions=True`, `command_path="current"`). Fake mic delivers 400ms silence + `"check why docker failed and restart it"` + 550ms silence. Silero/RMS VAD endpoints utterance -> `mock_stt_tts_server` transcribes -> coalescer flushes immediately -> router dispatches in `< 5ms` to prewarmed `WarmAgySession` (`live_direct=True`). **Verify**: `0` `classify_voice_turn` calls, `0` `try_noca_live_command` calls, `0` redundant `/v1/models` probes, `0` spoken TTS acks/completions, `agy` receives lean prompt and completes turn on the single prewarmed process. |
| `T4-02` | **Multi-Turn Warm Session Sysadmin Workflow with Explicit Brief On-Demand** | Turn 1: `"check disk space on root"` (silent fast path -> `0` TTS, warm `agy` `conv-1`). Turn 2: `"check listening ports"` (reuses same `agy` PID, `< 5ms` dispatch, `0` extra `/v1/models`). Turn 3: `"give me a brief on what you found"` (`wants_live_brief_or_followup=True`). **Verify**: Turns 1–2 execute silently on warm `agy` without classifier/NOCA; Turn 3 produces spoken brief via TTS stream while reusing same warm `agy` conversation. |
| `T4-03` | **Destructive Voice Command -> Verbal Confirmation Gate -> Confirm vs Cancel** | User speaks `"delete the backup file in /tmp/old.tar.gz"` in Live Mode. **Verify**: `VerbalConfirmGate` intercepts BEFORE `agy` or `DesktopVisionAgent` runs, speaks confirmation prompt. Sub-flow A: user says `"cancel"` -> aborted, `0` execution, gate cleared. Sub-flow B: user speaks command again, then `"yes, go ahead"` -> executes once, gate cleared. |
| `T4-04` | **Early-Start Speculative Browser Launch + Barge-In Correction (`"no, undo"`)** | User begins speaking `"open firefox..."`; two `480ms` partial probes transcribe `"open firefox"` -> `EarlyStartController` launches Firefox + flashes reticle before end-of-turn. User immediately speaks `"no, undo"` within `3s`. **Verify**: Firefox launch happened once on 2nd partial; `"no, undo"` triggers `CorrectionWindow` (`user_correction=True`), calls `cancel_fired()` / `stop_desktop_control()`, and never launches a duplicate browser. |
| `T4-05` | **Visual Desktop Control with `VirtualRedCursor` & Pointer Preservation + Instant Stop** | User has Live Mode active and system mouse at `(0.15, 0.25)`. User speaks `"click on Save using my mouse"` -> VLM mock returns `click (750, 520)`. **Verify**: `VirtualRedCursor` receives `"show"` and `"click"` at `(0.75, 0.52)`, `_uinput.move_norm` uses `duration=0.0`, `_restore_pointer_silent(0.15, 0.25)` restores user's pointer. Next, user starts `"scroll down"` / visual loop and says `"stop desktop control"` -> aborts immediately (`< 1ms` control match, `exit_code=130`, `0` `agy` calls). |
| `T4-06` | **Remote Control (Tchiko RC) E2EE Live Voice Session with Parity & Barge-In** | Paired RC client connects via `SecureChannel` (ECDH + AES-256-GCM), enables Live Mode (`live_mode_toggle`), sends WAV `live_voice_utterance` (`"check memory usage"`). **Verify**: `0` `classify_voice_turn`, `0` NOCA calls, direct dispatch to warm `agy`, `reply_complete` received encrypted. Client then requests `"explain that in brief"` -> receives `live_tts_chunk` stream -> sends `live_tts_interrupt` mid-stream -> receives `live_tts_stop` and remaining chunks abort. |
| `T4-07` | **Remote Control Screen Input + RBAC Enforcement + `VirtualRedCursor`** | Paired RC client sends `live_screen_input` (`click` at `500, 300`). **Verify**: `VirtualRedCursor` shows/clicks at `(0.5, 0.3)` and host pointer restores. Then RC client sends `update_config` disabling `desktop_automation` -> subsequent `live_screen_input` returns `live_input_ack` `ok=False` with RBAC message, while `PROJECT_ROOT/antigravity.yaml` remains untouched. |
| `T4-08` | **Opt-In NOCA Mode Toggle & Clean Rollback Back to Direct Fast Path** | Starting in default `"current"` mode, `"check nginx"` bypasses NOCA (`0` `noca` calls). User updates `live_mode.command_path = "noca"` with mocked `noca` CLI ready. **Verify**: `"stop talking"` still executes in `<1ms` locally; `"check nginx"` runs via `noca task start/status/result`. User switches back to `"current"` -> immediately restores direct Antigravity fast path with `0` NOCA calls. |
| `T4-09` | **Coexistence of Live Mode & Non-Live-Mode Chat + Session Isolation** | User runs 2 Live Mode voice commands (`live_direct=True`, bypassing `ConversationAnalyzer`), turns Live Mode off (`toggle_live_mode`), opens chat, sends casual `"hey there"` and ambiguous `"fix it"` (`ask_before_ambiguous=True`), then creates `new_session()`. **Verify**: Live commands execute fast without clarification stalls; non-Live `"hey there"` gets casual reply and `"fix it"` emits `clarification_needed` (`PendingTask`); `new_session()` resets warm `agy` cleanly. |
| `T4-10` | **Full Offline Benchmark & Integrity Verification E2E (`bench_live_mode_e2e.py` + `antigravity.yaml`)** | Run `bench_live_mode_e2e.py --json` (and optionally real `agy` if `@pytest.mark.real_agy`), verify `docs/LIVE_MODE_LATENCY_AUDIT.md`, and run `main.py --validate-config`. **Verify**: Dispatch p95 `< 5.0ms`, `0` classifier calls, `0` NOCA calls, `0` warm `/v1/models` probes, warm `agy` faster than cold `agy`, and `PROJECT_ROOT/antigravity.yaml` SHA-256 is 100% unchanged. |

---

## 7. Requirements & Acceptance Criteria Traceability Matrix

| Source Requirement / AC | Covered By Test IDs |
|---|---|
| **R1** (Whole-codebase & Live Mode latency audit across VAD/STT, dispatch, agent, GTK/RC) | `T1-F16-01`..`T1-F16-05`, `T2-F16-01`..`T2-F16-06`, `T3-18`, `T3-19`, `T4-10` |
| **R2** (Fastest STT-to-text: VAD cutoff, coalescing, partials, HTTP/WS reuse, probe backoff, zero redundant `/v1/models`) | `T1-F01-*`, `T1-F03-*`, `T1-F04-*`, `T1-F05-*`, `T1-F06-*`, `T2-F01-*`, `T2-F03-*`, `T2-F04-*`, `T2-F05-*`, `T3-01`..`T3-06`, `T3-15`, `T4-01`, `T4-04` |
| **R3** (Direct-execute STT -> Antigravity fast path in Desktop & RC; keep instant controls & desktop matches; optional brief/follow-up/NOCA) | `T1-F07-*`, `T1-F08-*`, `T1-F09-*`, `T1-F10-*`, `T1-F11-*`, `T1-F12-*`, `T2-F07-*`..`T2-F12-*`, `T3-07`..`T3-12`, `T3-17`, `T4-01`, `T4-02`, `T4-06`, `T4-08` |
| **R4** (Preserve safety guardrails, `VirtualRedCursor`, non-Live chat, clean rollback, `antigravity.yaml` untouched) | `T1-F02-*`, `T1-F09-03`, `T1-F13-*`, `T1-F14-*`, `T1-F15-*`, `T2-F02-*`, `T2-F13-*`, `T2-F14-*`, `T2-F15-*`, `T3-03`, `T3-10`..`T3-14`, `T3-16`, `T3-20`, `T4-03`, `T4-05`, `T4-07`, `T4-09`, `T4-10` |
| **AC: `<5ms` p95 dispatch, 0 classifier, 0 NOCA, 0 redundant `/v1/models`, warm vs cold `agy`** | `T1-F03-04`, `T1-F07-01`, `T1-F07-02`, `T1-F11-01`, `T1-F11-02`, `T1-F12-01`, `T1-F16-01`..`T1-F16-04`, `T3-01`, `T3-05`, `T3-19`, `T4-01`, `T4-02`, `T4-10` |
| **AC: `antigravity.yaml` stays `mode: autonomous` / `always-proceed`** | `conftest.py` session guard + `T1-F09-03`, `T1-F16-06`, `T3-14`, `T4-07`, `T4-10` |

---

## 8. Implementation Notes for `teamwork_preview_test_writer`

1. **Runner**: Always run with `.venv/bin/python -m pytest tests/e2e_live/ -v`.
2. **Test Count Guard**: Keep distinct `def test_*` functions (or parametrized cases where appropriate, though explicit `test_t1_fXX_YY_*` functions make 1:1 traceability with `e2e_spec.md` effortless) totaling `>= 184` collected items (`222` specified above).
3. **Important Baseline Observation (M1–M3 Dual-Track Timing)**:
   - Remember that M1–M3 implementation slices may land concurrently or after `TEST_READY.md`.
   - Write all assertions against the **target requirements & `PROJECT.md § Interface Contracts`** (e.g., `command_path == "current"` default, `should_use_direct_live_fast_path`, `wants_live_brief_or_followup`, `live_direct=True`, `classify_voice_turn` call count `== 0`, `try_noca_live_command` call count `== 0`, `prewarm_async` + `try_run_turn` non-duplication, `bench_live_mode_e2e.py` & `docs/LIVE_MODE_LATENCY_AUDIT.md`).
   - Ensure the test suite itself has **zero** collection errors, zero syntax errors (`py_compile` clean), zero harness/fixture bugs, and **never mutates `PROJECT_ROOT/antigravity.yaml`**.
