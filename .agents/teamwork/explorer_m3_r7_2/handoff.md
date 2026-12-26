# Handoff Report — `explorer_m3_r7_2` (Hard Handoff)

**Core Finding**: Pre-registration `"stop talking"` (`1D`/`1D-bis`) leaks speech because `ctrl == "mute_speech"` (`main.py:893-896`) does not bump `_live_voice_turn` and `_cancel_active_voice_stream(mute_pending=True)` (`main.py:760-784`) only mutes turns already inside `_voice_turns`. A monotonic `_voice_speech_mute_turn` watermark in `main.py` — enforced under `_get_brief_state_lock()` in `_register_voice_turn_brief_state`, `intent == "talk"`, NOCA, and matched-desktop/early-start paths, and **not** reset in `_on_live_mode_state("off")` — fixes `1D`/`1D-bis` cleanly without modifying `voice_engine.py` or `assistant_window.py`.

---

## 1. Observation

### 1.1 Reproduction of `1D` / `1D-bis`
Command run from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
```
TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r6_edge.py
```
Exit code `1`. Verbatim relevant output:
- `1D (pre-registration 'stop talking' during classify_voice_turn): spoken=[('Spoke after stop talking!', False)]`
- `1D-bis (pre-registration 'stop talking' brief, direct_execute=True): spoken=[('Brief spoke after stop talking!', False)]`
- `3A (pre-registration Live Mode 'off' race): spoken=[], streams=1, busy=[False, True]`
- `3A-bis (pre-registration brief Live Mode 'off' race): spoken=[('Brief spoke after Live Mode OFF!', False)]`

### 1.2 Exact Code Observations in `main.py`
1. **Default attribute initialization & `TchikoApplication.__new__` safety**:
   - `main.py:377-382` and `434-444` initialize `_live_voice_turn = 0`, `_active_voice_stream = None`, `_active_voice_stream_turn_id = None`, `_voice_stream_cancel_epoch = 0`, `_tchiko_response_spoken = False`, `_live_brief_requested = False`, `_pending_brief_prompts = []`, `_brief_state_lock = threading.Lock()`, `_voice_turns = []`. There is currently no `_voice_speech_mute_turn` attribute.
   - `tests/test_gtk_responsiveness.py:129-139`, `tests/test_live_direct_action.py:183-189, 1685-1695, 1832-1835`, `tests/test_live_mode_speed.py:704-916`, and `/tmp/challenge_m3_r6_edge.py:873-882` construct bare `TchikoApplication.__new__(TchikoApplication)` instances without calling `__init__`. All state accesses in `_cancel_active_voice_stream`, `_on_live_mode_state`, `_on_agent_response_token`, `_on_agent_response_done`, and `_get_*` (`main.py:1618-1670`) use `getattr(self, ..., default)` and lazy lock/list accessors.
2. **All callers of `_cancel_active_voice_stream` and `_bump_live_voice_turn` (and check for `on_voice_control`)**:
   - `_cancel_active_voice_stream` (`main.py:760-784`) has exactly 3 callers across the repository:
     - `main.py:790` (`_on_live_mode_state` when `state in ("off", "", "stopped")`, `mute_pending=True`)
     - `main.py:894` (`_route_voice_transcript` when `ctrl == "mute_speech"`, `mute_pending=True`)
     - `main.py:948` (`_route_voice_transcript` before line `953`, `mute_pending=False`)
   - `_bump_live_voice_turn` (`main.py:1412-1416`) acquires `self._get_brief_state_lock()` and increments `self._live_voice_turn`. Callers in `main.py`:
     - `main.py:898` (`ctrl == "stop_desktop"`)
     - `main.py:912` (`upgrade.observe_correction(transcript)` truthy)
     - `main.py:953` (normal non-control transcript acceptance)
   - `grep_search` across the repository confirms there is **no** `on_voice_control` method or secondary control path; all voice controls route through `TchikoVoiceEngine.on_transcript -> TchikoApplication._on_voice_transcript -> _route_voice_transcript -> detect_instant_voice_control(transcript)` (`tchiko/voice_engine.py:561-572`, `main.py:857-905`). (RC has its own separate WebSocket handler in `tchiko/remote/service.py:1441-1450` using `self._live_tts_epoch += 1`.)
