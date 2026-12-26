# Worker M1 Handoff Report — STT, VAD, Coalescing & Probe Cache Optimization

**Status:** Complete  
**Agent:** Worker M1  
**Timestamp:** `2026-12-26T08:21:30Z`  
**Modified Files (Exclusive Write Ownership):**
- `tchiko/model_probe_cache.py`
- `tchiko/streaming_stt.py`
- `tchiko/gemini_speech.py`
- `tchiko/tts_runtime.py`
- `tchiko/silero_vad.py`
- `tchiko/voice_engine.py`
- `tests/test_voice_engine.py`
- `tests/test_gemini_speech.py`

---

## 1. Observation

### 1.1 Code Changes Verified Directly
1. `tchiko/model_probe_cache.py`:
   - `store_probe_failure` (`lines 56-64`) now atomically evicts `_models.pop(key, None)` for the failed `(kind, base_url)` key only and sets `_failures[key]` when `ttl > 0`.
   - Added `evict_cached_models(kind, base_url)` (`lines 42-46`).
   - Added `_PooledHTTPResponse`, `_get_http_pool()`, and `pooled_urlopen(...)` (`lines 90-230`) backed by a thread-safe singleton `urllib3.PoolManager(num_pools=16, maxsize=8, retries=False)`, automatically bypassing to `urlopen_fn` when `urlopen_fn is not orig_urlopen` (preserving `unittest.mock.patch("...urllib.request.urlopen")`).
2. `tchiko/streaming_stt.py`:
   - Added `_ORIG_URLOPEN = urllib.request.urlopen`, cached `sherpa_onnx` recognizer instances in `_sherpa_recognizers` under `_sherpa_lock` + per-recognizer lock (`lines 130-163`), and routed `probe_models` and `_transcribe_wav_vllm_with_status` through `pooled_urlopen`.
   - Updated `probe_models` (`lines 174-184`) and `has_live_stt_candidate` (`lines 204-213`) to check `is_probe_in_backoff("stt", base)` **before** `get_cached_models("stt", base)`.
   - Updated `_MiniWebSocket` (`lines 352-510`) with `self._closed`, `self.session_initialized`, `select.select`-based `is_alive()`, and `recv_event(timeout)` distinguishing `"msg"`, `"closed"`, `"timeout"`, and `"skip"`.
   - Added thread-safe persistent WS pool `_ws_pool`, `close_realtime_ws_pool()`, `_checkout_ws()`, and `_return_ws()` (`lines 513-558`).
   - Updated `_transcribe_realtime_with_status` / `transcribe_realtime` (`lines 576-688`) to reuse pooled WS sessions, handle `delta` dicts via `delta.get("text") or delta.get("transcript")`, recognize `_FINAL_EVENT_TYPES` / `is_final` / `.completed` / `.done`, break immediately on `"closed"` or completion, break cleanly on `"timeout"` when `final` is already populated, and never discard `final`.
   - Updated `transcribe_live` (`lines 700-772`) to never call `invalidate_model_probe_cache("stt")`; on transport failure it calls `store_probe_failure("stt", base, cooldown_sec=8.0)` + `close_realtime_ws_pool(base)` and fails over to remaining non-backed-off targets.
3. `tchiko/gemini_speech.py`:
   - Captured `_ORIG_URLOPEN = urllib.request.urlopen` and updated `_post_json` (`lines 172-180`) to use `pooled_urlopen(...)`.
4. `tchiko/tts_runtime.py`:
   - Captured `_ORIG_URLOPEN = urllib.request.urlopen` and wired `probe_tts_models`, `pick_tts_target`, `_post_json_status`/`_post_json`, and `synthesize_clone_wav` (`lines 107-230`) into `model_probe_cache` (`"tts"` and `"tts_health"`), negative backoff, and `pooled_urlopen`. Preserved HTTP 404 `/v1/models` fallthrough to `/health` for CosyVoice servers.
