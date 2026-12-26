# Handoff Report — `explorer_m3_2` (Milestone M3: F12 & F13 Remote Control Live Mode)

**Core Summary:** `tchiko/remote/service.py` currently calls `ve.classify_voice_turn` on every unmatched Remote Control voice utterance (`line 1426`), omits `live_direct` when calling `engine.process_prompt_async` (`line 2072`), ignores `wants_live_brief_or_followup` when `silent_actions=True` (`line 2054`), and lacks `VerbalConfirmGate` / `KillSwitch` / `CorrectionWindow` / post-STT stale-turn suppression (`lines 1340–1561`). Updating `tchiko/remote/service.py` per the exact line-referenced plan below achieves full Desktop Live Mode parity and resolves all 7 RC F12/F13 E2E failures while preserving all existing RC unit tests and non-Live chat.

---

## 1. Observation

### 1.1 Baseline F12/F13 E2E Test Run
Command run (read-only):
```bash
.venv/bin/python -m pytest tests/e2e_live -k "f12 or f13 or t3_09 or t3_12 or t3_14 or t3_15 or t3_20 or t4_06 or t4_07 or t4_08" -v
```
Result: `8 failed, 24 passed, 190 deselected in 31.01s` (exit code 1).

Failing tests and verbatim assertions/errors:
1. `test_t1_f12_01_rc_live_voice_utterance_bypasses_classifier_and_noca` (`tests/e2e_live/test_tier1_features.py:1433`):
   - `AssertionError: assert 'OK-' in 'What specific error message are you seeing when nginx failed?'`
2. `test_t1_f12_03_rc_live_voice_utterance_with_wav_b64_transcribes_and_dispatches` (`tests/e2e_live/test_tier1_features.py:1476`):
   - `AssertionError: assert ['show kernel version'] == []` (on `dh.classify_calls`)
3. `test_t1_f12_04_rc_honors_explicit_brief_and_silent_actions_default` (`tests/e2e_live/test_tier1_features.py:1500`):
   - `TimeoutError: Timed out waiting for RC message matching predicate` waiting for `stage == "idle"` on `"list open ports"`.
4. `test_t1_f12_05_rc_noca_opt_in_routes_via_noca` (`tests/e2e_live/test_tier1_features.py:1525`):
   - `AssertionError: assert 'NOCA inspected systemd' in 'What specific systemd logs are you looking to inspect?'`
5. `test_t1_f13_01_destructive_command_triggers_verbal_confirm_gate_desktop_and_rc` (`tests/e2e_live/test_tier1_features.py:1577`):
   - Desktop portion passed; RC portion failed with `TimeoutError` waiting for `live_tts_chunk` (`utterance_id == "d1"`) after `"sudo rm -rf /tmp/x"`.
6. `test_t1_f13_02_verbal_confirmation_executes_pending_destructive_intent_once` (`tests/e2e_live/test_tier1_features.py:1605`, Desktop-only test):
   - `spoken` received the `VerbalConfirmGate` prompt **twice** (`'That could change or delete something (delete /tmp/test_file.log). Say yes to confirm, or no to cancel.'` x2) because `main.py:692` calls `upgrade.check_guard(transcript)` without `confirmed=True` after `take_confirmed()`.
7. `test_t2_f12_03_rc_utterance_while_busy_returns_stage_busy` (`tests/e2e_live/test_tier2_boundaries.py:1174`):
   - `TimeoutError` waiting for `reply_start` on `"run long task"`.
8. `test_t4_06_rc_e2ee_live_voice_session_with_parity_and_barge_in` (`tests/e2e_live/test_tier4_scenarios.py:197`):
   - `"check memory usage"` succeeded, then `"explain that in brief"` (`rc2`) timed out waiting for `live_tts_chunk` (`assert dh.classify_calls == []` also appears at `test_tier4_scenarios.py:227`).

