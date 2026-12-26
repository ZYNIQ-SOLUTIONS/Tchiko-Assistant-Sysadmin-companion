# Hard Handoff Report — `explorer_m4_r2_3` (Milestone M4 Iteration 2)

**Core Findings:** `docs/LIVE_MODE_LATENCY_AUDIT.md` contains **four** cross-section numeric drifts across Sections 1, 3, and 4.1 (`dispatch_before_p95_ms`, `off_gtk_p95_ms`, `agy` stub `cold_ms`/`warm_ms`, and `brief_ms_before`/`brief_ms_after`), all caused by quoting consecutive offline runs. Patching `agent_engine_mod.CHAT_DB_PATH` in `benchmarks/bench_live_mode_e2e.py:_isolated_bench_env()` restores clean-DB isolation (`brief_chars_before = 2,994` instead of leaked `3,327` chars and `brief_ms_before < 1.5 ms` instead of `12–28 ms`), while all 14 `F16` / `T3-19` / `T4-10` E2E assertions in `tests/e2e_live/` remain 100% intact provided the audit file keeps its path, the 6 stage keywords, and zero `TBD`/`TODO`/`FIXME` markers.

---

## 1. Observation

### 1.1 Cross-Section Audit of `docs/LIVE_MODE_LATENCY_AUDIT.md` (Sections 1, 3, 4.1, and 4.2)

Direct inspection of `docs/LIVE_MODE_LATENCY_AUDIT.md:1-164` against `challenger_m4_2/handoff.md` and `reviewer_m4_2/handoff.md` shows the following exact values per metric:

| Metric / Field | Section 1 (`lines 11-19`) | Section 3 (`lines 52-91`) | Section 4.1 (`lines 105-118`) | Drift? |
|---|---|---|---|---|
| `dispatch_p95_ms` / `dispatch_median_ms` | L11: `0.0360 ms` (`0.0347 ms` median) | L66 (B1): `0.0360 ms` p95 | L106: `0.0342` / `0.0347` / `0.0360` / `0.0392 ms` | Aligned |
| `dispatch_before_p95_ms` | L11: `0.7601 ms` | L66 (B1): `0.3137–0.7601 ms` | L107: `0.1224` / `0.3137 ms` (`8.71x` speedup) | **Yes** (`0.7601` vs `0.3137 ms`) |
| `off_gtk_p95_ms` | L12: `0.1983 ms` | L68 (B3): `0.1983 ms` p95 | L108: `1.5205 ms` | **Yes** (`0.1983` vs `1.5205 ms`) |
| `stt.coalescer_before_ms` -> `after_ms` | L14: `650.45 ms` -> `0.3975 ms` | L52 (A1): `650.45 ms` -> `0.40 ms` (`1,636x`) | L111: `650.4492 ms` -> `0.3975 ms` | Aligned (2-dp rounding) |
| `stt.http_warm_median_ms` | — | L53 (A2), L55 (A4): `0.99 ms` | L113: `0.9877 ms` | Aligned (2-dp rounding) |
| `stt.unreachable_skip_4x_ms` | — | L54 (A3): `0.0035 ms` | L114: `0.0035 ms` | Aligned |
| `agy.cold_ms` -> `agy.warm_ms` (`stub_agy.py`) | — *(L16 quotes real `agy`)* | L78 (C1): `13.41 ms` -> `0.23 ms` (`58.29x`) | L115: `13.1547 ms` -> `0.1654 ms` (`79.55x`) | **Yes** (`13.41->0.23` vs `13.1547->0.1654 ms`) |
| `agy.brief_chars_before` -> `after` | L17: `2,994` -> `861` chars (`-71.2%`) | L79 (C2): `2,994` -> `861` chars (`-71.2%`) | L116: `2,994` -> `861` chars | Aligned in doc; leaks to `3,327` in unpatched runs |
| `agy.brief_ms_before` -> `after` | L17: `0.9266 ms` -> `0.0255 ms` | L79 (C2): `0.905 ms` -> `0.025 ms` | L116: `0.9266 ms` -> `0.0255 ms` | **Yes** (`0.9266->0.0255` vs `0.905->0.025 ms`) |
| `remote.rc_dispatch_p95_ms` | L18: `7.1124 ms` | L91 (D4): `7.1124 ms` p95 | L117: `6.2956` / `7.1124 ms` | Aligned |
| `virtual_cursor.action_p95_ms` | L19: `0.0138 ms` | L90 (D3): `0.0138 ms` p95 | L118: `0.0138 ms` / `true` / `0.0s` | Aligned |
| `real_agy` (`--real-agy --json`) | L16: `5,327.74 ms` (`2,800.55 ms` init) -> `1,651.03` / `1,372.71 ms` (`3.88x`) | L78 (C1): `5,327.74` -> `1,651.03` -> `1,372.71 ms` (`3.88x`) | S4.2 L129-133: identical (`total_benchmark_ms = 14455.48 ms` at L120) | Aligned internally (`challenger_m4_2` observed `5,057.82 -> 1,525.56 -> 1,457.22 ms`, `3.47x`) |

