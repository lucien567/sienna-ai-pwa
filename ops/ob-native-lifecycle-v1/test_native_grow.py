"""Synthetic, network-free native grow test on the actual OB 3.6.14 runtime."""

import json
import logging
import tempfile
import unittest
from pathlib import Path

from bucket_manager import BucketManager
from errors import ToolInputError
from ombrebrain.storage.source_store import SourceStore
from tools import _runtime as rt
from tools.grow import dispatch
from tools.grow.retry_guard import reset_for_tests


SOURCE = (
    "[message_id=1 role=user at=2026-10-17T10:00:00Z]\n"
    "我今天画了蓝色纸船，想把它放在书桌旁。\n\n"
    "[message_id=2 role=assistant at=2026-10-17T10:01:00Z]\n"
    "我说可以给纸船留一个角落，后来我们又聊到窗边的光。"
)


class LocalDecay:
    async def ensure_started(self):
        return None


class LocalDigest:
    def __init__(self, items):
        self.items = items
        self.calls = 0
        self.api_available = True
        self.base_url = "https://api.deepseek.com"

    async def digest(self, _content):
        self.calls += 1
        return [dict(item) for item in self.items]

    def invalidate_cache(self, _content):
        return None

    async def judge_same_event(self, _old, _new):
        return {"same_event": False, "confidence": 0.0}


class NativeGrowTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        reset_for_tests()
        rt.config = {"buckets_dir": str(Path(self.temp.name) / "buckets")}
        rt.bucket_mgr = BucketManager(rt.config)
        rt.source_store = SourceStore(Path(self.temp.name) / "sources")
        rt.decay_engine = LocalDecay()
        rt.logger = logging.getLogger("native-grow-isolation")
        rt.dehydrator = LocalDigest([
            {"content": "我们聊了蓝色纸船放在书桌旁。", "name": "纸船", "tags": ["纸船"],
             "importance": 5, "domain": ["生活"], "valence": 0.5, "arousal": 0.3,
             "source_ranges": [[1, 2]]},
            {"content": "后来我们聊到窗边的光。", "name": "窗边", "tags": ["窗边"],
             "importance": 5, "domain": ["生活"], "valence": 0.5, "arousal": 0.3,
             "source_ranges": [[4, 5]]},
        ])

    def tearDown(self):
        self.temp.cleanup()

    async def test_verified_raw_source_is_preserved_and_native_digest_creates_items(self):
        old_id = await rt.bucket_mgr.create(
            content="我们聊了蓝色纸船放在书桌旁。", tags=["原日记"], importance=5,
            domain=["生活"], valence=0.5, arousal=0.3, name=None,
            bucket_type="dynamic", source_tool="sienna_diary",
        )
        old_before = await rt.bucket_mgr.get(old_id)
        receipt = json.loads(await dispatch(SOURCE, verified_source=True, machine_receipt=True,
                                            approved_dehydration_host="api.deepseek.com"))
        self.assertTrue(receipt["success"], receipt)
        self.assertEqual(receipt["tool"], "grow")
        self.assertEqual(len(receipt["items"]), 2)
        self.assertEqual(rt.source_store.read(receipt["source_ref"]), SOURCE)
        self.assertEqual((await rt.bucket_mgr.get(old_id))["content"], old_before["content"])
        self.assertEqual((await rt.bucket_mgr.get(old_id))["metadata"], old_before["metadata"])
        for item in receipt["items"]:
            bucket = await rt.bucket_mgr.get(item["bucket_id"])
            self.assertEqual(bucket["metadata"]["source_tool"], "grow")
            self.assertIn(receipt["source_ref"], str(bucket["metadata"]["source_refs"]))
        again = json.loads(await dispatch(SOURCE, verified_source=True, machine_receipt=True,
                                          approved_dehydration_host="api.deepseek.com"))
        self.assertTrue(again["duplicate_request"])
        self.assertEqual(again["batch_id"], receipt["batch_id"])
        self.assertEqual(rt.dehydrator.calls, 1)

    async def test_missing_source_range_prevents_any_bucket(self):
        rt.dehydrator.items[0]["source_ranges"] = []
        with self.assertRaises(ToolInputError):
            await dispatch(SOURCE, verified_source=True, machine_receipt=True,
                           approved_dehydration_host="api.deepseek.com")
        self.assertEqual(await rt.bucket_mgr.list_all(include_archive=False), [])

    async def test_unapproved_or_changed_provider_never_receives_source(self):
        for host in ("", "api.siliconflow.cn"):
            with self.assertRaises(ToolInputError):
                await dispatch(SOURCE, verified_source=True, machine_receipt=True,
                               approved_dehydration_host=host)
        self.assertEqual(rt.dehydrator.calls, 0)
        self.assertEqual(await rt.bucket_mgr.list_all(include_archive=False), [])

    async def test_source_store_failure_prevents_any_bucket(self):
        class BrokenStore:
            def put(self, _content):
                raise OSError("synthetic storage failure")
        rt.source_store = BrokenStore()
        with self.assertRaises(ToolInputError):
            await dispatch(SOURCE, verified_source=True, machine_receipt=True,
                           approved_dehydration_host="api.deepseek.com")
        self.assertEqual(await rt.bucket_mgr.list_all(include_archive=False), [])

    async def test_similar_but_distinct_event_is_not_merged(self):
        old_id = await rt.bucket_mgr.create(
            content="我们昨天画了纸船，后来放在窗边。", tags=["纸船"],
            importance=5, domain=["生活"], valence=0.5, arousal=0.3,
            name=None, bucket_type="dynamic", source_tool="grow",
        )
        old_before = await rt.bucket_mgr.get(old_id)
        async def high_similarity(_content, **_kwargs):
            return [{"id": old_id, "score": 99}]
        rt.bucket_mgr.search = high_similarity
        rt.dehydrator.items = rt.dehydrator.items[:1]
        receipt = json.loads(await dispatch(SOURCE, verified_source=True, machine_receipt=True,
                                            approved_dehydration_host="api.deepseek.com"))
        self.assertTrue(receipt["success"])
        self.assertNotEqual(receipt["items"][0]["bucket_id"], old_id)
        self.assertEqual((await rt.bucket_mgr.get(old_id))["content"], old_before["content"])


if __name__ == "__main__":
    unittest.main()
