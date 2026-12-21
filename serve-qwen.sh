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
SKIP_GATE=0
MODEL_OVERRIDE=''
PREV_MODEL_FLAG=0
for arg in "$@"; do
    case "$arg" in
        -h|--help|--version) SKIP_GATE=1 ;;
    esac
    if [ "$PREV_MODEL_FLAG" = 1 ]; then
        MODEL_OVERRIDE=$arg
        PREV_MODEL_FLAG=0
        continue
    fi
    case "$arg" in
        -m|--model) PREV_MODEL_FLAG=1 ;;
        --model=*) MODEL_OVERRIDE=${arg#--model=} ;;
        -m=*) MODEL_OVERRIDE=${arg#-m=} ;;
    esac
done

resolve_path() {
    # Canonical directory plus lexical file name, so it also works when the
    # file or its directory is missing.
    dir=$(dirname -- "$1")
    base=$(basename -- "$1")
    if [ -d "$dir" ]; then
        dir=$(CDPATH= cd -P -- "$dir" && pwd -P)
    else
        dir=$(resolve_path "$dir")
    fi
    if [ "$base" = . ]; then
        printf '%s\n' "$dir"
    else
        printf '%s/%s\n' "$dir" "$base"
    fi
}

GATE_NEEDED=1
if [ "$SKIP_GATE" = 1 ]; then
    GATE_NEEDED=0
elif [ -n "$MODEL_OVERRIDE" ]; then
    # ds4-server runs from ds4/, so relative overrides resolve against it.
    case "$MODEL_OVERRIDE" in
        /*) OVERRIDE_PATH=$MODEL_OVERRIDE ;;
        *) OVERRIDE_PATH=$TASK_ROOT/ds4/$MODEL_OVERRIDE ;;
    esac
    # -ef catches symlink aliases; the path comparison covers a missing file.
    if ! [ "$OVERRIDE_PATH" -ef "$TASK_ROOT/ds4/$GGUF" ] &&
        [ "$(resolve_path "$OVERRIDE_PATH")" != "$(resolve_path "$TASK_ROOT/ds4/$GGUF")" ]; then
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