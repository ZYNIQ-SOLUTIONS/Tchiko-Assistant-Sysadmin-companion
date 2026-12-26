# Handoff Report — `explorer_m3_r9_1` (Hard Handoff)

**Summary**: `Probe 6A` (`[MEDIUM]`) in `main.py:2168-2205` is confirmed: `_on_tchiko_response_ready` releases `_get_brief_state_lock()` at `2168` to cancel streams (`2170-2199`), then re-acquires the lock at `2200-2202` checking only `_quitting` and `live_mode.is_active is False` while omitting mute/cancelled checks, allowing `"stop talking"` during `stream.cancel()` to leak `ghost_win.show_speech_bubble(...)` and `self.voice_engine.speak(...)`. Across all 41 `_get_brief_state_lock()` blocks in `main.py`, `_get_brief_state_lock()` is strictly maintained as a leaf lock; `_speak_done` and `speak_ack` post-unlock re-checks are complete, while `_on_agent_response_done` (`2447-2453`) has the sibling `Probe 6B` (`[LOW]`) `force_speak=True` supersede gap and `main.py:2193, 2195` lack `try/except` around `cancel()`.

---

## 1. Observation

### 1.1 `Probe 6A` — `_on_tchiko_response_ready` (`main.py:2070-2206`)

1. **Prior reproduction** (`.agents/teamwork/challenger_m3_r8_1/handoff.md:91-97` & `/tmp/challenge_m3_r8_edge.py:580-627`):
   ```
   6A (stop talking during turn_stream.cancel in _on_tchiko_response_ready): spoken=[('Should be muted!', False)]
   FAIL: Probe 6A [BUG]: _on_tchiko_response_ready spoke AFTER 'stop talking' during turn_stream.cancel(): [('Should be muted!', False)]
   ```
2. **Exact source in `main.py:2086-2206`**:
   - First lock block (`main.py:2086-2168`):
     - `2087-2089`: Checks `_quitting` and `live_mode.is_active is False`.
     - `2090-2116` (`bound_mode = turn_entry is not None and not force_speak`): Checks `completed`, `stream_cancelled`, `speech_muted`, and `_voice_turn_is_muted_locked(self, turn_entry.get("turn_id"))` (`2092-2099`), checks `can_speak` (`2101-2106`) and `turn_entry["spoken"]` (`2107-2108`), sets `spoken = True`, pulls `turn_ack` / `turn_stream`, clears `turn_entry["stream"] = None` (`2109-2115`), and releases lock at `2168`.
     - `2117-2168` (`not bound_mode`): If `active_turn is not None` (`2140-2161`), checks `completed`, `stream_cancelled`, `speech_muted`, and `_voice_turn_is_muted_locked(self, active_turn.get("turn_id"))` (`2141-2148`); otherwise (`active_turn is None`, `2162-2167`) checks `_voice_turn_is_muted_locked(self, getattr(self, "_live_voice_turn", 0) or None)` (`2163-2165`).
   - Outside-lock stream cancellation (`main.py:2170-2199`):
     - `2176`: `turn_stream.cancel()` (wrapped in `try/except Exception: pass` at `2175-2178`), followed by lock re-acquire (`2179-2182`) to clear `_active_voice_stream`.
     - `2188-2193`: When `active_turn is None`, clears `_active_voice_stream` under lock (`2188-2191`) then calls `stream.cancel()` (`2193`, **not** wrapped in `try/except`).
     - `2194-2199`: When `turn_stream is not None`, calls `turn_stream.cancel()` (`2195`, **not** wrapped in `try/except`) then clears `_active_voice_stream` under lock (`2196-2199`).
     - In production, `VoiceStreamSession.cancel()` (`tchiko/voice_engine.py:1043-1050`) acquires `self._lock` and queues `None`.
   - Post-cancel re-check and output (`main.py:2200-2205`):
     ```python
     2200:         with self._get_brief_state_lock():
     2201:             if getattr(self, "_quitting", False) or getattr(getattr(self, "live_mode", None), "is_active", True) is False:
     2202:                 return
     2203:         if hasattr(self, "ghost_win"):
     2204:             self.ghost_win.show_speech_bubble(text, is_markup=False, auto_hide_sec=10)
     2205:         self.voice_engine.speak(text, blocking=False, interrupt=self.voice_engine.is_speaking, tone=tone)
     ```
     Line `2201` omits `speech_muted`, `stream_cancelled`, `_voice_turn_is_muted_locked(...)`, `voice_was_active` check, and (for `force_speak=True`) `expected_live_turn` check.