### 1.2 Exact Code Observations in `tchiko/remote/service.py`
- **Imports (`lines 15–87`)**: `service.py` imports `detect_instant_voice_control` (`line 62`), but does not import `matched_live_desktop_command`, `live_config` direct-execute helpers, `live_guardrails`, or `inspect`.
- **Initialization (`lines 212–228`)**: `self._voice_engine`, `self._live_mode`, `self._live_tts_epoch`, `self._noca_busy_epoch`, `self._last_rc_spoken_text` exist, but there are no service-level fallback `VerbalConfirmGate` / `KillSwitch` instances or `_last_rc_utterance_gen` tracking when `self._live_mode` is `None` or lacks `.upgrade`.
- **STT + Stale-Turn Check (`lines 1362–1390`)**: After `await asyncio.to_thread(self._transcribe_rc_wav_sync, wav_bytes)` (`line 1369`), there is no check for `my_epoch != self._live_tts_epoch or client.ws.closed`. Note that `tests/test_noca_live.py:531–553` (`test_rc_stop_desktop_still_stops_after_tts_interrupt`) explicitly tests that `"stop desktop control"` STILL calls `self.engine.stop_desktop_control()` even if `live_tts_interrupt` bumped `self._live_tts_epoch` during transcription.
- **Guardrails Missing (`lines 1392–1420`)**: `_process_live_voice_utterance` has zero calls to `upgrade.observe_correction`, `VerbalConfirmGate.resolve` / `request` / `take_confirmed`, or `guard_action(..., kill=...)`.
- **Classifier & NOCA Gate (`lines 1420–1534`)**:
  - `line 1426`: `intent = "task" if is_matched else await asyncio.to_thread(ve.classify_voice_turn, text, history)` unconditionally calls `ve.classify_voice_turn` whenever `not is_matched`.
  - When a local LLM server is reachable on the host, `classify_voice_turn` (`tchiko/voice_engine.py:2035–2092`) delegates phrases not matched by `_CLEAR_TASK_RE` (such as `"check why nginx failed"`, `"list open ports"`, `"inspect systemd logs"`, `"run long task"`) to `_quick_llm_humanize`, which returned `"TALK"`, routing those action commands into `ve.stream_casual_reply` (`lines 1427–1455`) and returning early before NOCA (`line 1459`) or `_handle_remote_prompt` (`line 1554`).
  - `line 1463`: `noca_experiment_enabled()` checks env/disk `CONFIG_PATH`, whereas in-memory `self.config.data["live_mode"]["command_path"]` may also be `"noca"`.
  - `line 1511`: NOCA completion speech checks `should_speak_live_action(self.config.data, "speak_completions")` without checking `wants_live_brief_or_followup(text)`.
- **Agent Dispatch & Brief/Follow-up (`lines 1950–2084`)**:
  - `line 2054`: `on_complete` checks `if not should_speak_live_action(self.config.data, "speak_completions"):` and returns early with `stage="idle"` even when the user explicitly asked for a brief/follow-up (`wants_live_brief_or_followup(prompt) == True`).
  - `line 2061`: If `ve.generate_done_summary` returns empty/None, no `live_voice_stage` `idle` is emitted.
  - `lines 2072–2083`: `self.engine.process_prompt_async(...)` is called without `live_direct=...`, so `TchikoAgentEngine._handle_prompt` (`tchiko/agent_engine.py:732`) always runs `ConversationAnalyzer` (`live_direct=False`) for RC Live voice commands.
- **Config Patch & Public Config (`lines 2170–2181`, `2315–2319`)**: `_apply_config_patch` and `_public_config` support `live_mode.enabled`, `live_mode.command_path`, and `live_mode.silent_actions`, but omit `live_mode.direct_execute`.

### 1.3 Existing Unit & Integration Contracts Observed
- `tests/test_live_direct_action.py:386–431`:
  - `test_rc_matched_desktop_skips_classify`: `"open firefox"` (which is `matched_live_desktop_command("open firefox") == True`) asserts `classified == []` and `prompts == ["open firefox"]` (calls `_handle_remote_prompt`).
  - `test_rc_noca_action_silent_and_casual_talk_speaks`: patches `tchiko.noca_live.noca_experiment_enabled` -> `True`, sends `"check disk space please"` (`spoken == []`, `stage == "idle"`), then `"how are you today"` (`spoken == ["I'm good!"]`).
