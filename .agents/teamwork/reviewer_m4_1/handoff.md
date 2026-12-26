# Hard Handoff Report — `reviewer_m4_1` (Milestone M4 Gate, Iteration 1)

## Review Summary

**Verdict**: **APPROVE**

All Milestone M4 deliverables (`benchmarks/bench_live_mode_e2e.py`, `docs/LIVE_MODE_LATENCY_AUDIT.md`, and the single-line `import os` fix in `tests/e2e_live/test_tier2_boundaries.py`) pass independent code inspection, integrity auditing, adversarial CLI/environment stress-testing, `py_compile`, and all 14 M4 E2E tests (`test_t1_f16_01..06`, `test_t2_f16_01..06`, `test_t3_19`, `test_t4_10`), while preserving `antigravity.yaml` (`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`) and `config/settings.json` (`49ed98f4fa5cc01371cc37763839fc17171ece26d1515bf4847a453bc6255317`) with zero `.tmp` leftovers in `config/`.

---

## 1. Observation

### 1.1 Code & Diff Inspection

1. **`benchmarks/bench_live_mode_e2e.py` (1,944 lines)**:
   - `_isolated_bench_env()` (`160-278`): Records SHA-256 of `antigravity.yaml` and `config/settings.json` before/after, creates a `tempfile.TemporaryDirectory`, rebinds `env_store_mod`, `config_manager_mod.CONFIG_PATH` / `ANTIGRAVITY_YAML_PATH`, `agent_engine_mod.MEMORY_FILE`, `desktop_agent_mod.MACROS_PATH`, `chat_sessions_mod.CHAT_DB_PATH`, and `__init__.__defaults__` on `ConfigManager`, `DesktopActionRecorder`, `PerSessionMem0Store`, and `AdaptiveBrain`. Scrubs `_ENV_SCRUB_KEYS` (`104-118`), sets `TCHIKO_LIVE_GEMINI_SPEECH="0"` and `OPENBLAS_NUM_THREADS="1"`, resets probe/NOCA/Gemini caches before and after, and raises `RuntimeError` if either repo file mutates.
   - `_LocalMockSttServer` (`323-481`): Thread-safe HTTP/1.1 + RFC6455 WebSocket loopback server (`disable_nagle_algorithm = True`, `TCP_NODELAY = 1`, `daemon_threads = True`, `daemon=True`) serving `/v1/models`, `/v1/realtime`, `/v1/audio/transcriptions`, `/v1/chat/completions`, and `/health`, with clean `shutdown()` + `server_close()`.
   - Real before-vs-after measurements across all 4 stages:
     - **Dispatch (`_benchmark_dispatch`, `990-1165`)**: Legacy `direct_execute=False` (invoking `TchikoVoiceEngine.classify_voice_turn` against `_LocalMockSttServer`) vs M3 default (`direct_execute=True`, `silent_actions=True`, `command_path="current"`) via `TchikoApplication._on_voice_transcript` (`main.py:1012-1167`), plus off-GTK standby pool (`_StandbyDispatchPool` via `submit_live_prompt_off_gtk` with 50 ms simulated work).
     - **STT (`_benchmark_stt`, `1183-1320`)**: `UtteranceTurnCoalescer` before (`0.65s`) vs `flush_now()`, cold uncached `/v1/models` + `transcribe_wav_vllm` vs warm `model_probe_cache` + `/v1/realtime` WS reuse + `pooled_urlopen` HTTP keep-alive, plus closed ephemeral-port negative backoff (`is_probe_in_backoff`).
     - **Antigravity (`_benchmark_agy`, `1377-1595`)**: Cold one-shot `stub_agy.py -p` vs warm persistent `WarmAgySession` (`subprocess.Popen`), `_build_context_brief(..., live_direct=False)` vs `live_direct=True`, and bounded `--real-agy` path gated off by default or `TCHIKO_E2E_REAL_AGY=0` / `--skip-agy`.
     - **Remote Control & `VirtualRedCursor` (`_benchmark_remote_and_cursor`, `1598-1725`)**: Real `RemoteControlService` over `127.0.0.1` with `_RcBenchClient` performing real ECDH/HKDF/AES-256-GCM pairing and `live_voice_utterance` turns, plus `DesktopInputController.execute_action` (`_FakeUInput`, `preserve_system_pointer=True`, `0.0s` drag hop).
   - Teardown (`_teardown_stack`, `1727-1760`) cleanly shuts down `_direct_dispatch_pool`, `live_mode.stop()`, waits for `engine.active_task_count()`, stops `engine.brain.stop_scheduler()`, and calls `engine.shutdown()`.
   - CLI (`main`, `1878-1940`): Validates `--iterations >= 20` and `--warmup >= 0`; supports `--json`, `--out`, `--skip-agy`, `--real-agy`.

