# Handoff Report — `explorer_m3_3` (M3: F14 & F15)

**Summary**: All F14 `VirtualRedCursor` and pointer-preservation tests already pass, while `T1-F15-04` and `T3-18` fail because `TchikoAssistantWindow._tick_avatars` lacks a `get_visible()`/`get_mapped()` guard; additionally, `DesktopInputController` incurs avoidable `15–300ms` latency per pointer action from an unconditional `xdotool mousemove` subprocess on `uinput` restore, a `0.3s` blocking `GLib.idle_add` wait even when no GTK main loop is running, and unthrottled `xrandr`/GDK size queries, while `VirtualRedCursor` leaves animation/ripple/reticle timers running across `hide`/`destroy`. Below is an exact, line-referenced implementation plan across `tchiko/desktop_agent.py`, `tchiko/virtual_cursor.py`, and `tchiko/assistant_window.py`.

---

## 1. Observation

1. **Test baseline (read-only execution)**:
   - Command: `.venv/bin/python -m pytest tests/test_desktop_agent.py tests/test_gtk_responsiveness.py tests/test_live_mode_enhancements.py tests/e2e_live/test_tier1_features.py -k "f14 or f15 or test_desktop or test_gtk or VirtualRedCursor" -v --tb=short`
   - Result: **44 passed, 1 failed** (`test_t1_f15_04_assistant_window_tick_avatars_skips_when_hidden` failed at `tests/e2e_live/test_tier1_features.py:1908` with `assert [0.03] == []`). Also emitted 2 `DeprecationWarning`s at `tchiko/desktop_agent.py:187-188` (`Gdk.Screen.get_width is deprecated`, `Gdk.Screen.get_height is deprecated`).
   - Command: `.venv/bin/python -m pytest tests/e2e_live/test_tier1_features.py tests/e2e_live/test_tier2_boundaries.py tests/e2e_live/test_tier3_pairwise.py tests/e2e_live/test_tier4_scenarios.py -k "f14 or f15 or t3_10 or t3_12 or t3_18 or t4_05 or t4_07" -v --tb=short`
   - Result: **27 passed, 2 failed**:
     - `tests/e2e_live/test_tier1_features.py:1894` (`test_t1_f15_04_assistant_window_tick_avatars_skips_when_hidden`): `assert [0.03] == []`
     - `tests/e2e_live/test_tier3_pairwise.py:425` (`test_t3_18_off_gtk_dispatch_with_hidden_avatar_tick_and_virtual_cursor`): `assert [0.05] == []`
   - All F14 tests (`T1-F14-01..06`, `T2-F14-01..06`, `T3-10`, `T3-12`, `T4-05`, `T4-07`) and `T2-F15-04` passed.

2. **`tchiko/assistant_window.py` (`_tick_avatars` and timers)**:
   - `tchiko/assistant_window.py:185-192`: registers `self.add_tick_callback(self._tick_avatars)`, `GLib.timeout_add_seconds(3, self._refresh_telemetry)`, and `GLib.timeout_add_seconds(2, self._tick_live_monitor)` without storing the two timeout IDs.
   - `tchiko/assistant_window.py:575-585`: `_on_live_monitor_destroy()` unsubscribes `LIVE_LOG` and `_live_mode` but does not remove the `timeout_add_seconds` sources.
   - `tchiko/assistant_window.py:592-595` (`_tick_live_monitor`), `665-670` (`_flush_live_log`), `1025-1028` (`_refresh_telemetry`): already check `self.get_visible()`.
   - `tchiko/assistant_window.py:1140-1148`:
     ```python
     def _tick_avatars(self, _widget: Gtk.Widget, frame_clock: Gdk.FrameClock) -> bool:
         now = frame_clock.get_frame_time()
         elapsed = now - self._avatar_frame_us
         if elapsed < 15_000:
             return True
         self._avatar_frame_us = now
         self._mini_renderer.step(min(elapsed / 1_000_000, 0.05))
         self._update_avatars()
         return True
     ```
     No `get_visible()` or `get_mapped()` check exists.
   - `tests/e2e_live/test_tier1_features.py:1897-1909` (`T1-F15-04`) and `tests/e2e_live/test_tier2_boundaries.py:1448-1458` (`T2-F15-04`) construct `win = TchikoAssistantWindow.__new__(TchikoAssistantWindow)` setting only `_avatar_frame_us`, `_mini_renderer`, `_update_avatars`, `get_visible`, `get_mapped` (no `__init__` attributes like `stack` or `config`).

