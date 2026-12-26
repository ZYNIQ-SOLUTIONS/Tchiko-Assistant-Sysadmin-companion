# DISPATCH — `challenger_m3_1`

- **Agent**: `challenger_m3_1` (`teamwork_preview_challenger`)
- **Working Directory**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/challenger_m3_1`
- **Authoritative Request**: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/ORIGINAL_REQUEST.md`
- **References**: `PROJECT.md`, `.agents/teamwork/worker_m3_desktop/handoff.md`

## Task
Empirically and adversarially challenge Milestone M3 Desktop, Cursor & GTK (`worker_m3_desktop`) across `main.py`, `tchiko/live_mode.py`, `tchiko/assistant_window.py`, `tchiko/desktop_agent.py`, and `tchiko/virtual_cursor.py`:
- Stress-test `<5ms` p95 direct-execute dispatch & non-blocking `_on_voice_transcript`, `VerbalConfirmGate` + `KillSwitch` + `CorrectionWindow` + stale-turn races, `wants_live_brief_or_followup` + `silent_actions=True`, `direct_execute=False` fallback, NOCA opt-in, and non-Live chat preservation.
- Stress-test `assistant_window.py` `_tick_avatars` visibility/mapped/sleepy throttle & `submit_live_prompt_off_gtk` FIFO ordering, `desktop_agent.py` `uinput` restore without `xdotool` & `_read_gdk_pointer_xy_on_main` headless short-circuit & TTL cache, and `VirtualRedCursor` timer cleanup (`_hide_on_main`/`destroy`).
- Run Desktop unit suites and E2E F01–F15 tests (excluding only M4 `f16`/`t3_19`/`t4_10`), verify `antigravity.yaml` SHA-256 unchanged, keep any scratch scripts in `/tmp` and leave zero repo files modified.
Write `handoff.md` (with explicit `APPROVE` or `REQUEST_CHANGES` verdict) in your working directory and notify `07736691-a568-4e63-aa98-265722fc558b`.