2. **`git diff tests/e2e_live/test_tier2_boundaries.py`**:
   ```diff
   --- a/tests/e2e_live/test_tier2_boundaries.py
   +++ b/tests/e2e_live/test_tier2_boundaries.py
   @@ -9,6 +9,7 @@ import asyncio
    import hashlib
    import io
    import json
   +import os
    import shutil
    import subprocess
    import sys
   ```
   Verified at `tests/e2e_live/test_tier2_boundaries.py:12` (resolving `os.environ.copy()` at lines `1493` and `1528`). Zero other modifications, zero weakened assertions, zero skipped tests.

3. **`docs/LIVE_MODE_LATENCY_AUDIT.md` (164 lines)**:
   - Covers all 4 R1 stages (`vad`, `stt`, `dispatch`, `antigravity`, `gtk`, `remote`), 6 external/hardware-bound limits, R4 invariants, and zero `TBD`/`TODO`/`FIXME` placeholders.
   - Spot-checked citations verified against source: `tchiko/live_config.py:98-103, 114-131`, `main.py:1012-1200, 1589-1635`, `tchiko/live_mode.py:320-322`, `tchiko/desktop_agent.py:1098`, `tchiko/remote/service.py:1532-1557`, `tchiko/assistant_window.py:1254-1269`, `tchiko/config_manager.py:1084-1097`, `tchiko/streaming_stt.py:558-757`, `tchiko/antigravity_runtime.py:207-260`.

### 1.2 Exact Sequential Verification Commands & Outputs

1. **Checksums & `py_compile`**:
   ```text
   $ sha256sum antigravity.yaml config/settings.json && .venv/bin/python -m py_compile benchmarks/bench_live_mode_e2e.py benchmarks/bench_voice_latency.py tests/e2e_live/test_tier2_boundaries.py
   57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml
   49ed98f4fa5cc01371cc37763839fc17171ece26d1515bf4847a453bc6255317  config/settings.json
   Exit code: 0
   ```

2. **Default offline `--json` run (`total_benchmark_ms = 2346.73`)**:
   ```text
   $ .venv/bin/python benchmarks/bench_live_mode_e2e.py --json
   Exit code: 0
   iterations=40, warmup_iterations=5,
   dispatch_min_ms=0.0347, dispatch_median_ms=0.0353, dispatch_p95_ms=0.0374, dispatch_max_ms=0.0391,
   before_dispatch_median_ms=0.1975, dispatch_before_p95_ms=0.3365, before_classifier_calls=10, dispatch_speedup_x=9.0,
   off_gtk_p95_ms=0.0949, classifier_calls=0, noca_probe_calls=0, noca_calls=0,
   silent_actions_enforced=true, silent_tts_calls=0, warm_models_probes=0,
   stt: before_ms=651.3629, after_ms=42.3256, cold_ms=0.8958, warm_ms=42.1195, p95_ms=43.039,
        http_warm_median_ms=0.939, http_warm_tcp_accepts=0, cold_models_probes=5, warm_models_probes=0,
        ws_new_handshakes_during_warm=0, ws_turns_served=20, ws_connection_reused=true,
        coalescer_before_ms=650.4671, coalescer_after_ms=0.2061,
        unreachable_backoff_active=true, unreachable_repeat_probes=0, unreachable_skip_4x_ms=0.0042,
   agy: cold_ms=13.1113, warm_ms=0.0455, speedup_x=288.1, conv_id_reused=true,
        brief_chars_before=3327, brief_chars_after=861, real_agy={"status": "skipped", "reason": "offline_default"},
   remote: rc_dispatch_median_ms=8.5287, rc_dispatch_p95_ms=9.5457, classifier_calls=0, noca_probe_calls=0,
   virtual_cursor: action_median_ms=0.0021, action_p95_ms=0.015, pointer_preserved=true, drag_hop_sec=0.0, cursor_events_emitted=20,
   antigravity_yaml_intact=true, antigravity_yaml_sha256="57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2",
   settings_json_intact=true, sla_passed=true
   ```

3. **Poisoned-environment `--json` run (`total_benchmark_ms = 2850.02`)**:
   ```text
   $ TCHIKO_LIVE_NOCA=1 TCHIKO_STT_URL=http://127.0.0.1:19992 TCHIKO_TTS_URL=http://127.0.0.1:19993 TCHIKO_E2E_REAL_AGY=0 .venv/bin/python benchmarks/bench_live_mode_e2e.py --json
   Exit code: 0
   dispatch_p95_ms=0.0373, classifier_calls=0, noca_probe_calls=0, noca_calls=0, warm_models_probes=0,
   external_probe_status={"TCHIKO_STT_URL": "unavailable", "TCHIKO_TTS_URL": "unavailable"},
   real_agy={"status": "skipped", "reason": "TCHIKO_E2E_REAL_AGY=0"},
   antigravity_yaml_sha256="57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2", sla_passed=true
   ```

