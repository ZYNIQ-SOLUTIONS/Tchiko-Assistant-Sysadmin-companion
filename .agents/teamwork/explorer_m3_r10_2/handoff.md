# Handoff Report — `explorer_m3_r10_2` (Hard Handoff)

**Summary:** Two concrete `tchiko/agent_engine.py` fixes are safe and conflict-free: (1) pass `live_direct: bool = False` to `_try_handle_slash_commands` (`756, 3396`) and gate `has_pending_clar` (`3495`) with `(not live_direct)` so stale non-live `pending_task` never disables instant desktop actions or `exec_mode == "mouse"` under `live_direct=True` while leaving `live_direct=False` 100% intact; (2) removing `not live_direct` at `1107` (`try_smart_app_or_url_launch`) conflicts with **zero** F08/F10/F11/F12 or unit tests (and `wants_brief=True` already sets `live_direct=False`), provided `tchiko/remote/service.py:2084-2089` (`_can_invoke_desktop_run_goal`) is aligned in lockstep (or RC handles `is_matched` directly via `desktop_agent.run_goal` like `main.py:1053`).

---

## 1. Observation

### 1.1 `[MEDIUM]` `memory["pending_task"]` / `has_pending_clar` vs. `live_direct` (`tchiko/agent_engine.py:769,3495-3506`)

1. **Where `memory["pending_task"]` is written and cleared**:
   - Written at `tchiko/agent_engine.py:810` (`ConversationAnalyzer.analyze` -> `needs_clarification`), `1993` (`_finalize_clarification_turn` on `<ask_user>`), and `3031` (`_try_external_llm_with_tools` on `trace.asked_user`), and persisted to `config/agent_memory.json`.
   - Cleared at `tchiko/agent_engine.py:476` (`new_session`), `496` (`switch_session`), `801` (`cancel_pending`), and `846` (`clarification_reply`). It is **not** cleared when Live Mode starts or when `process_prompt_async(..., live_direct=True)` runs.
2. **Origin of `has_pending_clar` (`git show d102934`)**:
   - Commit `d1029346` (`tchiko/agent_engine.py:3495-3506`) added `has_pending_clar = bool(self.memory.get("pending_task"))` and guarded `exec_mode == "mouse"` and `try_instant_desktop_action(prompt)` with `not has_pending_clar` (`3501`).
   - Reason: Tier 1 (`_try_handle_slash_commands`, `756`) executes *before* Tier 1B (`ConversationAnalyzer.analyze`, `769-772`). In non-live chat (`live_direct=False`), if a clarification is pending (e.g., `PendingTask` asking for target/confirmation) and the user replies with a short phrase matching `try_instant_desktop_action` (e.g., `"save"`, `"go back"`, `"paste"`, `"type foo"`) or mouse keywords, `not has_pending_clar` prevents Tier 1 from hijacking the clarification reply so it reaches `ConversationAnalyzer.analyze` (`tchiko/conversation.py:665-683`) as `clarification_reply` or `cancel_pending`.
3. **Why `live_direct=True` breaks**:
   - `_handle_prompt` (`756`) calls `await self._try_handle_slash_commands(...)` **without** passing `live_direct`; `_try_handle_slash_commands` (`3396-3406`) has no `live_direct` parameter.
   - At `769`, `if not live_direct:` skips `ConversationAnalyzer.analyze` completely, so `pending_task` is never inspected, merged, expired, or cleared during `live_direct=True`.
   - Yet `_try_handle_slash_commands` (`3495-3506`) unconditionally evaluates `has_pending_clar = bool(self.memory.get("pending_task"))`. When a prior non-live session left `pending_task` non-empty:
     - `try_instant_desktop_action(prompt)` (e.g. `"scroll down"`, `"close this tab"`, `"type hello"`) is skipped at `3501`. Because `detect_execution_mode("scroll down") == "auto"` (`tchiko/live_mode.py:59-77`), Tier 3C (`907`: `self._is_live_mode_active() and detect_execution_mode(prompt) == "mouse"`) also skips it, routing `"scroll down"` directly into Tier 4B `_run_agy_cli_stream_json` (`1128-1130`) — as reproduced in `challenger_m3_r9_2/handoff.md:43-45`.
     - `exec_mode == "mouse"` (e.g. `"click on settings using my mouse"`) is also skipped at `3501`; if `self._is_live_mode_active()` is `False` (e.g., RC Live Mode when host `live_mode.enabled` is `False`, or direct `process_prompt_async(..., live_direct=True)` calls), Tier 3C (`907`) is also skipped and the mouse command falls through to `agy`. Even if `_is_live_mode_active()` is `True`, Tier 3C (`912-914`) lacks `strip_execution_mode_hint(prompt)` and `force_visual=True` (unlike `_try_handle_slash_commands:3512-3536`).
