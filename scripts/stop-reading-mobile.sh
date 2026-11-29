#!/bin/sh
set -eu
STATE="$HOME/.local/state/sienna-reading"
for name in web mcp; do
    pidfile="$STATE/$name.pid"
    [ -f "$pidfile" ] || continue
    pid=$(cat "$pidfile")
    case "$pid" in ''|*[!0-9]*) echo "Invalid PID in $pidfile" >&2; exit 1;; esac
    if kill -0 "$pid" 2>/dev/null; then
        case "$name" in web) expected='server.main:app';; mcp) expected='server.reading_mcp';; esac
        if [ ! -r "/proc/$pid/cmdline" ] || ! tr '\000' ' ' <"/proc/$pid/cmdline" | grep -Fq -- "$expected"; then
            echo "PID $pid is not the expected $name process; not stopping it" >&2
            exit 1
        fi
        kill "$pid"
        for attempt in 1 2 3 4 5; do
            kill -0 "$pid" 2>/dev/null || break
            sleep 1
        done
        if kill -0 "$pid" 2>/dev/null; then
            echo "$name has not stopped; PID file retained" >&2
            exit 1
        fi
        echo "Stopped $name (PID $pid)"
    fi
    rm -f "$pidfile"
done
