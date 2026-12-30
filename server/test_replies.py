import asyncio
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
from server.integrations import ProviderError
from server.memory_observability import MemoryObservability
from server.model_input import ModelInput
from server.replies import (
    ReplyCoordinator,
    ReplyError,
    _split_turn_context,
    recent_reply_diagnostics,
)
from server.space_context import space_action_instructions
from server.storage import ChatStorage


def projected_input(message_id: int) -> ModelInput:
    return ModelInput(
        capsule=None,
        application_context="",
        quoted_context="",
        space_context="",
        history=(),
        current_message={
            "id": message_id,
            "role": "user",
            "sender_id": "sienna",
            "text": f"PROJECTED:{message_id}",
            "attachments": "[]",
        },
    )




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




class ReplyCoordinatorTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        root = Path(self.temporary_directory.name)
        self.storage = ChatStorage(root / "relay.db")
        self.attachments = AttachmentStore(root / "uploads", 1024)
        self.events = EventHub(heartbeat_seconds=60)
        self.executor = FakeExecutor()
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
            self.executor,
            codex_reply,
            self.memory_observability,
        )

    def tearDown(self):
        self.temporary_directory.cleanup()

    async def test_poke_turn(self):
        from unittest.mock import AsyncMock
        from server.space_context import SpaceContinuity
        from server.model_input import serialize_message

        self.coordinator.present_reply = SpaceContinuity(self.storage, None).present_reply
        self.coordinator.mobile_notify = notify = AsyncMock()
        self.coordinator.codex_reply = answer = AsyncMock(side_effect=[
            {"text": '<home-actions>[{"type":"silent"}]</home-actions>'},
            {"text": '早呀<home-actions>[{"type":"poke","text":"捏了捏 Sienna 的脸"},{"type":"poke"}]</home-actions>'},
        ])
        for _ in range(2):
            await self.coordinator.submit("main", "sienna", "codex", "codex", "", [], poke=True, turn_id="tap")
            await self.coordinator.wait_idle("main")
        answer.assert_not_awaited()
        self.assertEqual(len(self.storage.history("main", 0, 10)), 1)
        for _ in range(2):
            await self.coordinator.submit("main", "sienna", "codex", "codex", "", [], turn_id="send")
            await self.coordinator.wait_idle("main")
        answer.assert_awaited_once()
        notify.assert_not_awaited()
        user, skipped = self.storage.history("main", 0, 10)
        self.assertIn("Sienna 戳了戳 Lucien", serialize_message(user))
        self.assertTrue(json.loads(skipped["presentation"])["silent"])
        await self.coordinator.submit("other", "sienna", "codex", "codex", "早", [])
        await self.coordinator.wait_idle("other")
        reply = self.storage.history("other", 0, 10)[-1]
        self.assertEqual(reply["text"], "早呀\n\nLucien 捏了捏 Sienna 的脸")
        notify.assert_awaited_once_with("chat", "other", reply["text"], reply["id"])

    async def test_edit_poke(self):
        saved = await self.coordinator.submit("main", "sienna", "codex", "codex", "", [], poke=True, turn_id="tap")
        edit = self.coordinator.edit_poke
        with self.assertRaises(ReplyError):
            edit("other", saved["id"], saved["text"], "抱了抱 Lucien")
        row, = edit("main", saved["id"], saved["text"], "抱了抱 Lucien")["messages"]
        self.assertEqual(row["meta"]["presentation"]["poke"], "Sienna 抱了抱 Lucien")
        self.assertEqual(self.storage.pending_pokes("main")[0]["text"], row["text"])
        await self.coordinator.submit("main", "sienna", "codex", "codex", "早", [], turn_id="msg")
        await self.coordinator.wait_idle("main")
        with self.assertRaises(ReplyError):
            edit("main", saved["id"], saved["text"], "揉了揉头发")
        edited, = edit("main", saved["id"], row["text"], "揉了揉头发")["messages"]
        self.assertEqual(edited["text"], "Sienna 揉了揉头发")
        self.assertEqual(edited["meta"]["presentation"]["poke_turn"], "msg")
        self.assertEqual(len(self.codex_calls), 1)

    async def test_saved_pokes_are_scoped_and_projected_once(self):
        for room, key, phrase in [("main", "hug", "抱了抱 Lucien"), ("main", "face", "捏了捏他的脸"),
                                  ("other", "hug", "揉了揉头发")]:
            await self.coordinator.submit(room, "sienna", "codex", "codex", "", [],
                                          poke=True, poke_action=phrase, turn_id=key)
        self.assertFalse(self.codex_calls or self.events.active or self.events.waiting)
        store = ChatStorage(self.storage.path)
        hook, _ = store.load_projection_inputs("main", None)
        self.assertEqual([row["text"] for row in hook], ["Sienna 抱了抱 Lucien", "Sienna 捏了捏他的脸"])
        sent = await self.coordinator.submit("main", "sienna", "codex", "codex", "早", [], turn_id="msg")
        await self.coordinator.wait_idle("main")
        self.assertEqual(len(self.codex_calls), 1)
        rows, _ = store.load_projection_inputs("main", sent["id"])
        self.assertEqual([row["text"] for row in rows], ["Sienna 抱了抱 Lucien\n\nSienna 捏了捏他的脸\n\n早"])
        self.assertEqual(len(store.history("main", 0, 10)), 4)
        self.assertFalse(store.pending_pokes("main"))
        self.assertEqual(len(store.pending_pokes("other")), 1)
        with self.assertRaises(ReplyError):
            await self.coordinator.submit("main", "sienna", "codex", "codex", "", [], turn_id="empty")

    async def test_queued_send_reserves_only_earlier_pokes(self):
        calls = []
        async def reply(cid, mid, *_):
            rows, _ = self.storage.load_projection_inputs(cid, mid)
            calls.append([row["text"] for row in rows])
            return "答"
        self.coordinator.codex_reply = reply
        async def send(key, text="", **kwargs):
            return await self.coordinator.submit("main", "sienna", "codex", "codex", text, [], turn_id=key, **kwargs)
        await send("one", "早")
        await send("tap", poke=True)
        self.assertTrue((await send("two", "醒了吗"))["queued"])
        await send("later", poke=True, poke_action="抱了抱 Lucien")
        await self.coordinator.wait_idle("main")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], ["早"])
        self.assertEqual("".join(calls[1]).count("戳了戳"), 1)
        self.assertNotIn("抱了抱", "".join(calls[1]))
        self.assertEqual(len(self.storage.pending_pokes("main")), 1)
        await send("third")
        await self.coordinator.wait_idle("main")
        self.assertEqual(calls[2], ["早", "答", "Sienna 戳了戳 Lucien\n\n醒了吗", "答", "Sienna 抱了抱 Lucien"])

    async def test_chat_application_context_includes_full_thought_and_compact_capabilities(self):
        thought = {"id": 12, "body": "这个念头的完整正文", "keywords": ["关键词"],
                   "drive": "reflection", "intensity": .65, "state": "flash"}
        with patch("server.replies.ThoughtPool.list", return_value=[thought]):
            await self.coordinator.submit("main", "sienna", "codex", "codex", "你好", [])
            await self.coordinator.wait_idle("main")
        context = self.codex_calls[-1][2]["application_context"]
        self.assertIn("这个念头的完整正文", context)
        self.assertEqual(context.count("在与 Sienna 的交流及自主活动中，可以主动感知和更新自己的内心状态，根据当下语境自主使用已有能力，无需等待她提出要求。"), 1)
        self.assertNotIn("告知用户行动已完成", context)
        self.assertIn("当前念头列表", context)
        self.assertIn("<inside>", context)
        self.assertNotIn("书写中产生的感受可自主用 feel", context)
        self.assertIn("不自动触发情绪联动", context)
        self.assertIn("<thought>", context)
        self.assertNotIn("四条书写法则", context)
        self.assertNotIn("普通技术交流无需记录", context)
        self.assertNotIn("可以犹豫、反驳", context)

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

    def test_space_action_protocol_is_scoped_to_available_capabilities(self):
        context = json.dumps({
            "bookshelf": [{"book_id": "book-1", "title": "窄门"}],
            "recent_continuation": [],
            "related_real_history": [
                {"source_type": "message", "source_id": "42", "text": "之前聊过"}
            ],
        }, ensure_ascii=False)

        instruction = space_action_instructions(context)
        self.assertIn('"type":"reading_invite"', instruction)
        self.assertIn('"type":"source_quote"', instruction)
        self.assertIn("<home-actions>", instruction)
        self.assertNotIn("不得", instruction)
        self.assertNotIn("只能", instruction)
        self.assertEqual(space_action_instructions("{}"), "")
        self.assertEqual(space_action_instructions("not-json"), "")

    def test_reading_turn_context_separates_application_rules_from_quoted_material(self):
        application, quoted = _split_turn_context(
            "【共读室应用上下文】\n"
            "共读不是独立书评任务。\n"
            "书名：窄门\n"
            "已读进度：120/500\n"
            "【已读原文开始】\n原文内容\n【已读原文结束】"
        )

        self.assertIn("共读不是独立书评任务", application)
        self.assertNotIn("原文内容", application)
        self.assertTrue(quoted.startswith("书名：窄门"))
        self.assertIn("原文内容", quoted)

    def test_auto_reading_turn_context_keeps_evidence_out_of_application_rules(self):
        application, quoted = _split_turn_context(
            "【共读室应用上下文】\n"
            "自动检查时可以选择安静。\n"
            "书名：窄门\n"
            "已读进度：120/500\n"
            "【已读原文开始】\n原文内容\n【已读原文结束】\n"
            "【最近真实对话】\nSienna：这句我没看懂\n"
            "【Sienna 近期批注】\n批注ID=note-1"
        )

        self.assertIn("自动检查时可以选择安静", application)
        self.assertNotIn("原文内容", application)
        self.assertNotIn("这句我没看懂", application)
        self.assertIn("原文内容", quoted)
        self.assertIn("这句我没看懂", quoted)
        self.assertIn("批注ID=note-1", quoted)

    async def test_compatible_providers_use_the_shared_projected_prompt(self):
        async def context_prompt(_conversation_id, message_id, external):
            external["_projection_observer"]({"projection_mode": "plain"})
            return projected_input(message_id)

        coordinator = ReplyCoordinator(
            self.storage, self.attachments, self.events, self.executor,
            self.coordinator.codex_reply, self.memory_observability,
            context_prompt=context_prompt,
        )
        for provider in ("openai_compatible", "anthropic_compatible"):
            await coordinator.submit(provider, "sienna", "claude", provider, "原始问题", [])
            await coordinator.wait_idle(provider)
            job = self.executor.jobs[-1]
            self.assertEqual(job["text"], "原始问题")
            self.assertIsInstance(job["model_input"], ModelInput)
            self.assertTrue(job["model_input"].current_message["text"].startswith("PROJECTED:"))
            self.assertEqual(job["history"], [])


    async def test_chat_writes_private_memory_and_inside_without_external_growth(self):
        from server.inner_actions import archive, reply_receipts

        async def codex_reply(*_args):
            return {"text": '可见回复<inside>{"mark":"calm","body":"私密信笺"}</inside>'
                            '<memory>{"mood":"calm","body":"北岸灯塔"}</memory>'}

        self.coordinator.codex_reply = codex_reply
        user = await self.coordinator.submit("main", "sienna", "codex", "codex", "请记住", [])
        await self.coordinator.wait_idle("main")
        rows = self.storage.history("main", 0, 10)
        self.assertEqual([row["text"] for row in rows], ["请记住", "可见回复"])
        memory, = self.storage.search_memories("北岸", 10)
        self.assertEqual({row["message_id"] for row in self.storage.memory_sources(memory["id"])},
                         {user["id"], rows[1]["id"]})
        self.assertEqual(archive(self.storage)[0]["body"], "私密信笺")
        self.assertIn("memory", {item["action"] for item in reply_receipts(self.storage, rows[1]["id"])})

    async def test_capability_settlement_records_outcomes_without_content(self):
        from unittest.mock import AsyncMock
        from server.inner_actions import record_reply, reply_receipts

        raw_reply = (
            '可见回复<inside>{"body":"秘密信笺"}</inside><inside>broken</inside>'
            '<thought>{"action":"finish","id":999,"reason":"秘密原因"}</thought>'
            '<intent>{"decision":"schedule","action":"write","defer_minutes":15}</intent>'
        )
        pending = []
        self.executor.available = ["anthropic_compatible", "openai_compatible", "claude_code_cli"]

        def save_receipts(storage, message, letters, receipts):
            pending.append(self.coordinator.actions_settling(message["id"]))
            return record_reply(storage, message, letters, receipts)

        for provider in ("codex", "anthropic_compatible", "openai_compatible", "claude_code_cli"):
            with self.subTest(provider=provider), patch(
                "server.replies.record_reply", side_effect=save_receipts,
            ):
                self.coordinator.codex_reply = AsyncMock(return_value={"text": raw_reply})
                self.executor.execute = AsyncMock(return_value={"text": raw_reply})
                await self.coordinator.submit("main", "sienna", "codex", provider, "你好", [])
                await self.coordinator.wait_idle("main")
                latest = self.storage.recent_reply_metrics(1)[0]
                self.assertEqual(latest["provider_id"], provider)
                settlement = latest["capability_settlement"]
                protocols = settlement["protocols"]
                for name, outcomes in {
                    "inside": {"saved": 1, "format_invalid": 1},
                    "thoughts": {"validation_rejected": 1},
                    "actions": {"scheduled": 1},
                    "memory_tags": {"not_emitted": 1},
                }.items():
                    self.assertEqual(protocols[name]["outcomes"], outcomes)
                self.assertNotIn("秘密", str(settlement))
                self.assertFalse(self.coordinator.actions_settling(latest["assistant_message_id"]))
                self.assertNotIn("write", {
                    row["action"] for row in reply_receipts(self.storage, latest["assistant_message_id"])
                })
        self.assertEqual(pending, [True] * 4)


    async def test_chat_decides_internal_action_in_the_same_reply(self):
        from server.inner_actions import ActionService, reply_receipts

        calls = []

        async def codex_reply(_conversation, _message, external, _attachments):
            calls.append(external["application_context"])
            return {"text": '继续聊天<intent>{"decision":"execute","action":"write","body":"这句让我想起了海岸。"}</intent>'}

        self.coordinator.codex_reply = codex_reply
        await self.coordinator.submit("main", "sienna", "codex", "codex", "你好", [])
        await self.coordinator.wait_idle("main")

        self.assertEqual(len(calls), 1)
        self.assertIn("capabilities", calls[0])
        rows = self.storage.history("main", 0, 10)
        self.assertEqual(rows[-1]["text"], "继续聊天")
        actions = ActionService(self.storage, None).list()
        self.assertEqual([note["body"] for note in actions["notes"]], ["这句让我想起了海岸。"])
        self.assertIn("write", {row["action"] for row in reply_receipts(self.storage, rows[-1]["id"])})

    async def test_chat_action_reports_feel_and_satisfaction_separately(self):
        from datetime import datetime, timezone

        from server.drives import DriveEngine
        from server.inner_actions import record_reply, reply_receipts

        clock = datetime(2026, 1, 1, tzinfo=timezone.utc)
        drive_clock = patch("server.drives.now_utc", return_value=clock)
        storage_clock = patch("server.storage.datetime", wraps=datetime)
        drive_clock.start()
        storage_clock.start().now.return_value = clock
        self.addCleanup(drive_clock.stop)
        self.addCleanup(storage_clock.stop)

        async def reply(*_args):
            return {"text": response}

        self.coordinator.codex_reply = reply
        engine = DriveEngine(self.storage)
        response = "普通回复"
        await self.coordinator.submit("main", "sienna", "codex", "codex", "你好", [])
        await self.coordinator.wait_idle("main")
        self.assertEqual(engine.events(), [])

        response = ('我也想靠近你。<feel>{"mood":"sweet","intensity":8,"body":"我想更靠近她",'
                    '"drive_effects":{"intimacy":0.1}}</feel>'
                    '<satisfy>{"level":"medium","drives":["intimacy"]}</satisfy>')
        await self.coordinator.submit("main", "sienna", "codex", "codex", "抱抱", [])
        await self.coordinator.wait_idle("main")
        assistant = self.storage.history("main", 0, 10)[-1]
        source = f"reply:{assistant['id']}"
        events = {event["source"]: event["effects"] for event in engine.events()}
        self.assertEqual(set(events), {f"feel:{source}", f"chat:{source}"})
        receipts = {row["action"]: row["payload"] for row in reply_receipts(self.storage, assistant["id"])}
        self.assertEqual(receipts["drive_feel"]["effects"], [events[f"feel:{source}"]])
        self.assertEqual(receipts["drive"]["effects"], [events[f"chat:{source}"]])
        self.assertAlmostEqual(events[f"feel:{source}"]["intimacy"], .1)
        self.assertAlmostEqual(events[f"chat:{source}"]["intimacy"], -.09)
        engine.complete("chat", source, {"level": "medium", "drives": ["intimacy"]})
        record_reply(self.storage, assistant, [], [])
        self.assertEqual(len(engine.events()), 2)
        self.assertEqual({row["action"]: row["payload"] for row in reply_receipts(self.storage, assistant["id"])}, receipts)

    async def test_feel_state_and_memory_settle_independently(self):
        from server.drives import DriveEngine
        from server.inner_actions import reply_receipts
        from server.memory_tags import parse_memory_tags

        async def reply(*_args):
            return {"text": response}
        self.coordinator.codex_reply = reply
        engine = DriveEngine(self.storage)

        async def turn(tag):
            nonlocal response
            response = "可见回复" + tag
            user = await self.coordinator.submit("main", "sienna", "codex", "codex", "继续聊", [])
            await self.coordinator.wait_idle("main")
            assistant = self.storage.history("main", 0, 20)[-1]
            return user, assistant, {r["action"]: r["payload"] for r in reply_receipts(self.storage, assistant["id"])}

        response = ""
        transient = '<feel>{"mood":"warm","intensity":5,"body":"短暂的温柔感受","save":false,"drive_effects":{"intimacy":0.05}}</feel>'
        user, assistant, receipts = await turn(transient + transient)
        self.assertNotIn("memory", receipts)
        self.assertAlmostEqual(receipts["drive_feel"]["effects"][0]["intimacy"], .05)
        self.assertEqual(self.storage.search_memories("短暂的温柔感受", 10), [])
        records, errors = parse_memory_tags(transient, source_ids=[user["id"], assistant["id"]], allow_transient=True)
        self.assertEqual(errors, 0)
        self.storage.write_rock_records(records, reply_id=assistant["id"])
        self.assertEqual(len(engine.events()), 1)

        stored = '<feel>{"mood":"calm","intensity":6,"body":"值得保存的平静感受","drive_effects":{}}</feel>'
        first_user, first_reply, receipts = await turn(stored)
        first_id, = receipts["memory"]["memory_ids"]
        self.assertNotIn("drive_feel", receipts)

        second_user, second_reply, receipts = await turn(stored.replace('"drive_effects":{}', '"drive_effects":{"intimacy":0.04}'))
        self.assertAlmostEqual(receipts["drive_feel"]["effects"][0]["intimacy"], .04)
        second_id, = receipts["memory"]["memory_ids"]
        self.assertNotEqual(first_id, second_id)
        self.assertEqual(
            {row["id"] for row in self.storage.search_memories("值得保存的平静感受", 10)},
            {first_id, second_id},
        )
        for memory_id, user, assistant in ((first_id, first_user, first_reply), (second_id, second_user, second_reply)):
            self.assertEqual(
                {row["message_id"] for row in self.storage.memory_sources(memory_id)},
                {user["id"], assistant["id"]},
            )

    async def test_private_memory_write_failure_keeps_chat_reply(self):
        async def codex_reply(*_args):
            return {"text": '可见回复<memory>{"mood":"calm","body":"北岸灯塔"}</memory>'}

        self.coordinator.codex_reply = codex_reply
        with patch.object(self.storage, "write_rock_records", side_effect=RuntimeError), self.assertLogs(
            "server.replies", level="WARNING",
        ) as logs:
            await self.coordinator.submit("main", "sienna", "codex", "codex", "请记住", [])
            await self.coordinator.wait_idle("main")
        rows = self.storage.history("main", 0, 10)
        self.assertEqual([row["text"] for row in rows], ["请记住", "可见回复"])
        self.assertEqual(rows[1]["reply_status"], "succeeded")
        self.assertTrue(any("Private memory write failed" in line for line in logs.output))
        settlement = self.storage.recent_reply_metrics(1)[0]["capability_settlement"]
        self.assertEqual(settlement["protocols"]["memory_tags"]["outcomes"], {"execution_failed": 1})
        self.assertEqual(self.storage.search_memories("北岸", 10), [])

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

    async def test_attachment_prompt_is_marked_without_changing_the_model_message(self):
        uploaded = self.attachments.upload("scan.png", "image/png", b"image")
        prompt = "请查看我发送的附件。"
        automatic = await self.coordinator.submit("main", "sienna", "codex", "codex", "", [uploaded])
        await self.coordinator.wait_idle("main")
        self.assertTrue(automatic["meta"]["presentation"]["attachment_prompt"])
        self.assertEqual(automatic["text"], prompt)
        self.assertEqual(self.storage.message_by_id(automatic["id"])["text"], prompt)
        self.assertEqual(self.codex_calls[-1][3][0]["name"], "scan.png")

        replaced = await self.coordinator.resend_history_message("main", automatic["id"], "", 1)
        await self.coordinator.wait_idle("main")
        self.assertTrue(replaced["meta"]["presentation"]["attachment_prompt"])

        authored = await self.coordinator.submit("main", "sienna", "codex", "codex", prompt, [uploaded])
        await self.coordinator.wait_idle("main")
        self.assertNotIn("attachment_prompt", authored["meta"]["presentation"])
        self.assertEqual(authored["text"], prompt)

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

    async def test_previous_turn_keeps_three_images_then_expires(self):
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
        self.assertEqual(len(self.codex_calls[-1][3]), 3)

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
        self.assertEqual(image_history, [])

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
        self.assertEqual(self.codex_calls[-1][3], [])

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

    async def test_retry_image_checks_current_model_before_updating_reply(self):
        uploaded = self.attachments.upload("retry.png", "image/png", b"image")
        await self.coordinator.submit("retry-image", "sienna", "codex", "codex", "识别图片", [uploaded])
        await self.coordinator.wait_idle("retry-image")
        source, reply = self.storage.history("retry-image", 0, 10)
        self.storage.update_reply(reply["id"], "先前回复失败", "failed", source["id"])
        await self.coordinator.switch_provider("retry-image", "anthropic_compatible")
        self.executor.vision_error = "current model is not configured for image input"

        with self.assertRaisesRegex(ReplyError, "not configured for image input"):
            await self.coordinator.retry(reply["id"], "failure_retry")

        saved = self.storage.message_by_id(reply["id"])
        self.assertEqual(saved["reply_status"], "failed")
        self.assertEqual(saved["text"], "先前回复失败")
        self.assertFalse(self.coordinator.is_busy("retry-image"))
        self.assertEqual(self.executor.jobs, [])

    async def test_history_resend_previews_then_replaces_only_the_selected_tail(self):
        await self.coordinator.submit("rewrite", "sienna", "codex", "codex", "第一问", [])
        await self.coordinator.wait_idle("rewrite")
        second = await self.coordinator.submit("rewrite", "sienna", "codex", "codex", "原来的第二问", [])
        await self.coordinator.wait_idle("rewrite")

        covered_reply = self.storage.history("rewrite", 0, 20)[1]
        capsule = {"text": "第一问及回复的人工修订摘要"}
        summary = {
            "version": 2, "capsule": capsule,
            "covered_through_message_id": covered_reply["id"],
            "rotations_since_rebuild": 2, "updated_at": "2026-12-01T00:00:00Z",
            "manually_edited": True, "manual_revision": capsule,
        }
        self.storage.save_context_state("rewrite", summary)
        original_summary = self.storage.get_conversation("rewrite")["context_state"]

        preview = self.coordinator.history_resend_preview("rewrite", second["id"])
        self.assertEqual(preview, {"later_message_count": 1, "text": "原来的第二问"})

        resent = await self.coordinator.resend_history_message(
            "rewrite", second["id"], "修改后的第二问", expected_later_count=1,
        )
        await self.coordinator.wait_idle("rewrite")

        rows = self.storage.history("rewrite", 0, 20)
        self.assertEqual([row["text"] for row in rows], ["第一问", "CODEX:ok", "修改后的第二问", "CODEX:ok"])
        self.assertEqual(resent["text"], "修改后的第二问")
        self.assertEqual(self.storage.get_conversation("rewrite")["context_state"], original_summary)

    async def test_history_resend_entire_group(self):
        first = await self.coordinator.submit("group-edit", "sienna", "codex", "codex",
                                              "乙", [], bubbles=["甲"])
        await self.coordinator.wait_idle("group-edit")
        preview = self.coordinator.history_resend_preview("group-edit", first["id"])
        self.assertEqual(preview["texts"], ["甲", "乙"])
        await self.coordinator.resend_history_message(
            "group-edit", preview["id"], "丁", preview["later_message_count"], bubbles=["丙"])
        await self.coordinator.wait_idle("group-edit")
        rows = self.storage.history("group-edit", 0, 20)
        self.assertEqual([row["text"] for row in rows], ["丙", "丁", "CODEX:ok"])
        projected, _ = self.storage.load_projection_inputs("group-edit", rows[1]["id"])
        self.assertEqual(projected[-1]["text"], "丙\n\n丁")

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

    async def test_group_references_stay_with_their_model_segments(self):
        from dataclasses import replace

        from server.model_input import provider_message_text, serialize_message

        first = self.storage.save_message("main", "sienna", "claude", "user", "引用一", [])
        second = self.storage.save_message("main", "lucien", "claude", "assistant", "引用二", [])

        async def context_prompt(conversation, message_id, _external):
            rows, _ = self.storage.load_projection_inputs(conversation, message_id)
            return replace(projected_input(message_id), current_message=rows[-1])

        self.coordinator.context_prompt = context_prompt
        bubbles = [
            {"text": "🍑 第一段", "reply_target": first["id"]},
            {"text": "普通段落"},
            {"text": "第三段", "reply_target": second["id"]},
        ]
        result = await self.coordinator.submit(
            "main", "sienna", "claude", "anthropic_compatible", "最后一段", [], bubbles=bubbles, turn_id="group",
        )
        await self.coordinator.wait_idle("main")
        self.assertEqual(len(self.executor.jobs), 1)
        rows = result["messages"]
        refs = [row["meta"]["presentation"].get("message_replies", []) for row in rows]
        self.assertEqual([[ref["id"] for ref in items] for items in refs], [[first["id"]], [], [second["id"]], []])
        current = self.executor.jobs[0]["model_input"].current_message
        self.assertEqual(current["text"], "🍑 第一段\n\n普通段落\n\n第三段\n\n最后一段")
        for render in (serialize_message, provider_message_text):
            prompt = render(current)
            self.assertIn("引用一</reply_target>\n🍑 第一段\n</reply_segment>\n\n普通段落", prompt)
            self.assertIn("引用二</reply_target>\n第三段\n</reply_segment>\n\n最后一段", prompt)
            self.assertEqual(prompt.count("<reply_segment>"), 2)

        preview = self.coordinator.history_resend_preview("main", rows[0]["id"])
        self.assertEqual([ref["id"] if ref else None for ref in preview["replies"]],
                         [first["id"], None, second["id"], None])
        bubbles[0]["reply_target"] = None
        await self.coordinator.resend_history_message(
            "main", preview["id"], "最后一段", preview["later_message_count"], bubbles=bubbles,
            reply_target=first["id"],
        )
        await self.coordinator.wait_idle("main")
        self.assertEqual(len(self.executor.jobs), 2)
        prompt = provider_message_text(self.executor.jobs[-1]["model_input"].current_message)
        self.assertIn("🍑 第一段\n\n普通段落\n\n<reply_segment>", prompt)
        self.assertIn("引用二</reply_target>\n第三段\n</reply_segment>", prompt)
        self.assertIn("引用一</reply_target>\n最后一段\n</reply_segment>", prompt)

    async def test_group_queue_projection_and_resume(self):
        release = asyncio.Event()
        ready = asyncio.Event()
        self.executor.stream_enabled = True
        calls = []

        async def reply(cid, mid, external, attachments):
            rows, _ = self.storage.load_projection_inputs(cid, mid)
            calls.append([row["text"] for row in rows])
            external["_reply_delta_observer"]("正在读")
            external["_provider_diagnostic_observer"]("memory_started")
            ready.set()
            await release.wait()
            external["_provider_diagnostic_observer"]("tool_finished")
            return "答"

        self.coordinator.codex_reply = reply
        async def send(turn):
            return await self.coordinator.submit("main", "sienna", "codex", "codex", turn, [],
                                                 bubbles=["甲"], turn_id=turn)
        await send("one")
        await asyncio.wait_for(ready.wait(), 5)
        await send("cancel")
        await send("two")
        self.assertTrue((await send("two"))["queued"])
        self.assertEqual(len(self.storage.history("main", 0, 20)), 2)
        stream = self.events.stream("main", resume=True)
        snapshot = json.loads((await anext(stream)).split("data: ")[1])
        await stream.aclose()
        self.assertEqual(snapshot["active"]["delta"], "正在读")
        self.assertIn("记忆", snapshot["active"]["status"])
        self.assertEqual(len(snapshot["waiting"]), 2)
        self.events.waiting["main"].pop("cancel")
        release.set()
        await self.coordinator.wait_idle("main")
        self.assertEqual(calls, [["甲\n\none"], ["甲\n\none", "答", "甲\n\ntwo"]])
        await send("two")
        self.assertEqual(len(self.storage.history("main", 0, 20)), 6)
        self.assertFalse(self.events.active or self.events.waiting)

    async def test_same_conversation_is_serial_and_other_conversations_run_in_parallel(self):
        started = {name: asyncio.Event() for name in ("one", "two", "other")}
        releases = {name: asyncio.Event() for name in started}

        async def controlled_reply(conversation_id, message_id, _external, _attachments):
            text = next(
                row["text"]
                for row in self.storage.history(conversation_id, 0, 20)
                if row["id"] == message_id
            )
            started[text].set()
            await releases[text].wait()
            return f"done:{text}"

        self.coordinator.codex_reply = controlled_reply
        try:
            await self.coordinator.submit("main", "sienna", "codex", "codex", "one", [])
            await self.coordinator.submit("main", "sienna", "codex", "codex", "two", [])
            await self.coordinator.submit("elsewhere", "sienna", "codex", "codex", "other", [])
            await asyncio.wait_for(started["one"].wait(), timeout=5)
            await asyncio.wait_for(started["other"].wait(), timeout=5)
            self.assertFalse(started["two"].is_set())

            releases["one"].set()
            await asyncio.wait_for(started["two"].wait(), timeout=5)
        finally:
            for release in releases.values():
                release.set()
            await asyncio.wait_for(self.coordinator.wait_idle("main"), timeout=5)
            await asyncio.wait_for(self.coordinator.wait_idle("elsewhere"), timeout=5)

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
        self.assertNotIn("shared_memory", job)
        self.assertEqual(job["text"], "你好")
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

    async def test_autonomous_message_has_no_retry_source(self):
        self.storage.bind_conversation("main", "codex", "codex")
        self.storage.save_message("main", "sienna", "codex", "user", "old message", [])
        row = self.storage.save_message("main", "lucien", "codex", "assistant", "autonomous", [],
                                        presentation={"source_type": "autonomous_action"})
        with self.assertRaises(ReplyError) as error:
            await self.coordinator.retry(row["id"], "regenerate")
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(self.codex_calls, [])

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

    async def test_legacy_main_can_be_deleted_without_losing_memories_or_other_summary(self):
        self.storage.bind_conversation("main", "codex", "codex")
        self.storage.bind_conversation("other", "codex", "codex")
        old = self.storage.save_message("main", "sienna", "codex", "user", "可以使用吗？", [])
        other = self.storage.save_message("other", "sienna", "codex", "user", "继续保留", [])
        memory = self.storage.create_memory("独立保存的旧会话记忆", old["id"])
        sources = self.storage.memory_sources(memory["id"])
        summary = {"version": 2, "capsule": {"text": "其他会话摘要"}}
        self.storage.save_context_state("other", summary)
        await self.coordinator.delete_conversation("main")
        self.assertIsNone(self.storage.get_conversation("main"))
        self.assertEqual(self.storage.history("main", 0, 10), [])
        self.assertEqual(self.storage.history("other", 0, 10)[0]["id"], other["id"])
        self.assertEqual(json.loads(self.storage.get_conversation("other")["context_state"]), summary)
        self.assertEqual(self.storage.memory_sources(memory["id"]), sources)
        with self.storage._database() as db:
            retained = dict(db.execute("SELECT * FROM long_term_memories WHERE id=?", (memory["id"],)).fetchone())
        self.assertEqual(retained, memory)

    @staticmethod
    def _admitted(bucket_id, content):
        return {
            "bucket_id": bucket_id, "content": content,
            "admission": {"status": "admitted", "reason": "semantic_high"},
            "historical_fact_proof": False,
        }



    async def test_background_switch_applies_to_queued_auto_reply_and_not_manual_turns(self):
        from server.model_calls import current_call, set_background_enabled

        conversations = []

        async def context(conversation_id, message_id, _external):
            scope = current_call.get()
            if scope.automatic:
                self.assertIsNotNone(scope.eligible_at)
                # Turn off during context preparation, before provider dispatch.
                set_background_enabled(self.storage, False)
            conversations.append((conversation_id, scope.automatic))
            return projected_input(message_id)

        async def reply(conversation_id, _message_id, _external, _attachments):
            self.assertFalse(current_call.get().automatic)
            return "手动共读回复"

        self.coordinator.context_prompt = context
        self.coordinator.codex_reply = reply
        conv = "reading-paused-auto"
        auto = await self.coordinator.submit(conv, "co-reading", "codex", "codex", "自动点评", [])
        await self.coordinator.wait_idle(conv)
        rows = self.storage.history(conv, 0, 20)
        self.assertEqual([row["text"] for row in rows if row["role"] == "assistant"], ["[SKIP]"])
        self.assertEqual(conversations, [(conv, True)])
        user = await self.coordinator.submit(conv, "sienna", "codex", "codex", "看这段", [])
        await self.coordinator.wait_idle(conv)
        self.assertEqual(conversations, [(conv, True), (conv, False)])
        rows = self.storage.history(conv, 0, 20)
        self.assertEqual([(row["reply_to_message_id"], row["text"]) for row in rows if row["role"] == "assistant"],
                         [(auto["id"], "[SKIP]"), (user["id"], "手动共读回复")])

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

    async def test_mobile_notifications_use_published_chat_and_settled_reading_text(self):
        from unittest.mock import ANY, AsyncMock

        notify = AsyncMock()
        self.coordinator.mobile_notify = notify
        await self.coordinator.submit("main", "sienna", "codex", "codex", "日常对话", [])
        await self.coordinator.wait_idle("main")
        notify.assert_awaited_once_with("chat", "main", "CODEX:ok", ANY)
        notify.reset_mock()

        room = "reading-book"
        await self.coordinator.submit(room, "sienna", "codex", "codex", "共读问题", [])
        await self.coordinator.wait_idle(room)
        notify.assert_awaited_once_with("reading_reply", room, "CODEX:ok", ANY)
        notify.reset_mock()

        self.coordinator.settle_reading_action = lambda *_: {"text": "保存后的批注"}
        await self.coordinator.submit(room, "co-reading", "codex", "codex", "自主检查", [])
        await self.coordinator.wait_idle(room)
        notify.assert_awaited_once_with("reading_annotation", room, "保存后的批注", ANY)
        self.assertEqual(self.executor.notifications, [])


    async def test_validated_presentation_is_stored_without_exposing_action_markup(self):
        async def codex_reply(_conversation_id, _message_id, external, _attachments=()):
            self.assertIn("Keep them out of your reply.", external["application_context"])
            external["_reply_delta_observer"]("[message_")
            external["_reply_delta_observer"]("id=18_sender_id=lucien]\n[message_id=19 sender_id=lucien de")
            external["_reply_delta_observer"]("cided_at=2026-12-04T09:00:00Z]\n自然回复<home-act")
            external["_reply_delta_observer"]("ions>hidden</home-actions>")
            return ("[message_id=18_sender_id=lucien]\n"
                    "[message_id=19 sender_id=lucien decided_at=2026-12-04T09:00:00Z]\n"
                    "自然回复<home-actions>hidden</home-actions>")

        def present_reply(text):
            self.assertEqual(text, "自然回复<home-actions>hidden</home-actions>")
            return "自然回复", {"version": 1, "actions": [{"type": "reading_invite", "book_id": "book-1"}]}

        coordinator = ReplyCoordinator(
            self.storage,
            self.attachments,
            self.events,
            self.executor,
            codex_reply,
            self.memory_observability,
            present_reply=present_reply,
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

    async def test_completed_interaction_hook_receives_canonical_message_references(self):
        from unittest.mock import Mock

        record = Mock()
        self.coordinator.record_interaction = record
        conversation = "reading-book"
        user = await self.coordinator.submit(conversation, "sienna", "codex", "codex", "这段怎么看？", [])
        await self.coordinator.wait_idle(conversation)
        reply = self.storage.history(conversation, 0, 10)[-1]
        self.assertEqual(reply["reply_status"], "succeeded")
        record.assert_called_once_with(conversation, user["id"], reply["id"])

    async def test_repeated_manual_messages_remain_serial_while_auto_is_active(self):
        started = {word: asyncio.Event() for word in ("auto", "one", "two")}
        gates = {word: asyncio.Event() for word in started}

        async def fake_reply(conversation_id, message_id, external, _attachments):
            row = self.storage.message_by_id(message_id)
            word = row["text"]
            started[word].set()
            await gates[word].wait()
            return word

        self.coordinator.codex_reply = fake_reply

        async def skip(_draft, _dialogue):
            return None

        self.coordinator.auto_reconcile = skip
        conv = "reading-fifo"
        try:
            await self.coordinator.submit(conv, "co-reading", "codex", "codex", "auto", [])
            await asyncio.wait_for(started["auto"].wait(), 15)
            await self.coordinator.submit(conv, "sienna", "codex", "codex", "one", [])
            await self.coordinator.submit(conv, "sienna", "codex", "codex", "two", [])
            await asyncio.wait_for(started["one"].wait(), 15)
            self.assertFalse(started["two"].is_set())
            gates["one"].set()
            await asyncio.wait_for(started["two"].wait(), 15)
        finally:
            for gate in gates.values():
                gate.set()
            await asyncio.wait_for(self.coordinator.wait_idle(conv), 15)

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
        await asyncio.wait_for(self.coordinator.wait_idle(conv), 10)
        records = [item for item in recent_reply_diagnostics()
                   if item.get("status") == "succeeded" and item.get("elapsed_ms", 0) >= 30]
        self.assertTrue(records)
        self.assertTrue(any(item["elapsed_ms"] > item["total_ms"] for item in records))
