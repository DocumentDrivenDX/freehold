#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
cd "$ROOT"
H=benchmarks/m5-max-qwen4
for variant in "$@"; do
    for mode in mtp plain; do
        $H/omlx-serve.sh "$variant" "$mode" nocache
        python3 $H/sweep.py --model "Qwen4-35B-A3B-$variant-mtp" --label "omlx-$variant-$mode" \
            --pid-file logs/m5max/omlx.pid --key "$FREEHOLD_OMLX_API_KEY" \
            --extra '{"chat_template_kwargs":{"enable_thinking":false}}' \
            --out "$H/results/omlx-$variant-$mode.json"
    done
done