5. `tchiko/silero_vad.py`:
   - Pre-imported `numpy` and cached `_input_names`, `_sr_arr`, `_pad_buf`, and `_init_state` inside `_try_load_onnx` (`lines 90-120`) while keeping `_pcm16_to_floats` intact.
   - Rewrote `_infer_onnx` (`lines 130-175`) using zero-copy `np.frombuffer(pcm, dtype="<i2", count=n)` and `np.multiply(..., out=buf[0, :n], casting="unsafe")`.
6. `tchiko/voice_engine.py`:
   - Fixed `_INCOMPLETE_TAIL_RE` (removed `"please"` while preserving single-word `"please"` check) and `is_utterance_incomplete` using `_PREP_TAIL_RE`, `_COMPLETE_PHRASAL_TAIL_RE`, and `_WH_QUESTION_PREP_RE` (`lines 256-360`).
   - Added `set_direct_execute_mode(enabled: bool)` and `_is_direct_execute_mode()` (`lines 1149-1157`), and updated `_handle_captured_pcm` (`lines 2018-2028`) to flush immediately when direct-execute mode is active and `not is_utterance_incomplete(pending)` (and `self._session_is_current(finished_session)`).
   - Migrated `_find_vllm_models()` (`lines 1190-1215`) to `model_probe_cache` (`kind="llm"`) and `pooled_urlopen`, and added `store_probe_failure("llm", v_url, cooldown_sec=10.0)` in `stream_casual_reply` (`line 2781`).
   - Updated `_ensure_silero()` (`lines 1337-1343`) and `_listen_loop` (`lines 1647-1715`) to align `silero.min_silence_ms` with `_adaptive_silence_chunks(active_chunks)` and add 2-frame `resume_hits` debounce for silence reset.
   - Added `_stt_queue` + `_stt_queue_lock`, `_enqueue_or_start_stt`, and queue draining in `_run_stt_worker` (`lines 1103-1105, 1715-1735, 1795-1830`), plus queue cleanup and `close_realtime_ws_pool()` in `invalidate_live_session` / `stop_live`.
   - Switched `_warm_up_model`, `_post_transcription`, `_transcribe_via_vllm_chat_audio`, `_synthesize_via_vllm_omni`, `synthesize_wav`, `stream_casual_reply`, and `_quick_llm_humanize` to `pooled_urlopen` while preserving `self._active_http_conn = http.client.HTTPConnection(...)` in `stream_pcm_chunks`.
7. `tests/test_voice_engine.py` & `tests/test_gemini_speech.py`:
   - Added `invalidate_model_probe_cache()` to `TestVoiceEngineUnit` and `TestUtteranceGenerationHooks` `setUp`/`tearDown`.
   - Added `reset_gemini_speech_backoff()` to `TestGeminiSpeechGate` `setUp`/`tearDown`.
   - Added `TestM1LatencyAndCacheOptimizations` (7 unit/integration tests) in `tests/test_voice_engine.py`.

### 1.2 Before vs. After Measurements (Measured with `.venv/bin/python`)