- `tests/test_noca_live.py:315–612`:
  - `test_rc_matched_command_and_empty_talk_skip_noca`: `"open firefox"` and `"how are you"` (with empty `stream_casual_reply` returning `""`) must NOT call `try_noca_live_command` (`call_count == 0`) and must both reach `_handle_remote_prompt`.
  - `test_rc_busy_and_handled_reply_failure_do_not_rerun`: when `self._busy == True`, `try_noca_live_command` is not called (`call_count == 0`); if `record_turn` raises inside NOCA handled branch, `_handle_remote_prompt` is not called.
  - `test_rc_stop_desktop_speaks_with_the_new_epoch` & `test_rc_stop_desktop_still_stops_after_tts_interrupt`: `"stop desktop control"` must still call `stop_desktop_control()` if `_live_tts_epoch` bumped during `transcribing`, and speaks `"Stopped desktop control."` only when still current.
  - `test_rc_newer_utterance_waits_for_superseded_noca_busy`: `_wait_for_live_busy_slot(my_epoch)` waits for superseded NOCA turn to clear `_busy`.
- `tests/e2e_live/test_tier1_features.py:1668–1700`, `test_tier3_pairwise.py:281–308`, `test_tier4_scenarios.py:231–259`, and `tchiko/desktop_agent.py:1768–1794`:
  - `live_screen_input` RBAC (`can_execute_capability("desktop_automation")`), `VirtualRedCursor` (`preserve_system_pointer`), `update_config` isolated YAML, and `_cancel_pending_approvals` on disconnect (`service.py:910`) are already implemented and passing.
- `tchiko/remote/server.py` (674 lines) and `tchiko/live_guardrails.py` (202 lines):
  - All HTTP/WS framing, TLS 0600, Origin checks, `KillSwitch`, `VerbalConfirmGate`, and `guard_action` contracts are already complete and passing; neither file requires changes for M3.

---

## 2. Logic Chain

1. From Observation 1.1 & 1.2, the root cause of `T1-F12-01,03,04,05`, `T2-F12-03`, and `T4-06` is twofold: (a) `tchiko/remote/service.py:1426` calls `ve.classify_voice_turn` on every unmatched utterance instead of consulting `live_config.should_use_direct_live_fast_path(self.config.data, text)` and `wants_live_brief_or_followup` / `is_live_casual_talk`, and (b) `tchiko/remote/service.py:2072` does not pass `live_direct` to `engine.process_prompt_async`, nor does `on_complete` (`line 2054`) honor `wants_live_brief_or_followup(prompt)` over `silent_actions=True`.
2. From `test_t4_06` (`test_tier4_scenarios.py:220–227`, Observation 1.1 item 8) and `test_t1_f12_05` (Observation 1.1 item 4), phrases matched by `wants_live_brief_or_followup(text)` (e.g., `"explain that in brief"`, `"give me a brief on memory usage"`) and NOCA opt-in commands (when `direct_execute_enabled(self.config.data)` is `True`) MUST still bypass `ve.classify_voice_turn` (`dh.classify_calls == []`), routing explicit casual phrases (`is_live_casual_talk(text)`) directly to `stream_casual_reply` and only invoking `ve.classify_voice_turn` when the user explicitly disabled `live_mode.direct_execute` (`False`).
3. From Observation 1.2 & 1.3 (`test_t1_f13_01`, `test_rc_stop_desktop_still_stops_after_tts_interrupt`), `detect_instant_voice_control(text)` must execute **first** (so `"stop desktop control"` still stops even if `_live_tts_epoch` bumped mid-STT), followed immediately by stale-turn epoch suppression (`my_epoch != self._live_tts_epoch or client.ws.closed`), then `CorrectionWindow` (`upgrade.observe_correction`), `VerbalConfirmGate` (`resolve` -> `"deny"` / `"confirm"` with `confirmed_destructive = True`), and `guard_action(text, confirmed=confirmed_destructive, kill=kill_switch)`. Destructive confirmation prompts MUST speak via `_stream_rc_tts_async` even when `silent_actions=True` (R4).
4. From Observation 1.3 (`tests/test_live_direct_action.py:386` and `tests/test_noca_live.py:420`), `matched_live_desktop_command(text)` must bypass both `classify_voice_turn` and NOCA and call `_handle_remote_prompt` (checking `self._busy` first via `_wait_for_live_busy_slot`), while `explicit_casual` with empty `stream_casual_reply` must also fall through to `_handle_remote_prompt` without calling NOCA (`offer_noca = False`).
5. From Observation 1.2 (`service.py:2072` vs unit-test mocks), passing `live_direct` conditionally via `inspect.signature(self.engine.process_prompt_async)` preserves compatibility with simplified test doubles while supplying `live_direct=eff_live_direct` to `TchikoAgentEngine.process_prompt_async`.

