# Survey Report 1 — STT, Audio, VAD, Desktop Live Mode & Benchmarks

Generated: 2026-12-26T07:58:09Z  
Scope: `tchiko/voice_engine.py`, `tchiko/streaming_stt.py`, `tchiko/gemini_speech.py`, `tchiko/silero_vad.py`, `tchiko/model_probe_cache.py`, `tchiko/live_mode.py`, `tchiko/live_config.py`, `tchiko/live_upgrade.py`, `tchiko/early_start.py`, `tchiko/live_action_timer.py`, `tchiko/tts_runtime.py`, `main.py`, `config.py`, `config/settings.json`, `tchiko/config_manager.py`, `benchmarks/`

---

## 1. Feature Inventory (User-Facing Capabilities in Scope)

| Feature / Capability | Primary Entry / Module | Key Behavior |
|---|---|---|
| **Hands-Free Mic Capture & Adaptive VAD** | `tchiko/voice_engine.py`, `tchiko/silero_vad.py` | Continuous 20 ms mono 16 kHz PCM capture via `pw-record` (`--latency 20ms`) or `arecord` (`--buffer-time=40000`). Dual Silero ONNX (`models/silero_vad.onnx`, `CPUExecutionProvider` single-thread non-spinning) + RMS/ZCR voice-band detector, 60 ms onset guard (3 frames), 400 ms pre-speech ring buffer (`pre_buf`), adaptive noise floor, post-speak echo guard (280 ms default). |
| **Barge-In & Self-Echo Suppression** | `tchiko/voice_engine.py`, `tchiko/silero_vad.py` | `BargeInDetector` (3 consecutive frames @ `barge_threshold=0.62`) + energy/playback-RMS threshold aborts active TTS (`stop_speaking()`, `<15 ms`) when user speaks over playback. `_is_self_echo` drops short transcripts within 2.2 s of TTS end matching tail of `_last_spoken_text`. |
| **Streaming & Fallback STT** | `tchiko/streaming_stt.py`, `tchiko/voice_engine.py`, `tchiko/gemini_speech.py` | Tiered STT: optional `gemini_speech` (`POST /v1beta/interactions` `gemini-transcribe-1` when `voice.speech_path == "gemini"` or `TCHIKO_LIVE_GEMINI_SPEECH=1`), local `sherpa_onnx` (`sherpa_model_dir`), `streaming_stt` (`/v1/realtime` WebSocket or `/v1/audio/transcriptions` multipart with `enable_prefix_caching=true`), vLLM multimodal `chat_audio` (`/v1/chat/completions`), and legacy Ollama `lfm3-audio:2b`. |
| **Mid-Utterance Partial STT & Early-Start Speculative Execution** | `tchiko/voice_engine.py`, `tchiko/streaming_stt.py`, `tchiko/live_upgrade.py`, `tchiko/early_start.py` | Probes partial PCM prefixes after `500 ms` speech (`FIRST_PARTIAL_MS`) on first silence frame or every `480 ms` (`PARTIAL_WINDOW_MS`). Fires deterministic reversible actions (`try_instant_desktop_action`, `try_smart_app_or_url_launch`, app open/navigate) after 2 agreeing partials (`_AGREE_NEEDED=2`), skipping destructive/mouse-click partials, with generation/session tracking and cancellation on correction. |
| **Wake-Word & Utterance Turn Coalescing** | `tchiko/voice_engine.py` | Optional `wake_word_only` gate (`_WAKE_WORD_RE` with phonetic variants + 20 s `_awake_until` follow-up window + bare-wake hold). `UtteranceTurnCoalescer` merges paused clauses (`turn_combine_ms=250 ms` complete, `incomplete_wait_ms=850 ms` incomplete), while `is_complete_actionable_live_transcript` immediately flushes complete task commands. |
| **Instant Zero-Latency Voice Controls** | `tchiko/voice_engine.py`, `main.py` | `<1 ms` regex match (`detect_instant_voice_control`): `mute_speech` ("stop talking"), `stop_desktop` ("stop desktop control", "freeze"), `repeat_last` ("repeat that") execute synchronously before classifier/agent. |
| **Live Safety Guardrails & Kill-Switch** | `tchiko/live_guardrails.py`, `tchiko/live_upgrade.py`, `main.py` | Global `<Super>Escape` kill-switch (`KillSwitch`), destructive-intent detection (`is_destructive_intent`), 12 s `VerbalConfirmGate` ("yes"/"no"), `CorrectionWindow` ("no, undo"), `pyautogui.FAILSAFE`, and stale-turn / stale-session locks (`_live_voice_turn`, `_live_session`, `_utterance_gen`). |
| **Unified Live Mode Lifecycle & Pre-Warming** | `tchiko/live_mode.py`, `tchiko/live_config.py`, `main.py` | `LiveModeController` coordinates Voice (`TchikoVoiceEngine`), PipeWire Screen Stream (`DesktopVisionAgent.arm_live_vision`), diff-gated `VisionRing`, `LiveUpgradeRuntime`, `VirtualRedCursor` (`should_use_virtual_red_cursor` forces red cursor + `preserve_system_pointer` whenever Live Mode is active), and Antigravity `warm_antigravity_session` pre-warm on start and speech onset. |
| **Desktop Live Routing, Talk vs. Task & Silent Actions** | `main.py`, `tchiko/live_config.py`, `tchiko/noca_live.py` | Routes transcripts to: (1) instant controls, (2) deterministic desktop match (`matched_live_desktop_command`), (3) optional NOCA (`noca_experiment_enabled()`), (4) `classify_voice_turn` (rules + local LLM), (5) local streaming casual talk (`stream_casual_reply` + `VoiceStreamSession`), or (6) Antigravity execution via `assistant_win.submit_inline_prompt`. `silent_actions` defaults to `True` (silences acks, progress, completions while keeping casual talk audible). |
| **Low-Latency Streaming PCM TTS** | `tchiko/voice_engine.py`, `tchiko/tts_runtime.py`, `tchiko/gemini_speech.py` | Token-to-sentence `VoiceStreamSession` feeding persistent `pw-cat --raw --latency 25ms` (`_PersistentPCMPlayer`, 24 kHz s16le) with playback RMS tracking; backends: Gemini TTS, CosyVoice3/Kokoro (`tts_runtime`), vLLM-Omni (`MiniCPM-o`), vLLM `/v1/audio/speech`, legacy Ollama, `spd-say` fallback. |
| **Benchmarks & CLI Modes** | `benchmarks/`, `main.py` | `benchmarks/bench_voice_latency.py` (Ollama `lfm3-audio:2b` voice turn benchmark), `benchmarks/run_learning_benchmark.py` (4-pillar mock/unit suite). `main.py` CLI flags: `--self-test`, `--smoke-desktop`, `--open-chat`, `--open-settings`, `--open-remote`, `--remote`, `--validate-config`, `--rc-*`. |

