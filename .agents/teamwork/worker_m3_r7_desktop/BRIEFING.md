# BRIEFING — 2026-12-26T11:21:45Z

## Mission
Fix the 2 remaining pre-registration concurrency races (`1D`/`1D-bis` and `3A`/`3A-bis`) and adjacent pre-registration/shutdown windows cleanly in `main.py`, and add unit regression tests in `tests/test_live_direct_action.py`.

## 🔒 My Identity
- Archetype: teamwork_preview_worker
- Roles: implementer, qa, specialist
- Working directory: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/worker_m3_r7_desktop`
- Original parent: `20f0511c-3e4e-4e32-80b5-1575e59d1540`
- Milestone: M3 (Iteration 7)

## 🔒 Key Constraints
- Exclusive write ownership: `main.py`, `tests/test_live_direct_action.py` ONLY.
- Do NOT modify `tchiko/remote/service.py`, `tchiko/voice_engine.py`, `tchiko/assistant_window.py`, `antigravity.yaml`, or any other file.
- Do NOT reset `self._voice_speech_mute_turn = 0` inside `_on_live_mode_state("off")` (reset ONLY in `quit()`).
- Preserve `tests/test_noca_live.py:228, 252-271` (`live_mode.is_active=False` with `voice_engine.is_active=True` in `intent == "talk"` and NOCA path).
- Preserve `TchikoApplication.__new__` bare-instance safety via `getattr(..., default)`.
- `antigravity.yaml` SHA-256 must remain `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.
- Never run `tests/test_live_monitor.py` in parallel with anything; run all verification commands sequentially.

## Current Parent
- Conversation ID: `20f0511c-3e4e-4e32-80b5-1575e59d1540`
- Updated: 2026-12-26T11:21:45Z

## Task Summary
- **What to build**: Fix `1D`/`1D-bis`, `3A`/`3A-bis`, adjacent paths (`intent == "talk"`, NOCA, matched desktop/early-start, `quit()`), and regression tests in `tests/test_live_direct_action.py`.
- **Success criteria**: All `/tmp/` probes, 10 unit suites, F01-F15 E2E, 3x Desktop E2E stress loop, `py_compile`, and `antigravity.yaml` SHA-256 pass.
- **Interface contracts**: `PROJECT.md`
- **Code layout**: `PROJECT.md § Code Layout`

## Change Tracker
- **Files modified**:
  - `main.py` — `_voice_speech_mute_turn` watermark, `_on_live_mode_state("off"|" "|"stopped")` turn bump, atomic registration & dispatch TOCTOU guards, `intent == "talk"` / NOCA / early-start / matched-desktop mute & stop guards, `quit()` shutdown order & state cleanup.
  - `tests/test_live_direct_action.py` — added `test_pre_registration_stop_talking_mutes_in_flight_classify_and_brief_turns` and `test_pre_registration_live_mode_off_aborts_in_flight_classify_and_brief_turns`.
- **Build status**: `py_compile` PASS; all verification suites PASS.
- **Pending issues**: none

## Quality Status
- **Build/test result**: PASS (`challenge_m3_r6_edge.py` PASS, 7 prior `/tmp/` probes PASS, 225 unit tests + 8 subtests PASS, 208 E2E F01-F15 tests PASS, 3x48 E2E stress loop PASS).
- **Lint status**: `py_compile` clean (ruff not installed in `.venv`).
- **Tests added/modified**: `test_pre_registration_stop_talking_mutes_in_flight_classify_and_brief_turns`, `test_pre_registration_live_mode_off_aborts_in_flight_classify_and_brief_turns`.

## Loaded Skills
- None specified by parent.

## Key Decisions Made
- Used module-level helpers (`_voice_turn_is_muted_locked`, `_voice_turn_is_muted`, `_talk_is_stopped`) alongside `TchikoApplication._is_voice_turn_muted` so partial-method `SimpleNamespace` stubs (like `/tmp/challenge_m3_r5_pool_and_guardrails.py`) never fail with `AttributeError`.
- Post-registration `aborted` checks in `_dispatch_live_prompt_to_agent` check `turn_entry.get("completed") or live_mode.is_active is False` (not `not _live_turn_is_current(turn_id)`) so `2B` supersede cancels speech/stream without dropping already-registered `T1` execution (`1B` in `/tmp/challenge_m3_r6_edge.py`), while pre-registration `_register_voice_turn_brief_state(..., require_active=True)` enforces both `_live_turn_is_current` and `live_mode.is_active`.

## Artifact Index
- `.agents/teamwork/worker_m3_r7_desktop/DISPATCH.md` — dispatch record
- `.agents/teamwork/worker_m3_r7_desktop/BRIEFING.md` — persistent working memory
- `.agents/teamwork/worker_m3_r7_desktop/progress.md` — heartbeat log
- `.agents/teamwork/worker_m3_r7_desktop/handoff.md` — final 5-component handoff report
