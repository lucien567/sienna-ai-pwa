"""Launch Pi natively in Termux while Debian holds the upstream API credentials."""

import json
import os
from pathlib import Path
import selectors
import subprocess
import sys
import tempfile


_RELAY = r'''
config_home=${SIENNA_MOBILE_HOME:-"$HOME/.local/share/sienna-home"}
if [ -f "$config_home/config" ]; then
    set -a
    . "$config_home/config"
    set +a
fi
data_dir=${SIENNA_DATA_DIR:-"${SIENNA_MOBILE_HOME:-$config_home}/data"}
python=/root/sienna-ai-pwa/.venv-reading/bin/python
[ -x "$python" ] || { echo "找不到小家的 Debian Python 环境。" >&2; exit 1; }
exec "$python" -m server.termux_pi "$data_dir/provider-settings.json" "$1"
'''


def launch(pi, args):
    with tempfile.TemporaryDirectory(prefix="sienna-termux-pi-") as directory:
        profiles = Path(directory)
        relay = subprocess.Popen(
            ["proot-distro", "login", "--work-dir", os.getcwd(), "debian", "--",
             "sh", "-eu", "-c", _RELAY, "sh", directory],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True,
        )
        try:
            with selectors.DefaultSelector() as ready:
                ready.register(relay.stdout, selectors.EVENT_READ)
                if not ready.select(timeout=30) or relay.stdout.readline() != b"READY\n":
                    raise RuntimeError("Pi API relay did not start")

            providers = json.loads((profiles / "models.json").read_text())["providers"]
            sessions = profiles / "sessions"
            if not {"--no-session", "--session-dir"}.intersection(args):
                sessions = Path.home() / ".local/share/sienna-pi-terminal/sessions"
                sessions.mkdir(mode=0o700, parents=True, exist_ok=True)
            env = {name: os.environ[name] for name in (
                "HOME", "PATH", "PREFIX", "SHELL", "TERM", "COLORTERM", "LANG", "LC_ALL", "TZ",
                "ANDROID_ROOT", "ANDROID_DATA", "TMPDIR", "SSL_CERT_FILE", "SSL_CERT_DIR",
                "GH_CONFIG_DIR", "XDG_CONFIG_HOME", "SSH_AUTH_SOCK", "EDITOR", "VISUAL",
            ) if name in os.environ}
            result = subprocess.run([
                pi, "--offline", "--no-approve", "--no-mcp", "--no-extensions",
                "--no-skills", "--no-prompt-templates", "--no-themes",
                "--agent-dir", directory, "--session-dir", str(sessions),
                "--models", ",".join(f"{provider}/*" for provider in providers),
                *args,
            ], env=env)
            return result.returncode
        finally:
            relay.stdin.close()
            try:
                relay.wait(timeout=10)
            except subprocess.TimeoutExpired:
                relay.kill()
                relay.wait()
            relay.stdout.close()


if __name__ == "__main__":
    try:
        raise SystemExit(launch(sys.argv[1], sys.argv[2:]))
    except (OSError, RuntimeError, ValueError):
        print("独立 Pi 启动失败，请检查 Termux 和小家的 Debian 环境。", file=sys.stderr)
        raise SystemExit(1)
    except KeyboardInterrupt:
        raise SystemExit(130)
