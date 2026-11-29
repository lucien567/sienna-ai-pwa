#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
STATE="$HOME/.local/state/sienna-reading"
cd "$ROOT"
[ "$(git branch --show-current)" = main ] || { echo "Switch to main before updating" >&2; exit 1; }
if ! git diff --quiet || ! git diff --cached --quiet; then
    echo "Commit or preserve tracked changes before updating" >&2
    exit 1
fi
for name in web mcp; do
    if [ -f "$STATE/$name.pid" ] && kill -0 "$(cat "$STATE/$name.pid")" 2>/dev/null; then
        echo "Stop the services before updating" >&2
        exit 1
    fi
done
git fetch origin main
git merge --ff-only --no-overwrite-ignore FETCH_HEAD
"$ROOT/.venv-reading/bin/python" -m pip install --no-deps http-ece==1.2.1
"$ROOT/.venv-reading/bin/python" -m pip install --only-binary=:all: -r requirements.txt -r requirements-reading-mcp.txt
echo "Updated. Start the services when ready."
