import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from server.attachments import AttachmentStore
from server.events import EventHub
from server.integrations import ProviderError
from server.memory_write import MemoryWriteResult, memory_intent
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
        return {
            "text": f"PROVIDER:{job['text']}",
            "thread_id": f"{job['provider_id']}:thread",
            "route": {
                "provider_id": job["provider_id"],
                "profile_id": "profile-1",
                "model": f"{job['provider_id']}-model",
                "destination_fingerprint": f"{job['provider_id']}-destination",
            },
        }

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


class FakeMemoryWriter:
    def __init__(self):
        self.calls = []
        self.pending = {}
        self.suppressed_through = {}
        self.latest_activity = {}
        self.autonomous_enabled = False

    @staticmethod
    def intent(text):
        return memory_intent(text)

    @staticmethod
    def pending_instruction(_intent):
        raise AssertionError("memory writer timing must not reach chat")

    def begin(self, conversation_id, message_id):
        self.pending.setdefault(conversation_id, set()).add(message_id)

    def note_activity(self, conversation_id, message_id):
        self.latest_activity[conversation_id] = message_id

    def suppress(self, conversation_id, message_id):
        self.suppressed_through[conversation_id] = message_id

    def is_suppressed(self, conversation_id, message_id):
        return message_id < self.suppressed_through.get(conversation_id, 0)

    def finish(self, conversation_id, message_id):
        self.pending.get(conversation_id, set()).discard(message_id)

    async def observe_turn(self, *args):
        self.calls.append(args)
        return MemoryWriteResult("written")


class FailingMemoryWriter(FakeMemoryWriter):
    async def observe_turn(self, *args):
        self.calls.append(args)
        raise RuntimeError("writer offline")


class ReplyCoordinatorTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        root = Path(self.temporary_directory.name)
        self.storage = ChatStorage(root / "relay.db")
        self.attachments = AttachmentStore(root / "uploads", 1024)
        self.events = EventHub(heartbeat_seconds=60)
        self.memory = FakeMemory()
        self.executor = FakeExecutor()
        self.memory_writer = FakeMemoryWriter()
        self.codex_calls = []

        async def codex_reply(conversation_id, message_id, external, attachments=()):
            self.codex_calls.append((conversation_id, message_id, external, attachments))
            return {
                "text": "CODEX:ok",
                "route": {
                    "provider_id": "codex",
                    "profile_id": "",
                    "model": "codex-model",
                    "destination_fingerprint": "",
                },
            }

        self.coordinator = ReplyCoordinator(
            self.storage,
            self.attachments,
            self.events,
            self.memory,
            self.executor,
            codex_reply,
            self.memory_writer,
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
        await asyncio.wait_for(self.coordinator.wait_idle("main"), timeout=1)
        assistant_frame = await anext(stream)
        await asyncio.wait_for(self.coordinator.wait_memory_idle(), timeout=1)
        pending_frame = await asyncio.wait_for(anext(stream), timeout=1)
        written_frame = await asyncio.wait_for(anext(stream), timeout=1)

        self.assertEqual(json.loads(user_frame.removeprefix("data: ")), user)
        self.assertEqual(json.loads(assistant_frame.removeprefix("data: "))["text"], "CODEX:ok")
        self.assertEqual(len(self.memory_writer.calls), 1)
        self.assertIn("event: memory_status", pending_frame)
        self.assertIn('"status": "pending"', pending_frame)
        self.assertIn('"status": "written"', written_frame)
        self.assertEqual(len(self.codex_calls), 1)
        external = self.codex_calls[0][2]
        self.assertEqual(external["home_memory"], "HOME")
        self.assertEqual(external["ob_memory"], "OB")
        self.assertEqual(external["shared_memory"], "SHARED")
        self.assertEqual(external["request_context"], "NOW")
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
        self.assertEqual(job["text"], "你好")
        self.assertEqual(job["xinchao_state"], "NOW")
        self.assertNotIn("request_context", job)
        self.assertEqual(self.codex_calls, [])

    async def test_provider_failure_returns_a_safe_actionable_error(self):
        async def fail(_job):
            raise ProviderError("model endpoint returned HTTP 401")

        self.executor.execute = fail
        await self.coordinator.submit(
            "provider-error", "sienna", "claude", "anthropic_compatible", "hello", [],
        )
        with self.assertLogs("server.replies", level="ERROR"):
            await self.coordinator.wait_idle("provider-error")

        self.assertEqual(
            self.storage.history("provider-error", 0, 10)[-1]["text"],
            "模型通道调用失败：model endpoint returned HTTP 401",
        )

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
        self.coordinator.memory_writer = FailingMemoryWriter()

        with self.assertLogs("server.replies", level="WARNING"):
            await self.coordinator.submit(
                "offline", "sienna", "codex", "codex",
                "记住这个：离线也要回复", [],
            )
            await self.coordinator.wait_idle("offline")
            await self.coordinator.wait_memory_idle()

        self.assertEqual(
            [row["text"] for row in self.storage.history("offline", 0, 10)],
            ["记住这个：离线也要回复", "CODEX:ok"],
        )
        external = self.codex_calls[0][2]
        self.assertEqual(external["home_memory"], "")
        self.assertEqual(external["ob_memory"], "")
        self.assertEqual(external["shared_memory"], "")
        self.assertEqual(external["request_context"], "")

    async def test_later_do_not_remember_cancels_queued_memory(self):
        release = asyncio.Event()

        async def blocked_reply(_conversation_id, message_id, _external, _attachments):
            row = next(
                item for item in self.storage.history("main", 0, 20)
                if item["id"] == message_id
            )
            if "记一下" in row["text"]:
                await release.wait()
            return "CODEX:ok"

        self.coordinator.codex_reply = blocked_reply
        remembered = await self.coordinator.submit(
            "main", "sienna", "codex", "codex", "这段记一下", [],
        )
        await asyncio.sleep(0)
        await self.coordinator.submit(
            "main", "sienna", "codex", "codex", "这段别记", [],
        )
        release.set()
        await self.coordinator.wait_idle("main")
        await self.coordinator.wait_memory_idle()

        self.assertEqual(self.memory_writer.calls, [])
        self.assertTrue(self.memory_writer.is_suppressed("main", remembered["id"]))

    async def test_autonomous_memory_runs_silently_after_successful_reply(self):
        self.memory_writer.autonomous_enabled = True
        published = []
        original_publish_event = self.events.publish_event

        def capture(conversation_id, event, data):
            published.append((conversation_id, event, data))
            return original_publish_event(conversation_id, event, data)

        self.events.publish_event = capture
        user = await self.coordinator.submit(
            "autonomous", "sienna", "codex", "codex", "今天散步时看见晚霞。", [],
        )
        await self.coordinator.wait_idle("autonomous")
        await self.coordinator.wait_memory_idle()

        self.assertEqual(
            self.memory_writer.calls,
            [(
                "autonomous", user["id"], user["id"] + 1, "autonomous",
                {
                    "provider_id": "codex", "profile_id": "",
                    "model": "codex-model", "destination_fingerprint": "",
                },
            )],
        )
        self.assertEqual(published, [])

    async def test_all_chat_providers_share_one_memory_writer_contract(self):
        self.memory_writer.autonomous_enabled = True
        expected_calls = []
        routes = (
            ("codex", "codex"),
            ("claude", "claude_code_cli"),
            ("claude", "anthropic_compatible"),
            ("claude", "openai_compatible"),
        )

        for index, (agent_id, provider_id) in enumerate(routes):
            if index:
                await self.coordinator.switch_provider("provider-memory", provider_id)

            explicit = await self.coordinator.submit(
                "provider-memory", "sienna", agent_id, provider_id,
                "这段记一下", [],
            )
            await self.coordinator.wait_idle("provider-memory")
            await self.coordinator.wait_memory_idle()
            explicit_reply = self.storage.history("provider-memory", 0, 100)[-1]
            expected_calls.append((
                "provider-memory", explicit["id"], explicit_reply["id"], "remember",
                (
                    {
                        "provider_id": "codex", "profile_id": "",
                        "model": "codex-model", "destination_fingerprint": "",
                    }
                    if provider_id == "codex"
                    else {
                        "provider_id": provider_id, "profile_id": "profile-1",
                        "model": f"{provider_id}-model",
                        "destination_fingerprint": f"{provider_id}-destination",
                    }
                ),
            ))

            ordinary = await self.coordinator.submit(
                "provider-memory", "sienna", agent_id, provider_id,
                "今天散步时看见晚霞。", [],
            )
            await self.coordinator.wait_idle("provider-memory")
            await self.coordinator.wait_memory_idle()
            ordinary_reply = self.storage.history("provider-memory", 0, 100)[-1]
            expected_calls.append((
                "provider-memory", ordinary["id"], ordinary_reply["id"], "autonomous",
                (
                    {
                        "provider_id": "codex", "profile_id": "",
                        "model": "codex-model", "destination_fingerprint": "",
                    }
                    if provider_id == "codex"
                    else {
                        "provider_id": provider_id, "profile_id": "profile-1",
                        "model": f"{provider_id}-model",
                        "destination_fingerprint": f"{provider_id}-destination",
                    }
                ),
            ))

        self.assertIs(self.coordinator.memory_writer, self.memory_writer)
        self.assertEqual(self.memory_writer.calls, expected_calls)
        self.assertEqual(
            [job["provider_id"] for job in self.executor.jobs],
            [
                "claude_code_cli", "claude_code_cli",
                "anthropic_compatible", "anthropic_compatible",
                "openai_compatible", "openai_compatible",
            ],
        )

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
