# Stabilization To-Do & Progress

- **Last Updated**: 2026-12-18 05:11:22 +04
- **Status**: `STABLE`
- **Current E2E Loop**: Iteration 3 (All Checks Green)
- **Counts**: Open: 0 | In Progress: 0 | Blocked: 0 | Done: 25

> **Constraint**: Hardening & stabilization only — do NOT add new features or remove existing functions/features.

---

## Open / To Do

### Critical (Blockers / Crashes / Startup Failures)
_None._

### High (Broken Flows / 5xx / Uncaught Frontend Errors)
_None._

### Medium (Degraded Behavior / 4xx / Console Warnings / Edge Cases)
_None._

### Low (Minor Log Noise / Polish)
_None._

---

## In Progress
_None._

---

## Blocked / Needs User Decision
> Items that would require adding/removing a feature or exceeded 3 consecutive fix attempts.

_None._

---

## Done
- [x] **[ISS-001]** `[Backend]` Fixed Tier 5 `<ask_user>` `PendingTask` constructor crash *(2026-12-18 05:00)*
  - **Root Cause**: Passed invalid `reason=clar.reason` and omitted required `id=` when creating `PendingTask`.
  - **Fix**: Passed `id=clar.id` and `context=clar.context` (`tchiko/agent_engine.py`).
  - **Verified**: Covered by `tests/test_stabilization_hardening.py` and Iteration 3 pass.

- [x] **[ISS-002]** `[Backend]` Fixed auto-rollback `tx-` vs `tx_` regex mismatch *(2026-12-18 05:00)*
  - **Root Cause**: `_record_file_tx` emitted `tx-<ms>` while `_TX_ID_RE` only matched `tx_`.
  - **Fix**: Updated `_TX_ID_RE` to `tx[-_][a-zA-Z0-9_-]+` (`tchiko/agent_loop.py`).
  - **Verified**: Covered by `test_tx_id_regex_matches_hyphen_and_underscore` in Iteration 3.

- [x] **[ISS-003]** `[Frontend]` Marshaled GTK3 config-subscriber callbacks onto the main thread *(2026-12-18 05:00)*
  - **Root Cause**: `ConfigManager.save(notify=True)` invoked GTK UI callbacks directly from background worker threads.
  - **Fix**: Added `threading.current_thread() is not threading.main_thread()` guard dispatching via `GLib.idle_add` in `assistant_window.py`, `ghost_widget.py`, and `settings_window.py`.
  - **Verified**: Clean GTK3 startup & full test suite in Iteration 3.

- [x] **[ISS-004]** `[Frontend]` Fixed unescaped `&` Pango markup warning in Settings *(2026-12-18 05:00)*
  - **Root Cause**: `TchikoSettingsWindow._row()` interpolated unescaped `description` containing `&` into `set_markup()`.
  - **Fix**: Escaped `description` with `html.escape()` (`tchiko/settings_window.py`).
  - **Verified**: Confirmed zero `Gtk-WARNING` messages on live GTK3 startup in Iterations 2 & 3.

- [x] **[ISS-005]** `[Backend]` Added `k8s`, `logs`, `pkg`, `screen`, `desktop` tags to `ResilientAgentLoop` & fixed paired-tag strip order *(2026-12-18 05:09)*
  - **Root Cause**: 5 tool tags were missing from `KNOWN_TOOL_TAGS`/`READONLY_TOOLS`/`MUTATING_TOOLS`/`_strip_all_tool_tags`, and `<desktop[^>]*/?>` preceded `<desktop.*?</desktop>`.
  - **Fix**: Registered all 5 tags and ordered paired tags before self-closing tags in `_strip_all_tool_tags()` (`tchiko/agent_loop.py`).
  - **Verified**: Covered by `test_agent_loop_knows_and_strips_extended_tool_tags` in Iteration 3.

- [x] **[ISS-006]** `[Wiring]` Fixed `<channel|>` stripping regex on Desktop & RC *(2026-12-18 05:03)*
  - **Root Cause**: Regex stripped everything *after* `<channel|>` instead of discarding the reasoning prefix *before* it.
  - **Fix**: Split on `<channel|>` keeping the final answer in both `tchiko/ui_theme.py` and `rc/js/markdown.js`.
  - **Verified**: Verified in Python unit tests and Node.js ESM check in Iteration 3.

- [x] **[ISS-007]** `[API]` Handled mid-frame disconnects cleanly in `WebSocketConnection.recv()` *(2026-12-18 05:02)*
  - **Root Cause**: Extended length, mask, and payload `readexactly()` calls were outside `try/except`.
  - **Fix**: Wrapped all frame reads in `try/except (asyncio.IncompleteReadError, ConnectionError, OSError)` raising `WebSocketClosed(1006, ...)` (`tchiko/remote/server.py`).
  - **Verified**: Live mid-frame WS disconnect probe in Chrome CDP E2E (`RC Server STDERR: clean`) in Iteration 3.

