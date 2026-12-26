# Handoff Report — `explorer_m3_r6_1` (Hard Handoff)

**Core Finding**: Scenarios `2A` and `2B` in `/tmp/challenge_m3_r5_concurrency.py` fail because `_cancel_active_voice_stream()` (`main.py:759-773`) and stream replacement in `_dispatch_live_prompt_to_agent()` (`main.py:1158-1180`) clear `item["stream"] = None` without recording cancellation/mute state on `turn_entry`, causing `_on_agent_response_done()` (`main.py:1850-1970`) to fall through to `generate_done_summary()` + `voice_engine.speak(interrupt=...)`. A minimal, race-free fix uses two per-turn flags (`"stream_cancelled"` and `"speech_muted"`) plus `_voice_stream_cancel_epoch` under `_get_brief_state_lock()`, preserving all overlapping non-stream brief tests (`Scenario 1/3/5/7`, `probe_r4_1..3`, `test_live_direct_action.py`, `test_t4_09`).

---

## 1. Observation

### 1.1 Exact Code Paths in `main.py`
1. **`_cancel_active_voice_stream()` (`main.py:759-773`)**:
   - Acquires `self._get_brief_state_lock()`, pops `self._active_voice_stream`, clears `self._active_voice_stream_turn_id = None`, and for any `item` in `self._get_voice_turns_locked()` with `item.get("stream") is stream`, sets `item["stream"] = None`, then calls `stream.cancel()`.
   - Does NOT record on `item` that its stream was cancelled, and does NOT mark non-streaming in-flight turns when called for `"stop talking"`.
2. **`_route_voice_transcript()` (`main.py:837-1012`)**:
   - `main.py:847`: Calls `self.assistant_win.record_live_log("STT", transcript)` on arrival.
   - `main.py:850-854` (`ctrl == "mute_speech"`, `"stop talking"`): Calls `self._cancel_active_voice_stream()`, `self.voice_engine.stop_speaking()`, and returns without bumping `_live_voice_turn`.
   - `main.py:905-911`: For every non-control transcript that passes guardrails (`CorrectionWindow` / `VerbalConfirmGate` / `KillSwitch`), calls `self._cancel_active_voice_stream()`, `self.voice_engine.stop_speaking()`, and `turn_id = self._bump_live_voice_turn()`.
   - `main.py:980-1007` (casual `intent == "talk"`): Starts `stream`, streams reply via `stream_casual_reply`, calls `spoke_live = stream.finish()`, and if `speak_talk and not spoke_live` calls `self.voice_engine.speak(reply, blocking=False)` without checking whether `stream` was cancelled or superseded mid-reply.
3. **`_dispatch_live_prompt_to_agent()` (`main.py:1144-1297`)**:
   - `main.py:1149-1152`: Creates `turn_stream = self.voice_engine.start_stream_session(on_first_spoken=ack_cancel.set)` ONLY when `speak_done and stream_tts and not prefer_tag`.
   - `main.py:1156-1175`: Re-acquires `_get_brief_state_lock()`. If `turn_entry.get("completed")` or `active_tid > turn_id`, discards `turn_stream` into `stale_stream` and cancels it — leaving `turn_entry["stream"] = None` with no cancellation flag. (Note: `start_stream_session()` at line `1150` runs outside the lock, so a `"stop talking"` or new silent turn calling `_cancel_active_voice_stream()` during that window is not detected by `active_tid > turn_id` alone.)
   - `main.py:1164-1168`: When installing `turn_stream` over an existing `prev_stream`, sets `item["stream"] = None` on the owning turn and calls `prev_stream.cancel()` — again without recording `stream_cancelled` on `item`.
4. **`_register_voice_turn_brief_state()` (`main.py:1563-1606`)**:
   - Initializes `entry` with `"spoken": False, "completed": False, "stream": None, ...`.
   - On cap eviction (`>_MAX_PENDING_VOICE_TURNS`, lines `1600-1603`), clears `evicted["stream"] = None` if `ev_stream is not _active_voice_stream`.
5. **`_on_tchiko_response_ready()` (`main.py:1661-1773`)**:
   - Checks `turn_entry.get("completed")` (line `1680`) and `turn_entry["spoken"]` (line `1689`) in `bound_mode`, and `active_turn = turns[-1]` in legacy mode (lines `1704-1735`), then calls `ghost_win.show_speech_bubble(text, ...)` (`1771`) and `voice_engine.speak(text, ...)` (`1772`).
6. **`_on_agent_response_token()` (`main.py:1774-1814`)**:
   - Drops tokens when `turn_entry.get("stream")` is `None` or not `self._active_voice_stream`.
