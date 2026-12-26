#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
umask 077
STATE=${SIENNA_MOBILE_HOME:-"$HOME/.local/share/sienna-home"}/run
mkdir -p "$STATE"
exec 9>"$STATE/service.lock"
flock -n 9 || { echo "Stop the services before updating" >&2; exit 1; }
cd "$ROOT"
[ "$(git branch --show-current)" = main ] || { echo "Switch to main before updating" >&2; exit 1; }
if ! git diff --quiet || ! git diff --cached --quiet; then
    echo "Commit or preserve tracked changes before updating" >&2
    exit 1
fi
git fetch origin main
git merge --ff-only --no-overwrite-ignore FETCH_HEAD
"$ROOT/.venv-reading/bin/python" -m pip install --no-deps http-ece==1.2.1
"$ROOT/.venv-reading/bin/python" -m pip install --only-binary=:all: -r requirements.txt -r requirements-reading-mcp.txt
sh "$ROOT/scripts/install-siwc.sh"
echo "Updated. Start the services when ready."
