# Handoff Report — `explorer_m3_r7_1` (Hard Handoff)

**Core Finding**: Bumping `self._live_voice_turn` + resetting `self._voice_speech_mute_turn = 0` under `self._get_brief_state_lock()` in `_on_live_mode_state("off" | "" | "stopped")` and `quit()` introduces **zero deadlocks** (`_brief_state_lock` is a strict leaf lock). However, two refinements are required to avoid a TOCTOU race and a unit-test regression:
1. Checking `_live_turn_is_current(turn_id)` / `live_mode.is_active` only *before* `_register_voice_turn_brief_state` leaves a lock-gap TOCTOU window (`_on_live_mode_state("off")` can fire between the check and `_register_voice_turn_brief_state`, or between registration and `set_agent_busy(True)` / dispatch); the check must also be enforced **inside `_register_voice_turn_brief_state` under `_get_brief_state_lock()`** and **after registration before `set_agent_busy(True)` and dispatch** in `_dispatch_live_prompt_to_agent`.
2. **`tests/test_noca_live.py:228, 252-271`** (`TestDesktopNocaRouting.test_casual_speech_does_not_start_noca`) constructs `app.live_mode = SimpleNamespace(is_active=False, upgrade=None)` with `app.voice_engine.is_active = True` and calls `_route_voice_transcript("how are you today")` expecting `intent == "talk"` to run and record a turn. An unconditional `live_mode.is_active is False` return inside `intent == "talk"` would break that test; gating `intent == "talk"` on `not self._live_turn_is_current(turn_id)` OR `(live_mode.is_active is False and not voice_engine.is_active)` closes both `3A` and the pre-callback `LiveModeController.stop()` window while keeping `test_noca_live.py` green.

---

## 1. Observation

### 1.1 Complete Path Trace (`_route_voice_transcript` → execution / teardown)
1. **Transcript acceptance (`main.py:857-877`)**:
   - `_on_voice_transcript` acquires `self._voice_transcript_guard()` (`_voice_transcript_lock`, `main.py:864`), then `voice_engine._live_session_lock` (`RLock`, `main.py:868-870`), checks `_voice_session_is_current(session)` (`main.py:871`), and calls `_route_voice_transcript(transcript, utterance_gen)` (`main.py:873` / `877`).
