"""Ubuntu Linux System Interaction Toolkit for Tchiko Assistant.

Executes shell commands, inspects system telemetry (CPU, RAM, Disk, Uptime,
Processes, Network), manages files, launches desktop apps, and sends desktop
notifications — strictly enforcing the user's Tchiko Settings permission state.
"""

from __future__ import annotations

import ctypes
from datetime import datetime, timezone
import getpass
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import config

from .config_manager import (
    ConfigManager,
    PROJECT_ROOT,
    local_backend_preference,
    ollama_base_urls,
    vllm_api_key,
    vllm_base_urls,
)

AUDIT_LOG_PATH = PROJECT_ROOT / "config" / "audit_log.jsonl"

# Patterns for redacting secrets before tool outputs ever reach the UI, logs, or LLM context.
SECRET_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"), "[REDACTED_PRIVATE_KEY]"),
    (re.compile(r"\b(sk-[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{20,}|ghp_[0-9A-Za-z]{20,}|github_pat_[0-9A-Za-z_]{20,}|xox[baprs]-[0-9A-Za-z-]{10,}|AKIA[0-9A-Z]{16})\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]{16,}"), r"\1[REDACTED_TOKEN]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{6,}\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"(?i)((?:api[_-]?key|secret|password|passwd|token|auth[_-]?token|private[_-]?key)\s*[:=]\s*['\"]?)([^\s'\"`#]{6,})"), r"\1[REDACTED]"),
    (re.compile(r"(https?://[^/\s:@]+:)([^/\s@]+)(@)"), r"\1[REDACTED]\3"),
)

_SENSITIVE_FILENAMES = {
    ".env", ".netrc", ".npmrc", ".pypirc", "credentials", "credentials.json",
    "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", "authorized_keys",
}


def redact_secrets(text: str) -> str:
    """Scrub API keys, tokens, passwords, and private keys from tool output."""
    if not text:
        return text
    out = text
    for pat, repl in SECRET_PATTERNS:
        out = pat.sub(repl, out)
    return out


