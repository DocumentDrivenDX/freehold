#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
cd "$ROOT"
H=benchmarks/m5-max-nemochonk
Q=benchmarks/m5-max-qwen4
NAME=NemoChonk-Nano-95B-A7B-Preview-oQ4e-mtp
KEY=${FREEHOLD_OMLX_API_KEY:-freehold-local}
export GUARD_GB=${GUARD_GB:-96} MAX_CONCURRENT=3 HOT_CACHE=8GB

$H/omlx-serve.sh mtp cache 3
python3 $Q/concurrency.py --model "$NAME" --pid-file logs/m5max/omlx-nemo.pid --key "$KEY" \
    --context 245000 --streams 1,2,3 --out $H/results/omlx-nemochonk-concurrency-245000.json

SALT=${SALT:-4242}
$H/omlx-serve.sh mtp cache 3
python3 $Q/cachebench.py --model "$NAME" --key "$KEY" --label nemochonk-cold-ram --salt $SALT \
    --contexts 32768,131072,245000 --out $H/results/cache-cold-ram.json
$H/omlx-serve.sh mtp cache 3
python3 $Q/cachebench.py --model "$NAME" --key "$KEY" --label nemochonk-warm-ssd --salt $SALT \
    --contexts 32768,131072,245000 --repeats 1 --out $H/results/cache-warm-ssd.json
