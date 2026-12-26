# Handoff Report — `explorer_m3_1` (M3 Desktop Live Mode: F10, F11, F13)

**Summary**: Desktop Live Mode currently fails F11/F13/T3/T4 tests for three concrete reasons in `main.py`: (1) `_route_voice_transcript` always calls `classify_voice_turn` (instead of bypassing it and NOCA via `live_config.should_use_direct_live_fast_path`), (2) `upgrade.check_guard(transcript)` is called without `confirmed=True` after `VerbalConfirmGate.take_confirmed()`, re-prompting confirmation in an infinite loop, and (3) `_on_agent_response_done` / `_on_tchiko_response_ready` suppress speech when `silent_actions=True` even when `wants_live_brief_or_followup(prompt)` is True; additionally, real GTK dispatch waits on `GLib.idle_add(submit_inline_prompt)` instead of launching `process_prompt_async(..., live_direct=...)` off-GTK, and `tchiko/live_mode.py` starts agent prewarming after `upgrade.start()` and `voice_engine.start_live()`.

---

## 1. Observation

### Baseline Test Execution (Read-Only)
1. **Unit suites** (`.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_mode_speed.py -v`):
   - **94 passed in 14.69s** (all current unit assertions pass).
2. **Tier 1 E2E (`F10`, `F11`, `F13`, `F15`)** (`.venv/bin/python -m pytest tests/e2e_live/test_tier1_features.py -k "f10 or f11 or f13 or f15" -v`):
   - **17 passed, 7 failed**:
     - `test_t1_f11_01_unmatched_command_bypasses_classifier_and_noca_by_default`: `completion_event.wait(3.0)` returned `False`; `classify_calls=['check why nginx failed']`, `bubbles=['🎙 *"check why nginx failed"*\n\nWhat specific error message are you seeing when nginx failed?']`, `submitted=[]`.
     - `test_t1_f11_02_dispatch_latency_under_5ms_p95`: `AssertionError: assert ['check service status 0', ...] == []` (`classify_calls` had 40 items).
     - `test_t1_f11_04_explicit_brief_request_speaks_summary_even_when_silent_actions_on`: `_wait_until(lambda: bool(h.spoken), 3.0)` returned `False`.
     - `test_t1_f11_06_on_voice_transcript_returns_without_blocking_gtk_thread`: `completion_event.wait(3.0)` returned `False`; `classify_calls=['inspect journald logs']`, `submitted=[]`.
     - `test_t1_f13_01_destructive_command_triggers_verbal_confirm_gate_desktop_and_rc`: Desktop part passed (`confirm.pending == "delete /tmp/important.db"`, `dh.spoken` contained `"confirm"`); RC parity part failed in `tchiko/remote/service.py` (covered by `explorer_m3_2`).
     - `test_t1_f13_02_verbal_confirmation_executes_pending_destructive_intent_once`: `completion_event.wait(3.0)` returned `False`; `spoken` contained `'That could change or delete something (delete /tmp/test_file.log). Say yes to confirm, or no to cancel.'` **twice**, `submitted=[]`.
     - `test_t1_f15_04_assistant_window_tick_avatars_skips_when_hidden`: `assistant_window.py` `_tick_avatars` (covered by `explorer_m3_3`).
3. **Tier 2 E2E (`F10`, `F11`, `F13`, `F15`)**:
   - **24 passed in 1.49s**.
4. **Tier 3 & Tier 4 E2E** (`.venv/bin/python -m pytest tests/e2e_live/test_tier3_pairwise.py tests/e2e_live/test_tier4_scenarios.py -v`):
   - **17 passed, 13 failed**:
     - Desktop M3-scoped failures: `test_t3_01`, `test_t3_04`, `test_t3_07`, `test_t3_08`, `test_t3_11`, `test_t3_18` (also checks `_tick_avatars`), `test_t4_01`, `test_t4_02`, `test_t4_03`, `test_t4_09`.
     - Out-of-scope failures: `test_t4_06` (RC parity -> `explorer_m3_2`), `test_t3_19` & `test_t4_10` (M4 benchmark/audit).