7. **`_on_agent_response_done()` (`main.py:1816-1970`)**:
   - `main.py:1850-1855`: Sets `already_spoken = bool(matched_entry["spoken"])` and pops `turn_stream = matched_entry.get("stream")`.
   - `main.py:1926-1932`: Calls `turn_stream.finish()` only if `turn_stream is not None`.
   - `main.py:1950-1970`: Since `already_spoken` is `False` and `turn_stream` is `None` (cleared on cancel/supersede), falls through to `_on_tchiko_response_ready(chosen_tagged, force_speak=True)` (`1959`) or `generate_done_summary` + `self.voice_engine.speak(summary, blocking=False, interrupt=self.voice_engine.is_speaking)` (`1966-1968`).

### 1.2 Scenarios `2A`, `2B` & Existing Test Expectations
1. **`/tmp/challenge_m3_r5_concurrency.py` (`326-429`)**:
   - `Scenario 2A` (`stream_tts=True, prefer_tag=False`): `T1` streams `"Disk usage is 42 percent. "` (`s1.spoken_any=True`), user says `"stop talking"`, `s1.cancelled=True`, `T1` emits `"Late token after barge-in."` and completes -> `spoken` receives `[('Summary(give me a brief on disk ): Disk usage is 42 percent. Late token aft', False)]` (expected `[]`).
   - `Scenario 2B` (`stream_tts=True, prefer_tag=False`): `T1` streams via `s1`, `T2` (`"give me a brief on cpu usage"`) supersedes `T1` (`s1.cancelled=True`, `s2` actively speaking `"CPU is "`, `is_speaking=True`), `T1` emits `"[LATE_T1]"` and completes -> `spoken` receives `[('Summary(give me a brief on disk ): Disk is 42 percent. [LATE_T1]', True)]` (interrupting active `T2`!).
2. **Existing tests & probes checked**:
   - `tests/e2e_live/test_tier1_features.py:1222-1236`: Only tests `h.app._active_voice_stream.cancel()` and `_active_voice_stream is None` on `"stop talking"` (empty `_voice_turns`).
   - `tests/e2e_live/test_tier2_boundaries.py:989-993`: Tests `detect_instant_voice_control` only.
   - `tests/e2e_live/test_tier4_scenarios.py:283-285, 304-349` (`test_t4_08`, `test_t4_09`): `t4_08` tests RC `live_tts_stop` on `"stop talking"`; `t4_09` tests sequential live commands + non-live chat coexistence.
   - `tests/test_live_mode_speed.py:720-937`: Constructs bare `TchikoApplication.__new__(TchikoApplication)` with only `_live_voice_turn`, `_last_voice_utterance_gen`, `_active_voice_stream` (no `_voice_turns`, `_brief_state_lock`, `config`, or `ghost_win`) and invokes `_on_voice_transcript("stop talking", ...)`.
   - `tests/test_live_direct_action.py:180-251, 569-622, 730-903, 1211-1309` and `/tmp/challenge_m3_r4_probes.py:113-861` and `/tmp/challenge_m3_r5_concurrency.py:168-294, 432-506, 614-691`:
     - `test_live_direct_action.py:1211-1270` & `probe_r4_2` (`2A`/`2B`/`2C`): Test `stream_tts=True, prefer_tag=False` via direct `_dispatch_live_prompt_to_agent` calls (`2A` silent turn must NOT cancel `s1`; `2B` superseded `T1` must not feed/finish/cancel `s2`; `2C` concurrent brief dispatch must cancel the losing stream).
     - `Scenario 1`, `Scenario 3`, `Scenario 5`, `Scenario 7`, `1E-i..iii`, `3A..3C`, `test_suppressed_brief_tchiko_response_recovered_after_real_engine_tag_strip`, `test_duplicate_brief_prompts_complete_in_reverse_order_without_swap`: Submit overlapping brief + silent turns via `_on_voice_transcript` / `_route_voice_transcript` with `stream_tts=False, prefer_tag=True` and **assert that ALL brief turns still speak** when they finish out of order (even though later transcripts ran `_cancel_active_voice_stream()` at `main.py:906`).
   - `tchiko/assistant_window.py:1705-1798`: Renders streamed tokens and `full_raw` into the chat feed and calls `_mirror_to_bubble(...)` independently of `_on_tchiko_response_ready` / `_on_agent_response_done`.

---

## 2. Logic Chain