---

## 2. Uncommitted Improvements to Preserve (`git status` / `git diff`)

All 12 files inspected in scope have active uncommitted changes that MUST be preserved or superseded only by strictly faster, verified equivalents:

| File | Uncommitted Changes to Preserve |
|---|---|
| `config.py` | `TCHIKO_LIVE_GEMINI_SPEECH` default flipped `"1"` → `"0"` (`config.py:19`); `set_defaults()` sets `OPENBLAS_NUM_THREADS=1` (`config.py:28`) so lazy NumPy import on worker does not spin a full OpenBLAS thread pool and starve GTK. |
| `config/settings.json` | `agent.thinking_level="low"`, `live_thinking_level="low"`, `warm_session=true`, `local_backend="auto"`; `live_mode.silent_actions=true`, `command_path="current"`; `voice.silence_cutoff_ms=350`, `turn_combine_ms=250`, `incomplete_wait_ms=850`, `model="lfm3-audio:2b"`, `wake_word_only=true`; `desktop_control.max_steps=25`. |
| `tchiko/config_manager.py` | `DEFAULT_SETTINGS["agent"]` adds `thinking_level="low"`, `live_thinking_level="low"`, `agy_model=""`, `warm_session=True`; `live_mode` adds `silent_actions=True` (and sets `command_path="noca"` — **note discrepancy with `settings.json` `"current"`**); `voice` disables `speak_acknowledgements`/`speak_progress`/`speak_completions` by default and tightens `silence_cutoff_ms=350`, `turn_combine_ms=250`, `incomplete_wait_ms=850`. |
| `tchiko/live_config.py` | Added `silent_actions_enabled()`, `should_speak_live_action()`, `should_speak_casual_talk()`, `should_use_virtual_red_cursor()` (`live_config.py:22-64`). |
| `tchiko/model_probe_cache.py` | Added negative-probe cooldown backoff (`_failures`, `is_probe_in_backoff()`, `store_probe_failure()`, `clear_probe_failure()`) so offline STT/LLM/vision endpoints fail in `<1 ms` (`model_probe_cache.py:16-85`). |
| `tchiko/silero_vad.py` | Configured `ort.SessionOptions()` with `intra_op_num_threads=1`, `inter_op_num_threads=1`, `session.intra_op.allow_spinning="0"` (`silero_vad.py:93-99`) so ONNX thread pool doesn't spin against GTK. |
| `tchiko/streaming_stt.py` | `probe_models()` honors `is_probe_in_backoff("stt", base_url)` and calls `store_probe_failure` on empty/error (`streaming_stt.py:164-177`); added `has_live_stt_candidate()` (`181-191`); `transcribe_live()` calls `store_probe_failure(..., cooldown_sec=8.0)` on failure (`526`). |
| `tchiko/gemini_speech.py` | Added mtime-cached `_settings_speech_path()` (`58-77`), circuit-breaker backoff (`is_gemini_speech_in_backoff()`, `reset_gemini_speech_backoff()`, 15 s outage / 60 s 401-404 auth cooldown, `80-110, 156-187`), lowered default `transcribe_wav` timeout `30.0` → `10.0` (`251`). |
| `tchiko/voice_engine.py` | Expanded `_CLEAR_TASK_RE` (`264-279`); lowered `_adaptive_silence_chunks` floor `350` → `250 ms` / default `620` → `520 ms` / min chunks `14` → `12` (`1448-1456`); `_schedule_partial_transcript` skips spawning worker thread if `not has_live_stt_candidate(...)` (`1690-1696`); `classify_voice_turn` LLM timeout `2.0` → `0.45 s` (`1962`); `transcribe_wav` caps Gemini timeout at `min(timeout, 8.0)` (`2130`); `_quick_llm_humanize` uses `is_probe_in_backoff("llm", ...)` / `store_probe_failure` (`2698-2767`). |
| `tchiko/live_upgrade.py` | Removed duplicate eager `SileroVAD()` construction in `__init__` (`46-47`); deferred `bind_kill_hotkey` to GTK main thread via `GLib.idle_add` (`104-115`); `warm_speech_onset()` uses `should_use_virtual_red_cursor` (`217-229`). |
| `tchiko/live_mode.py` | Added `on_warm_agent` callback invoked on `_start_locked` (`392`) and `_on_speech_onset` (`511`); `start()` resets `gemini_speech` backoff (`313-317`) and enables `VirtualRedCursor` via `should_use_virtual_red_cursor` (`394`); `stop(background=True)` offloads teardown (`431-497`) while preserving `VirtualRedCursor` if `show_virtual_cursor` is True; cleaned `_startup_interrupted` (`405-429`). |
| `main.py` | Wires `on_warm_agent=self.engine.warm_antigravity_session` (`246`); uses `should_use_virtual_red_cursor` (`275`); non-blocking `remote_service.start(background=True)` (`320`), `live_mode.start(background=True)` (`331, 443, 524, 577`), `live_mode.stop(background=True)` (`522, 579`); enforces `silent_actions` via `should_speak_live_action`/`should_speak_casual_talk`/`silent_actions_enabled` across `_greet_live`, `_on_agent_tool_progress`, `_on_desktop_step_narrate`, `_route_and_execute`, `_maybe_noca_then_route`, `_finish_covered_early_start`, `_run_matched_live_desktop`, `_on_tchiko_response_ready`, `_on_agent_response_done`; eliminates double `classify_voice_turn` call when NOCA preclassifies (`753-757, 841-876`); calls `self.engine.shutdown()` on `quit()` (`1141-1142`). |
| `tests/test_live_mode_enhancements.py` | Added tests for silent context brief, `should_use_virtual_red_cursor`, `VirtualRedCursor` drag instant hop, `_ensure_persistent_controller` flag refresh, and `LiveModeController` red cursor show/hide. |
| `run_tchiko.sh` (adjacent) | Prefers `granite-stt-server` (:8002) and `cosyvoice-server` (:8003), GPU VRAM budget check & staggered vLLM startup, sets `GDK_BACKEND=${GDK_BACKEND:-wayland,x11}`. |

