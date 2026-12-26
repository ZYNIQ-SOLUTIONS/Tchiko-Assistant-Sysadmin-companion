# Handoff Report — `challenger_m3_r10_2` (Hard Handoff)

**Verdict: REQUEST_CHANGES**

All three R9 RC parity & lifecycle defects (`[HIGH]` deterministic app/URL launch parity, `[MEDIUM]` stale `memory["pending_task"]` suppression under `live_direct=True`, `[LOW]` `live_voice_stage: "idle"` lifecycle), `ConnectionPool`, `VirtualRedCursor`, RBAC gates, `/tmp/` baseline harnesses, and the 34 unit tests in `tests/test_remote_live_fast_path.py` + `tests/test_desktop_agent.py` **passed**.

However, the mandatory **3 consecutive E2E F10–F14 stress gate failed 2 out of 3 sequential runs** on `test_t1_f11_02_dispatch_latency_under_5ms_p95` (`5.204ms` on Run 1, `5.621ms` on Run 3), and empirical profiling localized the latency spike to `main.py:1085-1098` (`submit_handover(..., pre_timeout_sec=0.02, handover_sec=0.001)`), which synchronously blocks the caller thread for up to `14.821ms–17.607ms` awaiting `_pre_dispatch_event` on the standby worker thread.

---

## 1. Observation

### 1.1 Prior R9 Findings Verification & Fresh Adversarial Probe (`/tmp/challenge_m3_r10_rc.py`)

Command: `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r10_rc.py` → Exit `0`:

```text
--- PROBE 1: RC Live Parity (open calculator, navigate to github.com, open firefox) & stale pending_task ---
PASS: Probe 1A/1B (RC deterministic launches + stale pending_task bypass under live_direct=True)
--- PROBE 2: Non-live live_direct=False preserves SDK routing & pending_task clarification ---
PASS: Probe 2 (live_direct=False SDK routing & pending_task clarification preserved)
--- PROBE 3: live_voice_stage: idle across empty/summary-err/unspeakable/exc/cancel/stop/epoch ---
...
PASS: Probe 3 (live_voice_stage: idle across empty/summary-err/unspeakable/exc/cancel/stop/epoch)
--- PROBE 4: ConnectionPool (pooled_urlopen) keep-alive, concurrency, 404, partial read, timeout ---
...
PASS: Probe 4 (ConnectionPool seq_conns=1/15, concurrent=40 ok, 404/partial/timeout ok)
--- PROBE 5: VirtualRedCursor (preserve_system_pointer, 0.0s drag hop, error restore) & RBAC ---
PASS: Probe 5 (VirtualRedCursor 0.0s drag hop, error-path restore, edge inputs, RBAC gates)

ALL M3 R10 ADVERSARIAL RC PARITY, LIFECYCLE, POOL, CURSOR & RBAC PROBES PASSED!
```

Specific empirical facts verified in `/tmp/challenge_m3_r10_rc.py`:
1. **R9 `[HIGH]` Fixed (`tchiko/agent_engine.py:926-944`)**: Real `TchikoAgentEngine` behind `RemoteControlService` over real E2EE WebSocket (`RcTestClient`) executed `"open calculator"`, `"navigate to github.com"`, and `"open firefox"` via `desktop_agent.run_goal` (`Popen` args: `gnome-calculator`, `xdg-open https://github.com`, `firefox`) with `agy_calls == []` and emitted `live_voice_stage` `transcribing` → `thinking` → `idle`.
2. **R9 `[MEDIUM]` Fixed (`tchiko/agent_engine.py:3519`)**: With `engine.memory["pending_task"]` populated, `"scroll down"` over RC Live Mode (`live_direct=True`) executed via `desktop_agent.run_goal` with `agy_calls == []` and `executed_actions[-1]["action"] == "scroll"`. Non-live `live_direct=False` preserved both `HAS_ANTIGRAVITY_SDK` routing (`"LIVE MODE FAST-ACTION ROUTING"` in `system_instructions`, `run_goal_called == []`) and `pending_task` clarification merging.
3. **R9 `[LOW]` Fixed (`tchiko/remote/service.py:2016-2030, 2176-2375`)**: `live_voice_stage: "idle"` was emitted for empty `full_text`, `generate_done_summary` raising `RuntimeError`, un-speakable summary (`"***"`), `_handle_remote_prompt` `RuntimeError` & `asyncio.CancelledError` (`_busy == False`), and `live_stop_control`, while superseded turns (after `live_tts_interrupt`) emitted zero stale `idle` or `live_tts_chunk`/`live_tts_done` messages.
   - *Minor observation (`tchiko/voice_engine.py:613-615`)*: `prepare_speech_text("*** ...")` returns `"..."` and `prepare_speech_text("*** ### https://example.com")` returns `"###"`, so `split_speech_sentences` treats them as speakable and runs `_stream_rc_tts_async` (which still emits `live_tts_done`, so RC client does not hang, though it makes an unnecessary TTS call).
