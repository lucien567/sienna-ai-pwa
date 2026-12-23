import asyncio
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from server.memory_recall import MemoryRecall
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

    async def test_actual_switch_continues_without_recall_and_expires_by_budget(self):
        from server.context_projection import estimate_text_tokens
        book = self.reading.add("约定.txt", "开头正文未读秘密".encode())
        self.reading.update_position(book["id"], 4)
        room = "reading-" + book["id"]
        user = self.storage.save_message("main", "sienna", "codex", "user", "我们来学习男主的语气。", [])
        invite = self.storage.save_message("main", "lucien", "codex", "assistant", "好，一起去读。", [],
            reply_to_message_id=user["id"], presentation={"actions": [{"type": "reading_invite", "book_id": book["id"],
                "title": book["title"], "reason": "研究男主如何温柔表达", "position": 4}]})
        self.storage.record_space_transition("main", room, invite["id"])

        async def prepare(row):
            async def summarize(*_):
                self.fail("Unexpected summary call")
            return await self.continuity.prepare_context(row["conversation_id"], row["id"], {"_automatic_memory_recall": False},
                normalize_messages=lambda _, __, rows: rows, summarize=summarize)

        first = self.storage.save_message(room, "sienna", "codex", "user", "好呀", [])
        value = await prepare(first)
        self.assertIn("研究男主如何温柔表达", value.space_context)
        self.assertIn(user["text"], value.space_context)
        self.assertFalse(value.history)
        self.storage.save_message(room, "lucien", "codex", "assistant", "他的语气很轻。", [], reply_to_message_id=first["id"])
        second = self.storage.save_message(room, "sienna", "codex", "user", "真好", [])
        self.assertIn("研究男主如何温柔表达", (await prepare(second)).space_context)
        self.storage.save_message(room, "lucien", "codex", "assistant", "我们可以试试。", [], reply_to_message_id=second["id"])
        note = self.reading.save_annotation(book["id"], 0, 4, "开头正文", "这里真的很温柔")
        self.storage.record_space_transition(room, "main")
        returned = self.storage.save_message("main", "sienna", "codex", "user", "饿了", [])
        context = json.loads((await prepare(returned)).space_context)
        bridge = context["recent_continuation"]
        self.assertIn("他的语气很轻。", [item["text"] for item in bridge])
        self.assertIn(note["id"], [item["source_id"] for item in bridge])
        self.assertNotIn(str(user["id"]), [item["source_id"] for item in bridge])
        self.assertLessEqual(sum(estimate_text_tokens(json.dumps(item, ensure_ascii=False)) for item in bridge), 2400)
        self.assertNotIn("未读秘密", str(bridge))
        self.assertNotIn("未读秘密", self.reading.source("passage", book["id"] + ":3")["text"])
        self.storage.save_message("main", "lucien", "codex", "assistant", "去吃饭吧", [], reply_to_message_id=returned["id"])
        self.storage.set_summary_settings({"recent_tokens": 1000})
        long = self.storage.save_message("main", "sienna", "codex", "user", "新话题" * 600, [])
        self.storage.save_message("main", "lucien", "codex", "assistant", "好", [], reply_to_message_id=long["id"])
        later = self.storage.save_message("main", "sienna", "codex", "user", "下一件事", [])
        self.assertEqual((await prepare(later)).space_context, "")

    async def test_recent_and_related_share_budget_and_reentry_deduplicates_sources(self):
        from server.context_projection import estimate_text_tokens
        book = self.reading.add("book.txt", b"reading")
        self.reading.update_position(book["id"], 7)
        room = "reading-" + book["id"]
        old = self.storage.save_message("old", "sienna", "codex", "user", "青铜灯塔", [])
        self.storage.save_message("old", "lucien", "codex", "assistant", "灯塔原来的故事", [], reply_to_message_id=old["id"])
        user = self.storage.save_message("main", "sienna", "codex", "user", "最近的邀请", [])
        self.storage.save_message("main", "lucien", "codex", "assistant", "一起阅读", [], reply_to_message_id=user["id"])
        self.storage.record_space_transition("main", room)
        r = self.storage.save_message(room, "sienna", "codex", "user", "书里的感受", [])
        self.storage.save_message(room, "lucien", "codex", "assistant", "共读对话", [], reply_to_message_id=r["id"])
        self.storage.record_space_transition(room, "main")
        chat = self.storage.save_message("main", "sienna", "codex", "user", "返回后接续", [])
        self.storage.save_message("main", "lucien", "codex", "assistant", "再读一会儿", [], reply_to_message_id=chat["id"])
        self.storage.record_space_transition("main", room)
        current = self.storage.save_message(room, "sienna", "codex", "user", "青铜灯塔", [])
        payload = json.loads(self.continuity.context(room, current["id"], current["text"]))
        self.assertTrue(payload["recent_continuation"])
        self.assertTrue(payload["related_real_history"])
        sources = payload["recent_continuation"] + payload["related_real_history"]
        self.assertEqual(len(sources), len({(item["source_type"],item["source_id"]) for item in sources}))
        self.assertLessEqual(sum(estimate_text_tokens(json.dumps(item, ensure_ascii=False)) for item in sources), 2400)
        self.assertNotIn(str(r["id"]), [item["source_id"] for item in payload["recent_continuation"]])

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

    def test_old_short_topic_is_searchable_despite_local_topic_and_space_cue(self):
        user = self.storage.save_message("chat-old", "sienna", "codex", "user", "石榴", [])
        reply = self.storage.save_message(
            "chat-old", "lucien", "codex", "assistant", "石榴是那天的约定。" + "其他无关的内容。" * 200, [], reply_to_message_id=user["id"],
        )
        with self.storage._database() as db:
            db.execute("UPDATE messages SET created_at=? WHERE id IN (?,?)",
                       ("2020-01-01T00:00:00Z", user["id"], reply["id"]))
            for _ in range(205):
                other = db.execute(
                    "INSERT INTO messages(conversation_id,sender_id,role,text,created_at) VALUES (?,?,?,?,?)",
                    ("chat-newer", "sienna", "user", "天气预报", reply["created_at"]),
                ).lastrowid
                db.execute(
                    "INSERT INTO messages(conversation_id,sender_id,role,text,created_at,reply_to_message_id)"
                    " VALUES (?,?,?,?,?,?)", ("chat-newer", "lucien", "assistant", "阴天", reply["created_at"], other),
                )
        local = self.storage.save_message("main", "sienna", "codex", "user", "石榴石榴", [])
        self.storage.save_message("main", "lucien", "codex", "assistant", "石榴", [], reply_to_message_id=local["id"])
        current = self.storage.save_message("main", "sienna", "codex", "user", "共读时，石榴", [])
        evidence = json.loads(self.continuity.context("main", current["id"], current["text"]))
        original = next(item for item in evidence["related_real_history"] if item["source_id"] == str(reply["id"]))
        self.assertIn("石榴是那天的约定", original["text"])

    def test_summary_history_demotion_prefers_details_but_keeps_repeated_quotes_eligible(self):
        replies = []
        for text in ("青铜印章的边缘刻着日期。", "青铜印章的纹样是一朵莲花。", "青铜印章放在窗边。"):
            user = self.storage.save_message("main", "sienna", "codex", "user", "青铜印章", [])
            replies.append(self.storage.save_message("main", "lucien", "codex", "assistant", text, [],
                                                     reply_to_message_id=user["id"], reply_status="succeeded"))
        repeated = replies[-1]
        summary = "青铜印章\n\n" + repeated["text"]
        matches = {reply["id"]: .8 for reply in replies}
        # Use an external room for the current turn so the previous local
        # message exclusion does not hide the ranking comparison.
        current = self.storage.save_message("new", "sienna", "codex", "user", "青铜印章", [])
        with patch("server.space_context._term_score", return_value=4):
            before = self.continuity.context("new", current["id"], current["text"], semantic=matches)
            after = self.continuity.context("new", current["id"], current["text"], semantic=matches,
                                            summary_text=summary, summary_ids=[repeated["id"], repeated["reply_to_message_id"]])
            def ids(result):
                return {int(item["source_id"]) for item in json.loads(result)["related_real_history"]}
            self.assertIn(repeated["id"], ids(before))
            self.assertNotIn(repeated["id"], ids(after))
            self.assertIn(replies[0]["id"], ids(after))
            matches[repeated["id"]] = 1.0
            self.assertIn(repeated["id"], ids(self.continuity.context(
                "new", current["id"], current["text"], semantic=matches,
                summary_text=summary, summary_ids=[repeated["id"], repeated["reply_to_message_id"]],
            )))

    async def test_shared_index_batches_dialogue_and_reuses_query_vectors(self):
        self.storage.set_memory_recall_settings({
            "embedding": {"provider": "openai_compatible", "profile_id": "fixture", "model": "embed"},
            "relative_enabled": False,
        })
        memory = self.continuity.create_memory("青铜航标的来历")
        replies = []
        for conversation, count in (("old", 5), ("another", 1)):
            for index in range(count):
                source = self.storage.save_message(conversation, "sienna", "codex", "user", f"石榴故事 {index}", [])
                replies.append(self.storage.save_message(
                    conversation, "lucien", "codex", "assistant", f"石榴答案 {index}", [],
                    reply_to_message_id=source["id"],
                ))
        requests = []
        failing = False

        async def model(_route, task, payload, _timeout):
            if failing:
                raise RuntimeError("fixture embedding outage")
            self.assertEqual(task, "embeddings")
            requests.append(payload["input"])
            return {"data": [{"index": i, "embedding": [1, 0]} for i in range(len(payload["input"]))]}

        recall = MemoryRecall(self.storage, model=model, index_key=lambda _: "fixture")
        self.continuity.memory_recall = recall
        self.assertEqual(await recall.refresh_index(), 4)
        self.assertEqual(len(requests), 1)
        self.assertIn(memory["content"], requests[0])
        with self.storage._database() as db:
            chunks = db.execute("SELECT conversation_id,reply_ids FROM history_segments ORDER BY id").fetchall()
        self.assertEqual([(row[0], len(json.loads(row[1]))) for row in chunks],
                         [("old", 4), ("old", 1), ("another", 1)])

        query = self.storage.save_message("main", "sienna", "codex", "user", "想看以前的航线", [])

        async def prepare():
            return await self.continuity.prepare_context(
                "main", query["id"], {}, normalize_messages=lambda *args: args[-1], summarize=None,
            )

        result = await prepare()
        self.assertEqual(requests[1:], [["想看以前的航线"]])
        self.assertIn("石榴答案", result.space_context)
        self.assertTrue(any(item.get("source_id") == str(memory["id"]) for item in result.native_memory_items))
        self.assertEqual((await recall.index_status())["history"]["indexed"], 3)
        self.storage.set_memory_recall_settings({**self.storage.get_memory_recall_settings(), "relative_enabled": True})
        result = await prepare()
        self.assertIn("石榴答案", result.space_context)
        self.assertFalse(any(item.get("source_id") == str(memory["id"]) for item in result.native_memory_items))
        self.assertEqual(requests[-1], ["想看以前的航线"])

        self.storage.update_reply(replies[0]["id"], "已改写的原话", "succeeded")
        self.assertEqual(await recall.refresh_index(), 1)
        self.assertIn("已改写的原话", requests[-1][0])
        self.assertNotIn("石榴答案 0", requests[-1][0])
        self.storage.delete_conversation("another")
        self.assertEqual(await recall.refresh_index(), 0)
        self.assertEqual((await recall.index_status())["history"]["indexed"], 2)

        await recall.rebuild_index()
        progress = await recall.index_status()
        self.assertEqual((progress["indexed"], progress["history"]["indexed"]), (0, 0))
        self.assertEqual(self.storage.message_by_id(replies[0]["id"])["text"], "已改写的原话")
        self.assertIsNotNone(self.storage.read_memory(memory["id"]))
        lexical = self.storage.save_message("main", "sienna", "codex", "user", "石榴", [])
        failing = True
        fallback = await self.continuity.prepare_context(
            "main", lexical["id"], {}, normalize_messages=lambda *args: args[-1], summarize=None,
        )
        self.assertIn("石榴答案", fallback.space_context)
        self.storage.set_memory_recall_settings({"enabled": False})
        self.assertEqual((await prepare()).space_context, "")

    def test_reading_fts_finds_old_annotations_and_observes_read_boundaries(self):
        book = self.reading.add("灯塔.txt", ("琥珀灯塔。花房。" * 120).encode())
        self.reading.update_position(book["id"], 12)
        annotation = self.reading.save_annotation(book["id"], 0, 4, "琥珀灯塔", "老批注")
        with self.reading._database() as db:
            db.executemany(
                """INSERT INTO reading_annotations(id,book_id,start_offset,end_offset,quote,note,created_at,updated_at)
                   VALUES (?,?,0,4,'','其他笔记','2090','2090')""",
                [(f"fixture-{i}", book["id"]) for i in range(501)],
            )
        matches = self.reading.related(None, "琥珀灯塔")
        self.assertIn(annotation["id"], {item["source_id"] for item in matches})
        with self.reading._database() as db:
            index = db.execute("SELECT 1 FROM sqlite_master WHERE name='reading_annotations_recall_fts'").fetchone()
            self.assertIsNotNone(index)
            db.execute("UPDATE reading_books SET position=1 WHERE id=?", (book["id"],))
        self.assertNotIn(annotation["id"], {item["source_id"] for item in self.reading.related(None, "琥珀灯塔")})

    async def test_reading_annotation_threads_share_the_vector_index(self):
        book = self.reading.add("花盆.txt", "红瓦花房。另一章。".encode())
        self.reading.update_position(book["id"], 7)
        note = self.reading.save_annotation(book["id"], 0, 4, "红瓦花房", "关于陶盆的批注")
        reply = self.reading.add_reply(book["id"], note["id"], "想起修补花盆的经历", author="lucien")
        route = {"provider": "openai_compatible", "profile_id": "fixture", "model": "embed"}
        self.storage.set_memory_recall_settings({"embedding": route})
        requests = []

        async def model(_route, _, payload, _timeout):
            requests.append(payload["input"])
            return {"data": [{"index": i, "embedding": [1, 0]} for i in range(len(payload["input"]))]}

        recall = MemoryRecall(self.storage, model=model, index_key=lambda route: route["model"])
        self.continuity.memory_recall = recall
        self.assertEqual(await recall.refresh_index(), 1)
        self.assertIn("想起修补花盆的经历", requests[0][0])
        room = "reading-" + book["id"]
        current = self.storage.save_message(
            room, "sienna", "codex", "user", "你有什么感受", [], turn_context="已读进度：7/10",
        )

        async def prepare():
            return await self.continuity.prepare_context(
                room, current["id"], {}, normalize_messages=lambda *args: args[-1], summarize=None,
            )

        evidence = json.loads((await prepare()).space_context)["related_real_history"]
        self.assertIn(reply["id"], {item["source_id"] for item in evidence})
        self.reading.update_position(book["id"], 1)
        self.assertEqual((await prepare()).space_context, "")
        self.reading.update_position(book["id"], 7)
        self.storage.set_memory_recall_settings({"embedding": {**route, "model": "other"}})
        self.assertEqual((await recall.index_status())["history"]["pending"], 1)
        self.assertEqual((await prepare()).space_context, "")
        self.reading.remove_annotation(book["id"], note["id"])
        self.storage.set_memory_recall_settings({})
        await recall.refresh_index()
        with self.storage._database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM history_segments").fetchone()[0], 0)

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
