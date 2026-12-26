# Handoff Report — `worker_m3_r5_desktop` (Hard Handoff)

## 1. Observation

### 1.1 Code Changes Implemented (Strictly Within Exclusive Write Ownership)
Only the 4 authorized files were modified (`tchiko/remote/service.py` and `antigravity.yaml` untouched):

1. **`tchiko/agent_engine.py`**:
   - Line `32`, `96–98`: Imported `contextvars` and defined `_ACTIVE_TURN_CAPTURE: contextvars.ContextVar[Optional[Callable[[TchikoResponse], None]]]`.
   - Lines `324–335`: Updated `_capture_tchiko_response(self, resp: TchikoResponse)` to check `_ACTIVE_TURN_CAPTURE.get()` first and delegate to `turn_capture(resp)` if set; otherwise retains `self.last_tchiko_response = resp` + `self._on_tchiko_response`.
   - Lines `626, 641–662, 687–706`: Added keyword-only `on_tchiko_response: Optional[Callable[[TchikoResponse], None]] = None` (payload `TchikoResponse`) to `process_prompt_async`; inside `_worker()`, tracked task-local `turn_captured_resp` under `turn_capture_lock` so `_wrapped_complete` checks `not already_captured` instead of global `self.last_tchiko_response is None`, and `_capture_for_this_turn` updates `self.last_tchiko_response` and calls `on_tchiko_response if on_tchiko_response is not None else self._on_tchiko_response`; wrapped `asyncio.run(self._handle_prompt(...))` with `_ACTIVE_TURN_CAPTURE.set(_capture_for_this_turn)` / `reset(ctx_tok)` without changing `_handle_prompt` or `_agy_turn` signatures.
   - Lines `733–735`: Guarded `self.last_tchiko_response = None` in `_handle_prompt` with `with self._memory_lock: if len(self._active_tasks) <= 1: self.last_tchiko_response = None`.
   - Lines `964–965, 1011–1012, 2136–2137`: Eagerly bound `turn_capture = _ACTIVE_TURN_CAPTURE.get() or self._capture_tchiko_response` at all 3 `TchikoResponseStreamFilter` instantiation sites (including before `WarmSdkAgent.try_run_turn` thread switch).

2. **`tchiko/assistant_window.py`**:
   - Line `22`: Imported `inspect`.
   - Lines `159`, `604–607`: Initialized `self._task_done_callbacks: Dict[int, Callable[[str, str, bool], None]] = {}` in `__init__` and cleared it under `self._task_seq_lock` in `_on_live_monitor_destroy`.
   - Kept `_attach_live_task_ui(self, tid: int, prompt: str, from_voice: bool, ts: str)` strictly 4 args (`lines 1300–1312`).
   - Lines `1314–1391`: Updated `submit_live_prompt_off_gtk` to accept optional keyword-only `on_response_token`, `on_response_done`, `on_tchiko_response` and return `Optional[int]` (`tid` on dispatch, `None` if `_destroyed` or blank); stored `on_response_done` in `self._task_done_callbacks[tid]` under `self._task_seq_lock` (cleaned up on exception); guarded `_on_tok_fast` with `if getattr(self, "_destroyed", False): return`; forwarded `on_tchiko_response` to `self.engine.process_prompt_async` only when non-`None` and `inspect.signature` confirms support (`"on_tchiko_response"` or `VAR_KEYWORD`).
   - Lines `1731–1736, 1776–1781`: In `_on_response_complete`, popped `done_cb` from `_task_done_callbacks` under `_task_seq_lock` and called `done_cb` (3 args `(task.prompt, full_raw, task.from_voice)`) if present, else `self.on_response_done`.

3. **`main.py`**:
   - Lines `13–14, 187–200`: Imported `contextvars`, `inspect`; added `_BOUND_VOICE_TURN` `ContextVar` and `_callable_accepts_kwargs(fn, *names)`.
   - Lines `203–269, 441, 752–777, 931`: Updated `_StandbyWorker` with `self.ready = threading.Event()` (set in `_run` before `self.event.wait()`), updated `_StandbyDispatchPool` defaults to `prewarm: int = 4, max_idle: int = 12` awaiting `w.ready.wait(timeout=0.05)` in `__init__`, and updated `TchikoApplication.__init__`, `_ensure_direct_dispatch_pool`, `_on_live_mode_state`, and `_route_voice_transcript` to use `prewarm=4` / `max_idle=12`.
   - Lines `759–773, 836, 891, 970–986`: Added `_cancel_active_voice_stream` clearing `_active_voice_stream`, `_active_voice_stream_turn_id`, and `item["stream"] = None` on the owning `_voice_turns` entry under `_get_brief_state_lock()`.
   - Lines `1154–1268`: In `_dispatch_live_prompt_to_agent`, protected `self._active_voice_stream` / `_active_voice_stream_turn_id` assignment under `_get_brief_state_lock()` (cancelling stale out-of-order streams if a newer `turn_id` already owns `_active_voice_stream` or `completed` is set); added per-turn closures `_turn_on_token`, `_turn_on_done` (scoping `_BOUND_VOICE_TURN`), and `_turn_on_tchiko_resp`; gated `off_gtk_submit` and headless `process_prompt_async` kwargs via `_callable_accepts_kwargs`; preserved 2-arg `submit_inline_prompt` fallback; locked `_bump_live_voice_turn` under `_get_brief_state_lock()`.
   - Lines `1564–1889`: Added `"win_tid": None, "completed": False` in `_register_voice_turn_brief_state`; updated `_on_tchiko_response_ready`, `_on_agent_response_token`, and `_on_agent_response_done` for strict 1:1 per-turn attribution when bound while retaining legacy fallback (including `3C`/`ADVERSARIAL 4` guard on `reply_stripped` and `ADVERSARIAL 2` recovery).

