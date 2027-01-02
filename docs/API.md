# Tchiko Assistant — Python API Reference

## `tchiko.env_store`
- `EnvStore(directory)` — SQLite store at `environment.sqlite`. Tokens and API keys are encrypted with AES-256-GCM. Lookups do not create a missing config directory. Unknown field names are rejected.
- `stored_or_env(name)` — Stored value, then the matching process environment variable. An empty stored value does not hide the environment fallback. Does not log secrets.
- `gemini_api_key()` / `gemini_base_url()` — Gemini credentials and host used by chat and Gemini speech. A Gemini host must be HTTPS, or HTTP on loopback. A host with no scheme is treated as HTTPS, or as HTTP on loopback. Chat sends the key in a request header, not the URL.

## `tchiko.config_manager`
- `ConfigManager(config_path=CONFIG_PATH)`: Thread-safe loader/saver with atomic replacement, schema validation (`validate_config()`), and version migration (`migrate_config()`).
- `ConfigManager.classify_command(command) -> (tier, reason)`: Classifies shell commands into `SAFE_READONLY`, `MUTATING_LOCAL`, or `PRIVILEGED_DESTRUCTIVE`. Segments are split on `&&`, `||`, `;`, `|`, `|&`, `&`, and newlines. Argument-sensitive diagnostics (`ip`, `date`, `hostname`, `journalctl`, `find`, `git branch`) stay `SAFE_READONLY` only for recognized read-only forms.
- `ConfigManager.is_command_allowed(command) -> (allowed, reason)`: Enforces hardcoded catastrophic regex guards, regex/normalized denylist, allowlist, strict read-only mode, and capability toggles.
- `ConfigManager.is_path_allowed(path_str, write=False) -> (allowed, reason)`: Prevents path traversal outside workspace when `non_workspace_file_access == "deny"`, blocks writes to protected system paths, and enforces read-only mode.

## `tchiko.system_tools`
- `redact_secrets(text) -> str`: Redacts API keys, bearer tokens, standalone JWTs, private key PEM blocks, passwords, and basic-auth URL credentials.
- `LinuxSystemToolkit(config, audit_log_path=None)`:
  - `run_shell_command(command, cwd=None, timeout=30, bypass_check=False, read_only=False, redact=True)` — Executes shell commands with optional `bwrap`/`firejail` sandboxing, Linux `PR_SET_NO_NEW_PRIVS`, secret redaction, and append-only audit logging (`config/audit_log.jsonl`).
  - `get_audit_log(limit=25)` — Returns formatted recent audit log entries.
  - `diagnose_kubernetes(namespace="")` — Audits cluster context, nodes, pods, warning events, quotas, and CRDs.
  - `audit_log_sizes()`, `vacuum_journald(max_size="500M", max_age="", dry_run=True)`, `rotate_logs(config_path="/etc/logrotate.conf", dry_run=True)` — Log & journald disk hygiene.
  - `packages -> PackageManager` — Unified cross-distro package manager (`apt`, `dnf`, `pacman`, `apk`) with `search()`, `install(dry_run=True)`, `remove(dry_run=True)`, and `update(dry_run=True)`.

## `tchiko.watchdog`
- `SystemWatchdog(toolkit, on_anomaly, ...)`: Periodic + real-time `journalctl -f -p err..emerg -o json` anomaly detector monitoring RAM, disk, inodes, defunct/zombie processes, failed systemd units, and optional TLS expiry.

## `tchiko.remote.server` & `tchiko.remote.service`
- `ensure_tls_cert(cert_dir, extra_ips=None, custom_cert=None, custom_key=None)` & `provision_acme_cert(domain, email)` — Custom/Let's Encrypt and self-signed TLS management.
- `RemoteControlService.revoke_pairing_session()` & `compute_device_fingerprint(device_name, peer_pubkey_hex)` — Session revocation, device fingerprinting, and per-IP pairing rate limiting.

## `tchiko.noca_live`
- `noca_experiment_enabled()` — True when Settings `live_mode.command_path` is `noca` or `TCHIKO_LIVE_NOCA` is set.
- `probe_noca_runtime()` — Reports whether documented `noca` commands can run. Does not start a task.
- `try_noca_live_command(query, should_continue=None)` — Starts a documented `noca task start` only when the flag and runtime are ready. Returns `handled=False` when start itself fails. After start succeeds, later CLI errors, timeouts, approval waits, and superseded turns stay `handled=True` so the same transcript is not run again.

## `tchiko.gemini_speech`
- `gemini_speech_enabled()` — True when Settings `voice.speech_path` is `gemini` or `TCHIKO_LIVE_GEMINI_SPEECH` is set.
- `transcribe_wav(wav_bytes)` / `synthesize_wav(text)` — Call Gemini Interactions (`POST /v1beta/interactions`) only when the flag is on and a Gemini API key is available from the encrypted environment store or `GEMINI_API_KEY`.

## `tchiko.live_monitor`
- `probe_live_requirements(config_data=None, runtime=None)` — Returns the Live Mode requirement rows shown in the Chat monitor.
- `record_live_step(kind, text)` — Appends one Live Mode step to the process-wide log.

## Supervised RBAC & approvals (release v2.0.x)

When `permissions.tool_execution_policy` is `request-review` (default in tracked `config/settings.json`):

- **SAFE_READONLY** shell commands (for example `echo`, read-only `systemctl status`) run without an approval prompt.
- **Mutating** commands (`touch`, `mkdir`, destructive tiers, non–read-only experiences) require an approval handler. Desktop GTK and Tchiko RC wire `on_approval_needed`; headless callers without a handler receive **blocked** results (exit code `126`) and an append-only `bash_blocked` audit line in `config/audit_log.jsonl`.
- **Tchiko RC:** pairing clients receive `approval_needed` WebSocket frames with an `id`; approve or deny via `approval_response` (`type`, `id`, `approved`). The Node harness in `tests/rc/e2e_channel.test.mjs` covers the full approve/deny path.
- **Operator smoke:** `/sysinfo` is read-only and does not require approval; `/run touch /tmp/example` prompts on desktop or RC until approved.
