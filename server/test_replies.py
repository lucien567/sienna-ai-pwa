import asyncio
import hashlib
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from server.attachments import AttachmentStore
from server.codex_app_server import CodexTurnTimeout
from server.events import EventHub
from server.integrations import MemoryService, ProviderError
from server.memory_observability import MemoryObservability
from server.memory_write import MemoryWriteCoordinator, MemoryWriteResult, memory_intent
from server.replies import ReplyCoordinator, ReplyError, recent_reply_diagnostics
from server.storage import ChatStorage


class FakeMemory:
    def __init__(self):
        self.interactions = []
        self.held = []
        self.reliable_calls = []
        self.reliable_result = {
            "status": "ok", "items": [],
            "counts": {"recalled": 0, "admitted": 0},
            "semantic_capability": {"status": "available"},
        }

    async def retrieve_reliable_memories(self, query, max_results=5):
        self.reliable_calls.append((query, max_results))
        return self.reliable_result

    async def read_now(self):
        return "NOW"

    async def read_home(self):
        return "HOME"

    async def read_ob(self):
        return "OB"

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
        self.stream_enabled = False
        self.chat_model = "model-a"
        self.reasoning_efforts = {"model-a": "high"}

    async def available_providers(self):
        return self.available

    def ensure_vision(self, _provider, _profile_id=""):
        if self.vision_error:
            raise ProviderError(self.vision_error)

    def chat_settings(self, _default_codex_model):
        return {
            "model": self.chat_model,
            "reasoning_efforts": dict(self.reasoning_efforts),
            "stream_enabled": self.stream_enabled,
            "claude_stream_enabled": False,
        }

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

    def _trial_coordinator(self, messages, conversation_id="trial"):
        hashes = ",".join(hashlib.sha256(message.encode("utf-8")).hexdigest() for message in messages)
        return ReplyCoordinator(
            self.storage, self.attachments, self.events, self.memory, self.executor,
            self.coordinator.codex_reply, self.memory_writer, self.memory_observability,
            reliable_recall_enabled=True,
            reliable_trial_conversation_id=conversation_id,
            reliable_trial_message_sha256=hashes,
        )

    async def test_latest_global_personalization_is_used_on_each_chat_turn(self):
        self.storage.set_custom_instructions("不要机械总结")
        await self.coordinator.submit("prefs", "sienna", "codex", "codex", "第一句", [])
        await asyncio.wait_for(self.coordinator.wait_idle("prefs"), timeout=3)

        self.storage.set_custom_instructions("可以简短总结")
        await self.coordinator.submit("prefs", "sienna", "codex", "codex", "第二句", [])
        await asyncio.wait_for(self.coordinator.wait_idle("prefs"), timeout=3)

        self.storage.set_custom_instructions("")
        await self.coordinator.submit(
            "prefs-other", "sienna", "claude", "anthropic_compatible", "第三句", [],
        )
        await asyncio.wait_for(self.coordinator.wait_idle("prefs-other"), timeout=3)

        self.assertEqual(
            [entry[2]["personalization"] for entry in self.codex_calls],
            ["不要机械总结", "可以简短总结"],
        )
        self.assertEqual(self.executor.jobs[-1]["personalization"], "")
        self.assertEqual(
            [row["text"] for row in self.storage.history("prefs", 0, 10)],
            ["第一句", "CODEX:ok", "第二句", "CODEX:ok"],
        )

    async def test_chat_model_settings_are_frozen_when_the_message_is_queued(self):
        await self.coordinator.submit("snapshot", "sienna", "codex", "codex", "你好", [])
        self.executor.chat_model = "model-b"
        self.executor.reasoning_efforts = {"model-b": "low"}
        await asyncio.wait_for(self.coordinator.wait_idle("snapshot"), timeout=3)

        self.assertEqual(self.codex_calls[-1][2]["_chat_settings_snapshot"], {
            "model": "model-a",
            "reasoning_efforts": {"model-a": "high"},
            "stream_enabled": False,
            "claude_stream_enabled": False,
        })

    async def test_compatible_providers_use_the_shared_projected_prompt(self):
        async def context_prompt(_conversation_id, message_id, external):
            external["_projection_observer"]({"projection_mode": "plain"})
            return f"PROJECTED:{message_id}"

        coordinator = ReplyCoordinator(
            self.storage, self.attachments, self.events, self.memory, self.executor,
            self.coordinator.codex_reply, self.memory_writer, self.memory_observability,
            context_prompt=context_prompt,
        )
        for provider in ("openai_compatible", "anthropic_compatible"):
            await coordinator.submit(provider, "sienna", "claude", provider, "原始问题", [])
            await coordinator.wait_idle(provider)
            job = self.executor.jobs[-1]
            self.assertTrue(job["text"].startswith("PROJECTED:"))
            self.assertEqual(job["history"], [])
            self.assertFalse(job["include_memory"])
            self.assertEqual(job["home_memory"], "")
            self.assertEqual(job["ob_memory"], "")

    async def test_claude_resume_restarts_only_at_projection_rotation(self):
        modes = iter(("plain", "plain", "incremental"))

        async def context_prompt(_conversation_id, message_id, external):
            external["_projection_observer"]({"projection_mode": next(modes)})
            return f"PROJECTED:{message_id}"

        coordinator = ReplyCoordinator(
            self.storage, self.attachments, self.events, self.memory, self.executor,
            self.coordinator.codex_reply, self.memory_writer, self.memory_observability,
            context_prompt=context_prompt,
        )
        for text in ("第一轮", "第二轮", "第三轮"):
            await coordinator.submit("claude-projection", "sienna", "claude", "claude_code_cli", text, [])
            await coordinator.wait_idle("claude-projection")

        first, second, third = self.executor.jobs[-3:]
        self.assertEqual(first["thread_id"], "")
        self.assertTrue(first["text"].startswith("PROJECTED:"))
        self.assertEqual(second["thread_id"], "claude_code_cli:thread")
        self.assertEqual(second["text"], "第二轮")
        self.assertEqual(third["thread_id"], "")
        self.assertTrue(third["text"].startswith("PROJECTED:"))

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
        self.assertNotIn("shared_memory", external)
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

    async def test_history_resend_previews_then_replaces_only_the_selected_tail(self):
        await self.coordinator.submit("rewrite", "sienna", "codex", "codex", "第一问", [])
        await self.coordinator.wait_idle("rewrite")
        second = await self.coordinator.submit("rewrite", "sienna", "codex", "codex", "原来的第二问", [])
        await self.coordinator.wait_idle("rewrite")

        preview = self.coordinator.history_resend_preview("rewrite", second["id"])
        self.assertEqual(preview, {"later_message_count": 1, "text": "原来的第二问"})

        resent = await self.coordinator.resend_history_message(
            "rewrite", second["id"], "修改后的第二问", expected_later_count=1,
        )
        await self.coordinator.wait_idle("rewrite")

        rows = self.storage.history("rewrite", 0, 20)
        self.assertEqual([row["text"] for row in rows], ["第一问", "CODEX:ok", "修改后的第二问", "CODEX:ok"])
        self.assertEqual(resent["text"], "修改后的第二问")

    async def test_history_resend_never_crosses_conversations(self):
        source = await self.coordinator.submit("one", "sienna", "codex", "codex", "只在 one", [])
        await self.coordinator.wait_idle("one")
        await self.coordinator.submit("two", "sienna", "codex", "codex", "只在 two", [])
        await self.coordinator.wait_idle("two")

        with self.assertRaisesRegex(ReplyError, "source user message not found"):
            await self.coordinator.resend_history_message(
                "two", source["id"], "不能串会话", expected_later_count=1,
            )

        self.assertEqual([row["text"] for row in self.storage.history("two", 0, 10)], ["只在 two", "CODEX:ok"])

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
        for _ in range(20):
            if "one" in started and "other" in started:
                break
            await asyncio.sleep(0.01)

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

    async def test_reply_diagnostics_split_queue_provider_phases_and_reconnects(self):
        release = asyncio.Event()
        self.executor.stream_enabled = True

        async def diagnostic_reply(conversation_id, message_id, external, _attachments):
            row = self.storage.message_by_id(message_id)
            if row["text"] == "one":
                await release.wait()
            external["_projection_observer"]({
                "projection_mode": "plain-test",
                "input_chars": 321,
                "estimated_input_tokens": 123,
            })
            external["_submission_observer"]()
            for phase in ("app_server_started", "request_submitted", "reconnect_started"):
                external["_provider_diagnostic_observer"](phase)
                await asyncio.sleep(0.03 if phase == "reconnect_started" else 0.002)
            external["_provider_diagnostic_observer"]("reconnect_ended")
            external["_provider_diagnostic_observer"]("raw_first_text")
            external["_reply_delta_observer"]("ok")
            return {
                "text": "ok",
                "route": {"provider_id": "codex", "model": "test"},
                "usage": {"input_tokens": 100, "cached_input_tokens": 25},
            }

        self.coordinator.codex_reply = diagnostic_reply
        await self.coordinator.submit("timed", "sienna", "codex", "codex", "one", [])
        await self.coordinator.submit("timed", "sienna", "codex", "codex", "two", [])
        await asyncio.sleep(0.02)
        release.set()
        await self.coordinator.wait_idle("timed")

        items = [
            item for item in recent_reply_diagnostics()
            if item.get("projection_mode") == "plain-test"
        ][:2]
        self.assertEqual(len(items), 2)
        queued = next(item for item in items if item["queue_ms"] >= 10)
        self.assertGreaterEqual(queued["queue_ms"], 10)
        for item in items:
            self.assertNotIn("model_ms", item)
            self.assertIsNotNone(item["provider_total_ms"])
            self.assertIsNotNone(item["app_server_start_ms"])
            self.assertIsNotNone(item["request_submit_ms"])
            self.assertIsNotNone(item["first_raw_text_ms"])
            self.assertIsNotNone(item["first_published_delta_ms"])
            self.assertIsNotNone(item["reply_complete_ms"])
            self.assertGreaterEqual(item["reply_complete_ms"], item["first_published_delta_ms"])
            self.assertEqual(item["reconnect_count"], 1)
            self.assertGreaterEqual(item["reconnect_ms"], 1)
            self.assertEqual(item["input_chars"], 321)
            self.assertEqual(item["estimated_input_tokens"], 123)
            self.assertEqual(item["cache_hit_percent"], 25.0)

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
        self.assertNotIn("shared_memory", job)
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

    async def test_older_assistant_regenerate_requires_history_resend(self):
        first = await self.coordinator.submit(
            "regenerate-old", "sienna", "codex", "codex", "第一问", [],
        )
        await self.coordinator.wait_idle("regenerate-old")
        await self.coordinator.submit(
            "regenerate-old", "sienna", "codex", "codex", "第二问", [],
        )
        await self.coordinator.wait_idle("regenerate-old")
        rows = self.storage.history("regenerate-old", 0, 10)

        with self.assertRaisesRegex(ReplyError, "older reply requires history resend"):
            await self.coordinator.retry(int(rows[1]["id"]), "regenerate")

        preview = self.coordinator.history_resend_preview("regenerate-old", int(first["id"]))
        resent = await self.coordinator.resend_history_message(
            "regenerate-old", int(first["id"]), "第一问",
            expected_later_count=int(preview["later_message_count"]),
        )
        await self.coordinator.wait_idle("regenerate-old")

        current = self.storage.history("regenerate-old", 0, 10)
        self.assertEqual([row["text"] for row in current], ["第一问", "CODEX:ok"])
        self.assertNotEqual(resent["id"], first["id"])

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
        self.assertNotIn("shared_memory", external)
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

    @staticmethod
    def _admitted(bucket_id, content):
        return {
            "bucket_id": bucket_id, "content": content,
            "admission": {"status": "admitted", "reason": "semantic_high"},
            "historical_fact_proof": False,
        }

    async def test_natural_paraphrase_uses_reliable_memory_without_queryless_breath(self):
        self.coordinator.reliable_recall_enabled = True
        self.memory.reliable_result["items"] = [
            self._admitted("study-01", "我们聊过学习内容过段时间就记不牢。"),
        ]
        message = "老公，我发现自己学过好多东西，过段时间又忘了。"
        await self.coordinator.submit("natural", "sienna", "codex", "codex", message, [])
        await self.coordinator.wait_idle("natural")

        self.assertEqual(self.memory.reliable_calls, [(message, 4)])
        ob = self.codex_calls[-1][2]["ob_memory"]
        self.assertIn("study-01", ob)
        self.assertNotEqual(ob, "OB")
        self.assertIn("do not merge separate events", ob)
        self.assertEqual(self.storage.history("natural", 0, 10)[-1]["text"], "CODEX:ok")

    async def test_long_natural_topic_without_personal_pronoun_can_recall(self):
        self.coordinator.reliable_recall_enabled = True
        message = "能一直放在身边的小东西，比当时听到的安慰话更容易让人安心。晚饭吃什么？"
        await self.coordinator.submit("implicit", "sienna", "codex", "codex", message, [])
        await self.coordinator.wait_idle("implicit")

        self.assertEqual(
            self.memory.reliable_calls,
            [("能一直放在身边的小东西，比当时听到的安慰话更容易让人安心。", 4)],
        )

    async def test_more_than_two_admitted_memories_fit_same_body_budget(self):
        self.coordinator.reliable_recall_enabled = True
        self.memory.reliable_result["items"] = [
            self._admitted("same-event-1", "甲" * 2_000),
            self._admitted("same-event-2", "乙" * 2_000),
            self._admitted("other-event", "丙" * 2_000),
            self._admitted("over-budget", "丁" * 3_000),
        ]
        await self.coordinator.submit(
            "multi-event", "sienna", "codex", "codex", "我以前经历过不止一次类似的乌龙。", [],
        )
        await self.coordinator.wait_idle("multi-event")

        ob = self.codex_calls[-1][2]["ob_memory"]
        for bucket_id in ("same-event-1", "same-event-2", "other-event"):
            self.assertIn(bucket_id, ob)
        self.assertNotIn("over-budget", ob)
        self.assertEqual(self.memory.reliable_calls, [("我以前经历过不止一次类似的乌龙。", 4)])
        with self.storage._database() as db:
            observed = {
                row[0] for row in db.execute(
                    "SELECT source_id FROM memory_injection_items WHERE source_type = 'ob_breath_reliable' "
                    "AND selection_status = 'selected'"
                ).fetchall()
            }
        self.assertEqual(observed, {"same-event-1", "same-event-2", "other-event"})

    async def test_recall_and_independent_context_reads_overlap_without_private_logs(self):
        self.coordinator.reliable_recall_enabled = True
        started = set()
        release = asyncio.Event()

        async def wait_for_peers(name, value):
            started.add(name)
            if len(started) == 3:
                release.set()
            await asyncio.wait_for(release.wait(), timeout=1)
            return value

        self.memory.retrieve_reliable_memories = lambda *_args, **_kwargs: wait_for_peers("recall", self.memory.reliable_result)
        self.memory.read_now = lambda: wait_for_peers("now", "NOW")
        self.memory.read_home = lambda: wait_for_peers("home", "HOME")
        with self.assertLogs("server.replies", level="INFO") as captured:
            await self.coordinator.submit(
                "overlap", "sienna", "codex", "codex", "我以前读过的东西又忘了。", [],
            )
            await asyncio.wait_for(self.coordinator.wait_idle("overlap"), timeout=2)
        self.assertEqual(started, {"recall", "now", "home"})
        self.assertIn("reply_timing provider=codex", "\n".join(captured.output))
        self.assertNotIn("我以前读过", "\n".join(captured.output))

    async def test_trial_only_allows_exact_messages_in_one_conversation(self):
        allowed = "我以前读过很多书，后来有些内容忘了。"
        other = "我最近想起以前的一件小事。"
        self.coordinator = self._trial_coordinator([allowed])
        await self.coordinator.submit("trial", "sienna", "codex", "codex", allowed, [])
        await self.coordinator.wait_idle("trial")
        await self.coordinator.submit("other", "sienna", "codex", "codex", allowed, [])
        await self.coordinator.wait_idle("other")
        self.assertEqual(self.codex_calls[-1][2]["ob_memory"], "OB")
        await self.coordinator.submit("trial", "sienna", "codex", "codex", other, [])
        await self.coordinator.wait_idle("trial")
        self.assertEqual(self.codex_calls[-1][2]["ob_memory"], "OB")
        self.assertEqual(self.memory.reliable_calls, [(allowed, 4)])
        self.assertEqual(self.coordinator.reliable_trial_status(), {"enabled": True, "gateway_requests": 1})

    async def test_daily_mode_has_no_trial_allowlist_limit_or_writer_suppression(self):
        self.coordinator.reliable_recall_enabled = True
        self.memory_writer.autonomous_enabled = True
        self.assertEqual(self.coordinator.reliable_recall_status(), {"enabled": True, "mode": "daily"})
        for index in range(4):
            await self.coordinator.submit(
                f"daily-{index}", "sienna", "codex", "codex",
                f"我以前学过第{index}门课，后来有些内容忘了。", [],
            )
            await self.coordinator.wait_idle(f"daily-{index}")
            await self.coordinator.wait_memory_idle()
        self.assertEqual(len(self.memory.reliable_calls), 4)
        self.assertEqual(len(self.memory_writer.calls), 4)
        self.assertEqual(self.coordinator.reliable_trial_status(), {"enabled": False, "gateway_requests": 0})

        await self.coordinator.submit("explicit", "sienna", "codex", "codex", "记住这个：明天复习卡片。", [])
        await self.coordinator.wait_idle("explicit")
        await self.coordinator.wait_memory_idle()
        self.assertEqual(self.memory_writer.calls[-1][3], "remember")
        await self.coordinator.submit("explicit", "sienna", "codex", "codex", "这段不要记下来。", [])
        await self.coordinator.wait_idle("explicit")
        self.assertIn("explicit", self.memory_writer.suppressed_through)

        self.coordinator.reliable_recall_enabled = False
        await self.coordinator.submit("off", "sienna", "codex", "codex", "我以前也聊过这个问题。", [])
        await self.coordinator.wait_idle("off")
        await self.coordinator.wait_memory_idle()
        self.assertEqual(len(self.memory.reliable_calls), 4)
        self.assertEqual(len(self.memory_writer.calls), 6)
        self.assertEqual(self.coordinator.reliable_recall_status(), {"enabled": False, "mode": "off"})

    async def test_trial_messages_do_not_start_writer_but_other_messages_still_do(self):
        ordinary = "我以前读过很多书，后来有些内容忘了。"
        explicit = "记住这个：我正在做一项小测试。"
        suppress = "这段不要记下来。"
        self.memory_writer.autonomous_enabled = True
        self.coordinator = self._trial_coordinator([ordinary, explicit, suppress])
        for message in (ordinary, explicit, suppress):
            await self.coordinator.submit("trial", "sienna", "codex", "codex", message, [])
            await self.coordinator.wait_idle("trial")
            await self.coordinator.wait_memory_idle()
        self.assertEqual(self.memory_writer.calls, [])
        self.assertFalse(self.memory_writer.pending.get("trial"))
        self.assertNotIn("trial", self.memory_writer.suppressed_through)

        await self.coordinator.submit(
            "trial", "sienna", "codex", "codex", "我今天有个新想法。", [],
        )
        await self.coordinator.wait_idle("trial")
        await self.coordinator.wait_memory_idle()
        self.assertEqual(len(self.memory_writer.calls), 1)

        self.coordinator.reliable_recall_enabled = False
        await self.coordinator.submit("trial", "sienna", "codex", "codex", ordinary, [])
        await self.coordinator.wait_idle("trial")
        await self.coordinator.wait_memory_idle()
        self.assertEqual(len(self.memory_writer.calls), 2)

    async def test_daily_mode_runs_real_writer_ledger_and_diary_adapter(self):
        calls = []

        async def request(_url, **kwargs):
            params = kwargs["body"]["params"]
            calls.append(params)
            if params["name"] == "breath_search":
                self.assertEqual(params["arguments"]["mode"], "manual")
                raw = ""
            else:
                self.assertEqual(params["name"], "diary_write")
                self.assertTrue(params["arguments"]["source_content"])
                self.assertTrue(params["arguments"]["items"][0]["source_ranges"])
                raw = json.dumps({
                    "schema": 1, "tool": "diary_write", "success": True,
                    "items": [{"action": "created", "bucket_id": "a" * 32, "fingerprint": "a" * 64}],
                })
            return {"result": {"content": [{"text": raw}]}}

        async def writer(_policy, evidence, _route):
            ids = [item["id"] for item in evidence["messages"]]
            return {
                "decision": "remember", "reason": "synthetic shared decision",
                "memories": [{
                    "content": "我们聊了复习卡片。", "source_message_ids": ids,
                    "quotes": [], "tags": [], "domain": ["学习"], "importance": 5,
                }],
            }

        service = MemoryService("http://isolated.invalid", "test", [], request=request)
        self.coordinator.memory_writer = MemoryWriteCoordinator(
            self.storage, service, writer, debounce_seconds=0, autonomous_delay_seconds=0,
        )
        self.coordinator.reliable_recall_enabled = True
        self.memory.reliable_result["items"] = [self._admitted("study-1", "合成旧记忆")]
        for mode, message in (
            ("autonomous", "我发现复习卡片能让我记得更牢。"),
            ("explicit", "记住这个：我们决定明天复习卡片。"),
        ):
            await self.coordinator.submit(mode, "sienna", "codex", "codex", message, [])
            await self.coordinator.wait_idle(mode)
            await self.coordinator.wait_memory_idle()
        with self.storage._database() as db:
            tasks = db.execute("SELECT mode,status FROM memory_write_tasks ORDER BY mode").fetchall()
            jobs = db.execute("SELECT mode,status,ob_tool FROM memory_write_jobs ORDER BY mode").fetchall()
        self.assertEqual([tuple(row) for row in tasks], [("autonomous", "completed"), ("explicit", "completed")])
        self.assertEqual([tuple(row) for row in jobs], [
            ("autonomous", "written", "diary_write"), ("explicit", "written", "diary_write"),
        ])
        self.assertEqual([call["name"] for call in calls], ["breath_search", "diary_write"] * 2)
        self.assertIn("study-1", self.codex_calls[0][2]["ob_memory"])

    async def test_trial_fails_closed_without_valid_scope(self):
        message = "我以前读过很多书，后来有些内容忘了。"
        self.coordinator = self._trial_coordinator([], "trial")
        await self.coordinator.submit("trial", "sienna", "codex", "codex", message, [])
        await self.coordinator.wait_idle("trial")
        self.assertEqual(self.memory.reliable_calls, [])
        self.assertEqual(self.codex_calls[-1][2]["ob_memory"], "OB")
        self.assertEqual(self.coordinator.reliable_trial_status(), {"enabled": False, "gateway_requests": 0})

        self.coordinator = ReplyCoordinator(
            self.storage, self.attachments, self.events, self.memory, self.executor,
            self.coordinator.codex_reply, self.memory_writer, self.memory_observability,
            reliable_recall_enabled=True,
            reliable_trial_conversation_id="trial",
            reliable_trial_message_sha256="invalid-hash",
        )
        self.assertEqual(self.coordinator.reliable_trial_status(), {"enabled": False, "gateway_requests": 0})
        self.assertEqual(self.coordinator._reliable_query("trial", 1, message, [], None), "")

    async def test_trial_stops_before_fourth_gateway_request_even_after_failures(self):
        messages = [f"我以前学过第{index}门课，后来有些内容忘了。" for index in range(5)]
        self.coordinator = self._trial_coordinator(messages)
        attempted = []

        async def fail(query, max_results=2):
            attempted.append(query)
            raise OSError("network unavailable")

        self.memory.retrieve_reliable_memories = fail
        for message in messages:
            await self.coordinator.submit("trial", "sienna", "codex", "codex", message, [])
            await self.coordinator.wait_idle("trial")
        self.assertEqual(attempted, messages[:3])
        self.assertEqual(self.coordinator.reliable_trial_status(), {"enabled": True, "gateway_requests": 3})
        self.assertEqual(self.codex_calls[-1][2]["ob_memory"], "")

    async def test_trial_does_not_append_unapproved_prior_message(self):
        previous = "我以前读过很多教材。"
        current = "这件事我现在又想起来了。"
        await self.coordinator.submit("trial", "sienna", "codex", "codex", previous, [])
        await self.coordinator.wait_idle("trial")
        self.coordinator = self._trial_coordinator([current])
        await self.coordinator.submit("trial", "sienna", "codex", "codex", current, [])
        await self.coordinator.wait_idle("trial")
        self.assertEqual(self.memory.reliable_calls, [])
        self.assertEqual(self.coordinator.reliable_trial_status(), {"enabled": True, "gateway_requests": 0})

    async def test_natural_reflection_does_not_require_a_recall_phrase_or_pronoun(self):
        self.coordinator.reliable_recall_enabled = True
        await self.coordinator.submit(
            "reflection", "sienna", "codex", "codex", "学完之后总是忘掉。", [],
        )
        await self.coordinator.wait_idle("reflection")
        self.assertEqual(self.memory.reliable_calls, [("学完之后总是忘掉。", 4)])

    async def test_local_trigger_curated_positive_and_negative_cases(self):
        self.coordinator.reliable_recall_enabled = True
        cases = [
            ("老公，我发现自己学过很多，转头又忘了。", [], True),
            ("学完之后总是忘掉。", [], True),
            ("你还记得那只小熊吗？", [], True),
            ("最近总是想起以前聊过的事。", [], True),
            ("我昨天有点担心自己的学习进度。", [], True),
            ("老公，早安", [], False),
            ("今天天气怎么样？", [], False),
            ("你能帮我检查代码吗？", [], False),
            ("我给你一个 token：sk-abcdef12345", [], False),
            ("不对，你记错了，我说的不是那次。", [], False),
            ("看看这张图片", [{"kind": "image"}], False),
        ]
        for text, attachments, expected in cases:
            with self.subTest(text=text):
                query = self.coordinator._reliable_query("matrix", 1, text, attachments, None)
                self.assertEqual(bool(query), expected)

    async def test_unrelated_chat_and_greeting_skip_outbound_and_random_ob(self):
        self.coordinator.reliable_recall_enabled = True
        for message in ("老公，早安", "今天天气怎么样？", "我今晚吃了一大碗牛肉面。"):
            await self.coordinator.submit("casual", "sienna", "codex", "codex", message, [])
            await self.coordinator.wait_idle("casual")
        self.assertEqual(self.memory.reliable_calls, [])
        self.assertEqual([call[2]["ob_memory"] for call in self.codex_calls], ["", "", ""])

    async def test_retrieval_and_injection_are_separate_decisions(self):
        self.coordinator.reliable_recall_enabled = True
        await self.coordinator.submit(
            "empty", "sienna", "codex", "codex",
            "我学了许多东西，隔一阵又会忘记。", [],
        )
        await self.coordinator.wait_idle("empty")
        self.assertEqual(len(self.memory.reliable_calls), 1)
        self.assertEqual(self.codex_calls[-1][2]["ob_memory"], "")
        self.assertEqual(self.storage.history("empty", 0, 10)[-1]["text"], "CODEX:ok")

    async def test_reliable_recall_diagnostics_distinguish_local_and_gateway_outcomes(self):
        self.coordinator.reliable_recall_enabled = True
        cases = (
            ("not-requested", "晚饭吃面还是米饭？", {
                "status": "ok", "items": [],
                "counts": {"recalled": 0, "admitted": 0},
                "semantic_capability": {"status": "available"},
            }, "not_requested"),
            ("empty", "你还记得那枚旧书签吗？", {
                "status": "ok", "items": [],
                "counts": {"recalled": 0, "admitted": 0},
                "semantic_capability": {"status": "available"},
            }, "empty"),
            ("filtered", "我以前说过那次纸船的事吗？", {
                "status": "ok",
                "items": [{
                    "bucket_id": "rejected-01", "content": "未通过证据门的候选",
                    "admission": {"status": "rejected", "reason": "insufficient_evidence"},
                    "historical_fact_proof": False,
                }],
                "counts": {"recalled": 1, "admitted": 0},
                "semantic_capability": {"status": "available"},
            }, "filtered"),
            ("succeeded", "我又想起以前折过的纸船。", {
                "status": "ok", "items": [self._admitted("paper-01", "我们折过一枚纸船。")],
                "counts": {"recalled": 1, "admitted": 1},
                "semantic_capability": {"status": "available"},
            }, "succeeded"),
        )
        for conversation_id, message, result, expected in cases:
            with self.subTest(status=expected):
                self.memory.reliable_result = result
                await self.coordinator.submit(
                    conversation_id, "sienna", "codex", "codex", message, [],
                )
                await self.coordinator.wait_idle(conversation_id)
                event = self.storage.list_memory_injections(None, 1)[0]
                detail = self.memory_observability.injection_detail(event["id"])
                reliable = [
                    item for item in detail["items"]
                    if item["source_type"] == "ob_breath_reliable"
                ]
                self.assertEqual([item["retrieval_status"] for item in reliable], [expected])

    async def test_user_refuses_recall_before_any_gateway_request(self):
        self.coordinator.reliable_recall_enabled = True
        self.memory.reliable_result["items"] = [self._admitted("past-01", "以前的一件事")]
        with self.assertLogs("server.replies", level="INFO") as captured:
            for text in ("我现在有点难过，但别提以前的事。", "我不想回忆过去的事情。"):
                await self.coordinator.submit("no-mention", "sienna", "codex", "codex", text, [])
                await self.coordinator.wait_idle("no-mention")
                self.assertEqual(self.codex_calls[-1][2]["ob_memory"], "")
        self.assertEqual(self.memory.reliable_calls, [])
        self.assertEqual("\n".join(captured.output).count("status=skipped_user_refusal"), 2)
        self.assertNotIn("no-mention", self.coordinator._recent_reliable_queries)
        self.assertEqual(self.storage.history("no-mention", 0, 10)[-1]["text"], "CODEX:ok")

    async def test_recall_telemetry_excludes_query_and_private_body(self):
        self.coordinator.reliable_recall_enabled = True
        self.memory.reliable_result["items"] = [self._admitted("safe-01", "私人测试正文")]
        with self.assertLogs("server.replies", level="INFO") as captured:
            await self.coordinator.submit(
                "telemetry", "sienna", "codex", "codex",
                "我最近又想起一段仅供测试的往事。", [],
            )
            await self.coordinator.wait_idle("telemetry")
        logs = "\n".join(captured.output)
        self.assertIn("gateway_request=1", logs)
        self.assertIn("embedding_outbound=unknown", logs)
        self.assertNotIn("仅供测试", logs)
        self.assertNotIn("私人测试正文", logs)

    async def test_explicit_recall_and_two_distinct_events_remain_separate(self):
        self.coordinator.reliable_recall_enabled = True
        self.memory.reliable_result["items"] = [
            self._admitted("aquarium-01", "我们聊过海洋馆里的小熊。"),
            self._admitted("aquarium-02", "另一次我们提起了海豚。"),
        ]
        await self.coordinator.submit(
            "explicit", "sienna", "claude", "anthropic_compatible",
            "你还记得海洋馆里的那只小熊吗？", [],
        )
        await self.coordinator.wait_idle("explicit")
        ob = self.executor.jobs[-1]["ob_memory"]
        self.assertIn("aquarium-01", ob)
        self.assertIn("aquarium-02", ob)
        self.assertIn("do not merge separate events", ob)
        self.assertNotIn("historical_fact_proof=true", ob)

    async def test_correction_does_not_repeat_unreliable_old_version(self):
        self.coordinator.reliable_recall_enabled = True
        self.memory.reliable_result["items"] = [self._admitted("old-01", "旧版本")]
        with self.assertLogs("server.replies", level="INFO") as captured:
            for text in ("我学了很多东西，过一阵就忘了。", "不对，你记错了，我说的不是那次。"):
                await self.coordinator.submit("correction", "sienna", "codex", "codex", text, [])
                await self.coordinator.wait_idle("correction")
        self.assertEqual(len(self.memory.reliable_calls), 1)
        self.assertIn("status=skipped_correction", "\n".join(captured.output))
        self.assertEqual(self.codex_calls[-1][2]["ob_memory"], "")

    async def test_duplicate_query_and_retry_do_not_resend(self):
        self.coordinator.reliable_recall_enabled = True
        text = "我学过的东西总是很快就忘记。"
        for _ in range(2):
            await self.coordinator.submit("duplicate", "sienna", "codex", "codex", text, [])
            await self.coordinator.wait_idle("duplicate")
        assistant_id = int(self.storage.history("duplicate", 0, 10)[-1]["id"])
        await self.coordinator.retry(assistant_id, "regenerate")
        await self.coordinator.wait_idle("duplicate")
        self.assertEqual(len(self.memory.reliable_calls), 1)

    async def test_failure_and_timeout_fall_back_without_blocking_chat(self):
        self.coordinator.reliable_recall_enabled = True
        async def fail(_query, max_results=2):
            raise OSError("network unavailable")
        self.memory.retrieve_reliable_memories = fail
        await self.coordinator.submit(
            "failure", "sienna", "codex", "codex", "我学的东西很快就会忘记。", [],
        )
        await self.coordinator.wait_idle("failure")
        self.assertEqual(self.codex_calls[-1][2]["ob_memory"], "")

        async def delayed(_query, max_results=2):
            await asyncio.sleep(0)
            return self.memory.reliable_result
        self.memory.retrieve_reliable_memories = delayed
        with patch("server.replies.asyncio.wait_for", side_effect=TimeoutError):
            await self.coordinator.submit(
                "timeout", "sienna", "codex", "codex", "我学的内容过阵子总会忘。", [],
            )
            await self.coordinator.wait_idle("timeout")
        self.assertEqual(self.codex_calls[-1][2]["ob_memory"], "")
        self.assertEqual(self.storage.history("timeout", 0, 10)[-1]["text"], "CODEX:ok")

    async def test_native_ob_gateway_reads_breath_and_search_into_reply_context(self):
        class Gateway(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def respond(self, value):
                data = json.dumps(value, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self.respond({"ok": True, "text": ""})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path != "/mcp":
                    self.respond({"ok": True})
                    return
                self.server.calls += 1
                name = body["params"]["name"]
                self.server.names.append(name)
                self.server.parallel_requests.wait()
                if name == "breath_search":
                    self.server.query = body["params"]["arguments"]["query"]
                    text = "Sienna 曾把学习卡片放在桌边。"
                else:
                    text = "OB 自主浮现的相关记忆。"
                self.respond({"result": {"content": [{"text": text}]}})

        gateway = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
        gateway.calls = 0
        gateway.names = []
        gateway.query = ""
        gateway.parallel_requests = threading.Barrier(2, timeout=5)
        thread = threading.Thread(target=gateway.serve_forever, daemon=True)
        thread.start()
        try:
            self.coordinator.memory = MemoryService(
                f"http://127.0.0.1:{gateway.server_port}", "local-test", [],
            )
            await self.coordinator.submit(
                "latency", "sienna", "codex", "codex",
                "我发现学过的东西过些日子又忘了。", [],
            )
            await asyncio.wait_for(self.coordinator.wait_idle("latency"), timeout=10)
            self.assertEqual(gateway.calls, 2)
            self.assertEqual(set(gateway.names), {"breath", "breath_search"})
            self.assertEqual(gateway.query, "我发现学过的东西过些日子又忘了。")
            self.assertFalse(gateway.parallel_requests.broken)
            self.assertIn("OB 自主浮现的相关记忆", self.codex_calls[-1][2]["ob_memory"])
            self.assertIn("Sienna 曾把学习卡片放在桌边", self.codex_calls[-1][2]["ob_memory"])
        finally:
            gateway.shutdown()
            gateway.server_close()
            thread.join(timeout=2)

    async def test_unexpected_local_recall_error_still_allows_normal_reply(self):
        self.coordinator.reliable_recall_enabled = True
        with patch.object(self.coordinator, "_reliable_query", side_effect=RuntimeError("private detail")):
            await self.coordinator.submit(
                "local-error", "sienna", "codex", "codex", "我学的内容又忘了。", [],
            )
            await self.coordinator.wait_idle("local-error")
        self.assertEqual(self.codex_calls[-1][2]["ob_memory"], "")
        self.assertEqual(self.storage.history("local-error", 0, 10)[-1]["text"], "CODEX:ok")

    async def test_concurrent_retrieval_is_bounded_and_late_result_is_not_injected(self):
        self.coordinator.reliable_recall_enabled = True
        started = asyncio.Event()
        release = asyncio.Event()
        async def delayed(query, max_results=2):
            self.memory.reliable_calls.append((query, max_results))
            started.set()
            await release.wait()
            return {
                "status": "ok", "items": [self._admitted("late-01", "迟到记忆")],
                "counts": {"recalled": 1, "admitted": 1},
                "semantic_capability": {"status": "available"},
            }
        self.memory.retrieve_reliable_memories = delayed
        await self.coordinator.submit("first", "sienna", "codex", "codex", "我学的知识又忘了。", [])
        await started.wait()
        await self.coordinator.submit("second", "sienna", "codex", "codex", "我以前学过的事又忘了。", [])
        await self.coordinator.wait_idle("second")
        self.assertEqual(len(self.memory.reliable_calls), 1)
        self.assertEqual(self.codex_calls[-1][2]["ob_memory"], "")
        self.coordinator._pending["first"].cancel()
        with self.assertRaises(asyncio.CancelledError):
            await self.coordinator.wait_idle("first")
        release.set()
        await asyncio.sleep(0)
        self.assertNotIn("迟到记忆", str(self.codex_calls))

    async def test_timeout_logs_late_result_without_injecting_it(self):
        self.coordinator.reliable_recall_enabled = True
        release = asyncio.Event()

        async def delayed(_query, max_results=2):
            await release.wait()
            return {
                "status": "ok", "items": [self._admitted("late-02", "迟到记忆")],
                "counts": {"recalled": 1, "admitted": 1},
                "semantic_capability": {"status": "available"},
            }

        self.memory.retrieve_reliable_memories = delayed
        with patch("server.replies._RELIABLE_WAIT_SECONDS", 0.01):
            with self.assertLogs("server.replies", level="INFO") as logs:
                await self.coordinator.submit(
                    "late", "sienna", "codex", "codex", "我学的内容又忘了。", [],
                )
                await self.coordinator.wait_idle("late")
                task = self.coordinator._reliable_inflight
                self.assertIsNotNone(task)
                release.set()
                await asyncio.wait_for(asyncio.shield(task), timeout=1)
        self.assertEqual(self.codex_calls[-1][2]["ob_memory"], "")
        self.assertTrue(any("status=late_result result=ok" in line for line in logs.output))
        event = self.storage.list_memory_injections(None, 1)[0]
        detail = self.memory_observability.injection_detail(event["id"])
        reliable = [
            item for item in detail["items"]
            if item["source_type"] == "ob_breath_reliable"
        ]
        self.assertEqual([item["retrieval_status"] for item in reliable], ["timeout"])

    async def test_all_provider_routes_receive_only_admitted_reliable_context(self):
        self.coordinator.reliable_recall_enabled = True
        self.memory.reliable_result["items"] = [self._admitted("shared-01", "共同学习的真实记录")]
        for provider in ("codex", "anthropic_compatible", "openai_compatible", "claude_code_cli"):
            agent = "codex" if provider == "codex" else "claude"
            await self.coordinator.submit(
                provider, "sienna", agent, provider, "我学过许多东西又忘了。", [],
            )
            await self.coordinator.wait_idle(provider)
            context = self.codex_calls[-1][2] if provider == "codex" else self.executor.jobs[-1]
            self.assertIn("shared-01", context["ob_memory"])
            if provider != "codex":
                self.assertTrue(context["include_memory"])

    async def test_elliptical_followup_uses_only_one_short_user_turn(self):
        self.coordinator.reliable_recall_enabled = True
        await self.coordinator.submit(
            "context", "sienna", "codex", "codex", "我以前读过很多教材。", [],
        )
        await self.coordinator.wait_idle("context")
        await self.coordinator.submit(
            "context", "sienna", "codex", "codex", "这件事我现在又想起来了。", [],
        )
        await self.coordinator.wait_idle("context")
        self.assertEqual(self.memory.reliable_calls[-1][0], "我以前读过很多教材。 这件事我现在又想起来了。")
        self.assertNotIn("CODEX:ok", self.memory.reliable_calls[-1][0])

    async def test_short_deictic_followup_uses_safe_previous_topic(self):
        self.coordinator.reliable_recall_enabled = True
        for message in ("我以前读过很多教材。", "那件事呢？"):
            await self.coordinator.submit("short-followup", "sienna", "codex", "codex", message, [])
            await self.coordinator.wait_idle("short-followup")
        self.assertEqual(self.memory.reliable_calls[-1][0], "我以前读过很多教材。 那件事呢？")

    async def test_real_short_recall_sequence_uses_recent_context_without_name_rules(self):
        self.coordinator.reliable_recall_enabled = True
        await self.coordinator.submit(
            "real-short", "sienna", "codex", "codex",
            "你还记得阿岚以前养的小猫吗？", [],
        )
        await self.coordinator.wait_idle("real-short")
        self.memory.reliable_calls.clear()

        for message in (
            "嘿嘿那止止呢？",
            "在ob里写的有止止",
            "为啥",
            "还记得止止为什么叫止止吗？",
        ):
            await self.coordinator.submit(
                "real-short", "sienna", "codex", "codex", message, [],
            )
            await self.coordinator.wait_idle("real-short")

        self.assertEqual(
            [query for query, _ in self.memory.reliable_calls],
            [
                "嘿嘿那止止呢？",
                "在ob里写的有止止",
                "在ob里写的有止止 为啥",
                "还记得止止为什么叫止止吗？",
            ],
        )

    async def test_short_followups_generalize_and_current_topic_wins(self):
        self.coordinator.reliable_recall_enabled = True
        await self.coordinator.submit(
            "generic-short", "sienna", "codex", "codex",
            "你还记得阿岚以前养的小猫吗？", [],
        )
        await self.coordinator.wait_idle("generic-short")
        self.memory.reliable_calls.clear()

        for message in ("那枚木头戒指呢？", "那后来呢？", "在记忆里写过那次雨天旅行"):
            await self.coordinator.submit(
                "generic-short", "sienna", "codex", "codex", message, [],
            )
            await self.coordinator.wait_idle("generic-short")

        queries = [query for query, _ in self.memory.reliable_calls]
        self.assertEqual(queries[0], "那枚木头戒指呢？")
        self.assertNotIn("阿岚", queries[0])
        self.assertEqual(queries[1], "那枚木头戒指呢？ 那后来呢？")
        self.assertEqual(queries[2], "在记忆里写过那次雨天旅行")

    async def test_short_smalltalk_does_not_gain_recall_from_ordinary_context(self):
        self.coordinator.reliable_recall_enabled = True
        for message in (
            "晚饭吃面还是米饭？", "那甜点呢？", "为什么？", "那你呢？",
            "我今晚吃了一大碗牛肉面。", "为什么？",
        ):
            await self.coordinator.submit(
                "short-smalltalk", "sienna", "codex", "codex", message, [],
            )
            await self.coordinator.wait_idle("short-smalltalk")
        self.assertEqual(self.memory.reliable_calls, [])

    async def test_sensitive_or_unrelated_previous_user_turn_is_never_joined(self):
        self.coordinator.reliable_recall_enabled = False
        previous = (
            "我给你一个 token：sk-abcdef12345。",
            "我保存了 api_key=example-secret。",
            "我找到这个链接：https://example.test/private。",
            "我看到 www.example.test/private 这个链接。",
            "我保存了 Bearer example-credential。",
            "今天天气怎么样？",
            "我以前读过很多书。后来又聊了今天的天气。",
        )
        for index, prior_text in enumerate(previous):
            conversation_id = f"unsafe-prior-{index}"
            await self.coordinator.submit(
                conversation_id, "sienna", "codex", "codex", prior_text, [],
            )
            await self.coordinator.wait_idle(conversation_id)
            self.coordinator.reliable_recall_enabled = True
            await self.coordinator.submit(
                conversation_id, "sienna", "codex", "codex",
                "这件事我现在又想起来了。", [],
            )
            await self.coordinator.wait_idle(conversation_id)
            self.coordinator.reliable_recall_enabled = False
            self.assertEqual(self.codex_calls[-1][2]["ob_memory"], "")
        self.assertEqual(self.memory.reliable_calls, [])

    async def test_previous_attachment_is_not_added_to_elliptical_query(self):
        uploaded = self.attachments.upload("context.png", "image/png", b"image")
        await self.coordinator.submit(
            "attached-prior", "sienna", "codex", "codex",
            "我以前见过这张照片。", [uploaded],
        )
        await self.coordinator.wait_idle("attached-prior")
        self.coordinator.reliable_recall_enabled = True
        await self.coordinator.submit(
            "attached-prior", "sienna", "codex", "codex",
            "这件事我现在又想起来了。", [],
        )
        await self.coordinator.wait_idle("attached-prior")
        self.assertEqual(self.memory.reliable_calls, [])

    async def test_query_selects_relevant_sentence_and_skips_unsplittable_long_text(self):
        self.coordinator.reliable_recall_enabled = True
        text = "今天吃了面，下午还散了步。晚上我又想起以前读书时总忘记内容。后来随手看了天气。"
        await self.coordinator.submit("focused", "sienna", "codex", "codex", text, [])
        await self.coordinator.wait_idle("focused")
        self.assertEqual(
            self.memory.reliable_calls,
            [("晚上我又想起以前读书时总忘记内容。", 4)],
        )
        self.assertEqual(
            self.coordinator._reliable_query(
                "focused", 1, "我想起以前一起看海洋馆。别忘了买菜。", [], None,
            ),
            "我想起以前一起看海洋馆。",
        )
        self.assertEqual(
            self.coordinator._reliable_query(
                "focused", 1, "我今天还想跟你聊一件事。还记得吗？", [], None,
            ),
            "",
        )
        long_text = "我总是忘记" + "学过的内容" * 55
        await self.coordinator.submit("long", "sienna", "codex", "codex", long_text, [])
        await self.coordinator.wait_idle("long")
        self.assertEqual(len(self.memory.reliable_calls), 1)

    async def test_invalid_memory_item_fails_closed_and_is_not_snapshotted(self):
        self.coordinator.reliable_recall_enabled = True
        self.memory.reliable_result["items"] = [
            {"content": "不应注入", "admission": {"status": "admitted"}, "historical_fact_proof": False},
        ]
        await self.coordinator.submit(
            "bad-item", "sienna", "codex", "codex", "我以前学的事又忘记了。", [],
        )
        await self.coordinator.wait_idle("bad-item")
        self.assertEqual(self.codex_calls[-1][2]["ob_memory"], "")

        self.memory.reliable_result["items"] = [self._admitted("source-01", "仅在当轮使用的正文")]
        await self.coordinator.submit(
            "good-item", "sienna", "codex", "codex", "我以前学的东西过阵子就忘。", [],
        )
        await self.coordinator.wait_idle("good-item")
        with self.storage._database() as db:
            row = db.execute(
                "SELECT source_id, original_snapshot_hash, injected_snapshot_hash "
                "FROM memory_injection_items WHERE source_type = 'ob_breath_reliable' "
                "AND source_id = 'source-01'"
            ).fetchone()
        self.assertEqual(row[0], "source-01")
        self.assertIsNone(row[1])
        self.assertIsNone(row[2])

    async def test_claude_resume_receives_reliable_memory_on_later_turn(self):
        self.coordinator.reliable_recall_enabled = True
        await self.coordinator.submit(
            "claude-resume", "sienna", "claude", "claude_code_cli", "老公，早安", [],
        )
        await self.coordinator.wait_idle("claude-resume")
        self.memory.reliable_result["items"] = [self._admitted("later-01", "共同学习的一段记录")]
        await self.coordinator.submit(
            "claude-resume", "sienna", "claude", "claude_code_cli",
            "我以前学过的内容现在又忘了。", [],
        )
        await self.coordinator.wait_idle("claude-resume")
        job = self.executor.jobs[-1]
        self.assertTrue(job["thread_id"])
        self.assertTrue(job["include_memory"])
        self.assertIn("later-01", job["ob_memory"])

    async def test_mv2_04_synthetic_recall_replay_separates_trigger_and_delivery(self):
        self.coordinator.reliable_recall_enabled = True
        delivered = {}

        async def observed_codex(conversation_id, _message_id, external, _attachments=()):
            delivered[conversation_id] = external["ob_memory"]
            external["_context_prepared_observer"]()
            external["_submission_observer"]()
            return {"text": "synthetic reply", "route": {"provider_id": "codex"}}

        self.coordinator.codex_reply = observed_codex
        memory = self._admitted
        cases = (
            ("direct", "你还记得我们聊过蓝色纸船吗？", [memory("paper-1", "我们聊过蓝色纸船。")], True, ("paper-1",)),
            ("natural", "我学完新东西，过段时间常想不起来。", [memory("study-1", "我们谈过学习后的遗忘。")], True, ("study-1",)),
            ("semantic", "我又觉得花过的功夫会悄悄溜走。", [memory("study-2", "我们谈过学习后的遗忘。")], True, ("study-2",)),
            ("absent", "我想起以前养的紫色鲸鱼了。", [], True, ()),
            ("rejected", "我以前说过那次纸船的事吗？", [], True, ()),
            ("separate", "我想起以前折纸船的两次聊天。", [memory("paper-2", "第一次是蓝纸。"), memory("paper-3", "第二次是红纸。")], True, ("paper-2", "paper-3")),
            ("conflict", "我记不清以前那只纸船的颜色了。", [memory("paper-4", "一个版本说纸船是蓝色。"), memory("paper-5", "另一版本说纸船是绿色。")], True, ("paper-4", "paper-5")),
            ("correction", "不对，你记错了，我说的不是那次纸船。", [], False, ()),
            ("refusal", "我现在有点难过，但别提以前的事。", [], False, ()),
            ("already_answered", "这句话里已经有答案了：纸船是蓝色的。", [], False, ()),
            ("smalltalk", "晚饭吃什么？", [], False, ()),
            ("fiction", "我们上次编过月亮邮局的故事，还记得吗？", [memory("fiction-1", "我们共同编过月亮邮局的虚构故事。")], True, ("fiction-1",)),
        )
        for case_id, message, items, expected_request, expected_ids in cases:
            with self.subTest(case=case_id):
                self.memory.reliable_result = {
                    "status": "ok", "items": items,
                    "counts": {"recalled": 1 if case_id == "rejected" else len(items), "admitted": len(items)},
                    "semantic_capability": {"status": "available"},
                }
                before = len(self.memory.reliable_calls)
                await self.coordinator.submit(case_id, "sienna", "codex", "codex", message, [])
                await self.coordinator.wait_idle(case_id)
                self.assertEqual(len(self.memory.reliable_calls) - before, int(expected_request))
                self.assertEqual(bool(delivered[case_id]), bool(expected_ids))
                event = self.storage.list_memory_injections(None, 1)[0]
                detail = self.memory_observability.injection_detail(event["id"])
                selected = [item for item in detail["items"] if item["source_type"] == "ob_breath_reliable" and item["selection_status"] == "selected"]
                self.assertEqual(tuple(item["source_id"] for item in selected), expected_ids)
                self.assertTrue(all(item["injection_status"] == "provider_returned" for item in selected))
                self.assertEqual(detail["provider_status"], "succeeded")


if __name__ == "__main__":
    unittest.main()



class CoReadingConcurrentTest(unittest.IsolatedAsyncioTestCase):
    setUp = ReplyCoordinatorTest.setUp
    tearDown = ReplyCoordinatorTest.tearDown

    async def test_codex_auto_draft_does_not_block_manual_and_reconciles_after_it(self):
        auto_started = asyncio.Event()
        manual_started = asyncio.Event()
        auto_release = asyncio.Event()
        manual_release = asyncio.Event()
        reconciled = []

        async def fake_reply(conversation_id, message_id, external, _attachments):
            row = self.storage.message_by_id(message_id)
            if row["sender_id"] == "co-reading":
                self.assertTrue(external["_auto_draft"])
                auto_started.set()
                await auto_release.wait()
                external["_reply_delta_observer"]("unpublished draft")
                return "原来的自动评论"
            self.assertFalse(external["_auto_draft"])
            manual_started.set()
            await manual_release.wait()
            return "我先回答你"

        async def reconcile(draft, dialogue):
            reconciled.append((draft, dialogue))
            return "顺着刚才的话，我还想补充一点"

        self.coordinator.codex_reply = fake_reply
        self.coordinator.auto_reconcile = reconcile
        conv = "reading-interleave"
        auto = await self.coordinator.submit(conv, "co-reading", "codex", "codex", "自动点评", [])
        await asyncio.wait_for(auto_started.wait(), 1)
        user = await self.coordinator.submit(conv, "sienna", "codex", "codex", "你怎么看？", [])
        await asyncio.wait_for(manual_started.wait(), 1)
        auto_release.set()
        await asyncio.sleep(0.03)
        self.assertFalse(any(
            row["role"] == "assistant" for row in self.storage.history(conv, 0, 20)
        ))
        manual_release.set()
        await asyncio.wait_for(self.coordinator.wait_idle(conv), 2)

        rows = self.storage.history(conv, 0, 20)
        replies = [row for row in rows if row["role"] == "assistant"]
        self.assertEqual([row["text"] for row in replies],
                         ["我先回答你", "顺着刚才的话，我还想补充一点"])
        self.assertEqual([row["reply_to_message_id"] for row in replies],
                         [user["id"], auto["id"]])
        self.assertEqual(reconciled[0][0], "原来的自动评论")
        self.assertTrue(any(
            item["role"] == "sienna" and "你怎么看" in item["text"]
            for item in reconciled[0][1]
        ))

    async def test_stale_auto_draft_is_silent_if_reconciliation_skips(self):
        auto_gate = asyncio.Event()
        async def fake_reply(conversation_id, message_id, external, _attachments):
            row = self.storage.message_by_id(message_id)
            if row["sender_id"] == "co-reading":
                await auto_gate.wait()
                return "不合时宜的旧评论"
            return "新的对话"

        async def reconcile(_draft, _dialogue):
            return None

        self.coordinator.codex_reply = fake_reply
        self.coordinator.auto_reconcile = reconcile
        conv = "reading-skip"
        await self.coordinator.submit(conv, "co-reading", "codex", "codex", "自动点评", [])
        await self.coordinator.submit(conv, "sienna", "codex", "codex", "换个话题", [])
        auto_gate.set()
        await asyncio.wait_for(self.coordinator.wait_idle(conv), 2)
        rows = self.storage.history(conv, 0, 20)
        auto_responses = [
            row for row in rows if row["role"] == "assistant" and row["text"] == "[SKIP]"
        ]
        self.assertEqual(len(auto_responses), 1)
        self.assertEqual(len([row for row in rows if row["role"] == "assistant"]), 2)

    async def test_manual_reading_turn_uses_existing_memory_rules_but_auto_check_does_not(self):
        conv = "reading-memory"
        await self.coordinator.submit(
            conv, "sienna", "codex", "codex", "请记住我们读到这里时谈过自由。", [],
            "书名：窄门\n已读进度：120/500",
        )
        await self.coordinator.wait_idle(conv)
        await self.coordinator.wait_memory_idle()
        self.assertEqual(len(self.memory_writer.calls), 1)
        self.assertEqual(self.memory.interactions[-1]["user_text"], "请记住我们读到这里时谈过自由。")
        saved = self.storage.history(conv, 0, 10)[0]
        self.assertEqual(saved["text"], "请记住我们读到这里时谈过自由。")
        self.assertEqual(saved["turn_context"], "书名：窄门\n已读进度：120/500")

        await self.coordinator.submit(conv, "co-reading", "codex", "codex", "自动检查", [])
        await self.coordinator.wait_idle(conv)
        await self.coordinator.wait_memory_idle()
        self.assertEqual(len(self.memory_writer.calls), 1)

    async def test_validated_presentation_is_stored_without_exposing_action_markup(self):
        async def codex_reply(_conversation_id, _message_id, external, _attachments=()):
            external["_reply_delta_observer"]("自然回复<home-act")
            external["_reply_delta_observer"]("ions>hidden</home-actions>")
            return "自然回复<home-actions>hidden</home-actions>"

        coordinator = ReplyCoordinator(
            self.storage,
            self.attachments,
            self.events,
            self.memory,
            self.executor,
            codex_reply,
            self.memory_writer,
            self.memory_observability,
            present_reply=lambda _text: (
                "自然回复",
                {"version": 1, "actions": [{"type": "reading_invite", "book_id": "book-1"}]},
            ),
        )
        coordinator.executor.stream_enabled = True
        stream = self.events.stream("presentation")
        await anext(stream)

        await coordinator.submit("presentation", "sienna", "codex", "codex", "去书房吗", [])
        user_frame = await anext(stream)
        delta_frame = await anext(stream)
        await coordinator.wait_idle("presentation")
        assistant_frame = await anext(stream)

        self.assertIn('"text": "去书房吗"', user_frame)
        self.assertIn('"delta": "自然回复"', delta_frame)
        self.assertNotIn("home-actions", delta_frame)
        assistant = json.loads(assistant_frame.removeprefix("data: "))
        self.assertEqual(assistant["text"], "自然回复")
        self.assertEqual(assistant["meta"]["presentation"]["actions"][0]["book_id"], "book-1")
        await stream.aclose()

    async def test_cross_space_recall_query_includes_current_reading_context(self):
        queries = []

        async def read_ob_for_turn(query):
            queries.append(("ob", query))
            return {"text": "", "items": []}

        self.memory.read_ob_for_turn_observed = read_ob_for_turn
        coordinator = ReplyCoordinator(
            self.storage,
            self.attachments,
            self.events,
            self.memory,
            self.executor,
            self.coordinator.codex_reply,
            self.memory_writer,
            self.memory_observability,
            space_context=lambda _conversation_id, _message_id, query: queries.append(("space", query)) or "",
        )

        await coordinator.submit(
            "reading-book", "sienna", "codex", "codex", "你怎么看这段？", [],
            "书名：窄门\n原文片段：她在爱与自由之间迟疑。",
        )
        await coordinator.wait_idle("reading-book")

        self.assertEqual([source for source, _query in queries], ["ob", "space"])
        self.assertEqual(queries[0][1], queries[1][1])
        self.assertIn("她在爱与自由之间迟疑", queries[0][1])
        self.assertIn("你怎么看这段", queries[0][1])

    async def test_repeated_manual_messages_remain_serial_while_auto_is_active(self):
        started = []
        gates = {word: asyncio.Event() for word in ("auto", "one", "two")}
        async def fake_reply(conversation_id, message_id, external, _attachments):
            row = self.storage.message_by_id(message_id)
            word = row["text"]
            started.append(word)
            await gates[word].wait()
            return word

        self.coordinator.codex_reply = fake_reply
        async def skip(_draft, _dialogue):
            return None
        self.coordinator.auto_reconcile = skip
        conv = "reading-fifo"
        await self.coordinator.submit(conv, "co-reading", "codex", "codex", "auto", [])
        await self.coordinator.submit(conv, "sienna", "codex", "codex", "one", [])
        await self.coordinator.submit(conv, "sienna", "codex", "codex", "two", [])
        for _ in range(30):
            if "one" in started and "auto" in started:
                break
            await asyncio.sleep(0.01)
        self.assertIn("one", started)
        self.assertNotIn("two", started)
        gates["one"].set()
        for _ in range(30):
            if "two" in started:
                break
            await asyncio.sleep(0.01)
        self.assertIn("two", started)
        gates["two"].set()
        gates["auto"].set()
        await asyncio.wait_for(self.coordinator.wait_idle(conv), 2)

    async def test_elapsed_diagnostic_includes_queue(self):
        gate = asyncio.Event()
        async def fake_reply(conversation_id, message_id, external, _attachments):
            row = self.storage.message_by_id(message_id)
            if row["text"] == "one":
                await gate.wait()
            external["_submission_observer"]()
            return "ok"
        self.coordinator.codex_reply = fake_reply
        conv = "queued-elapsed"
        await self.coordinator.submit(conv, "sienna", "codex", "codex", "one", [])
        await self.coordinator.submit(conv, "sienna", "codex", "codex", "two", [])
        await asyncio.sleep(0.035)
        gate.set()
        await asyncio.wait_for(self.coordinator.wait_idle(conv), 2)
        records = [item for item in recent_reply_diagnostics()
                   if item.get("status") == "succeeded" and item.get("elapsed_ms", 0) >= 30]
        self.assertTrue(records)
        self.assertTrue(any(item["elapsed_ms"] > item["total_ms"] for item in records))
