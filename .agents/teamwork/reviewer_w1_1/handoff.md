# Reviewer 1 Handoff Report — Wave 1 (Milestone M1 + E2E F1–F6)

**Status:** Complete  
**Agent:** Reviewer Wave 1 #1 (`reviewer_w1_1`)  
**Timestamp:** `2026-12-26T08:39:38Z`  
**Verdict:** `REQUEST_CHANGES`

---

## 1. Observation

### 1.1 Independent Build, Integrity & Test Verification
1. `antigravity.yaml` SHA-256:
   - Command: `.venv/bin/python -c "import hashlib; print(hashlib.sha256(open('antigravity.yaml','rb').read()).hexdigest())"`
   - Output: `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2` (unchanged).
2. `py_compile` on all 8 M1 files:
   - Command: `.venv/bin/python -m py_compile tchiko/model_probe_cache.py tchiko/streaming_stt.py tchiko/gemini_speech.py tchiko/tts_runtime.py tchiko/silero_vad.py tchiko/voice_engine.py tests/test_voice_engine.py tests/test_gemini_speech.py`
   - Output: `PY_COMPILE_OK` (exit 0).
3. Unit/Integration suite:
   - Command: `.venv/bin/python -m pytest -v tests/test_voice_engine.py tests/test_gemini_speech.py tests/test_live_mode_speed.py tests/test_optional_backends_degrade.py`
   - Result: `85 passed in 10.67s` (exit 0).
4. E2E Tier 1 (F1–F6):
   - Command: `.venv/bin/python -m pytest -v tests/e2e_live/test_tier1_features.py -k "f01 or f02 or f03 or f04 or f05 or f06"`
   - Result: `36 passed, 60 deselected in 7.82s` (exit 0).
5. E2E Tier 2 (F1–F6):
   - Command: `.venv/bin/python -m pytest -v tests/e2e_live/test_tier2_boundaries.py -k "f01 or f02 or f03 or f04 or f05 or f06"`
   - Result: `1 failed, 35 passed, 60 deselected in 4.57s` (exit 1).
   - Failing test: `tests/e2e_live/test_tier2_boundaries.py::test_t2_f03_02_realtime_ws_breaks_immediately_on_clean_close_after_partial`:
     ```
     >       assert res == "open"
     E       AssertionError: assert None == 'open'
     tests/e2e_live/test_tier2_boundaries.py:317: AssertionError
     ```
   - Note: `tests/e2e_live/test_tier3_pairwise.py` and `test_tier4_scenarios.py` have no standalone `f01..f06`-named tests (`30 deselected`).
6. Preservation of uncommitted baseline (`git diff HEAD`, `config.py`, `PROJECT.md`):
   - `config.py` preserves `OPENBLAS_NUM_THREADS=1` (`line 28`) and `TCHIKO_LIVE_GEMINI_SPEECH="0"` (`line 19`).
   - `tchiko/silero_vad.py:99-102` preserves `intra_op_num_threads = 1`, `inter_op_num_threads = 1`, `session.intra_op.allow_spinning = "0"`, and `_pcm16_to_floats` (`lines 31-36`).
   - `tchiko/gemini_speech.py` preserves `_speech_path_cache` mtime caching and `_FAILURE_COOLDOWN_SEC = 15.0` / `_AUTH_FAILURE_COOLDOWN_SEC = 60.0`.
   - `tchiko/voice_engine.py` preserves `detect_instant_voice_control`, `matched_live_desktop_command`, `BargeInDetector`, `_is_self_echo`, `EarlyStartController` hooks, and implements `set_direct_execute_mode` (`lines 1153-1161`).
   - No integrity violations (no hardcoded outputs, dummy facades, or fabricated logs).

### 1.2 Root Cause of `T2-F03-02` (`tchiko/streaming_stt.py:713-723`)
- Spec `.agents/teamwork/spec_miner_e2e/e2e_spec.md:285`:
  `Mock WS sends partial "open" then closes (0x8) without completed frame | transcribe_realtime() breaks immediately on EOF/close (does NOT spin for full 12s timeout) and returns "open".`