- [x] **[ISS-008]** `[API]` Wired pairing rate limit (6/60s) & device fingerprinting into `_authenticate()` *(2026-12-18 05:02)*
  - **Root Cause**: `_is_pairing_rate_limited()`, `_record_pairing_attempt()`, and `compute_device_fingerprint()` were defined but never invoked.
  - **Fix**: Enforced pairing rate limit (`4029`), recorded attempts, and persisted `device_fingerprint` in `new_pair_record` (`tchiko/remote/service.py`).
  - **Verified**: Full RC E2E & security test suite passing in Iteration 3.

- [x] **[ISS-009]** `[API]` Hardened `update_config` and `trigger_mood` input validation *(2026-12-18 05:02)*
  - **Root Cause**: Unwrapped `int()`/`float()` conversions, unvalidated policy enums & moods, and early return dropping sibling keys.
  - **Fix**: Validated enums against `VALID_TOOL_POLICIES`/`VALID_ACCESS_POLICIES` and moods against `EMOTION_LIST`, wrapped numeric casts, and preserved sibling patch keys (`tchiko/remote/service.py`).
  - **Verified**: Covered by `test_rc_update_config_validation_and_malformed_numbers` in Iteration 3.

- [x] **[ISS-010]** `[API]` Cancelled orphaned `_pending_approvals` & reset `_busy` on client disconnect *(2026-12-18 05:02)*
  - **Root Cause**: Disconnect left pending approval callbacks unresolved and `_busy=True`.
  - **Fix**: Added `_cancel_pending_approvals()` called on active client disconnect and `stop()` (`tchiko/remote/service.py`).
  - **Verified**: Full RC E2E suite passing in Iteration 3.

- [x] **[ISS-011]** `[Frontend]` Prevented RC composer `busy=true` deadlock & `_sendChain` poisoning *(2026-12-18 05:03)*
  - **Root Cause**: `_sendChain` stayed rejected after any send error; `app.js` never reset `busy` on server `error` or failed send.
  - **Fix**: Isolated errors in `TchikoChannel.send()` (`rc/js/channel.js`) and added error/disconnect/failure recovery in `rc/js/app.js`.
  - **Verified**: Live Chrome CDP E2E Iteration 3.

- [x] **[ISS-012]** `[Backend]` Fixed shell quoting (`shlex.quote`) and RBAC policy bypasses *(2026-12-18 05:05)*
  - **Root Cause**: `launch_application`, `list_directory`, and `grep_files` skipped policy checks; `/etc/sudoers.d/*` unprotected; `awk`/`systemctl` over-permissive in `classify_command`; shell commands used `!r`/raw `'...'`.
  - **Fix**: Enforced `is_path_allowed`/`is_command_allowed`, tightened `classify_command` and `/etc/sudoers.d/` guard, and replaced `!r`/`'...'` with `shlex.quote()` (`tchiko/config_manager.py`, `tchiko/system_tools.py`, `tchiko/agent_engine.py`).
  - **Verified**: Covered by `test_config_manager_rbac_and_thread_safe_save` in Iteration 3.

- [x] **[ISS-013]** `[Backend]` Made `ConfigManager` thread-safe and `antigravity.yaml` write atomic *(2026-12-18 05:00)*
  - **Root Cause**: Missing `RLock`, PID-only temp filename colliding across threads, non-atomic `antigravity.yaml` write.
  - **Fix**: Added `threading.RLock`, `unsubscribe()`, PID+TID atomic temp files for both `settings.json` and `antigravity.yaml` (`tchiko/config_manager.py`).
  - **Verified**: Multi-threaded save stress test passed and `antigravity.yaml` is valid (367 B) in Iteration 3.

- [x] **[ISS-014]** `[Backend]` Fixed concurrency & approval blocking bugs in `TchikoAgentEngine` and `TchikoAssistantWindow` *(2026-12-18 05:07)*
  - **Root Cause**: Shared `_backend_notes`, single approval callback slot overwriting concurrent approvals, and synchronous `run_shell_command` inside GTK approval click handler.
  - **Fix**: Made `_backend_notes` thread-local, converted `_execute_command_with_policy` approval to async future + `asyncio.to_thread` (`tchiko/agent_engine.py`), and added FIFO `_approval_queue` (`tchiko/assistant_window.py`).
  - **Verified**: Full parallel concurrency & unit test suite passing in Iteration 3.

