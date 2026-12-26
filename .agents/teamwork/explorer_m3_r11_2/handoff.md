# Handoff Report — `explorer_m3_r11_2` (Hard Handoff)

**Core Finding**: The intermittent `>5ms` p95 failures in `test_t1_f11_02` and transient `test_t1_f11_06` spikes are caused by **two compounding defects**: (1) **`desktop_live_harness` + `TchikoAgentEngine.shutdown()` leak 131 daemon threads across F10–F14** (`72` `tchiko-voice-direct`, `39` `tchiko-brain-scheduler`, `18` `tchiko-live-arm`), saturating the GIL/scheduler during later tests, and (2) **`main.py:1085-1098` `submit_handover(..., pre_timeout_sec=0.02, handover_sec=0.001)` allows up to `21ms` of caller blocking** on `pre_event.wait(0.02)`. Crucially, **`tests/test_live_direct_action.py:702-730` relies on `submit_handover` waiting through `3ms` pre-submit jitter** before `completion_event.clear()`, so blindly setting `pre_timeout_sec=0.0, handover_sec=0.0` would break that unit test.

---

## 1. Observation

### 1.1 E2E F11 Latency Assertions (`tests/e2e_live/test_tier1_features.py`)
1. `test_t1_f11_02_dispatch_latency_under_5ms_p95` (`tests/e2e_live/test_tier1_features.py:1324-1350`):
   - Calls `h.live_mode.start()`, overrides `h.assistant_win.submit_inline_prompt = _timed_submit` (which only calls `dispatched.set()`), and runs 40 iterations measuring `t0 = time.perf_counter()` → `h.app._on_voice_transcript(...)` → `dispatched.wait(timeout=1.0)` → `latencies_ms.append(...)`, asserting `p95 < 5.0` (`line 1348`).
   - Note: `dispatched.wait()` measures **end-to-end worker wakeup + handover** through `_StandbyDispatchPool` to `assistant_win.submit_inline_prompt` (`main.py:1568`), NOT merely the return time of `_on_voice_transcript`.
2. `test_t1_f11_06_on_voice_transcript_returns_without_blocking_gtk_thread` (`tests/e2e_live/test_tier1_features.py:1429-1440`):
   - Calls `h.live_mode.start()`, sets `h.fake_agy.delay_per_turn = 0.25`, and measures `t0` → `h.app._on_voice_transcript(...)` return time, asserting `elapsed_ms < 5.0` (`line 1438`).