3. **Why `"stop talking"` does NOT bump `_live_voice_turn` (`main.py:893-896` vs `953`)**:
   - `ctrl == "mute_speech"` (`main.py:893-896`) calls `self._cancel_active_voice_stream(mute_pending=True)`, `self.voice_engine.stop_speaking()`, and returns at `main.py:896` — before `main.py:953`.
   - Because it does not bump `_live_voice_turn`, in-flight tasks continue executing and updating chat/logs (`assistant_win` / `record_live_log`), while only speech is suppressed.
4. **Why `1D` / `1D-bis` fail in `_dispatch_live_prompt_to_agent` (`main.py:1152-1410`) and `_register_voice_turn_brief_state` (`main.py:1671-1717`)**:
   - At `main.py:953`, `T1` gets `turn_id = self._bump_live_voice_turn()` (e.g. `1`) and spawns `tchiko-voice-router` (`main.py:1150`) or submits to `_StandbyDispatchPool.submit_handover()` (`main.py:987-1000`), releasing `_voice_transcript_guard()`.
   - If `"stop talking"` (`ctrl == "mute_speech"`) arrives before `T1` calls `_register_voice_turn_brief_state` (`main.py:1208`), `_voice_turns` is still empty (`[]`), so `_cancel_active_voice_stream(mute_pending=True)` (`main.py:766-779`) marks zero turns and records no mute watermark.
   - When `T1` later enters `_register_voice_turn_brief_state` (`main.py:1678-1695`), `entry` is initialized with `stream_cancelled=False, speech_muted=False`, and `_dispatch_live_prompt_to_agent` (`main.py:1239`) reads `_voice_stream_cancel_epoch` *after* `"stop talking"` already incremented it.
   - Consequently, `T1` passes all mute checks:
     - `main.py:1232-1246`: calls `self.voice_engine.start_stream_session(...)`
     - `main.py:1390-1401`: speaks `speak_ack`
     - `main.py:1794-1800, 1842, 1894` (`_on_tchiko_response_ready`): calls `self.voice_engine.speak(...)`
     - `main.py:1913-1917, 1934-1947` (`_on_agent_response_token`): feeds `stream.feed(token)`
     - `main.py:1987-1990, 2070-2076, 2094-2114` (`_on_agent_response_done`): finishes stream or calls `_on_tchiko_response_ready(..., force_speak=True)` / `self.voice_engine.speak(summary, ...)`
5. **Additional pre-registration speech paths in `main.py` that bypass `_register_voice_turn_brief_state`**:
   - **`intent == "talk"` (`main.py:1021-1092`)**: Reached both when `direct_execute=False` (`classify_voice_turn` at `1018`) AND when `direct_execute=True` for casual talk (`is_live_casual_talk(transcript)` at `1015-1016` because `should_use_direct_live_fast_path` returns `False`). It reads `talk_cancel_epoch = self._voice_stream_cancel_epoch` at `1023`, starts `self.voice_engine.start_stream_session()` at `1025`, streams `stream_casual_reply` at `1059`, calls `stream.finish()` at `1076`, and falls back to `self.voice_engine.speak(reply, blocking=False)` at `1086` — never consulting `_voice_turns` or any mute watermark.
   - **Opt-in NOCA path (`main.py:1136-1140`)**: Checks `self._live_turn_is_current(turn_id)` at `1128`, then calls `self.voice_engine.speak(spoken, blocking=False)` at `1140` without checking whether `turn_id` was muted by `"stop talking"`.
   - **Early-start / matched desktop (`main.py:1505-1539, 1540-1616`)**: `_finish_covered_early_start` (`1516-1530`) and `_run_matched_live_desktop` (`1590-1603`) check `self._live_turn_is_current(turn_id)` only at entry (`1509, 1550, 1579`), not before calling `self.voice_engine.speak(...)` (`1517, 1520, 1530, 1591, 1594, 1603`), so a `"stop talking"` arriving during `run_goal` or `wait_for_runner` would not mute that turn's completion speech.