2. **Synchronous routing & turn bump (`main.py:879-1150`)**:
   - `main.py:883-886`: rejects stale `utterance_gen`; updates `_last_voice_utterance_gen`.
   - `main.py:892-905`: handles instant controls (`"mute_speech"` → `_cancel_active_voice_stream(mute_pending=True)`, `stop_speaking()`, return; `"stop_desktop"` → `_bump_live_voice_turn()`, `stop_desktop_control()`, speak `"Stopped."`, return; `"repeat_last"` → speak, return).
   - `main.py:908-945`: `live_mode.upgrade` correction/confirm/kill guardrails.
   - `main.py:948-949`: `_cancel_active_voice_stream()` + `voice_engine.stop_speaking()`.
   - `main.py:953`: `turn_id = self._bump_live_voice_turn()` (acquires `_get_brief_state_lock()` at `main.py:1414-1416`, increments `self._live_voice_turn`).
   - **Matched desktop branch (`main.py:955-980`)**: guarded by `self.live_mode.is_active and matched_live_desktop_command(transcript)`. Spawns `tchiko-live-early` (`_settle_covered_early_start`, checks `_live_turn_is_current` at `1489, 1509, 1533`) or `tchiko-live-matched` (`_run_matched_live_desktop`, checks `_live_turn_is_current` at `1550, 1567, 1579, 1612`).
   - **Direct fast path (`main.py:984-1001`)**: submits `_dispatch_live_prompt_to_agent(..., live_direct=True, speak_done_override=False)` to `_StandbyDispatchPool` (`tchiko-voice-direct`) via `submit_handover` (`pre_timeout_sec=0.02`, `handover_sec=0.001`), then returns (releasing `_live_session_lock` and `_voice_transcript_lock`).
   - **Router thread (`main.py:1003-1150`)**: spawns `tchiko-voice-router` (`_maybe_noca_then_route`, `main.py:1150`), then returns (releasing `_live_session_lock` and `_voice_transcript_lock`).
     - `_maybe_noca_then_route` (`1103-1148`): if NOCA opt-in and `_live_turn_is_current(turn_id)`, optionally classifies and runs `try_noca_live_command(..., should_continue=lambda: self._live_turn_is_current(turn_id))`. On `outcome.handled`, re-checks `_live_turn_is_current(turn_id)` at `1128`. Otherwise calls `_route_and_execute(preclassified_intent=preclassified)` (`1148`).
     - `_route_and_execute` (`1003-1101`):
       - Checks `_live_turn_is_current(turn_id)` at `1004`, classifies (`wants_live_brief_or_followup` / `is_live_casual_talk` / `classify_voice_turn`), re-checks `_live_turn_is_current(turn_id)` at `1019`.
       - **`intent == "talk"` (`1021-1092`)**: snapshots `_voice_stream_cancel_epoch` under `_get_brief_state_lock()` (`1022-1023`), calls `voice_engine.start_stream_session()` outside lock (`1025`), validates `_live_turn_is_current` + cancel epoch under lock (`1030-1037`), checks `_live_turn_is_current(turn_id)` at `1044` (note: line `1044-1045` currently returns without cancelling `stream` if `_live_voice_turn` changed between `1037` and `1044`), runs `stream_casual_reply` (`1059`), checks `was_cancelled` under lock (`1060-1064`), runs `stream.finish()` (`1076`), checks `post_finish_cancelled` under lock (`1077-1084`), calls `voice_engine.speak` if `not post_finish_cancelled` (`1085-1086`), shows bubble & records turn (`1087-1091`).
       - **Task / brief (`1095-1101`)**: calls `_dispatch_live_prompt_to_agent(..., live_direct=False, speak_done_override=brief_requested)`.
3. **`_dispatch_live_prompt_to_agent` (`main.py:1152-1410`)**:
   - `1165`: blank transcript guard.
   - `1167`: `_live_turn_is_current(turn_id)`. (**Note**: `live_mode.is_active` is NOT checked anywhere in this method.)
   - `1169-1202`: early-start check/settlement; re-checks `_live_turn_is_current(turn_id)` at `1194, 1201`. (Note `1169`: `getattr(self.live_mode, "upgrade", None)` assumes `self.live_mode` exists; `getattr(getattr(self, "live_mode", None), "upgrade", None)` is safer.)
   - `1204-1206`: checks `assistant_win._destroyed`.
   - `1208-1212`: calls `_register_voice_turn_brief_state` (`1671-1717`), which unconditionally acquires `_get_brief_state_lock()` (`1692`) and appends `entry` to `_voice_turns`. (Only caller in the entire repo is `main.py:1208`.)
   - `1219`: unconditionally calls `self.voice_engine.set_agent_busy(True)`.
   - `1232-1286`: under `_get_brief_state_lock()`, checks `completed`/`speech_muted`/`stream_cancelled` (`1233-1237`), opens `start_stream_session` outside lock (`1244`), re-validates under lock (`1250-1271`, checking `cur_cancel_epoch != stream_cancel_epoch` and `active_tid > turn_id`, though not `_live_turn_is_current(turn_id)`).
   - `1304-1348`: dispatches via `submit_live_prompt_off_gtk`, `GLib.idle_add(submit_inline_prompt)`, or `engine.process_prompt_async`, setting `dispatched = True`.
   - `1352-1382`: `finally:` when `not dispatched` rolls back `turn_entry` via `_rollback_voice_turn_brief_state`, cancels `turn_stream`, and if `not has_remaining`, calls `self.voice_engine.set_agent_busy(False)`.
