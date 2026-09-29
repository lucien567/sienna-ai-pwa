"""Process cleanup adapted from AionsHome commit aeaa3fd57272817e22e3534c4d87c24cddd811e1."""

import asyncio
import os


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
