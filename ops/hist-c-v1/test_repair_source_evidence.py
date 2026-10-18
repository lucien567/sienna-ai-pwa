from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock


PACKAGE = Path(__file__).resolve().parent
sys.path.insert(0, str(PACKAGE))
SPEC = importlib.util.spec_from_file_location("hist_c_source_repair", PACKAGE / "repair_source_evidence.py")
module = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(module)


class HistCSourceRepairTest(unittest.TestCase):
    def setUp(self):
        self.story = "Synthetic verified history."
        self.source = '{"schema":"synthetic-evidence-v1"}'
        self.source_ref = "src_" + module.digest_text(self.source)
        self.story_patch = mock.patch.object(
            module,
            "_story_and_source",
            return_value=(self.story, self.source, self.source_ref),
        )
        self.hash_patch = mock.patch.object(
            module,
            "EXPECTED_STORY_SHA256",
            module.digest_text(self.story),
        )
        self.story_patch.start()
        self.hash_patch.start()

    def tearDown(self):
        self.hash_patch.stop()
        self.story_patch.stop()

    def fixture(self, root: Path) -> tuple[Path, Path]:
        bucket = root / "dynamic" / "共同历史" / f"memory_{module.BUCKET_ID}.md"
        bucket.parent.mkdir(parents=True)
        bucket.write_text(
            "---\nid: " + module.BUCKET_ID + "\nsource_links:\n- ref: " + module.OLD_REF
            + "\nsource_refs:\n- ref: " + module.OLD_REF + "\n---\n" + self.story + "\n",
            encoding="utf-8",
        )
        checkpoint = root / "checkpoint.json"
        checkpoint.write_text(json.dumps({
            "schema": "hist-c-import-checkpoint-v1",
            "receipts": {},
            "skipped": {module.CANDIDATE_ID: {
                "reason": module.EXPECTED_SKIPPED_REASON,
                "bucket_id": module.BUCKET_ID,
            }},
        }), encoding="utf-8")
        return bucket, checkpoint

    def test_repair_is_exact_and_idempotent(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            bucket, checkpoint = self.fixture(root)
            before_body = bucket.read_text(encoding="utf-8").split("\n---\n", 1)[1]
            first = module.repair(root)
            self.assertEqual(first["action"], "repaired")
            module.update_checkpoint(checkpoint, first)
            second = module.repair(root)
            module.update_checkpoint(checkpoint, second)
            self.assertEqual(second["action"], "already_repaired")
            self.assertEqual(bucket.read_text(encoding="utf-8").split("\n---\n", 1)[1], before_body)
            self.assertTrue((root / "_sources" / f"{first['source_ref']}.source").is_file())
            saved = json.loads(checkpoint.read_text(encoding="utf-8"))
            self.assertEqual(len(saved["receipts"]), 1)
            self.assertEqual(saved["skipped"], {})

    def test_wrong_story_fails_without_modification(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            bucket, _checkpoint = self.fixture(root)
            bucket.write_text(bucket.read_text(encoding="utf-8") + "changed", encoding="utf-8")
            before = bucket.read_bytes()
            with self.assertRaisesRegex(RuntimeError, "story differs"):
                module.repair(root)
            self.assertEqual(bucket.read_bytes(), before)

    def test_mixed_reference_state_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            bucket, _checkpoint = self.fixture(root)
            text = bucket.read_text(encoding="utf-8").replace(
                module.OLD_REF,
                self.source_ref,
                1,
            )
            bucket.write_text(text, encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "unexpected source reference state"):
                module.repair(root)


if __name__ == "__main__":
    unittest.main()