Also note Section 4.1 header (`L97`) quotes `total_benchmark_ms = 2418.26 ms` from the offline snapshot.

### 1.2 Clean-DB Isolation Mechanism (`agent_engine_mod.CHAT_DB_PATH`)

- `tchiko/agent_engine.py:51`: `from .chat_sessions import CHAT_DB_PATH, PerSessionMem0Store` binds `agent_engine_mod.CHAT_DB_PATH` by value at import time to `PROJECT_ROOT / "config" / "chat_sessions.db"`.
- `tchiko/agent_engine.py:183`: `self.sessions = PerSessionMem0Store(db_path=CHAT_DB_PATH)`.
- `benchmarks/bench_live_mode_e2e.py:189,195,204,259`: `_isolated_bench_env()` patches `chat_sessions_mod.CHAT_DB_PATH = db_path` and `PerSessionMem0Store.__init__.__defaults__ = (db_path, True)`, but does **not** patch `agent_engine_mod.CHAT_DB_PATH`.
- `tchiko/chat_sessions.py:214-222`: `ensure_session(session_id, cwd)`: when `session_id` is `None` (as in an empty isolated `agent_memory.json`), it falls through to `sessions = self.list_sessions(limit=1)` and returns `sessions[0]` if non-empty.
- `tchiko/agent_engine.py:428-439`: `_build_context_brief(..., live_direct=False)` calls `self.sessions.search_memories(self.active_session_id, recent_user or "recent context", limit=5)`.
- `tchiko/chat_sessions.py:440-454`: `search_memories()` queries up to 120 rows from `memories` (`SELECT fact, embedding_json FROM memories WHERE session_id = ?`). If `rows` is empty (`if not rows: return []`, lines `450-451`), it returns immediately without calling `_embed_text_ollama(query)` (`line 453`).
- `benchmarks/bench_live_mode_e2e.py:1450-1461`: `_benchmark_agy()` sets `engine._machine_profile_cache = "Ubuntu 24.04 x86_64 | Python 3.12"` *before* timing `brief_before` (`live_direct=False`) and `brief_after` (`live_direct=True`).
- `tchiko/agent_engine.py:356-385`: `_build_context_brief(..., live_direct=True)` never accesses `self.sessions`, `self.brain`, `self.experiences`, or `self._machine_profile()`.
- `challenger_m4_2/handoff.md:170`: In an unpatched run, `brief_before` included `SEC 3 (331 chars): '## Chat Session Memory (Mem0 · local-mem0-sqlite)\n- User asked: check why nginx failed 8 -> Outcome: OK-11\n- User asked:'` (`brief_chars_before = 3327`, `brief_ms_before = 19.2781` / `28.6041 ms`; `reviewer_m4_2/handoff.md:51` observed `3327` chars and `12.0087 ms`).

### 1.3 All F16 / T3-19 / T4-10 E2E Assertions in `tests/e2e_live/`

Inspected all 14 tests matched by `-k "f16 or t3_19 or t4_10"`:

1. **Tests reading `docs/LIVE_MODE_LATENCY_AUDIT.md`:**
   - `tests/e2e_live/test_tier1_features.py:2066-2071` (`test_t1_f16_05_audit_report_documents_all_four_pipeline_stages`): asserts `PROJECT_ROOT / "docs" / "LIVE_MODE_LATENCY_AUDIT.md"` exists (`is_file()`) and its lowercased text contains all 6 substrings: `"vad"`, `"stt"`, `"dispatch"`, `"antigravity"`, `"gtk"`, `"remote"`.
   - `tests/e2e_live/test_tier2_boundaries.py:1561-1566` (`test_t2_f16_05_audit_report_contains_no_tbd_or_todo_placeholders`): asserts `docs/LIVE_MODE_LATENCY_AUDIT.md` exists and contains none of `"TBD"`, `"TODO"`, `"FIXME"` (case-sensitive uppercase substrings).
   - `tests/e2e_live/test_tier4_scenarios.py:351-382` (`test_t4_10_full_offline_benchmark_audit_and_antigravity_yaml_integrity`): asserts `audit.is_file()` (plus runs `bench_live_mode_e2e.py --json`, `main.py --validate-config`, and checks `antigravity.yaml` SHA-256).
