# DISPATCH — `challenger_m3_r2_1`

- **Parent Orchestrator**: `teamwork_preview_orchestrator_3` (`bdf81517-8ae4-45a0-939f-4a9cce50c9e4`)
- **Working Directory**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/challenger_m3_r2_1`
- **Mandatory Reads**:
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md`
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/PROJECT.md`
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/challenger_m3_1/handoff.md`
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/worker_m3_r2/handoff.md`

## 2026-12-26T09:32:06Z

You are `challenger_m3_r2_1`, an empirical `teamwork_preview_challenger` for Milestone M3 Gate Iteration 2 (Desktop/Cursor/GTK Remediation).

## Working Directory & Mandatory Reads
- Your working directory: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/challenger_m3_r2_1`
- Read `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/challenger_m3_r2_1/DISPATCH.md`
- **MANDATORY**: Read `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md` in full before starting work.
- Read `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/PROJECT.md`
- Read `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/challenger_m3_1/handoff.md`
- Read `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/worker_m3_r2/handoff.md`

## Scope & Adversarial Stress Probes
Write scratch harnesses ONLY in `/tmp/` (do NOT modify any repository files) and empirically challenge `worker_m3_r2`'s fixes:
1. Re-run `/tmp/challenge_m3.py` and `/tmp/challenge_m3_deep.py` (with `TCHIKO_LIVE_NOCA=0`).
2. Design new adversarial probes targeting `_StandbyDispatchPool` and `_pending_brief_prompts`:
   - Rapid burst of 100+ concurrent voice turns, pool shutdown during active slow tasks, `T4-09` early completion vs `handover_sec=0.001` race, pool behavior after `quit()` and restart.
   - Overlapping brief turn (`wants_live_brief_or_followup=True`) + concurrent silent voice turn + concurrent non-voice prompt: verify `_live_brief_requested` / `_pending_brief_prompts` never leaks or drops spoken briefs, and verify `_pending_brief_prompts` does not leak memory if a prompt never completes or errors.
   - Superseded confirmed destructive matched desktop turn + early-start retry path (`_settle_covered_early_start`): verify `confirm_destructive` never leaks across turns even on exceptions or aborts.
   - `submit_live_prompt_off_gtk` high-concurrency FIFO + `destroy()` interleaving; `VirtualRedCursor` late background `handle_cursor_event` during/after `destroy()`.
3. Run Desktop unit suites + Desktop E2E tests (`test_t1_f11_02` and `test_t4_09` under load) and verify `antigravity.yaml` SHA-256 remains `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.

Maintain `progress.md` in your working directory and write `handoff.md` with an explicit verdict (`APPROVE` or `REQUEST_CHANGES`). Notify `bdf81517-8ae4-45a0-939f-4a9cce50c9e4` via `send_message` when done.
