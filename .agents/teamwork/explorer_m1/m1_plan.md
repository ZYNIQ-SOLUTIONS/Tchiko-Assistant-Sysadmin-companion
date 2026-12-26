# Milestone M1 Implementation Plan & Before-Baseline Measurements

Generated: `2026-12-26T08:07:27Z`  
Author: Explorer M1 (read-only design & baseline investigator)  
Scope: `tchiko/streaming_stt.py`, `tchiko/voice_engine.py`, `tchiko/silero_vad.py`, `tchiko/gemini_speech.py`, `tchiko/model_probe_cache.py`, `tchiko/tts_runtime.py`, `tests/test_voice_engine.py`, `tests/test_gemini_speech.py`

---

## 1. Before-Baseline Measurements (Measured Read-Only with `.venv/bin/python`)

All measurements were collected without modifying any source file (using `tempfile.TemporaryDirectory()` for `ConfigManager` tests/snippets).

| Area | Measurement / Condition | Before Baseline Result | Root Cause (`file:line`) |
|---|---|---|---|
| **Utterance Coalescer** | `"scroll down"` (matched desktop command) | `2.65 ms` (immediate flush) | `voice_engine.py:1910-1913` |
| **Utterance Coalescer** | `"tell me why the server is slow"` (unmatched command) | `250.55 ms` (`settings.json` `turn_combine_ms=250`; `650 ms` default) | `voice_engine.py:314-328, 1910-1913` (`is_complete_actionable_live_transcript` returns `False`) |
| **Utterance Coalescer** | `"turn dark mode on"` (false-positive tail `on`) | `850.67 ms` (`incomplete_wait_ms=850`; `1550 ms` default) | `voice_engine.py:250` (`_INCOMPLETE_TAIL_RE` matches trailing `on`) |
| **Utterance Coalescer** | `"what port is nginx running on"` (false-positive tail `on`) | `850.79 ms` (`incomplete_wait_ms=850`) | `voice_engine.py:250` (`_INCOMPLETE_TAIL_RE` matches trailing `on`) |
| **`transcribe_realtime` WS** | Mock WS sends `{"type": "transcription.done", "text": "check disk space"}` then idles (`timeout=2.0s`) | **`None` in `450.02 ms`** (**discards `final`!**) | `streaming_stt.py:458, 482-483` (`TimeoutError` caught by `except Exception: return None`) |
| **`transcribe_realtime` WS** | Mock WS sends `{"type": "transcription.done", "text": "check disk space"}` then sends close frame `0x8` | **`None` in `91.30 ms`** (**discards `final`!**) | `streaming_stt.py:349-350, 482-483` (`0x8` returns `None`, next `recv` raises `ConnectionError`, `except` returns `None`) |
| **`transcribe_realtime` WS** | Mock WS sends `{"type": "transcription.done", "text": "check disk space"}` then closes TCP (EOF) | **`None` in `41.73 ms`** (**discards `final`!**) | `streaming_stt.py:397-398, 482-483` (EOF raises `ConnectionError`, `except` returns `None`) |
| **HTTP Connection Reuse** | `transcribe_wav_vllm` 20 calls against local `HTTP/1.1` keep-alive mock server | `22.10 ms` total (`1.11 ms`/call), **`tcp_accepts=20`** (0% reuse) | `streaming_stt.py:288` (`urllib.request.urlopen` forces `Connection: close`) |
| **Probe Cache: `transcribe_live`** | Healthy cached `p1` + backed-off `p2`, then `transcribe_live` fails on `p1` | **`cached_p1=None`**, **`backoff_p2=False`** (wipes ALL `"stt"` cache & backoffs) | `streaming_stt.py:525` (`invalidate_model_probe_cache("stt")`) |
| **Probe Cache: `_find_vllm_models()`** | 2 unreachable URLs across 2 `TchikoVoiceEngine` instances | `4` HTTP calls (`2` per engine); ignores `model_probe_cache`; up to `1.0s × N` per engine every 15s | `voice_engine.py:1168-1189` |
| **Probe Cache: `pick_tts_target()`** | 3 consecutive calls against 2 unreachable URLs | `4`, `8`, **`12` cumulative HTTP calls** (4 HTTP calls per TTS call, 0% cached) | `tts_runtime.py:109-154` |
| **`SileroVAD` Per-Frame** | `SileroVAD.speech_prob` (`silero-onnx` backend, 500 x 20ms frames) | `mean=57.8 us`, `p50=57.7 us`, `p95=60.6 us` (note: method is `speech_prob`, not `score_pcm`) | `silero_vad.py:31-36, 116-147` (per-frame `struct.unpack` + list comp + `get_inputs()` + `np.zeros`) |
| **Energy/ZCR & Trim** | `compute_pcm16_rms` + `compute_pcm16_zcr` (500 frames); `trim_pcm16_silence` (3s audio, 100 runs) | `rms+zcr` `mean=12.5 us`; `trim_pcm16_silence` `mean=0.666 ms` | `voice_engine.py:625-687` |
| **Test Suite Leak** | `.venv/bin/python -m pytest tests/test_voice_engine.py tests/test_gemini_speech.py -v` | **`35 passed, 1 failed`** (`test_scheduled_partial_keeps_the_generation_of_its_audio` fails in-suite due to `model_probe_cache` backoff leaked by `test_live_lfm3_audio_tts_stt_and_humanized_flow`) | `tests/test_voice_engine.py:48-56, 393, 407-526` |