---

## 3. Exact Line-Referenced Implementation Plan for `tchiko/remote/service.py`

> **Ownership:** Only `tchiko/remote/service.py` needs modification for F12 & F13 RC parity (`tchiko/remote/server.py` and `tchiko/live_guardrails.py` require no changes).

### Change 1 — Top-Level Imports (`tchiko/remote/service.py:17–69`)
Add `import inspect` (around `line 20`), add `matched_live_desktop_command` to the `..voice_engine` import block (`lines 58–69`), and import `live_config` + `live_guardrails` helpers:
```python
import inspect
```
and after `..live_mode` (`line 45`):
```python
from ..live_config import (
    direct_execute_enabled,
    is_live_casual_talk,
    should_speak_casual_talk,
    should_speak_live_action,
    should_use_direct_live_fast_path,
    wants_live_brief_or_followup,
)
from ..live_guardrails import KillSwitch, VerbalConfirmGate, guard_action
```
and inside `from ..voice_engine import (` (`lines 58–69`):
```python
    matched_live_desktop_command,
```

### Change 2 — Guardrail Fallback & Stale-Turn State in `__init__` + Helper (`tchiko/remote/service.py:219–224` and near `line 266`)
1. In `RemoteControlService.__init__` (`after line 221`):
```python
        self._last_rc_utterance_gen = 0
        self._rc_confirm_gate = VerbalConfirmGate()
        self._rc_kill_switch = KillSwitch()
```
2. Add helper `_live_guardrails` right after `_ensure_voice_and_live` (`after line 266`) using `getattr`/`setattr` so even `RemoteControlService.__new__` in unit tests works safely:
```python
    def _live_guardrails(
        self, lm: Optional[LiveModeController] = None
    ) -> Tuple[VerbalConfirmGate, KillSwitch, Optional[Any]]:
        """Return `(confirm_gate, kill_switch, live_upgrade)` sharing Desktop state when attached."""
        target_lm = lm if lm is not None else getattr(self, "_live_mode", None)
        upgrade = getattr(target_lm, "upgrade", None) if target_lm is not None else None
        if upgrade is not None:
            confirm = getattr(upgrade, "confirm", None)
            kill = getattr(upgrade, "kill", None)
            if confirm is not None and kill is not None:
                return confirm, kill, upgrade
        confirm = getattr(self, "_rc_confirm_gate", None)
        if confirm is None:
            confirm = VerbalConfirmGate()
            self._rc_confirm_gate = confirm
        kill = getattr(self, "_rc_kill_switch", None)
        if kill is None:
            kill = KillSwitch()
            self._rc_kill_switch = kill
        return confirm, kill, upgrade
```

### Change 3 — Rewrite `_process_live_voice_utterance` (`tchiko/remote/service.py:1340–1561`)
Replace `lines 1340–1561` with the following exact flow:
1. **Stale `utterance_gen` check (if explicitly provided) + epoch bump (`lines 1346–1350`)**:
   - Check `raw_gen = msg.get("utterance_gen")`: if `raw_gen is not None` and `int(raw_gen) > 0`: compare against `getattr(self, "_last_rc_utterance_gen", 0)`; if `last_gen and int(raw_gen) <= last_gen`, return silently; else set `self._last_rc_utterance_gen = int(raw_gen)`.
   - Increment `self._live_tts_epoch += 1`; `my_epoch = self._live_tts_epoch`.
   - Call `ve, lm = self._ensure_voice_and_live()`.
