"""Start the installed Pi CLI with a private, per-run Home API registry."""

import asyncio
from contextlib import AsyncExitStack
import os
from pathlib import Path
import sys
import tempfile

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


async def launch(settings_path, home, path, pi, args):
    executor = LocalExecutor(None, Path(settings_path), _api_environment())
    models = await pi_model_options(executor, prefer_active=True)
    if not models:
        print("小家没有可用的兼容 API 模型，请先在小家设置中保存连接与模型。", file=sys.stderr)
        return 1

    env = {name: os.environ[name] for name in (
        "TERM", "COLORTERM", "LANG", "LC_ALL", "TZ", "ANDROID_ROOT", "ANDROID_DATA",
        "TMPDIR", "SSL_CERT_FILE", "SSL_CERT_DIR",
    ) if name in os.environ}
    env.update(HOME=home, PATH=path)

    async with AsyncExitStack() as stack:
        profiles = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="sienna-termux-pi-")))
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

        sessions = profiles / "sessions"
        if not {"--no-session", "--session-dir"}.intersection(args):
            sessions = Path(home) / ".local/share/sienna-pi-terminal/sessions"
            sessions.mkdir(mode=0o700, parents=True, exist_ok=True)
        command = [
            pi, "--offline", "--no-approve", "--no-mcp", "--no-extensions",
            "--no-skills", "--no-prompt-templates", "--no-themes",
            "--agent-dir", str(profiles), "--session-dir", str(sessions),
            "--models", ",".join(f"{provider}/*" for provider in providers),
            *args,
        ]
        process = await asyncio.create_subprocess_exec(*command, env=env)
        try:
            return await process.wait()
        finally:
            if process.returncode is None:
                process.terminate()
                await process.wait()


def main():
    os.umask(0o077)
    try:
        return asyncio.run(launch(*sys.argv[1:5], sys.argv[5:]))
    except (OSError, ProviderError, RuntimeError, ValueError):
        print("独立 Pi 启动失败，请检查小家的 API 配置和 Termux 的 Pi 安装。", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