3. **`tchiko/desktop_agent.py` (pointer query/restore, screen/desktop size, `VirtualRedCursor` contracts)**:
   - `tchiko/desktop_agent.py:131-168` (`get_screen_size`): on main thread, skips `_CACHED_SCREEN_SIZE` and re-imports `gi` + queries GDK on every call; off main thread, if `_CACHED_SCREEN_SIZE is None`, spawns `subprocess.check_output(["xrandr", "--current"], ...)` on every call if `xrandr` fails/is absent.
   - `tchiko/desktop_agent.py:170-208` (`get_desktop_size`): same cache bypass on main thread, calls deprecated `screen.get_width()` / `screen.get_height()` (`187-188`), and re-runs `xrandr` repeatedly if `_CACHED_DESKTOP_SIZE` remains `None`.
   - `tchiko/desktop_agent.py:724-744` (`_read_gdk_pointer_xy_on_main`):
     - Schedules `GLib.idle_add(_read)` (default priority, behind Cairo redraws/other idles) and waits `done.wait(0.3)` (`300ms`).
     - Verified with `.venv/bin/python`: when no `Gtk.main()` / `GLib.MainLoop` is running (e.g., `main.py:1447` `run_remote_headless` or headless tests), `GLib.MainContext.default().acquire()` returns `True` (`Gtk.main_level() == 0`); when `Gtk.main()` is running and sleeping in `poll()`, `ctx.acquire()` returns `False` (`Gtk.main_level() == 1`). Without this check, `_read_gdk_pointer_xy_on_main` leaks a dead idle callback and blocks `300ms` per pointer action!
   - `tchiko/desktop_agent.py:746-778` (`_query_pointer_norm`):
     - Calls `_read_gdk_pointer_xy()` on main thread and `_read_gdk_pointer_xy_on_main()` off main thread (required by `tests/test_live_mode_enhancements.py:132-162`).
     - Falls back to `subprocess.check_output(["xdotool", "getmouselocation", "--shell"], timeout=0.4, ...)` even in `"headless"` sessions or repeatedly after failures.
   - `tchiko/desktop_agent.py:780-812` (`_restore_pointer_silent`):
     - Lines `787-795`: When `self.backend == "uinput"`, unconditionally executes `subprocess.run(["xdotool", "mousemove", str(px), str(py)], check=False, timeout=2)` (~15-35ms) **before** executing `self._uinput.move_norm(nx, ny, duration=0.0)` (<0.1ms kernel `EV_ABS` write). On Wayland `xdotool` only touches XWayland anyway, and on X11 `uinput` already drives the real pointer in full-desktop normalized coordinates matching `get_desktop_size()`.
   - `tchiko/desktop_agent.py:1013-1038` (`execute_action`), `1051` (`hop = 0.0 if self.preserve_system_pointer else None`), `1221, 1236` (`pyautogui` `duration=0.0`), `1584-1601` (`_ensure_persistent_controller`), `2047-2052, 2457-2461` (`run_goal`): all enforce `should_use_virtual_red_cursor`, `preserve_system_pointer`, and `0.0s` move/drag hop.

