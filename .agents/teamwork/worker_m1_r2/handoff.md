# Worker M1 Remediation Handoff Report (`worker_m1_r2`)

**Status:** Complete  
**Agent:** Worker M1 Remediation (`worker_m1_r2`)  
**Timestamp:** `2026-12-26T08:44:52Z`  
**Handoff Type:** Hard

---

## 1. Observation

### 1.1 Changes Made (Strictly Within Exclusive Write Ownership)
1. **`tchiko/streaming_stt.py`**:
   - `transcribe_sherpa_onnx()` (line 156): changed `cache_key` from `(id(factory), model_dir)` to `(id(recognizer_cls), model_dir)` so bound `@classmethod` transient object IDs are not used as cache keys.
   - `_checkout_ws()` (lines 585–595): after `pooled.is_alive()`, reset socket timeout via `if pooled._sock is not None: pooled._sock.settimeout(timeout)` (wrapped in `try/except OSError` fallback to fresh connect) so reused WebSockets do not retain a prior `0.05s–0.25s` `recv_event` slice timeout during `_send_turn`.
   - `_extract_realtime_raw_text()` / `_extract_realtime_text()` (lines 610–621): split raw unstripped extraction (`_extract_realtime_raw_text`) from stripped extraction so `.delta` accumulation preserves boundary spaces (e.g. `"open " + "terminal"` -> `"open terminal"`).
   - `_transcribe_realtime_with_status()` (lines 649–755):
     - Added `last_partial = ""` and `delta_accum = ""`.
     - Evaluated `_is_final_realtime_event(kind, msg)` **before** `if not text: continue`, so `{"type": "response.done", "transcript": ""}` after `.delta` frames immediately sets `completed = True` and breaks.
     - Recorded `delta_accum += raw_text` for `kind.endswith(".delta")` and `last_partial = text` for `"partial" in kind`, invoking `on_partial(text)` when `text` is non-empty.
     - Computed `result = final or last_partial or delta_accum.strip()` and returned `(result or None), transport_failed`. When WS closes (`0x8` or TCP EOF) or times out after partial/delta frames without a final frame, `completed` remains `False` so the closed/incomplete socket is closed in `finally` and NOT returned to `_ws_pool`.
     - Set `transport_failed = True` when `not got_any_msg and not result`, so silent WebSocket timeouts with zero server frames trigger endpoint backoff/failover.
2. **`tchiko/model_probe_cache.py`**:
   - `_PooledHTTPResponse.read()`, `readline()`, and `__iter__()` (lines 120–169): wrapped all three body-reading entry points (with `for line in self._resp:` inside `try:` for `__iter__`) to translate `(TimeoutError, urllib3.exceptions.TimeoutError) -> TimeoutError` and `(urllib3.exceptions.HTTPError, OSError) -> urllib.error.URLError`, re-raising existing `urllib.error.URLError` without double-wrapping, and calling `self.close()` on error so half-read/timed-out sockets never leak raw `urllib3.exceptions.*` out of `gemini_speech._post_json()` or return to the keep-alive pool.
3. **`tchiko/voice_engine.py`**:
   - `_WH_QUESTION_PREP_RE` (lines 270–273): removed `how` and `of`, yielding `r"^(?:what|which|who|where)\b.*\b(?:on|in|at|to|for|with|from|about)\s*$"`.
   - `is_utterance_incomplete()` (line 357): stripped trailing `[.?!]+$` (when `not t.endswith("...")`) instead of only `\.$`, so `"install docker on?"` evaluates as incomplete (`True`) while `"what port is nginx running on?"` evaluates as complete (`False`).
   - `_run_stt_worker()` (lines 1833–1865): wrapped both the initial `_handle_captured_pcm` call and the per-item `_handle_captured_pcm` call inside the `while True:` drain loop in `try ... except Exception: _log.warning(..., exc_info=True)` so one failed utterance never strands subsequent items in `_stt_queue`, while still guaranteeing `_stt_sem.release()` in `finally:`.
4. **`tests/test_voice_engine.py`** (lines 1217–1535):
   - Added `test_realtime_ws_partial_close_delta_empty_done_silent_timeout_and_checkout_timeout`.
   - Added `test_sherpa_onnx_cache_key_distinguishes_recognizer_classes`.
   - Added `test_stt_worker_exception_does_not_strand_queued_utterances`.
   - Added `test_is_utterance_incomplete_tightened_wh_and_punctuation_rules`.
5. **`tests/test_gemini_speech.py`** (lines 104–180):
   - Added `test_pooled_http_response_translates_urllib3_body_errors_and_closes` (covering `ReadTimeoutError` & `ProtocolError` across `read`, `readline`, `__iter__`, and mid-stream `__iter__`).
   - Added `test_gemini_post_json_catches_mid_body_read_timeout_and_records_backoff` (using a real stalling local TCP server sending `200 OK` + partial JSON body).

### 1.2 Post-Final-Edit Verification Outputs
1. `py_compile`:
   - Command: `.venv/bin/python -m py_compile tchiko/streaming_stt.py tchiko/model_probe_cache.py tchiko/voice_engine.py tests/test_voice_engine.py tests/test_gemini_speech.py`
   - Result: exit `0`.
