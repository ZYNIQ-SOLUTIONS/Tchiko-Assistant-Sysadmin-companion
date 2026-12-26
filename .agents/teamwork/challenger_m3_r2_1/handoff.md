# Handoff Report — `challenger_m3_r2_1` (Hard Handoff)

**Verdict: `REQUEST_CHANGES`**

## 1. Observation

### Baseline, Regression & Integrity Verification (Verbatim Results)
1. **`py_compile`, config validation, and `antigravity.yaml` SHA-256**:
   ```
   .venv/bin/python -m py_compile main.py tchiko/assistant_window.py tchiko/virtual_cursor.py tests/test_live_direct_action.py tests/test_desktop_agent.py tests/test_gtk_responsiveness.py && .venv/bin/python main.py --validate-config && sha256sum antigravity.yaml
   ```
   Output:
   ```
   ✅ Configuration valid (/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/config/settings.json, version=2.0.0)
   57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml
   ```
   Exit code: `0`.
2. **Desktop Unit Suites**:
   ```
   .venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_mode_speed.py tests/test_desktop_agent.py tests/test_gtk_responsiveness.py tests/test_noca_live.py -v --tb=short
   ```
   Output: `151 passed, 6 subtests passed in 8.39s` (exit code `0`).
3. **M1/M2 Regression Suites**:
   ```
   .venv/bin/python -m pytest tests/test_antigravity_fast_execution.py tests/test_live_config.py tests/test_conversation.py tests/test_voice_engine.py -v --tb=short
   ```
   Output: `92 passed in 10.26s` (exit code `0`).
4. **Desktop E2E Suite (76 tests)** + **Repeated `test_t1_f11_02` / `test_t4_09` (3x + 6-process CPU load)**:
   ```
   .venv/bin/python -m pytest tests/e2e_live/ -k "f10 or f11 or (f13 and not f13_01) or f14 or f15 or t3_01 or t3_02 or t3_03 or t3_04 or t3_07 or t3_08 or t3_10 or t3_11 or t3_13 or t3_16 or t3_18 or t4_01 or t4_02 or t4_03 or t4_04 or t4_05 or t4_07 or t4_09" -v --tb=short
   ```
   Output: `76 passed, 146 deselected, 2 warnings in 20.88s` (exit code `0`).
   3x loop of `test_t1_f11_02` and `test_t4_09`: exit code `0` (`0.38s` and `0.42–0.91s`).
   Under 6-process CPU burn: `2 passed, 104 deselected in 1.13s` (exit code `0`).
5. **Re-run of Iteration 1 Challenger Scripts (`/tmp/challenge_m3.py`, `/tmp/challenge_m3_deep.py`)**:
   ```
   TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_deep.py
   ```
   Exit code: `0`:
   - `TEST 1`: MainLoop GDK pointer `(0.0, 0.0)` in `0.20–1.04ms`; no loop `None` in `0.01ms`.
   - `TEST 2`: `Is _attach_live_task_ui FIFO by tid? True (tids=[1, 2, 3, 4, 5, 6])`.
   - `TEST 3`: `Errors after destroy: []` (zero `Gtk-CRITICAL`).
   - `TEST 4`: `Immediately after vc.destroy() before idle pump: _win is None timers: None None`; `After late handle_cursor_event post-destroy: _win is None _visible= False ripple_tid= None`.
   - `TEST 5`: `Caller unblock ms: p50=1.234, p95=1.911, max=3.945`; `E2E -> process_prompt_async ms: p50=0.219, p95=0.482, max=1.304`.
   - `TEST 6`: `After superseded Turn 1, da._confirmed_destructive = False`.
   - `TEST 7`: `After 20 rapid start/stop cycles: active=False, preserve_pointer=False, warm_count=2`.
   - `TEST 8`: `uinput drag with preserve_system_pointer=True: Dragged to (1536, 864), dt=30.38ms, cur=(0.1, 0.2)`; headless 0 subprocess calls.

### New Iteration 2 Adversarial Stress Probe Results (`/tmp/challenge_m3_r2_probes.py`, `/tmp/challenge_m3_r2_extra.py`)

