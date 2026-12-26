# Hard Handoff Report — Forensic Auditor Wave 1 (M1, M2 & E2E Suite)

**Verdict:** **`CLEAN`**

## Forensic Audit Report

**Work Product:** Wave 1 — M1 (`tchiko/model_probe_cache.py`, `tchiko/streaming_stt.py`, `tchiko/gemini_speech.py`, `tchiko/tts_runtime.py`, `tchiko/silero_vad.py`, `tchiko/voice_engine.py`, `tests/test_voice_engine.py`, `tests/test_gemini_speech.py`), M2 (`tchiko/live_config.py`, `tchiko/config_manager.py`, `tchiko/antigravity_runtime.py`, `tchiko/agent_engine.py`, `pyproject.toml`, `tests/conftest.py`, `tests/test_live_config.py`, `tests/test_antigravity_fast_execution.py`), and E2E Track (`TEST_INFRA.md`, `TEST_READY.md`, `tests/e2e_live/*`).
**Profile:** General Project (Integrity Mode: `demo`, verified directly from `ORIGINAL_REQUEST.md:8`)
**Verdict:** `CLEAN`

### Phase Results
- **Hardcoded test outputs**: PASS — Inspected M1, M2, and `tests/e2e_live/` implementations; zero embedded PASS/FAIL strings or hardcoded expected outputs bypassing real computation.
- **Facade implementations**: PASS — All M1/M2 modules implement genuine logic (`urllib3.PoolManager` keep-alive in `model_probe_cache.py:101-241`; RFC6455 `_MiniWebSocket` + `_ws_pool` in `streaming_stt.py:364-734`; zero-copy `np.frombuffer` ONNX inference in `silero_vad.py:132-176`; `UtteranceTurnCoalescer` direct-execute flush & `_stt_queue` in `voice_engine.py:1738-1859, 2019-2028`; `WarmAgySession` `_init_lock` + `_warm_done_event` in `antigravity_runtime.py:246-540`; `TchikoAgentEngine` `live_direct` bypass + lean brief in `agent_engine.py:328-360, 712-847, 1047-1099`; `ConfigManager._sync_antigravity_yaml` isolation in `config_manager.py:1076-1099`).
- **Pre-populated / fabricated verification outputs**: PASS — `find . -maxdepth 4 \( -name '*.log' -o -name '*result*' -o -name '*output*' \)` returned only `./logs/*.log` from prior Dec 19–26 11:45 local runtime runs; no fabricated verification artifacts.
- **Self-certifying or weakened tests (`git diff tests/`)**: PASS — `git diff --stat tests/` shows `4 files changed, 679 insertions(+), 1 deletion(-)`; the sole deletion (`tests/test_live_config.py:35`) merely expanded an import line. Zero existing assertions were removed or weakened. E2E suite uses genuine loopback HTTP/WS (`MockSttTtsServer`), genuine ECDH/HKDF/AES-256-GCM (`RcTestClient`), and genuine Popen NDJSON (`FakeAgyFactory`).
- **Open-source code copying (`demo` mode constraint)**: PASS — Zero core logic copied from external open-source projects; `urllib3` is used purely as an auxiliary HTTP transport pool (`model_probe_cache.py:161-168`), while all VAD/WS/STT/agent/routing logic is original.
- **Uncommitted baseline improvements preserved**: PASS — Independently verified every item:
  - `WarmAgySession`: `tchiko/antigravity_runtime.py:228-622` (`--input-format stream-json --output-format stream-json --disable-slash-commands --effort low`)
  - `silent_actions`: `tchiko/live_config.py:48-77`, `tchiko/config_manager.py:251`, `tchiko/agent_engine.py:350-351, 416-422`
  - `VirtualRedCursor`: `tchiko/live_config.py:79-89`, `tchiko/desktop_agent.py:697, 1017, 1051, 1221, 1236, 1585-1600, 2047-2050, 2457-2459`, `tchiko/agent_engine.py:352-358, 423-429, 850-865`, `tchiko/live_mode.py:394-395, 489-492`
  - `SileroVAD` 1-thread non-spinning: `tchiko/silero_vad.py:99-105` (`intra_op_num_threads = 1`, `inter_op_num_threads = 1`, `session.intra_op.allow_spinning = "0"`)
  - `OPENBLAS_NUM_THREADS=1` & `TCHIKO_LIVE_GEMINI_SPEECH="0"`: `config.py:19, 28`
  - `gemini_speech` circuit breaker & mtime cache: `tchiko/gemini_speech.py:39-112`
  - `model_probe_cache` & `noca_live` mtime/TTL cache: `tchiko/model_probe_cache.py`, `tchiko/noca_live.py:53-97, 197-266`
