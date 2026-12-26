# BRIEFING — 2026-12-26T13:18:00Z

## Mission
Investigate all synchronous latency sources on `_on_voice_transcript` -> `_route_voice_transcript` -> `_ensure_direct_dispatch_pool` -> `_StandbyDispatchPool` in `main.py` (including the 5.44ms non-handover spike in sample 27, burst sizing `max_idle=12`, and `voice_engine.py:613-615` minor observation) and produce a verified handoff report with a concrete fix strategy.

## 🔒 My Identity
- Archetype: teamwork_preview_explorer
- Roles: explorer, synthesizer
- Working directory: /home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r11_3
- Original parent: 524f8352-8d2b-4f9e-918d-ff3ab8dcc03d
- Milestone: M3 Iteration 11

## 🔒 Key Constraints
- Read-only investigation — do NOT edit repository source code or tests
- Do not modify `antigravity.yaml`
- Maintain `progress.md` and `handoff.md` with verified `file:line` evidence chains
- Send concise completion message via `send_message` to `524f8352-8d2b-4f9e-918d-ff3ab8dcc03d`

## Current Parent
- Conversation ID: 524f8352-8d2b-4f9e-918d-ff3ab8dcc03d
- Updated: 2026-12-26T13:18:00Z

## Investigation State
- **Explored paths**: `main.py`, `tchiko/live_config.py`, `tchiko/noca_live.py`, `tchiko/live_mode.py`, `tchiko/live_upgrade.py`, `tchiko/live_guardrails.py`, `tchiko/live_verify.py`, `tchiko/live_action_timer.py`, `tchiko/voice_engine.py`, `tchiko/desktop_agent.py`, `tchiko/early_start.py`, `tchiko/virtual_cursor.py`, `tchiko/assistant_window.py`, `tchiko/live_monitor.py`, `tchiko/agent_engine.py`, `tchiko/brain.py`, `tchiko/screen_stream.py`, `tchiko/vision_ring.py`, `tchiko/remote/service.py`, `tests/e2e_live/conftest.py`, `tests/e2e_live/test_tier1_features.py`, `tests/test_live_direct_action.py`, `/tmp/challenge_m3_r5_pool_and_guardrails.py`.
- **Key findings**:
  1. Non-handover `5.44ms` spike (`task-182` sample 27) isolated to `should_use_direct_live_fast_path` -> `noca_experiment_enabled()` -> `_settings_command_path()` -> `CONFIG_PATH.stat()` (`tchiko/live_config.py:121-125`, `tchiko/noca_live.py:72-97`): measured `0.187-0.196ms` baseline (95% of `should_use_direct_live_fast_path`), spiking to `5.093ms` (`task-79` Run 3 `gen=19`) and `3.113ms` (`task-164` Run 2 `gen=30`) due to GIL release on `stat()` syscall (`5.0ms` `sys.getswitchinterval()` preemption).
  2. `submit_handover(..., pre_timeout_sec=0.02, handover_sec=0.001)` (`main.py:325-343, 1085-1098`) stalls `MainThread` up to `9.8-21.3ms` (`task-164` Run 3 `gen=37` even with `0.013ms` wakeup + `0.015ms` `w_pre`, `ho_wait=9.826ms`!), AND `f11_02` waits on `dispatched.wait()` so worker wakeup (`10.3-12.3ms` in `task-135` / `task-164`) also must stay `<5ms`.
  3. Thread leaks in `desktop_live_harness` (`tests/e2e_live/conftest.py:1074-1083`) and `TchikoAgentEngine.shutdown()` (`tchiko/agent_engine.py:307-316`): `132` threads after 1 F10-F14 run (`72` `tchiko-voice-direct`, `39` `tchiko-brain-scheduler`, `18` `tchiko-live-arm`), `366` threads after 3 runs, driving GIL/scheduler contention during `f11_02`.
  4. `_StandbyDispatchPool(prewarm=4, max_idle=12)` keeps `idle=4` for 40 sequential turns (`f11_02`) and caps `idle<=12` for 50 concurrent bursts (`challenge_m3_r5`), though `_StandbyWorker(self)` runs inside `self._lock` (`main.py:308`).
  5. `tchiko/voice_engine.py:613-615` verified minor non-blocking TTS edge case, out of scope for M3 R11 `<5ms` dispatch latency.
- **Unexplored areas**: None within M3 R11 scope.

## Key Decisions Made
- Concrete 4-part fix strategy formulated in `handoff.md` preserving `test_standby_dispatch_pool_shutdown_race_and_handover_under_pre_submit_jitter` and all F10-F14 contracts.

## Artifact Index
- `.agents/teamwork/explorer_m3_r11_3/DISPATCH.md` — Dispatch log
- `.agents/teamwork/explorer_m3_r11_3/BRIEFING.md` — Situational awareness
- `.agents/teamwork/explorer_m3_r11_3/progress.md` — Liveness heartbeat
- `.agents/teamwork/explorer_m3_r11_3/handoff.md` — Final 5-component investigation report