> **Important Side Observation**: Running `pytest tests/test_voice_engine.py` at `2026-12-26T08:05:52Z` caused `ConfigManager(config_path=Path(tmp)/"settings.json")` to overwrite `PROJECT_ROOT / "antigravity.yaml"` via M2's un-isolated `_sync_antigravity_yaml()` (SHA-256 changed `57f14a94...` → `5887b8b8...`). M1 does NOT own `antigravity.yaml` or `config_manager.py`; flag to orchestrator / M2 immediately.

---

## 2. Exact Design Changes by File

### 2.1 `tchiko/model_probe_cache.py`
**Problems**:
1. `store_probe_failure(kind, base_url)` sets `_failures[key]` but leaves any stale entry in `_models[key]`, allowing callers that check `get_cached_models` before `is_probe_in_backoff` to return dead endpoints.
2. No shared HTTP keep-alive pool helper for M1 modules that must preserve `patch("...urllib.request.urlopen")` test compatibility.

**Exact Changes**:
1. In `store_probe_failure(kind: str, base_url: str, cooldown_sec: float = 10.0) -> None` (`lines 56-63`):
   - Evict stale cached models for **that specific key only**: `_models.pop(key, None)` inside `with _lock:` before setting `_failures[key]`.
   - Preserves all other healthy entries and other backed-off endpoints.