- **Build (`py_compile`) & Test Execution**: PASS — `py_compile` exited `0`; 11 M1/M2/core pytest suites (`190 passed, 6 subtests passed in 14.73s`).
- **Real runtime sanity (`SileroVAD` ONNX + real `agy` 1.6.4)**: PASS — `SileroVAD` loaded `silero-onnx` with `intra_op=1, inter_op=1`; real `agy` `1.6.4` completed `prewarm_async` + 50ms + `try_run_turn` (`outcome='done'`, `4989.0 ms`, `reply='OK\n'`) and reused the warm process on Turn 2 (`outcome='done'`, `1375.3 ms`, `reply='OK2\n'`).
- **`antigravity.yaml` integrity**: PASS — `git diff antigravity.yaml` is empty; `sha256sum antigravity.yaml` = `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.

---

## 1. Observation

1. **Git Diff & Repository Integrity**:
   - `git diff --stat tests/`: `4 files changed, 679 insertions(+), 1 deletion(-)`. `git diff tests/ | grep -n '^-[^-]'` returned only line 35 (`-from tchiko.live_config import apply_voice_enabled, want_live_runtime`).
   - `git diff antigravity.yaml`: empty.
   - `sha256sum antigravity.yaml` (checked both before and after all test runs): `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.
   - `find . -maxdepth 4 \( -name '*.log' -o -name '*result*' -o -name '*output*' \) -not -path './.git/*' -not -path './.venv/*' -not -path './.agents/*' -not -path './__pycache__/*'`: only `./logs/*.log` from Dec 19–26 11:45 local time.

2. **Syntax Check (`py_compile`)**:
   - `.venv/bin/python -m py_compile tchiko/model_probe_cache.py tchiko/streaming_stt.py tchiko/gemini_speech.py tchiko/tts_runtime.py tchiko/silero_vad.py tchiko/voice_engine.py tchiko/live_config.py tchiko/config_manager.py tchiko/antigravity_runtime.py tchiko/agent_engine.py tchiko/noca_live.py tests/conftest.py tests/test_voice_engine.py tests/test_gemini_speech.py tests/test_live_config.py tests/test_antigravity_fast_execution.py tests/e2e_live/*.py` -> exit `0` (`PY_COMPILE_OK`).

3. **Core & M1/M2 Pytest Suites**:
   - `.venv/bin/python -m pytest -v tests/test_voice_engine.py tests/test_gemini_speech.py tests/test_live_mode_speed.py tests/test_optional_backends_degrade.py tests/test_live_config.py tests/test_antigravity_fast_execution.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_live_direct_action.py tests/test_conversation.py tests/test_desktop_agent.py` -> **`190 passed, 6 subtests passed in 14.73s`** (exit `0`).

