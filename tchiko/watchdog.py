"""Proactive Background System Watchdog for Tchiko Assistant.

Monitors the host in real time and periodically:
- `/proc` resource thresholds (RAM >= 90%, Disk >= 90%, Inodes >= 90%)
- Defunct / zombie process bursts (`/proc/*/stat`)
- Failed systemd units (`systemctl --failed`)
- Optional expiring TLS certificate checks
- Real-time `journalctl -f -p err..emerg -o json` stream for OOM-kills, segfaults,
  and critical daemon crashes

Notifies the desktop companion (and Tchiko RC) via a thread-safe callback with
cooldown deduplication and captured trace context for 1-click Auto-Diagnose & Fix.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence

from .system_tools import LinuxSystemToolkit

_CRITICAL_JOURNAL_RE = re.compile(
    r"(out of memory|oom[- ]kill|killed process|segfault at|kernel panic|core dumped|failed with result|unhandled signal)",
    re.IGNORECASE,
)


class SystemWatchdog:
    """Real-time + periodic anomaly detector with alert cooldown deduplication."""

    def __init__(
        self,
        toolkit: LinuxSystemToolkit,
        on_anomaly: Callable[[str], None],
        interval_sec: float = 45.0,
        cooldown_sec: float = 600.0,
        ram_threshold_pct: float = 90.0,
        disk_threshold_pct: float = 90.0,
        inode_threshold_pct: float = 90.0,
        zombie_threshold: int = 10,
        tls_hosts: Optional[Sequence[str]] = None,
        tls_warn_days: int = 14,
        enable_journal_stream: bool = True,
    ) -> None:
        self.toolkit = toolkit
        self.on_anomaly = on_anomaly
        self.interval_sec = max(5.0, float(interval_sec))
        self.cooldown_sec = max(30.0, float(cooldown_sec))
        self.ram_threshold_pct = ram_threshold_pct
        self.disk_threshold_pct = disk_threshold_pct
        self.inode_threshold_pct = inode_threshold_pct
        self.zombie_threshold = max(1, int(zombie_threshold))
        self.tls_hosts: List[str] = list(tls_hosts or [])
        self.tls_warn_days = max(1, int(tls_warn_days))
        self.enable_journal_stream = bool(enable_journal_stream)

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._journal_thread: Optional[threading.Thread] = None
        self._journal_proc: Optional[subprocess.Popen[str]] = None
        self._last_alerts: Dict[str, float] = {}
        self._lock = threading.Lock()
        self.last_trace: str = ""

    @staticmethod
    def check_inode_usage_pct(path: str = "/") -> float:
        """Return inode utilization percentage for the filesystem at `path`."""
        try:
            st = os.statvfs(path)
            if st.f_files > 0:
                used = st.f_files - st.f_ffree
                return round((used / st.f_files) * 100.0, 1)
        except OSError:
            pass
        return 0.0

    @staticmethod
    def count_zombie_processes(proc_root: Path = Path("/proc")) -> int:
        """Count processes in defunct/zombie ('Z') state by inspecting `/proc/*/stat`."""
        zombies = 0
        try:
            for entry in proc_root.iterdir():
                if not entry.name.isdigit():
                    continue
                try:
                    stat_txt = (entry / "stat").read_text(encoding="utf-8", errors="ignore")
                    rparen = stat_txt.rfind(")")
                    if rparen != -1:
                        fields = stat_txt[rparen + 2 :].split()
                        if fields and fields[0] == "Z":
                            zombies += 1
                except OSError:
                    continue
        except OSError:
            pass
        return zombies

    @staticmethod
    def check_tls_expiry_days(host: str, port: int = 443, timeout: float = 4.0) -> Optional[int]:
        """Return days until TLS certificate expiry for `host:port`, or None on connection error."""
        try:
            ctx = ssl.create_default_context()
            with socket.create_connection((host, port), timeout=timeout) as sock:
                with ctx.wrap_socket(sock, server_hostname=host) as ssock:
                    cert = ssock.getpeercert()
                    not_after = cert.get("notAfter") if cert else None
                    if not not_after:
                        return None
                    exp = datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
                    return int((exp - datetime.now(timezone.utc)).total_seconds() // 86400)
        except Exception:
            return None

    def parse_journal_event(self, raw_json_line: str) -> Optional[str]:
        """Inspect a single `journalctl -o json` line and return an alert string if critical."""
        try:
            ev = json.loads(raw_json_line)
        except Exception:
            return None
        msg = str(ev.get("MESSAGE") or "").strip()
        if not msg or not _CRITICAL_JOURNAL_RE.search(msg):
            return None
        unit = str(ev.get("_SYSTEMD_UNIT") or ev.get("SYSLOG_IDENTIFIER") or "kernel").strip()
        key = f"journal:{unit}:{msg[:40]}"
        if not self._should_notify(key, time.monotonic()):
            return None
        snippet = msg[:220]
        self.last_trace = f"[{unit}] {snippet}"
        return f"⚠️ **Real-Time Watchdog (`{unit}`):** {snippet}"

    def check_once(self) -> Optional[str]:
        """Run one synchronous anomaly check; return an alert message if a threshold tripped."""
        now = time.monotonic()
        telemetry = self.toolkit.get_system_telemetry()
        alerts: List[str] = []

        ram_pct = float(telemetry.get("ram_percent", telemetry.get("ram_pct", 0.0)) or 0.0)
        if ram_pct >= self.ram_threshold_pct and self._should_notify("ram", now):
            alerts.append(f"RAM usage is critical ({ram_pct:.1f}%)")

        disk_pct = float(telemetry.get("disk_percent", telemetry.get("disk_pct", 0.0)) or 0.0)
        if disk_pct >= self.disk_threshold_pct and self._should_notify("disk", now):
            alerts.append(f"Root disk usage is critical ({disk_pct:.1f}%)")

        inode_pct = self.check_inode_usage_pct("/")
        if inode_pct >= self.inode_threshold_pct and self._should_notify("inodes", now):
            alerts.append(f"Root inode usage is critical ({inode_pct:.1f}%)")

        zombies = self.count_zombie_processes()
        if zombies >= self.zombie_threshold and self._should_notify("zombies", now):
            alerts.append(f"{zombies} defunct/zombie processes detected")

        for host in self.tls_hosts:
            days = self.check_tls_expiry_days(host)
            if days is not None and days <= self.tls_warn_days and self._should_notify(f"tls:{host}", now):
                alerts.append(f"TLS cert for `{host}` expires in {days}d")

        if shutil.which("systemctl"):
            try:
                proc = subprocess.run(
                    ["systemctl", "--failed", "--no-legend", "--plain"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                failed = [ln.strip().split()[0] for ln in proc.stdout.splitlines() if ln.strip()]
                if failed and self._should_notify("systemd:" + ",".join(failed[:3]), now):
                    alerts.append(f"Failed systemd units: {', '.join(failed[:3])}")
            except Exception:
                pass

        if not alerts:
            return None
        summary = " • ".join(alerts)
        self.last_trace = summary
        return "⚠️ **Watchdog Alert:** " + summary + "\nClick **Auto-Diagnose & Fix** or run `/doctor` to inspect."

    def _should_notify(self, key: str, now: float) -> bool:
        with self._lock:
            prev = self._last_alerts.get(key, -1e9)
            if (now - prev) < self.cooldown_sec:
                return False
            self._last_alerts[key] = now
            return True

    def start(self) -> None:
        """Start the background polling thread and optional real-time journalctl stream."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="tchiko-watchdog")
        self._thread.start()
        if self.enable_journal_stream and shutil.which("journalctl"):
            self._journal_thread = threading.Thread(
                target=self._journal_loop, daemon=True, name="tchiko-watchdog-journal"
            )
            self._journal_thread.start()

    def stop(self) -> None:
        """Signal all watchdog threads and any journalctl subprocess to exit."""
        self._stop_event.set()
        proc = self._journal_proc
        self._journal_proc = None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def _loop(self) -> None:
        if self._stop_event.wait(12.0):
            return
        while not self._stop_event.is_set():
            try:
                msg = self.check_once()
                if msg:
                    self.on_anomaly(msg)
            except Exception:
                pass
            if self._stop_event.wait(self.interval_sec):
                break

    def _journal_loop(self) -> None:
        """Stream `journalctl -f -p err..emerg -o json` for real-time crash/OOM detection."""
        if self._stop_event.wait(4.0):
            return
        try:
            proc = subprocess.Popen(
                ["journalctl", "-f", "-n", "0", "-p", "err..emerg", "-o", "json"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
            self._journal_proc = proc
            assert proc.stdout is not None
            for line in proc.stdout:
                if self._stop_event.is_set():
                    break
                alert = self.parse_journal_event(line)
                if alert:
                    try:
                        self.on_anomaly(alert)
                    except Exception:
                        pass
        except Exception:
            pass
        finally:
            if self._journal_proc is not None:
                try:
                    self._journal_proc.terminate()
                except Exception:
                    pass
                self._journal_proc = None
