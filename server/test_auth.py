import asyncio
import hashlib
import hmac
import io
import json
import logging
import time
import unittest
from dataclasses import dataclass
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, Response

from server.auth import RelayAuth, RelayAuthMiddleware


RELAY_SECRET = "relay-secret-for-tests"


@dataclass
class AsgiResponse:
    status_code: int
    headers: dict[str, str]
    body: bytes

    @property
    def text(self) -> str:
        return self.body.decode()

    def json(self) -> object:
        return json.loads(self.body)


async def asgi_request(
    app: FastAPI,
    method: str,
    target: str,
    headers: dict[str, str] | None = None,
    body: bytes = b"",
    client_host: str = "127.0.0.1",
) -> AsgiResponse:
    parsed = urlsplit(target)
    raw_headers = [
        (name.lower().encode("latin-1"), value.encode("latin-1"))
        for name, value in (headers or {}).items()
    ]
    if not any(name == b"host" for name, _ in raw_headers):
        raw_headers.append((b"host", b"testserver"))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": parsed.path,
        "raw_path": parsed.path.encode(),
        "query_string": parsed.query.encode(),
        "headers": raw_headers,
        "client": (client_host, 12345),
        "server": ("testserver", 80),
        "root_path": "",
    }
    sent: list[dict[str, object]] = []
    received = False
    response_complete = asyncio.Event()

    async def receive() -> dict[str, object]:
        nonlocal received
        if not received:
            received = True
            return {"type": "http.request", "body": body, "more_body": False}
        await response_complete.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, object]) -> None:
        sent.append(message)
        if message["type"] == "http.response.body" and not message.get("more_body"):
            response_complete.set()

    await app(scope, receive, send)
    start = next(message for message in sent if message["type"] == "http.response.start")
    body = b"".join(
        message.get("body", b"")
        for message in sent
        if message["type"] == "http.response.body"
    )
    response_headers = {
        name.decode("latin-1").lower(): value.decode("latin-1")
        for name, value in start["headers"]
    }
    return AsgiResponse(int(start["status"]), response_headers, body)


def signed_cookie(expiry_ms: int, nonce: str = "test-nonce", secret: str = RELAY_SECRET) -> str:
    payload = f"{expiry_ms}.{nonce}"
    signature = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{signature}"


def make_app(secret: str = RELAY_SECRET, mobile_port: str = "") -> tuple[FastAPI, dict[str, int]]:
    app = FastAPI()
    auth = RelayAuth(secret)
    calls = {"post": 0}

    @app.get("/public")
    async def public() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/relay/healthz")
    async def health() -> dict[str, bool]:
        return {"ok": True}

    @app.post("/relay/action")
    async def mutate() -> dict[str, bool]:
        calls["post"] += 1
        return {"ok": True}

    @app.post("/relay/app/session")
    async def session(request: Request, response: Response) -> dict[str, bool]:
        auth.set_session_cookie(response, request)
        return {"ok": True}

    app.add_middleware(RelayAuthMiddleware, auth=auth, **({"mobile_port": mobile_port} if mobile_port else {}))
    return app, calls