---

## 3. End-to-End Desktop Live Mode Flow

```
pw-record / arecord (20 ms, 640 B @ 16 kHz s16le)
  └─> TchikoVoiceEngine._listen_loop (voice_engine.py:1458)
        ├─ Barge-in if _is_speaking: Silero BargeInDetector (3 frames = 60 ms) or energy/playback_rms (6 frames = 120 ms) -> stop_speaking()
        ├─ Echo guard: 280 ms post-_last_speak_end drop
        ├─ Onset: Silero is_speech OR RMS+ZCR >= 3 frames (60 ms) -> _begin_heard_speech()
        │     ├─ _turn_coalescer.notify_speech_started()
        │     ├─ speech_timer.mark_speech_onset()
        │     ├─ live_upgrade.begin_utterance() -> _active_speech_gen
        │     └─ thread 'tchiko-speech-onset' -> LiveModeController._on_speech_onset() -> on_warm_agent() + warm_speech_onset()
        ├─ Mid-utterance (>=500 ms speech, 1st silence or every 480 ms):
        │     └─ _schedule_partial_transcript -> thread 'tchiko-partial-stt' -> streaming_stt.transcribe_live
        │           └─ live_upgrade.on_partial_transcript -> EarlyStartController.consider (2 agreeing partials)
        └─ End-of-turn (silence_chunks >= _adaptive_silence_chunks OR Silero end_of_turn @ 400 ms):
              └─ if _stt_sem.acquire(False): thread 'tchiko-stt' -> _handle_captured_pcm()
                    ├─ trim_pcm16_silence + pcm16_to_wav_bytes -> transcribe_wav()
                    ├─ wake_word_only gate + bare_wake_phrase hold + normalize_transcript + hallucination + _is_self_echo
                    ├─ live_upgrade.finish_utterance(gen)
                    ├─ detect_instant_voice_control -> flush immediate (0 ms coalescer)
                    └─ _turn_coalescer.add_segment() -> if is_complete_actionable_live_transcript: flush_now() (0 ms)
                          else timer: 250 ms (complete) / 850 ms (incomplete) [or 650/1550 ms fallback]
                                └─> main.py:_on_voice_transcript (acquires _voice_transcript_lock + _live_session_lock)
                                      ├─ 1. Instant voice controls (<1 ms, synchronous): mute_speech / stop_desktop / repeat_last
                                      ├─ 2. Guardrails: observe_correction -> confirm.resolve -> check_guard (verbal confirm) -> flash_reticle
                                      ├─ 3. Deterministic desktop match (matched_live_desktop_command):
                                      │     └─ early.covers -> _settle_covered_early_start | else -> _run_matched_live_desktop (run_goal)
                                      └─ 4. Thread 'tchiko-voice-router' (_maybe_noca_then_route):
                                            ├─ if noca_experiment_enabled(): classify_voice_turn -> try_noca_live_command
                                            └─ _route_and_execute():
                                                  ├─ classify_voice_turn() [RULES + up to 450 ms LLM!]
                                                  ├─ if "talk": stream_casual_reply + VoiceStreamSession TTS
                                                  └─ if "task":
                                                        ├─ if early.covers: settle early start
                                                        └─ GLib.idle_add(assistant_win.submit_inline_prompt, transcript, True)
                                                              └─ GTK main thread -> _dispatch_prompt -> engine.process_prompt_async()
                                                                    └─ Antigravity / agent -> callbacks (_on_agent_response_token/_done)
```