### 1.2 Other Post-Unlock Re-Checks in `main.py`

| Location | Lines | Work Done Outside Lock | Post-Unlock Re-Check State | Assessment |
|---|---|---|---|---|
| `_on_tchiko_response_ready` | `2168-2205` | `turn_ack.set()`, `turn_stream.cancel()` / `stream.cancel()` | Only checks `_quitting` and `live_mode.is_active is False` (`2201`). | **BUG (`Probe 6A`, `[MEDIUM]`)**: Missing `speech_muted`, `stream_cancelled`, `_voice_turn_is_muted_locked`, `voice_was_active`, and `expected_live_turn` (`Probe 6B`). Also `2193, 2195` lack `try/except`. |
| `_speak_done` (in `_on_agent_response_done`) | `2458-2468` | `self.voice_engine.generate_done_summary(prompt, full_reply)` (`2459`) | Re-acquires lock (`2462`) and calls `_can_speak_done_locked()` (`2427-2445`): checks `_quitting`, `live_mode.is_active is False`, `voice_was_active and not voice_engine.is_active`, `_voice_turn_is_muted_locked`, `_voice_stream_cancel_epoch`, `_live_voice_turn`, `matched_entry.get("speech_muted")`, `matched_entry.get("stream_cancelled")`. | **CLEAN** (verified by `test_speak_done_thread_aborts_...` and `Probe 7`). |
| `speak_ack` (in `_dispatch_live_prompt_to_agent`) | `1609-1639` | `generate_start_ack`, `ghost_win.show_speech_bubble` (`1622`), `ack_cancel.wait(timeout=0.18)` (`1625`) | Re-acquires lock (`1626`) and checks all 8 conditions (`1627-1636`): `_quitting`, `live_mode.is_active is False`, `not voice_engine.is_active`, `not _live_turn_is_current`, `_voice_turn_is_muted_locked`, `completed`, `speech_muted`, `stream_cancelled`. | **CLEAN** (verified by `Probe 3`). Minor non-speech note: `else:` branch (`1640-1649`) omits `turn_entry.get("completed")` before showing transcript-only bubble. |
| `_greet_live` | `729-738` | `self.voice_engine.is_active and not silent_actions_enabled(self.config.data)` (`737`) -> `self.voice_engine.speak(...)` (`738`) | Lock block (`730-736`) checks `_quitting`, `live_mode.is_active is False`, `_voice_turn_is_muted_locked(self, _live_voice_turn or None)`. No blocking op between `736` and `738`; `voice_engine.is_active` and `silent_actions_enabled` are checked outside lock at `737`. | **CLEAN** (leaf-lock safe; `737` could optionally be checked under `730` and guarded via `getattr(self, "voice_engine", None)` for uniformity). |
| `_on_agent_response_done` (`chosen_tagged` & stream finish) | `2383-2454` | `set_agent_busy(False)`, `turn_stream.cancel()` / `.finish()`, `stream.finish()`, then `_can_speak_done_locked()` (`2447-2449`) -> `_on_tchiko_response_ready(..., force_speak=True)` (`2452`) | Releases lock at `2449` after `_can_speak_done_locked()`, calls `_on_tchiko_response_ready(..., force_speak=True)` at `2452` without `expected_live_turn=speak_live_turn`. | **BUG (`Probe 6B`, `[LOW]`)**: `2B` supersede between `2449` and `2086`/`2200` leaks stale `T1` `chosen_tagged` speech. (`turn_stream.finish()`/`stream.finish()` at `2400`/`2416` are protected against `"stop talking"` / `2B` / `"off"` by `stop_speaking()` incrementing `self._speak_epoch += 1` at `tchiko/voice_engine.py:2493`.) |
| `_route_voice_transcript` (`intent == "talk"`, adjacent) | `1120-1217` | `start_stream_session` (`1129`), `stream_casual_reply` (`1173`), `stream.finish()` (`1196`) | `1135-1148`, `1174-1191`, and `1197-1209` re-check `_live_turn_is_current`, `_voice_stream_cancel_epoch`, `_talk_is_stopped`, `_voice_turn_is_muted_locked` (and `_quitting` at `1165, 1176, 1202`) before `speak()` (`1211`) and `show_speech_bubble()` (`1212`). | **CLEAN** on post-finish (`1197-1209`). Minor: `1121-1125` and `1137-1142` omit explicit `_quitting` (covered once `quit()` reaches `2489` / `live_mode.stop()`). |

