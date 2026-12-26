# DISPATCH — `explorer_m3_r11_3`

- **Parent Conversation ID**: `524f8352-8d2b-4f9e-918d-ff3ab8dcc03d`
- **Working Directory**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r11_3`
- **Authoritative Request**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md`
- **Project Scope**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/PROJECT.md`
- **Trigger Failure**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/challenger_m3_r10_2/handoff.md`.
- **Focus**: End-to-end `_on_voice_transcript` -> `_route_voice_transcript` latency sources (`main.py`, `tchiko/voice_engine.py`, `tchiko/live_config.py`, `tchiko/live_mode.py`) + `_StandbyDispatchPool` burst sizing / `antigravity.yaml` safety.

## 2026-12-26T13:08:23Z

You are `explorer_m3_r11_3` (`teamwork_preview_explorer`) investigating M3 Iteration 11.

### Investigation Scope
1. Audit EVERY step on the synchronous `_on_voice_transcript` -> `_route_voice_transcript` -> `_ensure_direct_dispatch_pool` -> `_StandbyDispatchPool` path in `main.py` (including `detect_instant_voice_control`, `matched_live_desktop_command`, `should_use_direct_live_fast_path`, `wants_live_brief_or_followup`, `is_live_casual_talk`, `try_smart_app_or_url_launch`, `try_instant_desktop_action`, `live_guardrails`, `_voice_transcript_lock`, `early_start` settlement) to check if ANY other step on the caller thread besides `submit_handover(..., pre_timeout_sec=0.02)` can spike `>1ms` (recall `task-182` also saw one sample `(5.765, 0.324, 0.049, 27)` where `total=5.765ms` while `handover=0.324ms`!).
2. Investigate what happened in that `(5.765, 0.324, 0.049, 27)` sample (`5.44ms` outside `submit_handover` inside `_route_voice_transcript`)! Could it be regex/matching, lock contention on `_voice_transcript_lock` / `_get_brief_state_lock()`, `config` / `noca_experiment_enabled()`, `early_start`, or `_ensure_direct_dispatch_pool`?
3. Inspect `_StandbyDispatchPool` (`max_idle=12`, `_StandbyWorker` wakeup) under rapid burst (`40` turns in `f11_02` and `50` turns in `challenge_m3_r5_pool_and_guardrails.py`).
4. Also check `challenger_m3_r10_2`'s minor observation on `tchiko/voice_engine.py:613-615` (`prepare_speech_text("*** ...")`) — assess if it's relevant or out of scope for M3 R11.
