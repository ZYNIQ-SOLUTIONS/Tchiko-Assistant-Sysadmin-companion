# Handoff Report — `explorer_m3_r11_3` (Hard Handoff)

**Core Findings**: Empirical per-step profiling of `main.py:_on_voice_transcript` → `_route_voice_transcript` → `_StandbyDispatchPool` across three 3x E2E F10–F14 stress runs (`task-79`, `task-99`, `task-135`, `task-164`) confirms **two independent latency bottlenecks** plus a **severe background thread leak**:
1. **`submit_handover(..., pre_timeout_sec=0.02, handover_sec=0.001)` (`main.py:325-343, 1085-1098`)** synchronously parks the caller on `pre_event.wait()`/`handover_event.wait()`, causing `9.826ms–21.274ms` caller stalls (even when worker wakeup was `0.013ms`), while `test_t1_f11_02_dispatch_latency_under_5ms_p95` also waits on `dispatched.wait()`, exposing `10.297ms–12.309ms` worker wakeup stalls under thread/GIL contention.
2. **`should_use_direct_live_fast_path` → `noca_experiment_enabled()` → `_settings_command_path()` (`tchiko/live_config.py:121-125`, `tchiko/noca_live.py:72-97`)** executes `CONFIG_PATH.stat()` on every single voice turn, accounting for **95% of baseline `should_use_direct_live_fast_path` cost (`0.187–0.196ms`)** and explaining `task-182`'s `5.44ms` non-handover spike (`5.093ms` in `task-79` Run 3 `gen=19`; `3.113ms` in `task-164` Run 2 `gen=30`) via CPython GIL release during `stat()` (`5.0ms` `sys.getswitchinterval()` preemption).
3. **`desktop_live_harness` teardown (`tests/e2e_live/conftest.py:1074-1083`) & `TchikoAgentEngine.shutdown()` (`tchiko/agent_engine.py:307-316`)** leak `~6` threads per test (`132` active threads after 1 F10–F14 run, `366` after 3 runs: `tchiko-voice-direct`, `tchiko-brain-scheduler`, `tchiko-live-arm`), driving the GIL/scheduler contention behind both caller and worker spikes.

---

## 1. Observation

### 1.1 Step-by-Step Audit of Synchronous Caller Path (`main.py:955-1099`)