- In `tests/e2e_live/conftest.py:364-388`, `MockSttTtsServer` sends:
  - `{"type": "conversation.item.input_audio_transcription.partial", "transcript": "open"}`
  - Close frame `0x8` (`realtime_final = None`, `realtime_close_after_partials = True`).
- In `HEAD` (`git show HEAD:tchiko/streaming_stt.py`), `transcribe_realtime()` recorded `if text and not final: final = text` even for `"partial" in kind`.
- In M1 `tchiko/streaming_stt.py:713-720`:
  ```python
            if "partial" in kind or kind.endswith(".delta"):
                if on_partial is not None:
                    on_partial(text)
                continue
            final = text
  ```
  Because line 716 executes `continue` without storing `last_partial = text`, when the server sends `0x8` (`status == "closed"`, `got_any_msg == True`), `final` is still `""` and `_transcribe_realtime_with_status` returns `(None, False)`.

### 1.3 Empirical Adversarial Probe of `_PooledHTTPResponse` (`tchiko/model_probe_cache.py:120-130`)
- `pooled_urlopen()` (`tchiko/model_probe_cache.py:213-216`) translates `urllib3.exceptions.TimeoutError -> TimeoutError` and `(urllib3.exceptions.HTTPError, OSError) -> urllib.error.URLError`.
- However, `_PooledHTTPResponse.read()` (`lines 120-124`), `readline()` (`lines 126-127`), and `__iter__()` (`lines 129-130`) delegate straight to `self._resp` without translating `urllib3` exceptions.
- Verified in `.venv/bin/python`: `urllib3.exceptions.ReadTimeoutError.__mro__` does NOT inherit from builtin `TimeoutError`, `OSError`, or `urllib.error.URLError`, and `urllib3.exceptions.ProtocolError.__mro__` does NOT inherit from `OSError` or `urllib.error.URLError`.
- Empirical reproduction against a local HTTP server that sends `200 OK` headers (`Content-Length: 100`), writes `{"output_text":`, and stalls >50ms:
  - `gemini_speech._post_json(..., timeout=0.05)` (`tchiko/gemini_speech.py:177-187`) catches only `(urllib.error.URLError, TimeoutError, OSError)` and **crashes with uncaught**:
    `UNCAUGHT: <class 'urllib3.exceptions.ReadTimeoutError'> HTTPConnectionPool(...): Read timed out.`

---

## 2. Quality Review & Adversarial Challenge Report

### Review Summary
**Verdict**: `REQUEST_CHANGES`

### Findings

#### [Major] Finding 1 — `transcribe_realtime()` drops partial transcripts on clean WS close (`T2-F03-02` M1 bug)
- **What**: `_transcribe_realtime_with_status()` discards received `partial` / `.delta` transcripts when the WebSocket closes (`0x8` / EOF) or times out without a separate final/completed frame.
- **Where**: `tchiko/streaming_stt.py:713-723`
- **Why**: Breaks `T2-F03-02` (`assert None == 'open'`) and violates the `e2e_spec.md` `T2-F03-02` contract (and regresses `HEAD` behavior where partial text was retained when no final frame arrived). It is an **M1 implementation bug**, not an E2E test bug.
- **Suggestion**: Track `last_partial = ""` in `_transcribe_realtime_with_status()` (update `last_partial = text` on `"partial" in kind`, and accumulate/fallback cleanly for `.delta` if needed) and return `(final or last_partial or None), transport_failed` while keeping `completed = False` (so closed/incomplete sockets are not returned to `_ws_pool`).

#### [Major] Finding 2 — `_PooledHTTPResponse` leaks raw `urllib3.exceptions.*` during body reads
- **What**: `_PooledHTTPResponse.read()`, `readline()`, and `__iter__()` do not translate `urllib3.exceptions.TimeoutError` / `HTTPError` to stdlib `TimeoutError` / `urllib.error.URLError`.
- **Where**: `tchiko/model_probe_cache.py:120-130` (impacting `tchiko/gemini_speech.py:183-187`)
- **Why**: Confirmed by reproduction: a mid-body read timeout or protocol drop after `200 OK` raises an uncaught `urllib3.exceptions.ReadTimeoutError` / `ProtocolError` out of `gemini_speech._post_json()`, bypassing `except (urllib.error.URLError, TimeoutError, OSError)` and failing to trip the Gemini circuit breaker.
- **Suggestion**: Wrap `read()`, `readline()`, and `__iter__()` in `_PooledHTTPResponse` with the same exception translation as `pooled_urlopen()` (`lines 213-216`), closing the underlying response on error so half-read sockets never return to the pool.

