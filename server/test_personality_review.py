import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from server.personality_review import (
    draft_i_proposal,
    promote_i_candidate,
    publish_i_candidate,
    record_i_approval,
)
from server.storage import ChatStorage


class PersonalityReviewTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.storage = ChatStorage(self.root / "relay.db")
        self.storage.bind_conversation("source", "codex", "codex")
        self.user = self.storage.save_message(
            "source", "sienna", "codex", "user", "你可以不同意我，但要认真说为什么。", [],
        )
        self.assistant = self.storage.save_message(
            "source", "lucien", "codex", "assistant", "好，我会把自己的判断说清楚。", [],
        )
        self.review_dir = self.root / "reviews"
        self.request = {
            "conversation_id": "source",
            "source_message_ids": [self.user["id"], self.assistant["id"]],
            "quotes": [{"message_id": self.user["id"], "text": "你可以不同意我，但要认真说为什么。"}],
            "statement": "我愿意认真说出自己的判断，而不是一味附和。",
            "aspect": "stance",
            "supersedes": "a" * 12,
            "reason": "这是一条待双方讨论的相处变化，不是自动认定的人格事实。",
        }

    def tearDown(self):
        self.temporary.cleanup()

    def approval(self, review_id, stage):
        return self.storage.save_message(
            "source", "sienna", "codex", "user",
            f"确认人格{'候选' if stage == 'candidate' else '晋升'} {review_id}", [],
        )

    async def test_two_distinct_confirmations_gate_native_candidate_and_promotion(self):
        review_id = draft_i_proposal(self.storage, self.review_dir, self.request)
        draft = json.loads((self.review_dir / f"i-{review_id}-draft.json").read_text(encoding="utf-8"))
        self.assertEqual(draft["status"], "pending_sienna_review")
        self.assertEqual(draft["source_messages"][0]["id"], self.user["id"])
        self.assertEqual(draft_i_proposal(self.storage, self.review_dir, self.request), review_id)
        calls = []

        async def tool(name, arguments):
            calls.append((name, arguments))
            return (
                "🌱 我觉得 [stance] →" + "b" * 12 + "\n这还只是一个念头。"
                if "promote" not in arguments else
                "🪞I [stance] →" + "c" * 12 + "\n经过 3 次 dream 沉淀。"
            )

        with self.assertRaises(FileNotFoundError):
            await publish_i_candidate(self.storage, self.review_dir, review_id, tool)
        self.assertEqual(calls, [])
        first = self.approval(review_id, "candidate")
        record_i_approval(self.storage, self.review_dir, review_id, "candidate", "source", first["id"])
        candidate = await publish_i_candidate(self.storage, self.review_dir, review_id, tool)
        self.assertEqual(candidate["bucket_id"], "b" * 12)
        self.assertEqual(calls[0], ("I", {
            "content": self.request["statement"], "aspect": "stance",
        }))
        with self.assertRaises(FileExistsError):
            await publish_i_candidate(self.storage, self.review_dir, review_id, tool)
        with self.assertRaises(FileNotFoundError):
            await promote_i_candidate(self.storage, self.review_dir, review_id, tool)
        self.assertEqual(len(calls), 1)

        second = self.approval(review_id, "promotion")
        record_i_approval(self.storage, self.review_dir, review_id, "promotion", "source", second["id"])
        promoted = await promote_i_candidate(self.storage, self.review_dir, review_id, tool)
        self.assertEqual(promoted["bucket_id"], "c" * 12)
        self.assertEqual(calls[-1], ("I", {
            "promote": "b" * 12, "content": self.request["statement"],
            "supersedes": "a" * 12,
        }))
        with self.assertRaises(FileExistsError):
            await promote_i_candidate(self.storage, self.review_dir, review_id, tool)
        self.assertEqual(len(calls), 2)

    async def test_model_discussion_and_wrong_approval_do_not_authorize_write(self):
        review_id = draft_i_proposal(self.storage, self.review_dir, self.request)
        wrong = self.storage.save_message(
            "source", "sienna", "codex", "user", "我觉得可以吧。", [],
        )
        with self.assertRaises(ValueError):
            record_i_approval(self.storage, self.review_dir, review_id, "candidate", "source", wrong["id"])
        assistant = self.storage.save_message(
            "source", "lucien", "codex", "assistant", f"确认人格候选 {review_id}", [],
        )
        with self.assertRaises(ValueError):
            record_i_approval(self.storage, self.review_dir, review_id, "candidate", "source", assistant["id"])
        self.assertFalse(list(self.review_dir.glob("*approval*")))

    async def test_uncertain_native_result_blocks_blind_retry(self):
        review_id = draft_i_proposal(self.storage, self.review_dir, self.request)
        approval = self.approval(review_id, "candidate")
        record_i_approval(self.storage, self.review_dir, review_id, "candidate", "source", approval["id"])
        calls = 0

        async def malformed(_name, _arguments):
            nonlocal calls
            calls += 1
            return "⚠️ 候选已落盘，但状态标记失败。"

        with self.assertRaises(RuntimeError):
            await publish_i_candidate(self.storage, self.review_dir, review_id, malformed)
        with self.assertRaises(FileExistsError):
            await publish_i_candidate(self.storage, self.review_dir, review_id, malformed)
        self.assertEqual(calls, 1)
        self.assertTrue((self.review_dir / f"i-{review_id}-candidate-attempt.json").exists())
        self.assertFalse((self.review_dir / f"i-{review_id}-candidate-result.json").exists())

    async def test_changed_evidence_blocks_native_call(self):
        review_id = draft_i_proposal(self.storage, self.review_dir, self.request)
        approval = self.approval(review_id, "candidate")
        record_i_approval(self.storage, self.review_dir, review_id, "candidate", "source", approval["id"])
        with self.storage._database() as db:
            db.execute("UPDATE messages SET text = ? WHERE id = ?", ("被改过的原话", self.user["id"]))

        async def forbidden(_name, _arguments):
            self.fail("native I must not be called")

        with self.assertRaises(ValueError):
            await publish_i_candidate(self.storage, self.review_dir, review_id, forbidden)
        self.assertFalse((self.review_dir / f"i-{review_id}-candidate-attempt.json").exists())