### 1.3 Lock Ordering (Leaf-Lock Audit)

- Audited all 41 `with self._get_brief_state_lock():` blocks in `main.py` (`217, 730, 760, 808, 844, 882, 1120, 1135, 1161, 1174, 1197, 1372, 1378, 1382, 1398, 1419, 1440, 1475, 1498, 1536, 1609, 1626, 1640, 1658, 1667, 1978, 2015, 2086, 2179, 2188, 2196, 2200, 2223, 2288, 2391, 2411, 2447, 2462, 2473, 2487`).
- Every block exclusively touches in-memory state (`_voice_turns`, `_active_voice_stream`, `_voice_speech_mute_turn`, `_voice_zero_turn_muted`, `_voice_stream_cancel_epoch`, `_live_voice_turn`, `_quitting`, `_suppressed_tchiko_resp_refs`, `_retired_tchiko_resp_refs`, `threading.Event.set()`, lock-free `is_active` properties at `tchiko/live_mode.py:167-168` and `tchiko/voice_engine.py:1138-1139`).
- Zero calls to `stream.cancel()` / `finish()` / `feed()`, `voice_engine.speak()` / `speak_ack()` / `stop_speaking()` / `narrate_action()` / `start_stream_session()` / `set_agent_busy()`, `ghost_win.*`, `assistant_win.*`, `live_mode.stop()`, or `GLib.idle_add` (`tchiko/ghost_widget.py:798`) occur under `_get_brief_state_lock()`.

### 1.4 `ghost_win.show_speech_bubble(...)` Consistency (`main.py:2087-2205`)

- In `_on_tchiko_response_ready`, all early-return guards in `2087-2167` (`_quitting`, `live_mode.is_active is False`, `completed`, `stream_cancelled`, `speech_muted`, `_voice_turn_is_muted_locked`, `not can_speak`, already `spoken`) exit **before** lines `2203-2205`, skipping both `ghost_win.show_speech_bubble(text, ...)` (`2203-2204`) and `self.voice_engine.speak(text, ...)` (`2205`).
- Confirmed by `tests/test_live_direct_action.py:253-264` (`test_greeting_progress_ack_and_done_stay_silent_when_silent_actions_on`): when `_on_tchiko_response_ready` is suppressed, it does not emit a speech bubble or speak.
- Similarly, in `intent == "talk"` (`main.py:1208-1214`), `post_finish_cancelled` returns before both `speak()` and `show_speech_bubble()`.

---

## 2. Logic Chain

