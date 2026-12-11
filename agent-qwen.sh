#!/bin/sh
set -eu
TASK_WORKDIR=$(pwd)
TASK_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$TASK_ROOT/ds4"
exec ./ds4-agent -m gguf/Qwen3.8-Flash-Next-Q4.gguf --metal --ctx 131072 \
    --think --temp 1 --top-p 0.95 --min-p 0 --tokens 8192 --chdir "$TASK_WORKDIR" "$@"