4. **`tchiko/virtual_cursor.py` (timers & caching)**:
   - `tchiko/virtual_cursor.py:129-140` (`_screen_size`): queries `Gdk.Display.get_default()` -> `get_primary_monitor()` -> `get_geometry()` on every 16ms `_animate_move` frame.
   - `tchiko/virtual_cursor.py:161` (`_on_draw`): recomputes `_hex_to_rgb(self._color)` on every draw frame.
   - `tchiko/virtual_cursor.py:240-257` (`handle_cursor_event`, `_schedule`): `T1-F14-05`, `T2-F14-01`, `T3-18` monkeypatch `vc._schedule` and expect exact calls: `self._schedule(self._apply_event_on_main, ev, clamped_x, clamped_y, detail)`, `self._schedule(self._flash_reticle_on_main, nx, ny)`, and `self._schedule(self._hide_on_main)`.
   - `tchiko/virtual_cursor.py:284-301` (`_flash_reticle_on_main`): schedules `GLib.timeout_add(420, _hide_later)` without storing or cancelling the timer ID.
   - `tchiko/virtual_cursor.py:366-386` (`_hide_on_main`, `destroy`): neither cancels active `_anim_timer_id`, `_ripple_timer_id`, or the reticle timeout, allowing 16ms `_tick` / `queue_draw()` callbacks to keep firing while hidden or after `destroy()`.

---

## 2. Logic Chain

1. From Obs 2 (`assistant_window.py:1140-1148`) and Obs 1 (`T1-F15-04`, `T3-18`): `_tick_avatars` unconditionally runs `self._mini_renderer.step(...)` and `self._update_avatars()` whenever `elapsed >= 15_000`, regardless of window visibility. Guarding `_tick_avatars` at entry with `get_visible()` + `get_mapped()` (using safe `getattr` for `get_mapped` and touching no `__init__`-only attributes before returning `True`) immediately stops wasted ~66Hz Cairo/SVG work when hidden/minimized and satisfies `T1-F15-04`, `T2-F15-04`, and `T3-18`.
2. From Obs 3 (`desktop_agent.py:787-795`): On the active `uinput` backend, `self._uinput.move_norm(nx, ny, duration=0.0)` already writes normalized `EV_ABS` events across the full desktop in `<0.1ms` on both Wayland and X11. Skipping the redundant `subprocess.run(["xdotool", "mousemove", ...])` whenever `self._uinput` is open (or a test fake) eliminates ~15–35ms subprocess overhead per pointer action while preserving identical `uinput` and `FakeUInput` behavior.
3. From Obs 3 (`desktop_agent.py:724-778`): Off the GTK main thread, `_read_gdk_pointer_xy_on_main` currently blocks for `0.3s` even when `Gdk.Display.get_default()` is `None` or no `Gtk.main()`/`GLib.MainLoop` owns `GLib.MainContext.default()`. Checking `Gdk.Display.get_default() is None`, checking `ctx.acquire()` (and releasing immediately), scheduling with `GLib.PRIORITY_HIGH`, lowering wait timeout from `0.3s` to `0.08s`, and adding a `2.0s` timeout cooldown (plus `5.0s` cooldown on failed `xdotool` and skipping `xdotool` when `headless`) eliminates `300ms` stalls in headless/RC mode and minimizes GTK-thread round-trip latency when GTK is active—while preserving the exact `_read_gdk_pointer_xy` vs `_read_gdk_pointer_xy_on_main` dispatch tested in `test_worker_pointer_query_asks_the_main_thread` and `T1-F14-04`.
4. From Obs 3 (`desktop_agent.py:131-208`): Adding a `5.0s` TTL cache (and `10.0s` negative `xrandr` cooldown / headless skip) to `get_screen_size()` and `get_desktop_size()`, and replacing deprecated `screen.get_width()`/`screen.get_height()` with monitor-geometry bounding box summation (`display.get_n_monitors()`), removes per-action GI/GDK/`xrandr` overhead and eliminates GTK deprecation warnings.
5. From Obs 4 (`virtual_cursor.py`): Tracking `_reticle_timer_id`, cancelling `_anim_timer_id`, `_ripple_timer_id`, and `_reticle_timer_id` in `_hide_on_main()` and `destroy()`, caching `_rgb` and `_GLib` and `_screen_size()` (`5.0s` TTL), eliminates timer leaks and post-hide/post-destroy callbacks without touching the `_schedule(...)` interface contract.