4. **Teardown (`_on_live_mode_state` `main.py:786-823`, `LiveModeController.stop` `tchiko/live_mode.py:433-500`, `quit` `main.py:2116-2142`)**:
   - `LiveModeController.stop()` sets `self._active = False` (`live_mode.py:438`), calls `voice_engine.invalidate_live_session()` (`live_mode.py:457`, setting `voice_engine._active = False` and bumping `_live_session`), and spawns `tchiko-live-stop` (`_finish_stop` → `_stop_locked`), which runs `desktop_agent.cancel()`, `disarm_live_vision()`, `voice_engine.stop_live()` (which joins `listen_thread` up to `1.5s` and emits `"off"` at `voice_engine.py:1420`), and `_emit_unified_state()` (`live_mode.py:499`).
   - `_on_live_mode_state("off" | "" | "stopped")` (`main.py:790-818`) cancels `_active_voice_stream`, marks/clears existing `_voice_turns`, bumps `_voice_stream_cancel_epoch`, calls `ve.set_agent_busy(False)`, **without bumping `_live_voice_turn` or resetting `_voice_speech_mute_turn`**.
   - `quit()` (`main.py:2132-2141`) clears `_voice_turns`, resets `_voice_stream_cancel_epoch = 0`, **without bumping `_live_voice_turn` or resetting `_voice_speech_mute_turn`**.

### 1.2 Lock Hierarchy & Deadlock Verification
- **`_BRIEF_STATE_INIT_LOCK`** (`main.py:185, 1622`): leaf lock, only creates `_brief_state_lock`.
- **`app._brief_state_lock`** (`_get_brief_state_lock()`, `main.py:1618-1627`):
  - **Strict leaf lock** across all 28 `with self._get_brief_state_lock():` blocks in `main.py` (`761, 791, 1022, 1030, 1051, 1060, 1077, 1232, 1250, 1282, 1320, 1362, 1369, 1390, 1398, 1414, 1692, 1720, 1791, 1871, 1880, 1888, 1910, 1968, 2066, 2086, 2132`).
  - Inside `_brief_state_lock`, only Python dict/list/deque/int mutations, `Event.set()`, `self.voice_engine.is_active` bool read, and `live_config` pure functions are executed.
  - `stream.cancel()`, `stream.feed()`, `stream.finish()`, `start_stream_session()`, `voice_engine.speak()`, `voice_engine.set_agent_busy()` (lock-free bool assignment at `tchiko/voice_engine.py:1149-1151`), `ghost_win.set_voice_state()` (`GLib.idle_add` at `tchiko/ghost_widget.py:602`), `assistant_win.record_live_log()` (`LIVE_LOG.append` at `tchiko/assistant_window.py:537`), `submit_live_prompt_off_gtk()` (`_task_seq_lock` at `tchiko/assistant_window.py:1372`) are ALL called **outside** `_brief_state_lock`.
- **`_voice_transcript_lock`** → **`voice_engine._live_session_lock`** (`main.py:864-870`):
  - Only acquires `_brief_state_lock` (leaf), `assistant_win.record_live_log`, `voice_engine.stop_speaking` / `speak`, and `_StandbyDispatchPool._lock` (leaf) + `pre_event.wait(0.02)` (signalled by `_StandbyWorker`, which only acquires `_brief_state_lock` and `assistant_win._task_seq_lock`).
- **`live_mode._startup_lock`** (`tchiko/live_mode.py:283, 469`) & **`live_mode._lock`** (`tchiko/live_mode.py:183, 208`):
  - `_emit_unified_state()` (`live_mode.py:182-229`) releases `live_mode._lock` BEFORE calling `self.on_state_change(state, detail)` (`_on_live_mode_state`).
  - `voice_engine._speak_queue_lock` (`tchiko/voice_engine.py:2667`) calls `_emit_state` → `_on_live_mode_state`, which only acquires `_brief_state_lock` (leaf).

