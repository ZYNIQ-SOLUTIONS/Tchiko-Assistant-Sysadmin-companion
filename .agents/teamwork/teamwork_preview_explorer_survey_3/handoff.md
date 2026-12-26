# Handoff Report — Survey Explorer 3 (Repo Layout, Chat Workflows & Baseline Tests)

## 1. Observation

- **Repository layout & counts:**
  - Root entrypoints & configs: `main.py` (1,471 lines), `config.py` (43 lines), `antigravity.yaml` (17 lines, `sha256: 57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`), `pyproject.toml` (86 lines), `IMPROVEMENTS.md` (161 lines), `Makefile` (87 lines), `run_tchiko.sh`.
  - `tchiko/`: **58 `.py` files** (50 top-level + 8 in `tchiko/remote/`).
  - `tests/`: **44 files** (41 `test_*.py` + 3 in `tests/rc/`).
  - `scripts/`: 3 shell scripts (`e2e_verify.sh`, `serve_live_stack.sh`, `serve_vllm_minicpm.sh`).
  - `benchmarks/`: 2 files (`bench_voice_latency.py`, `run_learning_benchmark.py`).
  - `config/`: 16 runtime/config files (including `settings.json`, `chat_sessions.db`, `environment.sqlite`, `environment.key`, `agent_memory.json`).
  - `docs/`: 15 Markdown docs/diagrams.
- **Compile status:**
  - `.venv/bin/python -m py_compile main.py config.py tchiko/*.py tchiko/remote/*.py benchmarks/*.py` exited 0 (`py_compile OK`).
  - `.venv/bin/python -m py_compile tests/*.py tests/rc/render_sigils.py` exited 0 (`tests py_compile OK`).
- **Pytest runner behavior:**
  - `.venv/bin/pytest` directly failed collection across all 11 core suites (`rc=2`, `ModuleNotFoundError: No module named 'tchiko'`) because `pyproject.toml` has no `[tool.pytest.ini_options] pythonpath = ["."]` entry.
  - `.venv/bin/python -m pytest` collected and ran all tests cleanly.
- **Core 11-suite combined pytest run** (`tests/test_antigravity_fast_execution.py`, `test_live_direct_action.py`, `test_live_mode.py`, `test_live_mode_speed.py`, `test_live_mode_enhancements.py`, `test_live_config.py`, `test_desktop_agent.py`, `test_noca_live.py`, `test_conversation.py`, `test_voice_engine.py`, `test_gtk_responsiveness.py`):
  - **201 passed, 1 failed**, 2 warnings, 6 subtests passed in `27.85s`.
  - Failure: `tests/test_voice_engine.py::TestUtteranceGenerationHooks::test_scheduled_partial_keeps_the_generation_of_its_audio` (`tests/test_voice_engine.py:524`, `AssertionError: False is not true` on `done.wait(2.0)`). Standalone `-k test_scheduled_partial_keeps_the_generation_of_its_audio` **PASSED in 0.05s**.
