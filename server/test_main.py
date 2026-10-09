import asyncio
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from server.attachments import AttachmentStore
from server.events import EventHub
from server.integrations import ProviderError
from server.main import (
    ChatRequest,
    app,
    download_attachment,
    prepare_chat_prompt,
    relay_health,
    send_reply,
    ReplySend,
    stream_events,
    upload_attachment,
)
from server.replies import ReplyCoordinator
from server.storage import ChatStorage
from server.test_auth import asgi_request


PUBLIC_SECRET = "public-route-test-secret"
WEB_ROOT = Path(__file__).resolve().parents[1] / "web"


class StaticPwaBehaviorTest(unittest.IsolatedAsyncioTestCase):
    async def test_real_pwa_files_are_public_with_expected_types_and_cache_headers(self):
        cases = {
            "/": ("index.html", "text/html", "no-cache"),
            "/app.js": ("app.js", "text/javascript", "public, max-age=86400"),
            "/app.css": ("app.css", "text/css", "public, max-age=86400"),
            "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json", "public, max-age=86400"),
            "/icon-192.png": ("icon-192.png", "image/png", "public, max-age=86400"),
            "/icon-512.png": ("icon-512.png", "image/png", "public, max-age=86400"),
            "/sw.js": ("sw.js", "text/javascript", "no-cache"),
        }
        for path, (filename, content_type, cache_control) in cases.items():
            with self.subTest(path=path):
                response = await asgi_request(app, "GET", path)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.body, (WEB_ROOT / filename).read_bytes())
                self.assertIn(content_type, response.headers["content-type"])
                self.assertEqual(response.headers["cache-control"], cache_control)

    async def test_missing_and_traversal_paths_are_404_while_relay_stays_protected(self):
        self.assertEqual((await asgi_request(app, "GET", "/missing.js")).status_code, 404)
        self.assertEqual((await asgi_request(app, "GET", "/../backend/server.mjs")).status_code, 404)
        relay = await asgi_request(app, "GET", "/relay/healthz")
        self.assertEqual(relay.status_code, 401)
        self.assertEqual(relay.json(), {"error": "unauthorized"})

    async def test_pwa_keeps_upload_push_provider_and_speech_paths_without_secrets(self):
        html = (WEB_ROOT / "index.html").read_text(encoding="utf-8")
        script = (WEB_ROOT / "app.js").read_text(encoding="utf-8")
        worker = (WEB_ROOT / "sw.js").read_text(encoding="utf-8")
        for pattern in (
            r"/app/upload", r"/app/push_test", r"/app/conversations",
            r"claude_code_cli", r"anthropic_compatible", r"openai_compatible",
            r"speechSynthesis\.speak", r"voiceschanged", r"await file\.arrayBuffer\(\)",
            r"/models", r"获取模型",
        ):
            self.assertRegex(script, pattern)
        self.assertIn("Lucien 模型通道", html)
        self.assertIn("记忆整理模型", html)
        self.assertIn('id="memoryWriterMode"', html)
        self.assertIn('id="memoryWriterConsentCheck"', html)
        self.assertIn('id="memoryWriterModelSelect"', html)
        self.assertIn('id="memoryWriterModel"', html)
        self.assertIn('<select id="apiModel">', html)
        self.assertNotIn('id="messageActionDialog"', html)
        self.assertNotIn("modelOptions", html)
        self.assertIn('openSettings("chat")', script)
        self.assertIn('go(settingsReturnView)', script)
        self.assertIn('/app/settings/memory-writer', script)
        self.assertIn('/app/settings/memory-writer/retry', script)
        self.assertIn('confirm_external_evidence', script)
        self.assertIn('codexModels = result.codex_models', script)
        self.assertIn('loadMemoryWriterModels', script)
        self.assertIn('messageTool("编辑"', script)
        self.assertIn('messageTool("重新生成"', script)
        self.assertIn('messageTool("朗读这条回复"', script)
        self.assertIn("showNotification", worker)
        combined = html + script + worker
        self.assertNotRegex(combined, r"CLAUDE_(?:ANTHROPIC|OPENAI)_(?:API_KEY|BASE_URL|MODEL)")
        self.assertNotRegex(script, r"localStorage\.(?:setItem|getItem)\([^)]*(?:api.?key|base.?url|model)")