---

## 4. Latency Bottlenecks (Ranked, with `file:line` Evidence & Estimates)

### A. Transcript-to-Agent Dispatch & Desktop Live Routing (`main.py`, `tchiko/voice_engine.py`, `tchiko/config_manager.py`)

1. **Unconditional `classify_voice_turn()` LLM Call on Unmatched Tasks — `0 ms` (regex hit) to `450 ms–4,450 ms` (LLM / probe miss)**
   - **Evidence**: `main.py:753-757` unconditionally calls `self.voice_engine.classify_voice_turn(transcript, history=history)` inside `_route_and_execute` for every command that didn't match `matched_live_desktop_command`. Inside `classify_voice_turn` (`tchiko/voice_engine.py:1926-1972`), any natural phrasing not matching `_CLEAR_TASK_RE` / `_CLEAR_TALK_RE` (e.g., *"why did my build fail"*, *"summarize the errors in syslog"*, *"deploy the staging container"*) invokes `self._quick_llm_humanize(..., timeout=0.45)` (`voice_engine.py:1959-1965`).
   - **Hidden Cold-Start Multiplier**: `_quick_llm_humanize` calls `_pick_vllm_chat_target()` → `_find_vllm_models()` (`voice_engine.py:1168-1189`), which does **not** use `model_probe_cache` / `is_probe_in_backoff`! When vLLM URLs (`:8099`, `:8001`, `:8000` + configured URL) are unreachable, `_find_vllm_models()` blocks up to `1.0 s × 3–4 URLs = 3,000–4,000 ms` sequentially on the first turn (and re-probes every `15.0 s`), then Ollama fallback (`voice_engine.py:2738-2767`) blocks up to `450 ms` before entering 10 s backoff. Even when vLLM is healthy, HTTP round-trip + generation adds ~`35–450 ms` before Antigravity is called.
   - **Target violation vs R3**: Requirement R3 mandates bypassing the LLM talk/task classifier and dispatching directly to Antigravity (`<5 ms` dispatch target).

2. **Antigravity Dispatch Hop Through GTK Main Loop (`GLib.idle_add`) — `5–100+ ms` (queue + widget build)**
   - **Evidence**: `main.py:825` dispatches the actionable task via `self.GLib.idle_add(self.assistant_win.submit_inline_prompt, transcript, True)`. On the GTK main thread, `_dispatch_prompt` (`tchiko/assistant_window.py:1276-1310`) creates and lays out GTK user-bubble widgets (`_append_user_bubble`, `_create_reply_task`, `_scroll_feed_to_bottom`, `_refresh_multi_status`) synchronously *before* calling `self.engine.process_prompt_async(...)` (`assistant_window.py:1299`).
   - **Impact**: Any GTK main-loop work (ghost SVG animation frames, bubble updates, `GLib.idle_add` bursts from `_on_voice_state_update` / `_on_agent_response_token` / `VirtualRedCursor`) sits ahead of `engine.process_prompt_async()`. Starting `engine.process_prompt_async()` directly from the router thread and posting UI bubble creation asynchronously via `GLib.idle_add` removes GTK from the critical dispatch path.

3. **Unintended NOCA Default Divergence in `config_manager.py` — `0 ms` (with `settings.json`) / `150–1,500+ ms` (on fresh config)**
   - **Evidence**: `tchiko/config_manager.py:252` sets `DEFAULT_SETTINGS["live_mode"]["command_path"] = "noca"`, whereas `config/settings.json:74` has `"command_path": "current"`. `tchiko/noca_live.py:72-97` reads `CONFIG_PATH` directly. If `CONFIG_PATH` is absent or a user resets config, `noca_experiment_enabled()` returns `True`, causing `main.py:845-873` to run `classify_voice_turn` + `try_noca_live_command` subprocess probes (`noca version`, `noca gateway status`, `noca sandbox list`) before falling back to `_route_and_execute`.