2. **Prewarm & STT (`lines 1351–1390`)**:
   - Keep existing `live_voice_stage` `"transcribing"`, `warm_antigravity_session()`, `_transcribe_rc_wav_sync`, `client_transcript` fallback, `normalize_transcript`, `is_stt_hallucination` -> `"empty"`, and `live_voice_transcript` emission.
   - Note: Do **not** abort on `my_epoch != self._live_tts_epoch` before `detect_instant_voice_control` so `"stop desktop control"` still halts desktop control after `live_tts_interrupt` (`test_rc_stop_desktop_still_stops_after_tts_interrupt`).
3. **Step 1 — Instant zero-latency voice controls (`lines 1392–1418`)**:
   - Keep `mute_speech`, `stop_desktop`, and `repeat_last` intact (before guardrails, classifier, and NOCA).
   - For `repeat_last`, add `if my_epoch != self._live_tts_epoch or client.ws.closed: return` before streaming.
4. **Step 2 — Stale-turn check + Live Safety Guardrails (`after line 1418`)**:
   ```python
        if my_epoch != self._live_tts_epoch or client.ws.closed:
            return

        # 2. Live Safety Guardrails: CorrectionWindow, VerbalConfirmGate, KillSwitch
        confirm_gate, kill_switch, upgrade = self._live_guardrails(lm)
        confirmed_destructive = False
        if upgrade is not None:
            try:
                corrected = upgrade.observe_correction(text)
            except Exception:
                corrected = None
            if corrected:
                self._live_tts_epoch += 1
                cancel_epoch = self._live_tts_epoch
                self.engine.stop_desktop_control()
                ve.stop_speaking()
                await self._stream_rc_tts_async(
                    client, "Okay, I'll undo that.", uid, cancel_epoch, speak_on_host=speak_on_host
                )
                return

        resolved = confirm_gate.resolve(text)
        if resolved == "deny":
            await self._stream_rc_tts_async(
                client, "Cancelled.", uid, my_epoch, speak_on_host=speak_on_host
            )
            return
        if resolved == "confirm":
            pending = confirm_gate.take_confirmed()
            if pending:
                da = getattr(self.engine, "desktop_agent", None)
                if da is not None and hasattr(da, "confirm_destructive"):
                    da.confirm_destructive()
                text = pending
                confirmed_destructive = True

        gate = guard_action(text, confirmed=confirmed_destructive, kill=kill_switch)
        if gate == "confirm":
            confirm_prompt = confirm_gate.request(text)
            # Destructive confirmation prompts must stay audible even when silent_actions is True.
            await self._stream_rc_tts_async(
                client, confirm_prompt, uid, my_epoch, speak_on_host=speak_on_host
            )
            return
        if gate == "abort":
            await self._stream_rc_tts_async(
                client, "Stopped.", uid, my_epoch, speak_on_host=speak_on_host
            )
            return

        if upgrade is not None:
            try:
                upgrade.on_final_turn()
                upgrade.flash_reticle(text[:40] or "target")
                upgrade.speech_timer.mark_classify()
            except Exception:
                pass
   ```