- [x] **[ISS-015]** `[Backend]` Hardened ScreenCast/Portal `GLib.MainContext` wait, thread-safe `get_screen_size()`, and `xdotool`/`ydotool` backends *(2026-12-18 05:06)*
  - **Root Cause**: Background threads pumped `GLib.MainContext.default()` directly and called `Gdk.Display.get_default()` off-thread; `ydotool` backend had no `execute_action()` implementation.
  - **Fix**: Guarded `GLib.MainContext` with `ctx.acquire()`/`done.wait()`, cached `get_screen_size()` safely, and completed `xdotool`/`ydotool` action handlers (`tchiko/screen_stream.py`, `tchiko/desktop_agent.py`).
  - **Verified**: All desktop agent tests passing in Iteration 3.

- [x] **[ISS-016]** `[Backend]` Fixed `PerSessionMem0Store.get_messages()` returning oldest instead of latest messages *(2026-12-18 05:04)*
  - **Root Cause**: `ORDER BY id ASC LIMIT ?` truncated recent messages when count > limit.
  - **Fix**: Selected latest `LIMIT` rows via `ORDER BY id DESC LIMIT ?` wrapped in outer `ORDER BY id ASC` (`tchiko/chat_sessions.py`).
  - **Verified**: Covered by `test_chat_sessions_get_messages_returns_latest_in_order` in Iteration 3.

- [x] **[ISS-017]** `[Backend]` Fixed `ExperienceRegistry` multi-step rollback, AST direct-import check, script title escaping, and cumulative curve metrics *(2026-12-18 05:04)*
  - **Root Cause**: `rollback_version()` left popped backup file on disk; AST check missed `from subprocess import run`; `title` was interpolated unescaped; `learning_metrics()` sliced before summing.
  - **Fix**: Unlinked restored archive, tracked direct/aliased subprocess imports, escaped `title` with `json.dumps()`, accumulated metrics over all events before slicing last 24, and added `unsubscribe()` (`tchiko/experiences.py`).
  - **Verified**: Covered by `test_experience_ast_catches_direct_subprocess_import_and_multistep_rollback` in Iteration 3.

- [x] **[ISS-018]** `[Frontend]` Prevented Settings from silently re-enabling full access & eliminated voice config save re-entrancy *(2026-12-18 05:04)*
  - **Root Cause**: `settings_window.py` ignored file/net/sandbox restrictions when computing `approve_all_system_permissions`; `voice_engine.py` saved config unconditionally inside `start_live`/`stop_live`.
  - **Fix**: Aligned full-access check with `set_all_permissions(True)` (`tchiko/settings_window.py`) and only saved voice config when `enabled` actually changed (`tchiko/voice_engine.py`).
  - **Verified**: All voice & settings checks passing in Iteration 3.

- [x] **[ISS-019]** `[Backend]` Prevented voice `_listen_loop` EOF busy-spin & reaped stopped TTS players *(2026-12-18 05:04)*
  - **Root Cause**: `_listen_loop` never checked `proc.poll()` on EOF; `stop_speaking()` didn't `wait()`/`kill()`.
  - **Fix**: Checked `proc.poll()` on empty read and reaped terminated player process (`tchiko/voice_engine.py`).
  - **Verified**: All voice unit tests passing in Iteration 3.

- [x] **[ISS-020]** `[Frontend]` Fixed RC web app UX & state bugs *(2026-12-18 05:03)*
  - **Root Cause**: Unthrottled slider `input`+`change` WS flood, stale `#pair-error` & duplicate toast on unpair, stale `#exp-run-output` after delete, stale `_rcVoiceReplyPending`, `experience_event` attaching to user bubble, and hidden BoopFace RAF loops.
  - **Fix**: Debounced sliders / deduplicated checkbox listeners, cleared `#pair-error` & guarded intentional unpair, hid stale output on selection change, gated voice reply flag when busy, restricted experience banners to `.assistant` rows, and stopped hidden BoopFace avatars (`rc/js/app.js`).
  - **Verified**: Live Chrome CDP E2E Iteration 2 & 3 (`Session modal + Unpair clean state: ok=true, stalePairError=""`).

- [x] **[ISS-021]** `[Backend]` Fixed minor edge-case bugs across engine, toolkit, watchdog, theme, experiences view, and pair window *(2026-12-18 05:06)*
  - **Root Cause**: Unstripped prompt slicing, desktop smart-launch preempting pending clarifications, unescaped quotes in `_native_call_to_tag` and Pango link hrefs, bogus `"2026"` cert expiry check, unreaped `journalctl`, synchronous GTK self-tests, unprotected SVG `PixbufLoader`.
  - **Fix**: Fixed all 7 edge cases (`tchiko/agent_engine.py`, `tchiko/system_tools.py`, `tchiko/watchdog.py`, `tchiko/ui_theme.py`, `tchiko/experiences_view.py`, `tchiko/remote/pair_window.py`).
  - **Verified**: Full test suite & live GTK3 startup clean in Iteration 3.

