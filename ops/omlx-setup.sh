#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
PIN=$ROOT/benchmarks/omlx-model.json
MODELS=${FREEHOLD_OMLX_MODELS:-$HOME/.omlx/models}

pin() {
    python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); [d:=d[k] for k in sys.argv[2].split(".")]; print(d)' "$PIN" "$1"
}

case "${1-}" in
    -h|--help)
        cat <<'EOT'
Usage: ops/omlx-setup.sh

Install oMLX at the pinned version (Homebrew cask), download the pinned
Qwen4-35B-A3B oQ4e MTP build into $FREEHOLD_OMLX_MODELS (default ~/.omlx/models)
and verify every file against the SHA-256 in benchmarks/omlx-model.json.
Needs Homebrew, the hf CLI (uv tool install huggingface_hub) and about 33 GiB.
EOT
        exit 0
        ;;
esac

[ "$(uname -s)" = Darwin ] || { echo "omlx-setup: oMLX needs macOS on Apple silicon." >&2; exit 1; }
want=$(pin engine.version)
have=$(omlx --version 2>/dev/null || true)
if [ "$have" != "$want" ]; then
    brew install --cask omlx
    have=$(omlx --version)
    [ "$have" = "$want" ] || echo "omlx-setup: installed oMLX $have, pinned $want. Review the release notes before using it." >&2
fi
command -v hf >/dev/null 2>&1 || { echo "omlx-setup: install the hf CLI first: uv tool install huggingface_hub" >&2; exit 1; }
name=$(pin model.served_id)
hf download "$(pin model.repo)" --revision "$(pin model.revision)" --local-dir "$MODELS/$name"
python3 "$ROOT/ops/omlx-config.py" verify "$MODELS/$name"
