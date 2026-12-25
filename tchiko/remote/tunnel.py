"""Cloudflare Tunnel (`cloudflared`) manager for Tchiko RC (`tchiko/remote/tunnel.py`).

Exposes the local Tchiko RC HTTPS/WSS server outside the local network over an outbound
Cloudflare Tunnel — zero port forwarding, zero firewall rules, and a browser-trusted TLS
certificate on the public edge, while preserving Tchiko RC's own end-to-end ECDH P-256 +
AES-256-GCM encryption on top of the WebSocket channel.

Supports two modes:
- ``quick``: Ephemeral TryCloudflare tunnel (``https://<slug>.trycloudflare.com``), free and
  requires no Cloudflare account.
- ``named``: Persistent Cloudflare Zero Trust tunnel authenticated with a ``TUNNEL_TOKEN``
  (passed via environment variable, never on the command line) and an optional custom domain
  (e.g. ``https://rc.example.com``).
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

import config

VALID_TUNNEL_MODES = ("quick", "named")
VALID_TUNNEL_PROTOCOLS = ("auto", "http2", "quic")

TRYCLOUDFLARE_URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com", re.IGNORECASE)
NAMED_READY_RE = re.compile(r"Registered tunnel connection", re.IGNORECASE)

LOCAL_CLOUDFLARED_PATH = Path.home() / ".local" / "bin" / "cloudflared"
CLOUDFLARED_RELEASE_BASE = "https://github.com/cloudflare/cloudflared/releases/latest/download"

_ARCH_MAP = {
    "x86_64": "amd64",
    "amd64": "amd64",
    "aarch64": "arm64",
    "arm64": "arm64",
    "armv7l": "arm",
    "armv6l": "arm",
    "i386": "386",
    "i686": "386",
}


def detect_linux_arch() -> Optional[str]:
    """Return the cloudflared Linux release architecture slug for this host, or None."""
    if platform.system().lower() != "linux":
        return None
    return _ARCH_MAP.get(platform.machine().lower())


def find_cloudflared(custom_path: Optional[str] = None) -> Optional[str]:
    """Locate the `cloudflared` executable on this machine."""
    candidates: List[Optional[str]] = [
        custom_path,
        config.get_env("CLOUDFLARED_BIN"),
        shutil.which("cloudflared"),
        str(LOCAL_CLOUDFLARED_PATH),
        "/usr/local/bin/cloudflared",
        "/usr/bin/cloudflared",
    ]
    for cand in candidates:
        if not cand:
            continue
        p = Path(cand).expanduser()
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    return None


def normalize_tunnel_token(raw: str) -> str:
    """Extract a clean Cloudflare Tunnel token from a raw token or pasted CLI command.

    Users frequently copy commands like `sudo cloudflared service install eyJ...` or
    `cloudflared tunnel run --token eyJ...` directly from the Cloudflare Zero Trust dashboard.
    """
    text = (raw or "").strip().strip("'\"")
    if not text:
        return ""
    # Handle `--token <tok>` or `--token=<tok>`
    m = re.search(r"--token(?:=|\s+)([^\s'\"]+)", text)
    if m:
        return m.group(1).strip()
    # Handle `cloudflared ... install <tok>`
    m = re.search(r"\binstall\s+([^\s'\"]+)", text)
    if m and "cloudflared" in text.lower():
        return m.group(1).strip()
    # Otherwise if whitespace-separated, take the last non-flag token if it looks like a command
    parts = text.split()
    if len(parts) > 1 and "cloudflared" in parts[0].lower():
        return parts[-1].strip("'\"")
    return text


def resolve_tunnel_token(configured_token: str = "") -> str:
    """Return the Cloudflare Zero Trust tunnel token from config or environment."""
    stored = ""
    try:
        from ..env_store import stored_or_env

        stored = stored_or_env("cloudflare_tunnel_token")
    except Exception:
        stored = ""
    for raw in (
        configured_token,
        stored,
        config.get_env("CLOUDFLARE_TUNNEL_TOKEN", "") or "",
        config.get_env("TCHIKO_CF_TUNNEL_TOKEN", "") or "",
        config.get_env("TUNNEL_TOKEN", "") or "",
    ):
        tok = normalize_tunnel_token(raw)
        if tok:
            return tok
    return ""


def install_cloudflared(
    dest: Optional[Path] = None,
    timeout: float = 90.0,
) -> Tuple[bool, str]:
    """Download the official Linux `cloudflared` binary into `~/.local/bin/cloudflared`.

    No root/sudo privileges are required. Verifies the downloaded binary responds to
    `--version` before atomically moving it into place.
    """
    arch = detect_linux_arch()
    if not arch:
        return False, f"Unsupported platform/architecture ({platform.system()} {platform.machine()})."

    target = (dest or LOCAL_CLOUDFLARED_PATH).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    url = f"{CLOUDFLARED_RELEASE_BASE}/cloudflared-linux-{arch}"
    tmp_path = target.with_name(f".{target.name}.{os.getpid()}.tmp")

    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Tchiko-Assistant-RC/2.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if getattr(resp, "status", 200) >= 400:
                return False, f"Download failed with HTTP {resp.status} from {url}"
            with tmp_path.open("wb") as fh:
                shutil.copyfileobj(resp, fh)
        os.chmod(tmp_path, 0o755)

        ver = subprocess.run(
            [str(tmp_path), "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if ver.returncode != 0:
            detail = (ver.stderr or ver.stdout or "binary verification failed").strip()
            tmp_path.unlink(missing_ok=True)
            return False, f"Downloaded cloudflared failed verification: {detail}"

        os.replace(tmp_path, target)
        version_line = (ver.stdout or ver.stderr or "").strip().splitlines()[0] if (ver.stdout or ver.stderr) else ""
        return True, f"Installed {target}" + (f" ({version_line})" if version_line else "")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        return False, f"Could not download cloudflared from {url}: {exc}"


class CloudflareTunnelManager:
    """Thread-safe controller managing a `cloudflared` subprocess for Tchiko RC."""

    MAX_AUTO_RESTARTS = 3

    def __init__(
        self,
        on_state_change: Optional[Callable[[Dict[str, Any]], None]] = None,
        binary_path: Optional[str] = None,
        auto_restart: bool = True,
    ) -> None:
        self._on_state_change = on_state_change
        self._custom_binary = binary_path
        self._auto_restart = auto_restart

        self._lock = threading.RLock()
        self._proc: Optional[subprocess.Popen[str]] = None
        self._monitor_thread: Optional[threading.Thread] = None
        self._ready_event = threading.Event()
        self._stop_requested = False
        self._generation = 0

        self._state = "stopped"
        self._mode = "quick"
        self._public_url = ""
        self._configured_public_url = ""
        self._local_url = ""
        self._protocol = "auto"
        self._no_tls_verify = True
        self._token = ""
        self._error = ""
        self._restart_count = 0
        self._recent_logs: Deque[str] = deque(maxlen=40)

    # ── Status & properties ──────────────────────────────────────────────────
    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    @property
    def public_url(self) -> str:
        with self._lock:
            return self._public_url if self._state == "running" else ""

    @property
    def mode(self) -> str:
        with self._lock:
            return self._mode

    @property
    def active_token(self) -> str:
        with self._lock:
            return self._token if self._state in ("starting", "running") else ""

    @property
    def configured_public_url(self) -> str:
        with self._lock:
            return self._configured_public_url

    def binary_path(self) -> str:
        return find_cloudflared(self._custom_binary) or ""

    def is_installed(self) -> bool:
        return bool(self.binary_path())

    def status_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            bin_path = self.binary_path()
            pid = self._proc.pid if (self._proc is not None and self._proc.poll() is None) else None
            return {
                "enabled": self._state in ("starting", "running"),
                "state": self._state,
                "mode": self._mode,
                "public_url": self._public_url if self._state == "running" else "",
                "configured_public_url": self._configured_public_url,
                "protocol": self._protocol,
                "error": self._error,
                "installed": bool(bin_path),
                "binary_path": bin_path,
                "pid": pid,
            }

    def recent_logs(self) -> List[str]:
        with self._lock:
            return list(self._recent_logs)

    # ── Lifecycle ────────────────────────────────────────────────────────────
    def start(
        self,
        local_url: str,
        mode: str = "quick",
        token: str = "",
        public_url: str = "",
        protocol: str = "auto",
        no_tls_verify: bool = True,
        wait_timeout: float = 0.0,
    ) -> Dict[str, Any]:
        """Start the Cloudflare Tunnel pointing at `local_url` (non-blocking unless `wait_timeout > 0`)."""
        clean_mode = mode if mode in VALID_TUNNEL_MODES else "quick"
        clean_proto = protocol if protocol in VALID_TUNNEL_PROTOCOLS else "auto"
        clean_pub = (public_url or "").strip().rstrip("/")
        resolved_token = resolve_tunnel_token(token) if clean_mode == "named" else ""

        bin_path = self.binary_path()
        if not bin_path:
            with self._lock:
                self._state = "error"
                self._mode = clean_mode
                self._public_url = ""
                self._error = (
                    "cloudflared is not installed. Click 'Install cloudflared' or run "
                    "`python3 main.py --rc-tunnel-install`."
                )
            self._emit_state()
            return self.status_snapshot()

        if clean_mode == "named" and not resolved_token:
            with self._lock:
                self._state = "error"
                self._mode = clean_mode
                self._public_url = ""
                self._error = (
                    "Named tunnel mode requires a Cloudflare Zero Trust tunnel token "
                    "(set CLOUDFLARE_TUNNEL_TOKEN or remote.cloudflare_tunnel.tunnel_token)."
                )
            self._emit_state()
            return self.status_snapshot()

        # Stop any existing tunnel cleanly before starting a new one.
        self.stop(emit=False)

        with self._lock:
            self._stop_requested = False
            self._generation += 1
            gen = self._generation
            self._mode = clean_mode
            self._local_url = local_url
            self._protocol = clean_proto
            self._no_tls_verify = bool(no_tls_verify)
            self._token = resolved_token
            self._configured_public_url = clean_pub
            self._public_url = clean_pub if clean_mode == "named" else ""
            self._error = ""
            self._restart_count = 0
            self._recent_logs.clear()
            self._state = "starting"
            self._ready_event.clear()

        self._emit_state()

        if not self._spawn_process(bin_path, gen):
            return self.status_snapshot()

        if wait_timeout > 0:
            self._ready_event.wait(timeout=wait_timeout)
        return self.status_snapshot()

    def stop(self, emit: bool = True) -> None:
        """Stop the running `cloudflared` subprocess cleanly."""
        with self._lock:
            self._stop_requested = True
            self._generation += 1
            proc = self._proc
            self._proc = None
            was_active = self._state != "stopped"
            self._state = "stopped"
            self._public_url = ""
            self._error = ""
            self._ready_event.set()

        if proc is not None:
            self._terminate_proc(proc)

        if emit and was_active:
            self._emit_state()

    # ── Subprocess management ────────────────────────────────────────────────
    def _build_command_and_env(self, bin_path: str) -> Tuple[List[str], Dict[str, str]]:
        env = config.copy_env()
        if self._mode == "named":
            cmd = [bin_path, "tunnel", "--no-autoupdate"]
            if self._protocol in ("http2", "quic"):
                cmd.extend(["--protocol", self._protocol])
            cmd.append("run")
            # Pass token via environment variable so it is not exposed in `ps` output.
            env["TUNNEL_TOKEN"] = self._token
        else:
            cmd = [bin_path, "tunnel", "--no-autoupdate", "--url", self._local_url]
            if self._no_tls_verify and self._local_url.lower().startswith("https://"):
                cmd.append("--no-tls-verify")
            if self._protocol in ("http2", "quic"):
                cmd.extend(["--protocol", self._protocol])
        return cmd, env

    def _spawn_process(self, bin_path: str, gen: int) -> bool:
        cmd, env = self._build_command_and_env(bin_path)
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
                start_new_session=True,
            )
        except OSError as exc:
            with self._lock:
                if gen == self._generation:
                    self._state = "error"
                    self._error = f"Failed to start cloudflared: {exc}"
                    self._ready_event.set()
            self._emit_state()
            return False

        with self._lock:
            if self._stop_requested or gen != self._generation:
                self._terminate_proc(proc)
                return False
            self._proc = proc
            self._monitor_thread = threading.Thread(
                target=self._monitor_loop,
                args=(proc, gen),
                name="tchiko-cf-tunnel",
                daemon=True,
            )
            self._monitor_thread.start()
        return True

    def _monitor_loop(self, proc: subprocess.Popen[str], gen: int) -> None:
        was_running = False
        try:
            if proc.stdout is not None:
                for raw_line in proc.stdout:
                    line = raw_line.strip()
                    if not line:
                        continue
                    safe_line = self._scrub_line(line)
                    with self._lock:
                        if gen != self._generation:
                            break
                        self._recent_logs.append(safe_line)

                    if self._mode == "quick":
                        m = TRYCLOUDFLARE_URL_RE.search(line)
                        if m:
                            found_url = m.group(0).rstrip("/")
                            changed = False
                            with self._lock:
                                if gen == self._generation and (
                                    self._public_url != found_url or self._state != "running"
                                ):
                                    self._public_url = found_url
                                    self._state = "running"
                                    self._error = ""
                                    self._restart_count = 0
                                    was_running = True
                                    changed = True
                                    self._ready_event.set()
                            if changed:
                                self._emit_state()
                    else:
                        if NAMED_READY_RE.search(line):
                            changed = False
                            with self._lock:
                                if gen == self._generation and self._state != "running":
                                    self._public_url = self._configured_public_url
                                    self._state = "running"
                                    self._error = ""
                                    self._restart_count = 0
                                    was_running = True
                                    changed = True
                                    self._ready_event.set()
                            if changed:
                                self._emit_state()
        except Exception:
            pass
        finally:
            rc = proc.wait()
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except Exception:
                    pass

        # Decide whether to report error or auto-restart if not intentionally stopped.
        should_restart = False
        backoff = 0.0
        with self._lock:
            if self._stop_requested or gen != self._generation:
                return
            self._proc = None
            if self._auto_restart and was_running and self._restart_count < self.MAX_AUTO_RESTARTS:
                self._restart_count += 1
                backoff = min(8.0, float(2 ** self._restart_count))
                self._state = "starting"
                self._error = f"Tunnel dropped (exit {rc}); reconnecting ({self._restart_count}/{self.MAX_AUTO_RESTARTS})…"
                should_restart = True
            else:
                self._state = "error"
                self._public_url = ""
                self._error = self._summarize_exit_error(rc)
                self._ready_event.set()

        self._emit_state()

        if should_restart:
            time.sleep(backoff)
            bin_path = self.binary_path()
            with self._lock:
                if self._stop_requested or gen != self._generation or not bin_path:
                    return
            self._spawn_process(bin_path, gen)

    def _scrub_line(self, line: str) -> str:
        if self._token and self._token in line:
            return line.replace(self._token, "***")
        return line

    def _summarize_exit_error(self, rc: int) -> str:
        for line in reversed(self._recent_logs):
            low = line.lower()
            if any(k in low for k in ("err", "failed", "unable", "invalid", "refused", "timeout")):
                return line[:220]
        return f"cloudflared exited unexpectedly (code {rc})."

    @staticmethod
    def _terminate_proc(proc: subprocess.Popen[str]) -> None:
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=4.0)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                    proc.wait(timeout=2.0)
                except Exception:
                    pass
            except Exception:
                pass
        if proc.stdout is not None:
            try:
                proc.stdout.close()
            except Exception:
                pass

    def _emit_state(self) -> None:
        if self._on_state_change is not None:
            try:
                self._on_state_change(self.status_snapshot())
            except Exception:
                pass
