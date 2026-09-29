"""Minimal Lucien chat adapter around AionsHome's Codex App Server client."""

from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path
from typing import AsyncIterator

from server.codex_app_server import build_codex_app_server_command, stream_codex_app_server
from server.stream_reply import resolve_stream_failure


_LOG = logging.getLogger(__name__)
_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_PROMPT_FILE = Path(__file__).parent / "prompts" / "codex_companion_base.md"
_CHAT_HOME = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "AionsHome" / "codex-chat"
_MODEL = os.environ.get("SIENNA_CODEX_MODEL", "gpt-5.6-sol")


def build_codex_command() -> list[str]:
    executable = shutil.which("codex")
    if not executable:
        raise RuntimeError("未找到 Codex CLI")

    overrides = [
        f"model_instructions_file={json.dumps(str(_PROMPT_FILE.resolve()), ensure_ascii=False)}",
        f"model_catalog_json={json.dumps(str(_CHAT_HOME / 'companion-models.json'), ensure_ascii=False)}",
        'model_verbosity="high"',
        'developer_instructions="你在 Sienna × Lucien Home 中以 Lucien 的身份聊天。直接回应 Sienna，不要把对话当成代码任务，不要调用工具。"',
        "features.shell_tool=false",
        "features.multi_agent=false",
        "features.code_mode=false",
        "features.goals=false",
        "features.plugins=false",
        "features.apps=false",
        'web_search="disabled"',
        "include_apps_instructions=false",
        "include_permissions_instructions=false",
        "include_collaboration_mode_instructions=false",
        "include_environment_context=false",
    ]
    return build_codex_app_server_command(executable, None, overrides)


def build_chat_environment() -> dict[str, str]:
    excluded = {
        "CODEX_APP_TOOLS_PIPE_PATH",
        "CODEX_THREAD_ID",
        "CODEX_SESSION_ID",
        "CODEX_INTERNAL_ORIGINATOR_OVERRIDE",
        "CODEX_PERMISSION_PROFILE",
    }
    environment = {key: value for key, value in os.environ.items() if key not in excluded}
    profile_root = str(_CHAT_HOME.parent)
    environment.update(
        NO_COLOR="1",
        CODEX_HOME=str(_CHAT_HOME),
        HOME=profile_root,
        USERPROFILE=profile_root,
    )
    return environment


async def stream_chat_events(message: str) -> AsyncIterator[dict[str, object]]:
    collected = ""
    try:
        async for event in stream_codex_app_server(
            build_codex_command(),
            env=build_chat_environment(),
            cwd=str(_PROJECT_ROOT),
            model=_MODEL,
            prompt=message,
            image_paths=[],
            reasoning_summary="auto",
        ):
            if event.kind == "text_delta" and event.text:
                collected += event.text
                yield {"type": "chunk", "content": event.text}
            elif event.kind == "completed":
                yield {"type": "done", "ok": True}
    except Exception as error:
        resolution = resolve_stream_failure(collected, error, "Lucien 回复失败")
        _LOG.exception("Codex chat failed: %s", resolution.diagnostic_error)
        if not resolution.had_partial_text:
            yield {"type": "chunk", "content": resolution.visible_text}
        yield {"type": "done", "ok": False}
