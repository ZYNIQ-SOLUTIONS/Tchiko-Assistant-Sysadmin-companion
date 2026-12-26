# Forensic Audit Handoff — `auditor_m4_1` (Milestone M4 Gate, Iteration 1)

## Forensic Audit Report

**Work Product**: Milestone M4 deliverables (`benchmarks/bench_live_mode_e2e.py`, `docs/LIVE_MODE_LATENCY_AUDIT.md`, `tests/e2e_live/test_tier2_boundaries.py`)  
**Profile**: General Project (Integrity Mode: **Demo**, verified from `.agents/teamwork/ORIGINAL_REQUEST.md:8`)  
**Verdict**: **CLEAN**

### Phase Results
- **Phase 1 — Hardcoded Output Detection**: **PASS** — `benchmarks/bench_live_mode_e2e.py` (1,944 lines) computes all timings empirically via `time.perf_counter()` around real component executions and evaluates SLAs dynamically in `_check_slas(report)` (`benchmarks/bench_live_mode_e2e.py:1808-1833`). No hardcoded timing constants or fabricated PASS outputs exist.
- **Phase 1 — Facade Implementation Detection**: **PASS** — Verified `bench_live_mode_e2e.py` wires and executes real `TchikoApplication._on_voice_transcript` (`:1056, :1096, :1128`), `TchikoAgentEngine._build_context_brief` (`:1452, :1458`), `WarmAgySession.prewarm_async` & `try_run_turn` (`:1415, :1433, :1509, :1528`), `UtteranceTurnCoalescer` (`:1191-1209`), `streaming_stt.probe_models`/`transcribe_live`/`transcribe_wav_vllm` (`:1234-1288`), `RemoteControlService` over E2EE `SecureChannel` WS (`:1623-1678`), and `DesktopInputController.execute_action` (`:1689-1723`).
- **Phase 1 — Pre-Populated Artifact Detection**: **PASS** — `find . -maxdepth 3 \( -name '*.log' -o -name '*result*' -o -name '*output*' \)` returned only pre-existing `./logs/*.log` runtime logs and `./.agents/logs/e2e_stop_hook_last.log`; no fabricated result artifacts exist.
- **Phase 1 — Third-Party Code Copying (Demo Mode)**: **PASS** — All benchmark helpers (`_LocalMockSttServer`, `_RcBenchClient`, `_FakeAgyProc`, `_write_stub_agy_script`, `_FakeUInput`) are self-written Python stdlib / local test doubles matching `tests/e2e_live/conftest.py`.
- **Phase 1 — Weakened/Deleted Tests (`tests/e2e_live/test_tier2_boundaries.py`)**: **PASS** — `git diff tests/e2e_live/test_tier2_boundaries.py` shows a single 1-line addition (`+import os` at line 12, fixing `NameError` in `test_t2_f16_01` and `test_t2_f16_03` which call `os.environ.copy()`). Zero assertions, skips, or tests were weakened or removed.
- **Phase 1 — Audit Report Accuracy (`docs/LIVE_MODE_LATENCY_AUDIT.md`)**: **PASS** — Spot-checked `file:line` references against `main.py`, `tchiko/voice_engine.py`, `tchiko/streaming_stt.py`, `tchiko/model_probe_cache.py`, `tchiko/live_config.py`, `tchiko/noca_live.py`, `tchiko/antigravity_runtime.py`, `tchiko/agent_engine.py`, `tchiko/config_manager.py`, `tchiko/assistant_window.py`, `tchiko/live_mode.py`, `tchiko/desktop_agent.py`, and `tchiko/remote/service.py`; all line ranges and behaviors match. Documented metrics match independent runs within expected runtime variance.
- **Phase 2 — Build & Syntax (`py_compile`)**: **PASS** — `.venv/bin/python -m py_compile benchmarks/bench_live_mode_e2e.py benchmarks/bench_voice_latency.py tests/e2e_live/test_tier2_boundaries.py` exited `0`.
- **Phase 2 — Benchmark Execution (Offline & Real `agy`)**: **PASS** — Both `--json` (`sla_passed: true`, `dispatch_p95_ms: 0.0331`, `classifier_calls: 0`, `noca_probe_calls: 0`, `noca_calls: 0`, `warm_models_probes: 0`) and `--real-agy --json` (`status: "ok"`, `version: "1.6.4"`, `cold_completion_ms: 5402.37`, `warm_turn1_completion_ms: 1723.51`, `warm_turn2_completion_ms: 1704.69`, `conv_id_reused: true`, `speedup_x: 3.17`) exited `0`.
- **Phase 2 — E2E F16 / t3_19 / t4_10 Test Suite**: **PASS** — `.venv/bin/python -m pytest tests/e2e_live -k "f16 or t3_19 or t4_10" -o cache_dir=/tmp/pytest_cache_aud_m4_1 -v --tb=short` passed `14 passed, 208 deselected in 28.72s`.
- **Phase 2 — Config & `antigravity.yaml` Integrity**: **PASS** — `ls -la config/ | grep -E '\.tmp$'` empty; `sha256sum antigravity.yaml` remained `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2` after all executions.

