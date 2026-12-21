#!/bin/sh
set -eu
TASK_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
. "$TASK_ROOT/ops/backend.sh"
ds4_detect_backend
GGUF=gguf/Qwen3.8-Flash-Next-Q4.gguf

# Inspect the caller's arguments before gating. -h/--help/--version skip the
# weight gate entirely; an explicit -m/--model (separate arg or =value) that
# points somewhere other than the default GGUF starts unverified with a stderr
# note; otherwise the default GGUF must pass ops/verify_weight.py.
# The value of an option is never read as an option itself (ds4-server takes
# the next argument whatever it looks like), and parsing stops at --.
SKIP_GATE=0
MODEL_OVERRIDE=''
PREV_MODEL_FLAG=0
SKIP_VALUES=0
for arg in "$@"; do
    if [ "$PREV_MODEL_FLAG" = 1 ]; then
        MODEL_OVERRIDE=$arg
        PREV_MODEL_FLAG=0
        continue
    fi
    if [ "$SKIP_VALUES" -gt 0 ]; then
        SKIP_VALUES=$((SKIP_VALUES - 1))
        continue
    fi
    case "$arg" in
        --) break ;;
        -h|--help|--version) SKIP_GATE=1 ;;
        -m|--model) PREV_MODEL_FLAG=1 ;;
        --model=*) MODEL_OVERRIDE=${arg#--model=} ;;
        -m=*) MODEL_OVERRIDE=${arg#-m=} ;;
        --listen|--coordinator) SKIP_VALUES=2 ;;
        -c|--ctx|--ctx-size|-n|--tokens|-t|--threads|-p|--host|--port|\
        --api-key|--alias|-ngl|--n-gpu-layers|--chdir|--trace|--vision|\
        --mtp-model|--mtp-draft|--mtp-margin|--dspark-confidence|\
        --batched-session|--mixed-prefill-quantum|--prefill-chunk|\
        --kv-disk-dir|--kv-disk-space-mb|--kv-cache-min-tokens|\
        --kv-cache-cold-max-tokens|--kv-cache-continued-interval-tokens|\
        --kv-cache-boundary-trim-tokens|--kv-cache-boundary-align-tokens|\
        --tool-memory-max-ids|--ssd-streaming-cache-experts|\
        --ssd-streaming-full-layers|--ssd-streaming-preload-experts|\
        --simulate-used-memory|--power|--dir-steering-file|\
        --dir-steering-ffn|--dir-steering-attn|--gpu-vram|--gpu-devices|\
        --backend|--role|--layers|--dist-prefill-chunk|--dist-prefill-window|\
        --dist-activation-bits|--transport|--rdma-device|--rdma-gid-index|\
        --debug-hash) SKIP_VALUES=1 ;;
    esac
done

GATE_NEEDED=1
if [ "$SKIP_GATE" = 1 ]; then
    GATE_NEEDED=0
elif [ -n "$MODEL_OVERRIDE" ]; then
    # ds4-server runs from ds4/, so relative overrides resolve against it.
    case "$MODEL_OVERRIDE" in
        /*) OVERRIDE_PATH=$MODEL_OVERRIDE ;;
        *) OVERRIDE_PATH=$TASK_ROOT/ds4/$MODEL_OVERRIDE ;;
    esac
    # -ef catches existing aliases. realpath also follows a dangling symlink to
    # its target, so an alias of a missing default stays gated. Only a definite
    # "custom" answer skips the gate.
    if ! [ "$OVERRIDE_PATH" -ef "$TASK_ROOT/ds4/$GGUF" ] &&
        [ "$(python3 -I -c 'import os,sys; print("same" if os.path.realpath(sys.argv[1]) == os.path.realpath(sys.argv[2]) else "custom")' \
            "$OVERRIDE_PATH" "$TASK_ROOT/ds4/$GGUF")" = custom ]; then
        GATE_NEEDED=0
        printf 'serve-qwen: note: custom model override %s is unverified; skipping the weight gate\n' \
            "$MODEL_OVERRIDE" >&2
    fi
fi

if [ "$GATE_NEEDED" = 1 ]; then
    EXPECTED_SHA=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["lfs"]["sha256"])' \
        "$TASK_ROOT/benchmarks/qwen-model.json")
    # Integrity gate before exec: fast path on a valid sidecar, full SHA-256
    # fallback when the sidecar is missing or stale. Refuse to start on a
    # missing file or a mismatch (corrupt file kept for inspection).
    if ! python3 "$TASK_ROOT/ops/verify_weight.py" "$TASK_ROOT/ds4/$GGUF" \
            --sha256 "$EXPECTED_SHA" --no-delete; then
        printf 'serve-qwen: refusing to start; weight failed the SHA-256 gate\n' >&2
        exit 1
    fi
fi
cd "$TASK_ROOT/ds4"
exec ./ds4-server -m "$GGUF" "$DS4_GPU_FLAG" --ctx 131072 \
    --host 127.0.0.1 --port 18000 --tokens 8192 \
    --kv-disk-dir "$TASK_ROOT/.cache/kv-qwen38" --kv-disk-space-mb 8192 "$@"