2. **Tests executing `benchmarks/bench_live_mode_e2e.py --json`:**
   - `test_t1_f16_01` (`test_tier1_features.py:1997-2010`): `returncode == 0`, `isinstance(data, dict)`.
   - `test_t1_f16_02` (`2013-2028`): `data["dispatch_p95_ms"] < 5.0`, `data["classifier_calls"] == 0`, `data["noca_probe_calls"] == 0`.
   - `test_t1_f16_03` (`2031-2045`): `data["warm_models_probes"] == 0`, `"stt_pipeline_ms" in data or "stt" in data`.
   - `test_t1_f16_04` (`2048-2063`): `agy = data.get("agy") or data`, `"cold_ms" in agy or "cold_completion_ms" in agy`, `"warm_ms" in agy or "warm_completion_ms" in agy`.
   - `test_t1_f16_06` (`2074-2091`): `antigravity.yaml` SHA-256 invariant before/after `--json`.
   - `test_t2_f16_01` (`test_tier2_boundaries.py:1490-1505`): `returncode == 0` under unreachable `TCHIKO_STT_URL=http://127.0.0.1:19992`, `TCHIKO_TTS_URL=http://127.0.0.1:19993`.
   - `test_t2_f16_02` (`1508-1522`): `data.get("iterations", 0) >= 20`, `"dispatch_p95_ms" in data and "dispatch_median_ms" in data`.
   - `test_t2_f16_03` (`1525-1541`): `returncode == 0` with `TCHIKO_E2E_REAL_AGY=0`, `isinstance(data, dict)`.
   - `test_t2_f16_04` (`1544-1558`): `data["classifier_calls"] == 0`, `data["noca_probe_calls"] == 0`.
   - `test_t2_f16_06` (`1569-1574`): `py_compile.compile("benchmarks/bench_voice_latency.py", doraise=True)`.
   - `test_t3_19` (`test_tier3_pairwise.py:454-470`): `dispatch_p95_ms < 5.0`, `classifier_calls == 0`, `noca_probe_calls == 0`, `warm_models_probes == 0`.

---

## 2. Logic Chain

1. **Four cross-section drifts exist in `docs/LIVE_MODE_LATENCY_AUDIT.md`** (Observation 1.1):
   - `dispatch_before_p95_ms`: Section 1 (`line 11`) cites `0.7601 ms`, Section 4.1 (`line 107`) cites `0.3137 ms` (`8.71x`), and Section 3.2 (`line 66`) cites the range `0.3137–0.7601 ms`.
   - `off_gtk_p95_ms`: Sections 1 (`line 12`) and 3.2 (`line 68`) cite `0.1983 ms`, whereas Section 4.1 (`line 108`) cites `1.5205 ms`.
   - `agy` (`stub_agy.py`) `cold_ms` / `warm_ms`: Section 3.3 (`line 78`) cites `13.41 ms -> 0.23 ms (58.29x)`, whereas Section 4.1 (`line 115`) cites `13.1547 ms -> 0.1654 ms (79.55x)`.
   - `brief_ms_before` / `brief_ms_after`: Sections 1 (`line 17`) and 4.1 (`line 116`) cite `0.9266 ms -> 0.0255 ms`, whereas Section 3.3 (`line 79`) cites `0.905 ms -> 0.025 ms`.
2. **Exact impact of clean-DB isolation (`agent_engine_mod.CHAT_DB_PATH`)** (Observation 1.2):
   - Without patching `agent_engine_mod.CHAT_DB_PATH`, `TchikoAgentEngine` opens `PROJECT_ROOT/config/chat_sessions.db` (65.5 MB), attaches via `ensure_session(None)` to `sessions[0]`, and reads memories injected by prior `_benchmark_remote_and_cursor` runs (`"check why nginx failed 8 -> Outcome: OK-11"`). That adds `331` chars + `2` separator chars (`"\n\n"`) = `333` chars: `2,994 + 333 = 3,327` chars exactly, and triggers `_embed_text_ollama()` + 65.5 MB SQLite read, raising `brief_ms_before` from `~0.9 ms` to `12.01–28.60 ms`.
   - With `agent_engine_mod.CHAT_DB_PATH` patched to `tmp_path / "chat_sessions.db"`, `ensure_session(None)` creates a brand-new empty session (`0` memories). `search_memories()` exits early at `tchiko/chat_sessions.py:450-451` (`if not rows: return []`), skipping `_embed_text_ollama` and returning `[]`. Because `_machine_profile_cache` is fixed (`bench_live_mode_e2e.py:1450`) and `tmp_path` has no notes/experiences/brain items, `brief_chars_before` returns deterministically to `2,994` chars and `brief_ms_before` returns to `< 1.5 ms` (`~0.9 ms`).
   - `brief_chars_after` (`861` chars) and `brief_ms_after` (`~0.025–0.035 ms`) are completely invariant to DB state (`live_direct=True` never queries `self.sessions`).
