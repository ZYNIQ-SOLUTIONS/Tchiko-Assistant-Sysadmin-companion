# Challenger Wave 1 #1 Handoff Report — Empirical & Adversarial Verification of M1

**Agent:** Challenger W1 #1  
**Timestamp:** `2026-12-26T08:40:30Z`  
**Target:** Milestone M1 (`tchiko/model_probe_cache.py`, `tchiko/streaming_stt.py`, `tchiko/gemini_speech.py`, `tchiko/tts_runtime.py`, `tchiko/silero_vad.py`, `tchiko/voice_engine.py`, `tests/test_voice_engine.py`, `tests/test_gemini_speech.py`)  
**Verdict:** **`REQUEST_CHANGES`**

---

## 1. Observation

### 1.1 Regression & Boundary Suite Execution
1. `sha256sum antigravity.yaml` -> `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml` (untouched).
2. `.venv/bin/python -m py_compile tchiko/model_probe_cache.py tchiko/streaming_stt.py tchiko/gemini_speech.py tchiko/tts_runtime.py tchiko/silero_vad.py tchiko/voice_engine.py tests/test_voice_engine.py tests/test_gemini_speech.py` -> **exit 0**.
3. `.venv/bin/python -m pytest -v tests/test_voice_engine.py tests/test_gemini_speech.py tests/test_live_mode_speed.py tests/test_optional_backends_degrade.py` -> **`85 passed in 10.41s`**.
4. `.venv/bin/python -m pytest -v tests/e2e_live/test_tier2_boundaries.py -k "test_t2_f01 or test_t2_f02 or test_t2_f03 or test_t2_f04 or test_t2_f05 or test_t2_f06"` -> **`35 passed, 1 failed in 4.53s`**:
   - **FAIL**: `tests/e2e_live/test_tier2_boundaries.py::test_t2_f03_02_realtime_ws_breaks_immediately_on_clean_close_after_partial`
     ```
     >       assert res == "open"
     E       AssertionError: assert None == 'open'
     ```

### 1.2 Adversarial Harness Execution (`/tmp/challenge_m1.py` — `18 / 22 passed, 4 failed`)
Verbatim results from `.venv/bin/python /tmp/challenge_m1.py`:

- **WebSocket Pool & `transcribe_realtime` (`tchiko/streaming_stt.py`)**:
  - `[FAIL] WS T2-F03-02 partial-then-close: res=None, elapsed=0.049s`
  - `[FAIL] WS partial-then-EOF: res=None, elapsed=0.042s`
  - `[FAIL] WS silent timeout reports transport_failed=True: rt=None, ft=False`
  - `[FAIL] WS delta dict frames + empty response.done: partials=['open', 'terminal'], final=None`
  - `[PASS] WS stale pooled close retry: r1='turn-1-conn-1', r2='turn-3-conn-2', conns=2`
  - `[PASS] WS stale pooled + retry both fail: r1='turn-1', f1=False, r2=None, f2=True`
  - `[PASS] WS 8-thread concurrent calls: outs=['ok-1', 'ok-3', 'ok-2', 'ok-4', 'ok-5', 'ok-8', 'ok-6', 'ok-7'], pool_size=1`
  - `[PASS] WS unrecognized completion frame: res='run pytest', elapsed=0.293s`
  - `[PASS] WS delta dict in final frame: res='disk space'`

- **`pooled_urlopen` (`tchiko/model_probe_cache.py`)**:
  - `[PASS] pooled_urlopen 4xx/5xx HTTPError preservation: 400:{"error": "status-400"}; 401:{"error": "status-401"}; 404:{"error": "status-404"}; 500:{"error": "status-500"}; 503:{"error": "status-503"}`
  - `[PASS] pooled_urlopen SSE streaming + early break pool hygiene: lines=3, next={'idx': 'after-sse'}`
  - `[PASS] pooled_urlopen 16-thread 32 concurrent requests: matched=True, tcp_accepts=14`
  - `[PASS] pooled_urlopen mock.patch bypass: probe_models_patched_calls=1, direct_pooled_urlopen_without_fn_bypassed=False`

