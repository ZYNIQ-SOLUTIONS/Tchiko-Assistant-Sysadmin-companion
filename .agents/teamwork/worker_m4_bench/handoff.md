# Hard Handoff Report — `worker_m4_bench` (Milestone M4)

**Deliverables Created (Exclusive Write Scope):**
- `benchmarks/bench_live_mode_e2e.py`
- `docs/LIVE_MODE_LATENCY_AUDIT.md`

---

## 1. Observation

### 1.1 Files Created & Spot-Checked
- **`benchmarks/bench_live_mode_e2e.py`**:
  - CLI (`main`): supports `--json`, `--out <PATH>`, `--iterations <N>` (default `40`, enforces `>= 20`), `--warmup <N>` (default `5`, excluded from steady-state stats), `--skip-agy`, and `--real-agy` (honors `TCHIKO_E2E_REAL_AGY=0` and `TCHIKO_BENCH_REAL_AGY=1`).
  - `_isolated_bench_env()`: isolates `CONFIG_PATH`, `ANTIGRAVITY_YAML_PATH`, `MEMORY_FILE`, `MACROS_PATH`, `CHAT_DB_PATH`, `env_store.bind_store_dir(tmp_path)`, `__init__.__defaults__` (`ConfigManager`, `DesktopActionRecorder`, `PerSessionMem0Store`, `AdaptiveBrain`), scrubs `TCHIKO_LIVE_NOCA`, `TCHIKO_STT_URL`, `TCHIKO_TTS_URL`, `VLLM_BASE_URL`, `OPENAI_BASE_URL`, etc., sets `TCHIKO_LIVE_GEMINI_SPEECH="0"` and `OPENBLAS_NUM_THREADS="1"`, clears all probe/settings/Gemini caches before & after, and asserts `sha256` of `PROJECT_ROOT / "antigravity.yaml"` and `PROJECT_ROOT / "config/settings.json"` unchanged.
  - Genuine Before-vs-After Stages:
    1. **Dispatch (`_benchmark_dispatch`)**: Legacy `direct_execute=False` (`classify_voice_turn` over `_LocalMockSttServer` with `disable_nagle_algorithm=True`) vs M3 default (`direct_execute=True`, `silent_actions=True`, `command_path="current"`) via `TchikoApplication._on_voice_transcript` + `TchikoAgentEngine.process_prompt_async(..., live_direct=True)` + `WarmAgySession` (`_FakeAgyFactory`) plus `submit_live_prompt_off_gtk` (`50ms` simulated engine work).
    2. **STT Pipeline (`_benchmark_stt`)**: `UtteranceTurnCoalescer` before (`0.65s` default timer) vs after (`flush_now()`), cold uncached `/v1/models` + `transcribe_wav_vllm` vs warm `model_probe_cache` + `/v1/realtime` WS reuse + `pooled_urlopen` HTTP keep-alive, and closed ephemeral-port negative-backoff verification (`unreachable_repeat_probes == 0`).
    3. **Antigravity (`_benchmark_agy`)**: Cold one-shot `stub_agy.py -p` vs warm persistent `WarmAgySession` (`subprocess.Popen` against `stub_agy.py`), `_build_context_brief(..., live_direct=False)` vs `live_direct=True`, and bounded real `/home/level-78/.local/bin/agy` (`1.6.4`) probe when `--real-agy` is passed.
    4. **Remote Control & `VirtualRedCursor` (`_benchmark_remote_and_cursor`)**: Real E2EE `RemoteControlService` (`_RcBenchClient` WS + ECDH/HKDF/AES-256-GCM) over `127.0.0.1` (`2` warmup + `10` timed `live_voice_utterance` turns) and `DesktopInputController` (`_FakeUInput`, `preserve_system_pointer=True`, `0.0s` drag hop).
  - Clean shutdown of `app._direct_dispatch_pool`, `live_mode`, `engine.brain.stop_scheduler()`, `engine.shutdown()`, `RemoteControlService`, and `_LocalMockSttServer`.
