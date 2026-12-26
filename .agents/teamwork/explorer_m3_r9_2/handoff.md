# Handoff Report — `explorer_m3_r9_2` (Hard Handoff)

**Summary:** Confirmed `Probe 6B` at `main.py:2447-2453` and `main.py:2070-2205`, plus a sibling `cancel_epoch`-only TOCTOU window (`"stop talking"` at `main.py:992` and pre-bump `_cancel_active_voice_stream()` at `main.py:1046-1051`). Adding keyword-only `expected_live_turn: Optional[int] = None` and `expected_cancel_epoch: Optional[int] = None` to `_on_tchiko_response_ready` (passed as `expected_live_turn=speak_live_turn, expected_cancel_epoch=speak_cancel_epoch` from `main.py:2452` and enforced at both `main.py:2087` and `main.py:2201`) closes both races with 100% compatibility across every caller in `main.py`, `tests/`, and `/tmp/`.

---

## 1. Observation

### 1.1 Exact Defect Location for `Probe 6B` (`main.py:2324-2470`, `main.py:2070-2205`)

1. **`_on_agent_response_done` (`main.py:2324-2327, 2427-2470`)**:
   - Snapshots turn currency and cancel epoch under `_get_brief_state_lock()` at `main.py:2324-2327`:
     ```python
     speak_turn_id: Optional[int] = matched_entry.get("turn_id") if matched_entry is not None else None
     speak_cancel_epoch = int(getattr(self, "_voice_stream_cancel_epoch", 0) or 0)
     speak_live_turn = int(getattr(self, "_live_voice_turn", 0) or 0)
     voice_was_active = bool(getattr(getattr(self, "voice_engine", None), "is_active", False))
     ```
   - Defines `_can_speak_done_locked()` (`main.py:2427-2445`) checking `_quitting`, `live_mode.is_active is False`, `voice_was_active and not voice_engine.is_active`, `_voice_turn_is_muted_locked(self, mute_check_tid)`, `_voice_stream_cancel_epoch == speak_cancel_epoch`, `_live_voice_turn == speak_live_turn`, and `matched_entry` `speech_muted`/`stream_cancelled`.
   - At `main.py:2447-2453`, it checks `_can_speak_done_locked()`, **releases** `_get_brief_state_lock()`, and calls `_on_tchiko_response_ready` without `speak_live_turn` or `speak_cancel_epoch`:
     ```python
     with self._get_brief_state_lock():
         if not _can_speak_done_locked():
             return

     if chosen_tagged is not None and getattr(chosen_tagged, "text", "").strip():
         self._on_tchiko_response_ready(chosen_tagged, force_speak=True)
         return
     ```
   - In contrast, the fallback `_speak_done` thread (`main.py:2458-2470`) re-acquires `_get_brief_state_lock()` and re-checks `_can_speak_done_locked()` at `main.py:2462-2464` before `ve.speak(...)`.

2. **`_on_tchiko_response_ready` (`main.py:2070-2205`)**:
   - Signature at `main.py:2070-2076`:
     ```python
     def _on_tchiko_response_ready(
         self,
         resp: object,
         *,
         force_speak: bool = False,
         turn_entry: Optional[dict[str, Any]] = None,
     ) -> None:
     ```
   - Lock block 1 (`main.py:2086-2168`): checks `_quitting` and `live_mode.is_active is False` (`2087`), then under `else:` with `force_speak=True` sets `brief_active = True; active_turn = None` (`2119-2121`) and only checks `_voice_turn_is_muted_locked(self, getattr(self, "_live_voice_turn", 0) or None)` (`2163`). It has no `expected_live_turn` or `expected_cancel_epoch` check.
   - Lock release (`main.py:2168`) -> `if not force_speak:` (`2170-2199`) -> Lock block 2 (`main.py:2200-2202`):
     ```python
     with self._get_brief_state_lock():
         if getattr(self, "_quitting", False) or getattr(getattr(self, "live_mode", None), "is_active", True) is False:
             return
     if hasattr(self, "ghost_win"):
         self.ghost_win.show_speech_bubble(text, is_markup=False, auto_hide_sec=10)
     self.voice_engine.speak(text, blocking=False, interrupt=self.voice_engine.is_speaking, tone=tone)
     ```
   - Lock block 2 (`2200-2202`) also lacks `expected_live_turn`, `expected_cancel_epoch`, and mute checks (`Probe 6A`).

