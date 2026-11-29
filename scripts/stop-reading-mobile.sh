#!/bin/sh
set -eu
STATE=${SIENNA_MOBILE_HOME:-"$HOME/.local/share/sienna-home"}/run
[ -d "$STATE" ] || exit 0
exec 9>"$STATE/service.lock"
# A free lock also handles a stale PID after Android kills the session.
flock -n 9 && exit 0
pid=$(cat "$STATE/supervisor.pid" 2>/dev/null) || { echo "Service is starting or stopping; try again" >&2; exit 1; }
case "$pid" in ''|0|1|*[!0-9]*) echo "Invalid service PID" >&2; exit 1;; esac
if [ ! -r "/proc/$pid/cmdline" ] || ! tr '\000' '\n' <"/proc/$pid/cmdline" | grep -Eq '(^|/)start-reading-mobile\.sh$'; then
    echo "PID $pid is not the mobile supervisor" >&2
    exit 1
fi
kill "$pid"
flock -w 10 9 || { echo "Service has not stopped" >&2; exit 1; }
echo "Mobile services stopped"
