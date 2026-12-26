# Handoff Report — `explorer_m3_r11_1` (Hard Handoff)

**Summary**: `submit_handover` (`main.py:325-343, 1085-1098`) was introduced in M3 R3 to absorb pre-submit jitter (such as the 3ms `set_agent_busy` sleep in `tests/test_live_direct_action.py:702-725` and `Probe 2`) before `submit_inline_prompt` clears `completion_event` (`test_t4_09`). Empirical profiling (`task-94`, `task-106`, `task-121`) proves that **both** (a) synchronous `pre_event.wait(0.02)` (`3.608ms–15.374ms` caller wakeup stalls) **and** (b) pure `pre_timeout_sec=0.0, handover_sec=0.0` (which still fails `test_t1_f11_02` at `6.455ms` on worker wakeup jitter AND breaks `tests/test_live_direct_action.py:702-725` / `Probe 2`) are insufficient alone — the exact fix in `main.py:1082-1099` executes the non-blocking `GLib.idle_add` (`submit_inline_prompt`) branch inline when `not has_early`, `assistant_win is not None`, `not callable(off_gtk_submit)`, and `silent_actions_enabled(self.config.data)`, while dispatching all other branches via `_ensure_direct_dispatch_pool(prewarm=4).submit(..., handover_sec=0.0)` and keeping `_StandbyDispatchPool.submit_handover` intact for direct callers/probes.

---

## 1. Observation

### 1.1 `main.py` Dispatch & Routing Architecture
1. **`_StandbyWorker` & `_StandbyDispatchPool` (`main.py:228-363`)**:
   - `_dispatch(fn, args, kwargs, skip_events=())` (`298-316`) acquires `self._lock`, rejects if `self._closed`, pops from `self._idle` or spawns `_StandbyWorker`, tracks it in `self._in_flight`, clears `w.done`, assigns `fn`/`args`/`kwargs`/`skip_events`, and calls `w.event.set()`.
   - `submit(fn, *args, handover_sec=0.001, **kwargs)` (`318-323`) calls `_dispatch(...)` and waits `w.done.wait(timeout=handover_sec)` only when `handover_sec > 0.0`.
   - `submit_handover(fn, *args, pre_event, handover_event, pre_timeout_sec=0.02, handover_sec=0.001, **kwargs)` (`325-343`) passes `skip_events=(pre_event, handover_event)` and synchronously executes `pre_event.wait(timeout=0.02)` + `handover_event.wait(timeout=0.001)` on the caller thread.
   - `shutdown()` (`345-362`) sets `self._closed = True` under `self._lock`, wakes all `_idle` workers with `fn=None` to exit, and joins `_in_flight` up to a `0.05s` deadline.
2. **Callers of `submit_handover` across repo & `/tmp/`**:
   - Production codebase: **only** `main.py:325` (definition) and `main.py:1085` (inside `_route_voice_transcript`). Zero callers in `tchiko/` or `tests/`.
   - `/tmp/` probes: `/tmp/challenge_m3_r3_probes.py:132, 183, 189, 207` (`Probe R3-1 1A, 1C, 1D`) and `/tmp/challenge_m3_r5_pool_and_guardrails.py:70, 119, 169` (`Probe 1A, 1B, 1C`) call `pool.submit_handover(...)` directly to stress-test `_StandbyDispatchPool`.
3. **`_on_voice_transcript` & `_route_voice_transcript` (`main.py:955-1099`)**:
   - `_on_voice_transcript` (`955-975`) holds `self._voice_transcript_guard()` (`_voice_transcript_lock`) and `voice_engine._live_session_lock` across `_route_voice_transcript(transcript, utterance_gen)`.
   - Inside `_route_voice_transcript` (`977-1099`):
     - Handles instant voice controls (`990-1003`), `upgrade` guardrails/confirm/correction/reticle/timer (`1006-1043`), cancels active voice stream & speech (`1046-1047`), bumps `turn_id = self._bump_live_voice_turn()` (`1051`), and routes `matched_live_desktop_command` (`1053-1078`).
     - At `1082-1099`, if `should_use_direct_live_fast_path(self.config.data, transcript)` is `True`, it calls `self._ensure_direct_dispatch_pool(prewarm=4).submit_handover(self._dispatch_live_prompt_to_agent, transcript, turn_id, turn_gen, pre_event=pre_ev, handover_event=done_ev, pre_timeout_sec=0.02, handover_sec=0.001, live_direct=True, speak_done_override=False, _pre_dispatch_event=pre_ev, _handover_event=done_ev)`.
