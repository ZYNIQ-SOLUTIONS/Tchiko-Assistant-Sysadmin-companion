# Explorer Handoff Report — `explorer_m4_r2_1` (Milestone M4, Iteration 2)

**Core Findings**: Both `benchmarks/bench_live_mode_e2e.py:_isolated_bench_env()` and `tests/e2e_live/conftest.py:isolated_tchiko_env` miss `agent_engine_mod.CHAT_DB_PATH` (causing every `TchikoAgentEngine` turn to mutate `config/chat_sessions.db`), `system_tools_mod.AUDIT_LOG_PATH` (causing `LinuxSystemToolkit(cfg)` to append to `config/audit_log.jsonl`), and `LiveTelemetryStore` / `SemanticMemory` default bindings (causing `LiveModeController.__init__` to open `config/live_telemetry.sqlite` and `config/live_semantic.sqlite` before the caller overrides `live_mode.upgrade`). Patching those module globals and `__init__.__defaults__` / `__kwdefaults__` (with LIFO `try/finally` restoration) completely isolates `config/*` across `bench_live_mode_e2e.py`, `tests/e2e_live/`, and unit tests without breaking any existing test assertions.

---

## 1. Observation

### 1.1 Inventory of Every `config/*` Path in `tchiko/`

| `config/*` Path | Defining Module & Line | Reader / Writer Mechanism | Isolated in `bench_live_mode_e2e.py`? | Isolated in `tests/e2e_live/conftest.py`? |
|---|---|---|---|---|
| `config/chat_sessions.db` | `tchiko/chat_sessions.py:31` (`CHAT_DB_PATH`), imported by value at `tchiko/agent_engine.py:51` and passed at `:183`; default arg at `chat_sessions.py:115`; `brain.py:58,265` | `PerSessionMem0Store._connect()` (`chat_sessions.py:124-131`), `append_message()` (`agent_engine.py:654,679`), async `add_turn_memory()` (`:681-686`) | **PARTIAL / LEAK**: patches `chat_sessions_mod.CHAT_DB_PATH` (`:195`), `PerSessionMem0Store.__init__.__defaults__` (`:204`), `AdaptiveBrain.__init__.__defaults__` (`:211`), **omits `agent_engine_mod.CHAT_DB_PATH`** | **PARTIAL / LEAK**: patches `chat_sessions_mod.CHAT_DB_PATH` (`:127`), `PerSessionMem0Store.__init__.__defaults__` (`:138`), `AdaptiveBrain.__init__.__defaults__` (`:145`), **omits `agent_engine_mod.CHAT_DB_PATH`** |
| `config/audit_log.jsonl` | `tchiko/system_tools.py:37` (`AUDIT_LOG_PATH`); dynamic fallback at `:104`; `brain.py:56,266` | `LinuxSystemToolkit._append_audit_entry()` (`system_tools.py:106-140`) | **PARTIAL / LATENT**: patches `AdaptiveBrain.__init__.__defaults__` (`:212`), **omits `system_tools_mod.AUDIT_LOG_PATH`** and `:885` calls `LinuxSystemToolkit(cfg)` without `audit_log_path` | **PARTIAL / ACTIVE LEAK**: patches `AdaptiveBrain.__init__.__defaults__` (`:146`), **omits `system_tools_mod.AUDIT_LOG_PATH`** while `:937` (`desktop_live_harness`), `test_tier1_features.py:881,1648,1813,1840,1879`, and `test_tier2_boundaries.py:1359,1469` call `LinuxSystemToolkit(cfg)` |
| `config/live_telemetry.sqlite` | `tchiko/live_telemetry.py:17` (`DEFAULT_DB_PATH`), bound at `LiveTelemetryStore.__init__` (`:62`) | `LiveModeController.__init__` (`live_mode.py:126`) -> `LiveUpgradeRuntime(config)` (`live_upgrade.py:43`) -> `LiveTelemetryStore()` (`live_telemetry.py:65-67`) | **LEAK BEFORE OVERRIDE**: `:955` calls `LiveModeController(...)` *before* `:963` replaces `live_mode.upgrade` with `telemetry_path=tmp_path / "telemetry.jsonl"` | **LEAK BEFORE OVERRIDE**: `:1028` calls `LiveModeController(...)` *before* `:1038` replaces `live_mode.upgrade`; also `test_tier1_features.py:1408,1942` and `test_tier2_boundaries.py:1053,1097,1128` construct `LiveModeController` directly |
| `config/live_semantic.sqlite` (+ optional `config/chroma_live`) | `tchiko/semantic_memory.py:23` (`DEFAULT_MEM_PATH`), bound at `SemanticMemory.__init__` (`:49`) | `LiveModeController.__init__` (`live_mode.py:126`) -> `LiveUpgradeRuntime(config)` (`live_upgrade.py:44`) -> `SemanticMemory()` (`semantic_memory.py:53-74`) | **LEAK BEFORE OVERRIDE**: `:955` calls `LiveModeController(...)` *before* `:963` replaces `live_mode.upgrade` with `memory_path=tmp_path / "semantic_mem"` | **LEAK BEFORE OVERRIDE**: `:1028` calls `LiveModeController(...)` *before* `:1038` replaces `live_mode.upgrade`; `test_tier1_features.py:610` and `test_tier2_boundaries.py:398,415` also call `LiveUpgradeRuntime(cfg, telemetry_path=...)` *without* `memory_path` |
| `config/live_reflection_rules.json` & `config/live_lora_export.jsonl` | `tchiko/live_reflection.py:15-16` (`DEFAULT_EXPORT`, `DEFAULT_RULES`), bound at `:47,65-66` | `IdleReflectionScheduler._loop()` (`live_reflection.py:123`) calls `run_reflection(self.store)` after `idle_sec=45.0` using `__kwdefaults__` | **LATENT**: `run_reflection.__kwdefaults__` & `DEFAULT_RULES`/`DEFAULT_EXPORT` unpatched (only dormant because bench runs < 45s) | **LATENT**: same |
| `config/screencast_token.txt` | `tchiko/screen_stream.py:30` (`RESTORE_TOKEN_PATH`), bound at `LiveScreenStream.__init__` (`:86`) | `DesktopVisionAgent.__init__` (`desktop_agent.py:1580`) constructs `LiveScreenStream()`; written only if real PipeWire portal session runs | **LATENT**: `arm_live_vision` stubbed (`:894`), but `RESTORE_TOKEN_PATH` / `__defaults__` unpatched | **LATENT**: `arm_live_vision` stubbed (`:941`), but `RESTORE_TOKEN_PATH` / `__defaults__` unpatched |
| `config/agent_memory.json` | `tchiko/agent_engine.py:100` (`MEMORY_FILE`), `brain.py:57,267` | `TchikoAgentEngine._load_memory()`/`:551`, `_save_memory()`/`:565-571` | **ISOLATED**: `:193,213` | **ISOLATED**: `:125,147` |
| `config/desktop_macros.json` | `tchiko/desktop_agent.py:56,443` (`MACROS_PATH`), `brain.py:59,268` | `DesktopVisionAgent.__init__` (`desktop_agent.py:1578`) -> `DesktopActionRecorder()` | **ISOLATED**: `:194,203,214` | **ISOLATED**: `:126,137,148` |
| `config/brain_knowledge.json` & `config/brain_history.jsonl` | `tchiko/brain.py:54-55,263-264` | `AdaptiveBrain._save_state()` (`brain.py:381-391`), `start_scheduler` (`brain.py:445` runs startup consolidation after 1.5s if `not self._items` even when `brain_auto_consolidate=False`) | **ISOLATED via `__defaults__`**: `:205-215` (module constants `brain_mod.*` not patched) | **ISOLATED via `__defaults__`**: `:139-149` (module constants `brain_mod.*` not patched) |
| `config/environment.sqlite` & `config/environment.key` | `tchiko/env_store.py:182` (`_active_dir = PROJECT_ROOT / "config"`) | `ConfigManager.__init__` calls `bind_store_dir(self.config_path.parent)` (`config_manager.py:335-336`) | **ISOLATED**: `:183,260` + `ConfigManager(cfg_path)` (`reset_store_cache()` not called) | **ISOLATED**: `:121,187` + `ConfigManager(cfg_path)` |
| `config/rc_pair.json` | `tchiko/remote/service.py:184` | `RemoteControlService(..., pair_store_path=...)` | **ISOLATED**: explicit `pair_store_path=tmp_path / "rc_pair.json"` at `:1631` | **ISOLATED**: explicit `pair_store_path=tmp / "rc_pair.json"` at `:1338` |
| `config/settings.json` & `antigravity.yaml` | `tchiko/config_manager.py:40-43` | `ConfigManager` reads `CONFIG_PATH` dynamically (`:322`); `sync_antigravity_yaml` checks `ANTIGRAVITY_YAML_PATH` (`:1085-1097`) | **ISOLATED**: `:191-192,202,269-278` | **ISOLATED**: `:90-104,123-124,136,192-197` |
| `config/voice_sample.wav` | `tchiko/tts_runtime.py:52` | Read-only fallback path in `default_voice_sample_path()` | Read-only | Read-only |

