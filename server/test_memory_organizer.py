import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from server.memory_organizer import MemoryOrganizer, organizer_settings, DEFAULT_ORGANIZER_RULES, _PREVIOUS_DEFAULT_ORGANIZER_RULES
from server.space_context import SpaceContinuity
from server.storage import ChatStorage


class MemoryOrganizerTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.storage = ChatStorage(Path(directory.name) / "home.db")
        self.continuity = SpaceContinuity(self.storage, None)

    def exchange(self, text="今天我们到北岸灯塔，看到了一扇蓝门。", conversation_id="main"):
        user = self.storage.save_message(conversation_id, "sienna", "codex", "user", text, [])
        reply = self.storage.save_message(
            conversation_id, "lucien", "codex", "assistant", "蓝门是一块带窗的木板。",
            [], reply_to_message_id=user["id"], reply_status="succeeded",
        )
        self.continuity.record_interaction(conversation_id, user["id"], reply["id"])
        return user, reply

    def test_saved_default_rules_upgrade_without_overwriting_custom_rules(self):
        self.storage.save_memory_organizer_settings({"rules": _PREVIOUS_DEFAULT_ORGANIZER_RULES, "enabled": True})
        settings = organizer_settings(self.storage)
        self.assertEqual(settings["rules"], DEFAULT_ORGANIZER_RULES)
        self.assertTrue(settings["enabled"])
        self.storage.save_memory_organizer_settings({"rules": "我自定义的整理要求"})
        self.assertEqual(organizer_settings(self.storage)["rules"], "我自定义的整理要求")

    async def test_dream_failure_does_not_skip_actions_or_memory_organizer(self):
        from unittest.mock import AsyncMock, Mock

        dream = Mock()
        dream.decay.side_effect = RuntimeError("dream storage unavailable")
        action = Mock(tick=AsyncMock())
        organizer = MemoryOrganizer(self.storage, self.continuity, AsyncMock(),
                                    dream_service=dream, action_service=action)
        organized = asyncio.Event()

        async def run_next():
            organized.set()
            return False

        organizer.run_next = run_next
        await organizer.start()
        try:
            await asyncio.wait_for(organized.wait(), 1)
        finally:
            await organizer.stop()
        action.tick.assert_awaited_once()

    async def test_manual_retry_is_atomic_and_keeps_multiple_sources(self):
        user, reply = self.exchange()
        calls = 0

        async def generate(prompt, conversation_id, settings):
            nonlocal calls
            self.assertIn(user["text"], prompt)
            self.assertIn(reply["text"], prompt)
            calls += 1
            sources = [user["id"], reply["id"]]
            if calls == 1:
                return json.dumps({"actions": [
                    {"action": "create_experience", "content": "北岸灯塔蓝门", "source_ids": sources},
                    {"action": "delete", "memory_id": 1, "source_ids": sources},
                ]})
            return '<memory>' + json.dumps({
                "body": "北岸灯塔蓝门", "mood": "calm", "source_ids": sources,
            }) + '</memory>\n{"actions": []}'

        organizer = MemoryOrganizer(self.storage, self.continuity, generate)
        self.storage.queue_memory_organizer_run("main", "manual")
        self.assertTrue(await organizer.run_next())
        self.assertEqual(self.storage.memory_organizer_runs("main")[0]["status"], "failed")
        self.assertEqual(self.continuity.search_memories("北岸"), [])
        self.storage.queue_memory_organizer_run("main", "manual")
        self.assertTrue(await organizer.run_next())
        record, = self.continuity.search_memories("北岸")
        self.assertEqual({row["message_id"] for row in self.continuity.read_memory_sources(record["id"])},
                         {user["id"], reply["id"]})
        self.storage.queue_memory_organizer_run("main", "manual")
        self.assertTrue(await organizer.run_next())
        self.assertEqual(calls, 2)
        self.assertEqual(self.storage.memory_organizer_runs("main")[0]["processed_count"], 0)

    async def test_core_revisions_keep_prior_versions(self):
        first, _ = self.exchange("北岸灯塔今天开放。")
        old = self.continuity.write_core_memory("北岸灯塔开放", "初次确认", [first["id"]])
        second, reply = self.exchange("北岸灯塔明天开始闭馆。")

        async def generate(prompt, *_):
            self.assertIn("北岸灯塔开放", prompt)
            return json.dumps({"actions": [{"action": "core_write", "memory_id": old["id"],
                                            "content": "北岸灯塔明天闭馆", "reason": "用户确认变更",
                                            "source_ids": [second["id"], reply["id"]]}]})

        organizer = MemoryOrganizer(self.storage, self.continuity, generate)
        self.storage.queue_memory_organizer_run("main", "manual")
        await organizer.run_next()
        self.assertEqual(self.continuity.list_core_memories()[0]["content"], "北岸灯塔明天闭馆")
        self.assertEqual(self.continuity.read_core_memory_history(old["id"])[-1]["content"], "北岸灯塔开放")

    async def test_idle_organizer_uses_original_exchange_and_preserves_summary_settings(self):
        user, _ = self.exchange()
        self.storage.bind_conversation("main", "codex", "codex")
        self.storage.set_summary_additional_prompt("main", "仅用于会话摘要的指令")
        self.storage.set_memory_organizer_instructions("main", "整理专用指令")
        self.storage.save_memory_organizer_settings({"enabled": True, "idle_seconds": 0})
        summary = self.storage.get_summary_settings()

        async def generate(prompt, *_):
            self.assertIn(user["text"], prompt)
            self.assertIn("整理专用指令", prompt)
            self.assertIn("日常琐事与重要经历均可记录", prompt)
            self.assertNotIn("四条书写法则", prompt)
            self.assertNotIn("普通技术交流无需记录", prompt)
            self.assertIn("只保存具有长期影响的认知", prompt)
            self.assertNotIn("仅用于会话摘要的指令", prompt)
            return '{"actions":[]}'

        organizer = MemoryOrganizer(self.storage, self.continuity, generate)
        self.assertTrue(await organizer.run_next())
        run = self.storage.memory_organizer_runs("main")[0]
        self.assertEqual((run["trigger_kind"], run["status"], run["processed_count"]), ("idle", "succeeded", 1))
        self.assertEqual(self.storage.get_summary_settings(), summary)
        self.assertEqual(self.storage.get_conversation("main")["summary_additional_prompt"], "仅用于会话摘要的指令")