- **`docs/LIVE_MODE_LATENCY_AUDIT.md`**:
  - 6-section report covering all 4 R1 stages (`vad`, `stt`, `dispatch`, `antigravity`, `gtk`, `remote`), exact `file:line` citations, measured offline + real-`agy 1.6.4` tables, 6 external/hardware-bound limits, R4 safety/regression summary, and zero `TBD`/`TODO`/`FIXME` strings.

### 1.2 Exact Sequential Verification Commands & Measured Outputs

1. **Compile check**:
   ```text
   $ .venv/bin/python -m py_compile benchmarks/bench_live_mode_e2e.py benchmarks/bench_voice_latency.py
   Exit code: 0
   ```

2. **Default offline `--json` run (`total_benchmark_ms = 2417.32`)**:
   ```json
   {
     "iterations": 40,
     "warmup_iterations": 5,
     "dispatch_min_ms": 0.0346,
     "dispatch_median_ms": 0.0352,
     "dispatch_p95_ms": 0.0367,
     "dispatch_max_ms": 0.0384,
     "before_dispatch_median_ms": 0.1149,
     "dispatch_before_p95_ms": 0.4201,
     "before_classifier_calls": 10,
     "dispatch_speedup_x": 11.45,
     "off_gtk_p95_ms": 0.6683,
     "classifier_calls": 0,
     "noca_probe_calls": 0,
     "noca_calls": 0,
     "silent_actions_enforced": true,
     "silent_tts_calls": 0,
     "warm_models_probes": 0,
     "stt_pipeline_ms": 41.9942,
     "stt": {
       "before_ms": 651.472,
       "after_ms": 42.277,
       "cold_ms": 0.9052,
       "warm_ms": 41.9942,
       "p95_ms": 42.1215,
       "http_warm_median_ms": 0.9999,
       "http_warm_tcp_accepts": 0,
       "cold_models_probes": 5,
       "warm_models_probes": 0,
       "ws_new_handshakes_during_warm": 0,
       "ws_turns_served": 20,
       "ws_connection_reused": true,
       "coalescer_before_ms": 650.5668,
       "coalescer_after_ms": 0.2828,
       "unreachable_backoff_active": true,
       "unreachable_repeat_probes": 0,
       "unreachable_skip_4x_ms": 0.0043,
       "external_probe_status": {
         "TCHIKO_STT_URL": "not_configured",
         "TCHIKO_TTS_URL": "not_configured"
       }
     },
     "agy": {
       "mode": "mocked_subprocess",
       "cold_init_ms": 11.0141,
       "cold_ttft_ms": 11.0189,
       "cold_ms": 12.7169,
       "cold_completion_ms": 12.7169,
       "prewarm_ms": 11.8085,
       "warm_ttft_ms": 0.1531,
       "warm_ms": 0.1653,
       "warm_completion_ms": 0.1653,
       "speedup_x": 76.95,
       "conv_id_reused": true,
       "brief_chars_before": 2994,
       "brief_chars_after": 861,
       "brief_ms_before": 0.956,
       "brief_ms_after": 0.0291,
       "real_agy": {
         "status": "skipped",
         "reason": "offline_default"
       }
     },
     "remote": {
       "rc_dispatch_median_ms": 6.8947,
       "rc_dispatch_p95_ms": 8.4251,
       "classifier_calls": 0,
       "noca_probe_calls": 0
     },
     "virtual_cursor": {
       "action_median_ms": 0.0022,
       "action_p95_ms": 0.0143,
       "pointer_preserved": true,
       "drag_hop_sec": 0.0,
       "cursor_events_emitted": 20
     },
     "antigravity_yaml_intact": true,
     "antigravity_yaml_sha256": "57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2",
     "settings_json_intact": true,
     "total_benchmark_ms": 2417.32,
     "sla_passed": true
   }
   ```

