"""Codex App Server client over newline-delimited stdio JSON-RPC.\n\nAdapted from AionsHome commit aeaa3fd57272817e22e3534c4d87c24cddd811e1.\n"""

from __future__ import annotations

from server.processes import terminate_process_tree
from server.model_calls import codex_network_stage

import asyncio
import contextlib
import json
import os
import time
from dataclasses import dataclass
from typing import AsyncIterator, Awaitable, Callable


_TEXT_BATCH_CHARS = 24
_TEXT_BATCH_SECONDS = 0.05
CODEX_TURN_TIMEOUT_SECONDS = float(os.environ.get("CODEX_TURN_TIMEOUT_SECONDS", "600"))
CODEX_NO_PROGRESS_TIMEOUT_SECONDS = float(
    os.environ.get("CODEX_NO_PROGRESS_TIMEOUT_SECONDS", "300")
)


class CodexAppServerError(RuntimeError):
    """A bounded, user-safe App Server transport or turn failure."""


class CodexAppServerRPCError(CodexAppServerError):
    pass


class CodexTurnTimeout(CodexAppServerError):
    def __init__(self, kind: str):
        self.kind = kind
        label = "total execution" if kind == "total" else "effective progress"
        super().__init__(f"Codex turn exceeded its {label} timeout")


@dataclass(frozen=True)
class CodexAppServerEvent:
    kind: str
    text: str = ""
    usage: dict | None = None
    turn_usage: dict | None = None
    final_agent_text: str = ""
    sources: tuple[dict[str, str], ...] = ()
    image: dict | None = None


class _TurnDeadline:
    def __init__(self, total_seconds: float, no_progress_seconds: float) -> None:
        if total_seconds <= 0 or no_progress_seconds <= 0:
            raise ValueError("Codex timeout values must be positive")
        self.total_seconds = total_seconds
        self.no_progress_seconds = no_progress_seconds
        self.started_at = time.monotonic()
        self.last_progress_at = self.started_at
        self.last_usage = ""

    def check(self) -> tuple[float, float]:
        now = time.monotonic()
        total_left = self.total_seconds - (now - self.started_at)
        progress_left = self.no_progress_seconds - (now - self.last_progress_at)
        if total_left <= 0:
            raise CodexTurnTimeout("total")
        if progress_left <= 0:
            raise CodexTurnTimeout("no_progress")
        return total_left, progress_left

    async def read(self, stdout) -> dict:
        total_left, progress_left = self.check()
        try:
            message = await asyncio.wait_for(
                _read_json_line(stdout),
                timeout=min(total_left, progress_left),
            )
        except TimeoutError as error:
            kind = "total" if total_left <= progress_left else "no_progress"
            raise CodexTurnTimeout(kind) from error
        if self._is_progress(message):
            self.last_progress_at = time.monotonic()
        return message

    def _is_progress(self, message: dict) -> bool:
        if message.get("id") is not None:
            return True
        method = str(message.get("method") or "")
        params = message.get("params") or {}
        if method == "error":
            error = params.get("error") or params
            detail = error.get("message") if isinstance(error, dict) else str(error)
            return bool(detail) and not str(detail).startswith("Reconnecting...")
        if method in {
            "turn/started", "turn/completed", "item/started", "item/completed",
            "item/reasoning/summaryPartAdded",
        }:
            return True
        if method in {"item/agentMessage/delta", "item/reasoning/summaryTextDelta"}:
            return bool(str(params.get("delta") or ""))
        if method == "thread/tokenUsage/updated":
            usage = json.dumps(params.get("tokenUsage") or {}, sort_keys=True)
            if usage and usage != "{}" and usage != self.last_usage:
                self.last_usage = usage
                return True
        return False


def build_codex_app_server_command(
    node: str,
    script: str | None,
    overrides: list[str] | tuple[str, ...] = (),
) -> list[str]:
    command = [node]
    if script:
        command.append(script)
    for override in overrides:
        command.extend(["-c", override])
    command.extend(["-c", "project_doc_max_bytes=0"])
    command.extend(["app-server", "--stdio"])
    return command