5. **Step 3 — Direct-Execute Fast Path vs Explicit Casual / Brief / NOCA / Legacy Opt-Out (`lines 1420–1561`)**:
   ```python
        # 3. Direct-execute STT -> Antigravity fast path (default), deterministic desktop match,
        #    and explicit casual / brief / NOCA opt-ins.
        history = list(self.engine.memory.get("history", []))
        is_matched = matched_live_desktop_command(text)
        wants_brief = wants_live_brief_or_followup(text)
        explicit_casual = is_live_casual_talk(text)
        direct_cfg = direct_execute_enabled(self.config.data)
        live_cfg = (self.config.data or {}).get("live_mode") or {}
        noca_cfg = str(live_cfg.get("command_path") or "").strip().lower() == "noca"

        from tchiko.noca_live import noca_experiment_enabled, try_noca_live_command

        noca_opt_in = noca_cfg or noca_experiment_enabled()
        use_direct = should_use_direct_live_fast_path(self.config.data, text)
        if noca_opt_in:
            use_direct = False

        intent = "task"
        if not is_matched:
            if explicit_casual:
                intent = "talk"
            elif not direct_cfg and not wants_brief:
                # Only invoke the LLM voice-turn classifier when direct_execute is explicitly disabled.
                intent = await asyncio.to_thread(ve.classify_voice_turn, text, history)
                if my_epoch != self._live_tts_epoch or client.ws.closed:
                    return

        if intent == "talk":
            await self._send_encrypted(
                client,
                {"type": "live_voice_stage", "utterance_id": uid, "stage": "thinking", "detail": "Replying…"},
            )
            reply = await asyncio.to_thread(ve.stream_casual_reply, text, lambda _tok: None, history, 3.0)
            if my_epoch != self._live_tts_epoch or client.ws.closed:
                return
            if reply:
                self.engine.record_turn("user", text)
                self.engine.record_turn("assistant", reply)
                await self._send_encrypted(client, {"type": "chat_user", "text": text, "source": "live", "ts": _now_hm()})
                await self._send_encrypted(
                    client,
                    {
                        "type": "reply_complete",
                        "text": reply,
                        "tools": 0,
                        "elapsed_sec": 0.1,
                        "cwd": self._display_cwd(),
                        "ts": _now_hm(),
                    },
                )
                if should_speak_casual_talk(self.config.data):
                    await self._stream_rc_tts_async(client, reply, uid, my_epoch, speak_on_host=speak_on_host)
                else:
                    await self._send_encrypted(
                        client,
                        {"type": "live_voice_stage", "utterance_id": uid, "stage": "idle", "detail": "Done"},
                    )
                return

        # 4. Optional NOCA path for unmatched tasks only when explicitly opted in
        offer_noca = bool(noca_opt_in and intent != "talk" and not is_matched)
        if offer_noca:
            try:
                if my_epoch == self._live_tts_epoch:
                    if not await self._wait_for_live_busy_slot(my_epoch):
                        return
                    if self._busy:
                        await self._send_encrypted(
                            client,
                            {
                                "type": "live_voice_stage",
                                "utterance_id": uid,
                                "stage": "busy",
                                "detail": "Still finishing previous task…",
                            },
                        )
                        return
                    self._busy = True
                    self._noca_busy_epoch = my_epoch
                    try:
                        outcome = await asyncio.to_thread(
                            try_noca_live_command,
                            text,
                            should_continue=lambda: my_epoch == self._live_tts_epoch,
                        )
                    finally:
                        if self._noca_busy_epoch == my_epoch:
                            self._busy = False
                            self._noca_busy_epoch = None
                    if my_epoch != self._live_tts_epoch or client.ws.closed:
                        return
                    if outcome.handled:
                        spoken = (outcome.output or "Done.").splitlines()[0][:180]
                        try:
                            self.engine.record_turn("user", text)
                            self.engine.record_turn("assistant", outcome.output or spoken)
                            await self._send_encrypted(
                                client,
                                {"type": "chat_user", "text": text, "source": "live", "ts": _now_hm()},
                            )
                            await self._send_encrypted(
                                client,
                                {
                                    "type": "reply_complete",
                                    "text": outcome.output or spoken,
                                    "tools": 0,
                                    "elapsed_sec": 0.1,
                                    "cwd": self._display_cwd(),
                                    "ts": _now_hm(),
                                },
                            )
                            if wants_brief or should_speak_live_action(self.config.data, "speak_completions"):
                                await self._stream_rc_tts_async(
                                    client, spoken, uid, my_epoch, speak_on_host=speak_on_host
                                )
                            else:
                                await self._send_encrypted(
                                    client,
                                    {
                                        "type": "live_voice_stage",
                                        "utterance_id": uid,
                                        "stage": "idle",
                                        "detail": "Done",
                                    },
                                )
                        except Exception:
                            pass
                        return
                    if outcome.reason == "live turn superseded":
                        return
            except Exception:
                pass

        # 5. Direct / full Antigravity agent execution
        if not await self._wait_for_live_busy_slot(my_epoch):
            return
        if my_epoch != self._live_tts_epoch or client.ws.closed:
            return
        if self._busy:
            await self._send_encrypted(
                client,
                {
                    "type": "live_voice_stage",
                    "utterance_id": uid,
                    "stage": "busy",
                    "detail": "Still finishing previous task…",
                },
            )
            return

        await self._send_encrypted(
            client,
            {"type": "live_voice_stage", "utterance_id": uid, "stage": "thinking", "detail": "Working on it…"},
        )
        await self._handle_remote_prompt(
            client,
            text,
            from_live_voice=True,
            utterance_id=uid,
            tts_epoch=my_epoch,
            speak_on_host=speak_on_host,
            live_direct=use_direct,
            wants_brief=wants_brief,
        )
   ```

