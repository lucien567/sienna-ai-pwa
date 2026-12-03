import asyncio
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from server.reading import ReadingLibrary
from server.space_context import ActionStreamFilter, SpaceContinuity
from server.storage import ChatStorage


class SpaceContinuityTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        path = Path(self.directory.name) / "home.db"
        self.storage = ChatStorage(path)
        self.reading = ReadingLibrary(path)
        self.continuity = SpaceContinuity(self.storage, self.reading)

    def test_native_memory_crud_is_shared_and_independent_of_conversations(self):
        first = self.continuity.create_memory("  北岸琥珀灯塔  ")
        other = SpaceContinuity(ChatStorage(self.storage.path), self.reading)
        self.assertEqual(other.read_memory(first["id"])["content"], "北岸琥珀灯塔")
        self.assertEqual(other.search_memories("琥珀灯塔"), [first])
        self.assertEqual(other.search_memories("%"), [])
        edited = other.update_memory(first["id"], "南岸石塔")
        self.assertEqual(edited["created_at"], first["created_at"])
        self.assertEqual(self.continuity.search_memories("琥珀"), [])
        self.assertTrue(other.delete_memory(first["id"]))
        self.assertFalse(other.delete_memory(first["id"]))
        self.assertIsNone(self.continuity.read_memory(first["id"]))
        self.assertIsNone(other.update_memory(first["id"], "不能复活"))
        with self.assertRaises(ValueError):
            other.create_memory(" ")

    def test_native_memory_keeps_source_and_upgrades_existing_rows(self):
        with closing(sqlite3.connect(self.storage.path)) as db, db:
            db.execute("CREATE TABLE long_term_memories (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                       "content TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")
            db.execute("INSERT INTO long_term_memories VALUES (1, '旧记忆', 'old', 'old')")
        old = self.continuity.read_memory(1)
        self.assertEqual(old["content"], "旧记忆")
        self.assertIsNone(old["source_message_id"])
        book_id = self.reading.add("book.txt", b"chapter")["id"]
        conversation_id = "reading-" + book_id
        source = self.storage.save_message(conversation_id, "sienna", "codex", "user", "北岸灯塔", [])
        record = self.continuity.create_memory("海边有一座灯塔", source_message_id=source["id"])
        edited = self.continuity.update_memory(record["id"], "海边有一座石塔")
        for row in (record, edited, self.continuity.search_memories("石塔")[0]):
            self.assertEqual(row["source_message_id"], source["id"])
            self.assertEqual(row["source_conversation_id"], conversation_id)
            self.assertEqual(row["source_space"], "reading")
            self.assertEqual(row["occurred_at"], source["created_at"])
        with self.assertRaises(ValueError):
            self.continuity.create_memory("无来源记录", source_message_id=source["id"] + 100)

    def test_room_switch_uses_real_messages_without_copying_them_into_target_history(self):
        book = self.reading.add("窄门.txt", ("爱与自由之间的选择。" * 80).encode())
        self.storage.save_message(
            "reading-" + book["id"], "sienna", "codex", "user", "上次读到这里。", [],
            turn_context=f"书名：窄门\n已读进度：100/{book['length']}",
        )
        chat_user = self.storage.save_message("main", "sienna", "codex", "user", "自由不该以放弃自己为代价。", [])
        self.storage.save_message(
            "main", "lucien", "codex", "assistant", "这让我想到《窄门》，我想和你争论一下。", [],
            reply_to_message_id=chat_user["id"],
        )
        other = self.reading.add("别的书.txt", "另一间书房的记录。".encode())
        self.storage.save_message(
            "reading-" + other["id"], "sienna", "codex", "user", "这不是当前书。", [],
            turn_context=f"已读进度：1/{other['length']}",
        )
        self.reading.update_position(book["id"], 500)
        reading_user = self.storage.save_message(
            "reading-" + book["id"], "sienna", "codex", "user", "你刚才想反驳我什么？", [],
            turn_context=f"书名：窄门\n已读进度：500/{book['length']}",
        )
        context = self.continuity.context(
            "reading-" + book["id"], int(reading_user["id"]), "你刚才想反驳我什么？",
        )
        self.assertIn("自由不该以放弃自己为代价", context)
        self.assertIn(f'"source_id":"{chat_user["id"]}"', context)
        self.assertEqual(
            [row["text"] for row in self.storage.history("reading-" + book["id"], 0, 20)],
            ["上次读到这里。", "你刚才想反驳我什么？"],
        )

    def test_return_to_chat_bridges_reading_and_related_sources_are_read_bounded(self):
        prior = self.storage.save_message("main", "sienna", "codex", "user", "我们先去读一会儿。", [])
        self.storage.save_message("main", "lucien", "codex", "assistant", "走。", [], reply_to_message_id=prior["id"])
        text = "她做出这个选择时很生气。UNREAD_ENDING"
        book = self.reading.add("选择.txt", text.encode())
        boundary = text.index("UNREAD_ENDING")
        self.reading.update_position(book["id"], boundary)
        reading_user = self.storage.save_message(
            "reading-" + book["id"], "sienna", "codex", "user", "我当时也特别生气。", [],
            turn_context=f"已读进度：{boundary}/{len(text)}",
        )
        self.storage.save_message(
            "reading-" + book["id"], "lucien", "codex", "assistant", "我记得这股气。", [],
            reply_to_message_id=reading_user["id"],
        )
        current = self.storage.save_message("main", "sienna", "codex", "user", "然后我当时真的特别生气。", [])
        context = self.continuity.context("main", int(current["id"]), str(current["text"]))
        self.assertIn("我当时也特别生气", context)
        self.assertNotIn("UNREAD_ENDING", context)

    def test_bookshelf_alone_does_not_emit_cross_space_context(self):
        self.reading.add("书架里的一本书.txt", "只是书架状态。".encode())
        current = self.storage.save_message("main", "sienna", "codex", "user", "今天天气不错。", [])
        context = self.continuity.context("main", int(current["id"]), str(current["text"]))
        self.assertEqual(context, "")

    def test_bridge_sources_keep_transport_identity_and_user_origin(self):
        cabin = self.storage.save_message(
            "main", "xinchao-bridge-cabin", "codex", "user",
            "【小屋桥·互动】刚刚给了你一个拥抱", [],
        )
        self_signal = self.storage.save_message(
            "main", "xinchao-bridge-self-signal", "codex", "user",
            "【心潮】忽然很想她。", [],
        )

        cabin_source = self.continuity._message_source(cabin)
        self_source = self.continuity._message_source(self_signal)

        self.assertEqual(cabin_source["speaker"], "Xinchao Bridge")
        self.assertEqual(cabin_source["sender_id"], "xinchao-bridge-cabin")
        self.assertTrue(cabin_source["user_originated"])
        self.assertEqual(self_source["speaker"], "Xinchao")
        self.assertEqual(self_source["sender_id"], "xinchao-bridge-self-signal")
        self.assertFalse(self_source["user_originated"])

    def test_new_chat_can_continue_a_completed_turn_but_starts_unrelated_topics_cleanly(self):
        user = self.storage.save_message("chat-old", "sienna", "codex", "user", "琥珀灯塔规划", [])
        reply = self.storage.save_message(
            "chat-old", "lucien", "codex", "assistant", "选在北面的山上。", [],
            reply_to_message_id=user["id"],
        )
        self.continuity.record_interaction("chat-old", user["id"], reply["id"])
        self.continuity.record_interaction("chat-old", user["id"], reply["id"])
        fresh = self.storage.save_message("chat-fresh", "sienna", "codex", "user", "我应该怎么继续学做荞麦面？", [])
        self.assertEqual(self.continuity.context("chat-fresh", fresh["id"], fresh["text"]), "")
        follow = self.storage.save_message("chat-follow", "sienna", "codex", "user", "继续刚才的话题", [])
        context = self.continuity.context("chat-follow", follow["id"], follow["text"])
        self.assertIn("琥珀灯塔规划", context)
        self.assertEqual(context.count(f'"source_id":"{reply["id"]}"'), 1)
        self.assertEqual([row["text"] for row in self.storage.history("chat-follow", 0, 10)], [follow["text"]])

    async def test_parallel_projection_keeps_cross_space_evidence_out_of_local_inputs(self):
        user = self.storage.save_message("chat-plan", "sienna", "codex", "user", "琥珀灯塔", [])
        reply = self.storage.save_message(
            "chat-plan", "lucien", "codex", "assistant", "周四完成灯塔测绘。", [],
            reply_to_message_id=user["id"],
        )
        self.continuity.record_interaction("chat-plan", user["id"], reply["id"])
        book = self.reading.add("山路.txt", "山路上的故事。".encode())
        room = "reading-" + book["id"]
        reading = self.storage.save_message(room, "sienna", "codex", "user", "琥珀灯塔", [])
        local = self.storage.save_message("main", "sienna", "codex", "user", "荞麦面", [])
        self.storage.save_message(
            "main", "lucien", "codex", "assistant", "水沸腾后下面。", [],
            reply_to_message_id=local["id"],
        )
        self.storage.save_message(
            room, "lucien", "codex", "assistant", "我们说回灯塔。", [],
            reply_to_message_id=reading["id"],
        )
        current = self.storage.save_message("main", "sienna", "codex", "user", "继续刚才的话题", [])
        normalized = {}

        def normalize(conversation_id, _, messages):
            normalized[conversation_id] = messages
            return messages

        async def summarize(*_):
            self.fail("Short conversations should not need a summary")

        async def prepare(message):
            return await self.continuity.prepare_context(
                message["conversation_id"], message["id"], {},
                normalize_messages=normalize, summarize=summarize,
            )

        reading_input, chat_input = await asyncio.gather(prepare(reading), prepare(current))
        sources = json.loads(reading_input.space_context)["related_real_history"]
        self.assertEqual([source["source_id"] for source in sources], [str(user["id"]), str(reply["id"])])
        self.assertTrue(all(source["created_at"] for source in sources))
        self.assertEqual(reading_input.history, ())
        self.assertEqual(chat_input.history[0]["id"], local["id"])
        self.assertEqual(chat_input.space_context, "")
        self.assertEqual([item["id"] for item in normalized[room]], [reading["id"]])
        self.assertEqual(len(normalized["main"]), 3)
        self.assertTrue(all(item["conversation_id"] == "main" for item in normalized["main"]))

        with patch.object(self.continuity, "context", side_effect=RuntimeError("offline")):
            with self.assertLogs("uvicorn.error.space_context", level="WARNING"):
                fallback = await prepare(reading)
        self.assertEqual(fallback.space_context, "")
        self.assertEqual(fallback.current_message["id"], reading["id"])

    def test_retry_cannot_recall_text_completed_after_the_current_turn_started(self):
        user = self.storage.save_message("chat-original", "sienna", "codex", "user", "灯塔计划", [])
        reply = self.storage.save_message(
            "chat-original", "lucien", "codex", "assistant", "旧答复", [],
            reply_to_message_id=user["id"],
        )
        self.continuity.record_interaction("chat-original", user["id"], reply["id"])
        self.storage.update_reply(reply["id"], "", "retrying")
        early = self.storage.save_message("chat-early", "sienna", "codex", "user", "继续刚才的话题", [])
        self.storage.update_reply(reply["id"], "修改后的答复", "succeeded")
        self.assertEqual(self.continuity.context("chat-early", early["id"], early["text"]), "")
        self.continuity.record_interaction("chat-original", user["id"], reply["id"])
        self.assertEqual(self.continuity.context("chat-early", early["id"], early["text"]), "")
        later = self.storage.save_message("chat-later", "sienna", "codex", "user", "继续刚才的话题", [])
        self.assertIn("修改后的答复", self.continuity.context("chat-later", later["id"], later["text"]))

    async def test_current_passage_can_recall_other_books_without_bridging_unrelated_chat(self):
        other = self.reading.add("旧书.txt", "选择留下。余页未读。".encode())
        self.reading.update_position(other["id"], 5)
        self.reading.save_annotation(other["id"], 0, 4, "选择留下", "旧书中也有这个决定")
        user = self.storage.save_message("main", "sienna", "codex", "user", "选择留下", [])
        self.storage.save_message(
            "main", "lucien", "codex", "assistant", "这个词也出现在普通聊天。", [],
            reply_to_message_id=user["id"],
        )
        book = self.reading.add("新书.txt", "选择留下。".encode())
        room = "reading-" + book["id"]
        message = self.storage.save_message(
            room, "sienna", "codex", "user", "这段你怎么看？", [],
            turn_context="【已读原文开始】选择留下。【已读原文结束】",
        )

        async def summarize(*_):
            self.fail("Short conversations should not need a summary")

        result = await self.continuity.prepare_context(
            room, message["id"], {}, normalize_messages=lambda *args: args[-1], summarize=summarize,
        )
        self.assertIn("旧书中也有这个决定", result.space_context)
        self.assertNotIn("余页未读", result.space_context)
        self.assertNotIn("这个词也出现在普通聊天", result.space_context)

    def test_model_actions_are_optional_validated_metadata(self):
        book = self.reading.add("窄门.txt", "真实原文。".encode())
        source = self.storage.save_message("main", "sienna", "codex", "user", "真实说过的话", [])
        raw = (
            "走，咱们去书房。\n"
            "<home-actions>"
            f"[{{\"type\":\"reading_invite\",\"book_id\":\"{book['id']}\"}},"
            f"{{\"type\":\"source_quote\",\"source_type\":\"message\",\"source_id\":\"{source['id']}\"}}]"
            "</home-actions>"
        )
        visible, presentation = self.continuity.present_reply(raw)
        self.assertEqual(visible, "走，咱们去书房。")
        self.assertEqual([item["type"] for item in presentation["actions"]], ["reading_invite", "source_quote"])
        self.assertEqual(presentation["actions"][1]["text"], "真实说过的话")
        invalid, empty = self.continuity.present_reply(
            "先聊聊。<home-actions>[{\"type\":\"reading_invite\",\"book_id\":\"missing\"}]</home-actions>"
        )
        self.assertEqual((invalid, empty), ("先聊聊。", {}))
        self.assertEqual(
            self.continuity.present_reply("自然回复<home-actions>broken"),
            ("自然回复", {}),
        )

    def test_stream_filter_never_exposes_private_action_block(self):
        stream = ActionStreamFilter()
        visible = "".join([
            stream.feed("一起去看"),
            stream.feed("看。\n<home-act"),
            stream.feed("ions>[{\"type\":\"reading_invite\"}]</home-actions>"),
            stream.finish(),
        ])
        self.assertEqual(visible, "一起去看看。\n")
        self.assertNotIn("home-actions", visible)


if __name__ == "__main__":
    unittest.main()
