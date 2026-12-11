#!/usr/bin/env bash
# Start Qwen4-35B-A3B on club-3090's QEngine stack for this machine.
#
# CLUB_ROOT must point at a checkout of https://github.com/noonghunna/club-3090
# (a sibling workspace, not inside freehold; weights and Docker images live on
# the serving machine and are not part of this repository).
#
# One RTX 3090 Ti is shared with the desktop. QEngine keeps the n-gram table
# and any experts that miss the card in host RAM (this slug wants >= 30 GB;
# the measured host has 125 GiB and about 29 GiB was available during the run
# captured in logs/agent-bench.log, with 4.32 GB of experts host-backed).
# The desktop keeps the card capped at 250 W.
#
# club3090.env carries REASONING_EFFORT=medium for the other engines. This
# compose only accepts low|high|xhigh, and its own default is high, which is
# what QEngine maps "medium" onto. 458752 is the 16-slot window this card fits
# beside the compositor; asking for 524288 with 16 slots is lowered to it. One
# slot can hold 524288, and that setting is not used here. QE_EXTRA_ARGS is
# appended after the compose's own flags, and the last --max-ctx wins.
set -euo pipefail
CLUB_ROOT="${CLUB_ROOT:?set CLUB_ROOT to your club-3090 checkout}"
cd "$CLUB_ROOT"
export PATH="$CLUB_ROOT/../.venv/bin:$PATH"
docker info >/dev/null
REASONING_EFFORT="${REASONING_EFFORT:-high}" \
  QE_EXTRA_ARGS="${QE_EXTRA_ARGS:---max-ctx 458752}" \
  READY_TIMEOUT="${READY_TIMEOUT:-1800}" \
  bash scripts/switch.sh --force qengine/qwen4-35b-a3b-single
bash scripts/lib/litellm-sync.sh --no-restart
ENV_FILE="$(bash scripts/settings.sh compose-env-file)"
trap 'rm -f "$ENV_FILE"' EXIT
docker compose --env-file "$ENV_FILE" -f services/litellm/docker-compose.yml up -d
for ((attempt=0; attempt<90; attempt++)); do
  if curl -fsS http://127.0.0.1:4000/health/liveliness >/dev/null 2>&1; then
    bash scripts/pi-setup.sh
    printf '\nReady: pi-local.sh (gateway on :4000, engine on :8232)\n'
    exit 0
  fi
  sleep 2
done
echo 'Gateway did not become ready; inspect: docker logs litellm' >&2
exit 1