- [x] **[ISS-022]** `[API]` Hardened RC static URL decoding, WS control frame / version validation, custom TLS warning, and subscriber cleanup *(2026-12-18 05:02)*
  - **Root Cause**: Missing `unquote()`, missing control-frame `fin`/`len<=125` and `Sec-WebSocket-Version: 13` checks, silent custom TLS fallback, leaked config/experience subscriptions on `stop()`.
  - **Fix**: Added all checks, logged warning on missing custom TLS files, and unsubscribed listeners in `stop()` (`tchiko/remote/server.py`, `tchiko/remote/service.py`).
  - **Verified**: All RC protocol tests & Chrome CDP E2E passing in Iteration 3.

- [x] **[ISS-023]** `[Frontend]` Hardened landing page HTML escaping and clipboard error handling *(2026-12-18 05:06)*
  - **Root Cause**: `sendQuickPrompt()` only escaped `<`; `copyBubble()`/`copyCli()` omitted `.catch()` on `navigator.clipboard.writeText()`.
  - **Fix**: Escaped `&`, `<`, `>`, `"` and guarded clipboard promises with `.then()/.catch()` in both `landing/index.html` and `index.html`.
  - **Verified**: Live Chrome CDP Landing E2E Iteration 3 (0 console/page/HTTP errors).

- [x] **[ISS-024]** `[Wiring]` Fixed hardcoded `/usr/bin/python3` in sigil test & updated `docs/ARCHITECTURE.md` handshake diagram *(2026-12-18 05:06)*
  - **Root Cause**: `tests/test_remote_sigil.py` hardcoded `/usr/bin/python3`; `docs/ARCHITECTURE.md` referenced obsolete handshake frames and duplicate heading `## 7.`.
  - **Fix**: Used `sys.executable` (`tests/test_remote_sigil.py`) and synchronized the Mermaid sequence diagram & heading numbering (`docs/ARCHITECTURE.md`).
  - **Verified**: `test_remote_sigil` passed in Iteration 3.

- [x] **[ISS-025]** `[Backend]` Enabled SQLite WAL mode & foreign key enforcement in `PerSessionMem0Store` *(2026-12-18 05:10)*
  - **Root Cause**: Default `DELETE` journal mode caused multi-fsync serialization contention under parallel prompt execution (`test_parallel_concurrent_tasks_run_simultaneously` took 0.89s vs 0.72s threshold), and `PRAGMA foreign_keys=ON` was unset so `ON DELETE CASCADE` did not fire.
  - **Fix**: Enabled `PRAGMA journal_mode=WAL`, `PRAGMA synchronous=NORMAL`, and `PRAGMA foreign_keys=ON` in `_connect()` (`tchiko/chat_sessions.py`).
  - **Verified**: `test_parallel_concurrent_tasks_run_simultaneously` and all 104 tests passed cleanly in Iteration 3.

---

## Test Run Log

| Iteration | Timestamp | Scope Tested | Backend Logs | Frontend / Browser Logs | Issues Logged | Result |
| :-------- | :-------- | :----------- | :----------- | :---------------------- | :------------ | :----- |
| 0 | 2026-12-18 04:55 | Initial static analysis + `--validate-config` + `compileall` + 96 unit tests | `logs/tchiko.log` showed repeated `Gtk-WARNING` Pango markup error (`ISS-004`) | Not yet run in browser | ISS-001..ISS-024 | BASELINE |
| 1 | 2026-12-18 04:58 | Live E2E: `--self-test`, Headless RC + Chrome CDP (9 flows), GTK3 desktop startup, Landing page | GTK3 desktop emitted 2x `Gtk-WARNING` Pango markup parse error (`ISS-004`); RC headless stderr clean | Chrome CDP: 0 console/page/HTTP errors; **FAIL** on Unpair clean state (`stalePairError="Device unpaired from desktop"`, `ISS-020`) | Confirmed ISS-004, ISS-020 live | FAIL |
| 2 | 2026-12-18 05:08 | Post-hardening E2E + new regression tests (`test_stabilization_hardening.py`) | GTK3 desktop: 0 `Gtk-WARNING`, 0 tracebacks; RC headless stderr clean; unit test caught `<desktop>` strip ordering + SQLite WAL contention (`ISS-025`) | Chrome CDP: 10/10 flows PASS, 0 console/page/HTTP/WS errors | ISS-025 | FAIL (unit) |
| 3 | 2026-12-18 05:11 | Full final pass: `compileall`, `--validate-config`, `--self-test`, 104 unit+regression tests, JS markdown check, live Chrome CDP (RC 9 flows + Landing), live GTK3 desktop startup | Clean (0 `Gtk-WARNING`, 0 Python tracebacks, RC stderr clean, `antigravity.yaml` valid 367 B) | Clean (0 console errors/warnings, 0 page exceptions, 0 HTTP 4xx/5xx, 0 WS errors, 10/10 flows PASS) | None | PASS (STABLE) |
