#!/usr/bin/env bash
# Tchiko release verification orchestrator.
# S01 skeleton: compileall, ruff, unittest (xvfb when available).
# S13 extends: self-test, RC health, Node E2EE, Playwright, landing — plus two consecutive full runs.
#
# Skip conditions (documented; full gates in later slices):
# - tests/test_remote_e2e.py JS channel cases skip when `node` is not on PATH (see setUp/skipTest).
# - tests/rc/*.mjs are invoked from Python only when Node is present; CI uses Node 22 (.github/workflows/ci.yml).
# - This script does not invoke Node directly until S06/S13 wire RC crypto/browser stages.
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

run_unit_gate
run_maintainer_self_test
echo "e2e_verify: unit/lint + maintainer self-test OK (extended stages wired in S13)"