6. **`tchiko/voice_engine.py` and `tchiko/assistant_window.py` inspection**:
   - `tchiko/voice_engine.py:884-1054, 2631-2708`: `VoiceStreamSession` and `speak()` are intentionally turn-agnostic (`_speak_epoch` + `cancel()`). `start_stream_session` just instantiates `VoiceStreamSession`.
   - `tchiko/assistant_window.py:1355-1446, 1808-1865`: `submit_live_prompt_off_gtk` takes per-turn `on_response_token`, `on_response_done`, `on_tchiko_response` closures from `main.py` and renders chat UI independently of TTS muting.

---

## 2. Logic Chain

1. **Trace of `T1 (turn_id=1)` -> `"stop talking"` -> `T2 (turn_id=2)` with `_voice_speech_mute_turn`**:
   - `T1` bumps `_live_voice_turn` to `1` (`main.py:953`).
   - `"stop talking"` (`ctrl == "mute_speech"`, `main.py:893-896`) calls `_cancel_active_voice_stream(mute_pending=True)` without bumping `_live_voice_turn`. Under `_get_brief_state_lock()`, `_voice_speech_mute_turn = max(_voice_speech_mute_turn, _live_voice_turn)` becomes `1`, and any turns already in `_voice_turns` get `speech_muted=True`.
   - Next transcript `T2` calls `_cancel_active_voice_stream(mute_pending=False)` (`main.py:948`, leaving `_voice_speech_mute_turn = 1`), then bumps `_live_voice_turn` to `2` (`main.py:953`).
   - When `T2` reaches `_register_voice_turn_brief_state(turn_id=2, ...)`, `2 <= 1` is `False` -> `T2` stays **unmuted** (`speech_muted=False, stream_cancelled=False`).
   - When delayed `T1` reaches `_register_voice_turn_brief_state(turn_id=1, ...)`, `1 <= 1` is `True` -> `T1` registers **muted** (`speech_muted=True, stream_cancelled=True`), skipping `start_stream_session()`, `speak_ack()`, `_on_tchiko_response_ready()`, `_on_agent_response_token()`, and `_on_agent_response_done()` speech while still completing cleanly in UI/chat.
2. **Critical interaction between `1D`/`1D-bis` and `3A`/`3A-bis` (`_on_live_mode_state("off")`)**:
   - In `challenger_m3_r6_1/handoff.md:81`, the draft suggestion for `3A` proposed resetting `self._voice_speech_mute_turn = 0` inside `_on_live_mode_state("off")`.
   - **Do NOT reset `_voice_speech_mute_turn = 0` in `_on_live_mode_state("off")`!** If `T1 (turn_id=1)` passed `_live_turn_is_current(1)` right before `"off"`, and Live Mode is turned `"off"` (bumping `_live_voice_turn` to `2`) and immediately back `"on"` before `T1` registers, resetting `_voice_speech_mute_turn = 0` would clear `T1`'s mute watermark (`1 <= 0` = `False`).
   - Keeping `_voice_speech_mute_turn = 1` across `"off"` causes no harm to new turns after restart because `"off"` already bumped `_live_voice_turn` to `2`, so the next turn `T2` after restarting Live Mode gets `turn_id = 3 > 1` (unmuted). Only `quit()` (`main.py:2132-2142`) should reset `_voice_speech_mute_turn = 0` (and `_live_voice_turn = 0`).
