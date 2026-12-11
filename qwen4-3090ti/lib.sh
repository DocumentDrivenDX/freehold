#!/usr/bin/env bash
# Shared resolution for the qwen4-3090ti scripts.
#
# This setup serves Qwen4-35B-A3B through club-3090's QEngine stack, but a
# freehold user never has to know that: serve.sh clones the pinned checkout
# itself into a data directory, applies the local pi-setup patch, fetches the
# weights with SHA verification, and launches everything. club-3090 is Apache-
# 2.0 (https://github.com/noonghunna/club-3090); its LICENSE travels with the
# clone. Nothing here vendors its code into freehold.
set -euo pipefail

QWEN4_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
FREEHOLD_ROOT="$(cd -- "$QWEN4_DIR/.." && pwd)"

# Pinned upstream commit (present on origin/master): the tree the measured
# logs/, patches/, and reports/ records were produced against.
QWEN4_REPO="${QWEN4_REPO:-https://github.com/noonghunna/club-3090.git}"
QWEN4_PIN="${QWEN4_PIN:-597045d768d12486cd30bf63d94b0c8ca07dde1e}"

# Where the checkout and its multi-gigabyte weight caches live. Override to
# put the data on another disk; it is never inside the freehold clone.
QWEN4_HOME="${FREEHOLD_QWEN4_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/freehold/qwen4-3090ti}"
QWEN4_ROOT="$QWEN4_HOME/club-3090"

qwen4_log() { printf '[qwen4] %s\n' "$*" >&2; }

# Create or reuse a venv with the Python tools club-3090's fetchers need
# (huggingface-hub with hf_transfer, PyYAML) and put it first on PATH.
ensure_venv() {
  local venv="$FREEHOLD_ROOT/.venv"
  if [[ ! -x "$venv/bin/python" ]]; then
    qwen4_log "creating $venv"
    python3 -m venv "$venv"
    "$venv/bin/pip" install -q -r "$FREEHOLD_ROOT/requirements.txt"
  fi
  export PATH="$venv/bin:$PATH"
}

# Clone or update the pinned checkout and apply the pi-setup patch exactly once.
ensure_checkout() {
  mkdir -p "$QWEN4_HOME"
  if [[ ! -d "$QWEN4_ROOT/.git" ]]; then
    qwen4_log "cloning club-3090 at $QWEN4_PIN into $QWEN4_ROOT"
    git clone "$QWEN4_REPO" "$QWEN4_ROOT"
  fi
  local head
  head="$(git -C "$QWEN4_ROOT" rev-parse HEAD)"
  if [[ "$head" != "$QWEN4_PIN" ]]; then
    if [[ -n "$(git -C "$QWEN4_ROOT" status --porcelain)" ]]; then
      qwen4_log "error: $QWEN4_ROOT is dirty and not at the pinned commit." >&2
      qwen4_log "Commit or stash local changes, or set FREEHOLD_QWEN4_HOME elsewhere." >&2
      exit 1
    fi
    git -C "$QWEN4_ROOT" fetch --quiet origin
    git -C "$QWEN4_ROOT" checkout --quiet "$QWEN4_PIN"
  fi
  # The patch teaches pi-setup about this model's thinking-level map. Apply it
  # only when the tree does not already carry it (reverse-check succeeds =>
  # applied). A locally modified pi-setup.sh that differs makes this fail loudly.
  if git -C "$QWEN4_ROOT" apply --reverse --check "$QWEN4_DIR/patches/pi-setup-qwen4.patch" 2>/dev/null; then
    : # already applied
  elif git -C "$QWEN4_ROOT" apply "$QWEN4_DIR/patches/pi-setup-qwen4.patch"; then
    qwen4_log "applied patches/pi-setup-qwen4.patch"
  else
    qwen4_log "error: cannot apply patches/pi-setup-qwen4.patch to $QWEN4_ROOT" >&2
    exit 1
  fi
}

# Download the slug's weights and companions (DFlash2 drafter included), with
# SHA verification. Idempotent: club-3090 skips files already on disk.
ensure_weights() {
  qwen4_log "fetching qengine/qwen4-35b-a3b-single weights (tens of GB; resumable)"
  ( cd "$QWEN4_ROOT" && bash scripts/setup.sh qengine/qwen4-35b-a3b-single )
}