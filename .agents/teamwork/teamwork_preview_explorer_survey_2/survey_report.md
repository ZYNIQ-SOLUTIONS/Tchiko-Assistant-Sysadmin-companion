# Survey Explorer 2 — Codebase & Live Mode Audit Report

**Scope**: `tchiko/antigravity_runtime.py`, `tchiko/agent_engine.py`, `tchiko/noca_live.py`, `tchiko/remote/*`, `tchiko/desktop_agent.py`, `tchiko/virtual_cursor.py`, `tchiko/live_guardrails.py`, `tchiko/live_mode.py`, `tchiko/live_upgrade.py`, `tchiko/live_config.py`, `tchiko/config_manager.py`, `antigravity.yaml`, and desktop/RC routing callers (`main.py`, `tchiko/assistant_window.py`).

**Core Summary**:
1. The repository already contains substantial uncommitted latency and safety work (`antigravity_runtime.py` with `WarmAgySession`/`WarmSdkAgent`, `silent_actions` defaults, NOCA mtime/TTL probe caching, `model_probe_cache` negative failure backoff, backgrounded startup in `LiveModeController` and `RemoteControlService`, and `VirtualRedCursor` Live Mode enforcement).
2. `google.antigravity` SDK is **not installed** in `.venv` (`HAS_ANTIGRAVITY_SDK == False`), so all Antigravity execution runs on Tier 4B (`agy` CLI 1.6.4 at `/home/level-78/.local/bin/agy`).
3. Major remaining latency bottlenecks exist on the transcript-to-agent dispatch path: mandatory `classify_voice_turn` LLM calls (up to 450ms–900ms), NOCA enabled in `DEFAULT_SETTINGS["live_mode"]["command_path"] == "noca"` (even though `config/settings.json` sets `"current"`), `GLib.idle_add` + GTK widget construction before `process_prompt_async` in `main.py`, `prewarm_async` holding `_turn_lock` during cold `agy` startup (causing an immediate voice turn to see `"busy"` and spawn a second cold `agy`), full `_build_context_brief` + Mem0/SQLite reads on Turn 1, and synchronous `GLib.idle_add` pointer queries + `xdotool` subprocess calls during `preserve_system_pointer`.
4. Safety gap found: Remote Control Live Mode (`tchiko/remote/service.py:_process_live_voice_utterance`) does **not** invoke `live_guardrails` (`VerbalConfirmGate` / `KillSwitch` / `observe_correction`) before `_handle_remote_prompt`, whereas desktop `main.py:_route_voice_transcript` does.

---

## 1. Environment & Git Uncommitted State Catalog

### 1.1 Runtime Verification
- **`agy` CLI**: `/home/level-78/.local/bin/agy --version` → **`1.6.4`** (exit code 0).
- **Google Antigravity Python SDK**: `.venv/bin/python -c "import importlib.util; print(importlib.util.find_spec('google.antigravity') is not None)"` → **`HAS_ANTIGRAVITY_SDK: False`**.
- **`antigravity.yaml`**: Clean (not modified in git); currently `mode: autonomous`, `approve_all_system_permissions: true`, `tool_execution_policy: always-proceed`, `sandbox_mode: false`, all 4 tool categories `auto_approve: true`.

### 1.2 Active Uncommitted Changes (`git status --short` & `git diff`)
26 modified tracked files + 4 untracked code/test files (`tchiko/antigravity_runtime.py`, `tests/test_antigravity_fast_execution.py`, `tests/test_gtk_responsiveness.py`, `tests/test_live_direct_action.py`) + `.agents/` + `docs/diagrams/`.