4. **`_dispatch_live_prompt_to_agent` (`main.py:1283-1655`)**:
   - `1296-1303`: Rejects blank transcript, `_quitting`, stale `turn_id` (`not self._live_turn_is_current(turn_id)`), or `live_mode.is_active is False`.
   - `1304-1345`: Checks `upgrade_rt.early` (`has_early = early is not None and (not hasattr(early, "_fired_plan") or getattr(early, "_fired_plan", None) is not None or getattr(early, "_in_flight_key", ""))`). If `has_early` and `early.covers(transcript)`, calls `_settle_covered_early_start` which calls `upgrade.early.wait_for_runner()` (blocking!).
   - `1347-1358`: Checks `assistant_win._destroyed`, then calls `_register_voice_turn_brief_state(turn_id=turn_id, prompt=transcript, brief_requested=bool(speak_done_override), require_active=True)`.
   - `1398-1406`: Re-checks abort under `_get_brief_state_lock()`, then calls `self.voice_engine.set_agent_busy(True)`.
   - `1408-1479`: If `silent_actions_enabled(self.config.data)` is `True` and `speak_done_override` is `False`, `speak_ack` and `speak_done` are both `False`, skipping lines `1413-1479` completely.
   - `1508-1593`: Signals `_pre_dispatch_event.set()`, then takes one of 3 mutually exclusive dispatch branches:
     1. `callable(off_gtk_submit)` (`assistant_win.submit_live_prompt_off_gtk`, `1511-1556`): used in real `TchikoAssistantWindow` (`tchiko/assistant_window.py:1419-1525`), `TEST 5` (`/tmp/challenge_m3_deep.py`), and `Probe R3-1 1B` (`submit_live_prompt_off_gtk = lambda: time.sleep(0.5)`).
     2. `elif assistant_win is not None:` (`1557-1574`): calls `self.GLib.idle_add(_run_inline_idle)` which invokes `assistant_win.submit_inline_prompt(transcript, True)`. Used by `desktop_live_harness` (`tests/e2e_live/conftest.py:962, 1001`), `test_t1_f11_02`, `test_t1_f11_06`, `test_t4_09`, `tests/test_live_direct_action.py:708-725`, and `Probe 2` (`/tmp/challenge_m3_r2_probes.py:185-217`).
     3. `else:` (`1575-1593`): calls `self.engine.process_prompt_async(...)` directly (`assistant_win is None`).
   - `1598-1599`: Sets `_handover_event.set()` in `finally:`.
   - `1603-1649`: Calls `upgrade_rt.speech_timer.mark_planner()`, and either runs `speak_ack` (`ack_cancel.wait(timeout=0.18)`) or `self.ghost_win.show_speech_bubble(...)`.

