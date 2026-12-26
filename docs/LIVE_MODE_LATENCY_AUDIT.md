# Live Mode End-to-End Latency Audit

This report audits Tchiko Assistant's **Live Mode** pipeline end-to-end across desktop (`main.py`, `tchiko/`) and Remote Control (`tchiko/remote/service.py`), ranking every bottleneck across all four pipeline stages, documenting the implemented optimizations with exact `file:line` references, recording genuine before/after measurements from `benchmarks/bench_live_mode_e2e.py` (both offline loopback and real host `agy 1.6.4`), and separating software fixes from remaining external and hardware-bound limits.

## 1. Executive Summary

By default, Live Mode now routes completed voice transcripts directly from speech-to-text (`stt`) to Antigravity (`WarmAgySession` / `TchikoAgentEngine(..., live_direct=True)`) while keeping instant voice controls (`stop talking`, `stop desktop control`, `repeat that`), deterministic desktop actions, verbal destructive confirmation, kill-switch/barge-in, stale-turn suppression, and `VirtualRedCursor` pointer preservation active.

| Metric | Before (Legacy Path) | After (Current Default) | Provenance |
|---|---:|---:|---|
| Transcript -> agent dispatch (`p95`, `n=40`) | `0.5427 ms` (loopback HTTP classifier) / up to `450 ms` local LLM | **`0.0367 ms`** (`0.0348 ms` median, `14.79x` faster) | **Measured (offline/mocked)** |
| Off-GTK standby pool caller return (`p95`, `50 ms` work) | Blocked GTK main-loop `GLib.idle_add` (`15–60+ ms`) | **`0.5501 ms`** | **Measured (offline/mocked)** |
| Classifier & NOCA calls on default unmatched command | `1` LLM classifier + up to `2` NOCA CLI probes (`50–200 ms`) | **`0` classifier, `0` NOCA probes, `0` NOCA calls** | **Measured (offline/mocked)** |
| Utterance coalescer wait (complete command) | `650.7318 ms` (or `1550 ms` phrasal tail false positive) | **`0.4043 ms`** (`0 ms` timer wait, `1,610x` faster) | **Measured (offline/mocked)** |
| Warm session `/v1/models` probes (`n=20` WS + `n=10` HTTP) | `5` probes per `5` turns (`1` per turn) | **`0` warm probes** (WS reused, `0` new handshakes) | **Measured (offline/mocked)** |
| Antigravity turn completion (`agy 1.6.4` host) | `5,705.15 ms` cold one-shot (`3,058.59 ms` init) | **`1,349.32 ms`** Turn 1 / **`1,903.82 ms`** Turn 2 (`3.0x`–`4.23x` faster) | **Measured (real host `agy 1.6.4`)** |
| Turn-1 context brief size (`live_direct=False` vs `True`) | `3,086` chars (`0.8472 ms`) | **`861` chars** (`0.0255 ms`, `-72.1%`) | **Measured (offline/mocked)** |
| Remote Control `live_voice_utterance` (`p95`, `n=10`) | Invoked `classify_voice_turn`, omitted `live_direct` | **`4.6822 ms`** E2EE WS+FakeAgy (`0` classifier/NOCA) | **Measured (offline/mocked)** |
| `VirtualRedCursor` action + pointer restore (`p95`, `n=20`) | `15–300 ms` (`xdotool` / GDK timeout stalls) | **`0.0157 ms`** (`uinput`, `0.0s` drag hop, preserved) | **Measured (offline/mocked)** |

## 2. End-to-End Live Mode Pipeline Architecture

```text
Mic (pw-record 20ms / arecord 40ms)
  └─▶ SileroVAD (ONNX 1-thread, non-spinning) + BargeInDetector
        └─▶ streaming_stt (/v1/realtime WS pool or HTTP keep-alive / sherpa_onnx / gemini_speech)
              ├─▶ EarlyStartController (480ms partial probes, 2-agreeing-partial launch)
              └─▶ UtteranceTurnCoalescer (0ms flush in direct_execute mode)
                    └─▶ Router (main.py:_route_voice_transcript / remote/service.py)
                          ├─▶ Instant controls (<1ms: mute_speech / stop_desktop / repeat_last)
                          ├─▶ Guardrails (CorrectionWindow, VerbalConfirmGate, KillSwitch)
                          ├─▶ Deterministic desktop match (matched_live_desktop_command)
                          └─▶ Direct fast path (should_use_direct_live_fast_path == True)
                                └─▶ _StandbyDispatchPool -> submit_live_prompt_off_gtk
                                      └─▶ TchikoAgentEngine(live_direct=True)
                                            ├─▶ WarmAgySession (agy stream-json --effort low)
                                            └─▶ DesktopVisionAgent + VirtualRedCursor (uinput 0.0s hop)
```