### 1.3 Existing Tests Audit (`live_mode = None` vs `live_mode.is_active == False`)
| File & Line | Fake `app.live_mode` | Calls `_route_voice_transcript` / `_dispatch_live_prompt_to_agent`? | Impact of `live_mode.is_active is False` check |
|---|---|---|---|
| `tests/test_noca_live.py:222-271` (`TestDesktopNocaRouting`) | `SimpleNamespace(is_active=False, upgrade=None)` (`voice_engine.is_active=True`) | Calls `_route_voice_transcript("how are you today")` → `intent == "talk"` (`265`) expecting `record_turn("assistant", ...)` (`270`); calls `_route_voice_transcript` for NOCA handled tasks (`291, 309`) | **BREAKS `test_casual_speech_does_not_start_noca` if `intent == "talk"` unconditionally checks `live_mode.is_active is False`!** Safe in `_dispatch_live_prompt_to_agent` (never reached by `test_noca_live.py`). |
| `tests/test_live_direct_action.py:183, 1037` | `SimpleNamespace(is_active=True, upgrade=None)` | Both | Safe (`is_active=True`). |
| `tests/test_live_direct_action.py:1685, 1832` | Missing (`getattr(self, "live_mode", None)` is `None`) | Only `_on_agent_response_done` / `_on_live_mode_state("off")` | Safe (`getattr(getattr(self, "live_mode", None), "is_active", True)` defaults to `True`). |
| `tests/test_live_mode_speed.py:445, 704, 753` | `SimpleNamespace(upgrade=...)` (no `is_active` attr) | Only `_settle_covered_early_start`, `_run_matched_live_desktop`, stale `_on_voice_transcript` | Safe (`is_active` defaults to `True` when attr absent). |
| `tests/test_live_mode_speed.py:726, 773, 797, 837, 901` | `SimpleNamespace(..., is_active=True)` | `_on_voice_transcript` (instant controls) | Safe (`is_active=True`). |
| `tests/test_gtk_responsiveness.py:129` | Real `LiveModeController` (starts `False`) | Does not call `_route_voice_transcript` or `_dispatch_live_prompt_to_agent` | Safe. |
| `tests/e2e_live/conftest.py:952` + `test_tier{1,2,3,4}_*.py` | Real `LiveModeController` | All task/brief/talk tests call `live_mode.start()` first; pre-start calls (`test_tier1_features.py:1228,1241,1251`, `test_tier2_boundaries.py:1002`) are instant voice controls returning at `main.py:893-905` | Safe. |

---

## 2. Logic Chain

1. From **Observation 1.2**, `app._brief_state_lock` is a strict leaf lock across all 28 call sites and never nests `_voice_transcript_lock`, `_live_session_lock`, `live_mode._lock`/`_startup_lock`, `voice_engine` locks, or `assistant_win._task_seq_lock`. Therefore, bumping `self._live_voice_turn` and resetting `self._voice_speech_mute_turn = 0` inside `with self._get_brief_state_lock():` in `_on_live_mode_state("off" | "" | "stopped")` and `quit()` cannot deadlock.
2. From **Observation 1.1(4)** and **1.1(3)**, `_on_live_mode_state("off")` can execute concurrently *after* `_dispatch_live_prompt_to_agent` passes line `1167` (`_live_turn_is_current`) and *before* `_register_voice_turn_brief_state` acquires `_get_brief_state_lock()` (`1692`) — or *after* `_register_voice_turn_brief_state` releases `_get_brief_state_lock()` and *before* `set_agent_busy(True)` (`1219`) or `submit_live_prompt_off_gtk` (`1311`). Without checking under `_get_brief_state_lock()` inside `_register_voice_turn_brief_state` AND re-checking `turn_entry.get("completed")`, `_live_turn_is_current(turn_id)`, and `live_mode.is_active is False` before `set_agent_busy(True)` and before dispatching (`1304`), a pre-registration turn can still race past `1167`, register into `_voice_turns`, flip `set_agent_busy(True)` after `"off"` set `False`, or dispatch.
3. Furthermore, because `LiveModeController.stop(background=True)` sets `live_mode._active = False` (`live_mode.py:438`) and `voice_engine._active = False` (`live_mode.py:457` → `voice_engine.py:1384`) up to `1.5s` before `_on_live_mode_state("off")` fires (`voice_engine.py:1420` / `live_mode.py:499`), checking `live_mode.is_active is False` inside `_dispatch_live_prompt_to_agent` closes that window immediately too.
4. From **Observation 1.3**, `tests/test_noca_live.py:228, 252-271` intentionally sets `live_mode.is_active=False` with `voice_engine.is_active=True` and routes `"how are you today"` through `intent == "talk"`. Therefore:
   - In `_dispatch_live_prompt_to_agent` (and `_register_voice_turn_brief_state`), checking `getattr(getattr(self, "live_mode", None), "is_active", True) is False` is safe for all existing tests and missing-`live_mode` bare instances (`getattr(..., True)`).
   - In `_route_and_execute` (`intent == "talk"`), checking `not self._live_turn_is_current(turn_id)` (bumped by `_on_live_mode_state("off")`) PLUS `(getattr(getattr(self, "live_mode", None), "is_active", True) is False and not getattr(getattr(self, "voice_engine", None), "is_active", True))` closes both `3A` and the `LiveModeController.stop()` pre-callback window **without** breaking `tests/test_noca_live.py::TestDesktopNocaRouting::test_casual_speech_does_not_start_noca`.

