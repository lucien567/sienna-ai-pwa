#!/bin/sh
set -eu
umask 077

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
pi=$(command -v "${PI_BIN:-pi}" || true)
if [ -z "$pi" ]; then
    pi="$HOME/.local/share/sienna-pi/node_modules/.bin/pi"
fi
[ -x "$pi" ] || { echo "找不到已安装的 Pi，请检查 Termux 的 PATH 或 PI_BIN。" >&2; exit 1; }

exec proot-distro login --work-dir "$root" debian -- sh -eu -c '
    config_home=${SIENNA_MOBILE_HOME:-"$HOME/.local/share/sienna-home"}
    if [ -f "$config_home/config" ]; then
        set -a
        . "$config_home/config"
        set +a
    fi
    data_dir=${SIENNA_DATA_DIR:-"${SIENNA_MOBILE_HOME:-$config_home}/data"}
    python=/root/sienna-ai-pwa/.venv-reading/bin/python
    [ -x "$python" ] || { echo "找不到小家的 Debian Python 环境。" >&2; exit 1; }
    exec "$python" -m server.termux_pi "$data_dir/provider-settings.json" "$@"
' sh "$HOME" "$PATH" "$pi" "$@"