### Code-Level Observations
1. **`main.py:26-30`**: Imports only `should_speak_casual_talk`, `should_speak_live_action`, `silent_actions_enabled` from `tchiko.live_config` — does **not** import M2's `should_use_direct_live_fast_path`, `wants_live_brief_or_followup`, `is_live_casual_talk`, `direct_execute_enabled`.
2. **`main.py:644-741` (`_route_voice_transcript`)**:
   - Lines `649-652`: stale generation suppression (`_voice_transcript_is_stale`, `_last_voice_utterance_gen`).
   - Line `654`: `if hasattr(self, "assistant_win"): self.assistant_win.record_live_log("STT", transcript)` (safe to check `getattr(self, "assistant_win", None) is not None` in case `assistant_win` is `None`).
   - Lines `658-673`: `detect_instant_voice_control` handles `mute_speech`, `stop_desktop`, `repeat_last` synchronously (`<1ms`).
   - Lines `687-696` (**VerbalConfirmGate bug**):
     ```python
     if resolved == "confirm":
         pending = upgrade.confirm.take_confirmed()
         if pending:
             self.engine.desktop_agent.confirm_destructive()
             transcript = pending
     gate = upgrade.check_guard(transcript)
     ```
     `upgrade.check_guard(transcript)` is called with `confirmed=False` (default), so `guard_action(pending, confirmed=False, kill=self.kill)` returns `"confirm"` again and re-prompts instead of executing.
     - Note constraint from `tests/test_live_direct_action.py:301`: `test_destructive_confirmation_still_speaks` mocks `upgrade.check_guard = lambda _t: "confirm"` (1 positional argument only, no `confirmed` kwarg!).
   - Lines `718-741`: `matched_live_desktop_command(transcript)` dispatches `_settle_covered_early_start` or `_run_matched_live_desktop` off-thread.
3. **`main.py:743-878` (`_route_and_execute` & `_maybe_noca_then_route`)**:
   - Line `878`: unconditionally spawns `_maybe_noca_then_route`.
   - Line `753-756`: unconditionally calls `self.voice_engine.classify_voice_turn(transcript, history=history)` whenever `preclassified_intent is None`.
   - Lines `793-810`: unconditionally calls `self._claim_early_owner(...)` and `upgrade_rt.early.covers(transcript)` (which runs `classify_early_start(transcript)`) and `upgrade.early.reset()` (which calls `wait_for_runner()`), even when `early._fired_plan is None` and `early._in_flight_key == ""`.
   - Line `825`: calls `self.GLib.idle_add(self.assistant_win.submit_inline_prompt, transcript, True)`.
     - In `tests/e2e_live/conftest.py:962,999-1002` and `tests/test_live_direct_action.py:208-212`, `app.GLib = SimpleNamespace(idle_add=lambda fn, *args: fn(*args))` and `app.assistant_win = SimpleNamespace(record_live_log=..., submit_inline_prompt=...)` (accepting 2 args `(prompt, from_voice)`).
     - In `tests/e2e_live/test_tier1_features.py:1330-1335` (`T1-F11-02`) and `test_tier4_scenarios.py:55-62` (`T4-01`), tests wrap/replace `assistant_win.submit_inline_prompt` with a 2-arg function `(prompt, from_voice=False)`.
     - In real GTK (`tchiko/assistant_window.py:1227-1310`), `submit_inline_prompt` -> `_dispatch_prompt` builds GTK widgets on the GTK main thread *before* calling `self.engine.process_prompt_async(...)` without `live_direct`.
4. **`main.py:1063-1133` (`_on_tchiko_response_ready` & `_on_agent_response_done`)**:
   - Line `1069` & line `1115`: only check `should_speak_live_action(self.config.data, "speak_completions")`, returning early when `silent_actions=True` even if `wants_live_brief_or_followup(prompt)` is `True`.
