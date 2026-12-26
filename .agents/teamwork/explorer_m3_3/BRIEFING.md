# BRIEFING — 2026-12-26T08:53:00Z

## Mission
Design an exact, line-referenced implementation plan (read-only investigation) for Milestone M3 (F14, F15) covering `tchiko/desktop_agent.py`, `tchiko/virtual_cursor.py`, and `tchiko/assistant_window.py` to optimize pointer query/restore latency while preserving `VirtualRedCursor` (`should_use_virtual_red_cursor`, `preserve_system_pointer`, instant `0.0s` drag hop) and guard `_tick_avatars` when hidden/idle (`T1-F15-04`).

## 🔒 My Identity
- Archetype: explorer (`teamwork_preview_explorer`)
- Roles: investigation, synthesis
- Working directory: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_3`
- Original parent: `07736691-a568-4e63-aa98-265722fc558b`
- Milestone: M3 (F14, F15)

## 🔒 Key Constraints
- Read-only investigation — do NOT modify any source files
- Only write reports/metadata (`BRIEFING.md`, `progress.md`, `handoff.md`) in working directory
- Preserve `VirtualRedCursor` (`should_use_virtual_red_cursor`, `preserve_system_pointer`, instant `0.0s` drag hop)
- Pass all F14/F15 requirements including `T1-F15-04`

## Current Parent
- Conversation ID: `07736691-a568-4e63-aa98-265722fc558b`
- Updated: 2026-12-26T08:53:00Z

## Investigation State
- **Explored paths**:
  - `ORIGINAL_REQUEST.md`, `DISPATCH.md`, `PROJECT.md`, `TEST_INFRA.md`
  - `tchiko/desktop_agent.py` (lines 1-2467)
  - `tchiko/virtual_cursor.py` (lines 1-387)
  - `tchiko/assistant_window.py` (lines 1-1705)
  - `tchiko/live_mode.py`, `tchiko/live_upgrade.py`, `tchiko/live_config.py`, `tchiko/ui_theme.py`, `tchiko/ghost_widget.py`, `tchiko/svg_ghost_renderer.py`, `main.py`, `tchiko/remote/service.py`
  - `tests/test_desktop_agent.py`, `tests/test_gtk_responsiveness.py`, `tests/test_live_mode_enhancements.py`
  - `tests/e2e_live/conftest.py`, `test_tier1_features.py` (F14, F15), `test_tier2_boundaries.py` (F14, F15), `test_tier3_pairwise.py` (`T3-10`, `T3-12`, `T3-18`), `test_tier4_scenarios.py` (`T4-05`, `T4-07`)
- **Key findings**:
  - 27/29 F14/F15 E2E tests pass already; exact 2 failures are `T1-F15-04` and `T3-18` due to missing `get_visible()`/`get_mapped()` guard in `TchikoAssistantWindow._tick_avatars` (`tchiko/assistant_window.py:1140-1148`).
  - `DesktopInputController._restore_pointer_silent` (`tchiko/desktop_agent.py:787-795`) spawns `subprocess.run(["xdotool", "mousemove", ...])` (~15-35ms) even when `backend == "uinput"` and `self._uinput` is open, right before calling `self._uinput.move_norm(..., duration=0.0)`.
  - `DesktopInputController._read_gdk_pointer_xy_on_main` (`tchiko/desktop_agent.py:724-744`) blocks up to `0.3s` (300ms) even when `Gdk.Display.get_default()` is `None` or no `Gtk.main()`/`GLib.MainLoop` owns `GLib.MainContext.default()` (verified via Python probe: `ctx.acquire()` returns `True` iff no main loop owns it), and schedules with default idle priority rather than `GLib.PRIORITY_HIGH`.
  - `get_screen_size()` (`134-167`) and `get_desktop_size()` (`173-207`) bypass their caches on main thread, lack TTL/negative-`xrandr` cooldown, and `get_desktop_size()` calls deprecated `Gdk.Screen.get_width/height`.
  - `VirtualRedCursor` (`tchiko/virtual_cursor.py`) leaks active `_anim_timer_id`, `_ripple_timer_id`, and untracked reticle `timeout_add(420, ...)` across `_hide_on_main` (`366-374`) and `destroy()` (`375-386`), and re-queries `_screen_size()` on every 60Hz tick.
- **Unexplored areas**: None within M3 F14/F15 scope.

## Key Decisions Made
- Preserve exact `_read_gdk_pointer_xy` / `_read_gdk_pointer_xy_on_main` method split (`test_worker_pointer_query_asks_the_main_thread`).
- Preserve exact `_schedule(...)` call signatures in `VirtualRedCursor.handle_cursor_event` (`T1-F14-05`, `T2-F14-01`, `T3-18`).
- Keep `15_000` µs throttle and `return True` in `_tick_avatars` (`T2-F15-04`, `T1-F15-04`).

## Artifact Index
- `.agents/teamwork/explorer_m3_3/BRIEFING.md` — Working memory
- `.agents/teamwork/explorer_m3_3/progress.md` — Liveness heartbeat
- `.agents/teamwork/explorer_m3_3/handoff.md` — Final 5-component implementation plan
