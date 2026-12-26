# Handoff Report — `spec_miner_m4_1` (`M4` Specifications)

## 1. Observation

All authoritative M4 specifications were extracted directly from `ORIGINAL_REQUEST.md`, `PROJECT.md`, `TEST_READY.md`, `TEST_INFRA.md`, all 14 M4 E2E tests (`f16 or t3_19 or t4_10`), `tests/e2e_live/conftest.py`, `.agents/teamwork/spec_miner_e2e/e2e_spec.md`, `benchmarks/bench_voice_latency.py`, `benchmarks/run_learning_benchmark.py`, `docs/*.md`, and core runtime modules (`tchiko/antigravity_runtime.py`, `tchiko/live_config.py`, `tchiko/model_probe_cache.py`, `tchiko/streaming_stt.py`, `tchiko/noca_live.py`, `main.py`).

### 1.1 Exact E2E Test Assertions (All 14 M4 Tests)

| Test ID | File:Lines | Exact Invocation / Environment | Exact Assertions & Observable Contract |
|---|---|---|---|
| `T1-F16-01` | `tests/e2e_live/test_tier1_features.py:1997-2010` | `[sys.executable, "benchmarks/bench_live_mode_e2e.py", "--json"]`, `cwd=PROJECT_ROOT`, `timeout=60` | `bench.is_file()`, `returncode == 0`, `json.loads(proc.stdout)` is `dict`. |
| `T1-F16-02` | `tests/e2e_live/test_tier1_features.py:2013-2028` | Same (`--json`) | `returncode == 0`, `data["dispatch_p95_ms"] < 5.0`, `data["classifier_calls"] == 0`, `data["noca_probe_calls"] == 0`. |
| `T1-F16-03` | `tests/e2e_live/test_tier1_features.py:2031-2045` | Same (`--json`) | `returncode == 0`, `data["warm_models_probes"] == 0`, `"stt_pipeline_ms" in data or "stt" in data`. |
| `T1-F16-04` | `tests/e2e_live/test_tier1_features.py:2048-2063` | Same (`--json`) | `returncode == 0`, `agy = data.get("agy") or data`, `"cold_ms" in agy or "cold_completion_ms" in agy`, `"warm_ms" in agy or "warm_completion_ms" in agy`. |
| `T1-F16-05` | `tests/e2e_live/test_tier1_features.py:2066-2071` | File read `docs/LIVE_MODE_LATENCY_AUDIT.md` | `audit.is_file()`, `audit.read_text(encoding="utf-8").lower()` contains every term in `("vad", "stt", "dispatch", "antigravity", "gtk", "remote")`. |
| `T1-F16-06` | `tests/e2e_live/test_tier1_features.py:2074-2091` | Same (`--json`) + `antigravity_yaml_integrity_guard` | `returncode == 0`, `sha256(PROJECT_ROOT / "antigravity.yaml")` before == after. |
| `T2-F16-01` | `tests/e2e_live/test_tier2_boundaries.py:1489-1504` | `--json` with `TCHIKO_STT_URL="http://127.0.0.1:19992"`, `TCHIKO_TTS_URL="http://127.0.0.1:19993"`, `timeout=60` | `returncode == 0` (unreachable external ports handled cleanly without crash or timeout). |
| `T2-F16-02` | `tests/e2e_live/test_tier2_boundaries.py:1507-1521` | Same (`--json`) | `returncode == 0`, `data.get("iterations", 0) >= 20`, `"dispatch_p95_ms" in data and "dispatch_median_ms" in data`. |
| `T2-F16-03` | `tests/e2e_live/test_tier2_boundaries.py:1524-1540` | `--json` with `TCHIKO_E2E_REAL_AGY="0"`, `timeout=60` | `returncode == 0`, `isinstance(json.loads(proc.stdout), dict)`. |
| `T2-F16-04` | `tests/e2e_live/test_tier2_boundaries.py:1543-1557` | Same (`--json`) | `returncode == 0`, `data["classifier_calls"] == 0`, `data["noca_probe_calls"] == 0`. |
| `T2-F16-05` | `tests/e2e_live/test_tier2_boundaries.py:1560-1565` | File read `docs/LIVE_MODE_LATENCY_AUDIT.md` | `audit.is_file()`, none of `("TBD", "TODO", "FIXME")` in `audit.read_text(encoding="utf-8")`. |
| `T2-F16-06` | `tests/e2e_live/test_tier2_boundaries.py:1568-1573` | `py_compile.compile("benchmarks/bench_voice_latency.py", doraise=True)` | Existing `bench_voice_latency.py` compiles cleanly (`bench_voice_latency.py` must not be broken). |
| `T3-19` | `tests/e2e_live/test_tier3_pairwise.py:454-470` | Same (`--json`) | `returncode == 0`, `data["dispatch_p95_ms"] < 5.0`, `data["classifier_calls"] == 0`, `data["noca_probe_calls"] == 0`, `data["warm_models_probes"] == 0`. |
| `T4-10` | `tests/e2e_live/test_tier4_scenarios.py:351-382` | `isolated_tchiko_env`, `--json`, `main.py --validate-config` | Both `bench` and `audit` exist, `returncode == 0`, `dispatch_p95_ms < 5.0`, `classifier_calls == 0`, `noca_probe_calls == 0`, `warm_models_probes == 0`, `main_mod.main() == 0`, `antigravity.yaml` SHA-256 unchanged. |

