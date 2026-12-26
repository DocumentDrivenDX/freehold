#!/bin/sh
set -eu
TASK_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
. "$TASK_ROOT/ops/backend.sh"
. "$TASK_ROOT/ops/gate.sh"
ds4_detect_backend
GGUF=gguf/GLM-5.3-Flash-Q2.gguf
ds4_weight_gate serve-glm "$GGUF" benchmarks/model.json "$@"
cd "$TASK_ROOT/ds4"
exec ./ds4-server -m "$GGUF" "$DS4_GPU_FLAG" --ctx 32768 \
    --host 127.0.0.1 --port 18000 \
    --kv-disk-dir "$TASK_ROOT/.cache/kv-glm53" --kv-disk-space-mb 8192 "$@"