---

## 3. Caveats

- This investigation is read-only; no repository files or `/tmp/` probes were modified or executed.
- The `1D` / `1D-bis` (`_voice_speech_mute_turn`) fix design is coordinated separately and only referenced here insofar as `_on_live_mode_state("off" | "" | "stopped")` and `quit()` reset `_voice_speech_mute_turn = 0` under `_get_brief_state_lock()` alongside bumping `_live_voice_turn`.

---

## 4. Conclusion — Minimal Fix Specification for `worker_m3_r7_desktop` (`main.py` only)

Apply the following minimal changes strictly in `main.py`:

1. **`_on_live_mode_state` (`main.py:791-812`)**:
   Inside `with self._get_brief_state_lock():` in the `else:` (`state in ("off", "", "stopped")`) branch, bump `_live_voice_turn` and reset `_voice_speech_mute_turn`:
   ```python
   self._live_voice_turn = int(getattr(self, "_live_voice_turn", 0)) + 1
   self._voice_speech_mute_turn = 0
   ```
   (Bare `TchikoApplication.__new__` safe via `getattr(..., 0)`.)

2. **`quit` (`main.py:2132-2141`)**:
   Inside `with self._get_brief_state_lock():`, also invalidate in-flight turns and reset mute watermark:
   ```python
   self._live_voice_turn = int(getattr(self, "_live_voice_turn", 0)) + 1
   self._voice_speech_mute_turn = 0
   ```

3. **Helper predicate on `TchikoApplication` (or inline check)**:
   - For task dispatch (`_dispatch_live_prompt_to_agent` & `_register_voice_turn_brief_state`):
     `live_inactive = getattr(getattr(self, "live_mode", None), "is_active", True) is False`
     (Returns `False` when `live_mode` is missing, `None`, or lacks `.is_active`; returns `True` only when `live_mode.is_active is False`.)
   - For `intent == "talk"` in `_route_and_execute` (preserving `tests/test_noca_live.py:228, 252-271`):
     ```python
     talk_stopped = (
         getattr(getattr(self, "live_mode", None), "is_active", True) is False
         and not getattr(getattr(self, "voice_engine", None), "is_active", True)
     )
     ```

4. **`_route_and_execute` `intent == "talk"` (`main.py:1021-1092`)**:
   - Before `start_stream_session()` (`1021`): under `self._get_brief_state_lock()`, if `not self._live_turn_is_current(turn_id) or talk_stopped: return`.
   - At `1032` (after `start_stream_session()`, under lock): check `if not self._live_turn_is_current(turn_id) or cur_cancel_epoch != talk_cancel_epoch or talk_stopped:`.
   - At `1044-1045`: check under lock; if `not self._live_turn_is_current(turn_id) or talk_stopped`, clear `self._active_voice_stream` if it is `stream`, then outside lock call `stream.cancel()` (if `stream is not None`) before `return`.
   - At `1060-1064` (`was_cancelled`) and `1081-1084` (`post_finish_cancelled`): include `or talk_stopped`; if `post_finish_cancelled`, skip `speak`, `show_speech_bubble`, and `record_turn` (`return`).