async def _write_json(stdin, message: dict) -> None:
    stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
    await stdin.drain()


async def _read_json_line(stdout) -> dict:
    while True:
        raw = await stdout.readline()
        if not raw:
            raise EOFError("Codex App Server closed its output stream")
        try:
            message = json.loads(raw.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            continue
        if isinstance(message, dict):
            return message


async def _request(
    process,
    request_id: int | str,
    method: str,
    params: dict,
    pending: list[dict],
    deadline: _TurnDeadline,
) -> dict:
    await _write_json(
        process.stdin,
        {"method": method, "id": request_id, "params": params},
    )
    while True:
        message = await deadline.read(process.stdout)
        if "method" in message or message.get("id") != request_id:
            pending.append(message)
            continue
        error = message.get("error")
        if error:
            detail = error.get("message") if isinstance(error, dict) else str(error)
            raise CodexAppServerRPCError(f"{method} failed: {detail}")
        result = message.get("result")
        return result if isinstance(result, dict) else {}


async def _capture_stderr(stderr, limit: int = 64 * 1024) -> str:
    collected = bytearray()
    while len(collected) < limit:
        chunk = await stderr.read(min(8192, limit - len(collected)))
        if not chunk:
            break
        collected.extend(chunk)
    return collected.decode("utf-8", errors="replace").strip()


async def _close_process(process, *, interrupt_turn: tuple[str, str] | None) -> None:
    if interrupt_turn and process.returncode is None:
        thread_id, turn_id = interrupt_turn
        with contextlib.suppress(Exception):
            await _write_json(
                process.stdin,
                {
                    "method": "turn/interrupt",
                    "id": 99_999,
                    "params": {"threadId": thread_id, "turnId": turn_id},
                },
            )

    if getattr(process, "stdin", None) is not None:
        with contextlib.suppress(Exception):
            process.stdin.close()
            wait_closed = getattr(process.stdin, "wait_closed", None)
            if wait_closed is not None:
                await wait_closed()

    if process.returncode is None:
        try:
            await asyncio.wait_for(process.wait(), timeout=1.5)
        except TimeoutError:
            await terminate_process_tree(process)
            try:
                await asyncio.wait_for(process.wait(), timeout=1.5)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
                with contextlib.suppress(Exception):
                    await process.wait()
    else:
        with contextlib.suppress(Exception):
            await process.wait()


async def read_account_rate_limits(command: list[str], *, env: dict, cwd: str) -> dict:
    """Read subscription windows without starting a thread or turn."""
    process = await asyncio.create_subprocess_exec(
        *command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, cwd=cwd, env=env, limit=8 * 1024 * 1024,
    )
    pending = []
    deadline = _TurnDeadline(30, 30)
    try:
        await _request(process, 1, "initialize", {
            "clientInfo": {"name": "aionshome_chat", "title": "AionsHome Chat", "version": "1.0.0"},
        }, pending, deadline)
        await _write_json(process.stdin, {"method": "initialized", "params": {}})
        return await _request(process, 2, "account/rateLimits/read", {}, pending, deadline)
    finally:
        await _close_process(process, interrupt_turn=None)


async def stream_codex_app_server(
    command: list[str],
    *,
    env: dict,
    cwd: str,
    model: str,
    prompt: str,
    image_paths: list[str] | tuple[str, ...],
    reasoning_summary: str,
    reasoning_effort: str = "",
    dynamic_tools: list[dict] | None = None,
    call_dynamic_tool: Callable[[str, dict], Awaitable[str]] | None = None,
    chat=None,
    spawn: Callable[..., Awaitable[object]] | None = None,
    total_timeout_seconds: float = CODEX_TURN_TIMEOUT_SECONDS,
    no_progress_timeout_seconds: float = CODEX_NO_PROGRESS_TIMEOUT_SECONDS,
) -> AsyncIterator[CodexAppServerEvent]:
    """Only ordinary Home chat leases the shared stdio channel."""
    from server.codex_threads import chat_server
    async with chat_server.lock if chat else contextlib.nullcontext():
        events = _stream_turn(command, env, cwd, model, prompt, image_paths, reasoning_summary,
                              reasoning_effort, dynamic_tools, call_dynamic_tool, chat, spawn,
                              total_timeout_seconds, no_progress_timeout_seconds)
        async with contextlib.aclosing(events):
            async for event in events:
                yield event


async def _spawn(command, env, cwd, spawn, chat):
    spawn_process = spawn or asyncio.create_subprocess_exec
    return await spawn_process(
        *command,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL if chat else asyncio.subprocess.PIPE,
        cwd=cwd,
        env=env,
        limit=8 * 1024 * 1024,
    )


def _invalidate_event(pool, message):
    params = message.get("params") or {}
    method = message.get("method")
    if method == "thread/compacted" or (params.get("item") or {}).get("type") == "contextCompaction":
        reason = "Codex 内部压缩"
    elif method == "thread/closed":
        reason = "会话已卸载"
    else:
        return
    for cursor in pool.threads.values():
        if cursor.thread_id == params.get("threadId"):
            cursor.reason = reason


async def _initialize(process, pending, deadline, experimental):
    await _request(process, 1, "initialize", {
        "clientInfo": {"name": "aionshome_chat", "title": "AionsHome Chat", "version": "1.0.0"},
        **({"capabilities": {"experimentalApi": True}} if experimental else {}),
    }, pending, deadline)
    await _write_json(process.stdin, {"method": "initialized", "params": {}})


async def _resume_confirmed(process, cursor, model, cwd, pending, deadline):
    result = await _request(process, 6, "thread/resume", {
        "threadId": cursor.thread_id, "model": model, "cwd": cwd,
        "approvalPolicy": "never", "sandbox": "read-only", "excludeTurns": True,
    }, pending, deadline)
    thread = result.get("thread") or {}
    if (thread.get("id") != cursor.thread_id or thread.get("ephemeral") is not False
            or (thread.get("status") or {}).get("type") != "idle"):
        return None
    latest = await _request(process, 7, "thread/turns/list",
                            {"threadId": cursor.thread_id, "limit": 1, "sortDirection": "desc",
                             "itemsView": "notLoaded"}, pending, deadline)
    turns = latest.get("data") or []
    if len(turns) != 1 or turns[0].get("id") != cursor.turn_id or turns[0].get("status") != "completed":
        return None
    return result


async def _stream_turn(command, env, cwd, model, prompt, image_paths, reasoning_summary,
                       reasoning_effort, dynamic_tools, call_dynamic_tool, chat, spawn,
                       total_timeout_seconds, no_progress_timeout_seconds):
    from server.codex_threads import chat_server as pool, codex_home_key, digest
    old = None
    reason = ""
    release = None
    resumed = False
    if chat:
        server_config = digest(json.dumps([command, cwd, env.get("CODEX_HOME")]))
        chat.home = codex_home_key(env)
        chat.server_config = server_config
        tools_digest = digest(json.dumps(dynamic_tools, sort_keys=True))
        old = pool.threads.get(chat.key)
        if pool.process and (pool.process.returncode is not None or pool.config != server_config):
            await pool.close("进程退出" if pool.process.returncode is not None else "人格或启动配置变化")
            if old:
                release = "processClosed"
        reason = chat.prepare(old, model, tools_digest, reasoning_effort)
    existing = chat and pool.process
    process = existing or await _spawn(command, env, cwd, spawn, chat)
    if chat:
        pool.process, pool.config, pool.home = process, server_config, chat.home
    stderr_task = None if chat else asyncio.create_task(_capture_stderr(process.stderr))
    pending: list[dict] = []
    thread_id = ""
    turn_id = ""
    turn_completed = False
    assembled_text = ""
    text_buffer = ""
    last_text_flush = time.monotonic()
    agent_messages: dict[str, str] = {}
    has_completed_text = False
    reasoning_started = False
    raw_text_started = False
    reconnecting = False
    observed_sources: list[dict[str, str]] = []
    deadline = _TurnDeadline(total_timeout_seconds, no_progress_timeout_seconds)

    def capture_sources(payload: dict) -> None:
        from server.chat_sources import merge_sources, sources_from_native_payload
        try:
            found = sources_from_native_payload(payload)
        except Exception:
            found = []
        if found:
            observed_sources[:] = merge_sources(observed_sources, found)

    try:
        yield CodexAppServerEvent("app_server_started")
        if existing:
            try:
                loaded = await _request(process, 4, "thread/loaded/list", {}, pending, deadline)
                while old and old.thread_id not in loaded.get("data", []) and loaded.get("nextCursor"):
                    loaded = await _request(process, 4, "thread/loaded/list",
                                            {"cursor": loaded["nextCursor"]}, pending, deadline)
                if old and old.thread_id not in loaded.get("data", []):
                    release = "notLoaded"
                    reason = reason or "会话已卸载"
                for event in pending:
                    _invalidate_event(pool, event)
                pending.clear()
                if old and old.reason:
                    reason = old.reason
                if old and reason and old.thread_id in loaded.get("data", []):
                    release = await pool.release(process, old.thread_id, pending, deadline)
            except (OSError, EOFError, CodexAppServerError):
                # No turn submitted. Only this phase may reconnect transparently.
                deadline.check()
                await pool.close()
                if old:
                    release = "processClosed"
                    reason = "连接失效"
                pending.clear()
                process = pool.process = await _spawn(command, env, cwd, spawn, chat)
                existing = None
        if not existing:
            await _initialize(process, pending, deadline, bool(dynamic_tools))

        thread_result = None
        if chat and (not existing or old is None or release == "notLoaded"):
            can_restore = not old or old.reason != "Codex 内部压缩"
            durable, incompatible = chat.restore() if can_restore else (None, "")
            if durable is not None:
                old = durable
                reason = incompatible or chat.prepare(old, model, tools_digest, reasoning_effort)
                if not reason:
                    try:
                        thread_result = await _resume_confirmed(process, old, model, cwd, pending, deadline)
                    except CodexAppServerRPCError:
                        reason = "持久会话恢复失败"
                    except (EOFError, OSError, CodexTurnTimeout):
                        await pool.close("恢复连接失效")
                        process = pool.process = await _spawn(command, env, cwd, spawn, chat)
                        pending.clear()
                        deadline = _TurnDeadline(total_timeout_seconds, no_progress_timeout_seconds)
                        await _initialize(process, pending, deadline, bool(dynamic_tools))
                        reason = "恢复连接失效"
                    else:
                        resumed = thread_result is not None
                        if not resumed:
                            reason = "已保存的 Codex 轮次无法核对"

        if old and not existing and not resumed and not reason:
            reason = "进程内无同步游标"
        if old and not reason:
            thread_id = old.thread_id
            thread_result = thread_result or {"model": model}
        else:
            thread_result = await _request(
                process,
                2,
                "thread/start",
                {
                    "model": model,
                    "cwd": cwd,
                    "approvalPolicy": "never",
                    "sandbox": "read-only",
                    "ephemeral": chat is None,
                    **({"dynamicTools": dynamic_tools} if dynamic_tools else {}),
                },
                pending,
                deadline,
            )
            thread_id = str((thread_result.get("thread") or {}).get("id") or "")
            if not thread_id:
                raise CodexAppServerError("thread/start returned no thread id")

        if chat:
            chat.bind(thread_id, old, reason, prompt, release, resumed=resumed)
            storage, conversation = chat.key
            storage.begin_codex_chat_turn(conversation, chat.home, thread_id)
            pool.threads[chat.key] = chat.cursor
            prompt = chat.prompt
            image_paths = [image_paths[i] for i in chat.indices]
            if reason:
                old = None
            for event in pending:
                _invalidate_event(pool, event)
            pending.clear()
        inputs = [{"type": "text", "text": prompt}]
        inputs.extend(
            {"type": "localImage", "path": str(path)}
            for path in image_paths
        )
        turn_params = {
            "threadId": thread_id,
            "input": inputs,
            "summary": reasoning_summary,
        }
        if reasoning_effort:
            turn_params["effort"] = reasoning_effort
        reported_model = thread_result.get("model")
        yield CodexAppServerEvent("request_dispatching", text=reported_model if isinstance(reported_model, str) else "")
        turn_result = await _request(
            process,
            3,
            "turn/start",
            turn_params,
            pending,
            deadline,
        )
        turn_id = str((turn_result.get("turn") or {}).get("id") or "")
        if not turn_id:
            raise CodexAppServerError("turn/start returned no turn id")
        yield CodexAppServerEvent("request_submitted")

        while True:
            if pending:
                deadline.check()
                message = pending.pop(0)
            else:
                message = await deadline.read(process.stdout)
            method = str(message.get("method") or "")
            params = message.get("params") or {}

            if chat:
                _invalidate_event(pool, message)
                event_turn = params.get("turnId") or (params.get("turn") or {}).get("id")
                if params.get("threadId", thread_id) != thread_id or (event_turn and event_turn != turn_id):
                    continue

            if method == "item/tool/call" and "id" in message:
                success = False
                output = '{"status":"unavailable","message":"此轮无法使用该工具。"}'
                if (
                    call_dynamic_tool is not None and dynamic_tools
                    and params.get("threadId") == thread_id and params.get("turnId") == turn_id
                    and params.get("tool") in {tool["name"] for tool in dynamic_tools}
                    and isinstance(params.get("arguments"), dict)
                ):
                    if text_buffer:
                        yield CodexAppServerEvent("text_delta", text=text_buffer)
                        text_buffer = ""
                        last_text_flush = time.monotonic()
                    memory = params["arguments"].get("capability") in ("memory.search", "history.search", "memory.read", "history.read")
                    yield CodexAppServerEvent("memory_started" if memory else "tool_started")
                    try:
                        output = await call_dynamic_tool(params["tool"], params["arguments"])
                        success = True
                    except Exception as error:
                        from server.model_calls import BackgroundCallBlocked
                        if isinstance(error, BackgroundCallBlocked):
                            raise
                        from server.capabilities import tool_error
                        output = tool_error(error)
                    yield CodexAppServerEvent("tool_finished")
                from server.visual_works import VisualRead
                if isinstance(output, VisualRead):
                    from server.integrations import _image_source
                    try:
                        source = output.prepared_source or _image_source(output.attachment)
                        items = [{"type": "inputText", "text": output.text},
                                 {"type": "inputImage", "imageUrl": f"data:{source['media_type']};base64,{source['data']}"}]
                    except Exception as error:
                        from server.capabilities import tool_error
                        success = False
                        items = [{"type": "inputText", "text": tool_error(error)}]
                else:
                    items = [{"type": "inputText", "text": output}]
                await _write_json(process.stdin, {"id": message["id"], "result": {
                    "success": success, "contentItems": items,
                }})
                yield CodexAppServerEvent("activity")
                continue

            if method == "error":
                error = params.get("error") or params
                detail = error.get("message") if isinstance(error, dict) else str(error)
                will_retry = params.get("willRetry")
                if will_retry is True or (will_retry is None and str(detail or "").startswith("Reconnecting...")):
                    reconnecting = True
                    yield CodexAppServerEvent("reconnect_started", text=codex_network_stage(detail) or "")
                    yield CodexAppServerEvent("activity")
                    continue
            if reconnecting:
                reconnecting = False
                yield CodexAppServerEvent("reconnect_ended")

            if method in {"item/started", "item/completed"} and isinstance(params.get("item"), dict):
                capture_sources(params["item"])
            if method == "item/agentMessage/delta":
                capture_sources(params)
                delta = str(params.get("delta") or "")
                if delta:
                    if not raw_text_started:
                        raw_text_started = True
                        yield CodexAppServerEvent("raw_first_text")
                    item_id = str(params.get("itemId") or "")
                    agent_messages[item_id] = agent_messages.get(item_id, "") + delta
                    assembled_text += delta
                    text_buffer += delta
                    now = time.monotonic()
                    if (
                        len(text_buffer) >= _TEXT_BATCH_CHARS
                        or now - last_text_flush >= _TEXT_BATCH_SECONDS
                    ):
                        yield CodexAppServerEvent("text_delta", text=text_buffer)
                        text_buffer = ""
                        last_text_flush = now
                    else:
                        yield CodexAppServerEvent("activity")
                continue

            if method == "item/reasoning/summaryPartAdded":
                if reasoning_started:
                    yield CodexAppServerEvent("reasoning_delta", text="\n\n")
                yield CodexAppServerEvent("activity")
                continue

            if method == "item/reasoning/summaryTextDelta":
                delta = str(params.get("delta") or "")
                if delta:
                    reasoning_started = True
                    yield CodexAppServerEvent("reasoning_delta", text=delta)
                continue

            if method == "thread/tokenUsage/updated":
                token_usage = params.get("tokenUsage") or {}
                # Per-turn diagnostics must not treat cumulative thread usage as this reply.
                usage = token_usage.get("last")
                total = token_usage.get("total")
                if chat:
                    total = chat.observe(token_usage, old)
                    if token_usage.get("total"):
                        # Missing cumulative fields cannot be inferred from a
                        # single model step of a multi-tool turn.
                        usage = None
                if isinstance(total, dict) or isinstance(usage, dict):
                    yield CodexAppServerEvent(
                        "usage", usage=usage if isinstance(usage, dict) else None,
                        turn_usage=total if isinstance(total, dict) else None,
                    )
                yield CodexAppServerEvent("activity")
                continue

            item = params.get("item") or {}
            if method == "item/completed" and item.get("type") == "imageGeneration":
                if params.get("threadId", thread_id) != thread_id or params.get("turnId", turn_id) != turn_id:
                    continue
                yield CodexAppServerEvent("image_generated", image={
                    **item, "thread_id": thread_id, "turn_id": turn_id,
                })
                continue
            if method == "item/completed" and item.get("type") == "agentMessage":
                item_text = item.get("text")
                if isinstance(item_text, str) and item_text:
                    agent_messages[str(item.get("id") or "")] = item_text
                    has_completed_text = True

            if method == "error":
                error = params.get("error") or params
                detail = error.get("message") if isinstance(error, dict) else str(error)
                raise CodexAppServerError(detail or "Codex App Server error")

            if method == "turn/completed":
                turn = params.get("turn") or {}
                status = str(turn.get("status") or "")
                if status != "completed":
                    error = turn.get("error") or {}
                    detail = error.get("message") if isinstance(error, dict) else str(error)
                    raise CodexAppServerError(detail or f"Codex turn {status or 'failed'}")
                # Completed snapshots replace their own streamed item. The
                # final reply can differ from what was already sent as deltas.
                final_text = "".join(agent_messages.values())
                if final_text.startswith(assembled_text):
                    suffix = final_text[len(assembled_text):]
                    if suffix:
                        assembled_text += suffix
                        text_buffer += suffix
                if text_buffer:
                    yield CodexAppServerEvent("text_delta", text=text_buffer)
                    text_buffer = ""
                if chat:
                    cursor = chat.cursor
                    cursor.turn_id = turn_id
                    if not cursor.reason and cursor.seen is None:
                        cursor.reason = "跨空间来源无法核对"
                    if not cursor.reason and (not cursor.size or not cursor.total):
                        cursor.reason = "上下文用量缺失"
                turn_completed = True
                yield CodexAppServerEvent("completed", text=final_text if has_completed_text else "",
                                          final_agent_text=next(reversed(agent_messages.values()), ""),
                                          sources=tuple(observed_sources))
                break

            if method:
                yield CodexAppServerEvent("activity")

    except EOFError as error:
        if chat:
            raise CodexAppServerError("Codex App Server disconnected") from error
        detail = ""
        if not stderr_task.done():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(asyncio.shield(stderr_task), timeout=0.2)
        if stderr_task.done():
            with contextlib.suppress(Exception):
                detail = stderr_task.result()
        raise CodexAppServerError(detail or str(error)) from error
    finally:
        interrupt = (thread_id, turn_id) if turn_id and not turn_completed else None
        if chat:
            if not turn_completed:
                await pool.close("前轮中断或失败", interrupt)
        else:
            await _close_process(process, interrupt_turn=interrupt)
            if not stderr_task.done():
                stderr_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await stderr_task