class RelayAuthBehaviorTest(unittest.TestCase):
    def setUp(self):
        self.app, self.calls = make_app()

    def request(
        self,
        method: str,
        path: str,
        headers: dict[str, str] | None = None,
        body: bytes = b"",
    ) -> AsgiResponse:
        return asyncio.run(asgi_request(self.app, method, path, headers, body))

    def test_mobile_browser_without_password_preserves_other_route_boundaries(self):
        app, _calls = make_app(mobile_port="8787")
        local = {"Host": "127.0.0.1:8787", "Origin": "http://127.0.0.1:8787",
                 "Sec-Fetch-Site": "same-origin"}
        for headers, client in (
            ({**local, "Host": "foreign.test:8787"}, "127.0.0.1"),
            ({**local, "Origin": "http://127.0.0.1:9999"}, "127.0.0.1"),
            ({**local, "Sec-Fetch-Site": "same-site"}, "127.0.0.1"),
            (local, "192.0.2.2"),
        ):
            response = asyncio.run(asgi_request(app, "GET", "/relay/healthz", headers, client_host=client))
            self.assertEqual(response.status_code, 403)

        same_origin_get = {key: value for key, value in local.items() if key != "Origin"}
        browser = asyncio.run(asgi_request(app, "GET", "/relay/healthz", same_origin_get))
        self.assertEqual(browser.status_code, 200)
        self.assertNotIn("set-cookie", browser.headers)
        self.assertEqual(asyncio.run(asgi_request(app, "GET", "/relay/healthz", {"Host": local["Host"]})).status_code, 401)
        self.assertEqual(asyncio.run(asgi_request(app, "POST", "/relay/app/session", same_origin_get)).status_code, 401)
        self.assertEqual(asyncio.run(asgi_request(app, "POST", "/relay/action", local)).status_code, 401)
        internal = asyncio.run(asgi_request(app, "POST", "/relay/action", {
            **local, "Authorization": f"Bearer {RELAY_SECRET}",
        }))
        self.assertEqual(internal.status_code, 200)

    def test_relay_paths_reject_missing_and_wrong_credentials(self):
        for headers in ({}, {"Authorization": "Bearer wrong"}):
            with self.subTest(headers=headers):
                response = self.request("GET", "/relay/healthz", headers)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.json(), {"error": "unauthorized"})

    def test_unconfigured_auth_never_accepts_empty_credentials(self):
        app, _calls = make_app("")
        response = asyncio.run(asgi_request(
            app,
            "GET",
            "/relay/healthz",
            {"Authorization": "Bearer "},
        ))
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), {"error": "unauthorized"})

    def test_correct_bearer_and_valid_cookie_reach_route(self):
        bearer = {"Authorization": f"Bearer {RELAY_SECRET}"}
        self.assertEqual(self.request("GET", "/relay/healthz", bearer).status_code, 200)

        cookie = signed_cookie(int(time.time() * 1000) + 60_000)
        response = self.request(
            "GET",
            "/relay/healthz",
            {"Cookie": f"sienna_session={cookie}"},
        )
        self.assertEqual(response.status_code, 200)

    def test_malformed_expired_and_wrong_signature_cookies_are_rejected(self):
        future = int(time.time() * 1000) + 60_000
        cookies = (
            "malformed",
            signed_cookie(int(time.time() * 1000) - 1),
            signed_cookie(future, secret="wrong-secret"),
            f"{future}.bad nonce.{('0' * 64)}",
        )
        for cookie in cookies:
            with self.subTest(cookie=cookie):
                response = self.request(
                    "GET",
                    "/relay/healthz",
                    {"Cookie": f"sienna_session={cookie}"},
                )
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.json(), {"error": "unauthorized"})

    def test_cross_site_mutation_is_rejected_before_handler(self):
        response = self.request(
            "POST",
            "/relay/action",
            {
                "Authorization": f"Bearer {RELAY_SECRET}",
                "Sec-Fetch-Site": "cross-site",
            },
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {"error": "cross-site request denied"})
        self.assertEqual(self.calls["post"], 0)

    def test_non_relay_route_remains_public(self):
        response = self.request("GET", "/public")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True})

    def test_session_cookie_has_compatible_flags_and_no_secret_leaks(self):
        captured = io.StringIO()
        handler = logging.StreamHandler(captured)
        root = logging.getLogger()
        root.addHandler(handler)
        try:
            response = self.request(
                "POST",
                "/relay/app/session",
                {
                    "Authorization": f"Bearer {RELAY_SECRET}",
                    "X-Forwarded-Proto": "https",
                },
            )
        finally:
            root.removeHandler(handler)

        self.assertEqual(response.status_code, 200)
        cookie = response.headers["set-cookie"]
        self.assertIn("sienna_session=", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=strict", cookie)
        self.assertIn("Path=/relay/", cookie)
        self.assertIn("Max-Age=31536000", cookie)
        self.assertIn("Secure", cookie)
        self.assertEqual(response.headers["referrer-policy"], "no-referrer")
        self.assertNotIn(RELAY_SECRET, response.text)
        self.assertNotIn(RELAY_SECRET, cookie)
        self.assertNotIn(RELAY_SECRET, captured.getvalue())

    def test_public_host_also_gets_secure_cookie(self):
        response = self.request(
            "POST",
            "/relay/app/session",
            {
                "Authorization": f"Bearer {RELAY_SECRET}",
                "Host": "home.example.com",
            },
        )
        self.assertIn("Secure", response.headers["set-cookie"])


if __name__ == "__main__":
    unittest.main()