### 1.2 Why `submit_handover` Was Introduced vs Why Both Current & Naive-Zero-Wait Fail
1. **Origin (`worker_m3_r3_desktop/handoff.md:10, 56`; `tests/test_live_direct_action.py:702-725`; `/tmp/challenge_m3_r2_probes.py:180-217`)**:
   - In `test_t4_09` (`tests/e2e_live/test_tier4_scenarios.py:310-313`), `Probe 2` (`r2_probes.py:180-217`), and `test_standby_dispatch_pool_shutdown_race_and_handover_under_pre_submit_jitter` (`tests/test_live_direct_action.py:702-725`), the caller runs:
     ```python
     for idx, cmd in enumerate(("check kernel logs", "check memory pressure"), start=1):
         app._on_voice_transcript(cmd, utterance_gen=idx)
         self.assertTrue(completion_event.wait(timeout=2.0))
     ```
   - `completion_event.clear()` is called **inside** `assistant_win.submit_inline_prompt` (`conftest.py:972`; `test_live_direct_action.py:709`), AFTER `voice_engine.set_agent_busy(True)` (`main.py:1406`).
   - `tests/test_live_direct_action.py:719` explicitly sets `app.voice_engine.set_agent_busy = lambda _b: time.sleep(0.003)` (3ms sleep on the worker thread before `submit_inline_prompt`). If `_on_voice_transcript` returns before `submit_inline_prompt` runs, `idx=2` sees `completion_event` still `True` from `idx=1` and fails `assertEqual(prompts_seen, ["check kernel logs", "check memory pressure"])`.
2. **Empirical Phase Profiling of `tests/e2e_live -k "f10 or f11"` & `"f10 or f11 or f12 or f13 or f14"`**:
   - **`task-78`** (3 in-process F10–F14 runs): `active_threads` grew `132 -> 254 -> 338` (leaked `tchiko-voice-direct`, `tchiko-brain-scheduler`, `tchiko-live-arm` because `desktop_live_harness` teardown at `conftest.py:1074-1082` does not shut down `app._direct_dispatch_pool` or `engine.brain`); every `>1ms` `_route_voice_transcript` spike occurred inside `submit_handover` (`11.447ms` in Run 2, `9.833ms` in Run 3).
   - **`task-106`** (phase timing on F10–F11, Run 1 **FAILED** `test_t1_f11_02` with `p95 = 5.310ms`):
     - `{'tot': 3.744, 'wake': 0.104, 'before_preset': 0.026, 'after_preset_wake_caller': 3.608, 'hand_wait': 0.002, 'fn_total': 0.025}`
     - `{'tot': 5.367, 'wake': 5.117, 'before_preset': 0.031, 'after_preset_wake_caller': 0.211, 'hand_wait': 0.001, 'fn_total': 0.03}`
     - `{'tot': 5.267, 'wake': 0.006, 'before_preset': 0.013, 'after_preset_wake_caller': 5.243, 'hand_wait': 0.001, 'fn_total': 0.012}`
     - `{'tot': 6.031, 'wake': 5.929, 'before_preset': 0.014, 'after_preset_wake_caller': 0.082, 'hand_wait': 0.002, 'fn_total': 0.013}`
     - Run 2 also had `{'tot': 5.932, 'wake': 0.005, 'after_preset_wake_caller': 5.910, 'fn_total': 0.012}`.
   - **`task-121`** (5 consecutive F10–F14 runs with `submit_handover` forced to `pre_timeout_sec=0.0, handover_sec=0.0`):
     - **Run 1 FAILED** `test_t1_f11_02_dispatch_latency_under_5ms_p95` with **`6.455ms`** (Runs 2–5 passed).
     - Reason: `test_t1_f11_02` (`tests/e2e_live/test_tier1_features.py:1339-1342`) measures from before `_on_voice_transcript` until `dispatched.wait(1.0)` (set inside `submit_inline_prompt` on the worker thread), so even with zero `submit_handover` wait, cross-thread `wake` spikes (`5.117ms`, `5.929ms`, `10.05ms`, `15.279ms` observed in `task-94`/`task-106`) still cause ~20% `test_t1_f11_02` failures.