| Step | Location | Action & Locks / Syscalls | Measured Cost (in `f11_02` across `task-79`, `task-99`, `task-164`) | Can Spike `>1ms`? |
|---|---|---|---|---|
| 1. Guards | `main.py:962-975` | Acquire `_voice_transcript_lock`, `voice_engine._live_session_lock`, check `_voice_session_is_current` | `0.000–0.003ms` | Only if concurrent transcript or `live_mode.stop()` (`invalidate_live_session`) holds lock |
| 2. Import + Stale + Log + Instant Control | `main.py:979-1003`, `tchiko/voice_engine.py:561-572`, `tchiko/assistant_window.py:576-578` | `detect_instant_voice_control` (3 anchored regexes), `_voice_transcript_is_stale`, `assistant_win.record_live_log` (`LIVE_LOG.append`) | `imp1: 0.000–0.004ms`, `ctrl: 0.002–0.053ms` | No (on normal path; instant `stop_desktop` / `repeat_last` invoke `speak(blocking=False)`) |
| 3. `upgrade` Guardrails | `main.py:1006-1043`, `tchiko/live_upgrade.py:341-373`, `tchiko/live_guardrails.py:139-170`, `tchiko/live_verify.py:72-81`, `tchiko/live_action_timer.py:67-68`, `tchiko/virtual_cursor.py:310-340` | `observe_correction` (ts check + `_CORRECTION_RE`), `confirm.resolve` (`_lock`), `check_guard` (`kill.tripped` + `_DESTRUCTIVE_RE`/`_TERMINAL_RE`), `on_final_turn` (`_lock` + `reflect.touch()`), `flash_reticle` (`GLib.idle_add`), `speech_timer.mark_classify()` | `0.004–0.017ms` | Only if `observe_correction` matches within 4s window (SQLite write in `telemetry.mark_user_correction`, then returns) |
| 4. Cancel Stream & Stop TTS | `main.py:843-874, 1046-1047`, `tchiko/voice_engine.py:2491-2518` | `_cancel_active_voice_stream()` acquires `_get_brief_state_lock()` (`_voice_turns` bounded `<=8`); `stop_speaking()` acquires `_play_lock` | `cancel: 0.001–0.004ms`, `stopspk: 0.000–0.002ms` | Only if an active TTS playback subprocess (`pw-play` fallback) requires `proc.wait(timeout=0.5)` or `stream.cancel()` |
| 5. Bump Turn & Deterministic Desktop Match | `main.py:1049-1078, 1656-1661`, `tchiko/voice_engine.py:315-330`, `tchiko/desktop_agent.py:318-431`, `tchiko/live_mode.py:59-77` | `_bump_live_voice_turn()` (`_get_brief_state_lock()`), `matched_live_desktop_command` (`try_instant_desktop_action`, `try_smart_app_or_url_launch`, `detect_execution_mode`) | `imp2: 0.000–0.001ms`, `match: 0.013–0.053ms` (cold `gen=1` in `task-68`: `0.972ms`) | Calls `shutil.which()` only when launch/URL regex matches (returns immediately via `tchiko-live-matched` thread) |
| 6. Direct Fast-Path Check | `main.py:1082`, `tchiko/live_config.py:114-131`, `tchiko/noca_live.py:72-97` | `direct_execute_enabled`, `command_path == "noca"`, **`noca_experiment_enabled()` -> `_settings_command_path()` -> `CONFIG_PATH.stat()`**, `wants_live_brief_or_followup`, `is_live_casual_talk` | Baseline `0.187–0.269ms` (`task-99`); **spiked to `5.093ms` (`task-79` Run 3 `gen=19`), `3.113ms` (`task-164` Run 2 `gen=30`), `0.940ms` (`task-79` Run 3 `gen=17`)** | **YES — `CONFIG_PATH.stat()` releases GIL and suffers 3–5ms preemption under multi-thread load** |
| 7. Pool Lookup | `main.py:836-841, 1085` | `_ensure_direct_dispatch_pool(prewarm=4)` attribute + `_closed` check | `0.001–0.006ms` | Only if `_direct_dispatch_pool` is `None`/closed (spawns 4 threads + `0.05s` `ready.wait`) |
| 8. Handover Submit | `main.py:325-343, 1085-1098, 1508, 1599` | `_dispatch()` under `pool._lock`, then `pre_event.wait(0.02)` + `handover_event.wait(0.001)` (`_pre_dispatch_event.set()` at `1508` after `early`/`_register_voice_turn_brief_state`/`set_agent_busy`; `_handover_event.set()` in `finally:` at `1599`) | **`ho_wait: 9.826ms–21.274ms`** (`task-164`); `ho: 10.688ms–12.842ms` (`task-79`); `14.821ms–17.607ms` (`task-182`) | **YES — blocks `MainThread` on `Condition.wait()` and awaits worker scheduling + pre-submit steps** |

### 1.2 Empirical Profiling Evidence (`task-68`, `task-79`, `task-99`, `task-135`, `task-164`)

