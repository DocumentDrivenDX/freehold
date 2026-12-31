#!/bin/sh
set -eu
TASK_WORKDIR=$(pwd)
TASK_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
BASE=${FREEHOLD_OMLX_BASE:-$TASK_ROOT/.cache/omlx}

command -v pi >/dev/null 2>&1 || { echo "local-code: pi is not installed (brew install pi-coding-agent)." >&2; exit 1; }
if ! "$TASK_ROOT/serve-omlx.sh" --status >/dev/null 2>&1; then
    echo "local-code: starting oMLX (stop it later with ./serve-omlx.sh --stop)" >&2
    "$TASK_ROOT/serve-omlx.sh" --detach >&2
fi
python3 "$TASK_ROOT/ops/omlx-config.py" pi-agent-dir "$BASE/pi-agent"
MODEL=${FREEHOLD_OMLX_MODEL:-$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["default_served_id"])' "$TASK_ROOT/benchmarks/omlx-model.json")}

export PI_CODING_AGENT_DIR=$BASE/pi-agent
cd "$TASK_WORKDIR"
for arg in "$@"; do
    case "$arg" in
        -p|--print)
            [ -t 0 ] || exec pi --model "omlx/$MODEL" "$@" < /dev/null
            ;;
    esac
done
exec pi --model "omlx/$MODEL" "$@"
