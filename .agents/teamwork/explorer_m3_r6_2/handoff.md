# Handoff Report — `explorer_m3_r6_2` (Hard Handoff)

**Summary**: Typed non-live GUI prompts (`_dispatch_prompt(..., from_voice=False)`) omit `on_tchiko_response`, causing `TchikoAgentEngine` to fall back to `app._on_tchiko_response_ready` and hijack `turns[-1]` during active live voice briefs (Scenario `6B`); additionally, `main.py` `_on_agent_response_token` and `_on_agent_response_done` lack `from_voice` guards when `voice_engine.is_active` is `True`. Gate `on_tchiko_response=lambda _r: None` via `inspect.signature` when `not from_voice` in `tchiko/assistant_window.py`, and guard unattributed `from_voice=False` paths in `main.py`.

---

## 1. Observation

### 1.1 Typed GUI Dispatch Path (`tchiko/assistant_window.py`)

1. **`submit_inline_prompt` (`tchiko/assistant_window.py:1294-1298`)** forwards `from_voice` to `_dispatch_prompt`:
   ```python
   def submit_inline_prompt(self, prompt: str, from_voice: bool = False) -> None:
       cmd = prompt.strip()
       if cmd:
           self._dispatch_prompt(cmd, from_voice=from_voice)
   ```
   Callers of `submit_inline_prompt` / `_dispatch_prompt` across the repo:
   - `main.py:591` (`run_inline_prompt` ← Ghost quick-input / quick-command): `self.assistant_win.submit_inline_prompt(prompt)` (`from_voice=False`).
   - `tchiko/assistant_window.py:1399` (`submit_external_command`): `self._dispatch_prompt(cmd)` (`from_voice=False`).
   - `tchiko/assistant_window.py:1419` (`_on_send_clicked`): `self._dispatch_prompt(prompt)` (`from_voice=False`).
   - `tchiko/assistant_window.py:1617` (`_render_clarification_card._pick`): `self._dispatch_prompt(answer)` (`from_voice=False`).
   - `main.py:1227` (legacy fallback when `assistant_win` lacks `submit_live_prompt_off_gtk`): `self.GLib.idle_add(assistant_win.submit_inline_prompt, transcript, True)` (`from_voice=True`).

2. **`_dispatch_prompt` (`tchiko/assistant_window.py:1436-1471`)**:
   - Calls `self.engine.process_prompt_async(...)` (`1460-1471`) **without** `live_direct` (defaults to `False`, preserving M2 non-live chat) and **without** `on_tchiko_response` (defaults to `None`).
   - By contrast, `submit_live_prompt_off_gtk` (`tchiko/assistant_window.py:1314-1391`) gates `on_tchiko_response` via `inspect.signature(self.engine.process_prompt_async)` at lines `1359-1368`.
   - `_on_tok_fast` (`1452-1458`) forwards `(tid, tok, from_voice)` to `self.on_response_token`.
   - `_on_response_complete` (`1782-1785`) calls `self.on_response_done(task.prompt, full_raw, task.from_voice)` when no `_task_done_callbacks[tid]` exists.

### 1.2 Engine `<tchiko_response>` Capture & Tag Stripping (`tchiko/agent_engine.py`)

1. **`set_tchiko_response_callback` & `_capture_for_this_turn` (`tchiko/agent_engine.py:318-335, 646-656`)**:
   - `main.py:458` registers `self.engine.set_tchiko_response_callback(self._on_tchiko_response_ready)`.
   - Inside `process_prompt_async._worker._capture_for_this_turn` (`agent_engine.py:646-656`):
     ```python
     self.last_tchiko_response = resp
     cb = on_tchiko_response if on_tchiko_response is not None else self._on_tchiko_response
     if cb is not None:
         cb(resp)
     ```
   - `TchikoResponseStreamFilter` (at `agent_engine.py:965, 1012, 2137`) and `_wrapped_complete` (`659-664`) strip `<tchiko_response>...</tchiko_response>` from visible tokens/`final_text` before `on_complete(final_text)` regardless of `on_tchiko_response`.
   - `_should_append_live_response_tag()` (`agent_engine.py:262-265`) returns `self._is_live_mode_active() and should_speak_live_action(self.config.data, "speak_completions")`. Thus:
     - When Live Mode is inactive: `_should_append_live_response_tag()` is `False`, and `app._on_tchiko_response_ready` returns early because `self.voice_engine.is_active` is `False` (`main.py:1711-1720`).
     - When Live Mode is active with `silent_actions=False` & `speak_completions=True`, `_build_context_brief` (`agent_engine.py:432-433`) appends `LIVE_RESPONSE_TAG_INSTRUCTION` even for `live_direct=False` prompts.
     - Even when `silent_actions=True`, any `<tchiko_response>` emitted in a typed turn triggers `_capture_for_this_turn` -> `self._on_tchiko_response`.