| Probe | Script | Observed Output | Status |
|---|---|---|---|
| `_StandbyDispatchPool` 120-turn burst + shutdown during slow task + `quit()`/restart | `challenge_m3_r2_probes.py` (`probe_1`) | `1A: 120 concurrent burst completed=120, idle_count=8`; `1B: Pool shutdown during slow task exited cleanly; post-shutdown submit ignored.`; `1C: App quit() + _on_live_mode_state restart recovered pool cleanly.` | PASS |
| `_StandbyDispatchPool.submit()` vs `shutdown()` concurrent race | `challenge_m3_r2_extra.py` (`extra_1`) | `Tasks that executed after concurrent submit/shutdown: count=22/30` | WARN (non-blocking shutdown) |
| **`T4-09` `completion_event` race vs `handover_sec=0.001` under 3ms jitter** | `challenge_m3_r2_probes.py` (`probe_2`) | `T4-09 race with 3ms pre-submit jitter: raced_failures=10/10` (`handover_sec=0.001` returns before `completion_event.clear()`) | **FAIL [MEDIUM]** |
| **Overlapping brief + silent voice turns: silent turn `<tchiko_response>` speech leak** | `challenge_m3_r2_probes.py` (`probe_3` `3A`) | `silent_leaked=['Nginx restarted silently.']` | **FAIL [HIGH]** |
| **Overlapping brief + silent voice turns: brief dropped by shared `_tchiko_response_spoken`** | `challenge_m3_r2_probes.py` (`probe_3` `3A-ii`) | `spoken2=['Nginx restarted.']` (brief for `"give me a brief on disk usage"` never spoken) | **FAIL [HIGH]** |
| **Overlapping brief + silent voice turns: brief double-spoken when silent turn resets `_tchiko_response_spoken`** | `challenge_m3_r2_probes.py` (`probe_3` `3B`) | `spoken3=['Disk is 42% full.', 'Summary for: give me a brief on disk usage']` | **FAIL [MEDIUM]** |
| **`_pending_brief_prompts` leak & stuck `_live_brief_requested=True` on error / destroyed window / dropped prompt** | `challenge_m3_r2_probes.py` (`3C`, `3C-ii`), `challenge_m3_r2_extra.py` (`extra_2`) | `3C: _pending_brief_prompts=['give me a brief on cpu'], _live_brief_requested=True`, `spoken4=['Should stay silent!']`; `3C-ii (real destroyed assistant_win): _pending_brief_prompts=['give me a brief on disk usage'], _live_brief_requested=True`; `extra_2: len(_pending_brief_prompts)=50, _live_brief_requested=True` | **FAIL [HIGH]** |
| Overlapping non-voice prompt + brief + silent completion (non-overlapping `_tchiko_response_spoken`) | `challenge_m3_r2_probes.py` (`probe_3` `3D`) | `spoken5=['Summary for: give me a brief on disk usage']`, `_live_brief_requested=False` | PASS |
| Superseded confirmed matched desktop turn + `_settle_covered_early_start` retry + `run_goal` exception | `challenge_m3_r2_probes.py` (`probe_4`) | `PROBE 4 PASSED: _confirmed_destructive stayed False across early-start supersede and run_goal exception.` (`exit_code == 409`) | PASS |
| 30-thread `submit_live_prompt_off_gtk` FIFO + 20-thread concurrent `destroy()` interleaving | `challenge_m3_r2_probes.py` (`probe_5`) | `5A: 30-thread FIFO attach verified (1..30 strictly monotonic)`; `5B: Concurrent submit_live_prompt_off_gtk + destroy() completed with 0 Python errors.` | PASS |
| Mixing `submit_live_prompt_off_gtk` (background) and `submit_inline_prompt` (main thread) | `challenge_m3_r2_extra.py` (`extra_3`) | `Active tasks insertion order (tid, prompt): [(2, 'inline-2'), (1, 'voice-1')]` | WARN (mixed-path order) |
| `VirtualRedCursor` 4-thread concurrent event flood + main/bg `destroy()` | `challenge_m3_r2_probes.py` (`probe_6`) | `PROBE 6 PASSED: 4-thread flood + main/bg destroy() left _win=None, all timers=None, 0 errors.` | PASS |

### Exact Source Locations of Reproduced Iteration 2 Defects
1. **`main.py:1013-1025, 1287-1365`** (`_dispatch_live_prompt_to_agent`, `_on_tchiko_response_ready`, `_on_agent_response_done`):
   - `_pending_brief_prompts` is appended at lines 1018 *before* dispatch without any lock or rollback on `submit_live_prompt_off_gtk` early-return (`assistant_win._destroyed == True` at `tchiko/assistant_window.py:1316,1323`), exception, or dropped turn.
   - `_live_brief_requested` (`main.py:1019, 1293, 1328`) is a single app-wide boolean (`bool(pending_briefs)`), so while any brief turn is pending, any concurrent silent voice turn emitting `<tchiko_response>` passes `brief_active` in `_on_tchiko_response_ready` and speaks despite `silent_actions=True`.
   - `_tchiko_response_spoken` (`main.py:1024, 1301, 1342-1344`) is also a single app-wide boolean: a concurrent silent turn's `<tchiko_response>` sets it `True` (causing an in-flight brief turn to skip speaking at line 1342), or a new silent dispatch resets it `False` (causing an already-spoken brief turn to speak a second time in `_on_agent_response_done`).
2. **`main.py:237-253, 853`** (`_StandbyDispatchPool.submit`):
   - `handover_sec=0.001` only waits `1ms` for worker startup/execution; if pre-dispatch work before `submit_inline_prompt` (`completion_event.clear()`) exceeds `1ms` (`3ms` in `probe_2`), `submit()` returns while `completion_event` is still set from the prior turn (`10/10` race failures in `probe_2`).
   - Additionally, `submit()` pops `w` under `self._lock` and releases `self._lock` before `w.event.set()`, allowing tasks popped right before `shutdown()` to still execute after `shutdown()` returns (`22/30` in `extra_1`).

