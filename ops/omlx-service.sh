#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
LABEL=dev.freehold.omlx
OMLX_HOME=$HOME/.omlx
SERVE_DIR=$OMLX_HOME/serve/oQ4e
MODELS=${FREEHOLD_OMLX_MODELS:-$OMLX_HOME/models}
PLIST=$HOME/Library/LaunchAgents/$LABEL.plist
TEMPLATE=$ROOT/ops/omlx-launchd.plist.template

usage() {
    cat <<'EOT'
Usage: ops/omlx-service.sh install | uninstall | status | render

Run oMLX as a per-user launchd agent (dev.freehold.omlx) on 127.0.0.1:18080,
started at login and kept alive, serving every downloaded pinned model from
~/.omlx/serve/oQ4e. oMLX swaps to the model each request names.

  install    link the models, apply the settings below, install and start the agent
  uninstall  stop the agent and remove its plist (settings and models stay)
  status     print whether the agent is loaded and the server answers
  render     print the plist for this user without installing anything

install changes ~/.omlx/settings.json and ~/.omlx/model_settings.json only where
they differ, after saving a .bak-<timestamp> copy: single_model_mode off, memory
guard custom ceiling 96 GB, idle timeout 300 s, and per model MTP adaptive depth
3, 262144 context, 32768 max tokens. The API key in settings.json is never read
or written. Re-running changes nothing and keeps the server running unless
something changed. Install first: ops/omlx-setup.sh. The 96 GB ceiling equals
the default macOS GPU wired limit; going higher needs ops/mac-wire-limit.sh.
EOT
}

render() {
    omlx=${FREEHOLD_OMLX_BIN:-$(command -v omlx || true)}
    [ -n "$omlx" ] || { echo "omlx-service: omlx is not installed. Run ops/omlx-setup.sh." >&2; exit 1; }
    sed -e "s|@OMLX@|$omlx|g" -e "s|@HOME@|$HOME|g" "$TEMPLATE"
}

domain=gui/$(id -u)

loaded() {
    launchctl print "$domain/$LABEL" >/dev/null 2>&1
}

answers() {
    code=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:18080/v1/models 2>/dev/null || true)
    [ "$code" = 200 ] || [ "$code" = 401 ]
}

case "${1-}" in
    render) render ;;
    status)
        if loaded; then echo "$LABEL is loaded"; else echo "$LABEL is not loaded"; fi
        if answers; then echo "oMLX answers on 127.0.0.1:18080"; else echo "oMLX does not answer on 127.0.0.1:18080"; exit 1; fi
        ;;
    uninstall)
        loaded && launchctl bootout "$domain/$LABEL"
        rm -f "$PLIST"
        echo "removed $LABEL"
        ;;
    install)
        [ "$(uname -s)" = Darwin ] || { echo "omlx-service: launchd needs macOS." >&2; exit 1; }
        IDS=$(python3 "$ROOT/ops/omlx-config.py" ids)
        DEFAULT=$(printf '%s\n' "$IDS" | head -n 1)
        [ -f "$MODELS/$DEFAULT/config.json" ] || { echo "omlx-service: $DEFAULT missing in $MODELS. Run ops/omlx-setup.sh." >&2; exit 1; }
        mkdir -p "$SERVE_DIR" "$OMLX_HOME/logs" "$(dirname "$PLIST")"
        for name in $IDS; do
            if [ -f "$MODELS/$name/config.json" ]; then
                ln -sfn "$MODELS/$name" "$SERVE_DIR/$name"
            else
                echo "omlx-service: $name is not downloaded; serving without it." >&2
            fi
        done
        settings=$(python3 "$ROOT/ops/omlx-config.py" service-settings "$OMLX_HOME")
        new=$(mktemp)
        trap 'rm -f "$new"' EXIT
        render > "$new"
        plist=unchanged
        if ! cmp -s "$new" "$PLIST" 2>/dev/null; then
            [ -f "$PLIST" ] && cp -p "$PLIST" "$PLIST.bak-$(date +%s)"
            cp "$new" "$PLIST"
            plist=changed
        fi
        if ! loaded; then
            launchctl bootstrap "$domain" "$PLIST"
        elif [ "$plist" = changed ] || [ "$settings" = changed ]; then
            launchctl bootout "$domain/$LABEL"
            launchctl bootstrap "$domain" "$PLIST"
        fi
        echo "$LABEL installed (settings $settings, plist $plist); logs in $OMLX_HOME/logs"
        ;;
    -h|--help|'') usage; [ -n "${1-}" ] || exit 2 ;;
    *) usage >&2; exit 2 ;;
esac
