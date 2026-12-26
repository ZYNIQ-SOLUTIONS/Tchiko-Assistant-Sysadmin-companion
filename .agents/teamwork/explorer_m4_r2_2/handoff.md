# Hard Handoff Report — `explorer_m4_r2_2` (Milestone M4 Iteration 2)

## Summary

Each `run_benchmark()` call permanently leaks a `Thread-* (process_request_thread)` because `_LocalMockSttServer._Handler` uses `HTTP/1.1` keep-alive (`timeout = None`), `tchiko.model_probe_cache._http_pool` (`urllib3.PoolManager`) retains the open loopback TCP socket indefinitely, and `_LocalMockSttServer.stop()` sets `daemon_threads = True` (skipped by Python 3.13 `ThreadingMixIn._threads`) without shutting down accepted sockets or joining server/handler threads. Adding `close_http_pool()` to `tchiko/model_probe_cache.py`, closing both `close_realtime_ws_pool(mock_server.base_url)` and `close_http_pool()` in `run_benchmark()`'s `finally:` block, tracking/shutting down/joining sockets and threads in `_LocalMockSttServer.stop()`, joining `WarmAgySession` reader threads in teardown, and binding `*, t_start: float = t0` / `*, t_start: float = t_turn` on `_on_ev` / `_on_real_ev` eliminates all thread leaks and resolves both `ruff` `B023` warnings while preserving `http_warm_tcp_accepts == 0` and `ws_connection_reused == True`.

---

## 1. Observation

### 1.1 Reproduction & Stage-by-Stage Thread Trace
- Executed a stage-by-stage thread trace of `benchmarks/bench_live_mode_e2e.py` in `.venv/bin/python`:
  - `[before]`: `MainThread` (1 thread).
  - `[after mock_server.start]`: added `bench-mock-stt`.
  - `[after _build_headless_stack]`: added `tchiko-brain-scheduler`, `Thread-1 (_machine_profile)` (from `tchiko/agent_engine.py:200`).
  - `[after _benchmark_dispatch]`: 18 threads active (`tchiko-voice-direct` x10, `tchiko-agy-stdout`, `tchiko-agy-stderr`, `tchiko-live-reflect`, `tchiko-vision-ring`, `tchiko-live-voice`, `tchiko-brain-scheduler`, `bench-mock-stt`, `MainThread`).
  - `[after _benchmark_stt]`: 20 threads active — gained TWO `process_request_thread` threads (`Thread-4 (process_request_thread)` for HTTP/1.1 keep-alive and `Thread-5 (process_request_thread)` for `/v1/realtime` WebSocket).
  - `[after _teardown_stack]`: 5 threads active — `Thread-5` exited because `_teardown_stack()` (`bench_live_mode_e2e.py:1738`) calls `live_mode.stop()` -> `voice_engine.stop_live()` (`tchiko/voice_engine.py:1404-1406`) -> `close_realtime_ws_pool()`. However, `Thread-4 (process_request_thread)` remained alive, and `tchiko-agy-stdout` / `tchiko-agy-stderr` were still finishing asynchronous EOF drain right after `_teardown_stack()` returned.
  - `[after mock_server.stop]` and `[after sleep 0.2]`: `Thread-4 (process_request_thread)` remained permanently alive.
- `sys._current_frames()` stack trace of the leaked thread after `run_benchmark(iterations=20, warmup=5, run_real_agy=False)`:
  ```text
    File "/usr/lib/python3.13/socketserver.py", line 697, in process_request_thread
      self.finish_request(request, client_address)
    ...
    File "/usr/lib/python3.13/http/server.py", line 438, in handle
      self.handle_one_request()
    File "/usr/lib/python3.13/http/server.py", line 404, in handle_one_request
      self.raw_requestline = self.rfile.readline(65537)
    File "/usr/lib/python3.13/socket.py", line 719, in readinto
      return self._sock.recv_into(b)
  ```

