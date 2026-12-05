#!/bin/sh
set -eu
umask 077
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
CONFIG_HOME=${SIENNA_MOBILE_HOME:-"$HOME/.local/share/sienna-home"}
if [ -f "$CONFIG_HOME/config" ]; then
    set -a
    . "$CONFIG_HOME/config"
    set +a
fi
HOME_DIR=${SIENNA_MOBILE_HOME:-"$HOME/.local/share/sienna-home"}
STATE="$HOME_DIR/run"
PYTHON="$ROOT/.venv-reading/bin/python"
PORT=${SIENNA_MOBILE_LOCAL_PORT:-18788}
mkdir -p "$STATE"
chmod 700 "$HOME_DIR" "$STATE"
[ -x "$PYTHON" ] || exit 1

GH_CONFIG_DIR=${GH_CONFIG_DIR:-}
termux_info=$(command -v termux-info || true)
case "$termux_info" in
    */files/usr/bin/termux-info)
        termux_home="${termux_info%/usr/bin/termux-info}/home"
        WORKROOM_PROJECT_ROOT=${WORKROOM_PROJECT_ROOT:-"$termux_home/sienna-home-dev"}
        if [ -z "$GH_CONFIG_DIR" ] && [ -d "$termux_home/.config/gh" ]; then
            GH_CONFIG_DIR="$termux_home/.config/gh"
        fi
        ;;
esac
export SIENNA_MANAGER_APP_ROOT="$ROOT" SIENNA_MOBILE_HOME="$HOME_DIR"
export SIENNA_DATA_DIR=${SIENNA_DATA_DIR:-"$HOME_DIR/data"}
export SIENNA_DB_PATH=${SIENNA_DB_PATH:-"$SIENNA_DATA_DIR/relay.db"}
export SIENNA_MOBILE_LOCAL_PORT="$PORT"
export WORKROOM_PROJECT_ROOT=${WORKROOM_PROJECT_ROOT:-}
export GH_CONFIG_DIR
cd "$ROOT"
# If another detached manager session is already serving, leave it alone.
if [ -s "$STATE/manager-token" ]; then
    if "$PYTHON" - "$STATE/manager-token" <<'PY'
import sys
import urllib.request
from pathlib import Path
token = Path(sys.argv[1]).read_text(encoding="ascii").strip()
request = urllib.request.Request(
    "http://127.0.0.1:18789/health",
    headers={"X-Sienna-Manager-Token": token},
)
try:
    with urllib.request.urlopen(request, timeout=2) as response:
        raise SystemExit(0 if response.status == 200 else 1)
except Exception:
    raise SystemExit(1)
PY
    then
        exit 0
    fi
fi

printf '%s\n' "$$" >"$STATE/manager.pid"
exec env -i PATH="$PATH" HOME="${HOME:-/}" LANG="${LANG:-C.UTF-8}" \
    SIENNA_MANAGER_APP_ROOT="$ROOT" SIENNA_MOBILE_HOME="$HOME_DIR" \
    SIENNA_DATA_DIR="$SIENNA_DATA_DIR" SIENNA_DB_PATH="$SIENNA_DB_PATH" \
    SIENNA_MOBILE_LOCAL_PORT="$PORT" WORKROOM_PROJECT_ROOT="$WORKROOM_PROJECT_ROOT" \
    GH_CONFIG_DIR="$GH_CONFIG_DIR" \
    ANDROID_ROOT="${ANDROID_ROOT:-}" ANDROID_DATA="${ANDROID_DATA:-}" \
    ANDROID_ART_ROOT="${ANDROID_ART_ROOT:-}" ANDROID_I18N_ROOT="${ANDROID_I18N_ROOT:-}" \
    ANDROID_TZDATA_ROOT="${ANDROID_TZDATA_ROOT:-}" BOOTCLASSPATH="${BOOTCLASSPATH:-}" \
    DEX2OATBOOTCLASSPATH="${DEX2OATBOOTCLASSPATH:-}" \
    "$PYTHON" -m uvicorn server.mobile_manager:app --host 127.0.0.1 --port 18789 --no-proxy-headers \
    >>"$STATE/manager.log" 2>&1