#### [Minor] Finding 3 — Reused `_MiniWebSocket` retains `0.05s–0.25s` `recv_event` socket timeout on send
- **What**: `_checkout_ws()` updates `pooled.timeout = timeout` without resetting `pooled._sock.settimeout(timeout)`.
- **Where**: `tchiko/streaming_stt.py:585-588` (caused by `line 452` `sock.settimeout(rem)` leaving `rem <= 0.25s`)
- **Why**: On a reused WS connection, `_send_turn()` (`sock.sendall(...)`) executes with the prior `slice_timeout` (`<= 0.25s`) instead of `timeout` (`12.0s`), risking spurious send timeouts on large WAV payloads over slower links.
- **Suggestion**: Call `if pooled._sock is not None: pooled._sock.settimeout(timeout)` inside `_checkout_ws()`.

#### [Minor] Finding 4 — `transcribe_sherpa_onnx` cache key uses `id(factory)` on bound `@classmethod`
- **What**: `cache_key = (id(factory), model_dir)` uses the `id()` of `getattr(OfflineRecognizer, "from_transducer")`.
- **Where**: `tchiko/streaming_stt.py:156`
- **Why**: Bound `@classmethod` attributes allocate transient method objects whose `id()` can differ when another reference exists or be reused after GC in tests with fake `sherpa_onnx` classes.
- **Suggestion**: Key on `(id(recognizer_cls), model_dir)`.

#### [Minor] Finding 5 — `_WH_QUESTION_PREP_RE` treats `"what is the status of"` as complete
- **What**: `_WH_QUESTION_PREP_RE` includes `of` at the end (`r"^(?:what|which|who|where|how)\b.*\b(?:on|in|at|to|for|with|from|about|of)\s*$"`).
- **Where**: `tchiko/voice_engine.py:270-273`
- **Why**: While `"what port is nginx running on"` is complete, `"what is the status of"` or `"what is the path of"` is usually an incomplete pause that will flush prematurely at `0ms` in direct-execute mode.
- **Suggestion**: Consider excluding `"of"` from `_WH_QUESTION_PREP_RE` unless preceded by a valid stranded-preposition pattern, or accept as a minor heuristic tradeoff.

### Verified Claims (from `worker_m1/handoff.md`)
- `antigravity.yaml` unchanged (`57f14a94...`) -> verified via `sha256sum` / `hashlib` -> **PASS**
- `py_compile` on all 8 M1 files -> verified directly -> **PASS**
- 4-suite pytest (`test_voice_engine.py`, `test_gemini_speech.py`, `test_live_mode_speed.py`, `test_optional_backends_degrade.py`) -> verified (`85 passed`) -> **PASS**
- `UtteranceTurnCoalescer` 0ms flush in `direct_execute` mode while holding incomplete tails (`and`, `on`) & bare wake phrases -> verified via `test_direct_execute_mode_flushes_unmatched_and_phrasal_commands_immediately` + code inspection -> **PASS**
- `SileroVAD` single-thread non-spinning ONNX options + zero-copy NumPy parity -> verified via `test_t1_f01_02` + `test_silero_vad_zero_copy_onnx_matches_reference_floats` -> **PASS**
- HTTP keep-alive socket reuse (`tcp_accepts=1`) & `urllib3` line iteration for SSE -> verified via `test_http_keepalive_reuse_for_transcribe_wav_vllm` + `urllib3.HTTPResponse.__iter__` inspection -> **PASS**
- `model_probe_cache` targeted failure backoff (`"stt"`, `"llm"`, `"tts"`, `"tts_health"`) -> verified via `test_transcribe_live_preserves_other_endpoints_and_fails_over`, `test_vllm_and_tts_probes_share_model_probe_cache_and_backoff`, `test_t1_f03_04`, `test_t1_f03_05`, `test_t2_f03_04` -> **PASS**
- `T2-F03-02` compatibility -> verified against `tests/e2e_live/test_tier2_boundaries.py:303-318` -> **FAIL (M1 bug)**
- `_PooledHTTPResponse` body-read exception wrapping -> verified empirically against stalled HTTP mock -> **FAIL**

