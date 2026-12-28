#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
cd "$ROOT"
H=benchmarks/m5-max-qwen4
for r in 2 3; do
    python3 $H/agent_eval.py run --label "ds4-native-mtp-r$r" --engine ds4-native-mtp
done
$H/ds4-serve.sh repo-mtp mtp --kv-disk-dir "$HOME/.ds4/freehold-m5max-kv" --kv-disk-space-mb 8192
for r in 1 2; do
    python3 $H/agent_eval.py run --label "ds4-mtp-pi-r$r" --engine ds4
done
kill "$(cat logs/m5max/ds4.pid)"
