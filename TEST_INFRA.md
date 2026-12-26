# E2E Test Infrastructure — Tchiko Assistant Live Mode & Direct-Execute Fast Path

## 1. Overview & Runner Command

The opaque-box, requirement-driven 4-tier E2E test suite resides under `tests/e2e_live/` and verifies all 16 features (**F1–F16**) and all requirements (**R1–R4** + Acceptance Criteria) from `ORIGINAL_REQUEST.md`, `PROJECT.md`, and `.agents/teamwork/spec_miner_e2e/e2e_spec.md`.

```bash
.venv/bin/python -m pytest tests/e2e_live -v
```

### Suite Layout

| File | Tier | Scope | Count |
|---|---|---|---|
| `tests/e2e_live/conftest.py` | Harness | Zero-mutation `antigravity.yaml` guard, isolated temp config/DB/env, local HTTP+WS STT/TTS/LLM server, FakeAgy NDJSON subprocess, FakeRecorder, PCM audio generator, Desktop & Remote Control harnesses | — |
| `tests/e2e_live/test_tier1_features.py` | Tier 1 | Feature coverage across F1–F16 (6 cases per feature) | 96 |
| `tests/e2e_live/test_tier2_boundaries.py` | Tier 2 | Boundary, error, race, and corner cases across F1–F16 (6 cases per feature) | 96 |
| `tests/e2e_live/test_tier3_pairwise.py` | Tier 3 | Cross-feature pairwise integration combinations | 20 |
| `tests/e2e_live/test_tier4_scenarios.py` | Tier 4 | End-to-end real-world application workflows | 10 |
| **Total** | | | **222** |

---

## 2. Zero-Mutation & Isolation Contract

Every test runs in complete isolation from the developer's workspace config and user environment:

1. **Session & Per-Test `antigravity.yaml` Integrity Guard (`antigravity_yaml_integrity_guard`, `autouse=True`)**:
   - Captures the exact raw bytes and SHA-256 of `PROJECT_ROOT / "antigravity.yaml"` (and `PROJECT_ROOT / "config" / "settings.json"` if present) before any test executes.
   - Re-verifies byte-for-byte identity after every test (`isolated_tchiko_env` teardown) and at session teardown, failing loudly if any test mutates tracked config files.

2. **Filesystem, Config, Memory & Env Store Isolation (`isolated_tchiko_env`, `autouse=True`)**:
   - Redirects `tchiko.config_manager.CONFIG_PATH` and `ANTIGRAVITY_YAML_PATH` to `tmp_path`.
   - Redirects `tchiko.agent_engine.MEMORY_FILE`, `tchiko.desktop_agent.MACROS_PATH`, and `tchiko.chat_sessions.CHAT_DB_PATH` to `tmp_path`.
   - Updates `__init__.__defaults__` on `ConfigManager`, `DesktopActionRecorder`, and `PerSessionMem0Store` during each test so even zero-argument instantiations (`ConfigManager()`) never touch `PROJECT_ROOT`.
   - Calls `tchiko.env_store.bind_store_dir(tmp_path)` (restoring the previous store dir on teardown).
   - Forces `TCHIKO_LIVE_GEMINI_SPEECH="0"` and clears `TCHIKO_LIVE_NOCA`, `TCHIKO_NOCA_BIN`, `TCHIKO_NOCA_SANDBOX`, `TCHIKO_STT_URL`, `TCHIKO_SPEACHES_URL`, `TCHIKO_TTS_URL`, `VLLM_BASE_URL`, `OPENAI_BASE_URL`, `OLLAMA_HOST`, `GEMINI_API_KEY`, `TCHIKO_SILERO_ONNX`, and `TCHIKO_SHERPA_MODEL_DIR` unless overridden inside a test.
   - Calls `invalidate_model_probe_cache()`, `invalidate_noca_probe_cache()`, and `reset_gemini_speech_backoff()` before and after every test.

---

## 3. Local & Mocked Service Fixtures (No External GPU Servers Required)

1. **`mock_stt_tts_server`**:
   - Local loopback HTTP + RFC6455 WebSocket server bound to `127.0.0.1:0` (ephemeral free port).
   - Serves:
     - `GET /v1/models` (configurable model IDs, HTTP status, or malformed payload injection)
     - `GET /health`
     - `POST /v1/audio/transcriptions` (multipart parsing, captures `enable_prefix_caching` and `model` fields)
     - `GET /v1/realtime` (RFC6455 WS upgrade accepting `session.update`, `input_audio_buffer.append`, `input_audio_buffer.commit`; emits configurable `*.partial` and `conversation.item.input_audio_transcription.completed` or immediate `0x8` close frames)
     - `POST /v1/chat/completions` (tracks LLM classifier/chat call count; supports SSE streaming)
     - `POST /v1/audio/speech`, `POST /tts`, `POST /api/tts` (returns valid 24kHz PCM/RIFF WAV bytes; captures `prompt_wav`/`reference_audio`)
   - Exposes `server.requests` and `server.count(path_prefix)` for opaque-box call assertions.

2. **`fake_agy_factory`**:
   - Deterministic NDJSON `Popen`-compatible subprocess stub speaking `agy --input-format stream-json --output-format stream-json`.
   - Records all spawned `argv` lists (`calls`) and NDJSON user prompts (`prompts`).
   - Configurable `init_delay_sec`, `reject_effort`, `hang_init`, `crash_before_activity`, `crash_after_activity`, `error_status`, `emit_debug_banner`, `emit_malformed_json`, and custom `reply_builder`.

3. **`pcm_audio_factory` & `fake_recorder_factory`**:
   - Generates exact 20ms (`640`-byte) 16kHz mono PCM16 frames: `silence_frames(ms)`, `voice_frames(ms, amp, freq)`, `impulse_frames(ms)` (high-ZCR click impulses), and RIFF WAV wrappers.
   - Provides fake `pw-record`/`arecord` `Popen` stdout streams for end-to-end mic->VAD->STT testing.

4. **`desktop_live_harness`**:
   - Wires an isolated `ConfigManager`, `LinuxSystemToolkit`, `TchikoAgentEngine` (with `WarmAgySession(popen_factory=fake_agy_factory)`), `TchikoVoiceEngine`, `LiveModeController`, `DesktopVisionAgent` (with mocked `_UInputDriver` / `DesktopInputController` recording cursor events, pointer queries, pointer restores, and `move_norm`/`drag_norm` durations), `VirtualRedCursor` (headless-safe), and a `TchikoApplication` Live Mode router with spies on `classify_voice_turn` and `try_noca_live_command`.

5. **`remote_live_harness`**:
   - Starts a real `RemoteControlService` on `127.0.0.1:0` (`use_tls=False`) coupled to the isolated desktop harness and provides a full ECDH P-256 + HKDF-SHA256 + HMAC-SHA256 + AES-256-GCM `SecureChannel` async WebSocket client (`RcTestClient`).

---

## 4. Gated Optional Markers

- `@pytest.mark.real_agy`: Exercises the real local `agy` binary only when `shutil.which("agy")` (or `~/.local/bin/agy`) exists and `TCHIKO_E2E_REAL_AGY=1`.
- `@pytest.mark.xvfb`: Exercises live GTK3 window rendering when `DISPLAY` is active or `xvfb-run` is available.
