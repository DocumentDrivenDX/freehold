#!/usr/bin/env bash
set -euo pipefail
case "${1-}" in
  -h|--help)
    cat <<'EOF'
Usage: qwen4-3090ti/serve.sh

Serve Qwen4-35B-A3B on one NVIDIA GPU with the pinned QEngine stack.
Fetches and verifies the checkpoint, then launches the engine and gateway.
Needs Docker with the NVIDIA Container Toolkit, git, python3, and about
46 GB for weights, a 0.8 GB drafter, a 100 GB disk cache, and the engine image.
Re-runs skip a download whose files already match the pin.

Ready endpoints: engine http://127.0.0.1:8232, gateway http://127.0.0.1:4000.
Drive it with qwen4-3090ti/pi-local.sh.

Environment: FREEHOLD_QWEN4_HOME, FREEHOLD_QWEN4_PROFILE, REASONING_EFFORT,
QE_EXTRA_ARGS, READY_TIMEOUT (default 1800).
See SETUP.md, section "Qwen4 on an NVIDIA GPU".
EOF
    exit 0
    ;;
esac
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/lib.sh"

docker info >/dev/null || { echo 'Docker is not usable; install Docker with the NVIDIA Container Toolkit.' >&2; exit 1; }
command -v nvidia-smi >/dev/null && nvidia-smi -L >/dev/null 2>&1 || {
  echo 'No visible NVIDIA GPU; this setup targets one NVIDIA card.' >&2; exit 1; }

ensure_venv
ensure_checkout
ensure_weights

GPU_NAME="$(nvidia-smi --query-gpu=name --format=csv,noheader | head -n 1)"
eval "$(python3 "$HERE/profile.py" "$GPU_NAME")"
for name in REASONING_EFFORT FLASH_MAX_SEQS FLASH_KV_ARCHIVE_GB FLASH_PREFIX_GB FLASH_NGRAM_PIN \
  QE_HOST_RESERVE_GB QE_MEM_MARGIN_GB QE_EXTRA_ARGS VISION FLASH_LOOKUP FLASH_DFLASH FLASH_EC_MARGIN_MB \
  FLASH_VRAM_LOW_MB FLASH_VRAM_TARGET_MB QE_LOAD_DROP FREEHOLD_QWEN4_PROFILE; do
  if [[ -n ${!name+x} ]]; then
    export "$name"
  fi
done

MODEL_ROOT="$QWEN4_HOME/models"
export FREEHOLD_QWEN4_MODEL="$MODEL_ROOT/qwen4-35b-a3b-kf4-denseint8"
export FREEHOLD_QWEN4_DFLASH="$MODEL_ROOT/qwen4-35b-a3b-dflash2"
export FREEHOLD_QWEN4_ENGINE_CACHE="$QWEN4_HOME/engine-cache"
export FREEHOLD_QWEN4_VECTORS="$QWEN4_HOME/qengine-vectors"
export FREEHOLD_QWEN4_KV_CACHE="$QWEN4_HOME/kv-cache"
mkdir -p "$FREEHOLD_QWEN4_ENGINE_CACHE" "$FREEHOLD_QWEN4_VECTORS" "$FREEHOLD_QWEN4_KV_CACHE"

IMAGE="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["engine"]["image"])' "$FREEHOLD_ROOT/benchmarks/qengine-qwen4.json")"
docker pull "$IMAGE"

COMPOSE_DIR="$QWEN4_ROOT/models/qwen4-35b-a3b/qengine/compose/single/qengine-int4-denseint8"
COMPOSE=(docker compose -f "$COMPOSE_DIR/mtp.yml" -f "$HERE/engine.override.yml")
if [[ "$FREEHOLD_QWEN4_PROFILE" == rtx-5090-laptop ]]; then
  COMPOSE+=(-f "$HERE/laptop.override.yml")
fi
( cd "$COMPOSE_DIR" && "${COMPOSE[@]}" up -d )

READY_TIMEOUT="${READY_TIMEOUT:-1800}"
deadline=$((SECONDS + READY_TIMEOUT))
until curl -fsS http://127.0.0.1:8232/v1/models | python3 -c 'import json,sys; ids=[m.get("id") for m in json.load(sys.stdin).get("data",[])]; raise SystemExit(0 if "qwen4-35b-a3b" in ids else 1)'; do
  if (( SECONDS >= deadline )); then
    echo 'Engine did not become ready; inspect: docker logs qengine-qwen4-35b-a3b-single' >&2
    exit 1
  fi
  sleep 2
done

( cd "$QWEN4_ROOT" && bash scripts/lib/litellm-sync.sh --no-restart )
ENV_FILE="$(cd "$QWEN4_ROOT" && bash scripts/settings.sh compose-env-file)"
trap 'rm -f "$ENV_FILE"' EXIT
( cd "$QWEN4_ROOT" && docker compose --env-file "$ENV_FILE" -f services/litellm/docker-compose.yml -f "$HERE/gateway.override.yml" up -d )
for ((attempt=0; attempt<90; attempt++)); do
  if curl -fsS http://127.0.0.1:4000/health/liveliness >/dev/null 2>&1; then
    ( cd "$QWEN4_ROOT" && bash scripts/pi-setup.sh )
    printf '\nReady: %s/pi-local.sh\n' "$HERE"
    exit 0
  fi
  sleep 2
done
echo 'Gateway did not become ready; inspect: docker logs litellm' >&2
exit 1