### 1.2 Authoritative Requirements (`ORIGINAL_REQUEST.md`, `PROJECT.md`, `e2e_spec.md`)

- **`ORIGINAL_REQUEST.md:12`**: `/home/level-78/.local/bin/agy` version `1.6.4` is installed locally (verified via `ls -la` + `--version` -> `1.6.4`). `google-antigravity` Python SDK is optional and not installed in `.venv`.
- **`ORIGINAL_REQUEST.md:13,66` & `PROJECT.md:15`**: `PROJECT_ROOT / "antigravity.yaml"` has `mode: autonomous` and `tool_execution_policy: always-proceed` (SHA-256 `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2` per `TEST_READY.md:20`) and must remain unmodified. `tests/e2e_live/conftest.py:90-104` also guards `PROJECT_ROOT / "config" / "settings.json"`.
- **`ORIGINAL_REQUEST.md:30`**: R1 requires auditing the full codebase (`tchiko/live_mode.py`, `main.py`, `tchiko/noca_live.py`, `tchiko/voice_engine.py`, `tchiko/remote/service.py`, `tchiko/streaming_stt.py`, `tchiko/gemini_speech.py`, `tchiko/agent_engine.py`, `tchiko/antigravity_runtime.py`) and producing a concise bottleneck report ranking every remaining latency source (with measured or code-backed estimates) across:
  - (a) mic/VAD/STT audio-to-text
  - (b) transcript-to-agent dispatch
  - (c) agent execution
  - (d) GTK/UI and Remote Control handoffs
- **`ORIGINAL_REQUEST.md:50-54`**: Acceptance Criteria:
  - Reproducible benchmark script (no external GPU servers required for mocked/local STT & routing stages; real `agy` timings when available) measuring **before vs. after** latency for:
    1. End-of-speech / transcript arrival → Antigravity dispatch (`<5ms` p95 on mocked/direct path, zero HTTP classifier calls, zero NOCA probe calls on default path).
    2. STT dispatch pipeline overhead (mocked server round-trip including connection/probe handling, showing zero redundant `/v1/models` probes on warm sessions).
    3. Warm vs. cold Antigravity turn execution (TTFT and completion time on local host using `agy` when reachable).
  - Written audit report summarizing every bottleneck found, which ones were fixed, measured before/after numbers, and any remaining external/hardware-bound limits (e.g., cloud RTT, Wayland pointer restore).