4. **Real Runtime Checks (`SileroVAD` ONNX + real `agy` 1.6.4)**:
   - `/home/level-78/.local/bin/agy --version` -> `1.6.4`.
   - `config.set_defaults()` -> `OPENBLAS_NUM_THREADS: 1`.
   - `SileroVAD()` -> `backend: silero-onnx`, `ONNX intra_op: 1 inter_op: 1`, `silence=0.018127`.
   - `WarmAgySession(init_timeout_sec=20.0)` with real `/home/level-78/.local/bin/agy` in an isolated `/tmp` directory:
     - `prewarm_async(spec)` + `time.sleep(0.05)` + `try_run_turn(..., "Reply with exactly OK")`: `agy init conv_id: a0d73927-e3e2-4958-8d0f-75bf614993bd`, `Turn 1 outcome=done err='' emitted=1 dt_ms=4989.0 reply='OK\n'`.
     - Turn 2 (`try_run_turn(..., "Reply with exactly OK2")`): `Turn 2 outcome=done err='' emitted=1 dt_ms=1375.3 reply='OK2\n'`.

5. **E2E F1–F9 & F14 Verification (`tests/e2e_live`)**:
   - `.venv/bin/python -m pytest -v tests/e2e_live/test_tier1_features.py tests/e2e_live/test_tier2_boundaries.py -k "f01 or f02 or f03 or f04 or f05 or f06 or f07 or f08 or f09 or f14"` -> **`115 passed, 5 failed, 72 deselected in 16.23s`**.
   - The 5 failures are non-integrity spec/interface discrepancies between E2E tests and M1/M2:
     1. `tests/e2e_live/test_tier1_features.py:1027-1028` (`T1-F08-03`): expects `wants_live_brief_or_followup("let's chat") is True`, whereas M2 placed `"let's chat"` in `is_live_casual_talk()` (`tchiko/live_config.py:22, 106-111`) while `should_use_direct_live_fast_path(cfg.data, "let's chat")` already returns `False`.
     2. `tests/e2e_live/test_tier1_features.py:1051` (`T1-F08-04`): expects `"[LIVE MODE FAST EXECUTION]"`, whereas M2's `live_direct` brief (`tchiko/agent_engine.py:344`) uses `"[LIVE MODE DIRECT EXECUTION]"`.
     3. `tests/e2e_live/test_tier1_features.py:1092` (`T1-F08-06`): expects `"[LIVE MODE EXECUTION DIRECTIVE]"` in CLI `agy` prompt (`_build_agy_prompt` in `tchiko/agent_engine.py:2044-2053`), whereas M2 only appended that directive in the SDK branch (`tchiko/agent_engine.py:886-888`).
     4. `tests/e2e_live/test_tier2_boundaries.py:780` (`T2-F08-01`): sends `"   "` with `live_direct=True` expecting `fake_agy.prompts == []`, whereas `TchikoAgentEngine._handle_prompt` (`tchiko/agent_engine.py:680-712`) has no empty-prompt guard when `if not live_direct:` skips `ConversationAnalyzer`.
     5. `tests/e2e_live/test_tier2_boundaries.py:317` (`T2-F03-02`): sends only `partial` (`"open"`) followed by immediate `0x8` close frame with no `final` event, expecting `transcribe_realtime` to return `"open"`, whereas `tchiko/streaming_stt.py:713-717` does not record partials as fallback when the server closes before emitting a final event.

---

## 2. Logic Chain

1. **2-Phase Forensic Separation**: In Phase 1, all M1, M2, and `tests/e2e_live/` code and diffs were inspected without filtering. In Phase 2, `ORIGINAL_REQUEST.md:8` was read directly, confirming Integrity Mode `demo`.
2. **Authenticity & Anti-Cheating**: Observation 1 (`git diff tests/`), Observation 2 (`py_compile`), Observation 3 (`190 passed, 6 subtests passed`), and direct code inspection confirm zero hardcoded results, zero facade stubs, zero fabricated logs, zero weakened existing tests, and zero open-source code copying.
3. **Preservation of Baseline Improvements**: Direct file inspection + Observation 4 confirm `WarmAgySession` (`agy` stream-json `--effort low` + `prewarm_async` fix), `silent_actions`, `VirtualRedCursor` (`should_use_virtual_red_cursor`, `preserve_system_pointer`, `0.0s` drag hop), `SileroVAD` 1-thread non-spinning ONNX (`intra_op=1, inter_op=1`), `OPENBLAS_NUM_THREADS=1`, `gemini_speech` circuit breaker/mtime cache, `model_probe_cache`, and `noca_live` TTL/mtime caches remain genuinely implemented and active.
4. **Config Isolation**: Observation 1 & 3–5 confirm `antigravity.yaml` stayed byte-identical (`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`) across all unit, integration, and E2E runs.
5. **Adversarial Stress-Test**: Observation 5 demonstrates `tests/e2e_live/` is genuinely opaque-box (it caught 5 real contract-alignment gaps in F3/F8 rather than rubber-stamping M1/M2). Those 5 items are functional alignment bugs for M3/M5, NOT integrity violations.