3. **Poisoned-environment `--json` run**:
   ```text
   $ TCHIKO_LIVE_NOCA=1 TCHIKO_STT_URL=http://127.0.0.1:19992 TCHIKO_TTS_URL=http://127.0.0.1:19993 TCHIKO_E2E_REAL_AGY=0 .venv/bin/python benchmarks/bench_live_mode_e2e.py --json
   Exit code: 0 (total_benchmark_ms: 2377.47)
   dispatch_p95_ms: 0.0378, classifier_calls: 0, noca_probe_calls: 0, warm_models_probes: 0,
   external_probe_status: {"TCHIKO_STT_URL": "unavailable", "TCHIKO_TTS_URL": "unavailable"},
   real_agy: {"status": "skipped", "reason": "TCHIKO_E2E_REAL_AGY=0"}, sla_passed: true
   ```

4. **Real host `agy 1.6.4` run (`--real-agy --json`, `total_benchmark_ms = 14455.48`)**:
   ```json
   "real_agy": {
     "status": "ok",
     "version": "1.6.4",
     "cold_init_ms": 2800.55,
     "cold_ttft_ms": 4398.67,
     "cold_completion_ms": 5327.74,
     "cold_conv_id": "d9289d24-97cc-481f-8cf7-4fd92e05be95",
     "prewarm_ms": 2855.79,
     "warm_turn1_ttft_ms": 1651.01,
     "warm_turn1_completion_ms": 1651.03,
     "warm_turn2_ttft_ms": 1372.7,
     "warm_turn2_completion_ms": 1372.71,
     "conv_id_reused": true,
     "speedup_x": 3.88
   }
   ```

5. **M4 E2E Test Suite (`-k "f16 or t3_19 or t4_10"`)**:
   ```text
   $ .venv/bin/python -m pytest tests/e2e_live -k "f16 or t3_19 or t4_10" -o cache_dir=/tmp/pytest_cache_m4 -v --tb=short
   ================ 2 failed, 12 passed, 208 deselected in 23.44s =================
   ```
   - **12 PASSED**: `test_t1_f16_01`..`test_t1_f16_06`, `test_t2_f16_02`, `test_t2_f16_04`, `test_t2_f16_05`, `test_t2_f16_06`, `test_t3_19`, `test_t4_10`.
   - **2 FAILED (pre-existing test bug in `tests/e2e_live/test_tier2_boundaries.py`)**:
     - `test_t2_f16_01_benchmark_handles_unreachable_local_ports_cleanly` (`test_tier2_boundaries.py:1492`): `NameError: name 'os' is not defined`
     - `test_t2_f16_03_benchmark_runs_cleanly_without_real_agy` (`test_tier2_boundaries.py:1527`): `NameError: name 'os' is not defined`
     - Verified `tests/e2e_live/test_tier2_boundaries.py:1-23` does not import `os` (before calling `os.environ.copy()` inside those two tests, before `bench_live_mode_e2e.py` is even spawned). Left untouched per exclusive write ownership (`DO NOT edit any tests/ file`).

6. **Audit file check, `config/` cleanliness & `antigravity.yaml` integrity**:
   - `missing_keywords: []`, `bad_markers: []` on `docs/LIVE_MODE_LATENCY_AUDIT.md`.
   - `ls -la config/ | grep -E '\.tmp$'` -> empty (`NO_TMP_FILES`).
   - `sha256sum antigravity.yaml` -> `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2` (exact match).
   - `git status --short benchmarks/ docs/` -> only `?? benchmarks/bench_live_mode_e2e.py` and `?? docs/LIVE_MODE_LATENCY_AUDIT.md`.

---

## 2. Logic Chain

