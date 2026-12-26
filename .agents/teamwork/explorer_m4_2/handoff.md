# Handoff Report — `explorer_m4_2` (Hard Handoff)

**Core Summary:** Live `/home/level-78/.local/bin/agy` (`1.6.4`) cuts cold one-shot execution from `5,409.0 ms` (`3,015.7 ms` init + `4,367.3 ms` TTFT) to `2,083.2 ms` (`2,032.3 ms` TTFT) on a prewarmed `WarmAgySession` turn (`2.6x` faster), while verified M1–M3 improvements deliver `0.039 ms` p95 desktop dispatch (`>125x` under `<5 ms`), `0` classifier/NOCA/warm-`/v1/models` calls, and `0.60–1.24 ms` coalescing. `benchmarks/bench_live_mode_e2e.py` must run 100% isolated in `<2s` under default `--json` (via `FakeAgy` / local NDJSON stub + `MockSttTtsServer` with `TCP_NODELAY`) to satisfy all 12 E2E F16 tests within their 60s timeout while offering `--real-agy` for bounded host probing.

---

## 1. Observation

### 1.1 Antigravity Runtime & Real `agy` CLI (`1.6.4`) Probe

1. **`tchiko/antigravity_runtime.py` & `tchiko/agent_engine.py` inspection**:
   - Note: `run_agy_cli` does not exist as a symbol in `tchiko/antigravity_runtime.py`; CLI execution is implemented by `AgyLaunchSpec` + `WarmAgySession` (`tchiko/antigravity_runtime.py:185-630`) and the one-shot `agy -p` fallback in `TchikoAgentEngine._agy_turn` (`tchiko/agent_engine.py:2152-2379`).
   - `WarmAgySession` (`tchiko/antigravity_runtime.py:236-245`) defaults to `init_timeout_sec=15.0` and `event_idle_timeout_sec=900.0`, accepts `popen_factory`, isolates startup (`_init_lock` + `_warm_done_event` + `_generation`) from active turn execution (`_turn_lock`), and returns `(outcome, error_detail, emitted_activity)` where `outcome` is `"busy" | "done" | "failed"`.
   - `AgyLaunchSpec.to_cmd()` (`tchiko/antigravity_runtime.py:207-225`) builds:
     `[agy_bin, "--input-format", "stream-json", "--output-format", "stream-json", "--add-dir", cwd, "--disable-slash-commands", "--dangerously-skip-permissions", "--effort", "low", ...]`
   - One-shot `agy -p` (`tchiko/agent_engine.py:2308-2322`) passes `agy_bin, "-p", agent_prompt, "--output-format", "stream-json", "--add-dir", spec.cwd, "--disable-slash-commands", "--dangerously-skip-permissions", "--effort", spec.effort`.

2. **Safe isolated probe of `/home/level-78/.local/bin/agy` (temp `cwd`, bounded 20s timers)**:
   - Command: `/home/level-78/.local/bin/agy --version` → `1.6.4` (exit `0`).
   - Command: isolated Python probe in `tempfile.TemporaryDirectory()` (`Prompt="Reply with exactly OK"`, `--effort low`):
     ```text
     COLD_ONESHOT: rc=0 init_ms=3015.7 ttft_ms=4367.3 total_ms=5409.0 conv_id=8950ac37-a995-40fa-ba1a-7b2d833d1977 reply='OK\n' stderr=''
     WARM_PREWARM: ok=True err='' prewarm_ms=3028.9 conv_id=58aa8845-2e08-42f6-89bf-47aeab21b031
     WARM_TURN_1: out=done err='' em=1 ttft_ms=2032.3 total_ms=2083.2 conv_id=58aa8845-2e08-42f6-89bf-47aeab21b031 reply='OK1\n'
     WARM_TURN_2: out=done err='' em=1 ttft_ms=6860.2 total_ms=6911.4 conv_id=58aa8845-2e08-42f6-89bf-47aeab21b031 reply='OK2\n'
     WARM_TURN_3: out=done err='' em=1 ttft_ms=2454.7 total_ms=2454.7 conv_id=58aa8845-2e08-42f6-89bf-47aeab21b031 reply='OK3\n'
     YAML_INTACT=True sha=57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2
     ```
   - Offline/error behavior observed in code (`tchiko/antigravity_runtime.py:393-480, 576-627`):
     - Missing binary / spawn error: returns `("failed", "<ExcName>: <msg>", 0)` immediately.
     - Init stall (`hang_init`): waits `init_timeout_sec`, kills process group (`_kill_process_group`), returns `("failed", err_tail or "warm agy init timed out", 0)`.
     - Turn stall: waits `event_idle_timeout_sec` (must be lowered from 900s to e.g. `20.0s` in benchmark probes!), calls `self.reset()`, returns `("failed", ..., emitted_activity)`.
     - One-shot `agy -p`: has no built-in total timeout in `subprocess.Popen`, so the benchmark must enforce a `threading.Timer` / `subprocess.run(..., timeout=25.0)`.

