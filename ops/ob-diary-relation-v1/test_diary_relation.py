"""Run MV2-03 against the actual OB 3.6.14 code with a temporary vault."""

import asyncio
import copy
import json
import logging
import math
import tempfile
import unittest
from unittest.mock import patch

import bucket_manager as bucket_module
from bucket_manager import BucketManager
from ombrebrain.storage.relation_store import normalize_relation_links
from ombrebrain.storage.source_store import SourceStore
from tools import _runtime as rt
from tools.diary import dispatch


class FakeLocalEmbedding:
    enabled = True

    def __init__(self):
        self.vectors = {}

    async def get_embedding(self, bucket_id):
        return self.vectors.get(bucket_id, [1.0, 0.0])

    @staticmethod
    def _cosine_similarity(left, right):
        denominator = math.sqrt(sum(v * v for v in left)) * math.sqrt(sum(v * v for v in right))
        return sum(a * b for a, b in zip(left, right)) / denominator if denominator else 0.0


class DiaryRelationTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        rt.config = {"buckets_dir": self.tmp.name}
        rt.bucket_mgr = BucketManager(rt.config)
        rt.source_store = SourceStore(self.tmp.name)
        rt.logger = logging.getLogger("diary-relation-test")
        rt.embedding_engine = FakeLocalEmbedding()
        self.source = "message_id=1 role=user 2026-10-10\n原话一\nmessage_id=2 role=assistant 2026-10-10\n原话二"
        self.base_item = {
            "content": "第一段独立日记，记录我们开始整理共同经历。",
            "title": "第一段经历",
            "tags": ["共同经历"],
            "domain": ["关系"],
            "importance": 5,
            "meaning": "我想保留这段经历。",
            "why_remembered": "它是一个完整事件",
            "source_message_ids": [1, 2],
            "source_ranges": [[1, 4]],
            "quotes": [
                {"text": "原话一", "speaker": "Sienna", "message_id": 1},
                {"text": "原话二", "speaker": "Lucien", "message_id": 2},
            ],
        }

    def tearDown(self):
        rt.embedding_engine = None
        self.tmp.cleanup()

    async def write(self, item, source=None):
        return json.loads(await dispatch(source or self.source, "main", "policy", [item]))

    async def create_target(self):
        result = await self.write(copy.deepcopy(self.base_item))
        return result["items"][0]["bucket_id"]

    async def test_related_diaries_link_both_ways_without_same_event_or_overwrite(self):
        target_id = await self.create_target()
        target_before = copy.deepcopy(await rt.bucket_mgr.get(target_id))
        item = copy.deepcopy(self.base_item)
        item["content"] = "第二段独立日记，后来我们继续整理另一段相关经历。"
        item["title"] = "第二段经历"
        item["relation_candidates"] = [target_id]

        result = await self.write(item)
        source_id = result["items"][0]["bucket_id"]
        self.assertEqual(result["items"][0]["relation"]["status"], "linked")
        source_bucket = await rt.bucket_mgr.get(source_id)
        target_bucket = await rt.bucket_mgr.get(target_id)
        source_links = source_bucket["metadata"]["relation_links"]
        target_links = target_bucket["metadata"]["relation_links"]
        self.assertEqual([(v["target_bucket_id"], v["type"]) for v in source_links], [(target_id, "related_to")])
        self.assertEqual([(v["target_bucket_id"], v["type"]) for v in target_links], [(source_id, "related_to")])
        self.assertNotIn("same_event", {v["type"] for v in source_links + target_links})
        self.assertNotIn("continuation_of", {v["type"] for v in source_links + target_links})

        target_after_without_relation = copy.deepcopy(target_bucket)
        target_after_without_relation["metadata"].pop("relation_links")
        self.assertEqual(target_after_without_relation, target_before)
        self.assertEqual(source_bucket["content"], item["content"])
        self.assertEqual(source_bucket["metadata"]["quotes"], [
            {key: value for key, value in quote.items() if key != "message_id"}
            for quote in item["quotes"]
        ])
        self.assertEqual(source_bucket["metadata"]["meaning"], [item["meaning"]])
        self.assertEqual(source_bucket["metadata"]["id"], source_id)
        self.assertEqual(source_bucket["metadata"]["grow_batch_id"], result["items"][0]["fingerprint"])

    async def test_insufficient_similarity_or_ineligible_target_creates_no_relation(self):
        target_id = await self.create_target()
        rt.embedding_engine.vectors[target_id] = [0.0, 1.0]
        item = copy.deepcopy(self.base_item)
        item["content"] = "相似措辞不足以证明两件事有关。"
        item["relation_candidates"] = [target_id]
        result = await self.write(item)
        source_id = result["items"][0]["bucket_id"]
        self.assertEqual(result["items"][0]["relation"]["status"], "none")
        self.assertNotIn("relation_links", (await rt.bucket_mgr.get(source_id))["metadata"])
        self.assertNotIn("relation_links", (await rt.bucket_mgr.get(target_id))["metadata"])

        ordinary_id = await rt.bucket_mgr.create(
            content="普通 OB 记忆", source_tool="hold", domain=["关系"], test_data=True,
        )
        other = copy.deepcopy(self.base_item)
        other["content"] = "新日记不能偷偷把普通桶当作日记关系目标。"
        other["relation_candidates"] = [ordinary_id]
        result = await self.write(other)
        self.assertEqual(result["items"][0]["relation"]["status"], "none")
        self.assertNotIn("relation_links", (await rt.bucket_mgr.get(ordinary_id))["metadata"])

    async def test_parallel_duplicate_and_restart_keep_one_relation(self):
        target_id = await self.create_target()
        item = copy.deepcopy(self.base_item)
        item["content"] = "并发重放仍只建立一条双向关系。"
        item["relation_candidates"] = [target_id]
        results = await asyncio.gather(*(self.write(copy.deepcopy(item)) for _ in range(4)))
        self.assertEqual(sum(v["items"][0]["action"] == "created" for v in results), 1)
        source_id = results[0]["items"][0]["bucket_id"]
        self.assertEqual(len((await rt.bucket_mgr.get(source_id))["metadata"]["relation_links"]), 1)
        self.assertEqual(len((await rt.bucket_mgr.get(target_id))["metadata"]["relation_links"]), 1)

        rt.bucket_mgr = BucketManager(rt.config)
        self.assertEqual(len((await rt.bucket_mgr.get(source_id))["metadata"]["relation_links"]), 1)
        replay = await self.write(copy.deepcopy(item))
        self.assertEqual(replay["items"][0]["action"], "duplicate")
        self.assertEqual(replay["items"][0]["relation"]["status"], "unchanged")
        self.assertEqual(len(await rt.bucket_mgr.list_all()), 2)

    async def test_full_relation_budget_does_not_drop_or_create_one_sided_links(self):
        target_id = await self.create_target()
        peer_ids = []
        for index in range(8):
            peer = copy.deepcopy(self.base_item)
            peer["content"] = f"关系额度占位日记 {index}。"
            peer_id = (await self.write(peer))["items"][0]["bucket_id"]
            peer_ids.append(peer_id)

            def add_manual_pair(left_post, right_post, current_peer=peer_id):
                left_links = normalize_relation_links(left_post.metadata.get("relation_links"))
                right_links = normalize_relation_links(right_post.metadata.get("relation_links"))
                left_post["relation_links"] = normalize_relation_links(left_links + [{
                    "target_bucket_id": current_peer,
                    "type": "related_to",
                    "label": "",
                    "status": "active",
                }])
                right_post["relation_links"] = normalize_relation_links(right_links + [{
                    "target_bucket_id": target_id,
                    "type": "related_to",
                    "label": "",
                    "status": "active",
                }])
                return True, True, True

            self.assertTrue(await rt.bucket_mgr.mutate_relation_pair(target_id, peer_id, add_manual_pair))
        target_before = copy.deepcopy(await rt.bucket_mgr.get(target_id))
        self.assertEqual(len(target_before["metadata"].get("relation_links", [])), 8)
        item = copy.deepcopy(self.base_item)
        item["content"] = "关系额度已满时不能挤掉旧关系或只写一侧。"
        item["relation_candidates"] = [target_id]

        result = await self.write(item)
        source_id = result["items"][0]["bucket_id"]
        self.assertEqual(
            result["items"][0]["relation"]["status"],
            "none",
            (target_before, await rt.bucket_mgr.get(target_id)),
        )
        self.assertNotIn("relation_links", (await rt.bucket_mgr.get(source_id))["metadata"])
        self.assertEqual(await rt.bucket_mgr.get(target_id), target_before)

    async def test_relation_failure_preserves_diary_and_exact_replay_repairs_link(self):
        target_id = await self.create_target()
        item = copy.deepcopy(self.base_item)
        item["content"] = "关系失败时这篇日记仍应成功保存。"
        item["relation_candidates"] = [target_id]
        original_write = bucket_module._atomic_write_text
        write_calls = 0

        def fail_second_relation_file(path, value):
            nonlocal write_calls
            write_calls += 1
            if write_calls == 2:
                raise OSError("synthetic second relation file failure")
            return original_write(path, value)

        with patch.object(bucket_module, "_atomic_write_text", fail_second_relation_file):
            result = await self.write(copy.deepcopy(item))
        source_id = result["items"][0]["bucket_id"]
        self.assertEqual(result["items"][0]["action"], "created")
        self.assertEqual(result["items"][0]["relation"]["status"], "failed")
        self.assertEqual(len(await rt.bucket_mgr.list_all()), 2)
        self.assertNotIn("relation_links", (await rt.bucket_mgr.get(source_id))["metadata"])
        self.assertNotIn("relation_links", (await rt.bucket_mgr.get(target_id))["metadata"])

        replay = await self.write(copy.deepcopy(item))
        self.assertEqual(replay["items"][0]["action"], "duplicate")
        self.assertEqual(replay["items"][0]["relation"]["status"], "linked")
        self.assertEqual(len(await rt.bucket_mgr.list_all()), 2)

    async def test_edited_or_archived_targets_are_not_overwritten_or_revived(self):
        edited_id = await self.create_target()
        await rt.bucket_mgr.update(edited_id, content="人工编辑后的目标正文")
        item = copy.deepcopy(self.base_item)
        item["content"] = "关联不能覆盖人工编辑。"
        item["relation_candidates"] = [edited_id]
        await self.write(item)
        self.assertEqual((await rt.bucket_mgr.get(edited_id))["content"], "人工编辑后的目标正文")

        archived_item = copy.deepcopy(self.base_item)
        archived_item["content"] = "将被归档的独立日记。"
        archived_id = (await self.write(archived_item))["items"][0]["bucket_id"]
        archived_before = copy.deepcopy(await rt.bucket_mgr.get(archived_id))
        await rt.bucket_mgr.delete(archived_id)
        another = copy.deepcopy(self.base_item)
        another["content"] = "不能通过关系把已归档日记复活。"
        another["relation_candidates"] = [archived_id]
        result = await self.write(another)
        self.assertEqual(result["items"][0]["relation"]["status"], "none")
        archived_after = await rt.bucket_mgr.get_including_archive(archived_id)
        self.assertIsNone(await rt.bucket_mgr.get(archived_id))
        self.assertEqual(archived_after["content"], archived_before["content"])
        self.assertNotIn("relation_links", archived_after["metadata"])

    async def test_relation_hints_do_not_change_fingerprint_or_core_write_validation(self):
        target_id = await self.create_target()
        item = copy.deepcopy(self.base_item)
        item["content"] = "候选 ID 不属于日记身份。"
        plain = await self.write(copy.deepcopy(item))
        hinted = copy.deepcopy(item)
        hinted["relation_candidates"] = [target_id, "bad-id", target_id]
        replay = await self.write(hinted)
        self.assertEqual(replay["items"][0]["action"], "duplicate")
        self.assertEqual(replay["items"][0]["bucket_id"], plain["items"][0]["bucket_id"])
        self.assertEqual(replay["items"][0]["fingerprint"], plain["items"][0]["fingerprint"])
        self.assertEqual(replay["items"][0]["relation"]["status"], "linked")


if __name__ == "__main__":
    unittest.main()