---

## 3. Implementation Plan (Exact Line-Referenced Edits)

> **Preservation invariants**: Do NOT change `should_use_virtual_red_cursor`, `preserve_system_pointer` syncing (`live_mode.py`, `live_upgrade.py`, `desktop_agent.py`), `hop = 0.0` in `_dispatch_backend_action`, `drag_norm` `0.015s` settle, `_read_gdk_pointer_xy` vs `_read_gdk_pointer_xy_on_main` split, or `VirtualRedCursor._schedule(...)` argument layout.

### File 1: `tchiko/assistant_window.py`

1. **Lines 185–192** (`__init__`): Store the two timeout source IDs so they can be cleaned up on window destroy:
   - Replace `GLib.timeout_add_seconds(3, self._refresh_telemetry)` with:
     `self._telemetry_timer_id: Optional[int] = GLib.timeout_add_seconds(3, self._refresh_telemetry)`
   - Replace `GLib.timeout_add_seconds(2, self._tick_live_monitor)` with:
     `self._live_monitor_timer_id: Optional[int] = GLib.timeout_add_seconds(2, self._tick_live_monitor)`
2. **Lines 575–585** (`_on_live_monitor_destroy`): Remove those timers safely (`try/except Exception`) if set:
   ```python
   for attr in ("_telemetry_timer_id", "_live_monitor_timer_id"):
       tid = getattr(self, attr, None)
       if tid is not None:
           setattr(self, attr, None)
           try:
               GLib.source_remove(tid)
           except Exception:
               pass
   ```
3. **Lines 1140–1148** (`_tick_avatars`): Add visibility + mapped guard at the top (before accessing `frame_clock` or any other widget attribute, keeping `T1-F15-04`, `T2-F15-04`, and `T3-18` stubs working cleanly):
   ```python
   def _tick_avatars(self, _widget: Gtk.Widget, frame_clock: Gdk.FrameClock) -> bool:
       get_mapped = getattr(self, "get_mapped", None)
       if not self.get_visible() or (callable(get_mapped) and not get_mapped()):
           self._avatar_frame_us = 0
           return True
       now = frame_clock.get_frame_time()
       elapsed = now - self._avatar_frame_us
       min_interval = 33_000 if getattr(self._mini_renderer, "state", None) == "sleepy" else 15_000
       if elapsed < min_interval:
           return True
       self._avatar_frame_us = now
       self._mini_renderer.step(min(elapsed / 1_000_000, 0.05))
       self._update_avatars()
       return True
   ```
   - When hidden or unmapped: returns `True` immediately (`0` calls to `step()` or `_update_avatars()`), resetting `_avatar_frame_us = 0` so resuming on `show()` does not compare against a stale timestamp.
   - When visible & sleepy: halves idle redraw rate from ~66Hz (`15_000 µs`) to ~30Hz (`33_000 µs`); when active/normal (or stub without `.state`): keeps exact `15_000 µs` threshold required by `T2-F15-04`.

### File 2: `tchiko/desktop_agent.py`

