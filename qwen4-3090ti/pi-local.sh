#!/usr/bin/env bash
# Launch pi against the local club provider with thinking pinned to low.
# Pi sends effort names through the model's thinkingLevelMap; the Qwen4 chat
# template accepts only xhigh | high | low | off, so the map in
# patches/pi-setup-qwen4.patch translates pi's levels before they reach the
# server. Low thinks at most 8192 tokens; the reply cap is 32768.
set -euo pipefail
exec pi --model club/qwen4-35b-a3b --thinking low "$@"