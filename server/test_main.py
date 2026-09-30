import asyncio
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from server.attachments import AttachmentStore
from server.main import (
    ChatRequest,
    app,
    delete_conversation,
    download_attachment,
    health,
    prepare_chat_prompt,
    reply_busy,
    resolve_attachments,
    send_reply,
    ReplySend,
    upload_attachment,
)
from server.storage import ChatStorage


class HealthTest(unittest.IsolatedAsyncioTestCase):
    async def test_health(self):
        self.assertIn("/health", {route.path for route in app.routes})
        self.assertEqual(
            await health(),
            {"ok": True, "service": "sienna-lucien-home"},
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
        with patch("server.main.reply_coordinator", coordinator):
            self.assertEqual(await reply_busy(), {"busy": True})


class FakeRequest:
    def __init__(self, content: bytes, content_type: str):
        self.content = content
        self.headers = {"content-type": content_type}

    async def body(self) -> bytes:
        return self.content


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

    async def test_upload_download_resolve_and_conversation_cleanup(self):
        uploaded = await upload_attachment(FakeRequest(b"1234", "image/png"), "tiny.png")
        stored_name = uploaded["url"].removeprefix("/relay/uploads/")

        downloaded = download_attachment(stored_name)
        self.assertEqual(Path(downloaded.path).read_bytes(), b"1234")
        self.assertEqual(downloaded.media_type, "image/png")

        resolved = resolve_attachments([uploaded])
        self.assertTrue(Path(resolved[0]["path"]).is_file())

        self.storage.bind_conversation("other", "codex", "codex")
        self.storage.save_message("other", "sienna", "codex", "user", "附件", [uploaded])
        self.assertEqual(await delete_conversation("other"), {"ok": True})
        self.assertFalse(Path(downloaded.path).exists())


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
