---
name: systemd-service-doctor
description: Diagnose failed, restarting, or masked systemd units and dependency ordering.
triggers: systemd, systemctl, failed, restart loop, unit, service not starting, masked
---
# systemd Service Doctor Runbook

1. List failed units: `<bash>systemctl --failed --no-pager</bash>`.
2. Inspect the target unit: `<systemd unit="<name>" lines="60" />` (logs + status excerpt).
3. Validate unit file syntax and overrides with `<view_file path="/etc/systemd/system/<name>.service" start="1" end="80" />` when present.
4. Check ordering and sockets: `<bash>systemctl list-dependencies <name> --no-pager | head -40</bash>`.
5. After config edits: `daemon-reload` then `restart` — never `kill -9` the main process without understanding children.
6. If port bind errors appear, cross-check `<network_audit />` and the disk-space runbook for full `/var`.