### 1.2 Root-Cause Locations in Source & Stdlib
- `benchmarks/bench_live_mode_e2e.py:363-366`: `_LocalMockSttServer._Handler` sets `protocol_version = "HTTP/1.1"` with default `timeout = None`, keeping `BaseHTTPRequestHandler.handle()` (`close_connection = False`) blocked in `self.rfile.readline(65537)`.
- `benchmarks/bench_live_mode_e2e.py:461-481`: `_Server(socketserver.ThreadingMixIn, http.server.HTTPServer)` sets `daemon_threads = True`. In Python 3.13 `socketserver.py` (`_Threads.append`), `if thread.daemon: return` skips daemon threads, so `server_close()` never joins them. `_LocalMockSttServer.stop()` only calls `self._httpd.shutdown()` and `self._httpd.server_close()` without closing accepted client sockets or joining `self._thread` / handler threads.
- `tchiko/model_probe_cache.py:22-23, 191-206`: `_http_pool = urllib3.PoolManager(num_pools=16, maxsize=8, retries=False)` (urllib3 `2.8.1`). After `probe_models`, `transcribe_wav_vllm`, and `classify_voice_turn` finish, `_PooledHTTPResponse.close()` (`169-181`) calls `self._resp.release_conn()`, returning the open loopback TCP socket to `_http_pool`. No close/clear helper exists in `model_probe_cache.py`.
- `benchmarks/bench_live_mode_e2e.py:1230-1271` (`_benchmark_stt`):
  1. Cold HTTP loop (`1231-1240`) opens 1 HTTP/1.1 connection in `_http_pool`.
  2. Warm RT WebSocket loop (`1246-1255`, 20 turns x ~42ms ≈ 0.85s) runs while the HTTP/1.1 socket sits idle in `_http_pool`.
  3. Warm HTTP loop (`1264-1270`) expects `http_warm_tcp_accepts == 0` (`1270, 1308`) by reusing that idle HTTP/1.1 socket.
- `tchiko/streaming_stt.py:558-577`: `close_realtime_ws_pool(base_url: Optional[str] = None)` closes pooled `_MiniWebSocket` connections, but `benchmarks/bench_live_mode_e2e.py` neither imports nor calls it in `run_benchmark()`/`_benchmark_stt` teardown (relying indirectly on `live_mode.stop()` inside `_teardown_stack`).
- `tchiko/antigravity_runtime.py:291-310`: `WarmAgySession._stop_proc_locked()` kills the subprocess group but does not `.join()` `self._reader_thread` (`tchiko-agy-stdout`) or `self._stderr_thread` (`tchiko-agy-stderr`).
- `benchmarks/bench_live_mode_e2e.py:1191-1209`: `UtteranceTurnCoalescer` timer block has no `try ... finally: coalescer.clear()` guard.

### 1.3 `ruff` `B023` Warnings
Ran `/home/level-78/.local/bin/ruff check benchmarks/bench_live_mode_e2e.py` (exit code `1`):
- `benchmarks/bench_live_mode_e2e.py:1431:58`: `B023 Function definition does not bind loop variable t0` inside `_on_ev` (`1426-1431`), defined inside `for idx in range(5):` (`1422`).
- `benchmarks/bench_live_mode_e2e.py:1526:65`: `B023 Function definition does not bind loop variable t_turn` inside `_on_real_ev` (`1521-1526`), defined inside `for turn_idx in (1, 2):` (`1517`).

---

## 2. Logic Chain

