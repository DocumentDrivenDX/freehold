#!/bin/sh
set -eu
TASK_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
. "$TASK_ROOT/ops/backend.sh"
ds4_detect_backend
if [ "${FREEHOLD_ENGINE:-}" != ds4 ] && [ "${DS4_BACKEND:-}" = metal ]; then
    exec "$TASK_ROOT/serve-omlx.sh" "$@"
fi
exec "$TASK_ROOT/serve-qwen.sh" "$@"
