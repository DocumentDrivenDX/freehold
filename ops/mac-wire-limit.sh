#!/bin/sh
# Show or set the macOS GPU wired limit used as the half-RAM fence.
# 98304 MiB is 96 GiB, half of a 192 GiB Mac. The value is system-wide,
# needs root to change, and returns to 0 at reboot. Serve scripts do not
# set it.
set -eu

if [ "$(uname -s)" != Darwin ]; then
    echo "mac-wire-limit: iogpu.wired_limit_mb exists only on macOS." >&2
    exit 1
fi

LIMIT=98304
current=$(sysctl -n iogpu.wired_limit_mb)
printf 'iogpu.wired_limit_mb=%s\n' "$current"
echo "0 is the system default. ${LIMIT} MiB is 96 GiB, half of a 192 GiB Mac."

if [ "${1:-}" = --apply ]; then
    if [ -n "${2:-}" ]; then
        LIMIT=$2
    fi
    case "$LIMIT" in
        ''|*[!0-9]*)
            echo "mac-wire-limit: limit must be a whole number of MiB." >&2
            exit 2
            ;;
    esac
    sudo sysctl "iogpu.wired_limit_mb=$LIMIT"
    sysctl -n iogpu.wired_limit_mb
elif [ -n "${1:-}" ]; then
    echo "Usage: ops/mac-wire-limit.sh [--apply [mebibytes]]" >&2
    exit 2
fi
