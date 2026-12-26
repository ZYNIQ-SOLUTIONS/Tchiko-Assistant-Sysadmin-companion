"""Tchiko RC service (`tchiko/remote/service.py`).

Runs the encrypted single-connection remote-control bridge on a dedicated asyncio thread:

- Generates short-lived, single-use Tchiko Sigil pairing sessions (120 s TTL, burned on pair).
- Persists at most one paired device credential in `config/rc_pair.json` (mode `0600`) so the
  paired browser reconnects automatically without re-scanning. Pairing a new device revokes the old.
- Enforces **strictly one active authenticated connection** at a time.
- Bridges every Tchiko Desktop capability over the AES-256-GCM `SecureChannel`:
  chat streaming, inline command approvals, live CPU/RAM/Disk telemetry, activity timeline,
  all Settings (access, capabilities, policies, model, companion coat/size/opacity/behaviour),
  and mascot moods.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import inspect
import io
import json
import logging
import os
import secrets
import socket
import threading
import time
import wave
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

import config

from ..agent_engine import TchikoAgentEngine
from ..config_manager import (
    ConfigManager,
    PROJECT_ROOT,
    VALID_ACCESS_POLICIES,
    VALID_TOOL_POLICIES,
)
from ..desktop_agent import DESKTOP_BACKENDS, VISION_MODELS, get_screen_size
from ..live_config import (
    direct_execute_enabled,
    is_live_casual_talk,
    should_speak_casual_talk,
    should_speak_live_action,
    should_use_direct_live_fast_path,
    wants_live_brief_or_followup,
)
from ..live_guardrails import KillSwitch, VerbalConfirmGate, guard_action
from ..live_mode import LiveModeController
from ..mood_names import EMOTION_LIST
from ..system_tools import LinuxSystemToolkit
from ..tts_runtime import configured_vllm_tts_url


def _stored_rc_public_url() -> str:
    try:
        from ..env_store import stored_or_env

        return stored_or_env("rc_public_url")
    except Exception:
        return ""
from ..voice_engine import (
    VOICE_CHOICES,
    VOICE_MODELS,
    TchikoVoiceEngine,
    detect_instant_voice_control,
    is_stt_hallucination,
    matched_live_desktop_command,
    normalize_transcript,
    pcm16_to_wav_bytes,
    prepare_speech_text,
    split_speech_sentences,
    trim_pcm16_silence,
)
from . import PROTOCOL_VERSION
from .crypto import (
    CryptoError,
    DIR_CLIENT_TO_SERVER,
    DIR_SERVER_TO_CLIENT,
    EcdhKeyPair,
    SecureChannel,
    b64u_decode,
    b64u_encode,
    derive_session_keys,
    proof,
    safety_code,
    transcript_hash,
)
from .server import RemoteHttpWsServer, WebSocketClosed, WebSocketConnection
from .sigil import SigilPayload, render_svg
from .tunnel import CloudflareTunnelManager, install_cloudflared as _install_cloudflared, resolve_tunnel_token

PAIR_TTL_SEC = 120.0
MAX_PENDING_HANDSHAKES = 4
HANDSHAKE_TIMEOUT_SEC = 15.0
RATE_WINDOW_SEC = 60.0
RATE_MAX_FAILURES = 12
MAX_ACTIVITY_LOG = 300
DEFAULT_RC_PORT = 8765
DEFAULT_RC_TUNNEL_PORT = 8766


@dataclass
class PairingSession:
    payload: SigilPayload
    created_at: float
    expires_at: float
    used: bool = False

    @property
    def remaining_sec(self) -> float:
        return max(0.0, self.expires_at - time.monotonic())

    @property
    def active(self) -> bool:
        return not self.used and time.monotonic() < self.expires_at

    def svg(self, size: int = 340) -> str:
        return render_svg(self.payload.codeword(), size=size, with_card=True)

    def pair_fragment(self) -> str:
        return b64u_encode(self.payload.payload_bytes())


@dataclass
class ActiveClient:
    ws: WebSocketConnection
    channel: SecureChannel
    device_id: str
    device_name: str
    safety_code: str
    connected_at: float
    peer_ip: str
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class RemoteControlService:
    """Thread-safe controller owning the HTTPS/WSS server, pairing state, and engine bridge."""

    DEFAULT_PAIR_STORE_PATH = PROJECT_ROOT / "config" / "rc_pair.json"
    DEFAULT_CERT_DIR = Path.home() / ".config" / "tchiko"

    def __init__(
        self,
        config: ConfigManager,
        toolkit: LinuxSystemToolkit,
        engine: TchikoAgentEngine,
        host: str = "0.0.0.0",
        port: int = DEFAULT_RC_PORT,
        use_tls: bool = True,
        static_dir: Optional[Path] = None,
        pair_store_path: Optional[Path] = None,
        cert_dir: Optional[Path] = None,
        on_status_change: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_remote_mood: Optional[Callable[[str], None]] = None,
        on_remote_prompt_mirror: Optional[Callable[[str, str], None]] = None,
        tunnel_enabled: Optional[bool] = None,
        tunnel_mode: Optional[str] = None,
        tunnel_token: Optional[str] = None,
        tunnel_public_url: Optional[str] = None,
        tunnel_local_port: Optional[int] = None,
        tunnel_manager: Optional[CloudflareTunnelManager] = None,
        voice_engine: Optional[TchikoVoiceEngine] = None,
        live_mode: Optional[LiveModeController] = None,
    ) -> None:
        self.config = config
        self.toolkit = toolkit
        self.engine = engine
        self.host = host
        self.port = port
        self.use_tls = use_tls
        # Fixed localhost-only plain HTTP port for Cloudflare Tunnel / local reverse proxies
        # (avoids self-signed TLS 502 errors and changing LAN IPs).
        if tunnel_local_port is not None:
            self.tunnel_local_port: Optional[int] = tunnel_local_port
        elif use_tls:
            self.tunnel_local_port = 0 if port == 0 else (DEFAULT_RC_TUNNEL_PORT if port == DEFAULT_RC_PORT else port + 1)
        else:
            self.tunnel_local_port = None
        self.static_dir = static_dir or (PROJECT_ROOT / "rc")
        self.pair_store_path = pair_store_path or self.DEFAULT_PAIR_STORE_PATH
        self.cert_dir = cert_dir or self.DEFAULT_CERT_DIR

        self._on_status_change = on_status_change
        self._on_remote_mood = on_remote_mood
        self._on_remote_prompt_mirror = on_remote_prompt_mirror

        self._tunnel_enabled_override = tunnel_enabled
        self._tunnel_mode_override = tunnel_mode
        self._tunnel_token_override = tunnel_token
        self._tunnel_public_url_override = tunnel_public_url
        self.tunnel = tunnel_manager or CloudflareTunnelManager(on_state_change=self._on_tunnel_state_change)

        self._lock = threading.RLock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._ready_event = threading.Event()
        self._stopping = threading.Event()
        self._start_error: Optional[BaseException] = None
        self._server: Optional[RemoteHttpWsServer] = None
        self._tunnel_http_server: Optional[RemoteHttpWsServer] = None

        self._pairing: Optional[PairingSession] = None
        self._paired_device: Optional[Dict[str, Any]] = self._load_paired_device()
        self._active: Optional[ActiveClient] = None
        self._pending_handshakes = 0
        self._auth_failures: Dict[str, List[float]] = {}

        # Shared agent runtime state visible to the remote client.
        self._agent_status = "idle"
        self._agent_mood = "idle"
        self._activity: Deque[Dict[str, str]] = deque(maxlen=MAX_ACTIVITY_LOG)
        self._pending_approvals: Dict[str, Tuple[str, Callable[[], None], Callable[[], None]]] = {}
        self._busy = False
        self._reply_started = 0.0
        self._reply_tools = 0
        self._telemetry_task: Optional[asyncio.Task[Any]] = None
        self._screen_stream_task: Optional[asyncio.Task[Any]] = None

        # Live Mode bridge (voice STT/TTS + live screen stream + remote desktop input)
        self._voice_engine: Optional[TchikoVoiceEngine] = voice_engine
        self._live_mode: Optional[LiveModeController] = None
        self._owns_live_mode = False
        self._screen_subscribed = False
        self._screen_fps = 4.0
        self._last_screen_hash = ""
        self._live_tts_epoch = 0
        self._last_rc_utterance_gen = 0
        self._noca_busy_epoch: Optional[int] = None
        self._last_rc_spoken_text = ""
        self._rc_confirm_gate = VerbalConfirmGate()
        self._rc_kill_switch = KillSwitch()
        if live_mode is not None:
            self.attach_live_mode(live_mode, voice_engine)

        self.config.subscribe(self._on_config_changed)
        self.engine.experiences.subscribe(self._on_experiences_changed)
        self.engine.brain.subscribe(self._on_brain_changed)

    def attach_live_mode(
        self,
        live_mode: LiveModeController,
        voice_engine: Optional[TchikoVoiceEngine] = None,
    ) -> None:
        """Attach Tchiko Desktop's shared `LiveModeController` & `TchikoVoiceEngine`."""
        with self._lock:
            if self._live_mode is not None and self._live_mode is not live_mode:
                try:
                    self._live_mode.unsubscribe(self._on_live_mode_state_changed)
                except Exception:
                    pass
                if self._owns_live_mode:
                    try:
                        self._live_mode.stop()
                    except Exception:
                        pass
            self._live_mode = live_mode
            self._voice_engine = voice_engine or live_mode.voice_engine
            self._owns_live_mode = False
            live_mode.subscribe(self._on_live_mode_state_changed)

    def _ensure_voice_and_live(self) -> Tuple[TchikoVoiceEngine, LiveModeController]:
        """Return `(voice_engine, live_mode)`, lazily creating headless instances if needed."""
        with self._lock:
            if self._voice_engine is None:
                self._voice_engine = TchikoVoiceEngine(config=self.config)
            if self._live_mode is None:
                self._live_mode = LiveModeController(
                    config=self.config,
                    voice_engine=self._voice_engine,
                    desktop_agent=self.engine.desktop_agent,
                )
                if self._voice_engine.on_voice_state is None:
                    self._voice_engine.on_voice_state = self._live_mode.on_voice_state_update
                self._live_mode.subscribe(self._on_live_mode_state_changed)
                self._owns_live_mode = True
            return self._voice_engine, self._live_mode

    def _live_guardrails(
        self, lm: Optional[LiveModeController] = None
    ) -> Tuple[VerbalConfirmGate, KillSwitch, Optional[Any]]:
        """Return ``(confirm_gate, kill_switch, live_upgrade)`` sharing Desktop state when attached."""
        target_lm = lm if lm is not None else getattr(self, "_live_mode", None)
        upgrade = getattr(target_lm, "upgrade", None) if target_lm is not None else None
        if upgrade is not None:
            confirm = getattr(upgrade, "confirm", None)
            kill = getattr(upgrade, "kill", None)
            if confirm is not None and kill is not None:
                return confirm, kill, upgrade
        confirm = getattr(self, "_rc_confirm_gate", None)
        if confirm is None:
            confirm = VerbalConfirmGate()
            self._rc_confirm_gate = confirm
        kill = getattr(self, "_rc_kill_switch", None)
        if kill is None:
            kill = KillSwitch()
            self._rc_kill_switch = kill
        return confirm, kill, upgrade

    # ── Lifecycle ────────────────────────────────────────────────────────────
    def start(self, *, background: bool = False) -> int:
        """Start HTTPS/WSS. Desktop startup need not wait for TLS and tunnel setup."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return self.bound_port
            self._ready_event.clear()
            self._stopping.clear()
            self._start_error = None
            self._thread = threading.Thread(target=self._run_loop, name="tchiko-rc", daemon=True)
            self._thread.start()
            server_thread = self._thread

        if background:
            def _finish_start() -> None:
                try:
                    self._wait_for_server(server_thread)
                except Exception as exc:
                    logging.getLogger(__name__).warning("RC startup failed (%s)", type(exc).__name__)

            threading.Thread(target=_finish_start, name="tchiko-rc-start", daemon=True).start()
        else:
            self._wait_for_server(server_thread)
        return self.bound_port

    def _wait_for_server(self, server_thread: threading.Thread) -> None:
        if not self._ready_event.wait(timeout=15.0):
            raise TimeoutError("Remote server startup timed out")
        if self._start_error is not None:
            raise self._start_error
        if self._stopping.is_set() or server_thread is not self._thread:
            return
        if self._should_auto_start_tunnel() and not self._stopping.is_set() and server_thread.is_alive():
            self.start_tunnel(wait_timeout=0.0)

    def stop(self) -> None:
        """Cleanly shut down active connection, Cloudflare Tunnel, tasks, and the asyncio loop."""
        self._stopping.set()
        self._screen_subscribed = False
        self._live_tts_epoch += 1
        try:
            if self._live_mode is not None:
                self._live_mode.unsubscribe(self._on_live_mode_state_changed)
                if self._owns_live_mode:
                    self._live_mode.stop()
        except Exception:
            pass
        try:
            self.tunnel.stop(emit=False)
        except Exception:
            pass
        try:
            self.config.unsubscribe(self._on_config_changed)
        except Exception:
            pass
        try:
            if hasattr(self.engine.experiences, "unsubscribe"):
                self.engine.experiences.unsubscribe(self._on_experiences_changed)
            if hasattr(self.engine.brain, "unsubscribe"):
                self.engine.brain.unsubscribe(self._on_brain_changed)
        except Exception:
            pass
        self._cancel_pending_approvals()
        loop = self._loop
        if loop is not None and self._ready_event.is_set() and loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(self._shutdown_async(), loop)
            try:
                fut.result(timeout=5.0)
            except Exception:
                pass
            loop.call_soon_threadsafe(loop.stop)
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        self._loop = None
        self._thread = None

    @property
    def bound_port(self) -> int:
        return self._server.bound_port if self._server is not None else self.port

    @property
    def bound_tunnel_port(self) -> Optional[int]:
        if self._tunnel_http_server is not None:
            return self._tunnel_http_server.bound_port
        return self.bound_port if not self.use_tls else self.tunnel_local_port

    def local_origin_url(self) -> str:
        scheme = "https" if self.use_tls else "http"
        return f"{scheme}://127.0.0.1:{self.bound_port}"

    def tunnel_origin_url(self) -> str:
        """Fixed loopback-only HTTP URL for Cloudflare Tunnel (`http://127.0.0.1:8766`)."""
        if self._tunnel_http_server is not None:
            return f"http://127.0.0.1:{self._tunnel_http_server.bound_port}"
        return self.local_origin_url()

    def local_urls(self) -> List[str]:
        if self._server is not None:
            return self._server.urls()
        scheme = "https" if self.use_tls else "http"
        return [f"{scheme}://localhost:{self.port}"]

    def urls(self) -> List[str]:
        local = self.local_urls()
        pub = self.tunnel.public_url
        if pub:
            return [pub] + [u for u in local if u != pub]
        return local

    def primary_url(self) -> str:
        pub = self.tunnel.public_url
        if pub:
            return pub
        all_urls = self.urls()
        return all_urls[0] if all_urls else f"https://localhost:{self.bound_port}"

    # ── Cloudflare Tunnel integration ────────────────────────────────────────
    def _tunnel_config(self) -> Dict[str, Any]:
        remote_cfg = self.config.data.get("remote", {})
        cf = remote_cfg.get("cloudflare_tunnel", {}) if isinstance(remote_cfg, dict) else {}
        return cf if isinstance(cf, dict) else {}

    def configured_tunnel_token(self) -> str:
        """Return the configured Cloudflare Tunnel token (override, settings.json, or env)."""
        cf = self._tunnel_config()
        raw = self._tunnel_token_override if self._tunnel_token_override is not None else str(cf.get("tunnel_token") or "")
        return resolve_tunnel_token(raw)

    def _should_auto_start_tunnel(self) -> bool:
        if self._tunnel_enabled_override is not None:
            return bool(self._tunnel_enabled_override)
        if self.configured_tunnel_token():
            return True
        return bool(self._tunnel_config().get("enabled", False))

    def ensure_tunnel_for_token(self, wait_timeout: float = 0.0) -> Dict[str, Any]:
        """Always check for a configured token: use Cloudflare Tunnel if present, else local link."""
        if self._server is None:
            return self.tunnel_status()
        if self._tunnel_enabled_override is False:
            return self.tunnel_status()

        cf = self._tunnel_config()
        tok = self.configured_tunnel_token()
        pub = (
            self._tunnel_public_url_override
            if self._tunnel_public_url_override is not None
            else str(cf.get("public_url") or "")
        ).strip().rstrip("/")

        if tok:
            needs_start = (
                self.tunnel.state not in ("starting", "running")
                or self.tunnel.mode != "named"
                or self.tunnel.active_token != tok
                or self.tunnel.configured_public_url != pub
            )
            if needs_start:
                return self.start_tunnel(
                    mode="named",
                    token=tok,
                    public_url=pub,
                    wait_timeout=wait_timeout,
                    persist=False,
                )
        else:
            if self.tunnel.state in ("starting", "running") and self.tunnel.mode == "named":
                self.stop_tunnel(persist=False)
        return self.tunnel_status()

    def _allowed_origins(self) -> List[str]:
        out: List[str] = []
        for url in (
            self.tunnel.public_url,
            self._tunnel_public_url_override or "",
            str(self._tunnel_config().get("public_url") or ""),
            config.get_env("TCHIKO_RC_PUBLIC_URL", "") or "",
            _stored_rc_public_url(),
        ):
            u = url.strip().rstrip("/")
            if u and u not in out:
                out.append(u)
        return out

    def _on_tunnel_state_change(self, snap: Dict[str, Any]) -> None:
        self._emit_status()
        self._schedule_send({"type": "tunnel_status", "tunnel": snap})

    def tunnel_status(self) -> Dict[str, Any]:
        return self.tunnel.status_snapshot()

    def start_tunnel(
        self,
        mode: Optional[str] = None,
        token: Optional[str] = None,
        public_url: Optional[str] = None,
        protocol: Optional[str] = None,
        wait_timeout: float = 0.0,
        persist: bool = False,
    ) -> Dict[str, Any]:
        """Start the Cloudflare Tunnel pointing at this Tchiko RC server."""
        cf = self._tunnel_config()
        resolved_token = resolve_tunnel_token(
            token if token is not None else (self._tunnel_token_override or str(cf.get("tunnel_token") or ""))
        )
        eff_mode = (
            mode
            or self._tunnel_mode_override
            or ("named" if resolved_token else str(cf.get("mode") or "quick"))
        )
        eff_pub = (
            public_url
            if public_url is not None
            else (self._tunnel_public_url_override or str(cf.get("public_url") or ""))
        )
        eff_proto = protocol or str(cf.get("protocol") or "auto")

        if persist:
            rem = self.config.data.setdefault("remote", {})
            cf_dst = rem.setdefault("cloudflare_tunnel", {})
            cf_dst["enabled"] = True
            cf_dst["mode"] = eff_mode
            if public_url is not None:
                cf_dst["public_url"] = eff_pub
            if protocol is not None:
                cf_dst["protocol"] = eff_proto
            self.config.save(notify=True)

        origin = self.tunnel_origin_url()
        return self.tunnel.start(
            local_url=origin,
            mode=eff_mode,
            token=resolved_token,
            public_url=eff_pub,
            protocol=eff_proto,
            no_tls_verify=origin.startswith("https://"),
            wait_timeout=wait_timeout,
        )

    def stop_tunnel(self, persist: bool = False) -> None:
        """Stop the Cloudflare Tunnel and return to LAN-only access."""
        if persist:
            rem = self.config.data.setdefault("remote", {})
            cf_dst = rem.setdefault("cloudflare_tunnel", {})
            cf_dst["enabled"] = False
            self.config.save(notify=True)
        self.tunnel.stop()

    def install_cloudflared(self) -> Tuple[bool, str]:
        """Download and verify the official Linux `cloudflared` binary in `~/.local/bin/cloudflared`."""
        ok, msg = _install_cloudflared()
        self._emit_status()
        return ok, msg

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            self._server = RemoteHttpWsServer(
                static_dir=self.static_dir,
                ws_handler=self._handle_ws,
                host=self.host,
                port=self.port,
                cert_dir=self.cert_dir,
                use_tls=self.use_tls,
                allowed_origins_provider=self._allowed_origins,
            )
            loop.run_until_complete(self._server.start())
            if self.tunnel_local_port is not None:
                self._tunnel_http_server = RemoteHttpWsServer(
                    static_dir=self.static_dir,
                    ws_handler=self._handle_ws,
                    host="127.0.0.1",
                    port=self.tunnel_local_port,
                    cert_dir=self.cert_dir,
                    use_tls=False,
                    allowed_origins_provider=self._allowed_origins,
                )
                loop.run_until_complete(self._tunnel_http_server.start())
            self._telemetry_task = loop.create_task(self._telemetry_loop())
            self._screen_stream_task = loop.create_task(self._screen_stream_loop())
        except BaseException as exc:
            self._start_error = exc
            self._ready_event.set()
            loop.close()
            return
        stopped_during_start = False

        def _ready() -> None:
            nonlocal stopped_during_start
            self._ready_event.set()
            if self._stopping.is_set():
                stopped_during_start = True
                loop.stop()

        try:
            loop.call_soon(_ready)
            loop.run_forever()
            if stopped_during_start:
                loop.run_until_complete(self._shutdown_async())
        finally:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()

    async def _shutdown_async(self) -> None:
        if self._screen_stream_task is not None:
            self._screen_stream_task.cancel()
            self._screen_stream_task = None
        if self._telemetry_task is not None:
            self._telemetry_task.cancel()
            self._telemetry_task = None
        active = self._active
        self._active = None
        if active is not None:
            await active.ws.close(1001, "Server shutting down")
        if self._tunnel_http_server is not None:
            await self._tunnel_http_server.stop()
            self._tunnel_http_server = None
        if self._server is not None:
            await self._server.stop()

    # ── Pairing state ────────────────────────────────────────────────────────
    def new_pairing_session(self, ttl_sec: float = PAIR_TTL_SEC) -> PairingSession:
        """Create a fresh one-time Tchiko Sigil pairing session."""
        now = time.monotonic()
        session = PairingSession(
            payload=SigilPayload.generate(),
            created_at=now,
            expires_at=now + ttl_sec,
            used=False,
        )
        with self._lock:
            self._pairing = session
        self._emit_status()
        return session

    def get_or_create_pairing(self) -> PairingSession:
        with self._lock:
            if self._pairing is not None and self._pairing.active:
                return self._pairing
        return self.new_pairing_session()

    def status_snapshot(self) -> Dict[str, Any]:
        # Interface discovery can block in getaddrinfo. Don't hold the same
        # lock that config and Live Mode listeners need while waiting for DNS.
        local = self.local_urls()
        public = self.tunnel.public_url
        urls = [public] + [url for url in local if url != public] if public else local
        tunnel = self.tunnel_status()
        with self._lock:
            active = self._active
            paired = self._paired_device
            pairing = self._pairing
            return {
                "running": self._server is not None,
                "urls": urls,
                "local_urls": local,
                "tunnel_origin_url": self.tunnel_origin_url(),
                "primary_url": urls[0] if urls else f"https://localhost:{self.bound_port}",
                "tunnel": tunnel,
                "connected": active is not None,
                "device_name": active.device_name if active else (paired.get("device_name") if paired else ""),
                "device_id": active.device_id if active else (paired.get("device_id") if paired else ""),
                "peer_ip": active.peer_ip if active else "",
                "safety_code": active.safety_code if active else "",
                "paired": paired is not None,
                "pairing_active": bool(pairing and pairing.active),
                "pairing_remaining": round(pairing.remaining_sec, 1) if pairing else 0.0,
            }

    def disconnect_active(self, reason: str = "Disconnected by desktop") -> None:
        """Disconnect the currently connected remote client (keeps paired credential)."""
        loop = self._loop
        if loop is not None and loop.is_running():
            asyncio.run_coroutine_threadsafe(self._disconnect_active_async(reason), loop)

    def revoke_pairing_session(self) -> None:
        """Immediately invalidate any active one-time pairing sigil without unpairing an existing device."""
        with self._lock:
            self._pairing = None
        self._emit_status()

    def revoke_pairing(self) -> None:
        """Revoke the paired device credential and terminate any active remote connection."""
        with self._lock:
            self._paired_device = None
            self._pairing = None
            try:
                if self.pair_store_path.exists():
                    self.pair_store_path.unlink()
            except OSError:
                pass
        self.disconnect_active("Device unpaired from desktop")
        self._emit_status()

    async def _disconnect_active_async(self, reason: str) -> None:
        with self._lock:
            active = self._active
            self._active = None
        if active is not None:
            try:
                await self._send_encrypted(active, {"type": "kicked", "reason": reason})
            except Exception:
                pass
            await active.ws.close(4008, reason)
            self._emit_status()

    def _load_paired_device(self) -> Optional[Dict[str, Any]]:
        if not self.pair_store_path.exists():
            return None
        try:
            data = json.loads(self.pair_store_path.read_text(encoding="utf-8"))
            if (
                isinstance(data, dict)
                and isinstance(data.get("device_id"), str)
                and isinstance(data.get("resume_secret"), str)
            ):
                return data
        except Exception:
            pass
        return None

    def _save_paired_device(self, record: Dict[str, Any]) -> None:
        self.pair_store_path.parent.mkdir(parents=True, exist_ok=True)
        self.pair_store_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        try:
            os.chmod(self.pair_store_path, 0o600)
        except OSError:
            pass

    def _emit_status(self) -> None:
        if self._on_status_change is not None:
            try:
                self._on_status_change(self.status_snapshot())
            except Exception:
                pass

    # ── Desktop -> RC event mirroring ────────────────────────────────────────
    def notify_watchdog_alert(self, message: str) -> None:
        self._schedule_send({"type": "watchdog_alert", "message": message})

    def notify_desktop_prompt(self, prompt: str) -> None:
        self._schedule_send({"type": "chat_user", "text": prompt, "source": "desktop", "ts": _now_hm()})

    def notify_desktop_event(self, payload: Dict[str, Any]) -> None:
        self._schedule_send(payload)

    def notify_live_narration(self, narration: str) -> None:
        """Forward live desktop control or voice narration updates to Tchiko RC."""
        clean = str(narration or "").strip()
        if clean:
            self._schedule_send({"type": "live_narration", "text": clean, "ts": _now_hm()})

    def _on_live_mode_state_changed(self, _state: str, _detail: str) -> None:
        if self._active is not None:
            self._schedule_send({"type": "live_state", "live": self._build_live_snapshot()})

    def _build_live_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            lm = self._live_mode
            ve = self._voice_engine
            sub = self._screen_subscribed
            fps = self._screen_fps
        if lm is not None:
            snap = lm.status_snapshot()
        else:
            enabled = bool(
                self.config.data.get("live_mode", {}).get("enabled", False)
                or self.config.data.get("voice", {}).get("enabled", False)
            )
            controlling = bool(self.engine.desktop_agent.is_active)
            vis_active = bool(self.engine.desktop_agent.is_live_vision_running)
            snap = {
                "active": enabled,
                "state": "controlling" if controlling else ("listening" if enabled else "off"),
                "detail": "Controlling desktop…" if controlling else ("Live Mode ready" if enabled else "Live Mode off"),
                "voice_active": bool(ve.is_active) if ve is not None else False,
                "vision_active": vis_active,
                "controlling": controlling,
                "control_detail": "",
            }
        snap["screen_streaming"] = bool(sub)
        snap["screen_fps"] = round(float(fps), 1)
        return snap

    def _on_config_changed(self, data: Dict[str, Any]) -> None:
        # Both tunnel reconciliation and public_config's token-presence
        # lookup can touch SQLite. Neither belongs on a GTK save callback.
        sync_tunnel = self._server is not None and self._tunnel_enabled_override is None
        if self._active is None and not sync_tunnel:
            return

        def _sync() -> None:
            if self._active is not None:
                self._schedule_send({"type": "config_updated", "config": self._public_config(data)})
            if sync_tunnel and not self._stopping.is_set():
                self.ensure_tunnel_for_token(wait_timeout=0.0)

        threading.Thread(target=_sync, name="tchiko-cf-sync", daemon=True).start()

    def _on_experiences_changed(self, _event: str, _exp: Any) -> None:
        self._schedule_send({"type": "experiences_sync", **self._build_experiences_payload()})

    def _on_brain_changed(self, _event: str, _payload: Any) -> None:
        self._schedule_send({"type": "brain_sync", "brain": self.engine.brain.export_payload()})

    def _schedule_send(self, message: Dict[str, Any]) -> None:
        loop = self._loop
        if loop is None or not loop.is_running():
            return
        with self._lock:
            active = self._active
        if active is None:
            return
        asyncio.run_coroutine_threadsafe(self._send_encrypted(active, message), loop)

    # ── Rate limiting & device fingerprinting ────────────────────────────────
    @staticmethod
    def compute_device_fingerprint(device_name: str, peer_pubkey_hex: str) -> str:
        """Compute a stable 16-char hex device fingerprint from device name + public key."""
        import hashlib

        raw = f"{device_name.strip().lower()}::{peer_pubkey_hex.strip().lower()}".encode("utf-8")
        return hashlib.sha256(raw).hexdigest()[:16]

    def _is_rate_limited(self, ip: str) -> bool:
        now = time.monotonic()
        with self._lock:
            times = [t for t in self._auth_failures.get(ip, []) if now - t < RATE_WINDOW_SEC]
            self._auth_failures[ip] = times
            return len(times) >= RATE_MAX_FAILURES

    def _is_pairing_rate_limited(self, ip: str, max_attempts: int = 6) -> bool:
        """Dedicated tighter per-IP rate limit for pairing handshakes (default 6 / 60s)."""
        now = time.monotonic()
        with self._lock:
            attempts = getattr(self, "_pairing_attempts", None)
            if attempts is None:
                attempts = {}
                self._pairing_attempts = attempts
            times = [t for t in attempts.get(ip, []) if now - t < RATE_WINDOW_SEC]
            attempts[ip] = times
            return len(times) >= max_attempts

    def _record_pairing_attempt(self, ip: str) -> None:
        now = time.monotonic()
        with self._lock:
            attempts = getattr(self, "_pairing_attempts", None)
            if attempts is None:
                attempts = {}
                self._pairing_attempts = attempts
            times = [t for t in attempts.get(ip, []) if now - t < RATE_WINDOW_SEC]
            times.append(now)
            attempts[ip] = times

    def _record_failure(self, ip: str) -> None:
        now = time.monotonic()
        with self._lock:
            times = [t for t in self._auth_failures.get(ip, []) if now - t < RATE_WINDOW_SEC]
            times.append(now)
            self._auth_failures[ip] = times

    # ── WebSocket handshake & session loop ───────────────────────────────────
    async def _handle_ws(self, ws: WebSocketConnection) -> None:
        peer_ip = ws.peer[0]
        if self._is_rate_limited(peer_ip):
            await ws.close(4029, "Too many authentication attempts")
            return

        with self._lock:
            if self._pending_handshakes >= MAX_PENDING_HANDSHAKES:
                await ws.close(4029, "Server busy")
                return
            self._pending_handshakes += 1

        client: Optional[ActiveClient] = None
        try:
            client = await self._authenticate(ws, peer_ip)
        except WebSocketClosed:
            return
        except Exception:
            await ws.close(4001, "Handshake error")
            return
        finally:
            with self._lock:
                self._pending_handshakes = max(0, self._pending_handshakes - 1)

        if client is None:
            return

        # Enforce strictly ONE active connection: evict any previous session cleanly.
        previous: Optional[ActiveClient] = None
        with self._lock:
            previous = self._active
            self._active = client
            self._screen_subscribed = False
            self._last_screen_hash = ""
            self._live_tts_epoch += 1
            self._last_rc_utterance_gen = 0
        if previous is not None and previous is not client:
            try:
                await self._send_encrypted(
                    previous,
                    {"type": "replaced", "reason": f"Replaced by new connection from {client.device_name}"},
                )
            except Exception:
                pass
            await previous.ws.close(4009, "Replaced by new connection")

        self._emit_status()

        try:
            await self._send_encrypted(client, self._build_state_sync(client))
            while not ws.closed:
                kind, raw = await ws.recv()
                if kind != "binary" or not isinstance(raw, bytes):
                    await ws.close(1003, "Encrypted binary frames required")
                    break
                try:
                    plain = client.channel.open(raw)
                    msg = json.loads(plain.decode("utf-8"))
                except (CryptoError, ValueError, UnicodeDecodeError):
                    await ws.close(4002, "Channel integrity failure")
                    break
                if isinstance(msg, dict):
                    await self._dispatch_client_message(client, msg)
        except WebSocketClosed:
            pass
        finally:
            was_active = False
            with self._lock:
                if self._active is client:
                    self._active = None
                    was_active = True
            if was_active:
                self._screen_subscribed = False
                self._last_screen_hash = ""
                self._live_tts_epoch += 1
                self._cancel_pending_approvals()
                self._busy = False
                self._noca_busy_epoch = None
            self._emit_status()

    def _cancel_pending_approvals(self) -> None:
        """Deny and clear any orphaned approval requests so worker threads never hang."""
        pending = list(self._pending_approvals.items())
        self._pending_approvals.clear()
        for _req_id, (_cmd, _approve_cb, deny_cb) in pending:
            try:
                threading.Thread(target=deny_cb, daemon=True).start()
            except Exception:
                pass

    async def _authenticate(self, ws: WebSocketConnection, peer_ip: str) -> Optional[ActiveClient]:
        server_kp = EcdhKeyPair()
        server_nonce = secrets.token_bytes(16)
        hostname = socket.gethostname()

        await ws.send_text(
            json.dumps(
                {
                    "type": "hello",
                    "v": PROTOCOL_VERSION,
                    "host": hostname,
                    "server_pub": b64u_encode(server_kp.public_raw),
                    "server_nonce": b64u_encode(server_nonce),
                }
            )
        )

        try:
            kind, raw = await asyncio.wait_for(ws.recv(), timeout=HANDSHAKE_TIMEOUT_SEC)
        except asyncio.TimeoutError:
            await ws.close(4008, "Handshake timed out")
            return None

        if kind != "text" or not isinstance(raw, str):
            self._record_failure(peer_ip)
            await ws.close(4001, "Expected JSON auth frame")
            return None

        try:
            auth = json.loads(raw)
            if not isinstance(auth, dict) or auth.get("type") != "auth":
                raise CryptoError("invalid auth message")
            mode = auth.get("mode")
            client_pub = b64u_decode(auth.get("client_pub", ""))
            client_nonce = b64u_decode(auth.get("client_nonce", ""))
            client_proof = b64u_decode(auth.get("proof", ""))
            if len(client_nonce) != 16 or len(client_proof) != 32:
                raise CryptoError("invalid nonce or proof size")
            device_name = str(auth.get("device_name") or "Remote Browser").strip()[:60] or "Remote Browser"
        except (ValueError, CryptoError):
            self._record_failure(peer_ip)
            await ws.send_text(json.dumps({"type": "auth_error", "code": "malformed", "message": "Malformed auth request"}))
            await ws.close(4001, "Malformed auth")
            return None

        new_pair_record: Optional[Dict[str, Any]] = None
        if mode == "pair":
            if self._is_pairing_rate_limited(peer_ip):
                await ws.send_text(
                    json.dumps(
                        {
                            "type": "auth_error",
                            "code": "rate_limited",
                            "message": "Too many pairing attempts. Please wait a minute and try again.",
                        }
                    )
                )
                await ws.close(4029, "Too many pairing attempts")
                return None
            self._record_pairing_attempt(peer_ip)
            try:
                session_bytes = b64u_decode(auth.get("session_id", ""))
            except CryptoError:
                session_bytes = b""

            with self._lock:
                pairing = self._pairing
                valid_pairing = (
                    pairing is not None
                    and pairing.active
                    and len(session_bytes) == 3
                    and pairing.payload.session_bytes == session_bytes
                )
                secret = pairing.payload.secret if valid_pairing and pairing is not None else b""

            if not valid_pairing:
                self._record_failure(peer_ip)
                await ws.send_text(
                    json.dumps(
                        {
                            "type": "auth_error",
                            "code": "expired",
                            "message": "This Tchiko Sigil has expired or was already used. Refresh it on the desktop.",
                        }
                    )
                )
                await ws.close(4003, "Sigil expired")
                return None

            context = b"pair:" + session_bytes
            try:
                shared = server_kp.shared_secret(client_pub)
            except CryptoError:
                self._record_failure(peer_ip)
                await ws.send_text(json.dumps({"type": "auth_error", "code": "bad_key", "message": "Invalid client key"}))
                await ws.close(4001, "Invalid key")
                return None

            th = transcript_hash(context, client_pub, server_kp.public_raw, client_nonce, server_nonce)
            c2s_key, s2c_key, confirm_key = derive_session_keys(shared, secret, th)
            expected = proof(confirm_key, b"client", th)
            if not secrets.compare_digest(client_proof, expected):
                self._record_failure(peer_ip)
                await ws.send_text(json.dumps({"type": "auth_error", "code": "invalid_proof", "message": "Invalid pairing proof"}))
                await ws.close(4003, "Invalid proof")
                return None

            # Burn the one-time sigil atomically and mint a fresh resume credential.
            with self._lock:
                if self._pairing is None or not self._pairing.active or self._pairing.payload.session_bytes != session_bytes:
                    await ws.send_text(json.dumps({"type": "auth_error", "code": "expired", "message": "Sigil already used"}))
                    await ws.close(4003, "Sigil used")
                    return None
                self._pairing.used = True
                device_id_bytes = secrets.token_bytes(8)
                resume_secret_bytes = secrets.token_bytes(32)
                device_id = b64u_encode(device_id_bytes)
                new_pair_record = {
                    "device_id": device_id,
                    "device_name": device_name,
                    "device_fingerprint": self.compute_device_fingerprint(device_name, client_pub.hex()),
                    "resume_secret": b64u_encode(resume_secret_bytes),
                    "paired_at": time.time(),
                    "last_seen": time.time(),
                }
                self._paired_device = new_pair_record
                self._save_paired_device(new_pair_record)

        elif mode == "resume":
            try:
                device_id_raw = str(auth.get("device_id", ""))
                device_id_bytes = b64u_decode(device_id_raw)
            except CryptoError:
                device_id_raw = ""
                device_id_bytes = b""

            with self._lock:
                paired = self._paired_device
                valid_device = (
                    paired is not None
                    and secrets.compare_digest(str(paired.get("device_id", "")), device_id_raw)
                    and len(device_id_bytes) == 8
                )
                secret = b64u_decode(paired["resume_secret"]) if valid_device and paired is not None else b""

            if not valid_device:
                self._record_failure(peer_ip)
                await ws.send_text(
                    json.dumps(
                        {
                            "type": "auth_error",
                            "code": "unpaired",
                            "message": "This device is no longer paired. Scan a new Tchiko Sigil on the desktop.",
                        }
                    )
                )
                await ws.close(4003, "Device unpaired")
                return None

            context = b"resume:" + device_id_bytes
            try:
                shared = server_kp.shared_secret(client_pub)
            except CryptoError:
                self._record_failure(peer_ip)
                await ws.send_text(json.dumps({"type": "auth_error", "code": "bad_key", "message": "Invalid client key"}))
                await ws.close(4001, "Invalid key")
                return None

            th = transcript_hash(context, client_pub, server_kp.public_raw, client_nonce, server_nonce)
            c2s_key, s2c_key, confirm_key = derive_session_keys(shared, secret, th)
            expected = proof(confirm_key, b"client", th)
            if not secrets.compare_digest(client_proof, expected):
                self._record_failure(peer_ip)
                await ws.send_text(
                    json.dumps(
                        {
                            "type": "auth_error",
                            "code": "unpaired",
                            "message": "Saved pairing credentials no longer match. Scan a new Tchiko Sigil.",
                        }
                    )
                )
                await ws.close(4003, "Resume proof failed")
                return None

            device_id = device_id_raw
            with self._lock:
                if self._paired_device is not None:
                    self._paired_device["last_seen"] = time.time()
                    self._paired_device["device_name"] = device_name
                    self._save_paired_device(self._paired_device)
        else:
            self._record_failure(peer_ip)
            await ws.send_text(json.dumps({"type": "auth_error", "code": "bad_mode", "message": "Unknown auth mode"}))
            await ws.close(4001, "Unknown mode")
            return None

        srv_proof = proof(confirm_key, b"server", th)
        code = safety_code(th)
        await ws.send_text(
            json.dumps(
                {
                    "type": "auth_ok",
                    "proof": b64u_encode(srv_proof),
                    "safety_code": code,
                    "host": hostname,
                }
            )
        )

        channel = SecureChannel(
            send_key=s2c_key,
            recv_key=c2s_key,
            send_dir=DIR_SERVER_TO_CLIENT,
            recv_dir=DIR_CLIENT_TO_SERVER,
        )
        client = ActiveClient(
            ws=ws,
            channel=channel,
            device_id=device_id,
            device_name=device_name,
            safety_code=code,
            connected_at=time.time(),
            peer_ip=peer_ip,
        )

        if new_pair_record is not None:
            await self._send_encrypted(
                client,
                {
                    "type": "paired",
                    "device_id": new_pair_record["device_id"],
                    "resume_secret": new_pair_record["resume_secret"],
                    "host": hostname,
                    "safety_code": code,
                },
            )
        return client

    async def _send_encrypted(self, client: ActiveClient, message: Dict[str, Any]) -> None:
        if client.ws.closed:
            return
        payload = json.dumps(message, ensure_ascii=False).encode("utf-8")
        async with client.send_lock:
            if client.ws.closed:
                return
            frame = client.channel.seal(payload)
            await client.ws.send_binary(frame)

    # ── Periodic telemetry & Live Screen streaming loops ─────────────────────
    async def _telemetry_loop(self) -> None:
        while True:
            await asyncio.sleep(3.0)
            with self._lock:
                client = self._active
            if client is None or client.ws.closed:
                continue
            try:
                telemetry = await asyncio.to_thread(self.toolkit.get_system_telemetry)
                await self._send_encrypted(
                    client,
                    {
                        "type": "telemetry",
                        "telemetry": telemetry,
                        "cwd": self._display_cwd(),
                    },
                )
            except Exception:
                pass

    async def _send_screen_snapshot(
        self,
        client: ActiveClient,
        force: bool = True,
        allow_portal: bool = False,
    ) -> bool:
        """Capture and send one live desktop JPEG frame over the encrypted channel."""
        if client.ws.closed:
            return False
        try:
            jpg = await asyncio.to_thread(
                self.engine.desktop_agent.capture_frame_jpeg,
                960,
                68,
                allow_portal,
            )
        except Exception:
            jpg = None
        if not jpg:
            if force:
                await self._send_encrypted(
                    client,
                    {
                        "type": "live_screen_unavailable",
                        "vision_armed": bool(self.engine.desktop_agent.is_live_vision_running),
                    },
                )
            return False
        frame_hash = hashlib.sha1(jpg).hexdigest()
        if not force and frame_hash == self._last_screen_hash:
            return False
        self._last_screen_hash = frame_hash
        sw, sh = await asyncio.to_thread(get_screen_size)
        await self._send_encrypted(
            client,
            {
                "type": "live_screen_frame",
                "jpeg_b64": base64.b64encode(jpg).decode("ascii"),
                "width": int(sw),
                "height": int(sh),
                "vision_armed": bool(self.engine.desktop_agent.is_live_vision_running),
                "ts": int(time.time() * 1000),
            },
        )
        return True

    async def _screen_stream_loop(self) -> None:
        while True:
            with self._lock:
                client = self._active
                subscribed = self._screen_subscribed
                fps = max(1.0, min(8.0, float(self._screen_fps or 4.0)))
            if not subscribed or client is None or client.ws.closed:
                await asyncio.sleep(0.25)
                continue
            t0 = time.monotonic()
            try:
                await self._send_screen_snapshot(client, force=False, allow_portal=False)
            except Exception:
                pass
            elapsed = time.monotonic() - t0
            await asyncio.sleep(max(0.10, (1.0 / fps) - elapsed))

    def _transcribe_rc_wav_sync(self, wav_bytes: bytes) -> str:
        """Trim leading/trailing silence (if 16kHz PCM16 WAV) and transcribe via TchikoVoiceEngine."""
        ve, _lm = self._ensure_voice_and_live()
        payload = wav_bytes
        if wav_bytes[:4] == b"RIFF" and len(wav_bytes) > 44:
            try:
                with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
                    ch = wf.getnchannels()
                    sw = wf.getsampwidth()
                    sr = wf.getframerate()
                    pcm = wf.readframes(wf.getnframes())
                if ch == 1 and sw == 2 and sr in (16000, 24000) and len(pcm) > 1600:
                    trimmed = trim_pcm16_silence(pcm, sample_rate=sr, threshold=200.0, pad_ms=130)
                    if len(trimmed) >= 1200:
                        payload = pcm16_to_wav_bytes(trimmed, sample_rate=sr, channels=1)
            except Exception:
                payload = wav_bytes
        return (ve.transcribe_wav(payload, timeout=22) or "").strip()

    async def _stream_rc_tts_async(
        self,
        client: ActiveClient,
        text: str,
        utterance_id: str,
        epoch: int,
        speak_on_host: bool = False,
    ) -> None:
        """Synthesize natural neural WAV speech sentence-by-sentence and stream to Tchiko RC."""
        clean = prepare_speech_text(text, max_chars=420)
        if not clean or client.ws.closed or epoch != self._live_tts_epoch:
            return
        ve, _lm = self._ensure_voice_and_live()
        self._last_rc_spoken_text = clean
        if speak_on_host:
            ve.speak(clean, blocking=False, interrupt=True)

        sentences = split_speech_sentences(clean)
        if not sentences:
            return

        await self._send_encrypted(
            client,
            {"type": "live_voice_stage", "utterance_id": utterance_id, "stage": "speaking", "detail": "Speaking…"},
        )
        for idx, sent in enumerate(sentences):
            if client.ws.closed or epoch != self._live_tts_epoch:
                return
            try:
                wav_bytes = await asyncio.to_thread(ve.synthesize_wav, sent, 18)
            except Exception:
                wav_bytes = None
            if client.ws.closed or epoch != self._live_tts_epoch:
                return
            await self._send_encrypted(
                client,
                {
                    "type": "live_tts_chunk",
                    "utterance_id": utterance_id,
                    "index": idx,
                    "total": len(sentences),
                    "text": sent,
                    "wav_b64": base64.b64encode(wav_bytes).decode("ascii") if wav_bytes else "",
                },
            )
        if not client.ws.closed and epoch == self._live_tts_epoch:
            await self._send_encrypted(
                client,
                {"type": "live_tts_done", "utterance_id": utterance_id, "text": clean},
            )

    async def _wait_for_live_busy_slot(self, my_epoch: int, timeout: float = 20.0) -> bool:
        """Wait for a superseded NOCA turn to release the host, if this utterance is still current."""
        deadline = time.monotonic() + timeout
        while (
            self._busy
            and self._noca_busy_epoch is not None
            and my_epoch == self._live_tts_epoch
            and time.monotonic() < deadline
        ):
            await asyncio.sleep(0.05)
        return my_epoch == self._live_tts_epoch

    async def _process_live_voice_utterance(self, client: ActiveClient, msg: Dict[str, Any]) -> None:
        """Process a push-to-talk voice utterance sent from Tchiko RC Live Mode."""
        uid = str(msg.get("utterance_id") or secrets.token_hex(4))
        wav_b64 = str(msg.get("wav_b64") or "").strip()
        client_transcript = str(msg.get("client_transcript") or "").strip()
        speak_on_host = bool(msg.get("speak_on_host", False))

        raw_gen = msg.get("utterance_gen")
        if raw_gen is not None:
            try:
                gen = int(raw_gen)
            except (TypeError, ValueError):
                gen = 0
            if gen > 0:
                last_gen = int(getattr(self, "_last_rc_utterance_gen", 0) or 0)
                if last_gen and gen <= last_gen:
                    return
                self._last_rc_utterance_gen = gen

        self._live_tts_epoch += 1
        my_epoch = self._live_tts_epoch
        ve, lm = self._ensure_voice_and_live()

        await self._send_encrypted(
            client,
            {"type": "live_voice_stage", "utterance_id": uid, "stage": "transcribing", "detail": "Transcribing…"},
        )
        warm_fn = getattr(self.engine, "warm_antigravity_session", None)
        if callable(warm_fn):
            try:
                warm_fn()
            except Exception:
                pass

        prompt_dispatched = False
        try:
            raw_text = ""
            if wav_b64 and len(wav_b64) <= 6_000_000:
                try:
                    wav_bytes = base64.b64decode(wav_b64)
                except Exception:
                    wav_bytes = b""
                if len(wav_bytes) > 44:
                    raw_text = await asyncio.to_thread(self._transcribe_rc_wav_sync, wav_bytes)

            if not raw_text and client_transcript:
                raw_text = client_transcript

            text = normalize_transcript(raw_text)
            if not text or len(text) < 2 or is_stt_hallucination(text):
                await self._send_encrypted(
                    client,
                    {
                        "type": "live_voice_stage",
                        "utterance_id": uid,
                        "stage": "empty",
                        "detail": "Didn't catch that — hold center while talking",
                    },
                )
                return

            await self._send_encrypted(
                client,
                {"type": "live_voice_transcript", "utterance_id": uid, "text": text, "ts": _now_hm()},
            )

            # 1. Instant zero-latency voice controls ("stop talking", "stop desktop control", "repeat that")
            ctrl = detect_instant_voice_control(text)
            if ctrl == "mute_speech":
                self._live_tts_epoch += 1
                ve.stop_speaking()
                await self._send_encrypted(client, {"type": "live_tts_stop"})
                await self._send_encrypted(
                    client,
                    {"type": "live_voice_stage", "utterance_id": uid, "stage": "idle", "detail": "Speech stopped"},
                )
                return
            if ctrl == "stop_desktop":
                current = my_epoch == self._live_tts_epoch
                if current:
                    self._live_tts_epoch += 1
                confirm_epoch = self._live_tts_epoch
                self.engine.stop_desktop_control()
                ve.stop_speaking()
                if current:
                    await self._stream_rc_tts_async(
                        client, "Stopped desktop control.", uid, confirm_epoch, speak_on_host=speak_on_host
                    )
                return
            if ctrl == "repeat_last":
                if my_epoch != self._live_tts_epoch or client.ws.closed:
                    return
                last = self._last_rc_spoken_text or ve.last_spoken_text or "I haven't said anything yet."
                await self._stream_rc_tts_async(client, last, uid, my_epoch, speak_on_host=speak_on_host)
                return

            if my_epoch != self._live_tts_epoch or client.ws.closed:
                return

            # 2. Live Safety Guardrails: CorrectionWindow, VerbalConfirmGate, KillSwitch
            confirm_gate, kill_switch, upgrade = self._live_guardrails(lm)
            confirmed_destructive = False
            if upgrade is not None:
                try:
                    corrected = upgrade.observe_correction(text)
                except Exception:
                    corrected = None
                if corrected:
                    self._live_tts_epoch += 1
                    cancel_epoch = self._live_tts_epoch
                    self.engine.stop_desktop_control()
                    ve.stop_speaking()
                    await self._stream_rc_tts_async(
                        client, "Okay, I'll undo that.", uid, cancel_epoch, speak_on_host=speak_on_host
                    )
                    return

            resolved = confirm_gate.resolve(text)
            if resolved == "deny":
                await self._stream_rc_tts_async(
                    client, "Cancelled.", uid, my_epoch, speak_on_host=speak_on_host
                )
                return
            if resolved == "confirm":
                pending = confirm_gate.take_confirmed()
                if pending:
                    text = pending
                    confirmed_destructive = True

            gate = guard_action(text, confirmed=confirmed_destructive, kill=kill_switch)
            if gate == "confirm":
                confirm_prompt = confirm_gate.request(text)
                # Keep the first RC TTS chunk self-contained with confirmation wording.
                rc_confirm_prompt = confirm_prompt.replace(". Say yes to confirm", " — say yes to confirm")
                # Destructive confirmation prompts must stay audible even when silent_actions is True.
                await self._stream_rc_tts_async(
                    client, rc_confirm_prompt, uid, my_epoch, speak_on_host=speak_on_host
                )
                return
            if gate == "abort":
                da = getattr(self.engine, "desktop_agent", None)
                if da is not None and hasattr(da, "_confirmed_destructive"):
                    da._confirmed_destructive = False
                await self._stream_rc_tts_async(
                    client, "Stopped.", uid, my_epoch, speak_on_host=speak_on_host
                )
                return

            if upgrade is not None:
                try:
                    upgrade.on_final_turn()
                    upgrade.flash_reticle(text[:40] or "target")
                    upgrade.speech_timer.mark_classify()
                except Exception:
                    pass

            # 3. Direct-execute STT -> Antigravity fast path (default), deterministic desktop match,
            #    and explicit casual / brief / NOCA opt-ins.
            history = list(self.engine.memory.get("history", []))
            is_matched = matched_live_desktop_command(text)
            wants_brief = wants_live_brief_or_followup(text)
            explicit_casual = is_live_casual_talk(text)
            direct_cfg = direct_execute_enabled(self.config.data)
            live_cfg = (self.config.data or {}).get("live_mode") or {}
            noca_cfg = str(live_cfg.get("command_path") or "").strip().lower() == "noca"

            from tchiko.noca_live import noca_experiment_enabled, try_noca_live_command

            noca_opt_in = noca_cfg or noca_experiment_enabled()
            use_direct = should_use_direct_live_fast_path(self.config.data, text)
            if noca_opt_in:
                use_direct = False

            intent = "task"
            if not is_matched:
                if explicit_casual:
                    intent = "talk"
                elif not direct_cfg and not wants_brief:
                    # Only invoke the LLM voice-turn classifier when direct_execute is explicitly disabled.
                    intent = await asyncio.to_thread(ve.classify_voice_turn, text, history)
                    if my_epoch != self._live_tts_epoch or client.ws.closed:
                        return

            if intent == "talk":
                await self._send_encrypted(
                    client,
                    {"type": "live_voice_stage", "utterance_id": uid, "stage": "thinking", "detail": "Replying…"},
                )
                reply = await asyncio.to_thread(ve.stream_casual_reply, text, lambda _tok: None, history, 3.0)
                if my_epoch != self._live_tts_epoch or client.ws.closed:
                    return
                if reply:
                    self.engine.record_turn("user", text)
                    self.engine.record_turn("assistant", reply)
                    await self._send_encrypted(client, {"type": "chat_user", "text": text, "source": "live", "ts": _now_hm()})
                    await self._send_encrypted(
                        client,
                        {
                            "type": "reply_complete",
                            "text": reply,
                            "tools": 0,
                            "elapsed_sec": 0.1,
                            "cwd": self._display_cwd(),
                            "ts": _now_hm(),
                        },
                    )
                    clean_r = prepare_speech_text(reply, max_chars=420)
                    speakable_r = bool(clean_r and split_speech_sentences(clean_r))
                    if speakable_r and should_speak_casual_talk(self.config.data):
                        await self._stream_rc_tts_async(client, reply, uid, my_epoch, speak_on_host=speak_on_host)
                    else:
                        await self._send_encrypted(
                            client,
                            {"type": "live_voice_stage", "utterance_id": uid, "stage": "idle", "detail": "Done"},
                        )
                    return

            # 4. Optional NOCA path for unmatched tasks only when explicitly opted in
            offer_noca = bool(noca_opt_in and intent != "talk" and not is_matched)
            if offer_noca:
                try:
                    if my_epoch == self._live_tts_epoch:
                        if not await self._wait_for_live_busy_slot(my_epoch):
                            return
                        if self._busy:
                            await self._send_encrypted(
                                client,
                                {
                                    "type": "live_voice_stage",
                                    "utterance_id": uid,
                                    "stage": "busy",
                                    "detail": "Still finishing previous task…",
                                },
                            )
                            return
                        self._busy = True
                        self._noca_busy_epoch = my_epoch
                        try:
                            outcome = await asyncio.to_thread(
                                try_noca_live_command,
                                text,
                                should_continue=lambda: my_epoch == self._live_tts_epoch,
                            )
                        finally:
                            if self._noca_busy_epoch == my_epoch:
                                self._busy = False
                                self._noca_busy_epoch = None
                        if my_epoch != self._live_tts_epoch or client.ws.closed:
                            return
                        if outcome.handled:
                            spoken = (outcome.output or "Done.").splitlines()[0][:180]
                            try:
                                self.engine.record_turn("user", text)
                                self.engine.record_turn("assistant", outcome.output or spoken)
                                await self._send_encrypted(
                                    client,
                                    {"type": "chat_user", "text": text, "source": "live", "ts": _now_hm()},
                                )
                                await self._send_encrypted(
                                    client,
                                    {
                                        "type": "reply_complete",
                                        "text": outcome.output or spoken,
                                        "tools": 0,
                                        "elapsed_sec": 0.1,
                                        "cwd": self._display_cwd(),
                                        "ts": _now_hm(),
                                    },
                                )
                                clean_n = prepare_speech_text(spoken, max_chars=420)
                                speakable_n = bool(clean_n and split_speech_sentences(clean_n))
                                if speakable_n and (wants_brief or should_speak_live_action(self.config.data, "speak_completions")):
                                    await self._stream_rc_tts_async(
                                        client, spoken, uid, my_epoch, speak_on_host=speak_on_host
                                    )
                                else:
                                    await self._send_encrypted(
                                        client,
                                        {
                                            "type": "live_voice_stage",
                                            "utterance_id": uid,
                                            "stage": "idle",
                                            "detail": "Done",
                                        },
                                    )
                            except Exception:
                                # The NOCA task already ran; do not start the local agent for the same transcript.
                                if my_epoch == self._live_tts_epoch and not getattr(getattr(client, "ws", None), "closed", False):
                                    try:
                                        await self._send_encrypted(
                                            client,
                                            {
                                                "type": "live_voice_stage",
                                                "utterance_id": uid,
                                                "stage": "idle",
                                                "detail": "Done",
                                            },
                                        )
                                    except Exception:
                                        pass
                            return
                        if outcome.reason == "live turn superseded":
                            return
                except Exception:
                    # NOCA could not take the command, so the current agent path can continue.
                    pass

            # 5. Direct / full Antigravity agent execution
            if not await self._wait_for_live_busy_slot(my_epoch):
                return
            if my_epoch != self._live_tts_epoch or client.ws.closed:
                return

            prompt_dispatched = True
            await self._handle_remote_prompt(
                client,
                text,
                from_live_voice=True,
                utterance_id=uid,
                tts_epoch=my_epoch,
                speak_on_host=speak_on_host,
                live_direct=(True if is_matched else use_direct),
                wants_brief=wants_brief,
                confirmed_destructive=confirmed_destructive,
            )
        except BaseException as exc:
            if (
                not prompt_dispatched
                and not isinstance(exc, asyncio.CancelledError)
                and my_epoch == self._live_tts_epoch
                and not getattr(getattr(client, "ws", None), "closed", False)
            ):
                try:
                    await self._send_encrypted(
                        client,
                        {"type": "live_voice_stage", "utterance_id": uid, "stage": "idle", "detail": "Failed"},
                    )
                except Exception:
                    pass
            raise

    # ── Client command handlers ──────────────────────────────────────────────
    async def _dispatch_client_message(self, client: ActiveClient, msg: Dict[str, Any]) -> None:
        mtype = msg.get("type")
        if mtype == "ping":
            await self._send_encrypted(client, {"type": "pong", "t": msg.get("t", 0)})
            return

        if mtype == "request_telemetry":
            telemetry = await asyncio.to_thread(self.toolkit.get_system_telemetry)
            await self._send_encrypted(client, {"type": "telemetry", "telemetry": telemetry, "cwd": self._display_cwd()})
            return

        if mtype == "prompt":
            text = str(msg.get("text") or "").strip()
            if not text:
                return
            await self._handle_remote_prompt(client, text)
            return

        if mtype == "approval_response":
            req_id = str(msg.get("id") or "")
            decision = str(msg.get("decision") or "deny")
            entry = self._pending_approvals.pop(req_id, None)
            if entry is None:
                return
            _cmd, approve_cb, deny_cb = entry
            approved = decision in ("allow", "always")
            if decision == "always":
                self.config.set_all_permissions(True)
            await self._send_encrypted(client, {"type": "approval_resolved", "id": req_id, "approved": approved})
            # Run approval callback in a worker thread because direct bash execution is synchronous.
            threading.Thread(target=(approve_cb if approved else deny_cb), daemon=True).start()
            return

        if mtype == "new_chat":
            if self._busy:
                await self._send_encrypted(client, {"type": "error", "message": "Tchiko is busy — wait for the current reply to finish."})
                return
            self.engine.reset_conversation()
            await self._send_encrypted(client, {"type": "chat_reset"})
            return

        if mtype == "clear_activity":
            self._activity.clear()
            await self._send_encrypted(client, {"type": "activity_cleared"})
            return

        if mtype == "trigger_mood":
            raw_mood = str(msg.get("mood") or "idle").strip().lower()
            mood = raw_mood if raw_mood in EMOTION_LIST else "idle"
            self._agent_mood = mood
            if self._on_remote_mood is not None:
                try:
                    self._on_remote_mood(mood)
                except Exception:
                    pass
            await self._send_encrypted(client, {"type": "agent_state", "state": self._agent_status, "mood": mood})
            return

        if mtype == "update_config":
            patch = msg.get("patch")
            if isinstance(patch, dict):
                self._apply_config_patch(patch)
            return

        if mtype == "clarification_reply":
            text = str(msg.get("text") or "").strip()
            if text:
                await self._handle_remote_prompt(client, text)
            return

        if mtype == "experiences_list":
            await self._send_encrypted(client, {"type": "experiences_sync", **self._build_experiences_payload()})
            return

        if mtype in ("experience_run", "experience_test"):
            slug = str(msg.get("slug") or "").strip()
            params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            dry_run = mtype == "experience_test" or bool(msg.get("dry_run", False))
            if not slug:
                return
            res = await asyncio.to_thread(self.engine.experiences.run_experience, slug, params, dry_run)
            await self._send_encrypted(
                client,
                {
                    "type": "experience_result",
                    "slug": slug,
                    "dry_run": dry_run,
                    "ok": res.ok,
                    "title": res.title,
                    "output": res.output[:4000],
                    "duration_ms": res.duration_ms,
                },
            )
            await self._send_encrypted(client, {"type": "experiences_sync", **self._build_experiences_payload()})
            return

        if mtype == "experience_approve":
            slug = str(msg.get("slug") or "").strip()
            exp = self.engine.experiences.approve_experience(slug) if slug else None
            await self._send_encrypted(
                client,
                {
                    "type": "experience_result",
                    "slug": slug,
                    "ok": exp is not None,
                    "title": "Approved" if exp else "Not Found",
                    "output": f"Experience `{slug}` promoted to {exp.maturity}." if exp else f"Experience `{slug}` not found.",
                },
            )
            await self._send_encrypted(client, {"type": "experiences_sync", **self._build_experiences_payload()})
            return

        if mtype == "experience_toggle":
            slug = str(msg.get("slug") or "").strip()
            exp_cur = self.engine.experiences.get_experience(slug) if slug else None
            if exp_cur is not None:
                new_state = bool(msg["enabled"]) if "enabled" in msg else (not exp_cur.enabled)
                self.engine.experiences.set_enabled(slug, new_state)
            await self._send_encrypted(client, {"type": "experiences_sync", **self._build_experiences_payload()})
            return

        if mtype == "experience_rollback":
            slug = str(msg.get("slug") or "").strip()
            ok_rb, msg_rb = self.engine.experiences.rollback_version(slug) if slug else (False, "Missing slug.")
            await self._send_encrypted(
                client,
                {
                    "type": "experience_result",
                    "slug": slug,
                    "ok": ok_rb,
                    "title": "Rollback" if ok_rb else "Rollback Notice",
                    "output": msg_rb,
                },
            )
            await self._send_encrypted(client, {"type": "experiences_sync", **self._build_experiences_payload()})
            return

        if mtype == "experience_delete":
            slug = str(msg.get("slug") or "").strip()
            deleted = self.engine.experiences.delete_experience(slug) if slug else False
            await self._send_encrypted(
                client,
                {
                    "type": "experience_result",
                    "slug": slug,
                    "ok": deleted,
                    "title": "Deleted" if deleted else "Not Found",
                    "output": f"Removed Experience `{slug}`." if deleted else f"Experience `{slug}` not found.",
                },
            )
            await self._send_encrypted(client, {"type": "experiences_sync", **self._build_experiences_payload()})
            return

        if mtype == "experience_learn":
            custom_name = str(msg.get("name") or "").strip()
            ep = self.engine.last_episode
            if not ep and self.engine.memory.get("last_command"):
                ep = {
                    "prompt": custom_name or self.engine.memory.get("last_command", "learned-command"),
                    "steps": [{"tool": "bash", "args_summary": self.engine.memory.get("last_command", ""), "ok": True}],
                    "succeeded": True,
                    "verified": True,
                    "recoveries_succeeded": 0,
                }
            if not ep:
                await self._send_encrypted(
                    client,
                    {
                        "type": "experience_result",
                        "slug": "",
                        "ok": False,
                        "title": "No Recent Episode",
                        "output": "Run a task in Chat first, then click '+ Learn from Last Task'.",
                    },
                )
                return
            exp, learn_msg = await asyncio.to_thread(
                self.engine.experiences.learn_from_episode, ep, custom_name, True
            )
            await self._send_encrypted(
                client,
                {
                    "type": "experience_result",
                    "slug": exp.slug if exp else "",
                    "ok": exp is not None,
                    "title": "Experience Learned" if exp else "Learning Skipped",
                    "output": learn_msg,
                },
            )
            await self._send_encrypted(client, {"type": "experiences_sync", **self._build_experiences_payload()})
            return

        if mtype == "brain_get":
            await self._send_encrypted(client, {"type": "brain_sync", "brain": self.engine.brain.export_payload()})
            return

        if mtype == "brain_consolidate":
            res = await asyncio.to_thread(self.engine.brain.consolidate, "remote_order")
            await self._send_encrypted(
                client,
                {
                    "type": "brain_result",
                    "ok": True,
                    "title": "Brain Consolidated",
                    "output": res.summary_text(),
                    "result": res.to_dict(),
                },
            )
            await self._send_encrypted(client, {"type": "brain_sync", "brain": self.engine.brain.export_payload()})
            return

        if mtype == "brain_teach":
            fact = str(msg.get("fact") or "").strip()
            category = str(msg.get("category") or "preference").strip()
            if not fact:
                await self._send_encrypted(
                    client,
                    {"type": "brain_result", "ok": False, "title": "Empty Knowledge", "output": "Provide a fact or rule to teach."},
                )
                return
            item = await asyncio.to_thread(self.engine.brain.teach, fact, "", category)
            await self._send_encrypted(
                client,
                {"type": "brain_result", "ok": True, "title": "Brain Updated", "output": f"Learned & pinned: {item.title}"},
            )
            await self._send_encrypted(client, {"type": "brain_sync", "brain": self.engine.brain.export_payload()})
            return

        if mtype == "brain_toggle":
            iid = str(msg.get("id") or "").strip()
            cur = self.engine.brain.get_item(iid) if iid else None
            if cur is not None:
                new_val = bool(msg["enabled"]) if "enabled" in msg else (not cur.enabled)
                self.engine.brain.set_item_enabled(iid, new_val)
            await self._send_encrypted(client, {"type": "brain_sync", "brain": self.engine.brain.export_payload()})
            return

        if mtype == "brain_pin":
            iid = str(msg.get("id") or "").strip()
            cur = self.engine.brain.get_item(iid) if iid else None
            if cur is not None:
                new_val = bool(msg["pinned"]) if "pinned" in msg else (not cur.pinned)
                self.engine.brain.set_item_pinned(iid, new_val)
            await self._send_encrypted(client, {"type": "brain_sync", "brain": self.engine.brain.export_payload()})
            return

        if mtype == "brain_delete":
            iid = str(msg.get("id") or "").strip()
            removed = self.engine.brain.delete_item(iid) if iid else None
            await self._send_encrypted(
                client,
                {
                    "type": "brain_result",
                    "ok": removed is not None,
                    "title": "Knowledge Removed" if removed else "Not Found",
                    "output": f"Forgot '{removed.title}'." if removed else f"Item `{iid}` not found.",
                },
            )
            await self._send_encrypted(client, {"type": "brain_sync", "brain": self.engine.brain.export_payload()})
            return

        if mtype == "brain_promote_skill":
            iid = str(msg.get("id") or "").strip()
            ok_pr, msg_pr = self.engine.brain.promote_to_skill(iid) if iid else (False, "Missing id.")
            await self._send_encrypted(
                client,
                {"type": "brain_result", "ok": ok_pr, "title": "Skill Created" if ok_pr else "Promote Failed", "output": msg_pr},
            )
            await self._send_encrypted(client, {"type": "brain_sync", "brain": self.engine.brain.export_payload()})
            return

        if mtype == "live_mode_toggle":
            self._last_rc_utterance_gen = 0
            _ve, lm = self._ensure_voice_and_live()
            if "enabled" in msg:
                want = bool(msg.get("enabled"))
                if want and not lm.is_active:
                    await asyncio.to_thread(lm.start)
                elif not want and lm.is_active:
                    await asyncio.to_thread(lm.stop)
            else:
                await asyncio.to_thread(lm.toggle)
            await self._send_encrypted(client, {"type": "live_state", "live": self._build_live_snapshot()})
            await self._send_encrypted(client, {"type": "config_updated", "config": self._public_config(self.config.data)})
            return

        if mtype == "live_vision_arm":
            want = bool(msg.get("enabled", True))
            if want:
                ok_v, msg_v = await asyncio.to_thread(self.engine.desktop_agent.arm_live_vision)
            else:
                await asyncio.to_thread(self.engine.desktop_agent.disarm_live_vision)
                ok_v, msg_v = False, "Live ScreenCast stopped"
            await self._send_encrypted(client, {"type": "live_state", "live": self._build_live_snapshot()})
            await self._send_encrypted(client, {"type": "live_vision_result", "ok": ok_v, "message": msg_v})
            if want:
                asyncio.create_task(self._send_screen_snapshot(client, force=True, allow_portal=False))
            return

        if mtype == "live_stop_control":
            self._live_tts_epoch += 1
            self.engine.stop_desktop_control()
            da = getattr(self.engine, "desktop_agent", None)
            if da is not None and hasattr(da, "_confirmed_destructive"):
                da._confirmed_destructive = False
            if self._voice_engine is not None:
                self._voice_engine.stop_speaking()
            await self._send_encrypted(client, {"type": "live_tts_stop"})
            await self._send_encrypted(
                client,
                {"type": "live_voice_stage", "utterance_id": "", "stage": "idle", "detail": "Stopped"},
            )
            await self._send_encrypted(client, {"type": "live_state", "live": self._build_live_snapshot()})
            return

        if mtype == "live_tts_interrupt":
            self._live_tts_epoch += 1
            if self._voice_engine is not None:
                self._voice_engine.stop_speaking()
            await self._send_encrypted(client, {"type": "live_tts_stop"})
            return

        if mtype == "live_voice_utterance":
            asyncio.create_task(self._process_live_voice_utterance(client, msg))
            return

        if mtype == "live_test_voice":
            self._live_tts_epoch += 1
            epoch = self._live_tts_epoch
            asyncio.create_task(
                self._stream_rc_tts_async(
                    client,
                    "Hey there! I'm Tchiko, your Linux companion. Live mode is ready on Tchiko RC!",
                    "test_voice",
                    epoch,
                    speak_on_host=bool(msg.get("speak_on_host", False)),
                )
            )
            return

        if mtype == "live_screen_subscribe":
            try:
                fps = max(1.0, min(8.0, float(msg.get("fps", 4.0) or 4.0)))
            except (ValueError, TypeError):
                fps = 4.0
            with self._lock:
                self._screen_fps = fps
                self._last_screen_hash = ""
                self._screen_subscribed = True
            await self._send_encrypted(client, {"type": "live_state", "live": self._build_live_snapshot()})
            asyncio.create_task(self._send_screen_snapshot(client, force=True, allow_portal=False))
            return

        if mtype == "live_screen_unsubscribe":
            with self._lock:
                self._screen_subscribed = False
            await self._send_encrypted(client, {"type": "live_state", "live": self._build_live_snapshot()})
            return

        if mtype == "live_screen_snapshot":
            self._last_screen_hash = ""
            asyncio.create_task(
                self._send_screen_snapshot(client, force=True, allow_portal=bool(msg.get("allow_portal", False)))
            )
            return

        if mtype == "live_screen_input":
            act_payload = msg.get("input") if isinstance(msg.get("input"), dict) else msg
            _c_gate, kill_sw, _up = self._live_guardrails()
            if getattr(kill_sw, "tripped", False):
                ok_in, detail_in = False, "Live mode kill-switch is active."
            else:
                ok_in, detail_in = await asyncio.to_thread(self.engine.desktop_agent.execute_remote_input, act_payload)
            if ok_in:
                ts = _now_hms()
                self._activity.append({"ts": ts, "kind": "tool", "text": f"rc_live_input  {detail_in}"})
            await self._send_encrypted(
                client,
                {
                    "type": "live_input_ack",
                    "ok": ok_in,
                    "action": str(act_payload.get("action") or ""),
                    "detail": detail_in,
                },
            )
            if ok_in:
                async def _delayed_snap() -> None:
                    await asyncio.sleep(0.09)
                    self._last_screen_hash = ""
                    await self._send_screen_snapshot(client, force=True, allow_portal=False)

                asyncio.create_task(_delayed_snap())
            return

        if mtype == "unpair":
            self.revoke_pairing()
            return

    @staticmethod
    def _can_invoke_desktop_run_goal(prompt: str, *, live_direct: bool = False) -> bool:
        """True when TchikoAgentEngine.process_prompt_async can invoke desktop_agent.run_goal."""
        _ = live_direct
        clean = (prompt or "").strip()
        if not clean:
            return False
        low = clean.lower()
        if low.startswith("/desktop ") or low.startswith("/use "):
            return True
        return matched_live_desktop_command(clean)

    async def _handle_remote_prompt(
        self,
        client: ActiveClient,
        prompt: str,
        from_live_voice: bool = False,
        utterance_id: str = "",
        tts_epoch: Optional[int] = None,
        speak_on_host: bool = False,
        live_direct: Optional[bool] = None,
        wants_brief: Optional[bool] = None,
        confirmed_destructive: bool = False,
    ) -> None:
        if self._busy:
            if from_live_voice:
                await self._send_encrypted(
                    client,
                    {
                        "type": "live_voice_stage",
                        "utterance_id": utterance_id,
                        "stage": "busy",
                        "detail": "Still finishing previous task…",
                    },
                )
            else:
                await self._send_encrypted(
                    client,
                    {"type": "error", "message": "Tchiko is still working on the previous request."},
                )
            return

        eff_live_direct = (
            (
                (matched_live_desktop_command(prompt) or should_use_direct_live_fast_path(self.config.data, prompt))
                if from_live_voice
                else False
            )
            if live_direct is None
            else bool(live_direct)
        )
        eff_wants_brief = (
            (wants_live_brief_or_followup(prompt) if from_live_voice else False)
            if wants_brief is None
            else bool(wants_brief)
        )

        self._busy = True
        self._noca_busy_epoch = None
        self._reply_started = time.monotonic()
        self._reply_tools = 0
        self._agent_status = "thinking"

        da = getattr(self.engine, "desktop_agent", None)

        def _clear_confirmed_destructive() -> None:
            if da is not None and hasattr(da, "_confirmed_destructive"):
                da._confirmed_destructive = False

        eff_epoch = self._live_tts_epoch if tts_epoch is None else tts_epoch

        def _emit_live_idle(detail: str = "Done") -> None:
            if not from_live_voice or eff_epoch != self._live_tts_epoch:
                return
            ws = getattr(client, "ws", None)
            if getattr(ws, "closed", False):
                return
            msg = {
                "type": "live_voice_stage",
                "utterance_id": utterance_id,
                "stage": "idle",
                "detail": detail,
            }
            loop = self._loop
            if loop is not None and loop.is_running():
                asyncio.run_coroutine_threadsafe(self._send_encrypted(client, msg), loop)
            else:
                self._schedule_send(msg)

        try:
            if from_live_voice:
                await self._send_encrypted(
                    client,
                    {
                        "type": "live_voice_stage",
                        "utterance_id": utterance_id,
                        "stage": "thinking",
                        "detail": "Working on it…",
                    },
                )
            await self._send_encrypted(
                client,
                {"type": "chat_user", "text": prompt, "source": "live" if from_live_voice else "remote", "ts": _now_hm()},
            )
            await self._send_encrypted(client, {"type": "reply_start", "ts": _now_hm()})

            if self._on_remote_prompt_mirror is not None:
                try:
                    self._on_remote_prompt_mirror("prompt", prompt)
                except Exception:
                    pass

            def on_thought(thought: str) -> None:
                ts = _now_hms()
                self._activity.append({"ts": ts, "kind": "think", "text": thought})
                self._schedule_send({"type": "thought", "text": thought, "ts": ts})

            def on_tool_call(name: str, args: str) -> None:
                ts = _now_hms()
                self._reply_tools += 1
                self._activity.append({"ts": ts, "kind": "tool", "text": f"{name}  {args}"})
                self._schedule_send({"type": "tool_call", "name": name, "args": args, "ts": ts})

            def on_phase(phase: str, text: str) -> None:
                ts = _now_hms()
                self._activity.append({"ts": ts, "kind": phase.lower(), "text": text})
                self._schedule_send({"type": "phase", "phase": phase, "text": text, "ts": ts})

            def on_clarification(payload: Dict[str, Any]) -> None:
                self._schedule_send({"type": "clarification_needed", **payload})

            def on_experience_event(payload: Dict[str, Any]) -> None:
                self._schedule_send({"type": "experience_event", **payload})

            def on_token(tok: str) -> None:
                self._schedule_send({"type": "token", "text": tok})

            def on_state(st: str) -> None:
                self._agent_status = st
                self._agent_mood = st
                if self._on_remote_mood is not None:
                    try:
                        self._on_remote_mood(st)
                    except Exception:
                        pass
                self._schedule_send({"type": "agent_state", "state": st, "mood": st})

            def on_approval(cmd: str, approve_cb: Callable[[], None], deny_cb: Callable[[], None]) -> None:
                req_id = secrets.token_hex(6)
                self._pending_approvals[req_id] = (cmd, approve_cb, deny_cb)
                self._agent_status = "alert"
                self._schedule_send({"type": "approval_needed", "id": req_id, "command": cmd})

            def on_complete(full_text: str) -> None:
                _clear_confirmed_destructive()
                elapsed = round(time.monotonic() - self._reply_started, 2)
                self._busy = False
                self._agent_status = "idle"
                self._agent_mood = "happy"
                if self._on_remote_mood is not None:
                    try:
                        self._on_remote_mood("happy")
                    except Exception:
                        pass
                self._schedule_send(
                    {
                        "type": "reply_complete",
                        "text": full_text,
                        "tools": self._reply_tools,
                        "elapsed_sec": elapsed,
                        "cwd": self._display_cwd(),
                        "ts": _now_hm(),
                        "from_live_voice": from_live_voice,
                    }
                )
                if from_live_voice:
                    if not (full_text or "").strip():
                        _emit_live_idle("Done")
                    else:
                        loop = self._loop
                        if loop is not None and loop.is_running() and eff_epoch == self._live_tts_epoch:
                            async def _speak_summary() -> None:
                                ve, _lm = self._ensure_voice_and_live()
                                speak_summary = bool(
                                    eff_wants_brief or should_speak_live_action(self.config.data, "speak_completions")
                                )
                                if not speak_summary:
                                    if eff_epoch == self._live_tts_epoch and not getattr(getattr(client, "ws", None), "closed", False):
                                        await self._send_encrypted(
                                            client,
                                            {"type": "live_voice_stage", "utterance_id": utterance_id, "stage": "idle", "detail": "Done"},
                                        )
                                    return
                                try:
                                    summary = await asyncio.to_thread(ve.generate_done_summary, prompt, full_text)
                                except Exception:
                                    summary = ""
                                clean_s = prepare_speech_text(summary, max_chars=420) if summary else ""
                                speakable = bool(clean_s and split_speech_sentences(clean_s))
                                if speakable and eff_epoch == self._live_tts_epoch:
                                    await self._stream_rc_tts_async(
                                        client,
                                        summary,
                                        utterance_id or "reply",
                                        eff_epoch,
                                        speak_on_host=speak_on_host,
                                    )
                                elif eff_epoch == self._live_tts_epoch and not getattr(getattr(client, "ws", None), "closed", False):
                                    await self._send_encrypted(
                                        client,
                                        {"type": "live_voice_stage", "utterance_id": utterance_id, "stage": "idle", "detail": "Done"},
                                    )

                            asyncio.run_coroutine_threadsafe(_speak_summary(), loop)
                        else:
                            _emit_live_idle("Done")

            extra_kwargs: Dict[str, Any] = {}
            try:
                sig = inspect.signature(self.engine.process_prompt_async)
                if "live_direct" in sig.parameters or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                ):
                    extra_kwargs["live_direct"] = eff_live_direct
                if "on_tchiko_response" in sig.parameters:
                    extra_kwargs["on_tchiko_response"] = lambda _r: None
            except (TypeError, ValueError):
                pass

            if confirmed_destructive and self._can_invoke_desktop_run_goal(prompt, live_direct=eff_live_direct):
                if da is not None and hasattr(da, "confirm_destructive"):
                    da.confirm_destructive()

            self.engine.process_prompt_async(
                prompt=prompt,
                on_thought=on_thought,
                on_tool_call=on_tool_call,
                on_token=on_token,
                on_complete=on_complete,
                on_state_change=on_state,
                on_approval_needed=on_approval,
                on_clarification_needed=on_clarification,
                on_experience_event=on_experience_event,
                on_phase=on_phase,
                **extra_kwargs,
            )
        except BaseException as exc:
            _clear_confirmed_destructive()
            self._busy = False
            self._agent_status = "idle"
            if (
                from_live_voice
                and eff_epoch == self._live_tts_epoch
                and not getattr(getattr(client, "ws", None), "closed", False)
            ):
                idle_msg = {
                    "type": "live_voice_stage",
                    "utterance_id": utterance_id,
                    "stage": "idle",
                    "detail": "Cancelled" if isinstance(exc, asyncio.CancelledError) else "Failed",
                }
                if isinstance(exc, asyncio.CancelledError):
                    self._schedule_send(idle_msg)
                else:
                    try:
                        await self._send_encrypted(client, idle_msg)
                    except Exception:
                        pass
            raise

    def _apply_config_patch(self, patch: Dict[str, Any]) -> None:
        if "approve_all_system_permissions" in patch:
            self.config.set_all_permissions(bool(patch["approve_all_system_permissions"]))
            if len(patch) == 1:
                return

        perms = self.config.data.setdefault("permissions", {})
        if isinstance(patch.get("permissions"), dict):
            p = patch["permissions"]
            pol = p.get("tool_execution_policy")
            if isinstance(pol, str) and pol in VALID_TOOL_POLICIES:
                perms["tool_execution_policy"] = pol
            for key in ("non_workspace_file_access", "internet_access_policy"):
                val = p.get(key)
                if isinstance(val, str) and val in VALID_ACCESS_POLICIES:
                    perms[key] = val
            if "terminal_sandbox" in p:
                perms["terminal_sandbox"] = bool(p["terminal_sandbox"])
            if isinstance(p.get("capabilities"), dict):
                caps = perms.setdefault("capabilities", {})
                for ck, cv in p["capabilities"].items():
                    if ck in (
                        "bash_execution",
                        "filesystem_read_write",
                        "process_management",
                        "desktop_automation",
                        "package_management",
                        "network_requests",
                    ):
                        caps[ck] = bool(cv)
            caps_now = perms.get("capabilities", {})
            perms["approve_all_system_permissions"] = (
                bool(caps_now)
                and all(caps_now.values())
                and perms.get("tool_execution_policy") == "always-proceed"
                and perms.get("non_workspace_file_access", "allow") == "allow"
                and perms.get("internet_access_policy", "allow") == "allow"
                and not bool(perms.get("terminal_sandbox", False))
            )

        if isinstance(patch.get("agent"), dict):
            model = patch["agent"].get("model")
            if isinstance(model, str) and model.strip():
                self.config.data.setdefault("agent", {})["model"] = model.strip()

        if isinstance(patch.get("learning"), dict):
            lp = patch["learning"]
            learn_cfg = self.config.data.setdefault("learning", {})
            for lk in (
                "ask_before_ambiguous",
                "auto_learn_experiences",
                "auto_promote_verified",
                "auto_rollback_on_failure",
                "brain_auto_consolidate",
                "brain_inject_adaptation",
            ):
                if lk in lp:
                    learn_cfg[lk] = bool(lp[lk])
            if "brain_consolidate_interval_min" in lp:
                try:
                    learn_cfg["brain_consolidate_interval_min"] = max(1, min(1440, int(lp["brain_consolidate_interval_min"])))
                except (ValueError, TypeError):
                    pass

        if isinstance(patch.get("ghost_widget"), dict):
            gw = self.config.data.setdefault("ghost_widget", {})
            gp = patch["ghost_widget"]
            if gp.get("theme") in ("phantom_cyan", "astral_violet", "emerald_matrix", "solar_gold"):
                gw["theme"] = gp["theme"]
            if "size" in gp:
                try:
                    gw["size"] = max(90, min(220, int(gp["size"])))
                except (ValueError, TypeError):
                    pass
            if "opacity" in gp:
                try:
                    gw["opacity"] = round(max(0.4, min(1.0, float(gp["opacity"]))), 2)
                except (ValueError, TypeError):
                    pass
            if "always_on_top" in gp:
                gw["always_on_top"] = bool(gp["always_on_top"])
            if "show_speech_bubble" in gp:
                gw["show_speech_bubble"] = bool(gp["show_speech_bubble"])

        live_enabled_patch: Optional[bool] = None
        if isinstance(patch.get("live_mode"), dict):
            lmp = patch["live_mode"]
            live_cfg = self.config.data.setdefault("live_mode", {})
            if "enabled" in lmp:
                live_enabled_patch = bool(lmp["enabled"])
                live_cfg["enabled"] = live_enabled_patch
                self.config.data.setdefault("voice", {})["enabled"] = live_enabled_patch
            if lmp.get("command_path") in ("current", "noca"):
                live_cfg["command_path"] = str(lmp["command_path"])
            if "silent_actions" in lmp:
                live_cfg["silent_actions"] = bool(lmp["silent_actions"])
            if "direct_execute" in lmp:
                live_cfg["direct_execute"] = bool(lmp["direct_execute"])

        if isinstance(patch.get("voice"), dict):
            vp = patch["voice"]
            vc = self.config.data.setdefault("voice", {})
            if "enabled" in vp:
                live_enabled_patch = bool(vp["enabled"])
                vc["enabled"] = live_enabled_patch
                self.config.data.setdefault("live_mode", {})["enabled"] = live_enabled_patch
            if vp.get("backend") in ("auto", "vllm", "ollama"):
                vc["backend"] = vp["backend"]
            if vp.get("speech_path") in ("local", "gemini"):
                vc["speech_path"] = str(vp["speech_path"])
            for gkey in ("gemini_live_duplex_model", "gemini_live_model", "gemini_tts_model"):
                if gkey in vp and isinstance(vp[gkey], str):
                    vc[gkey] = vp[gkey].strip()[:120]
            if vp.get("model") in VOICE_MODELS:
                vc["model"] = vp["model"]
            valid_voices = {k for k, _lbl in VOICE_CHOICES}
            if vp.get("voice") in valid_voices:
                vc["voice"] = vp["voice"]
            tts_url = None
            if "vllm_tts_base_url" in vp and isinstance(vp["vllm_tts_base_url"], str):
                tts_url = vp["vllm_tts_base_url"].strip()[:200]
            elif "vllm_tts_url" in vp and isinstance(vp["vllm_tts_url"], str):
                tts_url = vp["vllm_tts_url"].strip()[:200]
            if tts_url is not None:
                vc["vllm_tts_base_url"] = tts_url
                vc["vllm_tts_url"] = tts_url
            for vk in (
                "speak_acknowledgements",
                "wake_word_only",
                "barge_in",
                "speak_progress",
                "speak_completions",
                "stream_tts",
            ):
                if vk in vp:
                    vc[vk] = bool(vp[vk])

        if isinstance(patch.get("desktop_control"), dict):
            dp = patch["desktop_control"]
            dc = self.config.data.setdefault("desktop_control", {})
            if dp.get("vision_model") in VISION_MODELS:
                dc["vision_model"] = dp["vision_model"]
            valid_backends = {k for k, _lbl in DESKTOP_BACKENDS}
            if dp.get("backend") in valid_backends:
                dc["backend"] = dp["backend"]
            if "use_atspi_invoke" in dp:
                dc["use_atspi_invoke"] = bool(dp["use_atspi_invoke"])
            if "max_steps" in dp:
                try:
                    dc["max_steps"] = max(3, min(25, int(dp["max_steps"])))
                except (ValueError, TypeError):
                    pass

        self.config.save(notify=True)
        # Start/stop the attached controller even when Tchiko Desktop owns it.
        # Desktop also reacts to the config notify; LiveModeController.start/stop
        # are idempotent if the other path already applied the same flag.
        if live_enabled_patch is not None:
            self._last_rc_utterance_gen = 0
        if live_enabled_patch is not None and self._live_mode is not None:
            if live_enabled_patch and not self._live_mode.is_active:
                threading.Thread(target=self._live_mode.start, daemon=True).start()
            elif not live_enabled_patch and self._live_mode.is_active:
                threading.Thread(target=self._live_mode.stop, daemon=True).start()

    # ── State snapshot helpers ───────────────────────────────────────────────
    def _build_experiences_payload(self) -> Dict[str, Any]:
        items: List[Dict[str, Any]] = []
        for exp in self.engine.experiences.list_experiences():
            d = exp.to_manifest_dict()
            d["code"] = self.engine.experiences.get_script_source(exp.slug)[:12000]
            d["versions"] = self.engine.experiences.get_versions(exp.slug)
            d["history"] = self.engine.experiences.get_history(exp.slug, limit=10)
            items.append(d)
        return {
            "experiences": items,
            "learning_metrics": self.engine.experiences.learning_metrics(),
        }

    def _build_state_sync(self, client: ActiveClient) -> Dict[str, Any]:
        telemetry = self.toolkit.get_system_telemetry()
        skills = [
            {"name": s.name, "description": s.description, "triggers": s.triggers}
            for s in self.engine.skills.list_skills()
        ]
        pending = [
            {"id": rid, "command": cmd}
            for rid, (cmd, _a, _d) in self._pending_approvals.items()
        ]
        exp_payload = self._build_experiences_payload()
        return {
            "type": "state_sync",
            "host": socket.gethostname(),
            "safety_code": client.safety_code,
            "device_name": client.device_name,
            "engine_label": self.engine.get_engine_status_label(),
            "status": self._agent_status,
            "mood": self._agent_mood,
            "busy": self._busy,
            "cwd": self._display_cwd(),
            "telemetry": telemetry,
            "config": self._public_config(self.config.data),
            "live": self._build_live_snapshot(),
            "live_catalog": {
                "voice_choices": [[k, lbl] for k, lbl in VOICE_CHOICES],
                "voice_models": list(VOICE_MODELS),
                "vision_models": list(VISION_MODELS),
                "desktop_backends": [[k, lbl] for k, lbl in DESKTOP_BACKENDS],
            },
            "history": list(self.engine.memory.get("history", []))[-24:],
            "activity": list(self._activity),
            "skills": skills,
            "pending_approvals": pending,
            "experiences": exp_payload["experiences"],
            "learning_metrics": exp_payload["learning_metrics"],
            "brain": self.engine.brain.export_payload(),
            "tunnel": self.tunnel_status(),
            "via_proxy": bool(getattr(getattr(client, "ws", None), "via_proxy", False)),
        }

    def _display_cwd(self) -> str:
        cwd = str(self.engine.memory.get("cwd", str(Path.home())))
        home = os.path.expanduser("~")
        return "~" + cwd[len(home):] if cwd.startswith(home) else cwd

    @staticmethod
    def _public_config(data: Dict[str, Any]) -> Dict[str, Any]:
        cf = (data.get("remote") or {}).get("cloudflare_tunnel") or {}
        lm = data.get("live_mode") or {}
        vc = data.get("voice") or {}
        dc = data.get("desktop_control") or {}
        live_on = bool(lm.get("enabled", False) or vc.get("enabled", False))
        return {
            "permissions": data.get("permissions", {}),
            "agent": {"model": data.get("agent", {}).get("model", "gemini-2.5-pro")},
            "learning": data.get("learning", {}),
            "ghost_widget": data.get("ghost_widget", {}),
            "live_mode": {
                "enabled": live_on,
                "command_path": str(lm.get("command_path") or "current"),
                "silent_actions": bool(lm.get("silent_actions", True)),
                "direct_execute": bool(lm.get("direct_execute", True)),
            },
            "voice": {
                "enabled": live_on,
                "backend": str(vc.get("backend") or "auto"),
                "speech_path": str(vc.get("speech_path") or "local"),
                "gemini_live_duplex_model": str(vc.get("gemini_live_duplex_model") or ""),
                "gemini_live_model": str(vc.get("gemini_live_model") or ""),
                "gemini_tts_model": str(vc.get("gemini_tts_model") or ""),
                "model": str(vc.get("model") or "ibm-granite/granite-speech-5.0-470m-turboctc"),
                "voice": str(vc.get("voice") or "female-american-english"),
                "vllm_tts_url": configured_vllm_tts_url(vc),
                "speak_acknowledgements": bool(vc.get("speak_acknowledgements", False)),
                "wake_word_only": bool(vc.get("wake_word_only", False)),
                "barge_in": bool(vc.get("barge_in", True)),
                "speak_progress": bool(vc.get("speak_progress", False)),
                "speak_completions": bool(vc.get("speak_completions", False)),
                "stream_tts": bool(vc.get("stream_tts", True)),
            },
            "desktop_control": {
                "vision_model": str(dc.get("vision_model") or "LiquidAI/LFM2.5-VL-3B"),
                "backend": str(dc.get("backend") or "auto"),
                "use_atspi_invoke": bool(dc.get("use_atspi_invoke", False)),
                "max_steps": int(dc.get("max_steps", 10) or 10),
            },
            "remote": {
                "cloudflare_tunnel": {
                    "enabled": bool(cf.get("enabled", False)),
                    "mode": str(cf.get("mode") or "quick"),
                    "public_url": str(cf.get("public_url") or ""),
                    "protocol": str(cf.get("protocol") or "auto"),
                    "has_token": bool(resolve_tunnel_token(str(cf.get("tunnel_token") or ""))),
                }
            },
        }


def _now_hm() -> str:
    return datetime.now().strftime("%H:%M")


def _now_hms() -> str:
    return datetime.now().strftime("%H:%M:%S")