#### Uncommitted Improvements in Scope (MUST PRESERVE)
| File | Uncommitted Improvement | Key Evidence |
|---|---|---|
| `tchiko/antigravity_runtime.py` *(untracked)* | New module: `AgyLaunchSpec`, `WarmAgySession` (`agy --input-format stream-json --output-format stream-json --disable-slash-commands --effort low` with auto-downgrade of unsupported `none`/`minimal` to `low`, `prewarm_async`), `WarmSdkAgent`, `resolve_thinking_level`, `resolve_cli_effort`, `resolve_agy_model`, `resolve_sdk_thinking_enum`, `build_sdk_config`. | `tchiko/antigravity_runtime.py:1-691` |
| `tchiko/agent_engine.py` *(+~330/-140 lines)* | Integrates `WarmAgySession` & `WarmSdkAgent`; adds `warm_antigravity_session()`, `shutdown()`, `_build_agy_launch_spec()`, `_build_agy_prompt(already_briefed=...)`; respects `should_speak_live_action(..., "speak_completions")` for `LIVE_RESPONSE_TAG_INSTRUCTION` vs `[LIVE MODE FAST EXECUTION]` silent directive; uses `should_use_virtual_red_cursor()` in `_build_context_brief`; resets warm sessions on `new_session()`/`switch_session()` and resume failures. | `tchiko/agent_engine.py:77-89, 192-193, 257-309, 384-398, 427-428, 450-451, 831-950, 1985, 1993-2254` |
| `tchiko/live_config.py` | Adds `silent_actions_enabled()` (defaults `True`), `should_speak_live_action(config_data, flag_key)`, `should_speak_casual_talk(config_data)`, and `should_use_virtual_red_cursor(config_data)` (True if `show_virtual_cursor` OR `want_live_runtime`). | `tchiko/live_config.py:22-63` |
| `tchiko/config_manager.py` & `config/settings.json` | Adds `agent.thinking_level="low"`, `agent.live_thinking_level="low"`, `agent.agy_model=""`, `agent.warm_session=True`; adds `live_mode.silent_actions=True`; sets `voice.speak_acknowledgements=False`, `speak_progress=False`, `speak_completions=False`, `silence_cutoff_ms=350`, `turn_combine_ms=250`, `incomplete_wait_ms=850`. **Note discrepancy**: `DEFAULT_SETTINGS["live_mode"]["command_path"]` was changed to `"noca"` (`config_manager.py:252`), whereas `config/settings.json:74` has `"current"`. | `tchiko/config_manager.py:207-210, 249-280`; `config/settings.json:28-31, 70-102` |
| `config.py` | Changes default `TCHIKO_LIVE_GEMINI_SPEECH` from `"1"` to `"0"`; sets `OPENBLAS_NUM_THREADS=1` in `set_defaults()` to prevent NumPy/OpenBLAS thread pool starvation of GTK. | `config.py:21-29` |
| `tchiko/noca_live.py` | Adds mtime-cached `_settings_command_path()`, TTL-cached `probe_noca_runtime()` (60s ready / 15s missing), and `invalidate_noca_probe_cache()`. | `tchiko/noca_live.py:53-91, 197-266` |
| `tchiko/model_probe_cache.py` | Adds negative failure backoff (`is_probe_in_backoff`, `store_probe_failure`, `clear_probe_failure`) cleared on `store_cached_models` and `invalidate_model_probe_cache`. | `tchiko/model_probe_cache.py:16-84` |
| `tchiko/live_mode.py` | Adds `on_warm_agent` callback triggered on `start()` and `_on_speech_onset()`; adds `background=False` async start/stop with `_arm_token` supersession guards; integrates `should_use_virtual_red_cursor` and `apply_voice_enabled`; resets `gemini_speech` backoff on start. | `tchiko/live_mode.py:101, 257-498, 508-518` |
| `tchiko/live_upgrade.py` | Removes eager `SileroVAD()` construction from `__init__` (avoids duplicate ONNX session); defers `bind_kill_hotkey` to `GLib.idle_add` when started off main thread; uses `should_use_virtual_red_cursor` in `warm_speech_onset()`. | `tchiko/live_upgrade.py:46-48, 104-116, 217-220` |
| `tchiko/desktop_agent.py` | Refreshes `preserve_system_pointer = should_use_virtual_red_cursor(self.config.data)` in `_ensure_persistent_controller()` and `run_goal()`; adds `_normalize_coord_pair` (supports 0..1 and 0..1000 for `x`/`y` and `x2`/`y2`); adds instant `duration=0.0` hop for `drag_norm` and `pyautogui` when preserving pointer; uses `portal_response` context manager. | `tchiko/desktop_agent.py:609-620, 985-1073, 1221-1237, 1400-1418, 1584-1601, 2047-2052, 2457-2461` |
| `tchiko/remote/service.py` | Adds `start(background=...)` and `_stopping` race protection; moves `local_urls()`/`tunnel_status()` outside `_lock` in `status_snapshot()` (avoiding `getaddrinfo` DNS lock contention) and offloads `_on_config_changed` SQLite/tunnel sync to background thread; calls `engine.warm_antigravity_session()` on `live_voice_utterance`; skips `classify_voice_turn` when `matched_live_desktop_command` hits; enforces `silent_actions` (`should_speak_live_action` / `should_speak_casual_talk`); exposes/patches `live_mode.silent_actions` (default `True`). | `tchiko/remote/service.py:269-302, 555-569, 615-641, 758-771, 1355-1360, 1421-1455, 1511-1525, 2051-2060, 2179-2180, 2318-2332` |
| `main.py` | Wires `on_warm_agent=self.engine.warm_antigravity_session`, `should_use_virtual_red_cursor` into `VirtualRedCursor`, background `remote_service.start(background=True)` and `live_mode.start/stop(background=True)`, `should_speak_live_action`/`should_speak_casual_talk` gating across acks/progress/completions/talk, and passes `preclassified_intent` from `_maybe_noca_then_route` to `_route_and_execute` to avoid double-classifying. | `main.py:246, 273-279, 320, 331, 518-579, 743-878, 978-1122` |
| `tchiko/voice_engine.py` | Expands `_CLEAR_TASK_RE`, lowers default adaptive silence floor to `520ms` (min `250ms` / 12 chunks), skips partial STT thread spawn when `has_live_stt_candidate()` is False, tightens `classify_voice_turn` LLM timeout from `2s` to `0.45s`, adds `llm` backoff check in `_quick_llm_humanize()`, caps Gemini STT timeout to `8.0s`. | `tchiko/voice_engine.py:1448-1456, 1690-1696, 1962, 2130, 2698-2767` |
| Tests | `tests/test_antigravity_fast_execution.py` (493 lines), `tests/test_live_direct_action.py` (435 lines), `tests/test_live_mode_enhancements.py` (+87 lines for `VirtualRedCursor` & drag hop). | `tests/` |