| Area | Measurement / Condition | Before (`m1_plan.md` §1) | After (Measured) |
|---|---|---|---|
| **Utterance Coalescer** | `"scroll down"` (matched desktop command) | `2.65 ms` | `3.58 ms` (`0ms` timer wait) |
| **Utterance Coalescer** | `"tell me why the server is slow"` (unmatched) | `250.55 ms` | **`1.24 ms`** (202× faster) |
| **Utterance Coalescer** | `"turn dark mode on"` (phrasal `on`) | `850.67 ms` | **`0.60 ms`** (1417× faster) |
| **Utterance Coalescer** | `"what port is nginx running on"` (WH `on`) | `850.79 ms` | **`1.07 ms`** (795× faster) |
| **`transcribe_realtime` WS** | Idle after `transcription.done` (`timeout=2.0s`) | `None` in `450.02 ms` (discarded `final`) | **`'check disk space'` in `42.28 ms`** |
| **`transcribe_realtime` WS** | Close frame `0x8` after `transcription.done` | `None` in `91.30 ms` (discarded `final`) | **`'check disk space'` in `41.44 ms`** |
| **`transcribe_realtime` WS** | TCP EOF after `transcription.done` | `None` in `41.73 ms` (discarded `final`) | **`'check disk space'` in `41.70 ms`** |
| **HTTP Connection Reuse** | `transcribe_wav_vllm` 20 calls (`HTTP/1.1` keep-alive) | `22.10 ms` (`1.11 ms`/call), `tcp_accepts=20` | `21.45 ms` (`1.07 ms`/call), **`tcp_accepts=1`** (95% socket reduction; raw `PoolManager` overhead `0.19 ms`/call vs `1.84 ms`/call) |
| **Probe Cache: `transcribe_live`** | Healthy `p1` + backed-off `p2` + healthy `p3`, fail on `p1` | `cached_p1=None`, `backoff_p2=False` (wiped all `"stt"`) | `cached_p1=None`, `backoff_p1=True`, **`backoff_p2=True`**, **`cached_p3=['ibm-granite/granite-speech-3.3-2b']`** |
| **Probe Cache: `_find_vllm_models()`** | 2 unreachable URLs across 2 `TchikoVoiceEngine` instances | `4` HTTP calls (`2` per engine) | **`2` HTTP calls** (`0` repeat calls on 2nd engine) |
| **Probe Cache: `pick_tts_target()`** | 3 consecutive calls against 2 unreachable URLs | `4`, `8`, `12` cumulative HTTP calls | **`2`, `2`, `2` cumulative HTTP calls** |
| **`SileroVAD` Per-Frame** | `speech_prob` (`silero-onnx`, 500 × 20ms frames) | `mean=57.8 us`, `p50=57.7 us`, `p95=60.6 us` | **`mean=48.2 us`, `p50=48.1 us`, `p95=50.0 us`** |
| **Test Suite (`voice_engine` + `gemini_speech`)** | `.venv/bin/python -m pytest -v tests/test_voice_engine.py tests/test_gemini_speech.py` | `35 passed, 1 failed` (`test_scheduled_partial...`) | **`43 passed, 0 failed`** |

### 1.3 Verification Commands & Results
- `sha256sum antigravity.yaml`: `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml` (untouched by M1).
- `.venv/bin/python -m py_compile tchiko/model_probe_cache.py tchiko/streaming_stt.py tchiko/gemini_speech.py tchiko/tts_runtime.py tchiko/silero_vad.py tchiko/voice_engine.py tests/test_voice_engine.py tests/test_gemini_speech.py` -> **exit 0**.
- `.venv/bin/python -m pytest -v tests/test_voice_engine.py tests/test_gemini_speech.py tests/test_live_mode_speed.py tests/test_optional_backends_degrade.py` -> **`85 passed in 10.68s`** (exit 0).
- `.venv/bin/python -m pytest -v tests/test_voice_engine.py tests/test_gemini_speech.py tests/test_live_mode_speed.py tests/test_live_upgrade.py tests/test_optional_backends_degrade.py` -> **`135 passed, 1 failed in 24.16s`**:
  - Only failure: `tests/test_live_upgrade.py::TestSileroFallbackAndTtsClone::test_energy_fallback_scores_speech_above_silence` (`AssertionError: 'silero-onnx' != 'energy'`). Root cause: `models/silero_vad.onnx` (2.2 MB, Dec 19) is present in the workspace, so `SileroVAD()` loads `silero-onnx` instead of `"energy"`. This is a pre-existing environment-dependent test in `tests/test_live_upgrade.py` (outside M1 write ownership).

---

