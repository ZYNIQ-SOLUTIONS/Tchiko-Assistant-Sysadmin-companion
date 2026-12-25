---
name: journal-log-triage
description: Rotate, vacuum, and search systemd journals and classic log files without losing audit evidence.
triggers: journalctl, logs, logrotate, rotate, vacuum, rsyslog, disk full logs
---
# Journal & Log Triage Runbook

1. Disk impact: `<disk />` — if `/var/log` or journal is huge, correlate with **disk-space-emergency**.
2. Journal health: `<bash>journalctl --disk-usage; journalctl -p err..alert -n 40 --no-pager</bash>`.
3. Service-scoped tail: `<systemd unit="<unit>" lines="80" />` instead of dumping entire journals.
4. Maintenance (mutating — confirm retention policy):
   - `<logs action="vacuum" />` or time/size limits via `journalctl --vacuum-*`.
   - `<logs action="rotate" />` when logrotate configs are in scope.
5. Security review: `<logs action="audit" />` for SSH/sudo anomalies before clearing evidence.
6. Never delete logs under active incident response without noting time range and copying excerpts.