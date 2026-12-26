# Milestone M4 Gate — Adversarial Verification Handoff (`challenger_m4_1`, Iteration 1)

**Verdict**: **`REQUEST_CHANGES`**
**Overall Risk Assessment**: **HIGH** (production database `config/chat_sessions.db` is mutated on every benchmark invocation, and each `run_benchmark()` call permanently leaks a server handler thread)

---

## 1. Observation

### 1.1 Production DB Mutation (`config/chat_sessions.db`)
- **Code inspected**:
  - `benchmarks/bench_live_mode_e2e.py:162`: `"""Isolate all mutable configs, YAML, DBs, env_store, env vars, and probe caches."""`
  - `benchmarks/bench_live_mode_e2e.py:195`: `chat_sessions_mod.CHAT_DB_PATH = db_path`
  - `benchmarks/bench_live_mode_e2e.py:204`: `PerSessionMem0Store.__init__.__defaults__ = (db_path, True)`
  - `tchiko/agent_engine.py:51`: `from .chat_sessions import CHAT_DB_PATH, PerSessionMem0Store`
  - `tchiko/agent_engine.py:183`: `self.sessions = PerSessionMem0Store(db_path=CHAT_DB_PATH)`
- **Empirical measurements across repeated runs**:
  - Baseline snapshot before CLI tests (`sha256sum antigravity.yaml config/*`):
    `620f8f9252b8e35dc2eff288fda0928e8c9fb2063393b73aea1b44e627d876c7  config/chat_sessions.db` (`52,527,104` bytes)
  - After CLI runs:
    `c0d3799af6f12be8729f2d4eee3493f532347c58573c21970bb18622d7f6e0d6  config/chat_sessions.db` (`58,494,976` bytes)
  - Isolated single-run check (`sha256sum config/chat_sessions.db && .venv/bin/python benchmarks/bench_live_mode_e2e.py --json >/dev/null && sha256sum config/chat_sessions.db`):
    - Before: `e1027c5cc5437f08aabe44034556cb57a1fe3f0ccaa16dc1c807dcc9be9ef626` (`58,494,976` bytes)
    - After: `a98f94af9387fe19445148b13ec1a2d3f75890692c81d8980c1f13dd5281aed0` (`61,476,864` bytes, `+2,981,888` bytes)
  - 3-run probe (`/tmp/challenge_m4_1_probe.py`) snapshot of `config/`:
    - `mutated_config_files`: `chat_sessions.db` changed from `9bc3008500c329d8221e019a27612e373b5a971378c5f5567b076e150469bf90` (`64,991,232` bytes) to `df1e5752e9217b09e27c3f7c42ac9bee5f8f5e6b87a7e6776482644a039be3cd` (`65,589,248` bytes). All other files in `config/` remained unchanged.
  - Table-level diff across a single `bench.run_benchmark(iterations=20, warmup=5, run_real_agy=False)` call:
    ```
    sha256 changed: True 3c6f138f885f -> 769a1bb51f3b
      table memories: 5389 -> 5401
      table messages: 12357 -> 12381
    ```
  - Secondary latent isolation gaps observed by inspection:
    - `benchmarks/bench_live_mode_e2e.py:885`: `toolkit = LinuxSystemToolkit(cfg)` omits `audit_log_path=tmp_path / "audit_log.jsonl"` (`tchiko/system_tools.py:104` falls back to `PROJECT_ROOT / "config" / "audit_log.jsonl"`).
    - `benchmarks/bench_live_mode_e2e.py:955-967`: `LiveModeController(...)` invokes `LiveUpgradeRuntime(config)` (`tchiko/live_upgrade.py:43-44`) using default `config/live_telemetry.sqlite` and `config/live_semantic.sqlite` *before* line `963` replaces `live_mode.upgrade` with temp paths.