4. **All callers of `_try_handle_slash_commands` (`grep_search`)**:
   - `tchiko/agent_engine.py:756` (`_handle_prompt`, which has `live_direct: bool = False`)
   - `tchiko/agent_engine.py:853` (inside `if not live_direct:`, `clarification_reply`)
   - `tchiko/agent_engine.py:1311` (inside `if not live_direct:`, `_try_contextual_followup`)
   - `tests/test_brain.py:240` and `tests/test_security_and_enhancements.py:190` (positional args, no `live_direct`).

---

### 1.2 `not live_direct` at `tchiko/agent_engine.py:1107` (`try_smart_app_or_url_launch`)

1. **Origin (`git blame` + `m2_plan.md`)**:
   - `git blame -L 1105,1126 tchiko/agent_engine.py` shows line `1107` (`if not live_direct and detect_execution_mode(prompt) != "mouse":`) was introduced in commit `fe99a4b1` (M2).
   - `.agents/teamwork/explorer_m2/m2_plan.md:362` records the exact rationale:
     > "Keep when `not live_direct` (or keep — note that in M3 `matched_live_desktop_command` runs before `process_prompt_async`, and if `live_direct=True` is called directly in a test mocking `WarmAgySession`, skipping 4A-Fallback under `not live_direct` guarantees `live_direct=True` reaches `WarmAgySession`!). Let's guard 4A-Fallback with `if not live_direct and detect_execution_mode(prompt) != "mouse":`."
2. **Caller divergence between Desktop (`main.py`) and RC (`tchiko/remote/service.py`)**:
   - **Desktop (`main.py:1053-1078`)**: When `self.live_mode.is_active and matched_live_desktop_command(transcript)`, spawns `_run_matched_live_desktop` -> `self.engine.desktop_agent.run_goal(...)` directly. It never enters `TchikoAgentEngine.process_prompt_async`, so neither `pending_task` (`3495`) nor `1107` (`not live_direct`) affects Desktop Live Mode.
   - **RC (`tchiko/remote/service.py:1533-1681`)**: Computes `is_matched = matched_live_desktop_command(text)` (`1533`), uses it only to skip `classify_voice_turn` (`1548`) and `offer_noca` (`1590`), and then dispatches **all** commands (matched and unmatched) via `_handle_remote_prompt(..., live_direct=use_direct)` (`1671`) -> `engine.process_prompt_async(..., live_direct=eff_live_direct)`.
   - Consequently, when `use_direct` is `True` (default), `try_smart_app_or_url_launch`-matched utterances (`"open calculator"`, `"navigate to github.com"`, `"open firefox"`) skip `_try_handle_slash_commands` (`3504`), skip `907` (`exec_mode == "auto"`), skip `1107` (`not live_direct`), and invoke `_run_agy_cli_stream_json` (`1130`) — as reproduced in `challenger_m3_r9_2/handoff.md:37-42`.
   - Note also `tchiko/remote/service.py:2074-2089` (`_can_invoke_desktop_run_goal`):
     ```python
     if not live_direct:
         return True
     return detect_execution_mode(clean) == "mouse" or try_instant_desktop_action(clean) is not None
     ```
     This helper was explicitly written (`worker_m3_r3_remote/handoff.md:65`) to mirror `agent_engine.py:1107` so `_handle_remote_prompt` (`2272`) only calls `da.confirm_destructive()` when `process_prompt_async` can actually reach `desktop_agent.run_goal`.
3. **Relationship to `wants_brief` (`tchiko/live_config.py:114-131`)**:
   - `should_use_direct_live_fast_path(config_data, transcript)` (`128-131`) returns `False` whenever `wants_live_brief_or_followup(transcript)` is `True` (or `is_live_casual_talk`, `direct_execute=False`, `command_path="noca"`, or `noca_experiment_enabled()`).
   - Thus, when `wants_brief=True`, `live_direct` is **already `False`** on both `main.py:1082` and `tchiko/remote/service.py:1543`, so line `1107` already ran `try_smart_app_or_url_launch` for `wants_brief=True`. Furthermore, `try_smart_app_or_url_launch` patterns (`desktop_agent.py:334-379`) match `"open <browser> and navigate/search ..."` and anchored `"^(please )?(navigate to|go to|visit|open) <single_token>$"`; phrases like `"explain how to open calculator"` return `None`.