---

## 2. Features & User-Facing Capabilities Inventory (Scope Modules)

1. **Persistent Warm Antigravity Execution (`tchiko/antigravity_runtime.py`, `tchiko/agent_engine.py`)**
   - **Tier 4B Warm CLI (`WarmAgySession`)**: Persistent headless `agy` subprocess speaking NDJSON (`--input-format stream-json --output-format stream-json --disable-slash-commands --effort low`), pre-warmed on Live Mode start, speech onset, and RC voice utterance arrival; auto-downgrades unsupported `none`/`minimal` effort to `low`; falls back to one-shot `agy -p` if busy or failed before activity.
   - **Tier 4A Warm SDK (`WarmSdkAgent`)**: Optional `google.antigravity.Agent` reuse on a dedicated asyncio event loop thread (`ThinkingLevel` / `GeminiModelOptions` / `ModelTarget` config builder). Currently inactive because SDK is not installed (`HAS_ANTIGRAVITY_SDK == False`).
   - **5-Tier Autonomous Agent Engine (`TchikoAgentEngine`)**:
     - Tier 1: Slash commands (`/doctor`, `/sysinfo`, `/procs`, `/files`, `/memory`, `/permissions`, `/run`, `/grant-all`, `/experiences`, `/learn`, `/undo`, etc.).
     - Tier 1B: `ConversationAnalyzer` (`casual_chat`, `cancel_pending`, `needs_clarification` via `<ask_user>`, `anaphora_command`, `clarification_reply`).
     - Tier 2: Contextual follow-ups (`copy it`, `retry`, `cd`, `remember ...`, `agent_memory.json`).
     - Tier 3: Deterministic Linux actions (IDE crash doctor, 5-point system doctor, SSH key/config manager, port/process reaper, git scaffolding).
     - Tier 3B: Direct safe shell execution (`DIRECT_SHELL_COMMANDS`).
     - Tier 3C: Live Mode explicit mouse goal routing (`detect_execution_mode == "mouse"` -> `DesktopVisionAgent.run_goal`).
     - Tier 4A/4B: Antigravity SDK / `agy` CLI with Experience matching, Adaptive Brain context, and Per-Session Mem0 SQLite memory.
     - Tier 5: Resilient 14-step multi-tool ReAct loop (`ResilientAgentLoop`) over Gemini 2.5 Flash REST / local vLLM / Ollama with `<view_file>`, `<grep>`, `<patch_file>`, `<write_file>`, `<bash>`, `<desktop>`, `<screen>`, `<experience>`, and transaction rollback.

