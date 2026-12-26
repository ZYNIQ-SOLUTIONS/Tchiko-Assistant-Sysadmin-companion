# DISPATCH — `test_writer_f12_align`

- **Agent**: `test_writer_f12_align` (`teamwork_preview_test_writer`)
- **Working Directory**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/test_writer_f12_align`
- **Authoritative Request**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md`
- **References**:
  - `PROJECT.md`
  - `.agents/teamwork/spec_miner_e2e/e2e_spec.md`
  - `.agents/teamwork/worker_m3_remote/handoff.md`

## Task
Investigate `tests/e2e_live/test_tier2_boundaries.py:1174` (`test_t2_f12_03_rc_utterance_while_busy_returns_stage_busy`) vs `tchiko/live_guardrails.py:31-35` (`_TERMINAL_RE`) and `tchiko/remote/service.py`:
- `test_t2_f12_03` sends `"run long task"` while a task is already busy and expects `live_voice_stage` `stage == "busy"`.
- However, `tchiko/live_guardrails.py:31-35` (`_TERMINAL_RE`) intentionally classifies `^run \S+` as a destructive/terminal command requiring `VerbalConfirmGate` confirmation (`guard_action("run long task") == "confirm"`), which is required for F13 safety parity.
- Do NOT modify `tchiko/*.py` (`live_guardrails.py` safety guardrails must remain intact).
- Confirm from `tests/e2e_live/test_tier2_boundaries.py` and `e2e_spec.md` that `T2-F12-03` tests the busy-session `stage == "busy"` boundary (not destructive confirmation), and update `b1`'s non-destructive utterance in `test_t2_f12_03` from `"run long task"` to an unambiguous non-destructive task prompt (e.g., `"check long task"` or `"inspect system logs"`) without weakening any assertion.
- Run `py_compile`, `.venv/bin/pytest -v tests/e2e_live -k "f12 or f13 or t3_09 or t3_12 or t3_14 or t3_15 or t3_20 or t4_06 or t4_07 or t4_08"`, and `sha256sum antigravity.yaml`.
- Write `handoff.md` in your working directory and notify `07736691-a568-4e63-aa98-265722fc558b` via `send_message`.
