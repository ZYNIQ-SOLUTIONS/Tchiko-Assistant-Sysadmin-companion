# Challenger Wave 1 Round 2 Handoff Report — Empirical Verification of M1 Remediation

**Agent:** `challenger_w1_r2_1` (`teamwork_preview_challenger`)  
**Timestamp:** `2026-12-26T08:52:15Z`  
**Target:** Milestone M1 Remediation (`tchiko/streaming_stt.py`, `tchiko/model_probe_cache.py`, `tchiko/voice_engine.py`, `tests/test_voice_engine.py`, `tests/test_gemini_speech.py`)  
**Verdict:** **`APPROVE`**

---

## 1. Observation

### 1.1 Baseline Suite, E2E F01–F06, Compilation, and Invariance Checks
1. **`antigravity.yaml` SHA-256**:
   - Command: `sha256sum antigravity.yaml`
   - Result: `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2  antigravity.yaml` (unchanged before and after all runs).
2. **`py_compile`**:
   - Command: `.venv/bin/python -m py_compile tchiko/streaming_stt.py tchiko/model_probe_cache.py tchiko/voice_engine.py tests/test_voice_engine.py tests/test_gemini_speech.py`
   - Result: exit `0`.
3. **M1 Unit & Integration Suites**:
   - Command: `.venv/bin/pytest -v tests/test_voice_engine.py tests/test_gemini_speech.py tests/test_live_mode_speed.py tests/test_optional_backends_degrade.py`
   - Result: **`91 passed in 12.73s`** (exit `0`).
4. **E2E Tier 1 & Tier 2 (F01–F06)**:
   - Command: `.venv/bin/pytest -v tests/e2e_live/test_tier1_features.py tests/e2e_live/test_tier2_boundaries.py -k "f01 or f02 or f03 or f04 or f05 or f06"`
   - Result: **`72 passed, 120 deselected in 12.24s`** (exit `0`), including `tests/e2e_live/test_tier2_boundaries.py::test_t2_f03_02_realtime_ws_breaks_immediately_on_clean_close_after_partial PASSED`.
5. **E2E Tier 3 Realtime Fallback (`T3-15`)**:
   - Command: `.venv/bin/pytest -v tests/e2e_live/test_tier3_pairwise.py -k "test_t3_15"`
   - Result: **`1 passed, 19 deselected in 3.15s`** (exit `0`).

### 1.2 Empirical Adversarial Stress-Test Execution (`/tmp/challenge_m1_r2.py` and `/tmp/challenge_m1_r2_extra.py`)
All scratch scripts were placed in `/tmp/` and no repository files were modified.

