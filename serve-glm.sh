#!/bin/sh
set -eu
TASK_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$TASK_ROOT/ds4"
exec ./ds4-server -m gguf/GLM-5.3-Flash-Q2.gguf --metal --ctx 32768 \
    --kv-disk-dir "$TASK_ROOT/.cache/kv-glm53" --kv-disk-space-mb 8192 "$@"
