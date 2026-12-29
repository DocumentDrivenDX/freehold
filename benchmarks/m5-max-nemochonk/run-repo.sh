#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
cd "$ROOT"
export GUARD_GB=${GUARD_GB:-96} HOT_CACHE=8GB
benchmarks/m5-max-nemochonk/omlx-serve.sh mtp cache 3
for r in "$@"; do
    python3 benchmarks/m5-max-qwen4/agent_eval.py run --label "nemochonk-omlx-pi-r$r" --engine omlx \
        --model-id NemoChonk-Nano-95B-A7B-Preview-oQ4e-mtp
done
