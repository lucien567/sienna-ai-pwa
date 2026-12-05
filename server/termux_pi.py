"""Serve Home API profiles to the standalone Termux Pi process."""

import asyncio
import hashlib
from contextlib import AsyncExitStack
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

from server.integrations import LocalExecutor, ProviderError
from server.workroom_agents import _write_private
from server.termux_pi_transport import pi_api_transport


async def pi_model_options(executor):
    models = []
    for provider in await executor.settings():
        kind = provider["provider_id"]
        if kind not in {"openai_compatible", "anthropic_compatible"}:
            continue
        candidates = provider["profiles"] or ([provider] if provider["ready"] else [])
        candidates = sorted(candidates, key=lambda profile: profile.get("id") != provider["active_profile_id"])
        for profile in candidates:
            config = executor._config(kind, profile.get("id", "")) or {}
            if not (config.get("api_key") and config.get("model")):
                continue
            model_id = str(config["model"])
            suffix = hashlib.sha256(f"{kind}:{profile.get('id', '')}".encode()).hexdigest()[:24]
            hostname = urlsplit(config["base_url"]).hostname or "API"
            models.append({
                "id": f"pi-{suffix}", "label": f"{model_id} · {hostname}",
                "model": model_id, "provider": kind,
                "base_url": config["base_url"], "api_key": config["api_key"],
                "vision_enabled": config.get("vision_enabled") is True,
            })
    return models


def _pi_base(config):
    base = config["base_url"].rstrip("/")
    if config["provider"] == "anthropic_compatible":
        return base.removesuffix("/messages").removesuffix("/v1")
    base = base.removesuffix("/chat/completions")
    return base if base.endswith("/v1") else f"{base}/v1"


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
    models = await pi_model_options(executor)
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
