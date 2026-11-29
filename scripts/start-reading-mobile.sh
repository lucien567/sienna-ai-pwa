#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
CONFIG="$HOME/.config/sienna-reading/config"
STATE="$HOME/.local/state/sienna-reading"
[ -f "$CONFIG" ] || { echo "Missing $CONFIG; see docs/reading-mcp-android.md" >&2; exit 1; }
. "$CONFIG"
: "${SIENNA_DB_PATH:?Set SIENNA_DB_PATH in config}"
: "${RELAY_SECRET:?Set RELAY_SECRET in config}"
: "${READING_MCP_TOKEN:?Set READING_MCP_TOKEN in config}"
export SIENNA_DB_PATH RELAY_SECRET READING_MCP_TOKEN
PYTHON="$ROOT/.venv-reading/bin/python"
[ -x "$PYTHON" ] || { echo "Install dependencies first; see docs/reading-mcp-android.md" >&2; exit 1; }
mkdir -p "$STATE" "$(dirname -- "$SIENNA_DB_PATH")"
chmod 700 "$STATE"
for name in web mcp; do
    if [ -f "$STATE/$name.pid" ] && kill -0 "$(cat "$STATE/$name.pid")" 2>/dev/null; then
        echo "$name may already be running; stop it first" >&2
        exit 1
    fi
done
cd "$ROOT"
"$PYTHON" -c 'import os; from server.reading import ReadingLibrary; from server.reading_mcp import create_app; p=os.environ["SIENNA_DB_PATH"]; create_app(p, os.environ["READING_MCP_TOKEN"]); ReadingLibrary(p).initialize()'
nohup "$PYTHON" -m uvicorn server.main:app --host 127.0.0.1 --port 8787 >"$STATE/web.log" 2>&1 &
web_pid=$!
echo "$web_pid" >"$STATE/web.pid"
nohup "$PYTHON" -m server.reading_mcp >"$STATE/mcp.log" 2>&1 &
mcp_pid=$!
echo "$mcp_pid" >"$STATE/mcp.pid"
sleep 2
if ! kill -0 "$web_pid" 2>/dev/null || ! kill -0 "$mcp_pid" 2>/dev/null; then
    kill "$web_pid" "$mcp_pid" 2>/dev/null || true
    rm -f "$STATE/web.pid" "$STATE/mcp.pid"
    echo "Startup failed; inspect $STATE/web.log and $STATE/mcp.log" >&2
    exit 1
fi
echo "Web: http://127.0.0.1:8787/#/reading"
echo "MCP: http://127.0.0.1:18111/mcp"
echo "Logs: $STATE"
