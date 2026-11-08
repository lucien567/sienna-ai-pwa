"""Read-only Codex App Server MCP approval diagnostic for Home.

Does not call MCP tools or use real credentials. Prints approval modes only.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
from contextlib import suppress
from pathlib import Path

from server.codex_app_server import _TurnDeadline, _request, _write_json
from server.codex_chat import build_chat_environment, build_codex_command

_ROOT = Path(__file__).resolve().parents[1]


def _resolve_codex() -> str:
    candidate = os.environ.get("CODEX_BIN") or shutil.which("codex")
    if candidate:
        return candidate
    if sys.platform == "win32":
        result = subprocess.run(
            [
                "powershell.exe", "-NoProfile", "-Command",
                "(Get-AppxPackage -Name OpenAI.Codex | Select-Object -First 1).InstallLocation",
            ],
            capture_output=True, text=True, timeout=10, check=False,
        )
        root = result.stdout.strip()
        if root:
            exe = Path(root) / "app" / "resources" / "codex.exe"
            if exe.is_file():
                return str(exe)
    raise RuntimeError("Codex executable not found")


def _show_approval(label: str, config: object) -> bool:
    if not isinstance(config, dict):
        return False
    servers = config.get("mcp_servers") or config.get("mcpServers") or {}
    xinchao = servers.get("xinchao") if isinstance(servers, dict) else None
    if not isinstance(xinchao, dict):
        return False
    tools = xinchao.get("tools") or {}
    board = tools.get("board_post") if isinstance(tools, dict) else None
    print(f"{label}: Xinchao config FOUND")
    print("  default_tools_approval_mode:", xinchao.get("default_tools_approval_mode") or xinchao.get("defaultToolsApprovalMode"))
    print("  board_post approval_mode:", (board.get("approval_mode") or board.get("approvalMode")) if isinstance(board, dict) else None)
    return True


async def _run() -> None:
    os.environ["CODEX_BIN"] = _resolve_codex()
    # Only a placeholder is passed to this isolated diagnostic subprocess.
    # No MCP tool or external connection is invoked.
    os.environ["DYNAMIC_MIND_TOKEN"] = "diagnostic-placeholder"
    process = await asyncio.create_subprocess_exec(
        *build_codex_command(),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        cwd=str(_ROOT),
        env=build_chat_environment(),
        limit=8 * 1024 * 1024,
    )
    try:
        pending: list[dict] = []
        deadline = _TurnDeadline(30.0, 30.0)
        await _request(process, 1, "initialize", {
            "clientInfo": {"name": "home-mcp-diagnostic", "version": "1.0.0"},
            "capabilities": {"experimentalApi": True},
        }, pending, deadline)
        await _write_json(process.stdin, {"method": "initialized", "params": {}})
        result = await _request(process, 2, "config/read", {
            "includeLayers": True, "cwd": str(_ROOT),
        }, pending, deadline)
        print("config/read: SUCCESS")
        found = _show_approval("Effective config", result.get("config"))
        for i, layer in enumerate(result.get("layers") or []):
            if isinstance(layer, dict):
                found = _show_approval(f"Layer {i + 1}", layer.get("config")) or found
        if not found:
            print("Xinchao approval config: NOT VISIBLE in config/read")
            print("This is inconclusive; do not infer that MCP access is disabled.")
    except Exception as error:
        print("Diagnostic failed:", type(error).__name__, str(error)[:250])
    finally:
        with suppress(ProcessLookupError):
            process.kill()
        with suppress(Exception):
            await asyncio.wait_for(process.wait(), timeout=5)


if __name__ == "__main__":
    asyncio.run(_run())