4. **Sequential `GLib` / Thread Hops & Ack Wait When `silent_actions=False` — `180 ms + sync WAV playback`**
   - **Evidence**: `main.py:833` waits `ack_cancel.wait(timeout=0.18)` (up to `180 ms`) when `speak_ack` is enabled. Worse, `voice_engine.speak_ack()` (`voice_engine.py:2825`) calls `self.play_wav_bytes(wav)` synchronously if clone TTS returns WAV, blocking the thread until the ack audio finishes playing (though `submit_inline_prompt` already fired at line `825`).
   - **Evidence**: `main.py:878` spawns a fresh `tchiko-voice-router` `threading.Thread` even after `_on_voice_transcript` already ran synchronously on the STT thread (~0.2–1 ms thread spawn overhead).

---

### B. Audio Capture, VAD, Coalescing & STT Pipeline (`tchiko/voice_engine.py`, `tchiko/streaming_stt.py`, `tchiko/silero_vad.py`, `tchiko/gemini_speech.py`)

5. **Trailing Silence Cutoff Wait (`_adaptive_silence_chunks` & `SileroVAD.end_of_turn`) — `240–520+ ms` mandatory wait**
   - **Evidence**: `tchiko/voice_engine.py:1446-1456` computes `max_sil = max(12, int(target_ms / 20))` where `target_ms = min(base_ms, 520)` for `<1.6 s` speech (`340 ms` at `config/settings.json:99` `silence_cutoff_ms=350`, or `520 ms` default, or up to `1800 ms` for long speech).
   - **Interaction bug/ceiling**: `SileroVAD` in `voice_engine.py:1298` is instantiated with default `min_silence_ms=400` (`silero_vad.py:60`), and `voice_engine.py:1621` forces `silence_chunks = max(silence_chunks, self._adaptive_silence_chunks(speech_chunks))` once `sil_ms >= 400`. So any utterance `>= 220 ms` cuts off at `min(adaptive_ms, 400 ms)` (340 ms with `settings.json`, 400 ms with default `520 ms` — ignoring the `1.35x` long-utterance allowance!). Furthermore, `voice_engine.py:1599` requires BOTH `(not still_speech)` AND `rms < threshold * 0.70` to count a silence frame, meaning low-level ambient hum or mic hiss can reset `silence_chunks = 0` repeatedly even after Silero detects silence.

6. **UtteranceTurnCoalescer Hold on Unmatched Commands & Casual Talk — `250–1,550 ms`**
   - **Evidence**: `tchiko/voice_engine.py:1908-1913`: every finalized transcript first enters `_turn_coalescer.add_segment()`, which spawns a `threading.Timer` (`250 ms` from `config/settings.json:100`, or `650 ms` default at `voice_engine.py:1093`; `850 ms` / `1550 ms` if `is_utterance_incomplete` matches `_INCOMPLETE_TAIL_RE`). It only calls `flush_now()` immediately if `is_complete_actionable_live_transcript(pending)` is True (`voice_engine.py:314-328`).
   - **Impact**: Any valid task not covered by `_CLEAR_TASK_RE` / `matched_live_desktop_command` / `detect_execution_mode` (e.g., *"tell me why the server is slow"*, *"summarize the last commit"*, *"deploy to staging"*) AND all casual talk (`_CLEAR_TALK_RE`) pay a `250–850 ms` (or `650–1,550 ms`) artificial timer wait! Also note `_INCOMPLETE_TAIL_RE` (`voice_engine.py:248-254`) matches trailing nouns/verbs like `check`, `open`, `run`, `fix`, `on`, `in`, `at` — wait: if a command ends with *"what port is nginx running on"* or *"turn dark mode on"*, `is_utterance_incomplete` returns `True` (`on` at end!), blocking `is_complete_actionable_live_transcript` AND delaying dispatch by `850 ms` (`incomplete_wait_ms`)!

7. **Zero HTTP Keep-Alive / WebSocket Connection Reuse on STT & Partial Probes — `5–80 ms` local / `150–400 ms` TLS per call**
   - **Evidence**:
     - `tchiko/streaming_stt.py:288` (`transcribe_wav_vllm`) uses `urllib.request.urlopen(req)` which forces `Connection: close` / opens a brand new TCP socket on every final STT and every `480 ms` partial STT probe.
     - `tchiko/streaming_stt.py:435-485` (`transcribe_realtime`) instantiates `_MiniWebSocket(ws_url)` (`socket.create_connection` + HTTP `101` upgrade + `session.update` + base64 WAV + `commit` + `ws.close()`) **from scratch for every single partial and final transcription**, instead of keeping a persistent streaming WebSocket across frames of an utterance/session!
     - `tchiko/gemini_speech.py:174` uses `urllib.request.urlopen(req)` (fresh TLS handshake on every Gemini STT/TTS call).
     - `tchiko/voice_engine.py:2003, 2050, 2721, 2759` all use `urllib.request.urlopen` with no connection pooling.