### 1.2 Modules Explicitly Checked for Hidden `config/` Writes
- **`tchiko/experiences.py`**: Line `41` defines `EXPERIENCES_DIR = PROJECT_ROOT / "experiences"` (not under `config/`). `bench_live_mode_e2e.py:887` and `tests/e2e_live/conftest.py:938` pass `experiences_dir=tmp_path / "experiences"` explicitly. (`test_tier1_features.py:881,1813,1840,1879` and `test_tier2_boundaries.py:1469` omit `experiences_dir`, touching `PROJECT_ROOT / "experiences"` rather than `config/`.)
- **`tchiko/watchdog.py`**: Lines `1-270` inspect `/proc/*/stat`, `os.statvfs`, `systemctl --failed`, `journalctl -f`, and TLS sockets. Zero writes to `config/` or disk.
- **`tchiko/live_monitor.py`**: Only performs HTTP `urllib.request.urlopen` probes (`:291,384,411`) and read-only path checks (`_resolve_sample_path`, `_silero_fingerprint`). Zero writes to `config/`.

### 1.3 Direct Observations of Downstream Test Behavior
- `tests/test_live_upgrade.py:71-74` instantiates zero-arg `cfg = ConfigManager()` specifically to inspect tracked `config/settings.json` (`test_tracked_settings_no_longer_default_to_lfm3_audio`).
- `tests/test_maintainer_self_test.py:68-69` patches `tchiko.config_manager.CONFIG_PATH` and `main.CONFIG_PATH` directly.
- `tests/test_antigravity_fast_execution.py:671-675`, `tests/test_live_direct_action.py:1022-1034`, and `tests/test_remote_live_fast_path.py:550-558` use nested `patch("tchiko.agent_engine.CHAT_DB_PATH", ...)` / `patch.object(agent_engine, "CHAT_DB_PATH", ...)` and `patch.object(brain_mod, "DEFAULT_AUDIT_LOG_PATH", ...)`.
- `tests/test_engine_and_tools.py:30-31`, `tests/test_live_mode.py:73,354-355`, `tests/test_remote_e2e.py:34-35`, `tests/test_rc_live_ui.py:53-54`, `tests/test_rc_playwright_smoke.py:31-32`, `tests/test_stabilization_hardening.py:198-199` construct `LinuxSystemToolkit(cfg)`, `TchikoAgentEngine(cfg, tk)`, and `LiveModeController(cfg, ...)` without patching `agent_engine.CHAT_DB_PATH`, `system_tools.AUDIT_LOG_PATH`, `MEMORY_FILE`, `LiveTelemetryStore`, or `SemanticMemory`.
- `tests/conftest.py:37-67` (`_isolate_global_test_state`, `autouse=True`) currently isolates only `env_store.active_store_dir()`, probe caches, and `REPO_ANTIGRAVITY_YAML_PATH`.