### 1.2 Permanent Thread Leak (`Thread-* (process_request_thread)`)
- **Code inspected**:
  - `benchmarks/bench_live_mode_e2e.py:363-366`: `_LocalMockSttServer._Handler` sets `protocol_version = "HTTP/1.1"` with no socket timeout (`timeout = None`).
  - `benchmarks/bench_live_mode_e2e.py:473-481`: `_LocalMockSttServer.stop()` calls `self._httpd.shutdown()` and `self._httpd.server_close()` without closing accepted client sockets or shutting down pooled connections.
  - `tchiko/model_probe_cache.py:200`: `_http_pool = urllib3.PoolManager(num_pools=16, maxsize=8, retries=False)` keeps the loopback HTTP/1.1 TCP socket open in the global pool.
- **Empirical measurements**:
  - `/tmp/challenge_m4_1_probe.py` (3 calls to `bench.run_benchmark(iterations=25, warmup=5, run_real_agy=False)`, `time.sleep(0.1)` after):
    ```json
    "leaked_threads": [
      [133413445211840, "Thread-68 (process_request_thread)", true],
      [133414820763328, "Thread-4 (process_request_thread)", true],
      [133414938195648, "Thread-36 (process_request_thread)", true]
    ],
    "leaked_children": []
    ```
  - Stack inspection (`sys._current_frames()`) of the leaked thread after a single `bench.run_benchmark(iterations=20, warmup=5)`:
    ```
      File "/usr/lib/python3.13/http/server.py", line 438, in handle
        self.handle_one_request()
      File "/usr/lib/python3.13/http/server.py", line 404, in handle_one_request
        self.raw_requestline = self.rfile.readline(65537)
      File "/usr/lib/python3.13/socket.py", line 719, in readinto
        return self._sock.recv_into(b)
    ```
  - Persistence check 2.0s after `bench.run_benchmark()` returned:
    `Threads still alive 2.0s after run_benchmark(): [(138120511092416, 'Thread-4 (process_request_thread)', True)]`

### 1.3 Passing Checks Observed (CLI, Poisoned Env, Variance, SLAs, YAML/Settings Invariance)
- `py_compile`: `.venv/bin/python -m py_compile benchmarks/bench_live_mode_e2e.py` exited `0`.
- `--json`: exited `0`, `iterations=40`, `warmup_iterations=5`, `dispatch_p95_ms=0.0367`, `before_dispatch_median_ms=0.1643`, `dispatch_before_p95_ms=0.8168`, `before_classifier_calls=10`, `off_gtk_p95_ms=0.3266`, `classifier_calls=0`, `noca_probe_calls=0`, `noca_calls=0`, `warm_models_probes=0`, `ws_connection_reused=true`, `http_warm_tcp_accepts=0`, `silent_actions_enforced=true`, `silent_tts_calls=0`, `sla_passed=true`.
- `--out /tmp/chal_m4_1_out.json`: exited `0`, printed human-readable summary and wrote 2263-byte JSON file.
- `--iterations 20 --warmup 5 --json`: exited `0`, `iterations=20`, `warmup_iterations=5`, `dispatch_p95_ms=0.0372`, `sla_passed=true`.
- `--skip-agy --json` and `TCHIKO_BENCH_REAL_AGY=1 ... --skip-agy --json`: exited `0`, `real_agy={"status": "skipped", "reason": "offline_default"}`, `sla_passed=true`.
- `--real-agy --json`: exited `0`, `real_agy={"status": "ok", "version": "1.6.4", "cold_init_ms": 2870.98, "cold_ttft_ms": 4095.38, "cold_completion_ms": 5175.28, "prewarm_ms": 2958.66, "warm_turn1_completion_ms": 2123.3, "warm_turn2_completion_ms": 2460.58, "conv_id_reused": true, "speedup_x": 2.1}`, `sla_passed=true`.
- Invalid CLI arguments:
  - `--iterations 5 --json` -> exit `2`, `bench_live_mode_e2e.py: error: --iterations must be >= 20`
  - `--iterations 19 --json` -> exit `2`, `bench_live_mode_e2e.py: error: --iterations must be >= 20`
  - `--iterations 0 --json` -> exit `2`, `bench_live_mode_e2e.py: error: --iterations must be >= 20`
  - `--iterations abc --json` -> exit `2`, `bench_live_mode_e2e.py: error: argument --iterations: invalid int value: 'abc'`
  - `--warmup -1 --json` -> exit `2`, `bench_live_mode_e2e.py: error: --warmup must be >= 0`