4. **Verification against all F08 / F10 / F11 / F12 and unit tests**:
   - **`tests/test_antigravity_fast_execution.py`** (`TestAgentEngineLiveDirectFastPath`, lines `664-869`): Prompts under `live_direct=True` are `"hi"`, `"clean up"`, `"/sysinfo"`, `""`/`"   "`, `"check memory via command line"`, `"check disk via terminal"`. **None** match `try_smart_app_or_url_launch`.
   - **`tests/test_live_direct_action.py`**: Only line `966` (`test_rc_matched_desktop_skips_classify`) uses `"open firefox"`, where `_handle_remote_prompt` is mocked (`prompts.append(text)`) and `TchikoAgentEngine` is not called. All other `live_direct=True` tests use sysadmin/shell/brief/mouse prompts. **Zero conflict.**
   - **`tests/test_remote_live_fast_path.py`**: Prompts are `"check why nginx failed"`, `"give me a brief on memory usage"`, `"how are you today"`, `"inspect systemd logs"`, `"delete /tmp/foo.log"`, `"delete /tmp/bar.log"`, `"check disk usage"`, `"check memory"`, `"click delete button"`, `"check cpu"`, `"check ram"`. **Zero conflict.**
   - **`tests/e2e_live/test_tier1_features.py` & `test_tier2_boundaries.py` & `test_tier3_pairwise.py` & `test_tier4_scenarios.py` (F08, F10, F11, F12)**:
     - **F08** (`test_t1_f08_01..06`, `test_t2_f08_01..06`): Prompts under `live_direct=True` are `"check that service"`, `"check systemd failed units"`, `"check memory via command line"`, `"click on the settings icon using my mouse"`, `"uname -s"`, `"do something mysterious with no backend"`, `"uname -a # ..."`, `"check systemd units"`. **None** match `try_smart_app_or_url_launch`.
     - **F10** (`test_t1_f10_04..06`, `test_t2_f10_04..06`): `test_t1_f10_05` (`"open firefox and navigate to github"`) explicitly asserts `spawned[0] == ["/usr/bin/firefox", "https://github.com"]` and `h.fake_agy.prompts == []`; `test_t1_f10_06` (`"click on Submit using my mouse"`) has `detect_execution_mode == "mouse"` so `try_smart_app_or_url_launch` returns `None`.
     - **F11** (`test_t1_f11_01..06`): Uses `"check why nginx failed"`, `"check service status {i}"`, `"list running docker containers"`, `"give me a brief on disk usage"`, `"inspect journald logs"`. **Zero conflict.**
     - **F12** (`test_t1_f12_01..06`, `test_t2_f12_01..06`, `test_t3_09/12/14/15/20`, `test_t4_06..08`): Uses `"check why nginx failed"`, instant controls, `"show kernel version"`, `"list open ports"`, `"give me a brief on memory usage"`, `"inspect systemd logs"`, `"inspect system logs"`, `"check memory usage"`, `"check nginx"`. **Zero conflict.**
   - **`tests/test_live_mode.py:385-435`** (`test_unconstrained_goal_uses_antigravity_sdk_when_available`): Patches `HAS_ANTIGRAVITY_SDK = True` and calls `self.engine._handle_prompt("open firefox and navigate to facebook", ...)` with `live_direct=False` (default), asserting `_FakeAgent` (SDK Tier 4A at `agent_engine.py:925`) ran! Because Tier 4A (`925`) precedes Tier 4A-Fallback (`1107`), removing `not live_direct` at `1107` does **not** break `test_live_mode.py:385`, whereas moving `try_smart_app_or_url_launch` into `_try_handle_slash_commands` (`3504`) *without* `live_direct` *would* break `test_live_mode.py:385`.