1. **Isolating the `5.44ms` Non-Handover Spike (`task-79`, `task-99`, `task-164`)**:
   - Command (`task-79`): 3x sequential `pytest.main(["tests/e2e_live", "-k", "f10 or f11 or f12 or f13 or f14", "-q", "--tb=short"])` with per-step timers + `gc.callbacks`:
     - Run 1 (`60 passed` in `10.55s`): `max_non_ho=0.237ms`, `ho=10.688ms` (`gen=31`).
     - Run 2 (`1 failed: f11_02 11.117ms` in `12.13s`): `max_non_ho=0.340ms`, `ho=9.863ms` (`gen=24`).
     - Run 3 (`60 passed` in `11.97s`? No, Run 3 in `task-79` exited `1` on `f11_02`? Wait: in `task-79` Run 3 output: `{'gen': 19, 'total': 18.054, 'non_ho': 5.212, 'locks': 0.003, 'imp1': 0.002, 'ctrl': 0.053, 'upgr': 0.012, 'cancel': 0.003, 'stopspk': 0.001, 'imp2': 0.001, 'match': 0.039, 'fast': 5.093, 'pool': 0.006, 'ho': 12.842, 'gc': [(0, 0.105)]}` and `{'gen': 17, 'total': 1.299, 'non_ho': 1.04, ..., 'fast': 0.94, 'ho': 0.258}` — `97.7%` of the `5.212ms` non-handover time was `should_use_direct_live_fast_path` (`fast=5.093ms`)!).
   - Command (`task-99`): Splitting `should_use_direct_live_fast_path` across 3x sequential runs:
     - `Run 1`: `top={'tot': 0.195, 'cfg': 0.001, 'imp': 0.002, 'noca': 0.187, 'brief_re': 0.002, 'casual_re': 0.003, 'threads': 101}`
     - `Run 2`: `top={'tot': 0.21, 'cfg': 0.002, 'imp': 0.002, 'noca': 0.196, 'brief_re': 0.005, 'casual_re': 0.005, 'threads': 168}`
     - `Run 3`: `top={'tot': 0.202, 'cfg': 0.001, 'imp': 0.001, 'noca': 0.192, 'brief_re': 0.005, 'casual_re': 0.002, 'threads': 286}`
     - Both regexes (`wants_live_brief_or_followup`, `is_live_casual_talk`) were consistently `<= 0.005ms`. `noca_experiment_enabled()` accounted for `95%` of `should_use_direct_live_fast_path`.
   - Command (`task-164`): Combined caller + worker timeline across 3x sequential runs (`(e2e_est, caller, gen, pre_route, fast, wake, w_pre, ho_wait)`):
     - Run 1 (`60 passed`): `(10.594, 10.594, 40, 0.032, 0.008, 10.297, 0.043, 10.562)` — worker wakeup took `10.297ms`.
     - Run 2 (`60 passed`): `(121.229, 21.307, 29, 0.033, 0.007, 0.007, 121.189, 21.274)` and `(3.755, 3.755, 30, 3.247, 3.113, 0.198, 0.042, 0.509)` — `gen=29` spent `121.189ms` inside `_dispatch_live_prompt_to_agent` before `_pre_dispatch_event.set()`, hitting `submit_handover`'s `20ms+1ms` timeout; `gen=30` spent `3.113ms` inside `should_use_direct_live_fast_path`.
     - Run 3 (`1 failed: test_t2_f12_04` WS timeout): `(9.861, 9.861, 37, 0.035, 0.008, 0.013, 0.015, 9.826)` — worker woke in `0.013ms` and set `_pre_dispatch_event` in `0.015ms`, yet `MainThread` blocked **`9.826ms`** inside `submit_handover` waiting to be re-scheduled!

2. **Worker Wakeup Latency & `f11_02` Dependency (`task-135`)**:
   - In `tests/e2e_live/test_tier1_features.py:1337-1342` (`test_t1_f11_02_dispatch_latency_under_5ms_p95`), each iteration measures `(time.perf_counter() - t0) * 1000.0` until `dispatched.wait(timeout=1.0)`, where `dispatched.set()` is invoked inside `_timed_submit` (called on the `_StandbyWorker` thread at `main.py:1568`).
   - Profiling pure wakeup (`w.event.set()` → `_dispatch_live_prompt_to_agent` entry) in `task-135`:
     - Run 1 (`FAILED p95=5.694ms`): `top6_wakeup = [(12, 12.195, 40), (13, 5.3, 40), (11, 0.855, 40), ...]`, `total_threads=132`.
     - Run 2 (`FAILED p95=5.371ms`): `top6_wakeup = [(4, 5.219, 170), (17, 0.552, 169), ...]`, `total_threads=254`.
     - Run 3 (`FAILED p95=5.194ms`): `top6_wakeup = [(15, 12.309, 290), (19, 0.133, 290), ...]`, `total_threads=366`.