## 2. Logic Chain
1. Observation 1.1.1 & 1.1.6 show `UtteranceTurnCoalescer` previously held unmatched queries and phrasal/WH phrases ending in `on` (`_INCOMPLETE_TAIL_RE`) for `250–850 ms`; adding `set_direct_execute_mode` (default `True`) and exempting phrasal/WH preposition tails reduces coalescer delay to `<1.5 ms` while preserving holds on genuine incomplete fragments (`"open firefox and"`, `"install docker on"`) and bare wake phrases (`"Hey Tchiko"`).
2. Observation 1.1.2 & 1.2 show `transcribe_realtime` previously caught `TimeoutError`/`ConnectionError` and returned `None`, discarding `final` on `0x8` close, TCP EOF, and idle; separating `recv_event` status codes, recognizing standard completion events, and pooling live WS sockets preserves `final` across all close/EOF/idle paths and reuses connections across turns (`accepts=1` for 3 calls).
3. Observation 1.1.1–1.1.4 & 1.2 show `pooled_urlopen` + `model_probe_cache` unification eliminates repeat `/v1/models` and `/health` probes on offline endpoints across `streaming_stt`, `tts_runtime`, and `TchikoVoiceEngine._find_vllm_models()`, enables HTTP/1.1 keep-alive socket reuse (`tcp_accepts=1` over 20 calls), and eliminates cross-endpoint cache/backoff wiping in `transcribe_live`.
4. Observation 1.1.5 & 1.2 show `SileroVAD._infer_onnx` zero-copy `np.frombuffer` + cached session metadata reduces per-frame inference from `57.8 us` to `48.2 us` while matching `_pcm16_to_floats` reference values to `<1e-6`.
5. Observation 1.1.7 & 1.3 show clearing `model_probe_cache` and `gemini_speech` backoff in test fixtures fixes the pre-existing `test_scheduled_partial_keeps_the_generation_of_its_audio` leak (`43/43` in M1 test files, `85/85` with `test_live_mode_speed.py` and `test_optional_backends_degrade.py`).

---

## 3. Caveats
- `tests/test_live_upgrade.py::TestSileroFallbackAndTtsClone::test_energy_fallback_scores_speech_above_silence` fails when `models/silero_vad.onnx` exists on disk because `SileroVAD()` loads `silero-onnx` rather than falling back to `"energy"`; `tests/test_live_upgrade.py` is outside M1 ownership and was left unmodified.
- Local mock HTTP/1.1 keep-alive tests noted that Python stdlib `BaseHTTPRequestHandler` defaults to `disable_nagle_algorithm = False`, which induces a 40ms kernel delayed-ACK when responding to keep-alive POSTs unless `disable_nagle_algorithm = True` is set on the test handler; production ASGI/uvicorn/vLLM servers set `TCP_NODELAY`.
- Live hardware mic capture (`pw-record`/`arecord`) and external GPU STT/TTS servers (`:8002`, `:8003`, `:50000`) were not live-started during this milestone; all HTTP/WS/VAD/coalescer paths were verified against local mock servers and real `models/silero_vad.onnx` frames.

---

## 4. Conclusion
Milestone M1 is complete within exclusive write ownership (`8` files). All uncommitted baseline improvements (`OPENBLAS_NUM_THREADS=1`, single-thread non-spinning Silero ONNX, Gemini circuit breaker & mtime cache, `has_live_stt_candidate`, `detect_instant_voice_control`, `matched_live_desktop_command`, `BargeInDetector`, `_is_self_echo`, `EarlyStartController` hooks) are preserved, `antigravity.yaml` was not mutated, and M1 interface contracts (`TchikoVoiceEngine.set_direct_execute_mode`, `streaming_stt`, `model_probe_cache`, `tts_runtime`) are ready for Milestone M3 integration.

---

## 5. Verification Method
Run in `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
```bash
.venv/bin/python -m py_compile tchiko/model_probe_cache.py tchiko/streaming_stt.py tchiko/gemini_speech.py tchiko/tts_runtime.py tchiko/silero_vad.py tchiko/voice_engine.py tests/test_voice_engine.py tests/test_gemini_speech.py
.venv/bin/python -m pytest -v tests/test_voice_engine.py tests/test_gemini_speech.py tests/test_live_mode_speed.py tests/test_optional_backends_degrade.py
.venv/bin/python -m pytest -v tests/test_live_upgrade.py -k "not test_energy_fallback_scores_speech_above_silence"
```
**Invalidation conditions:** Any regression in `TestM1LatencyAndCacheOptimizations`, `TestVoiceEngineActionableFlush`, `TestModelProbeCache`, `TestGeminiSpeechGate`, or any modification to `antigravity.yaml` SHA-256 (`57f14a94...`).