---

## 2. Logic Chain

1. **Why `config/chat_sessions.db` mutates**: `tchiko/agent_engine.py:51` binds `CHAT_DB_PATH` by value at import time (`from .chat_sessions import CHAT_DB_PATH, PerSessionMem0Store`) and line `183` passes `db_path=CHAT_DB_PATH` explicitly. Patching `chat_sessions_mod.CHAT_DB_PATH` and `PerSessionMem0Store.__init__.__defaults__` leaves `agent_engine_mod.CHAT_DB_PATH` pointing at `PROJECT_ROOT / "config" / "chat_sessions.db"`. Every `TchikoAgentEngine` constructed by `bench_live_mode_e2e.py` or `tests/e2e_live` therefore opens the live DB, creates a session, writes user/assistant messages (`agent_engine.py:654,679`), spawns `tchiko-mem0-add` (`:681-686`), and causes `_build_context_brief(..., live_direct=False)` at `bench_live_mode_e2e.py:1452` to recall production Mem0 memories.
2. **Why `config/audit_log.jsonl` mutates**: `LinuxSystemToolkit.__init__` (`system_tools.py:104`) falls back to `system_tools.AUDIT_LOG_PATH` whenever `audit_log_path` is `None`. Neither `bench_live_mode_e2e.py` nor `tests/e2e_live/conftest.py` patches `system_tools_mod.AUDIT_LOG_PATH`, and their stack builders (`:885`, `:937`) omit `audit_log_path=tmp_path / "audit_log.jsonl"`.
3. **Why `config/live_telemetry.sqlite` and `config/live_semantic.sqlite` are touched before override**: `LiveModeController.__init__` (`live_mode.py:126`) instantiates `LiveUpgradeRuntime(config)` immediately before callers (`bench_live_mode_e2e.py:963`, `tests/e2e_live/conftest.py:1038`) replace `live_mode.upgrade`. Inside `LiveUpgradeRuntime.__init__` (`live_upgrade.py:43-44`), `LiveTelemetryStore()` and `SemanticMemory()` use default arguments bound at import time (`live_telemetry.py:62`, `semantic_memory.py:49`), immediately creating/opening SQLite files in `config/`.
4. **Why `tests/conftest.py` should isolate runtime/DB globals *without* touching `CONFIG_PATH`**: Patching `CONFIG_PATH` or `ConfigManager.__init__.__defaults__` in `tests/conftest.py` would interfere with `tests/test_live_upgrade.py:71` and `tests/test_maintainer_self_test.py:68-69`. By contrast, isolating `agent_engine_mod.CHAT_DB_PATH`, `chat_sessions_mod.CHAT_DB_PATH`, `PerSessionMem0Store.__init__.__defaults__`, `system_tools_mod.AUDIT_LOG_PATH`, `agent_engine_mod.MEMORY_FILE`, `desktop_agent_mod.MACROS_PATH`, `AdaptiveBrain.__init__.__defaults__`, `LiveTelemetryStore.__init__.__defaults__`, and `SemanticMemory.__init__.__defaults__` inside a temp directory in `tests/conftest.py` (with LIFO `try/finally` restoration) protects `config/*` across all unit tests too—inner `with patch(...)` calls in `test_antigravity_fast_execution.py` and `test_live_direct_action.py` still override and restore cleanly.

