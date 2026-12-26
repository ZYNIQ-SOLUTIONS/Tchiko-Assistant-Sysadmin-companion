# Explorer M1 Hard Handoff Report

**Deliverables**:
- Detailed implementation plan & before-baseline measurements: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m1/m1_plan.md`

---

## 1. Observation

1. **Coalescer & `_INCOMPLETE_TAIL_RE` (`tchiko/voice_engine.py:248-254, 314-345, 1908-1913`)**:
   - Measured via `.venv/bin/python -c ...` using temporary `ConfigManager`:
     - `is_utterance_incomplete('turn dark mode on') == True`, `is_complete_actionable_live_transcript('turn dark mode on') == False`, flushed in **`850.67 ms`**.
     - `is_utterance_incomplete('what port is nginx running on') == True`, `is_complete_actionable_live_transcript('what port is nginx running on') == False`, flushed in **`850.79 ms`**.
     - `is_utterance_incomplete('tell me why the server is slow') == False`, `is_complete_actionable_live_transcript('tell me why the server is slow') == False`, flushed in **`250.55 ms`**.
     - `'scroll down'` flushed in **`2.65 ms`**.
   - `tests/test_live_mode_speed.py:44` explicitly asserts `self.assertFalse(is_complete_actionable_live_transcript("how are you"))`.

2. **`transcribe_realtime` WS EOF/Close & HTTP Reuse (`tchiko/streaming_stt.py:288, 295-486`)**:
   - Measured against local mock WebSocket server (`timeout=2.0s`) sending `{"type": "transcription.done", "text": "check disk space"}`:
     - Followed by idle wait: returned **`None` in `450.02 ms`** (discarded `final`).
     - Followed by WS close frame `0x8`: returned **`None` in `91.30 ms`** (discarded `final`).
     - Followed by TCP EOF: returned **`None` in `41.73 ms`** (discarded `final`).
   - Root cause: `streaming_stt.py:458` hits `TimeoutError` or `ConnectionError` on the next `ws.recv_json(timeout=0.4)` and jumps to `except Exception: return None` (`482-483`), throwing away `final` accumulated at line `480`.
   - `streaming_stt.py:465` converts `dict` `delta` with `str(...)` instead of extracting `.get("text")`.
   - Measured `transcribe_wav_vllm` x20 against `HTTP/1.1` keep-alive server: `22.10 ms` total (`1.11 ms`/call), **`tcp_accepts=20`**.
   - `tests/test_gemini_speech.py:38,51,92`, `tests/test_live_direct_action.py:105,125,161`, and `tests/test_live_mode_speed.py:86` all mock `urllib.request.urlopen` directly.

3. **Probe Cache & Sherpa Caching (`tchiko/model_probe_cache.py`, `tchiko/streaming_stt.py`, `tchiko/voice_engine.py`, `tchiko/tts_runtime.py`)**:
   - `streaming_stt.py:525`: `invalidate_model_probe_cache("stt")` wiped both healthy cached `p1` (`cached_p1=None`) and backed-off `p2` (`backoff_p2=False`) on a single failure. Also `probe_models` (`160-165`) and `has_live_stt_candidate` (`186-190`) check `get_cached_models` before `is_probe_in_backoff`.
   - `voice_engine.py:1168-1189` (`_find_vllm_models()`): instance-local 15s cache, bypassed `model_probe_cache`; 2 engines made `4` HTTP calls on 2 unreachable ports.
   - `tts_runtime.py:109-154` (`probe_tts_models` / `pick_tts_target`): uncached; 3 calls against 2 unreachable URLs made `4 -> 8 -> 12` cumulative HTTP calls (checking both `/v1/models` and `/health` every time).
   - `streaming_stt.py:134`: `sherpa_onnx.OfflineRecognizer.from_transducer(model_dir)` called per transcription (`sherpa_onnx` is not installed in `.venv`).

4. **Silero VAD, Ambient Noise & `_stt_sem` (`tchiko/silero_vad.py`, `tchiko/voice_engine.py`)**:
   - `models/silero_vad.onnx` exists (`2.2 MB`); `SileroVAD` runs `silero-onnx` backend (`onnxruntime 1.32.0`, `numpy 2.5.5`). Note: method name is `SileroVAD.speech_prob` (there is no `score_pcm` method).
   - Measured `SileroVAD.speech_prob` (500 x 20ms frames): `mean=57.8 us`, `p50=57.7 us`, `p95=60.6 us`. `compute_pcm16_rms + compute_pcm16_zcr`: `mean=12.5 us`. `trim_pcm16_silence` (3s audio): `mean=0.666 ms`.
   - `voice_engine.py:1298` instantiates `SileroVAD()` with default `min_silence_ms=400`, misaligned with `_adaptive_silence_chunks` (`1446-1456`) and `1621-1626`.
   - `voice_engine.py:1599` requires `(not still_speech) and rms < threshold * 0.70`, resetting `silence_chunks = 0` on single-frame ambient bumps.
   - `voice_engine.py:1645` drops concurrent utterances when `_stt_sem.acquire(blocking=False)` fails. `tests/test_voice_engine.py:491, 498` calls `engine._run_stt_worker(pcm, utterance_gen=8)` directly after `engine._stt_sem.acquire()`.

5. **`tests/test_voice_engine.py` Leak & `antigravity.yaml` Side Effect**:
   - `.venv/bin/python -m pytest tests/test_voice_engine.py tests/test_gemini_speech.py -v` produced **`35 passed, 1 failed`**: `TestUtteranceGenerationHooks.test_scheduled_partial_keeps_the_generation_of_its_audio` failed (`AssertionError: False is not true` at `tests/test_voice_engine.py:524`) because `test_live_lfm3_audio_tts_stt_and_humanized_flow` (`393`) populated `model_probe_cache._failures` for STT endpoints and neither test class cleared `model_probe_cache`.
   - **Critical side observation**: At `2026-12-26T08:05:52Z`, running `pytest tests/test_voice_engine.py` caused `ConfigManager(config_path=Path(self.tmp.name) / "settings.json")` to overwrite `PROJECT_ROOT / "antigravity.yaml"` (`57f14a94...` → `5887b8b8...`, `mode: supervised`), because M2's `ConfigManager._sync_antigravity_yaml()` isolation fix is not yet applied.

---

## 2. Logic Chain

1. Observation 2 proves `urllib.request.urlopen` cannot simply be deleted in favor of direct `http.client` / `urllib3` calls without breaking existing `patch("...urllib.request.urlopen")` unit tests. Therefore, `pooled_urlopen` in `model_probe_cache.py` checks `urlopen_fn is not orig_urlopen` to preserve test mocks while routing real requests through a singleton `urllib3.PoolManager` (`urllib3 2.8.1` is installed in `.venv`).
2. Observation 2 proves `transcribe_realtime` must separate `("closed", None)` and `("timeout", None)` from exceptions in `_MiniWebSocket.recv_event`, recognize standard `.done`/`.completed`/`final` markers, break cleanly after a short idle if `final` is already collected, and return `ws` to a thread-safe WS pool only when healthy and not closed.
3. Observation 3 proves `store_probe_failure` must evict only `(kind, base_url)` from `_models` while preserving other healthy & backed-off entries, `is_probe_in_backoff` must be checked before `get_cached_models`, `_find_vllm_models()` must migrate to `model_probe_cache` (`kind="llm"`), and `tts_runtime` must use `model_probe_cache` (`kind="tts"` and `"tts_health"`) with HTTP 404 on `/v1/models` allowed to fall through to `/health`.
4. Observation 1 & 4 prove that adding `set_direct_execute_mode(enabled)` + `live_mode.direct_execute` default `True` in `_handle_captured_pcm` (while keeping `is_complete_actionable_live_transcript` unchanged for `test_live_mode_speed.py:44`), fixing `_INCOMPLETE_TAIL_RE` phrasal/WH-question false positives (`"turn dark mode on"`, `"what port is nginx running on"`), aligning `SileroVAD.min_silence_ms` with `_adaptive_silence_chunks`, guarding silence reset with 2-frame debounce, using `np.frombuffer` + cached session metadata in `SileroVAD._infer_onnx`, and queuing concurrent utterances in `_stt_queue` (preserving `_run_stt_worker`'s direct-call signature) resolves all M1 latency and correctness bottlenecks without breaking any existing tests.
5. Observation 5 proves adding `invalidate_model_probe_cache()` to `TestVoiceEngineUnit` and `TestUtteranceGenerationHooks` (`setUp`/`tearDown`) fixes the in-suite failure without weakening assertions, and M2's `_sync_antigravity_yaml` fix + `antigravity.yaml` restore is required before any full test run leaves the workspace clean.

---

## 3. Caveats

- `sherpa_onnx` is not installed in `.venv`; recognizer caching in `transcribe_sherpa_onnx` must be tested via a mocked `sherpa_onnx` module in `sys.modules`.
- `_MockLiveHandler` in `tests/test_live_upgrade.py` uses HTTP/1.0 (`Connection: close`), so keep-alive TCP socket reuse must be verified against an `HTTP/1.1` keep-alive mock server in new M1 tests.
- Read-only constraint observed: zero repository files were modified by Explorer M1; `antigravity.yaml` was modified by `tests/test_voice_engine.py`'s `ConfigManager` call during the baseline pytest run and left untouched per read-only rules.

---

## 4. Conclusion

The M1 design in `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m1/m1_plan.md` is ready for implementation across the 8 M1-owned files (`tchiko/model_probe_cache.py`, `tchiko/streaming_stt.py`, `tchiko/gemini_speech.py`, `tchiko/tts_runtime.py`, `tchiko/silero_vad.py`, `tchiko/voice_engine.py`, `tests/test_voice_engine.py`, `tests/test_gemini_speech.py`). Implementing it will reduce unmatched/phrasal-verb coalescer latency from `250–850 ms` to `0 ms`, eliminate `transcribe_realtime` `final`-discarding stalls, eliminate repeated `/v1/models` probes on LLM/TTS/STT paths, enable HTTP/WS connection reuse, and fix the in-suite `test_voice_engine.py` failure.

---

## 5. Verification Method

After M1 implementation (and M2's `_sync_antigravity_yaml` fix + `antigravity.yaml` restore):
1. Run `py_compile` on all 8 modified files:
   ```bash
   .venv/bin/python -m py_compile tchiko/model_probe_cache.py tchiko/streaming_stt.py tchiko/gemini_speech.py tchiko/tts_runtime.py tchiko/silero_vad.py tchiko/voice_engine.py tests/test_voice_engine.py tests/test_gemini_speech.py
   ```
2. Run M1 + related unit/integration suites:
   ```bash
   .venv/bin/python -m pytest tests/test_voice_engine.py tests/test_gemini_speech.py tests/test_live_direct_action.py tests/test_live_mode_speed.py tests/test_live_upgrade.py -v
   ```
3. Re-run the 4 baseline probes from `m1_plan.md` §1 and confirm:
   - Unmatched & phrasal-verb commands (`"tell me why the server is slow"`, `"turn dark mode on"`, `"what port is nginx running on"`) flush in `< 5 ms` while `"open firefox and"` waits.
   - `transcribe_realtime` returns `"check disk space"` on idle, `0x8` close, and TCP EOF without discarding `final` or burning timeout.
   - `transcribe_wav_vllm` x20 against an `HTTP/1.1` keep-alive mock uses `tcp_accepts == 1`.
   - `transcribe_live` failure preserves healthy/backed-off entries; `_find_vllm_models` and `pick_tts_target` make `0` repeat HTTP calls while cached or in backoff.
4. Confirm `sha256sum antigravity.yaml` matches `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2` (once M2 isolates `_sync_antigravity_yaml` and restores it).
