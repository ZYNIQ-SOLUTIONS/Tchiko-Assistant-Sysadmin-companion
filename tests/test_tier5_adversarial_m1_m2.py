"""Tier 5 adversarial regression tests for M1/M2 voice, streaming STT, Gemini, TTS, and warm Antigravity runtimes."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import http.client
import json
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tchiko import env_store
from tchiko.agent_engine import TchikoAgentEngine
from tchiko.antigravity_runtime import AgyLaunchSpec, WarmAgySession, WarmSdkAgent
from tchiko.config_manager import ConfigManager
from tchiko.experiences import ExperienceRegistry
from tchiko.gemini_speech import _post_json, is_gemini_speech_in_backoff, reset_gemini_speech_backoff
from tchiko.live_upgrade import LiveUpgradeRuntime
from tchiko.model_probe_cache import close_http_pool, invalidate_model_probe_cache
from tchiko.remote.service import RemoteControlService
from tchiko.streaming_stt import _MiniWebSocket, _transcribe_realtime_with_status, close_realtime_ws_pool
from tchiko.system_tools import LinuxSystemToolkit
from tchiko.tts_runtime import pick_tts_target, stream_sentence_wavs
from tchiko.voice_engine import TchikoVoiceEngine


def _ws_accept(key: str) -> str:
    return base64.b64encode(
        hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
    ).decode()


def _ws_frame(obj: dict) -> bytes:
    b = json.dumps(obj).encode("utf-8")
    if len(b) < 126:
        return bytes([0x81, len(b)]) + b
    return bytes([0x81, 126]) + struct.pack("!H", len(b)) + b


def _wait_until(predicate, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


def test_t5_single_realtime_partial_probe_does_not_fire_early_start(tmp_path: Path) -> None:
    """One partial STT snapshot must not satisfy 2-probe EarlyStart agreement."""
    invalidate_model_probe_cache()
    close_realtime_ws_pool()
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", 0))
    s.listen(4)
    port = s.getsockname()[1]
    stop = threading.Event()

    def _serve() -> None:
        s.settimeout(0.2)
        while not stop.is_set():
            try:
                c, _ = s.accept()
            except OSError:
                break
            try:
                buf = b""
                while b"\r\n\r\n" not in buf:
                    ch = c.recv(4096)
                    if not ch:
                        break
                    buf += ch
                if buf.startswith(b"GET /v1/models"):
                    body = json.dumps({"data": [{"id": "voxtral-realtime"}]}).encode()
                    c.sendall(
                        b"HTTP/1.1 200 OK\r\nContent-Length: "
                        + str(len(body)).encode()
                        + b"\r\n\r\n"
                        + body
                    )
                    continue
                key = [
                    line.split(":", 1)[1].strip()
                    for line in buf.decode("latin1").splitlines()
                    if line.lower().startswith("sec-websocket-key:")
                ][0]
                c.sendall(
                    (
                        "HTTP/1.1 101 Switching Protocols\r\n"
                        "Upgrade: websocket\r\n"
                        "Connection: Upgrade\r\n"
                        f"Sec-WebSocket-Accept: {_ws_accept(key)}\r\n\r\n"
                    ).encode()
                )
                while not stop.is_set():
                    h = c.recv(2)
                    if len(h) < 2 or (h[0] & 0x0F) == 8:
                        break
                    n = h[1] & 0x7F
                    if n == 126:
                        n = struct.unpack("!H", c.recv(2))[0]
                    elif n == 127:
                        n = struct.unpack("!Q", c.recv(8))[0]
                    m = c.recv(4) if (h[1] & 0x80) else b""
                    pay = b""
                    while len(pay) < n:
                        pay += c.recv(n - len(pay))
                    if m:
                        pay = bytes(b ^ m[i % 4] for i, b in enumerate(pay))
                    if json.loads(pay).get("type") == "input_audio_buffer.commit":
                        for ev in (
                            {"type": "conversation.item.input_audio_transcription.partial", "transcript": "open firefox"},
                            {"type": "conversation.item.input_audio_transcription.completed", "transcript": "open firefox"},
                        ):
                            c.sendall(_ws_frame(ev))
            except Exception:
                pass
            finally:
                c.close()

    t = threading.Thread(target=_serve, daemon=True)
    t.start()
    try:
        cfg = ConfigManager(tmp_path / "settings.json")
        cfg.set_all_permissions(True)
        cfg.data["voice"]["stt_base_url"] = f"http://127.0.0.1:{port}"
        cfg.data["voice"]["stt_runtime"] = "realtime"
        rt = LiveUpgradeRuntime(cfg, telemetry_path=tmp_path / "t.sqlite", memory_path=tmp_path / "m.sqlite")
        launched: list[list[str]] = []
        rt.early._launcher = lambda argv: launched.append(argv) or SimpleNamespace(pid=0, terminate=lambda: None)
        rt.start()
        gen = rt.begin_utterance()
        ve = TchikoVoiceEngine(cfg)
        ve._active = True
        ve._live_session = 1
        partial_deliveries: list[str] = []
        ve.on_partial_transcript = lambda txt, g=0, session=None: (
            partial_deliveries.append(txt),
            rt.on_partial_transcript(txt, g),
        )
        with patch("tchiko.desktop_agent.shutil.which", side_effect=lambda n: "/usr/bin/firefox" if n == "firefox" else None):
            ve._schedule_partial_transcript(b"\x01\x00" * 16000, utterance_gen=gen, session=1)
            assert _wait_until(lambda: not ve._partial_stt_lock.locked(), timeout=2.0)
        rt.stop()
        assert partial_deliveries == ["open firefox"]
        assert launched == []
    finally:
        stop.set()
        s.close()
        close_realtime_ws_pool()


def test_t5_warm_agy_result_error_with_empty_error_string_returns_failed() -> None:
    class _ErrProc:
        def __init__(self, cmd, **_kw) -> None:
            self.pid = 99999
            self.returncode = None
            self._has_line = threading.Event()
            self._lines = [json.dumps({"event": "init", "conversation_id": "c1"}) + "\n"]
            self._has_line.set()
            self.stdin = SimpleNamespace(
                write=lambda _d: (
                    self._lines.append(
                        json.dumps({"event": "result", "result": {"status": "ERROR", "error": "", "response": ""}}) + "\n"
                    ),
                    self._has_line.set(),
                    1,
                )[2],
                flush=lambda: None,
            )
            self.stderr = iter([])
            self.stdout = self._iter()

        def _iter(self):
            while self.returncode is None:
                if self._lines:
                    yield self._lines.pop(0)
                else:
                    self._has_line.clear()
                    self._has_line.wait(timeout=0.05)

        def poll(self):
            return self.returncode

        def terminate(self):
            self.returncode = 0
            self._has_line.set()

        def kill(self):
            self.returncode = -9
            self._has_line.set()

        def wait(self, timeout=None):
            return 0

    sess = WarmAgySession(popen_factory=_ErrProc)
    try:
        outcome, err, _em = sess.try_run_turn(
            spec=AgyLaunchSpec(agy_bin="/bin/true", cwd="/tmp", skip_permissions=True),
            prompt_builder=lambda _b: "hi",
            on_init=lambda _c: None,
            on_event=lambda _e: None,
        )
        assert outcome == "failed"
        assert err != ""
    finally:
        sess.shutdown()


def test_t5_warm_agy_reset_does_not_block_state_lock_across_kill() -> None:
    kill_entered = threading.Event()
    release_kill = threading.Event()

    class _StubbornProc:
        def __init__(self, cmd, **_kw) -> None:
            self.pid = 99998
            self.returncode = None
            self.stdin = SimpleNamespace(write=lambda _d: 1, flush=lambda: None)
            self.stderr = iter([])
            self.stdout = iter([json.dumps({"event": "init", "conversation_id": "c1"}) + "\n"])

        def poll(self):
            return self.returncode

        def terminate(self):
            return None

        def kill(self):
            self.returncode = -9

        def wait(self, timeout=None):
            kill_entered.set()
            release_kill.wait(timeout=2.0)
            self.returncode = 0
            return 0

    sess = WarmAgySession(popen_factory=_StubbornProc)
    with patch("tchiko.antigravity_runtime.os.killpg", side_effect=ProcessLookupError):
        ok, _err = sess._ensure_started(AgyLaunchSpec(agy_bin="/bin/true", cwd="/tmp", skip_permissions=True))
        assert ok is True
        t = threading.Thread(target=sess.reset, daemon=True)
        t.start()
        assert kill_entered.wait(timeout=1.0)
        t0 = time.monotonic()
        alive = sess.is_alive
        elapsed = time.monotonic() - t0
        release_kill.set()
        t.join(timeout=2.0)
        assert alive is False
        assert elapsed < 0.25


def test_t5_agy_launch_spec_isolates_live_direct_and_live_mode_across_transitions(tmp_path: Path) -> None:
    cfg = ConfigManager(tmp_path / "settings.json")
    cfg.set_all_permissions(True)
    cfg.data["agent"]["use_antigravity_sdk"] = False
    cfg.data["agent"]["use_agy_cli_fallback"] = True
    cfg.data["agent"]["warm_session"] = True
    cfg.data["agent"]["thinking_level"] = "low"
    cfg.data["agent"]["live_thinking_level"] = "low"
    tk = LinuxSystemToolkit(cfg)
    eng = TchikoAgentEngine(cfg, tk, experiences_dir=tmp_path / "exp")
    eng.agy_bin = "/bin/echo"
    eng.sessions.add_turn_memory = lambda *_a, **_k: None  # type: ignore[method-assign]

    spawned_cmds: list[list[str]] = []
    sent_payloads: list[str] = []

    class _FakeWarmProc:
        def __init__(self, cmd, **_kw) -> None:
            spawned_cmds.append(list(cmd))
            self.pid = 77000 + len(spawned_cmds)
            self.returncode = None
            self._ev = threading.Event()
            self._lines = [json.dumps({"event": "init", "conversation_id": f"conv-{len(spawned_cmds)}"}) + "\n"]
            self._ev.set()
            self.stdin = SimpleNamespace(write=self._write, flush=lambda: None)
            self.stderr = iter([])
            self.stdout = self._iter()

        def _write(self, data: str) -> int:
            obj = json.loads(data)
            sent_payloads.append(str(obj["message"]["content"]))
            self._lines.append(
                json.dumps({"event": "result", "result": {"status": "OK", "response": "ok"}}) + "\n"
            )
            self._ev.set()
            return len(data)

        def _iter(self):
            while self.returncode is None:
                if self._lines:
                    yield self._lines.pop(0)
                else:
                    self._ev.clear()
                    self._ev.wait(timeout=0.05)

        def poll(self):
            return self.returncode

        def terminate(self):
            self.returncode = 0
            self._ev.set()

        def kill(self):
            self.returncode = -9
            self._ev.set()

        def wait(self, timeout=None):
            return 0

    eng._warm_agy = WarmAgySession(popen_factory=_FakeWarmProc)
    try:
        # Turn 1: non-Live chat routed to warm agy
        cfg.data["live_mode"]["enabled"] = False
        done1 = threading.Event()
        eng.process_prompt_async(
            "explain why nginx workers restart under high load",
            on_thought=lambda _t: None,
            on_tool_call=lambda _n, _a: None,
            on_token=lambda _t: None,
            on_complete=lambda _txt: done1.set(),
            on_state_change=lambda _s: None,
            live_direct=False,
        )
        assert done1.wait(3.0)

        # Turn 2: switch to Live Mode direct execution
        cfg.data["live_mode"]["enabled"] = True
        done2 = threading.Event()
        eng.process_prompt_async(
            "check systemd failed units",
            on_thought=lambda _t: None,
            on_tool_call=lambda _n, _a: None,
            on_token=lambda _t: None,
            on_complete=lambda _txt: done2.set(),
            on_state_change=lambda _s: None,
            live_direct=True,
        )
        assert done2.wait(3.0)
    finally:
        eng.shutdown()

    assert len(spawned_cmds) == 2
    assert len(sent_payloads) == 2
    assert "[LIVE MODE FAST EXECUTION]" in sent_payloads[1]
    assert "[LIVE DESKTOP POINTER]" in sent_payloads[1]


def test_t5_warm_sdk_mid_stream_error_does_not_return_empty_success(tmp_path: Path) -> None:
    cfg = ConfigManager(tmp_path / "settings.json")
    cfg.set_all_permissions(True)
    cfg.data["live_mode"]["enabled"] = True
    tk = LinuxSystemToolkit(cfg)
    eng = TchikoAgentEngine(cfg, tk, experiences_dir=tmp_path / "exp")
    eng.sessions.add_turn_memory = lambda *_a, **_k: None  # type: ignore[method-assign]

    class _PartialBoomResp:
        def __aiter__(self):
            async def _g():
                yield "partial-token "
                raise RuntimeError("mid-stream sdk crash")

            return _g()

    class _OkResp:
        def __aiter__(self):
            async def _g():
                yield "recovered"

            return _g()

    calls = {"n": 0}

    class _FakeCM:
        async def __aenter__(self):
            calls["n"] += 1
            self._idx = calls["n"]
            return self

        async def __aexit__(self, *_a):
            return None

        async def chat(self, _p):
            return _PartialBoomResp() if self._idx == 1 else _OkResp()

    eng._warm_sdk = WarmSdkAgent(agent_factory=lambda _c: _FakeCM())
    done = threading.Event()
    completes: list[str] = []
    with (
        patch("tchiko.agent_engine.HAS_ANTIGRAVITY_SDK", True),
        patch("tchiko.agent_engine.LocalAgentConfig", lambda **kw: SimpleNamespace(**kw)),
        patch("tchiko.agent_engine.CapabilitiesConfig", lambda **kw: SimpleNamespace(**kw)),
        patch("tchiko.agent_engine.Agent", lambda _cfg: _FakeCM()),
    ):
        eng.process_prompt_async(
            "check disk usage",
            on_thought=lambda _t: None,
            on_tool_call=lambda _n, _a: None,
            on_token=lambda _t: None,
            on_complete=lambda txt: (completes.append(txt), done.set()),
            on_state_change=lambda _s: None,
            live_direct=True,
        )
        assert done.wait(3.0)
    eng.shutdown()
    assert completes and completes[0] != ""
    assert ("mid-stream sdk crash" in completes[0]) or ("recovered" in completes[0])


def test_t5_warm_sdk_shutdown_unblocks_inflight_turn_quickly() -> None:
    entered = threading.Event()

    class _SlowCM:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return None

        async def chat(self, _p):
            entered.set()
            await asyncio.sleep(5.0)
            return iter(["ok"])

    warm = WarmSdkAgent(agent_factory=lambda _c: _SlowCM())
    done = threading.Event()
    t0 = time.monotonic()

    def _run() -> None:
        warm.try_run_turn(
            fingerprint=("f",),
            sdk_config=object(),
            prompt="hi",
            on_thought=lambda _t: None,
            on_tool_call=lambda _n, _a: None,
            on_token_raw=lambda _t: None,
            on_state_change=lambda _s: None,
            timeout_sec=10.0,
        )
        done.set()

    threading.Thread(target=_run, daemon=True).start()
    assert entered.wait(timeout=1.5)
    warm.shutdown()
    assert done.wait(1.0)
    assert (time.monotonic() - t0) < 1.5


def test_t5_transcribe_wav_healthy_empty_live_stt_skips_vllm_and_ollama_fallback(tmp_path: Path) -> None:
    invalidate_model_probe_cache()
    hits: list[tuple[str, str]] = []

    class _EmptyLiveSttHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, _fmt, *_args) -> None:
            return

        def do_GET(self) -> None:  # noqa: N802
            hits.append(("GET", self.path))
            body = json.dumps({"data": [{"id": "ibm-granite/granite-speech-5.0-470m-turboctc"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:  # noqa: N802
            n = int(self.headers.get("Content-Length") or "0")
            if n > 0:
                self.rfile.read(n)
            hits.append(("POST", self.path))
            body = json.dumps({"text": ""}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _EmptyLiveSttHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        cfg = ConfigManager(tmp_path / "settings.json")
        cfg.data["voice"]["backend"] = "auto"
        cfg.data["voice"]["stt_base_url"] = f"http://127.0.0.1:{srv.server_address[1]}"
        cfg.data["voice"]["stt_runtime"] = "transcriptions"
        ve = TchikoVoiceEngine(cfg)
        with (
            patch.object(ve, "_pick_vllm_stt_target", side_effect=AssertionError("must not fall through to vLLM")),
            patch.object(ve, "_post_transcription", side_effect=AssertionError("must not fall through to Ollama")),
        ):
            res = ve.transcribe_wav(b"RIFF\x00\x00\x00\x00WAVEfmt ")
        assert res is None
        assert ("POST", "/v1/audio/transcriptions") in hits
    finally:
        srv.shutdown()
        srv.server_close()


def test_t5_speak_barge_in_preserves_hearing_state_and_releases_queue_lock(tmp_path: Path) -> None:
    cfg = ConfigManager(tmp_path / "settings.json")
    cfg.data["voice"]["stream_tts"] = False
    states: list[tuple[str, str]] = []
    ve = TchikoVoiceEngine(cfg, on_voice_state=lambda s, d: states.append((s, d)))
    ve._active = True

    synth_started = threading.Event()
    release_synth = threading.Event()

    def _slow_synth(_text: str) -> bytes:
        synth_started.set()
        release_synth.wait(timeout=2.0)
        return b"RIFF\x00\x00\x00\x00WAVEfmt "

    ve.synthesize_wav = _slow_synth  # type: ignore[method-assign]
    ve.play_wav_bytes = lambda _wav: True  # type: ignore[method-assign]

    ve.speak("First sentence. Second sentence.", blocking=False)
    assert synth_started.wait(timeout=1.5)
    ve.stop_speaking()
    ve._emit_state("hearing", "Listening (interrupted)…")

    acquired = _wait_until(
        lambda: ve._speak_queue_lock.acquire(blocking=False) and (ve._speak_queue_lock.release() or True),
        timeout=0.5,
    )
    release_synth.set()
    assert acquired is True
    assert states[-1] == ("hearing", "Listening (interrupted)…")


def test_t5_ws_coalesced_frame_after_101_and_on_partial_exception_resilience() -> None:
    close_realtime_ws_pool()
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", 0))
    s.listen(2)
    port = s.getsockname()[1]

    def _srv() -> None:
        c, _ = s.accept()
        buf = c.recv(4096)
        key = [
            line.split(":", 1)[1].strip()
            for line in buf.decode("latin1").splitlines()
            if line.lower().startswith("sec-websocket-key:")
        ][0]
        c.sendall(
            (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {_ws_accept(key)}\r\n\r\n"
            ).encode()
            + _ws_frame({"type": "session.created"})
        )
        c.close()

    threading.Thread(target=_srv, daemon=True).start()
    ws = _MiniWebSocket(f"ws://127.0.0.1:{port}/v1/realtime", timeout=0.5)
    ws.connect()
    kind, obj = ws.recv_event(timeout=0.3)
    ws.close()
    s.close()
    assert kind == "msg" and obj == {"type": "session.created"}

    # Part B: exception in on_partial must not abort stream or lose final transcript
    s2 = socket.socket()
    s2.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s2.bind(("127.0.0.1", 0))
    s2.listen(2)
    port2 = s2.getsockname()[1]

    def _srv2() -> None:
        c, _ = s2.accept()
        try:
            buf = b""
            while b"\r\n\r\n" not in buf:
                ch = c.recv(4096)
                if not ch:
                    break
                buf += ch
            key = [
                line.split(":", 1)[1].strip()
                for line in buf.decode("latin1").splitlines()
                if line.lower().startswith("sec-websocket-key:")
            ][0]
            c.sendall(
                (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {_ws_accept(key)}\r\n\r\n"
                ).encode()
            )
            while True:
                h = c.recv(2)
                if len(h) < 2 or (h[0] & 0x0F) == 8:
                    break
                n = h[1] & 0x7F
                if n == 126:
                    n = struct.unpack("!H", c.recv(2))[0]
                elif n == 127:
                    n = struct.unpack("!Q", c.recv(8))[0]
                m = c.recv(4) if (h[1] & 0x80) else b""
                pay = b""
                while len(pay) < n:
                    pay += c.recv(n - len(pay))
                if m:
                    pay = bytes(b ^ m[i % 4] for i, b in enumerate(pay))
                if json.loads(pay).get("type") == "input_audio_buffer.commit":
                    c.sendall(_ws_frame({"type": "conversation.item.input_audio_transcription.partial", "transcript": "open"}))
                    c.sendall(_ws_frame({"type": "conversation.item.input_audio_transcription.completed", "transcript": "open firefox"}))
                    break
        finally:
            c.close()

    threading.Thread(target=_srv2, daemon=True).start()
    try:
        text, failed = _transcribe_realtime_with_status(
            b"RIFF\x00\x00\x00\x00WAVEfmt ",
            base_url=f"http://127.0.0.1:{port2}",
            model="voxtral-realtime",
            on_partial=lambda _p: (_ for _ in ()).throw(RuntimeError("boom in partial")),
            timeout=2.0,
        )
        assert failed is False
        assert text == "open firefox"
    finally:
        s2.close()
        close_realtime_ws_pool()


def test_t5_gemini_post_json_catches_http_exception() -> None:
    reset_gemini_speech_backoff()
    try:
        with (
            patch.dict("os.environ", {"TCHIKO_LIVE_GEMINI_SPEECH": "1", "GEMINI_API_KEY": "k"}, clear=False),
            patch("urllib.request.urlopen", side_effect=http.client.IncompleteRead(b"part", 10)),
        ):
            assert _post_json("http://127.0.0.1:9/v1beta/interactions", {"a": 1}, 0.5) is None
            assert is_gemini_speech_in_backoff() is True
    finally:
        reset_gemini_speech_backoff()


def test_t5_stale_agy_conversation_id_does_not_double_spawn_oneshot(tmp_path: Path) -> None:
    cfg = ConfigManager(tmp_path / "settings.json")
    cfg.set_all_permissions(True)
    cfg.data["agent"]["use_antigravity_sdk"] = False
    cfg.data["agent"]["use_agy_cli_fallback"] = True
    cfg.data["agent"]["warm_session"] = True
    tk = LinuxSystemToolkit(cfg)
    eng = TchikoAgentEngine(cfg, tk, experiences_dir=tmp_path / "exp")
    eng.agy_bin = "/bin/echo"
    eng.memory["agy_conversation_id"] = "stale-conv-123"
    eng.memory["agy_conversation_ts"] = int(time.time())
    eng.sessions.add_turn_memory = lambda *_a, **_k: None  # type: ignore[method-assign]

    spawned_cmds: list[list[str]] = []

    class _Proc:
        def __init__(self, cmd, **_kw) -> None:
            spawned_cmds.append(list(cmd))
            self.pid = 88000 + len(spawned_cmds)
            self.returncode = None
            if "--conversation" in cmd:
                self.returncode = 1
                self.stdin = SimpleNamespace(write=lambda _d: 0, flush=lambda: None)
                self.stderr = iter(["unknown conversation id\n"])
                self.stdout = iter([])
            else:
                self._ev = threading.Event()
                self._lines = [json.dumps({"event": "init", "conversation_id": "fresh-conv-1"}) + "\n"]
                self._ev.set()
                self.stdin = SimpleNamespace(write=self._write, flush=lambda: None)
                self.stderr = iter([])
                self.stdout = self._iter()

        def _write(self, data: str) -> int:
            self._lines.append(
                json.dumps({"event": "result", "result": {"status": "OK", "response": "fresh ok"}}) + "\n"
            )
            self._ev.set()
            return len(data)

        def _iter(self):
            while self.returncode is None:
                if self._lines:
                    yield self._lines.pop(0)
                else:
                    self._ev.clear()
                    self._ev.wait(timeout=0.05)

        def poll(self):
            return self.returncode

        def terminate(self):
            self.returncode = 0

        def kill(self):
            self.returncode = -9

        def wait(self, timeout=None):
            return self.returncode or 0

    eng._warm_agy = WarmAgySession(popen_factory=_Proc)
    done = threading.Event()
    completes: list[str] = []
    with patch("tchiko.agent_engine.asyncio.create_subprocess_exec", side_effect=AssertionError("must not spawn duplicate one-shot for stale conv_id")):
        eng.process_prompt_async(
            "check uptime",
            on_thought=lambda _t: None,
            on_tool_call=lambda _n, _a: None,
            on_token=lambda _t: None,
            on_complete=lambda txt: (completes.append(txt), done.set()),
            on_state_change=lambda _s: None,
            live_direct=True,
        )
        assert done.wait(3.0)
    eng.shutdown()
    stale_spawns = [c for c in spawned_cmds if "--conversation" in c]
    assert len(stale_spawns) == 1
    assert completes == ["fresh ok"]


def test_t5_tts_empty_models_list_cached_without_cosyvoice_health_fallback() -> None:
    invalidate_model_probe_cache()
    hits = {"models": 0, "health": 0}

    class _EmptyModelsHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, _fmt, *_args) -> None:
            return

        def do_GET(self) -> None:  # noqa: N802
            if self.path.startswith("/v1/models"):
                hits["models"] += 1
                body = json.dumps({"data": []}).encode()
            else:
                hits["health"] += 1
                body = json.dumps({"ok": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _EmptyModelsHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}"
        cfg = {"voice": {"tts_base_url": url}}
        with patch("tchiko.tts_runtime.tts_base_urls", return_value=[url]):
            assert pick_tts_target(cfg) is None
            assert pick_tts_target(cfg) is None
        assert hits["models"] == 1
        assert hits["health"] == 0
    finally:
        srv.shutdown()
        srv.server_close()


def test_t5_stream_sentence_wavs_and_close_http_pool() -> None:
    cfg = {"voice": {"tts_base_url": "http://127.0.0.1:9"}}
    with patch("tchiko.tts_runtime.synthesize_clone_wav", side_effect=[b"RIFF1", None, b"RIFF2"]):
        got = list(stream_sentence_wavs("One. Two. Three.", cfg))
    assert got == [("One.", b"RIFF1"), ("Three.", b"RIFF2")]
    close_http_pool()


def test_t5_unit_env_store_experiences_and_rc_pair_store_isolated(tmp_path: Path) -> None:
    assert "tchiko_pytest_" in str(env_store.active_store_dir())
    reg = ExperienceRegistry(seed_starters=False)
    assert "tchiko_pytest_" in str(reg.experiences_dir)
    assert "tchiko_pytest_" in str(RemoteControlService.DEFAULT_PAIR_STORE_PATH)
