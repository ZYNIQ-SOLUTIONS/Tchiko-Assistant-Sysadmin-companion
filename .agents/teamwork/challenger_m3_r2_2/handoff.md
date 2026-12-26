# Handoff Report — `challenger_m3_r2_2` (Milestone M3 Gate Iteration 2: Remote Control Live Mode Parity & Guardrails)

## Challenge Summary

**Verdict**: **REQUEST_CHANGES**
**Overall risk assessment**: **HIGH**

While the existing RC unit tests (`31/31`), RC E2E tests (`32/32`), default fast-path routing, opt-in paths, stale `utterance_gen`/`_live_tts_epoch` handling, RBAC enforcement, and `antigravity.yaml` integrity all pass, empirical adversarial stress testing in `/tmp/` reproduced a **`[HIGH]` safety guardrail bypass leak** in `tchiko/remote/service.py:1500-1504` (plus a `[LOW]` `_busy` check-then-await TOCTOU race in `tchiko/remote/service.py:1670-1682, 2095-2113`).

Specifically, `tchiko/remote/service.py:1502` mutates shared `self.engine.desktop_agent._confirmed_destructive = True` (`da.confirm_destructive()`) immediately upon verbal confirmation, **even when the confirmed RC command routes to Antigravity/shell (`"delete /tmp/foo.log"`) or NOCA and never calls `desktop_agent.run_goal()`**, and **never clears `_confirmed_destructive`** on `KillSwitch` abort, `stage="busy"`, stale-epoch supersede, or prompt completion. As empirically reproduced over a real E2EE WebSocket connection, confirming `"delete /tmp/foo.log"` via RC leaves `desktop_agent._confirmed_destructive = True`, causing a subsequent **unconfirmed** `desktop_agent.run_goal("delete /etc/shadow_test")` to bypass `VerbalConfirmGate` (`exit_code=0` instead of `409`).

---

## 1. Observation

### 1.1 Existing Unit, E2E, and Integrity Checks (Probe 5)
1. **RC & Security Unit Suites**:
   - Command: `.venv/bin/python -m pytest -v tests/test_remote_live_fast_path.py tests/test_remote_e2e.py tests/test_remote_crypto.py tests/test_security_and_enhancements.py && sha256sum antigravity.yaml`
   - Output: `31 passed in 1.58s` (exit code 0).
   - SHA-256: `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml` (exact match).
2. **RC E2E Suite**:
   - Command: `.venv/bin/python -m pytest -v tests/e2e_live -k "f12 or f13 or t3_09 or t3_12 or t3_14 or t3_15 or t3_20 or t4_06 or t4_07 or t4_08"`
   - Output: `32 passed, 190 deselected in 7.33s` (exit code 0).
3. **Repository Cleanliness**: `git status --short` shows zero repo modifications by this challenger; scratch harnesses exist only at `/tmp/challenge_m3_rc.py` and `/tmp/challenge_m3_rc_deep.py`.

### 1.2 Empirical Adversarial Stress Probes (Probes 1–4)
Executed `/tmp/challenge_m3_rc.py` and `/tmp/challenge_m3_rc_deep.py` against `RemoteControlService`, `DesktopVisionAgent`, `LiveModeController`, and `RcTestClient` (real localhost E2EE WebSocket):