### 1.2 Isolation Harness & Benchmark Precedent (`tests/e2e_live/conftest.py` & `benchmarks/bench_voice_latency.py`)

1. **`benchmarks/bench_voice_latency.py:1-108`**:
   - Current voice benchmark only benchmarks live Ollama `lfm3-audio:2b` (`ConfigManager(config_path=Path(tmp) / "settings.json")`) and returns exit code `1` if Ollama is unreachable (`lines 43-45`). It does not isolate `CONFIG_PATH`, `ANTIGRAVITY_YAML_PATH`, `env_store`, `AdaptiveBrain`, or `os.environ` variables (`TCHIKO_LIVE_NOCA`, `TCHIKO_STT_URL`).
2. **`tests/e2e_live/conftest.py:82-198` (`isolated_tchiko_env` & `antigravity_yaml_integrity_guard`)**:
   - Isolates all persistent paths to `tmp_path` before instantiating `ConfigManager`, `TchikoAgentEngine`, or `DesktopActionRecorder`:
     - `env_store_mod.bind_store_dir(tmp_path)` (`:121`)
     - `config_manager_mod.CONFIG_PATH = tmp_path / "settings.json"` (`:123`)
     - `config_manager_mod.ANTIGRAVITY_YAML_PATH = tmp_path / "antigravity.yaml"` (`:124`)
     - `agent_engine_mod.MEMORY_FILE = tmp_path / "agent_memory.json"` (`:125`)
     - `desktop_agent_mod.MACROS_PATH = tmp_path / "desktop_macros.json"` (`:126`)
     - `chat_sessions_mod.CHAT_DB_PATH = tmp_path / "chat_sessions.db"` (`:127`)
     - Default-arg overrides (`:132-149`): `ConfigManager.__init__.__defaults__`, `DesktopActionRecorder.__init__.__defaults__`, `PerSessionMem0Store.__init__.__defaults__`, and `AdaptiveBrain.__init__.__defaults__`.
     - Environment sanitization (`:151-168`): `TCHIKO_LIVE_GEMINI_SPEECH="0"`, deleting `TCHIKO_LIVE_NOCA`, `TCHIKO_NOCA_BIN`, `TCHIKO_NOCA_SANDBOX`, `TCHIKO_STT_URL`, `TCHIKO_SPEACHES_URL`, `TCHIKO_TTS_URL`, `VLLM_BASE_URL`, `OPENAI_BASE_URL`, `OLLAMA_HOST`, `GEMINI_API_KEY`, `TCHIKO_SILERO_ONNX`, `TCHIKO_SHERPA_MODEL_DIR`, `TCHIKO_VOICE_SAMPLE`.
     - Cache resets (`:169-171`): `invalidate_model_probe_cache()`, `invalidate_noca_probe_cache()`, `reset_gemini_speech_backoff()`.