---

## 1. Observation

1. **`git diff tests/e2e_live/test_tier2_boundaries.py`**:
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
   Lines 1493–1495 and 1528–1529 invoke `os.environ.copy()`. No test assertions or skips were modified.

2. **`py_compile` output**:
   ```text
   $ .venv/bin/python -m py_compile benchmarks/bench_live_mode_e2e.py benchmarks/bench_voice_latency.py tests/e2e_live/test_tier2_boundaries.py
   PY_COMPILE_OK (exit 0)
   ```

3. **Offline benchmark output (`.venv/bin/python benchmarks/bench_live_mode_e2e.py --json`, exit 0)**:
   - `iterations`: `40`, `warmup_iterations`: `5`
   - `dispatch_min_ms`: `0.0286`, `dispatch_median_ms`: `0.0297`, `dispatch_p95_ms`: `0.0331`, `dispatch_max_ms`: `0.0395`
   - `before_dispatch_median_ms`: `0.1313`, `dispatch_before_p95_ms`: `0.5941`, `before_classifier_calls`: `10`, `dispatch_speedup_x`: `17.95`
   - `off_gtk_p95_ms`: `0.4641`
   - `classifier_calls`: `0`, `noca_probe_calls`: `0`, `noca_calls`: `0`
   - `silent_actions_enforced`: `true`, `silent_tts_calls`: `0`
   - `stt`: `before_ms=651.4365`, `after_ms=42.5211`, `cold_ms=0.807`, `warm_ms=42.1131`, `p95_ms=42.9754`, `http_warm_median_ms=1.1014`, `http_warm_tcp_accepts=0`, `cold_models_probes=5`, `warm_models_probes=0`, `ws_new_handshakes_during_warm=0`, `ws_turns_served=20`, `ws_connection_reused=true`, `coalescer_before_ms=650.6295`, `coalescer_after_ms=0.408`, `unreachable_backoff_active=true`, `unreachable_repeat_probes=0`, `unreachable_skip_4x_ms=0.0043`
   - `agy`: `cold_init_ms=10.9271`, `cold_ms=12.7162`, `prewarm_ms=12.5823`, `warm_ms=0.2737`, `speedup_x=46.46`, `conv_id_reused=true`, `brief_chars_before=3327`, `brief_chars_after=861`, `brief_ms_before=21.7084`, `brief_ms_after=0.0384`, `real_agy={"status": "skipped", "reason": "offline_default"}`
   - `remote`: `rc_dispatch_median_ms=8.4748`, `rc_dispatch_p95_ms=9.0374`, `classifier_calls=0`, `noca_probe_calls=0`
   - `virtual_cursor`: `action_median_ms=0.0015`, `action_p95_ms=0.0117`, `pointer_preserved=true`, `drag_hop_sec=0.0`, `cursor_events_emitted=20`
   - `antigravity_yaml_intact`: `true`, `antigravity_yaml_sha256`: `"57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2"`, `settings_json_intact`: `true`, `total_benchmark_ms`: `2340.55`, `sla_passed`: `true`

4. **Real host `agy` benchmark output (`.venv/bin/python benchmarks/bench_live_mode_e2e.py --real-agy --json`, exit 0)**:
   - `real_agy`: `status="ok"`, `version="1.6.4"`, `cold_init_ms=2981.49`, `cold_ttft_ms=4510.44`, `cold_completion_ms=5402.37`, `prewarm_ms=2505.87`, `warm_turn1_ttft_ms=1698.29`, `warm_turn1_completion_ms=1723.51`, `warm_turn2_ttft_ms=1574.7`, `warm_turn2_completion_ms=1704.69`, `conv_id_reused=true`, `speedup_x=3.17`
   - `sla_passed`: `true`, `total_benchmark_ms`: `14370.78`

5. **Pytest E2E output**:
   ```text
   $ .venv/bin/python -m pytest tests/e2e_live -k "f16 or t3_19 or t4_10" -o cache_dir=/tmp/pytest_cache_aud_m4_1 -v --tb=short
   14 passed, 208 deselected in 28.72s
   ```
   Passed all 6 `test_t1_f16_*`, all 6 `test_t2_f16_*`, `test_t3_19_benchmark_harness_validates_all_sla_invariants`, and `test_t4_10_full_offline_benchmark_audit_and_antigravity_yaml_integrity`.