1. **Lines 131–208** (`get_screen_size`, `get_desktop_size`):
   - Add module-level TTL constants/state next to line 131 / 170:
     ```python
     _SIZE_CACHE_TTL_SEC = 5.0
     _CACHED_SCREEN_SIZE_TS: float = 0.0
     _CACHED_DESKTOP_SIZE_TS: float = 0.0
     _XRANDR_COOLDOWN_UNTIL: float = 0.0
     ```
   - In `get_screen_size()` (`134–167`):
     - Check `now = time.monotonic()`; if `_CACHED_SCREEN_SIZE is not None and (now - _CACHED_SCREEN_SIZE_TS) < _SIZE_CACHE_TTL_SEC: return _CACHED_SCREEN_SIZE` **first** (before main-thread GDK import/query!).
     - On main-thread GDK success, update `_CACHED_SCREEN_SIZE_TS = now`.
     - Before spawning `xrandr` (`156`): skip if `detect_display_session() == "headless"` or `now < _XRANDR_COOLDOWN_UNTIL`; if `xrandr` fails or has no match, set `_XRANDR_COOLDOWN_UNTIL = now + 10.0`.
   - In `get_desktop_size()` (`173–207`):
     - Check `_CACHED_DESKTOP_SIZE is not None and (now - _CACHED_DESKTOP_SIZE_TS) < _SIZE_CACHE_TTL_SEC: return _CACHED_DESKTOP_SIZE` **first**.
     - Replace deprecated `screen.get_width()` / `screen.get_height()` (`185–191`) with monitor bounding-box calculation via `display.get_n_monitors()` and `display.get_monitor(i).get_geometry()` (`max_w = max(max_w, geo.x + geo.width)`, `max_h = max(max_h, geo.y + geo.height)`), falling back to `get_screen_size()` if `n_mon == 0`. Update `_CACHED_DESKTOP_SIZE_TS = now`.
     - Gate `xrandr` fallback on `detect_display_session() != "headless"` and `now >= _XRANDR_COOLDOWN_UNTIL` (updating `_XRANDR_COOLDOWN_UNTIL = now + 10.0` on miss/failure).
2. **Lines 687–698** (`DesktopInputController.__init__`):
   - Add cooldown timestamps:
     ```python
     self._gdk_query_cooldown_until: float = 0.0
     self._xdotool_query_cooldown_until: float = 0.0
     ```
3. **Lines 724–744** (`_read_gdk_pointer_xy_on_main`):
   - Guard against missing display, missing main loop, and repeated timeouts; prioritize with `GLib.PRIORITY_HIGH` and cap wait at `0.08s`:
     ```python
     def _read_gdk_pointer_xy_on_main(self) -> Optional[Tuple[float, float]]:
         """Ask the GTK main thread for the pointer, then wait briefly for the answer."""
         now = time.monotonic()
         if now < self._gdk_query_cooldown_until:
             return None
         try:
             from gi.repository import Gdk, GLib
         except Exception:
             _log.debug("GDK pointer main-thread schedule failed", exc_info=True)
             return None
         if Gdk.Display.get_default() is None:
             return None
         ctx = GLib.MainContext.default()
         if ctx.acquire():
             # No Gtk.main() / GLib.MainLoop owns the context; idle_add would block until timeout.
             ctx.release()
             return None

         done = threading.Event()
         box: Dict[str, Optional[Tuple[float, float]]] = {}

         def _read() -> bool:
             if not done.is_set():
                 box["xy"] = self._read_gdk_pointer_xy()
                 done.set()
             return False

         try:
             GLib.idle_add(_read, priority=GLib.PRIORITY_HIGH)
         except Exception:
             _log.debug("GDK pointer main-thread schedule failed", exc_info=True)
             return None
         if not done.wait(0.08):
             self._gdk_query_cooldown_until = time.monotonic() + 2.0
             _log.debug("GDK pointer main-thread query timed out")
             return None
         self._gdk_query_cooldown_until = 0.0
         return box.get("xy")
     ```
4. **Lines 746–778** (`_query_pointer_norm`):
   - Keep lines `748–760` intact (`get_desktop_size()`, `main_thread()` -> `_read_gdk_pointer_xy()`, worker -> `_read_gdk_pointer_xy_on_main()`, skipping `xdotool` whenever `xy is not None` for `T1-F14-04`).
   - On lines `761–777` (`xdotool` fallback): skip if `detect_display_session() == "headless"` or `time.monotonic() < self._xdotool_query_cooldown_until`; reduce `timeout=0.4` to `timeout=0.25`; on exception set `self._xdotool_query_cooldown_until = time.monotonic() + 5.0` so non-X11/broken environments don't respawn `xdotool` per action.
