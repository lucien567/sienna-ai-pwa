import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from server.core_memory_review import draft_core_proposal, proposal_is_current
from server.storage import ChatStorage


class CoreMemoryReviewTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.home = self.root / "home"
        self.target = self.home / "01 记忆" / "短期记忆.md"
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes("# 短期记忆\r\n- 上周还在准备画册。\r\n".encode("utf-8"))
        self.storage = ChatStorage(self.root / "relay.db")
        self.storage.bind_conversation("one", "codex", "codex")
        self.user = self.storage.save_message(
            "one", "sienna", "codex", "user", "画册已经做完了。", [],
        )
        self.assistant = self.storage.save_message(
            "one", "lucien", "codex", "assistant", "嗯，这一页可以记成完成。", [],
        )
        self.request = {
            "target": "01 记忆/短期记忆.md",
            "before": "- 上周还在准备画册。",
            "after": "- 画册已完成。",
            "conversation_id": "one",
            "source_message_ids": [self.user["id"], self.assistant["id"]],
            "quotes": [{"message_id": self.user["id"], "text": "画册已经做完了。"}],
            "reason": "把过期的短期状态提请 Sienna 核对。",
        }

    def tearDown(self):
        self.temporary.cleanup()

    def test_proposal_preserves_core_file_and_records_exact_evidence_and_version(self):
        before = self.target.read_bytes()
        path = draft_core_proposal(self.storage, self.home, self.root / "review", self.request)
        proposal = json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual(self.target.read_bytes(), before)
        self.assertEqual(proposal["status"], "pending_sienna_review")
        self.assertEqual(proposal["target_sha256"], hashlib.sha256(before).hexdigest())
        self.assertEqual(proposal["quotes"][0]["message_id"], self.user["id"])
        self.assertIn("+ - 画册已完成。".replace("+ ", "+"), proposal["diff"])
        self.assertTrue(proposal_is_current(self.home, proposal))
        self.assertEqual(draft_core_proposal(self.storage, self.home, self.root / "review", self.request), path)
        self.assertEqual(len(list((self.root / "review").glob("*.json"))), 1)

        self.target.write_text("# 短期记忆\n- 新版本。\n", encoding="utf-8")
        self.assertFalse(proposal_is_current(self.home, proposal))

    def test_invalid_source_quote_target_and_ambiguous_edit_fail_without_artifact(self):
        wrong = dict(self.request, target="../其他文件.md")
        bad_quote = dict(self.request, quotes=[{"message_id": self.user["id"], "text": "不存在"}])
        wrong_conversation = dict(self.request, conversation_id="other")
        missing_assistant = dict(self.request, source_message_ids=[self.user["id"], 999])
        for request in (wrong, bad_quote, wrong_conversation, missing_assistant):
            with self.subTest(request=request):
                with self.assertRaises(ValueError):
                    draft_core_proposal(self.storage, self.home, self.root / "review", request)

        self.target.write_text("旧状态。\n旧状态。\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            draft_core_proposal(
                self.storage, self.home, self.root / "review",
                dict(self.request, before="旧状态。", after="新状态。"),
            )
        self.assertFalse((self.root / "review").exists())

    def test_failed_assistant_reply_is_not_evidence(self):
        failed = self.storage.save_message(
            "one", "lucien", "codex", "assistant", "这次没有成功回复。", [],
            reply_status="failed",
        )
        with self.assertRaises(ValueError):
            draft_core_proposal(
                self.storage, self.home, self.root / "review",
                dict(self.request, source_message_ids=[self.user["id"], failed["id"]]),
            )
        self.assertFalse((self.root / "review").exists())
