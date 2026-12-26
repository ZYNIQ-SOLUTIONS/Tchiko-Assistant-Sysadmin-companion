#!/usr/bin/env bash
# =============================================================================
# e2e_stop_hook.sh — Antigravity `Stop` lifecycle hook (installed by /bootstrap-e2e)
#
# Contract (see agy-customizations docs/hooks.md, "Stop Contract"):
#   stdin : JSON  { executionNum, terminationReason, workspacePaths, [cwd], ... }
#   stdout: JSON  {}                                   -> allow the agent to stop
#                 {"decision":"continue","reason":...} -> block stop, re-enter loop
#   exit  : ALWAYS 0 (a non-zero exit must never wedge the agent loop)
#
# Behaviour:
#   * Stops safely (emits {}) on USER_CANCELED, ERROR, budget/limit reasons,
#     or once executionNum > MAX_RETRIES (default 6).
#   * Otherwise runs <project>/scripts/e2e_verify.sh. On failure emits
#     decision=continue with the last 80 lines of output as the reason.
#
# Escape hatches:
#   E2E_STOP_HOOK_DISABLE=1  or  touch .agents/e2e_stop_hook.disabled
# Test overrides (used by the dry-run):
#   E2E_VERIFY_SCRIPT=<path>   E2E_MAX_RETRIES=<n>   E2E_HOOK_TIMEOUT=<sec>
# =============================================================================
set -uo pipefail

MAX_RETRIES="${E2E_MAX_RETRIES:-6}"
TAIL_LINES=80
# Keep this a bit below the `timeout` in .agents/hooks.json so the hook can
# still print JSON instead of being killed by the agent.
HOOK_TIMEOUT="${E2E_HOOK_TIMEOUT:-1740}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AGENTS_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
DEFAULT_ROOT="$(cd "$AGENTS_DIR/.." && pwd)"

EMITTED=0
emit_raw() { printf '%s\n' "$1"; EMITTED=1; }
allow_stop() { emit_raw '{}'; exit 0; }
log() { printf '[e2e_stop_hook] %s\n' "$*" >&2; }
# Safety net: whatever happens, stdout ends up with valid JSON and exit 0.
trap '[[ $EMITTED == 1 ]] || printf "{}\n"; exit 0' EXIT

emit_continue() {
  local reason="$1"
  if command -v jq >/dev/null 2>&1; then
    emit_raw "$(jq -cn --arg r "$reason" '{decision:"continue", reason:$r}')"
  elif command -v python3 >/dev/null 2>&1; then
    emit_raw "$(python3 -c 'import json,sys; print(json.dumps({"decision":"continue","reason":sys.argv[1]}))' "$reason")"
  else
    log "neither jq nor python3 available; cannot encode JSON safely -> allowing stop"
    allow_stop
  fi
}

# ---------------------------------------------------------------------------
# 1. Parse stdin (cwd, executionNum, terminationReason)
#    Fields are joined with \x1f (non-whitespace) so empty values survive `read`.
# ---------------------------------------------------------------------------
INPUT="$(cat 2>/dev/null || true)"
[[ -n "$INPUT" ]] || INPUT='{}'