3. **Zero E2E assertion risk from harmonization** (Observation 1.3):
   - None of the 14 E2E tests parse or assert specific numeric literals inside `docs/LIVE_MODE_LATENCY_AUDIT.md`.
   - Updating Sections 1, 3, and 4.1 to a single authoritative clean-DB `--json` snapshot (and noting typical run-to-run ranges in prose) preserves 100% of `test_t1_f16_05`, `test_t2_f16_05`, and `test_t4_10` as long as `docs/LIVE_MODE_LATENCY_AUDIT.md` retains `"vad"`, `"stt"`, `"dispatch"`, `"antigravity"`, `"gtk"`, `"remote"` and avoids `"TBD"`, `"TODO"`, `"FIXME"`.
   - Patching `agent_engine_mod.CHAT_DB_PATH` in `_isolated_bench_env()` preserves 100% of the JSON schema and SLA assertions across the 11 benchmark-executing E2E tests (`T1-F16-01..04,06`, `T2-F16-01..04`, `T3-19`, `T4-10`).

---

## 3. Caveats

- This investigation is strictly read-only; no benchmark or test commands were executed by `explorer_m4_r2_3` (`challenger_m4_2` and `reviewer_m4_2` empirical outputs were cross-checked directly against the live source code).
- Notice `tests/e2e_live/conftest.py` shares the `agent_engine_mod.CHAT_DB_PATH` gap during pytest runs (outside M4 Worker's `bench_live_mode_e2e.py` scope unless explicitly included; not needed for `bench_live_mode_e2e.py` clean-DB numbers).

---

## 4. Conclusion

1. **Patch `benchmarks/bench_live_mode_e2e.py:_isolated_bench_env()` first** to save/patch/restore `agent_engine_mod.CHAT_DB_PATH = db_path` (and `system_tools_mod.AUDIT_LOG_PATH` if desired), then run **one** authoritative clean-DB snapshot (`--real-agy --json` or offline `--json` + `--real-agy --json`).
2. **Expect clean-DB `brief_*` values** of `brief_chars_before = 2,994` -> `brief_chars_after = 861` (`-71.2%`) and `brief_ms_before < 1.5 ms` -> `brief_ms_after ~0.025–0.035 ms` (rather than the leaked `3,327` chars / `12–28 ms`).
3. **Harmonize every metric in `docs/LIVE_MODE_LATENCY_AUDIT.md` Sections 1, 3, and 4.1** (plus `L97` `total_benchmark_ms`) to that exact single clean-DB run — specifically aligning:
   - `dispatch_before_p95_ms` (`L11`, `L66`, `L107`)
   - `off_gtk_p95_ms` (`L12`, `L68`, `L108`)
   - `agy` (`stub_agy.py`) `cold_ms` -> `warm_ms` and `speedup_x` (`L78`, `L115`)
   - `agy.brief_chars_before/after` and `agy.brief_ms_before/after` (`L17`, `L79`, `L116`)
   - Plus all remaining single-run fields (`dispatch_*`, `stt.*`, `remote.*`, `virtual_cursor.*`) and noting typical observed run-to-run ranges (e.g., `off_gtk_p95_ms ~0.20–1.52 ms`, `dispatch_before_p95_ms ~0.31–1.37 ms`, `stub_agy ~12.5–13.4 -> ~0.17–0.23 ms`) so future reviewers/challengers see expected variance clearly.
4. **Preserve all E2E assertions**: keep `docs/LIVE_MODE_LATENCY_AUDIT.md` in place with all 6 stage keywords (`vad`, `stt`, `dispatch`, `antigravity`, `gtk`, `remote`) and zero `TBD`/`TODO`/`FIXME` tokens.

---

## 5. Verification Method

After the Worker applies the clean-DB fix and harmonizes `docs/LIVE_MODE_LATENCY_AUDIT.md`, independently verify:

1. Run the authoritative clean-DB benchmark and confirm `brief_chars_before == 2994` (no `3327` Mem0 leak) and `sla_passed == true`:
   ```bash
   .venv/bin/python benchmarks/bench_live_mode_e2e.py --real-agy --json
   ```
2. Verify all numbers in Sections 1 (`lines 9-20`), 3 (`lines 50-92`), and 4.1 (`lines 97-119`) of `docs/LIVE_MODE_LATENCY_AUDIT.md` match that exact snapshot.
3. Run the 14 M4 E2E tests and `antigravity.yaml` integrity check:
   ```bash
   .venv/bin/python -m pytest tests/e2e_live -k "f16 or t3_19 or t4_10" -o cache_dir=/tmp/pytest_cache_m4_r2 -v --tb=short
   sha256sum antigravity.yaml
   ```
4. **Invalidation conditions:** any mismatch between Sections 1, 3, and 4.1; `agy.brief_chars_before > 2994` (indicates `CHAT_DB_PATH` still leaking); any failure in the 14 `f16 or t3_19 or t4_10` tests; or any change to `antigravity.yaml` SHA-256 (`57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`).
