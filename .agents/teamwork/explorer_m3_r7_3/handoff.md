# Handoff Report — `explorer_m3_r7_3` (Hard Handoff)

**Summary**: Auditing test stubs across unit and E2E suites reveals a **regression blocker** in `challenger_m3_r6_1`'s Caveat #1 (`tests/test_noca_live.py:228,252-271` stubs `live_mode.is_active=False` and expects `intent == "talk"` to finish, so guarding `_route_and_execute` on `live_mode.is_active is False` would break it), while bumping `_live_voice_turn` in `_on_live_mode_state("off")` + checking `live_mode.is_active is False` only in `_dispatch_live_prompt_to_agent` + gating `_voice_speech_mute_turn > 0` safely passes all existing stubs. Four adjacent pre-registration/shutdown edge cases in `main.py` are also documented, along with exact regression tests to add to `tests/test_live_direct_action.py`.

---

## 1. Observation

### 1.1 How Existing Unit & E2E Tests Stub `TchikoApplication`, `live_mode`, and Voice Lifecycle Hooks

| Suite / Fixture | Location | `TchikoApplication` & `live_mode` Stubbing | Hooks Called / Expected Behavior |
|---|---|---|---|
| `TestDesktopDirectActionSilentMode._make_app` | `tests/test_live_direct_action.py:180-251` | `TchikoApplication.__new__(TchikoApplication)`; sets `_live_voice_turn=0`, `_last_voice_utterance_gen=0`, `_active_voice_stream=None`, `_tchiko_response_spoken=False`, `_ack_cancel_event=None`; does **not** pre-create `_brief_state_lock`, `_voice_turns`, `_voice_stream_cancel_epoch`, or `_voice_speech_mute_turn`. Sets `app.live_mode = SimpleNamespace(is_active=True, upgrade=None)` (`:214`). | Calls `_route_voice_transcript`, `_dispatch_live_prompt_to_agent` (always preceded by `tid = app._bump_live_voice_turn()` at `:633,644,654,808,817,878,886`), `_run_matched_live_desktop(..., turn_id=0)` (`:311,318`), `_on_tchiko_response_ready`, `_on_agent_response_token`, `_on_agent_response_done`. |
| `TestPerTurnAttributionAndPool._build_real_app` | `tests/test_live_direct_action.py:1008-1099` | `TchikoApplication.__new__`; pre-creates `_brief_state_lock`, `_voice_turns`, `_direct_dispatch_pool`; sets `app.live_mode = SimpleNamespace(is_active=True, upgrade=None, stop=lambda: None)` (`:1065`). | Calls `_on_voice_transcript`, `_dispatch_live_prompt_to_agent` (`:1237,1244,1253` after `_bump_live_voice_turn()`), `_on_live_mode_state("off", "Stopped")` (`:1816` with `app.voice_engine.is_active = False` while `live_mode.is_active` remains `True`). |
| Bare `__new__` checks | `tests/test_live_direct_action.py:1685-1697, 1831-1835` | `TchikoApplication.__new__` with **no** `live_mode`, **no** `_live_voice_turn`, **no** `_voice_turns`, **no** `_voice_speech_mute_turn`. | Calls `bare_app._on_agent_response_done("typed prompt", "reply", False)` (`:1695`) and `bare._on_live_mode_state("off", "Stopped")` (`:1833`). |
| `TestSupersededEarlyStartSettle._app` & concurrency tests | `tests/test_live_mode_speed.py:440-453, 702-938` | `TchikoApplication.__new__`; `:451` sets `app.live_mode = SimpleNamespace(upgrade=None)` (**no `is_active` attribute**); `:707,726,756,773,797,837,901` set `is_active=True` or omit `is_active`. | Calls `_settle_covered_early_start`, `_run_matched_live_desktop`, `_on_voice_transcript` (instant controls `"stop talking"`, `"stop desktop control"`, and handshake drop tests). |
| `TestGtkResponsiveness.setUp` | `tests/test_gtk_responsiveness.py:129-140, 219-235` | `TchikoApplication.__new__` with **no** `_live_voice_turn`, `_brief_state_lock`, `_voice_turns`, `_voice_speech_mute_turn`. Wires real `LiveModeController(app.config, app.voice_engine, Mock(), app._on_live_mode_state)` (`:135`). | `test_off_during_slow_start_invalidates_session_and_suppresses_greeting` calls `toggle_live_mode()` twice, triggering `_on_live_mode_state("off", "Live Mode off")` on the partially initialized `app`. |
| `TestDesktopNocaRouting._app` | **`tests/test_noca_live.py:218-313`** | `TchikoApplication.__new__`; sets **`app.live_mode = SimpleNamespace(is_active=False, upgrade=None)`** (`:228`) and `voice_engine.is_active=True` (`:242`). | `test_casual_speech_does_not_start_noca` (`:252-271`) calls `app._route_voice_transcript("how are you today")` with `noca_experiment_enabled() == True` and asserts `app._recorded` contains `("assistant", ...)` from `_route_and_execute`'s `intent == "talk"` path (`main.py:1021-1092`). `test_started_noca_task_does_not_fall_through` (`:273-296`) and `test_superseded_noca_result_is_not_spoken` (`:298-312`) return inside `_maybe_noca_then_route` (`main.py:1127-1145`). |
| `tests/e2e_live/conftest.py` (`desktop_live_harness`) & `test_tier1..4` | `tests/e2e_live/conftest.py:896-1083` | `TchikoApplication.__new__`; initializes `_live_voice_turn=0`, `_last_voice_utterance_gen=0`, `_active_voice_stream=None`, `_tchiko_response_spoken=False`, `_ack_cancel_event=None` (`:957-961`); wires real `LiveModeController(..., on_state_change=app._on_live_mode_state)` (`:1010-1016`). `live_mode.is_active` starts `False` until `.start()` is called. | Every non-control `app._on_voice_transcript` test in `test_tier1_features.py` (`1260-1794`), `test_tier2_boundaries.py` (`1065-1116`), `test_tier3_pairwise.py` (`69-441`), and `test_tier4_scenarios.py` (`67-315`) calls `live_mode.start()` first (`_active = True` synchronously at `tchiko/live_mode.py:268`). Only instant controls (`test_t1_f10_01..03` at `test_tier1_features.py:1222-1256`, `test_t2_f10_03` at `test_tier2_boundaries.py:999-1004`) run before `live_mode.start()`, returning at `main.py:893-905`. `remote_live_harness` (`conftest.py:1288-1316`) runs `RemoteControlService._process_live_voice_utterance` (`tchiko/remote/service.py:1376`), which does not call `app._route_voice_transcript` or `app._dispatch_live_prompt_to_agent`. |
| `tests/test_live_mode_enhancements.py` | `tests/test_live_mode_enhancements.py:1-290` | Does not instantiate or stub `TchikoApplication`; tests `TchikoResponseStreamFilter`, `VirtualRedCursor`, `DesktopInputController`, `DesktopVisionAgent`, `LiveModeController`. | Unaffected by `main.py` changes. |

