import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from server.attachments import AttachmentStore
from server.codex_app_server import CodexTurnTimeout
from server.events import EventHub
from server.integrations import ProviderError
from server.memory_observability import MemoryObservability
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
        self.vision_error = ""

    async def available_providers(self):
        return self.available

    def ensure_vision(self, _provider, _profile_id=""):
        if self.vision_error:
            raise ProviderError(self.vision_error)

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
        self.memory_observability = MemoryObservability(self.storage)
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
            self.memory_observability,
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

    async def test_unsupported_visual_route_is_rejected_before_message_storage(self):
        uploaded = self.attachments.upload("scan.png", "image/png", b"image")
        self.executor.vision_error = "current model is not configured for image input"

        with self.assertRaisesRegex(ReplyError, "not configured for image input"):
            await self.coordinator.submit(
                "blocked-image", "sienna", "claude", "openai_compatible",
                "看看", [uploaded],
            )

        self.assertEqual(self.storage.history("blocked-image", 0, 10), [])
        self.assertEqual(self.executor.jobs, [])

    async def test_plain_text_after_four_images_sends_no_images_but_followup_keeps_ownership(self):
        uploaded = [
            self.attachments.upload(f"image-{index}.png", "image/png", f"image-{index}".encode())
            for index in range(4)
        ]
        await self.coordinator.submit(
            "history-images", "sienna", "codex", "codex",
            "四张测试图", uploaded,
        )
        await self.coordinator.wait_idle("history-images")
        image_message = self.storage.history("history-images", 0, 10)[0]

        await self.coordinator.submit(
            "history-images", "sienna", "codex", "codex",
            "咋回事？", [],
        )
        await self.coordinator.wait_idle("history-images")
        plain_message = next(
            row for row in self.storage.history("history-images", 0, 20)
            if row["text"] == "咋回事？"
        )

        self.assertEqual(json.loads(plain_message["attachments"]), [])
        self.assertEqual(self.codex_calls[-1][3], [])

        await self.coordinator.switch_provider("history-images", "anthropic_compatible")
        await self.coordinator.submit(
            "history-images", "sienna", "claude", "anthropic_compatible",
            "刚才那张照片里有什么？", [],
        )
        await self.coordinator.wait_idle("history-images")
        followup_job = self.executor.jobs[-1]
        image_history = [
            item for item in followup_job["history"] if item.get("attachments")
        ]

        self.assertEqual(followup_job["attachments"], [])
        self.assertEqual(len(image_history), 1)
        self.assertEqual(image_history[0]["id"], image_message["id"])
        self.assertEqual(len(image_history[0]["attachments"]), 4)

    async def test_historical_images_never_cross_conversations(self):
        first = self.attachments.upload("first.png", "image/png", b"first")
        second = self.attachments.upload("second.png", "image/png", b"second")
        for conversation_id, attachment in (("one", first), ("two", second)):
            await self.coordinator.submit(
                conversation_id, "sienna", "claude", "anthropic_compatible",
                "保存这张图", [attachment],
            )
            await self.coordinator.wait_idle(conversation_id)

        await self.coordinator.submit(
            "one", "sienna", "claude", "anthropic_compatible",
            "刚才那张图里有什么？", [],
        )
        await self.coordinator.wait_idle("one")
        selected = [
            attachment["name"]
            for item in self.executor.jobs[-1]["history"]
            for attachment in item.get("attachments", [])
        ]

        self.assertEqual(selected, ["first.png"])

    async def test_provider_switch_keeps_recent_image_bytes_available_to_the_next_route(self):
        uploaded = self.attachments.upload("switch.png", "image/png", b"image")
        await self.coordinator.submit(
            "switch-image", "sienna", "codex", "codex", "记住这张图", [uploaded],
        )
        await self.coordinator.wait_idle("switch-image")
        image_message_id = self.storage.history("switch-image", 0, 10)[0]["id"]
        await self.coordinator.switch_provider("switch-image", "anthropic_compatible")
        await self.coordinator.submit(
            "switch-image", "sienna", "claude", "anthropic_compatible", "图里是什么？", [],
        )
        await self.coordinator.wait_idle("switch-image")

        history_message = self.executor.jobs[-1]["history"][0]
        self.assertEqual(history_message["id"], image_message_id)
        self.assertEqual(len(history_message["attachments"]), 1)
        self.assertEqual(history_message["attachments"][0]["name"], "switch.png")
        self.assertTrue(Path(history_message["attachments"][0]["path"]).is_file())

        await self.coordinator.switch_provider("switch-image", "codex")
        await self.coordinator.submit(
            "switch-image", "sienna", "codex", "codex", "再看一次", [],
        )
        await self.coordinator.wait_idle("switch-image")
        self.assertEqual(len(self.codex_calls[-1][3]), 1)
        self.assertEqual(self.codex_calls[-1][3][0]["name"], "switch.png")

    async def test_image_failure_retry_reuses_original_attachment_without_new_user_message(self):
        uploaded = self.attachments.upload("retry.png", "image/png", b"image")
        jobs = []

        async def fail_once(job):
            jobs.append(job)
            if len(jobs) == 1:
                raise ProviderError("temporary vision failure")
            return {
                "text": "看到了", "thread_id": "vision:thread",
                "route": {"provider_id": "openai_compatible", "model": "vision"},
            }

        self.executor.execute = fail_once
        await self.coordinator.submit(
            "retry-image", "sienna", "claude", "openai_compatible", "识别图片", [uploaded],
        )
        with self.assertLogs("server.replies", level="ERROR"):
            await self.coordinator.wait_idle("retry-image")
        rows = self.storage.history("retry-image", 0, 10)
        await self.coordinator.retry(int(rows[-1]["id"]), "failure_retry")
        await self.coordinator.wait_idle("retry-image")

        self.assertEqual(len(self.storage.history("retry-image", 0, 10)), 2)
        self.assertEqual(jobs[0]["attachments"][0]["path"], jobs[1]["attachments"][0]["path"])
        self.assertEqual(len(jobs[0]["attachments"]), 1)
        self.assertEqual(len(jobs[1]["attachments"]), 1)

    async def test_historical_image_followup_retry_does_not_duplicate_images(self):
        uploaded = self.attachments.upload("history.png", "image/png", b"history")
        await self.coordinator.submit(
            "retry-history", "sienna", "claude", "anthropic_compatible",
            "保存这张图", [uploaded],
        )
        await self.coordinator.wait_idle("retry-history")
        image_message_id = self.storage.history("retry-history", 0, 10)[0]["id"]
        attempts = []

        async def fail_once(job):
            attempts.append(job)
            if len(attempts) == 1:
                raise ProviderError("temporary followup failure")
            return {
                "text": "历史图片已识别", "thread_id": "vision:thread",
                "route": {"provider_id": "anthropic_compatible", "model": "vision"},
            }

        self.executor.execute = fail_once
        await self.coordinator.submit(
            "retry-history", "sienna", "claude", "anthropic_compatible",
            "刚才那张图里有什么？", [],
        )
        with self.assertLogs("server.replies", level="ERROR"):
            await self.coordinator.wait_idle("retry-history")
        failed = self.storage.history("retry-history", 0, 10)[-1]
        await self.coordinator.retry(int(failed["id"]), "failure_retry")
        await self.coordinator.wait_idle("retry-history")

        self.assertEqual(len(attempts), 2)
        for job in attempts:
            selected = [
                item for item in job["history"] if item.get("attachments")
            ]
            self.assertEqual(job["attachments"], [])
            self.assertEqual(len(selected), 1)
            self.assertEqual(selected[0]["id"], image_message_id)
            self.assertEqual(len(selected[0]["attachments"]), 1)
        self.assertEqual(len(self.storage.history("retry-history", 0, 10)), 4)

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

    async def test_codex_timeout_keeps_original_message_and_manual_retry_slot(self):
        async def timeout(*_args):
            raise CodexTurnTimeout("no_progress")

        self.coordinator.codex_reply = timeout
        await self.coordinator.submit(
            "timeout", "sienna", "codex", "codex", "请继续想", [],
        )
        with self.assertLogs("server.replies", level="ERROR"):
            await self.coordinator.wait_idle("timeout")

        rows = self.storage.history("timeout", 0, 10)
        self.assertEqual([row["text"] for row in rows[:1]], ["请继续想"])
        self.assertEqual(rows[1]["reply_status"], "failed")
        self.assertIn("超时", rows[1]["text"])
        self.assertIn("手动重试", rows[1]["text"])
        self.assertFalse(self.coordinator.is_busy("timeout"))
        self.assertEqual(self.memory.interactions, [])
        self.assertEqual(self.memory_writer.calls, [])

    async def test_failed_reply_retries_reuse_the_same_turn_and_reply_slot(self):
        attempts = 0

        async def fail_three_times(_conversation_id, _message_id, _external, _attachments):
            nonlocal attempts
            attempts += 1
            if attempts < 4:
                raise RuntimeError("temporary failure")
            return "第三次重试成功"

        self.coordinator.codex_reply = fail_three_times
        await self.coordinator.submit(
            "retry", "sienna", "codex", "codex", "不像你", [],
        )
        with self.assertLogs("server.replies", level="ERROR"):
            await self.coordinator.wait_idle("retry")

        rows = self.storage.history("retry", 0, 10)
        user_id = int(rows[0]["id"])
        assistant_id = int(rows[1]["id"])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["reply_status"], "failed")
        self.assertEqual(rows[1]["reply_to_message_id"], user_id)

        for expected_attempt in (2, 3, 4):
            retrying = await self.coordinator.retry(assistant_id, "failure_retry")
            self.assertEqual(retrying["id"], assistant_id)
            self.assertEqual(retrying["meta"]["reply_status"], "retrying")
            if expected_attempt < 4:
                with self.assertLogs("server.replies", level="ERROR"):
                    await self.coordinator.wait_idle("retry")
            else:
                await self.coordinator.wait_idle("retry")
            rows = self.storage.history("retry", 0, 10)
            self.assertEqual(len(rows), 2)
            self.assertEqual(int(rows[0]["id"]), user_id)
            self.assertEqual(int(rows[1]["id"]), assistant_id)

        self.assertEqual(attempts, 4)
        self.assertEqual(rows[1]["text"], "第三次重试成功")
        self.assertEqual(rows[1]["reply_status"], "succeeded")
        events = self.storage.list_memory_injections(None, 10)
        self.assertEqual(len(events), 4)
        self.assertEqual({int(item["user_message_id"]) for item in events}, {user_id})
        self.assertEqual({int(item["assistant_message_id"]) for item in events}, {assistant_id})

    async def test_regenerate_reuses_the_original_user_and_assistant_messages(self):
        await self.coordinator.submit(
            "regenerate", "sienna", "codex", "codex", "再想一次", [],
        )
        await self.coordinator.wait_idle("regenerate")
        original = self.storage.history("regenerate", 0, 10)

        retrying = await self.coordinator.retry(int(original[1]["id"]), "regenerate")
        self.assertEqual(retrying["meta"]["reply_status"], "retrying")
        await self.coordinator.wait_idle("regenerate")

        current = self.storage.history("regenerate", 0, 10)
        self.assertEqual(len(current), 2)
        self.assertEqual([row["id"] for row in current], [row["id"] for row in original])
        self.assertEqual(len(self.codex_calls), 2)

    async def test_successful_failure_retry_keeps_memory_writer_boundaries(self):
        attempts = 0

        async def fail_once(_conversation_id, _message_id, _external, _attachments):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("temporary failure")
            return "已经记下"

        self.coordinator.codex_reply = fail_once
        await self.coordinator.submit(
            "remember-retry", "sienna", "codex", "codex", "记住这个：边界不变", [],
        )
        with self.assertLogs("server.replies", level="ERROR"):
            await self.coordinator.wait_idle("remember-retry")
        failed = self.storage.history("remember-retry", 0, 10)

        await self.coordinator.retry(int(failed[1]["id"]), "failure_retry")
        await self.coordinator.wait_idle("remember-retry")
        await self.coordinator.wait_memory_idle()

        self.assertEqual(len(self.memory_writer.calls), 1)
        self.assertEqual(self.memory_writer.calls[0][1:3], (failed[0]["id"], failed[1]["id"]))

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

    async def test_non_codex_provider_receives_latest_200_prior_messages(self):
        self.storage.bind_conversation("long-provider", "claude", "anthropic_compatible")
        for index in range(300):
            self.storage.save_message(
                "long-provider",
                "sienna" if index % 2 == 0 else "lucien",
                "claude",
                "user" if index % 2 == 0 else "assistant",
                f"prior-{index}",
                [],
            )

        await self.coordinator.submit(
            "long-provider", "sienna", "claude", "anthropic_compatible", "current", [],
        )
        await self.coordinator.wait_idle("long-provider")

        history = self.executor.jobs[-1]["history"]
        self.assertEqual(len(history), 200)
        self.assertEqual(history[0]["text"], "prior-100")
        self.assertEqual(history[-1]["text"], "prior-299")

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
