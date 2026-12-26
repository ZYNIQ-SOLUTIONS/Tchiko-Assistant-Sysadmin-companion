# DISPATCH — `worker_m3_remote`

- **Agent**: `worker_m3_remote` (`teamwork_preview_worker`)
- **Working Directory**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/worker_m3_remote`
- **Authoritative Request**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md`
- **Explorer Plan**:
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_2/handoff.md`

## Exclusive Write Ownership
You exclusively own (and may ONLY edit/create):
- `tchiko/remote/service.py`
- `tests/test_remote_live_fast_path.py` (new unit test file for M3 RC parity, if adding new tests)

Do NOT modify `main.py`, `tchiko/live_mode.py`, `tchiko/assistant_window.py`, `tchiko/desktop_agent.py`, `tchiko/virtual_cursor.py`, `tests/test_live_direct_action.py`, `antigravity.yaml`, or `tests/e2e_live/*`.

## Task
Implement Milestone M3 Remote Control Live Mode direct-execute fast path & guardrail/RBAC parity (F12, F13 RC) in `tchiko/remote/service.py` following the exact line-referenced plan (Changes 1–5) in `explorer_m3_2/handoff.md`:
1. Top-level imports (`inspect`, `matched_live_desktop_command`, `live_config` helpers, `live_guardrails` `KillSwitch`/`VerbalConfirmGate`/`guard_action`).
2. `_live_guardrails` helper and fallback `_rc_confirm_gate` / `_rc_kill_switch` / `_last_rc_utterance_gen` state in `RemoteControlService.__init__`.
3. `_process_live_voice_utterance`: stale `utterance_gen` check, instant zero-latency voice controls first (`stop_desktop` still executes after TTS interrupt), post-STT stale-turn check, `CorrectionWindow` / `VerbalConfirmGate` (audible prompt even when `silent_actions=True`) / `KillSwitch`, direct-execute fast path via `should_use_direct_live_fast_path` (bypassing `classify_voice_turn` and `try_noca_live_command` by default), explicit casual (`is_live_casual_talk`), brief/follow-up (`wants_live_brief_or_followup`), optional NOCA opt-in, and `live_direct` propagation.
4. `_handle_remote_prompt`: `live_direct` & `wants_brief` parameters, brief/follow-up + `silent_actions` enforcement in `on_complete`, `inspect.signature` safe `live_direct` forwarding to `process_prompt_async`.
5. `_apply_config_patch` and `_public_config`: expose and patch `live_mode.direct_execute`.
6. Add focused unit tests in `tests/test_remote_live_fast_path.py` covering RC direct fast path, explicit brief opt-in, NOCA opt-in, `VerbalConfirmGate`, `KillSwitch`, and stale `utterance_gen`.
7. Verify:
   - `py_compile` on `tchiko/remote/service.py` and `tests/test_remote_live_fast_path.py`
   - Unit suites: `tests/test_remote_live_fast_path.py`, `tests/test_live_direct_action.py`, `tests/test_noca_live.py`, `tests/test_remote_e2e.py`, `tests/test_remote_crypto.py`, `tests/test_remote_tunnel.py`, `tests/test_remote_experiences.py`, `tests/test_security_and_enhancements.py`
   - E2E RC suites: `tests/e2e_live -k "f12 or (f13 and not f13_02) or t3_09 or t3_12 or t3_14 or t3_15 or t3_20 or t4_06 or t4_07 or t4_08"`
   - `sha256sum antigravity.yaml` == `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`

MANDATORY INTEGRITY WARNING:
DO NOT CHEAT. All implementations must be genuine. DO NOT hardcode test results, create dummy/facade implementations, or circumvent the intended task. A teamwork_preview_auditor will independently verify your work. Integrity violations WILL be detected and your work WILL be rejected.
