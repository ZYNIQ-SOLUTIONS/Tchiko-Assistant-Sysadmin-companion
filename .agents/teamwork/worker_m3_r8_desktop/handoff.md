# Handoff Report — `worker_m3_r8_desktop` (Hard Handoff)

**Status**: COMPLETE — All 8 sequential verification steps passed (`py_compile`, `/tmp/challenge_m3_r7_edge.py` incl. `Probe 3` gap 3 & `Probe 7`, `/tmp/challenge_m3_r6_edge.py`, all 7 prior `/tmp/` probes, 245 unit tests + 26 subtests across 11 suites, 208 F01–F15 E2E tests, 3×60 F10–F14 E2E stress runs, and `antigravity.yaml` SHA-256 verification).

**Files Modified (Exclusive Ownership Verified)**:
- `main.py`
- `tchiko/assistant_window.py`
- `tests/test_live_direct_action.py`

No other tracked files were modified (`antigravity.yaml`, `tchiko/remote/service.py`, `tchiko/agent_engine.py`, `tchiko/voice_engine.py` untouched).

---

## 1. Observation

1. **Lifecycle, `_quitting`, `config.unsubscribe`, and `extra_stream` (`main.py`)**:
   - `TchikoApplication.__init__` (`main.py:463-464`) initializes `self._voice_zero_turn_muted = False` and `self._quitting = False` (always read via `getattr(self, ..., False)` for `TchikoApplication.__new__` safety).
   - `quit()` (`main.py:2459-2529`) sets `self._quitting = True` under `_get_brief_state_lock()` at entry, unsubscribes `self._on_voice_config_sync` via `self.config.unsubscribe(...)` if callable, keeps `self._quitting = True` and resets `self._voice_zero_turn_muted = False` inside the main teardown lock block, and guards `if hasattr(self, "Gtk"): self.Gtk.main_quit()`.
   - `_on_voice_config_sync` (`main.py:816-818`), `_deliver_watchdog_alert` (`main.py:705-709`), and `_greet_live` (`main.py:719-728`) guard on `_quitting` (and `_greet_live` also checks `live_mode.is_active is False` and `_voice_turn_is_muted_locked(self, getattr(self, "_live_voice_turn", 0) or None)`).
   - `_on_live_mode_state("off" | "" | "stopped")` (`main.py:865-920`) captures `extra_stream = getattr(self, "_active_voice_stream", None)` inside `_get_brief_state_lock()` before clearing `self._active_voice_stream = None`, cancels `extra_stream` outside the lock, and guards `ghost_win` / `assistant_win` against `None`.

2. **`_speak_done`, `_on_agent_response_done`, `_on_tchiko_response_ready`, and `_on_agent_response_token` (`main.py`)**:
   - Inside `_on_agent_response_done` (`main.py:2276-2279`), `speak_turn_id`, `speak_cancel_epoch`, `speak_live_turn`, and `voice_was_active` are snapshotted under `_get_brief_state_lock()`.
   - `_can_speak_done_locked()` (`main.py:2412-2436`) checks `not _quitting`, `live_mode.is_active is not False`, `(not voice_was_active or voice_engine.is_active)`, `not _voice_turn_is_muted_locked(self, speak_turn_id if matched_entry is not None else (getattr(self, "_live_voice_turn", 0) or None))`, `_voice_stream_cancel_epoch == speak_cancel_epoch`, `_live_voice_turn == speak_live_turn`, and `(matched_entry is None or not (speech_muted or stream_cancelled))`. It is checked under lock before `chosen_tagged` (`force_speak=True`) / spawning `tchiko-voice-done`, and again inside `_speak_done()` (`main.py:2445-2455`) after `generate_done_summary(...)` returns.
   - `_voice_turn_is_muted_locked` (`main.py:203-213`), `_cancel_active_voice_stream` (`main.py:847-853`), and `_bump_live_voice_turn` (`main.py:1657-1661`) track `_voice_zero_turn_muted` when `"stop talking"` arrives at `_live_voice_turn == 0` (cleared on turn bump / `quit()`).
   - `_on_tchiko_response_ready` (`main.py:2074-2177`) and `_on_agent_response_token` (`main.py:2182-2235`) guard both bound and unbound (`else:`) branches on `_quitting`, `live_mode.is_active is False`, and `_voice_turn_is_muted_locked`, while preserving `force_speak=True` on legitimate non-aborted paths.
   - `intent == "talk"` (`main.py:1150-1193`), `_maybe_noca_then_route` (`main.py:1220-1246`), `_finish_covered_early_start` (`main.py:1747-1760`), `_run_matched_live_desktop` (`main.py:1797-1848`), and `_register_voice_turn_brief_state` (`main.py:1954`) also check `_quitting`.