### 1.2 Compatibility Evaluation of Proposed `1D` / `3A` Mitigations

1. **`live_mode.is_active is False` check**:
   - **BREAKING if placed in `_route_and_execute` before `intent == "talk"`** (as suggested in `challenger_m3_r6_1/handoff.md:81`): `tests/test_noca_live.py:228,252-271` stubs `app.live_mode = SimpleNamespace(is_active=False, upgrade=None)` and calls `app._route_voice_transcript("how are you today")`, expecting `intent == "talk"` to execute `stream_casual_reply` and `record_turn("assistant", ...)`. Returning early on `is_active is False` inside `_route_and_execute` will cause `test_casual_speech_does_not_start_noca` to fail.
   - **SAFE if placed ONLY in `_dispatch_live_prompt_to_agent`** using `if getattr(getattr(self, "live_mode", None), "is_active", True) is False: return` (before registering/dispatching, and re-checked inside `_get_brief_state_lock()`): no unit or E2E test calls `_dispatch_live_prompt_to_agent` with `live_mode.is_active == False`, and missing `live_mode` or missing `is_active` (`test_live_mode_speed.py:451`, `test_live_direct_action.py:1685,1832`) defaults to `True`.
2. **Bumping `_live_voice_turn` and resetting `_voice_speech_mute_turn = 0` in `_on_live_mode_state("off" | "" | "stopped")`**:
   - **SAFE across all unit and E2E tests** provided it uses `int(getattr(self, "_live_voice_turn", 0)) + 1` under `self._get_brief_state_lock()`. Works on bare `TchikoApplication.__new__` (`test_live_direct_action.py:1832`, `test_gtk_responsiveness.py:129`), `desktop_live_harness`, and also handles `3A`/`3A-bis` for `intent == "talk"` via `_live_turn_is_current(turn_id)` (`main.py:1004,1019,1032,1044,1062,1082`) **without** breaking `test_noca_live.py`.