5. **What `matched_live_desktop_command` matches (`voice_engine.py`, `desktop_agent.py`, `early_start.py`)**:
   - `matched_live_desktop_command(text)` (`tchiko/voice_engine.py:315-330`) returns `True` iff any of:
     1. `try_instant_desktop_action(clean) is not None` (`tchiko/desktop_agent.py:382-431`): `scroll down/up` (`[a lot|more|further]`), `type <text> [and press enter]`, and 17 instant hotkeys (`close window`, `close tab`, `new tab`, `switch/next window`, `refresh/reload`, `go back`, `go forward`, `press enter/escape/space`, `select all`, `copy that/this/selection`, `paste`, `save`, `zoom in/out`, `activities/overview/app launcher`).
     2. `try_smart_app_or_url_launch(clean) is not None` (`tchiko/desktop_agent.py:318-379`, returns `None` if `detect_execution_mode == "mouse"`): `(open|launch|start) <browser> [and] (navigate to|go to|open|visit|load) <site>`, `(open|launch|start) <browser> [and] search [for] <query>`, or anchored `^(please )?(navigate to|go to|visit|open) <target>$` matching `_WELL_KNOWN_SITES`, URLs, domains, or `_APP_ALIASES` (`firefox`, `chrome`, `chromium`, `brave`, `edge`, `browser`, `obsidian`, `files`/`file manager`, `settings`, `calculator`, `vscode`/`vs code`/`code`, `spotify`, `discord`) with `shutil.which` hit.
     3. `detect_execution_mode(clean) == "mouse"` (`tchiko/live_mode.py:31-77`): `using/with/via/by [my/the] mouse|cursor|gui|desktop control`, `use/control/move [my/the] mouse|cursor|desktop`, `click [on]`, `double click`, `right click`, `visually open|click|navigate|type|scroll`.
   - `classify_early_start(partial)` (`tchiko/early_start.py:82-141`): skips `is_destructive_intent(text)` and incomplete mouse clicks; matches `try_instant_desktop_action`, `try_smart_app_or_url_launch` (when not `mouse_mode`), plus `_NAV_RE` / `_OPEN_APP_RE` after 2 agreeing partials.
   - `desktop_agent.run_goal` (`tchiko/desktop_agent.py:2080-2135`) enforces `can_execute_capability("desktop_automation")`, `KillSwitch`, `VerbalConfirmGate` / `is_destructive_intent`, and `should_use_virtual_red_cursor` (`preserve_system_pointer`).

---

## 2. Logic Chain

1. **Objective 1 (`has_pending_clar` under `live_direct=True`)**:
   - From Observation 1.1.2, `has_pending_clar` (`agent_engine.py:3495`) exists solely to protect `ConversationAnalyzer` (`772`) from having non-live clarification replies intercepted by `_try_handle_slash_commands`.
   - From Observation 1.1.3, `live_direct=True` skips `ConversationAnalyzer` (`769`), so checking `not has_pending_clar` at `3501` when `live_direct=True` provides zero clarification benefit and causes stale non-live `memory["pending_task"]` to drop `try_instant_desktop_action` (e.g. `"scroll down"`) and `exec_mode == "mouse"` into `agy`.
   - From Observation 1.1.4, adding `*, live_direct: bool = False` to `_try_handle_slash_commands`, passing `live_direct=live_direct` at `756`, and changing `3495` to `has_pending_clar = (not live_direct) and bool(self.memory.get("pending_task"))` eliminates the `live_direct=True` suppression while leaving all `live_direct=False` call sites (`853`, `1311`, `test_brain.py`, `test_security_and_enhancements.py`, non-live chat) 100% unchanged and leaving `memory["pending_task"]` intact if the user returns to non-live chat.

2. **Objective 2 (`try_smart_app_or_url_launch` at `agent_engine.py:1107`)**:
   - From Observation 1.2.1–1.2.2, `not live_direct` at `1107` was added in M2 (`m2_plan.md:362`) under the assumption that M3 would intercept all `matched_live_desktop_command` utterances *before* `process_prompt_async` (true in `main.py:1053`, false in `tchiko/remote/service.py:1533,1671`).
   - From Observation 1.2.3–1.2.4, removing `not live_direct` at `1107` (`if detect_execution_mode(prompt) != "mouse":`) causes zero conflicts with any F08, F10, F11, F12, or unit test, behaves identically for `wants_brief=True` (since `live_direct` is already `False`), preserves `test_live_mode.py:385` (`HAS_ANTIGRAVITY_SDK=True`, `live_direct=False`), and ensures `live_direct=True` calls to `TchikoAgentEngine` execute deterministic app/URL launches via `desktop_agent.run_goal` (with RBAC/guardrails/`VirtualRedCursor` at `desktop_agent.py:2080-2135`) rather than `agy`.
   - **Important coupling**: If fixing RC parity via `agent_engine.py:1107`, `tchiko/remote/service.py:2084-2089` (`_can_invoke_desktop_run_goal`) must also allow `try_smart_app_or_url_launch(clean) is not None` when `live_direct=True` (simplifying `2082-2089` to `return matched_live_desktop_command(clean)`). Note also that if `HAS_ANTIGRAVITY_SDK` were ever `True` in another environment, `agent_engine.py:925` runs *before* `1107`, so either handling `is_matched` directly in `tchiko/remote/service.py` (mirroring `main.py:_run_matched_live_desktop`) or also allowing `try_smart_app_or_url_launch` before `925` only when `live_direct=True` guarantees SDK-installed parity as well.