parse_input() {
  if command -v jq >/dev/null 2>&1; then
    printf '%s' "$INPUT" | jq -r '
      [ (.cwd // (.workspacePaths // [])[0] // ""),
        ((.executionNum // 0) | tostring),
        (.terminationReason // "") ] | join("\u001f")' 2>/dev/null
  elif command -v python3 >/dev/null 2>&1; then
    printf '%s' "$INPUT" | python3 -c '
import json, sys
try:
    d = json.loads(sys.stdin.read() or "{}")
    if not isinstance(d, dict): d = {}
except Exception:
    d = {}
ws = d.get("workspacePaths") or [""]
print("\x1f".join([str(d.get("cwd") or ws[0] or ""),
                   str(d.get("executionNum") or 0),
                   str(d.get("terminationReason") or "")]))' 2>/dev/null
  fi
}

CWD="" EXEC_NUM="0" REASON=""
IFS=$'\x1f' read -r CWD EXEC_NUM REASON < <(parse_input) || true
REASON="${REASON#EXECUTOR_TERMINATION_REASON_}"
[[ "$EXEC_NUM" =~ ^[0-9]+$ ]] || EXEC_NUM=0
log "cwd='${CWD}' executionNum=${EXEC_NUM} terminationReason='${REASON}'"

# ---------------------------------------------------------------------------
# 2. Safe-stop conditions
# ---------------------------------------------------------------------------
if [[ "${E2E_STOP_HOOK_DISABLE:-0}" == "1" || -f "$AGENTS_DIR/e2e_stop_hook.disabled" ]]; then
  log "hook disabled -> allowing stop"; allow_stop
fi

case "$REASON" in
  USER_CANCELED|ERROR|MAX_INVOCATIONS|MAX_FORCED_INVOCATIONS|MAX_TOKEN_BUDGET_EXCEEDED)
    log "terminationReason=$REASON -> allowing stop"; allow_stop ;;
esac

if (( EXEC_NUM > MAX_RETRIES )); then
  log "executionNum=$EXEC_NUM exceeds MAX_RETRIES=$MAX_RETRIES -> allowing stop (needs human attention)"
  allow_stop
fi

# ---------------------------------------------------------------------------
# 3. Resolve project root: cwd -> git root of cwd -> hook's own project
# ---------------------------------------------------------------------------
ROOT=""
for cand in "$CWD" "$( [[ -d "$CWD" ]] && git -C "$CWD" rev-parse --show-toplevel 2>/dev/null )" "$DEFAULT_ROOT"; do
  if [[ -n "$cand" && -x "$cand/scripts/e2e_verify.sh" ]]; then ROOT="$cand"; break; fi
done
VERIFY="${E2E_VERIFY_SCRIPT:-${ROOT:+$ROOT/scripts/e2e_verify.sh}}"
[[ -n "$ROOT" ]] || ROOT="$DEFAULT_ROOT"

if [[ -z "$VERIFY" || ! -x "$VERIFY" ]]; then
  log "no executable scripts/e2e_verify.sh found -> allowing stop"; allow_stop
fi

# ---------------------------------------------------------------------------
# 4. Run verification
# ---------------------------------------------------------------------------
LOG_DIR="$AGENTS_DIR/logs"
mkdir -p "$LOG_DIR" 2>/dev/null || LOG_DIR="$(mktemp -d)"
LOG_FILE="$LOG_DIR/e2e_stop_hook_last.log"

log "running $VERIFY (attempt $EXEC_NUM/$MAX_RETRIES, log: $LOG_FILE)"
if command -v timeout >/dev/null 2>&1; then
  ( cd "$ROOT" && timeout --kill-after=15 "$HOOK_TIMEOUT" "$VERIFY" ) >"$LOG_FILE" 2>&1 </dev/null
else
  ( cd "$ROOT" && "$VERIFY" ) >"$LOG_FILE" 2>&1 </dev/null
fi
RC=$?

if (( RC == 0 )); then
  log "e2e_verify.sh passed -> allowing stop"; allow_stop
fi

[[ $RC -eq 124 || $RC -eq 137 ]] && echo "[e2e_stop_hook] e2e_verify.sh TIMED OUT after ${HOOK_TIMEOUT}s" >>"$LOG_FILE"

# Strip ANSI colour codes / carriage returns so the reason is readable.
TAIL="$(tail -n "$TAIL_LINES" "$LOG_FILE" | sed -e 's/\x1b\[[0-9;?]*[A-Za-z]//g' -e 's/\r$//')"

emit_continue "e2e_verify.sh FAILED (exit $RC, attempt $EXEC_NUM/$MAX_RETRIES). Fix the ROOT CAUSE in product code; do NOT delete/weaken assertions, skip tests, or add sleep() hacks (see AGENTS.md). Full log: $LOG_FILE
----- last $TAIL_LINES lines -----
$TAIL"
exit 0