---

## 3. Caveats

- This investigation was strictly read-only per dispatch instructions; the recommended patch snippets below were verified against live source lines via `view_file`/`grep_search` but not applied or executed.
- `benchmarks/bench_live_mode_e2e.py` also has an unrelated thread-leak issue documented by `challenger_m4_1` (`_LocalMockSttServer.stop()` + `model_probe_cache._http_pool` / `close_realtime_ws_pool` cleanup) which is outside this `config/*` path audit.
- Note on `tchiko/agent_engine.py:681-686`: `process_prompt_async` spawns a daemon thread (`tchiko-mem0-add`) that calls `self.sessions.add_turn_memory` after `on_complete`. Once `agent_engine_mod.CHAT_DB_PATH` is isolated to `tmp_path / "chat_sessions.db"`, any in-flight write hits `tmp_path` (never `config/`), though in `bench_live_mode_e2e.py` setting `PerSessionMem0Store.__init__.__defaults__ = (db_path, False)` (or `use_embeddings=False` when offline) also avoids any background Ollama HTTP probe during teardown if local Ollama is reachable.

---

## 4. Conclusion & Exact Patch Strategy

### 4.1 `benchmarks/bench_live_mode_e2e.py` (Minimal, Rollback-Safe Patch)

1. **Imports** (around lines `54-60`, `69-71`, `93`):
   Add module imports alongside existing `agent_engine_mod` / `chat_sessions_mod`:
   - `import tchiko.brain as brain_mod`
   - `import tchiko.live_reflection as live_reflection_mod`
   - `import tchiko.live_telemetry as live_telemetry_mod`
   - `import tchiko.screen_stream as screen_stream_mod`
   - `import tchiko.semantic_memory as semantic_memory_mod`
   - `import tchiko.system_tools as system_tools_mod`
   - Import `LiveTelemetryStore` (`tchiko.live_telemetry`), `SemanticMemory` (`tchiko.semantic_memory`), `LiveScreenStream` (`tchiko.screen_stream`), `maybe_export_jsonl, run_reflection` (`tchiko.live_reflection`).

