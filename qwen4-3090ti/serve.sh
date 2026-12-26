#!/usr/bin/env bash
set -euo pipefail
case "${1-}" in
  -h|--help)
    cat <<'EOF'
Usage: qwen4-3090ti/serve.sh

Serve Qwen4-35B-A3B on one RTX 3090 Ti: fetch what is missing, then launch.
Needs Docker with the NVIDIA Container Toolkit, git, python3, and about
45 GB for weights plus a 3 GB image. Re-runs skip completed steps.

Ready endpoints: engine http://127.0.0.1:8232, gateway http://127.0.0.1:4000.
Drive it with qwen4-3090ti/pi-local.sh.

Environment: FREEHOLD_QWEN4_HOME, REASONING_EFFORT (default high),
QE_EXTRA_ARGS (default --max-ctx 458752), READY_TIMEOUT (default 1800).
See SETUP.md, section "Qwen4 on an RTX 3090 Ti".
EOF
    exit 0
    ;;
esac
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/lib.sh"

docker info >/dev/null || { echo 'Docker is not usable; install Docker with the NVIDIA Container Toolkit.' >&2; exit 1; }
command -v nvidia-smi >/dev/null && nvidia-smi -L >/dev/null 2>&1 || {
  echo 'No visible NVIDIA GPU; this setup targets an RTX 3090-class card.' >&2; exit 1; }

ensure_venv
ensure_checkout

if [[ ! -d "$QWEN4_ROOT/models-cache/qwen4-35b-a3b-qengine-int4-denseint8" ]]; then
  ensure_weights
fi

REASONING_EFFORT="${REASONING_EFFORT:-high}" \
  QE_EXTRA_ARGS="${QE_EXTRA_ARGS:---max-ctx 458752}" \
  READY_TIMEOUT="${READY_TIMEOUT:-1800}" \
  bash -c 'cd "$1" && bash scripts/switch.sh --force qengine/qwen4-35b-a3b-single' _ "$QWEN4_ROOT"
( cd "$QWEN4_ROOT" && bash scripts/lib/litellm-sync.sh --no-restart )
ENV_FILE="$(cd "$QWEN4_ROOT" && bash scripts/settings.sh compose-env-file)"
trap 'rm -f "$ENV_FILE"' EXIT
( cd "$QWEN4_ROOT" && docker compose --env-file "$ENV_FILE" -f services/litellm/docker-compose.yml up -d )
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