"""Synthetic contract test, executed against a patched OB 3.6.14 tree."""

import json
import logging
import re
import sys
import tempfile
from datetime import datetime
from types import ModuleType
import unittest

common = ModuleType("tools._common")
common.check_content_size = lambda _content: ""
common.check_metadata_size = lambda **_fields: ""
sys.modules["tools._common"] = common
plan = ModuleType("tools.plan.core")
plan.is_letter_bucket = lambda _bucket: False
sys.modules["tools.plan.core"] = plan
utils = ModuleType("utils")
utils.parse_iso_datetime = datetime.fromisoformat
sys.modules["utils"] = utils

from errors import ToolInputError
from tools import _runtime as rt
from tools.i.core import i_core


class LocalDecay:
    async def ensure_started(self):
        return None


class LocalBuckets:
    def __init__(self):
        self.items = {}
        self.sequence = 0

    async def create(self, *, content, tags, bucket_type, **fields):
        self.sequence += 1
        bucket_id = f"{self.sequence:012x}"
        self.items[bucket_id] = {
            "id": bucket_id,
            "content": content,
            "metadata": {
                **fields, "tags": list(tags), "type": bucket_type,
                "created": "2026-10-17T00:00:00", "last_active": "2026-10-17T00:00:00",
            },
        }
        return bucket_id

    async def get(self, bucket_id):
        return self.items.get(bucket_id)

    async def update(self, bucket_id, **fields):
        if bucket_id not in self.items:
            return False
        self.items[bucket_id]["metadata"].update(fields)
        return True

    async def list_all(self, include_archive=False):
        return list(self.items.values())


class PersonalityAutonomyRuntimeTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        rt.config = {"buckets_dir": self.temporary.name}
        rt.bucket_mgr = LocalBuckets()
        rt.decay_engine = LocalDecay()
        rt.logger = logging.getLogger("personality-autonomy-isolation")
        rt.mark_op = None

    def tearDown(self):
        self.temporary.cleanup()

    async def test_three_distinct_witnesses_only_make_candidate_eligible(self):
        text = await i_core(content="我倾向先承认不确定，再继续判断。", aspect="patterns")
        bucket_id = re.search(r"→([0-9a-f]{12})", text).group(1)
        status = json.loads(await i_core(inspect=bucket_id))
        self.assertEqual(status["stage"], "candidate")
        self.assertFalse(status["promotion_ready"])
        self.assertEqual(status["dream_dates"], [])

        await rt.bucket_mgr.update(bucket_id, i_dream_dates=[
            "2026-10-17", "2026-10-18", "2026-10-19",
        ])
        ready = json.loads(await i_core(inspect=bucket_id))
        self.assertTrue(ready["promotion_ready"])
        self.assertEqual(ready["promotion_threshold"], 3)
        # Eligibility itself does not promote or create a formal I bucket.
        self.assertEqual((await rt.bucket_mgr.get(bucket_id))["metadata"]["i_stage"], "candidate")

        promoted = await i_core(promote=bucket_id)
        self.assertTrue(promoted.startswith("🪞I"), promoted)
        after = json.loads(await i_core(inspect=bucket_id))
        self.assertEqual(after["stage"], "promoted")
        self.assertFalse(after["promotion_ready"])
        self.assertRegex(after["promoted_to"], r"^[0-9a-f]{12}$")

    async def test_inspection_is_read_only_and_rejects_mixed_arguments(self):
        text = await i_core(content="我会在证据不够时保留不确定。", aspect="uncertainty")
        bucket_id = re.search(r"→([0-9a-f]{12})", text).group(1)
        before = await rt.bucket_mgr.get(bucket_id)
        await i_core(inspect=bucket_id)
        self.assertEqual(await rt.bucket_mgr.get(bucket_id), before)
        with self.assertRaises(ToolInputError):
            await i_core(content="不能混合", inspect=bucket_id)


if __name__ == "__main__":
    unittest.main()