5. **Lines 780–812** (`_restore_pointer_silent`):
   - On lines `787–795` (`self.backend == "uinput"`): eliminate the ~15–35ms `xdotool mousemove` subprocess whenever `self._uinput` is active (open `_UInputDriver` with `_fd is not None`, or a test stub `not isinstance(self._uinput, _UInputDriver)`):
     ```python
     if self.backend == "uinput":
         uinput_active = self._uinput is not None and (
             getattr(self._uinput, "_fd", None) is not None
             or not isinstance(self._uinput, _UInputDriver)
         )
         if uinput_active:
             self._uinput.move_norm(nx, ny, duration=0.0)
             self._uinput._cur_x = nx
             self._uinput._cur_y = ny
             return
         if detect_display_session() == "x11" and shutil.which("xdotool"):
             subprocess.run(["xdotool", "mousemove", str(px), str(py)], check=False, timeout=1.0)
         return
     ```
   - Reduce `timeout=2` on `xdotool`/`ydotool` restore (`797, 803`) to `timeout=1.0`.
6. **Lines 1161–1165** (`ydotool` `drag` settle in `_dispatch_backend_action`):
   - Use `settle = 0.015 if self.preserve_system_pointer else 0.04` for the two `time.sleep(...)` calls in `ydotool` drag (matching `_UInputDriver.drag_norm` at lines `615, 617`).

### File 3: `tchiko/virtual_cursor.py`

1. **Lines 42–60** (`__init__`):
   - Cache parsed RGB color: `self._rgb: Tuple[float, float, float] = _hex_to_rgb(self._color)`
   - Add reticle timer tracking & screen-size cache:
     ```python
     self._reticle_timer_id: Optional[int] = None
     self._screen_size_cache: Optional[Tuple[int, int]] = None
     self._screen_size_ts: float = 0.0
     self._GLib: Any = None
     ```
2. **Lines 129–140** (`_screen_size`):
   - Return cached `self._screen_size_cache` if `(time.monotonic() - self._screen_size_ts) < 5.0`; otherwise query `self._Gdk.Display.get_default()` and refresh `self._screen_size_cache` and `self._screen_size_ts`.
3. **Line 161** (`_on_draw`):
   - Replace `r, g, b = _hex_to_rgb(self._color)` with `r, g, b = self._rgb`.
4. **Lines 251–257** (`_schedule`):
   - Cache `GLib` in `self._GLib` on first call while preserving the exact `GLib.idle_add(lambda: (fn(*args), False)[1])` invocation (and keeping `handle_cursor_event` at `235–249` unchanged so `_schedule` argument counts/positions remain exact for `T1-F14-05`, `T2-F14-01`, `T3-18`).
5. **Lines 259–301** (`_apply_event_on_main`, `_flash_reticle_on_main`) and **Lines 366–386** (`_hide_on_main`, `destroy`):
   - Add `_cancel_timers(self, *, include_reticle: bool = True) -> None` to `source_remove` `_anim_timer_id`, `_ripple_timer_id`, and (when `include_reticle=True`) `_reticle_timer_id` safely via `self._GLib`.
   - In `_apply_event_on_main`: cancel `_reticle_timer_id` (if pending) when a new non-reticle event (`show`/`move`/`drag`/`scroll`/`click`/`double_click`/`right_click`) arrives so an older reticle timeout cannot hide an active cursor.
   - In `_flash_reticle_on_main`: cancel any previous `_reticle_timer_id`, clear `self._reticle_timer_id = None` inside `_hide_later()`, and assign `self._reticle_timer_id = GLib.timeout_add(420, _hide_later)`.
   - In `_hide_on_main`: call `self._cancel_timers(include_reticle=True)` before `self._win.hide()` so no 16ms animation/ripple/reticle timer fires while hidden.
   - In `destroy` (`_do_destroy`): call `self._cancel_timers(include_reticle=True)` before `self._win.destroy()`.

---

## 4. Caveats