2. **Optional NVIDIA NOCA Integration (`tchiko/noca_live.py`)**
   - Strictly gated behind `live_mode.command_path == "noca"` or `TCHIKO_LIVE_NOCA=1`.
   - Runtime probing (`probe_noca_runtime`) with 60s/15s TTL caching and mtime-cached settings lookup.
   - Sandboxed task execution (`noca task start/status/result/stop`), cancellation on superseded turn (`should_continue` polling every 0.2s with process-group SIGKILL), and approval/occupied-state fail-safe stop.

3. **Encrypted Remote Control & RC Live Mode (`tchiko/remote/*`)**
   - **Transport & Crypto (`server.py`, `crypto.py`, `sigil.py`, `tunnel.py`)**: Stdlib HTTPS/WSS + localhost HTTP server (`8765`/`8766`) for Cloudflare Quick/Named tunnels; strict Origin & CSP headers; one-time 120s Tchiko Sigil pairing; ECDH P-256 + HKDF-SHA256 + AES-256-GCM `SecureChannel`; strictly single active client; per-IP auth & pairing rate limits; `0600` credential persistence (`config/rc_pair.json`).
   - **RC Live Mode Bridge (`service.py`)**: Push-to-talk audio/transcript utterances (`live_voice_utterance`), server-side silence trimming + STT, sentence-chunked neural TTS streaming (`live_tts_chunk`/`live_tts_done`), barge-in epoch cancellation (`live_tts_interrupt`), live PipeWire/JPEG desktop screen streaming (`live_screen_subscribe` 1–8 FPS with SHA-1 deduplication), remote pointer/keyboard injection (`live_screen_input`), inline approval prompts (`approval_needed` / `approval_response`), config patching, Experience/Brain management, and system telemetry.

4. **Desktop Control, Live Vision & `VirtualRedCursor` (`tchiko/desktop_agent.py`, `tchiko/virtual_cursor.py`)**
   - **3-Tier Desktop Execution**: Tier 1A `try_smart_app_or_url_launch` + Tier 1B `try_instant_desktop_action` (<20ms) + Tier 1B recorded macros (`config/desktop_macros.json`) -> Tier 2 AT-SPI2 semantic UI tree (`target_id`) -> Tier 3 Live PipeWire / silent JPEG VLM loop (`lfm3-vl:2b` / vLLM speculative drafter).
   - **Session-Aware Input Backends**: Linux `/dev/uinput` native (Wayland & X11) with minimum-jerk Bézier movement, `ydotool`, `wtype`, `xdotool`, `pyautogui`, MCP Streamable HTTP / `screenenv`.
   - **Virtual Red Companion Cursor (`VirtualRedCursor`)**: Click-through (`cairo.Region()` + `set_pass_through(True)`), non-focusing GTK3+Cairo overlay with `"Tchiko"` pill and expanding click ripple, automatically enabled in Live Mode (`should_use_virtual_red_cursor`), preserving the user's system cursor (`preserve_system_pointer = True`, instant `0.0s` input hops).