### Coverage Gaps
- Live hardware mic capture (`pw-record`/`arecord`) and external GPU STT/TTS servers (`:8002`, `:8003`, `:50000`) — risk level: **low** (mocked locally; expected environment boundary).

---

## 3. Logic Chain
1. Observation 1.1.5 + 1.2 show `T2-F03-02` fails (`None != 'open'`) because `tchiko/streaming_stt.py:713-716` skips saving partial text (`continue`) before a clean `0x8` close frame, whereas `e2e_spec.md` (`T2-F03-02`) and prior `HEAD` behavior require returning `"open"` immediately on clean close after partial. Therefore `T2-F03-02` is an M1 bug.
2. Observation 1.3 shows `_PooledHTTPResponse.read()` leaks `urllib3.exceptions.ReadTimeoutError`, which is not a subclass of `(urllib.error.URLError, TimeoutError, OSError)`, causing `gemini_speech._post_json()` to raise an unhandled exception on mid-body timeouts instead of recording circuit-breaker failure and returning `None`.
3. Combining Findings 1 and 2, M1 cannot be approved until `tchiko/streaming_stt.py:713-723` and `tchiko/model_probe_cache.py:120-130` are fixed and re-verified.

---

## 4. Caveats
- External GPU vLLM/CosyVoice/Kokoro servers and real PipeWire audio hardware were not exercised; all network/audio checks used local in-process mock servers, fake recorders, and real `models/silero_vad.onnx` frames.
- `tests/test_live_upgrade.py` was not modified or re-run independently (its single environment-dependent `silero-onnx` vs `energy` failure was already documented in `worker_m1/handoff.md`).

---

## 5. Conclusion
**Verdict: `REQUEST_CHANGES`**

Milestone M1 delivers strong latency and caching improvements across VAD, coalescing, HTTP/WS pooling, and probe backoff, and preserves all uncommitted baseline improvements and `antigravity.yaml` integrity. However, two concrete M1 defects block approval:
1. **`tchiko/streaming_stt.py:713-723`** (`Major`): `transcribe_realtime()` drops partial transcripts on clean WS close (`0x8`) / EOF, causing `tests/e2e_live/test_tier2_boundaries.py::test_t2_f03_02_realtime_ws_breaks_immediately_on_clean_close_after_partial` to fail (`assert None == 'open'`).
2. **`tchiko/model_probe_cache.py:120-130`** (`Major`): `_PooledHTTPResponse.read()` / `readline()` / `__iter__()` fail to wrap `urllib3.exceptions.TimeoutError` / `HTTPError`, causing uncaught `ReadTimeoutError` in `tchiko/gemini_speech.py:183-187`.

---

## 6. Verification Method
After Worker M1 applies fixes to `tchiko/streaming_stt.py` and `tchiko/model_probe_cache.py`, re-verify in `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
```bash
sha256sum antigravity.yaml  # expect 57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2
.venv/bin/python -m py_compile tchiko/model_probe_cache.py tchiko/streaming_stt.py tchiko/gemini_speech.py tchiko/tts_runtime.py tchiko/silero_vad.py tchiko/voice_engine.py tests/test_voice_engine.py tests/test_gemini_speech.py
.venv/bin/python -m pytest -v tests/test_voice_engine.py tests/test_gemini_speech.py tests/test_live_mode_speed.py tests/test_optional_backends_degrade.py
.venv/bin/python -m pytest -v tests/e2e_live/test_tier1_features.py -k "f01 or f02 or f03 or f04 or f05 or f06"
.venv/bin/python -m pytest -v tests/e2e_live/test_tier2_boundaries.py -k "f01 or f02 or f03 or f04 or f05 or f06"
```
**Invalidation conditions:** Any failure in `T2-F03-02`, any uncaught `urllib3.exceptions.*` from `gemini_speech._post_json` on mid-body stall, or any mutation to `antigravity.yaml`.
