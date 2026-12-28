#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
cd "$ROOT"
H=benchmarks/m5-max-qwen4

sweep() {
    tag=$1
    contexts=$2
    python3 $H/sweep.py --url http://127.0.0.1:18100/v1/chat/completions --model qwen4-35b-a3b-chat \
        --label "ds4-$tag" --pid-file logs/m5max/ds4.pid --contexts "$contexts" \
        --out "$H/results/ds4-$tag.json"
    kill "$(cat logs/m5max/ds4.pid)"
    while kill -0 "$(cat logs/m5max/ds4.pid)" 2>/dev/null; do sleep 1; done
}

full=512,8192,32768,131072
mid=8192,32768

$H/ds4-serve.sh plain plain && sweep plain $full
$H/ds4-serve.sh mtp-adaptive mtp && sweep mtp-adaptive $full
DS4_QWEN4_MTP_DEPTH=2 $H/ds4-serve.sh mtp-depth2 mtp && sweep mtp-depth2 $mid
DS4_QWEN4_MTP_DEPTH=3 $H/ds4-serve.sh mtp-depth3 mtp && sweep mtp-depth3 $mid
$H/ds4-serve.sh mtp-ngrams-ram mtp --ngrams-in-ram && sweep mtp-ngrams-ram $mid
$H/ds4-serve.sh mtp-chunk4096 mtp --prefill-chunk 4096 && sweep mtp-chunk4096 $mid
DS4_QWEN4_MTP_PREFILL=on $H/ds4-serve.sh mtp-prefillon mtp && sweep mtp-prefillon $mid
