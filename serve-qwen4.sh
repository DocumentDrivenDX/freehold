#!/bin/sh
# Serve Qwen4-35B-A3B on this machine (Linux, RTX 3090-class NVIDIA GPU).
# See qwen4-3090ti/serve.sh and its report for what happens under the hood.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec "$ROOT/qwen4-3090ti/serve.sh" "$@"