- **Wayland global pointer query**: On native Wayland (outside XWayland), GDK3 `pointer.get_position()` only reports coordinates over Tchiko's own windows, and `xdotool` only queries XWayland; this is an OS/compositor protocol boundary (already noted in `ORIGINAL_REQUEST.md` Acceptance Criteria). When `xy` is `None`, `execute_action` continues cleanly without crashing (`T2-F14-06`).
- **Live GTK rendering (`@pytest.mark.xvfb`)**: In this investigation we ran the headless/stubbed F14/F15 E2E and unit tests (`test_desktop_agent.py`, `test_gtk_responsiveness.py`, `test_live_mode_enhancements.py`, `test_tier1..4`); we did not run live Xvfb `VirtualRedCursor` window draw tests, nor did we modify any source files (read-only explorer constraint).
- **`GLib.MainContext.default().acquire()`**: Verified empirically in `.venv/bin/python` that `acquire()` returns `False` when `Gtk.main()` is running (even while sleeping in `poll()`), and `True` when no main loop owns the context. If a custom test pumps `Gtk.main_iteration_do(False)` manually without `Gtk.main()` while calling real `_read_gdk_pointer_xy_on_main()` from a background thread, `acquire()` would return `True` between manual iterations; all existing tests either run `Gtk.main()` (`main.py`) or mock `_read_gdk_pointer_xy_on_main` (`test_live_mode_enhancements.py:147`).

---

## 5. Conclusion

Implementing the edits in Section 3 across `tchiko/assistant_window.py`, `tchiko/desktop_agent.py`, and `tchiko/virtual_cursor.py` will:
1. Fix both remaining F15 E2E failures (`T1-F15-04` and `T3-18`) by gating `_tick_avatars` on `get_visible()` and `get_mapped()` (and optionally halving sleepy-state redraws to 30Hz and cleaning up window timers on destroy).
2. Cut pointer-preservation overhead per action from `15–300ms` down to `<0.1–2ms` by removing the redundant `xdotool mousemove` subprocess on `uinput` restore, short-circuiting `_read_gdk_pointer_xy_on_main` when no display/main-loop is active, using `GLib.PRIORITY_HIGH` with `0.08s` timeout + `2s` cooldown, TTL-caching `get_screen_size()`/`get_desktop_size()` (eliminating `Gdk.Screen.get_width/height` deprecation warnings and repeated `xrandr` spawns), and cooling down failing `xdotool` queries.
3. Preserve all `VirtualRedCursor` contracts (`should_use_virtual_red_cursor`, `preserve_system_pointer`, instant `0.0s` move/drag hops, `_schedule` signatures) while eliminating timer leaks across `hide`/`destroy`.

---

## 6. Verification Method

After an implementer applies the edits in Section 3:
1. **Syntax check**:
   ```bash
   .venv/bin/python -m py_compile tchiko/desktop_agent.py tchiko/virtual_cursor.py tchiko/assistant_window.py
   ```
2. **Unit & GTK responsiveness suites**:
   ```bash
   .venv/bin/python -m pytest tests/test_desktop_agent.py tests/test_gtk_responsiveness.py tests/test_live_mode_enhancements.py -v
   ```
3. **All F14/F15 & cross-feature E2E tests (T1–T4)**:
   ```bash
   .venv/bin/python -m pytest tests/e2e_live/test_tier1_features.py tests/e2e_live/test_tier2_boundaries.py tests/e2e_live/test_tier3_pairwise.py tests/e2e_live/test_tier4_scenarios.py -k "f14 or f15 or t3_10 or t3_12 or t3_18 or t4_05 or t4_07" -v
   ```
   Expected: **29/29 passed**, 0 deprecation warnings from `desktop_agent.py:187-188`.
4. **`antigravity.yaml` integrity check**:
   Verify `git diff antigravity.yaml` is empty (`mode: autonomous`, `tool_execution_policy: always-proceed`).
5. **Invalidation conditions**:
   - Any failure in `T1-F14-*`, `T2-F14-*`, `T1-F15-04`, `T2-F15-04`, `T3-10`, `T3-12`, `T3-18`, `T4-05`, `T4-07`, or `test_live_mode_enhancements.py::TestVirtualRedCursorAndConfig`.
