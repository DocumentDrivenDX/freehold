#!/bin/sh
set -eu

usage() {
    echo "usage: omlx-serve.sh oQ4e|oQ6e|oQ8e mtp|plain nocache|cache [depth]" >&2
    exit 2
}
[ $# -ge 3 ] || usage

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
VARIANT=$1
MODE=$2
CACHE=$3
DEPTH=${4:-3}
NAME=Qwen4-35B-A3B-$VARIANT-mtp
HOME_DIR=$HOME/.omlx
KEY=${FREEHOLD_OMLX_API_KEY:?set FREEHOLD_OMLX_API_KEY to the local loopback key}
SERVE=$HOME_DIR/serve/$VARIANT
PIDFILE=$ROOT/logs/m5max/omlx.pid

mkdir -p "$SERVE" "$ROOT/logs/m5max"
ln -sfn "$HOME_DIR/models/$NAME" "$SERVE/$NAME"

if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
    kill "$(cat "$PIDFILE")"
    while kill -0 "$(cat "$PIDFILE")" 2>/dev/null; do sleep 1; done
fi

MTP=false
[ "$MODE" = mtp ] && MTP=true
cat > "$HOME_DIR/model_settings.json" <<JSON
{"version": 4, "models": {"$NAME": {
  "mtp_enabled": $MTP,
  "mtp_adaptive_max_depth": $DEPTH,
  "max_context_window": 262144,
  "max_tokens": 32768,
  "temperature": 1.0,
  "top_p": 0.95,
  "top_k": 20
}}}
JSON

if [ "$CACHE" = cache ]; then
    CACHE_ARGS="--paged-ssd-cache-dir $HOME_DIR/cache --paged-ssd-cache-max-size 100GB --hot-cache-max-size 16GB"
else
    CACHE_ARGS="--no-cache"
fi

nohup omlx serve --model-dir "$SERVE" --host 127.0.0.1 --port 18080 \
    --api-key "$KEY" --memory-guard-gb "${GUARD_GB:-64}" --max-concurrent-requests "${MAX_CONCURRENT:-1}" \
    $CACHE_ARGS > "$ROOT/logs/m5max/omlx-$VARIANT-$MODE-$CACHE.log" 2>&1 &
echo $! > "$PIDFILE"
until curl -sf -H "Authorization: Bearer $KEY" http://127.0.0.1:18080/v1/models >/dev/null; do sleep 1; done
echo "oMLX up: $NAME mtp=$MTP depth=$DEPTH cache=$CACHE pid=$(cat "$PIDFILE")"