- **`.agents/teamwork/spec_miner_e2e/e2e_spec.md:252-254,414-419,463`**:
  - `T1-F16-03`: Warm-session `warm_models_probes == 0` (after initial session probe) and reports before-vs-after STT pipeline ms.
  - `T1-F16-04`: Reports both cold and warm TTFT + completion ms, showing warm session eliminates process startup overhead (mocked offline + optional real `agy`).
  - `T2-F16-01`: External unreachable `:8000-:8004` / `:11434` / `TCHIKO_STT_URL` / `TCHIKO_TTS_URL` marked unavailable/skipped cleanly without failing.
  - `T2-F16-02`: `iterations >= 20`, reports `min`, `median`, `p95`, `max` in ms; warmup iteration excluded from steady-state stats.
  - `T2-F16-03`: When `agy` missing or `TCHIKO_E2E_REAL_AGY=0`, mocked warm-vs-cold succeeds and real `agy` section reports `skipped` cleanly.
  - `T2-F16-04`: Includes explicit assertions/fields for `classifier_calls == 0`, `noca_calls == 0` (`noca_probe_calls == 0`), and `silent_actions` enforcement.

### 1.3 Existing Benchmark & Documentation Conventions

- **`benchmarks/bench_voice_latency.py:18-32,106-107`**:
  - Resolves `ROOT = Path(__file__).resolve().parent.parent` and inserts into `sys.path`.
  - Uses `tempfile.TemporaryDirectory()` for isolated `ConfigManager(config_path=Path(tmp) / "settings.json")`.
  - Entry point `def main() -> int:` returning `0` on success; `if __name__ == "__main__": raise SystemExit(main())`.
  - Prints structured section headers (`=== ... ===`) and millisecond timing metrics (`:6.1f ms` / `:6.2f ms`) with speedup factors (`x faster`).
- **`benchmarks/run_learning_benchmark.py:1-40,583-642`**:
  - Module docstring summarizing pillars and JSON + terminal summary output.
  - `from __future__ import annotations`, `PROJECT_ROOT = Path(__file__).resolve().parent.parent`.
  - Supports writing full JSON report to an output file (`Path(...)`) and printing a concise human-readable terminal table.
- **`docs/` (`LIVE_MODE.md`, `ARCHITECTURE.md`, `API.md`, `NOCA_LIVE_MODE.md`, `DEPLOYMENT.md`, `TROUBLESHOOTING.md`)**:
  - Clean Markdown with `# Title`, concise summary paragraph, numbered/named `##` sections, Markdown tables for quantitative results/configs, fenced ```bash / ```json blocks, exact `tchiko/<module>.py` symbol citations, and honest separation of locally measured figures vs. external/hardware-bound limits (`docs/LIVE_MODE.md:138-154`, `docs/NOCA_LIVE_MODE.md:54-73`).

---

## Features Discovered