class PublicMemory:
    async def read_now(self): return ""
    async def read_home(self): return ""
    async def read_ob(self): return ""
    async def read_shared(self): return ""
    async def hold(self, _content): return None
    async def record(self, _event): return None


class PublicServices:
    def __init__(self):
        self.calls = []
        self.fail = False

    async def _result(self, name, *args):
        self.calls.append((name, args))
        if self.fail:
            raise ProviderError("provider unavailable")
        return None

    async def available_providers(self):
        if self.fail:
            raise ProviderError("provider unavailable")
        return {"anthropic_compatible"}

    async def settings(self):
        await self._result("settings")
        return [{"provider_id": "anthropic_compatible", "api_key_configured": True}]

    def writer_settings(self, _default_codex_model):
        return {
            "mode": "dedicated", "provider_id": "codex", "profile_id": "",
            "model": "codex-model", "legacy_default": True, "evidence_approved": True,
        }

    def update_writer_settings(self, body, _default_codex_model):
        self.calls.append(("update_writer_settings", (body,)))
        return {**body, "legacy_default": False, "evidence_approved": True}

    async def update_settings(self, provider, body):
        await self._result("update_settings", provider, body)
        return [{"provider_id": provider, "api_key_configured": True}]

    async def list_models(self, provider, base_url, api_key, profile_id=""):
        await self._result("list_models", provider, base_url, api_key, profile_id)
        return ["model-a", "model-b"]

    async def use_profile(self, provider, profile_id):
        await self._result("use_profile", provider, profile_id)
        return [{"provider_id": provider, "active_profile_id": profile_id}]

    async def vapid_public_key(self):
        await self._result("vapid_public_key")
        return "public-key"

    async def subscribe(self, subscription, user_agent):
        await self._result("subscribe", subscription, user_agent)

    async def unsubscribe(self, endpoint):
        await self._result("unsubscribe", endpoint)

    async def test_push(self):
        await self._result("test_push")
        return {"ok": True, "sent": 1, "dead": 0}

    async def notify_reply(self, message_id):
        await self._result("notify_reply", message_id)


class PublicApiBehaviorTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        root = Path(self.temporary_directory.name)
        self.storage = ChatStorage(root / "relay.db")
        self.attachments = AttachmentStore(root / "uploads", max_bytes=4)
        self.events = EventHub(heartbeat_seconds=60)
        self.services = PublicServices()
        self.codex_calls = []

        async def codex_reply(conversation_id, message_id, _external, _attachments):
            self.codex_calls.append((conversation_id, message_id))
            return "CODEX:ok"

        self.coordinator = ReplyCoordinator(
            self.storage,
            self.attachments,
            self.events,
            PublicMemory(),
            self.services,
            codex_reply,
        )
        self.patches = [
            patch("server.main.storage", self.storage),
            patch("server.main.attachment_store", self.attachments),
            patch("server.main.event_hub", self.events),
            patch("server.main.local_executor", self.services),
            patch("server.main.reply_coordinator", self.coordinator),
        ]
        for item in self.patches:
            item.start()
        from server import main
        self.old_auth = main.relay_auth
        self.old_secret = main.relay_auth._secret
        main.relay_auth._secret = PUBLIC_SECRET

    def tearDown(self):
        from server import main
        self.old_auth._secret = self.old_secret
        main.relay_auth = self.old_auth
        for item in reversed(self.patches):
            item.stop()
        self.temporary_directory.cleanup()

    async def request(self, method, target, body=None, headers=None):
        request_headers = dict(headers or {})
        encoded = b""
        if body is not None:
            encoded = json.dumps(body).encode()
            request_headers.setdefault("Content-Type", "application/json")
        return await asgi_request(app, method, target, request_headers, encoded)

    async def login_headers(self):
        response = await self.request(
            "POST",
            "/relay/app/session",
            headers={"Authorization": f"Bearer {PUBLIC_SECRET}", "Host": "localhost"},
        )
        self.assertEqual(response.status_code, 200)
        cookie = response.headers["set-cookie"].split(";", 1)[0]
        return {"Cookie": cookie}

    async def test_conversation_history_send_and_mutations_use_fastapi_directly(self):
        headers = await self.login_headers()
        sent = await self.request("POST", "/relay/app/send", {
            "conversation_id": "chat-one", "sender_id": "sienna",
            "agent_id": "codex", "provider_id": "codex", "text": "hello",
            "attachments": [],
        }, headers)
        self.assertEqual(sent.status_code, 202)
        await self.coordinator.wait_idle("chat-one")
        self.assertEqual(len(self.codex_calls), 1)

        history = await self.request("GET", "/relay/app/history?conversation_id=chat-one", headers=headers)
        self.assertEqual([item["text"] for item in history.json()["messages"]], ["hello", "CODEX:ok"])
        self.assertEqual(history.json()["conversation"]["provider_id"], "codex")
        conversations = await self.request("GET", "/relay/app/conversations", headers=headers)
        self.assertEqual(conversations.json()["conversations"][0]["id"], "chat-one")

        renamed = await self.request("PATCH", "/relay/app/conversations/chat-one", {"title": "新名字"}, headers)
        switched = await self.request("PATCH", "/relay/app/conversations/chat-one", {"provider_id": "anthropic_compatible"}, headers)
        self.assertEqual((renamed.status_code, switched.status_code), (200, 200))
        self.assertEqual(self.storage.get_conversation("chat-one")["title"], "新名字")
        self.assertEqual(self.storage.get_conversation("chat-one")["provider_id"], "anthropic_compatible")
        deleted = await self.request("DELETE", "/relay/app/conversations/chat-one", headers=headers)
        self.assertEqual(deleted.status_code, 200)
        self.assertIsNone(self.storage.get_conversation("chat-one"))

    async def test_upload_download_and_limits_are_authenticated(self):
        unauthorized = await asgi_request(app, "POST", "/relay/app/upload?name=tiny.txt", {
            "Content-Type": "text/plain",
        }, b"1234")
        self.assertEqual(unauthorized.status_code, 401)
        headers = await self.login_headers()
        uploaded = await asgi_request(app, "POST", "/relay/app/upload?name=tiny.txt", {
            **headers, "Content-Type": "text/plain",
        }, b"1234")
        self.assertEqual(uploaded.status_code, 201)
        downloaded = await self.request("GET", uploaded.json()["url"], headers=headers)
        self.assertEqual(downloaded.body, b"1234")
        self.assertIn("private", downloaded.headers["cache-control"])
        too_large = await asgi_request(app, "POST", "/relay/app/upload?name=large.txt", {
            **headers, "Content-Type": "text/plain",
        }, b"12345")
        self.assertEqual(too_large.status_code, 413)
        self.assertEqual(too_large.json(), {"error": "body too large"})
        invalid = await self.request("GET", "/relay/uploads/not-valid.exe", headers=headers)
        self.assertEqual(invalid.status_code, 404)

    async def test_default_upload_limit_accepts_common_image_sizes_through_ten_megabytes(self):
        headers = await self.login_headers()
        root = Path(self.temporary_directory.name) / "boundary-uploads"
        boundary_store = AttachmentStore(root)
        with patch("server.main.attachment_store", boundary_store):
            for megabytes in (1, 2, 3, 5, 10):
                with self.subTest(megabytes=megabytes):
                    size = megabytes * 1024 * 1024
                    response = await asgi_request(
                        app,
                        "POST",
                        f"/relay/app/upload?name={megabytes}mb.png",
                        {**headers, "Content-Type": "image/png"},
                        bytes(size),
                    )
                    self.assertEqual(response.status_code, 201)
                    self.assertEqual(response.json()["size"], size)

            too_large = await asgi_request(
                app,
                "POST",
                "/relay/app/upload?name=over-limit.png",
                {**headers, "Content-Type": "image/png"},
                bytes(10 * 1024 * 1024 + 1),
            )
            self.assertEqual(too_large.status_code, 413)
            self.assertEqual(too_large.json(), {"error": "body too large"})

    async def test_public_sse_emits_each_stored_message_once_in_order(self):
        self.assertIn("/relay/app/stream", {route.path for route in app.routes})
        response = await stream_events("sse-chat")
        stream = response.body_iterator
        self.assertIn("no-cache", response.headers["cache-control"])
        self.assertEqual(response.headers["x-accel-buffering"], "no")
        await anext(stream)
        headers = await self.login_headers()
        sent = await self.request("POST", "/relay/app/send", {
            "conversation_id": "sse-chat", "text": "hello",
        }, headers)
        self.assertEqual(sent.status_code, 202)
        user_frame = await anext(stream)
        await self.coordinator.wait_idle("sse-chat")
        assistant_frame = await anext(stream)
        frames = [json.loads(frame.removeprefix("data: ")) for frame in (user_frame, assistant_frame)]
        self.assertEqual([item["text"] for item in frames], ["hello", "CODEX:ok"])
        self.assertEqual(len(self.storage.history("sse-chat", 0, 10)), 2)
        await stream.aclose()

    async def test_settings_and_push_call_only_explicit_service_actions(self):
        headers = await self.login_headers()
        with patch("server.main.list_codex_models", return_value=["codex-a"]):
            settings = await self.request("GET", "/relay/app/settings", headers=headers)
        self.assertEqual(settings.status_code, 200)
        self.assertEqual(settings.json()["codex_models"], ["codex-a"])
        updated = await self.request("PUT", "/relay/app/settings/claude/anthropic_compatible", {
            "base_url": "https://gateway.test/v1", "api_key": "key", "model": "model",
        }, headers)
        self.assertEqual(updated.status_code, 200)
        writer = await self.request("PUT", "/relay/app/settings/memory-writer", {
            "mode": "dedicated", "provider_id": "codex", "model": "codex-model",
        }, headers)
        self.assertEqual(writer.json()["memory_writer"]["provider_id"], "codex")
        retry = await self.request(
            "POST", "/relay/app/settings/memory-writer/retry", {}, headers,
        )
        self.assertEqual(retry.json(), {"accepted": 0})
        models = await self.request("POST", "/relay/app/settings/claude/anthropic_compatible/models", {
            "base_url": "https://gateway.test/v1", "api_key": "key",
        }, headers)
        self.assertEqual(models.json(), {"models": ["model-a", "model-b"]})
        self.assertEqual((await self.request("GET", "/relay/app/vapid_public", headers=headers)).json(), {"key": "public-key"})
        subscription = {"endpoint": "https://push.test/1", "keys": {"p256dh": "p", "auth": "a"}}
        await self.request("POST", "/relay/app/subscribe", subscription, {**headers, "User-Agent": "phone"})
        before_invalid = len(self.services.calls)
        invalid = await self.request("POST", "/relay/app/subscribe", {
            "endpoint": "http://not-secure", "keys": {"p256dh": "p", "auth": "a"},
        }, headers)
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(invalid.json(), {"error": "invalid subscription"})
        self.assertEqual(len(self.services.calls), before_invalid)
        await self.request("POST", "/relay/app/unsubscribe", {"endpoint": subscription["endpoint"]}, headers)
        await self.request("POST", "/relay/app/push_test", {}, headers)
        self.assertEqual([name for name, _ in self.services.calls[:8]], [
            "settings", "update_settings", "update_writer_settings", "list_models",
            "vapid_public_key", "subscribe", "unsubscribe", "test_push",
        ])

    async def test_invalid_public_request_uses_stable_error_shape(self):
        headers = await self.login_headers()
        cases = (
            ("POST", "/relay/app/subscribe", {"endpoint": "https://push.test/1"}),
            ("PATCH", "/relay/app/conversations/main", {"title": "x" * 121}),
        )
        for method, path, body in cases:
            with self.subTest(path=path):
                response = await self.request(method, path, body, headers)
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.json(), {"error": "invalid request"})

    async def test_busy_and_provider_unavailable_fail_without_breaking_codex_chat(self):
        headers = await self.login_headers()
        release = asyncio.Event()

        async def blocked_reply(_conversation_id, _message_id, _external, _attachments):
            await release.wait()
            return "done"

        self.coordinator.codex_reply = blocked_reply
        await self.request("POST", "/relay/app/send", {"text": "hold"}, headers)
        busy = await self.request("PUT", "/relay/app/settings/claude/anthropic_compatible", {
            "base_url": "https://gateway.test/v1", "api_key": "key", "model": "model",
        }, headers)
        self.assertEqual(busy.status_code, 409)
        release.set()
        await self.coordinator.wait_idle("main")

        self.services.fail = True
        unavailable = await self.request("GET", "/relay/app/settings", headers=headers)
        self.assertEqual(unavailable.status_code, 503)
        self.assertEqual(unavailable.json(), {"error": "service unavailable"})
        self.coordinator.codex_reply = lambda *_args: asyncio.sleep(0, result="still works")
        sent = await self.request("POST", "/relay/app/send", {"conversation_id": "offline", "text": "hello"}, headers)
        self.assertEqual(sent.status_code, 202)
        with self.assertLogs("server.replies", level="WARNING"):
            await self.coordinator.wait_idle("offline")
        self.assertEqual([row["text"] for row in self.storage.history("offline", 0, 10)], ["hello", "still works"])