3. **All `_voice_stream_cancel_epoch` vs `_live_voice_turn` increment sites in `main.py`**:
   - `_cancel_active_voice_stream` (`main.py:843-853`): increments `_voice_stream_cancel_epoch` (`845`) **without** incrementing `_live_voice_turn`. Called by:
     - `_on_live_mode_state("off" | "" | "stopped")` (`main.py:880`; also increments both `_live_voice_turn` and `_voice_stream_cancel_epoch` at `883-884`).
     - `_route_voice_transcript` on `"stop talking"` (`ctrl == "mute_speech"`, `main.py:991-994`): increments `_voice_stream_cancel_epoch` and sets `_voice_speech_mute_turn` / `_voice_zero_turn_muted`, **without** incrementing `_live_voice_turn`.
     - `_route_voice_transcript` before `stop_speaking()` (`main.py:1046-1051`): calls `self._cancel_active_voice_stream()` at `1046` (increments `_voice_stream_cancel_epoch`), calls `self.voice_engine.stop_speaking()` at `1047` outside lock, and only increments `_live_voice_turn` later at `1051`.
   - `_bump_live_voice_turn` (`main.py:1656-1661`): increments `_live_voice_turn` **without** incrementing `_voice_stream_cancel_epoch`. Called by `stop_desktop` (`996`), `observe_correction` (`1010`), and `_route_voice_transcript` (`1051`).
   - `quit()` (`main.py:2489-2490`): increments both `_live_voice_turn` and `_voice_stream_cancel_epoch`.

### 1.2 Other Paths in `_on_agent_response_done` & `_on_tchiko_response_ready`

| Path | Location | Turn-Currency / Cancel-Epoch Status |
|---|---|---|
| `chosen_tagged` (`force_speak=True`) | `main.py:2451-2453` | **Vulnerable (`Probe 6B` + `cancel_epoch` window):** covers ALL `live_direct=False` brief turns, `live_direct=True` when `silent_actions=False` & `speak_completions=True`, and `matched_entry is None` (`submit_inline_prompt` fallback / direct calls) that carry a tagged response. |
| `_speak_done` thread | `main.py:2458-2470` | **Protected:** re-checks `_can_speak_done_locked()` under `_get_brief_state_lock()` at `2462-2464` after `generate_done_summary()`, enforcing both `speak_live_turn` and `speak_cancel_epoch`. |
| `turn_stream.finish()` / `stream.finish()` | `main.py:2390-2417` | **Protected:** `_on_agent_response_token` checks `speech_muted`, `stream_cancelled`, and `_voice_turn_is_muted_locked` under lock (`2228-2264`), and `_cancel_active_voice_stream()` / `_on_live_mode_state("off")` / `quit()` cancel active streams (`stream.cancel()`). |
| `_turn_on_tchiko_resp` (`bound_mode=True`) | `main.py:1491-1492` | Intentionally does **not** pass `expected_live_turn` so overlapping prior brief turns (`test_real_engine_interleaved_brief_and_silent_both_orders`, `tests/test_live_direct_action.py:1101-1201`) still speak unless muted/cancelled. Still needs `Probe 6A` mute re-check at `2200-2202`. |
| Legacy `engine.set_tchiko_response_callback` | `main.py:487` | 1-arg callback `(resp)` -> uses defaults `expected_live_turn=None, expected_cancel_epoch=None`. |

### 1.3 Complete Caller Inventory of `_on_tchiko_response_ready`