1. Because `_get_brief_state_lock()` is a leaf lock, `turn_stream.cancel()` / `stream.cancel()` (`main.py:2170-2199`) must remain outside `_get_brief_state_lock()`, creating a race window between `2168` and `2200` where `"stop talking"` (`_cancel_active_voice_stream(mute_pending=True)` at `843-874`), `_on_live_mode_state("off")` (`880-910`), or `2B` supersede can mutate turn/mute state.
2. Because `main.py:2200-2202` only re-checks `_quitting` and `live_mode.is_active is False`, `"stop talking"` during `stream.cancel()` leaves `2201` false even though `_voice_speech_mute_turn` / `_voice_zero_turn_muted` / `speech_muted` were set, causing `2203-2205` to execute `ghost_win.show_speech_bubble(...)` and `self.voice_engine.speak(...)` (`Probe 6A`).
3. **Critical semantic constraint on `completed` at `2201`**: In `bound_mode` (`2109`) and `active_turn` (`2155`), `_on_tchiko_response_ready` marks `spoken = True` *before* releasing the lock at `2168`. If `_on_agent_response_done` finishes that turn concurrently *without* muting/cancelling while `stream.cancel()` is running, `_on_agent_response_done` sets `completed = True` (`2295`/`2302`), observes `already_spoken = True` (`2310`), and returns at `2420` without speaking. Therefore, `2201` must **not** reject solely on `turn_entry.get("completed")` / `active_turn.get("completed")`; rejecting on `stream_cancelled`, `speech_muted`, `_voice_turn_is_muted_locked`, `_quitting`, `live_mode.is_active is False`, `voice_was_active and not voice_engine.is_active`, and (for `force_speak=True`) `expected_live_turn` catches all mute/cancel/off/quit/supersede races without dropping benign completion overlaps.
4. **Critical semantic constraint on `active_turn is None` mute check at `2201`**: If `active_turn is None` (`force_speak=True` or empty `_voice_turns`) and `"stop talking"` mutes `T1` (`turn_id=1`) during `stream.cancel()`, followed immediately by `T2` bumping `_live_voice_turn` to `2` before `2200`, checking only `_voice_turn_is_muted_locked(self, getattr(self, "_live_voice_turn", 0) or None)` at `2201` would test `2 <= 1` (`False`) and leak `T1`! Snapshotting `entry_live_turn` under the first lock block (`2086`) and checking `_voice_turn_is_muted_locked(self, entry_live_turn)` (or turn advancement when `active_turn is None`) prevents this double-race.
5. **Consistency with `tests/test_live_direct_action.py:1101-1208`**: `test_real_engine_interleaved_brief_and_silent_both_orders` requires a `bound_mode` brief `T1` to still speak even after silent `T2` has already incremented `_live_voice_turn`. Thus `bound_mode` at `2201` must check `stream_cancelled` / `speech_muted` / `_voice_turn_is_muted_locked`, **not** `_live_turn_is_current(turn_entry["turn_id"])`; meanwhile `expected_live_turn=speak_live_turn` from `_on_agent_response_done` (`2452`) snapshots `_live_voice_turn` *after* `T2..T4` already started (`2326`), so it closes `Probe 6B` without breaking interleaved brief+silent ordering.
6. Because `ghost_win.show_speech_bubble` (`2203-2204`) is gated identically to `self.voice_engine.speak` (`2205`) across `2087-2167` and `1208-1214`, keeping `2203-2204` after the `2200-2202` `return` keeps bubble UI and TTS 100% consistent when muted/cancelled/inactive/superseded.

---

## 3. Caveats

