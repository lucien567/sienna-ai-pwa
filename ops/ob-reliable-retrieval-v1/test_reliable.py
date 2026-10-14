import json
import unittest
from unittest.mock import AsyncMock, patch

from errors import ToolInputError
from tools.breath import reliable


def bucket(bucket_id, content, **metadata):
    return {
        "id": bucket_id,
        "content": content,
        "metadata": {"name": metadata.pop("name", bucket_id), **metadata},
    }


def diagnostics(available):
    return {"semantic_available": available, "engine": {"enabled": available}}


class ReliableRetrievalTest(unittest.IsolatedAsyncioTestCase):
    def test_direct_evidence_admits_relevant_and_rejects_metadata_similarity(self):
        buckets = [
            bucket("relevant", "我们在海洋馆做了一只小熊", importance=1),
            bucket("emotion", "那天很温暖，也很想念", importance=10, valence=0.9),
            bucket("time", "去年发生的一件普通事", importance=10),
        ]
        result = reliable.build_contract(
            "海洋馆 小熊", buckets,
            {"relevant": 0.78, "emotion": 0.70, "time": 0.66},
            diagnostics(True), 5,
        )

        self.assertEqual([item["bucket_id"] for item in result["results"]], ["relevant"])
        self.assertEqual(result["results"][0]["admission"]["status"], "admitted")
        self.assertFalse(result["results"][0]["historical_fact_proof"])
        rejected = {item["bucket_id"]: item for item in result["candidates"]}
        self.assertEqual(rejected["emotion"]["admission"]["status"], "rejected")
        self.assertEqual(rejected["time"]["admission"]["status"], "rejected")

    def test_semantic_admission_is_explicitly_not_historical_fact_proof(self):
        result = reliable.build_contract(
            "完全不同的提问",
            [bucket("semantic", "另一段内容")],
            {"semantic": 0.95}, diagnostics(True), 5,
        )

        self.assertEqual(result["results"][0]["admission"]["reason"], "semantic_high")
        self.assertEqual(result["contract_scope"], "retrieval_relevance_only")
        self.assertFalse(result["results"][0]["historical_fact_proof"])

    def test_natural_paraphrase_without_shared_topic_words_needs_high_semantic_score(self):
        query = "学完之后总是忘掉"
        memory = [bucket("learning", "读过的内容很快想不起来")]
        admitted = reliable.build_contract(
            query, memory, {"learning": 0.86}, diagnostics(True), 2,
        )
        rejected = reliable.build_contract(
            query, memory, {"learning": 0.82}, diagnostics(True), 2,
        )

        self.assertEqual(admitted["results"][0]["admission"]["reason"], "semantic_high")
        self.assertEqual(admitted["results"][0]["admission"]["lexical_support"], 0)
        self.assertEqual(rejected["results"], [])
        self.assertEqual(rejected["candidates"][0]["admission"]["reason"], "insufficient_direct_evidence")

    def test_semantic_unavailable_falls_back_only_to_strong_lexical_evidence(self):
        result = reliable.build_contract(
            "海洋馆 小熊",
            [
                bucket("explicit", "海洋馆里一起做小熊"),
                bucket("weak", "只有小熊这个词"),
            ],
            {}, diagnostics(False), 5,
        )

        self.assertEqual(result["semantic_capability"]["status"], "unavailable")
        self.assertEqual([item["bucket_id"] for item in result["results"]], ["explicit"])
        self.assertIsNone(result["candidates"][0]["admission"]["semantic_score"])
        self.assertEqual(result["candidates"][1]["admission"]["status"], "rejected")

    def test_automatic_policy_rejects_dont_surface_and_digested(self):
        result = reliable.build_contract(
            "海洋馆",
            [
                bucket("hidden", "海洋馆", dont_surface=True),
                bucket("digested", "海洋馆", digested=True),
                bucket("visible", "海洋馆"),
            ],
            {}, diagnostics(False), 5,
        )

        self.assertEqual([item["bucket_id"] for item in result["results"]], ["visible"])
        reasons = {item["bucket_id"]: item["admission"]["reason"] for item in result["candidates"]}
        self.assertIn("dont_surface", reasons["hidden"])
        self.assertIn("digested", reasons["digested"])
        self.assertEqual(result["counts"]["omitted_by_policy"], 2)

    def test_missing_duplicate_and_malformed_candidates_fail_closed(self):
        result = reliable.build_contract(
            "海洋馆",
            [
                {"id": "", "content": "海洋馆", "metadata": {}},
                bucket("valid", "海洋馆"),
                bucket("valid", "海洋馆 duplicate"),
                {"id": "bad-meta", "content": "海洋馆", "metadata": []},
            ],
            {}, diagnostics(False), 5,
        )

        self.assertEqual([item["bucket_id"] for item in result["results"]], ["valid"])
        self.assertEqual(result["counts"]["omitted_malformed"], 3)

    async def test_dispatch_never_uses_random_drift_pool(self):
        class Manager:
            async def search(self, query, **kwargs):
                return [bucket("direct", "海洋馆")]

            async def list_all(self, **kwargs):
                raise AssertionError("random drift must not be consulted")

        with (
            patch.object(reliable.rt, "bucket_mgr", Manager()),
            patch.object(reliable, "_semantic_scores", AsyncMock(return_value=({}, "offline"))),
            patch.object(
                reliable,
                "_semantic_diagnostics",
                return_value=diagnostics(False),
            ),
        ):
            payload = json.loads(await reliable.dispatch("海洋馆", 5))

        self.assertEqual(payload["tool"], "breath_reliable")
        self.assertEqual(payload["mode"], "automatic")
        self.assertEqual([item["bucket_id"] for item in payload["results"]], ["direct"])

    async def test_candidate_recall_failure_is_an_error_not_an_empty_claim(self):
        class Manager:
            async def search(self, query, **kwargs):
                raise RuntimeError("broken index")

        with (
            patch.object(reliable.rt, "bucket_mgr", Manager()),
            patch.object(reliable, "_semantic_scores", AsyncMock(return_value=({}, "offline"))),
            patch.object(
                reliable,
                "_semantic_diagnostics",
                return_value=diagnostics(False),
            ),
        ):
            with self.assertRaisesRegex(ToolInputError, "unavailable"):
                await reliable.dispatch("海洋馆", 5)


if __name__ == "__main__":
    unittest.main()
