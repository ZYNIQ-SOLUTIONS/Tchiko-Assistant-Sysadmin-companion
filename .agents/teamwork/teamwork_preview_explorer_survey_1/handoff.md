# Handoff Report — Survey Explorer 1 (Hard Handoff)

**Scope**: STT, Audio Capture, VAD, Desktop Live Mode (`tchiko/voice_engine.py`, `tchiko/streaming_stt.py`, `tchiko/gemini_speech.py`, `tchiko/silero_vad.py`, `tchiko/model_probe_cache.py`, `tchiko/live_mode.py`, `tchiko/live_config.py`, `tchiko/live_upgrade.py`, `main.py`, `config.py`, `config/settings.json`, `tchiko/config_manager.py`, `benchmarks/`).  
**Primary Report**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_explorer_survey_1/survey_report.md`

---

## 1. Observation

Direct inspection of `git status`, `git diff`, and the scoped source files revealed:

1. **Active Uncommitted Work (`git status --short`)**:
   - 26 modified tracked files + 4 untracked test/runtime files (`tchiko/antigravity_runtime.py`, `tests/test_antigravity_fast_execution.py`, `tests/test_gtk_responsiveness.py`, `tests/test_live_direct_action.py`).
   - Within scope, uncommitted improvements exist across `config.py` (`OPENBLAS_NUM_THREADS=1`, `TCHIKO_LIVE_GEMINI_SPEECH="0"`), `config/settings.json` (`silent_actions=true`, `silence_cutoff_ms=350`, `turn_combine_ms=250`, `incomplete_wait_ms=850`), `tchiko/config_manager.py`, `tchiko/live_config.py` (`silent_actions_enabled`, `should_speak_live_action`, `should_speak_casual_talk`, `should_use_virtual_red_cursor`), `tchiko/model_probe_cache.py` (negative failure backoff), `tchiko/silero_vad.py` (1-thread non-spinning ONNX options), `tchiko/streaming_stt.py` (`has_live_stt_candidate`, backoff in `probe_models`/`transcribe_live`), `tchiko/gemini_speech.py` (mtime-cached settings + circuit breaker), `tchiko/voice_engine.py` (`_adaptive_silence_chunks` floor 250 ms, `classify_voice_turn` timeout 0.45 s, `_quick_llm_humanize` backoff, `_schedule_partial_transcript` candidate pre-check), `tchiko/live_upgrade.py` (removed duplicate `SileroVAD()`, `GLib.idle_add` hotkey bind), `tchiko/live_mode.py` (`on_warm_agent`, background `stop()`, `VirtualRedCursor` enforcement), `main.py` (background start/stop, silent_actions gating, single `classify_voice_turn` reuse, `engine.shutdown()`), and `tests/test_live_mode_enhancements.py`.
   - **Config discrepancy observed**: `tchiko/config_manager.py:252` sets `DEFAULT_SETTINGS["live_mode"]["command_path"] = "noca"`, whereas `config/settings.json:74` has `"command_path": "current"`.

2. **Desktop Live Mode Dispatch Path (`main.py:622-879`, `tchiko/assistant_window.py:1227-1310`)**:
   - `_on_voice_transcript` acquires `_voice_transcript_lock` + `voice_engine._live_session_lock`, checks instant controls (`mute_speech`, `stop_desktop`, `repeat_last`), runs `LiveUpgradeRuntime` guardrails (`observe_correction`, `confirm.resolve`, `check_guard`, `flash_reticle`), then checks `matched_live_desktop_command(transcript)`.
   - All remaining transcripts spawn thread `tchiko-voice-router` → `_maybe_noca_then_route` → `_route_and_execute` (`main.py:743-878`).
   - `_route_and_execute` unconditionally calls `self.voice_engine.classify_voice_turn(transcript, history=history)` (`main.py:756`).
   - For `"task"` verdicts not covered by early-start, `main.py:825` dispatches via `self.GLib.idle_add(self.assistant_win.submit_inline_prompt, transcript, True)`, which runs GTK bubble/widget creation on the main thread before calling `self.engine.process_prompt_async(...)` (`tchiko/assistant_window.py:1299`).

3. **STT / VAD / Coalescing (`tchiko/voice_engine.py`, `tchiko/streaming_stt.py`, `tchiko/silero_vad.py`, `tchiko/tts_runtime.py`)**:
   - `models/silero_vad.onnx` (2,204,103 bytes) exists on disk. `_listen_loop` (`voice_engine.py:1458`) reads 20 ms / 640 B PCM frames from `pw-record` / `arecord`.
   - `_adaptive_silence_chunks` (`voice_engine.py:1448-1456`) + `SileroVAD(min_silence_ms=400)` (`voice_engine.py:1298, 1621`) impose 240–400 ms trailing silence wait (340 ms at `settings.json` `silence_cutoff_ms=350`).
   - `_turn_coalescer.add_segment()` (`voice_engine.py:1908-1913`) only calls `flush_now()` if `is_complete_actionable_live_transcript(pending)` is True; unmatched tasks and casual talk wait `250 ms` (`turn_combine_ms`) or `850 ms` (`incomplete_wait_ms`, including any sentence ending in `_INCOMPLETE_TAIL_RE` words like `on`, `in`, `at`, `check`, `run`).
   - `transcribe_wav_vllm` (`streaming_stt.py:288`) and `gemini_speech._post_json` (`gemini_speech.py:174`) open fresh TCP/TLS connections via `urllib.request.urlopen`. `transcribe_realtime` (`streaming_stt.py:435-485`) opens and closes a new `_MiniWebSocket` per call and loops up to `timeout` (4 s partial / 12–30 s final) if the final WS message type differs from 3 hardcoded strings.
   - `transcribe_live` (`streaming_stt.py:525`) calls `invalidate_model_probe_cache("stt")` on failure, clearing *all* STT cached models and backoffs.
   - `TchikoVoiceEngine._find_vllm_models` (`voice_engine.py:1168-1189`) and `tts_runtime.probe_tts_models` (`tts_runtime.py:109-154`) do not use `model_probe_cache` / `is_probe_in_backoff`.
   - `transcribe_sherpa_onnx` (`streaming_stt.py:134`) constructs `OfflineRecognizer.from_transducer(model_dir)` on every call without caching.
   - `_stt_sem = threading.Semaphore(1)` (`voice_engine.py:1078, 1645`) uses non-blocking `acquire(blocking=False)`, dropping concurrent utterances if a previous STT request is in flight.

4. **Benchmarks (`benchmarks/`)**:
   - `benchmarks/bench_voice_latency.py` measures Ollama `lfm3-audio:2b` TTS TTFA vs WAV, STT, casual chat TTFT, E2E turn, and `stop_speaking()` abort; exits `1` if Ollama is unreachable.
   - `benchmarks/run_learning_benchmark.py` is an offline 4-pillar benchmark for conversation intelligence, agent loop tag repair/classification, experience learning curve, and AST security; it does not cover Live Mode or STT.

---

## 2. Logic Chain

1. **Why transcript-to-Antigravity dispatch fails the `<5 ms` / zero-classifier target (R3)**:
   - Observation 2 shows `main.py:756` unconditionally invokes `classify_voice_turn` (up to `450 ms` LLM + `3–4 s` uncached `_find_vllm_models` cold probe per Observation 3) before Antigravity dispatch, and `main.py:825` routes through `GLib.idle_add` + GTK widget construction (`5–100+ ms`) before `engine.process_prompt_async()`.
   - Therefore, removing `classify_voice_turn` from the default Live Mode path (keeping instant controls, deterministic desktop matches, guardrails, and explicit-talk/NOCA/brief opt-ins) and invoking `engine.process_prompt_async` directly off the GTK main loop (posting UI bubble creation via `GLib.idle_add`) is required to meet `<5 ms` dispatch.
2. **Why STT-to-transcript latency has multiple avoidable stalls (R2)**:
   - Observation 3 shows 240–400 ms VAD silence wait + 250–850 ms coalescer wait for unmatched phrasings + per-request TCP/WS setup (`transcribe_wav_vllm` / `_MiniWebSocket`) + potential 4–30 s `transcribe_realtime` hang on unrecognized event kinds + `invalidate_model_probe_cache("stt")` wiping negative backoffs on failure + uncached `_find_vllm_models` / `probe_tts_models`.
   - Therefore, tightening coalescer bypass for direct-execute mode, adding persistent HTTP (`http.client` keep-alive) & persistent WS session reuse, fixing `transcribe_realtime` EOF/final-frame exit, preserving healthy/backed-off entries instead of blanket-invalidating `"stt"`, and wiring `_find_vllm_models` / `tts_runtime` into `model_probe_cache` will eliminate multi-second stalls and warm-session probe overhead.
3. **Why uncommitted changes must be explicitly tracked**:
   - Observation 1 documents 12+ scoped files with active speed/safety improvements (`silent_actions`, `VirtualRedCursor` in Live Mode, `model_probe_cache` backoff, `gemini_speech` circuit breaker, `silero_vad` single-thread non-spinning, `OPENBLAS_NUM_THREADS=1`). Any downstream edits must preserve these contracts and reconcile `config_manager.py:252` (`command_path: "noca"`) vs `settings.json:74` (`"current"`).

---

## 3. Caveats

- All latency estimates in `survey_report.md` are **code-backed bounds** derived from exact timeouts, chunk sizes (`20 ms`), frame counts, and timer constants in the codebase; no live GPU/audio servers or `benchmarks/bench_voice_latency.py` were executed during this read-only survey.
- `tchiko/remote/service.py`, `tchiko/agent_engine.py` (beyond `warm_antigravity_session`), `tchiko/antigravity_runtime.py`, and `tchiko/desktop_agent.py` (beyond `_emit_cursor` grep) are covered by peer explorers and were not fully audited here.

---

## 4. Conclusion

1. **Ready for Planning & Implementation**: All user-facing features, interface contracts, uncommitted changes to preserve, benchmark coverage gaps, and 14 ranked bottlenecks across audio/VAD/STT and Desktop Live Mode are documented in `survey_report.md`.
2. **Highest-leverage R2/R3 targets in this scope**:
   - Bypass `classify_voice_turn` and `UtteranceTurnCoalescer` hold on default direct-execute Live Mode (while honoring explicit talk/brief/follow-up/NOCA requests and preserving guardrails & `VirtualRedCursor`).
   - Dispatch `engine.process_prompt_async()` directly without waiting for GTK `GLib.idle_add` widget creation.
   - Reconcile `tchiko/config_manager.py:252` default `command_path` (`"noca"` -> `"current"`).
   - Fix `transcribe_realtime` stall/EOF handling, stop `transcribe_live` from wiping all `"stt"` cache/backoff on error, wire `_find_vllm_models` and `tts_runtime` into `model_probe_cache`, add HTTP keep-alive / WS reuse on STT, and cache `sherpa_onnx` recognizer instance.
   - Add a mocked/local reproducible benchmark script covering STT probe/dispatch overhead and `<5 ms` transcript-to-Antigravity routing without requiring Ollama.

---

## 5. Verification Method

1. **Inspect deliverables**:
   - `survey_report.md`: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_explorer_survey_1/survey_report.md`
   - `handoff.md`: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_explorer_survey_1/handoff.md`
2. **Verify no repo files were modified by this explorer**:
   - `git diff --stat` remains unchanged (12 scoped files + existing workspace state).
3. **Cross-check key file:line citations** via `view_file` / `grep_search`:
   - `main.py:743-879` (`_route_and_execute`, `classify_voice_turn`, `GLib.idle_add(submit_inline_prompt)`)
   - `tchiko/voice_engine.py:1078, 1168-1189, 1446-1456, 1621, 1645, 1908-1913, 1959-1965`
   - `tchiko/streaming_stt.py:130-139, 160-178, 288, 435-485, 525-526`
   - `tchiko/config_manager.py:252` vs `config/settings.json:74`
4. **Baseline test commands (for downstream verification)**:
   - `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_live_mode_speed.py tests/test_live_mode.py tests/test_live_mode_enhancements.py tests/test_voice_engine.py tests/test_live_config.py`