### 1.2 `desktop_live_harness` Setup/Teardown & Empirical Thread-Leak Measurement
1. `desktop_live_harness` (`tests/e2e_live/conftest.py:896-1083`):
   - Setup (`conftest.py:922`): instantiates `engine = TchikoAgentEngine(cfg, toolkit, experiences_dir=tmp_path / "experiences")`. Inside `TchikoAgentEngine.__init__` (`tchiko/agent_engine.py:167-202`):
     - `self.brain = AdaptiveBrain(...)` (`line 167`), whose defaults (`tchiko/brain.py:54-59`) point to `PROJECT_ROOT / "config" / ...` (NOT patched by `isolated_tchiko_env` at `conftest.py:108-183`).
     - `threading.Thread(target=self._machine_profile, daemon=True).start()` (`line 200`).
     - `self.brain.start_scheduler(initial_delay_sec=1.5)` (`line 202`) → spawns `tchiko-brain-scheduler` (`tchiko/brain.py:462-467`), which wakes up after `1.5s` and runs `self.consolidate(reason="startup")` (`tchiko/brain.py:445-449, 1416-1495`).
   - Setup (`conftest.py:926-942`): stubs `engine.desktop_agent._controller.*` (`FakeUInput`, `ensure_ready`, `_query_pointer_norm`, `_restore_pointer_silent`), **but does NOT stub `engine.desktop_agent.arm_live_vision` or `disarm_live_vision`**.
     - Grep across `tests/e2e_live/` (`arm_live_vision|screen_stream|is_vision_active|vision_active|LiveScreenStream`) confirmed **zero** tests expect `desktop_live_harness` to hit real `LiveScreenStream.start()`.
     - When `h.live_mode.start()` runs, `tchiko/live_mode.py:394` spawns `tchiko-live-arm` calling `self.desktop_agent.arm_live_vision()` → `LiveScreenStream.start(timeout_sec=20.0)` (`tchiko/screen_stream.py:149-320`), which runs `Gst.init(None)` and D-Bus `org.freedesktop.portal.ScreenCast` (`portal_response` loop up to `20.0s` at `tchiko/screen_stream.py:189-202`). `live_mode.stop()` (`tchiko/live_mode.py:489`) calls `disarm_live_vision()` (`screen_stream.stop()`), which cannot interrupt an in-flight `_portal_call` wait.
   - Setup (`conftest.py:952-962`): constructs `app = TchikoApplication.__new__(TchikoApplication)` without calling `app.quit()`. Calling `live_mode.start()` triggers `app._on_live_mode_state` → `self._ensure_direct_dispatch_pool(prewarm=4)` (`main.py:878`), and `_route_voice_transcript` also calls `self._ensure_direct_dispatch_pool(prewarm=4)` (`main.py:1085`), spawning 4 `tchiko-voice-direct` standby threads (`main.py:242, 287-296`).
   - Teardown (`conftest.py:1074-1083`):
     ```python
     finally:
         try:
             live_mode.stop()
         except Exception:
             pass
         try:
             engine.shutdown()
         except Exception:
             pass
     ```
     - Does **not** call `app._direct_dispatch_pool.shutdown()`.
     - Does **not** call `engine.brain.stop_scheduler()` (and `TchikoAgentEngine.shutdown()` at `tchiko/agent_engine.py:307-316` only calls `self._warm_agy.shutdown()` and `self._warm_sdk.shutdown()`, omitting `self.brain.stop_scheduler()` and `self.desktop_agent.shutdown()`).
     - Does **not** call `engine.desktop_agent.shutdown()`, wait for `engine.active_task_count() == 0`, set `app._quitting = True`, or call `app._cancel_active_voice_stream(mute_pending=True)`.
2. **Empirical Thread-Leak Measurement** (read-only `pytest.main` diagnostic in `.venv/bin/python`):
   - After `tests/e2e_live/test_tier1_features.py -k "test_t1_f10 or test_t1_f11"` (12 passed):
     `ALIVE_COUNT= 51`, `ALIVE_BY_NAME= Counter({'tchiko-voice-direct': 32, 'tchiko-brain-scheduler': 11, 'tchiko-live-arm': 8})`.
   - After `tests/e2e_live -k "f10 or f11 or f12 or f13 or f14"` (60 passed):
     `ALIVE_COUNT= 131`, `ALIVE_BY_NAME= Counter({'tchiko-voice-direct': 72, 'tchiko-brain-scheduler': 39, 'tchiko-live-arm': 18, 'Thread-25 (process_request_thread)': 1, 'Thread-64 (_machine_profile)': 1})`.

