#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
PIN=$ROOT/benchmarks/omlx-model.json
MODELS=${FREEHOLD_OMLX_MODELS:-$HOME/.omlx/models}

pin() {
    pin_of "$PIN" "$1"
}

pin_of() {
    python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); [d:=d[k] for k in sys.argv[2].split(".")]; print(d)' "$1" "$2"
}

case "${1-}" in
    -h|--help)
        cat <<'EOT'
Usage: ops/omlx-setup.sh

Install oMLX at the pinned version (Homebrew cask), download the pinned
NemoChonk-Nano-95B-A7B (the default) and Qwen4-35B-A3B oQ4e MTP builds into
$FREEHOLD_OMLX_MODELS (default ~/.omlx/models) and verify every file against
the SHA-256 in benchmarks/omlx-model.json and benchmarks/nemochonk-model.json.
Needs Homebrew, the hf CLI (uv tool install huggingface_hub) and about 90 GiB.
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
for entry in "$ROOT/benchmarks/omlx-model.json" "$ROOT/benchmarks/nemochonk-model.json"; do
    name=$(pin_of "$entry" model.served_id)
    hf download "$(pin_of "$entry" model.repo)" --revision "$(pin_of "$entry" model.revision)" --local-dir "$MODELS/$name"
    python3 "$ROOT/ops/omlx-config.py" verify "$MODELS/$name" --model "$name"
done