### 1.3 Live Response Handlers (`main.py:434-458, 1661-1971`)

1. **`_on_tchiko_response_ready` (`main.py:1661-1772`)**:
   - When `turn_entry is None` (`bound_mode=False`, lines `1699-1738`), if `turns` (`self._voice_turns`) is non-empty, it selects `active_turn = turns[-1]` (`1705`).
   - In Scenario `6B` (`/tmp/challenge_m3_r5_concurrency.py:738-806`), live voice brief `T1` (`brief_requested=True`) is in `turns`, and concurrent typed chat `T2` (`from_voice=False`) emits `<tchiko_response>TYPED CHAT RESPONSE.</tchiko_response>`. Because `on_tchiko_response` was omitted by `_dispatch_prompt`, `engine._capture_for_this_turn` invokes `app._on_tchiko_response_ready(resp)` (`turn_entry=None`), which matches `active_turn = turns[-1]` (`T1`), sets `T1["spoken"] = True`, speaks `"TYPED CHAT RESPONSE."` (`1772`), and causes `T1`'s real brief (`"Voice Disk 42%."`) to be dropped (`1689-1690`, `1950-1951`).

2. **`_on_agent_response_token` (`main.py:1774-1814`)**:
   - Line `1783`: `if not (from_voice or self.voice_engine.is_active): return`.
   - When `turn_entry is None` and `from_voice=False` while `self.voice_engine.is_active` is `True`:
     - Lines `1801-1809` fall back to `for item in turns: if item.get("turn_id") == tid_int:`. Because `assistant_win._task_seq` (`tid`) and `app._live_voice_turn` (`turn_id`) are separate counters starting at `1`, a typed chat's `tid` can equal an active voice turn's `turn_id` (e.g., after >=1 prior typed chat before a voice turn) and feed typed tokens into `VoiceStreamSession.feed(token)` (`1814`).
     - If `tid == 0`, line `1811` falls back directly to `stream = active_stream`.

3. **`_on_agent_response_done` (`main.py:1816-1970`)**:
   - Under `silent_actions=True` (Scenario `6B`), when `from_voice=False` and `turns` is non-empty (`has_remaining_turns=True`): `bound_turn` is `None`, `elif from_voice and turns:` (`1841`) is skipped, `will_speak` (`1869-1873`) is `False`, line `1933` (`from_voice or not has_remaining_turns`) is `False`, and line `1955` returns early — safe for `_voice_turns`.
   - **However**, when `silent_actions=False` and `voice.speak_completions=True` (`should_speak_live_action(..., "speak_completions") == True`):
     - `will_speak` (`1869-1873`) evaluates to `True` for `from_voice=False` because `(from_voice or self.voice_engine.is_active)` is `True`.
     - Line `1824` reads `engine_resp = self.engine.last_tchiko_response` (which `agent_engine.py:650` STILL overwrites even when `on_tchiko_response=lambda _r: None` is passed).
     - Lines `1899-1910` can `suppressed.popleft()` an active voice turn's suppressed `<tchiko_response>` or select `engine_resp` (the typed chat's `<tchiko_response>`), and line `1959` calls `self._on_tchiko_response_ready(chosen_tagged, force_speak=True)` (or lines `1965-1970` spawn `tchiko-voice-done` to speak `generate_done_summary`), interrupting active voice speech!
   - When `turns` is empty (`not has_remaining_turns`), `silent_actions=False` + `speak_completions=True` with `from_voice=False` would also speak `last_tchiko_response` via `force_speak=True` at `1959`, contradicting suppressing `_on_tchiko_response_ready` in `_dispatch_prompt`.