5. **`_register_voice_turn_brief_state` (`main.py:1671-1717`)**:
   - Change return annotation to `Optional[dict[str, Any]]`.
   - Inside `with self._get_brief_state_lock():` (`1692`) BEFORE `turns.append(entry)`:
     ```python
     if (
         not self._live_turn_is_current(turn_id)
         or getattr(getattr(self, "live_mode", None), "is_active", True) is False
     ):
         return None
     ```

6. **`_dispatch_live_prompt_to_agent` (`main.py:1165-1351`)**:
   - At `1167` (before early-start settlement):
     `if not self._live_turn_is_current(turn_id) or getattr(getattr(self, "live_mode", None), "is_active", True) is False: return`
   - At `1169`: use `upgrade_rt = getattr(getattr(self, "live_mode", None), "upgrade", None)` for bare-instance safety.
   - At `1208-1212`:
     ```python
     turn_entry = self._register_voice_turn_brief_state(...)
     if turn_entry is None:
         return
     ```
   - Right BEFORE `self.voice_engine.set_agent_busy(True)` (`1219`, inside `try:` so `finally:` cleans up if needed):
     ```python
     with self._get_brief_state_lock():
         aborted = bool(
             turn_entry.get("completed")
             or not self._live_turn_is_current(turn_id)
             or getattr(getattr(self, "live_mode", None), "is_active", True) is False
         )
     if aborted:
         return
     ```
   - Inside `1253-1259` (after `start_stream_session()`): also include `or not self._live_turn_is_current(turn_id) or getattr(getattr(self, "live_mode", None), "is_active", True) is False`.
   - Right BEFORE dispatching (`1304`, inside `try:`): re-check `aborted` under `_get_brief_state_lock()`; if `aborted`, `return` (so `finally:` with `dispatched=False` rolls back `turn_entry`, cancels `turn_stream`, and resets `set_agent_busy(False)` if `not has_remaining`).

---

## 5. Verification Method

Run sequentially from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion` after `worker_m3_r7_desktop` applies the fix:
1. Edge concurrency probe (verifies `3A`, `3A-bis`, `3B`, `4A`, `4B`, `5C`, etc.):
   `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r6_edge.py`
2. All 7 prior `/tmp/` probes:
   `for s in /tmp/challenge_m3_r5_concurrency.py /tmp/review_m3_r6_1_adversarial.py /tmp/review_m3_r4_real_engine_flip.py /tmp/challenge_m3_r3_real_engine.py /tmp/review_m3_r5_adversarial.py /tmp/challenge_m3_r5_pool_and_guardrails.py /tmp/challenge_m3_rc_r3.py; do TCHIKO_LIVE_NOCA=0 .venv/bin/python "$s" || exit 1; done`
3. Unit suites (specifically including `tests/test_noca_live.py` and `tests/test_live_mode_speed.py` alongside `test_live_direct_action.py`):
   `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_noca_live.py tests/test_live_mode_speed.py tests/test_live_mode_enhancements.py tests/test_live_mode.py tests/test_gtk_responsiveness.py tests/test_antigravity_fast_execution.py tests/test_conversation.py tests/test_remote_live_fast_path.py tests/test_security_and_enhancements.py -v --tb=short`
4. `py_compile` & `antigravity.yaml` integrity:
   `.venv/bin/python -m py_compile main.py`
   `sha256sum antigravity.yaml` (must equal `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).

**Invalidation conditions**: Invalidated if `tests/test_noca_live.py::TestDesktopNocaRouting::test_casual_speech_does_not_start_noca` fails, if `3A`/`3A-bis` fail in `/tmp/challenge_m3_r6_edge.py`, or if `antigravity.yaml` SHA-256 changes.