2. **`_isolated_bench_env()` (`benchmarks/bench_live_mode_e2e.py:176-267`)**:
   Define temp paths:
   ```python
   audit_path = tmp_path / "audit_log.jsonl"
   telemetry_path = tmp_path / "live_telemetry.sqlite"
   semantic_path = tmp_path / "live_semantic.sqlite"
   brain_knowledge_path = tmp_path / "brain_knowledge.json"
   brain_history_path = tmp_path / "brain_history.jsonl"
   reflect_rules_path = tmp_path / "live_reflection_rules.json"
   reflect_export_path = tmp_path / "live_lora_export.jsonl"
   screencast_token_path = tmp_path / "screencast_token.txt"
   ```
   Save & patch module attributes (before `try:`):
   - `orig_engine_db_path = agent_engine_mod.CHAT_DB_PATH` -> `agent_engine_mod.CHAT_DB_PATH = db_path`
   - `orig_audit_path = system_tools_mod.AUDIT_LOG_PATH` -> `system_tools_mod.AUDIT_LOG_PATH = audit_path`
   - `orig_tel_db_path = live_telemetry_mod.DEFAULT_DB_PATH` -> `live_telemetry_mod.DEFAULT_DB_PATH = telemetry_path`
   - `orig_sem_mem_path = semantic_memory_mod.DEFAULT_MEM_PATH` -> `semantic_memory_mod.DEFAULT_MEM_PATH = semantic_path`
   - `orig_refl_rules = live_reflection_mod.DEFAULT_RULES` -> `live_reflection_mod.DEFAULT_RULES = reflect_rules_path`
   - `orig_refl_export = live_reflection_mod.DEFAULT_EXPORT` -> `live_reflection_mod.DEFAULT_EXPORT = reflect_export_path`
   - `orig_token_path = screen_stream_mod.RESTORE_TOKEN_PATH` -> `screen_stream_mod.RESTORE_TOKEN_PATH = screencast_token_path`
   - `orig_brain_paths = (brain_mod.BRAIN_KNOWLEDGE_PATH, brain_mod.BRAIN_HISTORY_PATH, brain_mod.DEFAULT_AUDIT_LOG_PATH, brain_mod.DEFAULT_MEMORY_PATH, brain_mod.DEFAULT_CHAT_DB_PATH, brain_mod.DEFAULT_MACROS_PATH)` -> assign corresponding `tmp_path` paths.

   Save & patch default-argument bindings (`__defaults__` / `__kwdefaults__`):
   - `orig_tel_defaults = LiveTelemetryStore.__init__.__defaults__` -> `LiveTelemetryStore.__init__.__defaults__ = (telemetry_path,)`
   - `orig_sem_defaults = SemanticMemory.__init__.__defaults__` -> `SemanticMemory.__init__.__defaults__ = (semantic_path,)`
   - `orig_screen_defaults = LiveScreenStream.__init__.__defaults__` -> `LiveScreenStream.__init__.__defaults__ = (960, 72, screencast_token_path, None)`
   - `orig_export_defaults = maybe_export_jsonl.__defaults__` -> `maybe_export_jsonl.__defaults__ = (reflect_export_path,)`
   - `orig_refl_kwdefaults = dict(run_reflection.__kwdefaults__ or {})` -> `run_reflection.__kwdefaults__["rules_path"] = reflect_rules_path` and `run_reflection.__kwdefaults__["export_path"] = reflect_export_path`

   In `yield` dict: include `"audit_log_path": audit_path`, `"telemetry_path": telemetry_path`, `"semantic_path": semantic_path`.

   In `finally:` (reverse order before `tmp_ctx.cleanup()`):
   - Restore `LiveTelemetryStore.__init__.__defaults__`, `SemanticMemory.__init__.__defaults__`, `LiveScreenStream.__init__.__defaults__`, `maybe_export_jsonl.__defaults__`, `run_reflection.__kwdefaults__`
   - Restore `agent_engine_mod.CHAT_DB_PATH`, `system_tools_mod.AUDIT_LOG_PATH`, `live_telemetry_mod.DEFAULT_DB_PATH`, `semantic_memory_mod.DEFAULT_MEM_PATH`, `live_reflection_mod.DEFAULT_RULES`, `live_reflection_mod.DEFAULT_EXPORT`, `screen_stream_mod.RESTORE_TOKEN_PATH`, and `brain_mod.*`
   - Also call `env_store_mod.reset_store_cache()` before/after `bind_store_dir(prev_store_dir)` so cached `EnvStore` handles to `tmp_path` are evicted.