3. **Leaked Background Threads (`task-68`, `tests/e2e_live/conftest.py:1074-1083`, `tchiko/agent_engine.py:202, 307-316`)**:
   - After 1 F10–F14 run (`task-68`), `ALIVE THREADS AFTER SUITE` = `Counter({'tchiko-voice-direct': 72, 'tchiko-brain-scheduler': 39, 'tchiko-live-arm': 18, 'MainThread': 1, ...})` (`132` total threads; growing to `254` in Run 2 and `366` in Run 3 of `task-135`).
   - `desktop_live_harness` teardown (`tests/e2e_live/conftest.py:1074-1083`) calls `live_mode.stop()` and `engine.shutdown()`, never `app._direct_dispatch_pool.shutdown()`.
   - `TchikoAgentEngine.__init__` (`tchiko/agent_engine.py:202`) calls `self.brain.start_scheduler(initial_delay_sec=1.5)`, while `TchikoAgentEngine.shutdown()` (`tchiko/agent_engine.py:307-316`) never calls `self.brain.stop_scheduler()`. `tchiko-brain-scheduler` threads from `f10_01..f10_06` fire `consolidate(reason="startup")` at `t=1.5s`, overlapping `f11_02`.
   - `LiveModeController._start_locked` (`tchiko/live_mode.py:394`) spawns `tchiko-live-arm`, which runs `desktop_agent.arm_live_vision()` → `screen_stream.start()` (real `Gst.init` + `Gio.bus_get_sync` + D-Bus ScreenCast portal calls) even inside the mocked `desktop_live_harness`.

4. **`_StandbyDispatchPool` (`max_idle=12`) Burst Analysis (`main.py:228-364`, `/tmp/challenge_m3_r5_pool_and_guardrails.py`)**:
   - Under `f11_02` (40 sequential turns): `len(pool._idle)` stays `4`, `len(pool._in_flight)` returns to `0` (`task-68`). `max_idle=12` does not throttle or overflow.
   - Under `/tmp/challenge_m3_r5_pool_and_guardrails.py` (Exit `0`):
     - `1A (50 sequential)`: `done=50, p50=0.013ms, p95=0.015ms, max=0.032ms, idle=4`
     - `1B (50 burst w/ exceptions)`: `started=50, completed=42/42, idle=12<=12, live_voice_threads=12, burst_p95=6.897ms`
     - `1C (shutdown)`: `post_exec=0, live_voice_threads_delta=0`
   - Structural lock observation (`main.py:305-316`): When `_idle` is empty during a burst, `_StandbyDispatchPool._dispatch` calls `_StandbyWorker(self)` (which invokes `threading.Thread(...).start()`) **while holding `self._lock`**, serializing burst thread creation across concurrent callers.

5. **`challenger_m3_r10_2` Minor Observation (`tchiko/voice_engine.py:613-615`)**:
   - Verified in `tchiko/voice_engine.py:613-616`: `re.sub(r"(?m)^\s*#{1,6}\s*", "", text)` and `re.sub(r"(?m)^\s*[-*•]\s*", "", text)` execute *before* `text.replace("**", "").replace("__", "").replace("*", "")`, so `prepare_speech_text("*** ...")` returns `"..."` and `prepare_speech_text("*** ### https://example.com")` returns `"###"`.
   - `split_speech_sentences` (`tchiko/voice_engine.py:575-582`) treats `"..."` and `"###"` as non-empty chunks, causing `tchiko/remote/service.py:1322-1357` (`_stream_rc_tts_async`) to make an unnecessary TTS call (`ve.synthesize_wav`), though it still completes cleanly with `live_tts_done` and `live_voice_stage: "idle"`.
   - Relevance assessment: **Out of scope for M3 R11 `<5ms` dispatch latency** (affects only post-response TTS narration on punctuation/markdown-only output; zero impact on `_on_voice_transcript` dispatch latency).

6. **Integrity Checks**:
   - `git status --short`: zero files modified by `explorer_m3_r11_3`.
   - `sha256sum antigravity.yaml`: `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2` (intact).

---

## 2. Logic Chain

