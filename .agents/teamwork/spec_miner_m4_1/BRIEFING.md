# BRIEFING — 2026-12-26T13:46:00Z

## Mission
Extract exact, authoritative M4 specifications and E2E test contracts for `benchmarks/bench_live_mode_e2e.py` and `docs/LIVE_MODE_LATENCY_AUDIT.md`.

## 🔒 My Identity
- Archetype: Specification Miner (`teamwork_preview_spec_miner`)
- Roles: Specification Miner (`spec_miner_m4_1`)
- Working directory: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/spec_miner_m4_1`
- Original parent: `524f8352-8d2b-4f9e-918d-ff3ab8dcc03d`
- Milestone: M4 (Reproducible Benchmark & Audit Report)

## 🔒 Key Constraints
- Read-only on all repository files (DO NOT edit any repo files).
- Inspect all 14 M4 E2E tests (`f16 or t3_19 or t4_10`) across Tiers 1-4.
- Inspect `benchmarks/bench_voice_latency.py` and `docs/` conventions.
- Cross-reference `ORIGINAL_REQUEST.md` and `PROJECT.md` (F16).
- Maintain `progress.md` and write `handoff.md` with exact `file:line` citations and complete requirement/contract checklist.

## Current Parent
- Conversation ID: `524f8352-8d2b-4f9e-918d-ff3ab8dcc03d`
- Updated: 2026-12-26T13:46:00Z

## Task Summary
- **What was mined**: All 14 M4 E2E tests (`T1-F16-01..06`, `T2-F16-01..06`, `T3-19`, `T4-10`), `ORIGINAL_REQUEST.md` R1 & Acceptance Criteria, `PROJECT.md` F16, `e2e_spec.md`, `conftest.py` isolation/mocks, `benchmarks/` and `docs/` conventions.
- **Key findings**:
  - `bench_live_mode_e2e.py --json` runs standalone without pytest fixtures; must isolate all config/yaml/memory/macros/db/env_store paths in temp dir so `antigravity.yaml` (`57f14a94...`) and `config/settings.json` stay untouched.
  - Real `agy` (`1.6.4` at `/home/level-78/.local/bin/agy`) must be opt-in (`--real-agy` or `TCHIKO_E2E_REAL_AGY=1`) so default `--json` runs in E2E tests complete deterministically offline well within `timeout=60` and honor `TCHIKO_E2E_REAL_AGY=0` (`T2-F16-03`).
  - Required JSON keys: `iterations >= 20`, `dispatch_p95_ms < 5.0`, `dispatch_median_ms`, `classifier_calls == 0`, `noca_probe_calls == 0`, `warm_models_probes == 0`, `stt_pipeline_ms` / `"stt"`, `agy.cold_ms` / `cold_completion_ms` & `agy.warm_ms` / `warm_completion_ms`.
  - `docs/LIVE_MODE_LATENCY_AUDIT.md` must include `vad`, `stt`, `dispatch`, `antigravity`, `gtk`, `remote`, cover all 4 R1 stages + before/after + external limits, and have zero `TBD`/`TODO`/`FIXME`.

## Key Decisions Made
- Completed full read-only specification mining and documented all contracts in `handoff.md`.

## Artifact Index
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/spec_miner_m4_1/DISPATCH.md` — Dispatch log
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/spec_miner_m4_1/progress.md` — Liveness heartbeat
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/spec_miner_m4_1/handoff.md` — Final specification report
