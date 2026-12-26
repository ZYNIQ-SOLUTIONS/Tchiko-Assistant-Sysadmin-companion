# Handoff Report — `challenger_m3_1` (Hard Handoff)

**Verdict: `REQUEST_CHANGES`**

## 1. Observation

### Baseline & Regression Verification (Verbatim Results)
1. `py_compile`:
   ```
   .venv/bin/python -m py_compile main.py tchiko/live_mode.py tchiko/desktop_agent.py tchiko/virtual_cursor.py tchiko/assistant_window.py
   ```
   Exit code: `0`.
2. Desktop Unit Suites:
   ```
   .venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_mode_speed.py tests/test_desktop_agent.py tests/test_gtk_responsiveness.py tests/test_noca_live.py -v --tb=short
   ```
   Output: `145 passed, 6 subtests passed in 18.06s` (exit code `0`).
3. E2E F01–F15 Suite (excluding M4 `f16`/`t3_19`/`t4_10`):
   ```
   .venv/bin/python -m pytest tests/e2e_live/ -k "not (f16 or t3_19 or t4_10)" -v --tb=short
   ```
   Output: `208 passed, 14 deselected, 2 warnings in 37.42s` (exit code `0`).
4. Config & `antigravity.yaml` Integrity:
   ```
   sha256sum antigravity.yaml && .venv/bin/python main.py --validate-config
   ```
   Output:
   `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml`
   `✅ Configuration valid (/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/config/settings.json, version=2.0.0)`
   Zero repo files modified by challenger (all scratch harnesses placed in `/tmp`).

### Adversarial Stress Test Results

| Scenario | Script | Observed Output | Status |
|---|---|---|---|
| Real-wiring `<5ms` p95 dispatch (`LiveUpgradeRuntime` + `TchikoAssistantWindow` + `VirtualRedCursor`, 60 turns) | `/tmp/challenge_m3_deep.py` (`test_5`) | `Caller unblock ms: p50=0.240, p95=0.938, max=3.542`; `E2E -> process_prompt_async ms: p50=0.241, p95=0.970, max=3.578`; 0 classifier, 0 NOCA calls | PASS |
| Real `TchikoAssistantWindow.submit_live_prompt_off_gtk` + `TchikoAgentEngine` (`WarmAgySession`) 5-turn flow (silent, `<tchiko_response>` brief, fallback brief, `direct_execute=False`, NOCA opt-in) | `/tmp/challenge_m3_e2e_wire.py` + 5-turn inline check | `Turn 3 spoken: ['Worker bar is idle.']` / `ALL 5 REAL-WIRING FLOWS PASSED!` | PASS |
| `_read_gdk_pointer_xy_on_main` with real `GLib.MainLoop` vs no loop | `/tmp/challenge_m3.py` (`test_1`) | With MainLoop: `(0.0, 0.0)` in `0.02–0.85ms`; Without MainLoop: `None` in `0.02ms` | PASS |
| `uinput` restore without `xdotool` + headless short-circuit | `/tmp/challenge_m3_deep.py` (`test_8`) | `Dragged to (1536, 864), dt=30.30ms, cur=(0.1, 0.2)`; headless 0 subprocess calls | PASS |
| `LiveModeController` 20x rapid `start(background=True)` / `stop(background=True)` | `/tmp/challenge_m3_deep.py` (`test_7`) | `active=False, preserve_pointer=False, warm_count=2` | PASS |
| **Superseded confirmed matched desktop turn safety leak** | `/tmp/challenge_m3_deep.py` (`test_6`) | `After superseded Turn 1, da._confirmed_destructive = True`; `Unconfirmed run_goal('delete /tmp/some_other_file') exit_code: 0` -> `BUG REPRODUCED: _confirmed_destructive leaked across superseded turn and bypassed VerbalConfirmGate!` | **FAIL [HIGH]** |
| **`submit_live_prompt_off_gtk` FIFO ordering & post-destroy callbacks** | `/tmp/challenge_m3.py` (`test_2`, `test_3`) | `Attached order (tid, prompt): [(2, 'cmd-2'), (4, 'cmd-4'), (6, 'cmd-6'), (1, 'cmd-1'), (3, 'cmd-3'), (5, 'cmd-5')]` -> `BUG REPRODUCED: submit_live_prompt_off_gtk attaches UI tasks OUT OF TID ORDER!`; plus `Gtk-CRITICAL **: gtk_range_get_adjustment: assertion 'GTK_IS_RANGE (range)' failed` after `destroy()` | **FAIL [MEDIUM]** |
| **`VirtualRedCursor` post-`destroy()` resurrection & `quit()` idle race** | `/tmp/challenge_m3.py` (`test_4`) | `Immediately after vc.destroy() before idle pump: _win is <Gtk.Window ...> timers: 76 77`; `After late handle_cursor_event post-destroy: _win is <Gtk.Window ...> _visible= True ripple_tid= 83` -> `BUG REPRODUCED: VirtualRedCursor resurrected a new Gtk.Window & timers after destroy()!` | **FAIL [LOW-MEDIUM]** |