4. **M4 Targeted E2E Suite (`14 passed`)**:
   ```text
   $ .venv/bin/python -m pytest tests/e2e_live -k "f16 or t3_19 or t4_10" -o cache_dir=/tmp/pytest_cache_rev_m4 -v --tb=short
   ===================== 14 passed, 208 deselected in 28.24s ======================
   Exit code: 0
   ```

5. **CLI Adversarial Stress-Tests (`--iterations 20 --warmup 0 --skip-agy --out` & `--iterations 10`)**:
   ```text
   $ .venv/bin/python benchmarks/bench_live_mode_e2e.py --iterations 20 --warmup 0 --skip-agy --out /tmp/bench_rev_m4.json
   Exit code: 0 (Dispatch n=20, warmup=0: p95=0.047ms, total=2336.3ms)

   $ .venv/bin/python benchmarks/bench_live_mode_e2e.py --iterations 10
   bench_live_mode_e2e.py: error: --iterations must be >= 20
   EXIT=2
   ```

6. **Linter (`ruff check`)**:
   - Not present in `.venv/bin/`; system `/home/level-78/.local/bin/ruff` ran:
     - `benchmarks/bench_live_mode_e2e.py`: 2 `B023` warnings (`1431`, `1526` — `_on_ev` / `_on_real_ev` referencing loop-scoped `t0` / `t_turn`).
     - `tests/e2e_live/test_tier2_boundaries.py`: 7 pre-existing `F401`/`F821` warnings outside the `+import os` line.

7. **Final `config/` Cleanliness & File Integrity**:
   ```text
   $ ls -la config/ | grep -E '\.tmp$' || echo "NO_TMP_FILES"
   NO_TMP_FILES
   $ sha256sum antigravity.yaml config/settings.json
   57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml
   49ed98f4fa5cc01371cc37763839fc17171ece26d1515bf4847a453bc6255317  config/settings.json
   ```

---

## Findings

### [Minor] Finding 1 — Loop-variable capture lint (`B023`) in `_benchmark_agy`
- **What**: `ruff check` flags `B023 Function definition does not bind loop variable` on `_on_ev` (`t0`) and `_on_real_ev` (`t_turn`).
- **Where**: `benchmarks/bench_live_mode_e2e.py:1431` and `benchmarks/bench_live_mode_e2e.py:1526`.
- **Why**: In Python, closures over loop variables can read stale values if invoked asynchronously after the loop advances. Here, `try_run_turn()` runs synchronously within the same iteration so there is no runtime bug, but binding defaults cleans up static lint.
- **Suggestion**: Bind `t_start: float = t0` (and `t_start: float = t_turn`) as default parameter in `_on_ev` / `_on_real_ev` if touching the file later.

### [Minor] Finding 2 — Pooled WebSocket teardown for multi-call in-process reuse
- **What**: `_benchmark_stt` leaves the cached `_MiniWebSocket` in `streaming_stt._ws_pool` until `mock_server.stop()` closes the server or the process exits.
- **Where**: `benchmarks/bench_live_mode_e2e.py:1245-1295, 1786`.
- **Why**: For CLI invocations this is harmless because the process exits immediately, and `Tchiko` handles reconnects on closed sockets. However, calling `close_realtime_ws_pool(mock_server.base_url)` in `finally` avoids leaving an unused pooled socket entry if `run_benchmark()` is imported and called repeatedly.
- **Suggestion**: Call `close_realtime_ws_pool(mock_server.base_url)` during teardown if editing `bench_live_mode_e2e.py` in a future polish pass.

---

## Verified Claims

- `bench_live_mode_e2e.py` isolates all mutable configs/DBs/env vars and never mutates `antigravity.yaml` or `config/settings.json` → verified via `_isolated_bench_env()` inspection + `sha256sum` before/after default, poisoned, and boundary CLI runs → **PASS**.
- `dispatch_p95_ms < 5.0`, `classifier_calls == 0`, `noca_probe_calls == 0`, `noca_calls == 0`, `warm_models_probes == 0` → verified via independent execution (`0.0374 ms` default, `0.0373 ms` poisoned) → **PASS**.
- `tests/e2e_live/test_tier2_boundaries.py` contains only `+import os` → verified via `git diff` → **PASS**.
- All 14 M4 E2E tests (`f16` + `t3_19` + `t4_10`) pass → verified via `pytest` (`14 passed in 28.24s`) → **PASS**.
- `docs/LIVE_MODE_LATENCY_AUDIT.md` documents all 4 pipeline stages with accurate `file:line` citations and zero `TBD`/`TODO`/`FIXME` → verified via `view_file` spot-checks across 8 modules → **PASS**.

