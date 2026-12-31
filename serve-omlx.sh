#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PIN=$ROOT/benchmarks/omlx-model.json
BASE=${FREEHOLD_OMLX_BASE:-$ROOT/.cache/omlx}
MODELS=${FREEHOLD_OMLX_MODELS:-$HOME/.omlx/models}

pin() {
    python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); [d:=d[k] for k in sys.argv[2].split(".")]; print(d)' "$PIN" "$1"
}

usage() {
    cat <<'EOT'
Usage: serve-omlx.sh [--detach | --stop | --status]

Serve NemoChonk-Nano-95B-A7B (default) and Qwen4-35B-A3B, both oQ4e with MTP,
through oMLX on 127.0.0.1:18080 (OpenAI API, key freehold-local). oMLX loads
the model each request names and swaps when it changes. Settings and pins:
benchmarks/omlx-model.json and benchmarks/nemochonk-model.json. oMLX state
lives in .cache/omlx, not ~/.omlx. Install first: ops/omlx-setup.sh. For a
per-user launchd agent on ~/.omlx use ops/omlx-service.sh.

  (none)     run in the foreground
  --detach   start in the background and wait until it answers
  --stop     stop the server this script started
  --status   print whether it answers
EOT
}

PIDFILE=$BASE/omlx.pid
HOST=$(pin server.host)
PORT=$(pin server.port)
KEY=${FREEHOLD_OMLX_API_KEY:-$(pin server.api_key)}
URL=http://$HOST:$PORT/v1/models

answers() {
    curl -sf -H "Authorization: Bearer $KEY" "$URL" >/dev/null 2>&1
}

case "${1-}" in
    -h|--help) usage; exit 0 ;;
    --status)
        if answers; then echo "oMLX answers on $HOST:$PORT"; exit 0; fi
        code=$(curl -s -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $KEY" "$URL" 2>/dev/null || true)
        if [ "$code" = 401 ]; then
            echo "oMLX is listening on $HOST:$PORT but rejected the API key" >&2
            exit 1
        fi
        echo "oMLX is not running on $HOST:$PORT"; exit 1
        ;;
    --stop)
        if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
            kill "$(cat "$PIDFILE")"
            while kill -0 "$(cat "$PIDFILE")" 2>/dev/null; do sleep 1; done
            echo "stopped"
        else
            echo "no server started by this script is running"
        fi
        exit 0
        ;;
    ''|--detach) ;;
    *) usage >&2; exit 2 ;;
esac
MODE=${1-}

[ "$(uname -s)" = Darwin ] || { echo "serve-omlx: oMLX needs macOS on Apple silicon." >&2; exit 1; }
command -v omlx >/dev/null 2>&1 || { echo "serve-omlx: omlx is not installed. Run ops/omlx-setup.sh." >&2; exit 1; }
IDS=$(python3 "$ROOT/ops/omlx-config.py" ids)
DEFAULT=$(printf '%s\n' "$IDS" | head -n 1)
[ -f "$MODELS/$DEFAULT/config.json" ] || { echo "serve-omlx: model missing in $MODELS/$DEFAULT. Run ops/omlx-setup.sh." >&2; exit 1; }
if answers; then
    echo "serve-omlx: something already answers on $HOST:$PORT; not starting another." >&2
    exit 1
fi

CACHE_DIR=${FREEHOLD_OMLX_CACHE_DIR:-$BASE/cache.noindex}
mkdir -p "$BASE/serve" "$CACHE_DIR"
tmutil addexclusion "$CACHE_DIR" >/dev/null 2>&1 || echo "serve-omlx: could not exclude $CACHE_DIR from Time Machine" >&2
for NAME in $IDS; do
    if [ -f "$MODELS/$NAME/config.json" ]; then
        ln -sfn "$MODELS/$NAME" "$BASE/serve/$NAME"
    else
        echo "serve-omlx: $NAME is not downloaded; serving without it." >&2
    fi
done
python3 "$ROOT/ops/omlx-config.py" model-settings "$BASE"

set -- --model-dir "$BASE/serve" --host "$HOST" --port "$PORT" --api-key "$KEY" \
    --memory-guard-gb "${FREEHOLD_OMLX_GUARD_GB:-$(pin server.memory_guard_gb)}" \
    --max-concurrent-requests "${FREEHOLD_OMLX_MAX_CONCURRENT:-$(pin server.max_concurrent_requests)}" \
    --paged-ssd-cache-dir "$CACHE_DIR" --paged-ssd-cache-max-size "${FREEHOLD_OMLX_SSD_CACHE:-$(pin server.ssd_cache)}" \
    --hot-cache-max-size "${FREEHOLD_OMLX_HOT_CACHE:-$(pin server.hot_cache)}"
[ "${FREEHOLD_OMLX_WRITE_THROUGH:-1}" = 1 ] && set -- "$@" --hot-cache-write-through
export OMLX_BASE_PATH=$BASE

if [ "$MODE" = --detach ]; then
    SERVER_LOG=$BASE/server.log
    # New session: the server must outlive the launching shell's process group.
    python3 -c '
import os, sys
pidfile, log, *cmd = sys.argv[1:]
pid = os.fork()
if pid:
    with open(pidfile, "w") as handle:
        handle.write(str(pid) + "\n")
    raise SystemExit(0)
os.setsid()
fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
os.dup2(fd, 1)
os.dup2(fd, 2)
null = os.open(os.devnull, os.O_RDONLY)
os.dup2(null, 0)
os.execvp(cmd[0], cmd)
' "$PIDFILE" "$SERVER_LOG" omlx serve "$@"
    until answers; do
        kill -0 "$(cat "$PIDFILE")" 2>/dev/null || { echo "serve-omlx: server exited; see $SERVER_LOG" >&2; exit 1; }
        sleep 1
    done
    echo "oMLX up on $HOST:$PORT (pid $(cat "$PIDFILE"), log $SERVER_LOG)"
else
    exec omlx serve "$@"
fi