- **`UtteranceTurnCoalescer` & `is_utterance_incomplete` (`tchiko/voice_engine.py`)**:
  - `[PASS] Coalescer direct-execute 0ms flush cases: 'turn dark mode on'->n=1,3.23ms; 'what port is nginx running on'->n=1,0.22ms; 'turn dark mode on.'->n=1,0.21ms; 'what port is nginx running on?'->n=1,0.18ms; 'open firefox please'->n=1,0.32ms; 'tell me why the server is slow'->n=1,0.18ms`
  - `[PASS] Coalescer incomplete/wake hold cases: 'install docker on'->0; 'install docker on.'->0; 'install docker on?'->1; 'open firefox and'->0; 'check the logs for'->0; 'how do i install docker on'->1; 'Hey Tchiko'->0; 'tchiko'->0; 'please'->0; 'can you'->0`
  - `[PASS] Coalescer incomplete then completion flushes 0ms: mid_len=0, flushed='install docker on ubuntu', el=0.14ms`
  - `[PASS] Coalescer direct_execute=False holds unmatched: immediate_count=0`

- **`_stt_queue` & `_stt_sem` (`tchiko/voice_engine.py`)**:
  - `[PASS] _stt_queue FIFO concurrent queuing: q_while_busy=3, seen_gens=[1, 2, 3, 4], sem_ok=True`
  - `[PASS] _stt_queue overflow coalescing: q_len=4, processed=5, last=(b'555555555566666666667777777777', 193.0, 7, 1)`
  - `[PASS] _stt_sem exception release & queue drain check: sem_released=True, processed_after_boom=[], stranded_in_queue=1`

- **`SileroVAD` (`tchiko/silero_vad.py`)**:
  - `[PASS] SileroVAD NumPy parity & edge frames: backend=silero-onnx, float_exact=True, max_diff=0.0, onnx_max_prob_diff=0.00e+00, edges={'empty': 0.0, '1byte': 0.0, '3bytes': 0.02416, '100samples': 0.02158, '512samples': 0.02068, '1024samples': 0.02071}`

- **`model_probe_cache` (`tchiko/model_probe_cache.py`)**:
  - `[PASS] model_probe_cache partial failure isolation: p1_backoff_isolated=True`

---

## 2. Logic Chain

### Confirmed Bugs (Blocking)

1. **[HIGH] `transcribe_realtime` drops partial transcripts on clean WS close (`0x8`) or TCP EOF (`tchiko/streaming_stt.py:648-723`)**
   - Observation 1.1.4 & 1.2 show `T2-F03-02` fails (`assert None == 'open'`) and both `partial-then-close` and `partial-then-EOF` return `None`.
   - At `tchiko/streaming_stt.py:713-716`, frames matching `"partial" in kind or kind.endswith(".delta")` call `on_partial(text)` and `continue` without saving a `last_partial` fallback. When the server sends a partial (`"open"`) and immediately sends `0x8` close or EOF, `final` remains `""` and `_transcribe_realtime_with_status` returns `None`.
   - Moreover, because `got_any_msg` is `True`, `transport_failed` is `False`, so `transcribe_live` (`line 829`) assumes the server returned silence/non-speech and skips failover if `/v1/audio/transcriptions` also returns `None`.

2. **[MEDIUM] `transcribe_realtime` drops `.delta` dict transcripts & spins until timeout on empty `response.done` (`tchiko/streaming_stt.py:710-720`)**
   - Observation 1.2 (`WS delta dict frames + empty response.done`) shows `partials=['open', 'terminal']` but `final=None`.
   - At `line 710-712`, `text = _extract_realtime_text(msg); if not text: continue` runs **before** `_is_final_realtime_event(kind, msg)`. When a server streams `.delta` frames (`{"delta": {"text": "open "}}`, `{"delta": {"transcript": "terminal"}}`) and finishes with `{"type": "response.done", "transcript": ""}`, the empty `response.done` hits `continue` without setting `completed = True` or breaking, causing the loop to wait the full `timeout` and return `None`.

