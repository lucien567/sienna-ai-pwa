"""Serve Home API profiles to the standalone Termux Pi process."""

import asyncio
from contextlib import AsyncExitStack
import os
from pathlib import Path
import sys

from server.integrations import LocalExecutor, ProviderError
from server.workroom_agents import _pi_base, _write_private, pi_model_options
from server.workroom_pi_transport import pi_api_transport


def _api_environment():
    return {
        f"{name.lower()}_compatible": {
            "base_url": os.environ.get(f"CLAUDE_{name}_BASE_URL", ""),
            "api_key": os.environ.get(f"CLAUDE_{name}_API_KEY", ""),
            "model": os.environ.get(f"CLAUDE_{name}_MODEL", ""),
            "vision_enabled": os.environ.get(f"CLAUDE_{name}_VISION", "").lower() in {"1", "true", "yes"},
        }
        for name in ("OPENAI", "ANTHROPIC")
    }


async def serve(settings_path, profiles):
    executor = LocalExecutor(None, Path(settings_path), _api_environment())
    models = await pi_model_options(executor, prefer_active=True)
    if not models:
        print("小家没有可用的兼容 API 模型，请先在小家设置中保存连接与模型。", file=sys.stderr)
        return 1

    profiles = Path(profiles)
    async with AsyncExitStack() as stack:
        providers = {}
        for model in models:
            anthropic = model["provider"] == "anthropic_compatible"
            base_url, token = await stack.enter_async_context(
                pi_api_transport(_pi_base(model), model["api_key"], anthropic=anthropic)
            )
            providers[model["id"]] = {
                "baseUrl": base_url,
                "api": "anthropic-messages" if anthropic else "openai-completions",
                "apiKey": token,
                "models": [{"id": model["model"], "name": model["label"], "reasoning": True,
                            "input": ["text", "image"] if model["vision_enabled"] else ["text"]}],
            }
        _write_private(profiles / "models.json", {"providers": providers})
        _write_private(profiles / "settings.json", {"defaultThinkingLevel": "off"})

        print("READY", flush=True)
        # The Termux launcher owns the write end and closes it when Pi exits.
        await asyncio.to_thread(sys.stdin.buffer.read)
        return 0


def main():
    os.umask(0o077)
    try:
        return asyncio.run(serve(*sys.argv[1:]))
    except (OSError, ProviderError, RuntimeError, ValueError):
        print("独立 Pi 启动失败，请检查小家的 API 配置和 Termux 的 Pi 安装。", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