- Poisoned environment (`TCHIKO_LIVE_NOCA=1 TCHIKO_STT_URL=http://127.0.0.1:19992 TCHIKO_TTS_URL=http://127.0.0.1:19993 TCHIKO_E2E_REAL_AGY=0 .venv/bin/python benchmarks/bench_live_mode_e2e.py --json`): exited `0`, `dispatch_p95_ms=0.0376`, `classifier_calls=0`, `noca_probe_calls=0`, `noca_calls=0`, `warm_models_probes=0`, `external_probe_status={"TCHIKO_STT_URL": "unavailable", "TCHIKO_TTS_URL": "unavailable"}`, `real_agy={"status": "skipped", "reason": "TCHIKO_E2E_REAL_AGY=0"}`, `sla_passed=true`.
- Repeated-run timing variance (`/tmp/challenge_m4_1_probe.py`, 3 runs, `iterations=25, warmup=5`):
  - `dispatch_p95_ms`: `[0.0391, 0.0364, 0.0366]` (`all_distinct_dispatch_p95=true`, all `< 5.0`)
  - `dispatch_median_ms`: `[0.0373, 0.0351, 0.0354]`
  - `stt_warm_ms`: `[41.9881, 41.9826, 42.0198]` (`all_distinct_stt_warm=true`)
  - `agy_cold_ms`: `[12.2546, 12.9586, 12.8314]` (`all_distinct_agy_cold=true`)
  - `rc_dispatch_median_ms`: `[8.091, 8.6633, 8.2083]` (`all_distinct_rc_med=true`)
  - All 3 runs: `dispatch_p95_ms < 5.0`, `classifier_calls == 0`, `noca_probe_calls == 0`, `warm_models_probes == 0`, `sla_passed == True`.
- File invariance:
  - `antigravity.yaml` SHA-256 unchanged: `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`
  - `config/settings.json` SHA-256 unchanged: `49ed98f4fa5cc01371cc37763839fc17171ece26d1515bf4847a453bc6255317`
  - `config/*.tmp`: none (`[]`)
  - Orphaned child processes: none (`[]`)

---

## 2. Logic Chain

1. Observation 1.1 shows `agent_engine.py:51` binds `CHAT_DB_PATH` by value at import time (`from .chat_sessions import CHAT_DB_PATH, PerSessionMem0Store`) and passes it explicitly on line `183` (`PerSessionMem0Store(db_path=CHAT_DB_PATH)`). Consequently, patching `chat_sessions_mod.CHAT_DB_PATH` and `PerSessionMem0Store.__init__.__defaults__` in `bench_live_mode_e2e.py:195,204` has zero effect on `TchikoAgentEngine`. During `_benchmark_remote_and_cursor`, the 12 Remote Control turns append 24 rows to `messages` and 12 rows to `memories` in the live `config/chat_sessions.db`. This directly breaks the benchmark's isolation guarantee (`bench_live_mode_e2e.py:162`).
2. Observation 1.2 shows `_LocalMockSttServer` serves HTTP/1.1 keep-alive responses without closing active client sockets on `stop()`, while `model_probe_cache._http_pool` keeps the client TCP connection open indefinitely. Thus each `run_benchmark()` invocation strands one `process_request_thread` permanently blocked in `self._sock.recv_into(b)`.
3. Observation 1.3 confirms that all CLI flags, poisoned environment scrubbing, genuine timing variances, SLA metrics (`dispatch_p95_ms < 5.0`, zero classifier/NOCA/warm probes), `antigravity.yaml` SHA-256, `config/settings.json` SHA-256, and child-process cleanup pass.
4. Because Issues 1.1 (production DB mutation) and 1.2 (permanent thread leak per benchmark invocation) were empirically reproduced, the gate cannot be approved until both are fixed.