5. **Live Mode Safety Guardrails (`tchiko/live_guardrails.py`, `tchiko/live_upgrade.py`, `tchiko/config_manager.py`)**
   - Destructive-intent detection (`is_destructive_intent`) & 12s `VerbalConfirmGate` ("yes"/"confirm" vs "no"/"cancel").
   - Process-wide `KillSwitch` + global `<Super>Escape` hotkey (`Keybinder`), `pyautogui.FAILSAFE`, and `_cancel_seq` generation counters.
   - Post-action `CorrectionWindow` / `is_barge_in_correction` ("no, undo", "not that one").
   - Stale-turn / generation suppression (`_live_voice_turn`, `_utterance_gen`, `_arm_token`, `_live_tts_epoch`, `_live_session_lock`).
   - RBAC & Policy Engine (`ConfigManager`): 6 granular capabilities, `tool_execution_policy` (`strict` / `request-review` / `always-proceed`), `classify_command` (3-tier), `is_command_allowed` (denylist + `HARDCODED_DANGEROUS_PATTERNS` + allowlist), `is_path_allowed` (traversal + `/etc/shadow`, `/etc/sudoers`, `/boot/` protection), and bi-directional `antigravity.yaml` sync.

---

## 3. Ranked Latency Bottlenecks (Transcript → Execution & Agent Execution)