| # | Category | Feature | Description | Inputs | Outputs | Error Behavior | Discovered Via |
|---|---|---|---|---|---|---|---|
| 1 | Benchmark CLI & Isolation | `benchmarks/bench_live_mode_e2e.py` CLI & isolation | Offline-first, self-contained E2E latency benchmark isolating `CONFIG_PATH`, `ANTIGRAVITY_YAML_PATH`, `MEMORY_FILE`, `MACROS_PATH`, `CHAT_DB_PATH`, `env_store`, and probe caches into `tempfile.TemporaryDirectory()`. | CLI flags: `--json` (emit JSON to stdout only), `--out <path>` (write JSON report to file), `--iterations <int>` (default `>= 20`, e.g. `25`), `--warmup <int>` (default `>= 2`), `--skip-agy` (skip real `agy` probe), `--real-agy` (opt-in real `agy` measurement; also honors `TCHIKO_E2E_REAL_AGY=1` / `0`). | Exit code `0` on SLA pass; valid JSON dict to stdout when `--json` is passed (or human-readable summary otherwise). Zero mutation to `PROJECT_ROOT/antigravity.yaml` or `config/settings.json`. | Non-zero exit if SLA assertions fail or invalid JSON/path; never crashes on unreachable external ports (`T2-F16-01`) or missing `agy` (`T2-F16-03`). | `T1-F16-01`, `T1-F16-06`, `T2-F16-01`, `T2-F16-02`, `T2-F16-03`, `T4-10`, `conftest.py:90-198`, `bench_voice_latency.py:30-32` |
| 2 | Benchmark Stage 1 (Dispatch) | Before vs. After Transcript → Antigravity Dispatch Latency | Benchmarks legacy slow path (simulated/measured `classify_voice_turn` HTTP + `noca_live` probe + `ConversationAnalyzer` overhead) vs. M3 direct fast path (`TchikoApplication._on_voice_transcript` -> `should_use_direct_live_fast_path` -> `TchikoAgentEngine.process_prompt_async(..., live_direct=True)` -> `WarmAgySession`) over `iterations >= 20` after warmup. | `iterations >= 20`, warmup turns excluded, local loopback `MockSttTtsServer` + `FakeAgyFactory` (or real `TchikoApplication` headless router). | JSON fields: `iterations` (`>= 20`), `warmup_iterations`, `dispatch_min_ms`, `dispatch_median_ms`, `dispatch_p95_ms` (`< 5.0`), `dispatch_max_ms`, `dispatch_before_p95_ms`, `dispatch_speedup_x`, `classifier_calls` (`== 0`), `noca_probe_calls` (`== 0`), `noca_calls` (`== 0`), `silent_actions_enforced` (`True`), `silent_tts_calls` (`== 0`). | Fails/returns non-zero if `dispatch_p95_ms >= 5.0`, `classifier_calls != 0`, or `noca_probe_calls != 0`. | `T1-F16-02`, `T2-F16-02`, `T2-F16-04`, `T3-19`, `T4-10`, `ORIGINAL_REQUEST.md:51`, `e2e_spec.md:415,417` |
| 3 | Benchmark Stage 2 (STT Pipeline) | STT Dispatch Pipeline Overhead & Probe Cache Verification | Measures mocked STT round-trip (cold uncached `/v1/models` + `/v1/audio/transcriptions` + coalescer wait vs. warm session `transcribe_live` with `model_probe_cache` + HTTP `pooled_urlopen` keep-alive + `UtteranceTurnCoalescer` 0ms flush) and verifies zero redundant `/v1/models` probes on warm turns. Also checks pre-configured external `TCHIKO_STT_URL`/`TCHIKO_TTS_URL` reachability gracefully with short timeout. | Local ephemeral `127.0.0.1:0` HTTP+WS server (`MockSttTtsServer`-style); ignores/safely reports unreachable external `TCHIKO_STT_URL` (`127.0.0.1:19992`) / `TCHIKO_TTS_URL` (`127.0.0.1:19993`) without failing offline run. | JSON fields: `warm_models_probes` (`== 0`), `cold_models_probes` (`>= 1`), `stt_pipeline_ms` (and nested `"stt"` dict with `before_ms`, `after_ms`, `cold_ms`, `warm_ms`, `p95_ms`, `warm_models_probes`, `external_probe_status`). | If external env URLs are unreachable, records `"status": "unavailable"`/`"skipped"` and continues offline benchmark cleanly with exit code `0`. | `T1-F16-03`, `T2-F16-01`, `T3-19`, `T4-10`, `ORIGINAL_REQUEST.md:52`, `streaming_stt.py:181-213,784-858`, `model_probe_cache.py:30-278` |
| 4 | Benchmark Stage 3 (Antigravity) | Warm vs. Cold Antigravity Execution (`FakeAgy` + Optional Real `agy`) | Measures cold `agy` process startup + `init` + turn TTFT & completion vs. warm persistent `WarmAgySession` TTFT & completion. Mocked `FakeAgy` comparison always runs offline; real `/home/level-78/.local/bin/agy` runs only when explicitly requested (`--real-agy` or `TCHIKO_E2E_REAL_AGY=1`) and NOT disabled (`--skip-agy` or `TCHIKO_E2E_REAL_AGY=0`) and binary exists. | `FakeAgy` (simulated or measured cold init vs. warm turn), optional real `agy` CLI (`--input-format stream-json --output-format stream-json --disable-slash-commands --effort low`) in isolated `tmp_path` cwd with bounded timeout. | JSON section `"agy"`: `cold_ms`, `cold_ttft_ms`, `cold_completion_ms`, `warm_ms`, `warm_ttft_ms`, `warm_completion_ms`, `speedup_x`, plus `"real_agy"` sub-object (`status`: `"ok"` / `"skipped"` / `"unavailable"`, plus `cold_ttft_ms`, `cold_completion_ms`, `warm_ttft_ms`, `warm_completion_ms`, `version` when run). Also mirror/expose top-level or nested keys required by `T1-F16-04`. | When `TCHIKO_E2E_REAL_AGY=0`, `--skip-agy`, or `agy` missing from `PATH`, `real_agy.status == "skipped"` and exit code remains `0`. If real `agy` times out or errors when attempted, records `"error"`/`"skipped"` cleanly without crashing mocked results. | `T1-F16-04`, `T2-F16-03`, `T4-10`, `ORIGINAL_REQUEST.md:53`, `PROJECT.md:59`, `antigravity_runtime.py:228-450` |
| 5 | Audit Report (`docs/LIVE_MODE_LATENCY_AUDIT.md`) | Comprehensive Live Mode Latency Audit Report | Written engineering audit covering all 4 required pipeline stages, ranked bottlenecks, implemented M1–M3 fixes with `file:line` citations, measured before/after benchmark numbers, and external/hardware-bound limits. | Repo code audit + real/offline measurements from `bench_live_mode_e2e.py` (and real `agy` run if captured once during M4). | Markdown file `docs/LIVE_MODE_LATENCY_AUDIT.md` containing: (a) Mic/VAD/STT audio-to-text, (b) Transcript-to-agent dispatch, (c) Agent execution (`Antigravity` warm vs cold), (d) GTK/UI and Remote Control handoffs; before/after tables; remaining external/hardware bounds; zero `TBD`/`TODO`/`FIXME` strings. | Fails `T1-F16-05` if any of `("vad", "stt", "dispatch", "antigravity", "gtk", "remote")` missing; fails `T2-F16-05` if any `TBD`/`TODO`/`FIXME` present. | `T1-F16-05`, `T2-F16-05`, `T4-10`, `ORIGINAL_REQUEST.md:30,54`, `e2e_spec.md:254,418` |