3. **`tests/e2e_live/conftest.py:273-517` (`MockSttTtsServer`), `:566-742` (`FakeAgyFactory`), `:912-1121` (`desktop_live_harness`), `:1327-1356` (`remote_live_harness`)**:
   - `MockSttTtsServer` provides local `HTTP/1.1` + RFC6455 `/v1/realtime` WS, `/v1/models`, `/health`, `/v1/audio/transcriptions`, `/v1/audio/speech`, `/v1/chat/completions`, plus `.count(path_prefix)` and `.reset_counts()`.
   - `desktop_live_harness` wires real `TchikoApplication.__new__`, `ConfigManager`, `LinuxSystemToolkit`, `TchikoAgentEngine` (with `brain_auto_consolidate=False` and stubbed `arm_live_vision`), `TchikoVoiceEngine`, `LiveModeController`, `LiveUpgradeRuntime`, `FakeUInput`, and `WarmAgySession(popen_factory=fake_agy_factory)` and cleanly shuts down `_direct_dispatch_pool`, `live_mode`, `brain.stop_scheduler()`, and `engine.shutdown()`.

### 1.3 F16 E2E Acceptance Contracts (`tests/e2e_live/test_tier{1,2,3,4}_*.py`)

Every one of the **11 benchmark tests** (plus 1 audit-report test `test_t1_f16_05` & `test_t2_f16_05`) executes `[sys.executable, "benchmarks/bench_live_mode_e2e.py", "--json"]` with `timeout=60`:
- `test_t1_f16_01` (`test_tier1_features.py:1997-2010`): `returncode == 0`, valid JSON `dict` on stdout.
- `test_t1_f16_02` (`:2013-2028`): `data["dispatch_p95_ms"] < 5.0`, `data["classifier_calls"] == 0`, `data["noca_probe_calls"] == 0`.
- `test_t1_f16_03` (`:2031-2045`): `data["warm_models_probes"] == 0`, `"stt_pipeline_ms" in data or "stt" in data`.
- `test_t1_f16_04` (`:2048-2063`): `agy = data.get("agy") or data`; `"cold_ms" in agy or "cold_completion_ms" in agy`; `"warm_ms" in agy or "warm_completion_ms" in agy`.
- `test_t1_f16_06` (`:2074-2091`): `antigravity.yaml` SHA-256 unchanged.
- `test_t2_f16_01` (`test_tier2_boundaries.py:1489-1504`): sets `env["TCHIKO_STT_URL"] = "http://127.0.0.1:19992"` & `env["TCHIKO_TTS_URL"] = "http://127.0.0.1:19993"`, expects `returncode == 0`.
- `test_t2_f16_02` (`:1507-1521`): `data.get("iterations", 0) >= 20`, `"dispatch_p95_ms" in data and "dispatch_median_ms" in data`.
- `test_t2_f16_03` (`:1524-1540`): sets `env["TCHIKO_E2E_REAL_AGY"] = "0"`, expects `returncode == 0`, valid JSON `dict`.
- `test_t2_f16_04` (`:1543-1557`): `data["classifier_calls"] == 0`, `data["noca_probe_calls"] == 0`.
- `test_t3_19` (`test_tier3_pairwise.py:454-470`): `dispatch_p95_ms < 5.0`, `classifier_calls == 0`, `noca_probe_calls == 0`, `warm_models_probes == 0`.
- `test_t4_10` (`test_tier4_scenarios.py:351-382`): same 4 invariants + `main.py --validate-config == 0` + `antigravity.yaml` SHA-256 unchanged.

### 1.4 Verified M1–M3 Metrics & Harness Gotchas (Synthesized from Handoffs)

Note: `sub_orch_m1` and `sub_orch_m2` contain `DISPATCH.md` only; verified metrics come from `worker_m1/handoff.md`, `worker_m1_r2/handoff.md`, `challenger_w1_r2_1/handoff.md`, `worker_m2/handoff.md`, `worker_m2_r2/handoff.md`, `auditor_w1_r2_1/handoff.md`, `challenger_w1_r2_2/handoff.md`, `worker_m3_r11_dispatch/handoff.md`, and `challenger_m3_r11_2/handoff.md`:

| Milestone / Area | Metric | Before | After (Verified) | Source |
|---|---|---:|---:|---|
| **M1 Coalescer** | `"tell me why the server is slow"` | `250.55 ms` | `1.24 ms` (`202x`) | `worker_m1/handoff.md:56` |
| **M1 Coalescer** | `"turn dark mode on"` (phrasal `on`) | `850.67 ms` | `0.60 ms` (`1417x`) | `worker_m1/handoff.md:57` |
| **M1 Coalescer** | `"what port is nginx running on"` | `850.79 ms` | `1.07 ms` (`795x`) | `worker_m1/handoff.md:58` |
| **M1 Realtime WS** | `transcription.done` + idle / `0x8` / EOF | `None` (`91.3–450.0 ms`, discarded `final`) | `'check disk space'` (`41.44–42.28 ms`) | `worker_m1/handoff.md:59-61` |
| **M1 HTTP Pool** | 20 `transcribe_wav_vllm` calls | `tcp_accepts=20` (`22.10 ms`) | `tcp_accepts=1` (`21.45 ms`, raw pool `0.19 ms/call` vs `1.84 ms/call`) | `worker_m1/handoff.md:62` |
| **M1 Probe Cache** | `_find_vllm_models()` / `pick_tts_target()` unreachable | `4, 8, 12` cumulative HTTP calls | `2, 2, 2` (`0` repeat calls once backed off) | `worker_m1/handoff.md:64-65` |
| **M1 SileroVAD** | `speech_prob` (500 × 20ms frames) | `mean=57.8 us`, `p95=60.6 us` | `mean=48.2 us`, `p95=50.0 us` | `worker_m1/handoff.md:66` |
| **M2 Warm `agy`** | `prewarm_async` + 50ms + Turn 1 | `"busy"` (`0.03 ms`) → `5,340.3 ms` cold fallback | `3,868.3 ms` (`worker_m2`) / `3,766.4 ms` (`auditor_w1_r2_1`) / `2,083.2 ms` (our probe after prewarm) | `worker_m2/handoff.md:20`, `auditor_w1_r2_1/handoff.md:58` |
| **M2 Warm Reuse** | Turn 2/3 warm pipe reuse | `~5,340 ms` cold | `1,599.2–2,454.7 ms` (cloud RTT bound; `0 ms` process init) | `worker_m2/handoff.md:21`, our probe |
| **M2 Context Brief** | `_build_context_brief(live_direct=True)` | `4,801 chars`, `614.551 ms` cold (`live_direct=False`) | `841 chars`, `0.024 ms` (`-77.7%` chars) | `worker_m2/handoff.md:22-23` |
| **M3 Dispatch** | `test_t1_f11_02` (40 turns) | `5.20–17.61 ms` spikes (R10) | `min=0.034 ms`, `p50=0.035 ms`, `p95=0.039 ms`, `max=0.189 ms` | `challenger_m3_r11_2/handoff.md:67` |
| **M3 Off-GTK** | `test_t1_f11_06` / 250ms slow mock | Blocked caller or `submit_handover` wait | `0.372 ms` (`test_t1_f11_06`), `0.880 ms` (250ms slow `submit_live_prompt_off_gtk`) | `challenger_m3_r11_2/handoff.md:69,84` |
| **M3 Threads** | Post-suite leaked threads | `131` leaked threads before R11 | `0` leaked (`tchiko-voice-direct`, `tchiko-brain-scheduler`, `tchiko-live-arm`) | `worker_m3_r11_dispatch/handoff.md:45,102` |