3. **`_build_headless_stack()` (`benchmarks/bench_live_mode_e2e.py:885, 963-967`)**:
   - Line `885`: pass explicitly: `toolkit = LinuxSystemToolkit(cfg, audit_log_path=env["audit_log_path"])`
   - Lines `963-967`: use `telemetry_path=env["telemetry_path"]` and `memory_path=env["semantic_path"]` (or keep `tmp_path / ...`; either way, `:955` `LiveModeController(...)` is now already isolated by `LiveTelemetryStore.__init__.__defaults__` and `SemanticMemory.__init__.__defaults__` before line `963` runs).

### 4.2 `tests/e2e_live/conftest.py` (`isolated_tchiko_env` + `desktop_live_harness`)

- Apply the exact same isolation via `monkeypatch.setattr(...)` + `try/finally` `__defaults__`/`__kwdefaults__` restoration inside `isolated_tchiko_env` (`tests/e2e_live/conftest.py:123-190`):
  - `monkeypatch.setattr(agent_engine_mod, "CHAT_DB_PATH", db_path)`
  - `monkeypatch.setattr(system_tools_mod, "AUDIT_LOG_PATH", audit_path)`
  - `monkeypatch.setattr(live_telemetry_mod, "DEFAULT_DB_PATH", telemetry_path)`
  - `monkeypatch.setattr(semantic_memory_mod, "DEFAULT_MEM_PATH", semantic_path)`
  - `monkeypatch.setattr(live_reflection_mod, "DEFAULT_RULES", reflect_rules_path)`
  - `monkeypatch.setattr(live_reflection_mod, "DEFAULT_EXPORT", reflect_export_path)`
  - `monkeypatch.setattr(screen_stream_mod, "RESTORE_TOKEN_PATH", screencast_token_path)`
  - `monkeypatch.setattr(brain_mod, ...)` for all 6 `brain.py` path globals
  - Save/patch/restore `LiveTelemetryStore.__init__.__defaults__`, `SemanticMemory.__init__.__defaults__`, `LiveScreenStream.__init__.__defaults__`, `maybe_export_jsonl.__defaults__`, `run_reflection.__kwdefaults__`
  - Call `env_store_mod.reset_store_cache()` in `finally:` alongside `bind_store_dir(prev_store_dir)`
  - In `desktop_live_harness` (`:937`), pass `toolkit = LinuxSystemToolkit(cfg, audit_log_path=isolated_tchiko_env["audit_log_path"])`.