---

## Edge Cases

| # | Feature | Input | Observed Behavior (Required by Spec / Tests) |
|---|---|---|---|
| 1 | `bench_live_mode_e2e.py` unreachable external URLs (`T2-F16-01`) | `TCHIKO_STT_URL=http://127.0.0.1:19992`, `TCHIKO_TTS_URL=http://127.0.0.1:19993` | Must NOT inherit external STT/TTS URLs as hard requirements for the mocked benchmark or stall on connection retries/timeouts. Ephemeral local `127.0.0.1:0` mock server handles the offline STT/dispatch benchmark; external ports (if probed) fail fast and report `unavailable`/`skipped`, returning exit code `0`. |
| 2 | `bench_live_mode_e2e.py` without real `agy` (`T2-F16-03`) | `TCHIKO_E2E_REAL_AGY=0` or `agy` absent from `PATH` | Mocked cold vs. warm `WarmAgySession` benchmark still runs and populates `agy.cold_ms` / `agy.warm_ms` / `agy.cold_completion_ms` / `agy.warm_completion_ms`; `real_agy` reports `status="skipped"` cleanly with exit code `0`. |
| 3 | Default `--json` invocation timeout (`T1-F16-01..06`, `T2-F16-01..04`, `T3-19`, `T4-10`) | `[sys.executable, "benchmarks/bench_live_mode_e2e.py", "--json"]` with NO env overrides and `timeout=60` | Real `agy` takes ~2.6–3.3s+ per cold process + network LLM round-trip and may be offline/rate-limited; therefore default `--json` MUST NOT block on live cloud/real `agy` calls unless explicitly requested (`--real-agy` or `TCHIKO_E2E_REAL_AGY=1`). Default offline run completes in `< 5s` deterministically! |
| 4 | Deterministic warmup & stats (`T2-F16-02`) | Default `--json` run | `iterations >= 20`; warmup iterations (e.g., 2–3 iterations) are executed before timed iterations and excluded from `min`, `median`, `p95`, `max`. |
| 5 | `antigravity.yaml` & `config/settings.json` integrity (`T1-F16-06`, `T4-10`, `conftest.py:90-198`) | Running `bench_live_mode_e2e.py` from `PROJECT_ROOT` | Must patch `config_manager.CONFIG_PATH`, `config_manager.ANTIGRAVITY_YAML_PATH`, `agent_engine.MEMORY_FILE`, `desktop_agent.MACROS_PATH`, `chat_sessions.CHAT_DB_PATH`, and `env_store.bind_store_dir(tmp)` (plus constructor `__defaults__` or explicit paths) BEFORE calling `ConfigManager` / `TchikoAgentEngine` / `TchikoApplication`, ensuring `PROJECT_ROOT/antigravity.yaml` SHA-256 (`57f14a94...`) and `config/settings.json` are untouched. |
| 6 | `--json` stdout purity | `--json` flag passed | Stdout must contain ONLY valid JSON (`json.loads(proc.stdout)`), with no banner/log lines mixed into stdout (send any progress/debug logs to `stderr` or suppress). |
| 7 | `docs/LIVE_MODE_LATENCY_AUDIT.md` placeholder & keyword guard (`T1-F16-05`, `T2-F16-05`) | Static file scan | Must contain lowercase substrings `"vad"`, `"stt"`, `"dispatch"`, `"antigravity"`, `"gtk"`, `"remote"` AND must NOT contain `"TBD"`, `"TODO"`, or `"FIXME"` anywhere (even in prose or footnotes, e.g. avoid writing "no TBD items"). |
| 8 | Existing `benchmarks/bench_voice_latency.py` preservation (`T2-F16-06`) | `py_compile.compile("benchmarks/bench_voice_latency.py", doraise=True)` | Do not modify or break `benchmarks/bench_voice_latency.py`. |

