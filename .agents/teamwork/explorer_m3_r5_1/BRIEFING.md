# BRIEFING — 2026-12-26T10:09:11Z

## Mission
Design a rock-solid, backward-compatible per-turn `<tchiko_response>` capture and callback mechanism for concurrent turns in `tchiko/agent_engine.py`.

## 🔒 My Identity
- Archetype: Explorer (Read-Only)
- Roles: Investigation, Synthesis
- Working directory: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r5_1`
- Original parent: `65ed4270-c8b9-4611-a154-1dfcb8ca2e6f`
- Milestone: M3 Iteration 5

## 🔒 Key Constraints
- Read-only investigation — do NOT modify repository files
- Write only to `.agents/teamwork/explorer_m3_r5_1/` (`progress.md`, `handoff.md`, `BRIEFING.md`, `DISPATCH.md`)
- Update `progress.md` with `Last visited: [UTC timestamp]`
- Preserve all M2 `live_direct` / `ConversationAnalyzer` / non-Live chat invariants

## Current Parent
- Conversation ID: `65ed4270-c8b9-4611-a154-1dfcb8ca2e6f`
- Updated: 2026-12-26T10:13:00Z

## Investigation State
- **Explored paths**:
  - `.agents/teamwork/ORIGINAL_REQUEST.md`, `PROJECT.md`
  - `.agents/teamwork/reviewer_m3_r4_1/handoff.md`, `.agents/teamwork/challenger_m3_r4_1/handoff.md`
  - `tchiko/agent_engine.py` (full inspection of `process_prompt_async`, `_handle_prompt`, `_agy_turn`, `_capture_tchiko_response`, `set_tchiko_response_callback`, `TchikoResponseStreamFilter` sites, `_try_external_llm_with_tools`, `_run_agy_cli_stream_json`)
  - `tchiko/antigravity_runtime.py` (`WarmAgySession`, `WarmSdkAgent`)
  - `tchiko/conversation.py` (`TchikoResponse`, `TchikoResponseStreamFilter`, `parse_tchiko_response_tag`, `strip_tchiko_response_tags`)
  - `tchiko/assistant_window.py`, `main.py`, `tchiko/remote/service.py`
  - `tests/e2e_live/conftest.py`, `tests/test_antigravity_fast_execution.py`, `tests/test_conversation.py`, `tests/test_gtk_responsiveness.py`, `tests/test_live_direct_action.py`, `tests/test_live_mode_enhancements.py`, `tests/test_remote_live_fast_path.py`, `tests/test_security_and_enhancements.py`, `tests/e2e_live/test_tier{1,2,3,4}_*.py`
  - `/tmp/review_m3_r4_real_engine_flip.py`, `/tmp/challenge_m3_r4_probes.py`
- **Key findings**:
  - Shared `self.last_tchiko_response` (`agent_engine.py:172, 320, 636, 715`) and unattributed `self._on_tchiko_response` (`173, 317, 321`) break concurrent turns on BOTH non-streaming `_wrapped_complete` (`636`, `review_m3_r4_real_engine_flip.py`, `1E-i`) and streaming `TchikoResponseStreamFilter` (`932, 978, 2102`, `1E-iii`).
  - `WarmSdkAgent.try_run_turn` (`antigravity_runtime.py:733`) runs `_coro()` via `asyncio.run_coroutine_threadsafe` on `tchiko-ag-sdk-loop`, which does NOT copy `ContextVar` — so binding `turn_capture = _ACTIVE_TURN_CAPTURE.get() or self._capture_tchiko_response` at the `TchikoResponseStreamFilter` instantiation sites (`932, 978, 2102`) is essential alongside `_ACTIVE_TURN_CAPTURE` in `_capture_tchiko_response`.
  - `_handle_prompt` and `_agy_turn` signatures must NOT add required/unconditional new kwargs because `tests/test_conversation.py:244` (`fake_agy_turn`) and `review_m3_r4_real_engine_flip.py:128` / `challenge_m3_r4_probes.py:338` (`_fake_handle_prompt`) do not accept `**kwargs`.
  - Callback payload type must remain `TchikoResponse` (`Callable[[TchikoResponse], None]`) to preserve `.tone` and `.text`.
- **Unexplored areas**: None within assigned scope.

## Key Decisions Made
- Recommend `on_tchiko_response: Optional[Callable[[TchikoResponse], None]] = None` on `process_prompt_async` + task-local `turn_captured_resp` in `_worker()` + `_ACTIVE_TURN_CAPTURE` `ContextVar` + eager binding at `TchikoResponseStreamFilter` sites (`932, 978, 2102`) + guarded `self.last_tchiko_response = None` reset (`len(self._active_tasks) <= 1`).

## Artifact Index
- `.agents/teamwork/explorer_m3_r5_1/DISPATCH.md` — dispatch log
- `.agents/teamwork/explorer_m3_r5_1/BRIEFING.md` — persistent working memory
- `.agents/teamwork/explorer_m3_r5_1/progress.md` — heartbeat log
- `.agents/teamwork/explorer_m3_r5_1/handoff.md` — final report