### Latency Measurement Definitions

Per [`docs/LIVE_MODE.md`](LIVE_MODE.md), `SpeechToActionTimer` (`tchiko/live_action_timer.py:17-118`) records end-to-end user-perceived splits (`speech_onset`, `end_of_speech`, `final_stt`, `coalescer`, `classify`, `planner`, `run_goal`, and `first_action`), whereas `DesktopVisionAgent.run_goal` reports its internal `latency_ms` planner/executor span only. The benchmark suite `benchmarks/bench_live_mode_e2e.py` isolates and measures each software stage cleanly without requiring GPU servers.

## 3. Stage-by-Stage Bottleneck Audit & Before/After Fixes

### 3.1 Stage (a): Mic, VAD, STT & Probe Caching

Ranked bottlenecks audited across `tchiko/voice_engine.py`, `tchiko/streaming_stt.py`, `tchiko/silero_vad.py`, `tchiko/model_probe_cache.py`, `tchiko/gemini_speech.py`, `tchiko/tts_runtime.py`, and `config.py`:

| Rank | Bottleneck | Before | Implemented Fix (`file:line`) | Impact |
|---|---|---|---|---|
| A1 | Post-STT coalescer grace wait on complete commands & phrasal tails | `UtteranceTurnCoalescer` held `650 ms` on complete commands and `1550 ms` on phrasal/WH tails (`"turn dark mode on"`). | `_is_direct_execute_mode()` + immediate `flush_now()` (`tchiko/voice_engine.py:1153-1161, 2027-2033`); `_PREP_TAIL_RE`, `_COMPLETE_PHRASAL_TAIL_RE`, `_WH_QUESTION_PREP_RE`, and punctuation stripping (`256-273, 349-369`). | **`650.7318 ms` -> `0.4043 ms`** (`1,610x`, **Measured offline**). |
| A2 | `transcribe_realtime` discarding `final` & stalling on WS close/EOF | Idle `recv_json(timeout=0.4)` exceptions dropped `final` (`42–450 ms` wait); dict `delta` stringified with `str()`. | `_MiniWebSocket.recv_event()` explicit status (`tchiko/streaming_stt.py:440-487`), `_extract_realtime_raw_text()` (`612-624`), `_transcribe_realtime_with_status()` (`635-757`), and persistent `_ws_pool` (`48-49, 558-609`). | Eliminates `42–450 ms` false drops; `0` new WS handshakes over `20` warm turns (**Measured offline**). Note: client WS `_MiniWebSocket` still incurs ~42 ms loopback Nagle/delayed-ACK across back-to-back `append`+`commit` frames (`http` keep-alive is `1.2177 ms` median). |
| A3 | Uncached `/v1/models` probes & global cache wipe on single failure | Global `invalidate_model_probe_cache("stt")` evicted healthy hosts; LLM/TTS probes uncached (`4 -> 8 -> 12` cumulative HTTP probes). | Thread-safe `model_probe_cache` (`tchiko/model_probe_cache.py:17-99`) checks `is_probe_in_backoff` before `get_cached_models`, evicts only the failed `(kind, base_url)` with `10s` cooldown (`streaming_stt.py:181-226, 856`; `voice_engine.py:1205-1231`; `tts_runtime.py:122-203`). | **`0` warm `/v1/models` probes**; `0` repeat probes on dead ports in `0.0044 ms` (**Measured offline**). |
| A4 | Per-call TCP/TLS connection setup on HTTP STT/TTS/LLM/Gemini | Fresh `urllib.request.urlopen()` socket per request. | `pooled_urlopen()` via shared `urllib3.PoolManager(num_pools=16, maxsize=8)` and `close_http_pool()` (`tchiko/model_probe_cache.py:191-290`) wired into `streaming_stt.py:197, 323`, `tts_runtime.py`, `gemini_speech.py:177`, and `voice_engine.py`. | **`0` new TCP accepts** across `10` warm HTTP `/v1/audio/transcriptions` calls (`1.2177 ms` median, **Measured offline**). |
| A5 | Silero ONNX / OpenBLAS thread spinning & per-frame allocations | Default per-core ONNX + OpenBLAS thread pools spun between 20ms chunks, competing with GTK. | `OPENBLAS_NUM_THREADS=1` (`config.py:28`); `intra_op=1`, `inter_op=1`, `allow_spinning="0"`, preallocated `_pad_buf`/`_sr_arr`/`_init_state`, `np.frombuffer` + in-place multiply (`tchiko/silero_vad.py:97-111, 132-176`); 2-frame resume debounce (`voice_engine.py:1665-1701`). | Eliminates background CPU spinning; ~`48–58 µs` per 20ms frame (**Code-backed / M1 verified**). |
| A6 | Gemini speech disk JSON reads & repeated failing cloud timeouts | Read `config/settings.json` per call and retried failing endpoints without backoff. | Mtime-cached `_settings_speech_path()`, `15s` transient / `60s` auth backoff (`tchiko/gemini_speech.py:38-42, 61-113`), `TCHIKO_LIVE_GEMINI_SPEECH="0"` default (`config.py:19`). | Eliminates per-turn disk reads and `15–60s` fast-fail avoids cloud hangs (**Code-backed**). |
| A7 | Concurrent utterance drops & Sherpa recognizer reload | Non-blocking `_stt_sem` dropped overlapping speech; `OfflineRecognizer` re-initialized per call. | `_enqueue_or_start_stt()` queues up to 4 utterances (`tchiko/voice_engine.py:1738-1758, 1825-1864`); `_sherpa_recognizers` cache (`tchiko/streaming_stt.py:45-46, 156-168`). | Zero dropped back-to-back utterances (**Code-backed**). |

