# DISPATCH — `challenger_m3_r5_2`

- **Parent**: `teamwork_preview_orchestrator_4` (`65ed4270-c8b9-4611-a154-1dfcb8ca2e6f`)
- **Working Directory**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/challenger_m3_r5_2`
- **Authoritative Request**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md`
- **Scope**: Adversarial verification of full M3 desktop + standby pool (`test_t1_f11_02` `<5ms` p95 under stress, `VirtualRedCursor`, guardrails, early-start, RC parity, non-Live chat).

## 2026-12-26T10:32:19Z

Empirically stress-test and adversarially challenge M3 Desktop + StandbyDispatchPool + Guardrails + VirtualRedCursor + RC parity:
1. Run all 7 prior `/tmp/` stress scripts (`challenge_m3.py`, `challenge_m3_deep.py`, `challenge_m3_r2_probes.py`, `challenge_m3_r2_extra.py`, `review_m3_r2_stress.py`, `challenge_m3_r3_probes.py`, `challenge_m3_rc_r3.py`).
2. Write and run a NEW adversarial probe in `/tmp/challenge_m3_r5_pool_and_guardrails.py` testing:
   - `_StandbyDispatchPool(prewarm=4, max_idle=12)` burst saturation (e.g., 50 sequential + burst dispatches, `ready` event verification, `shutdown()` cleanup with 0 post-shutdown executions, no hung worker threads)
   - Desktop + RC guardrail parity (instant controls, `VerbalConfirmGate` / `confirm_destructive` scoping, `KillSwitch`, `CorrectionWindow`, stale-turn suppression)
   - `VirtualRedCursor` (`should_use_virtual_red_cursor`, `preserve_system_pointer`, instant drag hop)
3. Verify `test_t1_f11_02` + `test_t4_09` 5 consecutive runs + full 76-test Desktop E2E + RC E2E (`f12 or f13_01 or f13_02 or t3_07 or t4_06`).
4. Verify `antigravity.yaml` SHA-256 = `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.