---

## 3. Caveats

- Fresh-checkout isolation (starting with an empty `config/` directory where `live_telemetry.sqlite`, `live_semantic.sqlite`, and `audit_log.jsonl` do not yet exist) was not executed; code inspection indicates `LiveModeController(...)` (`bench_live_mode_e2e.py:955`) and `LinuxSystemToolkit(cfg)` (`bench_live_mode_e2e.py:885`) construct default paths prior to temp-path override.
- `/tmp/` temporary artifacts (`/tmp/chal_m4_1_out.json` and `/tmp/challenge_m4_1_probe.py`) were cleaned up after verification.

---

## 4. Conclusion

**Verdict: `REQUEST_CHANGES`**

`benchmarks/bench_live_mode_e2e.py` meets all latency, routing, poisoned-env, CLI, variance, and `antigravity.yaml`/`settings.json` invariance requirements, **but fails full workspace isolation and thread-leak hygiene**:

1. **[HIGH] Fix `chat_sessions.db` (and latent `config/` path) isolation in `_isolated_bench_env()` / `_build_headless_stack()`**:
   - Save and restore `agent_engine_mod.CHAT_DB_PATH = db_path` in `_isolated_bench_env()`.
   - Also patch `system_tools_mod.AUDIT_LOG_PATH` (and pass `audit_log_path=tmp_path / "audit_log.jsonl"` to `LinuxSystemToolkit`), plus patch `live_telemetry.DEFAULT_DB_PATH` and `semantic_memory.DEFAULT_MEM_PATH` (or construct `LiveUpgradeRuntime` with temp paths before `LiveModeController` touches defaults).
2. **[MEDIUM] Eliminate the `process_request_thread` leak in `_LocalMockSttServer` / teardown**:
   - Set a short socket timeout in `_Handler.setup()` (or track accepted sockets in `_LocalMockSttServer` and `shutdown(SHUT_RDWR)` + `close()` them in `stop()`).
   - Clear `model_probe_cache._http_pool` (e.g., `pool.clear()`) and call `close_realtime_ws_pool(mock_server.base_url)` on teardown, and join `_LocalMockSttServer._thread`.

---

## 5. Verification Method

Run these commands after applying fixes to verify resolution:

```bash
# 1. Verify config/chat_sessions.db and all config/* files remain byte-identical across a run
sha256sum antigravity.yaml config/settings.json config/chat_sessions.db
.venv/bin/python benchmarks/bench_live_mode_e2e.py --json >/dev/null
sha256sum antigravity.yaml config/settings.json config/chat_sessions.db

# 2. Verify zero leaked threads across repeated in-process run_benchmark() calls
.venv/bin/python -c '
import threading, time, sys
sys.path.insert(0, ".")
import benchmarks.bench_live_mode_e2e as bench
t0 = {(t.ident, t.name) for t in threading.enumerate()}
for _ in range(3):
    rep = bench.run_benchmark(iterations=20, warmup=5, run_real_agy=False)
    assert bench._check_slas(rep) == []
time.sleep(0.2)
t1 = {(t.ident, t.name) for t in threading.enumerate()}
leaked = sorted(t1 - t0)
assert not leaked, f"Leaked threads: {leaked}"
print("PASS: 0 leaked threads across 3 runs")
'
```
**Invalidation conditions**: Any change in `config/chat_sessions.db` SHA-256 or any non-empty `leaked` thread set after `run_benchmark()` returns invalidates `APPROVE`.