### 3.2 Stage (b): Transcript-to-Agent Dispatch & Guardrails

Ranked bottlenecks audited across `main.py`, `tchiko/live_config.py`, `tchiko/noca_live.py`, `tchiko/early_start.py`, and `tchiko/live_guardrails.py`:

| Rank | Bottleneck | Before | Implemented Fix (`file:line`) | Impact |
|---|---|---|---|---|
| B1 | Unconditional `classify_voice_turn` LLM call on unmatched speech | Unmatched utterances invoked `voice_engine.classify_voice_turn()` (up to `450 ms` local LLM call plus `1.5–3.0s` casual-chat misroute risk). | `should_use_direct_live_fast_path(config_data, transcript)` (`tchiko/live_config.py:114-131`, default `direct_execute=True`) skips classifier and NOCA in `main.py:1113-1167` and `tchiko/remote/service.py:1532-1557`. Instant controls (`main.py:1023-1036`) and deterministic desktop matches (`1084-1109`) stay `<1 ms`. | **`0` classifier calls**; **`0.0367 ms`** p95 dispatch vs `0.5427 ms` loopback classifier (`14.79x` faster, **Measured offline**). |
| B2 | Default `command_path="noca"` & uncached NOCA CLI probes | `DEFAULT_SETTINGS["live_mode"]["command_path"]` was `"noca"`; `probe_noca_runtime()` spawned `noca version` + `noca gateway status` (`10s` timeout each) per turn. | Default `"command_path": "current"` (`tchiko/config_manager.py:255`); `2.0s` TTL + mtime cache on `_settings_command_path()` invalidated on `ConfigManager.save()` (`tchiko/noca_live.py:53-102`, `config_manager.py:641-646`); `60s`/`15s` TTL cache on `probe_noca_runtime()` (`209-278`). | **`0` NOCA probe calls** and **`0` NOCA calls** on default Live Mode (**Measured offline**). |
| B3 | Per-turn thread spawn & `GLib.idle_add` GTK main-loop queue wait | Spawned an OS thread per turn and waited on GTK idle loop (`15–60+ ms` under Cairo/UI load) before calling `process_prompt_async`. | `_StandbyDispatchPool` pre-warms 4 standby daemon threads (`main.py:229-386, 1130-1166`); `_dispatch_live_prompt_to_agent` calls `submit_live_prompt_off_gtk` (`main.py:1589-1634`, `tchiko/assistant_window.py:1419-1525`). | Caller returns in **`0.5501 ms` p95** even when engine work takes `50 ms` (**Measured offline**). |
| B4 | Unconditional early-start `covers` / blocking `wait_for_runner()` | Checked `classify_early_start` and ran `early.reset()` even when no early plan was armed. | Guarded on `early._fired_plan is not None or early._in_flight_key` (`main.py:1116-1123, 1380-1417`). | Eliminates spurious regex/`shutil.which` checks (**Code-backed**). |
| B5 | `VerbalConfirmGate` loop & brief/silent-action override bugs | `check_guard` re-prompted after `take_confirmed()`; `silent_actions=True` suppressed explicit brief requests. | `confirmed=True` passed when `resolved == "confirm"` (`main.py:1051-1062`); `wants_live_brief_or_followup()` (`tchiko/live_config.py:98-103`) re-enables spoken summary on demand (`main.py:1486-1490`; `remote/service.py:1476-1522`). | Preserves safety confirmation and on-demand briefs with `0` TTS calls on default actions (**Measured offline**). |