| Rank | Bottleneck | File & Line Evidence | Code-Backed Estimate |
|---|---|---|---|
| **B1** | **Unconditional LLM `classify_voice_turn` on unmatched Live transcripts (Desktop & RC)** | `main.py:756, 848`; `tchiko/remote/service.py:1426`; `tchiko/voice_engine.py:1959-1965` | **0ms (regex hit) to 450ms–900ms** when unmatched natural speech hits `_quick_llm_humanize` (450ms timeout per backend; up to 2×450ms if vLLM + Ollama both time out on first failure before 10s backoff engages). Also blocks direct-to-Antigravity dispatch required by R3. |
| **B2** | **NOCA enabled by default in `DEFAULT_SETTINGS`** (`command_path: "noca"`) | `tchiko/config_manager.py:252`; `tchiko/noca_live.py:93-97, 197-266`; `main.py:843-855`; `tchiko/remote/service.py:1461-1484` | **~50–500ms+ on cold probe / missing binary** (`probe_noca_runtime` runs `_run_noca(["version"])` and `_run_noca(["gateway", "status"])` subprocesses on cache miss, even though 15s/60s cache helps subsequent calls). Also causes NOCA path to intercept commands before Antigravity when `settings.json` is absent/default. |
| **B3** | **`WarmAgySession.prewarm_async` holds `_turn_lock` during cold startup (2.6–3.3s), causing concurrent voice turns to fall back to a second cold `agy` spawn** | `tchiko/antigravity_runtime.py:438-451, 470-471`; `tchiko/agent_engine.py:2104-2177` | **+2,600–3,300ms wasted** when user speaks within ~3s of toggling Live Mode ON (or on speech onset if still warming). `try_run_turn` calls `_turn_lock.acquire(blocking=False)`, sees prewarm holding `_turn_lock`, returns `"busy"`, and `_agy_turn` spawns a duplicate cold `agy -p` subprocess instead of waiting for or reusing the warming process! |
| **B4** | **Desktop dispatch hops through GTK main thread (`GLib.idle_add`) & constructs chat widgets synchronously before starting agent worker** | `main.py:825`; `tchiko/assistant_window.py:1227-1310` | **~5–80ms+ (or >500ms under GTK/VTE/scroll load)** before `engine.process_prompt_async()` thread even starts. `GLib.idle_add(submit_inline_prompt)` waits for GTK main loop idle, then `_append_user_bubble`, `_create_reply_task`, `_scroll_feed_to_bottom` execute synchronously on GTK thread before spawning the agent thread. |
| **B5** | **`TchikoAgentEngine._handle_prompt` runs ConversationAnalyzer + multi-tier checks + Turn-1 full briefing + SQLite/Mem0 reads before `agy`** | `tchiko/agent_engine.py:583, 663-810, 328-399, 1993-2001` | **~15–60ms local + 1–3KB prompt bloat (adds 200–800ms LLM TTFT on Turn 1)**. Specifically: `sessions.append_message` (SQLite write, line 583); `ConversationAnalyzer.analyze` (line 678) — if classified `casual_chat`, instantiates a fresh `TchikoVoiceEngine(self.config)` (`line 689`) and calls `stream_casual_reply` (up to **1,500ms**); if `needs_clarification`, stalls for user reply; on Turn 1 (`already_briefed=False`), `_build_context_brief` runs `brain.build_prompt_context`, `experiences.match_experiences`, `sessions.search_memories` (SQLite), and injects `OPERATING_RULES` (~2.2KB). |
| **B6** | **`RemoteControlService._process_live_voice_utterance` serializes `_busy` across NOCA/agent and blocks on `wait_for_live_busy_slot` + `asyncio.to_thread` overhead** | `tchiko/remote/service.py:1328-1561` | **0ms–20s** when previous task is active; also runs `self._transcribe_rc_wav_sync` + `ve.classify_voice_turn` sequentially before `_handle_remote_prompt` (which calls `process_prompt_async`). Note: `warm_antigravity_session()` IS fired before transcription (`line 1358`), which hides cold start during STT if not busy. |
| **B7** | **Pointer preservation (`preserve_system_pointer`) incurs GTK main-loop round-trip + `xdotool` subprocess per desktop pointer action** | `tchiko/desktop_agent.py:724-760, 780-795, 1016-1037` | **~10–35ms per click/move** (up to **300ms** timeout if GTK main thread is busy) due to `_read_gdk_pointer_xy_on_main()` (`GLib.idle_add` + `done.wait(0.3)`) + `subprocess.run(["xdotool", "mousemove", ...])` on `uinput` restore. |
| **B8** | **Synchronous disk/SQLite I/O during `_agy_turn` completion & `_maybe_auto_learn`** | `tchiko/agent_engine.py:591, 1967, 2038, 2142` | **~5–30ms** per turn (`_save_memory()` JSON write + `sessions.append_message` SQLite write + `_maybe_auto_learn` before `on_complete`). |
| **B9** | **Wayland screen capture portal fallback** | `tchiko/desktop_agent.py:1375-1432, 1763-1765` | **~100–5,000ms** if PipeWire `LiveScreenStream` and silent tools (`grim`/`ffmpeg`/`mss`) fail and `capture_wayland_portal_png` D-Bus portal runs (only on `allow_portal_fallback=True`). |

---

## 4. Safety Guardrails & `VirtualRedCursor` Invariants to Preserve

