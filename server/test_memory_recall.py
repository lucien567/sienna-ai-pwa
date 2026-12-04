import asyncio
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from server.context_projection import estimate_text_tokens
from server.memory_observability import MemoryObservability
from server.memory_recall import DEFAULT_RECALL_SETTINGS, MemoryRecall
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
        self.options = {**DEFAULT_RECALL_SETTINGS, "enabled": True}
        self.storage.set_memory_recall_settings(self.options)

    async def test_uses_recent_turns_for_follow_up_and_keeps_active_search_available(self):
        record = self.continuity.create_memory("北岸琥珀灯塔有一座蓝门")
        recall = MemoryRecall(self.storage)
        result = await recall.recall("main", "继续刚才的话题", ["北岸琥珀灯塔有一座蓝门"], follow_up=True)
        self.assertEqual([item["source_id"] for item in result if item["selection_status"] == "selected"],
                         [str(record["id"])])
        self.storage.record_memory_surfaces(101, [record["id"]])
        self.assertFalse(any(item["selection_status"] == "selected" for item in await recall.recall(
            "main", "继续刚才的话题", ["北岸琥珀灯塔有一座蓝门"], follow_up=True,
        )))
        self.assertEqual([row["id"] for row in self.continuity.search_memories("蓝门")], [record["id"]])
        other = await recall.recall("reading-book", "如何配置 SQLite", ["北岸琥珀灯塔有一座蓝门"])
        self.assertFalse(any(item["selection_status"] == "selected" for item in other))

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
            **self.options, "cooldown_seconds": 0,
            "embedding": {"provider": "openai_compatible", "profile_id": "fixture", "model": "embed"},
            "reranker": {"provider": "openai_compatible", "profile_id": "fixture", "model": "rank"},
        }
        self.storage.set_memory_recall_settings(options)
        recall = MemoryRecall(self.storage, model=model, index_key=lambda route: "fixture")
        await recall.recall("main", "导航", [])
        self.assertIn("海边信标", seen[0][1]["input"])
        seen.clear()
        result = await recall.recall("reading-book", "导航", [])
        self.assertEqual(result[-1]["source_id"], str(first["id"]))
        self.assertNotIn("海边信标", seen[0][1]["input"])
        self.continuity.update_memory(first["id"], "沿岸灯标")
        seen.clear()
        await recall.recall("main", "导航", [])
        self.assertIn("沿岸灯标", seen[0][1]["input"])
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

    async def test_unified_context_records_injection_and_keeps_it_out_of_history(self):
        record = self.continuity.create_memory("北岸琥珀灯塔的门朝向大海")
        query = self.storage.save_message("main", "sienna", "codex", "user", "北岸琥珀灯塔", [])
        continuity = SpaceContinuity(self.storage, ReadingLibrary(self.storage.path),
                                     memory_recall=MemoryRecall(self.storage))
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
        event_id = observation.begin("main", query["id"], "codex", "explicit_blocks")
        observation.context_prepared(event_id, items)
        observation.submission_attempted(event_id)
        detail = observation.injection_detail(event_id)
        self.assertIsInstance(detail["items"][0]["retrieval_ms"], int)
        recorded_memory, = (
            item for item in detail["items"]
            if item["classification"] == "native_long_term_memory"
            and item["source_id"] == str(record["id"])
            and item["selection_status"] == "selected"
        )
        self.assertEqual(recorded_memory["injected_text"], selected["injected_text"])

    async def test_timeout_keeps_keyword_recall(self):
        self.continuity.create_memory("北岸琥珀灯塔")
        self.storage.set_memory_recall_settings({
            **self.options, "timeout_ms": 600,
            "embedding": {"provider": "openai_compatible", "profile_id": "fixture", "model": "embed"},
        })

        async def model(*_):
            await asyncio.sleep(3)

        recall = MemoryRecall(self.storage, model=model, index_key=lambda route: "fixture")
        result = await recall.recall("main", "北岸琥珀灯塔", [])
        self.assertTrue(any(item["selection_status"] == "selected" for item in result))
        self.assertIn("向量超时", result[0]["last_error"])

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
        await recall.refresh_index()
        self.assertEqual((await recall.index_status())["status"], "ready")
