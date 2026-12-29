#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
NODE=${SIWC_NODE_BIN:-$(command -v node || true)}
if [ -z "$NODE" ] && [ -x /data/data/com.termux/files/usr/bin/node ]; then
    NODE=/data/data/com.termux/files/usr/bin/node
fi
if [ -z "$NODE" ]; then
    echo "SIWC needs Node.js >=22.12. Set SIWC_NODE_BIN or install Node.js." >&2
    exit 1
fi
NPM_CLI="$(dirname -- "$NODE")/../lib/node_modules/npm/bin/npm-cli.js"
cd "$ROOT/server/siwc"
if [ -f "$NPM_CLI" ]; then
    "$NODE" "$NPM_CLI" ci --ignore-scripts --no-audit --no-fund
else
    npm ci --ignore-scripts --no-audit --no-fund
fi
