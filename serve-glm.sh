#!/bin/sh
set -eu
TASK_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
. "$TASK_ROOT/ops/backend.sh"
ds4_detect_backend
GGUF=gguf/GLM-5.3-Flash-Q2.gguf
EXPECTED_SHA=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["lfs"]["sha256"])' \
    "$TASK_ROOT/benchmarks/model.json")
# Integrity gate before exec: fast path on a valid sidecar, full SHA-256
# fallback when the sidecar is missing or stale. Refuse to start on a
# missing file or a mismatch (corrupt file kept for inspection).
if ! python3 "$TASK_ROOT/ops/verify_weight.py" "$TASK_ROOT/ds4/$GGUF" \
        --sha256 "$EXPECTED_SHA" --no-delete; then
    printf 'serve-glm: refusing to start; weight failed the SHA-256 gate\n' >&2
    exit 1
fi
cd "$TASK_ROOT/ds4"
exec ./ds4-server -m "$GGUF" "$DS4_GPU_FLAG" --ctx 32768 \
    --kv-disk-dir "$TASK_ROOT/.cache/kv-glm53" --kv-disk-space-mb 8192 "$@"