| Probe | Harness & Test | Verbatim Result | Status |
|---|---|---|---|
| **1. Default RC fast path** | `/tmp/challenge_m3_rc.py` (`probe_1_default_fast_path`) | `PASS: Probe 1` (`live_direct=True`, zero `classify_voice_turn`, zero `try_noca_live_command`, `spoken=[]`) | **PASS** |
| **2. Opt-ins (`brief`, `casual`, `direct_execute=False`, `command_path=noca` / `TCHIKO_LIVE_NOCA=1`)** | `/tmp/challenge_m3_rc.py` (`probe_2_opt_ins`) | `PASS: Probe 2` (`wants_live_brief_or_followup` speaks summary with `silent_actions=True`; `stream_casual_reply` suppressed when `live_tts_interrupt` bumps epoch mid-reply; `direct_execute=False` invokes classifier; `TCHIKO_LIVE_NOCA=1` routes via NOCA) | **PASS** |
| **3. Non-Live `prompt` / `clarification_reply`** | `/tmp/challenge_m3_rc.py` (`probe_3_non_live_prompts`) | `PASS: Probe 3` (`live_direct=False` preserved for both even when `live_mode.direct_execute=True`) | **PASS** |
| **4a. Stale `utterance_gen` & WS reconnect reset** | `/tmp/challenge_m3_rc.py` (`probe_4a`) + `/tmp/challenge_m3_rc_deep.py` (`DEEP TEST 1`) | `PASS: Probe 4a`; WS `cli1` (`gen=10`) -> `cli2` (`gen=1`) accepted after `_handle_ws:906` reset | **PASS** |
| **4b. `live_tts_interrupt` vs `stop_desktop` / `repeat_last`** | `/tmp/challenge_m3_rc.py` (`probe_4b_tts_interrupt_races`) | `PASS: Probe 4b` (`stop_desktop` still stopped desktop while suppressing TTS; `repeat_last` suppressed) | **PASS** |
| **4c. `_confirmed_destructive` leak on `desktop_agent`** | `/tmp/challenge_m3_rc.py` (`probe_4c`) + `/tmp/challenge_m3_rc_deep.py` (`DEEP TEST 1`) | `Scenario 1 (after RC 'delete /tmp/foo.log' + 'yes' completed): da._confirmed_destructive = True`; `Subsequent UNCONFIRMED desktop run_goal('delete /etc/shadow_test'): exit_code=0, title='HybridExecuted'`; Scenarios 2/3/4 (`_busy=True`, `KillSwitch`, `live_tts_interrupt`): `da._confirmed_destructive = True` | **FAIL `[HIGH]`** |
| **4d. `_busy` TOCTOU race (`stage="thinking"` vs `prompt`)** | `/tmp/challenge_m3_rc_deep.py` (`DEEP TEST 2`) | `u1 emitted stage='thinking' AND then got error='True' (instead of busy): True` | **FAIL `[LOW]`** |
| **4e. RBAC `desktop_automation` on `live_screen_input`** | `/tmp/challenge_m3_rc.py` (`probe_4e_rbac_live_screen_input`) | `Denied ack: {'type': 'live_input_ack', 'ok': False, ...}` when disabled; `ok: True` when enabled | **PASS** |

---

## 2. Logic Chain & Challenges

### `[HIGH]` Challenge 1: `da.confirm_destructive()` in `tchiko/remote/service.py:1500-1504` leaks `desktop_agent._confirmed_destructive = True` and bypasses `VerbalConfirmGate`

- **Assumption challenged**: Calling `da.confirm_destructive()` at `tchiko/remote/service.py:1500-1504` immediately upon `confirm_gate.resolve(text) == "confirm"` will be consumed and reset by `DesktopVisionAgent.run_goal()`.
- **Code & execution trace**:
  1. `tchiko/remote/service.py:1500-1504` sets `self.engine.desktop_agent._confirmed_destructive = True` unconditionally before checking `guard_action(..., kill=kill_switch)` (`line 1506`), `_wait_for_live_busy_slot(my_epoch)` (`line 1666`), stale epoch/WS close (`line 1668`), `self._busy` (`line 1670`), NOCA (`line 1610`), or `_handle_remote_prompt` (`line 1686`).
  2. Unlike `main.py:1250-1277` (where `worker_m3_r2` specifically scoped `confirm_destructive()` inside `_run_matched_live_desktop` with turn-currency guards and a `finally: da._confirmed_destructive = False` cleanup), `tchiko/remote/service.py` never calls `desktop_agent.run_goal` directly — it routes to Antigravity (`process_prompt_async`) or NOCA (`try_noca_live_command`).
  3. In `tchiko/agent_engine.py:870`, `TchikoAgentEngine.process_prompt_async` only calls `desktop_agent.run_goal` when `self._is_live_mode_active() and detect_execution_mode(prompt) == "mouse"`. For every non-mouse destructive command (`"delete /tmp/foo.log"`, `"sudo rm -rf /tmp/x"`, `"reboot now"`, etc.), or whenever `live_mode` is inactive, or whenever the RC turn aborts/hits busy/is superseded/runs via NOCA, `desktop_agent.run_goal` is never called and `da._confirmed_destructive` remains `True`.
  4. Subsequent unconfirmed calls to `desktop_agent.run_goal("delete /etc/shadow_test")` read `self._confirmed_destructive == True` (`tchiko/desktop_agent.py:2113, 2127`) and execute without `VerbalConfirmGate` confirmation (`exit_code == 0` instead of `409`).
- **Attack scenario (reproduced over real E2EE WS)**:
  1. User speaks `"delete /tmp/foo.log"` via RC Live Mode, then confirms `"yes"`.
  2. RC executes `"delete /tmp/foo.log"` via Antigravity (`reply_complete`), leaving `da._confirmed_destructive == True`.
  3. Any later unconfirmed `desktop_agent.run_goal("delete /etc/shadow_test")` (from Desktop Live Mode, `EarlyStartController`, or an agent `desktop_control` call) bypasses `VerbalConfirmGate` and executes immediately.
