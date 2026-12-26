# Handoff Report — `explorer_m3_r8_3` (Hard Handoff)

**Core Findings:** Beyond `Probe 7` (`_speak_done` at `main.py:2233-2238`) and `Probe 3` gap 3 (`main.py:1374-1429`), `main.py` contains **seven** remaining delayed/background speech or dispatch leak vectors when `silent_actions=False` or during `"stop talking"` / `live_mode.stop()` / `"off"` / `quit()` races (`_on_agent_tool_progress`, `_on_desktop_step_narrate`, `speak_ack` after 180ms wait, `submit_inline_prompt` `GLib.idle_add` fallback, `_on_tchiko_response_ready`, `_on_agent_response_done`'s `force_speak=True` sibling path at line `2227`, and `_on_agent_response_token` + `_greet_live`). Crucially, fixing `_speak_done` with a naive `self._live_turn_is_current(turn_id)` check (suggested in `challenger_m3_r7_1/handoff.md:93`) would break overlapping-brief tests in `tests/test_live_direct_action.py:569,837,1101,1276`; instead, capturing `(spawn_cancel_epoch, spawn_live_turn)` at thread-spawn time reconciles both `Probe 7` (`supersede_2b`) and all existing tests.

---

## 1. Observation

### 1.1 `main.py` — `_on_agent_tool_progress` (`732-738`) and `_on_desktop_step_narrate` (`752-760`)

- **`_on_agent_tool_progress` (`main.py:732-738`)**:
  ```python
  def _on_agent_tool_progress(self, tool_name: str, tool_args: str) -> None:
      """Give a brief, friendly spoken update whenever Tchiko runs an action/tool."""
      if not self.voice_engine.is_active:
          return
      if not should_speak_live_action(self.config.data, "speak_progress"):
          return
      self.voice_engine.narrate_action(tool_name, tool_args)
  ```
  - **Call sites**:
    1. `main.py:447` → `TchikoAssistantWindow(..., on_tool_progress=self._on_agent_tool_progress)` → `tchiko/assistant_window.py:1432, 1536` queues `GLib.idle_add(self._on_tool_update, _id, name, args)` → `tchiko/assistant_window.py:1760-1764` invokes `self.on_tool_progress(name, args)` asynchronously on the GTK main loop.
    2. `main.py:1422` (`else:` fallback when `assistant_win is None`): `on_tool_call=lambda n, a: self._on_agent_tool_progress(n, a)` on `TchikoAgentEngine` worker thread.
    3. `tests/e2e_live/conftest.py:992`: `on_tool_call=lambda n, a: app._on_agent_tool_progress(n, a)`.
    4. `tests/test_live_direct_action.py:256`: direct call `app._on_agent_tool_progress("run_bash", "ls")`.
  - **Observed gaps when `silent_actions=False` and `speak_progress=True`**:
    - On `"stop talking"` (`ctrl == "mute_speech"`, `main.py:917-920`), `_cancel_active_voice_stream(mute_pending=True)` raises `_voice_speech_mute_turn` and marks `_voice_turns[*]["speech_muted"] = True`, and `self.voice_engine.stop_speaking()` resets `voice_engine._is_speaking = False`, while `self.voice_engine.is_active` **remains `True`**. Any queued `GLib.idle_add(self._on_tool_update, ...)` or worker `on_tool_call` immediately passes `self.voice_engine.is_active` and `narrate_action()` (`tchiko/voice_engine.py:2995`: `if self._is_speaking ... return None`) and calls `self.speak(brief, blocking=False)`.
    - On `live_mode.stop(background=True)` (`tchiko/live_mode.py:438-499`), `live_mode._active` becomes `False` synchronously while `voice_engine.stop_live()` runs later on `tchiko-live-stop`; similarly `_on_live_mode_state("off", ...)` in tests may run with `voice_engine.is_active` still `True` or `live_mode.is_active == False`. `_on_agent_tool_progress` checks neither `live_mode.is_active is False`, `_quitting`, `_voice_speech_mute_turn`, nor per-turn `speech_muted` / `completed`.
    - Furthermore, `submit_live_prompt_off_gtk` (`tchiko/assistant_window.py:1355-1446`) has per-turn `on_response_token`, `on_response_done`, `on_tchiko_response`, **but no per-turn `on_tool_progress`**, so a delayed `GLib.idle_add(self._on_tool_update, tid_1, ...)` from muted/completed `T1` arriving after `T2` starts cannot distinguish `T1` from `T2`.

- **`_on_desktop_step_narrate` (`main.py:752-760`)**:
  ```python
  def _on_desktop_step_narrate(self, narration: str) -> None:
      ...
      if self.voice_engine.is_active and should_speak_live_action(self.config.data, "speak_progress"):
          self.voice_engine.speak(narration, blocking=False)
  ```
  - **Call sites**: `main.py:493` (`engine.set_desktop_callbacks(..., on_narrate=self._on_desktop_step_narrate)` invoked in `tchiko/agent_engine.py:915, 1080, 2874, 3525`) and `main.py:1692` inside `_run_matched_live_desktop` (`lambda _i, _k, n: n and self._on_desktop_step_narrate(n)`).
  - **Observed gaps when `silent_actions=False` and `speak_progress=True`**:
    - Does not check `getattr(getattr(self, "live_mode", None), "is_active", True) is not False`, `not getattr(self, "_quitting", False)`, `_voice_turn_is_muted`, or `_live_turn_is_current`.
    - `_run_matched_live_desktop` (`main.py:1690-1695`) does not register an entry in `_voice_turns` and calls `_on_desktop_step_narrate(n)` without `turn_id`; if `"stop talking"` or `"off"` or `2B` supersede fires mid-`run_goal`, a step narration before `cancel()` takes effect still speaks.

### 1.2 `main.py` — `submit_inline_prompt` fallback (`GLib.idle_add`, `1408-1414`) & Pre-Dispatch TOCTOU (`1374-1429`)

- **`main.py:1408-1414`**:
  ```python
  elif assistant_win is not None:
      if getattr(assistant_win, "_destroyed", False):
          return
      self.GLib.idle_add(assistant_win.submit_inline_prompt, transcript, True)
      if getattr(assistant_win, "_destroyed", False):
          return
      dispatched = True
  ```
  - Schedules `assistant_win.submit_inline_prompt` directly on the GTK main loop.
  - `assistant_win.submit_inline_prompt` (`tchiko/assistant_window.py:1302-1308`) only checks `if getattr(self, "_destroyed", False): return` and immediately calls `self._dispatch_prompt(cmd, from_voice=True)`.
  - If `_on_live_mode_state("off")` or `live_mode.stop()` or `quit()` fires **after** `GLib.idle_add` (`1411`) and **before** the GTK main loop executes the idle callback, `submit_inline_prompt` still executes `engine.process_prompt_async(...)` after Live Mode is OFF / quitting (and after `_on_live_mode_state("off")` already marked `turn_entry["completed"] = True` and cleared `_voice_turns`, causing `matched_entry is None` when it later finishes!).
- **Sibling pre-dispatch TOCTOU (`Probe 3` gap 3, `main.py:1374-1429`)**:
  - `main.py:1374-1380` checks `aborted` under `_get_brief_state_lock()` and releases the lock before calling `off_gtk_submit(...)` (`1392`) or `self.engine.process_prompt_async(...)` (`1419`).
  - `tchiko/assistant_window.py:1355-1446` (`submit_live_prompt_off_gtk`) checks `self._destroyed` at `1366, 1373, 1424`, but has no `abort_check` predicate before `self.engine.process_prompt_async(...)` (`1429`).

### 1.3 `main.py` — `_on_tchiko_response_ready` (`1899-2018`), `_on_agent_response_token` (`2020-2071`), and `_on_agent_response_done` (`2073-2239`)

- **`_on_tchiko_response_ready` (`main.py:1899-2018`)**:
  - `bound_mode` (`1916-1941`): checks `turn_entry.get("completed")`, `stream_cancelled`, `speech_muted`, and `can_speak = (brief_active or self.voice_engine.is_active) and ...`. Missing: `not getattr(self, "_quitting", False)`, `getattr(getattr(self, "live_mode", None), "is_active", True) is not False`, and `_voice_turn_is_muted_locked(self, turn_entry.get("turn_id"))`. Notably, `live_mode.stop(background=True)` sets `live_mode._active = False` synchronously (`tchiko/live_mode.py:438`) BEFORE `_on_live_mode_state("off")` runs on `tchiko-live-stop` (`499`) — during that window `turn_entry` is not yet marked `completed`/`speech_muted`.
  - Unbound `else:` branch (`1942-1985`):
    - When `turns` is empty (`active_turn is None`, e.g., after `_on_live_mode_state("off")` or `quit()` cleared `_voice_turns`, or after a muted turn was popped), `can_speak` at `1954-1957` depends solely on `self.voice_engine.is_active` and `should_speak_live_action(self.config.data, "speak_completions")`. If `silent_actions=False` and `speak_completions=True`, `"stop talking"` leaves `voice_engine.is_active=True`, and `live_mode.stop(background=True)` leaves `voice_engine.is_active=True` until `_stop_locked` reaches `stop_live()`. A late `<tchiko_response>` arriving with `turns == []` still calls `self.voice_engine.speak(...)` at `2018`!
    - When `force_speak=True` (`1944-1946`, called from `_on_agent_response_done:2227`), all turn/mute/active checks are bypassed and line `2018` speaks unconditionally.
  - Note on `2018`: `self.voice_engine.speak(...)` runs outside `_get_brief_state_lock()` (`1984`). In `tchiko/voice_engine.py:2661`, `speak()` reads `self._speak_epoch` when invoked, so any `speak()` call issued *after* `stop_speaking()` acquires the new epoch and will play.
- **`_on_agent_response_done` (`main.py:2073-2239`)**:
  - **`force_speak=True` sibling leak (`2218-2228`)**: If `matched_entry is None` (e.g., `_on_live_mode_state("off")` or `quit()` already cleared `_voice_turns` while `submit_inline_prompt` or an evicted turn was running), `already_spoken` at `2121` is `False` (since `"off"`/`quit()` reset `_tchiko_response_spoken = False`, and `"stop talking"` never sets it), `from_voice` is `True`, and neither `live_mode.is_active is not False`, `_quitting`, nor `_voice_turn_is_muted_locked` is checked before calling `_on_tchiko_response_ready(chosen_tagged, force_speak=True)` (`2227`)!
  - **`_speak_done` / `tchiko-voice-done` (`2233-2238`, Probe 7)**: Spawns daemon thread around blocking `self.voice_engine.generate_done_summary(prompt, full_reply)` (which calls `_quick_llm_humanize(..., timeout=3)` at `tchiko/voice_engine.py:3086-3095`) and calls `self.voice_engine.speak(summary, ...)` without checking `_quitting`, `live_mode.is_active is not False`, `_voice_turn_is_muted_locked`, `matched_entry` mute/cancel flags, or whether a newer voice turn superseded (`_voice_stream_cancel_epoch` / `_live_voice_turn` changed while `generate_done_summary` was blocked).
- **`_on_agent_response_token` (`main.py:2020-2071`)**:
  - Under `_get_brief_state_lock()` (`2034-2068`), does not check `getattr(getattr(self, "live_mode", None), "is_active", True) is False` or `getattr(self, "_quitting", False)` — so during `live_mode.stop(background=True)` before `_on_live_mode_state("off")` cancels `_active_voice_stream`, tokens continue calling `stream.feed(token)`.
  - In the `else:` branch (`2067-2068`, reached when `turn_entry is None` and `tid == 0`, as in `submit_inline_prompt` fallback or `tests/e2e_live/conftest.py:993`), `stream = active_stream` is assigned without checking `_voice_turn_is_muted_locked(self, getattr(self, "_active_voice_stream_turn_id", None))` or `live_mode.is_active is not False`.

### 1.4 `main.py` — `speak_ack` (`1471-1486`)

- **`main.py:1471-1482`**:
  ```python
  with self._get_brief_state_lock():
      suppress_ack = bool(turn_entry.get("speech_muted") or turn_entry.get("stream_cancelled"))
  if speak_ack and not suppress_ack and self.voice_engine.should_speak_ack(transcript):
      ack = self.voice_engine.generate_start_ack(transcript)
      self.ghost_win.show_speech_bubble(...)
      if ack_cancel is None or not ack_cancel.wait(timeout=0.18):
          with self._get_brief_state_lock():
              suppress_ack = bool(turn_entry.get("speech_muted") or turn_entry.get("stream_cancelled"))
          if not suppress_ack:
              self.voice_engine.speak_ack(ack)
  ```
- **Observed gaps when `silent_actions=False` and `speak_acknowledgements=True`**:
  1. During the 180ms `ack_cancel.wait(timeout=0.18)`, if `T2` supersedes `T1` (`_route_voice_transcript` calls `_cancel_active_voice_stream(mute_pending=False)` at `main.py:972`), `_cancel_active_voice_stream` does **not** set `ack_cancel`, `speech_muted`, or `stream_cancelled` when `T1` has no `stream` (`stream_tts=False` or `prefer_tchiko_response_tag=True`). After 180ms, `T1` wakes up with `suppress_ack == False` and calls `speak_ack(ack)` on top of `T2`.
  2. Neither pre-wait (`1472`) nor post-wait (`1480`) checks `live_mode.is_active is not False`, `self._live_turn_is_current(turn_id)`, `_voice_turn_is_muted_locked(self, turn_id)`, `turn_entry.get("completed")`, `self.voice_engine.is_active`, or `not getattr(self, "_quitting", False)`.

### 1.5 Other Delayed / Background / Idle Callbacks in `main.py` and `tchiko/assistant_window.py`

| Location | Mechanism | Status / Finding |
|---|---|---|
| `main.py:714, 717-719` (`_greet_live`) | `on_started` on `tchiko-live-start` thread (`tchiko/live_mode.py:291-292`) | **Gap (Low)**: Only checks `self.voice_engine.is_active and not silent_actions_enabled(...)`. Missing `live_mode.is_active is not False`, `not _quitting`, and `_voice_turn_is_muted` after `live_mode.py:291` releases checks. |
| `main.py:495, 762-769, 2240` (`_on_voice_config_sync` & `quit()`) | `self.config.subscribe(self._on_voice_config_sync)` | **Gap (Low)**: `quit()` never unsubscribes `_on_voice_config_sync` (`ConfigManager.unsubscribe` exists at `tchiko/config_manager.py:794`) and sets no `_quitting` flag, so a post-quit `config.save()` could call `live_mode.start(background=True)`. |
| `main.py:1131-1134` (`intent == "talk"` `speak`) | `tchiko-voice-router` thread | **Tiny TOCTOU**: Lock released at `1131` before `self.voice_engine.speak(reply, blocking=False)` at `1134`; missing `_quitting` check. |
| `main.py:1184-1193` (`_maybe_noca_then_route`) | `tchiko-voice-router` thread | Checks `is_active`, `_live_turn_is_current`, `_voice_turn_is_muted`. **Must NOT** gate on `live_mode.is_active` due to `tests/test_noca_live.py:228`. Add `not _quitting` only. |
| `main.py:501-505, 704-707` (`_deliver_watchdog_alert`) | `GLib.idle_add` | UI-only; could skip when `_quitting`. |
| `main.py:596-606, 624, 846` | `GLib.idle_add` | `assistant_win.set_remote_connected` (`278`) and `set_voice_active` (`1292`) both guard `getattr(self, "_destroyed", False)`. |
| `tchiko/assistant_window.py:193, 197, 571-606, 635-723, 789-801, 1083-1119, 1193-1244, 1621-1653, 1751-1875, 1914-1977` | `GLib.timeout_add_seconds`, `GLib.timeout_add(35 / 350)`, `GLib.idle_add`, background probe threads | All UI timers/idle callbacks check `_destroyed`; `_on_live_monitor_destroy` (`587-628`) sets `_destroyed = True`, removes `_telemetry_timer_id`, `_live_monitor_timer_id`, `task.flush_id`, clears `_active_tasks` / `_task_done_callbacks` / `_aborted_live_tids`, and unsubscribes `LIVE_LOG`, `_live_mode`, and `config`. Verified safe against Gtk-CRITICALs (`tests/test_gtk_responsiveness.py:381-425`). |

### 1.6 `submit_live_prompt_off_gtk` (`tchiko/assistant_window.py:1355-1446`) & `process_prompt_async` (`tchiko/agent_engine.py:612-730`) Test Compatibility Constraints

1. **`TchikoApplication.__new__` partial stubs** (`tests/test_live_direct_action.py:180-251, 1832`; `tests/e2e_live/conftest.py:952-1002`; `tests/test_noca_live.py:219-250`; `tests/test_live_mode_speed.py:722-810`):
   - Tests construct `TchikoApplication` without `__init__`, omitting `_brief_state_lock`, `_voice_turns`, `_voice_speech_mute_turn`, `_voice_stream_cancel_epoch`, `_quitting`, etc., and mock `app.GLib = SimpleNamespace(idle_add=lambda fn, *args: fn(*args))` (positional args only, no `**kwargs`).
   - All new state checks in `main.py` MUST use `getattr(self, ..., default)` and module-level/lazy lock helpers (`self._get_brief_state_lock()`), and `GLib.idle_add` calls MUST pass a zero-arg closure returning `False`.
2. **Overlapping-brief tests vs `Probe 7` (`supersede_2b`)**:
   - `tests/test_live_direct_action.py:569-597` (`T1` brief + `T2` silent, untagged `T1` completes second -> `T1` **must** speak via `_speak_done`), `837-868` (`T2` brief + `T1` brief reverse completion -> both speak), `1101-1209` (interleaved real-engine brief + silent), and `1276-1305` (`T2` brief emits `<tchiko_response>`, then `T1` brief completes untagged via `_speak_done` -> **both** speak, `len(app._spoken) == 2`) all require an earlier brief `T1` (`turn_id=1 < _live_voice_turn=2..4`) to still speak when `T2` arrived *before* `T1` completed.
   - Contrast with `/tmp/challenge_m3_r7_edge.py:889-902` (`Probe 7`, `supersede_2b`): `T1` entered `generate_done_summary`, and *while it was blocked*, `T2` arrived via `_on_voice_transcript`, bumped `_live_voice_turn` and `_voice_stream_cancel_epoch`, and spoke.
3. **`tests/test_noca_live.py:228, 252-296` (`_talk_is_stopped`)**:
   - Sets `app.live_mode = SimpleNamespace(is_active=False, upgrade=None)` alongside `app.voice_engine.is_active = True` and tests `_route_voice_transcript` for both `"talk"` and NOCA `"task"`. `_talk_is_stopped` (`live_mode.is_active is False and not voice_engine.is_active`) and `_maybe_noca_then_route` MUST NOT reject on `live_mode.is_active is False` alone.
4. **`tests/test_live_direct_action.py:1815` (`test_live_mode_off_cancels_stream_and_clears_inflight_brief_turns`)**:
   - Sets `app.voice_engine.is_active = False` and calls `app._on_live_mode_state("off", "Stopped")` **without** setting `app.live_mode.is_active = False`. Thus `_on_live_mode_state("off")` MUST continue clearing/muting turns regardless of `live_mode.is_active`.
5. **`tests/e2e_live/conftest.py:999-1002` & `test_tier1_features.py:1330-1344` & `test_tier4_scenarios.py:55-62`**:
   - `desktop_live_harness.assistant_win` is a `SimpleNamespace` with `submit_inline_prompt` (no `submit_live_prompt_off_gtk`), and tests monkeypatch `assistant_win.submit_inline_prompt` directly. So the `GLib.idle_add` fallback closure in `main.py:1411` MUST still call `assistant_win.submit_inline_prompt(transcript, True)` when not aborted.
6. **`submit_live_prompt_off_gtk` (`tchiko/assistant_window.py:1355-1446`) & `process_prompt_async` (`tchiko/agent_engine.py:612-730`)**:
   - `tests/test_gtk_responsiveness.py:317-425` and `tests/test_live_direct_action.py:419, 630, 643, 1852, 1864` require:
     - `submit_live_prompt_off_gtk(prompt, *, from_voice=True, live_direct=True, ...)` keeps all existing parameters optional with defaults, preserves `_task_seq_lock` FIFO ordering (`tid = 1..N`), returns `None` on `_destroyed` / empty prompt, returns `False` only when aborted by an optional `abort_check` (note `main.py:1405` checks `res is False`, so `lambda *_a, **_k: None` mocks still work), and passes `prompt=...` and `live_direct=...` as **keyword** args to `self.engine.process_prompt_async`.
     - `engine.process_prompt_async` MUST keep `live_direct: bool = False` in `inspect.signature` (`tests/e2e_live/conftest.py:979`, `test_tier1_features.py:996, 1051, 1092`), keep `on_tchiko_response: Optional[...] = None`, keep `completed = True` before `on_complete(final_text)` (`test_live_direct_action.py:1871`), and preserve 100% of `live_direct=False` behavior (`test_tier1_features.py:1810-1905`).
   - Also in `main.py:1389-1391`, checking `_callable_accepts_kwargs(off_gtk_submit, "on_response_token", "on_response_done", "on_tchiko_response")` should keep optional new kwargs (`abort_check`, `on_tool_progress`) guarded by separate `_callable_accepts_kwargs` checks so mocks declaring only the 3 existing kwargs continue working.

---

## 2. Logic Chain

1. From **Obs 1.1**, `_on_agent_tool_progress` (`main.py:732-738`) and `_on_desktop_step_narrate` (`main.py:752-760`) only gate on `self.voice_engine.is_active` and `should_speak_live_action(..., "speak_progress")`. Because `"stop talking"` leaves `voice_engine.is_active=True` and resets `_is_speaking=False`, and `live_mode.stop(background=True)` leaves `voice_engine.is_active=True` until `tchiko-live-stop` runs, both functions leak speech when `silent_actions=False` and `speak_progress=True`. Adding per-turn `on_tool_progress` attribution in `submit_live_prompt_off_gtk` (`_task_tool_callbacks`) plus `turn_id` attribution in `_run_matched_live_desktop` and lock-checked mute/`live_mode.is_active`/`_quitting` guards closes all delayed tool/desktop narration leaks.
2. From **Obs 1.2**, scheduling `assistant_win.submit_inline_prompt` directly via `GLib.idle_add` (`main.py:1411`) leaves an unguarded window between `1411` and GTK idle execution; similarly `1378→1392/1419` (`Probe 3` gap 3) leaves a micro-TOCTOU before `process_prompt_async`. Wrapping `1411` in an abort-checked idle closure (with `_rollback_voice_turn_brief_state` on abort), adding an `abort_check` predicate to `submit_live_prompt_off_gtk`, and re-checking `aborted` under lock in the `else:` branch (`1415`) eliminates post-`"off"` / post-`quit()` agent dispatch without breaking `test_tier1_features.py:1330` or `test_gtk_responsiveness.py`.
3. From **Obs 1.3** and **Obs 1.6 (#2)**, `_on_tchiko_response_ready`, `_on_agent_response_token`, and `_on_agent_response_done` (`2227` `force_speak=True` and `2233-2238` `_speak_done`) lack `live_mode.is_active is not False`, `_quitting`, and mute-watermark checks (especially when `matched_entry is None` or `turns == []`). However, gating `_on_tchiko_response_ready` or `_speak_done` on `self._live_turn_is_current(turn_id)` would break `test_live_direct_action.py:591,865,1197,1302`. Capturing `(spawn_cancel_epoch, spawn_live_turn)` when `_speak_done` is spawned and verifying they are unchanged after `generate_done_summary()` returns stops `Probe 7 (supersede_2b)` while preserving all overlapping-brief tests (because `_on_agent_response_done` does not bump `_live_voice_turn` or `_voice_stream_cancel_epoch`, and overlapping turns in those tests started *before* `T1` spawned `_speak_done`).
4. From **Obs 1.4**, `speak_ack` (`main.py:1471-1482`) sleeps up to `0.18s` on `ack_cancel.wait(0.18)` and only checks `turn_entry["speech_muted"]` / `stream_cancelled`, which are not set when a silent/tagged turn is superseded by `T2` (`mute_pending=False`, `turn_stream=None`). Gating both pre-wait and post-wait `speak_ack` on `live_mode.is_active is not False`, `self.voice_engine.is_active`, `not _quitting`, `self._live_turn_is_current(turn_id)`, `not _voice_turn_is_muted_locked(self, turn_id)`, and `not turn_entry.get("completed")` (plus signalling `ack_cancel` on supersede in `_cancel_active_voice_stream`) prevents stale ack speech.
5. From **Obs 1.5**, `_greet_live` (`main.py:717-719`) and `_on_voice_config_sync` / `quit()` (`main.py:495, 762, 2240`) have minor lifecycle gaps (`live_mode.is_active` / `_quitting` / `config.unsubscribe`), while `tchiko/assistant_window.py` timers and idle callbacks already guard `_destroyed` and clean up in `_on_live_monitor_destroy`.

---

## 3. Caveats

- **Read-only audit**: Zero repository files were modified (`sha256sum antigravity.yaml` verified unchanged at `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).
- **Scope boundary**: `tchiko/voice_engine.py:2976-2991` (`speak_ack`'s blocking `synthesize_clone_wav()` HTTP call before `play_wav_bytes` / `speak`), `tchiko/agent_engine.py`'s global `self._on_desktop_narrate` callback (shared across concurrent `desktop_agent` goals if not bound per-turn), and `tchiko/remote/service.py` were not audited for RC-side delayed speech leaks beyond checking `process_prompt_async` compatibility.
- **Alternative interpretation considered for `Probe 7` (`supersede_2b`)**: One could gate `_speak_done` with `self._live_turn_is_current(turn_id)` as proposed in `challenger_m3_r7_1/handoff.md:93`, but per **Obs 1.6 (#2)** that directly breaks `tests/test_live_direct_action.py:591` and `1302`. Using `(spawn_cancel_epoch, spawn_live_turn)` comparison (in addition to `_quitting`, `live_mode.is_active is not False`, `_voice_turn_is_muted_locked`, and `matched_entry` mute/cancel flags) satisfies both `Probe 7` and `test_live_direct_action.py`.

---

## 4. Conclusion

Actionable scope for the M3 R8 fix in `main.py` and `tchiko/assistant_window.py` (without breaking `tchiko/agent_engine.py` or test suites):

1. **`main.py` — Add `_quitting = False` lifecycle flag + `config.unsubscribe` in `quit()` (`495, 2240`)**:
   - Set `self._quitting = True` at the start of `quit()`, unsubscribe `self._on_voice_config_sync` via `self.config.unsubscribe(...)` if callable, and check `not getattr(self, "_quitting", False)` in all delayed/background speech & dispatch paths (including `_greet_live` at `718` and `_deliver_watchdog_alert` at `704`).
2. **`main.py` + `tchiko/assistant_window.py` — Fix `_on_agent_tool_progress` (`main.py:732-738`) and `_on_desktop_step_narrate` (`main.py:752-760`)**:
   - Add optional `on_tool_progress: Optional[Callable[[str, str], None]] = None` (stored in `_task_tool_callbacks[tid]`, popped in `_on_response_complete`, `_cleanup_failed_live_task`, `_abort_queued_task`, and `_on_live_monitor_destroy`) and `abort_check: Optional[Callable[[], bool]] = None` to `TchikoAssistantWindow.submit_live_prompt_off_gtk` (`assistant_window.py:1355-1446`).
   - Pass bound `_turn_on_tool_progress` (via separate `_callable_accepts_kwargs` check) from `_dispatch_live_prompt_to_agent` (`main.py:1389-1404` & `1422`), and pass `turn_id=turn_id` from `_run_matched_live_desktop` (`main.py:1692`) to `_on_desktop_step_narrate`.
   - Gate speech in both `_on_agent_tool_progress` and `_on_desktop_step_narrate` under `_get_brief_state_lock()` on: `not _quitting`, `live_mode.is_active is not False`, `voice_engine.is_active`, `not _voice_turn_is_muted_locked(...)` (checking bound `turn_entry` / `turn_id` when present, or `_live_voice_turn` when unbound), and for bound voice turns `not completed / speech_muted / stream_cancelled` (plus `_live_turn_is_current(turn_id)` for `_run_matched_live_desktop`).
3. **`main.py` + `tchiko/assistant_window.py` — Close `submit_inline_prompt` fallback & `Probe 3` gap 3 (`main.py:1374-1429`, `assistant_window.py:1424-1445`)**:
   - In `main.py:1411`, replace `self.GLib.idle_add(assistant_win.submit_inline_prompt, transcript, True)` with `self.GLib.idle_add(_run_inline_idle)` (zero-arg closure returning `False`) that checks under `_get_brief_state_lock()` whether `turn_entry.get("completed")`, `live_mode.is_active is False`, `_quitting`, or `assistant_win._destroyed`; if aborted, roll back `_rollback_voice_turn_brief_state(turn_entry)`, cancel `turn_stream`, clear `ack_cancel`, and `set_agent_busy(False)` when no turns remain.
   - Pass `abort_check` to `submit_live_prompt_off_gtk` (checked right before `self.engine.process_prompt_async` at `assistant_window.py:1424`, calling `_abort_queued_task()` and returning `False`), and re-check `aborted` under lock right before `self.engine.process_prompt_async` in `main.py:1415`.
4. **`main.py` — Harden `speak_ack` (`1471-1482`) & `_cancel_active_voice_stream` (`789-798`)**:
   - Gate both pre-wait (`1472`) and post-wait (`1480`) `speak_ack` checks on `not _quitting`, `live_mode.is_active is not False`, `self.voice_engine.is_active`, `self._live_turn_is_current(turn_id)`, `not _voice_turn_is_muted_locked(self, turn_id)`, and `not (turn_entry.get("completed") or turn_entry.get("speech_muted") or turn_entry.get("stream_cancelled"))`.
5. **`main.py` — Harden `_on_tchiko_response_ready` (`1899-2018`), `_on_agent_response_token` (`2020-2071`), and `_on_agent_response_done` (`2218-2238`)**:
   - In `_on_agent_response_token`: under `_get_brief_state_lock()`, abort if `_quitting` or `live_mode.is_active is False`; in the `else:` branch (`tid == 0`, `turn_entry is None`), also require `not _voice_turn_is_muted_locked(self, getattr(self, "_active_voice_stream_turn_id", None))`.
   - In `_on_tchiko_response_ready`: under `_get_brief_state_lock()`, reject if `_quitting` or `live_mode.is_active is False`; in `bound_mode`, also reject `_voice_turn_is_muted_locked(self, turn_entry.get("turn_id"))`; in unbound `else:` (when `not force_speak` and `active_turn is None`), also reject if `_voice_turn_is_muted_locked(self, getattr(self, "_live_voice_turn", 0) or None)`.
   - In `_on_agent_response_done` (`2218-2238`): before both `force_speak=True` (`2227`) and spawning `_speak_done` (`2238`), reject under lock if `_quitting`, `live_mode.is_active is False`, `speech_suppressed`, or `_voice_turn_is_muted_locked(self, turn_id if matched_entry is not None else (getattr(self, "_live_voice_turn", 0) or None))`.
   - Inside `_speak_done()` (`2233-2238`): capture `turn_id`, `spawn_cancel_epoch`, and `spawn_live_turn` at spawn time; after `generate_done_summary(...)` returns, verify under `_get_brief_state_lock()` that `not _quitting`, `live_mode.is_active is not False`, `not _voice_turn_is_muted_locked(...)`, `(matched_entry is None or not (matched_entry.get("speech_muted") or matched_entry.get("stream_cancelled")))`, `int(getattr(self, "_voice_stream_cancel_epoch", 0)) == spawn_cancel_epoch`, and `int(getattr(self, "_live_voice_turn", 0) or 0) == spawn_live_turn` before calling `self.voice_engine.speak(...)`.

---

## 5. Verification Method

After applying fixes to `main.py` and `tchiko/assistant_window.py`, verify from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
1. Syntax & existing adversarial probe (`Probe 3` gap 3 + `Probe 7` must now pass):
   - `.venv/bin/python -m py_compile main.py tchiko/assistant_window.py`
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r7_edge.py`
   - `TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r6_edge.py`
2. Unit & E2E compatibility suites (all must pass with zero regressions):
   - `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_live_mode_speed.py tests/test_live_mode_enhancements.py -v --tb=short`
   - `.venv/bin/python -m pytest tests/e2e_live/ -v --tb=short`
3. Add targeted unit/probe assertions covering:
   - `_on_agent_tool_progress` & `_on_desktop_step_narrate` after `"stop talking"`, `live_mode.stop()`, `"off"`, and `quit()` with `silent_actions=False, speak_progress=True`.
   - `submit_inline_prompt` `GLib.idle_add` fallback cancelled when `"off"` / `quit()` fires before GTK idle executes.
   - `speak_ack` suppressed during `0.18s` wait on `2B` supersede, `"off"`, `"stop talking"`, and `quit()`.
   - `_on_tchiko_response_ready` & `_on_agent_response_done` (`force_speak=True` when `matched_entry is None`) suppressed after `"off"` / `"stop talking"` / `quit()`.
4. Confirm `sha256sum antigravity.yaml` equals `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.

**Invalidation conditions**: Invalidated if `tests/test_live_direct_action.py` overlapping-brief tests (`569, 837, 1101, 1276`), `tests/test_noca_live.py` (`252-296`), `tests/test_gtk_responsiveness.py` (`316-425`), or `tests/e2e_live/` fail, or if `antigravity.yaml` SHA-256 changes.
