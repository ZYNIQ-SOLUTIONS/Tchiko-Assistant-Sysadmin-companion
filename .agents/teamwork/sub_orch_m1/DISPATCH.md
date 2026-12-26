# Dispatch — Sub-Orchestrator M1 (STT, VAD, Coalescing & Probe Cache)

- **Parent Orchestrator ID**: `410c015f-dcd1-43eb-9955-8a0c566e047b`
- **Your Working Directory**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/sub_orch_m1`
- **Project Root**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`
- **Mandatory Reading**:
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md`
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/PROJECT.md`
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_explorer_survey_1/survey_report.md`
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_explorer_survey_3/survey_report.md`

## Milestone M1 Scope
Optimize the R2 audio/VAD/STT/TTS-probe pipeline without sacrificing accuracy, safety, or uncommitted improvements:
1. **HTTP Keep-Alive & Persistent WebSocket Reuse (`tchiko/streaming_stt.py`, `tchiko/gemini_speech.py`, `tchiko/voice_engine.py`)**:
   - Pool/reuse HTTP connections (`http.client` keep-alive or persistent client) for `transcribe_wav_vllm`, `gemini_speech._post_json`, and fast HTTP calls in `voice_engine.py`.
   - Fix `transcribe_realtime` stall/EOF handling (break cleanly on WS close/EOF without burning 4s/12s/30s timeout, never discard `final` on close, recognize standard completion event kinds, reuse persistent WS connection when compatible/healthy).
2. **Targeted Probe Caching & Negative Backoff (`tchiko/streaming_stt.py`, `tchiko/model_probe_cache.py`, `tchiko/voice_engine.py`, `tchiko/tts_runtime.py`)**:
   - Stop `transcribe_live` from calling `invalidate_model_probe_cache("stt")` on arbitrary failure; use targeted `store_probe_failure` on unreachable endpoints while preserving healthy and backed-off entries.
   - Wire `TchikoVoiceEngine._find_vllm_models()` and `tts_runtime.probe_tts_models()` into `model_probe_cache` with negative-probe backoff so warm sessions incur zero redundant `/v1/models` probes.
   - Cache `sherpa_onnx` recognizer instance in `streaming_stt.py` rather than reloading on every partial/final call.
3. **VAD & Utterance Coalescer Optimization (`tchiko/voice_engine.py`, `tchiko/silero_vad.py`)**:
   - Optimize `SileroVAD` frame unpacking using NumPy (`np.frombuffer(..., dtype=np.int16)`) instead of per-frame `struct.unpack` + Python list comprehension.
   - Expose/wire direct-execute coalescing (`set_direct_execute_mode` / config-backed direct-execute flush) so Live Mode completed utterances flush in `0ms` rather than waiting `250-850ms` in `UtteranceTurnCoalescer` (while preserving `wake_word_only` bare wake holds and fixing `_INCOMPLETE_TAIL_RE` false positives like `"turn dark mode on"` / `"what port is nginx running on"`).
   - Refine Silero/adaptive trailing silence cutoff & ambient noise floor interaction (avoid infinite `silence_chunks = 0` resets from steady ambient hum) and avoid silently dropping back-to-back utterances when `_stt_sem` is busy.
4. **Tests & Baseline Flakiness Fix (`tests/test_voice_engine.py`, `tests/test_gemini_speech.py`)**:
   - Fix `test_voice_engine.py` in-suite failure by clearing `model_probe_cache` in `setUp`/`tearDown` (without weakening any assertions!).
   - Record before/after measurements (e.g., mocked STT round-trip + `/v1/models` warm-session zero-probe + coalescer 0ms flush) in your final handoff!

## Exclusive Write Ownership
You MAY ONLY modify/create code/test files in:
- `tchiko/voice_engine.py`
- `tchiko/streaming_stt.py`
- `tchiko/silero_vad.py`
- `tchiko/gemini_speech.py`
- `tchiko/model_probe_cache.py`
- `tchiko/tts_runtime.py`
- `tests/test_voice_engine.py`
- `tests/test_gemini_speech.py`
(Do NOT touch `main.py`, `tchiko/agent_engine.py`, `tchiko/config_manager.py`, `tchiko/live_config.py`, `tchiko/remote/service.py`, or `antigravity.yaml`!)

## Verification Requirements
- Run `.venv/bin/python -m py_compile` on all modified files.
- Run `.venv/bin/python -m pytest -v tests/test_voice_engine.py tests/test_gemini_speech.py tests/test_live_mode_speed.py tests/test_live_upgrade.py tests/test_optional_backends_degrade.py`.
- Verify `git diff antigravity.yaml` is empty (restore if any legacy test touched it before M2 isolates `_sync_antigravity_yaml`).
- Follow full Iteration Loop (3 Explorers -> 1 Worker with MANDATORY INTEGRITY WARNING -> 2 Reviewers -> 2 Challengers -> 1 Forensic Auditor) + `GATE_STATUS.md` + `SCOPE.md`.