8. **`transcribe_realtime` Timeout Stall on Unrecognized Final Event Type — up to `4,000 ms` (partial) / `12,000 ms` (final)**
   - **Evidence**: `tchiko/streaming_stt.py:456-481`: `transcribe_realtime` loops `deadline_slices = max(4, int(timeout / 0.4))` calling `ws.recv_json(timeout=0.4)`. It only `break`s early if `kind` is literally `"conversation.item.input_audio_transcription.completed"`, `"transcript.final"`, or `"response.audio_transcript.done"`. If the server sends any other completion event (or closes/stops sending after returning `text`), `ws.recv_json(timeout=0.4)` returns `None` (`continue`) and burns the **entire** `timeout` (`4.0 s` on partials at `voice_engine.py:1712`, `12.0 s` default / `30.0 s` from `transcribe_live`) before returning `final`! Also, `for _ in range(deadline_slices)` does not distinguish socket timeout from clean EOF (`recv_json` returns `None` on `0x8` close frame at line `350`, so it keeps looping `0.4 s` slices or spinning immediately after server close!). Wait — actually on closed socket `_recv_exact` raises `ConnectionError`, caught at `482`, returning `None` and **discarding `final`**! That's a severe latency + reliability bug.

9. **Duplicate / Uncached `/v1/models` Probes on STT Fallback & LLM Path — `1,000–4,000 ms` when servers are down**
   - **Evidence**:
     - `tchiko/streaming_stt.py:53-98, 235-248`: `stt_base_urls()` appends `vllm_base_urls()` (`:8099`, `:8001`, `:8000`) after `stt_base_url` (`:8002`). On the first cold turn when `:8002` is down (or returns empty), `pick_stt_target` probes every URL in `stt_base_urls` sequentially (`timeout=1.0` each; localhost `ECONNREFUSED` is `<1 ms`, but a firewalled/remote/slow host burns `1.0 s` per URL). Subsequent turns hit the `10 s` `is_probe_in_backoff` cache (`streaming_stt.py:164`), **except** `transcribe_live` (`525`) calls `invalidate_model_probe_cache("stt")` on *any* transcription failure (even an empty audio clip / transient 500!), wiping cached healthy models AND wiping failure backoffs for *all* STT endpoints (`model_probe_cache.py:73-84`)!
     - `tchiko/voice_engine.py:1168-1189` (`_find_vllm_models()`): **completely bypasses `model_probe_cache`**, probing `vllm_base_urls` sequentially with `1.0 s` timeout every `15 s` (`_vllm_probe_cache`), and is called on STT fallback (`2149`), casual chat (`2607`), `_quick_llm_humanize` (`2695`), and Omni TTS (`2199`).
     - `tchiko/tts_runtime.py:109-154` (`probe_tts_models` / `pick_tts_target`): **no caching and no backoff at all**! Probes `/v1/models` (`0.8 s`) + `/health` (`0.4 s`) across all `tts_base_urls` on *every* TTS synthesis call (`synthesize_clone_wav` / `speak_ack`), plus tries 3 POST paths (`/v1/audio/speech`, `/tts`, `/api/tts`).

10. **Sherpa-ONNX Recognizer Reloaded Per Call — `200–2,000+ ms` if enabled**
    - **Evidence**: `tchiko/streaming_stt.py:130-139` calls `sherpa_onnx.OfflineRecognizer.from_transducer(model_dir)` on every `transcribe_sherpa_onnx()` invocation with zero instance caching. Because `transcribe_live()` calls `transcribe_sherpa_onnx()` first (`496`), enabling `sherpa_model_dir` would reload the transducer model on every partial (`480 ms`) and final utterance!

11. **Silero VAD Per-Frame Pad & Copy Overhead + Single-Item `_stt_sem` Drop Risk**
    - **Evidence**: `tchiko/silero_vad.py:31-36, 116-147`: every 20 ms frame (320 samples) is unpacked via `struct.unpack`, converted to Python list `[s / 32768.0 for s in samples]`, converted to `np.array`, zero-padded to 512 samples (`SILERO_WINDOW`, injecting 12 ms of trailing zero discontinuity on every 20 ms chunk!), and runs `session.run` (~0.3–1.5 ms CPU per 20 ms chunk).
    - **Evidence**: `tchiko/voice_engine.py:1078, 1645`: `_stt_sem = threading.Semaphore(1)` uses `acquire(blocking=False)`. If the user speaks a quick follow-up command while the previous `tchiko-stt` worker is still waiting on HTTP/STT (`e.g. >300 ms`), the new utterance is **silently dropped** rather than queued!
    - **Evidence**: `tchiko/voice_engine.py:1688, 1704`: partial STT sends `b"".join(speech_frames)` (untrimmed, growing full audio prefix) every 480 ms; `_partial_stt_lock` (`acquire(blocking=False)`) drops partials if previous partial HTTP request exceeds 480 ms, which is fine, though `b"".join(speech_frames)` allocates O(N) copies on the mic capture thread (`1612`).

12. **Mic Read & Post-Speak Echo Guard Delays — `20 ms` frame + `280 ms` echo guard**
    - **Evidence**: `voice_engine.py:1489` blocks in 20 ms increments (`CHUNK_BYTES=640`). `voice_engine.py:1555-1562` discards all mic audio for `echo_guard_ms=280 ms` after TTS finishes (only affects immediate post-TTS speech, not silent mode). `voice_engine.py:1476-1580` requires `3` onset frames (`60 ms` — part of `speech_to_action_ms`, though `pre_buf` preserves audio so STT still hears onset).
    - **Evidence**: `voice_engine.py:1840` `trim_pcm16_silence` scans all 20 ms frames in Python `struct.unpack` (~1–5 ms for 2–5 s audio, small, could use `audioop`/NumPy if needed).