5. **`tchiko/live_mode.py:297-393` (`_start_locked`)**:
   - Line `392`: `self._trigger_warm_agent()` is called *after* `self.config.save(notify=False)` (`307`), `self.upgrade.start()` (`327`), `self.voice_engine.start_live()` (`337`), and `_arm_vision` thread start (`391`).
6. **`tchiko/live_upgrade.py:366-367`**:
   - `def check_guard(self, intent: str, confirmed: bool = False) -> str:` already passes `confirmed=confirmed, kill=self.kill` to `guard_action`. No code defect found in `live_upgrade.py`.
7. **`tchiko/live_config.py:92-131`** (M2 contract already present):
   - `direct_execute_enabled(config_data) -> bool`
   - `wants_live_brief_or_followup(transcript) -> bool`
   - `is_live_casual_talk(transcript) -> bool`
   - `should_use_direct_live_fast_path(config_data, transcript="") -> bool` (returns `False` when `direct_execute` is False, `command_path == "noca"`, `noca_experiment_enabled()`, `wants_live_brief_or_followup(transcript)`, or `is_live_casual_talk(transcript)`).
8. **`tchiko/agent_engine.py:603-736`** (M2 contract already present):
   - `process_prompt_async(..., *, live_direct: bool = False)` bypasses `ConversationAnalyzer.analyze` and Turn-1 bloat when `live_direct=True`.

---

## 2. Logic Chain