### 3.3 Stage (c): Antigravity & Agent Execution

Ranked bottlenecks audited across `tchiko/antigravity_runtime.py`, `tchiko/agent_engine.py`, `tchiko/conversation.py`, and `tchiko/config_manager.py`:

| Rank | Bottleneck | Before | Implemented Fix (`file:line`) | Impact |
|---|---|---|---|---|
| C1 | Cold `agy -p` startup (~3.0s) & `prewarm_async` `"busy"` lock collision | `prewarm_async` held `_turn_lock` across `_ensure_started_locked`, forcing Turn 1 to see `"busy"` and spawn a duplicate cold `agy -p` (`~5.7s`). | `WarmAgySession` separates `_init_lock` + `_warm_done_event` + `_generation` from `_turn_lock`, polls `line_q` outside `_state_lock`, and waits on `_warm_done_event` (`tchiko/antigravity_runtime.py:228-630`, `--effort low` at `207-225`). | Real `agy 1.6.4`: **`5,705.15 ms` cold -> `1,349.32 ms` Turn 1 -> `1,903.82 ms` Turn 2** (`3.0x`–`4.23x` faster, `conv_id_reused=True`, **Measured real host**). Stub subprocess: `13.0149 ms` -> `0.0443 ms` (`293.57x`). |
| C2 | `ConversationAnalyzer.analyze` stalls & Turn-1 context brief bloat | Unconditional `ConversationAnalyzer.analyze` risked `1.5s` casual-chat spawns or `needs_clarification` stalls; Turn-1 brief queried Brain DB + Mem0 + `OPERATING_RULES` (`~3–4.8 KB`). | `TchikoAgentEngine.process_prompt_async(..., live_direct=True)` (`tchiko/agent_engine.py:636, 781-955, 3530`) skips `ConversationAnalyzer` and Turn-1 DB queries; `_build_context_brief(..., live_direct=True)` (`356-385`) uses cached `_machine_profile_cache` warmed in `__init__` (`200`). | Clean-DB brief shrinks from **`3,086` chars (`0.8472 ms`) -> `861` chars (`0.0255 ms`)** (`-72.1%` size, **Measured offline**). |
| C3 | `ConfigManager._sync_antigravity_yaml()` mutating repo `antigravity.yaml` | Temp `ConfigManager` instances overwrote `PROJECT_ROOT/antigravity.yaml`. | Writes `PROJECT_ROOT/antigravity.yaml` only when `config_path` resolves to `CONFIG_PATH` or `ANTIGRAVITY_YAML_PATH` was explicitly overridden (`tchiko/config_manager.py:1084-1095`). | `antigravity.yaml` SHA-256 `57f14a94...` stays invariant (**Measured**). |

### 3.4 Stage (d): GTK/UI, Live Mode Lifecycle, Remote Control & `VirtualRedCursor`

Ranked bottlenecks audited across `tchiko/assistant_window.py`, `tchiko/live_mode.py`, `tchiko/remote/service.py`, `tchiko/desktop_agent.py`, and `tchiko/virtual_cursor.py`:

| Rank | Bottleneck | Before | Implemented Fix (`file:line`) | Impact |
|---|---|---|---|---|
| D1 | Hidden `assistant_window` 66Hz Cairo/SVG redraw loop & leaked timers | `_tick_avatars` rendered every `15 ms` even when the Chat window was hidden (Live Mode's normal state); monitor timers leaked on destroy. | `self.get_visible()` + `get_mapped()` guard and `33_000 µs` sleepy throttle (`tchiko/assistant_window.py:1254-1269`); `_on_live_monitor_destroy` removes GLib timers (`628-638`). | Eliminates 66Hz hidden GTK main-loop CPU contention (**Code-backed**). |
| D2 | Sequential `LiveModeController` startup delaying `agy` prewarm | `_trigger_warm_agent()` ran at the end of `_start_locked()`, after `config.save`, `upgrade.start()`, `voice_engine.start_live()`, and `_arm_vision`. | `_trigger_warm_agent()` moves right after `invalidate_model_probe_cache()` (`tchiko/live_mode.py:320-322`), overlapping `~3.0s` `agy` init with VAD/mic/vision startup. | Overlaps ~200–1000+ ms of startup work (**Code-backed**). |
| D3 | Pointer preservation subprocess & GDK main-thread stalls (`15–300 ms`) | `_restore_pointer_silent` spawned `xdotool`; `_read_gdk_pointer_xy_on_main` waited `300 ms`; `get_screen_size` ran uncached `xrandr`; `VirtualRedCursor` leaked 16ms timers. | `5s`/`10s` screen-size cache (`tchiko/desktop_agent.py:139-226`); `GLib.MainContext.default().acquire()` fast skip + `0.08s` timeout + `2s` cooldown (`745-782`); zero-subprocess `uinput.move_norm(..., duration=0.0)` restore (`830-839`); `0.0s` drag hop (`1098`); `VirtualRedCursor` caches & timer cancel (`tchiko/virtual_cursor.py:88, 176-192, 342-357, 495, 508`). | **`0.0157 ms` p95** per `uinput` click/drag with pointer preserved and `0.0s` drag hop (**Measured offline**). |
| D4 | Remote Control Live Mode parity & stale-epoch stalls | `tchiko/remote/service.py` ran `classify_voice_turn`, omitted `live_direct`, and lacked full desktop guardrail parity. | Mirrors Desktop fast path (`tchiko/remote/service.py:1532-1557, 2153-2162`), `live_direct=True`, `wants_live_brief_or_followup`, `VerbalConfirmGate`/`KillSwitch`/`CorrectionWindow`, and `utterance_gen` + `live_tts_epoch` stale-turn suppression (`1376-1715`). | **`4.6822 ms` p95** full encrypted WS round-trip + FakeAgy turn with `0` classifier and `0` NOCA calls (**Measured offline**). |

## 4. Reproducible Benchmark Results (`benchmarks/bench_live_mode_e2e.py`)

Both offline loopback (`<2.5s`) and isolated real-`agy` runs were executed directly against the workspace prior to finalizing this report. Note that `benchmarks/bench_voice_latency.py` remains untouched as the companion live-Ollama `lfm3-audio:2b` audio benchmark.

### 4.1 Offline / Loopback Run (`--json`, `total_benchmark_ms = 2476.45 ms`)

```bash
.venv/bin/python benchmarks/bench_live_mode_e2e.py --json
```

| Field | Measured Value | SLA / Verification |
|---|---|---|
| `iterations` / `warmup_iterations` | `40` / `5` | `>= 20` PASS |
| `dispatch_min_ms` / `dispatch_median_ms` / `dispatch_p95_ms` / `dispatch_max_ms` | `0.0340` / `0.0348` / **`0.0367`** / `0.0379 ms` | `< 5.0 ms` PASS |
| `before_dispatch_median_ms` / `dispatch_before_p95_ms` | `0.1528` / `0.5427 ms` (`14.79x` speedup on loopback) | `before_classifier_calls = 10` |
| `off_gtk_p95_ms` | `0.5501 ms` (against `50 ms` engine sleep) | Non-blocking PASS |
| `classifier_calls` / `noca_probe_calls` / `noca_calls` | `0` / `0` / `0` | `== 0` PASS |
| `silent_actions_enforced` / `silent_tts_calls` | `true` / `0` | Enforced PASS |
| `stt.coalescer_before_ms` -> `stt.coalescer_after_ms` | `650.7318 ms` -> `0.4043 ms` | Immediate flush PASS |
| `stt.cold_models_probes` -> `warm_models_probes` | `5` -> **`0`** (`ws_connection_reused = true`, `http_warm_tcp_accepts = 0`) | `== 0` PASS |
| `stt_pipeline_ms` (`stt.warm_ms` / `stt.p95_ms` / `stt.http_warm_median_ms`) | `42.0484` / `42.9417` / `1.2177 ms` | WS reused (`20` turns) |
| `stt.unreachable_repeat_probes` / `unreachable_skip_4x_ms` | `0` / `0.0044 ms` | Negative backoff PASS |
| `agy.cold_ms` -> `agy.warm_ms` (`stub_agy.py`) | `13.0149 ms` -> `0.0443 ms` (`293.57x` faster, `conv_id_reused = true`) | Warm < Cold PASS |
| `agy.brief_chars_before` -> `agy.brief_chars_after` | `3,086` -> `861` chars (`0.8472 ms` -> `0.0255 ms`) | Lean brief PASS |
| `remote.rc_dispatch_median_ms` / `rc_dispatch_p95_ms` | `3.6289` / `4.6822 ms` (`0` classifier, `0` NOCA) | RC parity PASS |
| `virtual_cursor.action_p95_ms` / `pointer_preserved` / `drag_hop_sec` | `0.0157 ms` / `true` / `0.0s` | Cursor invariant PASS |

> **Clean-DB Isolation & Run-to-Run Variance**: `_isolated_bench_env()` isolates `agent_engine.CHAT_DB_PATH`, `system_tools.AUDIT_LOG_PATH`, `LiveTelemetryStore`, `SemanticMemory`, `AdaptiveBrain`, and `LiveScreenStream` into a fresh `tmp_path` so zero production `config/*` files or Mem0 rows are read (`brief_chars_before = 3,086` = `2,729` base prompt + `357` clean 1-session Adaptive Brain block with zero Mem0 recall, vs `3,327` chars / `12–28 ms` when `agent_engine.CHAT_DB_PATH` previously leaked to `config/chat_sessions.db`). Across repeated offline runs on this host, typical observed ranges are `dispatch_p95_ms ~0.032–0.038 ms`, `dispatch_before_p95_ms ~0.15–0.76 ms`, `off_gtk_p95_ms ~0.13–1.52 ms`, `stt.http_warm_median_ms ~0.89–1.22 ms`, `stub_agy warm_ms ~0.04–0.23 ms`, and `remote.rc_dispatch_p95_ms ~3.12–7.11 ms`.

### 4.2 Real Host `agy 1.6.4` Probe (`--real-agy --json`, `total_benchmark_ms = 14874.38 ms`)

```bash
.venv/bin/python benchmarks/bench_live_mode_e2e.py --real-agy --json
```

| `real_agy` Field | Measured Value (Isolated Temp Workspace) | Notes |
|---|---|---|
| `version` | `1.6.4` (`/home/level-78/.local/bin/agy`) | `--effort low --disable-slash-commands` |
| `cold_init_ms` | `3,058.59 ms` | One-shot `agy -p` startup to `init` event |
| `cold_ttft_ms` / `cold_completion_ms` | `4,734.68 ms` / `5,705.15 ms` | Includes process spawn + init + cloud LLM turn |
| `prewarm_ms` | `3,124.99 ms` | Background `WarmAgySession.prewarm_async` startup |
| `warm_turn1_ttft_ms` / `warm_turn1_completion_ms` | `1,328.00 ms` / `1,349.32 ms` | Process already warm (`4.23x` faster vs cold) |
| `warm_turn2_ttft_ms` / `warm_turn2_completion_ms` | `1,903.80 ms` / `1,903.82 ms` | Persistent stdin/stdout reuse (`3.0x` faster, `conv_id_reused = true`) |

## 5. Remaining External & Hardware-Bound Limits

These six latency bounds are imposed by physical audio hardware, display/compositor protocols, or remote inference services rather than Tchiko's dispatch layer:

1. **Microphone Capture Cadence, VAD Silence Floor & Echo Guard** (`tchiko/voice_engine.py:1476-1514, 1616, 1642`): `pw-record --latency 20ms` / `arecord --buffer-time=40000` delivers 20 ms PCM frames, requiring a `60 ms` onset guard (3 frames), a `240–520 ms` adaptive silence tail (default `520 ms`, floor `240 ms`), and a `280 ms` post-speak echo guard (mitigated for instant/launch commands by `480 ms` partial probes and `EarlyStartController`).
2. **STT Server Inference & Cloud API RTT** (`tchiko/streaming_stt.py:261-359, 635-758`, `tchiko/gemini_speech.py:259-291`): Local vLLM/Speaches/sherpa-onnx inference depends on GPU VRAM/compute; `gemini-transcribe-1` REST calls (`POST /v1beta/interactions`) are bound by WAN HTTPS RTT and audio upload size. Additionally, `_MiniWebSocket` sends `append` + `commit` frames without `TCP_NODELAY` on the client socket (~42 ms loopback Nagle/ACK delay when WS is used vs ~1 ms HTTP keep-alive).
3. **`agy` Upstream LLM API TTFT & Missing Python SDK** (`tchiko/antigravity_runtime.py:31-39, 228-630`): `google-antigravity` SDK (`HAS_ANTIGRAVITY_SDK`) is not installed in `.venv`, so `WarmAgySession` drives `agy 1.6.4` over NDJSON pipes. Even with `0 ms` Turn-2+ startup overhead, each turn incurs **`~1.33–1.90 s`** of upstream cloud LLM planning and TTFT.
4. **Wayland Global Pointer Query & Subprocess Fallback** (`tchiko/desktop_agent.py:728-858`): Native Wayland compositors do not expose global pointer coordinates via GDK3 outside Tchiko's own windows, and `xdotool` only queries XWayland (`_query_pointer_norm` falls back cleanly to `None`). When coordinates are available, GDK main-thread query is capped at `<= 80 ms` and `/dev/uinput` restore takes `<0.1 ms`, whereas `ydotool`/`xdotool` fallbacks incur `~5–35 ms` subprocess overhead.
5. **XDG Desktop Portal `ScreenCast` & UI Change Settle** (`tchiko/screen_stream.py:33-59, 149-250`, `tchiko/desktop_agent.py:2478-2479`): Initial D-Bus portal negotiation runs off-thread (`_arm_vision`); steady-state frame reads take `<1 ms` from RAM, while `wait_for_ui_change` waits up to `1.1 s` if the compositor screen diff has not settled.
6. **TTS Playback Buffer & Remote Control Network Tunnel** (`tchiko/voice_engine.py:752-799`, `tchiko/remote/service.py:1200-1413`): `pw-cat --latency 25ms` adds audio sink buffering plus neural TTS synthesis time; Remote Control adds LAN or Cloudflare Tunnel WebSocket RTT and AES-256-GCM framing on top of host dispatch.

## 6. Safety & Regression Verification

All R4 production invariants remain intact across Desktop and Remote Control Live Mode:

- **Guardrails & Stale-Turn Protection**: `VerbalConfirmGate` (audible destructive confirmation even under `silent_actions=True`), `KillSwitch`, `CorrectionWindow`, RBAC permissions, and `utterance_gen` / `live_tts_epoch` stale-turn suppression remain enforced (`main.py:1038-1072`, `tchiko/remote/service.py:1476-1522`).
- **`VirtualRedCursor` & Non-Live Chat**: `should_use_virtual_red_cursor`, `preserve_system_pointer`, and `0.0s` drag hop remain active in Live Mode; non-Live chat keeps `live_direct=False` (`ConversationAnalyzer`, `PendingTask`, full context brief).
- **Config & YAML Isolation**: `benchmarks/bench_live_mode_e2e.py` isolates all paths and env vars into `tempfile.TemporaryDirectory()`, leaving `PROJECT_ROOT/antigravity.yaml` unmodified (`mode: autonomous`, `tool_execution_policy: always-proceed`, SHA-256 `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).

### Reproducible Verification Commands

```bash
.venv/bin/python -m py_compile benchmarks/bench_live_mode_e2e.py benchmarks/bench_voice_latency.py
.venv/bin/python benchmarks/bench_live_mode_e2e.py --json
TCHIKO_LIVE_NOCA=1 TCHIKO_STT_URL=http://127.0.0.1:19992 TCHIKO_TTS_URL=http://127.0.0.1:19993 TCHIKO_E2E_REAL_AGY=0 .venv/bin/python benchmarks/bench_live_mode_e2e.py --json
.venv/bin/python benchmarks/bench_live_mode_e2e.py --real-agy --json
.venv/bin/python -m pytest tests/e2e_live -k "f16 or t3_19 or t4_10" -o cache_dir=/tmp/pytest_cache_m4 -v --tb=short
sha256sum antigravity.yaml
```
