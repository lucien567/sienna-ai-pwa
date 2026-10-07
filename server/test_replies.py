import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from server.attachments import AttachmentStore
from server.events import EventHub
from server.replies import ReplyCoordinator, ReplyError
from server.storage import ChatStorage


class FakeMemory:
    def __init__(self):
        self.interactions = []
        self.held = []

    async def read_now(self):
        return "NOW"

    async def read_home(self):
        return "HOME"

    async def read_ob(self):
        return "OB"

    async def read_shared(self):
        return "SHARED"

    async def hold(self, content):
        self.held.append(content)

    async def record(self, event):
        self.interactions.append(event)


class FakeExecutor:
    def __init__(self):
        self.jobs = []
        self.notifications = []
        self.available = {"claude_code_cli", "anthropic_compatible", "openai_compatible", "codex"}

    async def available_providers(self):
        return self.available

    async def execute(self, job):
        self.jobs.append(job)
        return {"text": f"NODE:{job['text']}", "thread_id": f"{job['provider_id']}:thread"}

    async def notify_reply(self, message_id):
        self.notifications.append(message_id)


class FailingMemory:
    async def read_now(self):
        raise RuntimeError("offline")

    async def read_home(self):
        raise RuntimeError("offline")

    async def read_ob(self):
        raise RuntimeError("offline")

    async def read_shared(self):
        raise RuntimeError("offline")

    async def hold(self, _content):
        raise RuntimeError("offline")

    async def record(self, _event):
        raise RuntimeError("offline")


class ReplyCoordinatorTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        root = Path(self.temporary_directory.name)
        self.storage = ChatStorage(root / "relay.db")
        self.attachments = AttachmentStore(root / "uploads", 1024)
        self.events = EventHub(heartbeat_seconds=60)
        self.memory = FakeMemory()
        self.executor = FakeExecutor()
        self.codex_calls = []

        async def codex_reply(conversation_id, message_id, external, attachments=()):
            self.codex_calls.append((conversation_id, message_id, external, attachments))
            return "CODEX:ok"

        self.coordinator = ReplyCoordinator(
            self.storage,
            self.attachments,
            self.events,
            self.memory,
            self.executor,
            codex_reply,
        )

    def tearDown(self):
        self.temporary_directory.cleanup()

    async def test_fastapi_owns_memory_routing_storage_and_publication(self):
        stream = self.events.stream("main")
        await anext(stream)

        user = await self.coordinator.submit(
            conversation_id="main",
            sender_id="sienna",
            requested_agent_id="codex",
            requested_provider_id="codex",
            text="记住这个：只由 FastAPI 决策",
            attachments=[],
        )
        user_frame = await anext(stream)
        await self.coordinator.wait_idle("main")
        assistant_frame = await anext(stream)

        self.assertEqual(json.loads(user_frame.removeprefix("data: ")), user)
        self.assertEqual(json.loads(assistant_frame.removeprefix("data: "))["text"], "CODEX:ok")
        self.assertEqual(self.memory.held, ["只由 FastAPI 决策"])
        self.assertEqual(len(self.codex_calls), 1)
        external = self.codex_calls[0][2]
        self.assertEqual(external["home_memory"], "HOME")
        self.assertEqual(external["ob_memory"], "OB")
        self.assertEqual(external["shared_memory"], "SHARED")
        self.assertIn("NOW", external["request_context"])
        self.assertIn("saved to Ombre Brain", external["request_context"])
        self.assertEqual(self.executor.jobs, [])
        self.assertEqual(
            [row["text"] for row in self.storage.history("main", 0, 10)],
            ["记住这个：只由 FastAPI 决策", "CODEX:ok"],
        )
        await stream.aclose()

    async def test_codex_attachment_stays_on_the_fastapi_native_path(self):
        uploaded = self.attachments.upload("scan.png", "image/png", b"image")

        await self.coordinator.submit(
            "images", "sienna", "codex", "codex", "看看这张图", [uploaded],
        )
        await self.coordinator.wait_idle("images")

        self.assertEqual(self.executor.jobs, [])
        self.assertEqual(len(self.codex_calls), 1)
        resolved = self.codex_calls[0][3]
        self.assertEqual(resolved[0]["name"], "scan.png")
        self.assertTrue(Path(resolved[0]["path"]).is_file())

    async def test_same_conversation_is_serial_and_other_conversations_run_in_parallel(self):
        started = []
        releases = {name: asyncio.Event() for name in ("one", "two", "other")}

        async def controlled_reply(conversation_id, message_id, _external, _attachments):
            text = next(
                row["text"]
                for row in self.storage.history(conversation_id, 0, 20)
                if row["id"] == message_id
            )
            started.append(text)
            await releases[text].wait()
            return f"done:{text}"

        self.coordinator.codex_reply = controlled_reply
        await self.coordinator.submit("main", "sienna", "codex", "codex", "one", [])
        await self.coordinator.submit("main", "sienna", "codex", "codex", "two", [])
        await self.coordinator.submit("elsewhere", "sienna", "codex", "codex", "other", [])
        await asyncio.sleep(0)

        self.assertIn("one", started)
        self.assertIn("other", started)
        self.assertNotIn("two", started)

        releases["one"].set()
        for _ in range(20):
            if "two" in started:
                break
            await asyncio.sleep(0.01)
        self.assertIn("two", started)
        releases["two"].set()
        releases["other"].set()
        await self.coordinator.wait_idle("main")
        await self.coordinator.wait_idle("elsewhere")

    async def test_non_native_provider_gets_only_the_explicit_fastapi_job(self):
        await self.coordinator.submit(
            "claude-chat",
            "sienna",
            "claude",
            "anthropic_compatible",
            "你好",
            [],
        )
        await self.coordinator.wait_idle("claude-chat")

        self.assertEqual(len(self.executor.jobs), 1)
        job = self.executor.jobs[0]
        self.assertEqual(job["agent_id"], "claude")
        self.assertEqual(job["provider_id"], "anthropic_compatible")
        self.assertEqual(job["include_memory"], True)
        self.assertEqual(job["home_memory"], "HOME")
        self.assertEqual(job["ob_memory"], "OB")
        self.assertEqual(job["shared_memory"], "SHARED")
        self.assertEqual(self.codex_calls, [])

    async def test_busy_conversation_cannot_switch_or_delete(self):
        release = asyncio.Event()

        async def blocked_reply(_conversation_id, _message_id, _external, _attachments):
            await release.wait()
            return "done"

        self.coordinator.codex_reply = blocked_reply
        await self.coordinator.submit("busy", "sienna", "codex", "codex", "hold", [])
        await asyncio.sleep(0)

        with self.assertRaisesRegex(ReplyError, "conversation is busy"):
            await self.coordinator.switch_provider("busy", "anthropic_compatible")
        with self.assertRaisesRegex(ReplyError, "conversation is busy"):
            await self.coordinator.delete_conversation("busy")

        release.set()
        await self.coordinator.wait_idle("busy")

    async def test_memory_failures_do_not_block_reply(self):
        self.coordinator.memory = FailingMemory()

        with self.assertLogs("server.replies", level="WARNING"):
            await self.coordinator.submit(
                "offline", "sienna", "codex", "codex",
                "记住这个：离线也要回复", [],
            )
            await self.coordinator.wait_idle("offline")

        self.assertEqual(
            [row["text"] for row in self.storage.history("offline", 0, 10)],
            ["记住这个：离线也要回复", "CODEX:ok"],
        )
        external = self.codex_calls[0][2]
        self.assertEqual(external["home_memory"], "")
        self.assertEqual(external["ob_memory"], "")
        self.assertEqual(external["shared_memory"], "")
        self.assertIn("was unavailable", external["request_context"])

    async def test_provider_switch_resets_opaque_thread_and_keeps_canonical_history(self):
        await self.coordinator.submit("routes", "sienna", "codex", "codex", "first", [])
        await self.coordinator.wait_idle("routes")
        await self.coordinator.rename_conversation("routes", "保留标题")

        await self.coordinator.switch_provider("routes", "anthropic_compatible")
        await self.coordinator.submit(
            "routes", "sienna", "claude", "anthropic_compatible", "second", [],
        )
        await self.coordinator.wait_idle("routes")
        await self.coordinator.submit(
            "routes", "sienna", "claude", "anthropic_compatible", "third", [],
        )
        await self.coordinator.wait_idle("routes")

        first_job, second_job = self.executor.jobs
        self.assertEqual(first_job["thread_id"], "")
        self.assertEqual(
            [item["text"] for item in first_job["history"]],
            ["first", "CODEX:ok"],
        )
        self.assertEqual(second_job["thread_id"], "anthropic_compatible:thread")
        self.assertEqual(
            [item["text"] for item in second_job["history"][:3]],
            ["first", "CODEX:ok", "second"],
        )
        self.assertIn("second", second_job["history"][3]["text"])
        conversation = self.storage.get_conversation("routes")
        self.assertEqual(conversation["title"], "保留标题")
        self.assertEqual(conversation["agent_id"], "claude")
        self.assertEqual(conversation["provider_id"], "anthropic_compatible")

    async def test_delete_is_owned_by_fastapi_and_closes_the_event_stream(self):
        await self.coordinator.submit("temporary", "sienna", "codex", "codex", "hello", [])
        await self.coordinator.wait_idle("temporary")
        stream = self.events.stream("temporary")
        await anext(stream)

        await self.coordinator.delete_conversation("temporary")
        frame = await anext(stream)

        self.assertIn("event: conversation_deleted", frame)
        self.assertIsNone(self.storage.get_conversation("temporary"))
        self.assertEqual(self.storage.history("temporary", 0, 10), [])
        await stream.aclose()


if __name__ == "__main__":
    unittest.main()
