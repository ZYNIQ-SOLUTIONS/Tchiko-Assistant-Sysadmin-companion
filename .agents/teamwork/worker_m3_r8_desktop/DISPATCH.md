## 2026-12-26T11:39:54Z
Sender: `20f0511c-3e4e-4e32-80b5-1575e59d1540`
Role: `worker_m3_r8_desktop` (`teamwork_preview_worker`)

Exclusive write ownership: `main.py`, `tchiko/assistant_window.py`, `tests/test_live_direct_action.py`.
Objective: Fix Probe 7 (`_speak_done`) and Probe 3 gap 3 (pre-submit TOCTOU) plus adjacent delayed callback/lifecycle gaps (`_quitting`, `config.unsubscribe`, `_on_live_mode_state("off")` `extra_stream`, `_greet_live`, `_deliver_watchdog_alert`, `_on_tchiko_response_ready`, `_on_agent_response_token`, `submit_inline_prompt` fallback, `speak_ack`, `_on_agent_tool_progress`, `_on_desktop_step_narrate`, and unit regression tests), then run all verification commands sequentially.