### 1.3 Grep Audit of `submit_handover`, `_pre_dispatch_event`, `_handover_event`, `_direct_dispatch_pool`, `_StandbyDispatchPool`
| Symbol | Production (`main.py`) | Unit/Integration Tests (`tests/`) | `/tmp/challenge_m3_*.py` & `/tmp/review_m3_*.py` |
|---|---|---|---|
| `submit_handover` | `main.py:325-343` (def), `main.py:1085-1098` (sole prod caller in `_route_voice_transcript`) | None directly by name; exercised via `_on_voice_transcript` in `tests/test_live_direct_action.py:702-730` | `/tmp/challenge_m3_r5_pool_and_guardrails.py:70,119,169` calls `pool.submit_handover(..., pre_event=..., handover_event=..., pre_timeout_sec=0.02, handover_sec=0.001)` directly |
| `_pre_dispatch_event` | `main.py:1096, 1291, 1321-1322, 1508-1509, 1651-1652` | None directly | `/tmp/challenge_m3_r5_pool_and_guardrails.py:59,77,99,126` |
| `_handover_event` | `main.py:1097, 1292, 1323-1324, 1598-1599, 1653-1654` | None directly | `/tmp/challenge_m3_r5_pool_and_guardrails.py:59,78,99,127`; `/tmp/challenge_m3_r6_edge.py:918` calls `_dispatch_live_prompt_to_agent(..., _handover_event=done_ev)` |
| `_StandbyDispatchPool` | `main.py:233, 284-363, 472, 836-841` | `tests/test_live_direct_action.py:666, 670, 1016, 1081, 1333, 1335` (`test_standby_dispatch_pool_shutdown_race_and_handover_under_pre_submit_jitter`, `test_standby_dispatch_pool_prewarm_ready`) | `r3`, `r4`, `r5`, `r6`, `r7`, `r8`, `r9`, `review_m3_r2/r4/r5` |
| `_direct_dispatch_pool` | `main.py:472, 837, 840, 2591-2593` (`quit()`) | `tests/test_live_direct_action.py:620, 661, 727, 783, 834, 871, 901, 1081, 1294, 1328, 1496` | `r3`–`r9`, `review_m3_r4/r5/r6_1`; `/tmp/challenge_m3_r7_edge.py:658` asserts `app._direct_dispatch_pool._closed` after `app.quit()` |

### 1.4 Critical Unit-Test Handover Constraint (`tests/test_live_direct_action.py:702-730`)
In `test_standby_dispatch_pool_shutdown_race_and_handover_under_pre_submit_jitter` (`tests/test_live_direct_action.py:702-730`):
- `app.assistant_win.submit_inline_prompt = _submit_inline` clears `completion_event` at line `709` (`completion_event.clear()`), then spawns a 4ms background thread to set `completion_event.set()`.
- `app.voice_engine.set_agent_busy = lambda _b: time.sleep(0.003)` (`line 719`) injects **3ms of pre-submit jitter** before `main.py:1508` (`_pre_dispatch_event.set()`) and `main.py:1568` (`submit_inline_prompt`).
- The test loops `for idx, cmd in enumerate(("check kernel logs", "check memory pressure"), start=1): app._on_voice_transcript(cmd, utterance_gen=idx); self.assertTrue(completion_event.wait(timeout=2.0))` (`lines 722-724`) and asserts `prompts_seen == ["check kernel logs", "check memory pressure"]`.
- Because `completion_event` remains `set()` after iteration 1, if `_on_voice_transcript` returned before `_submit_inline` ran `completion_event.clear()`, iteration 2's `completion_event.wait()` would return immediately on iteration 1's stale `set()` and fail the assertion.

---

## 2. Logic Chain

1. **Why F10–F14 leaked 131 threads and hit GIL/scheduler stalls during `test_t1_f11_02` and `test_t1_f11_06`**:
   - Every `desktop_live_harness` test before `test_t1_f11_02` leaks 4 `tchiko-voice-direct` threads (`app._direct_dispatch_pool` never shut down), 1 `tchiko-brain-scheduler` thread (`TchikoAgentEngine.shutdown()` omits `self.brain.stop_scheduler()`), and 1 `tchiko-live-arm` thread (`desktop_live_harness` does not stub `arm_live_vision()`, so real `LiveScreenStream.start(20.0)` runs `Gst.init` + D-Bus `ScreenCast` portal loops).
   - At `t + 1.5s` (overlapping `test_t1_f11_02` and `test_t1_f11_06`), leaked `tchiko-brain-scheduler` threads wake up and run `AdaptiveBrain.consolidate(reason="startup")` (`tchiko/brain.py:445-449, 1416-1495`), contending on the Python GIL and OS scheduler.
   - That explains `challenger_m3_r10_2`'s Run 3 profiling (`handoff.md:79`): `dispatch_fn_ms` was `0.032ms–0.050ms`, yet worker wakeup took `14.821ms–17.607ms` (failing `test_t1_f11_02`'s `dispatched.wait()` `<5ms` p95 check) and `_route_voice_transcript` pre-submit code hit `5.441ms` on utterance 27.