3. **Why `intent == "talk"`, NOCA, and matched-desktop/early-start also need the watermark**:
   - None of those paths register in `_voice_turns`. Without checking `int(turn_id) <= int(getattr(self, "_voice_speech_mute_turn", 0))` under `_get_brief_state_lock()`, a `"stop talking"` arriving during `classify_voice_turn()` (before `intent == "talk"` at `main.py:1021`), during `try_noca_live_command()` (`1123`), or during `run_goal()` (`1583`) / `wait_for_runner()` (`1486`) would still emit speech because `_live_turn_is_current(turn_id)` remains `True` and `talk_cancel_epoch` is read *after* `_cancel_active_voice_stream` bumped it.
4. **Why `main.py` alone suffices**:
   - Turn-ID lifecycle (`_live_voice_turn`, `_voice_turns`, `_voice_speech_mute_turn`) is wholly owned by `TchikoApplication` in `main.py`; `voice_engine.py` and `assistant_window.py` already expose the exact primitives (`cancel()`, `_speak_epoch`, per-turn closures) needed for `main.py` to enforce muting cleanly.

---

## 3. Caveats

- **Mock `assistant_win` fallback (`submit_inline_prompt`)**: When `assistant_win` is a mock lacking `submit_live_prompt_off_gtk` (e.g., `tests/e2e_live/conftest.py:999`), `main.py:1330` falls back to `submit_inline_prompt`, which emits `on_token(0, tok, True)` and `on_complete` without `_BOUND_VOICE_TURN`. While `T1` itself won't start a stream when muted at registration, if a later `T2` starts `_active_voice_stream`, `T1`'s `tid=0` tokens hit `main.py:1943-1944` (`else: stream = active_stream`). Real `TchikoAssistantWindow` always provides `submit_live_prompt_off_gtk`, so production uses bound `_turn_on_token` / `_turn_on_done` / `_turn_on_tchiko_resp`.
- **Unbound tool/desktop progress narration**: `_on_agent_tool_progress` (`main.py:714-720`) and `_on_desktop_step_narrate` (`main.py:734-742`) do not take `turn_id`; in default `silent_actions=True` mode both are silent, and on `"off"` `voice_engine.is_active` becomes `False`.
- **Read-only scope**: No repository files were modified; `antigravity.yaml` was untouched.

---

## 4. Conclusion & Concrete Fix Recommendation (Strictly in `main.py`)

Implement all changes solely in `main.py` (preserving `TchikoApplication.__new__` safety via `getattr` + `_get_brief_state_lock()`):

1. **Initialize & reset `_voice_speech_mute_turn`**:
   - In `TchikoApplication.__init__` (around `main.py:436`), add `self._voice_speech_mute_turn = 0`.
   - In `TchikoApplication.quit()` (`main.py:2132-2142`, inside `with self._get_brief_state_lock():`), reset `self._live_voice_turn = 0` and `self._voice_speech_mute_turn = 0`.
   - Add helper on `TchikoApplication`:
     ```python
     def _is_voice_turn_muted(self, turn_id: Optional[int]) -> bool:
         if turn_id is None:
             return False
         with self._get_brief_state_lock():
             return int(turn_id) <= int(getattr(self, "_voice_speech_mute_turn", 0))
     ```
2. **Update `_cancel_active_voice_stream` (`main.py:760-784`)**:
   - Inside `with self._get_brief_state_lock():`, when `mute_pending` is `True`, advance watermark:
     ```python
     if mute_pending:
         self._voice_speech_mute_turn = max(
             int(getattr(self, "_voice_speech_mute_turn", 0)),
             int(getattr(self, "_live_voice_turn", 0)),
         )
     ```
3. **Update `_on_live_mode_state` (`main.py:789-818`) for `3A`/`3A-bis` without breaking `1D` watermark**:
   - Inside `with self._get_brief_state_lock():` in the `"off" | "" | "stopped"` branch (after `_cancel_active_voice_stream(mute_pending=True)` already raised `_voice_speech_mute_turn`), bump `self._live_voice_turn = int(getattr(self, "_live_voice_turn", 0)) + 1`.
   - **Do NOT** reset `self._voice_speech_mute_turn = 0` here.