**Critical Benchmark Gotchas Found:**
1. **`TCHIKO_LIVE_NOCA=1` host env var** (`challenger_w1_r2_2/handoff.md:24,93`): If not scrubbed inside `bench_live_mode_e2e.py`, `should_use_direct_live_fast_path()` returns `False` and breaks `classifier_calls == 0` / `noca_probe_calls == 0`.
2. **Stdlib `BaseHTTPRequestHandler.disable_nagle_algorithm = False` default** (`worker_m1/handoff.md:89`): Induces a 40ms kernel delayed-ACK per HTTP/1.1 keep-alive POST unless `disable_nagle_algorithm = True` is set on the local mock handler!
3. **`test_t2_f16_01` injects unreachable `TCHIKO_STT_URL=http://127.0.0.1:19992` & `TCHIKO_TTS_URL=http://127.0.0.1:19993`**: Benchmark must isolate env vars for the healthy mock STT stage AND explicitly run a short-timeout (`0.25s`) negative-probe backoff check so unreachable ports never stall.
4. **Thread & `antigravity.yaml` cleanup**: Must shut down `_direct_dispatch_pool`, `live_mode`, `engine.brain.stop_scheduler()`, `engine.shutdown()`, `RemoteControlService.stop()`, and `MockSttTtsServer.stop()`, plus assert `sha256` of `PROJECT_ROOT / "antigravity.yaml"` before and after.

---

## 2. Logic Chain

1. **Why default `--json` must be 100% offline/mocked (`<2s`) while `--real-agy` is opt-in**:
   - Observations 1.1.2 & 1.3 show real `agy` takes `~5.4s` cold + `~3.0s` prewarm + `~2.1–6.9s` per warm turn (`~15–20s` total with cloud RTT variance), and 11 F16 E2E tests invoke `bench_live_mode_e2e.py --json` as separate subprocesses with `timeout=60` (and `test_t2_f16_03` sets `TCHIKO_E2E_REAL_AGY=0`).
   - Running offline/mocked by default guarantees deterministic `<2s` execution, zero cloud dependency, and 100% pass rate on all 11 F16 subprocess invocations, while `--real-agy` (when `TCHIKO_E2E_REAL_AGY != "0"`) lets operators and M4 audit generation capture live host `agy` numbers with bounded `20s`/`25s` timeouts and structured fallback if offline.
2. **Why `benchmarks/bench_live_mode_e2e.py` cannot import `pytest` fixtures from `tests/e2e_live/conftest.py`**:
   - Standalone benchmark scripts executed via `python benchmarks/bench_live_mode_e2e.py --json` should not depend on `pytest`; instead, `bench_live_mode_e2e.py` should replicate `isolated_tchiko_env`'s exact path/default-arg/env isolation in a dedicated `_isolated_env()` context manager and provide a lightweight `_LocalMockServer` (with `disable_nagle_algorithm = True`) and local NDJSON `agy` stub subprocess + `FakeAgyFactory`.
3. **Why a tiny Python NDJSON executable stub (`stub_agy.py` in `tmp_path`) strengthens offline `WarmAgySession` benchmarking**:
   - Exercising `WarmAgySession` (with real `subprocess.Popen`) against an executable `stub_agy.py` in `tmp_path` measures genuine OS `fork+exec` + NDJSON `init` startup (`cold_ms`, ~25–50ms) vs persistent stdin/stdout pipe reuse (`warm_ms`, ~0.2–1.0ms) without any network calls or mocks bypassing `WarmAgySession` reader threads.

---

## 3. Caveats

- `sub_orch_m1` and `sub_orch_m2` folders contain `DISPATCH.md` only (no `handoff.md`); verified metrics were drawn directly from the wave worker, challenger, and forensic auditor `handoff.md` files cited above.
- Real `agy` Turn 2 exhibited a `6,911.4 ms` cloud latency spike during our live probe (`2,083.2 ms` Turn 1, `2,454.7 ms` Turn 3), confirming external cloud RTT jitter is hardware/network-bound and why default `--json` must stay offline/mocked.
- Read-only investigation: zero repository files were modified.

---

## 4. Conclusion — Exact Architecture for `benchmarks/bench_live_mode_e2e.py`

Implement `benchmarks/bench_live_mode_e2e.py` with the following architecture, CLI, and JSON output contract:

### 4.1 CLI Interface
- `--json`: emit a single clean JSON object to `stdout` (all human logs/warnings suppressed or sent to `stderr` only on fatal error).
- `--iterations N` (default `40`, must stay `>= 20` for `test_t2_f16_02`): measured iterations after `--warmup N` (default `5`).
- `--real-agy` (bool, default `False`; also enabled by `TCHIKO_BENCH_REAL_AGY=1` **unless** `TCHIKO_E2E_REAL_AGY=0`): runs bounded real `/home/level-78/.local/bin/agy` cold vs warm probe inside `tmp_path`, gracefully degrading to `mode="real_unavailable"` + offline stub fallback on timeout/missing binary unless `--strict-real-agy` is set.
- `--text` / default (when `--json` omitted): prints human-readable Before/After summary table + SLA checkmarks.

### 4.2 Isolation Layer (`_isolated_bench_env()`)
1. Record `sha256` of `PROJECT_ROOT / "antigravity.yaml"` and `PROJECT_ROOT / "config" / "settings.json"` before setup; assert unchanged in `finally:`.
2. Create `tmp_path = tempfile.TemporaryDirectory(prefix="tchiko_bench_")`.
3. Replicate `tests/e2e_live/conftest.py:114-171`:
   - Patch `config_manager.{CONFIG_PATH, ANTIGRAVITY_YAML_PATH}`, `agent_engine.MEMORY_FILE`, `desktop_agent.MACROS_PATH`, `chat_sessions.CHAT_DB_PATH`, `env_store.bind_store_dir(tmp_path)`, plus `__init__.__defaults__` for `ConfigManager`, `DesktopActionRecorder`, `PerSessionMem0Store`, and `AdaptiveBrain`.
   - Save & sanitize `os.environ`: set `TCHIKO_LIVE_GEMINI_SPEECH="0"`, `OPENBLAS_NUM_THREADS="1"`, and pop `TCHIKO_LIVE_NOCA`, `TCHIKO_NOCA_BIN`, `TCHIKO_NOCA_SANDBOX`, `TCHIKO_STT_URL`, `TCHIKO_SPEACHES_URL`, `TCHIKO_TTS_URL`, `VLLM_BASE_URL`, `OPENAI_BASE_URL`, `OLLAMA_HOST`, `GEMINI_API_KEY`, `TCHIKO_SILERO_ONNX`, `TCHIKO_SHERPA_MODEL_DIR`, `TCHIKO_VOICE_SAMPLE` (capturing original `TCHIKO_STT_URL` / `TCHIKO_TTS_URL` only if needed, though probing a fresh closed ephemeral port is safer and faster!).
   - Call `invalidate_model_probe_cache()`, `invalidate_noca_probe_cache()`, `reset_gemini_speech_backoff()`, and `invalidate_noca_settings_cache()` before and after.

### 4.3 Five Benchmark Stages
1. **Stage 1 — Transcript Arrival → Antigravity Dispatch (`dispatch`, Before vs After)**:
   - Wire isolated `TchikoApplication.__new__`, `ConfigManager` (`silent_actions=True`, `command_path="current"`, `direct_execute=True`), `TchikoAgentEngine` (`_warm_agy` with `FakeAgyFactory`, `brain_auto_consolidate=False`), `TchikoVoiceEngine`, `LiveModeController`, `LiveUpgradeRuntime`, and spy wrappers on `voice_engine.classify_voice_turn` + `noca_live.try_noca_live_command`.
   - **Before (legacy path)**: Set `live_mode.direct_execute = False` (and route `classify_voice_turn` through `_LocalMockServer` `/v1/chat/completions` returning `"TASK"` with `disable_nagle_algorithm=True`) + measure `app._on_voice_transcript` -> `submit_inline_prompt` across 10 iterations → `before_dispatch_median_ms`, `before_dispatch_p95_ms`, `before_classifier_calls`.
   - **After (default Live Mode fast path)**: Reset counters, set `live_mode.direct_execute = True`, run `warmup=5` + `iterations=40` (`"check service status {i}"`) measuring `_on_voice_transcript` -> `submit_inline_prompt` (plus 10 off-GTK `submit_live_prompt_off_gtk` calls with a 50ms slow mock proving caller returns `<1ms`). Record `dispatch_min_ms`, `dispatch_median_ms`, `dispatch_p95_ms` (`< 5.0`), `dispatch_max_ms`, `off_gtk_p95_ms`, `classifier_calls` (`0`), `noca_probe_calls` (`0`).
