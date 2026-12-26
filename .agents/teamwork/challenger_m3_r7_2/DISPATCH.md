# DISPATCH — `challenger_m3_r7_2`

- **Parent**: `teamwork_preview_orchestrator_5` (`20f0511c-3e4e-4e32-80b5-1575e59d1540`)
- **Working Directory**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/challenger_m3_r7_2`
- **Role**: RC Parity, Guardrails, VirtualRedCursor & E2E Stress Verifier (M3 Gate 7)
- **Required Reading**:
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md`
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/PROJECT.md`
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/worker_m3_r7_desktop/handoff.md`
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/challenger_m3_r6_1/handoff.md`

## 2026-12-26T11:22:41Z
sender=20f0511c-3e4e-4e32-80b5-1575e59d1540
You are `challenger_m3_r7_2` (`teamwork_preview_challenger`).
Your working directory: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/challenger_m3_r7_2`
Your parent conversation ID: `20f0511c-3e4e-4e32-80b5-1575e59d1540`

SCOPE & RULES:
- Do NOT modify any repository files (`antigravity.yaml` must stay `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).
- Do NOT run `tests/test_live_monitor.py`.
- Empirically verify full M3 integration across Desktop, Remote Control (`tchiko/remote/service.py`), Guardrails, `VirtualRedCursor`, and E2E stress:
  1. Run `/tmp/challenge_m3_r5_pool_and_guardrails.py` and `/tmp/challenge_m3_rc_r3.py`.
  2. Run `.venv/bin/python -m pytest tests/test_remote_live_fast_path.py tests/test_desktop_agent.py tests/test_live_direct_action.py tests/test_security_and_enhancements.py -v --tb=short`.
  3. Run 3x sequential E2E stress loops on Desktop + RC + Guardrails + Cursor (`f10 or f11 or f12 or f13 or f14`):
     `for i in 1 2 3; do .venv/bin/python -m pytest tests/e2e_live -k "f10 or f11 or f12 or f13 or f14" -q --tb=short || exit 1; done`
  4. Verify `sha256sum antigravity.yaml`.
