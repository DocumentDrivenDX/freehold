#!/usr/bin/env bash
# Serve Qwen4-35B-A3B locally for agentic work: one command, no prerequisites
# beyond Docker with the NVIDIA Container Toolkit, git, python3, and disk room
# for ~45 GB of weights plus a 3 GB image.
#
#   ./qwen4-3090ti/serve.sh          # fetch what is missing, then launch
#
# Everything it needs is resolved here: a pinned checkout of the serving stack
# is cloned into $FREEHOLD_QWEN4_HOME (default ~/.local/share/freehold/
# qwen4-3090ti, never inside this repository), weights are downloaded with SHA
# verification, and pi is configured against the local gateway. Re-runs are
# idempotent and skip completed steps.
#
# When ready, the engine answers OpenAI requests on http://127.0.0.1:8232 and
# the LiteLLM gateway on http://127.0.0.1:4000. Drive it with pi-local.sh:
#
#   ./qwen4-3090ti/pi-local.sh -p "Explain this repository"
#
# Agent settings chosen by measurement (see reports/Qwen4 RTX 3090 Ti QEngine
# serving.md): thinking low budgets 8192 tokens, reply cap 32768, server effort
# default high. One RTX 3090 Ti shared with a desktop; QEngine keeps the n-gram
# table and any experts that miss the card in host RAM (the slug wants >= 30 GB;
# 125 GiB was measured here, 4.32 GB of experts ended up host-backed).
set -euo pipefail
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

# Launch. club-3090's env file carries REASONING_EFFORT=medium for its other
# engines; this compose accepts only low|high|xhigh and defaults to high, which
# is what QEngine maps medium onto. 458752 is the 16-slot window a 3090 Ti fits
# beside a compositor; asking for 524288 with 16 slots is lowered to it.
# QE_EXTRA_ARGS is appended after the compose's own flags; last --max-ctx wins.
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