| File & Line(s) | Call Pattern | Compatibility with `expected_live_turn=None, expected_cancel_epoch=None` |
|---|---|---|
| `main.py:487` (`agent_engine.py:333`) | `engine.set_tchiko_response_callback(self._on_tchiko_response_ready)` -> `cb(resp)` | 100% compatible (defaults `None`). |
| `main.py:1492` | `self._on_tchiko_response_ready(resp, turn_entry=turn_entry)` | 100% compatible (defaults `None`). |
| `main.py:2452` | `self._on_tchiko_response_ready(chosen_tagged, force_speak=True)` | Update to pass `expected_live_turn=speak_live_turn, expected_cancel_epoch=speak_cancel_epoch`. |
| `tests/test_live_direct_action.py:258, 562, 583, 606, 749, 759, 777, 850, 882, 1294` | `app._on_tchiko_response_ready(resp)` | 100% compatible (defaults `None`). |
| `tests/test_live_direct_action.py:1097` | `engine.set_tchiko_response_callback(app._on_tchiko_response_ready)` | 100% compatible (defaults `None`). |
| `tests/test_live_direct_action.py:2390, 2396, 2405` | `app._on_tchiko_response_ready(resp, force_speak=True)` | 100% compatible (defaults `None`; mute/off/quit checks still suppress). |
| `tests/test_gtk_responsiveness.py` | No callers | Unaffected. |
| `tests/test_noca_live.py` | No callers | Unaffected. |
| `tests/test_live_mode_speed.py` | No callers | Unaffected. |
| `tests/e2e_live/conftest.py:952-976` | No direct callers; calls `app._on_agent_response_done(...)` on `TchikoApplication.__new__` stub where `_live_voice_turn = 0` and `_voice_stream_cancel_epoch` is unset | 100% compatible: `getattr(self, "_voice_stream_cancel_epoch", 0) or 0` evaluates to `0` at both `2325` and `2087`/`2201`. |
| `/tmp/challenge_m3_r8_edge.py:192, 569, 570, 612, 643-650` | `set_tchiko_response_callback`, `(resp, force_speak=True/False)`, `(resp, turn_entry=e1)`, and `_intercept_ready(resp_obj, **kw)` forwarding `**kw` to `orig_ready(resp_obj, **kw)` | 100% compatible; `_intercept_ready` forwards `expected_live_turn` / `expected_cancel_epoch` and Probe 6B is fixed. |
| `/tmp/challenge_m3_r5_pool_and_guardrails.py:277` | Binds `TchikoApplication._on_tchiko_response_ready` onto stub | 100% compatible. |
| `/tmp/challenge_m3_{r2,r3,r4,r5,r6,r7,e2e}*.py` & `/tmp/review_m3_{r4,r5}*.py` | 1-arg `(resp)` or `engine.set_tchiko_response_callback(app._on_tchiko_response_ready)` | 100% compatible. |

---

## 2. Logic Chain

1. In `_on_agent_response_done`, `speak_live_turn` and `speak_cancel_epoch` (`main.py:2325-2326`) capture the exact `_live_voice_turn` and `_voice_stream_cancel_epoch` valid for this completion, and `_can_speak_done_locked()` (`main.py:2427-2445`) verifies both before deciding to speak. Note that `speak_live_turn` (not `speak_turn_id`) must be used for turn-currency checking because overlapping earlier brief turns (`tests/test_live_direct_action.py:569, 1101`) are allowed to speak if no *new* supersede happened after entering `_on_agent_response_done`.
2. Releasing `_get_brief_state_lock()` at `main.py:2449` before calling `self._on_tchiko_response_ready(chosen_tagged, force_speak=True)` (`main.py:2452`) opens a TOCTOU window (`Probe 6B`) where:
   - A new turn `T2` calls `_cancel_active_voice_stream()` (`1046`, bumping `_voice_stream_cancel_epoch`) and `_bump_live_voice_turn()` (`1051`, bumping `_live_voice_turn`), OR
   - `stop_desktop` (`996`) / `observe_correction` (`1010`) calls `_bump_live_voice_turn()`, OR
   - `"stop talking"` (`992`) calls `_cancel_active_voice_stream(mute_pending=True)` (bumping `_voice_stream_cancel_epoch` without bumping `_live_voice_turn`), possibly followed by `T2` bumping `_live_voice_turn` (which would defeat a bare `_voice_turn_is_muted_locked(self, _live_voice_turn)` check if `expected_live_turn` were absent!).