1. **Destructive-Action Verbal Confirmation (`VerbalConfirmGate`)**
   - `tchiko/live_guardrails.py:13-61, 114-171`: `is_destructive_intent()` catches `rm -`, `delete`, `sudo `, `pkexec`, `mkfs`, `shutdown`, `reboot`, `send email/message`, `run command/terminal`, etc.
   - `main.py:683-699`: Resolves pending confirmations (`confirm` -> `confirm_destructive()`, `deny` -> cancel) and gates new destructive transcripts (`upgrade.check_guard(transcript) == "confirm"` -> speaks prompt even when `silent_actions=True`, verified by `test_live_direct_action.py:293-307`).
   - `tchiko/desktop_agent.py:2065-2086`: Enforces `upgrade.check_guard` / `is_destructive_intent` inside `run_goal()` and returns `exit_code=409`.
   - **Actionable Finding (Gap)**: `tchiko/remote/service.py:_process_live_voice_utterance` currently has **no** `live_guardrails` check (`VerbalConfirmGate` / `KillSwitch` / `observe_correction`). To meet R4 ("across desktop and Remote Control Live Mode"), RC Live Mode must enforce the same confirmation/kill-switch gates (and speak confirmation prompts even when `silent_actions=True`).

2. **Kill-Switch, Barge-In & Correction Window**
   - `KillSwitch` (`live_guardrails.py:87-112`) + `<Super>Escape` (`bind_kill_hotkey` on GTK main thread via `live_upgrade.py:104-116`).
   - `LiveModeController.stop()` (`live_mode.py:447-457`) trips `upgrade.kill.trip("live-mode-stop")` and calls `voice_engine.invalidate_live_session()` **before** config I/O.
   - `DesktopVisionAgent.cancel()` (`desktop_agent.py:1603-1620`) increments `_cancel_seq` and sets `_cancel_event`; `run_goal()` checks `_abort_requested(start_seq)` before and during every step/action and enforces active-window Terminal focus guard (`desktop_agent.py:2382-2389`).
   - Instant voice controls (`detect_instant_voice_control`: `mute_speech`, `stop_desktop`, `repeat_last`) execute in `<1ms` in both `main.py:658-673` and `remote/service.py:1393-1418`.
   - `pyautogui.FAILSAFE = True` preserved (`live_guardrails.py:76-84`, `desktop_agent.py:1544`).

3. **Stale-Turn & Generation Suppression**
   - Desktop: `_live_voice_turn` (`_bump_live_voice_turn` / `_live_turn_is_current`), `utterance_gen`, `session` (`_live_session_lock` + `_voice_session_is_current`), `early_start` ownership (`_claim_early_owner`, `_release_unowned_early_start`), and `LiveModeController._arm_token`.
   - Remote Control: `_live_tts_epoch` checked before/during TTS streaming (`_stream_rc_tts_async`), NOCA handoff (`should_continue=lambda: my_epoch == self._live_tts_epoch`), and `_handle_remote_prompt` completion summary.

4. **Capability & RBAC Enforcement (`ConfigManager` + `LinuxSystemToolkit` + `DesktopVisionAgent`)**
   - `ConfigManager.is_command_allowed()`, `is_path_allowed()`, `can_execute_capability()`, `requires_manual_review()`, `classify_command()`.
   - `DesktopVisionAgent.run_goal` (`line 2032`) and `execute_remote_input` (`line 1770`) both enforce `can_execute_capability("desktop_automation")` and audit log via `toolkit._append_audit_entry()`.
   - `RemoteControlService._apply_config_patch` validates policies against `VALID_TOOL_POLICIES` / `VALID_ACCESS_POLICIES` and capability whitelist.
   - `antigravity.yaml` sync in `ConfigManager._sync_antigravity_yaml()` (`config_manager.py:1046-1080`) runs on every `ConfigManager.save()`, so tests touching `antigravity.yaml` must use temp `ConfigManager` paths or never leave root `antigravity.yaml` mutated.