3. **`_voice_speech_mute_turn` watermark check**:
   - **Subtle `turn_id=0` trap**: `_register_voice_turn_brief_state` and `intent == "talk"` MUST guard with `mute_turn = int(getattr(self, "_voice_speech_mute_turn", 0) or 0)` and `muted = mute_turn > 0 and int(turn_id) <= mute_turn` (strictly `mute_turn > 0`). Without `mute_turn > 0`, any caller passing `turn_id=0` when `_voice_speech_mute_turn == 0` would evaluate `0 <= 0` as `True` and be falsely muted.

### 1.3 Adjacent Pre-Registration, Cancellation, and Shutdown Races Found in `main.py`

1. **`[MEDIUM]` Lock-free gap between `_live_turn_is_current(turn_id)` (`main.py:1167,1201`) and `_register_voice_turn_brief_state` (`main.py:1208,1692`)**:
   - `_dispatch_live_prompt_to_agent` checks `self._live_turn_is_current(turn_id)` at `main.py:1167` (and `1201`) *outside* `_get_brief_state_lock()`, runs `early` / `assistant_win._destroyed` checks (`1169-1206`), and then enters `with self._get_brief_state_lock():` in `_register_voice_turn_brief_state` (`main.py:1692`) **without re-checking `_live_turn_is_current(turn_id)` or `live_mode.is_active is False` inside the lock**.
   - If `_on_live_mode_state("off")`, `ctrl == "stop_desktop"` (`main.py:898`), `quit()`, or a superseding `T2` (`2B` via `_bump_live_voice_turn`) runs between line `1167` and line `1692`, `T1` still registers into `_voice_turns`, calls `set_agent_busy(True)`, opens a stream, and dispatches to the agent.
2. **`[MEDIUM]` `intent == "talk"` in `_route_and_execute` (`main.py:1021-1092`) ignores `_voice_speech_mute_turn`**:
   - If `T1` (`intent == "talk"`, `direct_execute=False`) is inside `classify_voice_turn` (`main.py:1018`) or `stream_casual_reply` (`1059`) when `"stop talking"` (`ctrl == "mute_speech"`, `893`) sets `_voice_speech_mute_turn`, `T1` does not check `_voice_speech_mute_turn` before `start_stream_session()` (`1025`), `stream.feed()` (`1057`), `stream.finish()` (`1076`), or `self.voice_engine.speak(reply, ...)` (`1086`).
3. **`[LOW-MEDIUM]` `quit()` (`main.py:2116-2142`) vs in-flight `tchiko-voice-router` / `_direct_dispatch_pool` / `_voice_stream_cancel_epoch`**:
   - `quit()` calls `self.live_mode.stop()` (`2120`), then `self.engine.shutdown()` (`2124`), then `pool.shutdown()` (`2131`), and then resets `self._voice_stream_cancel_epoch = 0` (`2140`) without bumping `_live_voice_turn`, without resetting `_voice_speech_mute_turn`, and without signalling `_ack_cancel_event` or cancelling `_active_voice_stream` if `live_mode` was absent/mocked.
   - If `tchiko-voice-router` was in-flight when `quit()` ran (or `pool` had a queued task), resetting `_voice_stream_cancel_epoch = 0` can match an in-flight `talk_cancel_epoch == 0` / `stream_cancel_epoch == 0`, and `pool.shutdown()` running after `engine.shutdown()` allows a queued standby worker to invoke `engine.process_prompt_async` on a shut-down engine.
