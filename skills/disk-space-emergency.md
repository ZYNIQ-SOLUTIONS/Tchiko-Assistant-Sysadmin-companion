---
name: disk-space-emergency
description: Free space fast when disks or inodes are full without breaking running services.
triggers: disk full, no space left, df, inode, disk space, bloat, var log
---
# Disk Space Emergency Runbook

1. Snapshot pressure with `<disk />` — note mount points at ≥90% and inode exhaustion (`IUse%`).
2. Find heavy directories (read-only): `<bash>sudo du -xh --max-depth=2 /var /home /tmp 2>/dev/null | sort -hr | head -25</bash>`.
3. Common safe wins (confirm before delete):
   - Stale journals: `<logs action="vacuum" />` or `journalctl --vacuum-time=7d` only after checking retention needs.
   - Old kernels (Debian/Ubuntu): `apt autoremove --purge` after `<pkg action="search" name="linux-image" />` sanity check.
   - Docker: `<containers />` then prune only unused images/volumes the operator approves.
4. Never `rm -rf` on `/`, `/usr`, or unknown paths — prefer truncating known log files (`: > /path/to/log`) only when the owning service is identified.
5. Re-check with `<disk />` before declaring resolved.