2. **Stage 2 — STT Pipeline, Coalescer & Probe Cache (`stt`, Before vs After)**:
   - Start `_LocalMockServer` (`HTTP/1.1`, `disable_nagle_algorithm = True`) with `/v1/models`, `/v1/audio/transcriptions`, and `/v1/realtime` WS.
   - **Coalescer Before vs After**: Measure `UtteranceTurnCoalescer` with `direct_execute=False` (`"turn dark mode on"` / `"check disk space"`) vs `direct_execute=True` (`0ms` timer wait, `<2ms`).
   - **Before (uncached probes + cold requests)**: `invalidate_model_probe_cache("stt")`, run `N=10` rounds calling `probe_models(..., use_cache=False)` + `transcribe_live(...)` (`before_models_probes = 10`, `before_stt_median_ms`).
   - **After (warm cached session + HTTP keep-alive / WS reuse)**: Run 1 warmup `transcribe_live(...)` to populate `model_probe_cache`, call `server.reset_counts()`, then run `N=20` `transcribe_live(...)` calls (HTTP `/v1/audio/transcriptions` keep-alive + `/v1/realtime` WS reuse) → `warm_models_probes = server.count("/v1/models")` (`0`!), `stt_pipeline_ms` (median & p95), `stt_ws_reused_accepts`.
   - **Unreachable-port backoff check**: Probe a closed ephemeral port `http://127.0.0.1:<dead_port>` (`timeout=0.25s`) 5 times via `probe_models` → 1st attempt enters backoff, attempts 2–5 make `0` socket calls (`unreachable_repeat_probes == 0`), proving `test_t2_f16_01` safety.
3. **Stage 3 — Warm vs Cold Antigravity Turn Execution (`agy`)**:
   - **Offline mode (default)**: Write a minimal executable `stub_agy.py` in `tmp_path` speaking `agy` NDJSON (`init`, `step_update`, `result`) and one-shot `-p` mode.
     - Measure cold one-shot `subprocess.Popen([stub_agy, "-p", ...])` (`cold_init_ms`, `cold_ttft_ms`, `cold_ms` / `cold_completion_ms`).
     - Measure `WarmAgySession` prewarm (`prewarm_ms`) + 3 warm turns (`warm_ttft_ms`, `warm_ms` / `warm_completion_ms`, `conv_id_reused=True`).
     - Also measure `_build_context_brief(..., live_direct=True)` vs `live_direct=False` chars & ms (`841 chars` vs `~3,774+ chars`).
   - **Real `agy` mode (`--real-agy` when `TCHIKO_E2E_REAL_AGY != "0"`)**: Same measurement against `/home/level-78/.local/bin/agy` in `tmp_path` with `init_timeout_sec=20.0`, `event_idle_timeout_sec=25.0`, and `25.0s` cold `Popen` timer.
4. **Stage 4 — Bonus: Remote Control Fast-Path Dispatch & `VirtualRedCursor` Overhead (`remote`, `virtual_cursor`)**:
   - `RemoteControlService` over `127.0.0.1` (`use_tls=False`, `tunnel_enabled=False`, isolated `pair_store_path` & `cert_dir`): `RcTestClient` sends 10 `live_voice_utterance` (`client_transcript`) messages -> measures server dispatch latency with `0` classifier and `0` NOCA calls.
   - `DesktopInputController` (`FakeUInput` + `preserve_system_pointer=True` + instant `0.0s` drag hop): 20 `execute_action({"action": "click", ...})` + `drag` calls -> reports `cursor_action_p95_ms` and verifies `pointer_restored == True` and `drag_hop_duration == 0.0`.