4. **`tests/test_live_direct_action.py`**:
   - Lines `1007–1419`: Added `TestPerTurnAttributionAndPool` (5 tests: `test_real_engine_interleaved_brief_and_silent_both_orders`, `test_voice_stream_isolation_against_silent_and_superseded_brief`, `test_duplicate_identical_brief_prompts_mixed_tagged_and_untagged`, `test_standby_dispatch_pool_prewarm_ready`, `test_agent_engine_per_turn_on_tchiko_response_payload`).

### 1.2 Verbatim Verification Results (All Executed After Final Code Edits)

1. **Compile, Lint, Config Validation & `antigravity.yaml` SHA-256**:
   ```
   .venv/bin/python -m py_compile main.py tchiko/assistant_window.py tchiko/agent_engine.py tests/test_live_direct_action.py && ruff check main.py tchiko/assistant_window.py tchiko/agent_engine.py tests/test_live_direct_action.py && .venv/bin/python main.py --validate-config && sha256sum antigravity.yaml
   ```
   Exit code: `0`. Output:
   ```
   All checks passed!
   ✅ Configuration valid (/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/config/settings.json, version=2.0.0)
   57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml
   ```

2. **Unit Suites (M2 + Desktop + GTK)**:
   ```
   .venv/bin/python -m pytest tests/test_antigravity_fast_execution.py tests/test_live_config.py tests/test_conversation.py tests/test_live_direct_action.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_mode_speed.py tests/test_desktop_agent.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_remote_live_fast_path.py tests/test_security_and_enhancements.py -v --tb=short
   ```
   Exit code: `0`. Output: `240 passed, 6 subtests passed in 11.01s`.

3. **Prior 7 `/tmp/` Stress Scripts + Real-Engine T2-First Flip**:
   - Exit code: `0`. Key outputs:
     - `challenge_m3.py` TEST 5: `Caller unblock ms: p50=1.375, p95=2.691, max=13.141`; `E2E -> process_prompt_async ms: p50=0.309, p95=0.770, max=3.073`
     - `challenge_m3_r2_probes.py`: `T4-09 race with 3ms pre-submit jitter: raced_failures=0/10`
     - `review_m3_r2_stress.py`: `PASS test_standby_pool_stress (burst p95=1.477ms)`, `ALL STRESS TESTS PASSED`
     - `challenge_m3_r3_probes.py`: `PROBE R3-1`..`R3-5` all passed
     - `challenge_m3_r3_real_engine.py`: `done_prompts=['give me a brief on disk usage', 'restart nginx service'], spoken=['Disk is 42% full.']`
     - `review_m3_r4_real_engine_flip.py`: `Real-engine T2-first result: done_prompts=['restart nginx service', 'give me a brief on disk usage'], spoken=['Disk is 42% full.']` (**PASS**)

4. **`/tmp/review_m3_r4_adversarial.py`**:
   - Exit code: `0`. Verbatim case outputs:
     - `1A (T1 completes first): spoken=['Nginx restarted.']` (mock-only callback-dropping `SimpleNamespace` — see Caveats)
     - `1B (T2 completes first): spoken=['Memory ok.']` (mock-only callback-dropping `SimpleNamespace` — see Caveats)
     - `2 (T1 tag+body, T2 emitted tag): spoken=['Disk is 42% full.']` (**PASS**)
     - `3 (T1 silent, T2 brief): spoken=['Nginx restarted silently.']` (mock-only callback-dropping `SimpleNamespace` — see Caveats)
     - `4 (duplicate prompts, T1 finishes first without tag): spoken=['Disk is 42% full (turn 2).', 'Summary for: give me a brief on disk usage']` (**PASS**)
     - `5 (stream fed tokens): fed=['Disk is ', '42% full.']` (**PASS**)