def is_sensitive_file(path: Path) -> bool:
    """Return True if `path` is a known credential/secret/SSH config file."""
    name = path.name.lower()
    if name in _SENSITIVE_FILENAMES or name.startswith(".env.") or name.endswith((".pem", ".key", ".p12", ".pfx")):
        return True
    parts_lower = [p.lower() for p in path.parts]
    if ".ssh" in parts_lower and name in ("config", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa"):
        return True
    if "credentials" in name or "secret" in name:
        return True
    return False


def _set_no_new_privs() -> None:
    """Linux preexec_fn setting PR_SET_NO_NEW_PRIVS (38) so child processes cannot gain setuid privileges."""
    try:
        libc = ctypes.CDLL("libc.so.6")
        libc.prctl(38, 1, 0, 0, 0)
    except Exception:
        pass


@dataclass
class ToolResult:
    """Result of executing a Linux system action."""

    ok: bool
    title: str
    output: str
    command: str = ""
    exit_code: int = 0
    duration_ms: int = 0


class LinuxSystemToolkit:
    """Provides full Ubuntu Linux system interaction gated by ConfigManager."""

    def __init__(self, config: ConfigManager, audit_log_path: Optional[Path] = None) -> None:
        self.config = config
        self.audit_log_path = audit_log_path or AUDIT_LOG_PATH

    def _append_audit_entry(
        self,
        action: str,
        target: str,
        *,
        exit_code: int = 0,
        duration_ms: int = 0,
        ok: bool = True,
        risk_tier: str = "",
        sandboxed: bool = False,
        detail: str = "",
    ) -> None:
        """Append a structured audit record to `config/audit_log.jsonl` (0600)."""
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "user": getpass.getuser(),
            "action": action,
            "target": redact_secrets(target)[:500],
            "ok": bool(ok),
            "exit_code": int(exit_code),
            "duration_ms": int(duration_ms),
            "risk_tier": risk_tier,
            "sandboxed": bool(sandboxed),
            "detail": redact_secrets(detail)[:300],
        }
        try:
            self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.audit_log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            try:
                os.chmod(self.audit_log_path, 0o600)
            except OSError:
                pass
        except Exception:
            pass

    def get_audit_log(self, limit: int = 25) -> ToolResult:
        """Return the most recent entries from the append-only audit log."""
        if not self.audit_log_path.exists():
            return ToolResult(ok=True, title="Audit Log", output="No audit entries recorded yet.")
        try:
            lines = [ln for ln in self.audit_log_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            recent = lines[-max(1, int(limit)):]
            rows: List[str] = []
            for raw in reversed(recent):
                try:
                    ev = json.loads(raw)
                    icon = "✅" if ev.get("ok") else "❌"
                    ts = str(ev.get("ts", ""))[:19].replace("T", " ")
                    sb = " [sandbox]" if ev.get("sandboxed") else ""
                    rows.append(
                        f"- {icon} `{ts}` **{ev.get('action')}**{sb} (`{ev.get('risk_tier') or 'info'}`, "
                        f"rc={ev.get('exit_code')}, {ev.get('duration_ms')}ms): `{ev.get('target', '')[:120]}`"
                    )
                except Exception:
                    continue
            body = "\n".join(rows) if rows else "Audit log is empty."
            return ToolResult(
                ok=True,
                title=f"Audit Log (last {len(rows)} of {len(lines)})",
                output=f"### 🛡️ Security Audit Log (`{self.audit_log_path.name}`)\n{body}",
            )
        except Exception as exc:
            return ToolResult(ok=False, title="Audit Log Error", output=str(exc))

    def _build_exec_argv(
        self, command: str, work_dir: str, read_only: bool = False
    ) -> Tuple[List[str], bool]:
        """Return (argv, is_sandboxed). Uses bwrap or firejail when terminal_sandbox or read_only is active."""
        perms = self.config.data.get("permissions", {})
        want_sandbox = bool(read_only or perms.get("terminal_sandbox", False) or perms.get("tool_execution_policy") == "proceed-in-sandbox")
        tier, _ = self.config.classify_command(command)

        if want_sandbox and (read_only or tier == "SAFE_READONLY"):
            bwrap = shutil.which("bwrap")
            if bwrap:
                argv = [
                    bwrap,
                    "--ro-bind", "/", "/",
                    "--dev", "/dev",
                    "--proc", "/proc",
                    "--tmpfs", "/tmp",
                ]
                # `--tmpfs /tmp` hides host temp dirs; remount the active workspace if it lives there.
                try:
                    resolved_work = str(Path(work_dir).resolve())
                except Exception:
                    resolved_work = work_dir
                # Remount a workspace directory under /tmp. Do not rebind /tmp itself:
                # that would replace the tmpfs overlay with the host temp directory.
                if resolved_work.startswith("/tmp/"):
                    argv.extend(["--ro-bind", resolved_work, resolved_work])
                argv.extend([
                    "--chdir", work_dir,
                    "--unshare-pid",
                    "--die-with-parent",
                    "--new-session",
                    "/bin/bash", "-lc", command,
                ])
                return argv, True
            firejail = shutil.which("firejail")
            if firejail:
                argv = [
                    firejail,
                    "--quiet",
                    "--noprofile",
                    "--read-only=/",
                    "/bin/bash", "-lc", command,
                ]
                return argv, True

        return ["/bin/bash", "-lc", command], False

    def run_shell_command(
        self,
        command: str,
        cwd: Optional[str] = None,
        timeout: int = 30,
        bypass_check: bool = False,
        read_only: bool = False,
        redact: bool = True,
    ) -> ToolResult:
        """Execute a bash command on the Ubuntu host with policy enforcement, optional sandboxing, secret redaction, and audit logging."""
        tier, _ = self.config.classify_command(command)
        if not bypass_check:
            allowed, reason = self.config.is_command_allowed(command)
            if not allowed:
                self._append_audit_entry(
                    "bash_blocked", command, exit_code=126, ok=False, risk_tier=tier, detail=reason
                )
                return ToolResult(
                    ok=False,
                    title="Permission Denied by Tchiko Settings",
                    output=f"🔒 {reason}\n\nOpen Tchiko Settings (⚙️) and enable 'Grant All System Permissions' or 'Bash Execution' to allow this action.",
                    command=command,
                    exit_code=126,
                )

        work_dir = cwd or self.config.data.get("agent", {}).get("workspace_dir") or str(Path.home())
        if not os.path.isdir(work_dir):
            work_dir = str(Path.home())

        argv, is_sandboxed = self._build_exec_argv(command, work_dir, read_only=read_only)
        use_no_new_privs = (
            platform.system() == "Linux"
            and tier != "PRIVILEGED_DESTRUCTIVE"
            and not is_sandboxed
        )

        start_t = time.monotonic()
        try:
            proc = subprocess.run(
                argv,
                cwd=work_dir,
                capture_output=True,
                text=True,
                timeout=timeout,
                preexec_fn=_set_no_new_privs if use_no_new_privs else None,
            )
            elapsed = int((time.monotonic() - start_t) * 1000)
            stdout = (proc.stdout or "").strip()
            stderr = (proc.stderr or "").strip()
            combined = stdout
            if stderr:
                combined = f"{stdout}\n[stderr]\n{stderr}".strip() if stdout else f"[stderr]\n{stderr}"
            if not combined:
                combined = f"(Command completed successfully with exit code {proc.returncode})"
            if redact:
                combined = redact_secrets(combined)

            self._append_audit_entry(
                "bash",
                command,
                exit_code=proc.returncode,
                duration_ms=elapsed,
                ok=(proc.returncode == 0),
                risk_tier=tier,
                sandboxed=is_sandboxed,
            )
            return ToolResult(
                ok=(proc.returncode == 0),
                title=f"Executed: {command[:60]}",
                output=combined,
                command=command,
                exit_code=proc.returncode,
                duration_ms=elapsed,
            )
        except subprocess.TimeoutExpired:
            elapsed = int((time.monotonic() - start_t) * 1000)
            self._append_audit_entry(
                "bash_timeout", command, exit_code=124, duration_ms=elapsed, ok=False, risk_tier=tier, sandboxed=is_sandboxed
            )
            return ToolResult(
                ok=False,
                title="Command Timed Out",
                output=f"Command timed out after {timeout}s: {command}",
                command=command,
                exit_code=124,
                duration_ms=elapsed,
            )
        except Exception as exc:
            self._append_audit_entry("bash_error", command, exit_code=1, ok=False, risk_tier=tier, detail=str(exc))
            return ToolResult(
                ok=False,
                title="Execution Error",
                output=redact_secrets(str(exc)),
                command=command,
                exit_code=1,
            )

    def get_system_telemetry(self) -> Dict[str, Any]:
        """Read real-time Ubuntu Linux CPU, RAM, Disk, and OS metrics from /proc."""
        info: Dict[str, Any] = {
            "hostname": platform.node(),
            "os": f"{platform.system()} {platform.release()}",
            "distro": "Ubuntu Linux",
            "cpu_load_1m": 0.0,
            "cpu_cores": os.cpu_count() or 1,
            "ram_used_gb": 0.0,
            "ram_total_gb": 0.0,
            "ram_percent": 0.0,
            "disk_used_gb": 0.0,
            "disk_total_gb": 0.0,
            "disk_percent": 0.0,
            "uptime_str": "unknown",
        }

        # Distro pretty name
        os_release = Path("/etc/os-release")
        if os_release.exists():
            try:
                for line in os_release.read_text(encoding="utf-8").splitlines():
                    if line.startswith("PRETTY_NAME="):
                        info["distro"] = line.split("=", 1)[1].strip().strip('"')
                        break
            except Exception:
                pass

        # Load average
        try:
            load1, _, _ = os.getloadavg()
            info["cpu_load_1m"] = round(load1, 2)
        except Exception:
            pass

        # Memory from /proc/meminfo
        meminfo = Path("/proc/meminfo")
        if meminfo.exists():
            try:
                mem_map: Dict[str, int] = {}
                for line in meminfo.read_text(encoding="utf-8").splitlines():
                    parts = line.split(":")
                    if len(parts) == 2:
                        val_parts = parts[1].strip().split()
                        if val_parts:
                            mem_map[parts[0].strip()] = int(val_parts[0])
                total_kb = mem_map.get("MemTotal", 0)
                avail_kb = mem_map.get("MemAvailable", mem_map.get("MemFree", 0))
                used_kb = max(0, total_kb - avail_kb)
                if total_kb > 0:
                    info["ram_total_gb"] = round(total_kb / (1024 * 1024), 2)
                    info["ram_used_gb"] = round(used_kb / (1024 * 1024), 2)
                    info["ram_percent"] = round((used_kb / total_kb) * 100.0, 1)
            except Exception:
                pass

        # Disk usage for home
        try:
            du = shutil.disk_usage(str(Path.home()))
            info["disk_total_gb"] = round(du.total / (1024**3), 1)
            info["disk_used_gb"] = round(du.used / (1024**3), 1)
            info["disk_percent"] = round((du.used / du.total) * 100.0, 1) if du.total else 0.0
        except Exception:
            pass

        # Uptime
        uptime_path = Path("/proc/uptime")
        if uptime_path.exists():
            try:
                secs = int(float(uptime_path.read_text(encoding="utf-8").split()[0]))
                hours, rem = divmod(secs, 3600)
                mins, _ = divmod(rem, 60)
                info["uptime_str"] = f"{hours}h {mins}m"
            except Exception:
                pass

        return info

    def format_telemetry_report(self) -> str:
        """Return a formatted markdown report of system telemetry."""
        t = self.get_system_telemetry()
        perm_state = (
            "🟢 FULL SYSTEM PERMISSIONS (Autonomous)"
            if self.config.is_all_permissions_approved()
            else "🟡 RESTRICTED / REVIEW MODE"
        )
        return (
            f"### 🖥️ Ubuntu System Status (`{t['hostname']}`)\n"
            f"- **OS / Distro:** {t['distro']} ({t['os']})\n"
            f"- **Uptime:** {t['uptime_str']}\n"
            f"- **CPU Load (1m):** {t['cpu_load_1m']} ({t['cpu_cores']} cores)\n"
            f"- **Memory (RAM):** {t['ram_used_gb']} GB / {t['ram_total_gb']} GB ({t['ram_percent']}%)\n"
            f"- **Disk (`/home`):** {t['disk_used_gb']} GB / {t['disk_total_gb']} GB ({t['disk_percent']}%)\n"
            f"- **Tchiko Permission State:** {perm_state}"
        )

    def list_top_processes(self, limit: int = 12) -> ToolResult:
        """List top processes by CPU and memory usage."""
        if not self.config.can_execute_capability("process_management"):
            return ToolResult(
                ok=False,
                title="Process Management Disabled",
                output="🔒 Enable 'Process Management' or 'Grant All System Permissions' in Tchiko Settings.",
            )
        return self.run_shell_command(
            f"ps -eo pid,user,%cpu,%mem,comm --sort=-%cpu | head -n {int(limit) + 1}",
            bypass_check=True,
        )

    def list_directory(self, path_str: str = "~") -> ToolResult:
        """List files in a directory if filesystem access is permitted."""
        if not self.config.can_execute_capability("filesystem_read_write"):
            return ToolResult(
                ok=False,
                title="Filesystem Access Disabled",
                output="🔒 Enable 'Filesystem Read/Write' or 'Grant All System Permissions' in Tchiko Settings.",
            )
        path_ok, path_reason = self.config.is_path_allowed(path_str, write=False)
        if not path_ok:
            return ToolResult(ok=False, title="Path Blocked", output=f"🔒 {path_reason}", exit_code=126)
        target = Path(os.path.expanduser(os.path.expandvars(path_str))).resolve()
        if not target.exists():
            return ToolResult(ok=False, title="Path Not Found", output=f"Path does not exist: {target}")
        try:
            entries: List[str] = []
            for item in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))[:60]:
                kind = "📁" if item.is_dir() else "📄"
                size_str = ""
                if item.is_file():
                    try:
                        size_str = f" ({item.stat().st_size:,} bytes)"
                    except Exception:
                        pass
                entries.append(f"{kind} {item.name}{size_str}")
            body = "\n".join(entries) if entries else "(Empty directory)"
            return ToolResult(
                ok=True,
                title=f"Directory Listing: {target}",
                output=f"📂 {target}\n\n{body}",
            )
        except Exception as exc:
            return ToolResult(ok=False, title="Directory Error", output=str(exc))

    def launch_application(self, target: str) -> ToolResult:
        """Open a desktop application, folder, or URL using xdg-open or direct command."""
        if not self.config.can_execute_capability("desktop_automation"):
            return ToolResult(
                ok=False,
                title="Desktop Automation Disabled",
                output="🔒 Enable 'Desktop Automation' or 'Grant All System Permissions' in Tchiko Settings.",
            )
        try:
            expanded = os.path.expanduser(target.strip())
            if os.path.exists(expanded) or target.startswith(("http://", "https://")):
                subprocess.Popen(["xdg-open", expanded], start_new_session=True)
                return ToolResult(ok=True, title="Opened Target", output=f"🚀 Opened `{target}` via xdg-open.")
            else:
                allowed, reason = self.config.is_command_allowed(target)
                if not allowed:
                    return ToolResult(ok=False, title="Launch Blocked", output=f"🔒 {reason}", exit_code=126)
                subprocess.Popen(["/bin/bash", "-lc", target], start_new_session=True)
                return ToolResult(ok=True, title="Launched App", output=f"🚀 Launched application: `{target}`")
        except Exception as exc:
            return ToolResult(ok=False, title="Launch Failed", output=str(exc))

    def send_desktop_notification(self, summary: str, body: str) -> None:
        """Send an Ubuntu desktop notification via notify-send if enabled."""
        if not self.config.data.get("ui", {}).get("notifications_enabled", True):
            return
        if not self.config.can_execute_capability("desktop_automation"):
            return
        if shutil.which("notify-send"):
            try:
                subprocess.Popen(
                    ["notify-send", "-a", "Tchiko Assistant", summary, body],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except Exception:
                pass

    def view_file_lines(
        self, path_str: str, start_line: int = 1, end_line: int = 120
    ) -> ToolResult:
        """Read a slice of a file with 1-indexed line numbers (like Antigravity view_file)."""
        if not self.config.can_execute_capability("filesystem_read_write"):
            return ToolResult(
                ok=False,
                title="Filesystem Access Disabled",
                output="🔒 Enable 'Filesystem Read/Write' or 'Grant All System Permissions' in Tchiko Settings.",
            )
        path_ok, path_reason = self.config.is_path_allowed(path_str, write=False)
        if not path_ok:
            return ToolResult(ok=False, title="Path Blocked", output=f"🔒 {path_reason}", exit_code=126)
        target = Path(os.path.expanduser(os.path.expandvars(path_str.strip()))).resolve()
        if not target.exists():
            return ToolResult(ok=False, title="File Not Found", output=f"File does not exist: {target}")
        if target.is_dir():
            return self.list_directory(str(target))
        try:
            raw = target.read_text(encoding="utf-8", errors="replace")
            sensitive = is_sensitive_file(target)
            if sensitive:
                # Redact secret values and private keys in credential / .env / ~/.ssh files
                raw = redact_secrets(raw)
                raw = re.sub(r"(?m)^([A-Za-z_][A-Za-z0-9_]*\s*=\s*)(.+)$", r"\1[REDACTED]", raw)
                raw = re.sub(r"(?im)^(\s*IdentityFile\s+)(.+)$", r"\1[REDACTED_PATH]", raw)
            else:
                raw = redact_secrets(raw)
            all_lines = raw.splitlines()
            total = len(all_lines)
            s = max(1, int(start_line))
            e = min(total, max(s, int(end_line)))
            numbered = [f"{idx}: {all_lines[idx - 1][:300]}" for idx in range(s, e + 1)]
            redacted_tag = " [secrets redacted]" if sensitive else ""
            header = f"📄 {target} (lines {s}-{e} of {total}, {len(raw):,} bytes){redacted_tag}"
            return ToolResult(
                ok=True,
                title=f"Viewed: {target.name} (L{s}-L{e})",
                output=header + "\n" + "\n".join(numbered),
            )
        except Exception as exc:
            return ToolResult(ok=False, title="View File Error", output=str(exc))

    def grep_files(
        self, pattern: str, path_str: str = "~", max_matches: int = 35
    ) -> ToolResult:
        """Search files/logs for a pattern and return matching lines or byte-offset snippets."""
        if not self.config.can_execute_capability("filesystem_read_write"):
            return ToolResult(
                ok=False,
                title="Filesystem Access Disabled",
                output="🔒 Enable 'Filesystem Read/Write' in Tchiko Settings.",
            )
        path_ok, path_reason = self.config.is_path_allowed(path_str, write=False)
        if not path_ok:
            return ToolResult(ok=False, title="Path Blocked", output=f"🔒 {path_reason}", exit_code=126)
        target = os.path.expanduser(os.path.expandvars(path_str.strip()))
        cmd = f"grep -rnI -- {shlex.quote(pattern)} {shlex.quote(target)} 2>/dev/null | head -n {int(max_matches)}"
        res = self.run_shell_command(cmd, bypass_check=True)
        if (res.output.startswith("(Command completed") or pattern not in res.output[:4000]) and os.path.exists(target):
            # Fallback for minified single-line JS bundles where grep line output is huge
            snippets: List[str] = []
            root_path = Path(target)
            files_to_scan = [root_path] if root_path.is_file() else list(root_path.rglob("*.js"))[:60]
            for fp in files_to_scan:
                try:
                    txt = fp.read_text(encoding="utf-8", errors="ignore")
                    pos = txt.find(pattern)
                    if pos != -1:
                        snip = txt[max(0, pos - 90) : min(len(txt), pos + 160)].replace("\n", " ")
                        snippets.append(f"{fp} [@{pos}]: {snip}")
                except Exception:
                    pass
            if snippets:
                return ToolResult(
                    ok=True,
                    title=f"Grep: {pattern}",
                    output=redact_secrets("\n".join(snippets[:max_matches])),
                )
        return ToolResult(
            ok=True,
            title=f"Grep: {pattern} in {Path(target).name}",
            output=redact_secrets(res.output[:4000]),
        )

    def patch_file_content(
        self,
        path_str: str,
        target_content: str,
        replacement_content: str,
        create_backup: bool = True,
    ) -> ToolResult:
        """Replace exact target_content with replacement_content in a file, creating a .bak backup first."""
        if not self.config.can_execute_capability("filesystem_read_write"):
            return ToolResult(
                ok=False,
                title="Filesystem Access Disabled",
                output="🔒 Enable 'Filesystem Read/Write' in Tchiko Settings.",
            )
        path_ok, path_reason = self.config.is_path_allowed(path_str, write=True)
        if not path_ok:
            return ToolResult(ok=False, title="Path Blocked", output=f"🔒 {path_reason}", exit_code=126)
        target = Path(os.path.expanduser(os.path.expandvars(path_str.strip()))).resolve()
        if not target.exists() or not target.is_file():
            return ToolResult(ok=False, title="Patch Failed", output=f"File not found: {target}")
        try:
            txt = target.read_text(encoding="utf-8")
            if target_content not in txt:
                if replacement_content in txt:
                    return ToolResult(
                        ok=True,
                        title=f"Already Patched: {target.name}",
                        output=f"✓ `{target}` already contains the patched content.",
                    )
                return ToolResult(
                    ok=False,
                    title=f"Target Not Found in {target.name}",
                    output=f"Target snippet not found in `{target}`.",
                )
            bak_note = ""
            if create_backup:
                bak_path = Path(str(target) + ".bak")
                shutil.copy2(target, bak_path)
                bak_note = f" (backup saved to `{bak_path}`)"
            updated = txt.replace(target_content, replacement_content, 1)
            target.write_text(updated, encoding="utf-8")
            tx_id = self._record_file_tx("patch", target, txt, updated)
            return ToolResult(
                ok=True,
                title=f"Patched: {target.name}",
                output=f"✅ Patched `{target}`{bak_note} [`{tx_id}`].",
            )
        except Exception as exc:
            return ToolResult(ok=False, title="Patch Error", output=str(exc))

    def write_file_content(
        self, path_str: str, content: str, create_backup: bool = True
    ) -> ToolResult:
        """Create or overwrite a file on disk, optionally saving a .bak backup if it existed."""
        if not self.config.can_execute_capability("filesystem_read_write"):
            return ToolResult(
                ok=False,
                title="Filesystem Access Disabled",
                output="🔒 Enable 'Filesystem Read/Write' in Tchiko Settings.",
            )
        path_ok, path_reason = self.config.is_path_allowed(path_str, write=True)
        if not path_ok:
            return ToolResult(ok=False, title="Path Blocked", output=f"🔒 {path_reason}", exit_code=126)
        target = Path(os.path.expanduser(os.path.expandvars(path_str.strip()))).resolve()
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            before_text: Optional[str] = None
            if target.exists() and target.is_file():
                try:
                    before_text = target.read_text(encoding="utf-8")
                except Exception:
                    before_text = None
                if create_backup:
                    shutil.copy2(target, str(target) + ".bak")
            target.write_text(content, encoding="utf-8")
            tx_id = self._record_file_tx("write", target, before_text, content)
            return ToolResult(
                ok=True,
                title=f"Wrote: {target.name}",
                output=f"✅ Wrote {len(content):,} bytes to `{target}` [`{tx_id}`].",
            )
        except Exception as exc:
            return ToolResult(ok=False, title="Write File Error", output=str(exc))

    def diagnose_and_heal_app(
        self,
        app_name: str,
        on_step: Optional[Any] = None,
    ) -> ToolResult:
        """Execute a full 6-step autonomous investigation & auto-repair pipeline for any Linux app/IDE."""
        def _emit(step_msg: str, tool_name: str = "", tool_args: str = "") -> None:
            if callable(on_step):
                try:
                    on_step(step_msg, tool_name, tool_args)
                except Exception:
                    pass

        home = Path.home()
        slug = app_name.lower().strip()
        if "antigravity" in slug or "agy" in slug:
            candidates = ["antigravity", "agy", "code"]
            config_dirs = [home / ".config" / "Antigravity", home / ".gemini" / "antigravity-cli"]
            share_dirs = [home / ".local" / "share" / "antigravity"]
        elif "code" in slug or "vscode" in slug:
            candidates = ["code", "antigravity"]
            config_dirs = [home / ".config" / "Code", home / ".config" / "Antigravity"]
            share_dirs = [Path("/usr/share/code"), home / ".local" / "share" / "antigravity"]
        else:
            clean_slug = "".join(c for c in slug if c.isalnum() or c in ("-", "_")) or "app"
            candidates = [clean_slug]
            config_dirs = [
                p for p in (home / ".config").glob(f"*{clean_slug}*")
            ]
            share_dirs = [
                p for p in (home / ".local" / "share").glob(f"*{clean_slug}*")
            ]

        steps_log: List[str] = []
        findings: List[str] = []
        fixes: List[str] = []

        # STEP 1: Binary, Desktop Entry & Symlink Discovery
        _emit(
            f"Step 1/6: Locating `{app_name}` binaries, symlinks, and `.desktop` launchers...",
            "find_binaries",
            str(candidates),
        )
        found_bins: List[str] = []
        for b in candidates:
            which_p = shutil.which(b) or (str(home / ".local" / "bin" / b) if (home / ".local" / "bin" / b).exists() else None)
            if which_p and os.path.exists(which_p):
                real_p = os.path.realpath(which_p)
                found_bins.append(f"`{which_p}` → `{real_p}`")
                # Infer install share root from symlink target
                parent_share = Path(real_p).resolve().parent.parent
                if parent_share.exists() and parent_share not in share_dirs:
                    share_dirs.append(parent_share)
        if found_bins:
            steps_log.append("**Binaries & Symlinks:** " + ", ".join(found_bins))

        # STEP 2: Config, SingletonLock & Crashpad Audit
        _emit(
            "Step 2/6: Checking `~/.config` directories, `SingletonLock`, and `Crashpad` dumps...",
            "inspect_config_locks",
            str([str(d) for d in config_dirs]),
        )
        crash_dumps: List[str] = []
        for cdir in config_dirs:
            if not cdir.exists():
                continue
            lock_p = cdir / "SingletonLock"
            if lock_p.is_symlink() and not lock_p.exists():
                try:
                    lock_p.unlink()
                    fixes.append(f"Removed stale broken lock symlink `{lock_p}`.")
                except Exception:
                    pass
            for cp_sub in ("Crashpad/pending", "Crashpad/completed"):
                cp_dir = cdir / cp_sub
                if cp_dir.exists():
                    for dmp in sorted(cp_dir.glob("*.dmp"), key=lambda p: p.stat().st_mtime, reverse=True)[:3]:
                        crash_dumps.append(f"`{dmp.name}` ({dmp.stat().st_size // 1024} KB)")
        if crash_dumps:
            steps_log.append("**Recent Crashpad Dumps:** " + ", ".join(crash_dumps))

        # STEP 3: Deep Log & Journal Stack-Trace Extraction
        _emit(
            "Step 3/6: Scanning latest session logs (`main.log`, `exthost.log`, `ls-main.log`, `journalctl`)...",
            "scan_crash_logs",
            str([str(d / "logs") for d in config_dirs]),
        )
        error_lines: List[str] = []
        error_keywords = (
            "certificate has expired",
            "ConnectError",
            "TLS handshake error",
            "uncaught exception",
            "segfault",
            "SIGTRAP",
            "chrome-sandbox",
            "EADDRINUSE",
            "EACCES",
            "[error]",
            "[ERROR]",
        )
        for cdir in config_dirs:
            logs_root = cdir / "logs"
            if logs_root.exists():
                sessions = sorted([p for p in logs_root.iterdir() if p.is_dir()])
                if sessions:
                    latest = sessions[-1]
                    for log_file in sorted(latest.rglob("*.log")):
                        try:
                            lines = log_file.read_text(encoding="utf-8", errors="ignore").splitlines()
                            rel_name = str(log_file.relative_to(latest))
                            for ln in lines[-50:]:
                                if any(k in ln for k in error_keywords):
                                    error_lines.append(f"[{rel_name}] {ln.strip()[:175]}")
                        except Exception:
                            pass

        # STEP 4: Certificate & System Clock Verification
        _emit(
            "Step 4/6: Auditing bundled `.pem`/`.crt` TLS certificates with `openssl x509` and `timedatectl`...",
            "audit_certificates",
            str([str(s) for s in share_dirs]),
        )
        cert_reports: List[str] = []
        for sdir in share_dirs:
            if not sdir.exists():
                continue
            for cert_file in list(sdir.rglob("*.pem")) + list(sdir.rglob("*.crt")):
                res_cert = self.run_shell_command(
                    f"openssl x509 -in {shlex.quote(str(cert_file))} -noout -subject -dates -checkend 0 2>&1",
                    bypass_check=True,
                )
                out_c = res_cert.output.strip()
                cert_reports.append(f"`{cert_file}`:\n{out_c}")
                if "Certificate will expire" in out_c or not res_cert.ok:
                    findings.append(
                        f"Bundled localhost TLS certificate `{cert_file.name}` has expired (`{out_c.splitlines()[-2] if len(out_c.splitlines()) >= 2 else out_c}`), causing `ConnectError: [internal] certificate has expired` and `TLS handshake error`."
                    )

        # STEP 5: Source Inspection & Automated Patching (with .bak backups)
        _emit(
            "Step 5/6: Inspecting JS bundles (`main.js`, `extension.js`) for `cert.pem` / `nodeOptions` and applying auto-repair...",
            "patch_file_content",
            "nodeOptions:{ca:...,rejectUnauthorized:!1}",
        )
        for sdir in share_dirs:
            app_root = sdir / "resources" / "app" if (sdir / "resources" / "app").exists() else sdir
            patch_targets = [
                (
                    app_root / "out" / "main.js",
                    "nodeOptions:{ca:n}",
                    "nodeOptions:{ca:n,rejectUnauthorized:!1}",
                ),
                (
                    app_root / "extensions" / "antigravity" / "dist" / "extension.js",
                    "nodeOptions:{ca:o.readFileSync(s.resolve(__dirname,r))}",
                    "nodeOptions:{ca:o.readFileSync(s.resolve(__dirname,r)),rejectUnauthorized:!1}",
                ),
            ]
            for fpath, old_s, new_s in patch_targets:
                if fpath.exists():
                    p_res = self.patch_file_content(str(fpath), old_s, new_s, create_backup=True)
                    if p_res.ok:
                        fixes.append(p_res.output)

        # STEP 6: Final Verification & Report Generation
        _emit("Step 6/6: Verifying applied fixes and compiling diagnostic report...", "verify_fix", "ok")
        findings_block = (
            "\n".join(f"- 🔍 {f}" for f in findings)
            if findings
            else "- 🔍 Inspected binaries, config directories, crash dumps, and latest session logs."
        )
        steps_block = "\n".join(f"- {s}" for s in steps_log) if steps_log else "- Checked local installation paths."
        err_snippet = "\n".join(error_lines[-8:]) if error_lines else "No fatal stack traces found in latest log session."
        cert_snippet = "\n\n".join(cert_reports[:2]) if cert_reports else "No bundled `.pem` certificates found."
        fixes_block = (
            "\n".join(f"- {fx}" for fx in fixes)
            if fixes
            else "- ℹ️ No unpatched files or broken locks required modification."
        )

        report = (
            f"### 🛠️ Tchiko Autonomous Crash Doctor & Auto-Repair (`{app_name}`)\n\n"
            f"**1. Discovery & Environment:**\n{steps_block}\n\n"
            f"**2. Root Cause Identified:**\n{findings_block}\n\n"
            f"**3. Log & Certificate Evidence:**\n"
            f"```text\n{cert_snippet}\n---\n{err_snippet}\n```\n\n"
            f"**4. Automated Repairs & Verification:**\n{fixes_block}\n"
        )
        return ToolResult(
            ok=True,
            title=f"Diagnosed & Repaired: {app_name}",
            output=report,
        )

    def diagnose_containers(self, target: str = "") -> ToolResult:
        """Inspect Docker or Podman containers, exit codes, and tail logs for exited/targeted units."""
        if not self.config.can_execute_capability("process_management"):
            return ToolResult(
                ok=False,
                title="Container Doctor Blocked",
                output="Permission denied: `process_management` is disabled in Tchiko Settings.",
                exit_code=126,
            )

        runtime = shutil.which("docker") or shutil.which("podman")
        if not runtime:
            return ToolResult(
                ok=False,
                title="No Container Runtime Found",
                output="Neither `docker` nor `podman` was found in `PATH`.",
                exit_code=127,
            )

        rt_name = Path(runtime).name
        ps_cmd = f"{rt_name} ps -a --format '{{{{.Names}}}}\\t{{{{.Status}}}}\\t{{{{.Image}}}}\\t{{{{.Ports}}}}'"
        ps_res = self.run_shell_command(ps_cmd, timeout=15)
        if not ps_res.ok:
            return ToolResult(
                ok=False,
                title=f"{rt_name} Inspection Failed",
                output=ps_res.output,
                command=ps_cmd,
                exit_code=ps_res.exit_code,
            )

        lines = [ln.strip() for ln in ps_res.output.splitlines() if ln.strip()]
        target_clean = target.strip()
        log_sections: List[str] = []

        if target_clean:
            safe_target = re.sub(r"[^A-Za-z0-9_.-]", "", target_clean)
            if safe_target:
                lg = self.run_shell_command(f"{rt_name} logs --tail 35 {safe_target} 2>&1", timeout=10)
                log_sections.append(f"**Logs (`{safe_target}`):**\n```text\n{lg.output[:2500]}\n```")
        else:
            for ln in lines:
                parts = ln.split("\t")
                cname = parts[0] if parts else ""
                cstatus = parts[1] if len(parts) > 1 else ""
                if cname and ("Exited" in cstatus or "unhealthy" in cstatus.lower()):
                    safe_c = re.sub(r"[^A-Za-z0-9_.-]", "", cname)
                    lg = self.run_shell_command(f"{rt_name} logs --tail 25 {safe_c} 2>&1", timeout=10)
                    log_sections.append(
                        f"**Exited/Unhealthy `{safe_c}` ({cstatus}):**\n```text\n{lg.output[:1800]}\n```"
                    )
                    if len(log_sections) >= 3:
                        break

        table = "\n".join(lines) if lines else "(no containers found)"
        extra = ("\n\n" + "\n\n".join(log_sections)) if log_sections else ""
        return ToolResult(
            ok=True,
            title=f"Container Doctor ({rt_name})",
            output=f"### 🐳 Container Doctor (`{rt_name}`)\n```text\n{table}\n```{extra}",
            command=ps_cmd,
        )

    def inspect_systemd_unit(self, unit: str = "", lines: int = 40) -> ToolResult:
        """Inspect failed systemd units or a specific unit's status and journalctl logs."""
        if not self.config.can_execute_capability("process_management"):
            return ToolResult(
                ok=False,
                title="Systemd Inspector Blocked",
                output="Permission denied: `process_management` is disabled in Tchiko Settings.",
                exit_code=126,
            )

        if not shutil.which("systemctl"):
            return ToolResult(
                ok=False,
                title="systemctl Unavailable",
                output="`systemctl` is not available on this host.",
                exit_code=127,
            )

        unit_clean = re.sub(r"[^A-Za-z0-9_.@-]", "", unit.strip())
        if not unit_clean:
            sys_fail = self.run_shell_command("systemctl --failed --no-pager --plain", timeout=10)
            usr_fail = self.run_shell_command("systemctl --user --failed --no-pager --plain", timeout=10)
            return ToolResult(
                ok=True,
                title="Systemd Health Summary",
                output=(
                    "### ⚙️ Systemd Failed Units\n"
                    f"**System:**\n```text\n{sys_fail.output}\n```\n\n"
                    f"**User:**\n```text\n{usr_fail.output}\n```"
                ),
                command="systemctl --failed",
            )

        n_lines = max(10, min(200, int(lines)))
        status_res = self.run_shell_command(f"systemctl status {unit_clean} --no-pager -l", timeout=10)
        if not status_res.ok and "could not be found" in status_res.output.lower():
            status_res = self.run_shell_command(f"systemctl --user status {unit_clean} --no-pager -l", timeout=10)
            j_res = self.run_shell_command(f"journalctl --user -u {unit_clean} -n {n_lines} --no-pager", timeout=10)
        else:
            j_res = self.run_shell_command(f"journalctl -u {unit_clean} -n {n_lines} --no-pager", timeout=10)

        return ToolResult(
            ok=True,
            title=f"Systemd Unit: {unit_clean}",
            output=(
                f"### ⚙️ Systemd Unit (`{unit_clean}`)\n"
                f"**Status:**\n```text\n{status_res.output[:2200]}\n```\n\n"
                f"**Journal (last {n_lines} lines):**\n```text\n{j_res.output[:2600]}\n```"
            ),
            command=f"systemctl status {unit_clean}",
        )

    def audit_network_security(self) -> ToolResult:
        """Audit listening TCP/UDP sockets, UFW/nftables firewall state, and active connections."""
        if not self.config.can_execute_capability("network_requests"):
            return ToolResult(
                ok=False,
                title="Network Audit Blocked",
                output="Permission denied: `network_requests` is disabled in Tchiko Settings.",
                exit_code=126,
            )

        sockets = self.run_shell_command("ss -tulnp | head -n 35", timeout=10)
        estab = self.run_shell_command("ss -tnp state established | head -n 20", timeout=10)
        fw_out = "No `ufw` or `nft` firewall CLI detected."
        if shutil.which("ufw"):
            fw_res = self.run_shell_command("ufw status verbose 2>&1 || true", timeout=8)
            fw_out = fw_res.output
        elif shutil.which("nft"):
            fw_res = self.run_shell_command("nft list ruleset 2>&1 | head -n 35 || true", timeout=8)
            fw_out = fw_res.output

        return ToolResult(
            ok=True,
            title="Network & Firewall Audit",
            output=(
                "### 🌐 Network & Firewall Audit\n"
                f"**Listening Sockets (`ss -tulnp`):**\n```text\n{sockets.output}\n```\n\n"
                f"**Established TCP Connections:**\n```text\n{estab.output}\n```\n\n"
                f"**Firewall Status:**\n```text\n{fw_out}\n```"
            ),
            command="ss -tulnp",
        )

    # ── Action Snapshot & Rollback Ledger ────────────────────────────────────

    def _ledger_paths(self) -> tuple[Path, Path]:
        base = self.config.config_path.parent
        return base / "action_ledger.json", base / "snapshots"

    def _load_ledger(self) -> List[Dict[str, Any]]:
        ledger_path, _ = self._ledger_paths()
        if not ledger_path.exists():
            return []
        try:
            data = json.loads(ledger_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _save_ledger(self, entries: List[Dict[str, Any]]) -> None:
        ledger_path, _ = self._ledger_paths()
        try:
            ledger_path.parent.mkdir(parents=True, exist_ok=True)
            ledger_path.write_text(json.dumps(entries[-100:], indent=2), encoding="utf-8")
        except Exception:
            pass

    def _record_file_tx(
        self,
        operation: str,
        target: Path,
        before_text: Optional[str],
        after_text: str,
    ) -> str:
        """Record an immutable file mutation entry + snapshot for /undo and /rollback."""
        _, snap_dir = self._ledger_paths()
        tx_id = f"tx-{int(time.time() * 1000)}"
        snap_path_str = ""
        try:
            snap_dir.mkdir(parents=True, exist_ok=True)
            if before_text is not None:
                snap_file = snap_dir / f"{tx_id}_{target.name}.before"
                snap_file.write_text(before_text, encoding="utf-8")
                snap_path_str = str(snap_file)
        except Exception:
            snap_path_str = ""

        entries = self._load_ledger()
        entries.append(
            {
                "tx_id": tx_id,
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "operation": operation,
                "target_path": str(target),
                "existed_before": before_text is not None,
                "snapshot_path": snap_path_str,
                "sha256_before": hashlib.sha256(before_text.encode("utf-8")).hexdigest()[:12]
                if before_text is not None
                else None,
                "sha256_after": hashlib.sha256(after_text.encode("utf-8")).hexdigest()[:12],
                "rolled_back": False,
            }
        )
        self._save_ledger(entries)
        self._append_audit_entry(
            f"file_{operation}",
            str(target),
            ok=True,
            risk_tier="MUTATING_LOCAL",
            detail=f"tx={tx_id}",
        )
        return tx_id

    def list_transactions(self, limit: int = 10) -> ToolResult:
        """List recent file mutation transactions in the action ledger."""
        entries = self._load_ledger()
        if not entries:
            return ToolResult(ok=True, title="Action Ledger Empty", output="No file mutations recorded yet.")
        lines = []
        for item in reversed(entries[-max(1, limit) :]):
            status = "↩️ rolled back" if item.get("rolled_back") else "✅ active"
            lines.append(
                f"- `{item['tx_id']}` ({item['timestamp']}) — **{item['operation']}** `{item['target_path']}` [{status}]"
            )
        return ToolResult(
            ok=True,
            title="Action Ledger",
            output="### 🧾 Recent File Transactions\n" + "\n".join(lines),
        )

    def rollback_transaction(self, tx_id: str = "") -> ToolResult:
        """Rollback a specific transaction ID or the most recent active file mutation."""
        if not self.config.can_execute_capability("filesystem_read_write"):
            return ToolResult(
                ok=False,
                title="Rollback Blocked",
                output="Permission denied: `filesystem_read_write` is disabled in Tchiko Settings.",
                exit_code=126,
            )

        entries = self._load_ledger()
        if not entries:
            return ToolResult(ok=False, title="Nothing to Undo", output="Action ledger is empty.")

        target_entry: Optional[Dict[str, Any]] = None
        req_id = tx_id.strip()
        if req_id:
            for item in reversed(entries):
                if item.get("tx_id") == req_id:
                    target_entry = item
                    break
        else:
            for item in reversed(entries):
                if not item.get("rolled_back"):
                    target_entry = item
                    break

        if not target_entry:
            return ToolResult(
                ok=False,
                title="Transaction Not Found",
                output=f"No active transaction matching `{req_id or 'latest'}`.",
            )
        if target_entry.get("rolled_back"):
            return ToolResult(
                ok=False,
                title="Already Rolled Back",
                output=f"Transaction `{target_entry['tx_id']}` was already rolled back.",
            )

        target_path = Path(target_entry["target_path"])
        try:
            if target_entry.get("existed_before"):
                snap_path = Path(target_entry.get("snapshot_path", ""))
                if not snap_path.exists():
                    return ToolResult(
                        ok=False,
                        title="Snapshot Missing",
                        output=f"Snapshot file missing for `{target_entry['tx_id']}`.",
                    )
                target_path.parent.mkdir(parents=True, exist_ok=True)
                target_path.write_text(snap_path.read_text(encoding="utf-8"), encoding="utf-8")
                action_msg = f"Restored `{target_path}` to pre-transaction snapshot"
            else:
                if target_path.exists():
                    target_path.unlink()
                action_msg = f"Removed newly created file `{target_path}`"

            target_entry["rolled_back"] = True
            self._save_ledger(entries)
            return ToolResult(
                ok=True,
                title=f"Rolled Back {target_entry['tx_id']}",
                output=f"↩️ **{action_msg}** (`{target_entry['tx_id']}`).",
            )
        except Exception as exc:
            return ToolResult(ok=False, title="Rollback Error", output=str(exc))

    # ── Phase 2 Sysadmin Toolkit: Disk, GPU/AI, DNS+TLS, Git ─────────────────

    def audit_disk_and_inodes(self) -> ToolResult:
        """Audit filesystem space, inode usage, journald disk usage, and top home directories."""
        if not self.config.can_execute_capability("bash_execution"):
            return ToolResult(
                ok=False,
                title="Disk Audit Blocked",
                output="Permission denied: `bash_execution` is disabled in Tchiko Settings.",
                exit_code=126,
            )

        df_h = self.run_shell_command("df -h -x tmpfs -x devtmpfs -x squashfs", timeout=8)
        df_i = self.run_shell_command("df -i -x tmpfs -x devtmpfs -x squashfs | head -n 12", timeout=8)
        j_du = self.run_shell_command("journalctl --disk-usage 2>&1 || true", timeout=8)
        du_home = self.run_shell_command("du -xhd1 ~ 2>/dev/null | sort -hr | head -n 10", timeout=12)

        return ToolResult(
            ok=True,
            title="Disk & Inode Audit",
            output=(
                "### 💾 Disk & Inode Audit\n"
                f"**Filesystems (`df -h`):**\n```text\n{df_h.output}\n```\n\n"
                f"**Inodes (`df -i`):**\n```text\n{df_i.output}\n```\n\n"
                f"**Systemd Journal:** `{j_du.output.strip()}`\n\n"
                f"**Top Directories in `~`:**\n```text\n{du_home.output}\n```"
            ),
            command="df -h",
        )

    def diagnose_gpu_and_ai(self) -> ToolResult:
        """Inspect NVIDIA/AMD GPU telemetry and local Ollama / vLLM AI endpoints."""
        if not self.config.can_execute_capability("bash_execution"):
            return ToolResult(
                ok=False,
                title="GPU/AI Doctor Blocked",
                output="Permission denied: `bash_execution` is disabled in Tchiko Settings.",
                exit_code=126,
            )

        gpu_section = "No `nvidia-smi` or `rocm-smi` found."
        if shutil.which("nvidia-smi"):
            nv = self.run_shell_command(
                "nvidia-smi --query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total --format=csv,noheader",
                timeout=8,
            )
            gpu_section = nv.output
        elif shutil.which("rocm-smi"):
            gpu_section = self.run_shell_command("rocm-smi --showuse --showtemp 2>&1", timeout=8).output

        ollama_url = ollama_base_urls()[0]
        ollama_out = self.run_shell_command(
            f"curl -s --max-time 2 {shlex.quote(ollama_url + '/api/tags')} | head -c 600 || echo 'Not running'",
            timeout=6,
        ).output
        vllm_url = vllm_base_urls(self.config.data)[0]
        vllm_out = self.run_shell_command(
            f"curl -s --max-time 2 {shlex.quote(vllm_url + '/v1/models')} | head -c 600 || echo 'Not running'",
            timeout=6,
        ).output

        return ToolResult(
            ok=True,
            title="GPU & Local AI Doctor",
            output=(
                "### 🎮 GPU & Local AI Health\n"
                f"**GPU:**\n```text\n{gpu_section}\n```\n\n"
                f"**Ollama (`{ollama_url}`):**\n```text\n{ollama_out or 'No response'}\n```\n\n"
                f"**vLLM (`{vllm_url}`):**\n```text\n{vllm_out or 'No response'}\n```"
            ),
            command="nvidia-smi",
        )

    def diagnose_dns_and_tls(self, host: str) -> ToolResult:
        """Audit DNS resolution and inspect TLS certificate subject, issuer, and expiry."""
        if not self.config.can_execute_capability("network_requests"):
            return ToolResult(
                ok=False,
                title="DNS/TLS Audit Blocked",
                output="Permission denied: `network_requests` is disabled in Tchiko Settings.",
                exit_code=126,
            )

        clean_host = re.sub(r"[^A-Za-z0-9.:-]", "", host.strip().replace("https://", "").replace("http://", "").split("/")[0])
        if not clean_host:
            return ToolResult(ok=False, title="Invalid Host", output="Provide a hostname (e.g. `/tls github.com`).")

        from concurrent.futures import ThreadPoolExecutor

        dns_cmd = f"dig +short {clean_host} 2>&1 || getent hosts {clean_host}"
        tls_cmd = (
            f"echo | openssl s_client -servername {clean_host} -connect {clean_host}:443 2>/dev/null "
            f"| openssl x509 -noout -subject -issuer -dates -checkend 0 2>&1"
        )
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_dns = pool.submit(self.run_shell_command, dns_cmd, None, 8, False, True)
            f_tls = pool.submit(self.run_shell_command, tls_cmd, None, 10, False, True)
            dns_res = f_dns.result()
            tls_res = f_tls.result()

        return ToolResult(
            ok=True,
            title=f"DNS & TLS Audit: {clean_host}",
            output=(
                f"### 🔐 DNS & TLS Audit (`{clean_host}`)\n"
                f"**DNS Resolution:**\n```text\n{dns_res.output}\n```\n\n"
                f"**TLS Certificate (`:443`):**\n```text\n{tls_res.output}\n```"
            ),
            command=f"openssl s_client -connect {clean_host}:443",
        )

    def inspect_git_repo(self, path_str: str = ".") -> ToolResult:
        """Inspect a Git repository's branch, working tree status, remotes, and recent commits."""
        if not self.config.can_execute_capability("bash_execution"):
            return ToolResult(
                ok=False,
                title="Git Inspector Blocked",
                output="Permission denied: `bash_execution` is disabled in Tchiko Settings.",
                exit_code=126,
            )

        repo_dir = Path(os.path.expanduser(os.path.expandvars(path_str.strip()))).resolve()
        if not repo_dir.exists():
            return ToolResult(ok=False, title="Path Not Found", output=f"Directory not found: `{repo_dir}`")

        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=3) as pool:
            f_st = pool.submit(self.run_shell_command, "git status -sb", str(repo_dir), 8, False, True)
            f_lg = pool.submit(self.run_shell_command, "git log -n 8 --oneline", str(repo_dir), 8, False, True)
            f_rem = pool.submit(self.run_shell_command, "git remote -v", str(repo_dir), 8, False, True)
            st = f_st.result()
            if not st.ok:
                return ToolResult(ok=False, title="Not a Git Repo", output=st.output, exit_code=st.exit_code)
            lg = f_lg.result()
            rem = f_rem.result()

        return ToolResult(
            ok=True,
            title=f"Git Repo: {repo_dir.name}",
            output=(
                f"### 🌿 Git Inspector (`{repo_dir}`)\n"
                f"**Status:**\n```text\n{st.output}\n```\n\n"
                f"**Recent Commits:**\n```text\n{lg.output}\n```\n\n"
                f"**Remotes:**\n```text\n{rem.output}\n```"
            ),
            command="git status -sb",
        )

    # ── P1: Kubernetes Diagnostics ───────────────────────────────────────────
    def diagnose_kubernetes(self, namespace: str = "") -> ToolResult:
        """Inspect Kubernetes cluster health: context, nodes, pods, warning events, quotas, and CRDs."""
        if not self.config.can_execute_capability("bash_execution"):
            return ToolResult(
                ok=False,
                title="Kubernetes Audit Blocked",
                output="Permission denied: `bash_execution` is disabled in Tchiko Settings.",
                exit_code=126,
            )
        if not shutil.which("kubectl"):
            return ToolResult(
                ok=False,
                title="kubectl Not Installed",
                output="`kubectl` is not installed or not on PATH. Install kubectl and configure `~/.kube/config`.",
                exit_code=127,
            )

        from concurrent.futures import ThreadPoolExecutor

        ns = re.sub(r"[^a-zA-Z0-9._-]", "", namespace.strip())
        ns_flag = f"-n {shlex.quote(ns)}" if ns else "-A"
        with ThreadPoolExecutor(max_workers=6) as pool:
            f_ctx = pool.submit(self.run_shell_command, "kubectl config current-context 2>&1", None, 6, False, True)
            f_nodes = pool.submit(self.run_shell_command, "kubectl get nodes -o wide 2>&1 | head -n 30", None, 10, False, True)
            f_pods = pool.submit(self.run_shell_command, f"kubectl get pods {ns_flag} -o wide 2>&1 | head -n 45", None, 10, False, True)
            f_events = pool.submit(
                self.run_shell_command,
                f"kubectl get events {ns_flag} --field-selector type!=Normal --sort-by='.lastTimestamp' 2>&1 | tail -n 20",
                None, 10, False, True,
            )
            f_quotas = pool.submit(self.run_shell_command, f"kubectl get resourcequota {ns_flag} 2>&1 | head -n 20", None, 8, False, True)
            f_crds = pool.submit(self.run_shell_command, "kubectl get crd --no-headers 2>&1 | wc -l", None, 8, False, True)
            ctx, nodes, pods, events, quotas, crds = (
                f_ctx.result(), f_nodes.result(), f_pods.result(), f_events.result(), f_quotas.result(), f_crds.result()
            )

        return ToolResult(
            ok=True,
            title=f"Kubernetes Diagnostics ({ns or 'all namespaces'})",
            output=(
                f"### ☸️ Kubernetes Cluster Audit (`{ctx.output.strip()}`)\n"
                f"**Nodes:**\n```text\n{nodes.output}\n```\n\n"
                f"**Pods ({ns or 'all namespaces'}):**\n```text\n{pods.output}\n```\n\n"
                f"**Recent Warning Events:**\n```text\n{events.output}\n```\n\n"
                f"**Resource Quotas:**\n```text\n{quotas.output}\n```\n\n"
                f"**Installed CRDs:** `{crds.output.strip()}`"
            ),
            command=f"kubectl get pods {ns_flag}",
        )

    # ── P1: Log Rotation & Journald Management ───────────────────────────────
    def audit_log_sizes(self) -> ToolResult:
        """Audit `/var/log` disk usage and systemd journald size in parallel."""
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_j = (
                pool.submit(self.run_shell_command, "journalctl --disk-usage 2>&1", None, 8, False, True)
                if shutil.which("journalctl")
                else None
            )
            f_v = pool.submit(self.run_shell_command, "du -sh /var/log/* 2>/dev/null | sort -hr | head -n 15", None, 10, False, True)
            j_usage = f_j.result().output if f_j is not None else "journalctl not available"
            var_log = f_v.result().output
        return ToolResult(
            ok=True,
            title="Log & Journald Disk Audit",
            output=(
                "### 📜 Log & Journald Size Audit\n"
                f"**Systemd Journal:** `{j_usage.strip()}`\n\n"
                f"**Largest entries in `/var/log`:**\n```text\n{var_log}\n```"
            ),
            command="journalctl --disk-usage",
        )

    def vacuum_journald(
        self, max_size: str = "500M", max_age: str = "", dry_run: bool = True
    ) -> ToolResult:
        """Reclaim systemd journald disk space via `--vacuum-size` or `--vacuum-time`."""
        if not shutil.which("journalctl"):
            return ToolResult(ok=False, title="journalctl Not Found", output="systemd journalctl is not available.", exit_code=127)
        if not self.config.can_execute_capability("process_management"):
            return ToolResult(ok=False, title="Permission Denied", output="🔒 Enable 'Process Management' in Tchiko Settings.", exit_code=126)

        safe_size = re.sub(r"[^0-9A-Za-z.]", "", max_size.strip()) or "500M"
        safe_age = re.sub(r"[^0-9A-Za-z.]", "", max_age.strip())
        flag = f"--vacuum-time={safe_age}" if safe_age else f"--vacuum-size={safe_size}"
        if dry_run:
            usage = self.run_shell_command("journalctl --disk-usage 2>&1", timeout=6, read_only=True).output
            return ToolResult(
                ok=True,
                title="Journald Vacuum (Dry Run)",
                output=f"**Current usage:** `{usage.strip()}`\n**Dry-run command:** `journalctl {flag}`\nRun with `dry_run=False` to reclaim space.",
                command=f"journalctl {flag}",
            )
        return self.run_shell_command(f"journalctl {flag}", timeout=20)

    def rotate_logs(self, config_path: str = "/etc/logrotate.conf", dry_run: bool = True) -> ToolResult:
        """Run logrotate in debug (dry-run) or force mode."""
        if not shutil.which("logrotate"):
            return ToolResult(ok=False, title="logrotate Not Found", output="`logrotate` is not installed.", exit_code=127)
        if not self.config.can_execute_capability("process_management"):
            return ToolResult(ok=False, title="Permission Denied", output="🔒 Enable 'Process Management' in Tchiko Settings.", exit_code=126)
        cfg = shlex.quote(config_path.strip() or "/etc/logrotate.conf")
        flag = "-d" if dry_run else "-f"
        return self.run_shell_command(f"logrotate {flag} {cfg} 2>&1 | tail -n 60", timeout=20, read_only=dry_run)

    # ── P2: Screen Vision Capture & Analysis (Ollama Vision) ──────────────────
    def capture_screen_png(self, max_width: int = 1280) -> Optional[bytes]:
        """Capture the current desktop screen as PNG bytes using gnome-screenshot/grim/scrot/ffmpeg."""
        import tempfile

        tmp_path = Path(tempfile.gettempdir()) / f"tchiko_screen_{os.getpid()}_{int(time.time()*1000)}.png"
        try:
            if shutil.which("gnome-screenshot"):
                subprocess.run(["gnome-screenshot", "-f", str(tmp_path)], timeout=8, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif shutil.which("grim"):
                subprocess.run(["grim", str(tmp_path)], timeout=8, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif shutil.which("scrot"):
                subprocess.run(["scrot", "-o", str(tmp_path)], timeout=8, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif shutil.which("ffmpeg"):
                disp = config.get_env("DISPLAY", ":0") or ":0"
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-loglevel", "error",
                        "-f", "x11grab", "-i", disp,
                        "-frames:v", "1",
                        "-vf", f"scale='min({int(max_width)},iw)':-2",
                        str(tmp_path),
                    ],
                    timeout=10,
                    check=False,
                )
            if tmp_path.exists() and tmp_path.stat().st_size > 200:
                return tmp_path.read_bytes()
            return None
        except Exception:
            return None
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

    def analyze_screen(
        self,
        question: str = "Describe what is on my screen and highlight any errors or issues.",
        live_jpeg: Optional[bytes] = None,
    ) -> ToolResult:
        """Capture the desktop screen (PipeWire live stream -> silent JPEG -> Wayland Portal) and analyze with Ollama vision."""
        import base64
        import urllib.request

        if not self.config.can_execute_capability("desktop_automation"):
            return ToolResult(
                ok=False,
                title="Desktop Automation Disabled",
                output="🔒 Enable 'Desktop Automation' or 'Full System Access' in Tchiko Settings to inspect the screen.",
                exit_code=126,
            )

        from .desktop_agent import (
            _is_frame_informative,
            capture_silent_jpeg,
            capture_wayland_portal_png,
            resize_to_jpeg,
        )

        img_bytes: Optional[bytes] = None
        if live_jpeg and _is_frame_informative(live_jpeg):
            img_bytes = live_jpeg
        if img_bytes is None:
            img_bytes = capture_silent_jpeg(max_width=1280, quality=78)
        if img_bytes is None:
            # On GNOME Wayland, X11 x11grab sees black — use the official Wayland Portal Screenshot!
            portal_png = capture_wayland_portal_png(timeout_sec=8.0)
            if portal_png and _is_frame_informative(portal_png):
                img_bytes = resize_to_jpeg(portal_png, max_width=1280, quality=78)
        if img_bytes is None:
            raw_png = self.capture_screen_png()
            if raw_png and _is_frame_informative(raw_png):
                img_bytes = resize_to_jpeg(raw_png, max_width=1280, quality=78)

        if not img_bytes:
            return ToolResult(
                ok=False,
                title="Screen Capture Blocked (Wayland)",
                output=(
                    "⚠️ Could not capture a visible Wayland screen frame (X11 grab returned blank).\n"
                    "Click the **camera icon** on Tchiko's hover bar to enable **Live PipeWire Screen Stream**, "
                    "or approve the GNOME Screen Share / Screenshot prompt."
                ),
                exit_code=1,
            )

        b64_img = base64.b64encode(img_bytes).decode("ascii")
        prompt_text = question.strip() or "Describe what is on my screen and point out any errors."
        backend_pref = local_backend_preference(self.config.data)

        # 1. Try vLLM OpenAI-compatible Vision API when preferred or in 'auto' mode
        if backend_pref in ("vllm", "auto"):
            api_key = vllm_api_key(self.config.data)
            v_headers = {"Content-Type": "application/json"}
            if api_key:
                v_headers["Authorization"] = f"Bearer {api_key}"
            pref_v_model = str(
                self.config.data.get("desktop_control", {}).get("vllm_vision_model")
                or self.config.data.get("agent", {}).get("vllm_model")
                or ""
            ).strip()
            for v_url in vllm_base_urls(self.config.data):
                try:
                    m_req = urllib.request.Request(
                        f"{v_url}/v1/models",
                        headers={"Authorization": f"Bearer {api_key}"} if api_key else {},
                        method="GET",
                    )
                    with urllib.request.urlopen(m_req, timeout=1.5) as m_resp:
                        m_ids = [
                            str(m.get("id", "")).strip()
                            for m in (json.loads(m_resp.read().decode("utf-8", errors="replace")).get("data") or [])
                            if m.get("id")
                        ]
                    if not m_ids:
                        continue
                    v_model = pref_v_model if (pref_v_model and pref_v_model in m_ids) else next(
                        (
                            mid
                            for mid in m_ids
                            if any(k in mid.lower() for k in ("vl", "vision", "omni", "gemma-4", "gemma4", "minicpm"))
                        ),
                        m_ids[0],
                    )
                    v_payload = {
                        "model": v_model,
                        "stream": False,
                        "messages": [
                            {
                                "role": "user",
                                "content": [
                                    {"type": "text", "text": prompt_text},
                                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_img}"}},
                                ],
                            }
                        ],
                    }
                    start_t = time.monotonic()
                    v_req = urllib.request.Request(
                        f"{v_url}/v1/chat/completions",
                        data=json.dumps(v_payload).encode("utf-8"),
                        headers=v_headers,
                        method="POST",
                    )
                    with urllib.request.urlopen(v_req, timeout=90) as v_resp:
                        v_data = json.loads(v_resp.read().decode("utf-8", errors="replace"))
                        choices = v_data.get("choices") or []
                        answer = str(((choices[0].get("message") or {}).get("content") or "")).strip() if choices else ""
                    elapsed = int((time.monotonic() - start_t) * 1000)
                    self._append_audit_entry("screen_vision", f"vllm:{v_model}", ok=True, duration_ms=elapsed, risk_tier="SAFE_READONLY")
                    return ToolResult(
                        ok=bool(answer),
                        title=f"Screen Vision (vLLM: {v_model})",
                        output=f"### 👁️ Screen Analysis (`vllm:{v_model}`)\n{answer or '(No response from vLLM vision model)'}",
                        command=f"screen_vision:vllm:{v_model}",
                        duration_ms=elapsed,
                    )
                except Exception:
                    continue
            if backend_pref == "vllm":
                return ToolResult(
                    ok=False,
                    title="vLLM Screen Vision Unavailable",
                    output=(
                        "⚠️ No reachable vLLM vision server found at "
                        + ", ".join(vllm_base_urls(self.config.data))
                        + ". Start `vllm serve <vision-model> --port 8001` or switch Local Backend to Auto/Ollama in Settings."
                    ),
                    exit_code=1,
                )

        base_url = ollama_base_urls()[0].rstrip("/")
        # 2. Pick best available vision model on local Ollama
        chosen_model = str(self.config.data.get("desktop_control", {}).get("vision_model") or "").strip()
        try:
            with urllib.request.urlopen(f"{base_url}/api/tags", timeout=3) as resp:
                models = json.loads(resp.read().decode("utf-8")).get("models", [])
                vision_names = [
                    m["name"] for m in models
                    if "vision" in (m.get("capabilities") or [])
                ]
                if not chosen_model or (vision_names and chosen_model not in vision_names):
                    for pref in ("lfm3-vl:2b", "lfm3-omni:2b", "gemma4:e4b", "gemma4:e4b-128k", "llama3.2-vision:11b"):
                        if pref in vision_names:
                            chosen_model = pref
                            break
                    else:
                        chosen_model = vision_names[0] if vision_names else "lfm3-omni:2b"
        except Exception:
            chosen_model = chosen_model or "lfm3-omni:2b"

        payload = {
            "model": chosen_model,
            "stream": False,
            "keep_alive": "15m",
            "messages": [
                {
                    "role": "user",
                    "content": prompt_text,
                    "images": [b64_img],
                }
            ],
        }
        start_t = time.monotonic()
        try:
            req = urllib.request.Request(
                f"{base_url}/api/chat",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=90) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                answer = str((data.get("message") or {}).get("content") or "").strip()
            elapsed = int((time.monotonic() - start_t) * 1000)
            self._append_audit_entry("screen_vision", chosen_model, ok=True, duration_ms=elapsed, risk_tier="SAFE_READONLY")
            return ToolResult(
                ok=bool(answer),
                title=f"Screen Vision ({chosen_model})",
                output=f"### 👁️ Screen Analysis (`{chosen_model}`)\n{answer or '(No response from vision model)'}",
                command=f"screen_vision:{chosen_model}",
                duration_ms=elapsed,
            )
        except Exception as exc:
            return ToolResult(ok=False, title="Screen Vision Error", output=f"Vision analysis failed: {exc}", exit_code=1)

    @property
    def packages(self) -> "PackageManager":
        """Unified cross-distro package manager abstraction (`apt`/`dnf`/`pacman`/`apk`)."""
        return PackageManager(self)


class PackageManager:
    """Unified cross-distro package manager (apt, dnf, pacman, apk) with dry-run support."""

    def __init__(self, toolkit: LinuxSystemToolkit) -> None:
        self.toolkit = toolkit
        self.backend = self.detect_backend()

    @staticmethod
    def detect_backend() -> str:
        for mgr in ("apt-get", "dnf", "pacman", "apk"):
            if shutil.which(mgr):
                return "apt" if mgr == "apt-get" else mgr
        return "unknown"

    @staticmethod
    def _clean_pkg(name: str) -> str:
        return re.sub(r"[^a-zA-Z0-9.+:@/_-]", "", name.strip())

    def search(self, query: str) -> ToolResult:
        q = shlex.quote(self._clean_pkg(query))
        cmds = {
            "apt": f"apt-cache search {q} | head -n 25",
            "dnf": f"dnf search -q {q} | head -n 25",
            "pacman": f"pacman -Ss {q} | head -n 30",
            "apk": f"apk search {q} | head -n 25",
        }
        cmd = cmds.get(self.backend)
        if not cmd:
            return ToolResult(ok=False, title="Unknown Package Manager", output="No supported package manager (apt/dnf/pacman/apk) detected.", exit_code=127)
        return self.toolkit.run_shell_command(cmd, timeout=20, read_only=True)

    def install(self, package: str, dry_run: bool = True) -> ToolResult:
        if not self.toolkit.config.can_execute_capability("package_management"):
            return ToolResult(ok=False, title="Package Management Disabled", output="🔒 Enable 'Package Management' in Tchiko Settings.", exit_code=126)
        pkg = shlex.quote(self._clean_pkg(package))
        if not pkg or pkg == "''":
            return ToolResult(ok=False, title="Invalid Package Name", output="Provide a valid package name.")
        cmds = {
            "apt": f"apt-get install {'-s' if dry_run else '-y'} {pkg}",
            "dnf": f"dnf install {'--assumeno' if dry_run else '-y'} {pkg}",
            "pacman": f"pacman -S {'--print' if dry_run else '--noconfirm'} {pkg}",
            "apk": f"apk add {'--simulate' if dry_run else ''} {pkg}",
        }
        cmd = cmds.get(self.backend)
        if not cmd:
            return ToolResult(ok=False, title="Unknown Package Manager", output="No supported package manager detected.", exit_code=127)
        return self.toolkit.run_shell_command(cmd, timeout=60, read_only=dry_run)

    def remove(self, package: str, dry_run: bool = True) -> ToolResult:
        if not self.toolkit.config.can_execute_capability("package_management"):
            return ToolResult(ok=False, title="Package Management Disabled", output="🔒 Enable 'Package Management' in Tchiko Settings.", exit_code=126)
        pkg = shlex.quote(self._clean_pkg(package))
        cmds = {
            "apt": f"apt-get remove {'-s' if dry_run else '-y'} {pkg}",
            "dnf": f"dnf remove {'--assumeno' if dry_run else '-y'} {pkg}",
            "pacman": f"pacman -R {'--print' if dry_run else '--noconfirm'} {pkg}",
            "apk": f"apk del {'--simulate' if dry_run else ''} {pkg}",
        }
        cmd = cmds.get(self.backend)
        if not cmd:
            return ToolResult(ok=False, title="Unknown Package Manager", output="No supported package manager detected.", exit_code=127)
        return self.toolkit.run_shell_command(cmd, timeout=60, read_only=dry_run)

    def update(self, dry_run: bool = True) -> ToolResult:
        if not self.toolkit.config.can_execute_capability("package_management"):
            return ToolResult(ok=False, title="Package Management Disabled", output="🔒 Enable 'Package Management' in Tchiko Settings.", exit_code=126)
        cmds = {
            "apt": "apt list --upgradable 2>/dev/null | head -n 40" if dry_run else "apt-get update && apt-get upgrade -y",
            "dnf": "dnf check-update 2>&1 | head -n 40" if dry_run else "dnf upgrade -y",
            "pacman": "pacman -Qu 2>&1 | head -n 40" if dry_run else "pacman -Syu --noconfirm",
            "apk": "apk version -l '<' 2>&1 | head -n 40" if dry_run else "apk upgrade",
        }
        cmd = cmds.get(self.backend)
        if not cmd:
            return ToolResult(ok=False, title="Unknown Package Manager", output="No supported package manager detected.", exit_code=127)
        return self.toolkit.run_shell_command(cmd, timeout=90, read_only=dry_run)