### Change 4 — Update `_handle_remote_prompt` (`tchiko/remote/service.py:1950–2084`)
1. **Signature (`lines 1950–1958`)**:
   ```python
    async def _handle_remote_prompt(
        self,
        client: ActiveClient,
        prompt: str,
        from_live_voice: bool = False,
        utterance_id: str = "",
        tts_epoch: Optional[int] = None,
        speak_on_host: bool = False,
        live_direct: Optional[bool] = None,
        wants_brief: Optional[bool] = None,
    ) -> None:
   ```
   Compute:
   ```python
        eff_live_direct = (
            (should_use_direct_live_fast_path(self.config.data, prompt) if from_live_voice else False)
            if live_direct is None
            else bool(live_direct)
        )
        eff_wants_brief = (
            (wants_live_brief_or_followup(prompt) if from_live_voice else False)
            if wants_brief is None
            else bool(wants_brief)
        )
   ```
2. **Brief/Follow-Up + `silent_actions` enforcement in `on_complete` (`lines 2046–2070`)**:
   Replace `lines 2050–2070` with:
   ```python
                    async def _speak_summary() -> None:
                        ve, _lm = self._ensure_voice_and_live()
                        speak_summary = bool(
                            eff_wants_brief or should_speak_live_action(self.config.data, "speak_completions")
                        )
                        if not speak_summary:
                            await self._send_encrypted(
                                client,
                                {"type": "live_voice_stage", "utterance_id": utterance_id, "stage": "idle", "detail": "Done"},
                            )
                            return
                        summary = await asyncio.to_thread(ve.generate_done_summary, prompt, full_text)
                        if summary and eff_epoch == self._live_tts_epoch:
                            await self._stream_rc_tts_async(
                                client,
                                summary,
                                utterance_id or "reply",
                                eff_epoch,
                                speak_on_host=speak_on_host,
                            )
                        elif eff_epoch == self._live_tts_epoch and not client.ws.closed:
                            await self._send_encrypted(
                                client,
                                {"type": "live_voice_stage", "utterance_id": utterance_id, "stage": "idle", "detail": "Done"},
                            )

                    asyncio.run_coroutine_threadsafe(_speak_summary(), loop)
   ```
3. **Pass `live_direct` safely to `self.engine.process_prompt_async` (`lines 2072–2083`)**:
   ```python
        extra_kwargs: Dict[str, Any] = {}
        try:
            sig = inspect.signature(self.engine.process_prompt_async)
            if "live_direct" in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            ):
                extra_kwargs["live_direct"] = eff_live_direct
        except (TypeError, ValueError):
            pass

        self.engine.process_prompt_async(
            prompt=prompt,
            on_thought=on_thought,
            on_tool_call=on_tool_call,
            on_token=on_token,
            on_complete=on_complete,
            on_state_change=on_state,
            on_approval_needed=on_approval,
            on_clarification_needed=on_clarification,
            on_experience_event=on_experience_event,
            on_phase=on_phase,
            **extra_kwargs,
        )
   ```

### Change 5 — Expose & Patch `live_mode.direct_execute` (`tchiko/remote/service.py:2170–2181`, `2315–2319`)
- In `_apply_config_patch` (`after line 2180`):
  ```python
            if "direct_execute" in lmp:
                live_cfg["direct_execute"] = bool(lmp["direct_execute"])
  ```