2. `antigravity.yaml` SHA-256:
   - Command: `sha256sum antigravity.yaml`
   - Output: `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml` (unchanged).
3. Unit & Integration Suites:
   - Command: `.venv/bin/pytest -v tests/test_voice_engine.py tests/test_gemini_speech.py tests/test_live_mode_speed.py tests/test_optional_backends_degrade.py`
   - Output: `91 passed in 12.93s` (exit `0`).
4. E2E Tier 1 & Tier 2 (F01–F06):
   - Command: `.venv/bin/pytest -v tests/e2e_live/test_tier1_features.py tests/e2e_live/test_tier2_boundaries.py -k "f01 or f02 or f03 or f04 or f05 or f06"`
   - Output: `72 passed, 120 deselected in 12.26s` (exit `0`, including `test_t2_f03_02_realtime_ws_breaks_immediately_on_clean_close_after_partial`).
5. Lint check (`ruff`):
   - Command: `/home/level-78/.local/bin/ruff check tchiko/streaming_stt.py tchiko/model_probe_cache.py tchiko/voice_engine.py tests/test_voice_engine.py tests/test_gemini_speech.py`
   - Result: 0 errors in any modified/added code; 2 pre-existing `F401` unused imports at `tests/test_voice_engine.py:1063` (`socketserver`) and `tests/test_voice_engine.py:1106` (`json`) left untouched per minimal-change discipline.

---

## 2. Logic Chain
1. Saving `last_partial` and raw-concatenated `delta_accum`, checking `_is_final_realtime_event(kind, msg)` prior to skipping empty `text`, and falling back to `final or last_partial or delta_accum.strip()` ensures both `partial`-then-`0x8`/EOF (`T2-F03-02`) and `.delta`-then-empty-`response.done` return the accumulated transcript immediately, while keeping `completed = False` on premature closes/timeouts so closed sockets never re-enter `_ws_pool`.
2. Setting `transport_failed = True` when `not got_any_msg and not result` ensures silent WebSocket timeouts trigger backoff/failover just like `0x8` closes, while empty `response.done` (`got_any_msg == True`) remains classified as healthy silence.
3. Resetting `pooled._sock.settimeout(timeout)` inside `_checkout_ws()` eliminates the `0.05s–0.25s` leftover slice timeout from prior `recv_event()` calls, and keying `transcribe_sherpa_onnx()` on `(id(recognizer_cls), model_dir)` avoids transient bound-method ID aliasing.
4. Wrapping `_PooledHTTPResponse.read()`, `readline()`, and `__iter__()` (including `iter(self._resp)` itself) translates `urllib3.exceptions.*` into `TimeoutError` / `urllib.error.URLError` and calls `self.close()`, allowing `gemini_speech._post_json()` to record failure backoff and return `None` on mid-body stalls without leaking `urllib3` exceptions.
5. Isolating per-utterance exceptions in `_run_stt_worker` drains all queued utterances instead of stranding them on a single error, and tightening `_WH_QUESTION_PREP_RE` + trailing `[.?!]+$` stripping in `is_utterance_incomplete()` resolves `"how do i install docker on"`, `"what is the status of"`, and `"install docker on?"` while preserving `"what port is nginx running on?"`.

---

## 3. Caveats
- Verification used local in-process mock HTTP/WS servers and fake `sherpa_onnx` modules; live external GPU STT/TTS servers and physical PipeWire mic hardware were not exercised.
- Two pre-existing `F401` unused imports (`tests/test_voice_engine.py:1063`, `1106`) were outside our change scope and left untouched.

---

## 4. Conclusion
All blocking and non-blocking findings from Reviewer W1 #1 and Challenger W1 #1 are fixed within Exclusive Write Ownership, covered by 6 new unit/integration tests, and verified green across `py_compile`, 91/91 unit/integration tests, and 72/72 Tier 1 + Tier 2 E2E F01–F06 tests with `antigravity.yaml` unmodified.

---

## 5. Verification Method
Run in `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
```bash
sha256sum antigravity.yaml
.venv/bin/python -m py_compile tchiko/streaming_stt.py tchiko/model_probe_cache.py tchiko/voice_engine.py tests/test_voice_engine.py tests/test_gemini_speech.py
.venv/bin/pytest -v tests/test_voice_engine.py tests/test_gemini_speech.py tests/test_live_mode_speed.py tests/test_optional_backends_degrade.py
.venv/bin/pytest -v tests/e2e_live/test_tier1_features.py tests/e2e_live/test_tier2_boundaries.py -k "f01 or f02 or f03 or f04 or f05 or f06"
```
**Invalidation conditions:** Any failure in `test_t2_f03_02_realtime_ws_breaks_immediately_on_clean_close_after_partial` or any of the 91 unit/integration / 72 E2E F01–F06 tests, any uncaught `urllib3.exceptions.*` from `gemini_speech._post_json()`, or any change to `antigravity.yaml` SHA-256 (`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).
