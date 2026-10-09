"""Run against the actual OB runtime, with a temporary vault and no network."""
import asyncio
import copy
import logging
import tempfile
import unittest
import json

from bucket_manager import BucketManager
from errors import ToolInputError
from ombrebrain.storage.source_store import SourceStore
from tools import _runtime as rt
from tools.diary import dispatch
from tools._common import merge_or_create


class DiaryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        rt.config = {"buckets_dir": self.tmp.name}
        rt.bucket_mgr = BucketManager(rt.config)
        rt.source_store = SourceStore(self.tmp.name)
        rt.logger = logging.getLogger("diary-test")
        self.source = "message_id=1 role=user 2026-10-10\n原话一\nmessage_id=2 role=assistant 2026-10-10\n原话二"
        self.item = {"content": "2026-10-10，我们约定保存双方原话。", "title": "约定",
                     "tags": ["约定"], "domain": ["关系"], "importance": 5,
                     "meaning": "我说了原话二。", "why_remembered": "明确约定",
                     "source_message_ids": [1, 2], "source_ranges": [[1, 4]],
                     "quotes": [{"text": "原话一", "speaker": "Sienna", "message_id": 1},
                                {"text": "原话二", "speaker": "Lucien", "message_id": 2}]}

    def tearDown(self):
        self.tmp.cleanup()

    async def write(self, items=None, source=None):
        return json.loads(await dispatch(source or self.source, "main", "policy", items or [self.item]))

    async def test_exact_retry_and_parallel_calls_create_one_bucket(self):
        results = await asyncio.gather(*(self.write() for _ in range(4)))
        self.assertEqual(sum(r["items"][0]["action"] == "created" for r in results), 1)
        self.assertEqual(len({r["items"][0]["bucket_id"] for r in results}), 1)
        self.assertEqual(len(await rt.bucket_mgr.list_all()), 1)
        # A new store instance represents a process restart; no in-memory ledger dependency.
        rt.bucket_mgr = BucketManager(rt.config)
        self.assertEqual((await self.write())["items"][0]["action"], "duplicate")

    async def test_changes_to_event_quotes_meaning_or_evidence_create_separate_entries(self):
        first = (await self.write())["items"][0]["bucket_id"]
        before = copy.deepcopy(await rt.bucket_mgr.get(first))
        for key, value in (("content", self.item["content"] + "后来有了新细节。"),
                           ("meaning", "新的情感细节"), ("title", "另一日约定"),
                           ("quotes", self.item["quotes"][:1])):
            item = copy.deepcopy(self.item)
            item[key] = value
            result = await self.write([item])
            self.assertNotEqual(result["items"][0]["bucket_id"], first)
            self.assertEqual(result["items"][0]["action"], "created")
        result = await self.write(source=self.source.replace("2026-10-10", "2026-10-11"))
        self.assertNotEqual(result["items"][0]["bucket_id"], first)
        self.assertEqual(await rt.bucket_mgr.get(first), before)

    async def test_invalid_batch_is_rejected_before_any_bucket_is_created(self):
        for change in ({"source_ranges": [[1, 99]]}, {"quotes": self.item["quotes"] * 2},
                       {"content": "illegal\x00text"}, {"meaning": "x" * 2001}):
            bad = dict(self.item, **change)
            with self.assertRaises(ToolInputError):
                await self.write([self.item, bad])
            self.assertEqual(await rt.bucket_mgr.list_all(), [])

    async def test_edited_or_archived_target_is_never_overwritten(self):
        bucket_id = (await self.write())["items"][0]["bucket_id"]
        await rt.bucket_mgr.update(bucket_id, content="人工改过的日记")
        with self.assertRaises(ToolInputError):
            await self.write()
        self.assertEqual((await rt.bucket_mgr.get(bucket_id))["content"], "人工改过的日记")

    async def test_archived_target_is_not_resurrected(self):
        bucket_id = (await self.write())["items"][0]["bucket_id"]
        await rt.bucket_mgr.delete(bucket_id)
        with self.assertRaises(ToolInputError):
            await self.write()
        self.assertIsNone(await rt.bucket_mgr.get(bucket_id))

    async def test_ordinary_hold_cannot_merge_into_a_diary(self):
        bucket_id = (await self.write())["items"][0]["bucket_id"]
        before = copy.deepcopy(await rt.bucket_mgr.get(bucket_id))
        created, merged, _warning = await merge_or_create(
            content=self.item["content"], tags=[], domain=["关系"], importance=5,
            valence=0.5, arousal=0.3, source_tool="hold", raw_merge=True,
        )
        self.assertFalse(merged)
        self.assertNotEqual(created, bucket_id)
        self.assertEqual(await rt.bucket_mgr.get(bucket_id), before)

    async def test_supported_title_and_both_voices_round_trip(self):
        item = dict(self.item, title="长标题" * 40)
        bucket_id = (await self.write([item]))["items"][0]["bucket_id"]
        bucket = await rt.bucket_mgr.get(bucket_id)
        self.assertEqual(bucket["metadata"]["title"], item["title"])
        self.assertEqual(bucket["metadata"]["quotes"], [
            {k: v for k, v in q.items() if k != "message_id"} for q in item["quotes"]
        ])
        self.assertEqual(bucket["content"], item["content"])

    async def test_partial_failure_replay_does_not_duplicate_saved_item(self):
        other = dict(self.item, content="另一条独立事件")
        original = rt.bucket_mgr.create
        calls = 0

        async def fail_second(**kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("synthetic disk failure")
            return await original(**kwargs)

        rt.bucket_mgr.create = fail_second
        with self.assertRaises(OSError):
            await self.write([self.item, other])
        rt.bucket_mgr.create = original
        results = (await self.write([self.item, other]))["items"]
        self.assertEqual([r["action"] for r in results], ["duplicate", "created"])
        self.assertEqual(len(await rt.bucket_mgr.list_all()), 2)


if __name__ == "__main__":
    unittest.main()