4. **`[LOW]` `ctrl == "stop_desktop"` (`main.py:897-901`), `EarlyStartController`, and `silent_actions=False` matched-desktop / NOCA speech paths**:
   - `stop_desktop` (`897-901`) calls `self._bump_live_voice_turn()` and `self.engine.stop_desktop_control()` (`tchiko/agent_engine.py:462-464` -> `desktop_agent.cancel()` at `tchiko/desktop_agent.py:1651-1655`, incrementing `_cancel_seq` and setting `_cancel_event`). This cleanly aborts pre-registration `_run_matched_live_desktop` / `_settle_covered_early_start` / `_dispatch_live_prompt_to_agent` turns (once the `1167->1692` lock gap is closed).
   - `EarlyStartController` (`tchiko/early_start.py`, `tchiko/live_upgrade.py:127-137, 240-328`): `LiveModeController.stop()` (`tchiko/live_mode.py:449-453`) trips `upgrade.kill` synchronously before `config.save()`, and `LiveUpgradeRuntime.stop()` acquires `_launch_lock` and calls `self.early.reset()`. `on_partial_transcript` checks `_started` and `kill.tripped` under `_lock` and `_launch_lock`, preventing post-stop early-start launches.
   - However, if `"stop talking"` (`ctrl == "mute_speech"`, which intentionally does *not* bump `_live_voice_turn`) arrives while a matched-desktop turn (`main.py:1517-1530, 1590-1603`) or opt-in NOCA turn (`main.py:1136-1140`) is running with `silent_actions=False, speak_completions=True`, those paths do not check `_voice_speech_mute_turn` before calling `voice_engine.speak(...)`.

---

## 2. Logic Chain

1. From `1.1` (`tests/test_noca_live.py:228,252-271`), `TestDesktopNocaRouting` relies on `intent == "talk"` running to completion even though `app.live_mode.is_active` is stubbed to `False`. Therefore, gating `_route_and_execute` on `live_mode.is_active is False` (as proposed in `challenger_m3_r6_1/handoff.md:81`) causes a direct unit-test regression (`1.2.1`).
2. Conversely, from `1.1` (`test_live_direct_action.py`, `test_live_mode_speed.py`, `test_gtk_responsiveness.py`, `tests/e2e_live/*`), bumping `_live_voice_turn` in `_on_live_mode_state("off")` under `_get_brief_state_lock()` (`1.2.2`), checking `live_mode.is_active is False` inside `_dispatch_live_prompt_to_agent` (`1.2.1`), and checking `mute_turn > 0 and int(turn_id) <= mute_turn` (`1.2.3`) preserve 100% compatibility with all existing unit and E2E stubs (including bare `__new__` and `test_noca_live.py`).
3. From `1.3.1`–`1.3.4`, closing the `1167 -> 1692` lock gap inside `_register_voice_turn_brief_state` (returning `None` under `_get_brief_state_lock()` if `not self._live_turn_is_current(turn_id)` or `live_mode.is_active is False`, and having `_dispatch_live_prompt_to_agent` abort cleanly when `turn_entry is None`), gating `intent == "talk"` and NOCA/matched-desktop completion speech on `_voice_speech_mute_turn > 0 and int(turn_id) <= _voice_speech_mute_turn`, and hardening `quit()` (incrementing `_live_voice_turn` and `_voice_stream_cancel_epoch`, cancelling stream/ack, and calling `pool.shutdown()` before `engine.shutdown()`) eliminates the remaining pre-registration and shutdown windows.

---

## 3. Caveats

- **Read-only audit**: No repository files were modified and no test commands were executed by this explorer; all findings are established by direct static inspection of the cited files and `/tmp/challenge_m3_r6_edge.py`.
- `tests/test_antigravity_fast_execution.py`, `tests/test_remote_live_fast_path.py`, and `tests/test_security_and_enhancements.py` were confirmed via `grep_search` not to instantiate `TchikoApplication`, `_on_live_mode_state`, `_route_voice_transcript`, or `_dispatch_live_prompt_to_agent`, and were not read line-by-line.
- In `tests/test_live_direct_action.py:1815-1816`, `app.live_mode.is_active` is left `True` when calling `app._on_live_mode_state("off", "Stopped")`; the test still passes because `_on_live_mode_state("off")` cancels the registered turn and bumps `_live_voice_turn`.

---

## 4. Conclusion

1. **Test compatibility**:
   - **Do NOT** check `live_mode.is_active is False` inside `_route_and_execute` before `intent == "talk"`, as it would break `tests/test_noca_live.py::TestDesktopNocaRouting::test_casual_speech_does_not_start_noca` (`:228,252-271`).
   - Checking `getattr(getattr(self, "live_mode", None), "is_active", True) is False` **only** inside `_dispatch_live_prompt_to_agent` (and under `_get_brief_state_lock()` at registration), bumping `_live_voice_turn` + resetting `_voice_speech_mute_turn = 0` inside `_on_live_mode_state("off" | "" | "stopped")` using `getattr` defaults, and requiring `mute_turn > 0 and int(turn_id) <= mute_turn` are **100% compatible** with all unit tests (`test_live_direct_action.py`, `test_live_mode_speed.py`, `test_live_mode_enhancements.py`, `test_gtk_responsiveness.py`, `test_noca_live.py`) and all E2E suites (`tests/e2e_live/conftest.py`, `test_tier1..4`).