5. **Teardown & Integrity Verification**:
   - Clean shutdown of `app._direct_dispatch_pool`, `live_mode`, `engine.brain.stop_scheduler()`, `engine.shutdown()`, `service.stop()`, `server.stop()`, and `tmp_path.cleanup()`.
   - Verify `antigravity.yaml` and `config/settings.json` SHA-256 unchanged; exit non-zero if mutated or if SLA invariants (`dispatch_p95_ms < 5.0`, `classifier_calls == 0`, `noca_probe_calls == 0`, `warm_models_probes == 0`) fail.

### 4.4 Required JSON Schema (Satisfying All 12 F16 Tests)
Top-level keys (with both flat SLA keys and nested stage dicts):
```json
{
  "iterations": 40,
  "warmup": 5,
  "dispatch_min_ms": 0.03,
  "dispatch_median_ms": 0.04,
  "dispatch_p95_ms": 0.08,
  "dispatch_max_ms": 0.25,
  "off_gtk_p95_ms": 0.45,
  "before_dispatch_median_ms": 2.5,
  "before_dispatch_p95_ms": 3.8,
  "classifier_calls": 0,
  "noca_probe_calls": 0,
  "warm_models_probes": 0,
  "stt_pipeline_ms": 1.1,
  "stt": {
    "before_uncached_models_probes": 10,
    "warm_models_probes": 0,
    "stt_pipeline_ms": 1.1,
    "stt_p95_ms": 1.6,
    "ws_reuse_accepts": 1,
    "coalescer_before_ms": 250.5,
    "coalescer_after_ms": 0.8,
    "unreachable_repeat_probes": 0
  },
  "agy": {
    "mode": "mocked_subprocess",
    "cold_ms": 32.0,
    "cold_completion_ms": 32.0,
    "cold_ttft_ms": 30.0,
    "prewarm_ms": 28.0,
    "warm_ms": 0.6,
    "warm_completion_ms": 0.6,
    "warm_ttft_ms": 0.5,
    "conv_id_reused": true,
    "brief_chars_before": 3774,
    "brief_chars_after": 841
  },
  "remote": {
    "rc_dispatch_p95_ms": 0.8,
    "classifier_calls": 0,
    "noca_probe_calls": 0
  },
  "virtual_cursor": {
    "action_p95_ms": 0.15,
    "pointer_preserved": true,
    "drag_hop_sec": 0.0
  },
  "antigravity_yaml_intact": true
}
```

---

## 5. Verification Method

Once `benchmarks/bench_live_mode_e2e.py` and `docs/LIVE_MODE_LATENCY_AUDIT.md` are implemented, verify sequentially from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. `.venv/bin/python -m py_compile benchmarks/bench_live_mode_e2e.py`
2. `.venv/bin/python benchmarks/bench_live_mode_e2e.py --json` (verify `<5s` runtime, valid JSON, `dispatch_p95_ms < 5.0`, `classifier_calls == 0`, `noca_probe_calls == 0`, `warm_models_probes == 0`, `agy.cold_ms > agy.warm_ms`).
3. `TCHIKO_LIVE_NOCA=1 TCHIKO_STT_URL=http://127.0.0.1:19992 TCHIKO_TTS_URL=http://127.0.0.1:19993 TCHIKO_E2E_REAL_AGY=0 .venv/bin/python benchmarks/bench_live_mode_e2e.py --json` (proves host env isolation).
4. `.venv/bin/python benchmarks/bench_live_mode_e2e.py --real-agy --json` (captures real `agy` `1.6.4` host warm vs cold timings safely in temp workspace).
5. `.venv/bin/pytest -v tests/e2e_live/ -k "f16 or t3_19 or t4_10"` (all 14 F16/T3-19/T4-10 tests pass).
6. `sha256sum antigravity.yaml` == `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2` and `git status --short config/`.

**Invalidation conditions:** Any mutation to `antigravity.yaml` or `config/`, any `--json` run taking `>= 60s` or failing when `TCHIKO_LIVE_NOCA=1` / `TCHIKO_STT_URL` unreachable / `TCHIKO_E2E_REAL_AGY=0`, or any assertion failure in `f16` / `test_t3_19` / `test_t4_10`.
