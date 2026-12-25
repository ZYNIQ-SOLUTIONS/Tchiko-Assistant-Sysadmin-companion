---
name: docker-container-doctor
description: Debug exited containers, compose stacks, volume mounts, and bridge networking.
triggers: docker, container, compose, podman, exited, docker-compose, volume mount
---
# Docker & Container Doctor Runbook

1. Inventory: `<containers />` (running, stopped, images, compose projects when available).
2. Inspect a failing container: `<bash>docker logs --tail 80 <container> 2>&1</bash>` and `<bash>docker inspect <container> --format '{{.State.ExitCode}} {{.State.Error}}'</bash>`.
3. Publish/bind issues: map host ports with `<network_audit />`; confirm nothing else holds the port (`ss -tulnp`).
4. Volume permission errors: check UID/GID in image vs host path with `<view_file>` on the mount source when safe.
5. Compose: restart single service before full `down -v` (data loss). Image pull/auth failures — verify registry creds outside chat.
6. GPU workloads: cross-link **gpu-cuda-doctor** and verify `nvidia-container-toolkit` when devices are missing.