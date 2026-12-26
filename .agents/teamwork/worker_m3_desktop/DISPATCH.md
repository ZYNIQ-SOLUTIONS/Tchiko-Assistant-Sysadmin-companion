# DISPATCH — `worker_m3_desktop`

- **Agent**: `worker_m3_desktop` (`teamwork_preview_worker`)
- **Working Directory**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/worker_m3_desktop`
- **Authoritative Request**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md`
- **Explorer Plans**:
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_1/handoff.md`
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_3/handoff.md`

## Exclusive Write Ownership
You exclusively own (and may ONLY edit):
- `main.py`
- `tchiko/live_mode.py`
- `tchiko/desktop_agent.py`
- `tchiko/virtual_cursor.py`
- `tchiko/assistant_window.py`
- `tests/test_live_direct_action.py`
- `tests/test_live_mode_enhancements.py`
- `tests/test_desktop_agent.py`
- `tests/test_gtk_responsiveness.py`

Do NOT modify `tchiko/remote/service.py` (owned by `worker_m3_remote`), `antigravity.yaml`, or `tests/e2e_live/*`.

## Task
Implement Milestone M3 Desktop Live Mode (F10, F11, F13 Desktop), `VirtualRedCursor` & pointer optimization (F14), and GTK responsiveness (F15) following the exact line-referenced plans in `explorer_m3_1/handoff.md` and `explorer_m3_3/handoff.md`:
1. `main.py`: Direct-execute STT->Antigravity fast path using `live_config.should_use_direct_live_fast_path`, bypassing `classify_voice_turn` and `try_noca_live_command` by default; optional brief/follow-up (`wants_live_brief_or_followup`) & explicit casual (`is_live_casual_talk`) & NOCA opt-in; off-GTK dispatch (`submit_live_prompt_off_gtk` if callable, else `GLib.idle_add(submit_inline_prompt, ...)` for 2-arg mocks); fix `VerbalConfirmGate` `confirmed=True` bug (`T1-F13-02`); verify `T1-F13-02` / `tests/test_live_direct_action.py` expectations around `confirm_destructive()`.
2. `tchiko/live_mode.py`: Move `self._trigger_warm_agent()` earlier in `_start_locked` (after post-`config.save` `_startup_interrupted` check, before `upgrade.start()` and `voice_engine.start_live()`).
3. `tchiko/assistant_window.py`: Implement `explorer_m3_3` (`_tick_avatars` `get_visible()`/`get_mapped()` guard + sleepy 30Hz throttle + `_telemetry_timer_id` / `_live_monitor_timer_id` cleanup on destroy) AND `explorer_m3_1` (`_task_seq_lock`, `submit_live_prompt_off_gtk`, `_attach_live_task_ui`).
4. `tchiko/desktop_agent.py` & `tchiko/virtual_cursor.py`: Implement `explorer_m3_3` pointer restore optimization (skip redundant `xdotool` subprocess when `uinput` is active), `_read_gdk_pointer_xy_on_main` main-loop `ctx.acquire()` + `GLib.PRIORITY_HIGH` + `0.08s` timeout + cooldown, `get_screen_size`/`get_desktop_size` `5.0s` TTL cache + non-deprecated monitor geometry bounding box, `VirtualRedCursor` timer cleanup (`_reticle_timer_id`, `_cancel_timers`) & caches. Preserve all `VirtualRedCursor` contracts!
5. Add unit tests in `tests/test_live_direct_action.py` (per `explorer_m3_1`) and `tests/test_desktop_agent.py` / `tests/test_gtk_responsiveness.py` as appropriate.
6. Verify:
   - `py_compile` on all modified files
   - Unit suites: `tests/test_live_direct_action.py`, `tests/test_live_mode.py`, `tests/test_live_mode_enhancements.py`, `tests/test_live_mode_speed.py`, `tests/test_desktop_agent.py`, `tests/test_gtk_responsiveness.py`
   - E2E Desktop suites: `tests/e2e_live/ -k "f10 or f11 or (f13 and not f13_01) or f14 or f15 or t3_01 or t3_02 or t3_03 or t3_04 or t3_07 or t3_08 or t3_10 or t3_11 or t3_13 or t3_16 or t3_18 or t4_01 or t4_02 or t4_03 or t4_04 or t4_05 or t4_07 or t4_09"`
   - `sha256sum antigravity.yaml` == `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`

MANDATORY INTEGRITY WARNING:
DO NOT CHEAT. All implementations must be genuine. DO NOT hardcode test results, create dummy/facade implementations, or circumvent the intended task. A teamwork_preview_auditor will independently verify your work. Integrity violations WILL be detected and your work WILL be rejected.
