# Handoff Report — `challenger_m3_r9_2` (Hard Handoff)

**Verdict: REQUEST_CHANGES**

## 1. Observation

### 1.1 Required Baseline & Stress Verification Results (All Green)

1. **`antigravity.yaml` integrity**:
   - `sha256sum antigravity.yaml` -> `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml` (matches expected hash before and after all runs).
2. **`/tmp/challenge_m3_r5_pool_and_guardrails.py`** (`TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r5_pool_and_guardrails.py`) -> Exit `0`:
   - `1A (50 sequential): done=50, p50=0.013ms, p95=0.021ms, max=0.132ms, idle=4`
   - `1B (50 burst w/ exceptions): started=50, completed=42/42, idle=12<=12, live_voice_threads=12, burst_p95=6.138ms`
   - `1C (shutdown): post_exec=0, live_voice_threads_delta=0`
   - `Desktop guardrail checks passed (instant controls, stale turn/session, CorrectionWindow, VerbalConfirmGate, KillSwitch).`
   - `RC guardrail parity checks passed (instant controls, stale gen, CorrectionWindow, VerbalConfirmGate, KillSwitch).`
   - `VirtualRedCursor + preserve_system_pointer + instant 0.0s drag hop + post-destroy safety passed.`
3. **`/tmp/challenge_m3_rc_r3.py`** (`TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_rc_r3.py`) -> Exit `0`:
   - `PASS: R3 TEST 1` through `PASS: R3 TEST 5` (`ALL R3 DEEP E2EE & CONCURRENCY PROBES PASSED!`).
4. **Unit Suites** (`.venv/bin/python -m pytest tests/test_remote_live_fast_path.py tests/test_desktop_agent.py -v --tb=short`) -> Exit `0`:
   - `32 passed in 1.10s`.
5. **3 Consecutive E2E F10–F14 Stress Passes** (`.venv/bin/python -m pytest tests/e2e_live -k "f10 or f11 or f12 or f13 or f14" -v --tb=short` run 3x sequentially) -> Exit `0`:
   - All 3 consecutive runs passed (`60 passed, 162 deselected` x 3; `grep -c "60 passed"` == `3`; no cross-event-loop errors or flakiness).

### 1.2 Independent Adversarial Empirical Probes

1. **ConnectionPool (`tchiko/model_probe_cache.py:101-278`, `pooled_urlopen`)**:
   - Against a real `HTTP/1.1` `ThreadingMixIn` keep-alive server:
     - 20 sequential `pooled_urlopen` calls reused 1 TCP connection (`reqs=20, tcp_conns=1`).
     - 20 concurrent threads completed cleanly (`reqs=40, tcp_conns=12`, 0 errors).
     - `404` raised `urllib.error.HTTPError`, partial `r.read(5)` closed without poisoning subsequent pooled requests, and `0.05s` timeout on a `0.3s` endpoint raised `TimeoutError`.
2. **`VirtualRedCursor`, `preserve_system_pointer`, instant drag hop, & RBAC (`tchiko/virtual_cursor.py`, `tchiko/desktop_agent.py:1040-1085,1816-1841`)**:
   - `DesktopVisionAgent.execute_remote_input({"action": "drag", "x": 100, "y": 100, "x2": 900, "y2": 800})` with `live_mode.enabled=True, show_virtual_cursor=False`: `preserve_system_pointer` was `True`, `_uinput.drag_norm` received `duration=0.0`, `_restore_pointer_silent` restored `(0.25, 0.75)`, and `on_cursor_event` emitted `('drag', 0.9, 0.8, '(1728, 864)')`.
   - When `_uinput.drag_norm` raised `RuntimeError`, `execute_action`'s `finally:` still restored `(0.25, 0.75)`.
   - RBAC: disabling `capabilities.desktop_automation` blocked `execute_remote_input` (`ok=False`), and disabling `capabilities.bash_execution` blocked `toolkit.run_shell_command` (`ok=False`).
   - `VirtualRedCursor` (`#abc` 3-hex color, `NaN`/`inf` coord clamping, cross-thread `destroy()`) handled edge inputs without crash.
