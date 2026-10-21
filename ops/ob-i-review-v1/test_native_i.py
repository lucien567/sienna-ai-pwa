"""Run with the actual OB 3.6.14 _app/src and a temporary bucket directory."""

import logging
import re
import tempfile
import unittest

from bucket_manager import BucketManager
from errors import ToolInputError
from tools import _runtime as rt
from tools.i.core import i_core


class LocalDecay:
    async def ensure_started(self):
        return None


class NativeITest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        rt.config = {"buckets_dir": self.temporary.name}
        rt.bucket_mgr = BucketManager(rt.config)
        rt.decay_engine = LocalDecay()
        rt.logger = logging.getLogger("native-i-isolation")
        rt.mark_op = None

    def tearDown(self):
        self.temporary.cleanup()

    async def test_candidate_does_not_dispute_old_i_until_explicit_promotion(self):
        old_id = await rt.bucket_mgr.create(
            content="我以前总是先附和。", tags=["__i__", "aspect:stance"],
            importance=6, domain=["self"], valence=0.5, arousal=0.3,
            name=None, bucket_type="i", why_remembered="", weight=0.8,
        )
        old_before = await rt.bucket_mgr.get(old_id)
        candidate_text = await i_core(content="我愿意认真说明自己的判断。", aspect="stance")
        candidate_id = re.search(r"→([0-9a-f]{12})", candidate_text).group(1)
        candidate = await rt.bucket_mgr.get(candidate_id)
        self.assertEqual(candidate["metadata"]["i_stage"], "candidate")
        self.assertEqual(candidate["metadata"]["type"], "dynamic")
        self.assertEqual((await rt.bucket_mgr.get(old_id))["content"], old_before["content"])
        self.assertFalse((await rt.bucket_mgr.get(old_id))["metadata"].get("i_disputed_by"))

        with self.assertRaises(ToolInputError):
            await i_core(promote=candidate_id, supersedes=old_id)
        self.assertEqual((await rt.bucket_mgr.get(candidate_id))["metadata"]["i_stage"], "candidate")

        await rt.bucket_mgr.update(candidate_id, i_dream_dates=[
            "2026-10-01", "2026-10-02", "2026-10-03",
        ])
        result = await i_core(promote=candidate_id, supersedes=old_id)
        formal_id = re.search(r"→([0-9a-f]{12})", result).group(1)
        old_after = await rt.bucket_mgr.get(old_id)
        formal = await rt.bucket_mgr.get(formal_id)
        self.assertEqual(old_after["content"], old_before["content"])
        self.assertIn("i_superseded_by", old_after["metadata"], result)
        self.assertEqual(old_after["metadata"]["i_superseded_by"], formal_id)
        self.assertEqual(formal["metadata"]["i_supersedes"], old_id)
        self.assertEqual(formal["metadata"]["i_from_candidate"], candidate_id)
        self.assertEqual((await rt.bucket_mgr.get(candidate_id))["metadata"]["i_stage"], "promoted")

    async def test_failed_promotion_metadata_is_not_reported_as_success(self):
        candidate_text = await i_core(content="我愿意认真说明自己的判断。", aspect="stance")
        candidate_id = re.search(r"→([0-9a-f]{12})", candidate_text).group(1)
        await rt.bucket_mgr.update(candidate_id, i_dream_dates=[
            "2026-10-01", "2026-10-02", "2026-10-03",
        ])
        real_update = rt.bucket_mgr.update

        async def fail_promoted_metadata(bucket_id, **fields):
            if "i_from_candidate" in fields:
                return False
            return await real_update(bucket_id, **fields)

        rt.bucket_mgr.update = fail_promoted_metadata
        result = await i_core(promote=candidate_id)
        self.assertTrue(result.startswith("⚠️"), result)
        self.assertEqual((await rt.bucket_mgr.get(candidate_id))["metadata"]["i_stage"], "candidate")
