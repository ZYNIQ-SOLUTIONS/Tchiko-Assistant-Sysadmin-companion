---
name: ssh-auth-recovery
description: Fix SSH Permission denied, host key changes, and authorized_keys layout safely.
triggers: ssh, permission denied, authorized_keys, host key, pubkey, sshd, connection reset
---
# SSH Authentication Recovery Runbook

1. On the **client**, verbose test: `<bash>ssh -vvv -o BatchMode=yes user@host exit 2>&1 | tail -40</bash>` (redact secrets in summaries).
2. On the **server** (local or via existing session): `<systemd unit="ssh" lines="40" />` or `sshd` unit name for the distro.
3. Permissions (common failures):
   - `~/.ssh` → `700`, `authorized_keys` → `600`, home not group-writable.
   - Server: `/etc/ssh/sshd_config` — `PubkeyAuthentication yes`, correct `AuthorizedKeysFile`.
4. Host key changed: compare fingerprints before blindly editing `known_hosts`; use `ssh-keygen -R host` only when intentional rotation is confirmed.
5. Never disable `PasswordAuthentication` or paste private keys into chat; use `<view_file>` on **public** keys only.
6. Firewall blocks: see **network-connectivity-debug** if TCP/22 never reaches sshd.