13. **Session Lock Contention Between Transcript Routing & `stop_live()`**
    - **Evidence**: `main.py:629-639` holds `self._voice_transcript_guard()` AND `voice_engine._live_session_lock` across `_route_voice_transcript` (including synchronous instant voice controls, `speak(...)` thread launch, `observe_correction`, `check_guard`, `matched_live_desktop_command` check, and spawning `tchiko-voice-router`). Since `matched_live_desktop_command` imports `desktop_agent` and runs regexes + `shutil.which` (`try_smart_app_or_url_launch` calls `shutil.which`), and `stop_live()` / `invalidate_live_session()` (`voice_engine.py:1335, 1342`) acquire `_live_session_lock`, a slow `shutil.which` or callback inside `_route_voice_transcript` briefly blocks `stop_live()` and any back-to-back transcript callback.

14. **`LiveModeController.start()` Serializes `start_live()` Before Pre-Warming Agent**
    - **Evidence**: `tchiko/live_mode.py:337, 391-392`: `_start_locked` runs `self.voice_engine.start_live()` (spawns `pw-record` + warmup thread, fast ~10–30 ms) *before* spawning `_arm_vision` (`391`) and calling `_trigger_warm_agent()` (`392`). Moving `_trigger_warm_agent()` earlier (before `start_live()`) overlaps Antigravity CLI spawn with mic/upgrade init.

---

## 5. Existing `benchmarks/` Scripts

| Script | What It Measures | Dependencies / Limitations |
|---|---|---|
| `benchmarks/bench_voice_latency.py` (108 lines) | 6 metrics against live `TchikoVoiceEngine`: (1) Legacy buffered `synthesize_wav` total ms, (2) `stream_pcm_chunks` TTFA & total ms, (3) `transcribe_wav` STT latency (with silence trimming), (4) `stream_casual_reply` TTFT & total ms, (5) Full E2E (`STT -> stream_casual_reply -> 1st PCM chunk`), (6) `stop_speaking()` abort latency. | **Requires live Ollama `lfm3-audio:2b`** (`exit 1` if unreachable at lines 43–45). Does **not** measure `streaming_stt` HTTP/WS overhead, `/v1/models` probe/backoff overhead, `UtteranceTurnCoalescer` / VAD cutoff delays, `main.py` transcript-to-Antigravity dispatch latency, or `agy` warm/cold execution. |
| `benchmarks/run_learning_benchmark.py` (643 lines) | Offline 4-pillar suite producing composite 0–100 score + JSON: (A) `ConversationAnalyzer` precision/recall/F1/FPR, (B) `ResilientAgentLoop` tag repair & failure classification, (C) `ExperienceRegistry` distillation, Hit@1/Hit@3, cold→warm step/latency reduction, (D) `ExperienceValidator` AST security score. | Fully offline, deterministic; does **not** benchmark Live Mode, STT, VAD, or Antigravity dispatch. |

---

## 6. Interface Contracts Across Scoped Modules

### 6.1 `streaming_stt.py` / `gemini_speech.py` ↔ `voice_engine.py`
- **STT Entry (`streaming_stt.py`)**:
  - `has_live_stt_candidate(config_data: Optional[Dict[str, Any]] = None) -> bool`: checked by `TchikoVoiceEngine._schedule_partial_transcript` (`voice_engine.py:1693`) before spawning `tchiko-partial-stt`.
  - `should_probe_partial(speech_ms: int, silence_chunks: int, ms_since_partial: int, *, window_ms: int = 480) -> bool`: polled every 20 ms frame in `_listen_loop` (`voice_engine.py:1609`).
  - `transcribe_live(wav_bytes: bytes, config_data: Optional[Dict[str, Any]] = None, *, timeout: int = 30, on_partial: Optional[Callable[[str], None]] = None) -> Optional[str]`: called by `TchikoVoiceEngine.transcribe_wav` (`2139`) and `_schedule_partial_transcript` (`1709`, with `timeout=4`).
  - `pick_stt_target(config_data) -> Optional[Tuple[base_url, model_id, mode]]` (`mode` in `{"transcriptions", "realtime"}`): called by `TchikoVoiceEngine._warm_up_model` (`1309`) and `transcribe_live` (`499`).
- **Gemini Speech (`gemini_speech.py`)**:
  - `gemini_speech_enabled() -> bool`: reads `TCHIKO_LIVE_GEMINI_SPEECH` or mtime-cached `config/settings.json` `voice.speech_path == "gemini"`.
  - `transcribe_wav(wav_bytes: bytes, timeout: float = 10.0) -> Optional[str]`: called by `TchikoVoiceEngine.transcribe_wav` (`2130`, capped at `min(timeout, 8.0)`).
  - `synthesize_wav(text: str, timeout: float = 30.0) -> Optional[bytes]`: called by `TchikoVoiceEngine.stream_pcm_chunks` (`2172`) and `synthesize_wav` (`2274`).
  - `reset_gemini_speech_backoff() -> None`: called by `LiveModeController._start_locked` (`live_mode.py:317`).