- **Per-file pytest across all 41 `tests/test_*.py` files:**
  - **34/41 files passed 100%**; **7 files had 1 failure each** (total across individual runs: **501 passed, 7 failed, 1 skipped**; full log at `.agents/teamwork/teamwork_preview_explorer_survey_3/pytest_per_file.log`).
  - The 7 failures:
    1. `tests/test_voice_engine.py:524` (`test_scheduled_partial_keeps_the_generation_of_its_audio`): `test_voice_engine.py:393` populates `model_probe_cache` 10s failure backoff; `tchiko/voice_engine.py:1693` (`has_live_stt_candidate`) returns `False` so `_schedule_partial_transcript` skips worker spawn.
    2. `tests/test_live_monitor.py:244` (`test_unreachable_speech_and_vision_servers_show_down`): host Ollama at `http://127.0.0.1:11434/api/tags` returns `lfm3-vl:2b`, so `_ollama_vision_status` (`tchiko/live_monitor.py:882`) reports `"fallback"` instead of `"down"`.
    3. `tests/test_live_upgrade.py:486` (`test_energy_fallback_scores_speech_above_silence`): `models/silero_vad.onnx` + `onnxruntime` exist on host, so `SileroVAD().backend` is `"silero-onnx"` instead of `"energy"`.
    4. `tests/test_remote_tunnel.py:138` (`test_named_tunnel_without_token_reports_error`): `config/environment.sqlite` contains a stored `cloudflare_tunnel_token`, read by `resolve_tunnel_token` (`tchiko/remote/tunnel.py:110`) even after `os.environ` keys are popped.
    5. `tests/test_maintainer_self_test.py:78` (`main.py:83`): `ConfigManager.__init__` binds `config_path=CONFIG_PATH` at import time, so patching `tchiko.config_manager.CONFIG_PATH` still loads uncommitted `config/settings.json` (`approve_all_system_permissions: true`).
    6. `tests/test_stabilization_hardening.py:93`: explicitly asserts `config/settings.json` has `approve_all_system_permissions: false`, failing against the active uncommitted `config/settings.json`.
    7. `tests/test_rc_playwright_smoke.py:47`: missing Playwright browser binary at `/home/level-78/.cache/ms-playwright/chromium_headless_shell-1259/chrome-headless-shell-linux64/chrome-headless-shell`.
