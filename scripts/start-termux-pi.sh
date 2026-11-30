#!/bin/sh
set -eu
umask 077

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
pi=$(command -v "${PI_BIN:-pi}" || true)
if [ -z "$pi" ]; then
    pi="$HOME/.local/share/sienna-pi/node_modules/.bin/pi"
fi
[ -x "$pi" ] || { echo "找不到已安装的 Pi，请检查 Termux 的 PATH 或 PI_BIN。" >&2; exit 1; }

cd "$root"
exec python3 "$root/scripts/termux_pi.py" "$pi" "$@"