### 1.4 Existing Tests & Harness Check

- Grep across `tests/` for `_on_tchiko_response_ready`, `_on_agent_response_done`, `_on_agent_response_token`, `submit_inline_prompt`, `TchikoAssistantWindow`:
  - `tests/test_live_direct_action.py:558` explicitly asserts that `app._on_agent_response_done("unrelated ui chat", "ok", False)` does NOT clear `_live_brief_requested`.
  - Every other test calling `_on_agent_response_done` or `_on_agent_response_token` passes `from_voice=True` (or forwards `from_voice=True` from `_route_voice_transcript` in `tests/e2e_live/conftest.py:970-997`).
  - `tests/test_gtk_responsiveness.py:317-320, 365, 399` tests `submit_live_prompt_off_gtk(..., from_voice=True, live_direct=True)` with `MagicMock()` engine, asserting only `live_direct` and `prompt` kwargs.
  - `tests/e2e_live/conftest.py:999-1002` and `tests/test_live_direct_action.py:209-212` mock `assistant_win` with `SimpleNamespace(submit_inline_prompt=...)` (2 args `(prompt, from_voice)`).

---

## 2. Logic Chain

1. From Obs 1.1–1.3, typed non-live GUI chat (`_dispatch_prompt(..., from_voice=False)`) must **never** trigger `app._on_tchiko_response_ready` (neither directly via `engine._on_tchiko_response`, nor indirectly via `_on_agent_response_done` `force_speak=True`).
2. Passing `on_tchiko_response=lambda _r: None` in `_dispatch_prompt` **only when `not from_voice`** (gated via `inspect.signature(self.engine.process_prompt_async)`, mirroring `submit_live_prompt_off_gtk`) prevents `agent_engine.py:651` from falling back to `app._on_tchiko_response_ready`, while leaving `submit_inline_prompt(prompt, from_voice=True)` (Obs 1.1, `main.py:1227` fallback) intact so `from_voice=True` still reaches `app._on_tchiko_response_ready`.
3. From Obs 1.2, `TchikoAgentEngine._wrapped_complete` and `TchikoResponseStreamFilter` still strip `<tchiko_response>` tags from `on_token` / `on_complete`, so typed chat rendering in `TchikoAssistantWindow` (`_render_reply`, `_mirror_to_bubble`, `sessions`, `brain`) is completely unaffected, and `live_direct` remains `False` (non-live M2 chat preserved).
4. From Obs 1.3(2) & 1.3(3), fixing `_dispatch_prompt` alone stops Scenario `6B` (`silent_actions=True`), but leaves two real concurrency gaps in `main.py` when `from_voice=False` runs alongside active voice turns:
   - `_on_agent_response_token` (`1783`) allows `from_voice=False` to match `turn_id` or `active_stream` when `voice_engine.is_active` is `True`.
   - `_on_agent_response_done` (`1869-1970`) allows `from_voice=False` to touch `suppressed`/`retired`/`engine.last_tchiko_response` and speak over active voice turns when `silent_actions=False` and `speak_completions=True`.
   Adding `if turn_entry is None and not from_voice: return` in `_on_agent_response_token` and `if bound_turn is None and not from_voice: return` in `_on_agent_response_done` closes both gaps with zero impact on `from_voice=True` voice paths or existing tests (Obs 1.4).

---

## 3. Caveats

- Read-only investigation; no repository files were edited and no tests were executed by this explorer (`challenger_m3_r5_1` already verified the baseline reproduction).
- `tchiko/agent_engine.py` (M2-owned) still assigns `self.last_tchiko_response = resp` (`agent_engine.py:650`) even when `on_tchiko_response` is `lambda _r: None`. For bound live voice turns (`submit_live_prompt_off_gtk` + `_BOUND_VOICE_TURN`), `main.py:1824` sets `engine_resp = None`, so this is harmless. Only a hypothetical legacy unattributed `submit_inline_prompt(..., from_voice=True)` turn overlapping a typed `from_voice=False` turn whose `<tchiko_response>` was stripped before `on_complete` and without `StreamFilter` would miss `last_tchiko_response` — not a real production path (`TchikoAssistantWindow` provides `submit_live_prompt_off_gtk`).

---

## 4. Conclusion