---

## 2. Logic Chain

1. **All 14 M4 E2E tests** invoke `benchmarks/bench_live_mode_e2e.py --json` directly as a subprocess (`cwd=PROJECT_ROOT`, `timeout=60`) without `pytest` fixtures wrapping it. Therefore, `bench_live_mode_e2e.py` must provide its own `isolated_tchiko_env`-equivalent temporary directory isolation (Observation 1.1 `T1-F16-06`, `T4-10`, and `conftest.py:107-198`), its own in-process loopback HTTP/WS server for mocked STT/classifier/TTS (Observation 1.1 `T1-F16-03`, `T2-F16-01`), and its own `FakeAgy` NDJSON subprocess stub (Observation 1.1 `T1-F16-04`, `T2-F16-03`).
2. **Real `agy` execution gating**: Nine of the 14 E2E tests run `bench_live_mode_e2e.py --json` with default environment (neither `TCHIKO_E2E_REAL_AGY=0` nor `--skip-agy` set) inside `timeout=60`. Meanwhile `T2-F16-03` explicitly sets `TCHIKO_E2E_REAL_AGY=0`. Making offline mocked `FakeAgy` the default for `agy` cold-vs-warm benchmarking while gating real `/home/level-78/.local/bin/agy` execution behind `--real-agy` or `TCHIKO_E2E_REAL_AGY=1` (and honoring `--skip-agy` / `TCHIKO_E2E_REAL_AGY=0`) satisfies all 14 E2E tests deterministically AND supports real-host `agy` profiling when requested (Observation 1.2 `ORIGINAL_REQUEST.md:53`, `TEST_INFRA.md:74`).
3. **JSON Schema Compatibility**: Checking every key read across `T1-F16-01..04`, `T2-F16-02`, `T2-F16-04`, `T3-19`, `T4-10`, and `e2e_spec.md:415-417` yields the exact superset of required JSON fields:
   - Top-level:
     - `iterations` (`int >= 20`)
     - `warmup_iterations` (`int >= 1`)
     - `dispatch_min_ms`, `dispatch_median_ms`, `dispatch_p95_ms` (`< 5.0`), `dispatch_max_ms` (`float`)
     - `dispatch_before_p95_ms` (`float`), `dispatch_speedup_x` (`float`)
     - `classifier_calls` (`int == 0`)
     - `noca_probe_calls` (`int == 0`)
     - `noca_calls` (`int == 0`)
     - `silent_actions_enforced` (`bool == True`)
     - `silent_tts_calls` (`int == 0`)
     - `warm_models_probes` (`int == 0`)
     - `stt_pipeline_ms` (`float`) and `"stt": {"before_ms": ..., "after_ms": ..., "cold_ms": ..., "warm_ms": ..., "p95_ms": ..., "cold_models_probes": ..., "warm_models_probes": 0, ...}`
     - `"agy": {"cold_ms": ..., "cold_ttft_ms": ..., "cold_completion_ms": ..., "warm_ms": ..., "warm_ttft_ms": ..., "warm_completion_ms": ..., "speedup_x": ..., "real_agy": {"status": "skipped"|"ok"|"unavailable", ...}}`