- **Probe Cache (`model_probe_cache.py`)**:
  - `get_cached_models(kind, base_url)`, `store_cached_models(kind, base_url, ids)`, `is_probe_in_backoff(kind, base_url)`, `store_probe_failure(kind, base_url, cooldown_sec=10.0)`, `clear_probe_failure(kind, base_url)`, `invalidate_model_probe_cache(kind=None)`.
  - `kind` values used: `"stt"` (`streaming_stt.py`), `"llm"` (`voice_engine.py`), `"vision"` (`vlm_runtime.py`).

### 6.2 `voice_engine.py` ↔ `live_mode.py`
- **Callbacks set by `LiveModeController.__init__` (`live_mode.py:128-131`)**:
  - `voice_engine.on_partial_transcript = self._on_partial_transcript` — signature `(text: str, generation: Optional[int] = None)`. Note `voice_engine._deliver_partial` uses `_invoke_transcript_callback` (`voice_engine.py:59-116`) which inspects parameter names (`text`, `generation`, optional `session`)! Because `_on_partial_transcript` has `(self, text, generation=None)` without `session`, `session` is omitted cleanly.
  - `voice_engine.on_speech_onset = self._on_speech_onset` — zero-arg callable invoked off-thread (`tchiko-speech-onset`) on speech onset; triggers `self._trigger_warm_agent()` + `self.upgrade.warm_speech_onset()`.
  - `voice_engine.live_upgrade = self.upgrade` — used by `voice_engine._begin_heard_speech()` to call `upgrade.begin_utterance() -> int` (`voice_engine.py:1783`) and `_finish_utterance(gen)` (`1765`).
  - `voice_engine.speech_timer = self.upgrade.speech_timer` — `SpeechToActionTimer` stamped at `mark_speech_onset`, `mark_end_of_speech`, `mark_final_stt`, `mark_coalescer`.
- **Callback wired in `main.py:248`**:
  - `voice_engine.on_voice_state = self.live_mode.on_voice_state_update` — `(state: str, detail: str)` where `state` in `{'off', 'listening', 'hearing', 'transcribing', 'speaking', 'error'}`.
- **Lifecycle calls from `LiveModeController` → `TchikoVoiceEngine`**:
  - `voice_engine.start_live() -> bool` (`live_mode.py:337`)
  - `voice_engine.invalidate_live_session()` (`live_mode.py:455`) — called before `stop_live()` so in-flight callbacks drop without blocking `stop()`.
  - `voice_engine.stop_live()` (`live_mode.py:416, 496`)
  - `voice_engine.is_active` (`live_mode.py:172`)

### 6.3 `voice_engine.py` / `live_mode.py` ↔ `main.py`
- **Final Transcript Contract (`main.py:239, 622-627`)**:
  - `TchikoVoiceEngine(..., on_transcript=self._on_voice_transcript)`: invoked via `UtteranceTurnCoalescer._emit_flush` → `_invoke_transcript_callback(callback, combined, generation, session)`.
  - `_on_voice_transcript(self, transcript: str, utterance_gen: Optional[int] = None, session: Optional[int] = None)` validates `_voice_session_is_current(session)` under `_voice_transcript_guard()` and `voice_engine._live_session_lock`, then validates `_voice_transcript_is_stale(utterance_gen)`.
- **Helpers imported from `voice_engine.py` by `main.py`**:
  - `detect_instant_voice_control(transcript) -> Optional[str]` (`"mute_speech" | "stop_desktop" | "repeat_last"`)
  - `matched_live_desktop_command(transcript) -> bool`
  - `TchikoVoiceEngine` methods used by `main.py`: `speak()`, `speak_ack()`, `stop_speaking()`, `start_stream_session()`, `stream_casual_reply()`, `classify_voice_turn()`, `should_speak_ack()`, `generate_start_ack()`, `narrate_action()`, `generate_done_summary()`, `set_agent_busy()`, `is_active`, `is_speaking`, `last_spoken_text`.
- **LiveModeController ↔ `main.py`**:
  - `LiveModeController(..., on_state_change=self._on_live_mode_state, on_warm_agent=self.engine.warm_antigravity_session)` (`main.py:241-247`)
  - `live_mode.start(background=True, on_started=...)`, `live_mode.stop(background=True)` / `stop()` on `quit()`
  - `live_mode.on_vision_state_update(active, detail)`, `live_mode.on_desktop_control_update(active, detail)`
- **`main.py` → `TchikoAssistantWindow` / `FloatingGhostWidget` / `TchikoAgentEngine`**:
  - `assistant_win.submit_inline_prompt(transcript, True)` via `GLib.idle_add` (`main.py:825`) → `engine.process_prompt_async(...)` (`assistant_window.py:1299`).
  - `assistant_win.record_live_log(kind, text)` (`LIVE_LOG.append`, thread-safe).
  - `ghost_win.show_speech_bubble(...)` & `ghost_win.set_voice_state(...)` (both wrap `GLib.idle_add` internally).
  - `engine.desktop_agent.run_goal(...)` & `engine.stop_desktop_control()`.
  - `on_response_token` / `on_response_done` / `on_tool_progress` / `set_tchiko_response_callback` for optional TTS streaming & summaries when `silent_actions` is False.
