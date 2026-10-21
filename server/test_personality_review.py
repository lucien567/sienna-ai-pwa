import json
import tempfile
import unittest
from pathlib import Path

from server.personality_review import (
    draft_i_proposal, list_personality_reviews, promote_i_candidate,
    publish_i_candidate, record_promotion_decision, refresh_i_candidate,
)
from server.storage import ChatStorage


class PersonalityReviewTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.review_dir = root / "reviews"
        self.storage = ChatStorage(root / "relay.db")
        self.storage.bind_conversation("source", "codex", "codex")
        self.user = self.storage.save_message(
            "source", "sienna", "codex", "user",
            "你不确定的时候会先说清楚，不会装作知道。", [],
        )
        self.assistant = self.storage.save_message(
            "source", "lucien", "codex", "assistant",
            "嗯，我宁可承认没弄清楚，再陪你一起找答案。", [],
        )
        self.request = {
            "conversation_id": "source",
            "source_message_ids": [self.user["id"], self.assistant["id"]],
            "quotes": [
                {"message_id": self.user["id"], "text": "不会装作知道"},
                {"message_id": self.assistant["id"], "text": "我宁可承认没弄清楚"},
            ],
            "statement": "我倾向先承认不确定，再继续判断。",
            "aspect": "patterns",
            "reason": "双方原话共同支持这是一种反复可观察的回应方式。",
            "supersedes": "",
        }

    def tearDown(self):
        self.temp.cleanup()

    async def _candidate(self):
        calls = []

        async def tool(name, args):
            calls.append((name, args))
            return "🌱 我觉得 [patterns] →abcdef123456\n仍是候选"

        review_id = draft_i_proposal(self.storage, self.review_dir, self.request)
        result = await publish_i_candidate(self.storage, self.review_dir, review_id, tool)
        return review_id, result, calls

    async def test_candidate_is_autonomous_deduplicated_and_never_supersedes(self):
        review_id, result, calls = await self._candidate()
        self.assertEqual(result["bucket_id"], "abcdef123456")
        self.assertEqual(calls, [("sienna_i_candidate", {
            "content": self.request["statement"], "aspect": "patterns", "review_id": review_id,
        })])
        self.assertNotIn("supersedes", calls[0][1])
        self.assertEqual(draft_i_proposal(self.storage, self.review_dir, self.request), review_id)

        async def forbidden(*_args):
            raise AssertionError("duplicate must not call OB again")
        self.assertEqual(
            await publish_i_candidate(self.storage, self.review_dir, review_id, forbidden),
            result,
        )

    async def test_candidate_requires_exact_lucien_evidence(self):
        request = dict(self.request, quotes=[self.request["quotes"][0]])
        with self.assertRaisesRegex(ValueError, "Lucien quote"):
            draft_i_proposal(self.storage, self.review_dir, request)

    async def test_three_witnesses_create_proposal_but_not_promotion(self):
        review_id, _, _ = await self._candidate()

        async def not_ready(bucket_id):
            return {"bucket_id": bucket_id, "stage": "candidate", "dream_dates": ["2026-10-17"],
                    "promotion_threshold": 3, "promotion_ready": False}
        status = await refresh_i_candidate(self.review_dir, review_id, not_ready)
        self.assertFalse(status["promotion_ready"])
        self.assertEqual(list_personality_reviews(self.review_dir)[0]["state"], "dreaming")

        async def ready(bucket_id):
            return {"bucket_id": bucket_id, "stage": "candidate",
                    "dream_dates": ["2026-10-17", "2026-10-18", "2026-10-19"],
                    "promotion_threshold": 3, "promotion_ready": True}
        proposal = await refresh_i_candidate(self.review_dir, review_id, ready)
        self.assertEqual(proposal["status"], "awaiting_sienna_promotion_review")
        self.assertIn("not personality truth", proposal["witness_note"])
        self.assertEqual(list_personality_reviews(self.review_dir)[0]["state"], "awaiting_sienna")

        async def forbidden(*_args):
            raise AssertionError("readiness alone must not promote")
        with self.assertRaises(FileNotFoundError):
            await promote_i_candidate(self.storage, self.review_dir, review_id, forbidden)

    async def test_only_explicit_settings_approval_promotes(self):
        review_id, _, _ = await self._candidate()

        async def ready(bucket_id):
            return {"bucket_id": bucket_id, "stage": "candidate",
                    "dream_dates": ["2026-10-17", "2026-10-18", "2026-10-19"],
                    "promotion_threshold": 3, "promotion_ready": True}
        await refresh_i_candidate(self.review_dir, review_id, ready)
        with self.assertRaisesRegex(ValueError, "explicit"):
            record_promotion_decision(self.review_dir, review_id, "approve", "好")
        record_promotion_decision(
            self.review_dir, review_id, "approve", f"确认人格晋升 {review_id}",
        )
        calls = []

        async def tool(name, args):
            calls.append((name, args))
            return "🪞I [patterns] →123456abcdef\n已沉淀"

        result = await promote_i_candidate(self.storage, self.review_dir, review_id, tool)
        self.assertEqual(result["status"], "promoted")
        self.assertEqual(calls[0][0], "sienna_i_promote")
        self.assertEqual(calls[0][1]["promote"], "abcdef123456")
        with self.assertRaisesRegex(ValueError, "cannot be changed"):
            record_promotion_decision(self.review_dir, review_id, "reject", "")

    async def test_postpone_and_reject_never_call_promotion(self):
        review_id, _, _ = await self._candidate()

        async def ready(bucket_id):
            return {"bucket_id": bucket_id, "stage": "candidate",
                    "dream_dates": ["2026-10-17", "2026-10-18", "2026-10-19"],
                    "promotion_threshold": 3, "promotion_ready": True}
        await refresh_i_candidate(self.review_dir, review_id, ready)
        self.assertEqual(record_promotion_decision(
            self.review_dir, review_id, "postpone", "",
        )["decision"], "postpone")
        self.assertEqual(list_personality_reviews(self.review_dir)[0]["state"], "postponed")
        self.assertEqual(record_promotion_decision(
            self.review_dir, review_id, "reject", "",
        )["decision"], "reject")
        with self.assertRaisesRegex(ValueError, "silent reversal"):
            record_promotion_decision(
                self.review_dir, review_id, "approve", f"确认人格晋升 {review_id}",
            )

    async def test_uncertain_candidate_is_not_retried(self):
        review_id = draft_i_proposal(self.storage, self.review_dir, self.request)

        async def malformed(*_args):
            return json.dumps({"status": "unknown"})
        with self.assertRaisesRegex(RuntimeError, "uncertain"):
            await publish_i_candidate(self.storage, self.review_dir, review_id, malformed)
        with self.assertRaisesRegex(RuntimeError, "uncertain"):
            await publish_i_candidate(self.storage, self.review_dir, review_id, malformed)


if __name__ == "__main__":
    unittest.main()