4. **Audit Report Compatibility**: `docs/LIVE_MODE_LATENCY_AUDIT.md` must cover all 4 R1 stages (`(a) mic/VAD/STT`, `(b) transcript-to-agent dispatch`, `(c) agent execution`, `(d) GTK/UI and Remote Control handoffs`), include all 6 required case-insensitive keywords (`vad`, `stt`, `dispatch`, `antigravity`, `gtk`, `remote`), report measured before/after data + remaining external/hardware bounds (`ORIGINAL_REQUEST.md:54`), and contain zero `"TBD"`, `"TODO"`, or `"FIXME"` substrings (`T2-F16-05`).

---

## 3. Caveats

- I did not execute `tests/e2e_live` or run `/home/level-78/.local/bin/agy` on a live turn (other than `agy --version` -> `1.6.4`), because `spec_miner_m4_1` is strictly read-only for specification extraction.
- The exact measured real-`agy` cold vs. warm TTFT/completion numbers for `docs/LIVE_MODE_LATENCY_AUDIT.md` should be measured safely in an isolated temp workspace during Worker/Explorer M4 execution (or clearly labeled with environment/mocked vs. real-host provenance if real `agy` cannot reach cloud auth offline).
- When `docs/LIVE_MODE_LATENCY_AUDIT.md` is written, be careful not to mention the literal strings `"TBD"`, `"TODO"`, or `"FIXME"` even in meta-commentary (e.g., "zero TODOs"), as `T2-F16-05` uses `assert marker not in content`.

---

## 4. Conclusion

### Complete M4 Requirement & Contract Checklist

