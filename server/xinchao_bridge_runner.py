"""Start the vendored Xinchao Runtime Bridge with Home; leave all signals to upstream."""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
from collections.abc import Mapping
from pathlib import Path

_LOG = logging.getLogger(__name__)


def native_bridge_command(
    root: Path, env: Mapping[str, str], *, node: str | None = None,
) -> tuple[list[str], dict[str, str], Path] | None:
    """Reuse upstream Bridge in webhook mode when its existing tokens are configured."""
    if str(env.get("XINCHAO_BRIDGE_AUTOSTART", "true")).strip().lower() in {
        "0", "false", "no", "off",
    }:
        return None

    machine = str(env.get("XINCHAO_BRIDGE_MACHINE_TOKEN") or "").strip()
    webhook = str(env.get("XINCHAO_BRIDGE_WEBHOOK_TOKEN") or "").strip()
    if not machine and not webhook:
        return None
    if len(machine) < 24 or len(webhook) < 24 or machine == webhook:
        _LOG.warning("Native Xinchao Bridge not started: missing or invalid bridge tokens")
        return None

    cli = root / "vendor" / "xinchao-nian" / "bridge" / "src" / "cli.js"
    if not cli.is_file():
        _LOG.warning("Native Xinchao Bridge not started: vendored submodule not initialized")
        return None
    executable = node or shutil.which("node")
    if not executable:
        _LOG.warning("Native Xinchao Bridge not started: Node.js is unavailable")
        return None
    port = str(env.get("RELAY_PORT") or "8787").strip()
    if not port.isdecimal() or not 1 <= int(port) <= 65535:
        _LOG.warning("Native Xinchao Bridge not started: invalid RELAY_PORT")
        return None

    child_env = dict(env)
    child_env.update({
        "XINCHAO_BRIDGE_BASE_URL": str(
            env.get("XINCHAO_URL") or "http://127.0.0.1:18110"
        ).rstrip("/"),
        "XINCHAO_BRIDGE_INJECTOR_MODE": "webhook",
        "XINCHAO_BRIDGE_WEBHOOK_URL": f"http://127.0.0.1:{port}/xinchao/wake",
        "XINCHAO_BRIDGE_ACCEPT_SELF_SIGNALS": "true",
    })
    return [executable, str(cli), "run"], child_env, cli.parent.parent


async def run_native_bridge(root: Path, env: Mapping[str, str] | None = None) -> None:
    """Supervise upstream's one-stream CLI; never reinterpret or filter its signals."""
    command = native_bridge_command(root, env if env is not None else os.environ)
    if command is None:
        return
    args, child_env, workdir = command
    while True:
        process: asyncio.subprocess.Process | None = None
        try:
            process = await asyncio.create_subprocess_exec(
                *args, cwd=str(workdir), env=child_env,
            )
            _LOG.info("Native Xinchao Runtime Bridge started (pid=%s)", process.pid)
            exit_code = await process.wait()
            _LOG.warning("Native Xinchao Runtime Bridge exited (code=%s); restarting", exit_code)
        except asyncio.CancelledError:
            if process is not None and process.returncode is None:
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), timeout=5)
                except asyncio.TimeoutError:
                    process.kill()
                    await process.wait()
            raise
        except OSError:
            _LOG.warning("Could not launch native Xinchao Runtime Bridge; retrying", exc_info=True)
        await asyncio.sleep(10)