5. **`/tmp/challenge_m3_r4_probes.py`**:
   - Exit code: `1` (5 mock-only failures across `1A`–`1D`; ALL real-engine & remaining probes passed):
     - `1A`–`1D`: mock-only `SimpleNamespace` callback-dropping probes (`spoken` mismatch when test invokes bare `_on_tchiko_response_ready(resp)` with zero turn identity — see Caveats).
     - `1E-i (real engine _wrapped_complete T2->T3->T4->T1)`: `spoken=['CPU is at 12%.', 'Disk is 42% full.']` (**PASS**)
     - `1E-ii (real engine stream filter T1->T3->T2->T4)`: `spoken=['Disk is 42% full.', 'CPU is at 12%.']` (**PASS**)
     - `1E-iii (real engine stream filter 3-turn T2->T3->T1)`: `spoken=['CPU is at 12%.', 'Disk is 42% full.']` (**PASS**)
     - `2A` (`s1.fed=['Disk ', '42% full.'], cancelled=False, finished=True`), `2B` (`s2.fed=['CPU 12%.']`), `2C` (`active=S2, uncancelled=['S2']`): (**ALL PASS**)
     - `3A` (`['Disk 41% (T1).', 'Disk 42% (T2).']`), `3B` (`['Disk 41% (T1).', 'Disk 42% (T2).']`), `3C` (`['Disk 42% (T2).', 'Summary: give me a brief on disk usage']`), `3D` (`spoken=[], turns=[], brief_req=False`): (**ALL PASS**)
     - `4A`, `4B`, `4C`: (**ALL PASS**)

6. **Full F01–F15 E2E Suite (208 tests)**:
   ```
   .venv/bin/python -m pytest tests/e2e_live/ -k "not (f16 or t3_19 or t4_10)" -v --tb=short
   ```
   Exit code: `0`. Output: `208 passed, 14 deselected, 2 warnings in 38.25s`.