Apply the following scoped edits within M3 write ownership (`tchiko/assistant_window.py` and `main.py`):

### 4.1 `tchiko/assistant_window.py`

1. **`_dispatch_prompt` (`lines 1460-1471`)** — pass `on_tchiko_response=lambda _r: None` only when `not from_voice` (gated by `inspect.signature`, identical to `submit_live_prompt_off_gtk`):
   ```python
   # Before (lines 1460-1471):
        self.engine.process_prompt_async(
            prompt=prompt,
            ...
            on_phase=lambda phase, text, _id=tid: GLib.idle_add(self._on_phase_update, _id, phase, text),
        )

   # After:
        extra_kwargs: Dict[str, Any] = {}
        if not from_voice:
            try:
                sig = inspect.signature(self.engine.process_prompt_async)
                if "on_tchiko_response" in sig.parameters or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                ):
                    extra_kwargs["on_tchiko_response"] = lambda _r: None
            except (TypeError, ValueError):
                pass

        self.engine.process_prompt_async(
            prompt=prompt,
            ...
            on_phase=lambda phase, text, _id=tid: GLib.idle_add(self._on_phase_update, _id, phase, text),
            **extra_kwargs,
        )
   ```
2. **`submit_live_prompt_off_gtk` (`lines 1359-1368`, defensive symmetry)**:
   Use `effective_tchiko_cb = on_tchiko_response if on_tchiko_response is not None else (None if from_voice else (lambda _r: None))` so calling `submit_live_prompt_off_gtk(..., from_voice=False)` without `on_tchiko_response` is equally isolated, with zero change for `from_voice=True` (`test_gtk_responsiveness.py` passes `from_voice=True`).

### 4.2 `main.py`

1. **`_on_agent_response_token` (`lines 1782-1785`)**:
   ```python
   # Before:
        if not (from_voice or self.voice_engine.is_active):
            return

   # After:
        if turn_entry is None and not from_voice:
            return
        if not (from_voice or self.voice_engine.is_active):
            return
   ```
2. **`_on_agent_response_done` (`lines 1820-1825`)**:
   ```python
   # Before:
        bound_turn = _BOUND_VOICE_TURN.get()
        prompt_key = (prompt or "").strip()

   # After:
        bound_turn = _BOUND_VOICE_TURN.get()
        if bound_turn is None and not from_voice:
            return
        prompt_key = (prompt or "").strip()
   ```
   *(Preserves `test_live_direct_action.py:558` (`from_voice=False` leaves `_voice_turns` and `_live_brief_requested` untouched), keeps `from_voice=True` legacy/fallback `submit_inline_prompt` working, and prevents `silent_actions=False` + `speak_completions=True` typed chat from stealing `suppressed` or speaking `last_tchiko_response` over active voice turns.)*

---

## 5. Verification Method

After applying the fixes in `tchiko/assistant_window.py` and `main.py`, run from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. Syntax check:
   - `.venv/bin/python -m py_compile tchiko/assistant_window.py main.py`
2. Concurrency & regression tests:
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r5_concurrency.py` (Scenario `6A` and `6B` must both pass: `TYPED CHAT RESPONSE.` absent from `spoken`, `Voice Disk 42%.` present in `spoken`)
   - `.venv/bin/python -m pytest tests/test_gtk_responsiveness.py tests/test_live_direct_action.py tests/test_live_mode_enhancements.py tests/test_conversation.py tests/test_live_monitor.py -v --tb=short`
   - Also add/run a unit test verifying: (a) `_dispatch_prompt(..., from_voice=False)` concurrent with an active voice brief does not leak `<tchiko_response>` even when `silent_actions=False, speak_completions=True`, (b) `_dispatch_prompt(..., from_voice=False)` with `tid == active_turn["turn_id"]` does not feed `VoiceStreamSession`, and (c) `submit_inline_prompt(..., from_voice=True)` still invokes `app._on_tchiko_response_ready`.
3. Config integrity check:
   - `sha256sum antigravity.yaml` (must remain `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).

**Invalidation conditions**: Invalidated if `test_gtk_responsiveness.py` fails, non-Live chat fails to strip `<tchiko_response>` or update UI, `submit_inline_prompt(..., from_voice=True)` stops speaking, or `antigravity.yaml` SHA-256 changes.
