# DISPATCH — `challenger_m4_1`

- **Orchestrator**: `teamwork_preview_orchestrator_8` (`b31cb584-6704-4b2e-bb91-b124a2c006ca`)
- **Working Directory**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/challenger_m4_1`
- **Project Root**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`
- **Authoritative Request**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md`
- **Target**: Empirical adversarial verification of `benchmarks/bench_live_mode_e2e.py` (CLI flags, poisoned env, isolation, genuine measurement, zero leaked threads/processes, `antigravity.yaml` SHA-256 invariance).

## 2026-12-26T13:59:04Z
Message from orchestrator `b31cb584-6704-4b2e-bb91-b124a2c006ca`:
You are `challenger_m4_1` (`teamwork_preview_challenger`) for Milestone M4 Gate (Iteration 1).
Adversarial Verification Scope:
1. Empirically stress-test `benchmarks/bench_live_mode_e2e.py`:
   - Test CLI options: `--json`, `--out /tmp/chal_m4_1_out.json`, `--iterations 20 --warmup 5 --json`, `--skip-agy --json`, and invalid/small `--iterations` handling.
   - Test poisoned environment: `TCHIKO_LIVE_NOCA=1 TCHIKO_STT_URL=http://127.0.0.1:19992 TCHIKO_TTS_URL=http://127.0.0.1:19993 TCHIKO_E2E_REAL_AGY=0 .venv/bin/python benchmarks/bench_live_mode_e2e.py --json`.
   - Write a small `/tmp/challenge_m4_1_probe.py` (clean up `/tmp/` artifacts or keep in `/tmp/` only, never write to project repo) that checks:
     - Repeated runs produce non-identical real timing variances (not hardcoded JSON constants).
     - `dispatch_p95_ms < 5.0`, `classifier_calls == 0`, `noca_probe_calls == 0`, `warm_models_probes == 0`, `sla_passed == True`.
     - Zero leaked threads or orphaned child processes after benchmark functions return.
     - `antigravity.yaml` SHA-256 (`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`), `config/settings.json` SHA-256, and `config/` (no `.tmp` files) are untouched.
Write structured report to `handoff.md` with explicit verdict (`APPROVE` or `REQUEST_CHANGES`) and exact observed outputs, then `send_message` to `b31cb584-6704-4b2e-bb91-b124a2c006ca`.