---

## 3. Caveats

- Read-only investigation; no source files, tests, or `antigravity.yaml` were modified.
- `tests/e2e_live/test_tier3_invariants.py` referenced in generic searches does not exist; the Tier 3 file is `tests/e2e_live/test_tier3_pairwise.py` (inspected in full).
- Findings are backed by direct file reads (`view_file`, `grep_search`, `git blame`, `git show`) and cross-referenced against `challenger_m3_r9_2/handoff.md`'s empirical reproductions; no code edits or test executions were performed by this explorer.

---

## 4. Conclusion

### Proposed Targeted Changes (for M3 Implementer)

1. **`tchiko/agent_engine.py:756, 3396-3406, 3495` (`[MEDIUM]` `pending_task` fix — preserves non-Live-Mode chat 100%)**:
   - Add `*, live_direct: bool = False` to `_try_handle_slash_commands` (`3396-3406`) and pass `live_direct=live_direct` at `756`.
   - At `3495`, change:
     ```python
     # before
     has_pending_clar = bool(self.memory.get("pending_task"))
     # after
     has_pending_clar = (not live_direct) and bool(self.memory.get("pending_task"))
     ```
2. **`tchiko/agent_engine.py:1107` & `tchiko/remote/service.py:2084-2089` (and/or `is_matched` dispatch in `service.py`) (`[HIGH]` RC parity & `try_smart_app_or_url_launch` under `live_direct=True`)**:
   - At `tchiko/agent_engine.py:1107`, removing `not live_direct` (`if detect_execution_mode(prompt) != "mouse":`) is safe against **all** F08/F10/F11/F12 and unit tests (and `test_live_mode.py:385`).
   - Update `tchiko/remote/service.py:2082-2089` (`_can_invoke_desktop_run_goal`) to `return matched_live_desktop_command(clean)` so RC destructive confirmation parity matches `TchikoAgentEngine`.
   - Optionally (for completeness even if `HAS_ANTIGRAVITY_SDK=True` or to match `main.py` 1:1), handle `is_matched` directly in `tchiko/remote/service.py` via `desktop_agent.run_goal` OR check `try_smart_app_or_url_launch` in `_try_handle_slash_commands` only when `live_direct=True` (never when `live_direct=False`, preserving `test_live_mode.py:385`).

---

## 5. Verification Method

After applying the changes above, run from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. `.venv/bin/python -m pytest -v tests/test_antigravity_fast_execution.py tests/test_live_direct_action.py tests/test_remote_live_fast_path.py tests/test_live_mode.py tests/test_conversation.py tests/test_desktop_agent.py`
2. `.venv/bin/python -m pytest -v tests/e2e_live -k "f08 or f10 or f11 or f12 or f15"`
3. New unit/E2E assertions verifying:
   - With `engine.memory["pending_task"] = {"id": "p1", "original_prompt": "clean up", "question": "Which?"}`:
     - `process_prompt_async("scroll down", ..., live_direct=True)` invokes `desktop_agent.run_goal` and `agy_calls == []`.
     - `process_prompt_async("scroll down", ..., live_direct=False)` still routes through `ConversationAnalyzer` (`clarification_reply`) with `desktop_agent.run_goal` not called (preserving non-Live-Mode chat).
   - Over real E2EE WS (`RemoteControlService` + real `TchikoAgentEngine`), `live_voice_utterance` with `"open calculator"` and `"navigate to github.com"` executes via `desktop_agent.run_goal` with `agy_calls == []`.
4. `sha256sum antigravity.yaml` == `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.
