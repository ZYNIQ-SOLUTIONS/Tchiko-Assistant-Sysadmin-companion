---
name: network-connectivity-debug
description: Trace DNS, routing, firewall, and listening-socket failures for services.
triggers: connection refused, timeout, ping, firewall, ufw, port, cannot connect, dns, unreachable
---
# Network Connectivity Debug Runbook

1. Baseline listeners and routes: `<network_audit />`.
2. Targeted probe (replace host/port): `<bash>nc -zv <host> <port> 2>&1; curl -sS -o /dev/null -w '%{http_code}' --connect-timeout 5 http://<host>:<port>/ || true</bash>`.
3. DNS: `<bash>getent hosts <hostname>; dig +short <hostname> 2>/dev/null || true</bash>`.
4. Local firewall (read before change): `<bash>sudo ufw status verbose 2>/dev/null; sudo iptables -S 2>/dev/null | head -30</bash>`.
5. **502/504 behind proxy**: use **nginx-tls-audit** upstream checks; verify backend health separately from edge TLS.
6. Document which hop failed (client DNS → route → firewall → listener → app) before opening ports or editing rules.