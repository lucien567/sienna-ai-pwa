"""Process cleanup adapted from AionsHome commit aeaa3fd57272817e22e3534c4d87c24cddd811e1."""

import asyncio
import os
import shutil
import subprocess
from collections.abc import Callable


async def terminate_process_tree(process) -> None:
    if process.returncode is not None:
        return
    if os.name == "nt" and getattr(process, "pid", None):
        killer = await asyncio.create_subprocess_exec(
            "taskkill",
            "/PID",
            str(process.pid),
            "/T",
            "/F",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            creationflags=0x08000000,
        )
        await killer.wait()
    if process.returncode is None:
        try:
            process.kill()
        except ProcessLookupError:
            pass
    await process.wait()


async def probe_local_cli(
    executable: str,
    args: list[str],
    *,
    logged_out: Callable[[bytes], bool],
    env: dict[str, str] | None = None,
) -> str:
    """Check the CLI without starting a chat or returning account details."""
    resolved = shutil.which(executable, path=env.get("PATH") if env is not None else None)
    if not resolved:
        return "missing"
    try:
        result = await asyncio.to_thread(
            subprocess.run, [resolved, *args], env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unavailable"
    if result.returncode == 0:
        return "ready"
    return "not_logged_in" if result.returncode == 1 and logged_out(result.stdout) else "unavailable"
