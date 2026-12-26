# BRIEFING — 2026-12-26T14:07:00Z

## Mission
Investigate thread leaks across repeated in-process `run_benchmark()` calls and two `ruff` `B023` warnings in `benchmarks/bench_live_mode_e2e.py`, and design exact fixes preserving warm STT reuse metrics.

## 🔒 My Identity
- Archetype: explorer (`teamwork_preview_explorer`)
- Roles: explorer, synthesizer
- Working directory: `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m4_r2_2`
- Original parent: `b31cb584-6704-4b2e-bb91-b124a2c006ca`
- Milestone: M4 Iteration 2

## 🔒 Key Constraints
- Read-only investigation — do NOT edit any files outside `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m4_r2_2`
- Design exact fix so `run_benchmark()` leaves 0 leaked threads (`process_request_thread` or any other thread) across repeated in-process calls
- Preserve `http_warm_tcp_accepts == 0` and `ws_connection_reused == True` during warm STT measurements (teardown happens after measurement in `finally`/`stop()`)
- Propose clean default-arg fixes for `ruff` `B023` warnings at `benchmarks/bench_live_mode_e2e.py:1431,1526` (`_on_ev`, `_on_real_ev`)

## Current Parent
- Conversation ID: `b31cb584-6704-4b2e-bb91-b124a2c006ca`
- Updated: 2026-12-26T14:07:00Z

## Investigation State
- **Explored paths**: `ORIGINAL_REQUEST.md`, `challenger_m4_1/handoff.md`, `reviewer_m4_1/handoff.md`, `tchiko/model_probe_cache.py` (1-279), `tchiko/streaming_stt.py` (1-874), `benchmarks/bench_live_mode_e2e.py` (1-1944), `tchiko/voice_engine.py` (394-470, 1190-1430), `tchiko/live_mode.py` (250-544), `tchiko/live_upgrade.py` (120-165), `tchiko/antigravity_runtime.py` (1-540), `tchiko/agent_engine.py` (195-335), `tchiko/remote/service.py` (335-380), `main.py` (225-395)
- **Key findings**:
  1. `Thread-* (process_request_thread)` leaks on every `run_benchmark()` because `_Handler` uses `HTTP/1.1` keep-alive (`timeout = None`), `model_probe_cache._http_pool` (`urllib3.PoolManager`) retains the open loopback TCP socket indefinitely, and `_LocalMockSttServer.stop()` sets `daemon_threads = True` (skipped by Python 3.13 `ThreadingMixIn._threads`) without closing accepted client sockets or joining handler/accept threads.
  2. `streaming_stt._ws_pool` also holds a `/v1/realtime` handler thread (`Thread-5`) open until `live_mode.stop()` -> `voice_engine.stop_live()` -> `close_realtime_ws_pool()`, so `run_benchmark()` `finally:` should also explicitly call `close_realtime_ws_pool(mock_server.base_url)`.
  3. Setting a short `<1s` `_Handler` socket timeout would break `http_warm_tcp_accepts == 0` because the HTTP keep-alive socket sits idle for ~0.85s during the warm WebSocket loop (`_benchmark_stt:1246-1259`). Explicit post-measurement pool + socket/thread teardown preserves both `http_warm_tcp_accepts == 0` and `ws_connection_reused == True`.
  4. `WarmAgySession.shutdown()` does not join `_reader_thread` / `_stderr_thread` (`tchiko-agy-stdout`/`stderr` briefly observed alive right after `_teardown_stack()`), so joining them in `_bench_live_mode_e2e` teardown closes that race.
  5. `ruff check benchmarks/bench_live_mode_e2e.py` reports exactly 2 `B023` errors (`1431`, `1526`), cleanly fixed with `*, t_start: float = t0` and `*, t_start: float = t_turn`.
- **Unexplored areas**: None within M4 thread-leak & B023 scope.

## Key Decisions Made
- Add dedicated `close_http_pool()` in `tchiko/model_probe_cache.py` rather than clearing `_http_pool` inside `invalidate_model_probe_cache()`.
- Track accepted sockets and handler threads inside `_LocalMockSttServer` and shut them down/join them in `stop()` after closing client pools in `run_benchmark()` `finally:`.

## Artifact Index
- `.agents/teamwork/explorer_m4_r2_2/BRIEFING.md` — Persistent working memory
- `.agents/teamwork/explorer_m4_r2_2/progress.md` — Liveness heartbeat
- `.agents/teamwork/explorer_m4_r2_2/handoff.md` — Final 5-component investigation report