class HistoricalCatchupTest(unittest.IsolatedAsyncioTestCase):
    async def test_old_unindexed_turn_pause_resume_and_idempotent_completion(self):
        from server.drives import DriveEngine
        with tempfile.TemporaryDirectory() as directory:
            storage = ChatStorage(Path(directory) / "home.db")
            continuity = SpaceContinuity(storage, None)
            user = storage.save_message("old-window", "sienna", "codex", "user", "那天我们看了灯塔。", [])
            reply = storage.save_message("old-window", "lucien", "codex", "assistant", "记得那天很安静。", [], reply_to_message_id=user["id"])
            with storage._database() as db:
                db.execute("UPDATE messages SET created_at='2025-01-01T12:00:00Z' WHERE id IN (?,?)", (user["id"],reply["id"]))
            calls = []
            async def generate(prompt, *_):
                calls.append(prompt)
                self.assertIn("历史追赶", prompt)
                self.assertIn("2025-01-01", prompt)
                return '<feel>' + json.dumps({"body":"我记得那天灯塔边很安静。","mood":"calm","intensity":5,"source_ids":[user["id"],reply["id"]]}) + '</feel>\n{"actions":[]}'
            organizer = MemoryOrganizer(storage, continuity, generate)
            self.assertEqual(storage.memory_catchup_status()["available"], 1)
            self.assertEqual(list(storage.unorganized_memory_interactions("old-window")), [])
            storage.control_memory_catchup("start", 1)
            storage.control_memory_catchup("pause")
            self.assertFalse(await organizer.run_next())
            self.assertEqual(calls, [])
            storage.control_memory_catchup("resume")
            self.assertTrue(await organizer.run_next())
            self.assertEqual(storage.memory_catchup_status()["done"], 1)
            records = continuity.search_memories("灯塔")
            self.assertEqual(len(records),1)
            self.assertEqual(records[0]["occurred_at"],"2025-01-01T12:00:00Z")
            storage.control_memory_catchup("start", 1)
            self.assertFalse(await organizer.run_next())
            self.assertEqual(len(calls), 1)