3. **Pre-submit TOCTOU & `submit_inline_prompt` fallback (`tchiko/assistant_window.py` + `main.py`)**:
   - `TchikoAssistantWindow.submit_live_prompt_off_gtk` (`tchiko/assistant_window.py:1358-1456`) adds optional `should_abort: Optional[Callable[[], bool]] = None` and `on_tool_progress: Optional[Callable[[str, str], None]] = None`. `should_abort()` is checked strictly outside `_task_seq_lock` at entry (returning `None`) and inside `try:` right before `self.engine.process_prompt_async(...)` (calling `_abort_queued_task()` and returning `None`).
   - `_task_tool_callbacks[tid]` is stored when `on_tool_progress` is passed, dispatched in `_on_tool_update` (`tchiko/assistant_window.py:1766-1792`, checking `_aborted_live_tids` and falling back to `self.on_tool_progress`), and cleaned up in `_on_response_complete` (`1831-1839`), `_cleanup_failed_live_task` (`1313-1317`), `_abort_queued_task` (`1423-1425`), and `_on_live_monitor_destroy` (`611-613`).
   - `_dispatch_live_prompt_to_agent` (`main.py:1443-1556`) defines `_should_abort_submit()` under `_get_brief_state_lock()`, gates `should_abort` and `on_tool_progress` via separate `_callable_accepts_kwargs` checks, rolls back on `res is False or getattr(assistant_win, "_destroyed", False) or (res is None and _should_abort_submit())`, wraps `submit_inline_prompt` in `_run_inline_idle()` returning `False` with rollback if aborted before GTK idle executes, and re-checks `_should_abort_submit()` right before `process_prompt_async` in the `else:` branch.

4. **`speak_ack`, `_on_agent_tool_progress`, `_on_desktop_step_narrate` (`main.py`)**:
   - `_cancel_active_voice_stream` (`main.py:856-864`) signals `item["ack_cancel"]` and `_ack_cancel_event` on supersede (`mute_pending=False`) as well as mute.
   - `speak_ack` (`main.py:1596-1637`) checks `_quitting`, `live_mode.is_active is not False`, `voice_engine.is_active`, `_live_turn_is_current(turn_id)`, `not _voice_turn_is_muted_locked(self, turn_id)`, and `not (completed/speech_muted/stream_cancelled)` both pre-wait and post-wait.
   - `_on_agent_tool_progress` (`main.py:732-763`) and `_on_desktop_step_narrate` (`main.py:778-814`, with `turn_id=turn_id` passed from `_run_matched_live_desktop` at `main.py:1838`) check `_quitting`, `live_mode.is_active is not False`, `voice_engine.is_active`, and `_voice_turn_is_muted_locked(...)` under `_get_brief_state_lock()`.

5. **Unit Regression Tests (`tests/test_live_direct_action.py:2300-2750`)**:
   - Added `test_speak_done_thread_aborts_on_stop_talking_live_off_supersede_and_quit`, `test_pre_submit_toctou_aborts_and_preserves_none_mock_compat`, and `test_delayed_tool_progress_desktop_narrate_speak_ack_and_quit_lifecycle` in `TestLiveStreamCancellationAndIsolation`.

---

## 2. Logic Chain

1. Snapshotting `(speak_turn_id, speak_cancel_epoch, speak_live_turn, voice_was_active)` inside `_on_agent_response_done` rather than gating on `_live_turn_is_current(turn_id)` detects any control/supersede/mute/quit event occurring *after* `_on_agent_response_done` begins while allowing overlapping brief turns that started earlier to complete and speak cleanly (`test_live_direct_action.py:569, 837, 1101, 1276`).
2. Checking `should_abort()` strictly outside `_task_seq_lock` in `submit_live_prompt_off_gtk` preserves leaf-lock discipline on both `_task_seq_lock` and `_get_brief_state_lock()`, while checking `(res is None and _should_abort_submit())` preserves compatibility with `None`-returning test mocks.
3. Tracking `_voice_zero_turn_muted` ensures `"stop talking"` issued before any turn increments `_live_voice_turn` still suppresses unbound turn-0 callbacks without muting subsequent Turn 1.
4. Wrapping `submit_inline_prompt` in `_run_inline_idle()` and isolating per-turn `on_tool_progress` / `turn_id` closes delayed GTK/desktop/ack narration leaks.