---

## Challenge Summary

**Overall risk assessment**: **LOW**

### Challenges & Stress Tests

- **Poisoned Environment (`TCHIKO_LIVE_NOCA=1`, dead `TCHIKO_STT_URL`/`TCHIKO_TTS_URL` ports, `TCHIKO_E2E_REAL_AGY=0`)** → `_isolated_bench_env()` scrubs `TCHIKO_LIVE_NOCA` and URLs, records external probe status (`unavailable`) cleanly without stalling (`total_benchmark_ms = 2850.02 ms`), and reports `classifier_calls=0`, `noca_probe_calls=0`, `dispatch_p95_ms=0.0373 ms` → **PASS**.
- **Boundary CLI Args (`--iterations 20 --warmup 0 --skip-agy --out /tmp/bench_rev_m4.json`, `--iterations 10`)** → Minimum boundary runs cleanly (`p95=0.047 ms`); below-minimum `--iterations 10` exits with code `2` and validation error → **PASS**.
- **Integrity Audit (Anti-Cheat)** → No hardcoded benchmark timings or facade mocks; real production routers (`TchikoApplication._on_voice_transcript`, `RemoteControlService`, `DesktopInputController`, `UtteranceTurnCoalescer`, `TchikoAgentEngine`, `WarmAgySession`) run against real loopback sockets/E2EE crypto/subprocess NDJSON → **PASS**.

---

## 2. Logic Chain

1. Direct inspection of `benchmarks/bench_live_mode_e2e.py` confirms real production paths are exercised end-to-end inside `_isolated_bench_env()`, with full cleanup of pools, brain scheduler, and loopback servers (Observations 1.1.1).
2. Independent sequential executions in default, poisoned-env, and boundary CLI modes all exited `0` with `dispatch_p95_ms <= 0.047 ms < 5.0 ms`, `classifier_calls == 0`, `noca_probe_calls == 0`, `warm_models_probes == 0`, and unchanged SHA-256 digests on `antigravity.yaml` and `config/settings.json` (Observations 1.2.1–1.2.3, 1.2.5, 1.2.7).
3. `git diff tests/e2e_live/test_tier2_boundaries.py` confirms solely `+import os`, and running the M4 E2E filter passes `14/14` tests (Observations 1.1.2, 1.2.4).
4. Both `ruff` `B023` warnings and `close_realtime_ws_pool` cleanup are minor and do not affect correctness or reproducibility, warranting an `APPROVE` verdict.

## 3. Caveats

- The live host `--real-agy` execution (`agy 1.6.4`) was not re-run during this review turn (to keep review execution offline and deterministic); `worker_m4_bench/handoff.md` documented its `14.46s` run (`cold=5327.74 ms -> warm_turn2=1372.71 ms`, `3.88x`), and offline `stub_agy.py` subprocess + `TCHIKO_E2E_REAL_AGY=0` / `--skip-agy` paths were verified directly here.

## 4. Conclusion

**Verdict: APPROVE**. Milestone M4 deliverables (`benchmarks/bench_live_mode_e2e.py`, `docs/LIVE_MODE_LATENCY_AUDIT.md`, and the `+import os` fix in `tests/e2e_live/test_tier2_boundaries.py`) meet all R1–R4 and F16 acceptance criteria with verified integrity and zero regressions.

## 5. Verification Method

Run sequentially from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. `git diff tests/e2e_live/test_tier2_boundaries.py` (confirm only `+import os`)
2. `.venv/bin/python -m py_compile benchmarks/bench_live_mode_e2e.py benchmarks/bench_voice_latency.py tests/e2e_live/test_tier2_boundaries.py`
3. `.venv/bin/python benchmarks/bench_live_mode_e2e.py --json`
4. `TCHIKO_LIVE_NOCA=1 TCHIKO_STT_URL=http://127.0.0.1:19992 TCHIKO_TTS_URL=http://127.0.0.1:19993 TCHIKO_E2E_REAL_AGY=0 .venv/bin/python benchmarks/bench_live_mode_e2e.py --json`
5. `.venv/bin/python -m pytest tests/e2e_live -k "f16 or t3_19 or t4_10" -o cache_dir=/tmp/pytest_cache_rev_m4 -v --tb=short`
6. `ls -la config/ | grep -E '\.tmp$'` (empty) and `sha256sum antigravity.yaml` (`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`)
