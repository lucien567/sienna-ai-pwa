"""Request-scoped Codex App Server client over newline-delimited stdio JSON-RPC.\n\nAdapted from AionsHome commit aeaa3fd57272817e22e3534c4d87c24cddd811e1.\n"""

from __future__ import annotations

from server.processes import terminate_process_tree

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
    request_id: int,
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
            raise CodexAppServerError(f"{method} failed: {detail}")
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
    spawn: Callable[..., Awaitable[object]] | None = None,
    total_timeout_seconds: float = CODEX_TURN_TIMEOUT_SECONDS,
    no_progress_timeout_seconds: float = CODEX_NO_PROGRESS_TIMEOUT_SECONDS,
) -> AsyncIterator[CodexAppServerEvent]:
    """Start one ephemeral App Server turn and stream normalized events."""

    spawn_process = spawn or asyncio.create_subprocess_exec
    process = await spawn_process(
        *command,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=cwd,
        env=env,
        limit=8 * 1024 * 1024,
    )
    stderr_task = asyncio.create_task(_capture_stderr(process.stderr))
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
    deadline = _TurnDeadline(total_timeout_seconds, no_progress_timeout_seconds)

    try:
        yield CodexAppServerEvent("app_server_started")
        await _request(
            process,
            1,
            "initialize",
            {
                "clientInfo": {
                    "name": "aionshome_chat",
                    "title": "AionsHome Chat",
                    "version": "1.0.0",
                },
                **({"capabilities": {"experimentalApi": True}} if dynamic_tools else {}),
            },
            pending,
            deadline,
        )
        await _write_json(process.stdin, {"method": "initialized", "params": {}})

        thread_result = await _request(
            process,
            2,
            "thread/start",
            {
                "model": model,
                "cwd": cwd,
                "approvalPolicy": "never",
                "sandbox": "read-only",
                "ephemeral": True,
                **({"dynamicTools": dynamic_tools} if dynamic_tools else {}),
            },
            pending,
            deadline,
        )
        thread_id = str((thread_result.get("thread") or {}).get("id") or "")
        if not thread_id:
            raise CodexAppServerError("thread/start returned no thread id")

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

            if method == "item/tool/call" and "id" in message:
                success = False
                output = '{"status":"unavailable","message":"此轮无法使用该工具。"}'
                if (
                    call_dynamic_tool is not None and dynamic_tools
                    and params.get("threadId") == thread_id and params.get("turnId") == turn_id
                    and params.get("tool") in {tool["name"] for tool in dynamic_tools}
                    and isinstance(params.get("arguments"), dict)
                ):
                    try:
                        output = await call_dynamic_tool(params["tool"], params["arguments"])
                        success = True
                    except Exception as error:
                        from server.model_calls import BackgroundCallBlocked
                        if isinstance(error, BackgroundCallBlocked):
                            raise
                        from server.capabilities import tool_error
                        output = tool_error(error)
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
                if str(detail or "").startswith("Reconnecting..."):
                    reconnecting = True
                    yield CodexAppServerEvent("reconnect_started")
                    yield CodexAppServerEvent("activity")
                    continue
            if reconnecting:
                reconnecting = False
                yield CodexAppServerEvent("reconnect_ended")

            if method == "item/agentMessage/delta":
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
                if isinstance(total, dict) or isinstance(usage, dict):
                    yield CodexAppServerEvent(
                        "usage", usage=usage if isinstance(usage, dict) else None,
                        turn_usage=total if isinstance(total, dict) else None,
                    )
                yield CodexAppServerEvent("activity")
                continue

            item = params.get("item") or {}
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
                turn_completed = True
                yield CodexAppServerEvent("completed", text=final_text if has_completed_text else "",
                                          final_agent_text=next(reversed(agent_messages.values()), ""))
                break

            if method:
                yield CodexAppServerEvent("activity")

    except EOFError as error:
        detail = ""
        if not stderr_task.done():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(asyncio.shield(stderr_task), timeout=0.2)
        if stderr_task.done():
            with contextlib.suppress(Exception):
                detail = stderr_task.result()
        raise CodexAppServerError(detail or str(error)) from error
    finally:
        await _close_process(
            process,
            interrupt_turn=(thread_id, turn_id) if turn_id and not turn_completed else None,
        )
        if not stderr_task.done():
            stderr_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await stderr_task