4. **`ConnectionPool` (`tchiko/model_probe_cache.py:101-278`)**: 15 sequential requests reused 1 TCP connection (`seq_conns=1/15`), 40 concurrent requests across 20 threads succeeded with 0 errors, `404` raised `HTTPError`, partial `read(5)` close did not poison subsequent pooled calls, and `0.05s` timeout on a `0.35s` endpoint raised `TimeoutError`.
5. **`VirtualRedCursor` & RBAC (`tchiko/desktop_agent.py:1040-1085, 1632-1650, 1816-1841`)**: `execute_remote_input({"action": "drag", ...})` with `live_mode.enabled=True` set `preserve_system_pointer=True`, passed `duration=0.0` to `_uinput.drag_norm`, restored `(0.25, 0.75)` on both success and `RuntimeError`, handled `VirtualRedCursor(color="#abc")` + `NaN`/`inf` + post-`destroy()` safely, and enforced `permissions.capabilities.desktop_automation=False` (`exit_code=126`) and `bash_execution=False` (`ok=False`).

### 1.2 Baseline & Unit Verification Results (All Green)

1. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r5_pool_and_guardrails.py` → Exit `0`:
   - `1A (50 sequential): done=50, p50=0.013ms, p95=0.014ms, max=0.032ms, idle=4`
   - `1B (50 burst w/ exceptions): started=50, completed=42/42, idle=12<=12, live_voice_threads=12, burst_p95=5.843ms`
   - `1C (shutdown): post_exec=0, live_voice_threads_delta=0`
   - Desktop + RC guardrail parity & `VirtualRedCursor` checks passed.
2. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_rc_r3.py` → Exit `0`:
   - `PASS: R3 TEST 1` through `PASS: R3 TEST 5` (`ALL R3 DEEP E2EE & CONCURRENCY PROBES PASSED!`).
3. `.venv/bin/python -m pytest tests/test_remote_live_fast_path.py tests/test_desktop_agent.py -v --tb=short` → Exit `0`:
   - `34 passed in 1.18s`.

### 1.3 `[HIGH]` 3 Consecutive E2E F10–F14 Stress Runs & Latency Root-Cause Profiling

Command: `.venv/bin/python -m pytest tests/e2e_live -k "f10 or f11 or f12 or f13 or f14" -v --tb=short` (run 3 times sequentially):

- **Run 1 (`task-139`)** → Exit `1`:
  ```text
  FAILED tests/e2e_live/test_tier1_features.py::test_t1_f11_02_dispatch_latency_under_5ms_p95
  ========== 1 failed, 59 passed, 162 deselected, 2 warnings in 11.47s ===========
  AssertionError: Dispatch p95 too high: 5.204ms
  ```
- **Run 2 (`task-148`)** → Exit `0`:
  ```text
  =============== 60 passed, 162 deselected, 2 warnings in 11.33s ================
  ```
- **Run 3 (`task-156`)** → Exit `1`:
  ```text
  FAILED tests/e2e_live/test_tier1_features.py::test_t1_f11_02_dispatch_latency_under_5ms_p95
  ========== 1 failed, 59 passed, 162 deselected, 2 warnings in 11.82s ===========
  AssertionError: Dispatch p95 too high: 5.621ms
  ```

**Empirical Root-Cause Profiling (`task-182`)**:
Wrapping `_route_voice_transcript`, `_StandbyDispatchPool.submit_handover`, and `_dispatch_live_prompt_to_agent` in `main.py` across 3 sequential suite runs yielded (`(total_route_ms, submit_handover_ms, dispatch_fn_ms, utterance_gen)`):
- Profiling Run 1: `p95=0.716ms` (`top6=[(0.185, 0.119, 0.014, 3), (0.326, 0.294, 0.014, 14), (0.332, 0.28, 0.026, 13), (0.716, 0.57, 0.021, 2), (5.66, 5.632, 0.012, 12), (5.839, 5.458, 0.04, 1)]`)
- Profiling Run 2: `p95=0.207ms`
- Profiling Run 3 (**FAILED**): `p95=5.765ms` (`top6=[(0.351, 0.146, 0.033, 1), (0.435, 0.404, 0.012, 21), (1.217, 1.184, 0.013, 24), (5.765, 0.324, 0.049, 27), (14.853, 14.821, 0.032, 26), (17.642, 17.607, 0.05, 28)]`)

*(Note: The in-process `pytest.main` loop in `task-182` subsequently hung inside Run 3 teardown after `test_t1_f11_02` reported and was terminated with `manage_task(kill)`.)*

### 1.4 Final Repository & Config Integrity Checks

- `ls -la config/ | grep -E '\.tmp$'` → empty (`NO_TMP_IN_CONFIG`).
- `sha256sum antigravity.yaml` → `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2` (unchanged).
- `git status --short` → zero modifications to repo source/tests by `challenger_m3_r10_2`.

---

## 2. Logic Chain