1. From **Observation (Code #2)**, when a user responds `"yes"` to a destructive command prompt, `main.py:689-692` pops `pending` via `take_confirmed()` and then re-runs `upgrade.check_guard(transcript)` with `confirmed=False`. Because `guard_action` sees `is_destructive_intent(pending) and not confirmed`, it returns `"confirm"` again and drops the turn, explaining `T1-F13-02`, `T3-11`, and `T4-03`. Passing `confirmed=True` ONLY when `resolved == "confirm" and pending` (with a `TypeError` fallback for the 1-arg mock in `tests/test_live_direct_action.py:301`) fixes confirmed execution while keeping `KillSwitch` enforcement (`guard_action` checks `kill.tripped` before `confirmed`) and avoiding `confirm_destructive()` leakage when not routed to `desktop_agent`.
2. From **Observation (Code #1, #3, #7)**, because `main.py:743-878` ignores `should_use_direct_live_fast_path`, every unmatched Live Mode utterance invokes `classify_voice_turn`, which both adds classifier latency (`T1-F11-02`) and lets a running local LLM misclassify sysadmin orders like `"check why nginx failed"` or `"give me a brief on disk usage"` as casual `"talk"` (`T1-F11-01`, `T1-F11-04`, `T1-F11-06`, `T3-01`, `T3-04`, `T3-07`, `T3-08`, `T4-01`, `T4-02`, `T4-09`).
3. Splitting `_route_voice_transcript` right after `matched_live_desktop_command`:
   - When `should_use_direct_live_fast_path(self.config.data, transcript)` is `True`: spawn a daemon worker (`tchiko-voice-direct`) that calls `_dispatch_live_prompt_to_agent(..., live_direct=True, speak_done_override=False)` directly—zero `classify_voice_turn`, zero `try_noca_live_command`, zero early-start `classify_early_start` unless `early._fired_plan is not None or early._in_flight_key`. `_on_voice_transcript` returns in `<0.5ms` (`T1-F11-06`) and hits dispatch in `<1ms` (`T1-F11-02`).
   - When `should_use_direct_live_fast_path` is `False`:
     - Check NOCA opt-in (`command_path == "noca" or noca_experiment_enabled()`). If opted in, classify once (forcing `"task"` if `wants_live_brief_or_followup(transcript)` is True so brief requests still execute), call `try_noca_live_command`, and fall back to `_route_and_execute(preclassified_intent=preclassified)` if unhandled.
     - Otherwise (either `wants_live_brief_or_followup`, `is_live_casual_talk`, or `direct_execute == False`):
       - If `wants_live_brief_or_followup(transcript)`: route straight as `"task"` (`live_direct=False`, `speak_done_override=True`) without calling `classify_voice_turn`, so `"give me a brief on what you found"` / `"explain what is on port 8000"` always reaches the agent (`T1-F11-04`, `T3-04`, `T3-08`, `T4-02`).
       - Else if `is_live_casual_talk(transcript)`: route straight as `"talk"` via `stream_casual_reply` (`test_casual_talk_still_speaks_when_silent_actions_on`).
       - Else (`direct_execute == False`): run legacy `classify_voice_turn` -> `"talk"` or `"task"`.
4. From **Observation (Code #4)**, enabling speech in `_on_agent_response_done` and `_on_tchiko_response_ready` whenever `brief_requested` (`from_voice and wants_live_brief_or_followup(prompt)`) is `True` makes on-demand briefs/explanations speak aloud even when `silent_actions=True`, while keeping normal action commands silent (`test_greeting_progress_ack_and_done_stay_silent_when_silent_actions_on`).
5. From **Observation (Code #3 & #8)**, test harnesses (`conftest.py`, `test_live_direct_action.py`, `T1-F11-02`, `T4-01`) use `SimpleNamespace` for `assistant_win` and hook 2-arg `submit_inline_prompt(prompt, from_voice)`. Real `TchikoAssistantWindow` runs `submit_inline_prompt` on the GTK thread. Checking `callable(getattr(assistant_win, "submit_live_prompt_off_gtk", None))` in `main.py` dispatches `process_prompt_async(..., live_direct=live_direct)` immediately off-GTK on real `TchikoAssistantWindow` (with GTK bubble/task UI queued FIFO via `GLib.idle_add`) while preserving 2-arg `GLib.idle_add(assistant_win.submit_inline_prompt, transcript, True)` for all existing test doubles.
6. From **Observation (Code #5)**, calling `self._trigger_warm_agent()` in `tchiko/live_mode.py:_start_locked` right after the post-`config.save` `_startup_interrupted` check (before `upgrade.start()` and `voice_engine.start_live()`) overlaps `WarmAgySession.prewarm_async` with upgrade/VAD/mic/vision startup without altering the `upgrade -> voice` order (`test_upgrade_starts_before_the_microphone`).

---

## 3. Caveats

1. **Cross-file M3 dependencies outside this explorer's file list**:
   - `T1-F13-01` (RC part) and `T4-06` require `tchiko/remote/service.py` guardrail/direct-path parity (covered by `explorer_m3_2`).
   - `T1-F15-04` and the hidden-avatar assertion in `T3-18` require `tchiko/assistant_window.py` `_tick_avatars` visibility guard (covered by `explorer_m3_3`).
   - Real-GTK off-GTK `process_prompt_async` (as opposed to test-harness `SimpleNamespace`) requires adding the small `submit_live_prompt_off_gtk` + `_attach_live_task_ui` methods in `tchiko/assistant_window.py` (which is inside M3 write ownership). If `assistant_window.py` is not modified, `main.py` safely falls back to `self.GLib.idle_add(assistant_win.submit_inline_prompt, transcript, True)`, though real GTK Live Mode would then still queue `process_prompt_async` through `GLib.idle_add` and omit `live_direct=True`.
   - `T3-19` and `T4-10` require M4 (`benchmarks/bench_live_mode_e2e.py` and `docs/LIVE_MODE_LATENCY_AUDIT.md`).
2. **Thread-safety assumption on `TchikoAssistantWindow.submit_live_prompt_off_gtk`**:
   - Assumes `GLib.idle_add` preserves FIFO ordering on the GTK main loop so `_attach_live_task_ui` executes before any token/complete idle callbacks, and that `_task_seq` increment is guarded by `self._task_seq_lock`.
3. **`test_t1_f11_02` and thread spawn overhead**:
   - `threading.Thread(...).start()` in Python on Linux takes ~0.1–0.3ms, well within `<5.0ms` p95; we verified `T1-F11-06` requires `_on_voice_transcript` itself to return in `<5.0ms` without blocking, so spawning a daemon thread for `_dispatch_live_prompt_to_agent` satisfies both `T1-F11-02` and `T1-F11-06`.

---

## 4. Conclusion — Exact Line-Referenced Implementation Plan

All changes below strictly respect M3 write ownership (`main.py`, `tchiko/live_mode.py`, `tchiko/assistant_window.py`, `tests/test_live_direct_action.py`). **`tchiko/live_upgrade.py` requires zero changes.**

### File 1: `main.py`

1. **Lines `26–30` — Import M2 `live_config` helpers**:
   ```python
   from tchiko.live_config import (
       is_live_casual_talk,
       should_speak_casual_talk,
       should_speak_live_action,
       should_use_direct_live_fast_path,
       silent_actions_enabled,
       wants_live_brief_or_followup,
   )
   ```

2. **Lines `271–273` — Initialize `_live_brief_requested`**:
   Add `self._live_brief_requested = False` next to `self._active_voice_stream = None` and `self._tchiko_response_spoken = False`.

3. **Lines `654–655` — Safe `assistant_win` log guard**:
   Change `if hasattr(self, "assistant_win"):` to `if getattr(self, "assistant_win", None) is not None:`.

4. **Lines `675–741` — Fix `VerbalConfirmGate` re-check bug & scope `confirm_destructive()`**:
   - Replace lines `687–699` with:
     ```python
            confirmed_destructive = False
            resolved = upgrade.confirm.resolve(transcript)
            if resolved == "deny":
                self.voice_engine.speak("Cancelled.", blocking=False, interrupt=True)
                return
            if resolved == "confirm":
                pending = upgrade.confirm.take_confirmed()
                if pending:
                    transcript = pending
                    confirmed_destructive = True
            if confirmed_destructive:
                try:
                    gate = upgrade.check_guard(transcript, confirmed=True)
                except TypeError:
                    gate = "abort" if getattr(getattr(upgrade, "kill", None), "tripped", False) else "allow"
            else:
                gate = upgrade.check_guard(transcript)
            if gate == "confirm":
                prompt = upgrade.confirm.request(transcript)
                self.voice_engine.speak(prompt, blocking=False, interrupt=True)
                return
            if gate == "abort":
                self.voice_engine.speak("Stopped.", blocking=False, interrupt=True)
                return
     ```
   - Inside `if self.live_mode.is_active and matched_live_desktop_command(transcript):` (line `718`), if `confirmed_destructive`: call `self.engine.desktop_agent.confirm_destructive()`. (Do **not** leave `desktop_agent._confirmed_destructive = True` armed when the confirmed command goes to Antigravity instead of `desktop_agent.run_goal`.)

5. **Add `_dispatch_live_prompt_to_agent` helper and replace lines `743–878` in `_route_voice_transcript`**:
   - New helper method on `TchikoApplication` (placed adjacent to `_route_voice_transcript`):
     ```python
     def _dispatch_live_prompt_to_agent(
         self,
         transcript: str,
         turn_id: int,
         turn_gen: int,
         *,
         live_direct: bool,
         speak_done_override: bool = False,
     ) -> None:
         """Dispatch a Live Mode command off-GTK to the agent, settling early-start only if active."""
         if not self._live_turn_is_current(turn_id):
             return
         upgrade_rt = getattr(self.live_mode, "upgrade", None)
         if upgrade_rt is not None:
             try:
                 early = getattr(upgrade_rt, "early", None)
                 has_early = bool(
                     early is not None
                     and (
                         getattr(early, "_fired_plan", None) is not None
                         or getattr(early, "_in_flight_key", "")
                     )
                 )
                 if has_early:
                     self._claim_early_owner(turn_id, upgrade_rt, turn_gen)
                     upgrade_rt.speech_timer.mark_planner()
                     if early.covers(transcript):
                         if self._settle_covered_early_start(
                             transcript, upgrade_rt, None, False, turn_id, turn_gen
                         ):
                             return
                         if not self._live_turn_is_current(turn_id):
                             self._release_unowned_early_start(upgrade_rt, turn_id)
                             return
                     self._release_unowned_early_start(upgrade_rt, turn_id)
                 else:
                     upgrade_rt.speech_timer.mark_planner()
             except Exception:
                 _log.debug("speech-to-action planner mark failed", exc_info=True)
                 self._release_unowned_early_start(upgrade_rt, turn_id)
         if not self._live_turn_is_current(turn_id):
             return

         voice_cfg = self.config.data.get("voice", {})
         speak_ack = should_speak_live_action(self.config.data, "speak_acknowledgements")
         speak_done = bool(
             speak_done_override or should_speak_live_action(self.config.data, "speak_completions")
         )
         self._live_brief_requested = bool(speak_done_override)
         self.voice_engine.set_agent_busy(True)
         self._tchiko_response_spoken = False
         ack_cancel = threading.Event()
         self._ack_cancel_event = ack_cancel

         prefer_tag = bool(voice_cfg.get("prefer_tchiko_response_tag", True))
         if speak_done and bool(voice_cfg.get("stream_tts", True)) and not prefer_tag:
             self._active_voice_stream = self.voice_engine.start_stream_session(
                 on_first_spoken=ack_cancel.set,
             )
         else:
             self._active_voice_stream = None

         assistant_win = getattr(self, "assistant_win", None)
         off_gtk_submit = getattr(assistant_win, "submit_live_prompt_off_gtk", None)
         if callable(off_gtk_submit):
             off_gtk_submit(transcript, from_voice=True, live_direct=live_direct)
         elif assistant_win is not None:
             self.GLib.idle_add(assistant_win.submit_inline_prompt, transcript, True)
         else:
             self.engine.process_prompt_async(
                 prompt=transcript,
                 on_thought=lambda _t: None,
                 on_tool_call=lambda n, a: self._on_agent_tool_progress(n, a),
                 on_token=lambda tok: self._on_agent_response_token(0, tok, True),
                 on_complete=lambda full: self._on_agent_response_done(transcript, full, True),
                 on_state_change=lambda _s: None,
                 live_direct=live_direct,
             )

         if speak_ack and self.voice_engine.should_speak_ack(transcript):
             ack = self.voice_engine.generate_start_ack(transcript)
             self.ghost_win.show_speech_bubble(
                 f"🎙 *\"{transcript}\"*\n\n{ack}", is_markup=False, auto_hide_sec=0
             )
             if not ack_cancel.wait(timeout=0.18):
                 self.voice_engine.speak_ack(ack)
         else:
             self.ghost_win.show_speech_bubble(
                 f"🎙 *\"{transcript}\"*", is_markup=False, auto_hide_sec=0
             )
     ```
   - In `_route_voice_transcript` (replacing lines `743–878`):
     - **Fast path**:
       ```python
       if should_use_direct_live_fast_path(self.config.data, transcript):
           threading.Thread(
               target=self._dispatch_live_prompt_to_agent,
               args=(transcript, turn_id, turn_gen),
               kwargs={"live_direct": True, "speak_done_override": False},
               daemon=True,
               name="tchiko-voice-direct",
           ).start()
           return
       ```
     - **Slow / Opt-in path** (`_maybe_noca_then_route` -> `_route_and_execute`):
       - In `_maybe_noca_then_route`: check `noca_opt_in = str((self.config.data.get("live_mode") or {}).get("command_path") or "").strip().lower() == "noca" or noca_experiment_enabled()`. Only when `noca_opt_in` is True: classify once (`"task"` if `wants_live_brief_or_followup(transcript)` else `classify_voice_turn`), call `try_noca_live_command`, speak NOCA result if `should_speak_live_action(self.config.data, "speak_completions") or wants_live_brief_or_followup(transcript)`, and return if handled/superseded.
       - In `_route_and_execute(preclassified_intent=preclassified)`:
         - `brief_requested = wants_live_brief_or_followup(transcript)`
         - `intent`: reuse `preclassified_intent` if not `None`; elif `brief_requested`: `"task"`; elif `is_live_casual_talk(transcript)`: `"talk"`; else call `self.voice_engine.classify_voice_turn(transcript, history=history)` (when `direct_execute=False`).
         - If `intent == "talk"`: run existing casual-reply flow (`lines 760-789`).
         - Else (`"task"`): call `self._dispatch_live_prompt_to_agent(transcript, turn_id, turn_gen, live_direct=False, speak_done_override=brief_requested)`.

6. **Lines `1063–1133` — Honor `wants_live_brief_or_followup` in `_on_tchiko_response_ready` & `_on_agent_response_done`**:
   - `_on_tchiko_response_ready(self, resp: object, *, force_speak: bool = False)`:
     ```python
     brief_active = force_speak or bool(getattr(self, "_live_brief_requested", False))
     if not (brief_active or self.voice_engine.is_active):
         return
     if not (brief_active or should_speak_live_action(self.config.data, "speak_completions")):
         return
     ```
   - `_on_agent_response_done(self, prompt: str, full_reply: str, from_voice: bool)`:
     ```python
     brief_requested = bool(from_voice and wants_live_brief_or_followup(prompt))
     self._live_brief_requested = False
     ...
     if not (from_voice or self.voice_engine.is_active):
         return
     if not (brief_requested or should_speak_live_action(self.config.data, "speak_completions")):
         return
     tagged = getattr(self.engine, "last_tchiko_response", None) or parse_tchiko_response_tag(full_reply)
     if tagged is not None and getattr(tagged, "text", "").strip():
         self._on_tchiko_response_ready(tagged, force_speak=brief_requested)
         self._tchiko_response_spoken = False
         return
     ```

### File 2: `tchiko/live_mode.py`

1. **Lines `319–393` (`_start_locked`) — Overlap agent prewarm with upgrade/VAD/mic/vision startup**:
   - Move `self._trigger_warm_agent()` from line `392` up to immediately after the post-`config.save` `_startup_interrupted(arm_token)` check and `invalidate_model_probe_cache()` block (between lines `319` and `325`, before `self.upgrade.start()` and `self.voice_engine.start_live()`).
   - Preserves `upgrade -> voice` ordering (`test_upgrade_starts_before_the_microphone`), interrupted-start safety (`test_stop_during_start_does_not_restart_voice`), and non-failing prewarm (`T2-F11-06`).

### File 3: `tchiko/live_upgrade.py`

- **No changes required.** `check_guard(self, intent: str, confirmed: bool = False)`, `observe_correction`, `on_partial_transcript`, `start()`, and `stop()` already satisfy F10/F11/F13 contracts.

### File 4: `tchiko/assistant_window.py` (M3 Cross-File Contract for Real GTK Off-GTK Dispatch)

Coordinate with `explorer_m3_3` (`assistant_window.py` owner for `_tick_avatars`):
1. **Line `155`**: Add `self._task_seq_lock = threading.Lock()` right after `self._task_seq = 0`.
2. **Lines `1227–1310`**: Add `submit_live_prompt_off_gtk(self, prompt: str, *, from_voice: bool = True, live_direct: bool = True) -> None` and `_attach_live_task_ui(self, tid: int, prompt: str, from_voice: bool, ts: str) -> bool`:
   - `submit_live_prompt_off_gtk` allocates `tid` under `self._task_seq_lock`, queues `GLib.idle_add(self._attach_live_task_ui, tid, cmd, bool(from_voice), ts)` first (FIFO guaranteed before streaming tokens/completion), and calls `self.engine.process_prompt_async(..., live_direct=live_direct)` immediately on the calling background thread (0ms GTK main-loop wait).
   - Keep `submit_inline_prompt(self, prompt: str, from_voice: bool = False)` and `_dispatch_prompt` intact for typed inline / chat prompts.

### File 5: `tests/test_live_direct_action.py` (M3 Unit Tests)

Extend `TestDesktopDirectActionSilentMode` (`lines 179–329`) with focused unit tests:
1. `test_default_direct_fast_path_skips_classify_and_noca_and_dispatches_under_5ms`: asserts `app._classified == []`, zero `try_noca_live_command` calls, `app._submitted == [("check why nginx failed", True)]`, `app._acks == []`, `app._spoken == []`, and `<5ms` dispatch.
2. `test_explicit_brief_request_routes_to_agent_and_speaks_summary_when_silent_actions_on`: asserts `"give me a brief on disk usage"` bypasses `classify_voice_turn`, submits to agent, and speaks summary via `_on_agent_response_done` and `_on_tchiko_response_ready` even with `silent_actions=True`.
3. `test_verbal_confirmation_executes_pending_destructive_command_once_and_respects_kill_switch`: asserts `"delete /tmp/foo.log"` sets `confirm.pending`, `"yes"` passes `confirmed=True` to `check_guard`, submits once, clears `pending`, and still returns `"Stopped."` if `kill.trip()` is set.
4. `test_off_gtk_submit_method_used_when_available`: asserts `submit_live_prompt_off_gtk(transcript, from_voice=True, live_direct=True)` is invoked directly on the worker thread without `GLib.idle_add(submit_inline_prompt)` when present, and passes `live_direct=False` for `wants_live_brief_or_followup`.
5. `test_direct_execute_disabled_falls_back_to_classifier`: asserts `live_mode.direct_execute = False` invokes `classify_voice_turn` once.

---

## 5. Verification Method

After applying the M3 Desktop changes (`main.py`, `tchiko/live_mode.py`, `tchiko/assistant_window.py`, `tests/test_live_direct_action.py`):

1. **Syntax & bytecode check**:
   ```bash
   .venv/bin/python -m py_compile main.py tchiko/live_mode.py tchiko/live_upgrade.py tchiko/assistant_window.py tests/test_live_direct_action.py
   ```
2. **Existing & new M3 unit tests**:
   ```bash
   .venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_mode_speed.py tests/test_gtk_responsiveness.py -v
   ```
3. **E2E Desktop Live Mode verification (F10, F11, Desktop F13, F15)**:
   ```bash
   .venv/bin/python -m pytest tests/e2e_live/test_tier1_features.py -k "f10 or f11 or (f13 and not f13_01) or f15" -v
   .venv/bin/python -m pytest tests/e2e_live/test_tier2_boundaries.py -k "f10 or f11 or f13 or f15" -v
   .venv/bin/python -m pytest tests/e2e_live/test_tier3_pairwise.py -k "t3_01 or t3_02 or t3_03 or t3_04 or t3_07 or t3_08 or t3_11 or t3_13 or t3_16 or t3_18" -v
   .venv/bin/python -m pytest tests/e2e_live/test_tier4_scenarios.py -k "t4_01 or t4_02 or t4_03 or t4_04 or t4_05 or t4_09" -v
   ```
   (And once `explorer_m3_2` RC parity and `explorer_m3_3` `_tick_avatars` land, run all of `test_tier1_features.py` & `test_tier2_boundaries.py` & `test_tier3_pairwise.py` & `test_tier4_scenarios.py` excluding only M4 `f16`/`t3_19`/`t4_10`.)
4. **Workspace integrity check**:
   - Confirm `git diff antigravity.yaml` is empty (`mode: autonomous`, `tool_execution_policy: always-proceed`).
   - Confirm `main.py --validate-config` returns exit code `0`.

**Invalidation conditions**: This plan is invalidated if M2's `live_config.should_use_direct_live_fast_path` / `wants_live_brief_or_followup` / `is_live_casual_talk` signatures change, if `TchikoAgentEngine.process_prompt_async(..., live_direct=...)` changes signature, or if E2E `desktop_live_harness` changes `assistant_win.submit_inline_prompt` contract.