1. **Offline-first benchmark satisfies all E2E SLAs**: By isolating all mutable paths/env vars in `_isolated_bench_env()`, using an in-process HTTP/WS mock server (`disable_nagle_algorithm=True` + `TCP_NODELAY`) and an executable NDJSON `stub_agy.py` subprocess, and gating real `agy` on `--real-agy` (unless `TCHIKO_E2E_REAL_AGY=0`), `bench_live_mode_e2e.py --json` executes in `~2.4s` (well under the `60s` E2E timeout) with `dispatch_p95_ms = 0.0367 ms < 5.0 ms`, `classifier_calls == 0`, `noca_probe_calls == 0`, and `warm_models_probes == 0` (Observations 1.2.2 & 1.2.3).
2. **Real `agy 1.6.4` benefit verified**: Running `--real-agy --json` in an isolated temporary workspace demonstrates cold `5,327.74 ms` (`2,800.55 ms` init) dropping to `1,651.03 ms` (Turn 1) and `1,372.71 ms` (Turn 2, `3.88x` faster, `conv_id_reused = true`) without touching repo files (Observation 1.2.4).
3. **E2E `T2-F16-01` & `T2-F16-03` failure attribution**: Both failures happen on `env = os.environ.copy()` inside `tests/e2e_live/test_tier2_boundaries.py:1492,1527` due to missing `import os` in that test module; running the exact same subprocess environments directly against `bench_live_mode_e2e.py` passes cleanly with exit code `0` (Observation 1.2.3 & 1.2.5).

---

## 3. Caveats

- `tests/e2e_live/test_tier2_boundaries.py` was not modified because worker write ownership is strictly scoped to `benchmarks/bench_live_mode_e2e.py` and `docs/LIVE_MODE_LATENCY_AUDIT.md`. Adding `import os` in `test_tier2_boundaries.py` is required for `T2-F16-01` and `T2-F16-03` to pass under `pytest`.
- In `stt` loopback measurements, `/v1/realtime` WS warm turns (`41.99 ms`) reflect `_MiniWebSocket` client-side back-to-back `append` + `commit` frames without `TCP_NODELAY` (loopback Nagle + delayed ACK), whereas HTTP keep-alive `/v1/audio/transcriptions` measures `0.99 ms` median (`0` new TCP accepts); both are documented transparently in `docs/LIVE_MODE_LATENCY_AUDIT.md`.

---

## 4. Conclusion

Milestone M4 deliverables `benchmarks/bench_live_mode_e2e.py` and `docs/LIVE_MODE_LATENCY_AUDIT.md` are complete, verified against real offline and `agy 1.6.4` host runs, preserve `antigravity.yaml` (`57f14a94...`) and `config/settings.json`, and pass 12/14 M4 E2E tests (with the remaining 2 blocked solely by missing `import os` in `tests/e2e_live/test_tier2_boundaries.py`).

---

## 5. Verification Method

Run sequentially from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. `.venv/bin/python -m py_compile benchmarks/bench_live_mode_e2e.py benchmarks/bench_voice_latency.py`
2. `.venv/bin/python benchmarks/bench_live_mode_e2e.py --json`
3. `TCHIKO_LIVE_NOCA=1 TCHIKO_STT_URL=http://127.0.0.1:19992 TCHIKO_TTS_URL=http://127.0.0.1:19993 TCHIKO_E2E_REAL_AGY=0 .venv/bin/python benchmarks/bench_live_mode_e2e.py --json`
4. `.venv/bin/python benchmarks/bench_live_mode_e2e.py --real-agy --json`
5. `.venv/bin/python -m pytest tests/e2e_live -k "f16 or t3_19 or t4_10" -o cache_dir=/tmp/pytest_cache_m4 -v --tb=short` (note: `T2-F16-01` and `T2-F16-03` require `import os` in `tests/e2e_live/test_tier2_boundaries.py`)
6. `ls -la config/ | grep -E '\.tmp$'` (empty) and `sha256sum antigravity.yaml` (`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`)
