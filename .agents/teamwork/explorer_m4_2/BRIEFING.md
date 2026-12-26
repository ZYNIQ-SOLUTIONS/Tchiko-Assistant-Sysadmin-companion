# BRIEFING — 2026-12-26T13:47:00Z

## Mission
Investigate real `agy` CLI behavior, 100% isolated offline/mocked benchmark harness architecture, and verified M1–M3 latency metrics to specify `benchmarks/bench_live_mode_e2e.py` for Milestone M4.

## 🔒 My Identity
- Archetype: teamwork_preview_explorer
- Roles: explorer, synthesizer
- Working directory: /home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m4_2
- Original parent: 524f8352-8d2b-4f9e-918d-ff3ab8dcc03d
- Milestone: M4

## 🔒 Key Constraints
- Read-only investigation — do NOT implement or modify any repository source/config files
- NEVER mutate `antigravity.yaml` or `config/`
- Probe `/home/level-78/.local/bin/agy` safely in an isolated temp workspace with short bounded timeout (15–20s)
- Output `handoff.md` in `.agents/teamwork/explorer_m4_2/` and message parent `524f8352-8d2b-4f9e-918d-ff3ab8dcc03d`

## Current Parent
- Conversation ID: 524f8352-8d2b-4f9e-918d-ff3ab8dcc03d
- Updated: 2026-12-26T13:47:00Z

## Investigation State
- **Explored paths**: `ORIGINAL_REQUEST.md`, `PROJECT.md`, `tchiko/antigravity_runtime.py`, `tchiko/agent_engine.py`, `tchiko/streaming_stt.py`, `tchiko/model_probe_cache.py`, `tchiko/noca_live.py`, `tchiko/remote/service.py`, `tchiko/desktop_agent.py`, `main.py`, `benchmarks/bench_voice_latency.py`, `tests/conftest.py`, `tests/e2e_live/conftest.py`, F16 tests in `tests/e2e_live/test_tier{1..4}_*.py`, M1/M2/M3 handoffs, live `/home/level-78/.local/bin/agy` (`1.6.4`) probe
- **Key findings**:
  - Real `agy` 1.6.4 cold one-shot took `5409.0 ms` (`init_ms=3015.7 ms`, `ttft_ms=4367.3 ms`); `WarmAgySession` prewarm took `3028.9 ms`, Turn 1 took `2083.2 ms` (`ttft_ms=2032.3 ms`, 2.6x faster), Turn 2 `6911.4 ms` (cloud variance), Turn 3 `2454.7 ms`, reusing `conv_id=58aa8845-2e08-42f6-89bf-47aeab21b031` with `antigravity.yaml` untouched.
  - 12 E2E F16 tests invoke `bench_live_mode_e2e.py --json` with 60s timeout, asserting `dispatch_p95_ms < 5.0`, `classifier_calls == 0`, `noca_probe_calls == 0`, `warm_models_probes == 0`, `iterations >= 20`, `dispatch_median_ms`, `stt`/`stt_pipeline_ms`, `agy.cold_ms`/`warm_ms`, and resilience to `TCHIKO_STT_URL=http://127.0.0.1:19992` & `TCHIKO_E2E_REAL_AGY=0`.
  - Critical harness gotchas: `TCHIKO_LIVE_NOCA=1` in host env, `disable_nagle_algorithm=True` on stdlib HTTP keep-alive servers, `AdaptiveBrain`/`env_store`/`ConfigManager` default-arg isolation, and `pool.shutdown()` + `engine.shutdown()` to avoid thread leaks.
- **Unexplored areas**: None within M4 benchmark scope.

## Key Decisions Made
- Recommend default `--json` mode runs 100% isolated offline/mocked (`FakeAgyFactory` / local NDJSON stub + `MockSttTtsServer`) in ~1–2s, with explicit `--real-agy` (guarded by bounded timeouts and `TCHIKO_E2E_REAL_AGY!=0`) for host `agy` measurement.

## Artifact Index
- `.agents/teamwork/explorer_m4_2/DISPATCH.md` — Dispatch log
- `.agents/teamwork/explorer_m4_2/BRIEFING.md` — Persistent working memory
- `.agents/teamwork/explorer_m4_2/progress.md` — Liveness heartbeat
- `.agents/teamwork/explorer_m4_2/handoff.md` — Final 5-component investigation & benchmark design report