2. Add `evict_cached_models(kind: str, base_url: str) -> None` helper if explicit single-endpoint eviction without backoff is ever needed.
3. Add a thread-safe HTTP keep-alive helper `pooled_urlopen(req: urllib.request.Request, timeout: float = 10.0, *, urlopen_fn: Any = None, orig_urlopen: Any = None)` (or keep it in `streaming_stt.py` / `model_probe_cache.py` — putting a small, zero-circular-import `pooled_urlopen` in `model_probe_cache.py` or a private `_http_pool` section in `model_probe_cache.py` lets `streaming_stt.py`, `gemini_speech.py`, `voice_engine.py`, and `tts_runtime.py` all share ONE `urllib3.PoolManager` without adding an unowned file outside M1's write list!).
   Let's specify `pooled_urlopen` carefully:
   - Capture `_DEFAULT_URLOPEN = urllib.request.urlopen` at module import.
   - Inside each caller module (`streaming_stt.py`, `gemini_speech.py`, `voice_engine.py`, `tts_runtime.py`), capture `_ORIG_URLOPEN = urllib.request.urlopen` at module import and pass `urlopen_fn=urllib.request.urlopen, orig_urlopen=_ORIG_URLOPEN`.
   - If `urlopen_fn is not None and orig_urlopen is not None and urlopen_fn is not orig_urlopen`:
     - **Mocked test path**: call `return urlopen_fn(req, timeout=timeout)` directly! Every existing `unittest.mock.patch("...urllib.request.urlopen")` test (`test_gemini_speech.py`, `test_live_direct_action.py`, `test_live_mode_speed.py`) continues to intercept `req` and assert exact call counts/headers/URLs.
   - Otherwise (**real HTTP/HTTPS path**):
     - Lazily initialize a singleton `urllib3.PoolManager(num_pools=16, maxsize=8, retries=False, headers={"Connection": "keep-alive"})` (with `http.client` fallback if `urllib3` were absent).
     - Execute `pool.request(req.get_method(), req.full_url, body=req.data, headers=dict(req.header_items()), timeout=timeout, preload_content=False)`.
     - If `resp.status >= 400`: read/release body and raise `urllib.error.HTTPError(req.full_url, resp.status, resp.reason or "", resp.headers, io.BytesIO(err_body))` (preserving `gemini_speech._record_gemini_failure` 401/403/404 detection).
     - On `urllib3.exceptions.TimeoutError` / `TimeoutError`: release and raise `TimeoutError`.
     - On `urllib3.exceptions.HTTPError` / `OSError`: raise `urllib.error.URLError(exc)`.
     - Wrap `resp` in `_PooledHTTPResponse` supporting:
       - `.status`, `.headers`
       - `.read(amt=None)`
       - `__iter__()` yielding `bytes` lines (`resp.readline()` / buffered line split) so SSE streaming in `voice_engine.stream_casual_reply` streams token-by-token AND reuses the persistent socket!
       - `__enter__()` / `__exit__()` / `.close()` calling `resp.release_conn()` (or `resp.close()` if stream aborted mid-way).

---

### 2.2 `tchiko/streaming_stt.py`
**Problems**:
1. `transcribe_wav_vllm` and `probe_models` use `urllib.request.urlopen` with no keep-alive pooling.
2. `probe_models` (`160-165`) and `has_live_stt_candidate` (`186-190`) check `get_cached_models` BEFORE `is_probe_in_backoff`.
3. `transcribe_live` (`525`) calls `invalidate_model_probe_cache("stt")` on any failure, wiping all healthy & backed-off `"stt"` entries.
4. `transcribe_realtime` (`418-485`) opens & closes a new `_MiniWebSocket` per call, catches `TimeoutError`/`ConnectionError` and discards `final` (returning `None`), burns full timeout on unrecognized completion events, and has a dict-repr bug at line `465`.
5. `transcribe_sherpa_onnx` (`130-139`) reloads `sherpa_onnx.OfflineRecognizer.from_transducer(model_dir)` on every call.

**Exact Changes**:
1. **HTTP Keep-Alive Pooling**:
   - Capture `_ORIG_URLOPEN = urllib.request.urlopen`.
   - Use `pooled_urlopen(req, timeout=timeout, urlopen_fn=urllib.request.urlopen, orig_urlopen=_ORIG_URLOPEN)` in `probe_models` (`line 168`) and `transcribe_wav_vllm` (`line 288`).
2. **Targeted Probe Cache & Backoff Order**:
   - In `probe_models` (`lines 160-165`) and `has_live_stt_candidate` (`lines 186-190`), check `is_probe_in_backoff("stt", base_url)` **before** `get_cached_models("stt", base_url)`.
   - Change `transcribe_wav_vllm` and `transcribe_realtime` failure reporting so `transcribe_live` distinguishes:
     - **HTTP 200 valid JSON with empty `text`** (`""`): server is healthy (just silence/unintelligible audio) -> return `None`, keep cache intact, do NOT put healthy endpoint into backoff.
     - **Transport / server error** (connection refused/reset, timeout, HTTP >= 500): call `store_probe_failure("stt", base, cooldown_sec=8.0)` ONLY for that `base` (NEVER call `invalidate_model_probe_cache("stt")`).
     - Wait: to preserve exact existing public signatures of `transcribe_wav_vllm(...) -> Optional[str]` and `transcribe_realtime(...) -> Optional[str]`, either add an internal helper `_transcribe_wav_vllm_status(...) -> Tuple[Optional[str], bool]` and `_transcribe_realtime_status(...) -> Tuple[Optional[str], bool]` (where `bool` is `transport_failed`) and have the public wrappers delegate to them!
     - Also in `transcribe_live`: if `base` had a transport failure and `store_probe_failure("stt", base, cooldown_sec=8.0)` was recorded, retry `pick_stt_target(config_data)` **once** (or loop over remaining non-backed-off targets) so a dead primary `:8002` immediately fails over to the next STT endpoint on the same turn!
3. **Persistent / Reused WebSocket & Clean EOF/Close Handling in `_MiniWebSocket` and `transcribe_realtime`**:
   - In `_MiniWebSocket`:
     - Track `self._closed = False` and `self.session_initialized = False`.
     - Add `is_alive() -> bool`: checks `self._sock is not None and not self._closed and self._sock.fileno() != -1`, plus optional `MSG_PEEK | MSG_DONTWAIT` check (if `recv(1, MSG_PEEK | MSG_DONTWAIT)` returns `b""`, peer already sent EOF -> return `False`; `BlockingIOError` means socket is open & idle -> return `True`).
     - Add `recv_event(self, timeout: Optional[float] = None) -> Tuple[str, Optional[Dict[str, Any]]]`:
       - Handles `0x8` close frame -> marks `self._closed = True`, sends best-effort `0x8` ack, returns `("closed", None)`.
       - Handles `ConnectionError` / `EOFError` / `OSError` (non-timeout) -> marks `self._closed = True`, returns `("closed", None)`.
       - Handles `TimeoutError` / `socket.timeout` -> returns `("timeout", None)`.
       - Handles `0x9` ping -> replies `0xA` pong and continues within remaining deadline.
       - Handles `0x1`/`0x2` JSON dict -> returns `("msg", obj)` (or `("skip", None)`).
     - Keep `recv_json(self, timeout=None)` calling `recv_event` (returns `obj` on `"msg"`, `None` on `"closed"`/`"skip"`, raises `TimeoutError`? Wait: previously `recv_json` raised `TimeoutError` on socket timeout and returned `None` on `0x8`. Returning `None` on `"closed"`/`"skip"`/`"timeout"` or keeping `recv_event` for `transcribe_realtime` preserves compatibility).
   - Add thread-safe WS pool `_ws_pool: Dict[Tuple[str, Tuple[Tuple[str, str], ...]], _MiniWebSocket]` under `_ws_pool_lock = threading.Lock()`:
     - `_checkout_ws(ws_url, headers, timeout)` pops an alive pooled `_MiniWebSocket` or connects a fresh one.
     - Send `session.update` only if `not ws.session_initialized` (then set `ws.session_initialized = True`).
     - If sending `session.update` / `input_audio_buffer.append` / `input_audio_buffer.commit` on a reused WS raises `OSError`/`ConnectionError`, close that stale WS, connect a fresh one once, send `session.update`, and retry `append` + `commit`.
     - Receive loop (`deadline = time.monotonic() + float(timeout)`):
       - Recognized completion types (`_FINAL_EVENT_TYPES`):
         `"conversation.item.input_audio_transcription.completed"`, `"transcript.final"`, `"response.audio_transcript.done"`, `"transcription.completed"`, `"transcription.done"`, `"transcript.done"`, `"response.done"`, or `bool(msg.get("final") or msg.get("is_final"))`, or `(kind.endswith((".completed", ".done")) and "partial" not in kind and "delta" not in kind)`.
       - Fix `delta` dict extraction: if `isinstance(msg.get("delta"), dict)`, read `delta.get("text") or delta.get("transcript") or ""`.
       - If `"partial" in kind or kind.endswith(".delta")`: call `on_partial(text)` if `text`, update `last_partial = text`, continue.
       - Else if `text`: set `final = text`; if `kind` matches completion -> set `completed = True` and `break` immediately!
       - On `status == "closed"`: set `ws_closed = True`; `break` immediately (**never discard `final`**!).
       - On `status == "timeout"`: if `final` is already non-empty (from an unrecognized non-partial event that stopped sending), `break` cleanly instead of burning remaining timeout!
     - On `except Exception`: if `final` was already collected, still return `final`; only treat as transport failure if `not final` and error occurred before clean close/result.
     - In `finally`: if `completed and not ws_closed and ws.is_alive()`, return `ws` to `_ws_pool` (closing any displaced entry); otherwise `ws.close()`.
     - Also clear `_ws_pool` on `invalidate_model_probe_cache("stt")` or add `close_realtime_ws_pool()` called from `TchikoVoiceEngine.stop_live()`.
4. **Cache `sherpa_onnx` Recognizer**:
   - Module-level `_sherpa_lock = threading.Lock()` and `_sherpa_recognizers: Dict[Tuple[int, str], Tuple[Any, threading.Lock]] = {}`.
   - In `transcribe_sherpa_onnx`: look up `(id(factory), model_dir)` under `_sherpa_lock`, instantiate `factory(model_dir)` once if missing, and run `decode(wav_bytes)` under the recognizer's `threading.Lock`.

---

### 2.3 `tchiko/gemini_speech.py`
**Problems**:
1. `_post_json` (`line 174`) opens a fresh TLS connection via `urllib.request.urlopen` on every STT/TTS call.

**Exact Changes**:
- Capture `_ORIG_URLOPEN = urllib.request.urlopen`.
- Import `pooled_urlopen` from `.model_probe_cache`.
- Replace `urllib.request.urlopen(req, timeout=timeout)` at `line 174` with `pooled_urlopen(req, timeout=timeout, urlopen_fn=urllib.request.urlopen, orig_urlopen=_ORIG_URLOPEN)`.
- Keeps 100% compatibility with `tests/test_gemini_speech.py` (`patch("urllib.request.urlopen")`) and `tests/test_live_direct_action.py` (`patch("tchiko.gemini_speech.urllib.request.urlopen")`), while reusing keep-alive HTTPS connections in production.

---

### 2.4 `tchiko/tts_runtime.py`
**Problems**:
1. `probe_tts_models` (`109-116`) and `pick_tts_target` (`119-154`) perform zero caching and zero negative-probe backoff (4 HTTP calls per TTS synthesis against 2 offline URLs).
2. `probe_tts_models`, `pick_tts_target` (`/health`), and `_post_json` use unpooled `urllib.request.urlopen`.

**Exact Changes**:
1. Capture `_ORIG_URLOPEN = urllib.request.urlopen` and use `pooled_urlopen` in `probe_tts_models`, `pick_tts_target` (`/health`), and `_post_json`.
2. Wire `probe_tts_models(base_url: str, timeout: float = 0.8, *, use_cache: bool = True) -> List[str]` into `model_probe_cache` with `kind="tts"`:
   - If `use_cache`: check `is_probe_in_backoff("tts", base_url)` -> `[]`, then `get_cached_models("tts", base_url)` -> return cached list.
   - On `GET /v1/models` success with non-empty `ids`: `store_cached_models("tts", base_url, ids)` and return `ids`.
   - On `urllib.error.HTTPError` (e.g. 404 on CosyVoice servers that only expose `/health`): return `[]` without immediate backoff so `pick_tts_target` can still check `/health`.
   - On transport/connection/timeout error (`OSError`, `TimeoutError`, `urllib.error.URLError` excluding `HTTPError`): `store_probe_failure("tts", base_url, cooldown_sec=10.0)` and return `[]`.
3. Wire `pick_tts_target` into `model_probe_cache`:
   - For each `base` in `tts_base_urls(config_data)`:
     - If `is_probe_in_backoff("tts", base)`: `continue` (skips BOTH `/v1/models` and `/health`).
     - Call `ids = probe_tts_models(base)` (returns cached or live models; if transport failed, `is_probe_in_backoff("tts", base)` is now True!).
     - If `ids`: select `single` / `override` / `pick_first_matching(ids, hints)` as before.
     - Else if `not is_probe_in_backoff("tts", base)`:
       - Check `get_cached_models("tts_health", base)`: if present, return `(base, override or default_model)` with zero HTTP!
       - Else `GET /health` (`timeout=0.4` via `pooled_urlopen`): if `200 <= resp.status < 500`, `store_cached_models("tts_health", base, ["ok"])` and return `(base, override or default_model)`; on failure, `store_probe_failure("tts", base, cooldown_sec=10.0)`.
4. In `synthesize_clone_wav`: if all 3 POST paths fail (no valid audio returned) and none returned HTTP 200, mark `store_probe_failure("tts", base, cooldown_sec=8.0)` if a transport error occurred.

---

### 2.5 `tchiko/silero_vad.py`
**Problems**:
1. `_infer_onnx` (`116-147`) calls `_pcm16_to_floats(pcm)` (`struct.unpack` + Python list comprehension + `np.array(...)`), calls `session.get_inputs()` on every 20ms frame, and allocates `np.array(self.sample_rate)` and `np.zeros(SILERO_WINDOW)` on every frame.

**Exact Changes**:
1. Keep `_pcm16_to_floats(pcm: bytes) -> List[float]` intact for any external callers/tests.
2. In `_try_load_onnx`:
   - Import `numpy as np` once on load (still lazy — only when ONNX model exists, preserving `OPENBLAS_NUM_THREADS=1` startup order) and store `self._np = np`.
   - Cache `self._input_names = {i.name for i in self._session.get_inputs()}`.
   - Pre-allocate `self._sr_arr = np.array(self.sample_rate, dtype=np.int64)`, `self._pad_buf = np.zeros((1, SILERO_WINDOW), dtype=np.float32)`, and `self._init_state = np.zeros((2, 1, 128), dtype=np.float32)`.
3. In `_infer_onnx(self, pcm: bytes) -> float`:
   - Use `np.frombuffer(pcm, dtype="<i2", count=n)` (`n = min(len(pcm) // 2, SILERO_WINDOW)`):
     ```python
     n = min(len(pcm) // 2, SILERO_WINDOW)
     if n <= 0:
         return 0.0
     np = self._np
     buf = self._pad_buf
     buf.fill(0.0)
     raw = np.frombuffer(pcm, dtype="<i2", count=n)
     np.multiply(raw, np.float32(1.0 / 32768.0), out=buf[0, :n], casting="unsafe")
     ```
   - Reuse cached `self._input_names`, `self._sr_arr`, and `self._init_state`.

---

### 2.6 `tchiko/voice_engine.py`
**Problems**:
1. `_find_vllm_models()` (`1168-1189`) bypasses `model_probe_cache`, using an instance-local 15s cache with no negative-probe backoff.
2. Fast HTTP calls (`_find_vllm_models`, `_post_transcription`, `_transcribe_via_vllm_chat_audio`, `_synthesize_via_vllm_omni`, `_quick_llm_humanize`, `stream_casual_reply`, `synthesize_wav` Ollama fallback, `_warm_up_model` Ollama keep-alive) use unpooled `urllib.request.urlopen`. (Keep `stream_pcm_chunks`'s `self._active_http_conn = http.client.HTTPConnection(...)` intact for `<15ms` barge-in close!)
3. `UtteranceTurnCoalescer` holds unmatched Live Mode commands for `250–850 ms` (`650–1550 ms` default), and `_INCOMPLETE_TAIL_RE` (`248-254`) false-positives on `"turn dark mode on"`, `"what port is nginx running on"`, `"open firefox please"`, etc.
4. `SileroVAD` is instantiated with default `min_silence_ms=400` (`1298`), misaligned with `_adaptive_silence_chunks` (`1446-1456`) and `1621-1626` (`1.35x` long-utterance cutoff gets prematurely clamped to `400ms`).
5. `_listen_loop` (`1599-1602`) requires `rms < threshold * 0.70` and resets `silence_chunks = 0` on a single noisy/pop frame.
6. `_listen_loop` (`1645-1653`) silently drops concurrent utterances when `_stt_sem` is busy (`acquire(blocking=False)`), which can also leave `_turn_coalescer._user_speaking = True`.

**Exact Changes**:
1. **HTTP Keep-Alive Pooling**:
   - Capture `_ORIG_URLOPEN = urllib.request.urlopen`.
   - Use `pooled_urlopen(..., urlopen_fn=urllib.request.urlopen, orig_urlopen=_ORIG_URLOPEN)` in `_find_vllm_models`, `_post_transcription`, `_transcribe_via_vllm_chat_audio`, `_synthesize_via_vllm_omni`, `_quick_llm_humanize`, `stream_casual_reply`, `synthesize_wav`, and `_warm_up_model`.
   - Preserve `self._active_http_conn = http.client.HTTPConnection(...)` in `stream_pcm_chunks` (`line 2235`).
2. **Wire `_find_vllm_models()` into `model_probe_cache` (`kind="llm"`)**:
   - Import `get_cached_models`, `store_cached_models` alongside existing imports from `.model_probe_cache` (`line 54`).
   - In `_find_vllm_models()`:
     ```python
     api_key = vllm_api_key(self.config.data)
     headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
     for base_url in vllm_base_urls(self.config.data):
         if is_probe_in_backoff("llm", base_url):
             continue
         cached = get_cached_models("llm", base_url)
         if cached is not None:
             return base_url, cached
         try:
             req = urllib.request.Request(f"{base_url}/v1/models", headers=headers, method="GET")
             with pooled_urlopen(req, timeout=1.0, urlopen_fn=urllib.request.urlopen, orig_urlopen=_ORIG_URLOPEN) as resp:
                 data = json.loads(resp.read().decode("utf-8", errors="replace"))
                 ids = [str(m.get("id", "")).strip() for m in (data.get("data") or []) if m.get("id")]
             if ids:
                 store_cached_models("llm", base_url, ids)
                 return base_url, ids
             store_probe_failure("llm", base_url, cooldown_sec=6.0)
         except Exception:
             store_probe_failure("llm", base_url, cooldown_sec=10.0)
     return None
     ```
   - Also record `store_probe_failure("llm", v_url, cooldown_sec=10.0)` on transport error in `stream_casual_reply` (`line 2647`).
3. **Direct-Execute Coalescing (`set_direct_execute_mode`) & `_INCOMPLETE_TAIL_RE` Fix**:
   - Add `self._direct_execute_mode: Optional[bool] = None` in `TchikoVoiceEngine.__init__`.
   - Add public method `set_direct_execute_mode(self, enabled: bool) -> None`: sets `self._direct_execute_mode = bool(enabled)`.
   - Add helper `_is_direct_execute_mode(self) -> bool`:
     - If `self._direct_execute_mode is not None`: return `self._direct_execute_mode`.
     - Else check `live_cfg = self.config.data.get("live_mode") or {}`; return `bool(live_cfg.get("direct_execute", True))` (default `True`, matching R3 & `PROJECT.md:66, 71-73`).
   - Fix `_INCOMPLETE_TAIL_RE` & `is_utterance_incomplete(text)`:
     - Remove `"please"` from `_INCOMPLETE_TAIL_RE` (keep single-word `"please"` check at `line 343` so `"please"` alone waits, while `"check disk space please"` does not).
     - Remove unconditional `on|in|at` (or guard preposition tails `to|for|with|from|into|about|on|in|at|of` so they do NOT fire on phrasal verbs like `turn/switch/power/toggle/put/keep/log/sign/plug/zoom ... on/in/out/off/up/down` or WH-questions starting with `what/which/who/where/how ...`):
       - Add `_COMPLETE_PHRASAL_TAIL_RE = re.compile(r"\b(?:turn|switch|power|toggle|put|keep|leave|log|sign|plug|zoom|cut|copy|paste)\b.*\b(?:on|in|off|out|up|down)\s*$", re.IGNORECASE)`
       - Add `_WH_QUESTION_PREP_RE = re.compile(r"^(?:what|which|who|where|how)\b.*\b(?:on|in|at|to|for|with|from|about|of)\s*$", re.IGNORECASE)`
       - In `is_utterance_incomplete(text)`: if `_INCOMPLETE_TAIL_RE.search(probe)` matches only on a trailing preposition/particle (`on|in|at|to|for|with|from|about|of`) AND (`_COMPLETE_PHRASAL_TAIL_RE.search(probe)` or `_WH_QUESTION_PREP_RE.search(probe)`), return `False`!
       - Verified cases:
         - `"turn dark mode on"` -> `False`
         - `"what port is nginx running on"` -> `False`
         - `"log me in"` -> `False`
         - `"open firefox and"` -> `True` (`and` still incomplete)
         - `"can you check"` -> `True` (`can you check` still incomplete)
         - `"install docker on"` -> `True` (not phrasal `turn...on`, not WH-question)
         - `"Hey Tchiko"` -> `True` (`is_bare_wake_phrase`)
   - In `_handle_captured_pcm` (`lines 1908-1914`):
     ```python
     self._turn_coalescer.add_segment(text, finished_gen, finished_session)
     pending = self._turn_coalescer.pending_text
     if pending and (
         (self._is_direct_execute_mode() and not is_utterance_incomplete(pending))
         or is_complete_actionable_live_transcript(pending)
     ):
         self._turn_coalescer.flush_now()
     ```
     Result: completed Live Mode utterances flush in **`0 ms`** instead of `250-850 ms`, while `wake_word_only` bare-wake holds (`line 1872`) and genuine incomplete fragments (`"open firefox and"`) still wait! Note `is_complete_actionable_live_transcript("how are you")` remains `False` so `test_live_mode_speed.py:44` stays green.
4. **Silero / Adaptive Silence Cutoff Alignment & Ambient-Noise Reset Resistance**:
   - In `_ensure_silero()` (`lines 1294-1300`): initialize `SileroVAD(min_silence_ms=max(250, min(1800, int(self._voice_cfg().get("silence_cutoff_ms") or 520))))`.
   - In `_listen_loop` (`lines 1594-1626`):
     - Track `resume_hits = 0` inside `in_speech` (reset on onset and barge-in).
     - Silence detection:
       ```python
       silero = self._ensure_silero()
       is_onnx = getattr(silero, "backend", "") == "silero-onnx"
       voice_energy = is_voice_like_frame(rms, zcr, threshold)
       is_silence_frame = (not still_speech) and (
           (not voice_energy) if is_onnx else (rms < threshold * 0.85)
       )
       if is_silence_frame:
           silence_chunks += 1
           resume_hits = 0
       else:
           if silence_chunks > 0:
               resume_hits += 1
               if resume_hits >= 2 or (still_speech and voice_energy):
                   silence_chunks = 0
                   resume_hits = 0
           else:
               resume_hits = 0
       ```
       Wait: notice how clean that is:
       - Steady ambient hum (`not still_speech` and `not voice_energy`) never stalls Silero ONNX silence counting.
       - A single 20ms click/pop (`resume_hits == 1`) does NOT wipe accumulated `silence_chunks`.
       - Genuine resumed speech (`resume_hits >= 2` or strong `still_speech and voice_energy`) immediately resets `silence_chunks = 0`.
     - Cutoff alignment:
       ```python
       active_chunks = max(0, speech_chunks - silence_chunks)
       max_sil = self._adaptive_silence_chunks(active_chunks)
       target_sil_ms = max_sil * self.CHUNK_MS
       silero.min_silence_ms = target_sil_ms
       sil_ms = silence_chunks * self.CHUNK_MS
       if silero.end_of_turn(sil_ms) and active_chunks >= min_speech_chunks:
           silence_chunks = max(silence_chunks, max_sil)
       ```
       Now `silero.min_silence_ms` and `_adaptive_silence_chunks` are 100% aligned (`240-340 ms` for short commands when `silence_cutoff_ms=250/350`, `1.35x` for >4.5s speech without being prematurely cut at `400 ms`).
5. **Queue / Coalesce Concurrent Utterances Instead of Dropping When `_stt_sem` Is Busy**:
   - Add `self._stt_queue: Deque[Tuple[bytes, float, int, int]] = collections.deque()` and `self._stt_queue_lock = threading.Lock()` in `TchikoVoiceEngine.__init__`.
   - In `_listen_loop` (`lines 1644-1654`):
     - Under `self._stt_queue_lock`:
       - If `self._stt_sem.acquire(blocking=False)`: spawn `tchiko-stt` thread with `(captured, trim_thresh, finished_gen, finished_session)`.
       - Else:
         - If `len(self._stt_queue) >= 4`: coalesce the newest queued item with `captured` (`prev_pcm, prev_thresh, _, _ = self._stt_queue.pop(); captured = prev_pcm + captured; trim_thresh = min(prev_thresh, trim_thresh)`) so no speech is silently discarded.
         - Append `(captured, trim_thresh, finished_gen, finished_session)` to `self._stt_queue`.
   - In `_run_stt_worker(self, pcm_bytes: Optional[bytes] = None, trim_thresh: float = 220.0, utterance_gen: int = 0, session: Optional[int] = None) -> None`:
     - Keeps exact existing positional/keyword signature so `tests/test_voice_engine.py:498` continues to work unchanged!
     - Process initial `(pcm_bytes, trim_thresh, utterance_gen, session)` if `pcm_bytes is not None`, then loop:
       ```python
       while True:
           with self._stt_queue_lock:
               if not self._stt_queue:
                   self._stt_sem.release()
                   break
               next_item = self._stt_queue.popleft()
           self._handle_captured_pcm(
               next_item[0],
               trim_thresh=next_item[1],
               utterance_gen=next_item[2],
               session=next_item[3],
           )
       ```
     - Note: in `try/finally`, ensure `_stt_sem.release()` is guaranteed even if `_handle_captured_pcm` raises an unexpected exception!
   - Clear `self._stt_queue` in `invalidate_live_session()` and `stop_live()` (and call `close_realtime_ws_pool()` in `stop_live()`).

---

### 2.7 `tests/test_voice_engine.py` & `tests/test_gemini_speech.py`
**Problems**:
1. `tests/test_voice_engine.py` never clears `model_probe_cache`, causing `test_scheduled_partial_keeps_the_generation_of_its_audio` to fail in-suite after `test_live_lfm3_audio_tts_stt_and_humanized_flow` probes offline `:8002/:8001/:8099/:8000`.
2. `tests/test_gemini_speech.py` does not reset `gemini_speech` circuit-breaker backoff in `setUp`/`tearDown`.

**Exact Changes**:
1. In `tests/test_voice_engine.py`:
   - Import `invalidate_model_probe_cache` from `tchiko.model_probe_cache`.
   - Call `invalidate_model_probe_cache()` in `TestVoiceEngineUnit.setUp` and `tearDown`.
   - Add `setUp` and `tearDown` calling `invalidate_model_probe_cache()` to `TestUtteranceGenerationHooks`.
   - Add new unit tests covering:
     - `set_direct_execute_mode(True)` 0ms flush for unmatched commands (`"tell me why the server is slow"`), `"turn dark mode on"`, `"what port is nginx running on"`, while `"open firefox and"` and bare wake phrases still wait.
     - `UtteranceTurnCoalescer` & `_stt_sem` busy queuing (second utterance is queued and transcribed rather than silently dropped).
     - `streaming_stt.transcribe_realtime` clean close (`0x8`), TCP EOF, and unrecognized completion event (never burns full timeout, never discards `final`, reuses persistent WS).
     - `streaming_stt.transcribe_live` failure preserves other healthy cached endpoints and backed-off endpoints (no blanket `invalidate_model_probe_cache("stt")`).
     - `TchikoVoiceEngine._find_vllm_models()` and `tts_runtime.probe_tts_models()`/`pick_tts_target()` reuse `model_probe_cache` and honor negative backoff.
     - `SileroVAD` ONNX path produces identical probabilities to reference float conversion on real PCM frames.
2. In `tests/test_gemini_speech.py`:
   - Import `reset_gemini_speech_backoff` from `tchiko.gemini_speech` and call it in `TestGeminiSpeechGate.setUp` and `tearDown`.

---

## 3. Interface Contract Verification (M1 ↔ M2 / M3)
- `TchikoVoiceEngine.set_direct_execute_mode(enabled: bool) -> None`: exposed for M3 (`main.py` / `remote/service.py`) and backed by `config.data["live_mode"]["direct_execute"]` (default `True`).
- `TchikoVoiceEngine._invoke_transcript_callback` / `on_transcript` / `on_partial_transcript` / `on_speech_onset` / `invalidate_live_session` / `stop_live`: all signatures and session/generation semantics preserved.
- `streaming_stt.transcribe_live`, `probe_models`, `pick_stt_target`, `has_live_stt_candidate`, `should_probe_partial`: all signatures preserved.
- `tts_runtime.probe_tts_models`, `pick_tts_target`, `synthesize_clone_wav`: backward-compatible signatures (`use_cache: bool = True` keyword-only).
- `silero_vad.SileroVAD`: `speech_prob`, `is_speech`, `end_of_turn`, `BargeInDetector` signatures preserved.
