#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
cd "$ROOT"
H=benchmarks/m5-max-nemochonk
Q=benchmarks/m5-max-qwen4
NAME=NemoChonk-Nano-95B-A7B-Preview-oQ4e-mtp
KEY=${FREEHOLD_OMLX_API_KEY:-freehold-local}
for mode in mtp plain; do
    $H/omlx-serve.sh "$mode" nocache
    python3 $Q/sweep.py --model "$NAME" --label "nemochonk-$mode" \
        --pid-file logs/m5max/omlx-nemo.pid --key "$KEY" \
        --contexts "${CONTEXTS:-512,8192,32768,131072}" \
        --extra '{"reasoning_effort":"low"}' \
        --out "$H/results/omlx-nemochonk-$mode.json"
done
