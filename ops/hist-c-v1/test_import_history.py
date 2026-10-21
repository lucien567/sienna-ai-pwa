from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest


PACKAGE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("hist_c_import", PACKAGE / "import_history.py")
module = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
sys.modules[SPEC.name] = module
SPEC.loader.exec_module(module)


class HistCImportTest(unittest.TestCase):
    def test_full_corpus_reconciles_and_all_evidence_verifies(self):
        manifest = module.build_manifest()
        self.assertEqual(manifest["counts"]["conversations"], 69)
        self.assertEqual(manifest["counts"]["candidates"], 160)
        self.assertEqual(manifest["counts"]["anomaly"], 0)
        self.assertEqual(sum(manifest["counts"][key] for key in (
            "eligible", "already_exists", "deferred", "anomaly"
        )), 160)
        self.assertEqual(len({item["candidate_id"] for item in manifest["items"]}), 160)
        self.assertEqual(sum(item["human_accepted"] for item in manifest["items"]), 10)

    def test_sienna_approval_releases_only_the_21_manual_deferrals(self):
        before = module.build_manifest()
        after = module.build_manifest(approve_deferred=True)
        self.assertEqual(before["counts"]["deferred"], 21)
        self.assertEqual(after["counts"]["deferred"], 0)
        self.assertEqual(after["counts"]["eligible"], before["counts"]["eligible"] + 21)
        approved = [item for item in after["items"] if item["manual_review_approved"]]
        self.assertEqual(len(approved), 21)
        self.assertEqual({item["candidate_id"] for item in approved}, set(module.MANUAL_DEFER))
        self.assertTrue(all(item["manual_review_reason"] for item in approved))
        self.assertEqual(after["deferred_approval"], "sienna_final_closure_2026-10-18")

    def test_source_ids_use_conversation_and_node_without_collisions(self):
        candidates, conversations = module.load_candidates()
        seen = {}
        for candidate in candidates:
            rows = conversations[candidate.conversation_id][0]
            for turn in range(candidate.start, candidate.end + 1):
                source_id = rows[turn]["source_id"]
                self.assertRegex(source_id, module.SOURCE_ID)
                value = module.stable_message_id(source_id)
                self.assertGreater(value, 0)
                self.assertLessEqual(value, (1 << 53) - 1)
                self.assertNotIn(value, seen) if value not in seen else self.assertEqual(seen[value], source_id)
                seen[value] = source_id

    def test_ob_item_preserves_story_and_native_quote_limits(self):
        candidates, conversations = module.load_candidates()
        for candidate in candidates:
            rows = conversations[candidate.conversation_id][0]
            item, evidence = module.build_item(candidate, rows)
            self.assertEqual(item["content"], candidate.body.strip())
            self.assertLessEqual(len(item["quotes"]), 3)
            self.assertTrue(all(len(quote["text"]) <= 100 for quote in item["quotes"]))
            self.assertEqual(len(item["quotes"]), len({(quote["text"], quote["speaker"]) for quote in item["quotes"]}))
            self.assertTrue(all(quote["text"] in evidence["source_content"] for quote in item["quotes"]))
            self.assertEqual(item["source_ranges"], [[1, len(evidence["source_content"].splitlines())]])
            self.assertRegex(item["tags"][-1], r"^发生:\d{4}-\d{2}-\d{2}$")
            self.assertEqual(item["relation_candidates"], [])
            fingerprint = module.expected_fingerprint(item, evidence)
            self.assertEqual(len(fingerprint), 64)

    def test_existing_exact_and_possible_overlap_are_conservative(self):
        candidates, _ = module.load_candidates()
        candidate = candidates[0]
        exact = [{"bucket_id": "exact", "content_sha256": module.sha256_text(candidate.body.strip())}]
        self.assertEqual(module._existing_match(candidate, exact), ("already_exists", "exact"))
        overlap = [{"bucket_id": "similar", "title": candidate.title, "content": "different"}]
        self.assertEqual(module._existing_match(candidate, overlap), ("deferred", "possible_existing_event_overlap"))
        self.assertEqual(module._existing_match(candidate, []), ("eligible", ""))

    def test_stopped_ob_inventory_reads_frontmatter_and_content(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "dynamic" / "关系" / "memory_abcd.md"
            path.parent.mkdir(parents=True)
            path.write_text(
                "---\nid: abcd\ntitle: 一段故事\nsource_tool: sienna_diary\n---\n正文原样。\n",
                encoding="utf-8",
            )
            inventory = module.read_ob_inventory(root)
            self.assertEqual(inventory[0]["bucket_id"], "abcd")
            self.assertEqual(inventory[0]["title"], "一段故事")
            self.assertEqual(inventory[0]["content"], "正文原样。")
            self.assertEqual(inventory[0]["content_sha256"], module.sha256_text("正文原样。"))

    def test_checkpoint_is_written_after_each_verified_receipt_and_replay_skips(self):
        manifest = {
            "schema": "hist-c-import-manifest-v1",
            "source_sha256": module.SOURCE_SHA256,
            "items": [],
        }
        full = module.build_manifest()
        eligible = next(item for item in full["items"] if item["status"] == "eligible")
        manifest["items"].append(eligible)
        calls = []

        async def tool_call(name, arguments):
            calls.append((name, arguments))
            return json.dumps({
                "schema": 1, "tool": "diary_write", "success": True,
                "items": [{
                    "action": "created",
                    "bucket_id": eligible["expected_bucket_id"],
                    "fingerprint": eligible["expected_fingerprint"],
                    "relation": {"status": "none"},
                }],
            })

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest_path = root / "manifest.json"
            checkpoint_path = root / "checkpoint.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            asyncio.run(module.import_manifest(manifest_path, checkpoint_path, tool_call))
            self.assertEqual(len(calls), 1)
            saved = json.loads(checkpoint_path.read_text(encoding="utf-8"))
            self.assertIn(eligible["candidate_id"], saved["receipts"])
            asyncio.run(module.import_manifest(manifest_path, checkpoint_path, tool_call))
            self.assertEqual(len(calls), 1)

    def test_uncertain_or_wrong_receipt_stops_without_checkpoint(self):
        full = module.build_manifest()
        eligible = next(item for item in full["items"] if item["status"] == "eligible")
        manifest = {"items": [eligible]}

        async def tool_call(_name, _arguments):
            return "not-json"

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest_path = root / "manifest.json"
            checkpoint_path = root / "checkpoint.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "uncertain diary receipt"):
                asyncio.run(module.import_manifest(manifest_path, checkpoint_path, tool_call))
            self.assertFalse(checkpoint_path.exists())

    def test_explicit_production_skip_is_not_retried(self):
        full = module.build_manifest()
        eligible = next(item for item in full["items"] if item["status"] == "eligible")
        manifest = {"items": [eligible]}

        async def tool_call(_name, _arguments):
            self.fail("a skipped production anomaly must not be retried")

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest_path = root / "manifest.json"
            checkpoint_path = root / "checkpoint.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            checkpoint_path.write_text(json.dumps({
                "schema": "hist-c-import-checkpoint-v1",
                "receipts": {},
                "skipped": {eligible["candidate_id"]: {"reason": "preserved_failed_artifact"}},
            }), encoding="utf-8")
            saved = asyncio.run(module.import_manifest(manifest_path, checkpoint_path, tool_call))
            self.assertIn(eligible["candidate_id"], saved["skipped"])


if __name__ == "__main__":
    unittest.main()
