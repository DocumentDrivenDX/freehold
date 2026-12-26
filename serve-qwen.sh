#!/bin/sh
set -eu
TASK_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
. "$TASK_ROOT/ops/backend.sh"
. "$TASK_ROOT/ops/gate.sh"
ds4_detect_backend
GGUF=gguf/Qwen3.8-Flash-Next-Q4.gguf
ds4_weight_gate serve-qwen "$GGUF" benchmarks/qwen-model.json "$@"
cd "$TASK_ROOT/ds4"
exec ./ds4-server -m "$GGUF" "$DS4_GPU_FLAG" --ctx 131072 \
    --host 127.0.0.1 --port 18000 --tokens 8192 \
    --kv-disk-dir "$TASK_ROOT/.cache/kv-qwen38" --kv-disk-space-mb 8192 "$@"
