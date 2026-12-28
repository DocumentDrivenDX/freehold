#!/bin/sh
set -eu

[ $# -ge 2 ] || { echo "usage: ds4-serve.sh TAG plain|mtp [ds4-server args...]" >&2; exit 2; }

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
TAG=$1
MODE=$2
shift 2
PIDFILE=$ROOT/logs/m5max/ds4.pid

if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
    kill "$(cat "$PIDFILE")"
    while kill -0 "$(cat "$PIDFILE")" 2>/dev/null; do sleep 1; done
fi

MTP=
[ "$MODE" = mtp ] && MTP=--mtp-timing

cd "$ROOT/ds4"
# shellcheck disable=SC2086
nohup ./ds4-server -m gguf/Qwen4-35B-A3B-Q4_K-Routed-BF16.gguf --metal --ctx "${DS4_CTX:-139264}" \
    --host 127.0.0.1 --port 18100 $MTP "$@" > "$ROOT/logs/m5max/ds4-$TAG.log" 2>&1 &
echo $! > "$PIDFILE"
until curl -sf http://127.0.0.1:18100/v1/models >/dev/null; do
    kill -0 "$(cat "$PIDFILE")" 2>/dev/null || { echo "ds4-server exited" >&2; exit 1; }
    sleep 1
done
echo "ds4 up: tag=$TAG mode=$MODE pid=$(cat "$PIDFILE")"
