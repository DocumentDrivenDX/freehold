#!/bin/sh
set -eu

usage() {
    echo "usage: omlx-serve.sh mtp|plain nocache|cache [depth]" >&2
    exit 2
}
[ $# -ge 2 ] || usage

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
MODE=$1
CACHE=$2
DEPTH=${3:-3}
NAME=NemoChonk-Nano-95B-A7B-Preview-oQ4e-mtp
MODELS=${FREEHOLD_OMLX_MODELS:-$HOME/.omlx/models}
BASE=$ROOT/.cache/omlx-nemo
KEY=${FREEHOLD_OMLX_API_KEY:-freehold-local}
PIDFILE=$ROOT/logs/m5max/omlx-nemo.pid
CACHE_DIR=$BASE/cache.noindex

mkdir -p "$BASE/serve" "$CACHE_DIR" "$ROOT/logs/m5max"
tmutil addexclusion "$CACHE_DIR" >/dev/null 2>&1 || true
ln -sfn "$MODELS/$NAME" "$BASE/serve/$NAME"

if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
    kill "$(cat "$PIDFILE")"
    while kill -0 "$(cat "$PIDFILE")" 2>/dev/null; do sleep 1; done
fi

MTP=false
[ "$MODE" = mtp ] && MTP=true
cat > "$BASE/model_settings.json" <<JSON
{"version": 4, "models": {"$NAME": {
  "mtp_enabled": $MTP,
  "mtp_adaptive_max_depth": $DEPTH,
  "max_context_window": 262144,
  "max_tokens": 32768,
  "temperature": 1.0,
  "top_p": 1.0,
  "min_p": 0.005
}}}
JSON

if [ "$CACHE" = cache ]; then
    set -- --paged-ssd-cache-dir "$CACHE_DIR" --paged-ssd-cache-max-size 300GB \
        --hot-cache-max-size "${HOT_CACHE:-8GB}" --hot-cache-write-through
else
    set -- --no-cache
fi

OMLX_BASE_PATH=$BASE nohup omlx serve --model-dir "$BASE/serve" --host 127.0.0.1 --port 18080 \
    --api-key "$KEY" --memory-guard-gb "${GUARD_GB:-80}" --max-concurrent-requests "${MAX_CONCURRENT:-1}" \
    "$@" > "$ROOT/logs/m5max/omlx-nemo-$MODE-$CACHE.log" 2>&1 < /dev/null &
echo $! > "$PIDFILE"
until curl -sf -H "Authorization: Bearer $KEY" http://127.0.0.1:18080/v1/models >/dev/null; do
    kill -0 "$(cat "$PIDFILE")" 2>/dev/null || { echo "server exited; see logs/m5max/omlx-nemo-$MODE-$CACHE.log" >&2; exit 1; }
    sleep 1
done
echo "oMLX up: $NAME mtp=$MTP depth=$DEPTH cache=$CACHE pid=$(cat "$PIDFILE")"