### 1.3 Other Concurrency & Probe Invariants Verified
- **`Probe 6A`, `Probe 6B`, `Probe 6C`** (`/tmp/challenge_m3_r10_edge.py` + `tests/test_live_direct_action.py:3268-3302`): live inside `_on_tchiko_response_ready`, `_on_agent_response_done`, and `tchiko/assistant_window.py`; completely independent of `submit_handover`, except they rely on `_voice_turns` registration via `_register_voice_turn_brief_state` and `_active_voice_stream` / `_live_voice_turn` / `_voice_stream_cancel_epoch`.
- **`Probe 3` & `Probe 4` (`/tmp/challenge_m3_r7_edge.py:397-572`)**:
  - `Probe 3` calls `_dispatch_live_prompt_to_agent` directly from a test thread and hooks `_register_voice_turn_brief_state`, `silent_actions_enabled`, and `submit_live_prompt_off_gtk` to block and test `_on_live_mode_state("off")` cleanup.
  - `Probe 4` hooks `_register_voice_turn_brief_state` to block `turn_id == 1` (`"give me a brief on disk usage"`, which has `should_use_direct_live_fast_path == False` and routes via `tchiko-voice-router`), then calls `_on_voice_transcript("give me a brief on cpu usage", 2)`.
- **`Probe 5` (`/tmp/challenge_m3_r7_edge.py:658`)**: verifies `app._direct_dispatch_pool._closed is True` after `quit()`.
- **`Probe R3-1 1B` (`/tmp/challenge_m3_r3_probes.py:158`) & `TEST 5` (`/tmp/challenge_m3_deep.py:69-75`)**:
  - `Probe R3-1 1B` mocks `submit_live_prompt_off_gtk = lambda *_a, **_k: time.sleep(0.5)` and asserts `<5ms` caller return.
  - `TEST 5` uses real `TchikoAssistantWindow` (`callable(off_gtk_submit) == True`) with `engine.process_prompt_async` sleeping `50ms` and asserts both `Caller unblock ms p95 < 5.0` and `E2E -> process_prompt_async ms p95 < 5.0`.
- **`MagicMock` safety**: an unconstrained `MagicMock` `assistant_win` has a callable `submit_live_prompt_off_gtk` child attribute (`callable(...) == True`), whereas `desktop_live_harness`, `tests/test_live_direct_action.py`, and `Probe 2` use `SimpleNamespace` (or `del attr`) where `getattr(assistant_win, "submit_live_prompt_off_gtk", None)` is `None`.

---

## 2. Logic Chain

1. **Observation 1.1 + 1.2** shows that `_StandbyDispatchPool.submit_handover(..., pre_timeout_sec=0.02, handover_sec=0.001)` forces two synchronous OS thread context-switches (`MainThread -> tchiko-voice-direct -> MainThread`) on every fast-path utterance, causing `3.6ms–17.6ms` caller stalls (`after_preset_wake_caller`) even when `_dispatch_live_prompt_to_agent` completes in `0.012ms–0.050ms`.
2. **Observation 1.2 (`task-121` & `tests/test_live_direct_action.py:702-725`)** proves that merely passing `pre_timeout_sec=0.0, handover_sec=0.0` (or replacing `submit_handover` with `submit(..., handover_sec=0.0)`) is **both insufficient and regression-inducing**:
   - **Insufficient**: `test_t1_f11_02` waits for `dispatched.wait(1.0)` (set in `submit_inline_prompt`), so dispatching Branch 2 (`GLib.idle_add(_run_inline_idle)`) via `_StandbyDispatchPool` still suffers `5.1ms–15.3ms` OS worker wakeup latency under suite thread contention (`6.455ms` failure in `task-121` Run 1).
   - **Regression-inducing**: `tests/test_live_direct_action.py:702-725` and `Probe 2` sleep `3ms` inside `set_agent_busy` before `submit_inline_prompt` clears `completion_event`, so returning before `submit_inline_prompt` executes fails `prompts_seen` 100% of the time and re-opens the `test_t4_09` race.