- **Blast radius**: High — safety guardrail (`VerbalConfirmGate`, R4) is silently bypassed across surfaces (RC -> Desktop/Agent) after any confirmed non-mouse RC destructive command or any aborted/busy/superseded confirmed RC turn.
- **Mitigation**:
  - Do **not** call `da.confirm_destructive()` in `_process_live_voice_utterance` on line 1502.
  - Pass `confirmed_destructive: bool` into `_handle_remote_prompt(...)`. Only set `da.confirm_destructive()` right before `self.engine.process_prompt_async(...)` when `confirmed_destructive` is True AND the prompt will actually invoke `desktop_agent.run_goal` (e.g., `detect_execution_mode(prompt) == "mouse"` with live mode active), and unconditionally reset `da._confirmed_destructive = False` in `_handle_remote_prompt` (`on_complete` and `except` / `finally` around `process_prompt_async`).

### `[LOW]` Challenge 2: `_busy` check-then-await-then-set TOCTOU race (`tchiko/remote/service.py:1670-1682, 2095-2113`)

- **Assumption challenged**: Checking `if self._busy:` at `service.py:1670` guarantees `_handle_remote_prompt` at `service.py:1686` will acquire `_busy = True` without another message interleaving.
- **Attack scenario (reproduced in `/tmp/challenge_m3_rc_deep.py`)**:
  - Utterance `u1` passes `if self._busy:` (`line 1670`) and yields at `await self._send_encrypted(client, {"type": "live_voice_stage", "utterance_id": "u1", "stage": "thinking", ...})` (`line 1682`).
  - While that `await` is pending, a `prompt` (or second `live_voice_utterance`) runs `_handle_remote_prompt` and sets `self._busy = True` (`line 2113`).
  - When `u1` resumes into `_handle_remote_prompt`, it hits `if self._busy:` (`line 2095`) and emits `{"type": "error", "message": "Tchiko is still working on the previous request."}` after already emitting `stage="thinking"`.
- **Mitigation**: Move `live_voice_stage: thinking` emission inside `_handle_remote_prompt` **after** `self._busy = True` is set synchronously (or re-check `if self._busy:` / claim busy before `await`).

---

## 3. Caveats

- Probes 1–4 use stubbed `TchikoAgentEngine.process_prompt_async` and `TchikoVoiceEngine` callbacks (with real `RemoteControlService`, `ConfigManager`, `DesktopVisionAgent`, `LiveModeController`, `LiveUpgradeRuntime`, `VerbalConfirmGate`, `KillSwitch`, and `RcTestClient` over E2EE WebSocket) to isolate RC routing and guardrail logic deterministically without external GPU/LLM servers.
- `tests/test_remote_tunnel.py` was not re-run in this round (documented as pre-existing host `config/environment.sqlite` token leak by `worker_m3_remote` and `reviewer_m3_2`).

---

## 4. Conclusion

**Verdict: REQUEST_CHANGES.**
Milestone M3 Remote Control Live Mode parity cannot be approved until the `[HIGH]` `desktop_agent._confirmed_destructive` guardrail bypass leak in `tchiko/remote/service.py:1500-1504` is fixed (with regression tests covering non-mouse confirmed RC commands, `KillSwitch` abort, `stage="busy"`, and stale-epoch supersede). Fixing the `[LOW]` `_busy` check-then-await TOCTOU (`service.py:1682`) is also recommended.

---

## 5. Verification Method

Re-run from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
```bash
.venv/bin/python /tmp/challenge_m3_rc.py
.venv/bin/python /tmp/challenge_m3_rc_deep.py
.venv/bin/python -m pytest -v tests/test_remote_live_fast_path.py tests/test_remote_e2e.py tests/test_remote_crypto.py tests/test_security_and_enhancements.py
.venv/bin/python -m pytest -v tests/e2e_live -k "f12 or f13 or t3_09 or t3_12 or t3_14 or t3_15 or t3_20 or t4_06 or t4_07 or t4_08"
sha256sum antigravity.yaml
```
Invalidation / Pass conditions:
- `probe_4c_confirmed_destructive_leaks` reports 0 leaks (`da._confirmed_destructive` is `False` after RC non-mouse confirmed command, `_busy=True`, `KillSwitch` abort, and `live_tts_interrupt` supersede; subsequent unconfirmed `desktop_agent.run_goal("delete ...")` returns `exit_code=409`).
- All 31 unit tests and 32 E2E tests pass, and `antigravity.yaml` SHA-256 remains `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.