1. **Why `2A` and `2B` resurrect**: When a `VoiceStreamSession` is cancelled (`main.py:767` or `1168`) or rejected before installation (`1161`), `item["stream"]` becomes `None` with no record of cancellation. In `_on_agent_response_done`, `turn_stream is None` and `already_spoken is False`, so the turn falls through to `generate_done_summary` + `voice_engine.speak(..., interrupt=...)`.
2. **Why `mute_pending=False` on new transcripts MUST NOT mute non-stream turns**: Because `_route_voice_transcript` (`main.py:906`) calls `_cancel_active_voice_stream()` on every new voice transcript, muting non-stream (`turn_stream is None`) turns there would break `Scenario 1/3/5/7`, `1E-i..iii`, `3A..3C`, and `test_live_direct_action.py` overlapping brief tests where `prefer_tag=True` or `stream_tts=False` brief turns overlap with subsequent silent/brief transcripts and are expected to speak on completion.
3. **Why `"stop talking"` (`mute_speech`) SHOULD set `speech_muted=True` on all in-flight `_voice_turns`**: When the user explicitly says `"stop talking"` (`main.py:852`), muting ALL currently in-flight `_voice_turns` entries (`mute_pending=True`) protects `2A` (`stream_tts=True, prefer_tag=False`) AND also covers `stream_tts=True, prefer_tag=True` / `stream_tts=False` / pre-`start_stream_session()` turns (matching RC's `_live_tts_epoch += 1`), while leaving future turns spoken *after* `"stop talking"` unaffected and leaving `assistant_win` chat log + `record_live_log("STT", ...)` + `_mirror_to_bubble` intact.
4. **Why `stream_cancelled` + `_voice_stream_cancel_epoch` handle all `2B` and concurrent stream races**:
   - In `2B` (`stream_tts=True, prefer_tag=False`), whether `T1`'s `VoiceStreamSession` is cancelled at `main.py:906` (by a superseding brief OR spoken silent transcript) or at `main.py:1168` (direct `_dispatch_live_prompt_to_agent` supersede) or rejected at `main.py:1161` (`active_tid > turn_id` or `_voice_stream_cancel_epoch` advanced during `start_stream_session()`), `T1["stream_cancelled"] = True` prevents `_on_tchiko_response_ready` and `_on_agent_response_done` from speaking over `T2`.
   - When `T2` is a direct `_dispatch_live_prompt_to_agent` silent turn (`test_live_direct_action.py:818, 1244`, `probe_r4_2 2A`), neither `_cancel_active_voice_stream()` nor stream replacement runs, so `T1["stream_cancelled"]` stays `False` and `s1` finishes normally.
   - Accessing `_voice_stream_cancel_epoch` via `getattr(self, "_voice_stream_cancel_epoch", 0)` ensures bare `TchikoApplication.__new__` test harnesses do not raise `AttributeError`.

---

## 3. Proposed Minimal, Race-Free Changes in `main.py`

1. **`TchikoApplication.__init__` (`main.py:436`) and `quit()` (`main.py:1996`)**:
   - Initialize/reset `self._voice_stream_cancel_epoch = 0`.
2. **`_register_voice_turn_brief_state` (`main.py:1570-1603`)**:
   - Add `"stream_cancelled": False` and `"speech_muted": False` to `entry`.
   - On cap eviction (`1601-1603`), if `ev_stream is not None and ev_stream is not getattr(self, "_active_voice_stream", None)`, also set `evicted["stream_cancelled"] = True`.
3. **`_cancel_active_voice_stream(self, *, mute_pending: bool = False)` (`main.py:759-773`)**:
   - Under `self._get_brief_state_lock()`:
     - Increment `self._voice_stream_cancel_epoch = int(getattr(self, "_voice_stream_cancel_epoch", 0)) + 1`.
     - Clear `self._active_voice_stream = None` and `self._active_voice_stream_turn_id = None`.
     - Iterate `for item in self._get_voice_turns_locked():`:
       - If `stream is not None and item.get("stream") is stream`: set `item["stream"] = None` and `item["stream_cancelled"] = True`.
       - If `mute_pending`: set `item["speech_muted"] = True` and wake `item.get("ack_cancel")` if present.
     - If `mute_pending`: wake `getattr(self, "_ack_cancel_event", None)` if present.
   - Outside the lock: `stream.cancel()` if `stream is not None`.
4. **`_route_voice_transcript` (`main.py:852` & `980-1007`)**:
   - Line `852` (`ctrl == "mute_speech"`): call `self._cancel_active_voice_stream(mute_pending=True)`.
   - Line `906` (new non-control transcript): keep `self._cancel_active_voice_stream()` (`mute_pending=False`).
   - Lines `980-1007` (casual `talk`): capture `talk_cancel_epoch` before `start_stream_session()`, check `was_cancelled` under `_get_brief_state_lock()` before installing `_active_voice_stream` and again after `stream_casual_reply` so a cancelled talk stream neither calls `finish()` nor falls back to `voice_engine.speak(reply)`.
5. **`_dispatch_live_prompt_to_agent` (`main.py:1149-1184`, `1292`)**:
   - Under `_get_brief_state_lock()` before `start_stream_session()`: capture `stream_cancel_epoch = int(getattr(self, "_voice_stream_cancel_epoch", 0))` and check `not (turn_entry.get("completed") or turn_entry.get("speech_muted") or turn_entry.get("stream_cancelled"))` (`can_start_stream`).
   - Inside `with self._get_brief_state_lock():` (`1156-1170`): reject as `stale_stream` AND set `turn_entry["stream_cancelled"] = True` if `turn_entry.get("completed") or turn_entry.get("speech_muted") or turn_entry.get("stream_cancelled") or cur_cancel_epoch != stream_cancel_epoch or (active_tid is not None and int(active_tid) > int(turn_id))`; otherwise when replacing `prev_stream`, set `item["stream"] = None` AND `item["stream_cancelled"] = True` on the replaced turn.
   - At line `1292` (`speak_ack`): skip `speak_ack(ack)` if `turn_entry.get("speech_muted") or turn_entry.get("stream_cancelled")`.
6. **`_on_tchiko_response_ready` (`main.py:1680, 1722`), `_on_agent_response_token` (`main.py:1789, 1806`), `_on_agent_response_done` (`main.py:1850-1855`)**:
   - `_on_tchiko_response_ready`: in `bound_mode`, if `turn_entry.get("completed") or turn_entry.get("stream_cancelled") or turn_entry.get("speech_muted")`, call `self._retire_resp_locked(resp)` and `return` (suppressing both bubble flash from tag and `voice_engine.speak`); same guard in legacy `active_turn is not None` branch.
   - `_on_agent_response_token`: also require `not turn_entry.get("stream_cancelled") and not turn_entry.get("speech_muted")` (and on `matched`).
   - `_on_agent_response_done`: set `speech_suppressed = bool(matched_entry.get("stream_cancelled") or matched_entry.get("speech_muted"))` and `already_spoken = bool(matched_entry["spoken"] or speech_suppressed)`, so cancelled/muted turns still clean up `_voice_turns` / `ack_cancel` / `set_agent_busy(False)` / `suppressed` refs, then return at line `1950` without calling `_on_tchiko_response_ready(..., force_speak=True)` or `generate_done_summary` / `voice_engine.speak`.

---

## 4. Caveats
- Read-only investigation: no repository files were modified, and no code was executed by this explorer (observations are grounded in direct source inspection and the verbatim execution records in `challenger_m3_r5_1/handoff.md`).
- Scope note: Scenario `6B` (`tchiko/assistant_window.py`) was already diagnosed in `challenger_m3_r5_1/handoff.md` and was not re-scoped here beyond verifying `assistant_window.py:1314-1471, 1731-1798`.
- `ctrl == "stop_desktop"` (`main.py:855`) and `observe_correction` (`main.py:868`) speak `"Stopped."` / `"Okay, I'll undo that."` directly and do not call `_cancel_active_voice_stream()` today; intentionally left untouched.

---

## 5. Conclusion
Scenarios `2A` and `2B` are caused by dropping `item["stream"] = None` without retaining per-turn cancellation/mute state (`stream_cancelled` / `speech_muted`) and a stream-cancel epoch (`_voice_stream_cancel_epoch`). Applying the minimal guards in Section 3 eliminates post-barge-in (`2A`) and post-supersede (`2B`) TTS resurrection across `(stream_tts, prefer_tag)` combinations while preserving all non-cancelled and non-streaming concurrent brief turns (`Scenario 1/3/5/7`, `probe_r4_1..3`, `test_live_direct_action.py`, `test_t4_09`, `test_live_mode_speed.py`).

---

## 6. Verification Method
After applying the changes to `main.py` (and the `assistant_window.py` `6B` fix):
1. Run `/tmp/challenge_m3_r5_concurrency.py` (must pass `2A`, `2B`, and all other scenarios `1, 3, 4, 5, 6A, 6B, 7, 8`):
   `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r5_concurrency.py`
2. Run prior M3 real-engine/adversarial probes and unit suites:
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/review_m3_r4_real_engine_flip.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r3_real_engine.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/review_m3_r5_adversarial.py`
   - `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_live_mode_speed.py tests/test_antigravity_fast_execution.py tests/test_conversation.py tests/test_gtk_responsiveness.py tests/test_security_and_enhancements.py -v --tb=short`
   - `.venv/bin/python -m pytest tests/e2e_live/test_tier1_features.py tests/e2e_live/test_tier2_boundaries.py tests/e2e_live/test_tier4_scenarios.py -v --tb=short`
3. Verify `antigravity.yaml` SHA-256 unchanged:
   `sha256sum antigravity.yaml` -> `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.

**Invalidation conditions**: Any regression in `Scenario 1/3/5/7`, `test_live_direct_action.py`, `test_live_mode_speed.py`, `test_t4_09`, or a change in `antigravity.yaml` SHA-256.
