#!/usr/bin/env bash
set -euo pipefail

QWEN4_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
FREEHOLD_ROOT="$(cd -- "$QWEN4_DIR/.." && pwd)"

QWEN4_REPO="${QWEN4_REPO:-https://github.com/noonghunna/club-3090.git}"
QWEN4_PIN="${QWEN4_PIN:-597045d768d12486cd30bf63d94b0c8ca07dde1e}"

QWEN4_HOME="${FREEHOLD_QWEN4_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/freehold/qwen4-3090ti}"
QWEN4_ROOT="$QWEN4_HOME/club-3090"

qwen4_log() { printf '[qwen4] %s\n' "$*" >&2; }

ensure_venv() {
  local venv="$FREEHOLD_ROOT/.venv"
  if [[ ! -x "$venv/bin/python" ]]; then
    qwen4_log "creating $venv"
    python3 -m venv "$venv"
    "$venv/bin/pip" install -q -r "$FREEHOLD_ROOT/requirements.txt"
  fi
  export PATH="$venv/bin:$PATH"
}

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
  if git -C "$QWEN4_ROOT" apply --reverse --check "$QWEN4_DIR/patches/pi-setup-qwen4.patch" 2>/dev/null; then
    :
  elif git -C "$QWEN4_ROOT" apply "$QWEN4_DIR/patches/pi-setup-qwen4.patch"; then
    qwen4_log "applied patches/pi-setup-qwen4.patch"
  else
    qwen4_log "error: cannot apply patches/pi-setup-qwen4.patch to $QWEN4_ROOT" >&2
    exit 1
  fi
}

ensure_weights() {
  local model_root="$QWEN4_HOME/models"
  qwen4_log "verifying pinned Qwen4 weights in $model_root"
  "$FREEHOLD_ROOT/.venv/bin/python" "$QWEN4_DIR/fetch_weights.py" "$model_root"
}