1. `ORIGINAL_REQUEST.md` Acceptance Criteria require end-of-speech / transcript arrival → Antigravity dispatch to stay `<5ms` p95 on the mocked/direct path, and M3 Gate 10 Part 2 explicitly requires 3 consecutive sequential F10–F14 E2E passes (`60 passed` x 3) with zero flakiness.
2. In `main.py:1085-1098`, `_route_voice_transcript` calls `self._ensure_direct_dispatch_pool(prewarm=4).submit_handover(..., pre_timeout_sec=0.02, handover_sec=0.001)`.
3. Inside `submit_handover` (`main.py:325-343`), the calling thread synchronously waits on `pre_event.wait(timeout=0.02)` and `handover_event.wait(timeout=0.001)` before returning from `_on_voice_transcript`.
4. Meanwhile, inside `_dispatch_live_prompt_to_agent` (`main.py:1508-1599`), `_pre_dispatch_event.set()` is only called *after* worker wake-up, `_register_voice_turn_brief_state`, `set_agent_busy(True)`, and lock/early-start checks, while `_handover_event.set()` is only called in `finally:` (`main.py:1599`).
5. Under normal multi-thread/GIL contention in the E2E suite (e.g., `ScreenStream` / `AdaptiveBrain` / `FakeRecorderProc` background threads from prior tests, or `desktop_live_harness` teardown not shutting down `app._direct_dispatch_pool`), OS scheduling delays of the worker thread cause `submit_handover` (`pre_event.wait(0.02)`) to block `_on_voice_transcript` for `5.458ms–17.607ms` even though `_dispatch_live_prompt_to_agent` itself takes only `0.012ms–0.050ms`.
6. That directly caused `test_t1_f11_02_dispatch_latency_under_5ms_p95` to fail 2/3 times (`5.204ms`, `5.621ms`) and explains the `32.13ms` transient spike previously seen by `worker_m3_r10_parity` on `test_t1_f11_06_on_voice_transcript_returns_without_blocking_gtk_thread`.

---

## 3. Caveats

- All repository source files, tests, and `antigravity.yaml` were left untouched; only `/tmp/challenge_m3_r10_rc.py` was created outside the repository.
- `task-182` (the ad-hoc multi-run `pytest.main` profiling harness) hung after printing Profiling Run 3 `f11_02` results and was killed; the 3 official sequential CLI runs (`task-139`, `task-148`, `task-156`) all terminated cleanly on their own in `11.33s–11.82s`.
- Live Wayland compositor visual rendering of `VirtualRedCursor` was not observed interactively; headless `VirtualRedCursor` and `DesktopInputController` behavior were verified empirically.

---

## 4. Conclusion

**Verdict: REQUEST_CHANGES**

- **Resolved (Verified)**: All 3 R9 RC parity & lifecycle defects (`tchiko/agent_engine.py:926-944`, `tchiko/agent_engine.py:3519`, `tchiko/remote/service.py:2016-2030, 2176-2375`), `ConnectionPool`, `VirtualRedCursor`, RBAC, guardrails, `/tmp/` harnesses, and the 34 unit tests in `test_remote_live_fast_path.py` + `test_desktop_agent.py` pass cleanly.
- **Blocking `[HIGH]` Defect**:
  - **`main.py:325-343, 1085-1098` (`_StandbyDispatchPool.submit_handover` / `_route_voice_transcript`)**: Synchronous `pre_event.wait(timeout=0.02)` + `handover_event.wait(timeout=0.001)` in `submit_handover` causes `test_t1_f11_02_dispatch_latency_under_5ms_p95` to fail intermittently (`5.204ms`, `5.621ms` p95; up to `17.6ms` `submit_handover` wait observed empirically) — failing the required 3x consecutive F10–F14 E2E stress gate (1/3 passed, 2/3 failed).
  - **Recommended Mitigation**: Make `_route_voice_transcript` truly non-blocking on the GTK/caller thread (`pre_timeout_sec=0.0, handover_sec=0.0` or asynchronous handover using `submit(..., handover_sec=0.0)` while relying on the existing `_voice_transcript_lock` / `_live_voice_turn` / `_register_voice_turn_brief_state` turn-ordering invariants), or cap/eliminate the blocking `pre_event.wait` so `_on_voice_transcript` returns in `<1ms` deterministically regardless of worker thread wakeup jitter; also ensure `desktop_live_harness` teardown shuts down `app._direct_dispatch_pool` cleanly.

---

## 5. Verification Method

Run sequentially from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r5_pool_and_guardrails.py`
2. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_rc_r3.py`
3. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r10_rc.py`
4. `.venv/bin/python -m pytest tests/test_remote_live_fast_path.py tests/test_desktop_agent.py -v --tb=short`
5. Run 3 times sequentially (all 3 must pass `60 passed` with zero `test_t1_f11_02` failures):
   `.venv/bin/python -m pytest tests/e2e_live -k "f10 or f11 or f12 or f13 or f14" -v --tb=short`
6. `ls -la config/ | grep -E '\.tmp$'` (must be empty) and `sha256sum antigravity.yaml` (must equal `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).
