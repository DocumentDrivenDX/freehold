#!/usr/bin/env bash
# Canonical club-3090 bench of the running Qwen4 server, thinking off first,
# then thinking on at effort low (the agent setting). Full output stays in the
# log next to this script's directory. Requires a running server from
# start-qwen4.sh and the club-3090 checkout named by CLUB_ROOT.
set -uo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
CLUB_ROOT="${CLUB_ROOT:?set CLUB_ROOT to your club-3090 checkout}"
LOG="${LOG:-$HERE/logs/agent-bench.log}"
cd "$CLUB_ROOT"
export URL=http://127.0.0.1:8232
export MODEL=qwen4-35b-a3b
export CONTAINER=qengine-qwen4-35b-a3b-single
export PYTHONUNBUFFERED=1
: >"$LOG"
run() {
  local name="$1"
  shift
  echo "=== $name $(date -Is) ===" >>"$LOG"
  if stdbuf -oL -eL timeout 2700 "$@" >>"$LOG" 2>&1; then
    echo "${name}_exit 0" >>"$LOG"
  else
    echo "${name}_exit $?" >>"$LOG"
  fi
}
run off bash scripts/bench.sh
run on env ENABLE_THINKING=1 VERIFY_THINK_ON='{"enable_thinking": true, "reasoning_effort": "low"}' bash scripts/bench.sh
if grep -q '^off_exit 0$' "$LOG" && grep -q '^on_exit 0$' "$LOG"; then
  echo "DONE: $LOG"
  exit 0
fi
echo "FAILED: $LOG"
exit 1