5. **`VirtualRedCursor` Invariants**
   - `should_use_virtual_red_cursor(config.data)` (`live_config.py:52-63`): True whenever `desktop_control.show_virtual_cursor` OR `want_live_runtime` (Live Mode active).
   - `preserve_system_pointer` synced in `LiveModeController.start()`/`stop()`, `LiveUpgradeRuntime.warm_speech_onset()`, `DesktopVisionAgent._ensure_persistent_controller()`, and `DesktopVisionAgent.run_goal()` (`show` on start/onset, `hide` on stop only if `not should_use_virtual_red_cursor`).
   - Instant `0.0s` input hop (`hop = 0.0 if self.preserve_system_pointer else None`, `drag_norm(..., duration=hop)` with `0.015s` settle, `pyautogui` `duration=0.0`), while `VirtualRedCursor` renders the smooth Bézier animation + click ripple on the click-through GTK3+Cairo overlay.
   - `_normalize_coord_pair` handles both normalized `0..1` and `0..1000` coordinates for `x,y` and `x2,y2`.
   - Wayland caveat: `_restore_pointer_silent` uses `xdotool` (XWayland) + `uinput.move_norm` (primary monitor coords vs `get_desktop_size()`), and `_query_pointer_norm` via GDK on Wayland only sees pointers over Tchiko's own windows.

---

## 5. Cross-Module Interface Contracts

| Producer → Consumer | Contract / Signature & Semantics |
|---|---|
| `main.py` / `remote/service.py` → `agent_engine.warm_antigravity_session()` | `() -> bool`. Non-blocking prewarm of `WarmAgySession` if `warm_session` is True, SDK inactive, and `agy_bin` exists. Safe to call repeatedly. |
| `agent_engine._agy_turn` → `antigravity_runtime.WarmAgySession.try_run_turn(...)` | `(spec: AgyLaunchSpec, prompt_builder: Callable[[bool], str], on_init: Callable[[str], None], on_event: Callable[[Dict], None]) -> Tuple[str, str, int]` returning `("done"\|"busy"\|"failed", error_detail, emitted_activity_flag)`. Callers fall back to one-shot `agy -p` ONLY on `"busy"` or `("failed", ..., 0)` so side effects are never duplicated. |
| `main.py` / `remote/service.py` → `noca_live.try_noca_live_command(query, should_continue)` | Returns `NocaTaskOutcome(handled, output, reason, task_id, missing)`. Once `noca task start` succeeds, `handled=True` is sticky across timeouts/errors/approvals/cancellations so callers never double-execute on Antigravity. |
| `main.py` / `remote/service.py` / `agent_engine.py` → `live_config` | `silent_actions_enabled(cfg) -> bool` (default `True`); `should_speak_live_action(cfg, flag_key) -> bool` (False if `silent_actions` is True); `should_speak_casual_talk(cfg) -> bool` (True when `silent_actions` is True, else `voice.speak_completions`); `should_use_virtual_red_cursor(cfg) -> bool`. |
| `agent_engine.py` / `early_start.py` / `remote/service.py` → `desktop_agent.DesktopVisionAgent` | `run_goal(goal, on_step, on_active_change, max_steps, force_visual, *, cancel_seq) -> ToolResult` (`exit_code=130` aborted, `409` verbal confirm needed, `126` capability denied); `execute_remote_input(act) -> Tuple[bool, str]`; `capture_frame_jpeg(max_width, quality, allow_portal_fallback) -> Optional[bytes]`; `cancel()`. |
| `desktop_agent.DesktopInputController` → `virtual_cursor.VirtualRedCursor` | `on_cursor_event(event, nx, ny, detail)` where `event in {"show", "hide", "move", "click", "right_click", "double_click", "drag", "scroll", "reticle"}` and `nx, ny in [0.0, 1.0]`. Thread-safe via `GLib.idle_add`. |
| `remote/service.py` ↔ `agent_engine.TchikoAgentEngine` | `process_prompt_async(prompt, on_thought, on_tool_call, on_token, on_complete, on_state_change, on_approval_needed, on_clarification_needed, on_experience_event, on_phase)`. `_handle_remote_prompt` serializes via `self._busy` and bridges `on_approval_needed` over encrypted WebSocket (`approval_needed` / `approval_response`). |
