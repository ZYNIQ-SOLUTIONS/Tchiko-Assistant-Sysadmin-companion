---
name: redis-doctor
description: Diagnose Redis connectivity, memory limits, persistence, and replication lag.
triggers: redis, redis-cli, cache, connection refused 6379, sentinel, key eviction
---
# Redis Doctor Runbook

1. Process and unit: `<systemd unit="redis" lines="40" />` or `redis-server` variant for the distro.
2. Live ping and info (local): `<bash>redis-cli ping 2>/dev/null; redis-cli info memory 2>/dev/null | head -25</bash>`.
3. Maxmemory/eviction: check `used_memory_human` vs `maxmemory` — OOM loops often need policy (`volatile-lru`, etc.) not blind restart.
4. Persistence pain: RDB/AOF on full disk ties to `<disk />`; avoid `FLUSHALL` without explicit approval.
5. Replication: `<bash>redis-cli info replication 2>/dev/null | head -20</bash>` for role, lag, and disconnected replicas.
6. Sentinel/cluster issues: verify ports with `<network_audit />` before rewriting configs.