2. **Why `main.py:1092-1093` still needs bounding — but NOT `0.0` blindly**:
   - `submit_handover(..., pre_timeout_sec=0.02, handover_sec=0.001)` (`main.py:1092-1093`) lets the GTK/caller thread block up to `21ms` on `pre_event.wait(0.02)` (`main.py:340-343`), which directly violates `test_t1_f11_06`'s `<5ms` caller-return requirement whenever worker wakeup exceeds `5ms`.
   - However, setting `pre_timeout_sec=0.0, handover_sec=0.0` in `main.py:1092-1093` would cause `_on_voice_transcript` to return before `set_agent_busy(True)` (`3ms` in `tests/test_live_direct_action.py:719`) + `submit_inline_prompt` (`completion_event.clear()`), breaking `test_standby_dispatch_pool_shutdown_race_and_handover_under_pre_submit_jitter`.
   - Capping `pre_timeout_sec=0.004` (`4ms`) and `handover_sec=0.0005` (`0.5ms`) in `main.py:1092-1093` caps worst-case caller blocking at `<=4.5ms` (`<5.0ms` for `test_t1_f11_06`) while still covering `3ms` pre-submit jitter (`~3.1ms < 4.0ms`) for `tests/test_live_direct_action.py:702-730`, AND leaves `_StandbyDispatchPool.submit_handover` / `_dispatch_live_prompt_to_agent` signatures intact for all `/tmp/challenge_m3_*.py` probes.
   - Pairing this cap with eliminating all 131 leaked threads (so worker wakeup stays `<0.3ms`) and hoisting the per-call imports in `_route_voice_transcript` (`main.py:979, 1049`) eliminates both the `test_t1_f11_02` worker-wakeup stalls and the `test_t1_f11_06` caller-blocking spikes.

---

## 3. Caveats

- `desktop_live_harness` (`tests/e2e_live/conftest.py:1010-1028`) also instantiates `LiveModeController(...)` (which constructs an initial `LiveUpgradeRuntime(config)` pointing at default `PROJECT_ROOT/config` telemetry/memory paths at `tchiko/live_mode.py:124-126`) before replacing `live_mode.upgrade` at `conftest.py:1020`. That initial object does not start threads until `start()`, so it does not leak threads, though its `LiveTelemetryStore` / `SemanticMemory` init touches default paths unless patched.
- `tchiko/brain.py:54-59` paths (`BRAIN_KNOWLEDGE_PATH`, etc.) are not patched by `isolated_tchiko_env` (`conftest.py:108-183`). Stopping `engine.brain.stop_scheduler()` in `TchikoAgentEngine.shutdown()` prevents leaked consolidation after tests, and patching/disabling `brain_auto_consolidate` in `desktop_live_harness` prevents any 1.5s consolidation inside a test from touching `PROJECT_ROOT/config/`.
- No repository source or test files were modified during this investigation (read-only).

---

## 4. Conclusion & Concrete Fix Strategy

### 4.1 `tchiko/agent_engine.py` (`TchikoAgentEngine.shutdown`, lines 307–316)
Stop `self.brain.stop_scheduler()` (and `self.desktop_agent.shutdown()` if safe/idempotent) inside `TchikoAgentEngine.shutdown()` so every `TchikoAgentEngine` instance cleans up `tchiko-brain-scheduler` on `shutdown()`:
```python
    def shutdown(self) -> None:
        """Stop persistent warm Antigravity runtime sessions and background schedulers cleanly."""
        try:
            self.brain.stop_scheduler()
        except Exception:
            pass
        try:
            self._warm_agy.shutdown()
        except Exception:
            pass
        try:
            self._warm_sdk.shutdown()
        except Exception:
            pass
        try:
            self.desktop_agent.shutdown()
        except Exception:
            pass
```

### 4.2 `tests/e2e_live/conftest.py` (`desktop_live_harness`, lines 926–942 & 1074–1083)
1. **Setup (`~line 930`)**: Stub `arm_live_vision` and `disarm_live_vision` on `engine.desktop_agent` so `live_mode.start()` never spawns real D-Bus/GStreamer `tchiko-live-arm` threads with 20s portal timeouts:
   ```python
   engine.desktop_agent.arm_live_vision = lambda: (True, "fake-live-vision")  # type: ignore[method-assign]
   engine.desktop_agent.disarm_live_vision = lambda: None  # type: ignore[method-assign]
   ```
   (And optionally set `cfg.data.setdefault("learning", {})["brain_auto_consolidate"] = False` or patch `tchiko.brain` paths in `isolated_tchiko_env`.)
