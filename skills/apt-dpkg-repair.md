---
name: apt-dpkg-repair
description: Recover broken apt/dpkg states, held packages, and interrupted upgrades on Debian-family systems.
triggers: apt, apt-get, dpkg, broken packages, held packages, package manager, unmet dependencies
---
# APT & dpkg Repair Runbook

1. Read last errors: `<bash>sudo tail -50 /var/log/apt/history.log 2>/dev/null; sudo tail -30 /var/log/dpkg.log 2>/dev/null</bash>`.
2. Standard repair sequence (one step at a time, capture output):
   - `<bash>sudo dpkg --configure -a</bash>`
   - `<bash>sudo apt-get -f install -y</bash>`
3. Stuck locks: identify holder `<bash>sudo lsof /var/lib/dpkg/lock-frontend /var/lib/apt/lists/lock 2>/dev/null</bash>` — never remove locks while another apt is running.
4. Held packages: `<bash>apt-mark showhold</bash>` before mass upgrades.
5. Search replacements: `<pkg action="search" name="<pattern>" />`; install only after operator confirms package names.
6. On production servers, snapshot or note `<git path="." />` for config repos before large dist-upgrades.