---

## 2. Logic Chain

1. Re-running `/tmp/challenge_m3.py`, `/tmp/challenge_m3_deep.py`, `probe_4`, `probe_5`, `probe_6`, 151 Desktop unit tests, 92 M1/M2 regressions, and 76 Desktop E2E tests empirically confirms that all 3 Milestone M3 Gate Iteration 1 defects (`_confirmed_destructive` supersede leak, `submit_live_prompt_off_gtk` FIFO/destroy crash, `VirtualRedCursor` post-destroy resurrection) are fixed and `<5ms` p95 dispatch holds (`0.482ms` E2E / `1.911ms` caller with `50ms` slow mock; `test_t1_f11_02` passes 3/3 + under CPU load).
2. However, `worker_m3_r2`'s new `_pending_brief_prompts` + global `_live_brief_requested` / `_tchiko_response_spoken` mechanism in `main.py` shares mutable global booleans across concurrent turns and inserts into `_pending_brief_prompts` without guaranteed cleanup. Empirical stress probes (`probe_3`, `extra_2`) directly reproduced silent-turn speech leaks (`3A`), dropped briefs (`3A-ii`), double-spoken briefs (`3B`), and permanent `_pending_brief_prompts` memory leaks + stuck `_live_brief_requested=True` (`3C`, `3C-ii`, `extra_2`).
3. Furthermore, `_StandbyDispatchPool.submit(handover_sec=0.001)` (`main.py:251-252`) relies on a `1ms` wall-clock handover window for synchronous test-harness completion-event clearing (`T4-09`), which fails `10/10` times under `3ms` pre-submit jitter (`probe_2`).
4. Because the `_pending_brief_prompts` / `_tchiko_response_spoken` defects violate R3/R4 silent-mode & brief-preservation invariants under concurrent turns or destroyed-window/error paths, Iteration 2 cannot be approved yet.

---

## 3. Caveats

- All 76 Desktop E2E tests (including `test_t1_f11_02` and `test_t4_09`) passed under normal conditions and under 6-process CPU load when pre-submit jitter was `<1ms`; `probe_2` specifically injected `3ms` pre-submit jitter to expose the `handover_sec=0.001` boundary.
- Repository working tree remained untouched by this challenger (`antigravity.yaml` SHA-256 verified unchanged at `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`); all new stress probes were written solely in `/tmp/`.

---

## 4. Conclusion

**Verdict: `REQUEST_CHANGES`**

Iteration 1 fixes are verified solid, **but** `worker_m3_r2` must address the newly introduced concurrency/leak defects before M3 Desktop sign-off:
1. **`[HIGH]` `main.py:1013-1025, 1287-1365`**: Replace shared global `_live_brief_requested` / `_tchiko_response_spoken` / unguarded `_pending_brief_prompts` list with turn/task-scoped brief & spoken tracking (or bind `brief_requested` / `spoken` per dispatched task callback/token, guard mutations with a lock, and clean up / roll back in `try/except` or when `assistant_win._destroyed` is True).
2. **`[MEDIUM]` `main.py:237-264`**: Harden `_StandbyDispatchPool` against `submit()`/`shutdown()` races (check `_closed` / track active workers) and avoid relying on a tight `handover_sec=0.001` wall-clock timeout for handover correctness (e.g., wait on a lightweight `dispatched` handover event set right before blocking engine work, or ensure `submit_inline_prompt` / `submit_live_prompt_off_gtk` sets/clears synchronously before returning handover).

---

## 5. Verification Method

Run from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. Reproduce Iteration 2 stress probes:
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r2_probes.py`
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r2_extra.py`
2. Re-verify Iteration 1 repros & regression suites:
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3.py && TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_deep.py`
   - `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_mode_speed.py tests/test_desktop_agent.py tests/test_gtk_responsiveness.py tests/test_noca_live.py -v --tb=short`
   - `.venv/bin/python -m pytest tests/e2e_live/ -k "f10 or f11 or (f13 and not f13_01) or f14 or f15 or t3_01 or t3_02 or t3_03 or t3_04 or t3_07 or t3_08 or t3_10 or t3_11 or t3_13 or t3_16 or t3_18 or t4_01 or t4_02 or t4_03 or t4_04 or t4_05 or t4_07 or t4_09" -v --tb=short`
   - `sha256sum antigravity.yaml` (must equal `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).

**Invalidation conditions**: Fix is confirmed when `probe_3` shows `silent_leaked=[]`, `spoken2` speaks the requested brief once, `spoken3` speaks the brief once (no double-speak), `3C` & `3C-ii` & `extra_2` show `_pending_brief_prompts=[]` and `_live_brief_requested=False` after failed/destroyed/dropped dispatch, and `probe_2` has `raced_failures=0/10` while keeping `test_t1_f11_02` `<5ms` p95.