3. **[MEDIUM] `transcribe_realtime` sets `transport_failed=False` on silent timeout with zero server messages (`tchiko/streaming_stt.py:721-722`)**
   - Observation 1.2 (`WS silent timeout`) shows `rt=None, ft=False` when the server accepts the WebSocket and hangs past `timeout` without sending frames or closing.
   - `line 721` only sets `transport_failed = True` when `ws_closed` is `True`. A silently hung `/v1/realtime` socket yields `transport_failed = False`, preventing `transcribe_live` from backing off the dead endpoint if `/v1/audio/transcriptions` returns empty.

### Non-Blocking Edge Cases Observed (Low)

4. **[LOW] `_run_stt_worker` exception releases `_stt_sem` but leaves queued items stranded (`tchiko/voice_engine.py:1832-1856`)**
   - Observation 1.2 (`_stt_sem exception release & queue drain check`) confirms `_stt_sem` is released (`sem_released=True`), preventing deadlock, but if `_handle_captured_pcm` raises an uncaught exception (e.g., inside `on_partial` during `transcribe_wav`), `processed_after_boom=[]` and `stranded_in_queue=1` remain in `_stt_queue` until another utterance arrives.
5. **[LOW] `is_utterance_incomplete` punctuation & WH-preposition false negatives (`tchiko/voice_engine.py:270-273, 357-364`)**
   - `"install docker on?"` flushes immediately (`n=1`) because line 357 strips trailing `.` but not `?` or `!`.
   - `"how do i install docker on"` flushes immediately (`n=1`) because `_WH_QUESTION_PREP_RE` (`^(?:what|which|who|where|how)\b.*\b(?:on|...)\s*$`) treats any `how...on` tail as complete.

---

## 3. Caveats

- All HTTP/WebSocket tests used local mock servers (`127.0.0.1`); live hardware mic capture (`pw-record`/`arecord`) and external GPU endpoints (`:8002`, `:8003`, `:50000`) were not live-started.
- Adversarial test script was written outside the repository (`/tmp/challenge_m1.py`); no repository files were modified.

---

## 4. Conclusion

**Verdict: `REQUEST_CHANGES`**

While `pooled_urlopen`, HTTP 4xx/5xx preservation, SSE early-break pool hygiene, `model_probe_cache` isolation, `SileroVAD` NumPy parity, `_stt_queue` concurrency/coalescing, and `UtteranceTurnCoalescer` 0ms flush all held up under adversarial stress testing, **`tchiko/streaming_stt.py` has 3 reproducible bugs** (including a live E2E boundary test failure in `tests/e2e_live/test_tier2_boundaries.py::test_t2_f03_02_realtime_ws_breaks_immediately_on_clean_close_after_partial`):

1. **Must Fix (High)**: Save partial/delta fallback text in `_transcribe_realtime_with_status` (`tchiko/streaming_stt.py`) so `partial` (or `.delta`) followed by clean `0x8` close or TCP EOF returns the partial transcript (`"open"`) instead of `None` (`T2-F03-02`).
2. **Must Fix (Medium)**: Evaluate `_is_final_realtime_event(kind, msg)` even when `text == ""` (so `response.done` with empty `"transcript"` breaks immediately and falls back to accumulated `.delta` / `last_partial` instead of spinning for `timeout` and returning `None`).
3. **Should Fix (Medium)**: Set `transport_failed = True` when `not got_any_msg and not final` (covers silent WS timeout as well as `ws_closed`).

---

## 5. Verification Method

Run in `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
```bash
# 1. Reproduce T2-F03-02 failure directly:
.venv/bin/python -m pytest -v tests/e2e_live/test_tier2_boundaries.py -k "test_t2_f03"

# 2. Run the full adversarial suite:
.venv/bin/python /tmp/challenge_m1.py

# 3. Verify M1 unit/integration suites and clean antigravity.yaml:
.venv/bin/python -m pytest -v tests/test_voice_engine.py tests/test_gemini_speech.py tests/test_live_mode_speed.py tests/test_optional_backends_degrade.py
sha256sum antigravity.yaml
```
**Approval Condition:** `T2-F03-02` passes (`36/36` F1-F6 boundary tests pass), `/tmp/challenge_m1.py` passes `22/22`, M1 unit tests stay green, and `antigravity.yaml` remains `57f14a94...`.