3. **Observation 1.1(4) + 1.3** shows that Branch 2 (`assistant_win is not None` and `not callable(off_gtk_submit)`) ONLY executes fast, non-blocking `GLib.idle_add(_run_inline_idle)` (queuing an idle callback in real GTK, or spawning `engine.process_prompt_async` in `desktop_live_harness`/`test_t1_f11_06`/`test_t4_09`) whenever `not has_early` and `silent_actions_enabled(self.config.data)` (`speak_ack=False`, `speak_done=False`, zero `ack_cancel.wait(0.18)` and zero `early.wait_for_runner()`).
4. **Therefore**, dispatching Branch 2 inline on the caller thread under `(not has_early and assistant_win is not None and not callable(off_gtk_submit) and silent_actions_enabled(self.config.data))`, while dispatching all other direct fast-path invocations (`has_early`, `callable(off_gtk_submit)`, `assistant_win is None`, or non-silent) via `self._ensure_direct_dispatch_pool(prewarm=4).submit(..., handover_sec=0.0)`:
   - Eliminates both OS wakeup hops on `test_t1_f11_02` (`~0.05ms` p95 deterministic, zero thread wakeup jitter),
   - Keeps `test_t1_f11_06` and production `_on_voice_transcript` `<1ms` p95 (`Probe R3-1 1B` and `TEST 5` offloaded via `submit(..., handover_sec=0.0)`),
   - Executes `set_agent_busy` + `submit_inline_prompt` (`completion_event.clear()`) synchronously before `_on_voice_transcript` returns for `test_live_direct_action.py:702-725`, `Probe 2`, and `test_t4_09` (`0/10` races),
   - Preserves `_StandbyDispatchPool.submit_handover` and `_pre_dispatch_event`/`_handover_event` kwargs for all direct unit/probe callers (`Probe R3-1`, `Probe 1` r5), and leaves `Probe 6A/6B/6C` and `_voice_turns` invariants untouched.

---

## 3. Caveats

- Read-only investigation: zero repository files or `antigravity.yaml` were modified (all diagnostic runs in `task-78`, `task-94`, `task-106`, `task-121` used transient in-memory `python -c` wrappers).
- In `Branch 2` inline mode, `app.voice_engine.set_agent_busy` and `GLib.idle_add` (and in test harnesses, `submit_inline_prompt`) run while `_voice_transcript_lock` and `_live_session_lock` are held. In production, `TchikoAssistantWindow` defines `submit_live_prompt_off_gtk`, so production always takes Branch 1 (`_StandbyDispatchPool.submit(..., handover_sec=0.0)`). In `desktop_live_harness` and unit tests, `set_agent_busy` and `submit_inline_prompt` do not acquire `_voice_transcript_lock` or `_live_session_lock`.
- `desktop_live_harness` teardown (`tests/e2e_live/conftest.py:1074-1082`) still leaves `app._direct_dispatch_pool` and `engine.brain` scheduler threads running across tests (because `tests/e2e_live/conftest.py` is outside M3 exclusive write ownership). The proposed `main.py` fix passes `test_t1_f11_02` deterministically even with those leaked threads because Branch 2 requires zero worker thread wakeup.
- `tests/test_live_direct_action.py:702-725` (`test_standby_dispatch_pool_shutdown_race_and_handover_under_pre_submit_jitter`) deliberately injects `time.sleep(0.003)` into `set_agent_busy`; with inline Branch 2 it passes 100% cleanly (`~3ms` for that mocked sleep only), and in real runs `set_agent_busy` takes `<0.001ms`.

---

## 4. Conclusion

**Exact Fix Strategy (`main.py:1080-1099` only)** — Replace the blocking `submit_handover` call in `_route_voice_transcript` with a fast-inline-or-zero-wait-pool dispatch, while keeping `_StandbyDispatchPool.submit_handover` (`main.py:325-343`) and `_dispatch_live_prompt_to_agent`'s `_pre_dispatch_event`/`_handover_event` parameters (`main.py:1291-1292`) intact for probe/unit backwards compatibility:

```python
        # main.py:1080-1099 (inside _route_voice_transcript)
        # Default Live Mode fast path: dispatch unmatched spoken commands straight to Antigravity
        # with zero classifier or NOCA overhead unless user asked for a brief/chat or opted into NOCA.
        if should_use_direct_live_fast_path(self.config.data, transcript):
            upgrade_rt = getattr(getattr(self, "live_mode", None), "upgrade", None)
            early = getattr(upgrade_rt, "early", None) if upgrade_rt is not None else None
            has_early = bool(
                early is not None
                and (
                    not hasattr(early, "_fired_plan")
                    or getattr(early, "_fired_plan", None) is not None
                    or getattr(early, "_in_flight_key", "")
                )
            )
            assistant_win = getattr(self, "assistant_win", None)
            off_gtk_submit = (
                getattr(assistant_win, "submit_live_prompt_off_gtk", None)
                if assistant_win is not None
                else None
            )
            pool = self._ensure_direct_dispatch_pool(prewarm=4)
            if (
                not has_early
                and assistant_win is not None
                and not callable(off_gtk_submit)
                and silent_actions_enabled(self.config.data)
            ):
                self._dispatch_live_prompt_to_agent(
                    transcript,
                    turn_id,
                    turn_gen,
                    live_direct=True,
                    speak_done_override=False,
                )
                return
            pool.submit(
                self._dispatch_live_prompt_to_agent,
                transcript,
                turn_id,
                turn_gen,
                handover_sec=0.0,
                live_direct=True,
                speak_done_override=False,
            )
            return
```

*(Note: keeping `pool = self._ensure_direct_dispatch_pool(prewarm=4)` before the `if` ensures `app._direct_dispatch_pool` is initialized even if `_on_voice_transcript` is called directly without `_on_live_mode_state` first, preserving `Probe 5` (`app._direct_dispatch_pool._closed`) and `test_live_direct_action.py` `finally:` pool cleanup invariants at zero marginal cost after initial prewarm.)*

---

## 5. Verification Method

After applying the snippet above to `main.py:1080-1099`, run sequentially from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. Compile & lint:
   `.venv/bin/python -m py_compile main.py && ruff check main.py`
2. All `/tmp/` probes (including `Probe 2`, `Probe R3-1`, `Probe 1` r5, `Probe 1-7` r7, `Probe 6A/6B/6C` r8/r10, `TEST 5` deep, RC parity):
   ```bash
   for s in /tmp/challenge_m3_deep.py /tmp/challenge_m3_r2_probes.py /tmp/challenge_m3_r3_probes.py /tmp/challenge_m3_r5_pool_and_guardrails.py /tmp/challenge_m3_r5_concurrency.py /tmp/challenge_m3_r6_edge.py /tmp/challenge_m3_r7_edge.py /tmp/challenge_m3_r8_edge.py /tmp/challenge_m3_r10_edge.py /tmp/challenge_m3_r10_rc.py; do
     TCHIKO_LIVE_NOCA=0 .venv/bin/python "$s" || exit 1
   done
   ```
3. Unit suites (specifically verifying `test_standby_dispatch_pool_shutdown_race_and_handover_under_pre_submit_jitter`, `test_real_engine_interleaved_brief_and_silent_both_orders`, `test_probe_6c`, `test_active_turn_none_does_not_hijack_newer_turn_stream`):
   `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_remote_live_fast_path.py tests/test_desktop_agent.py tests/test_gtk_responsiveness.py tests/test_live_mode_speed.py tests/test_noca_live.py -v --tb=short`
4. 3x consecutive F10–F14 E2E stress gate (must pass `60 passed` x 3 with `test_t1_f11_02` and `test_t1_f11_06` `<5ms` on every run) + `test_t4_09`:
   ```bash
   for run in 1 2 3; do
     .venv/bin/python -m pytest tests/e2e_live -k "f10 or f11 or f12 or f13 or f14 or t4_09" -v --tb=short || exit 1
   done
   ```
5. Config & `antigravity.yaml` integrity:
   `ls -la config/ | grep -E '\.tmp$'` (empty) and `sha256sum antigravity.yaml` (`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).

**Invalidation conditions**: Any failure in `test_t1_f11_02`, `test_t1_f11_06`, `test_t4_09`, `test_standby_dispatch_pool_shutdown_race_and_handover_under_pre_submit_jitter`, `Probe 2`, `Probe R3-1`, or `Probe 6A/6B/6C`, or any increase in `antigravity.yaml` diff / `.tmp` leakage invalidates the fix.