### Exact Source Locations of Reproduced Issues
1. **`main.py:727-754` & `main.py:1096-1098`** (`_route_voice_transcript` / `_run_matched_live_desktop`):
   - Line 730-731 calls `self.engine.desktop_agent.confirm_destructive()` (mutating shared `self._confirmed_destructive = True` on `DesktopVisionAgent`) immediately on the routing thread before spawning `_run_matched_live_desktop`.
   - When `_run_matched_live_desktop` is superseded before calling `run_goal`, line 1096 returns early without clearing `_confirmed_destructive`, leaving the shared flag `True` for any subsequent unconfirmed `desktop_agent.run_goal(...)` call (`tchiko/desktop_agent.py:2113,2134`).
2. **`tchiko/assistant_window.py:1271-1275`** (`submit_live_prompt_off_gtk`) & **`tchiko/assistant_window.py:1248-1258,1621-1677`**:
   - Lines 1271-1273 increment `self._task_seq` under `self._task_seq_lock`, then release the lock before line 1275 (`GLib.idle_add(self._attach_live_task_ui, tid, cmd, bool(from_voice), ts)`). Concurrent background dispatches (`main.py:759` does not hold `_voice_transcript_lock` across `submit_live_prompt_off_gtk`) or main-thread `_dispatch_prompt` can interleave between `tid` allocation and `GLib.idle_add`, attaching tasks out of `tid` FIFO order.
   - Neither `_attach_live_task_ui` nor `_on_response_complete` guards against a destroyed window, producing `Gtk-CRITICAL: gtk_range_get_adjustment: assertion 'GTK_IS_RANGE (range)' failed` if an in-flight task completes after `destroy()`.
3. **`tchiko/virtual_cursor.py:245-306,420-433`** & **`main.py:1228-1240`**:
   - `VirtualRedCursor` has no `_destroyed` flag. Calling `handle_cursor_event("click"|"reticle"|...)` from a background worker after `destroy()` invokes `_ensure_gtk_window()` and creates a new `Gtk.Window` and active `GLib.timeout_add` timers.
   - `main.py::quit()` calls `self.virtual_cursor.destroy()` (which only queues `_do_destroy` via `GLib.idle_add`) and immediately calls `self.Gtk.main_quit()` before the idle callback executes.

---

## 2. Logic Chain

1. All 145 unit tests, all 208 F01–F15 E2E tests, real-wiring `<5ms` p95 (`0.938ms` caller / `0.970ms` E2E), real `GLib.MainLoop` GDK pointer queries (`0.02–0.85ms`), `uinput` restore without `xdotool`, headless short-circuiting, and 5-turn real `TchikoAssistantWindow` + `TchikoAgentEngine` flows pass, confirming the core M3 architecture and optimizations work.
2. However, adversarial concurrency and lifecycle stress tests revealed three concrete defects directly inside the M3 Desktop scope:
   - Mutating shared `desktop_agent._confirmed_destructive = True` before `_run_matched_live_desktop` checks turn currency creates a TOCTOU safety leak: superseding the turn leaves `_confirmed_destructive = True`, bypassing `VerbalConfirmGate` on a subsequent unconfirmed destructive `run_goal` call (`[HIGH]`).
   - Placing `GLib.idle_add(self._attach_live_task_ui, ...)` outside `with self._task_seq_lock:` breaks FIFO task attachment ordering under concurrent callers, and missing destroy guards trigger `Gtk-CRITICAL` when in-flight async tasks finish after window destruction (`[MEDIUM]`).
   - `VirtualRedCursor.destroy()` lacking a `_destroyed` guard allows late background cursor events to resurrect a window and timers after destruction (`[LOW-MEDIUM]`).
