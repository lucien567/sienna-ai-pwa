"""Relay-key authentication for the public FastAPI boundary."""

import hashlib
import hmac
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import JSONResponse, Response


SESSION_COOKIE = "sienna_session"
SESSION_MAX_AGE = 365 * 24 * 60 * 60


class RelayAuth:
    def __init__(self, secret: str):
        self._secret = secret

    @property
    def configured(self) -> bool:
        return bool(self._secret)

    def authorized(self, request: Request) -> bool:
        if not self.configured:
            return False
        authorization = request.headers.get("authorization", "")
        scheme, separator, token = authorization.partition(" ")
        if (
            separator
            and scheme.casefold() == "bearer"
            and hmac.compare_digest(token, self._secret)
        ):
            return True
        return self._valid_session(request.cookies.get(SESSION_COOKIE, ""))

    def set_session_cookie(self, response: Response, request: Request) -> None:
        value = f"{int(time.time() * 1000) + SESSION_MAX_AGE * 1000}.{uuid.uuid4()}"
        signature = self._sign(value)
        response.set_cookie(
            SESSION_COOKIE,
            f"{value}.{signature}",
            max_age=SESSION_MAX_AGE,
            path="/relay/",
            secure=self._requires_secure_cookie(request),
            httponly=True,
            samesite="strict",
        )

    def _valid_session(self, token: str) -> bool:
        parts = token.split(".")
        if len(parts) != 3:
            return False
        expiry, nonce, signature = parts
        if (
            not expiry.isascii()
            or not expiry.isdecimal()
            or not nonce
            or len(signature) != 64
            or any(character not in "0123456789abcdef" for character in signature)
        ):
            return False
        if int(expiry) < int(time.time() * 1000):
            return False
        return hmac.compare_digest(signature, self._sign(f"{expiry}.{nonce}"))

    def _sign(self, value: str) -> str:
        return hmac.new(
            self._secret.encode(),
            value.encode(),
            hashlib.sha256,
        ).hexdigest()

    @staticmethod
    def _requires_secure_cookie(request: Request) -> bool:
        forwarded_protocol = request.headers.get("x-forwarded-proto", "")
        if request.url.scheme == "https" or forwarded_protocol.split(",", 1)[0].strip().casefold() == "https":
            return True
        host = request.headers.get("host", "").casefold()
        return not (
            host == "localhost"
            or host.startswith("localhost:")
            or host == "127.0.0.1"
            or host.startswith("127.0.0.1:")
            or host == "[::1]"
            or host.startswith("[::1]:")
        )


class RelayAuthMiddleware:
    def __init__(self, app: Callable[..., Awaitable[None]], auth: RelayAuth, mobile_port: str = ""):
        self.app = app
        self.auth = auth
        self.mobile_host = f"127.0.0.1:{mobile_port}" if mobile_port else ""
        self.mobile_origin = f"http://{self.mobile_host}"

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Callable[..., Awaitable[dict[str, Any]]],
        send: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        path = scope.get("path", "")
        relay_path = _is_relay_path(path)
        origin = request.headers.get("origin", "")
        fetch_site = request.headers.get("sec-fetch-site", "").casefold()
        if self.mobile_host and (
            not request.client or request.client.host != "127.0.0.1"
            or request.headers.getlist("host") != [self.mobile_host]
            or (relay_path and (
                (origin and origin != self.mobile_origin)
                or fetch_site in {"cross-site", "same-site"}
            ))
        ):
            await JSONResponse({"error": "local access only"}, status_code=403)(scope, receive, send)
            return
        if not relay_path:
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Referrer-Policy"] = "no-referrer"
            await send(message)

        if (
            request.method not in {"GET", "HEAD"}
            and fetch_site == "cross-site"
        ):
            await JSONResponse(
                {"error": "cross-site request denied"},
                status_code=403,
            )(scope, receive, send_with_headers)
            return
        access_mode = path == "/relay/app/access-mode" and request.method == "GET"
        local_browser = (
            self.mobile_host and fetch_site == "same-origin"
            and (request.method in {"GET", "HEAD"} or origin == self.mobile_origin)
            and (path == "/relay/healthz" or path.startswith((
                "/relay/app/", "/relay/avatars/", "/relay/uploads/",
                "/relay/mobile-manager/", "/relay/workroom/",
            )))
        )
        if not access_mode and not local_browser and not self.auth.authorized(request):
            await JSONResponse(
                {"error": "unauthorized"}, status_code=401,
            )(scope, receive, send_with_headers)
            return
        if local_browser:
            scope["sienna.mobile_browser"] = True
        await self.app(scope, receive, send_with_headers)


def _is_relay_path(path: str) -> bool:
    return path == "/relay" or path.startswith("/relay/")
