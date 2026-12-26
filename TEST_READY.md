# E2E Test Suite Readiness (`tests/e2e_live`)

## Test Runner Command

```bash
.venv/bin/python -m pytest tests/e2e_live -v
```

Targeted verification (syntax + collection + short tracebacks):

```bash
.venv/bin/python -m py_compile tests/e2e_live/*.py
.venv/bin/python -m pytest --collect-only tests/e2e_live -q
.venv/bin/python -m pytest tests/e2e_live -v --tb=short
```

## Infrastructure & Isolation Summary

See `TEST_INFRA.md` for full fixture documentation. All tests under `tests/e2e_live/` run 100% offline and hermetic:
- **Zero live config/state mutation**: `isolated_tchiko_env` monkeypatches `antigravity.yaml`, `CONFIG_PATH`, `MEMORY_FILE`, `MACROS_PATH`, `CHAT_DB_PATH`, and `env_store` into pytest `tmp_path`. `antigravity.yaml` integrity guard verifies SHA-256 invariance (`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).
- **In-process mocks**: `MockSttTtsServer` (local HTTP + RFC-6455 WS server), `FakeAgyFactory` (stream-json init/assistant/tool/result over FIFO/pipe), `FakeRecorderProc` / `PcmAudioFactory` (deterministic 16kHz PCM16 WAV/frames), `desktop_live_harness`, and `remote_live_harness` (`RcTestClient` using real ECDH P-256 / HKDF-SHA256 / AES-256-GCM over WebSocket).

## Coverage Summary

| Tier | File | Scope | Test Count | Latest Run Status |
|---|---|---|---|---|
| Tier 1 | `tests/e2e_live/test_tier1_features.py` | Functional core (F1–F16, 6 cases/feature) | 96 | 76 passed, 20 failed |
| Tier 2 | `tests/e2e_live/test_tier2_boundaries.py` | Boundaries, errors, races, concurrency (F1–F16, 6 cases/feature) | 96 | 88 passed, 8 failed |
| Tier 3 | `tests/e2e_live/test_tier3_pairwise.py` | Pairwise cross-feature interactions (`T3-01`–`T3-20`) | 20 | 13 passed, 7 failed |
| Tier 4 | `tests/e2e_live/test_tier4_scenarios.py` | Full E2E user workflows (`T4-01`–`T4-10`) | 10 | 4 passed, 6 failed |
| **Total** | **`tests/e2e_live/`** | **All 16 features + pairwise + full scenarios** | **222** | **181 passed, 41 failed (0 errors)** |

## Feature Checklist (F1–F16)

- [x] **F1**: Low-Latency Mic Capture, Adaptive RMS+ZCR VAD & Silero ONNX — 12/12 passing (`T1-F01-01..06`, `T2-F01-01..06`)
- [x] **F2**: Instant Voice Barge-In, Echo Guard & Self-Echo Suppression — 12/12 passing (`T1-F02-01..06`, `T2-F02-01..06`)
- [ ] **F3**: Streaming / Warm STT Runtime (Sherpa ONNX, HTTP Transcriptions, Realtime WS, Backoff & Probe Caching) — 11/12 passing (`T2-F03-02` clean WS close after partial pending M1 implementation)
- [x] **F4**: Speculative Mid-Utterance Partial STT & Safe Early-Start Desktop Pre-Execution — 12/12 passing (`T1-F04-01..06`, `T2-F04-01..06`)
- [x] **F5**: Wake-Word Gate & Utterance Turn Coalescing — 12/12 passing (`T1-F05-01..06`, `T2-F05-01..06`)
- [x] **F6**: Streaming PCM TTS & Probe Caching — 12/12 passing (`T1-F06-01..06`, `T2-F06-01..06`)
- [x] **F7**: Persistent Warm Antigravity Session (`WarmAgySession`, `WarmSdkSession`) & Effort Calibration — 12/12 passing (`T1-F07-01..06`, `T2-F07-01..06`)
- [ ] **F8**: Live Mode Direct-Execute Fast Path (`live_direct=True`) & Turn-1 Context Slimming — 8/12 passing (`T1-F08-03`, `T1-F08-04`, `T1-F08-06`, `T2-F08-01` pending M2 directive/opt-out/empty alignment)
- [x] **F9**: Live Config Defaults, Opt-In NOCA Sandbox & Settings Integrity — 12/12 passing (`T1-F09-01..06`, `T2-F09-01..06`)
- [x] **F10**: Deterministic Instant Voice Controls & Smart CLI App/URL Launcher — 12/12 passing (`T1-F10-01..06`, `T2-F10-01..06`)
- [ ] **F11**: Desktop Live Mode Router (Bypass Turn Classifier & NOCA by Default; Silent Actions; Non-Blocking Dispatch) — 8/12 passing (`T1-F11-01`, `T1-F11-02`, `T1-F11-04`, `T1-F11-06` pending M3 `main.py` router update)
- [ ] **F12**: Remote Control Live Mode Direct-Execute & Parity — 6/12 passing (`T1-F12-01`, `T1-F12-03`, `T1-F12-04`, `T1-F12-05`, `T2-F12-03` pending M3 `tchiko/remote/service.py` update)
- [ ] **F13**: Live Safety Guardrails & RC Guardrail Parity — 10/12 passing (`T1-F13-01`, `T1-F13-02` pending M3 desktop confirmation dispatch & RC verbal confirm gate)
- [x] **F14**: Virtual Red Companion Cursor & Non-Stealing System Pointer — 12/12 passing (`T1-F14-01..06`, `T2-F14-01..06`)
- [ ] **F15**: Regression Invariants & Threading/UI Efficiency — 11/12 passing (`T1-F15-04` pending M2/M3 `_tick_avatars` visibility guard)
- [ ] **F16**: Comprehensive Offline E2E Latency Benchmark & Pipeline Audit Report — 1/12 passing (`T2-F16-06` passes; 11 cases await M4 `benchmarks/bench_live_mode_e2e.py` and `docs/LIVE_MODE_LATENCY_AUDIT.md`)

## Notes on Remaining Failures (41 / 222)

Zero collection errors, zero syntax errors, and zero harness/fixture errors remain. All 41 failing cases directly enforce unimplemented M1–M4 target contracts in `main.py`, `tchiko/remote/service.py`, `tchiko/agent_engine.py`, `tchiko/assistant_window.py`, `tchiko/streaming_stt.py`, `tchiko/live_config.py`, `benchmarks/bench_live_mode_e2e.py`, and `docs/LIVE_MODE_LATENCY_AUDIT.md`:
- `T1-F08-03`, `T1-F08-04`, `T1-F08-06`, `T2-F08-01` (F8 / M2)
- `T1-F11-01`, `T1-F11-02`, `T1-F11-04`, `T1-F11-06` (F11 / M3)
- `T1-F12-01`, `T1-F12-03`, `T1-F12-04`, `T1-F12-05`, `T2-F12-03` (F12 / M3)
- `T1-F13-01`, `T1-F13-02` (F13 / M3)
- `T1-F15-04` (F15 / M2–M3)
- `T1-F16-01..06`, `T2-F16-01..05` (F16 / M4)
- `T2-F03-02` (F3 / M1)
- Pairwise: `T3-01`, `T3-04`, `T3-07`, `T3-08`, `T3-11`, `T3-18`, `T3-19`
- Scenarios: `T4-01`, `T4-02`, `T4-03`, `T4-06`, `T4-09`, `T4-10`