1. From Observation 1.1 & 1.2, `Thread-* (process_request_thread)` leaks on every `run_benchmark()` call because `_http_pool` keeps the client side of the HTTP/1.1 loopback connection open indefinitely while `_Handler` blocks indefinitely in `recv_into(b)`, and `_LocalMockSttServer.stop()` neither shuts down accepted client sockets nor joins handler threads.
2. From Observation 1.2 (`_benchmark_stt:1230-1271`), setting a short `<1s` timeout on `_Handler` to reap idle HTTP connections is unsafe: the HTTP/1.1 connection stays idle for ~0.85s during the 20-turn warm WebSocket measurement (`1246-1255`), so a short server timeout could drop the connection and cause `http_warm_tcp_accepts == 1` instead of `0`.
3. Conversely, closing client pools (`close_realtime_ws_pool(mock_server.base_url)` and `close_http_pool()`) **only after** all benchmark stages complete (in `run_benchmark()`'s `finally:`), followed by `mock_server.stop()` (which stops the accept loop, calls `sock.shutdown(socket.SHUT_RDWR)` on any remaining tracked client sockets, and joins `self._thread` + all tracked handler threads), leaves warm measurements completely untouched (`http_warm_tcp_accepts == 0`, `ws_connection_reused == True`) and guarantees 0 remaining mock-server or pool threads when `run_benchmark()` returns.
4. Adding a dedicated `close_http_pool()` in `tchiko/model_probe_cache.py` rather than clearing `_http_pool` inside `invalidate_model_probe_cache()` is necessary because `invalidate_model_probe_cache("stt")` is invoked *between* cold and warm HTTP runs (`bench_live_mode_e2e.py:1245`) and in production `live_mode.start()` (`tchiko/live_mode.py:316`).
5. Also wrapping `BaseHTTPRequestHandler` error reporting with `if owner._stopping: return` in `_Server.handle_error` and calling `sock.shutdown(socket.SHUT_RDWR)` before joining handler threads avoids `OSError` / `BrokenPipeError` stderr noise when `stop()` runs directly without prior client pool closure.
6. Joining `WarmAgySession._reader_thread` / `_stderr_thread` after `shutdown()` in `_teardown_stack()` and `_benchmark_agy()` plus `coalescer.clear()` in `finally:` eliminates the brief post-`_teardown_stack()` reader-thread race and any timer leak on failure.
7. From Observation 1.3, `_on_ev` and `_on_real_ev` are passed as `on_event` callbacks (`Callable[[Dict[str, Any]], None]`) to `WarmAgySession.try_run_turn()`. Adding a keyword-only default parameter `*, t_start: float = t0` (and `*, t_start: float = t_turn`) preserves the 1-positional-argument callback signature while binding the loop timestamp at definition time to satisfy `ruff` `B023`.

---

## 3. Caveats

- Because this is a read-only exploration turn, the proposed edits were not applied to source files; exact behavior should be verified with the commands in Section 5 once applied by the implementer.
- `tchiko/agent_engine.py:200` spawns a daemon `Thread-* (_machine_profile)` during `TchikoAgentEngine.__init__` (`_build_headless_stack`), which runs `nvidia-smi` (if `nvidia-smi` exists on `PATH`). On this host it finished before `_benchmark_dispatch` completed (0 leaked threads in 3 consecutive runs immediately upon `run_benchmark()` return). If `nvidia-smi` is unusually slow on another machine, pre-setting `engine._machine_profile_cache` before `TchikoAgentEngine.__init__` isn't possible without modifying `agent_engine.py`, though in practice `TchikoAgentEngine._machine_profile` finishes within milliseconds (`timeout=4`).

---

## 4. Conclusion — Exact Proposed Fixes

### Fix 1: `tchiko/model_probe_cache.py` (insert after line 205)
Add `close_http_pool()` mirroring `close_realtime_ws_pool()` in `tchiko/streaming_stt.py`:

```python
def close_http_pool() -> None:
    """Close and reset all pooled HTTP keep-alive connections."""
    global _http_pool
    with _pool_lock:
        pool = _http_pool
        _http_pool = None
    if pool is not None:
        try:
            pool.clear()
        except Exception:
            pass
```

### Fix 2: `benchmarks/bench_live_mode_e2e.py` — Imports (`lines 71-74, 92`)
```python
from tchiko.model_probe_cache import (
    close_http_pool,
    invalidate_model_probe_cache,
    is_probe_in_backoff,
)
...
from tchiko.streaming_stt import (
    close_realtime_ws_pool,
    probe_models,
    transcribe_live,
    transcribe_wav_vllm,
)
```

### Fix 3: `benchmarks/bench_live_mode_e2e.py` — `_LocalMockSttServer` (`lines 323-482`)
Track accepted sockets and handler threads, suppress shutdown-time `handle_error` noise, and shut down + join all threads in `stop()` (keeping `protocol_version = "HTTP/1.1"` and `timeout = None` so warm HTTP/1.1 keep-alive never drops prematurely):

```python
class _LocalMockSttServer:
    """Thread-safe loopback HTTP/1.1 + WS server with Nagle disabled."""

    def __init__(self) -> None:
        self.models = [
            "ibm-granite/granite-speech-5.0-470m-turboctc",
            "Qwen/Qwen3-0.6B",
        ]
        self.transcription_text = "check disk space"
        self.realtime_final = "check disk space"
        self.chat_reply = "TASK"
        self.requests: List[Tuple[str, str]] = []
        self.ws_commits = 0
        self.tcp_connections = 0
        self._lock = threading.Lock()
        self._stopping = False
        self._client_sockets: set[socket.socket] = set()
        self._handler_threads: List[threading.Thread] = []
        self._httpd: Optional[socketserver.ThreadingTCPServer] = None
        self._thread: Optional[threading.Thread] = None
        self.port = 0
```

Inside `start()` (`_Handler` and `_Server`):
```python
        class _Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            disable_nagle_algorithm = True

            def setup(self) -> None:
                super().setup()
                with owner._lock:
                    owner.tcp_connections += 1
                    if isinstance(self.connection, socket.socket):
                        owner._client_sockets.add(self.connection)

            def finish(self) -> None:
                with owner._lock:
                    if isinstance(self.connection, socket.socket):
                        owner._client_sockets.discard(self.connection)
                super().finish()
            ...

        class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            allow_reuse_address = True

            def process_request(self, request: Any, client_address: Any) -> None:
                with owner._lock:
                    if owner._stopping:
                        try:
                            request.close()
                        except Exception:
                            pass
                        return
                    if isinstance(request, socket.socket):
                        owner._client_sockets.add(request)
                    owner._handler_threads = [
                        th for th in owner._handler_threads if th.is_alive()
                    ]
                    t = threading.Thread(
                        target=self.process_request_thread,
                        args=(request, client_address),
                        daemon=self.daemon_threads,
                        name="bench-mock-stt-req",
                    )
                    owner._handler_threads.append(t)
                t.start()

            def handle_error(self, request: Any, client_address: Any) -> None:
                with owner._lock:
                    stopping = owner._stopping
                if stopping:
                    return
                super().handle_error(request, client_address)
```

In `_LocalMockSttServer.stop(self)`:
```python
    def stop(self) -> None:
        with self._lock:
            self._stopping = True
            httpd = self._httpd
            self._httpd = None
        if httpd is not None:
            try:
                httpd.shutdown()
            except Exception:
                pass
            try:
                httpd.server_close()
            except Exception:
                pass
        with self._lock:
            sockets = list(self._client_sockets)
            self._client_sockets.clear()
            threads = list(self._handler_threads)
            self._handler_threads.clear()
        for sock in sockets:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
        accept_thread = self._thread
        self._thread = None
        if accept_thread is not None and accept_thread.is_alive():
            accept_thread.join(timeout=2.0)
        for th in threads:
            if th.is_alive() and th is not threading.current_thread():
                th.join(timeout=2.0)
        for sock in sockets:
            try:
                sock.close()
            except Exception:
                pass
```
Note: Calling `sock.shutdown(socket.SHUT_RDWR)` before joining threads wakes any blocked `recv_into(b)` / `recv()` immediately with EOF (`b""`), letting `BaseHTTPRequestHandler.handle_one_request()` return cleanly (`if not self.raw_requestline: self.close_connection = True`) and letting `ThreadingMixIn.process_request_thread()` call `shutdown_request(request)` cleanly without `OSError` race conditions.

### Fix 4: `benchmarks/bench_live_mode_e2e.py` — Post-measurement Pool & Thread Teardown
1. In `_isolated_bench_env()` `finally:` (around line 265, alongside `invalidate_model_probe_cache()`):
   ```python
   close_realtime_ws_pool()
   close_http_pool()
   ```
2. In `_benchmark_stt()` (`lines 1191-1210`): wrap `coalescer` usage in `try ... finally: coalescer.clear()`.
3. Add helper `_join_warm_agy_readers(sess: Any) -> None` and call it after `warm_sess.shutdown()` (`line 1445`), `real_warm.shutdown()` (`line 1574`), and `engine.shutdown()` inside `_teardown_stack()` (`line 1758`):
   ```python
   def _join_warm_agy_readers(sess: Any, timeout: float = 0.5) -> None:
       if sess is None:
           return
       for attr in ("_reader_thread", "_stderr_thread"):
           th = getattr(sess, attr, None)
           if th is not None and th.is_alive() and th is not threading.current_thread():
               th.join(timeout=timeout)
   ```
4. In `run_benchmark()` (`lines 1783-1787`):
   ```python
        finally:
            if stack is not None:
                _teardown_stack(stack)
            try:
                close_realtime_ws_pool(mock_server.base_url)
            except Exception:
                pass
            try:
                close_http_pool()
            except Exception:
                pass
            mock_server.stop()
   ```

### Fix 5: `benchmarks/bench_live_mode_e2e.py:1426, 1521` — `ruff` `B023` Clean Default-Arg Fixes
1. Lines `1426-1431` (`_on_ev`):
   ```python
            def _on_ev(ev: Dict[str, Any], *, t_start: float = t0) -> None:
                nonlocal ttft_ms
                if ev.get("event") == "step_update":
                    su = ev.get("step_update") or {}
                    if su.get("step_type") == "agent_response" and ttft_ms == 0.0:
                        ttft_ms = (time.perf_counter() - t_start) * 1000.0
   ```
2. Lines `1521-1526` (`_on_real_ev`):
   ```python
                    def _on_real_ev(ev: Dict[str, Any], *, t_start: float = t_turn) -> None:
                        nonlocal t_ttft
                        if ev.get("event") == "step_update":
                            su = ev.get("step_update") or {}
                            if su.get("step_type") == "agent_response" and t_ttft == 0.0:
                                t_ttft = (time.perf_counter() - t_start) * 1000.0
   ```

---

## 5. Verification Method

After applying Fixes 1–5 to `tchiko/model_probe_cache.py` and `benchmarks/bench_live_mode_e2e.py`:

```bash
# 1. Lint & syntax checks (must report 0 errors)
/home/level-78/.local/bin/ruff check benchmarks/bench_live_mode_e2e.py tchiko/model_probe_cache.py
.venv/bin/python -m py_compile benchmarks/bench_live_mode_e2e.py tchiko/model_probe_cache.py

# 2. Verify 0 leaked threads IMMEDIATELY and after 0.2s across 3 repeated in-process runs,
#    AND verify warm HTTP & WS reuse metrics remain intact on every run
.venv/bin/python -c '
import threading, time, sys
sys.path.insert(0, ".")
import benchmarks.bench_live_mode_e2e as bench
t0 = {(t.ident, t.name) for t in threading.enumerate()}
for i in range(3):
    rep = bench.run_benchmark(iterations=20, warmup=5, run_real_agy=False)
    assert bench._check_slas(rep) == [], rep
    assert rep["stt"]["http_warm_tcp_accepts"] == 0, rep["stt"]
    assert rep["stt"]["ws_connection_reused"] is True, rep["stt"]
    t_imm = {(t.ident, t.name) for t in threading.enumerate()}
    assert not (t_imm - t0), f"Immediate leak on run {i}: {sorted(t_imm - t0)}"
time.sleep(0.2)
t1 = {(t.ident, t.name) for t in threading.enumerate()}
assert not (t1 - t0), f"Leaked threads after sleep: {sorted(t1 - t0)}"
print("PASS: 0 leaked threads across 3 runs, http_warm_tcp_accepts=0, ws_connection_reused=True")
'

# 3. Verify existing M4 E2E & voice unit tests still pass
.venv/bin/python -m pytest tests/e2e_live -k "f16 or t3_19 or t4_10" -o cache_dir=/tmp/pytest_cache_m4_r2 -v --tb=short
.venv/bin/python -m pytest tests/test_voice_engine.py -o cache_dir=/tmp/pytest_cache_m4_r2 -v --tb=short
```

**Invalidation conditions**:
- Any non-empty `t_imm - t0` or `t1 - t0` after `run_benchmark()` returns.
- `http_warm_tcp_accepts != 0` or `ws_connection_reused is not True` on any run.
- Any `ruff check` warning on `benchmarks/bench_live_mode_e2e.py`.
