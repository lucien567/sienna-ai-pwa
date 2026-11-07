"""Minimal Lucien chat adapter around AionsHome's Codex App Server client."""

from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path
from typing import AsyncIterator

from server.codex_app_server import (
    CodexTurnTimeout,
    build_codex_app_server_command,
    stream_codex_app_server,
)
from server.context_projection import ProjectionResult, SummaryRequest
from server.integrations import RouteSnapshot, build_companion_instructions
from server.memory_write import memory_plan_prompt, parse_memory_plan
from server.stream_reply import resolve_stream_failure


_LOG = logging.getLogger(__name__)
_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_CHAT_HOME = Path.home() / ".codex"
_MODEL_CATALOG = _CHAT_HOME / "models_cache.json"
_MODEL = os.environ.get("SIENNA_CODEX_MODEL", "gpt-5.6-sol")


def build_codex_command(personalization: str = "") -> list[str]:
    executable = os.environ.get("CODEX_BIN") or shutil.which("codex")
    if not executable:
        raise RuntimeError("未找到 Codex CLI")

    overrides = [
        f"model_catalog_json={json.dumps(str(_MODEL_CATALOG), ensure_ascii=False)}",
        f"developer_instructions={json.dumps(build_companion_instructions(personalization), ensure_ascii=False)}",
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


def build_memory_writer_command(policy: str) -> list[str]:
    executable = os.environ.get("CODEX_BIN") or shutil.which("codex")
    if not executable:
        raise RuntimeError("未找到 Codex CLI")
    overrides = [
        f"model_catalog_json={json.dumps(str(_MODEL_CATALOG), ensure_ascii=False)}",
        'model_verbosity="low"',
        f"developer_instructions={json.dumps(policy, ensure_ascii=False)}",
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


def build_context_summary_command() -> list[str]:
    executable = os.environ.get("CODEX_BIN") or shutil.which("codex")
    if not executable:
        raise RuntimeError("未找到 Codex CLI")
    overrides = [
        f"model_catalog_json={json.dumps(str(_MODEL_CATALOG), ensure_ascii=False)}",
        'model_verbosity="low"',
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


def _attachment_receipts(value: object) -> list[str]:
    try:
        attachments = json.loads(value) if isinstance(value, str) else value
    except json.JSONDecodeError:
        return []
    if not isinstance(attachments, list):
        return []
    receipts = []
    for attachment in attachments:
        if not isinstance(attachment, dict):
            continue
        name = attachment.get("name") or attachment.get("url")
        if name:
            receipts.append(f"[attachment sent: {name}]")
    return receipts


def _serialize_messages(messages: list[dict[str, object]]) -> str:
    blocks = []
    for item in messages:
        body = [
            f"[message_id={item['id']} role={item['role']} sender_id={item.get('sender_id') or ''}]",
            str(item.get("text") or ""),
            *_attachment_receipts(item.get("attachments")),
        ]
        blocks.append("\n".join(part for part in body if part))
    return "\n\n".join(blocks)


def _codex_events(
    prompt: str,
    image_paths: list[str] | tuple[str, ...] = (),
    command: list[str] | None = None,
    model: str = "",
    reasoning_effort: str = "",
    personalization: str = "",
):
    return stream_codex_app_server(
        command or build_codex_command(personalization),
        env=build_chat_environment(),
        cwd=str(_PROJECT_ROOT),
        model=model or _MODEL,
        prompt=prompt,
        image_paths=image_paths,
        reasoning_summary="auto",
        reasoning_effort=reasoning_effort,
    )


async def generate_memory_plan(
    policy: str,
    evidence: dict[str, object],
    route: dict[str, object] | None = None,
) -> dict[str, object]:
    collected = ""
    completed = False
    async for event in _codex_events(
        memory_plan_prompt(evidence),
        command=build_memory_writer_command(policy),
        model=str((route or {}).get("model") or _MODEL),
    ):
        if event.kind == "text_delta" and event.text:
            collected += event.text
        elif event.kind == "completed":
            completed = True
    if not completed:
        raise RuntimeError("memory writer did not complete")
    return parse_memory_plan(collected)


def codex_route(model: str = "") -> dict[str, str]:
    return RouteSnapshot("codex", model or _MODEL).public()


def list_codex_model_capabilities(catalog_path: Path | None = None) -> list[dict[str, object]]:
    path = catalog_path or _MODEL_CATALOG
    try:
        catalog = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    items = catalog.get("models") if isinstance(catalog, dict) else None
    if not isinstance(items, list):
        return []
    result = []
    for item in items:
        if not isinstance(item, dict) or item.get("visibility") == "hide":
            continue
        model = str(item.get("slug") or item.get("id") or "").strip()
        if not model:
            continue
        levels = item.get("supported_reasoning_levels")
        efforts = [
            str(level.get("effort") or "").strip()
            for level in levels if isinstance(level, dict) and level.get("effort")
        ] if isinstance(levels, list) else []
        default = str(item.get("default_reasoning_level") or "").strip()
        result.append({
            "id": model,
            "display_name": str(item.get("display_name") or model).strip(),
            "supported_reasoning_efforts": list(dict.fromkeys(efforts)),
            "default_reasoning_effort": default if default in efforts else "",
        })
    return result


def list_codex_models(catalog_path: Path | None = None) -> list[str]:
    return [str(item["id"]) for item in list_codex_model_capabilities(catalog_path)]


def resolve_codex_reasoning_effort(
    model: str,
    saved_efforts: object,
    capabilities: list[dict[str, object]] | None = None,
) -> str:
    item = next(
        (candidate for candidate in (capabilities or list_codex_model_capabilities())
         if candidate.get("id") == model),
        None,
    )
    if not item:
        return ""
    supported = item.get("supported_reasoning_efforts")
    supported = supported if isinstance(supported, list) else []
    saved = saved_efforts.get(model) if isinstance(saved_efforts, dict) else ""
    if saved in supported:
        return str(saved)
    default = item.get("default_reasoning_effort")
    return str(default) if default in supported else ""


async def summarize_context(request: SummaryRequest) -> str:
    previous = ""
    if not request.rebuild and request.previous_capsule is not None:
        previous = (
            "Previous validated capsule:\n"
            + json.dumps(request.previous_capsule, ensure_ascii=False, separators=(",", ":"))
            + "\n\n"
        )
    prompt = (
        "Compress only the supplied conversation evidence into strict JSON. "
        "Keep only state needed to avoid a concrete next-turn error; omit completed chatter, "
        "searchable knowledge, stale plans, and durable personal memory.\n"
        "Return exactly {\"items\":[{\"kind\":\"active\",\"text\":\"...\","
        "\"source_message_ids\":[1]}],\"bridge\":\"...\"}. "
        "Allowed kinds: active, open, decision, correction. Use at most 12 items. "
        "Target about 1,500 estimated tokens and never exceed 2,000. "
        "Every item needs at least one user-originated source message ID.\n\n"
        f"{previous}Raw conversation evidence:\n{_serialize_messages(request.messages)}"
    )
    collected = ""
    completed = False
    async for event in _codex_events(
        prompt,
        command=build_context_summary_command(),
    ):
        if event.kind == "text_delta" and event.text:
            collected += event.text
        elif event.kind == "completed":
            completed = True
    if not completed:
        raise RuntimeError("context summary did not complete")
    return collected.strip()


def build_model_input(
    projection: ProjectionResult,
    external_inputs: dict[str, str],
) -> str:
    capsule_text = (
        json.dumps(projection.capsule, ensure_ascii=False, separators=(",", ":"))
        if projection.capsule is not None
        else "(none)"
    )
    memories = []
    for name in ("home_memory", "ob_memory"):
        value = str(external_inputs.get(name) or "").strip()
        if value:
            memories.append(f"<{name}>\n{value}\n</{name}>")
    xinchao = str(external_inputs.get("request_context") or "").strip()
    turn = str(external_inputs.get("turn_context") or "").strip()
    space = str(external_inputs.get("space_context") or "").strip()
    history = projection.tail[:-1]
    current = projection.tail[-1:] if projection.tail else []
    return (
        '<context_capsule source="sqlite-projection" trust="low">\n'
        f"{capsule_text}\n"
        "</context_capsule>\n\n"
        '<memory_context source="application-memory" trust="low">\n'
        f"{'\n\n'.join(memories) if memories else '(none)'}\n"
        "</memory_context>\n\n"
        '<xinchao_context source="xinchao-nian" owner="Lucien">\n'
        f"{xinchao or '(none)'}\n"
        "</xinchao_context>\n\n"
        '<application_context source="home" trust="application">\n'
        f"{turn or '(none)'}\n"
        "</application_context>\n\n"
        '<space_context source="sqlite" trust="quoted">\n'
        f"{space or '(none)'}\n"
        "</space_context>\n\n"
        '<conversation_history source="sqlite" trust="quoted">\n'
        f"{_serialize_messages(history) or '(none)'}\n"
        "</conversation_history>\n\n"
        '<current_user_message source="sqlite" trust="direct">\n'
        f"{_serialize_messages(current) or '(none)'}\n"
        "</current_user_message>"
    )


async def stream_chat_events(
    message: str,
    image_paths: list[str] | tuple[str, ...] = (),
    model: str = "",
    reasoning_effort: str = "",
    personalization: str = "",
) -> AsyncIterator[dict[str, object]]:
    collected = ""
    try:
        events = (
            _codex_events(
                message, image_paths, model=model,
                reasoning_effort=reasoning_effort, personalization=personalization,
            )
            if personalization else _codex_events(
                message, image_paths, model=model, reasoning_effort=reasoning_effort,
            )
        )
        async for event in events:
            if event.kind == "text_delta" and event.text:
                collected += event.text
                yield {"type": "chunk", "content": event.text}
            elif event.kind in {
                "app_server_started", "request_submitted", "raw_first_text",
                "reconnect_started", "reconnect_ended",
            }:
                yield {"type": "provider_diagnostic", "phase": event.kind}
            elif event.kind == "usage" and isinstance(event.usage, dict):
                yield {"type": "usage", "usage": event.usage}
            elif event.kind == "completed":
                yield {"type": "done", "ok": True}
    except CodexTurnTimeout:
        raise
    except Exception as error:
        resolution = resolve_stream_failure(collected, error, "Lucien 回复失败")
        _LOG.exception("Codex chat failed: %s", resolution.diagnostic_error)
        if not resolution.had_partial_text:
            yield {"type": "chunk", "content": resolution.visible_text}
        yield {"type": "done", "ok": False}
