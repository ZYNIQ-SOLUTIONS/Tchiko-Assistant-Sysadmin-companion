# BRIEFING — 2026-12-26T17:13:30Z

## Mission
Investigate M3 Iteration 11: E2E test expectations (`test_t1_f11_02`, `test_t1_f11_06`), `desktop_live_harness` teardown & thread leakage across F10–F14, and references to `submit_handover`/`_direct_dispatch_pool`/`_StandbyDispatchPool` across tests and adversarial probes before modifying `main.py`.

## 🔒 My Identity
- Archetype: explorer (`teamwork_preview_explorer`)
- Roles: investigator, synthesizer
- Working directory: /home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r11_2
- Original parent: 524f8352-8d2b-4f9e-918d-ff3ab8dcc03d
- Milestone: M3 Iteration 11

## 🔒 Key Constraints
- Read-only investigation — do NOT implement or edit repo code
- Maintain `progress.md` (`Last visited: ...`) and write `handoff.md` in working directory
- Send concise completion message via `send_message` to `524f8352-8d2b-4f9e-918d-ff3ab8dcc03d`

## Current Parent
- Conversation ID: 524f8352-8d2b-4f9e-918d-ff3ab8dcc03d
- Updated: 2026-12-26T17:13:30Z

## Investigation State
- **Explored paths**:
  - `tests/e2e_live/test_tier1_features.py` (F10–F14, `test_t1_f11_02`, `test_t1_f11_06`)
  - `tests/e2e_live/conftest.py` (`isolated_tchiko_env`, `desktop_live_harness`, `remote_live_harness`)
  - `main.py` (`_StandbyWorker`, `_StandbyDispatchPool`, `submit_handover`, `_route_voice_transcript`, `_dispatch_live_prompt_to_agent`, `quit`)
  - `tchiko/agent_engine.py`, `tchiko/brain.py`, `tchiko/live_mode.py`, `tchiko/screen_stream.py`, `tchiko/voice_engine.py`, `tchiko/desktop_agent.py`, `tchiko/live_upgrade.py`, `tchiko/vision_ring.py`, `tchiko/live_reflection.py`
  - `tests/test_live_direct_action.py`, `tests/test_live_mode_speed.py`, `/tmp/challenge_m3_*.py`, `/tmp/review_m3_*.py`
- **Key findings**:
  - Running F10–F14 E2E tests leaks 131 daemon threads (`72` `tchiko-voice-direct`, `39` `tchiko-brain-scheduler`, `18` `tchiko-live-arm`, `1` `process_request_thread`, `1` `_machine_profile`) because `desktop_live_harness` does not shut down `app._direct_dispatch_pool`, stub `desktop_agent.arm_live_vision`, or stop `engine.brain`, and `TchikoAgentEngine.shutdown()` omits `self.brain.stop_scheduler()`.
  - `tests/test_live_direct_action.py:702-730` injects `time.sleep(0.003)` into `set_agent_busy` and requires `_on_voice_transcript` to wait until `submit_inline_prompt` executes `completion_event.clear()`. Setting `pre_timeout_sec=0.0, handover_sec=0.0` blindly would break that unit test.
  - `/tmp/challenge_m3_r5_pool_and_guardrails.py` and `/tmp/challenge_m3_r6_edge.py` directly exercise `submit_handover` and `_handover_event`.
- **Unexplored areas**: None within scope.

## Key Decisions Made
- Recommended two-part fix: (1) eliminate all 131 leaked threads in `tchiko/agent_engine.py` + `tests/e2e_live/conftest.py`, and (2) cap `pre_timeout_sec=0.004, handover_sec=0.0005` in `main.py:1092-1093` + hoist per-call imports in `_route_voice_transcript`, keeping `_StandbyDispatchPool.submit_handover` and `tests/test_live_direct_action.py:702-730` 100% green.

## Artifact Index
- `.agents/teamwork/explorer_m3_r11_2/DISPATCH.md` — Dispatch message log
- `.agents/teamwork/explorer_m3_r11_2/BRIEFING.md` — Working memory
- `.agents/teamwork/explorer_m3_r11_2/progress.md` — Heartbeat log
- `.agents/teamwork/explorer_m3_r11_2/handoff.md` — Final 5-component investigation report
