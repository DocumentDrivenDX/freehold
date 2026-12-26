#!/bin/sh
set -eu
TASK_WORKDIR=$(pwd)
TASK_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
. "$TASK_ROOT/ops/backend.sh"
. "$TASK_ROOT/ops/gate.sh"
ds4_detect_backend
GGUF=gguf/Qwen3.8-Flash-Next-Q4.gguf
ds4_weight_gate local-code "$GGUF" benchmarks/qwen-model.json "$@"
cd "$TASK_ROOT/ds4"
exec ./ds4-agent -m "$GGUF" "$DS4_GPU_FLAG" --ctx 131072 \
    --think --temp 1 --top-p 0.95 --min-p 0 --tokens 8192 --chdir "$TASK_WORKDIR" "$@"
