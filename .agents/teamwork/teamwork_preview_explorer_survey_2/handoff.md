# Handoff Report — Survey Explorer 2 (Hard Handoff)

**Survey Report**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_explorer_survey_2/survey_report.md`

---

## 1. Observation

1. **Git status & uncommitted work**:
   - `git status --short` shows 26 modified tracked files and 4 untracked code/test files (`tchiko/antigravity_runtime.py`, `tests/test_antigravity_fast_execution.py`, `tests/test_gtk_responsiveness.py`, `tests/test_live_direct_action.py`).
   - `antigravity.yaml` is clean (unmodified) and holds `mode: autonomous`, `approve_all_system_permissions: true`, `tool_execution_policy: always-proceed`, `sandbox_mode: false`, and `auto_approve: true` for all tools (`antigravity.yaml:1-17`).
   - `tchiko/config_manager.py:252` has an uncommitted change setting `DEFAULT_SETTINGS["live_mode"]["command_path"] = "noca"`, whereas `config/settings.json:74` sets `"command_path": "current"`.
   - `tchiko/live_config.py:22-63` adds `silent_actions_enabled()` (default `True`), `should_speak_live_action()`, `should_speak_casual_talk()`, and `should_use_virtual_red_cursor()`.
   - `tchiko/noca_live.py:53-91, 197-266` adds mtime-cached `_settings_command_path()` and TTL-cached `probe_noca_runtime()` (60s ready / 15s missing).
   - `tchiko/model_probe_cache.py:16-84` adds negative failure backoff (`is_probe_in_backoff`, `store_probe_failure`, `clear_probe_failure`).
2. **Antigravity runtime (`agy` CLI vs SDK)**:
   - `/home/level-78/.local/bin/agy --version` returned `1.6.4` (exit code 0).
   - `.venv/bin/python -c "import importlib.util; print('HAS_ANTIGRAVITY_SDK:', importlib.util.find_spec('google.antigravity') is not None)"` returned `HAS_ANTIGRAVITY_SDK: False`.
   - `tchiko/antigravity_runtime.py:228-555` implements `WarmAgySession` using `--input-format stream-json --output-format stream-json --disable-slash-commands --effort low`, with auto-downgrade of `none`/`minimal` effort to `low` (`lines 357-358, 415-420`).
   - `WarmAgySession.prewarm_async` (`antigravity_runtime.py:438-451`) acquires `self._turn_lock` across `_ensure_started_locked(spec)` (which blocks up to `init_timeout_sec=15.0`, typically 2.6–3.3s), while `try_run_turn` (`antigravity_runtime.py:470-471`) calls `self._turn_lock.acquire(blocking=False)` and returns `("busy", "warm session busy", 0)` if held, causing `tchiko/agent_engine.py:2148-2183` to fall back to spawning a second cold one-shot `agy -p` process.
3. **Transcript routing (`main.py`, `tchiko/remote/service.py`, `tchiko/agent_engine.py`)**:
   - `main.py:658-878`: Instant voice controls (`detect_instant_voice_control`), `live_guardrails` (`observe_correction`, `confirm.resolve`, `check_guard`), and `matched_live_desktop_command` run first; all other transcripts spawn `tchiko-voice-router` (`_maybe_noca_then_route` → `_route_and_execute`) which calls `voice_engine.classify_voice_turn` (450ms LLM timeout at `voice_engine.py:1962`), checks `noca_experiment_enabled()`, and dispatches tasks via `self.GLib.idle_add(self.assistant_win.submit_inline_prompt, transcript, True)` (`main.py:825`), which creates GTK widgets synchronously (`assistant_window.py:1276-1310`) before calling `engine.process_prompt_async()`.
   - `tchiko/remote/service.py:1340-1561`: `_process_live_voice_utterance` calls `warm_antigravity_session()` (`line 1358`), runs STT, checks `detect_instant_voice_control`, skips `classify_voice_turn` if `matched_live_desktop_command(text)` is True (`line 1425-1426`), otherwise calls `ve.classify_voice_turn` and `try_noca_live_command` (if enabled), then calls `_handle_remote_prompt` → `engine.process_prompt_async`. It does NOT check `live_guardrails` (`VerbalConfirmGate`, `KillSwitch`, `observe_correction`).
   - `tchiko/agent_engine.py:646-1096`: `_handle_prompt` runs SQLite `append_message` (`line 583`), Tier 1 slash commands (`line 663`), Tier 1B `ConversationAnalyzer.analyze` (`line 678`; `casual_chat` instantiates a new `TchikoVoiceEngine` and calls `stream_casual_reply` up to 1.5s at `lines 689-696`), Tier 2 contextual followups (`line 772`), Tier 3 Linux planner (`line 785`), Tier 3B direct shell (`line 799`), Tier 3C mouse mode (`line 813`), Tier 4A-Fallback `try_smart_app_or_url_launch` (`line 1010`), and Tier 4B `_run_agy_cli_stream_json` (`line 1031`). On Turn 1 (`already_briefed=False`), `_build_agy_prompt` (`line 1993`) injects `_build_context_brief` (`lines 328-399`) including `brain.build_prompt_context`, `experiences.match_experiences`, `sessions.search_memories` (SQLite), and `OPERATING_RULES`.
4. **Safety & `VirtualRedCursor` mechanics**:
   - `tchiko/live_config.py:52-63`: `should_use_virtual_red_cursor` returns True whenever `show_virtual_cursor` OR `want_live_runtime` is True.
   - `tchiko/desktop_agent.py:1016-1072, 1221-1237, 1584-1601, 2047-2052, 2457-2461`: `preserve_system_pointer` uses instant `0.0s` input hops (`duration=0.0`) and restores system cursor via `_query_pointer_norm()` (which calls `_read_gdk_pointer_xy_on_main()` via `GLib.idle_add` with 0.3s wait when off main thread, `lines 724-760`) and `_restore_pointer_silent()` (calls `xdotool mousemove` + `uinput.move_norm(..., duration=0.0)`, `lines 780-795`).

---

## 2. Logic Chain

1. **R3 Fast Path Gap**: Because both `main.py:_route_voice_transcript` and `tchiko/remote/service.py:_process_live_voice_utterance` still invoke `classify_voice_turn` and `try_noca_live_command` on unmatched transcripts, and because `DEFAULT_SETTINGS["live_mode"]["command_path"]` is `"noca"` (`config_manager.py:252`), unmatched spoken commands do not bypass classification and NOCA by default. Additionally, `main.py:825` routes through `GLib.idle_add` + synchronous GTK widget creation before starting `process_prompt_async`, and `agent_engine.py:678` runs `ConversationAnalyzer` (risking `casual_chat` 1.5s fallback or `needs_clarification` stalls) before reaching `_agy_turn`.
2. **Warm Pre-warm Race**: Because `WarmAgySession.prewarm_async` holds `_turn_lock` while `_ensure_started_locked` blocks for ~2.6–3.3s, a voice command spoken right after enabling Live Mode encounters `_turn_lock.acquire(blocking=False) == False` (`antigravity_runtime.py:470`), triggering a duplicate cold `agy -p` spawn instead of waiting briefly on the already-starting warm process.
3. **RC Guardrail Parity Gap**: Because `tchiko/remote/service.py:_process_live_voice_utterance` lacks the `live_guardrails` check (`observe_correction`, `confirm.resolve`, `check_guard`) present in `main.py:675-699`, destructive voice commands sent from Remote Control go straight to `_handle_remote_prompt` → `agy` without verbal confirmation.
4. **Pointer Preservation Latency**: Because `DesktopInputController.execute_action` runs off the GTK main thread during `run_goal` / `execute_remote_input`, `_query_pointer_norm` triggers a `GLib.idle_add` round-trip (`0.3s` max wait) and `_restore_pointer_silent` spawns an `xdotool` subprocess per pointer action on `uinput`.

---

## 3. Caveats

- This survey did not execute `pytest` or runtime latency benchmarks directly (per read-only survey assignment and parallel Survey Explorer 3 handling `pytest` baseline); latency figures are code-backed estimates from timeouts, subprocess spawns, and documented comments (`antigravity_runtime.py:10`, `voice_engine.py:1962`, `desktop_agent.py:741`).
- Audio capture, Silero VAD, `streaming_stt.py`, `gemini_speech.py`, and TTS playback internals are outside primary scope (covered by Survey Explorer 1) and were only inspected at interface boundaries (`config.py`, `voice_engine.py:1448-2767`, `model_probe_cache.py`).
- `google.antigravity` SDK code paths (`WarmSdkAgent` in `antigravity_runtime.py:557-691` and Tier 4A in `agent_engine.py:831-1006`) were inspected statically; they are currently dormant at runtime because `HAS_ANTIGRAVITY_SDK == False`.

---

## 4. Conclusion

The codebase already has a strong foundation in uncommitted work (`WarmAgySession`, `silent_actions`, `should_use_virtual_red_cursor`, `model_probe_cache` backoff, NOCA probe caching, backgrounded RC/Live startup). To achieve the target `<5ms` transcript-to-Antigravity dispatch and full R3/R4 compliance:
1. Preserve all existing uncommitted runtime/safety/`VirtualRedCursor` improvements (while aligning `DEFAULT_SETTINGS["live_mode"]["command_path"]` to `"current"` so NOCA stays opt-in).
2. Add a direct Live Mode fast-path bypass in `main.py`, `tchiko/remote/service.py`, and `tchiko/agent_engine.py` that skips `classify_voice_turn`, `try_noca_live_command`, `ConversationAnalyzer` ambiguity/casual stalls, and GTK-thread-blocking `GLib.idle_add` dispatch unless brief/follow-up/status or NOCA/non-silent mode is explicitly requested.
3. Fix `WarmAgySession` prewarm/turn synchronization so a turn arriving during prewarm waits for/shares the initializing `agy` process instead of spawning a duplicate cold process, and keep Turn-1 context briefing lean in Live Mode.
4. Port `live_guardrails` (`VerbalConfirmGate`, `KillSwitch`, `observe_correction`) into `tchiko/remote/service.py:_process_live_voice_utterance` so desktop and RC Live Mode enforce identical safety guarantees.

---

## 5. Verification Method

- Read-only checks run during this survey:
  - `git status --short` and `git diff` across `tchiko/` and `main.py`
  - `/home/level-78/.local/bin/agy --version` → `1.6.4`
  - `.venv/bin/python -c "import importlib.util; print('HAS_ANTIGRAVITY_SDK:', importlib.util.find_spec('google.antigravity') is not None)"` → `False`
- Independent verification for downstream implementation:
  - Inspect `survey_report.md` against referenced `file:line` locations.
  - Run `.venv/bin/pytest tests/test_antigravity_fast_execution.py tests/test_live_direct_action.py tests/test_live_mode_enhancements.py tests/test_noca_live.py tests/test_desktop_agent.py tests/test_live_mode.py tests/test_conversation.py` and verify `antigravity.yaml` remains `mode: autonomous` / `tool_execution_policy: always-proceed` afterward.
  - **Invalidation conditions**: Any change to `antigravity.yaml` permissions, installation of `google-antigravity` SDK into `.venv`, or modification of `main.py` / `tchiko/` files after `2026-12-26T08:08:00Z`.
