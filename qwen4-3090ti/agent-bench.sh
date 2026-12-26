#!/usr/bin/env bash
case "${1-}" in
  -h|--help)
    cat <<'EOF'
Usage: qwen4-3090ti/agent-bench.sh

Run the club-3090 bench against the running Qwen4 server: thinking off, then
thinking on at effort low. Needs a server started by serve.sh. Full output
goes to qwen4-3090ti/logs/agent-bench.log (override with LOG).
EOF
    exit 0
    ;;
esac
set -uo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/lib.sh"
LOG="${LOG:-$HERE/logs/agent-bench.log}"
ensure_checkout
cd "$QWEN4_ROOT"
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