class HealthTest(unittest.IsolatedAsyncioTestCase):
    async def test_health(self):
        self.assertIn("/relay/healthz", {route.path for route in app.routes})
        self.assertEqual(
            await relay_health(),
            {"ok": True},
        )


class FakeCoordinator:
    def __init__(self):
        self.calls = []
        self.any_busy = True

    async def submit(self, *args):
        self.calls.append(args)
        return {"id": 17}


class ReplyRouteTest(unittest.IsolatedAsyncioTestCase):
    async def test_send_route_forwards_only_structured_fields_to_coordinator(self):
        coordinator = FakeCoordinator()
        body = ReplySend(
            conversation_id="main",
            sender_id="sienna",
            agent_id="codex",
            provider_id="codex",
            text="hello",
            attachments=[{"url": "/relay/uploads/file.txt", "name": "file.txt"}],
        )

        with patch("server.main.reply_coordinator", coordinator):
            result = await send_reply(body)

        self.assertEqual(result, {"id": 17})
        self.assertEqual(coordinator.calls, [(
            "main",
            "sienna",
            "codex",
            "codex",
            "hello",
            [{"url": "/relay/uploads/file.txt", "name": "file.txt"}],
        )])


class FakeRequest:
    def __init__(self, content: bytes, content_type: str):
        self.content = content
        self.headers = {"content-type": content_type}

    async def stream(self):
        yield self.content


class AttachmentRouteTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        root = Path(self.temporary_directory.name)
        self.storage = ChatStorage(root / "relay.db")
        self.attachments = AttachmentStore(root / "uploads", max_bytes=4)
        self.storage_patch = patch("server.main.storage", self.storage)
        self.attachments_patch = patch("server.main.attachment_store", self.attachments)
        self.storage_patch.start()
        self.attachments_patch.start()

    def tearDown(self):
        self.attachments_patch.stop()
        self.storage_patch.stop()
        self.temporary_directory.cleanup()

    async def test_upload_download_and_resolve(self):
        uploaded = await upload_attachment(FakeRequest(b"1234", "image/png"), "tiny.png")
        stored_name = uploaded["url"].removeprefix("/relay/uploads/")

        downloaded = download_attachment(stored_name)
        self.assertEqual(Path(downloaded.path).read_bytes(), b"1234")
        self.assertEqual(downloaded.media_type, "image/png")

        resolved = self.attachments.resolve([uploaded])
        self.assertTrue(Path(resolved[0]["path"]).is_file())


class ContextOrchestrationTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 1.0

    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.storage = ChatStorage(Path(self.temporary_directory.name) / "relay.db")
        self.storage_patch = patch("server.main.storage", self.storage)
        self.storage_patch.start()

    def tearDown(self):
        self.storage_patch.stop()
        self.temporary_directory.cleanup()

    def save_long_history(self) -> list[dict[str, object]]:
        self.storage.bind_conversation("main", "codex", "codex")
        return [
            self.storage.save_message(
                "main",
                "sienna" if index % 2 else "lucien",
                "codex",
                "user" if index % 2 else "assistant",
                f"raw-{index}-" + "界" * 2_000,
                [{"name": "current.txt"}] if index == 25 else [],
            )
            for index in range(1, 26)
        ]

    async def test_fastapi_projects_sqlite_history_before_adding_external_context(self):
        messages = self.save_long_history()
        summary_requests = []

        async def fake_summary(request):
            summary_requests.append(request)
            source_id = next(row["id"] for row in request.messages if row["role"] == "user")
            return json.dumps(
                {
                    "items": [
                        {
                            "kind": "active",
                            "text": "continue this",
                            "source_message_ids": [source_id],
                        }
                    ],
                    "bridge": "",
                }
            )

        body = ChatRequest(
            conversation_id="main",
            current_message_id=messages[-1]["id"],
            home_memory="home secret",
            ob_memory="OB secret",
            shared_memory="shared secret",
            request_context="weather secret",
        )
        with patch("server.main.summarize_context", new=fake_summary):
            prompt = await prepare_chat_prompt(body)

        self.assertEqual(len(summary_requests), 1)
        summary_input = json.dumps(
            {
                "capsule": summary_requests[0].previous_capsule,
                "messages": summary_requests[0].messages,
            },
            ensure_ascii=False,
        )
        self.assertNotIn("home secret", summary_input)
        self.assertNotIn("OB secret", summary_input)
        self.assertNotIn("shared secret", summary_input)
        self.assertNotIn("weather secret", summary_input)
        self.assertIn("home secret", prompt)
        self.assertIn("OB secret", prompt)
        self.assertIn("shared secret", prompt)
        self.assertIn("weather secret", prompt)
        self.assertEqual(prompt.count(str(messages[-1]["text"])), 1)
        _, saved_state = self.storage.load_projection_inputs("main", messages[-1]["id"])
        self.assertEqual(saved_state["covered_through_message_id"], summary_requests[0].proposed_covered_through_message_id)
        self.assertEqual(len(self.storage.history("main", 0, 100)), 25)

    async def test_invalid_current_message_is_rejected_before_projection(self):
        self.storage.bind_conversation("main", "codex", "codex")
        user = self.storage.save_message("main", "sienna", "codex", "user", "hello", [])
        assistant = self.storage.save_message("main", "lucien", "codex", "assistant", "hi", [])
        self.storage.bind_conversation("other", "codex", "codex")
        other = self.storage.save_message("other", "sienna", "codex", "user", "elsewhere", [])

        cases = [
            (999_999, 404),
            (other["id"], 404),
            (assistant["id"], 422),
        ]
        for message_id, status_code in cases:
            with self.subTest(message_id=message_id):
                with self.assertRaises(HTTPException) as raised:
                    await prepare_chat_prompt(
                        ChatRequest(conversation_id="main", current_message_id=message_id)
                    )
                self.assertEqual(raised.exception.status_code, status_code)
        self.assertGreater(user["id"], 0)

    async def test_summary_timeout_keeps_state_and_fallback_tail_strictly_uncovered(self):
        messages = self.save_long_history()
        existing_state = {
            "version": 1,
            "capsule": {
                "items": [
                    {"kind": "active", "text": "keep this", "source_message_ids": [messages[0]["id"]]}
                ],
                "bridge": "",
            },
            "covered_through_message_id": messages[4]["id"],
            "rotations_since_rebuild": 1,
            "updated_at": "2026-09-30T10:00:00Z",
        }
        self.storage.save_context_state("main", existing_state)

        async def timed_out(_request):
            raise TimeoutError("late")

        with (
            patch("server.main.summarize_context", new=timed_out),
            self.assertLogs("server.context_projection", level="WARNING"),
        ):
            prompt = await prepare_chat_prompt(
                ChatRequest(conversation_id="main", current_message_id=messages[-1]["id"])
            )

        _, saved_state = self.storage.load_projection_inputs("main", messages[-1]["id"])
        raw_ids = [int(value) for value in re.findall(r"message_id=(\d+)", prompt)]
        self.assertEqual(saved_state, existing_state)
        self.assertTrue(raw_ids)
        self.assertTrue(all(message_id > messages[4]["id"] for message_id in raw_ids))
        self.assertEqual(prompt.count(str(messages[-1]["text"])), 1)
        for covered in messages[:5]:
            self.assertNotIn(str(covered["text"]), prompt)


if __name__ == "__main__":
    unittest.main()
