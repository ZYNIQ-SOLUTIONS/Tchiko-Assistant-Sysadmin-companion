# BRIEFING — 2026-12-26T14:09:00Z

## Mission
Resolve M4 Gate 1 blockers: fix thread leaks and `ruff` B023 warnings in `benchmarks/bench_live_mode_e2e.py` + `tchiko/model_probe_cache.py`, isolate all `config/*` paths in `bench_live_mode_e2e.py`, `tests/e2e_live/conftest.py`, and `tests/conftest.py`, and harmonize `docs/LIVE_MODE_LATENCY_AUDIT.md` to a single clean-DB benchmark snapshot.

## 🔒 My Identity
- Archetype: teamwork_preview_worker
- Roles: implementer, qa, specialist
- Working directory: /home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/worker_m4_r2
- Original parent: b31cb584-6704-4b2e-bb91-b124a2c006ca
- Milestone: M4 Iteration 2

## 🔒 Key Constraints
- Exclusive write ownership ONLY: `tchiko/model_probe_cache.py`, `benchmarks/bench_live_mode_e2e.py`, `docs/LIVE_MODE_LATENCY_AUDIT.md`, `tests/e2e_live/conftest.py`, `tests/conftest.py`.
- Do NOT modify `antigravity.yaml`, `config/*`, `main.py`, or any other file outside ownership.
- Do NOT clear `_http_pool` inside `invalidate_model_probe_cache()` (keep warm HTTP reuse intact).
- Keep `protocol_version = "HTTP/1.1"` and `timeout = None` on `_LocalMockSttServer._Handler` so warm HTTP keep-alive stays alive during the 0.85s WS measurement.
- Do NOT patch `CONFIG_PATH`, `ANTIGRAVITY_YAML_PATH`, or `ConfigManager.__init__.__defaults__` in `tests/conftest.py`.
- Keep all 6 stage keywords (`vad`, `stt`, `dispatch`, `antigravity`, `gtk`, `remote`) and zero `TBD`/`TODO`/`FIXME` in `docs/LIVE_MODE_LATENCY_AUDIT.md`.

## Current Parent
- Conversation ID: b31cb584-6704-4b2e-bb91-b124a2c006ca
- Updated: 2026-12-26T14:09:00Z

## Task Summary
- **What to build**: Thread-leak & lint fixes (`close_http_pool()`, `_LocalMockSttServer` socket/thread tracking & shutdown, post-measurement pool closing, `coalescer.clear()`, `_join_warm_agy_readers()`, `B023` fixes), full `config/*` isolation across benchmark/E2E/unit tests, and clean-DB harmonized `docs/LIVE_MODE_LATENCY_AUDIT.md`.
- **Success criteria**: `ruff check` 0 errors, `py_compile` pass, 3x repeated `run_benchmark` 0 leaked threads immediately & after 0.2s, `http_warm_tcp_accepts == 0`, `ws_connection_reused is True`, `brief_chars_before == 2994`, `sla_passed == True`, all `f16 or t3_19 or t4_10` (14) + regression pytest suites pass, `sha256sum -c` all OK for `antigravity.yaml` and `config/*`.
- **Interface contracts**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/PROJECT.md`
- **Code layout**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/PROJECT.md`

## Key Decisions Made
- Verifying exact signatures of `LiveTelemetryStore`, `SemanticMemory`, `LiveScreenStream`, `maybe_export_jsonl`, `run_reflection`, `AdaptiveBrain`, `env_store.reset_store_cache`, `WarmAgySession`, and `LinuxSystemToolkit` before editing.

## Change Tracker
- **Files modified**: None yet
- **Build status**: Pending
- **Pending issues**: Apply fixes 1, 2, 3 and run sequential verification.

## Quality Status
- **Build/test result**: Pending
- **Lint status**: Pending (`ruff` currently fails with 2x B023 in `bench_live_mode_e2e.py`)
- **Tests added/modified**: N/A (only `conftest.py` isolation fixtures modified)

## Artifact Index
- `.agents/teamwork/worker_m4_r2/DISPATCH.md` — Dispatch assignment
- `.agents/teamwork/worker_m4_r2/progress.md` — Liveness heartbeat
- `.agents/teamwork/worker_m4_r2/BRIEFING.md` — Persistent working memory