6. **Post-run workspace state**:
   - `sha256sum antigravity.yaml`: `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`
   - `ls -la config/ | grep -E '\.tmp$'`: empty (no `.tmp` files).

7. **Minor non-blocking observation on DB isolation**:
   - During benchmark/pytest runs, `config/chat_sessions.db` grew (`52924416` -> `61476864` bytes). Inspection showed `tchiko/agent_engine.py:51,183` imports `from .chat_sessions import CHAT_DB_PATH, PerSessionMem0Store` and instantiates `PerSessionMem0Store(db_path=CHAT_DB_PATH)`. Both `benchmarks/bench_live_mode_e2e.py:189` and `tests/e2e_live/conftest.py:127` patch `chat_sessions_mod.CHAT_DB_PATH = db_path` and `PerSessionMem0Store.__init__.__defaults__`, but neither patches `agent_engine_mod.CHAT_DB_PATH`.

## 2. Logic Chain

1. Under `ORIGINAL_REQUEST.md` (`Integrity mode: demo`), prohibited behaviors are hardcoded results, facade implementations, fabricated outputs/metrics, copied third-party core code, reverse-engineering tests, and weakened tests.
2. Source inspection of `benchmarks/bench_live_mode_e2e.py` (Observations 3 & 4) shows genuine execution of production modules (`TchikoApplication`, `TchikoVoiceEngine`, `UtteranceTurnCoalescer`, `streaming_stt`, `model_probe_cache`, `WarmAgySession`, `TchikoAgentEngine`, `RemoteControlService`, `DesktopInputController`) with dynamic `time.perf_counter()` measurements and real local HTTP/WS and subprocess/real-`agy` I/O.
3. Inspection of `git diff tests/e2e_live/test_tier2_boundaries.py` (Observation 1) confirms only a missing `import os` was added; all 14 M4 E2E tests execute and pass honestly (Observation 5).
4. Cross-checking `docs/LIVE_MODE_LATENCY_AUDIT.md` citations and metrics against actual source files and independent `--json` / `--real-agy --json` runs (Observations 3 & 4) confirms the documented `file:line` references, bottlenecks, external bounds, and measured numbers are authentic.
5. Observation 7 (`agent_engine_mod.CHAT_DB_PATH` not patched) is a minor isolation leak shared with pre-existing `tests/e2e_live/conftest.py` (causing `_build_context_brief(..., live_direct=False)` to see real session DB history rather than an empty DB), NOT an integrity violation or fabrication; `antigravity.yaml` and `config/settings.json` remain strictly invariant (Observation 6).

## 3. Caveats

- Only the M4-targeted E2E tests (`-k "f16 or t3_19 or t4_10"`, 14 tests) were run in this audit; the full 222-test E2E suite is scoped for Milestone M5.
- As noted in Observation 7, `benchmarks/bench_live_mode_e2e.py:_isolated_bench_env` (and `tests/e2e_live/conftest.py:isolated_tchiko_env`) do not patch `agent_engine_mod.CHAT_DB_PATH`, so `TchikoAgentEngine` opens `config/chat_sessions.db` rather than `tmp_path / "chat_sessions.db"`. Worth tightening before M5 if full DB isolation is desired, though non-blocking for M4 integrity.

## 4. Conclusion

**CLEAN** — Milestone M4 deliverables (`benchmarks/bench_live_mode_e2e.py`, `docs/LIVE_MODE_LATENCY_AUDIT.md`, and `tests/e2e_live/test_tier2_boundaries.py`) pass all Demo Mode forensic integrity checks and independent empirical verification (`py_compile`, offline `--json`, `--real-agy --json`, 14/14 M4 E2E tests, clean `config/`, and invariant `antigravity.yaml`).

## 5. Verification Method

Independently re-run:
```bash
.venv/bin/python -m py_compile benchmarks/bench_live_mode_e2e.py benchmarks/bench_voice_latency.py tests/e2e_live/test_tier2_boundaries.py
.venv/bin/python benchmarks/bench_live_mode_e2e.py --json
.venv/bin/python benchmarks/bench_live_mode_e2e.py --real-agy --json
.venv/bin/python -m pytest tests/e2e_live -k "f16 or t3_19 or t4_10" -o cache_dir=/tmp/pytest_cache_aud_m4_1 -v --tb=short
ls -la config/ | grep -E '\.tmp$'
sha256sum antigravity.yaml
```
Invalidation conditions: any non-zero exit code, `sla_passed != true`, `classifier_calls != 0`, `noca_probe_calls != 0`, `warm_models_probes != 0`, any `.tmp` file in `config/`, or `antigravity.yaml` SHA-256 differing from `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.
