# DISPATCH — `worker_m3_r5_desktop`

- **Parent**: `teamwork_preview_orchestrator_4` (`65ed4270-c8b9-4611-a154-1dfcb8ca2e6f`)
- **Working Directory**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/worker_m3_r5_desktop`
- **Authoritative Request**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md`
- **Exclusive Write Ownership**: `main.py`, `tchiko/agent_engine.py`, `tchiko/assistant_window.py`, `tests/test_live_direct_action.py`
- **Do NOT Modify**: `tchiko/remote/service.py`, `antigravity.yaml`, or any other file outside exclusive write ownership.

## 2026-12-26T10:15:08Z

- Role: `worker_m3_r5_desktop` for M3 Iteration 5 (Desktop Per-Turn Attribution & Final Stabilization)
- Tasks:
  1. `tchiko/agent_engine.py`: Per-turn `<tchiko_response>` capture via `_ACTIVE_TURN_CAPTURE` `ContextVar`, `on_tchiko_response` kw-only param on `process_prompt_async`, task-local `turn_captured_resp` with `turn_capture_lock` in `_worker()`, eager binding at all 3 `TchikoResponseStreamFilter` sites, concurrency-safe `last_tchiko_response = None` guard in `_handle_prompt`.
  2. `tchiko/assistant_window.py`: Preserve 4-arg `_attach_live_task_ui`, add `_task_done_callbacks[tid]` under `_task_seq_lock`, update `submit_live_prompt_off_gtk` to accept optional kw-only `on_response_token`, `on_response_done`, `on_tchiko_response` and return `Optional[int]`, forward `on_tchiko_response` via `inspect.signature`, guard `_on_tok_fast` with `_destroyed`, invoke per-turn `done_cb` in `_on_response_complete`.
  3. `main.py`: `_BOUND_VOICE_TURN` `ContextVar` + `_callable_accepts_kwargs`, lock `_bump_live_voice_turn`, clear `item["stream"] = None` & `_active_voice_stream_turn_id = None` on cancel, register `turn_entry` before dispatch, lock `_active_voice_stream` & `_active_voice_stream_turn_id`, per-turn closures + `inspect.signature` gating, strict 1:1 attribution in `_on_tchiko_response_ready`, `_on_agent_response_token`, `_on_agent_response_done` with clean legacy fallbacks, `_StandbyDispatchPool` `prewarm=4, max_idle=12` + `ready` Event.
  4. `tests/test_live_direct_action.py`: Add real engine + window + app tests for concurrent interleaved brief+silent turns, `VoiceStreamSession` isolation, duplicate prompts, `_StandbyDispatchPool` prewarm.
  5. Run full verification commands & 3x 76-test E2E suite; produce `handoff.md` and notify parent.