---

## 3. Caveats

- `ruff` is not installed in `.venv` (`bash: line 1: .venv/bin/ruff: No such file or directory`); syntax compilation was verified with `py_compile`.
- `tests/test_live_monitor.py` was excluded per verification instructions.
- Once `self.engine.process_prompt_async(...)` has been entered, post-submit `_on_live_mode_state("off")` cannot un-invoke the engine call itself, though all stream/speech/narration outputs remain suppressed.

---

## 4. Conclusion

All reproduced defects (`Probe 7` `_speak_done` and `Probe 3` gap 3 pre-submit TOCTOU) and all identified delayed callback/lifecycle gaps (`_quitting`, `config.unsubscribe`, `_on_live_mode_state("off")` `extra_stream`, `_greet_live`, `_deliver_watchdog_alert`, `_on_tchiko_response_ready`, `_on_agent_response_token`, `submit_inline_prompt` fallback, `speak_ack`, `_on_agent_tool_progress`, `_on_desktop_step_narrate`) are fixed, covered by regression tests, and verified across all required probes, unit suites, and E2E suites.

---

## 5. Verification Method (Verbatim Results)

1. **`py_compile`**:
   `.venv/bin/python -m py_compile main.py tchiko/assistant_window.py tests/test_live_direct_action.py` → Exit `0`.
2. **M3 R7 Edge Probes**:
   `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r7_edge.py` → Exit `0`, `Probe 3 (between_aborted_check_and_submit): handled=[], turns=[], busy=[True, False, False], streams=1, spoken=[]`, `Probe 7` all 4 cases clean, `ALL M3 R7 EDGE PROBES PASSED`.
3. **M3 R6 Edge Probes**:
   `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r6_edge.py` → Exit `0`, `ALL M3 R6 EDGE PROBES PASSED`.
4. **7 Prior `/tmp/` Verification Scripts (Sequential)**:
   - `/tmp/challenge_m3_r5_concurrency.py` → `ALL M3 R5 CONCURRENCY PROBES PASSED` (Exit `0`)
   - `/tmp/review_m3_r6_1_adversarial.py` → `ALL M3 R6 REVIEWER ADVERSARIAL PROBES PASSED` (Exit `0`)
   - `/tmp/review_m3_r4_real_engine_flip.py` → `Real-engine T2-first result: done_prompts=['restart nginx service', 'give me a brief on disk usage'], spoken=['Disk is 42% full.']` (Exit `0`)
   - `/tmp/challenge_m3_r3_real_engine.py` → `Real-engine overlap result: done_prompts=['give me a brief on disk usage', 'restart nginx service'], spoken=['Disk is 42% full.']` (Exit `0`)
   - `/tmp/review_m3_r5_adversarial.py` → `ALL R5 ADVERSARIAL PROBES PASSED` (Exit `0`)
   - `/tmp/challenge_m3_r5_pool_and_guardrails.py` → `ALL M3 R5 POOL, GUARDRAIL PARITY & VIRTUAL CURSOR PROBES PASSED!` (Exit `0`)
   - `/tmp/challenge_m3_rc_r3.py` → `ALL R3 DEEP E2EE & CONCURRENCY PROBES PASSED!` (Exit `0`)
5. **11 Unit Suites**:
   `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_noca_live.py tests/test_live_mode_speed.py tests/test_live_mode_enhancements.py tests/test_live_mode.py tests/test_gtk_responsiveness.py tests/test_antigravity_fast_execution.py tests/test_conversation.py tests/test_remote_live_fast_path.py tests/test_security_and_enhancements.py tests/test_desktop_agent.py -v --tb=short` → Exit `0`, `245 passed, 26 subtests passed in 16.32s`.
6. **F01–F15 E2E Tests**:
   `.venv/bin/python -m pytest tests/e2e_live -k "not f16 and not t3_19 and not t4_10" -v --tb=short` → Exit `0`, `208 passed, 14 deselected, 2 warnings in 39.82s`.
7. **3× Desktop + RC + Guardrails E2E Stress Loop**:
   `for i in 1 2 3; do .venv/bin/python -m pytest tests/e2e_live -k "f10 or f11 or f12 or f13 or f14" -q --tb=short || exit 1; done` → Exit `0` (`60 passed, 162 deselected` × 3 iterations in `11.38s`, `11.57s`, `11.60s`).
8. **`antigravity.yaml` Integrity**:
   `sha256sum antigravity.yaml` → `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml`.
