#!/bin/sh
# Rebuild the local serving workspace on macOS or Linux.
# Weights and the DS4 tree are not in git. This script clones the pinned
# engine, applies the local GLM tool-type patch, builds the host backend,
# and creates .venv. See SETUP.md.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$ROOT"

DS4_URL=https://github.com/antirez/ds4.git
PATCH=$ROOT/benchmarks/dwarfstar-glm-tool-types.patch

usage() {
    cat <<'EOF'
Usage: ./bootstrap.sh [--with-qwen] [--with-glm]

Clone antirez/ds4 at the commit in benchmarks/m5-comparison.json, apply
benchmarks/dwarfstar-glm-tool-types.patch, build the host backend, and
install requirements.txt into .venv. Host details are in SETUP.md.

The build follows ops/backend.sh: Metal on macOS, cuda-generic when
nvidia-smi sees a GPU, and rocm when hipcc or rocminfo is present instead.
MODEL_SERVING_BACKEND=metal|cuda|rocm overrides that. CUDA_ARCH=sm_90 selects
an explicit CUDA architecture. MODEL_SERVING_CUDA_TARGET=spark builds for
DGX Spark. ROCM_ARCH=gfx942 overrides the gfx1151 ROCm default.

  --with-qwen   Download Qwen3.8-Flash-Next Q4K (about 177 GB) into ds4/gguf/
                and verify its published SHA-256.
  --with-glm    Download the GLM-5.3-Flash Q2 baseline (about 97 GB) and
                verify its published SHA-256.

Re-running is safe when ds4 is already on that commit. A dirty ds4 checkout
at a different commit is left untouched. Model files that already have the
expected size are not downloaded again; their checksum is still verified
when the matching flag is set.

Needs git, python3, make, and a C compiler. On macOS that is the Xcode
command-line tools. On Linux it also needs the CUDA toolkit or ROCm.
Client catalogs are separate:

  .venv/bin/python ops/install-local-model.py
  FREEHOLD_GATEWAY_URL=http://<host>:4000/v1 \
    .venv/bin/python ops/install-gateway-model.py

Those edit the current user's Pi, OpenCode, and Omnigent configs.
EOF
}

WITH_QWEN=0
WITH_GLM=0
for arg in "$@"; do
    case "$arg" in
        --with-qwen) WITH_QWEN=1 ;;
        --with-glm) WITH_GLM=1 ;;
        -h|--help) usage; exit 0 ;;
        *)
            printf 'bootstrap: unknown argument: %s\n' "$arg" >&2
            usage >&2
            exit 2
            ;;
    esac
done

for cmd in git python3 make; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
        printf 'bootstrap: required command not found: %s\n' "$cmd" >&2
        exit 1
    fi
done

model_sha() {
    # Published SHA-256 from a model metadata JSON file. The raw JSON value is
    # validated in Python: shell command substitution would strip newlines.
    python3 -c 'import json,sys
v = json.load(open(sys.argv[1]))["lfs"]["sha256"]
if not (isinstance(v, str) and len(v) == 64 and all(c in "0123456789abcdefABCDEF" for c in v)):
    sys.exit(1)
print(v)' "$1"
}

require_model_sha() {
    # Fail before any clone, build, or install when a requested model has no
    # usable published SHA-256.
    if ! model_sha "$1" >/dev/null 2>&1; then
        printf 'bootstrap: %s has no lfs.sha256 of 64 hex characters; refusing to continue\n' "$1" >&2
        exit 1
    fi
}

if [ "$WITH_QWEN" -eq 1 ]; then
    require_model_sha benchmarks/qwen-model.json
fi
if [ "$WITH_GLM" -eq 1 ]; then
    require_model_sha benchmarks/model.json
fi

DS4_COMMIT=$(python3 -c 'import json; print(json.load(open("benchmarks/m5-comparison.json"))["ds4_commit"])')

if [ ! -d ds4/.git ]; then
    git clone "$DS4_URL" ds4
fi

head=$(git -C ds4 rev-parse HEAD)
if [ "$head" != "$DS4_COMMIT" ]; then
    if [ -n "$(git -C ds4 status --porcelain)" ]; then
        printf 'bootstrap: ds4 is at %s with local changes; expected %s\n' "$head" "$DS4_COMMIT" >&2
        exit 1
    fi
    git -C ds4 fetch origin "$DS4_COMMIT"
    git -C ds4 checkout --detach "$DS4_COMMIT"
fi

if git -C ds4 apply --reverse --check "$PATCH" 2>/dev/null; then
    echo "GLM tool-type patch already applied"
elif git -C ds4 apply --check "$PATCH"; then
    git -C ds4 apply "$PATCH"
    echo "Applied GLM tool-type patch"
else
    echo "bootstrap: GLM tool-type patch does not apply to this ds4 tree" >&2
    exit 1
fi

. "$ROOT/ops/backend.sh"
ds4_detect_backend
ds4_make

if [ ! -x .venv/bin/python ]; then
    python3 -m venv .venv
fi
if ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
    .venv/bin/python -m ensurepip --upgrade
fi
.venv/bin/python -m pip install -r requirements.txt

model_file() {
    # Weight filename from a model metadata JSON file.
    python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["file"])' "$1"
}

verify_model() {
    # Shared integrity gate: fast path on a valid sidecar, full SHA-256
    # fallback otherwise; a mismatch deletes the corrupt file and stale
    # sidecar so re-running bootstrap re-downloads instead of looping.
    # $1 is the model metadata JSON, $2 the already-validated published sha.
    python3 ops/verify_weight.py "ds4/gguf/$(model_file "$1")" --sha256 "$2"
}

run_model_gate() {
    meta=$1
    expected_sha=$(model_sha "$meta")
    python3 benchmarks/download_ranges.py "$meta" --sha256 "$expected_sha"
    verify_model "$meta" "$expected_sha"
}

if [ "$WITH_QWEN" -eq 1 ]; then
    run_model_gate benchmarks/qwen-model.json
fi
if [ "$WITH_GLM" -eq 1 ]; then
    run_model_gate benchmarks/model.json
fi

echo "Bootstrap complete. Start the server with ./serve.sh"
