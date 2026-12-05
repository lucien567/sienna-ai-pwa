"""Mobile workroom adapters for the official Pi RPC and Codex App Server."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import signal
import shutil
import tempfile
from uuid import UUID
from urllib.parse import urlsplit
from contextlib import asynccontextmanager, nullcontext, suppress
from pathlib import Path

from server.codex_chat import (
    build_chat_environment,
    codex_cli_status,
    codex_route,
    list_codex_models,
)
from server.workroom_pi_transport import pi_openai_transport
from server.workroom_tools import TOOLS, command_tool, file_tool, test_command_name

_PI_GUARD = Path(__file__).with_name("workroom_pi_guard.mjs")
_REASONING = {"off", "minimal", "low", "medium", "high", "xhigh", "max"}
_CODEX_REASONING = {"minimal", "low", "medium", "high", "xhigh"}
_APPROVAL_METHODS = {
    "item/commandExecution/requestApproval",
    "item/fileChange/requestApproval",
    "item/permissions/requestApproval",
}


class PiRunError(RuntimeError):
    """A safe, user-facing Pi failure without provider response contents."""


def _pi_error(reason, stage="模型请求"):
    """Map SDK/provider failures to actionable text without echoing raw payloads."""
    text = str(reason or "").lower()
    status = re.search(r"\b([45]\d\d)\b", text)
    if "malformed server-sent event json" in text or "invalid json" in text and "event" in text:
        return PiRunError("Pi 收到的 SSE 流格式异常；请检查服务商的流式接口兼容性")
    if "could not connect to the provider" in text or "connecterror" in text or "connection refused" in text:
        return PiRunError("Pi 无法连接模型服务；请检查 Base URL、网络和 TLS 证书")
    if "no such file" in text or "executable file not found" in text:
        return PiRunError("找不到 Pi CLI；请检查 Termux 中的 Pi 安装和 PI_BIN 配置")
    if "permission denied" in text:
        return PiRunError("Pi CLI 无执行权限，请检查 Termux 文件权限")
    if "did not return an sse stream" in text:
        return PiRunError("模型服务未返回流式响应；请检查服务商的 OpenAI Compatible 接口")
    if status:
        code = int(status.group(1))
        hints = {
            400: "请求参数或模型 ID 不受服务商支持",
            401: "API Key 无效或未获授权",
            403: "服务商拒绝访问，请检查账号权限、来源限制或套餐状态",
            404: "接口路径或模型 ID 不存在",
            408: "服务商处理请求超时",
            413: "请求内容超出服务商限制",
            422: "请求参数或模型 ID 不受服务商支持",
            429: "请求过于频繁或额度不足",
            502: "服务商网关连接失败或流式响应异常",
            503: "模型服务暂不可用",
            504: "模型服务响应超时",
        }
        return PiRunError(f"模型服务返回 HTTP {code}：{hints.get(code, '请检查服务商状态和模型配置')}")
    if any(term in text for term in ("model not found", "unknown model", "unsupported model")):
        return PiRunError("模型请求失败：服务商未提供此模型 ID")
    if "api key" in text or "unauthorized" in text or "authentication" in text:
        return PiRunError("模型请求未通过身份验证，请检查 API Key")
    if "permission" in text or "forbidden" in text:
        return PiRunError("模型服务拒绝访问，请检查账号权限或套餐状态")
    if "timeout" in text or "timed out" in text:
        return PiRunError(f"Pi 在{stage}阶段等待超时，请检查网络和模型服务状态")
    if "长时间无响应" in text:
        return PiRunError(f"Pi 在{stage}阶段长时间无响应，请检查网络和模型服务状态")
    if "进程意外退出" in text:
        return PiRunError("Pi RPC 进程意外退出，请检查 Pi 安装和本地运行环境")
    if "invalid params" in text or "invalid parameter" in text or "unsupported" in text:
        return PiRunError("Pi 请求参数不受服务商支持，请检查模型 ID 和推理设置")
    return PiRunError(f"Pi 在{stage}阶段失败；请检查模型配置、服务商接口及连接状态")


async def agent_options(executor):
    codex_ready = await codex_cli_status() == "ready"
    pi_ready = bool(shutil.which(os.environ.get("PI_BIN") or "pi"))
    models = [
        {"id": model, "label": model, "agent": "codex"}
        for model in dict.fromkeys([codex_route()["model"], *list_codex_models()])
    ] if codex_ready else []
    if pi_ready:
        models.extend(await pi_model_options(executor))
    return {"codex": codex_ready, "pi": pi_ready}, models


async def pi_model_options(executor, *, prefer_active=False):
    models = []
    for provider in await executor.settings():
        kind = provider["provider_id"]
        if kind not in {"openai_compatible", "anthropic_compatible"}:
            continue
        candidates = provider["profiles"] or ([provider] if provider["ready"] else [])
        if prefer_active:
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
                "agent": "pi", "model": model_id, "provider": kind,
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


def _write_private(path, data):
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
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGTERM)
        try:
            await asyncio.wait_for(process.wait(), 2)
        except TimeoutError:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            await process.wait()


async def _send(process, value):
    process.stdin.write((json.dumps(value, ensure_ascii=False) + "\n").encode())
    await process.stdin.drain()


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


def _text_parts(message):
    content = message.get("content") or []
    return "\n".join(str(item.get("text", "")) for item in content
                     if isinstance(item, dict) and item.get("type") == "text")


def _metric_fields(**values):
    return {key: value for key, value in values.items() if type(value) is int and value >= 0}


async def _emit_pi_stats(process, stop, emit):
    try:
        async with asyncio.timeout(2):
            await _send(process, {"id": "workroom-stats", "type": "get_session_stats"})
            while (record := await _next(process, stop)) is not None:
                if record.get("id") != "workroom-stats":
                    continue
                stats = record.get("data") or {}
                tokens = stats.get("tokens") or {}
                context = stats.get("contextUsage") or {}
                usage = _metric_fields(tokens=tokens.get("total"), cached=tokens.get("cacheRead"),
                                       context=context.get("tokens"), window=context.get("contextWindow"))
                if usage:
                    await emit("usage", json.dumps(usage))
                return
    except (OSError, RuntimeError, TimeoutError):
        # Older agents may not support session stats. The completed reply is still usable.
        return


async def _emit_test_result(emit, test, exit_code):
    if test and type(exit_code) is int:
        await emit("test_result", json.dumps({"tool": test, "passed": exit_code == 0}))


async def _pi(session, project, prompt, tools, config, emit, stop, directory, approve, images=()):
    pi = os.environ.get("PI_BIN") or "pi"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    base_url = _pi_base(config)
    credential = config["api_key"]
    transport = (
        pi_openai_transport(base_url, credential) if config["provider"] == "openai_compatible"
        else nullcontext((base_url, credential))
    )
    try:
        async with transport as (base_url, credential):
            await _run_pi_rpc(session, project, prompt, tools, config, emit, stop, directory, approve,
                              pi, base_url, credential, images)
    except PiRunError:
        raise
    except TimeoutError as exc:
        raise _pi_error("request timed out", "Pi RPC") from exc
    except OSError as exc:
        raise _pi_error(str(exc), "Pi 启动") from exc
    except RuntimeError as exc:
        raise _pi_error(str(exc), "Pi RPC") from exc


async def _run_pi_rpc(session, project, prompt, tools, config, emit, stop, directory, approve,
                      pi, base_url, credential, images=()):
    # The private per-run registry keeps credentials out of argv and tool environments.
    if credential.startswith(("$", "!")):
        credential = "$" + credential
    with tempfile.TemporaryDirectory(prefix=".pi-config-", dir=directory) as temporary:
        profiles = Path(temporary)
        registry = profiles / "models.json"
        _write_private(registry, {"providers": {"sienna-workroom": {
            "baseUrl": base_url,
            "api": "anthropic-messages" if config["provider"] == "anthropic_compatible" else "openai-completions",
            "apiKey": credential,
            "models": [{"id": config["model"], "reasoning": session.get("reasoning", "off") != "off",
                        "input": ["text", "image"] if config.get("vision_enabled") else ["text"]}],
        }}})
        env = {name: value for name, value in os.environ.items()
               if name in {"PATH", "LANG", "TZ", "TMPDIR", "SSL_CERT_FILE", "SSL_CERT_DIR"}}
        env.update(HOME=str(profiles))
        gh_config = os.environ.get("GH_CONFIG_DIR", "").strip()
        if gh_config:
            env.update(
                GH_CONFIG_DIR=gh_config,
                GIT_CONFIG_COUNT="2",
                GIT_CONFIG_KEY_0="credential.helper",
                GIT_CONFIG_VALUE_0="",
                GIT_CONFIG_KEY_1="credential.helper",
                GIT_CONFIG_VALUE_1="!gh auth git-credential",
            )
        reasoning = session.get("reasoning", "off")
        command = [
            pi, "--mode", "rpc", "--offline", "--no-approve", "--no-context-files", "--no-mcp",
            "--no-extensions", "--no-skills", "--no-prompt-templates", "--no-themes",
            "--agent-dir", str(profiles), "--session-dir", str(directory / "pi-sessions"),
            "--session-id", str(UUID(session["id"])), "--provider", "sienna-workroom", "--model", config["model"],
            "--thinking", reasoning if reasoning in _REASONING else "off",
        ]
        command += ["--tools", "read,edit,write,bash", "--extension", str(_PI_GUARD)] if tools else ["--no-tools"]
        async with _agent_process(command, project, env) as process:
            command_payload = {"id": "workspace-prompt", "type": "prompt", "message": prompt}
            if images:
                if not config.get("vision_enabled"):
                    raise PiRunError("当前 Pi 模型未启用图片输入")
                command_payload["images"] = [
                    {"type": "image", "mimeType": item["mime"],
                     "data": base64.b64encode(Path(item["path"]).read_bytes()).decode("ascii")}
                    for item in images
                ]
            await _send(process, command_payload)
            tests = {}
            while True:
                record = await _next(process, stop)
                if record is None:
                    with suppress(BrokenPipeError, ConnectionError):
                        await _send(process, {"type": "abort"})
                        await asyncio.sleep(0.15)
                    return
                kind = record.get("type")
                if kind == "response" and record.get("id") == "workspace-prompt" and not record.get("success"):
                    raise _pi_error(record.get("error") or record.get("message"), "任务启动")
                if kind == "message_update":
                    delta = record.get("assistantMessageEvent") or {}
                    if delta.get("type") == "text_delta":
                        await emit("delta", str(delta.get("delta") or ""))
                elif kind == "tool_execution_start":
                    name = str(record.get("toolName") or "tool")
                    await emit("tool", name)
                    if name == "bash" and (test := test_command_name(str((record.get("args") or {}).get("command") or ""))):
                        tests[record.get("toolCallId")] = test
                elif kind == "tool_execution_end":
                    result = record.get("result") or {}
                    await emit("log", _text_parts(result))
                    await _emit_test_result(emit, tests.pop(record.get("toolCallId"), ""),
                                            (result.get("structuredContent") or {}).get("exit_code"))
                elif kind == "extension_ui_request" and record.get("method") == "confirm":
                    command_text = str(record.get("message") or "")
                    approved = bool(approve and await approve(command_text))
                    await _send(process, {"type": "extension_ui_response", "id": record.get("id"), "confirmed": approved})
                elif kind == "message_end":
                    message = record.get("message") or {}
                    if message.get("role") == "assistant" and message.get("stopReason") == "error":
                        raise _pi_error(message.get("errorMessage"))
                elif kind == "agent_settled":
                    await _emit_pi_stats(process, stop, emit)
                    return


async def _codex(session, project, prompt, tools, model, emit, stop, directory, approve, images=()):
    executable = os.environ.get("CODEX_BIN") or "codex"
    reasoning = session.get("reasoning", "medium")
    env = build_chat_environment()
    # This session does not load the chat adapter's persona or memory.
    command = [
        executable, "-c", "features.plugins=false", "-c", "features.apps=false",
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
            **_codex_thread_params(project, tools), "model": model, "approvalPolicy": "never",
        }
        if saved:
            params.update(threadId=saved, excludeTurns=True)
        else:
            params["dynamicTools"] = TOOLS
            params["developerInstructions"] = (
                "You are in the Sienna development workroom. Use workroom_file for project files and "
                "workroom_command for commands when enabled. Shell commands require the user's explicit approval."
            )
        created = await request(2, "thread/resume" if saved else "thread/start", params)
        if created is None:
            return
        thread = str((created.get("thread") or {}).get("id") or "")
        if not thread:
            raise RuntimeError("Codex 未返回开发会话")
        _write_private(thread_file, thread)
        turn = {"threadId": thread, "input": [{"type": "text", "text": prompt},
                *({"type": "localImage", "path": item["path"]} for item in images)]}
        if reasoning in _CODEX_REASONING:
            turn["effort"] = reasoning
        await _send(process, {"id": 3, "method": "turn/start", "params": turn})
        turn_id = ""
        while True:
            record = await _next(process, stop)
            if record is None:
                if turn_id:
                    with suppress(BrokenPipeError, ConnectionError):
                        await _send(process, {"id": 4, "method": "turn/interrupt",
                                              "params": {"threadId": thread, "turnId": turn_id}})
                        await asyncio.sleep(0.15)
                return
            method = record.get("method")
            params = record.get("params") or {}
            if method == "item/tool/call":
                function = params.get("tool")
                arguments = params.get("arguments")
                success, output = False, "Workroom tools are not enabled for this turn."
                if tools and not stop.is_set() and isinstance(arguments, dict):
                    await emit("tool", str(function))
                    if function == "workroom_file":
                        success, output = await asyncio.to_thread(file_tool, project, arguments)
                        await emit("log", "Project file operation completed." if success else output)
                    elif function == "workroom_command":
                        success, output = await command_tool(project, arguments, approve, stop)
                        await emit("log", output)
                        if match := re.match(r"Exit (\d+)\n", output):
                            await _emit_test_result(emit, test_command_name(str(arguments.get("command") or "")),
                                                    int(match[1]))
                await _send(process, {"id": record.get("id"), "result": {
                    "success": success, "contentItems": [{"type": "inputText", "text": output}],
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
                await emit("delta", str(params.get("delta") or ""))
            elif method == "item/commandExecution/outputDelta":
                await emit("log", str(params.get("delta") or ""))
            elif method in {"item/started", "item/completed"}:
                item = params.get("item") or {}
                if item.get("type") in {"commandExecution", "fileChange"} and method == "item/started":
                    await emit("tool", str(item.get("command") or item.get("type")))
            elif method == "turn/completed":
                if (params.get("turn") or {}).get("status") == "failed":
                    raise RuntimeError("Codex 开发任务失败，请检查模型或工作区权限")
                return
            elif record.get("id") == 3:
                if "error" in record:
                    raise RuntimeError("Codex 未能启动任务，请检查模型或工作区权限")
                turn_id = str(((record.get("result") or {}).get("turn") or {}).get("id") or "")


async def run_agent(session, project, prompt, allow_tools, models, emit, stop, state_dir, *, approve=None, images=()):
    selected = next(
        (item for item in models if item["id"] == session["model"] and item["agent"] == session["agent"]),
        None,
    )
    if selected is None:
        raise RuntimeError("该模型当前不可用，请重新选择")
    directory = Path(state_dir)
    if session["agent"] == "pi":
        await _pi(session, project, prompt, allow_tools, selected, emit, stop, directory, approve, images)
    else:
        await _codex(session, project, prompt, allow_tools, selected["id"], emit, stop, directory, approve, images)