3. Because Finding 1 violates `VerbalConfirmGate` safety invariants under a stale-turn race and Finding 2 violates the explicit `submit_live_prompt_off_gtk` FIFO ordering contract, M3 Desktop requires targeted fixes before approval.

---

## 3. Caveats

- Multi-monitor asymmetric offset coordinate mapping for pointer restore was reviewed by inspection (`get_desktop_size()` vs `get_screen_size()`) but not tested on physical multi-head hardware (single display `:0` / `wayland-0` active).
- `NCHIKO_LIVE_NOCA` (`TCHIKO_LIVE_NOCA=1`) is set in the host's default `env_store` environment; non-isolated ad-hoc runs observe `noca_experiment_enabled() == True` unless `env_store` is isolated (as `tests/conftest.py` already does).
- Remote Control (`tchiko/remote/service.py`) and M4 (`benchmarks/bench_live_mode_e2e.py`, `docs/LIVE_MODE_LATENCY_AUDIT.md`) were outside this M3 Desktop challenge scope, though all F12 RC E2E tests passed as part of the F01–F15 run.

---

## 4. Conclusion

**Verdict: `REQUEST_CHANGES`**

M3 Desktop Live Mode achieves sub-millisecond p95 dispatch (`0.94ms`), clean GDK/MainLoop pointer queries, `xdotool`-free `uinput` restore, and 100% pass across 145 unit and 208 F01–F15 E2E tests, **but** empirical adversarial stress-testing reproduced three fixable defects:
1. **`[HIGH]` `main.py:730-754, 1096-1098`**: Clear `desktop_agent._confirmed_destructive` on supersede (or pass confirmation scoped to the turn / `run_goal` instead of mutating shared state before thread execution) so a superseded confirmed destructive turn cannot leak confirmation to a later unconfirmed `run_goal`.
2. **`[MEDIUM]` `tchiko/assistant_window.py:1248-1297, 1621-1677`**: Move `GLib.idle_add(self._attach_live_task_ui, tid, cmd, bool(from_voice), ts)` inside `with self._task_seq_lock:` to preserve strict `tid` FIFO UI attachment ordering, and guard `_attach_live_task_ui` / `_on_response_complete` against destroyed window state.
3. **`[LOW-MEDIUM]` `tchiko/virtual_cursor.py:245-306, 420-433`**: Track `self._destroyed = True` in `VirtualRedCursor.destroy()` (ignoring subsequent `handle_cursor_event` / `_apply_event_on_main` / `_flash_reticle_on_main` calls, and cancelling timers synchronously if already on main thread).

---

## 5. Verification Method

Run from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. Reproduce all empirical stress findings before/after fix:
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3.py`
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_deep.py`
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_e2e_wire.py`
2. Regression suites:
   - `.venv/bin/python -m py_compile main.py tchiko/live_mode.py tchiko/desktop_agent.py tchiko/virtual_cursor.py tchiko/assistant_window.py`
   - `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_mode_speed.py tests/test_desktop_agent.py tests/test_gtk_responsiveness.py tests/test_noca_live.py -v --tb=short`
   - `.venv/bin/python -m pytest tests/e2e_live/ -k "not (f16 or t3_19 or t4_10)" -v --tb=short`
   - `sha256sum antigravity.yaml && .venv/bin/python main.py --validate-config` (`antigravity.yaml` must remain `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).

**Invalidation conditions**: Fix is confirmed when `/tmp/challenge_m3.py` (`test_2`, `test_3`, `test_4`) and `/tmp/challenge_m3_deep.py` (`test_6`) pass with zero FIFO inversions, zero `Gtk-CRITICAL` messages, zero post-destroy `VirtualRedCursor` resurrections, and `exit_code == 409` on the unconfirmed `run_goal` after superseded turn.