1. **`benchmarks/bench_live_mode_e2e.py` Deliverable**:
   - [ ] Exists at `PROJECT_ROOT / "benchmarks" / "bench_live_mode_e2e.py"` and passes `py_compile`.
   - [ ] Supports CLI flags: `--json`, `--out <PATH>`, `--iterations <N>` (default `>= 20`), `--warmup <N>` (default `>= 2`), `--skip-agy`, `--real-agy` (also respects `TCHIKO_E2E_REAL_AGY=1|0`).
   - [ ] Isolates all mutable config/state (`CONFIG_PATH`, `ANTIGRAVITY_YAML_PATH`, `MEMORY_FILE`, `MACROS_PATH`, `CHAT_DB_PATH`, `env_store`, constructor `__defaults__`, probe caches) into `tempfile.TemporaryDirectory()`. Never mutates `PROJECT_ROOT/antigravity.yaml` or `config/settings.json`.
   - [ ] Exits `0` cleanly even when `TCHIKO_STT_URL` / `TCHIKO_TTS_URL` point to unreachable ports (`T2-F16-01`) or `TCHIKO_E2E_REAL_AGY=0` / `agy` missing (`T2-F16-03`).
   - [ ] Outputs pure valid JSON to stdout under `--json` containing:
     - `iterations >= 20`, `warmup_iterations >= 1`
     - `dispatch_min_ms`, `dispatch_median_ms`, `dispatch_p95_ms < 5.0`, `dispatch_max_ms`, `dispatch_before_p95_ms`
     - `classifier_calls == 0`, `noca_probe_calls == 0`, `noca_calls == 0`, `silent_actions_enforced == True`
     - `warm_models_probes == 0`, `stt_pipeline_ms` + `"stt"` dict (before/after STT pipeline ms)
     - `"agy"` dict with `cold_ms`, `cold_ttft_ms`, `cold_completion_ms`, `warm_ms`, `warm_ttft_ms`, `warm_completion_ms` (warm faster than cold), plus `"real_agy"` status (`"skipped"` when offline/disabled, or measured when enabled & reachable).
   - [ ] Runs deterministically well under `60s` timeout in default `--json` mode.

2. **`docs/LIVE_MODE_LATENCY_AUDIT.md` Deliverable**:
   - [ ] Exists at `PROJECT_ROOT / "docs" / "LIVE_MODE_LATENCY_AUDIT.md"`.
   - [ ] Covers all 4 R1 stages: (a) mic/VAD/STT audio-to-text, (b) transcript-to-agent dispatch, (c) agent execution, (d) GTK/UI and Remote Control handoffs.
   - [ ] Contains all 6 required keywords (case-insensitive): `vad`, `stt`, `dispatch`, `antigravity`, `gtk`, `remote`.
   - [ ] Summarizes every bottleneck found (ranked), which ones were fixed (with exact `file:line` citations), measured before/after numbers (reproducible via `bench_live_mode_e2e.py`), and remaining external/hardware-bound limits (cloud RTT, Wayland pointer restore, GPU VRAM/model load).
   - [ ] Contains zero occurrences of `"TBD"`, `"TODO"`, or `"FIXME"`.

3. **Existing Asset Integrity**:
   - [ ] `benchmarks/bench_voice_latency.py` remains untouched and passes `py_compile`.
   - [ ] `PROJECT_ROOT / "antigravity.yaml"` remains `mode: autonomous` / `tool_execution_policy: always-proceed` (SHA-256 `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).

---

## 5. Verification Method

Once M4 deliverables are implemented by the Worker, verify with:
1. `python3 -m py_compile benchmarks/bench_live_mode_e2e.py benchmarks/bench_voice_latency.py`
2. `.venv/bin/python benchmarks/bench_live_mode_e2e.py --json` (confirm exit `0`, valid JSON, `dispatch_p95_ms < 5.0`, `classifier_calls == 0`, `noca_probe_calls == 0`, `warm_models_probes == 0`, `iterations >= 20`)
3. `.venv/bin/python -m pytest tests/e2e_live -k "f16 or t3_19 or t4_10" -v` (confirm all `14 passed`)
4. Inspect `sha256sum antigravity.yaml` (`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`)
5. Inspect `docs/LIVE_MODE_LATENCY_AUDIT.md` for all 4 stages, 6 keywords, measured numbers, and absence of `TBD`/`TODO`/`FIXME`.
