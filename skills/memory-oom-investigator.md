---
name: memory-oom-investigator
description: Investigate OOM kills, swap thrashing, and runaway processes on Linux hosts.
triggers: oom, out of memory, swap, killed process, memory leak, high memory, oom-killer
---
# Memory & OOM Investigator Runbook

1. Current pressure: `<bash>free -h; cat /proc/meminfo | head -20</bash>` and load `<bash>uptime</bash>`.
2. Recent OOM events: `<bash>sudo journalctl -k --no-pager -n 30 2>/dev/null | grep -iE 'oom|killed process' || sudo dmesg -T | grep -i oom | tail -15</bash>`.
3. Top consumers: `<bash>ps aux --sort=-%mem | head -15</bash>`; for cgroups use `<containers />` or **systemd-service-doctor** per unit.
4. Swap: if swap is 100% used, identify thrashers before adding swap — fix root cause (DB cache, ML model, leak).
5. Kubernetes OOMKilled pods: use **kubernetes-troubleshoot**; on GPU hosts also run `<gpu />`.
6. Avoid killing `systemd`, database, or init without operator approval; prefer graceful service stop.