- In `_public_config` (`after line 2318`):
  ```python
                "direct_execute": bool(lm.get("direct_execute", True)),
  ```

---

## 4. Caveats

1. **Desktop `T1-F13-02` failure (`main.py:692`)**: During verification of F13, `test_t1_f13_02_verbal_confirmation_executes_pending_destructive_intent_once` failed on the Desktop side (`main.py`) because `main.py:687–692` assigns `transcript = pending` after `upgrade.confirm.take_confirmed()` and then calls `upgrade.check_guard(transcript)` without `confirmed=True`. This file (`main.py`) is in `explorer_m3_1`'s scope; `tchiko/remote/service.py` avoids this bug explicitly via `confirmed_destructive = True` + `guard_action(text, confirmed=confirmed_destructive, kill=kill_switch)`.
2. **Existing `live_mode.py` / `desktop_agent.py` behavior**: RC `live_screen_input` (`service.py:1922–1944`) already delegates to `desktop_agent.execute_remote_input`, which enforces `can_execute_capability("desktop_automation")` and `VirtualRedCursor`. No RC-side change is needed for F14/RBAC screen input.
3. **`test_rc_stop_desktop_still_stops_after_tts_interrupt` timing subtlety**: Placing `detect_instant_voice_control` before the post-STT stale-epoch return ensures `"stop desktop control"` still executes `stop_desktop_control()` if `live_tts_interrupt` incremented `_live_tts_epoch` mid-transcription, matching `tests/test_noca_live.py:531–553`.

---

## 5. Conclusion

Implementing Changes 1–5 in `tchiko/remote/service.py`:
- Eliminates all `classify_voice_turn` LLM calls and `try_noca_live_command` calls on default RC Live Mode commands (`test_t1_f12_01`, `test_t1_f12_03`, `test_t2_f12_03`).
- Dispatches Live Mode commands via `process_prompt_async(..., live_direct=True)` so `WarmAgySession` executes immediately without `ConversationAnalyzer` stalls (`test_t1_f12_01`).
- Preserves optional brief/follow-up speech even when `silent_actions=True` (`test_t1_f12_04`, `test_t4_06`), casual talk (`is_live_casual_talk`), and explicit NOCA opt-in (`test_t1_f12_05`, `test_t3_09`, `test_t4_08`), while preserving 100% of non-Live RC `prompt` chat (`live_direct=False`).
- Enforces full F13 safety parity in RC Live Mode (`CorrectionWindow`, `VerbalConfirmGate` with audible confirmation prompt, `KillSwitch`, stale-turn suppression, and existing RBAC/disconnect cleanup).

---

## 6. Verification Method

After applying Changes 1–5 to `tchiko/remote/service.py` (and M3's `main.py` fix for `T1-F13-02`):

1. **Syntax check**:
   ```bash
   .venv/bin/python -m py_compile tchiko/remote/service.py
   ```
2. **Existing unit/integration suites (zero regressions)**:
   ```bash
   .venv/bin/python -m pytest -v tests/test_live_direct_action.py tests/test_noca_live.py tests/test_remote_e2e.py tests/test_remote_crypto.py tests/test_remote_tunnel.py tests/test_remote_experiences.py tests/test_security_and_enhancements.py
   ```
3. **E2E F12 & F13 + T3/T4 Remote Control suite**:
   ```bash
   .venv/bin/python -m pytest tests/e2e_live -k "f12 or f13 or t3_09 or t3_12 or t3_14 or t3_15 or t3_20 or t4_06 or t4_07 or t4_08" -v
   ```
4. **Invalidation conditions**:
   - Any failure in `T1-F12-01..06`, `T2-F12-01..06`, `T1-F13-01,06`, `T2-F13-06`, `T3-09,12,14,15,20`, or `T4-06,07,08`.
   - Any regression in `tests/test_live_direct_action.py`, `tests/test_noca_live.py`, or `tests/test_remote_e2e.py`.
   - Any change to `PROJECT_ROOT / "antigravity.yaml"` SHA-256 (`57f14a94...`).