1. **`/tmp/challenge_m1_r2.py` (`20/21 passed`, `1 synthetic Low finding`)**:
   - **`tchiko/streaming_stt.py` (`_transcribe_realtime_with_status`, `_checkout_ws`, `transcribe_live`)**:
     - `[PASS] WS partial + 0x8 clean close: res='open', failed=False, elapsed=0.049s, pool=0`
     - `[PASS] WS partial + TCP EOF: res='open firefox', failed=False, elapsed=0.043s, pool=0`
     - `[PASS] WS empty partial does not clobber last_partial: res='check disk', failed=False`
     - `[PASS] WS .delta dict + empty response.done + pool reuse: r1='open terminal', r2='open terminal', partials=['open', 'terminal'], accepts=1, el=0.082s`
     - `[PASS] WS .delta + 0x8 close fallback: res='restart nginx', failed=False, pool=0`
     - `[PASS] WS silent timeout -> transport_failed & backoff: rt=None, ft=True, transcribe_live=None, backed_off=True`
     - `[PASS] _checkout_ws resets leftover recv_event timeout: reused=True, timeout_after_checkout=5.5`
     - `[PASS] WS ping/pong heartbeat mid-turn: res='pong ok', failed=False`
     - `[PASS] WS 12-thread concurrent pool stress: count=12, pool=1`
   - **`tchiko/streaming_stt.py` (`transcribe_sherpa_onnx`, line 156)**:
     - `[PASS] sherpa_onnx distinct live recognizer classes: r1='first', r2='second'`
     - `[FAIL] sherpa_onnx GC id() reuse stress (50 dynamic classes): id_collisions=49, mismatches=[(1, 'dyn-0'), (2, 'dyn-0'), (3, 'dyn-0'), (4, 'dyn-0'), (5, 'dyn-0')]`
   - **`tchiko/model_probe_cache.py` (`_PooledHTTPResponse`, `pooled_urlopen`) & `tchiko/gemini_speech.py` (`_post_json`)** (real stalling/EOF TCP servers):
     - `[PASS] pooled_urlopen read() mid-body stall -> TimeoutError`
     - `[PASS] pooled_urlopen read() mid-body EOF -> URLError`
     - `[PASS] pooled_urlopen readline() chunked EOF -> URLError`
     - `[PASS] pooled_urlopen __iter__() mid-stream stall -> TimeoutError: lines=[b'data: line1\n', b'\n']`
     - `[PASS] gemini_speech._post_json mid-body EOF -> None + backoff: res=None, backoff=True`
     - `[PASS] Pool hygiene after mid-body stall -> next request clean: r1=None, backoff=True, r2={'output_text': 'clean-after-failure'}`
     - `[PASS] pooled_urlopen 500 stalling error body -> HTTPError: exc=HTTPError:500`
   - **`tchiko/voice_engine.py` (`_run_stt_worker`, `is_utterance_incomplete`)**:
     - `[PASS] _run_stt_worker multi-exception drain (3 errors + 2 ok): flushed=['success-4', 'success-5'], sem_ok=True, queue_rem=0`
     - `[PASS] _run_stt_worker 20-thread concurrent stress: processed=5, flushed=4, sem_free=True, queue_rem=0`
     - `[PASS] is_utterance_incomplete boundary matrix (18 cases): mismatches=[]`

2. **`/tmp/challenge_m1_r2_extra.py` (`3/3 passed`)**:
   - `[PASS] _checkout_ws OSError on settimeout falls back to fresh connect: reused=False, same=False`
   - `[PASS] WS handshake 500 -> HTTP /v1/audio/transcriptions fallback: res='http fallback ok'`
   - `[PASS] Stale pooled WS reconnects at most once then reports transport_failed=True: res=None, failed=True, accepts=2, pool=0`

---

## 2. Logic Chain

1. **WebSocket realtime remediation (`tchiko/streaming_stt.py:580-757`)**:
   - Saving `last_partial` (`lines 734-739`) and unstripped `delta_accum` (`lines 728-733`), evaluating `_is_final_realtime_event(kind, msg)` before `if not text: continue` (`lines 723-727`), falling back to `final or last_partial or delta_accum.strip()` (`line 743`), and setting `transport_failed = True` when `not got_any_msg and not result` (`lines 744-745`) empirically fixed all 3 Round-1 blocking failures (`T2-F03-02`, `.delta` + empty `response.done`, and silent WS timeout backoff).
   - Resetting `pooled._sock.settimeout(timeout)` inside `_checkout_ws()` (`lines 588-593`) with `except OSError:` fallback to a fresh connection prevents leftover `recv_event` slice timeouts (`0.05s–0.25s`) from triggering premature `_send_turn` timeouts on reused sockets.
2. **HTTP pool body-error translation (`tchiko/model_probe_cache.py:120-169`)**:
   - Wrapping `read()`, `readline()`, and `__iter__()` (including `for line in self._resp:`) translates `urllib3.exceptions.TimeoutError` -> `TimeoutError` and `urllib3.exceptions.HTTPError` / `OSError` -> `urllib.error.URLError`, and calls `self.close()` (`lines 125-167`) so aborted sockets are closed before `release_conn()`. Empirically verified with real stalling/EOF/chunked TCP servers and `gemini_speech._post_json()`, including clean pool recovery on the next request.
