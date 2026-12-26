# BRIEFING — 2026-12-26T10:18:00Z

## Mission
Design exact per-turn attribution routing and VoiceStreamSession ownership in `main.py` (with legacy/mock fallback), and stabilize `_StandbyDispatchPool` for `test_t1_f11_02_dispatch_latency_under_5ms_p95`.

## 🔒 My Identity
- Archetype: explorer_m3_r5_3 (Read-Only Explorer)
- Roles: Investigation, Synthesis
- Working directory: /home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r5_3
- Original parent: 65ed4270-c8b9-4611-a154-1dfcb8ca2e6f
- Milestone: M3 Iteration 5

## 🔒 Key Constraints
- Read-only investigation — do NOT modify any repository files.
- Write only to working directory (`progress.md`, `handoff.md`, `BRIEFING.md`, `DISPATCH.md`).
- Update `progress.md` with `Last visited: [UTC timestamp]`.
- Send concise `send_message` to `65ed4270-c8b9-4611-a154-1dfcb8ca2e6f` when done.

## Current Parent
- Conversation ID: 65ed4270-c8b9-4611-a154-1dfcb8ca2e6f
- Updated: 2026-12-26T10:18:00Z

## Investigation State
- **Explored paths**:
  - `main.py` (`_StandbyWorker`, `_StandbyDispatchPool`, `TchikoApplication.__init__`, `_ensure_direct_dispatch_pool`, `_on_voice_transcript`, `_route_voice_transcript`, `_dispatch_live_prompt_to_agent`, `_voice_turns`, `_pop_matching_voice_turn_locked`, `_on_tchiko_response_ready`, `_on_agent_response_token`, `_on_agent_response_done`)
  - `tchiko/assistant_window.py` (`_ReplyTask`, `submit_live_prompt_off_gtk`, `_dispatch_prompt`, `_on_response_complete`)
  - `tchiko/agent_engine.py` (`_capture_tchiko_response`, `process_prompt_async`, `_handle_prompt`, `_run_agy_cli_stream_json`)
  - `tchiko/live_config.py`, `tchiko/noca_live.py`, `tchiko/voice_engine.py`, `tchiko/live_upgrade.py`, `tchiko/remote/service.py`
  - `tests/test_live_direct_action.py`, `tests/test_gtk_responsiveness.py`, `tests/e2e_live/conftest.py`, `tests/e2e_live/test_tier1_features.py`
  - `/tmp/review_m3_r4_real_engine_flip.py`, `/tmp/review_m3_r4_adversarial.py`, `/tmp/challenge_m3_r4_probes.py`, `/tmp/challenge_m3_r3_probes.py`, `/tmp/challenge_m3_r3_real_engine.py`, `/tmp/challenge_m3_r2_probes.py`, `/tmp/challenge_m3_r2_extra.py`, `/tmp/review_m3_r2_stress.py`
- **Key findings**:
  - Root cause of real-engine T2-first & 3+ interleaved failures: `agent_engine.py:636` gates `_wrapped_complete` on global `self.last_tchiko_response is None`, `agent_engine.py` shares a single `_on_tchiko_response` callback without per-turn `ContextVar`/kwarg routing, `assistant_window.py:1308` lacks per-turn `on_response_token`/`on_response_done`/`on_tchiko_response` kwargs, and `main.py` guesses turn identity via `turns[-1]`, `_suppressed_tchiko_resp_refs`, ignored `_tid`, and prompt matching.
  - Spy compatibility gotcha discovered: `review_m3_r4_real_engine_flip.py:125-126` & `challenge_m3_r4_probes.py:335-336` monkeypatch `app._on_agent_response_done` & `assistant_win.on_response_done` with 3-arg `_spy_done(prompt, full_reply, from_voice)` AND monkeypatch `engine._handle_prompt` with 11-arg `_fake_handle_prompt` (no `on_tchiko_response` kwarg, calling `engine._capture_tchiko_response`).
  - `_StandbyDispatchPool` `9.582ms` spike: `prewarm=2` exhausts when 2 workers are still in post-handover `show_speech_bubble`/`finally` before `_idle.append(self)` (`main.py:236, 1207`), forcing synchronous `_StandbyWorker(self)` OS thread creation under `self._lock`, plus unawaited prewarmed thread boot.
- **Unexplored areas**: None within assigned scope.

## Key Decisions Made
- Use `ContextVar` + optional per-turn kwargs across `agent_engine.py`, `assistant_window.py`, and `main.py` so real wiring gets 100% per-turn attribution while 3-arg `_spy_done`, 11-arg `_fake_handle_prompt`, 3-arg `submit_live_prompt_off_gtk` lambdas, and 2-arg `submit_inline_prompt` (`desktop_live_harness`) all work unchanged.
- Recommend `prewarm=4, max_idle=12` with `ready.wait` in `_StandbyDispatchPool.__init__` and skipping redundant `_sync_brief_state_attrs_locked` on non-brief turns.

## Artifact Index
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r5_3/DISPATCH.md` — dispatch log
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r5_3/progress.md` — liveness heartbeat
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r5_3/handoff.md` — final report
