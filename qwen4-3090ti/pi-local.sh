#!/usr/bin/env bash
set -euo pipefail
case "${1-}" in
  -h|--help)
    if [ "$#" -eq 1 ]; then
      cat <<'EOF'
Usage: qwen4-3090ti/pi-local.sh [PI_OPTIONS...]

Run pi against the local club/qwen4-35b-a3b model with thinking pinned to
low. Start the server with qwen4-3090ti/serve.sh first. Other options go to
pi; this help prints only when --help is the sole argument, and
'pi-local.sh --help --other' reaches pi.
EOF
      exit 0
    fi
    ;;
esac
exec pi --model club/qwen4-35b-a3b --thinking low "$@"