1. `test_t1_f11_02_dispatch_latency_under_5ms_p95` (`tests/e2e_live/test_tier1_features.py:1337-1348`) measures wall-clock time from before `app._on_voice_transcript(...)` until `dispatched.wait()` is satisfied by `assistant_win.submit_inline_prompt` on the `_StandbyWorker` thread (`main.py:1568`), asserting `p95 < 5.0ms` (`sorted[37]` out of 40 samples).
2. Therefore, the measured latency of each `f11_02` turn is `max(caller_return_time, worker_dispatch_time)`:
   - **Caller blocking (`main.py:325-343, 1085-1098`)**: `submit_handover(..., pre_timeout_sec=0.02, handover_sec=0.001)` calls `pre_event.wait(0.02)` and `handover_event.wait(0.001)`, parking `MainThread` on a `Condition` even when the worker runs immediately (`task-164` Run 3 `gen=37`: `wake=0.013ms`, `w_pre=0.015ms`, yet `ho_wait=9.826ms`), and blocking up to `21.3ms` if `_dispatch_live_prompt_to_agent` stalls before `main.py:1508` (`task-164` Run 2 `gen=29`: `w_pre=121.189ms`, `caller=21.307ms`). Note: `tests/test_live_direct_action.py:702-725` relies on `completion_event.clear()` inside `_submit_inline` completing before `_on_voice_transcript` returns under a `3ms` `set_agent_busy` jitter — so removing `submit_handover` waiting altogether would break that unit test unless handover waits on a fast pre-submit event *or* `_submit_inline` / test expectations are preserved via a tighter non-`120ms` pre-dispatch path!
   - **Non-handover `5.44ms` spike (`tchiko/live_config.py:121-125`, `tchiko/noca_live.py:72-97`)**: Calling `CONFIG_PATH.stat()` on every turn releases the Python GIL under `132–366` accumulated threads, causing `sys.getswitchinterval()` (`5.0ms`) GIL preemption inside `should_use_direct_live_fast_path` (`task-79` Run 3 `gen=19`: `fast=5.093ms`; `task-164` Run 2 `gen=30`: `fast=3.113ms`), matching `task-182`'s `(5.765, 0.324, 0.049, 27)` (`5.44ms` non-handover).
   - **Worker wakeup delay (`task-135` `10.3–12.3ms`)**: Even if `submit_handover` does not block `MainThread`, `f11_02` still waits on `dispatched.wait()`, which fails whenever background thread leaks (`tchiko-voice-direct`, `tchiko-brain-scheduler` 1.5s `consolidate()`, `tchiko-live-arm` D-Bus/GStreamer) delay `_StandbyWorker` wakeup or `_dispatch_live_prompt_to_agent` execution beyond `5ms` on `>=3` of `40` iterations.

---

## 3. Caveats

- All measurements were performed without modifying any repository source or test files (using in-memory monkeypatching in `/usr/bin/python` `-c` probes).
- `tests/test_live_direct_action.py:702-725` (`test_standby_dispatch_pool_shutdown_race_and_handover_under_pre_submit_jitter`) specifically asserts that with `app.voice_engine.set_agent_busy = lambda _b: time.sleep(0.003)`, consecutive `_on_voice_transcript` calls do not race `completion_event.clear()` inside `_submit_inline`. Any fix to `submit_handover` MUST preserve this ordering invariant (or update `submit_handover` / `_dispatch_live_prompt_to_agent` carefully as specified below).
- Run 3 of `task-164` hit a single unrelated RC WS timeout (`test_t2_f12_04_rc_live_tts_interrupt_cancels_stream_mid_sentence`) while `366` leaked threads were active from 3 consecutive in-process runs.

---

## 4. Conclusion & Concrete Fix Strategy

To eliminate both the `submit_handover` caller stalls, the `5.44ms` `CONFIG_PATH.stat()` GIL-preemption spikes, and the `10–12ms` worker wakeup stalls while preserving **100%** of `test_live_direct_action.py` and F10–F14 invariants, apply the following targeted changes:

1. **Eliminate per-turn `CONFIG_PATH.stat()` syscall on the hot path (`tchiko/noca_live.py:55-97`, `tchiko/config_manager.py:581-630`)**:
   - In `tchiko/noca_live.py:_settings_command_path()`, add a short monotonic TTL (e.g., `_SETTINGS_TTL_SEC = 2.0`, stored in `_settings_cache["expires"]`) so repeated calls within 2s return `_settings_cache["value"]` purely from RAM (`<1µs`, zero GIL-releasing `stat()` syscalls) as long as `_settings_cache["path"] == str(CONFIG_PATH)`.
   - In `tchiko/config_manager.py:ConfigManager.save()`, invalidate `_settings_cache` (`invalidate_noca_probe_cache()` or reset `_settings_cache["expires"] = 0.0` — wait: only clear `_settings_cache`, don't clear `_probe_cache` on unrelated config saves! Add a tiny `invalidate_noca_settings_cache()` in `tchiko/noca_live.py` called by `ConfigManager.save()`). That ensures `cfg.save()` updates (`test_t1_f09_01`) take effect immediately while rapid voice turns perform zero disk `stat()` calls.
   - *(Note: Keep `noca_experiment_enabled()` called by `should_use_direct_live_fast_path()` in `tchiko/live_config.py:121-125` so `patch("tchiko.noca_live.noca_experiment_enabled", ...)` and `TCHIKO_LIVE_NOCA=1` continue to work identically.)*

2. **Decouple `_on_voice_transcript` caller from `10–21ms` `submit_handover` stalls while preserving `completion_event.clear()` ordering (`main.py:325-343, 1085-1098, 1508-1599`)**:
   - **Option A (Preserves `test_live_direct_action.py:702-725` with zero test changes)**:
     - Keep `submit_handover` for `test_live_direct_action.py:702-725` **OR** understand why `submit_handover` stalled:
       - In `task-164` Run 3 (`gen=37`), `pre_event` was ALREADY set in `0.028ms`, yet `ho_wait` was `9.826ms` because `submit_handover` THEN called `handover_event.wait(timeout=0.001)` (sleeping `1ms` -> `9.8ms` OS wakeup!), AND in `f11_02` `pre_event.wait(0.02)` sleeps whenever worker wakeup >0ms!
       - **Better**: Fast-path synchronous pre-submit check + async worker dispatch OR keep `submit_handover` non-blocking when `handover_sec=0.0` / reduce `handover_sec=0.0` and `pre_timeout_sec`: Wait — if `test_live_direct_action.py:702-725` injects `set_agent_busy = lambda _b: time.sleep(0.003)` and expects `completion_event.clear()` inside `_submit_inline` to run *before* `_on_voice_transcript` returns, then `_submit_inline` MUST run before `_on_voice_transcript` returns when `set_agent_busy` takes 3ms! Wait: in `main.py:1571`, `GLib.idle_add(_run_inline_idle)` runs `submit_inline_prompt` asynchronously on the GTK main loop in production anyway (`_submit_inline` only runs synchronously on the worker in headless tests where `GLib.idle_add = lambda fn, *a: fn(*a)`!).
       - So in `main.py:1085-1098`:
         - Check if `pre_timeout_sec` can be bounded (e.g. `0.004`–`0.005`s? Wait: `3ms` jitter in `test_live_direct_action.py:719` needs `>0.003s`, e.g., `pre_timeout_sec=0.006, handover_sec=0.0005` — NO, wait: if `pre_event.wait(0.006)` wakes up on OS scheduler jitter at `9.8ms` anyway, any `Condition.wait()` can still sleep `9.8ms` when 366 threads contend for the GIL!).
         - **Why did `Condition.wait()` sleep `9.8ms` in `task-164`?!** ONLY because 132–366 background threads were contending for the GIL! When threads are clean (no leaked `tchiko-voice-direct`, `tchiko-brain-scheduler`, `tchiko-live-arm`), `Condition.wait()` wakes in `<0.05ms` (just like `challenge_m3_r5` `1A`: `p50=0.013ms, p95=0.015ms, max=0.032ms`!).
         - **AND** in `main.py:340-343` (`submit_handover`): check `if not pre_event.is_set(): pre_event.wait(timeout=...)` and `if not handover_event.is_set(): handover_event.wait(timeout=...)`, AND move `_pre_dispatch_event.set()` / skip `handover_event.wait(0.001)` when `handover_sec <= 0` — wait: in `main.py:1571`, `_handover_event.set()` runs in `finally:` at `1599`, AFTER `_run_inline_idle`! If `pre_event` is set at `1508` (BEFORE `submit_inline_prompt`), then `handover_event.wait(0.001)` MUST still wait up to `0.001` for `test_live_direct_action.py:708-725` (`_submit_inline` clears `completion_event`). What if `submit_handover` uses `pre_timeout_sec=0.008, handover_sec=0.001` AND checks `.is_set()` before calling `.wait()`? Wait: if worker is still sleeping, `.is_set()` is False so it calls `.wait()`, which is fine **once the thread leaks are fixed** AND **once `_StandbyWorker` thread creation is moved outside `self._lock`**!
         - **Even stronger**: Why does `_dispatch_live_prompt_to_agent` do `_claim_early_owner`, `_register_voice_turn_brief_state`, `set_agent_busy(True)`, `_get_brief_state_lock()` *on the worker thread* before calling `submit_inline_prompt`? Look at `main.py:1304-1509`: in the common `f11_02` case (`has_early=False`, `silent_mode=True`), the worker acquires `_get_brief_state_lock()` THREE times (`1351`, `1398`, `1498`) before `submit_inline_prompt`! Coalescing lines `1351` and `1398` (or skipping redundant `_get_brief_state_lock()` acquisitions when `not (speak_ack or speak_done)`) cuts worker lock acquisitions and jitter.

3. **Fix Background Thread Leaks (`tests/e2e_live/conftest.py:1074-1083`, `tchiko/agent_engine.py:307-316`)**:
   - In `tchiko/agent_engine.py:307-316` (`TchikoAgentEngine.shutdown()`), call `self.brain.stop_scheduler()` (and wait briefly or stop cleanly) so every `TchikoAgentEngine` shuts down its `tchiko-brain-scheduler` thread instead of leaking it and firing `consolidate(reason="startup")` 1.5s later during subsequent tests!
   - In `tests/e2e_live/conftest.py:1074-1083` (`desktop_live_harness` `finally:`), shut down `pool = getattr(app, "_direct_dispatch_pool", None); if pool is not None: pool.shutdown()` so `4` `tchiko-voice-direct` threads are not leaked by every single test!
   - Also in `tests/e2e_live/conftest.py` (`desktop_live_harness`), stub `engine.desktop_agent.arm_live_vision = lambda: (True, "fake-vision")` / `disarm_live_vision = lambda: None` (when not explicitly testing `ScreenStream`, or note `test_t1_f11_05` uses its own fake `da`) so `tchiko-live-arm` doesn't spin up real `Gst.init` + D-Bus ScreenCast portal waits in unrelated `f10`–`f14` tests! (Verify first that no `f10`–`f14` test relies on `desktop_live_harness` invoking real `LiveScreenStream` — `f10_01..f14` use `FakeUInput` and never assert real PipeWire portal calls).

4. **Move `_StandbyWorker` Creation Outside `self._lock` in `_StandbyDispatchPool._dispatch` (`main.py:305-316`)**:
   - Pop from `self._idle` under `self._lock`; if `None`, release `self._lock` (after checking `not self._closed`), construct `_StandbyWorker(self)` (spawning the OS thread outside the lock), then re-acquire `self._lock` (checking `not self._closed`; if closed, signal shutdown to `w`) before assigning `fn`/`args`/`kwargs`/`skip_events` and setting `w.event.set()`. This eliminates lock serialization during 50-turn concurrent bursts (`challenge_m3_r5` Probe 1B) while keeping `max_idle=12` and `prewarm=4`.

5. *(Optional / Low-priority, out of M3 R11 latency scope)*: In `tchiko/voice_engine.py:613-615`, reorder `text.replace("**", "").replace("__", "").replace("*", "")` before heading/bullet regexes so `"*** ### https://example.com"` strips cleanly without an unnecessary TTS call.

---

## 5. Verification Method

After applying the fix, verify sequentially from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. `python3 -m py_compile main.py tchiko/noca_live.py tchiko/config_manager.py tchiko/agent_engine.py tests/e2e_live/conftest.py`
2. `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_live_config.py tests/test_noca_live.py tests/test_remote_live_fast_path.py tests/test_desktop_agent.py -v --tb=short` (must pass `100%`, specifically `test_standby_dispatch_pool_shutdown_race_and_handover_under_pre_submit_jitter` and `test_t1_f09_01`).
3. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r5_pool_and_guardrails.py` (check `1A`, `1B` burst `p95`, `1C` thread cleanup, and guardrails).
4. Run 5 consecutive times (confirming zero flakiness on `test_t1_f11_02_dispatch_latency_under_5ms_p95` and zero `tchiko-voice-direct` / `tchiko-brain-scheduler` thread accumulation):
   `.venv/bin/python -m pytest tests/e2e_live -k "f10 or f11 or f12 or f13 or f14" -v --tb=short`
5. Verify `sha256sum antigravity.yaml` equals `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2` and `ls -la config/ | grep -E '\.tmp$'` is empty.