3. **[HIGH] RC Live Mode Deterministic Desktop Parity Gap (`tchiko/remote/service.py:1533,1671`, `tchiko/agent_engine.py:1107`)**:
   - `matched_live_desktop_command("open calculator")` returned `True` (`try_smart_app_or_url_launch` -> `('Launching calculator.', ['/usr/bin/gnome-calculator'])`) and `matched_live_desktop_command("navigate to github.com")` returned `True` (`('Opening github.com in your browser.', ['/usr/bin/xdg-open', 'https://github.com'])`).
   - Sending `live_voice_utterance` over real E2EE WebSocket to `RemoteControlService` backed by a real `TchikoAgentEngine` (with `_run_agy_cli_stream_json` stubbed) produced:
     - `RC cmd='open calculator' -> reply='AGY: open calculator', agy_calls=['open calculator']`
     - `RC cmd='navigate to github.com' -> reply='AGY: navigate to github.com', agy_calls=['open calculator', 'navigate to github.com']`
   - By contrast, Desktop (`main.py:1053-1078`) routes all `matched_live_desktop_command(...)` utterances directly to `desktop_agent.run_goal(...)` with `agy_calls == []`.
4. **[MEDIUM] Leftover `memory["pending_task"]` suppresses instant desktop actions under `live_direct=True` (`tchiko/agent_engine.py:769,3495-3506`)**:
   - With `engine.memory["pending_task"] = {"id": "p1", ...}`, calling `engine.process_prompt_async("scroll down", ..., live_direct=True)` produced:
     - `With pending_task + live_direct=True, 'scroll down' -> res=['AGY: scroll down'], agy_calls=['scroll down']`
5. **[LOW] Empty `full_text` in RC `on_complete` omits `live_voice_stage: idle` (`tchiko/remote/service.py:2230`)**:
   - When `on_complete("")` ran for `from_live_voice=True`, emitted stages were `[{'type': 'live_voice_stage', 'utterance_id': 'empty1', 'stage': 'transcribing', ...}, {'type': 'live_voice_stage', 'utterance_id': 'empty1', 'stage': 'thinking', ...}]` with no `stage: "idle"`.

---

## 2. Logic Chain

1. `ORIGINAL_REQUEST.md` R3 and Acceptance Criteria require that in **both** desktop Live Mode (`main.py`) and Remote Control Live Mode (`tchiko/remote/service.py`), deterministic desktop commands (`matched_live_desktop_command`) execute immediately without invoking Antigravity or any classifier.
2. In `tchiko/remote/service.py:1533,1671`, `is_matched = matched_live_desktop_command(text)` is computed, but unmatched and matched commands alike are dispatched via `self._handle_remote_prompt(..., live_direct=use_direct)` (`live_direct=True`) into `TchikoAgentEngine.process_prompt_async`.
3. Inside `TchikoAgentEngine._handle_prompt` (`tchiko/agent_engine.py`), `_try_handle_slash_commands` (`3503-3504`) only intercepts `exec_mode == "mouse"` and `try_instant_desktop_action(prompt)`, while Tier-1A `try_smart_app_or_url_launch(prompt)` at line `1107` is gated by `if not live_direct and detect_execution_mode(prompt) != "mouse":`.
4. Consequently, deterministic smart app/URL launches (`"open calculator"`, `"navigate to github.com"`, `"open firefox"`) that match `matched_live_desktop_command` are skipped by `_try_handle_slash_commands`, skipped by line `1107` because `live_direct=True`, and fall through to `_run_agy_cli_stream_json` (`1130`) — empirically violating R3/Acceptance Criteria RC parity (`agy_calls=['open calculator', 'navigate to github.com']`).
5. Additionally, in `tchiko/agent_engine.py:769,3495-3506`, `live_direct=True` bypasses `ConversationAnalyzer` (which normally clears or resolves `memory["pending_task"]`), yet `_try_handle_slash_commands` checks `not has_pending_clar` (`3501`), allowing a stale non-live `pending_task` to suppress `try_instant_desktop_action` (`"scroll down"`) and push it to `agy`.