- Read-only investigation: no repository source files, tests, or `antigravity.yaml` were modified.
- Only `main.py`, `tchiko/voice_engine.py`, `tchiko/live_mode.py`, `tchiko/ghost_widget.py`, `tchiko/assistant_window.py`, and `tests/test_live_direct_action.py` were inspected in detail for this scope (`tchiko/remote/service.py` was out of scope for this dispatch).
- **Proposed Fix (`main.py:2070-2206` & `main.py:2452`) — Code Snippet**:
  1. Extend `_on_tchiko_response_ready` signature (`main.py:2070-2076`) with `expected_live_turn: Optional[int] = None` (default `None` for backwards compatibility with all existing callers) and snapshot inside `main.py:2086`:
     - `voice_was_active = bool(getattr(getattr(self, "voice_engine", None), "is_active", False))`
     - `entry_live_turn: Optional[int] = int(getattr(self, "_live_voice_turn", 0) or 0) or None`
     - At `2087`, also reject if `expected_live_turn is not None and int(getattr(self, "_live_voice_turn", 0) or 0) != int(expected_live_turn)` (retiring `resp` via `self._retire_resp_locked(resp)`).
     - At `2163`, if `expected_live_turn is not None`, check `_voice_turn_is_muted_locked(self, expected_live_turn)` (as well as `entry_live_turn`).
  2. Wrap `stream.cancel()` (`2193`) and `turn_stream.cancel()` (`2195`) in `try ... except Exception: pass` (matching `2175-2178`).
  3. Replace `main.py:2200-2202` with:
     ```python
     with self._get_brief_state_lock():
         if (
             getattr(self, "_quitting", False)
             or getattr(getattr(self, "live_mode", None), "is_active", True) is False
             or (voice_was_active and not getattr(getattr(self, "voice_engine", None), "is_active", True))
             or (
                 expected_live_turn is not None
                 and int(getattr(self, "_live_voice_turn", 0) or 0) != int(expected_live_turn)
             )
         ):
             return
         if bound_mode:
             assert turn_entry is not None
             if (
                 turn_entry.get("stream_cancelled")
                 or turn_entry.get("speech_muted")
                 or _voice_turn_is_muted_locked(self, turn_entry.get("turn_id"))
             ):
                 return
         elif active_turn is not None:
             if (
                 active_turn.get("stream_cancelled")
                 or active_turn.get("speech_muted")
                 or _voice_turn_is_muted_locked(self, active_turn.get("turn_id"))
             ):
                 return
         else:
             cur_live_turn = int(getattr(self, "_live_voice_turn", 0) or 0) or None
             if (
                 _voice_turn_is_muted_locked(self, entry_live_turn)
                 or _voice_turn_is_muted_locked(self, cur_live_turn)
                 or cur_live_turn != entry_live_turn
             ):
                 return
     ```
     *(Both `ghost_win.show_speech_bubble` at `2203-2204` and `self.voice_engine.speak` at `2205` stay outside `_get_brief_state_lock()`, preserving leaf-lock safety and UI/speech consistency.)*
  4. In `_on_agent_response_done` (`main.py:2452`), pass `expected_live_turn=speak_live_turn`:
     ```python
     self._on_tchiko_response_ready(chosen_tagged, force_speak=True, expected_live_turn=speak_live_turn)
     ```
  5. Optional hardening (non-blocking):
     - Check `getattr(self, "_quitting", False)` in `main.py:1121` and `1137` (`intent == "talk"` pre-stream blocks).
     - Move `voice_engine.is_active` and `silent_actions_enabled` checks inside `_get_brief_state_lock()` in `_greet_live` (`main.py:730-738`) with safe `getattr(self, "voice_engine", None)`.

---

## 4. Conclusion

`Probe 6A` (`[MEDIUM]`, `main.py:2168-2205`) is a genuine missing post-unlock mute/cancel re-check in `_on_tchiko_response_ready`: releasing `_get_brief_state_lock()` for `stream.cancel()` and only checking `_quitting` and `live_mode.is_active is False` at `2200-2202` leaks both `ghost_win.show_speech_bubble(...)` and `self.voice_engine.speak(...)` if `"stop talking"` fires during `stream.cancel()`. Among all other post-unlock re-checks in `main.py`, `_speak_done` (`2458-2468`) and `speak_ack` (`1609-1639`) are already complete, `_greet_live` (`729-738`) has no blocking work between unlock and `speak()`, and `_on_agent_response_done` (`2447-2453`) has the sibling `Probe 6B` (`[LOW]`) `expected_live_turn` gap. All 41 `_get_brief_state_lock()` blocks preserve leaf-lock ordering, and skipping `ghost_win.show_speech_bubble(...)` on `2201-2202` rejection is consistent with lines `2087-2167` and `1208-1214`.

---

## 5. Verification Method

After applying the proposed fix (plus `Probe 6C` in `tchiko/assistant_window.py`):
1. Run `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r8_edge.py` (expect `Probe 6A`, `Probe 6B`, `Probe 6C`, and Probes `1-5` to pass with Exit `0`).
2. Run `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r7_edge.py` and `/tmp/challenge_m3_r6_edge.py` (expect Exit `0`).
3. Run `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_live_mode_speed.py -v --tb=short` (expect `0` failures, specifically verifying `test_real_engine_interleaved_brief_and_silent_both_orders` and `test_greeting_progress_ack_and_done_stay_silent_when_silent_actions_on`).
4. Verify `sha256sum antigravity.yaml` equals `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.
5. **Invalidation condition**: Any test or trace showing `bound_mode` (`turn_entry is not None`) fails to speak in `test_real_engine_interleaved_brief_and_silent_both_orders` or acquires `_play_lock` / `VoiceStreamSession._lock` / `GLib.idle_add` while holding `_get_brief_state_lock()` invalidates the fix.
