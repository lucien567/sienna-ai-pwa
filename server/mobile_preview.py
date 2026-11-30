"""Run candidate code with preview-only browser session handling."""

import sys

from starlette.datastructures import MutableHeaders
from starlette.requests import Request

PRODUCTION_COOKIE = "sienna_session"
PREVIEW_COOKIE = "sienna_preview_session"


class PreviewBrowserIsolation:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Candidate revisions can still use the production cookie name internally.
        preview_session = Request(scope).cookies.get(PREVIEW_COOKIE, "")
        headers = [(key, value) for key, value in scope["headers"] if key != b"cookie"]
        if preview_session:
            headers.append((b"cookie", f"{PRODUCTION_COOKIE}={preview_session}".encode("latin-1")))

        async def send_preview_response(message):
            if message["type"] == "http.response.start":
                prefix = f"{PRODUCTION_COOKIE}=".encode("ascii")
                replacement = f"{PREVIEW_COOKIE}=".encode("ascii")
                message["headers"] = [
                    (key, replacement + value[len(prefix):]) if key == b"set-cookie" else (key, value)
                    for key, value in message.get("headers", [])
                    if key != b"set-cookie" or value.startswith(prefix)
                ]
                response_headers = MutableHeaders(scope=message)
                response_headers["Cache-Control"] = "no-store"
                response_headers.append("Content-Security-Policy", "worker-src 'none'")
            await send(message)

        await self.app({**scope, "headers": headers}, receive, send_preview_response)


if __name__ == "__main__":
    import uvicorn

    from server.main import app

    uvicorn.run(PreviewBrowserIsolation(app), host="127.0.0.1", port=int(sys.argv[2]), proxy_headers=False)