---

## 3. Caveats

- All repository source files, tests, and `antigravity.yaml` were left unmodified (`sha256sum antigravity.yaml` verified unchanged).
- `VirtualRedCursor` GTK/Cairo visual rendering on a live compositor was not manually observed; GTK behavior was verified headless with `VirtualRedCursor` unit tests, edge probes, and `DesktopInputController` pointer preservation tests.
- `_StandbyDispatchPool`, `LiveGuardrails` (`VerbalConfirmGate`, `KillSwitch`, `CorrectionWindow`, RBAC), `ConnectionPool` (`pooled_urlopen`), and `VirtualRedCursor` (`should_use_virtual_red_cursor`, `preserve_system_pointer`, `0.0s` drag hop) all passed every baseline and adversarial stress check.

---

## 4. Conclusion

**Verdict: REQUEST_CHANGES**

While `_StandbyDispatchPool`, `ConnectionPool` (`pooled_urlopen`), `LiveGuardrails`, `VirtualRedCursor`, all baseline unit/challenge scripts (`32/32` unit, `2/2` `/tmp/` suites), and `3/3` consecutive F10–F14 E2E runs (`60 passed` x 3) passed cleanly with `antigravity.yaml` intact, empirical adversarial testing with a real `TchikoAgentEngine` behind `RemoteControlService` reproduced a `[HIGH]` RC Live Mode parity defect:

1. **`[HIGH]` `tchiko/remote/service.py:1533,1671` & `tchiko/agent_engine.py:1107`**: Deterministic app/URL launch commands (`matched_live_desktop_command(...) == True` via `try_smart_app_or_url_launch`, e.g., `"open calculator"`, `"navigate to github.com"`) execute locally on Desktop without Antigravity, but on RC Live Mode invoke `_run_agy_cli_stream_json` instead of `desktop_agent.run_goal`.
   - **Mitigation**: Either handle `is_matched` deterministic desktop commands directly via `desktop_agent.run_goal` in `tchiko/remote/service.py` (mirroring `main.py:_run_matched_live_desktop`, preserving `live_tts_epoch`, `confirmed_destructive`, and `VirtualRedCursor`), or allow `try_smart_app_or_url_launch` in `tchiko/agent_engine.py:1107` when `live_direct=True` (and update `_can_invoke_desktop_run_goal` parity accordingly).
2. **`[MEDIUM]` `tchiko/agent_engine.py:3495-3506`**: Do not let a stale non-live `memory["pending_task"]` disable `try_instant_desktop_action` / `exec_mode == "mouse"` when `live_direct=True`.
3. **`[LOW]` `tchiko/remote/service.py:2230`**: Emit `live_voice_stage(stage="idle")` for `from_live_voice=True` even if `full_text` is empty so the RC UI does not remain stuck in `stage="thinking"`.

---

## 5. Verification Method

Run from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r5_pool_and_guardrails.py`
2. `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_rc_r3.py`
3. `.venv/bin/python -m pytest tests/test_remote_live_fast_path.py tests/test_desktop_agent.py -v --tb=short`
4. `.venv/bin/python -m pytest tests/e2e_live -k "f10 or f11 or f12 or f13 or f14" -v --tb=short` (3 consecutive passes)
5. `sha256sum antigravity.yaml` (must equal `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`)
6. To verify the `[HIGH]` RC parity fix, send `live_voice_utterance` with `client_transcript="open calculator"` and `"navigate to github.com"` to `RemoteControlService` backed by a real `TchikoAgentEngine` (with `_run_agy_cli_stream_json` spied) and assert `agy_calls == []` and `desktop_agent.run_goal` executed them directly.