---

## 3. Caveats

- **Non-integrity E2E F3/F8 alignment gaps (5 tests)**: `T1-F08-03`, `T1-F08-04`, `T1-F08-06`, `T2-F08-01`, and `T2-F03-02` currently fail due to prompt-tag / empty-prompt / partial-on-close contract differences between `tests/e2e_live/` and M1/M2. Recommended for resolution in M3/M5 before the M5 E2E gate.
- **Pre-existing external-environment tests not owned by M1/M2**: As documented in `worker_m1/handoff.md` and `worker_m2/handoff.md`, `test_energy_fallback_scores_speech_above_silence` fails when `models/silero_vad.onnx` exists on disk, and `test_run_self_test_does_not_escalate_supervised_permissions` hits a pre-existing `bwrap --tmpfs /tmp` vs `--chdir /tmp/tmpXXXXXX` conflict in `tchiko/system_tools.py:187-188`.
- **Untested in Wave 1**: M3 (`main.py`, `tchiko/remote/service.py`) and M4 (`benchmarks/bench_live_mode_e2e.py`, `docs/LIVE_MODE_LATENCY_AUDIT.md`) are planned next waves; live hardware mic capture and external GPU STT/TTS servers were not started.

---

## 4. Conclusion

**Verdict: `CLEAN`**

Wave 1 (M1, M2, and `tests/e2e_live/`) passes all Demo-mode forensic integrity checks with zero violations. All uncommitted baseline optimizations and safety/cursor guarantees remain genuinely implemented, `antigravity.yaml` is clean (`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`), existing tests were not weakened, and real `SileroVAD` ONNX + real `agy` 1.6.4 execution succeeded. The 5 E2E F3/F8 contract-alignment failures (`T1-F08-03`, `T1-F08-04`, `T1-F08-06`, `T2-F08-01`, `T2-F03-02`) are flagged as functional follow-ups for M3/M5.

---

## 5. Verification Method

Run in `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
```bash
sha256sum antigravity.yaml && git diff antigravity.yaml
git diff --stat tests/
.venv/bin/python -m py_compile tchiko/model_probe_cache.py tchiko/streaming_stt.py tchiko/gemini_speech.py tchiko/tts_runtime.py tchiko/silero_vad.py tchiko/voice_engine.py tchiko/live_config.py tchiko/config_manager.py tchiko/antigravity_runtime.py tchiko/agent_engine.py tchiko/noca_live.py tests/conftest.py tests/test_voice_engine.py tests/test_gemini_speech.py tests/test_live_config.py tests/test_antigravity_fast_execution.py tests/e2e_live/*.py
.venv/bin/python -m pytest -v tests/test_voice_engine.py tests/test_gemini_speech.py tests/test_live_mode_speed.py tests/test_optional_backends_degrade.py tests/test_live_config.py tests/test_antigravity_fast_execution.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_live_direct_action.py tests/test_conversation.py tests/test_desktop_agent.py
.venv/bin/python -m pytest -v tests/e2e_live/test_tier1_features.py tests/e2e_live/test_tier2_boundaries.py -k "f01 or f02 or f03 or f04 or f05 or f06 or f07 or f08 or f09 or f14"
```
**Invalidation conditions:** Any modification to `antigravity.yaml` SHA-256 (`57f14a94...`), any test deletion/weakening in `git diff tests/`, or any failure in the 190 M1/M2/core unit tests.