2. **Adjacent `main.py` fixes recommended alongside `1D` and `3A`**:
   - Close the `main.py:1167 -> 1692` lock gap by validating `self._live_turn_is_current(turn_id)` and `live_mode.is_active is not False` inside `_get_brief_state_lock()` during registration.
   - Apply the `mute_turn > 0 and int(turn_id) <= mute_turn` guard in `_route_and_execute` (`intent == "talk"` at `main.py:1022-1086`), `_maybe_noca_then_route` (`1136`), and `_finish_covered_early_start` / `_run_matched_live_desktop` (`1519,1526,1593,1599`).
   - In `quit()` (`main.py:2116-2142`): shut down `_direct_dispatch_pool` before `engine.shutdown()`, bump `_live_voice_turn` and `_voice_stream_cancel_epoch` (instead of resetting epoch to `0`), reset `_voice_speech_mute_turn = 0`, and cancel any active stream/`_ack_cancel_event` under `_get_brief_state_lock()`.
3. **Unit tests to add to `tests/test_live_direct_action.py`** (without touching `antigravity.yaml`, using `TestPerTurnAttributionAndPool._build_real_app` + `env_store` isolation):
   - **`test_pre_registration_stop_talking_mutes_in_flight_classify_and_brief_turns` (`1D` & `1D-bis` + follow-up `T2` + `intent == "talk"`)**:
     - Block `T1` in `classify_voice_turn` (`direct_execute=False, silent_actions=False, speak_completions=True`) and `T1-bis` in `tchiko-voice-router` via patched `main.wants_live_brief_or_followup` (`direct_execute=True, silent_actions=True, speak_completions=True`, both `prefer_tag=True` and `stream_tts=True, prefer_tag=False`); send `"stop talking"` before releasing; assert `spoken == []`, streams cancelled/never started, `_voice_turns == []`; then send `T2` (`"give me a brief on cpu usage"`) and assert `T2` speaks normally (verifying `turn_id > _voice_speech_mute_turn` is not muted). Also verify `intent == "talk"` blocked in `classify_voice_turn` is muted by `"stop talking"`.
   - **`test_pre_registration_live_mode_off_aborts_in_flight_classify_and_brief_turns` (`3A` & `3A-bis` + re-enable reset)**:
     - Block `T1` in `classify_voice_turn` (`direct_execute=False, stream_tts=True, prefer_tag=False`) and `T1-bis` in `tchiko-voice-router` (`direct_execute=True`); set `app.live_mode.is_active = False`, `app.voice_engine.is_active = False`, call `app._on_live_mode_state("off", "Stopped")`; release blocker; assert `spoken == []`, `streams == []`, `handled_prompts == []`, `_voice_turns == []`, `busy_calls[-1] is False`, and `_voice_speech_mute_turn == 0` after `"off"` so a subsequent turn after Live Mode restarts speaks normally.

---

## 5. Verification Method

After applying the `main.py` fixes and adding the regression tests in `tests/test_live_direct_action.py`, run sequentially from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:

```bash
TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r6_edge.py
.venv/bin/python -m pytest \
  tests/test_live_direct_action.py \
  tests/test_live_mode_speed.py \
  tests/test_live_mode_enhancements.py \
  tests/test_noca_live.py \
  tests/test_gtk_responsiveness.py \
  tests/test_live_mode.py -v --tb=short
.venv/bin/python -m pytest tests/e2e_live/ -v --tb=short
sha256sum antigravity.yaml
```

**Expected results & invalidation conditions**:
- `/tmp/challenge_m3_r6_edge.py` exits `0` (`ALL M3 R6 EDGE PROBES PASSED`, including `1D`, `1D-bis`, `3A`, `3A-bis`).
- `tests/test_noca_live.py` (`TestDesktopNocaRouting::test_casual_speech_does_not_start_noca`), `test_live_direct_action.py`, `test_live_mode_speed.py`, `test_live_mode_enhancements.py`, `test_gtk_responsiveness.py`, `test_live_mode.py`, and `tests/e2e_live/` all pass with `0` failures.
- `sha256sum antigravity.yaml` remains `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.
- Invalidated if any of the suites above fail or `antigravity.yaml` is mutated.
