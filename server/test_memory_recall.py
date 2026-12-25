import asyncio
import json
from math import sqrt
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.client import IncompleteRead
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

from server.context_projection import estimate_text_tokens, summary_segment, summary_state
from server.memory_observability import MemoryObservability
from server.memory_recall import (DEFAULT_RECALL_SETTINGS, MemoryRecall, deduplicate_recall_candidates,
                                  lexical_weights, overlapping_term_weight, partial_context_overlap, recall_settings)
from server.model_input import context_items, serialize_reference_context
from server.reading import ReadingLibrary
from server.space_context import SpaceContinuity
from server.storage import ChatStorage


class MemoryRecallTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.storage = ChatStorage(Path(directory.name) / "home.db")
        self.continuity = SpaceContinuity(self.storage, None)
        self.options = {**DEFAULT_RECALL_SETTINGS, "enabled": True, "relative_enabled": False}
        self.storage.set_memory_recall_settings(self.options)

    async def asyncTearDown(self):
        # A timed-out to_thread waiter can leave SQLite open until the worker exits.
        await asyncio.get_running_loop().shutdown_default_executor()

    async def test_default_short_turn_uses_recent_context_even_after_memory_surfaced(self):
        record = self.continuity.create_memory("北岸琥珀灯塔有一座蓝门")
        self.storage.set_memory_recall_settings({})
        self.storage.record_memory_surfaces(101, [record["id"]])
        self.storage.save_message("main", "sienna", "codex", "user", "北岸 琥珀 灯塔 蓝门", [])
        current = self.storage.save_message("main", "sienna", "codex", "user", "嗯", [])
        continuity = SpaceContinuity(self.storage, ReadingLibrary(self.storage.path),
                                     memory_recall=MemoryRecall(self.storage))
        projection = await continuity.prepare_context(
            "main", current["id"], {}, normalize_messages=lambda _c, _id, rows: rows, summarize=None,
        )
        self.assertEqual(
            [item["source_id"] for item in projection.native_memory_items if item["selection_status"] == "selected"],
            [str(record["id"])],
        )
        pet = self.continuity.create_memory("院子里养过一只猫")
        single_character = await MemoryRecall(self.storage).recall("main", "猫", [])
        self.assertEqual(
            [item["source_id"] for item in single_character if item["selection_status"] == "selected"],
            [str(pet["id"])],
        )
        result = await MemoryRecall(self.storage).recall("main", "SQLite", [])
        self.assertEqual([item["retrieval_status"] for item in result], ["empty"])
        self.storage.set_memory_recall_settings({"enabled": False})
        self.assertEqual(await MemoryRecall(self.storage).recall("main", "北岸琥珀灯塔", []), [])

    async def test_current_message_takes_precedence_over_recent_topic(self):
        current = self.continuity.create_memory("红瓦花房里放着陶盆")
        recent = self.continuity.create_memory("北岸灯塔有一扇蓝门")
        result = await MemoryRecall(self.storage).recall("main", "红瓦花房", ["北岸 灯塔 蓝门"])
        self.assertEqual(
            [int(item["source_id"]) for item in result if item["selection_status"] == "selected"],
            [current["id"], recent["id"]],
        )

    async def test_fts_hit_alone_does_not_fill_recall_slots(self):
        self.continuity.create_memory("北岸琥珀灯塔")
        result = await MemoryRecall(self.storage).recall("main", "北岸琥珀花园", [])
        self.assertEqual(result[0]["retrieval_status"], "empty")
        self.assertEqual(len(result), 1)

    def test_frequency_weights_and_context_overlap(self):
        corpus = ["不是"] * 26 + ["我的"] * 15 + ["颜文"] * 5 + ["硬汉"] + ["其它"] * 53
        words = ["不是", "我的", "颜文", "硬汉"]
        self.assertEqual(lexical_weights(words, corpus), dict(zip(words, [.25, .60, .85, 1.])))
        terms = ["都收", "收到", "到了", "硬汉"]
        self.assertEqual(overlapping_term_weight(terms, set(terms), dict.fromkeys(terms, 1.)), 2.5)
        content = "青铜印章的纹样是一朵莲花，边缘还刻有日期，印章一直放在北岸灯塔旁的木盒里。"
        paraphrase = "青铜印章的纹样是莲花，边缘刻有日期，它放在北岸灯塔旁的木盒里。"
        row = {"content": content, "source_message_ids": [1], "memory_type": "memory"}
        corpus = [content, "其它不同的经历"]
        self.assertTrue(partial_context_overlap(row, {1: paraphrase}, paraphrase, {1}, corpus))
        self.assertFalse(partial_context_overlap(row, {2: paraphrase}, paraphrase, {2}, corpus))
        self.assertFalse(partial_context_overlap({**row, "memory_type": "feel"}, {1: paraphrase}, paraphrase, {1}, corpus))

    def test_history_threshold_preserves_existing_settings_independently(self):
        self.storage.set_memory_recall_settings({})
        self.assertEqual(recall_settings(self.storage)["min_relevance"], .65)
        self.assertEqual(recall_settings(self.storage)["history_min_relevance"], .75)
        self.storage.set_memory_recall_settings({"min_relevance": .82})
        previous = recall_settings(self.storage)
        self.assertEqual(previous["history_min_relevance"], .82)
        self.storage.set_memory_recall_settings({**previous, "min_relevance": .65})
        self.assertEqual(recall_settings(self.storage)["history_min_relevance"], .82)

    async def test_chat_vector_query_is_compact_and_history_keeps_original_threshold(self):
        for role, text in [("user", "旧用户"), ("assistant", "旧助手"),
                           ("user", "甲" * 200), ("assistant", "之前助手"),
                           ("user", "乙" * 200), ("assistant", "丙" * 200)]:
            self.storage.save_message("main", "sienna" if role == "user" else "lucien", "codex", role, text, [])
        current = self.storage.save_message("main", "sienna", "codex", "user", "当前问题", [])
        self.storage.set_memory_recall_settings({**self.options, "embedding": {"model": "embed"}, "timeout_ms": 5000})
        calls = []

        async def model(_route, _task, payload, _timeout):
            calls.append(payload["input"])
            return {"data": [{"index": index, "embedding": [1, 0]} for index in range(len(payload["input"]))]}

        recall = MemoryRecall(self.storage, model=model, index_key=lambda _: "fixture")
        continuity = SpaceContinuity(self.storage, ReadingLibrary(self.storage.path), memory_recall=recall)
        with patch.object(recall, "_history_matches", return_value={}) as history:
            await continuity.prepare_context("main", current["id"], {},
                                             normalize_messages=lambda _c, _id, rows: rows, summarize=None)
        self.assertEqual(calls, [["当前问题", "\n".join(["甲" * 180, "乙" * 180, "丙" * 180, "当前问题"])]])
        self.assertEqual(history.call_args.args[5], .75)

    async def test_vector_search_runs_alongside_fts_and_ranks_with_literal_candidates(self):
        literal = [
            self.continuity.create_memory(f"北岸琥珀灯塔，第{i}号记录") for i in range(5)
        ]
        semantic = self.continuity.create_memory("远处那座海上航标")
        dual = self.continuity.create_memory("眼前的北岸琥珀灯塔熄灭了")
        self.storage.save_memory_vectors("fixture", [(row["id"], row["updated_at"], row["content"], vector)
            for row, vector in [(semantic, [1, 0]), (dual, [.8, .6]), *((item, [0, 1]) for item in literal)]], 0)
        self.storage.set_memory_recall_settings({
            **self.options, "timeout_ms": 3000,
            "embedding": {"provider": "openai_compatible", "profile_id": "fixture", "model": "embed"},
        })
        embedding_started = threading.Event()
        fts_started = threading.Event()
        original_fts = self.storage.breath_lexical_hits

        def fts(terms):
            fts_started.set()
            if not embedding_started.wait(1):
                raise RuntimeError("embedding did not run alongside FTS")
            return original_fts(terms)

        async def model(_route, task, payload, _timeout):
            self.assertEqual(task, "embeddings")
            self.assertTrue(await asyncio.to_thread(fts_started.wait, 1))
            self.assertEqual(payload["input"], ["北岸琥珀灯塔", "海边\n北岸琥珀灯塔"])
            embedding_started.set()
            vectors = []
            for index, text in enumerate(payload["input"]):
                vector = [0, 1]
                if index < 2 or text == semantic["content"]:
                    vector = [1, 0]
                elif text == dual["content"]:
                    vector = [.8, .6]
                vectors.append({"index": index, "embedding": vector})
            return {"data": vectors}

        self.storage.breath_lexical_hits = fts
        result = await MemoryRecall(self.storage, model=model, index_key=lambda _: "fixture").recall(
            "main", "北岸琥珀灯塔", ["海边"],
        )
        self.assertEqual(result[0]["last_error"], "")
        diagnostics = json.loads(result[0]["original_text"])
        self.assertEqual(diagnostics["scored_count"], 7)
        self.assertEqual(diagnostics["eligible_count"], 2)
        self.assertEqual(diagnostics["selected_count"], 2)
        self.assertIn("api_ms", diagnostics)
        ids = [item["source_id"] for item in result if item["selection_status"] == "selected"]
        self.assertEqual(len(ids), 5)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn(str(semantic["id"]), ids)
        self.assertEqual(ids[0], str(dual["id"]))
        self.assertTrue(set(ids) & {str(row["id"]) for row in literal})
        dual_item = next(item for item in result if item.get("source_id") == str(dual["id"]))
        self.assertIn("全文索引", dual_item["title"])
        self.assertIn("向量相似度 0.80", dual_item["title"])

        for row in literal:
            self.storage.set_memory_management(row["id"], archived=True)
        self.storage.set_memory_recall_settings({
            **self.storage.get_memory_recall_settings(), "min_relevance": .99,
        })
        raised = await MemoryRecall(self.storage, model=model, index_key=lambda _: "fixture").recall(
            "main", "北岸琥珀灯塔", ["海边"],
        )
        dual_item = next(item for item in raised if item.get("source_id") == str(dual["id"]))
        self.assertNotIn("向量相似度", dual_item["title"])
        self.assertIn("全文索引", dual_item["title"])

    async def test_source_overlap_preserves_memory_and_evidence(self):
        recent = self.storage.save_message("main", "sienna", "codex", "user", "青铜印章往事", [])
        cross = self.storage.save_message("old", "sienna", "codex", "user", "青铜印章", [])
        record = self.storage.create_memory(
            "青铜印章让我想起了那次夜谈", source_message_ids=[recent["id"], cross["id"]],
        )
        current = self.storage.save_message("main", "sienna", "codex", "user", "青铜印章", [])
        continuity = SpaceContinuity(self.storage, ReadingLibrary(self.storage.path),
                                     memory_recall=MemoryRecall(self.storage))
        projection = await continuity.prepare_context(
            "main", current["id"], {"space_context": json.dumps({
                "related_real_history": [{"source_type": "message", "source_id": str(cross["id"])}],
            })}, normalize_messages=lambda _c, _id, rows: rows, summarize=None,
        )
        selected, = [item for item in projection.native_memory_items if item["selection_status"] == "selected"]
        self.assertEqual(selected["source_id"], str(record["id"]))
        self.assertEqual(json.loads(selected["injected_text"])["source_message_ids"], [recent["id"], cross["id"]])

    async def test_joint_dedup_uses_loaded_summary_and_recent_messages(self):
        self.storage.bind_conversation("main", "lucien", "codex")
        old = self.storage.save_message("main", "sienna", "codex", "user", "青铜印章曾经放在窗边。", [])
        answer = self.storage.save_message("main", "lucien", "codex", "assistant", "青铜印章保存得很好。", [],
                                           reply_to_message_id=old["id"])
        self.storage.save_context_state("main", summary_state([
            summary_segment(old["id"], answer["id"], {"text": old["text"]}),
        ]))
        recent = self.storage.save_message("main", "sienna", "codex", "user", "青铜印章今天移到了书桌。", [])
        fresh = self.storage.save_message("main", "lucien", "codex", "assistant", "青铜印章的纹样是莲花。", [],
                                          reply_to_message_id=recent["id"])
        duplicate_ids = [self.storage.create_memory(row["text"], source_message_id=row["id"])["id"]
                         for row in (old, recent, fresh)]
        independent = self.storage.create_memory(fresh["text"] + "我因此想起故乡。", source_message_id=fresh["id"])
        feeling = self.storage.create_memory(recent["text"], source_message_id=recent["id"],
                                             metadata={"memory_type": "feel", "mood": "calm", "intensity": .5})
        omitted = self.storage.create_memory(answer["text"], source_message_id=answer["id"])
        current = self.storage.save_message("main", "sienna", "codex", "user", "青铜印章", [])
        continuity = SpaceContinuity(self.storage, ReadingLibrary(self.storage.path), memory_recall=MemoryRecall(self.storage))
        projection = await continuity.prepare_context(
            "main", current["id"], {}, normalize_messages=lambda _c, _id, rows: rows, summarize=None,
        )
        selected = {int(item["source_id"]): json.loads(item["injected_text"])["content"]
                    for item in projection.native_memory_items if item["selection_status"] == "selected"}
        self.assertEqual(selected, {row["id"]: row["content"] for row in (independent, feeling, omitted)})
        for memory_id in duplicate_ids:
            self.assertIsNotNone(self.continuity.read_memory(memory_id))

    def test_joint_dedup_preserves_independent_source_type_and_details(self):
        def candidate(id, content, sources, **metadata):
            return {"id": id, "content": content, "source_message_ids": sources,
                    "kind": "experience", "memory_type": "memory", **metadata}

        base = "青铜印章的纹样是一朵莲花，边缘还刻有日期，印章一直放在北岸灯塔旁的木盒里。"
        rows = [candidate(1, base, [1]), candidate(2, base, [1]),
                candidate(3, base + "我由此理解了那次约定。", [1]),
                candidate(4, base, [2]), candidate(5, base.replace("莲花", "梅花"), [1]),
                candidate(6, base, [1], memory_type="feel")]
        self.assertEqual([row["id"] for row in deduplicate_recall_candidates(rows)], [3, 4, 5, 6])
        self.assertEqual([row["id"] for row in deduplicate_recall_candidates([rows[0]], summary_text=base,
                                                                           summary_ids=[2])], [1])

    async def test_autonomous_reading_recall_uses_excerpt_and_recent_dialogue(self):
        conversation = "reading-autonomous"
        excerpt = self.continuity.create_memory("北岸琥珀灯塔有一扇蓝门")
        dialogue = self.continuity.create_memory("红瓦花房曾经放着陶盆")
        prompt = self.continuity.create_memory("紫色气球口诀应该被忽略")
        self.storage.save_message(conversation, "sienna", "codex", "user", "红瓦 花房 陶盆", [])
        current = self.storage.save_message(
            conversation, "co-reading", "codex", "user", "紫色气球口诀", [],
            turn_context="紫色气球口诀\n【已读原文开始】北岸琥珀灯塔【已读原文结束】",
        )
        from server.main import prepare_provider_prompt

        reading = ReadingLibrary(self.storage.path)
        continuity = SpaceContinuity(self.storage, reading, memory_recall=MemoryRecall(self.storage))

        async def selected():
            with (
                patch("server.main.storage", self.storage),
                patch("server.main.reading_library", reading),
                patch("server.main.space_continuity", continuity),
            ):
                projection = await prepare_provider_prompt(
                    conversation, current["id"],
                    {"_auto_draft": True, "_allow_local_memory": False, "space_context": "{}"},
                )
            return {int(item["source_id"]) for item in projection.native_memory_items
                    if item["selection_status"] == "selected"}

        recalled = await selected()
        self.assertEqual(recalled, {excerpt["id"], dialogue["id"]})
        self.assertNotIn(prompt["id"], recalled)
        self.storage.set_memory_recall_settings({"enabled": False})
        self.assertEqual(await selected(), set())

    async def test_cross_window_recall_keeps_emotion_origin_and_dream_metadata(self):
        first = self.storage.save_message("old", "sienna", "codex", "user", "旧窗口原话", [])
        second = self.storage.save_message("old", "sienna", "codex", "assistant", "旧窗口应答", [])
        specifications = [
            ("青铜印章旁谈过写作", "feel", "calm", .4, .5),
            ("青铜印章让我想起初识那天", "memory", "calm", None, .5),
            ("青铜纹样让我心头一震", "feel", "yearn", .9, .5),
            ("梦里有一道青铜拱门", "dream", None, None, .1),
        ]
        records = [
            self.storage.create_memory(
                content, source_message_ids=[first["id"], second["id"]],
                metadata={"memory_type": kind, "mood": mood, "intensity": intensity, "weight": weight,
                          "title": "青铜拱门" if kind == "dream" else None},
            )
            for content, kind, mood, intensity, weight in specifications
        ]
        archived = self.continuity.create_memory("已经归档的青铜记录")
        self.storage.set_memory_management(archived["id"], archived=True)
        current = self.storage.save_message("new", "sienna", "codex", "user", "青铜", [])
        continuity = SpaceContinuity(self.storage, ReadingLibrary(self.storage.path),
                                     memory_recall=MemoryRecall(self.storage))
        projection = await continuity.prepare_context(
            "new", current["id"], {}, normalize_messages=lambda _c, _id, rows: rows, summarize=None,
        )
        injected = {
            int(item["source_id"]): json.loads(item["injected_text"])
            for item in projection.native_memory_items if item["selection_status"] == "selected"
        }
        self.assertEqual(set(injected), {row["id"] for row in records[:-1]})
        explicit = await continuity.memory_recall.recall("new", "青铜拱门", [])
        injected.update({int(item["source_id"]): json.loads(item["injected_text"])
                         for item in explicit if item["selection_status"] == "selected"
                         and int(item["source_id"]) == records[-1]["id"]})
        for row, (_, kind, mood, intensity, _) in zip(records, specifications):
            payload = injected[row["id"]]
            self.assertEqual(payload["memory_type"], kind)
            self.assertEqual(payload["mood"], mood)
            self.assertEqual(payload["intensity"], intensity)
            self.assertEqual(payload["occurred_at"], first["created_at"])
            self.assertEqual(payload["source_conversation_id"], "old")
            self.assertEqual(payload["source_space"], "chat")
            self.assertEqual(payload["source_message_ids"], [first["id"], second["id"]])
        dream = injected[records[-1]["id"]]
        self.assertTrue(dream["fictional"])
        self.assertIn("不是实际发生的共同经历", dream["note"])

    async def test_cooldown_excludes_dream_and_softly_demotes_ordinary_memory(self):
        for kind in ("memory", "dream"):
            with self.subTest(kind=kind):
                metadata = {"memory_type": kind, "weight": .5, **(
                    {"title": "雨燕"} if kind == "dream" else {"mood": "calm"}
                )}
                older = self.storage.create_memory(
                    f"雨燕 {kind} 甲", metadata=metadata,
                )
                fresh = self.storage.create_memory(
                    f"雨燕 {kind} 乙", metadata=metadata,
                )
                self.storage.record_memory_surfaces(102, [fresh["id"]])
                result = await MemoryRecall(self.storage).recall("main", f"雨燕 {kind}", [])
                ids = [int(item["source_id"]) for item in result if item["selection_status"] == "selected"]
                if kind == "dream":
                    self.assertNotIn(fresh["id"], ids)
                    self.assertIn(older["id"], ids)
                    self.assertLessEqual(self.storage.read_memory(fresh["id"])["weight"], .5)
                    self.assertIn(fresh["id"], [row["id"] for row in self.continuity.search_memories("雨燕")])
                    with self.storage._database() as db:
                        db.execute("UPDATE long_term_memories SET last_surfaced_at=datetime('now','-6 hours','-1 minute') WHERE id=?", (fresh["id"],))
                    result = await MemoryRecall(self.storage).recall("main", f"雨燕 {kind}", [])
                    self.assertIn(fresh["id"], [int(item["source_id"]) for item in result if item["selection_status"] == "selected"])
                    result = await MemoryRecall(self.storage).recall("main", "无关话题", [f"雨燕 {kind}"])
                    self.assertNotIn(fresh["id"], [int(item["source_id"]) for item in result if item["selection_status"] == "selected"])
                else:
                    self.assertIn(fresh["id"], ids)
                    self.assertLess(ids.index(older["id"]), ids.index(fresh["id"]))

    async def test_optional_reranker_sees_beyond_injection_limit_and_falls_back(self):
        records = [
            self.continuity.create_memory(f"远足路线第{i}段，标志物是不同编号 {i}")
            for i in range(8)
        ]
        route = {"provider": "openai_compatible", "profile_id": "fixture", "model": "rank"}
        calls = []
        fail = False

        async def model(config, task, payload, _timeout):
            calls.append((config, task, payload))
            if fail:
                raise RuntimeError("provider error")
            self.assertEqual(len(payload["documents"]), 8)
            return {"results": [
                {"index": i, "relevance_score": .99 if text == records[-1]["content"] else .2}
                for i, text in enumerate(payload["documents"])
            ]}

        recall = MemoryRecall(self.storage, model=model)
        baseline = await recall.recall("main", "远足路线", ["聊聊上周的安排"])
        self.assertEqual(calls, [])
        selected = lambda result: [int(item["source_id"]) for item in result if item["selection_status"] == "selected"]
        self.assertEqual(len(selected(baseline)), 5)
        self.storage.set_memory_recall_settings({**self.options, "reranker": route})
        result = await recall.recall("main", "远足路线", ["聊聊上周的安排"])
        self.assertEqual(selected(result), [records[-1]["id"]])
        self.assertEqual(calls[0][:2], (route, "rerank"))
        self.assertIn("远足路线", calls[0][2]["query"])
        fail = True
        result = await recall.recall("main", "远足路线", ["聊聊上周的安排"])
        self.assertEqual(selected(result), selected(baseline))
        self.assertIn("重排失败", result[0]["last_error"])

    async def test_classification_layers_and_breath_share_archive_state(self):
        message = self.storage.save_message("main", "sienna", "codex", "user", "琥珀灯塔", [])
        base = {"content": "琥珀灯塔的手记", "source_ids": [message["id"]]}
        experience = {**base, "metadata": {"memory_type": "memory", "mood": "calm"}}
        knowledge = {**base, "metadata": {"memory_type": "knowledge", "title": "灯塔"}}
        normal, duplicate, fact = self.storage.write_rock_records([experience, experience, knowledge])
        self.assertEqual(normal["id"], duplicate["id"])
        self.assertNotEqual(normal["id"], fact["id"])
        self.assertEqual(len(self.storage.memory_sources(normal["id"])), 1)
        for days, layer in ((1, "active"), (10, "faded"), (45, "sleeping")):
            old = datetime.now(timezone.utc) - timedelta(days=days)
            with self.storage._database() as db:
                db.execute("UPDATE long_term_memories SET created_at=? WHERE id=?", (old.isoformat(), normal["id"]))
            rows = self.storage.browse_memories("", 2**63-1, 10, "memory", layer)
            self.assertEqual([(row["id"], row["layer"]) for row in rows], [(normal["id"], layer)])

        self.storage.set_memory_management(normal["id"], pinned=True, archived=True)
        archived = self.storage.browse_memories("", 2**63-1, 10, "memory", "archived")
        self.assertEqual([row["id"] for row in archived], [normal["id"]])
        result = await MemoryRecall(self.storage).recall("main", "琥珀灯塔的手记", [])
        self.assertEqual([row["source_id"] for row in result if row["selection_status"] == "selected"],
                         [str(fact["id"])])

    async def test_relative_threshold_uses_all_valid_scores_and_preserves_lexical_matches(self):
        texts = ["远方潮汐", "北岸灯塔的旧照片", "翠绿山谷", "红瓦街道", "陶瓷摆件"]
        scores = [.95, .82, .8, .79, .3]
        records = [self.continuity.create_memory(text) for text in texts]
        self.storage.save_memory_vectors("fixture", [(row["id"], row["updated_at"], row["content"], [score, sqrt(1-score**2)])
                                                       for row, score in zip(records, scores)], 0)
        invalid = self.continuity.create_memory("不匹配维度的向量")
        self.storage.save_memory_vectors("fixture", [(invalid["id"], invalid["updated_at"], invalid["content"], [1, 0, 0])], 0)
        calls = []

        async def model(_route, task, payload, _timeout):
            calls.append((task, payload["input"]))
            return {"data": [{"index": 0, "embedding": [1, 0]}]}

        options = {**self.options, "embedding": {"model": "embed"}, "relative_enabled": True, "relative_margin": .05}
        self.storage.set_memory_recall_settings(options)
        recall = MemoryRecall(self.storage, model=model, index_key=lambda _: "fixture")
        result = await recall.test_recall("main", "北岸灯塔")
        self.assertEqual(result["semantic"]["median_similarity"], .8)
        self.assertAlmostEqual(result["semantic"]["effective_threshold"], .85)
        self.assertEqual(result["semantic"]["relative_filtered"], 3)
        self.assertEqual({row["id"] for row in result["items"]}, {records[0]["id"], records[1]["id"]})
        self.storage.set_memory_recall_settings({**options, "relative_enabled": False})
        old = await recall.test_recall("main", "北岸灯塔")
        self.assertEqual(old["semantic"]["effective_threshold"], .65)
        self.assertEqual({row["id"] for row in old["items"]}, {row["id"] for row in records[:4]})
        self.assertEqual(calls, [("embeddings", ["北岸灯塔"])] * 2)

    async def test_long_memory_incremental_segments_keep_old_vector_and_aggregate_by_memory(self):
        from server.memory_segments import memory_segments

        content = "# 第一节\n" + "海浪拍打石岸，白色的泡沫在沙滩上散开。" * 15 + "\n\n# 第二节\n" + "树林深处有一条小路，鸟鸣回荡在枝叶之间。" * 16 + "\n\n# 第三节\n" + "青铜罗盘藏在木箱里，指针缓缓转动。" * 35
        long = self.storage.create_memory(content, metadata={"memory_type": "dream", "title": "远行"})
        short = [self.continuity.create_memory(text) for text in ("街道风景", "白色云朵")]
        entries = [(row["id"], row["updated_at"], row["content"], [score, sqrt(1-score**2)])
                   for row, score in zip([long, *short], [.95, .8, .79])]
        self.storage.save_memory_vectors("fixture", entries, 0)
        options = {**self.options, "embedding": {"model": "embed"}, "relative_enabled": True, "relative_margin": .05}
        self.storage.set_memory_recall_settings(options)
        batches = []

        async def model(_route, _task, payload, _timeout):
            batches.append(payload["input"])
            return {"data": [{"index": i, "embedding": [1, 0] if text == "方位" or "青铜罗盘" in text else [0, 1]}
                             for i, text in enumerate(payload["input"])]}

        recall = MemoryRecall(self.storage, model=model, index_key=lambda _: "fixture")
        initial = await recall.index_status()
        self.assertEqual(initial["indexed"], 3)
        self.assertEqual(initial["segments"], {"total": 1, "indexed": 0, "pending": 1, "old_available": 1})
        self.assertEqual(initial["status"], "pending")
        pending = await recall.index_listing("breath", 1, memory_filter="pending")
        self.assertEqual(pending["counts"], {"all": 3, "long": 1, "pending": 1})
        self.assertEqual([row["id"] for row in pending["items"]], [long["id"]])
        long_listing = await recall.index_listing("breath", 1, memory_filter="long")
        self.assertEqual([row["id"] for row in long_listing["items"]], [long["id"]])
        parts = memory_segments(content)
        self.assertGreater(len(parts), 2)
        self.assertTrue(all(end-start <= 400 for start,end in parts))
        first = self.storage.pending_memory_segments("fixture", 1)[0]
        self.storage.save_memory_segment_vectors("fixture", [(first, [0, 1])], 0)
        old = await recall.test_recall("main", "方位")
        self.assertEqual(old["items"][0]["id"], long["id"])
        self.assertIsNone(old["items"][0]["segment"])
        self.assertEqual((await recall.index_status())["segments"]["old_available"], 1)
        batches.clear()
        self.assertEqual(await recall.refresh_index(), len(parts)-1)
        self.assertEqual(len(batches), 1)
        self.assertNotIn(first["content"], batches[0])
        self.assertFalse(any(row["content"] in batches[0] for row in short))
        self.assertEqual(await recall.refresh_index(), 0)
        done = await recall.index_status()
        self.assertEqual(done["segments"], {"total": 1, "indexed": 1, "pending": 0, "old_available": 0})
        self.assertEqual(done["progress"], {"completed": 1, "total": 1, "active": False})
        self.assertEqual((await recall.index_listing("breath", 1, memory_filter="pending"))["total"], 0)
        result = await recall.test_recall("main", "方位")
        self.assertAlmostEqual(result["semantic"]["median_similarity"], .8)
        self.assertEqual(result["semantic"]["relative_filtered"], 2)
        selected, = result["items"]
        self.assertEqual(selected["id"], long["id"])
        self.assertIn("青铜罗盘", selected["segment"]["content"])
        self.assertGreater(len(selected["segment"]["matched_parts"]), 1)
        recalled = await recall.recall("main", "方位", [])
        item, = [row for row in recalled if row["selection_status"] == "selected"]
        injected = json.loads(item["injected_text"])
        self.assertEqual(injected["memory_id"], long["id"])
        self.assertTrue(injected["fictional"])
        self.assertIn("青铜罗盘", injected["content"])
        self.assertNotIn("海浪拍打", injected["content"])
        self.assertEqual(item["original_text"], content)
        self.assertEqual(self.storage.read_memory(long["id"])["content"], content)
        listing = await recall.index_listing("breath", 1)
        long_item = next(row for row in listing["items"] if row["id"] == long["id"])
        self.assertEqual(len(long_item["segments"]), len(parts))
        self.assertTrue(all(part["status"] == "indexed" for part in long_item["segments"]))
        with self.storage._database() as db:
            db.execute("UPDATE long_term_memories SET pinned=1, updated_at=? WHERE id=?", ("2026-12-19T00:00:00Z", long["id"]))
        self.assertEqual((await recall.index_status())["segments"]["indexed"], 1)
        self.storage.set_memory_management(long["id"], archived=True)
        self.assertFalse(any(row["id"] == long["id"] for row in (await recall.test_recall("main", "方位"))["items"]))
        self.assertEqual((await recall.index_status())["segments"]["indexed"], 1)
        self.storage.set_memory_management(long["id"], archived=False)
        self.continuity.update_memory(long["id"], content + "附记。")
        self.storage.save_memory_segment_vectors("fixture", [(first, [0, 1])], 0)
        self.assertEqual((await recall.index_status())["segments"]["indexed"], 0)
        pending = self.storage.pending_memory_segments("fixture", 1)[0]
        self.assertEqual(pending["part"], 0)
        self.storage.reset_memory_index()
        self.storage.save_memory_segment_vectors("fixture", [(pending, [1, 0])], 0)
        with self.storage._database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM memory_segment_vectors").fetchone()[0], 0)
        self.assertEqual(self.storage.pending_memory_segments("fixture:1", 1)[0]["part"], 0)
        self.continuity.delete_memory(long["id"])
        self.assertEqual((await recall.index_status())["segments"]["total"], 0)

    async def test_vector_cache_tracks_edits_and_deletion(self):
        first = self.continuity.create_memory("海边信标")
        seen = []

        async def model(route, task, payload, timeout):
            seen.append((task, payload))
            if task == "embeddings":
                return {"data": [{"index": i, "embedding": [1.0, 0.0]}
                                 for i, _ in enumerate(payload["input"])]}
            return {"results": [{"index": 0, "relevance_score": .95}]}

        options = {
            **self.options,
            "embedding": {"provider": "openai_compatible", "profile_id": "fixture", "model": "embed"},
        }
        self.storage.set_memory_recall_settings(options)
        recall = MemoryRecall(self.storage, model=model, index_key=lambda route: "fixture")
        missing = await recall.recall("main", "导航", [])
        self.assertEqual(seen[0][1]["input"], ["导航"])
        self.assertEqual(missing[0]["retrieval_status"], "empty")
        self.assertEqual(await recall.refresh_index(), 1)
        self.assertIn("海边信标", seen[-1][1]["input"])
        seen.clear()
        result = await recall.recall("reading-book", "导航", [])
        self.assertEqual(result[-1]["source_id"], str(first["id"]))
        self.assertEqual(seen[0][1]["input"], ["导航"])
        self.continuity.update_memory(first["id"], "沿岸灯标")
        seen.clear()
        await recall.recall("main", "导航", [])
        self.assertEqual(seen[0][1]["input"], ["导航"])
        self.assertEqual(await recall.refresh_index(), 1)
        self.assertIn("沿岸灯标", seen[-1][1]["input"])
        self.assertTrue(self.continuity.delete_memory(first["id"]))
        seen.clear()
        await recall.recall("main", "导航", [])
        self.assertEqual(seen, [])

    async def test_rerank_deduplicates_and_filters_with_scope_and_budget(self):
        source = self.storage.save_message("main", "sienna", "codex", "user", "北岸灯塔的蓝色门", [])
        first = self.continuity.create_memory("北岸灯塔有蓝色门。", source_message_id=source["id"])
        preferred = self.continuity.create_memory("北岸灯塔在冬天开放。" * 100, source_message_id=source["id"])
        self.continuity.create_memory("北岸灯塔有蓝色门。", source_message_id=source["id"])
        self.continuity.create_memory("北岸灯塔有绿色门。")
        self.storage.set_memory_recall_settings({
            **self.options, "scope": "conversation", "token_budget": 128,
            "reranker": {"provider": "openai_compatible", "profile_id": "", "model": "rank"},
        })

        async def model(_route, task, payload, _timeout):
            self.assertEqual(task, "rerank")
            self.assertEqual(len(payload["documents"]), 2)
            return {"results": [
                {"index": i, "relevance_score": .95 if "冬天" in text else .2}
                for i, text in enumerate(payload["documents"])
            ]}

        recall = MemoryRecall(self.storage, model=model)
        items = await recall.recall("main", "北岸灯塔", ["我们聊过冬天开放时间"])
        self.assertEqual(items[0]["last_error"], "")
        selected = [item for item in items if item["selection_status"] == "selected"]
        self.assertEqual([item["source_id"] for item in selected], [str(preferred["id"])])
        self.assertTrue(selected[0]["was_truncated"])
        self.assertLessEqual(estimate_text_tokens(selected[0]["injected_text"]) + 32, 128)
        self.assertEqual(self.continuity.read_memory_source(first["id"])["text"], "北岸灯塔的蓝色门")

    async def test_vector_failure_records_literal_injection_and_keeps_it_out_of_history(self):
        record = self.continuity.create_memory("北岸琥珀灯塔的门朝向大海")
        query = self.storage.save_message("main", "sienna", "codex", "user", "北岸琥珀灯塔", [])
        self.storage.set_memory_recall_settings({
            **self.options,
            "embedding": {"provider": "openai_compatible", "profile_id": "fixture", "model": "embed"},
        })

        async def model(*_):
            raise RuntimeError("private provider error")

        recall = MemoryRecall(self.storage, model=model, index_key=lambda _: "fixture")
        continuity = SpaceContinuity(self.storage, ReadingLibrary(self.storage.path), memory_recall=recall)
        projection = await continuity.prepare_context(
            "main", query["id"], {},
            normalize_messages=lambda _c, _id, rows: rows,
            summarize=None,
        )
        items = context_items(projection)
        selected = next(item for item in items if item["selection_status"] == "selected")
        self.assertEqual(selected["source_id"], str(record["id"]))
        self.assertIn(selected["injected_text"], serialize_reference_context(projection))
        self.assertEqual(projection.history, ())
        self.assertIsNone(projection.capsule)

        observation = MemoryObservability(self.storage)
        event_id = observation.begin("main", query["id"], "codex", "native_local")
        observation.context_prepared(event_id, items)
        observation.submission_attempted(event_id)
        observation.finish(event_id, "succeeded")
        detail = observation.injection_detail(event_id)
        diagnostic, = (item for item in detail["items"] if item["classification"] == "native_memory_recall")
        self.assertIsInstance(diagnostic["retrieval_ms"], int)
        self.assertEqual(diagnostic["retrieval_status"], "partial")
        self.assertEqual(diagnostic["error"], "向量失败：RuntimeError")
        self.assertEqual(json.loads(diagnostic["original_text"])["errors"], [{"stage": "api", "type": "RuntimeError"}])
        self.assertFalse(diagnostic["injected_text"])
        self.assertEqual(detail["actual_injected_count"], 1)
        recorded_memory, = (
            item for item in detail["items"]
            if item["classification"] == "native_long_term_memory"
            and item["source_id"] == str(record["id"])
            and item["selection_status"] == "selected"
        )
        self.assertEqual(recorded_memory["injected_text"], selected["injected_text"])
        self.assertEqual(recorded_memory["injection_status"], "provider_returned")

    async def test_timeout_keeps_keyword_recall(self):
        self.continuity.create_memory("北岸琥珀灯塔")
        self.storage.set_memory_recall_settings({
            **self.options, "timeout_ms": 3000,
            "embedding": {"provider": "openai_compatible", "profile_id": "fixture", "model": "embed"},
        })

        async def model(*_):
            # Trigger a provider timeout independently of local SQLite latency.
            async with asyncio.timeout(0):
                await asyncio.Future()

        recall = MemoryRecall(self.storage, model=model, index_key=lambda route: "fixture")
        result = await recall.recall("main", "北岸琥珀灯塔", [])
        self.assertTrue(any(item["selection_status"] == "selected" for item in result), result[0])
        self.assertIn("向量超时", result[0]["last_error"])

    async def test_chat_vector_circuit_falls_back_and_allows_one_recovery_probe(self):
        self.continuity.create_memory("北岸琥珀灯塔")
        self.storage.set_memory_recall_settings({
            **self.options, "timeout_ms": 8000,
            "embedding": {"provider": "openai_compatible", "profile_id": "fixture", "model": "embed"},
        })
        started, release = asyncio.Event(), asyncio.Event()
        calls = []

        async def model(_route, _task, payload, timeout):
            calls.append(timeout)
            if len(calls) <= 3:
                raise IncompleteRead(b"", 10)
            if len(calls) == 4:
                started.set()
                await release.wait()
            return {"data": [{"index": i, "embedding": [1., 0.]} for i in range(len(payload["input"]))]}

        recall = MemoryRecall(self.storage, model=model, index_key=lambda _: "fixture")
        for _ in range(3):
            result = await recall.recall("main", "北岸琥珀灯塔", [])
            self.assertIn("IncompleteRead", result[0]["last_error"])
        result = await recall.recall("other", "北岸琥珀灯塔", [])
        self.assertIn("向量连接冷却中", result[0]["last_error"])
        self.assertTrue(any(item["selection_status"] == "selected" for item in result))
        self.assertEqual(len(calls), 3)
        for timeout in calls:
            self.assertGreater(timeout, 0)
            # Deadline subtraction can round slightly above 7.1 on Windows.
            self.assertLessEqual(round(timeout, 6), 7.1)

        circuit = recall._chat_vector_circuits["fixture"]
        circuit.retry_at = asyncio.get_running_loop().time() - 1
        probe = asyncio.create_task(recall.recall("main", "北岸琥珀灯塔", []))
        try:
            await asyncio.wait_for(started.wait(), 2)
            result = await recall.recall("other", "北岸琥珀灯塔", [])
            self.assertIn("向量连接冷却中", result[0]["last_error"])
            self.assertEqual(len(calls), 4)
        finally:
            release.set()
        self.assertEqual((await probe)[0]["last_error"], "")
        self.assertEqual((await recall.recall("main", "北岸琥珀灯塔", []))[0]["last_error"], "")
        self.assertEqual(len(calls), 5)

    async def test_rebuild_invalidates_inflight_vectors_and_reports_pending(self):
        record = self.continuity.create_memory("海边信标")
        self.storage.set_memory_recall_settings({
            **self.options, "embedding": {"provider": "openai_compatible", "profile_id": "fixture", "model": "embed"},
        })
        started, release = asyncio.Event(), asyncio.Event()

        async def model(*_):
            started.set()
            await release.wait()
            return {"data": [{"index": 0, "embedding": [1, 0]}]}

        recall = MemoryRecall(self.storage, model=model, index_key=lambda _: "fixture")
        running = asyncio.create_task(recall.refresh_index())
        await started.wait()
        self.assertEqual((await recall.index_status())["status"], "running")
        await recall.rebuild_index()
        release.set()
        await running
        self.assertIsNotNone(self.storage.read_memory(record["id"]))
        self.assertEqual((await recall.index_status())["pending"], 1)
        await recall.refresh_index()
        status = await recall.index_status()
        self.assertEqual((status["status"], status["indexed"], status["pending"]), ("ready", 1, 0))

    async def test_index_reports_failure_and_clears_it_on_success(self):
        self.continuity.create_memory("索引原文")
        self.storage.set_memory_recall_settings({
            **self.options, "embedding": {"provider": "openai_compatible", "profile_id": "fixture", "model": "embed"},
        })
        failing = True

        async def model(*_):
            if failing:
                raise RuntimeError("provider private detail")
            return {"data": [{"index": 0, "embedding": [1, 0]}]}

        recall = MemoryRecall(self.storage, model=model, index_key=lambda _: "fixture")
        with self.assertRaises(RuntimeError):
            await recall.refresh_index()
        status = await recall.index_status()
        self.assertEqual((status["status"], status["pending"]), ("failed", 1))
        self.assertNotIn("private detail", status["error"])
        failing = False
        recall.retry_index()
        await recall.refresh_index()
        self.assertEqual((await recall.index_status())["status"], "ready")

    async def test_transient_index_failures_back_off_and_retry_only_missing_vectors(self):
        for index in range(16):
            self.continuity.create_memory(f"待建索引的独立记录 {index}")
        self.storage.set_memory_recall_settings({**self.options, "embedding": {"model": "embed"}})
        batches = []

        async def model(_route, _task, payload, _timeout):
            texts = payload["input"]
            batches.append(texts)
            if len(batches) == 2:
                raise IncompleteRead(b"partial")
            if len(batches) == 3:
                raise URLError(TimeoutError())
            return {"data": [{"index": index, "embedding": [1, 0]} for index in range(len(texts))]}

        recall = MemoryRecall(self.storage, model=model, index_key=lambda _: "fixture")
        self.assertEqual(await recall.refresh_index(), 12)
        self.assertEqual(await recall.refresh_index(), 0)
        status = await recall.index_status()
        self.assertEqual((status["status"], status["indexed"], status["pending"]), ("waiting_retry", 12, 4))
        self.assertIn("IncompleteRead", status["error"])
        self.assertEqual(status["progress"], {"completed": 12, "total": 16, "active": False})
        self.assertEqual(await recall.refresh_index(), 0)
        self.assertEqual(len(batches), 2)
        at = datetime.fromisoformat(status["retry_at"])
        with patch("server.memory_recall.datetime", wraps=datetime) as clock:
            clock.now.return_value = at
            self.assertEqual(await recall.refresh_index(), 0)
            status = await recall.index_status()
        self.assertIn("TimeoutError", status["error"])
        self.assertEqual(datetime.fromisoformat(status["retry_at"]), at + timedelta(seconds=30))
        recall.retry_index()
        self.assertEqual(await recall.refresh_index(), 1)
        self.assertTrue(set(batches[0]).isdisjoint(set(text for batch in batches[1:] for text in batch)))
        self.assertEqual([len(batch) for batch in batches], [12, 4, 1, 1])
        resumed = await recall.index_status()
        self.assertEqual(resumed["indexed"], 13)
        self.assertEqual(resumed["progress"], {"completed": 13, "total": 16, "active": True})

    async def test_index_lists_six_breath_items_and_groups_history_before_segments(self):
        self.storage.set_memory_recall_settings({**self.options, "embedding": {"model": "embed"}})
        recall = MemoryRecall(self.storage, index_key=lambda _: "fixture")
        for index in range(7):
            record = self.continuity.create_memory(f"北岸灯塔索引条目 {index}")
            if index == 0:
                self.storage.save_memory_vectors("fixture", [(record["id"], record["updated_at"], record["content"], [1, 0])], 0)
        first = await recall.index_listing("breath", 1, query="灯塔")
        second = await recall.index_listing("breath", 2, query="灯塔")
        self.assertEqual((first["pages"], len(first["items"]), len(second["items"])), (2, 6, 1))
        indexed = await recall.index_listing("breath", 1, status="indexed")
        row, = indexed["items"]
        self.assertEqual((row["status"], row["dimensions"]), ("indexed", 2))
        self.assertNotIn("vector", row)
        for room in ("one", "two"):
            self.storage.bind_conversation(room, "codex", "codex")
            user = self.storage.save_message(room, "sienna", "codex", "user", "今天去灯塔。", [])
            reply = self.storage.save_message(room, "lucien", "codex", "assistant", "灯塔里有蓝门。", [],
                                              reply_to_message_id=user["id"], reply_status="succeeded")
        self.storage.refresh_history_segments()
        groups = await recall.index_listing("history", 1)
        self.assertEqual({row["id"] for row in groups["items"]}, {"one", "two"})
        history = await recall.index_listing("history", 1, conversation_id="two")
        segment, = history["items"]
        self.assertIn("灯塔里有蓝门", segment["content"])
        self.assertEqual(segment["reply_ids"], [reply["id"]])
        self.assertNotIn("vector", segment)

    async def test_manual_recall_returns_real_scores_and_selection_without_writes(self):
        rank_one = self.continuity.create_memory("北岸灯塔挂牌开放。")
        rank_two = self.continuity.create_memory("北岸灯塔旁能看到鲸鱼。")
        route = {"model": "fixture"}
        self.storage.set_memory_recall_settings({**self.options, "embedding": route, "reranker": route})
        self.storage.record_memory_surfaces(123, [rank_one["id"]])
        reading = ReadingLibrary(self.storage.path)
        reading.initialize()
        user = self.storage.save_message("other", "sienna", "codex", "user", "北岸灯塔旁能看到鲸鱼。", [])
        reply = self.storage.save_message("other", "lucien", "codex", "assistant", "我们去北岸灯塔看鲸鱼。", [],
                                          reply_to_message_id=user["id"], reply_status="succeeded")

        async def model(_route, task, payload, _timeout):
            if task == "embeddings":
                return {"data": [{"index": index, "embedding": [1, 0]} for index in range(len(payload["input"]))]}
            return {"results": [{"index": index, "relevance_score": .92 if "鲸鱼" in text else .2}
                                for index, text in enumerate(payload["documents"])]}

        recall = MemoryRecall(self.storage, model=model, index_key=lambda _: "fixture")
        history = self.storage.pending_history_vectors("fixture", 12)
        self.storage.save_history_vectors("fixture", [(entry, [1, 0]) for entry in history], 0)
        self.storage.save_memory_vectors("fixture", [(row["id"], row["updated_at"], row["content"], [1, 0])
                                                      for row in (rank_one, rank_two)], 0)
        from server.main import RecallTestRequest, test_memory_recall

        def snapshot():
            with self.storage._database() as db:
                return list(db.iterdump())

        before = snapshot()
        with patch("server.main.memory_recall", recall), patch("server.main.space_continuity", SpaceContinuity(self.storage, reading)):
            result = await test_memory_recall(RecallTestRequest(query="北岸灯塔"))
        items = {item["id"]: item for item in result["items"]}
        self.assertEqual((items[rank_two["id"]]["rerank_score"], items[rank_two["id"]]["selected_rank"]), (.92, 1))
        self.assertEqual((items[rank_one["id"]]["vector_similarity"], items[rank_one["id"]]["selected_rank"]), (1, None))
        source = next(item for item in result["history"] if item["source_id"] == str(reply["id"]))
        self.assertEqual(source["vector_similarity"], 1)
        self.assertIsNotNone(source["selected_rank"])
        self.assertEqual(snapshot(), before)
