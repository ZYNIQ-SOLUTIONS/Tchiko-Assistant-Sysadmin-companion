#!/usr/bin/env bash
# Tchiko release verification orchestrator.
# S13 extends with Playwright, landing, and two consecutive full runs.
#
# Skip conditions:
# - Node RC crypto/browser: tests skip when `node` absent; wire full stages in S06/S11/S13.
# - ALLOW_SKIP_LINT=1 when ruff not installed (local dev only).
# - ALLOW_SKIP_DESKTOP_SMOKE=1 when xvfb-run missing (not for CI).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

XVFBRUN=()
if command -v xvfb-run >/dev/null 2>&1; then
  XVFBRUN=(xvfb-run -a)
fi

run_ruff() {
  if command -v ruff >/dev/null 2>&1; then
    ruff check main.py tchiko tests benchmarks
    return
  fi
  if python3 -m ruff --version >/dev/null 2>&1; then
    python3 -m ruff check main.py tchiko tests benchmarks
    return
  fi
  if [[ "${ALLOW_SKIP_LINT:-}" == "1" ]]; then
    echo "WARN: ruff not installed — skipping lint (ALLOW_SKIP_LINT=1)"
    return
  fi
  echo "ERROR: ruff not installed — install ruff==0.17.6 or set ALLOW_SKIP_LINT=1 to skip lint"
  exit 1
}

run_unit_gate() {
  echo "== compileall =="
  python3 -m compileall -q main.py tchiko tests benchmarks
  echo "== ruff =="
  run_ruff
  echo "== unittest =="
  if ((${#XVFBRUN[@]})); then
    "${XVFBRUN[@]}" python3 -m unittest discover -s tests -v
  else
    echo "WARN: xvfb-run missing — running unittest without display (GTK tests may skip/fail)"
    python3 -m unittest discover -s tests -v
  fi
}

run_maintainer_self_test() {
  echo "== maintainer self-test (main.py --self-test) =="
  if ((${#XVFBRUN[@]})); then
    "${XVFBRUN[@]}" python3 main.py --self-test
  else
    echo "WARN: xvfb-run missing — running self-test without virtual display"
    python3 main.py --self-test
  fi
}

run_desktop_smoke() {
  echo "== desktop GTK smoke (main.py --smoke-desktop, bounded 45s) =="
  if ((${#XVFBRUN[@]} == 0)); then
    if [[ "${ALLOW_SKIP_DESKTOP_SMOKE:-}" == "1" ]]; then
      echo "WARN: xvfb-run missing — skipping desktop smoke (ALLOW_SKIP_DESKTOP_SMOKE=1)"
      return
    fi
    echo "ERROR: xvfb-run required for desktop GTK smoke"
    exit 1
  fi
  timeout 45 "${XVFBRUN[@]}" python3 main.py --smoke-desktop
}

run_rc_health_smoke() {
  echo "== RC health & security headers =="
  local port="${TCHIKO_E2E_RC_PORT:-38765}"
  python3 main.py --remote --rc-port "$port" --rc-no-tls &
  local pid=$!
  cleanup_rc() {
    kill "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
  }
  trap cleanup_rc EXIT
  local ready=0
  for _ in $(seq 1 50); do
    if curl -sf "http://127.0.0.1:${port}/health" >/dev/null; then
      ready=1
      break
    fi
    sleep 0.2
  done
  if [[ "$ready" != 1 ]]; then
    echo "ERROR: RC /health did not become ready on port ${port}"
    exit 1
  fi
  body="$(curl -sf "http://127.0.0.1:${port}/health")"
  echo "$body" | grep -q '"ok":true' || {
    echo "ERROR: unexpected /health body: $body"
    exit 1
  }
  headers="$(curl -sfI "http://127.0.0.1:${port}/health")"
  echo "$headers" | grep -qi 'x-frame-options: DENY' || {
    echo "ERROR: missing X-Frame-Options on /health"
    exit 1
  }
  echo "$headers" | grep -qi 'x-content-type-options: nosniff' || {
    echo "ERROR: missing X-Content-Type-Options on /health"
    exit 1
  }
  echo "$headers" | grep -qi 'content-security-policy:' || {
    echo "ERROR: missing CSP on /health"
    exit 1
  }
  trap - EXIT
  cleanup_rc
}

run_rc_node_e2e() {
  echo "== RC E2EE Node channel E2E =="
  if ! command -v node >/dev/null 2>&1; then
    echo "WARN: node not on PATH — skipping tests.test_remote_e2e JS harness (CI uses Node 22)"
    return
  fi
  python3 -m unittest tests.test_remote_e2e -v
}

run_unit_gate
run_maintainer_self_test
run_desktop_smoke
run_rc_health_smoke
run_rc_node_e2e
echo "e2e_verify: unit/lint, self-test, desktop, RC health, Node E2E OK (S13 adds double-run + browser)"