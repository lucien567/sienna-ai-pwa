#!/bin/sh
set -eu
umask 077
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
HOME_DIR=${SIENNA_MOBILE_HOME:-"$HOME/.local/share/sienna-home"}
STATE="$HOME_DIR/run"
PYTHON="$ROOT/.venv-reading/bin/python"
PORT=${SIENNA_MOBILE_LOCAL_PORT:-18788}
mkdir -p "$STATE"
chmod 700 "$HOME_DIR" "$STATE"
[ -x "$PYTHON" ] || exit 1

if [ -f "$STATE/manager.pid" ]; then
    old_pid=$(cat "$STATE/manager.pid" 2>/dev/null || true)
    case "$old_pid" in ''|*[!0-9]*) old_pid=;; esac
    if [ -n "$old_pid" ] && kill -0 "$old_pid" 2>/dev/null; then
        exit 0
    fi
fi

GH_CONFIG_DIR=${GH_CONFIG_DIR:-}
export SIENNA_MANAGER_APP_ROOT="$ROOT" SIENNA_MOBILE_HOME="$HOME_DIR"
export SIENNA_DATA_DIR=${SIENNA_DATA_DIR:-"$HOME_DIR/data"}
export SIENNA_DB_PATH=${SIENNA_DB_PATH:-"$SIENNA_DATA_DIR/relay.db"}
export SIENNA_MOBILE_LOCAL_PORT="$PORT"
export WORKROOM_PROJECTS_ROOT=${WORKROOM_PROJECTS_ROOT:-"$HOME_DIR/projects"}
export GH_CONFIG_DIR
cd "$ROOT"
nohup env -i PATH="$PATH" HOME="${HOME:-/}" LANG="${LANG:-C.UTF-8}" \
    SIENNA_MANAGER_APP_ROOT="$ROOT" SIENNA_MOBILE_HOME="$HOME_DIR" \
    SIENNA_DATA_DIR="$SIENNA_DATA_DIR" SIENNA_DB_PATH="$SIENNA_DB_PATH" \
    SIENNA_MOBILE_LOCAL_PORT="$PORT" WORKROOM_PROJECTS_ROOT="$WORKROOM_PROJECTS_ROOT" \
    GH_CONFIG_DIR="$GH_CONFIG_DIR" \
    "$PYTHON" -m uvicorn server.mobile_manager:app --host 127.0.0.1 --port 18789 --no-proxy-headers \
    >>"$STATE/manager.log" 2>&1 </dev/null &
echo "$!" >"$STATE/manager.pid"
