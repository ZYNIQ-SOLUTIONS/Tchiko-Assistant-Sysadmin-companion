# Dispatch — Sub-Orchestrator M2 (Antigravity Warm Execution, Agent Fast Path & Config Isolation)

- **Parent Orchestrator ID**: `410c015f-dcd1-43eb-9955-8a0c566e047b`
- **Your Working Directory**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/sub_orch_m2`
- **Project Root**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`
- **Mandatory Reading**:
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md`
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/PROJECT.md`
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_explorer_survey_2/survey_report.md`
  - `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/teamwork_preview_explorer_survey_3/survey_report.md`

## Milestone M2 Scope
1. **Live Mode Direct-Execute & Brief/Follow-up Routing Helpers (`tchiko/live_config.py`, `tchiko/noca_live.py`, `tchiko/config_manager.py`)**:
   - Reconcile `tchiko/config_manager.py:252`: set `DEFAULT_SETTINGS["live_mode"]["command_path"] = "current"` (matching `config/settings.json`), and ensure `live_mode.direct_execute` defaults to `True` (opt-out only) while `silent_actions` remains `True` by default.
   - Add clean shared helpers in `tchiko/live_config.py`:
     - `direct_execute_enabled(config_data) -> bool`
     - `wants_live_brief_or_followup(transcript: str) -> bool` (detects explicit requests for brief, summary, explanation, follow-up, status update, or casual conversation so those reach the brief/follow-up/talk path on demand without slowing down default commands)
     - `should_use_direct_live_fast_path(config_data, transcript: str = "") -> bool` (True by default in Live Mode unless NOCA is explicitly enabled or user explicitly asks for brief/follow-up/chat or `direct_execute` is False).
2. **`WarmAgySession` Prewarm/Turn Synchronization (`tchiko/antigravity_runtime.py`)**:
   - Eliminate the race where `prewarm_async` holds `_turn_lock` during cold startup (~2.6-3.3s), causing an immediate `try_run_turn` to return `"busy"` and force `agent_engine.py` to spawn a duplicate cold `agy -p`.
   - Separate startup/init synchronization (e.g., `_init_lock` + `_ready_event`) from active turn execution, so if prewarm is in progress, `try_run_turn` waits cleanly for the already-warming session instead of spawning a second cold `agy`, while still failing fast or returning `"busy"` only when an actual user turn is executing.
   - Measure warm vs cold `agy` turn latency on this host (using `/home/level-78/.local/bin/agy`) and record in handoff!
3. **`TchikoAgentEngine` Live Direct Fast Path (`tchiko/agent_engine.py`)**:
   - Add `live_direct: bool = False` option to `process_prompt_async` / `_handle_prompt` (preserving 100% of existing non-Live-Mode chat behavior when `live_direct=False`!).
   - When `live_direct=True`:
     - Bypass `ConversationAnalyzer.analyze` (no `casual_chat` 1.5s fresh `TchikoVoiceEngine` instantiation, no `needs_clarification` stall).
     - Keep Turn-1 `_build_agy_prompt` lean (avoid slow SQLite Mem0 `search_memories` / heavy `OPERATING_RULES` bloat when unnecessary, while keeping essential `[LIVE MODE FAST EXECUTION]` / `VirtualRedCursor` context intact) and dispatch immediately to Antigravity (`_agy_turn` / SDK).
     - Keep RBAC (`is_command_allowed` / `is_path_allowed` / `requires_manual_review`), slash commands, and non-blocking async Mem0/memory saves intact.
4. **Prevent `antigravity.yaml` Test Mutation & Fix Pytest Path (`tchiko/config_manager.py`, `tests/conftest.py`, `pyproject.toml`)**:
   - Guard `ConfigManager._sync_antigravity_yaml()` so it only writes `PROJECT_ROOT / "antigravity.yaml"` when `self.config_path.resolve() == CONFIG_PATH.resolve()` (or if `ANTIGRAVITY_YAML_PATH` was explicitly patched away from `PROJECT_ROOT / "antigravity.yaml"`). Tests creating `ConfigManager(tmp / "settings.json")` will write `tmp / "antigravity.yaml"` or skip touching repo `antigravity.yaml`!
   - Add `tests/conftest.py` safeguard (and check `pyproject.toml` `[tool.pytest.ini_options] pythonpath = ["."]` so `.venv/bin/pytest` works directly too).

## Exclusive Write Ownership
You MAY ONLY modify/create code/test files in:
- `tchiko/antigravity_runtime.py`
- `tchiko/agent_engine.py`
- `tchiko/config_manager.py`
- `tchiko/noca_live.py`
- `tchiko/live_config.py`
- `tests/conftest.py`
- `tests/test_antigravity_fast_execution.py`
- `tests/test_live_config.py`
- `pyproject.toml`
(Do NOT touch `main.py`, `tchiko/voice_engine.py`, `tchiko/remote/service.py`, or leave `antigravity.yaml` mutated!)

## Verification Requirements
- Run `.venv/bin/python -m py_compile` on all modified files.
- Run `.venv/bin/python -m pytest -v tests/test_antigravity_fast_execution.py tests/test_live_config.py tests/test_noca_live.py tests/test_conversation.py tests/test_engine_and_tools.py tests/test_supervised_rbac_approval.py tests/test_config_disk_merge.py`.
- Verify `git diff antigravity.yaml` is empty and `antigravity.yaml` remains `mode: autonomous` / `tool_execution_policy: always-proceed`.
- Follow full Iteration Loop (3 Explorers -> 1 Worker with MANDATORY INTEGRITY WARNING -> 2 Reviewers -> 2 Challengers -> 1 Forensic Auditor) + `GATE_STATUS.md` + `SCOPE.md`.
