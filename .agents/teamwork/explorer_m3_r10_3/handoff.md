# Handoff Report — `explorer_m3_r10_3` (Hard Handoff)

**Core Findings:**
1. **`test_probe_6c` flaky teardown race & live `config/` leaks (`tests/test_live_direct_action.py`)**: `test_probe_6c` stubs only `engine._handle_prompt`, leaving `engine.process_prompt_async` real for 554 calls (`after_complete`: 2, `bounded_eviction`: 552) that spawn daemon `_worker` threads writing `root / "chat.db"` after `TemporaryDirectory` exits; additionally, `_build_real_app` patches `agent_engine.MEMORY_FILE` only during construction, causing 9 `_build_real_app` tests (including `test_probe_6c` and `test_2a`) to write live `config/agent_memory.json` (leaving 10 untracked `config/.agent_memory.json.*.tmp` files), while unisolated `AdaptiveBrain` threads (`tchiko-brain-scheduler` and `tchiko-brain-turn-sync`, triggered by `test_real_engine`'s 12 turns) collide on fixed `config/brain_knowledge.json.tmp` during `test_2a`.
2. **`[LOW]` `active_turn is None` stream hijack (`main.py:2208-2217`)**: `main.py:2209-2212` is the sole unguarded `_active_voice_stream` pop/cancel site in `_on_tchiko_response_ready`; guarding it under `self._get_brief_state_lock()` with `int(getattr(self, "_live_voice_turn", 0) or 0) == (entry_live_turn or 0)` and `getattr(self, "_active_voice_stream_turn_id", None) in (None, entry_live_turn)` prevents stale `T1` from cancelling `T2`'s stream before `T1` is rejected at `2262`, while preserving `__new__` and legacy `None`-`turn_id` callers.

---

## 1. Observation

### 1.1 Objective 1 — `test_probe_6c` Teardown Race, Unpatched `MEMORY_FILE`, and Leaked Background Threads

1. **`tests/test_live_direct_action.py:2878-3016` (`test_probe_6c_late_tool_update_and_bounded_tid_tracking_preserve_non_live_and_new`)**:
   - Line `2882`: `with tempfile.TemporaryDirectory() as tmp:`
   - Line `2887`: calls `TestPerTurnAttributionAndPool()._build_real_app(root, stream_tts=False, prefer_tag=True)`.
   - Lines `2896-2899`: stubs `engine._handle_prompt = _noop_handle`, leaving `engine.process_prompt_async` unstubbed.
   - Lines `2902-2918` (`after_complete`, `pass_cb in (True, False)`): `2` calls to `app.assistant_win.submit_live_prompt_off_gtk(...)` -> `engine.process_prompt_async(...)`.
   - Lines `3000-3012` (`bounded_eviction`): loop `for idx in range(_MAX_TRACKED_LIVE_TIDS + 40):` (`512 + 40 = 552` iterations, `_MAX_TRACKED_LIVE_TIDS = 512` at `tchiko/assistant_window.py:86`) calls `submit_live_prompt_off_gtk(...)` (`552` real `engine.process_prompt_async` calls) followed immediately by synchronous `app.assistant_win._on_response_complete(tid_i, "ok")` (`line 3009`), then `self._pump_until(Gtk, lambda: not app.assistant_win._active_tasks)` (`line 3010`).
   - Line `3014`: calls `self._cleanup_real_app(app, engine, Gtk)` (`lines 1431-1441`), which calls `engine.shutdown()`.
   - Note: Subtest `after_abort_and_cleanup` (`2955-2968`) and `non_live_and_fake_tid` (`2987-2992`) temporarily swap `engine.process_prompt_async` and restore `orig_proc` in `finally:`. None of `after_complete`, `after_abort_and_cleanup`, `non_live_and_fake_tid`, or `bounded_eviction` assert on `engine._handle_prompt`, `chat.db`, or `engine.record_turn` — they assert only on `narrated`, `app.assistant_win._active_tasks`, `_aborted_live_tids`, `_live_bound_tids`, and `_live_submitted_tids`.

2. **`tchiko/agent_engine.py` (`TchikoAgentEngine`, `MEMORY_FILE`, `process_prompt_async`, `shutdown`)**:
   - Line `100`: `MEMORY_FILE = PROJECT_ROOT / "config" / "agent_memory.json"`.
   - Lines `167-172`: `self.brain = AdaptiveBrain(config=self.config, experiences=self.experiences, skills=self.skills, toolkit=self.toolkit)` — uses `AdaptiveBrain.__init__` defaults (`knowledge_path=BRAIN_KNOWLEDGE_PATH`, `history_path=BRAIN_HISTORY_PATH`, `chat_db_path=DEFAULT_CHAT_DB_PATH`, etc. at `tchiko/brain.py:54-59, 263-268`).
   - Line `183`: `self.sessions = PerSessionMem0Store(db_path=CHAT_DB_PATH)` (binds `root / "chat.db"` onto `self.sessions` during construction).
   - Line `200`: `threading.Thread(target=self._machine_profile, daemon=True).start()`.
   - Line `202`: `self.brain.start_scheduler(initial_delay_sec=1.5)`.
   - Lines `307-316`: `shutdown(self)` stops only `self._warm_agy.shutdown()` and `self._warm_sdk.shutdown()`; it does **not** join `process_prompt_async` `_worker` threads or call `self.brain.stop_scheduler()`.
   - Lines `551-568`: `_save_memory(self)` resolves module global `MEMORY_FILE` at call time (`lines 554-560`):
     `tmp = MEMORY_FILE.with_name(f".{MEMORY_FILE.name}.{os.getpid()}.{threading.get_ident()}.tmp")`
     `tmp.write_text(json.dumps(self.memory, indent=2), encoding="utf-8")`
     `os.replace(tmp, MEMORY_FILE)`
   - Lines `634-729`: `process_prompt_async` spawns a `daemon=True` `_worker` thread (`728-729`) which:
     - Calls `self.sessions.append_message(sid_for_task, "user", user_text)` (`643`) -> writes `chat.db`, `chat.db-wal`, `chat.db-shm` into `root` (`tmp`).
     - Acquires `self._task_semaphore` (`threading.Semaphore(4)` at `191, 696`).
     - Calls `self.record_turn("user", user_text)` (`697`) -> `_save_memory()` (`568`).
     - Calls `asyncio.run(self._handle_prompt(...))` (`701-715`). When `_handle_prompt` calls `_wrapped_complete` (`659-693`), it also calls `self.record_turn("assistant", final_text)` (`667`), `self.sessions.append_message(...)` (`668`), and `self.brain.record_interaction(...)` (`679`). (In `test_probe_6c`, `_noop_handle` returns `None` without calling `on_complete`, so `643` and `697` run 554 times.)

3. **`tests/test_live_direct_action.py` `_build_real_app` (`1008-1099`) & all callers**:
   - `_build_real_app` (`1019-1026`) wraps ONLY construction (`ConfigManager`, `TchikoAgentEngine`) in `with patch.object(agent_engine, "MEMORY_FILE", root / "memory.json"):`. After `_build_real_app` returns (`1099`), `agent_engine.MEMORY_FILE` reverts to `PROJECT_ROOT / "config" / "agent_memory.json"`.
   - Callers of `_build_real_app` / `TchikoAgentEngine` in `tests/test_live_direct_action.py`:
     - **Patched during test body**:
       - `test_real_engine_interleaved_brief_and_silent_both_orders` (`1101-1209`, patches `MEMORY_FILE` at `1132`, but runs 12 turns through `_wrapped_complete` -> `brain.record_interaction` and does not isolate `engine.brain` or call `engine.brain.stop_scheduler()`).
       - `test_agent_engine_per_turn_on_tchiko_response_payload` (`1333-1416`, patches `MEMORY_FILE` at `1345`, no `brain` isolation).
       - `test_remote_service_prompt_does_not_leak_tchiko_response_to_desktop` (`1699-1763`, patches `MEMORY_FILE` at `1712`, no `brain` isolation).
       - `test_agent_engine_does_not_double_invoke_on_complete_when_callback_raises` (`1871-1919`, patches `MEMORY_FILE` at `1882`, no `brain` isolation).
     - **Unpatched `MEMORY_FILE` during test body (writes to live `config/agent_memory.json` & `config/.agent_memory.json.*.tmp`)**:
       1. `test_2a_barge_in_stop_talking_suppresses_late_stream_tokens_and_summary` (`1443-1507`)
       2. `test_2b_stream_supersede_does_not_interrupt_new_stream` (`1509-1592`)
       3. `test_6b_typed_chat_isolated_in_silent_non_silent_and_talk_stream_modes` / `_run_6b_case` (`1593-1680`, 2 runs)
       4. `test_live_mode_off_cancels_stream_and_clears_inflight_brief_turns` (`1764-1836`)
       5. `test_pre_registration_stop_talking_mutes_in_flight_classify_and_brief_turns` (`1920-2129`, 3 `_build_real_app` blocks; block 3 also invokes `main.py:1215-1216` `self.engine.record_turn`)
       6. `test_pre_registration_live_mode_off_aborts_in_flight_classify_and_brief_turns` (`2130-2299`, 2 `_build_real_app` blocks)
       7. `test_speak_done_thread_aborts_on_stop_talking_live_off_supersede_and_quit` (`2300-2407`, 4 `_build_real_app` subtests; `2331-2360` waits only `time.sleep(0.08)` after `release_summary.set()` without awaiting `_worker` finish)
       8. `test_delayed_tool_progress_desktop_narrate_speak_ack_and_quit_lifecycle` (`2613-2758`, subtest 2 at `2653-2689`)
       9. `test_probe_6c_late_tool_update_and_bounded_tid_tracking_preserve_non_live_and_new` (`2878-3016`, 554 `process_prompt_async` calls)
       (Plus `test_submit_live_prompt_off_gtk_cleans_up_when_engine_raises_and_destroyed` at `1837-1870` and `test_pre_submit_toctou_aborts_and_preserves_none_mock_compat` at `2408-2612`, which construct `_build_real_app` with `brain.start_scheduler(1.5)` active.)

4. **`tchiko/brain.py` (`config/brain_knowledge.json.tmp` race during `test_2a`)**:
   - Lines `54-59`: `BRAIN_KNOWLEDGE_PATH = PROJECT_ROOT / "config" / "brain_knowledge.json"`.
   - Lines `121-129` (`_atomic_write_json`): uses a **fixed** temporary filename `tmp = path.with_suffix(path.suffix + ".tmp")` (`config/brain_knowledge.json.tmp`) before `os.replace(tmp, path)`.
   - Lines `434-467` (`start_scheduler`): daemon thread `tchiko-brain-scheduler` runs `self.consolidate(reason="startup")` after `1.5s`.
   - Lines `683-713` (`record_interaction`): when `self.is_auto_consolidate_enabled()` (`True` by default) and `self._turns_since_sync >= 5`, spawns daemon thread `tchiko-brain-turn-sync` running `self.consolidate(reason="auto_turn_batch")`. `test_real_engine_interleaved_brief_and_silent_both_orders` (`tests/test_live_direct_action.py:1137-1201`) runs 12 turns right before `test_2a`, spawning two `tchiko-brain-turn-sync` threads (scanning the 35.5 MB `config/chat_sessions.db`), while prior tests' `tchiko-brain-scheduler` threads also wake at 1.5s. Concurrent `AdaptiveBrain` instances do not share `self._lock` and collide on `os.replace(config/brain_knowledge.json.tmp, config/brain_knowledge.json)`, raising `FileNotFoundError` in `tchiko-brain-turn-sync` while pytest is executing `test_2a`.

5. **Repo status & `config/` files (`git status --short` and `ls -la`)**:
   - `git status --short` shows **10** untracked leftover `.tmp` files in `config/`:
     - `config/.agent_memory.json.176982.139649400936128.tmp`
     - `config/.agent_memory.json.179359.136212429907648.tmp`
     - `config/.agent_memory.json.187917.133881218975424.tmp`
     - `config/.agent_memory.json.187917.133881428694720.tmp`
     - `config/.agent_memory.json.210833.128780609767104.tmp`
     - `config/.agent_memory.json.235425.137774059427520.tmp`
     - `config/.agent_memory.json.240119.133846899078848.tmp`
     - `config/.agent_memory.json.274841.124541955200704.tmp`
     - `config/.agent_memory.json.284426.132091106813632.tmp`
     - `config/.agent_memory.json.4086860.132148669433536.tmp`
   - `.gitignore:26-28` ignores `config/agent_memory.json`, `config/brain_knowledge.json`, `config/brain_history.jsonl`, etc., but does not ignore `.agent_memory.json.*.tmp`.
   - `config/brain_knowledge.json` (`72411` bytes, `Dec 26 16:15`) and `config/agent_memory.json` (`710` bytes, `Dec 26 16:16`) show recent test-run modification timestamps.
   - `sha256sum antigravity.yaml` = `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2` (unmodified).

---

### 1.2 Objective 2 — `[LOW]` `active_turn is None` Stream Hijack (`main.py:2208-2217`)

Inspected all occurrences of `_active_voice_stream` and `_active_voice_stream_turn_id` in `main.py`:
- `459-460`: initialized to `None` in `__init__`.
- `843-910` (`_cancel_active_voice_stream`, `_on_live_mode_state("off")`): intentional global cancellation clears both `_active_voice_stream` and `_active_voice_stream_turn_id`.
- `1147-1200` (casual `"talk"` branch): sets `_active_voice_stream = stream` and `_active_voice_stream_turn_id = turn_id if stream is not None else None` (`1147-1148`), and guards cleanup at `1182-1184` and `1198-1200` with `getattr(self, "_active_voice_stream", None) is stream`.
- `1372-1386` (`_cleanup_aborted_turn`): guards `turn_stream` cleanup with `is turn_stream` (`1373-1375`).
- `1440-1465` (`_dispatch_live_prompt_to_agent`): checks `active_tid > turn_id` (`1451`) and `cur_cancel_epoch != stream_cancel_epoch` (`1450`), then sets `_active_voice_stream = turn_stream` and `_active_voice_stream_turn_id = int(turn_id)` (`1463-1464`).
- `2070-2267` (`_on_tchiko_response_ready`):
  - Lock 1 (`2088-2190`): snapshots `entry_live_turn: Optional[int] = int(getattr(self, "_live_voice_turn", 0) or 0) or None` (`2090`).
  - Outside Lock 1 (`2191-2226`):
    - `bound_mode` (`2200-2203`) and `active_turn is not None` (`2223-2226`) both check `if getattr(self, "_active_voice_stream", None) is turn_stream:` before clearing `_active_voice_stream` / `_active_voice_stream_turn_id`.
    - `active_turn is None` (`2208-2217`) unconditionally does:
      ```python
      if active_turn is None:
          with self._get_brief_state_lock():
              stream = getattr(self, "_active_voice_stream", None)
              self._active_voice_stream = None
              self._active_voice_stream_turn_id = None
          if stream is not None:
              try:
                  stream.cancel()
              except Exception:
                  pass
      ```
  - Lock 2 (`2227-2264`): rejects stale `T1` at `2258-2264` via `cur_live_turn != entry_live_turn` (after `2208-2217` already popped and cancelled `T2`'s stream).
- `2323-2326` (`_on_agent_response_token` `else:` fallback), `2454-2456` (`_on_agent_response_done` `matched_entry is not None`), `2573-2575` (`quit()`).

---

## 2. Logic Chain

1. **Why `test_probe_6c` fails `TemporaryDirectory` cleanup**:
   - By Observation 1.1.1 & 1.1.2, `test_probe_6c` submits 554 real `engine.process_prompt_async` tasks (`2` in `after_complete` + `552` in `bounded_eviction`) while throttling concurrency via `self._task_semaphore = Semaphore(4)`.
   - The test completes `app.assistant_win` tasks synchronously via `_on_response_complete(tid_i, "ok")` (`line 3009`), pumps only `not app.assistant_win._active_tasks` (`line 3010`), and calls `engine.shutdown()` which does not join `_worker` threads (`agent_engine.py:307-316`).
   - Straggler `_worker` threads still executing `self.sessions.append_message(...)` (`agent_engine.py:643`) recreate `chat.db` / `chat.db-wal` / `chat.db-shm` inside `tmp` while `TemporaryDirectory.__exit__` runs `shutil.rmtree(tmp)`, causing `OSError: [Errno 39] Directory not empty`.

2. **Why `config/agent_memory.json`, `config/.agent_memory.json.*.tmp`, and `config/brain_knowledge.json.tmp` are mutated/leaked**:
   - By Observation 1.1.2 & 1.1.3, `_build_real_app` exits its `patch.object(agent_engine, "MEMORY_FILE", ...)` context before returning, and `agent_engine._save_memory()` reads module-global `MEMORY_FILE` at runtime. Therefore all 9 unpatched `_build_real_app` tests that run `process_prompt_async` or `record_turn` (especially `test_probe_6c`'s 554 calls) write `config/.agent_memory.json.<pid>.<tid>.tmp` and `config/agent_memory.json`. Daemon `_worker` threads killed at process exit leave `.agent_memory.json.<pid>.<tid>.tmp` orphans behind (10 confirmed in `git status --short`).
   - By Observation 1.1.4, `TchikoAgentEngine.__init__` also creates an unisolated `AdaptiveBrain` pointing at `config/brain_knowledge.json` and starts `tchiko-brain-scheduler`, while `brain.record_interaction` spawns `tchiko-brain-turn-sync` every 5 turns (triggered twice by `test_real_engine`'s 12 turns). Because `_atomic_write_json` uses fixed `config/brain_knowledge.json.tmp` without cross-instance locking, daemon threads from prior tests race during `test_2a` and emit `PytestUnhandledThreadExceptionWarning: FileNotFoundError`.

3. **Exact guard for `main.py:2209-2212` (`active_turn is None`)**:
   - By Observation 1.2, when `T1` enters Lock 1 with `active_turn is None`, `entry_live_turn` captures `int(getattr(self, "_live_voice_turn", 0) or 0) or None` (`main.py:2090`).
   - If `T2` starts between Lock 1 release (`2190`) and `2209`, `T2` increments `_live_voice_turn` (and sets `_active_voice_stream_turn_id = int(turn_id)` at `1148` or `1464`).
   - Guarding `2209-2212` under `with self._get_brief_state_lock():` as:
     ```python
     if active_turn is None:
         with self._get_brief_state_lock():
             cur_live_turn = int(getattr(self, "_live_voice_turn", 0) or 0)
             stream_tid = getattr(self, "_active_voice_stream_turn_id", None)
             if cur_live_turn == (entry_live_turn or 0) and stream_tid in (None, entry_live_turn):
                 stream = getattr(self, "_active_voice_stream", None)
                 self._active_voice_stream = None
                 self._active_voice_stream_turn_id = None
             else:
                 stream = None
     ```
     guarantees:
     - When `T2` bumped `_live_voice_turn` (`cur_live_turn != (entry_live_turn or 0)`) or tagged `_active_voice_stream_turn_id = 2` (`stream_tid not in (None, entry_live_turn)`), `T1` sets `stream = None`, leaves `T2`'s `_active_voice_stream` and `_active_voice_stream_turn_id` intact, skips `stream.cancel()`, and is rejected in Lock 2 at `2262`.
     - When `T1` is still current (`cur_live_turn == (entry_live_turn or 0)`) and `_active_voice_stream_turn_id` is either `entry_live_turn` or `None` (including `_live_voice_turn == 0` -> `entry_live_turn is None`, bare `__new__` instances, and legacy mocks that only set `_active_voice_stream`), `T1` pops and cancels its own stream normally.

---

## 3. Caveats

- Read-only investigation: no repository files, tests, or `config/` files were modified or deleted (`antigravity.yaml` SHA-256 confirmed unchanged).
- Note on file ownership (`PROJECT.md:58`): `tests/test_live_direct_action.py` and `main.py` are within M3's exclusive write ownership, whereas `tchiko/agent_engine.py` and `tchiko/brain.py` belong to completed M2. All recommended fixes below can be applied cleanly inside `tests/test_live_direct_action.py` and `main.py` (with an optional note for `brain.py` `_atomic_write_json` / `engine.shutdown()` if M2 coordination is desired).
- The 10 pre-existing untracked `config/.agent_memory.json.*.tmp` files remain on disk from earlier test runs and should be removed during cleanup.

---

## 4. Conclusion & Proposed Changes

Both issues have clear, localized fixes within M3's owned files (`tests/test_live_direct_action.py` and `main.py`):

1. **`tests/test_live_direct_action.py:2896-3012` (`test_probe_6c`)**:
   - Stub `engine.process_prompt_async = lambda **_kw: None` right after `_build_real_app` (`line 2896`, replacing `_handle_prompt = _noop_handle`), and restore that stub in `finally:` of `after_abort_and_cleanup` (`2968`) and `non_live_and_fake_tid` (`2992`). Zero `_worker` threads are spawned in `after_complete` or `bounded_eviction`, eliminating the `TemporaryDirectory` `chat.db` teardown race completely while keeping all `TchikoAssistantWindow` `tid`-tracking assertions identical.
2. **`tests/test_live_direct_action.py:1008-2900` (`_build_real_app`, `_cleanup_real_app`, and all `_build_real_app` tests)**:
   - Keep `agent_engine.MEMORY_FILE` patched to `root / "memory.json"` for the entire lifetime of every `_build_real_app` test (e.g., via an `ExitStack` / `addCleanup` or per-test `with patch.object(agent_engine, "MEMORY_FILE", root / "memory.json"):`, especially in the 9 currently unpatched tests: `test_2a`, `test_2b`, `_run_6b_case`, `test_live_mode_off`, `test_pre_registration_stop_talking`, `test_pre_registration_live_mode_off`, `test_speak_done_thread_aborts`, `test_delayed_tool_progress`, `test_probe_6c`).
   - Isolate `engine.brain` inside `_build_real_app` (stop the default scheduler via `engine.brain.stop_scheduler()`, replace `engine.brain` with an `AdaptiveBrain` pointing at `root / ...` paths, and set `cfg.data.setdefault("learning", {})["brain_auto_consolidate"] = False`) and call `engine.brain.stop_scheduler()` in `_cleanup_real_app` (`1438`) and `test_real_engine_interleaved_brief_and_silent_both_orders` (`1206`). This stops `tchiko-brain-turn-sync` / `tchiko-brain-scheduler` from touching `config/brain_knowledge.json.tmp` or scanning the 35.5 MB `config/chat_sessions.db`.
   - In `test_speak_done_thread_aborts_on_stop_talking_live_off_supersede_and_quit` (`2331-2360`), also await `engine.active_task_count() == 0` (via `_pump_until` or event) before exiting `TemporaryDirectory` so `_worker` threads never outlive `tmp`.
   - Remove the 10 stale untracked `config/.agent_memory.json.*.tmp` files.
3. **`main.py:2208-2217` (`_on_tchiko_response_ready`, `active_turn is None`)**:
   - Replace lines `2209-2212` with the `cur_live_turn == (entry_live_turn or 0)` and `stream_tid in (None, entry_live_turn)` guard shown in Logic Chain §3.

---

## 5. Verification Method

Run sequentially from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion` after applying fixes:
1. `.venv/bin/python -m py_compile main.py tests/test_live_direct_action.py` -> Exit `0`.
2. Stress `test_probe_6c`:
   `for i in $(seq 1 10); do .venv/bin/python -m pytest tests/test_live_direct_action.py -k test_probe_6c -q --tb=short || exit 1; done` -> `10/10` pass.
3. Run full M3 regression suite with thread warnings visible:
   `.venv/bin/python -m pytest tests/test_live_direct_action.py tests/test_gtk_responsiveness.py tests/test_noca_live.py tests/test_live_mode_speed.py tests/test_live_mode.py tests/test_live_mode_enhancements.py -v --tb=short` -> Exit `0`, zero `PytestUnhandledThreadExceptionWarning`.
4. Run `/tmp/challenge_m3_r9_edge.py` (`TCHIKO_LIVE_NOCA=0 .venv/bin/python /tmp/challenge_m3_r9_edge.py`) -> verify `active_turn=None T2 stream hijack check: s2.cancelled=False, spoken=[], bubbles=[]` and `ALL M3 R9 EDGE PROBES PASSED`.
5. Run `git status --short` -> confirm zero untracked `config/.agent_memory.json.*.tmp` or `config/brain_knowledge.json.tmp` files (and check `config/agent_memory.json` & `config/brain_knowledge.json` mtimes stay unchanged across pytest runs).
6. Run `sha256sum antigravity.yaml` -> `57f14a94bd4537080539fd27a0f033bb85bce67c9f2cf169c0d1b2fb74b39bc2`.