2. **Teardown (`lines 1074–1083`)**: Cleanly shut down `app._direct_dispatch_pool`, cancel active voice stream, wait briefly for in-flight engine tasks, stop `live_mode`, and shut down `engine` + `brain` + `desktop_agent`:
   ```python
        finally:
            try:
                app._quitting = True
                app._cancel_active_voice_stream(mute_pending=True)
            except Exception:
                pass
            try:
                live_mode.stop()
            except Exception:
                pass
            try:
                pool = getattr(app, "_direct_dispatch_pool", None)
                if pool is not None:
                    pool.shutdown()
            except Exception:
                pass
            try:
                deadline = time.monotonic() + 2.0
                while engine.active_task_count() > 0 and time.monotonic() < deadline:
                    time.sleep(0.005)
            except Exception:
                pass
            try:
                engine.brain.stop_scheduler()
            except Exception:
                pass
            try:
                engine.shutdown()
            except Exception:
                pass
   ```

### 4.3 `main.py` (`_route_voice_transcript`, lines 979, 1049, 1085–1098)
1. Keep `_StandbyDispatchPool.submit_handover` (`main.py:325-343`) and `_dispatch_live_prompt_to_agent(..., _pre_dispatch_event=..., _handover_event=...)` intact.
2. Cap caller wait in `main.py:1092-1093` from `pre_timeout_sec=0.02, handover_sec=0.001` to:
   ```python
   pre_timeout_sec=0.004,
   handover_sec=0.0005,
   ```
   so `_on_voice_transcript` never blocks the GTK thread `>= 5.0ms` (`test_t1_f11_06`), while preserving the `3ms` pre-submit jitter handover in `tests/test_live_direct_action.py:702-730`.
3. Hoist `from tchiko.voice_engine import detect_instant_voice_control, matched_live_desktop_command` out of the per-utterance body of `_route_voice_transcript` (`main.py:979, 1049`) (or import at module top-level after `tchiko.voice_engine` is safe to import, or cache on module/class) to shave avoidable per-call import-lock overhead before `submit_handover`.

---

## 5. Verification Method

After applying the fixes:
1. **Thread-leak check across F10–F14** (expected `ALIVE_COUNT <= 2`, zero `tchiko-voice-direct`, `tchiko-brain-scheduler`, or `tchiko-live-arm` threads):
   ```bash
   .venv/bin/python -c "
   import threading, pytest
   from collections import Counter
   rc = pytest.main(['tests/e2e_live', '-k', 'f10 or f11 or f12 or f13 or f14', '-q'])
   alive = [t.name for t in threading.enumerate() if t is not threading.main_thread()]
   print('RC=', rc, 'ALIVE_COUNT=', len(alive), Counter(alive))
   assert rc == 0
   assert not any(n.startswith(('tchiko-voice-direct', 'tchiko-brain-scheduler', 'tchiko-live-arm')) for n in alive), alive
   "
   ```
2. **3x Consecutive E2E F10–F14 Gate** (all 3 must pass `60 passed`):
   ```bash
   .venv/bin/python -m pytest tests/e2e_live -k "f10 or f11 or f12 or f13 or f14" -v --tb=short
   ```
3. **Unit & Adversarial Regression Checks** (especially `test_standby_dispatch_pool_shutdown_race_and_handover_under_pre_submit_jitter` and `/tmp/challenge_m3_r5` / `r6` / `r7` / `r10`):
   ```bash
   .venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_remote_live_fast_path.py tests/test_desktop_agent.py -v --tb=short
   TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r5_pool_and_guardrails.py
   TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r10_rc.py
   ```
4. **Repo & `antigravity.yaml` Integrity**:
   - `sha256sum antigravity.yaml` equals `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.