- **Compatibility**: Preserves every existing E2E test; stops `tests/e2e_live/` from mutating `config/chat_sessions.db`, `config/audit_log.jsonl`, `config/live_telemetry.sqlite`, and `config/live_semantic.sqlite`.

### 4.3 `tests/conftest.py` (`_isolate_global_test_state`)

- **Yes — recommended with a strict boundary**: isolate DB/log/runtime globals in `tests/conftest.py` using a `tempfile.TemporaryDirectory(prefix="tchiko_pytest_")` + `try/finally` restoration for:
  - `agent_engine.CHAT_DB_PATH`, `chat_sessions.CHAT_DB_PATH`, `PerSessionMem0Store.__init__.__defaults__`
  - `system_tools.AUDIT_LOG_PATH`
  - `agent_engine.MEMORY_FILE`, `desktop_agent.MACROS_PATH`, `DesktopActionRecorder.__init__.__defaults__`
  - `AdaptiveBrain.__init__.__defaults__` + `brain.*` path globals
  - `LiveTelemetryStore.__init__.__defaults__`, `SemanticMemory.__init__.__defaults__`, `LiveScreenStream.__init__.__defaults__`
- **Do NOT** patch `config_manager.CONFIG_PATH`, `config_manager.ANTIGRAVITY_YAML_PATH`, or `ConfigManager.__init__.__defaults__` in `tests/conftest.py`, because `tests/test_live_upgrade.py:71-74` and `tests/test_maintainer_self_test.py:68-69` rely on `ConfigManager` defaulting to `CONFIG_PATH` unless explicitly overridden.

---

## 5. Verification Method

After applying the patches to `benchmarks/bench_live_mode_e2e.py`, `tests/e2e_live/conftest.py`, and `tests/conftest.py`:

```bash
# 1. Verify EVERY file in config/ and antigravity.yaml stays byte-identical across offline & real-agy benchmark runs
sha256sum antigravity.yaml config/* > /tmp/cfg_before.sha256
.venv/bin/python benchmarks/bench_live_mode_e2e.py --json >/dev/null
.venv/bin/python benchmarks/bench_live_mode_e2e.py --real-agy --json >/dev/null
sha256sum -c /tmp/cfg_before.sha256

# 2. Verify clean-DB context brief size (should no longer recall production Mem0 memories)
.venv/bin/python benchmarks/bench_live_mode_e2e.py --json | .venv/bin/python -c '
import json, sys; r = json.load(sys.stdin)
print("brief_chars_before=", r["agy"]["brief_chars_before"], "brief_chars_after=", r["agy"]["brief_chars_after"])
assert r["sla_passed"] is True
'

# 3. Verify EVERY file in config/ and antigravity.yaml stays byte-identical across E2E + unit suites
sha256sum antigravity.yaml config/* > /tmp/cfg_before_tests.sha256
.venv/bin/python -m pytest tests/e2e_live -o cache_dir=/tmp/pytest_cache_verify -v --tb=short
.venv/bin/python -m pytest tests/test_live_upgrade.py tests/test_maintainer_self_test.py tests/test_antigravity_fast_execution.py tests/test_live_direct_action.py tests/test_engine_and_tools.py tests/test_live_mode.py tests/test_remote_e2e.py -o cache_dir=/tmp/pytest_cache_verify -v --tb=short
sha256sum -c /tmp/cfg_before_tests.sha256
rm -f /tmp/cfg_before.sha256 /tmp/cfg_before_tests.sha256
```

**Invalidation conditions**: Any `FAILED` checksum in `sha256sum -c`, any new file created under `config/`, or any failure in the pytest suites above invalidates the fix.