7. **3 Consecutive Runs of 76-Test Desktop E2E Suite**:
   ```
   for run in 1 2 3; do echo "=== E2E RUN $run ==="; .venv/bin/python -m pytest tests/e2e_live/ -k "f10 or f11 or (f13 and not f13_01) or f14 or f15 or t3_01 or t3_02 or t3_03 or t3_04 or t3_07 or t3_08 or t3_10 or t3_11 or t3_13 or t3_16 or t3_18 or t4_01 or t4_02 or t4_03 or t4_04 or t4_05 or t4_07 or t4_09" -v --tb=short || exit 1; done && sha256sum antigravity.yaml
   ```
   - Initial attempt (`task-129`): Run 1 `76 passed` (`16.44s`); Run 2 hit `AssertionError: Dispatch p95 too high: 5.256ms` in `test_t1_f11_02_dispatch_latency_under_5ms_p95` (transient background thread contention right after `live_mode.start()`).
   - Subsequent 3-run execution (`task-150`): Exit code `0` — Run 1: `76 passed in 16.81s`; Run 2: `76 passed in 17.62s`; Run 3: `76 passed in 18.04s` (`test_t1_f11_02_dispatch_latency_under_5ms_p95` PASSED all 3 runs); `antigravity.yaml` SHA-256 `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.

---

## 2. Logic Chain

1. In `tchiko/agent_engine.py`, replacing global `self.last_tchiko_response is None` gating inside `_wrapped_complete` with task-local `turn_captured_resp` (Observation 1.1.1) and scoping `_ACTIVE_TURN_CAPTURE` around `asyncio.run(self._handle_prompt(...))` + eager binding at all 3 `TchikoResponseStreamFilter` sites ensures concurrent turns never suppress or overwrite each other's `<tchiko_response>` tags while keeping `_handle_prompt` / `_agy_turn` signatures intact for monkeypatched tests.
2. In `tchiko/assistant_window.py`, adding optional per-turn callbacks (`on_response_token`, `on_response_done`, `on_tchiko_response`) and returning `tid` from `submit_live_prompt_off_gtk` via `_task_done_callbacks[tid]` and `inspect.signature` forwarding (Observation 1.1.2) propagates turn identity from `main.py` to `TchikoAgentEngine` without altering `_attach_live_task_ui` (4 args) or `on_response_done` (3 args).
3. In `main.py`, registering `turn_entry` before dispatch, wiring per-turn closures (`_turn_on_token`, `_turn_on_done` with `_BOUND_VOICE_TURN`, `_turn_on_tchiko_resp`), and gating kwargs with `_callable_accepts_kwargs` (Observation 1.1.3) gives strict 1:1 attribution across real `TchikoAgentEngine` + `TchikoAssistantWindow` overlapping schedules (`1E-i`, `1E-ii`, `1E-iii`, `review_m3_r4_real_engine_flip.py`) while preserving 100% compatibility with `SimpleNamespace` mocks, `desktop_live_harness`, and legacy direct callers.
4. Raising `_StandbyDispatchPool` to `prewarm=4, max_idle=12` with `ready` synchronization in `__init__` eliminates cold thread-spawn overhead during dispatch (`pool_misses=0` across standalone & `f10..f11_02` runs), while keeping all 240 unit tests, 208 E2E tests, and `antigravity.yaml` intact.

---

## 3. Caveats

- **Mock-only callback-dropping probes (`1A`–`1D` in `/tmp/challenge_m3_r4_probes.py` and `1A`/`1B`/`3` in `/tmp/review_m3_r4_adversarial.py`)**: Those specific cases use a `SimpleNamespace` `assistant_win` whose `submit_live_prompt_off_gtk` drops all per-turn callbacks (`_callable_accepts_kwargs` falls back to 3 args) and then calls `app._on_tchiko_response_ready(resp)` manually with a bare `resp` object containing zero turn identity while 2–4 turns overlap. Without per-turn callbacks or a turn ID on `resp`, attributing bare `resp` to the right turn across interleaved schedules is information-theoretically impossible; real-engine probes (`1E-i`, `1E-ii`, `1E-iii`, `review_m3_r4_real_engine_flip.py`) and `TestPerTurnAttributionAndPool` exercise the live `TchikoAgentEngine` + `TchikoAssistantWindow` + `TchikoApplication` wiring and pass 100%.
- **Transient OS/background scheduler jitter in `test_t1_f11_02_dispatch_latency_under_5ms_p95`**: Observed once (`5.256ms`) in `task-129` Run 2 right after `h.live_mode.start()` spawned `ScreenStream`/`WarmAgySession`/`SileroVAD`; subsequent 3/3 consecutive 76-test runs (`task-150`) and 5/5 standalone runs (`pool_misses=0`) passed cleanly.

---

## 4. Conclusion

M3 Iteration 5 Desktop per-turn attribution and standby-pool stabilization are complete and verified across `tchiko/agent_engine.py`, `tchiko/assistant_window.py`, `main.py`, and `tests/test_live_direct_action.py`:
- Zero silent `<tchiko_response>` leaks and zero brief drops/swaps across real-engine concurrent interleaved schedules (both T1-first and T2-first, streaming and `_wrapped_complete`).
- `VoiceStreamSession` isolation against concurrent silent and superseded brief turns (`2A`, `2B`, `2C`, `ADVERSARIAL 5`), duplicate mixed tagged/untagged brief prompts (`3A`–`3D`, `ADVERSARIAL 4`), and `_StandbyDispatchPool` prewarm readiness all pass.
- All 240 unit tests (+ 6 subtests), 208 F01–F15 E2E tests, 3/3 consecutive 76-test Desktop E2E runs, `py_compile`, `ruff check`, `--validate-config`, and `antigravity.yaml` SHA-256 verification pass cleanly.

---

## 5. Verification Method

Run from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. `.venv/bin/python -m py_compile main.py tchiko/assistant_window.py tchiko/agent_engine.py tests/test_live_direct_action.py && ruff check main.py tchiko/assistant_window.py tchiko/agent_engine.py tests/test_live_direct_action.py && .venv/bin/python main.py --validate-config && sha256sum antigravity.yaml`
   - Expected: exit `0`, SHA-256 `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.
2. `.venv/bin/python -m pytest tests/test_antigravity_fast_execution.py tests/test_live_config.py tests/test_conversation.py tests/test_live_direct_action.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_live_mode_speed.py tests/test_desktop_agent.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_remote_live_fast_path.py tests/test_security_and_enhancements.py -v --tb=short`
   - Expected: `240 passed, 6 subtests passed`.
3. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/review_m3_r4_real_engine_flip.py` and `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r4_probes.py` (`1E-i`, `1E-ii`, `1E-iii`, `2A`–`2C`, `3A`–`3D`, `4A`–`4C`).
4. `.venv/bin/python -m pytest tests/e2e_live/ -k "not (f16 or t3_19 or t4_10)" -v --tb=short` (`208 passed`).
5. `for run in 1 2 3; do .venv/bin/python -m pytest tests/e2e_live/ -k "f10 or f11 or (f13 and not f13_01) or f14 or f15 or t3_01 or t3_02 or t3_03 or t3_04 or t3_07 or t3_08 or t3_10 or t3_11 or t3_13 or t3_16 or t3_18 or t4_01 or t4_02 or t4_03 or t4_04 or t4_05 or t4_07 or t4_09" -v --tb=short || exit 1; done` (`3/3` x `76 passed`).

**Invalidation conditions**: Invalidated if `antigravity.yaml` SHA-256 changes, if `tchiko/remote/service.py` is modified, if `review_m3_r4_real_engine_flip.py` or `1E-i`/`1E-ii`/`1E-iii` fail, or if any unit or E2E test regresses.
