"""Codex App Server for the mobile development workroom."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from urllib.parse import urlsplit

from server.codex_chat import (
    build_chat_environment,
    codex_cli_status,
    codex_route,
    list_codex_models,
)
from server.workroom_tools import (
    COMMAND_APPROVAL_DESCRIPTION, TOOLS, command_tool, file_tool, stop_process, test_command_name,
)

_CODEX_REASONING = {"none", "minimal", "low", "medium", "high", "xhigh"}
_APPROVAL_METHODS = {
    "item/commandExecution/requestApproval",
    "item/fileChange/requestApproval",
    "item/permissions/requestApproval",
}


def responses_config(base_url, api_key):
    base = base_url.strip().rstrip("/")
    key = api_key.strip()
    try:
        url = urlsplit(base)
        local = url.hostname in {"localhost", "127.0.0.1", "::1"}
        if (not base.isprintable() or " " in base or not key or not key.isascii() or not key.isprintable()
                or not url.hostname or url.username or url.password or "?" in base or "#" in base
                or (url.scheme != "https" and not (local and url.scheme == "http"))):
            return None
        url.port  # Validate malformed ports before passing the URL to either client.
    except ValueError:
        return None
    base = base.removesuffix("/responses")
    return (base if base.endswith("/v1") else f"{base}/v1", key)


def responses_ca_file():
    configured = os.environ.get("CODEX_CA_CERTIFICATE", "").strip()
    if configured:
        return configured
    termux_info = shutil.which("termux-info")
    if termux_info:
        bundle = Path(termux_info).resolve().parent.parent / "etc/tls/cert.pem"
        if bundle.is_file():
            return str(bundle)
    return None


def responses_available(connection):
    return bool(connection and shutil.which(os.environ.get("CODEX_BIN") or "codex"))


async def agent_options(connection):
    official = await codex_cli_status() == "ready"
    models = [
        {"id": model, "label": model}
        for model in dict.fromkeys([codex_route()["model"], *list_codex_models()])
    ] if official else []
    return {"official": official, "responses": responses_available(connection)}, models


def write_private_json(path, data):
    temporary = path.with_suffix(".tmp")
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False)
    os.replace(temporary, path)


def _codex_thread_params(project, tools):
    root = str(Path(project).resolve())
    return {
        "cwd": root,
        "sandbox": "workspace-write" if tools else "read-only",
        "runtimeWorkspaceRoots": [root],
    }


@asynccontextmanager
async def _agent_process(command, directory, environment):
    process = await asyncio.create_subprocess_exec(
        *command, cwd=directory, env=environment, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True, limit=32 * 1024 * 1024,
    )
    try:
        yield process
    finally:
        process.stdin.close()
        await stop_process(process, graceful=True)


async def _send(process, value):
    process.stdin.write((json.dumps(value, ensure_ascii=False) + "\n").encode())
    await asyncio.wait_for(process.stdin.drain(), timeout=5)


async def _next(process, stop):
    read = asyncio.create_task(process.stdout.readline())
    cancelled = asyncio.create_task(stop.wait())
    try:
        done, _ = await asyncio.wait({read, cancelled}, timeout=300, return_when=asyncio.FIRST_COMPLETED)
        if cancelled in done:
            return None
        if read not in done:
            raise RuntimeError("Agent 连接长时间无响应")
        line = read.result()
        if not line:
            raise RuntimeError("Agent 进程意外退出")
        try:
            value = json.loads(line)
        except ValueError:
            return {}
        return value if isinstance(value, dict) else {}
    finally:
        for task in (read, cancelled):
            task.cancel()
        await asyncio.gather(read, cancelled, return_exceptions=True)


def _metric_fields(**values):
    return {key: value for key, value in values.items() if type(value) is int and value >= 0}


async def _emit_test_result(emit, test, exit_code):
    if test and type(exit_code) is int:
        await emit("test_result", json.dumps({"tool": test, "passed": exit_code == 0}))


async def _interrupt(process, thread, turn_id):
    with suppress(OSError, RuntimeError, TimeoutError):
        async with asyncio.timeout(1):
            await _send(process, {"id": 4, "method": "turn/interrupt",
                                  "params": {"threadId": thread, "turnId": turn_id}})
            while record := await _next(process, asyncio.Event()):
                if record.get("method") == "turn/completed" or (
                    record.get("id") == 4 and "error" in record
                ):
                    break


async def _codex(session, project, prompt, tools, model, emit, stop, directory, approve, images=(), *, connection=None):
    executable = os.environ.get("CODEX_BIN") or "codex"
    reasoning = session.get("reasoning", "medium")
    env = build_chat_environment()
    key_name = "WORKROOM_RESPONSES_API_KEY"
    provider = "openai"
    provider_options = []
    if session.get("channel") == "responses":
        if connection is None:
            raise RuntimeError("Responses API connection unavailable")
        base, key = connection
        provider = "sienna_responses"
        env[key_name] = key
        if ca_file := responses_ca_file():
            env["CODEX_CA_CERTIFICATE"] = ca_file
        provider_options = [
            "-c", f'model_providers.{provider}.name="Workroom Responses API"',
            "-c", f"model_providers.{provider}.base_url={json.dumps(base)}",
            "-c", f'model_providers.{provider}.wire_api="responses"',
            "-c", f'model_providers.{provider}.env_key="{key_name}"',
            "-c", f"model_providers.{provider}.requires_openai_auth=false",
        ]
    # This session does not load the chat adapter's persona or memory.
    command = [
        executable, *provider_options, "-c", f'model_provider="{provider}"',
        "-c", "features.plugins=false", "-c", "features.apps=false",
        "-c", "features.hooks=false", "-c", "features.multi_agent=false",
        "-c", 'web_search="disabled"', "-c", "mcp_servers={}",
        "-c", f"sandbox_workspace_write.writable_roots={json.dumps([str(Path(project).resolve())])}",
        "-c", "sandbox_workspace_write.network_access=false",
        "-c", "features.shell_tool=false", "app-server", "--stdio",
    ]
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    thread_file = directory / "codex-thread.json"
    saved = json.loads(thread_file.read_text()) if thread_file.exists() else ""
    async with _agent_process(command, project, env) as process:
        async def request(number, method, params):
            await _send(process, {"id": number, "method": method, "params": params})
            while (record := await _next(process, stop)) is not None:
                if record.get("id") == number:
                    if "error" in record:
                        raise RuntimeError("Codex 未能建立开发会话，请检查模型和工作区权限")
                    return record.get("result") or {}
            return None

        initialized = await request(1, "initialize", {
            "clientInfo": {"name": "sienna_developer_workroom", "version": "1.0.0"},
            "capabilities": {"experimentalApi": True},
        })
        if initialized is None:
            return
        await _send(process, {"method": "initialized", "params": {}})
        params = {
            **_codex_thread_params(project, tools), "model": model, "modelProvider": provider, "approvalPolicy": "never",
            "developerInstructions": (
                "You are in the Sienna development workroom. Use workroom_file for project files and "
                "workroom_command for commands when enabled. " + COMMAND_APPROVAL_DESCRIPTION
            ),
        }
        if saved:
            params.update(threadId=saved, excludeTurns=True)
        else:
            params["dynamicTools"] = TOOLS
        created = await request(2, "thread/resume" if saved else "thread/start", params)
        if created is None:
            return
        thread = str((created.get("thread") or {}).get("id") or "")
        if not thread:
            raise RuntimeError("Codex 未返回开发会话")
        write_private_json(thread_file, thread)
        turn = {"threadId": thread, "input": [{"type": "text", "text": prompt},
                *({"type": "localImage", "path": item["path"]} for item in images)]}
        if reasoning in _CODEX_REASONING:
            turn["effort"] = reasoning
        await _send(process, {"id": 3, "method": "turn/start", "params": turn})
        turn_id = ""
        pending_text = {}
        unphased = ""

        async def flush_unphased(kind="progress"):
            nonlocal unphased
            if unphased:
                await emit(kind, unphased)
                unphased = ""

        while True:
            record = await _next(process, stop)
            if record is None:
                await flush_unphased()
                for chunks in pending_text.values():
                    await emit("progress", "".join(chunks))
                if turn_id:
                    await _interrupt(process, thread, turn_id)
                return
            method = record.get("method")
            params = record.get("params") or {}
            if method == "turn/started":
                turn_id = (params.get("turn") or {}).get("id") or turn_id
            if method in {"item/started", "item/tool/call", "item/tool/requestUserInput"}:
                item_type = (params.get("item") or {}).get("type")
                if item_type != "userMessage":
                    await flush_unphased()
            if method == "item/tool/call":
                function = params.get("tool")
                arguments = params.get("arguments")
                success, output = False, "Workroom tools are not enabled for this turn."
                if tools and not stop.is_set() and isinstance(arguments, dict):
                    if function == "workroom_file":
                        await emit("tool", f"{arguments.get('operation', '')} {arguments.get('path', '')}")
                        success, output = await asyncio.to_thread(file_tool, project, arguments)
                        await emit("log", "Project file operation completed." if success else output)
                    elif function == "workroom_command":
                        await emit("tool", str(arguments.get("command") or function))
                        success, output = await command_tool(project, arguments, approve, stop)
                        await emit("log", output)
                        if match := re.match(r"Exit (\d+)\n", output):
                            await _emit_test_result(emit, test_command_name(str(arguments.get("command") or "")),
                                                    int(match[1]))
                await _send(process, {"id": record.get("id"), "result": {
                    "success": success, "contentItems": [{"type": "inputText", "text": output}],
                }})
            elif method == "item/tool/requestUserInput":
                questions = [
                    {"id": question["id"], "question": question["question"],
                     "secret": bool(question.get("isSecret")), "other": bool(question.get("isOther")),
                     "options": question.get("options") or []}
                    for question in params.get("questions") or []
                ]
                answers = await approve(questions=questions) if questions and approve else None
                await _send(process, {"id": record.get("id"), "result": {
                    "answers": {key: {"answers": [value]} for key, value in (answers or {}).items()},
                }})
            elif method in _APPROVAL_METHODS:
                if method == "item/permissions/requestApproval":
                    result = {"permissions": {}, "scope": "turn"}
                else:
                    # Escalation would leave the selected workspace sandbox.
                    result = {"decision": "decline"}
                await _send(process, {"id": record.get("id"), "result": result})
            elif method == "thread/tokenUsage/updated":
                raw = params.get("tokenUsage") or {}
                tokens = raw.get("total") or {}
                usage = _metric_fields(tokens=tokens.get("totalTokens"), cached=tokens.get("cachedInputTokens"),
                                       window=raw.get("modelContextWindow"))
                if usage:
                    await emit("usage", json.dumps(usage))
            elif method == "item/agentMessage/delta":
                pending_text.setdefault(params.get("itemId"), []).append(str(params.get("delta") or ""))
            elif method == "item/commandExecution/outputDelta":
                await emit("log", str(params.get("delta") or ""))
            elif method in {"item/started", "item/completed"}:
                item = params.get("item") or {}
                item_type = item.get("type")
                if item_type == "agentMessage" and method == "item/completed":
                    await flush_unphased()
                    chunks = pending_text.pop(item.get("id"), [])
                    text = item.get("text") or "".join(chunks)
                    if item.get("questions"):
                        questions = "\n".join(
                            " · ".join([question["title"], *(question.get("options") or [])])
                            for question in item["questions"]
                        )
                        await emit("question_message", "\n".join(part for part in (text, questions) if part))
                    elif item.get("phase") == "final_answer":
                        await emit("assistant", text)
                    elif item.get("phase") in {"commentary", "partial_answer"}:
                        await emit("progress", text)
                    else:
                        unphased = text
                elif item_type == "agentMessage" and method == "item/started":
                    await emit("step", "正在生成消息")
                elif item_type == "reasoning":
                    if method == "item/started":
                        await emit("step", "正在分析任务")
                    else:
                        await emit("progress", "\n".join(item.get("summary") or []))
                elif item_type == "plan" and method == "item/completed":
                    await emit("progress", item.get("text") or "")
                elif item_type in {"commandExecution", "fileChange", "mcpToolCall"}:
                    label = str(item.get("command") or item.get("tool") or item_type)
                    if method == "item/started":
                        await emit("tool", label)
                    elif item.get("status"):
                        await emit("tool_status", f"{label} · {item['status']}")
            elif method == "turn/completed":
                status = (params.get("turn") or {}).get("status")
                await flush_unphased("assistant" if status == "completed" else "progress")
                for chunks in pending_text.values():
                    await emit("progress", "".join(chunks))
                if status == "failed":
                    raise RuntimeError("Codex 开发任务失败，请检查模型或工作区权限")
                if status == "interrupted":
                    stop.set()
                return
            elif record.get("id") == 3:
                if "error" in record:
                    raise RuntimeError("Codex 未能启动任务，请检查模型或工作区权限")
                turn_id = ((record.get("result") or {}).get("turn") or {}).get("id") or turn_id


async def run_agent(session, project, prompt, allow_tools, models, emit, stop, state_dir, *, approve=None, images=(), connection=None):
    await _codex(session, project, prompt, allow_tools, session["model"], emit, stop,
                 Path(state_dir), approve, images, connection=connection)
