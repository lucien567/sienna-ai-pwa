"""Normalize ambiguous OpenAI-compatible SSE framing before Pi decodes it."""

import asyncio
from contextlib import asynccontextmanager, nullcontext
import hmac
import json
import secrets
import socket

from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
import uvicorn

from server.integrations import _PROVIDER_USER_AGENT

_MAX_EVENT = 2 * 1024 * 1024


def _json_object(payload):
    try:
        return isinstance(json.loads(payload), dict)
    except (ValueError, UnicodeError):
        return False


def _normalize_event(lines):
    data = [line[5:].strip() for line in lines if line.startswith(b"data:")]
    if len(data) > 1 and all(part == b"[DONE]" or _json_object(part) for part in data):
        # Some compatible endpoints omit the blank separator between complete packets.
        return b"".join(b"data: " + part + b"\n\n" for part in data)
    return b"".join(lines)


async def _normalized_stream(response):
    event = []
    size = 0
    try:
        async for line in response.aiter_lines():
            raw = line.encode("utf-8") + b"\n"
            event.append(raw)
            size += len(raw)
            if size > _MAX_EVENT:
                raise ValueError("Provider SSE event exceeds limit")
            if not line:
                yield _normalize_event(event)
                event, size = [], 0
        if event:
            yield _normalize_event(event)
    finally:
        await response.aclose()


class _TurnRelay(uvicorn.Server):
    def capture_signals(self):
        return nullcontext()


def pi_openai_transport(base_url, api_key):
    return pi_api_transport(base_url, api_key)


@asynccontextmanager
async def pi_api_transport(base_url, api_key, *, anthropic=False):
    import httpx

    token = secrets.token_urlsafe(32)
    route = "/v1/messages" if anthropic else "/v1/chat/completions"
    endpoint = base_url + (route if anthropic else "/chat/completions")
    authorization_header = "x-api-key" if anthropic else "authorization"
    expected = (token if anthropic else "Bearer " + token).encode("ascii")
    async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=15)) as client:
        async def app(scope, receive, send):
            if scope["type"] != "http":
                return
            request = Request(scope, receive)
            supplied = request.headers.get(authorization_header, "").encode("latin-1")
            if (request.method != "POST" or request.url.path != route
                    or not hmac.compare_digest(supplied, expected)):
                response = JSONResponse({"error": "Unavailable"}, status_code=404)
            else:
                headers = {"Authorization": "Bearer " + api_key, "Content-Type": "application/json",
                           "Accept": "text/event-stream", "User-Agent": _PROVIDER_USER_AGENT}
                if anthropic:
                    headers.update({"x-api-key": api_key, "anthropic-version": "2023-06-01"})
                    if beta := request.headers.get("anthropic-beta"):
                        headers["anthropic-beta"] = beta
                beta_query = {"beta": "true"} if anthropic and request.query_params.get("beta") == "true" else None
                outgoing = client.build_request("POST", endpoint, content=await request.body(),
                                                headers=headers, params=beta_query)
                try:
                    upstream = await client.send(outgoing, stream=True)
                except httpx.RequestError:
                    response = JSONResponse({"error": "Could not connect to the provider"}, status_code=502)
                else:
                    if upstream.status_code != 200:
                        await upstream.aclose()
                        response = JSONResponse({"error": "Provider rejected the request"},
                                                status_code=upstream.status_code)
                    elif upstream.headers.get("content-type", "").split(";", 1)[0].strip() != "text/event-stream":
                        await upstream.aclose()
                        response = JSONResponse({"error": "Provider did not return an SSE stream"}, status_code=502)
                    else:
                        response = StreamingResponse(_normalized_stream(upstream), media_type="text/event-stream")
            await response(scope, receive, send)

        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            server = _TurnRelay(uvicorn.Config(
                app, lifespan="off", access_log=False, log_config=None, proxy_headers=False,
                timeout_graceful_shutdown=1,
            ))
            task = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(5):
                    while not server.started:
                        if task.done():
                            raise RuntimeError("Pi response relay could not start")
                        await asyncio.sleep(0.01)
                yield f"http://127.0.0.1:{port}" + ("" if anthropic else "/v1"), token
            finally:
                server.should_exit = True
                await asyncio.gather(task, return_exceptions=True)