3. Even if `expected_live_turn` and `expected_cancel_epoch` are checked at `main.py:2087`, `_on_tchiko_response_ready` releases `_get_brief_state_lock()` at `main.py:2168` and re-acquires it at `main.py:2200` before speaking at `2203-2205`. Checking both `expected_live_turn` and `expected_cancel_epoch` at **both** `main.py:2087` and `main.py:2201` (together with `Probe 6A`'s mute checks at `2201`, avoiding `turn_entry.get("completed")` / `active_turn.get("completed")` so an engine completion during `turn_stream.cancel()` does not suppress a `bound_mode` brief whose `spoken=True` already told `_on_agent_response_done` to skip speaking) eliminates all windows before `ghost_win.show_speech_bubble` / `voice_engine.speak`.
4. By inspection of all callers across `main.py`, `tests/`, and `/tmp/`, adding keyword-only `expected_live_turn: Optional[int] = None` and `expected_cancel_epoch: Optional[int] = None` preserves 100% backward compatibility.

---

## 3. Caveats

- Read-only investigation: no repository source files, tests, or `antigravity.yaml` were modified, and no tests were executed by this explorer.
- `Probe 6A` (`main.py:2200-2205`) and `Probe 6B` share lock block 2 (`main.py:2200-2202`); both fixes compose directly at `main.py:2200-2202` (see snippet below).
- Note on `voice_engine.is_active`: `_on_tchiko_response_ready` (`2102`, `2130`) intentionally uses `(brief_active or self.voice_engine.is_active)` because `tests/e2e_live/conftest.py:944` constructs a `TchikoVoiceEngine` without `start_live()` (`is_active == False`). Do not add an unconditional `not self.voice_engine.is_active` guard in `_on_tchiko_response_ready`; `expected_cancel_epoch` + `expected_live_turn` + `live_mode.is_active is False` + `_quitting` already cover `"off"` and `quit()`.

### Proposed Minimal Code Change (`main.py`)

**1. `main.py:2070-2090` (`_on_tchiko_response_ready` signature & lock block 1):**
```python
    def _on_tchiko_response_ready(
        self,
        resp: object,
        *,
        force_speak: bool = False,
        turn_entry: Optional[dict[str, Any]] = None,
        expected_live_turn: Optional[int] = None,
        expected_cancel_epoch: Optional[int] = None,
    ) -> None:
        ...
        with self._get_brief_state_lock():
            if (
                getattr(self, "_quitting", False)
                or getattr(getattr(self, "live_mode", None), "is_active", True) is False
                or (
                    expected_live_turn is not None
                    and int(getattr(self, "_live_voice_turn", 0) or 0) != int(expected_live_turn)
                )
                or (
                    expected_cancel_epoch is not None
                    and int(getattr(self, "_voice_stream_cancel_epoch", 0) or 0) != int(expected_cancel_epoch)
                )
            ):
                self._retire_resp_locked(resp)
                return
```

**2. `main.py:2200-2202` (`_on_tchiko_response_ready` lock block 2, composing Probe 6A + Probe 6B):**
```python
        with self._get_brief_state_lock():
            if (
                getattr(self, "_quitting", False)
                or getattr(getattr(self, "live_mode", None), "is_active", True) is False
                or (
                    expected_live_turn is not None
                    and int(getattr(self, "_live_voice_turn", 0) or 0) != int(expected_live_turn)
                )
                or (
                    expected_cancel_epoch is not None
                    and int(getattr(self, "_voice_stream_cancel_epoch", 0) or 0) != int(expected_cancel_epoch)
                )
                or (
                    bound_mode
                    and (
                        turn_entry.get("stream_cancelled")
                        or turn_entry.get("speech_muted")
                        or _voice_turn_is_muted_locked(self, turn_entry.get("turn_id"))
                    )
                )
                or (
                    not bound_mode
                    and active_turn is not None
                    and (
                        active_turn.get("stream_cancelled")
                        or active_turn.get("speech_muted")
                        or _voice_turn_is_muted_locked(self, active_turn.get("turn_id"))
                    )
                )
                or (
                    not bound_mode
                    and active_turn is None
                    and _voice_turn_is_muted_locked(self, getattr(self, "_live_voice_turn", 0) or None)
                )
            ):
                return
```

**3. `main.py:2451-2453` (`_on_agent_response_done` `chosen_tagged` call):**
```python
        if chosen_tagged is not None and getattr(chosen_tagged, "text", "").strip():
            self._on_tchiko_response_ready(
                chosen_tagged,
                force_speak=True,
                expected_live_turn=speak_live_turn,
                expected_cancel_epoch=speak_cancel_epoch,
            )
            return
```

---

## 4. Conclusion

`Probe 6B` (`main.py:2447-2453` -> `main.py:2070-2205`) is a genuine turn-currency and cancel-epoch TOCTOU gap affecting the `chosen_tagged` (`force_speak=True`) completion path (no other `force_speak=True` / `chosen_tagged` / `_speak_done` path in `_on_agent_response_done` has this gap). Passing `expected_live_turn=speak_live_turn` and `expected_cancel_epoch=speak_cancel_epoch` from `main.py:2452` and enforcing both at `main.py:2087` and `main.py:2201` (with `None` defaults) closes `Probe 6B` and `"stop talking"` / pre-bump `_cancel_active_voice_stream` races while remaining 100% compatible with all callers in `main.py`, `tests/`, and `/tmp/`.

---

## 5. Verification Method

After applying the proposed fix (together with `Probe 6A` and `Probe 6C` fixes), verify from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r8_edge.py` (expect Exit `0`, including `Probe 6B` `spoken=[]`).
2. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r7_edge.py` and `/tmp/challenge_m3_r6_edge.py` (expect Exit `0`).
3. `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_live_mode_speed.py -v --tb=short` (expect all tests passing, specifically `test_real_engine_interleaved_brief_and_silent_both_orders` and `test_speak_done_thread_aborts_on_stop_talking_live_off_supersede_and_quit`).
4. `.venv/bin/python -m py_compile main.py` and `sha256sum antigravity.yaml` (must equal `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).
