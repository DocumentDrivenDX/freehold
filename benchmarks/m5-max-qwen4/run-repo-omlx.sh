#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
cd "$ROOT"
H=benchmarks/m5-max-qwen4
variant=$1
mode=$2
shift 2
$H/omlx-serve.sh "$variant" "$mode" cache 3
for r in "$@"; do
    python3 $H/agent_eval.py run --label "omlx-$variant-$mode-pi-r$r" --engine omlx \
        --model-id "Qwen4-35B-A3B-$variant-mtp"
done