3. **Voice worker exception recovery & completeness heuristics (`tchiko/voice_engine.py:270-273, 357, 1834-1860`)**:
   - Per-utterance `try ... except Exception` in `_run_stt_worker` drains remaining `_stt_queue` items cleanly across consecutive exceptions and 20-thread concurrent enqueueing without stranding items or leaking `_stt_sem`.
   - Tightening `_WH_QUESTION_PREP_RE` (removing `how` and `of`) and stripping `[.?!]+$` (when not `...`) in `is_utterance_incomplete()` resolves `"install docker on?"`, `"how do i install docker on"`, and `"what is the status of"` while keeping `"what port is nginx running on?"` and `"turn dark mode on!"` complete.
4. **Non-blocking Low caveat (`tchiko/streaming_stt.py:46, 156`)**:
   - Keying `_sherpa_recognizers` on `(id(recognizer_cls), model_dir)` avoids bound `@classmethod` transient IDs while recognizer classes stay alive, as verified by `test_sherpa_onnx_cache_key_distinguishes_recognizer_classes`. However, because `_sherpa_recognizers` does not retain a reference to `recognizer_cls`, a synthetic test that creates a temporary `OfflineRecognizer` returning an unrelated mock object, discards the class, triggers GC, and creates a new `OfflineRecognizer` without clearing `_sherpa_recognizers` can experience Python `id()` address reuse (`id_collisions=49` in 50 iterations). In production `sherpa_onnx` is imported once and never GC'd, so this is Low / non-blocking (optional future hardening: key by `(recognizer_cls, model_dir)` or store `recognizer_cls` in the entry and check identity).

---

## 3. Caveats

- Live external GPU STT/TTS servers (`:8002`, `:8003`, `:50000`) and physical PipeWire microphone capture (`pw-record`/`arecord`) were not exercised; HTTP/WebSocket stress tests used real in-process TCP/WebSocket servers on `127.0.0.1`.
- Low non-blocking edge case noted in `tchiko/streaming_stt.py:156`: `(id(recognizer_cls), model_dir)` can collide under repeated dynamic class replacement + GC if `_sherpa_recognizers` is not cleared and the returned recognizer object holds no reference to `recognizer_cls`.

---

## 4. Conclusion

**Verdict: `APPROVE`**

All Round-1 blocking and medium findings are empirically resolved and verified under adversarial TCP/WebSocket fault injection, concurrency stress, E2E F01–F06 (`72/72`), `T3-15` (`1/1`), and M1 unit/integration suites (`91/91`), with `antigravity.yaml` SHA-256 unchanged (`57f14a94...`) and zero repo files modified by the challenger. Milestone M1 is ready to advance.

---

## 5. Verification Method

Run in `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
```bash
sha256sum antigravity.yaml
.venv/bin/python -m py_compile tchiko/streaming_stt.py tchiko/model_probe_cache.py tchiko/voice_engine.py tests/test_voice_engine.py tests/test_gemini_speech.py
.venv/bin/pytest -v tests/test_voice_engine.py tests/test_gemini_speech.py tests/test_live_mode_speed.py tests/test_optional_backends_degrade.py
.venv/bin/pytest -v tests/e2e_live/test_tier1_features.py tests/e2e_live/test_tier2_boundaries.py -k "f01 or f02 or f03 or f04 or f05 or f06"
.venv/bin/pytest -v tests/e2e_live/test_tier3_pairwise.py -k "test_t3_15"
.venv/bin/python /tmp/challenge_m1_r2.py
.venv/bin/python /tmp/challenge_m1_r2_extra.py
```
**Invalidation conditions:** Any failure in `py_compile`, the 91 unit/integration tests, the 72 E2E F01–F06 tests, `T3-15`, or any mutation of `antigravity.yaml` away from SHA-256 `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.
