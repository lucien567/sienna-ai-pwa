#!/bin/sh
set -eu
umask 077
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
HOME_DIR=${SIENNA_MOBILE_HOME:-"$HOME/.local/share/sienna-home"}
STATE="$HOME_DIR/run"
mkdir -p "$STATE"
chmod 700 "$HOME_DIR" "$STATE"
exec 9>"$STATE/service.lock"
flock -n 9 || { echo "Sienna Home is already running" >&2; exit 1; }
exec >>"$STATE/supervisor.log" 2>&1

# Optional shell configuration is kept outside the checkout.
if [ -f "$HOME_DIR/config" ]; then
    set -a
    . "$HOME_DIR/config"
    set +a
fi
# Debian can invoke the Termux executable while keeping its own service HOME.
# Reuse the Termux CLI profile in place when an override was not supplied.
if [ -z "${CODEX_HOME:-}" ]; then
    codex_bin=$(command -v "${CODEX_BIN:-codex}" || true)
    case "$codex_bin" in
        */files/usr/bin/codex)
            termux_codex_home="${codex_bin%/usr/bin/codex}/home/.codex"
            if [ -d "$termux_codex_home" ]; then
                CODEX_HOME="$termux_codex_home"
                export CODEX_HOME
            fi
            ;;
    esac
fi
termux_info=$(command -v termux-info || true)
case "$termux_info" in
    */files/usr/bin/termux-info)
        termux_home="${termux_info%/usr/bin/termux-info}/home"
        if [ -z "${GH_CONFIG_DIR:-}" ] && [ -d "$termux_home/.config/gh" ]; then
            GH_CONFIG_DIR="$termux_home/.config/gh"
            export GH_CONFIG_DIR
        fi
        bundled_pi="$termux_home/.local/share/sienna-pi/node_modules/.bin/pi"
        if [ -z "${PI_BIN:-}" ] && [ -x "$bundled_pi" ]; then
            PI_BIN="$bundled_pi"
            export PI_BIN
        fi
        ;;
esac
WORKROOM_PROJECTS_ROOT=${WORKROOM_PROJECTS_ROOT:-"$HOME_DIR/projects"}
mkdir -p "$WORKROOM_PROJECTS_ROOT"
export WORKROOM_PROJECTS_ROOT

SIENNA_DATA_DIR=${SIENNA_DATA_DIR:-"$HOME_DIR/data"}
SIENNA_DB_PATH=${SIENNA_DB_PATH:-"$SIENNA_DATA_DIR/relay.db"}
SIENNA_MOBILE_LOCAL_PORT=${SIENNA_MOBILE_LOCAL_PORT:-18788}
case "$SIENNA_MOBILE_LOCAL_PORT" in
    ''|*[!0-9]*) echo "Invalid mobile port"; exit 1 ;;
esac
PYTHON="$ROOT/.venv-reading/bin/python"
[ -x "$PYTHON" ] || { echo "Install dependencies first; see docs/reading-mcp-android.md"; exit 1; }
mkdir -p "$SIENNA_DATA_DIR" "$(dirname -- "$SIENNA_DB_PATH")"
chmod 700 "$SIENNA_DATA_DIR"

local_secret() {
    "$PYTHON" - "$1" <<'PY'
import secrets
import sys
from pathlib import Path

path = Path(sys.argv[1])
if not path.exists():
    with path.open("x", encoding="ascii") as file:
        file.write(secrets.token_urlsafe(32) + "\n")
print(path.read_text(encoding="ascii").strip())
PY
}
RELAY_SECRET=$(local_secret "$HOME_DIR/relay-secret")
READING_MCP_TOKEN=${READING_MCP_TOKEN:-$(local_secret "$HOME_DIR/reading-mcp-token")}
export RELAY_SECRET READING_MCP_TOKEN SIENNA_DATA_DIR SIENNA_DB_PATH SIENNA_MOBILE_LOCAL_PORT

cd "$ROOT"
# The update/recovery manager is independent from this supervisor. It survives
# ordinary PWA restarts and is deliberately optional for emergency startup.
sh "$ROOT/scripts/start-mobile-manager.sh" || echo "Mobile version manager did not start; app startup will continue"
web_pid=
mcp_pid=
cleanup() {
    trap - EXIT HUP INT TERM
    [ -z "$web_pid" ] || kill "$web_pid" 2>/dev/null || true
    [ -z "$mcp_pid" ] || kill "$mcp_pid" 2>/dev/null || true
    [ -z "$web_pid" ] || wait "$web_pid" 2>/dev/null || true
    [ -z "$mcp_pid" ] || wait "$mcp_pid" 2>/dev/null || true
    rm -f "$STATE/supervisor.pid"
}
trap cleanup EXIT
trap 'exit 0' HUP INT TERM
printf '%s\n' "$$" >"$STATE/supervisor.pid"
"$PYTHON" -c 'import os; from server.reading import ReadingLibrary; from server.reading_mcp import create_app; p=os.environ["SIENNA_DB_PATH"]; create_app(p, os.environ["READING_MCP_TOKEN"]); ReadingLibrary(p).initialize()'
"$PYTHON" -m uvicorn server.main:app --host 127.0.0.1 --port "$SIENNA_MOBILE_LOCAL_PORT" --no-proxy-headers >"$STATE/web.log" 2>&1 &
web_pid=$!
"$PYTHON" -m server.reading_mcp >"$STATE/mcp.log" 2>&1 &
mcp_pid=$!
while kill -0 "$web_pid" 2>/dev/null && kill -0 "$mcp_pid" 2>/dev/null; do
    sleep 1
done
echo "A service exited; check $STATE/web.log and mcp.log"
exit 1