4. **Enforce watermark + atomic active/current guard in `_register_voice_turn_brief_state` (`main.py:1671-1717`) and `_dispatch_live_prompt_to_agent` (`main.py:1208-1212`)**:
   - In `_register_voice_turn_brief_state(..., require_active: bool = False) -> Optional[dict[str, Any]]`:
     Inside `with self._get_brief_state_lock():`:
     ```python
     if require_active and (
         not self._live_turn_is_current(turn_id)
         or getattr(getattr(self, "live_mode", None), "is_active", True) is False
     ):
         return None
     muted = int(turn_id) <= int(getattr(self, "_voice_speech_mute_turn", 0))
     entry["speech_muted"] = muted
     entry["stream_cancelled"] = muted
     ```
   - In `_dispatch_live_prompt_to_agent` (`main.py:1208`), pass `require_active=True` and if `turn_entry is None: return` before `set_agent_busy(True)` (`main.py:1219`). Also check `if getattr(getattr(self, "live_mode", None), "is_active", True) is False: return` at `main.py:1167` and `1201`.
5. **Enforce watermark + `live_mode.is_active` in `intent == "talk"` (`main.py:1021-1092`), NOCA (`main.py:1128-1140`), and matched-desktop/early-start (`main.py:1505-1616`)**:
   - In `intent == "talk"`:
     - Under `_get_brief_state_lock()` at `1022-1023`, abort (`return`) if `not self._live_turn_is_current(turn_id)` or `getattr(getattr(self, "live_mode", None), "is_active", True) is False` or `int(turn_id) <= int(getattr(self, "_voice_speech_mute_turn", 0))` (so neither `start_stream_session()` nor `speak()` runs).
     - In the post-`start_stream_session` lock (`1030-1037`), `was_cancelled` (`1060-1064`), and `post_finish_cancelled` (`1081-1085`), include `getattr(getattr(self, "live_mode", None), "is_active", True) is False` and `int(turn_id) <= int(getattr(self, "_voice_speech_mute_turn", 0))`.
   - In NOCA (`main.py:1128-1140`): abort if `getattr(getattr(self, "live_mode", None), "is_active", True) is False`, and gate `self.voice_engine.speak` (`1136-1140`) with `and not self._is_voice_turn_muted(turn_id)`.
   - In `_finish_covered_early_start` (`1516-1530`) and `_run_matched_live_desktop` (`1590-1603`): gate `self.voice_engine.speak(...)` with `not self._is_voice_turn_muted(turn_id) and getattr(getattr(self, "live_mode", None), "is_active", True) is not False`.

---

## 5. Verification Method

After applying the `main.py` fix, run from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. Edge & pre-registration race suite (must exit `0` with `ALL M3 R6 EDGE PROBES PASSED`):
   `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r6_edge.py`
2. Add unit/regression coverage for `T1 -> "stop talking" -> T2` (`T1` muted, `T2` unmuted), `intent == "talk"` pre-registration `"stop talking"`, and `off -> on -> T2` watermark persistence, then run:
   `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_live_mode_speed.py tests/test_gtk_responsiveness.py tests/test_antigravity_fast_execution.py tests/test_conversation.py tests/test_remote_live_fast_path.py tests/test_security_and_enhancements.py -v --tb=short`
3. Verify `antigravity.yaml` SHA-256 remains `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2` and `python -m py_compile main.py`.

**Invalidation conditions**: Invalidated if `T2` after `"stop talking"` on `T1` is muted (`2 <= 1` false positive), if `T1` in `intent == "talk"` or `direct_execute=False/True` speaks after `"stop talking"`, or if any `TchikoApplication.__new__` test raises `AttributeError`.