- **`antigravity.yaml` mutation:**
  - Before tests: `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2` (`mode: autonomous`, `tool_execution_policy: always-proceed`).
  - After core pytest run: `5887b8b822cbf38a7808909bcc7df298ee4ca58d51b1284f5531901cfe8a881e` (`mode: supervised`, `tool_execution_policy: request-review`).
  - Per-file isolation identified **14 test files** that mutate `antigravity.yaml`: `test_antigravity_fast_execution.py`, `test_brain.py`, `test_config_disk_merge.py`, `test_conversation.py`, `test_env_store.py`, `test_ghost_edge_peek.py`, `test_live_direct_action.py`, `test_live_mode_enhancements.py`, `test_live_mode_speed.py`, `test_live_upgrade.py`, `test_noca_live.py`, `test_remote_tunnel.py`, `test_supervised_rbac_approval.py`, `test_voice_engine.py`.
  - Root cause: `ConfigManager._sync_antigravity_yaml()` (`tchiko/config_manager.py:1046-1082`) writes to module-global `ANTIGRAVITY_YAML_PATH` regardless of `self.config_path`.
  - Restored cleanly via `git checkout -- antigravity.yaml`; final hash verified `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.
- **Non-Live-Mode chat & GTK UI:**
  - `TchikoAgentEngine._handle_prompt` (`tchiko/agent_engine.py:680-704`) skips `TchikoVoiceEngine.stream_casual_reply` when `live_mode.enabled` and `voice.enabled` are `False`, preserving fast local `casual_chat`, `ConversationAnalyzer` pre-flight clarification (`PendingTask`), anaphora resolution, slash commands, autonomous Linux planners, and 4-task concurrency.
  - Observed minor GTK/UI responsiveness bottlenecks: `TchikoAssistantWindow._tick_avatars` (`tchiko/assistant_window.py:1140-1155`) calls `mini_avatar_img.refresh` every ~15ms even when hidden; `_flush_stream` (`assistant_window.py:1537-1552`) re-parses the full reply twice every `35ms` (chat + bubble); `_on_session_row_selected`/`_on_new_chat` (`assistant_window.py:806, 1242`) no-op while `_active_tasks` is non-empty; synchronous `ConfigManager.save()` runs on switches/combos in `settings_window.py:1182`.

## 2. Logic Chain

1. Observation of `antigravity.yaml` SHA-256 changing from `57f14a94...` to `5887b8b8...` during pytest + `ConfigManager._sync_antigravity_yaml` (`tchiko/config_manager.py:1076`) writing unconditionally to `ANTIGRAVITY_YAML_PATH` -> proves any test creating `ConfigManager(tmp_dir / "settings.json")` without patching `ANTIGRAVITY_YAML_PATH` (or without setting `config_path`-relative YAML / restoring it) will overwrite the repo's `antigravity.yaml` with `supervised_permissions_template()`.
2. Observation of `test_scheduled_partial_keeps_the_generation_of_its_audio` passing standalone (`0.05s`) but failing inside `test_voice_engine.py` (`done.wait(2.0)` False) + `test_voice_engine.py:393` calling unmocked `transcribe_wav` + `voice_engine.py:1693` checking `has_live_stt_candidate` -> proves process-global `model_probe_cache` 10s failure backoff from an earlier test causes `_schedule_partial_transcript` to return early.
3. Observation of the remaining 6 failures (`lfm3-vl:2b` on Ollama `:11434`, `models/silero_vad.onnx`, stored `cloudflare_tunnel_token` in `config/environment.sqlite`, uncommitted `config/settings.json` with `approve_all_system_permissions: true`, missing Chromium binary) -> proves all remaining baseline failures are deterministic host/uncommitted-state interactions, not regressions in Live Mode or Chat logic.
4. Observation of `_handle_prompt` (`agent_engine.py:646-1096`) and `assistant_window.py` -> establishes the exact non-Live-Mode chat invariants that any Live Mode fast-path refactor must preserve (specifically keeping `ConversationAnalyzer`, `PendingTask`, `casual_chat`, and `TchikoAssistantWindow` dispatch intact).

## 3. Caveats

- Only `.venv/bin/python -m pytest` on `tests/test_*.py` was executed; JS tests in `tests/rc/*.test.mjs` (`node --test`) and `scripts/e2e_verify.sh` were inspected but not executed.
- Line counts and module maps reflect the working tree as of `2026-12-26T08:02:00Z` (including active uncommitted edits listed by `git status -s`).
- `benchmarks/` scripts were read but not executed.

## 4. Conclusion

1. **Full inventory & baseline established** in `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_explorer_survey_3/survey_report.md`.
2. **Actionable recommendations for implementation/verification phases:**
   - **Prevent `antigravity.yaml` test mutation:** Consider guarding `ConfigManager._sync_antigravity_yaml()` so it only writes `PROJECT_ROOT / "antigravity.yaml"` when `self.config_path.resolve() == CONFIG_PATH.resolve()` (or write next to `self.config_path`), and/or add an autouse pytest fixture in `tests/conftest.py` (alongside `pythonpath = ["."]` in `pyproject.toml` if desired) so test runs never overwrite the tracked `antigravity.yaml`.
   - **Eliminate `test_voice_engine.py` flakiness:** Tests exercising `TchikoVoiceEngine` partial/STT scheduling should call `invalidate_model_probe_cache()` in `setUp`/`tearDown` (just as `test_live_direct_action.py` already does).
   - **Preserve non-Live-Mode chat workflows:** Keep `TchikoAgentEngine._handle_prompt` Tiers 1–5 and `ConversationAnalyzer` intact for typed chat and explicit Live Mode conversational/clarification requests, and gate `_tick_avatars` in `TchikoAssistantWindow` on `self.get_visible()`.

## 5. Verification Method

- Inspect full report: `.agents/teamwork/teamwork_preview_explorer_survey_3/survey_report.md`
- Inspect per-file pytest log: `.agents/teamwork/teamwork_preview_explorer_survey_3/pytest_per_file.log`
- Inspect core 11-suite log: `.agents/teamwork/teamwork_preview_explorer_survey_3/pytest_core.log`
- Verify `antigravity.yaml` is clean and unmodified:
  - `sha256sum antigravity.yaml` (expected `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`)
  - `git diff antigravity.yaml` (expected empty)
- Verify syntax & single-test standalone pass:
  - `.venv/bin/python -m py_compile main.py config.py tchiko/*.py tchiko/remote/*.py benchmarks/*.py`
  - `.venv/bin/python -m pytest -v tests/test_voice_engine.py -k test_scheduled_partial_keeps_the_generation_of_its_audio` (followed by checking `git diff antigravity.yaml` until test isolation is fixed).
