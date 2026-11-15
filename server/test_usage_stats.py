"""Persistent, provider-independent reply usage statistics."""
import tempfile
import unittest
from pathlib import Path

from server.storage import ChatStorage
from server.replies import public_message


class UsageStatsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.storage = ChatStorage(Path(self.tmp.name) / "home.sqlite")
        self.storage.initialize()
        self.storage.bind_conversation("c1", "codex", "codex")

    def add_reply(self, provider, model, usage, status="succeeded"):
        user = self.storage.save_message("c1", "sienna", "codex", "user", "hello", [])
        assistant = self.storage.save_message(
            "c1", "lucien", "codex", "assistant", "world", [],
            reply_to_message_id=user["id"], reply_status=status,
        )
        self.storage.record_reply_metric(
            assistant["id"], "c1", user["id"], provider, model,
            {"status": status, "elapsed_ms": 1400, **usage},
        )
        return assistant["id"]

    def test_counts_are_per_model_and_unknown_cache_is_excluded(self):
        first = self.add_reply("codex", "gpt-6", {
            "input_tokens": 100, "cached_input_tokens": 25, "output_tokens": 50,
            "queue_ms": 15,
        })
        self.add_reply("openai_compatible", "other-model", {
            "input_tokens": 300, "cached_input_tokens": None,
        })
        self.add_reply("claude_code_cli", "claude-test", {
            "input_tokens": 100, "cached_input_tokens": 0, "output_tokens": 10,
        })
        result = self.storage.usage_overview(0)
        summary = result["summary"]
        self.assertEqual(summary["replies"], 3)
        self.assertEqual(summary["input_tokens"], 500)
        self.assertEqual(summary["output_tokens"], 60)
        self.assertEqual(summary["cache_reported"], 2)
        self.assertEqual(summary["cached_tokens"], 25)
        self.assertEqual(summary["cache_hit_percent"], 12.5)
        self.assertEqual(len(result["models"]), 3)
        specific = self.storage.usage_overview(0, "codex", "gpt-6")
        self.assertEqual(specific["summary"]["replies"], 1)
        self.assertEqual(specific["summary"]["cache_hit_percent"], 25.0)
        recent = self.storage.recent_reply_metrics()
        self.assertEqual(len(recent), 3)
        self.assertEqual(next(row for row in recent if row["assistant_message_id"] == first)["queue_ms"], 15)
        history = self.storage.history("c1", 0, 100)
        saved = next(row for row in history if row["id"] == first)
        self.assertEqual(public_message(saved)["meta"]["usage"]["cached_input_tokens"], 25)

    def test_detail_toggle_preserves_basic_stats(self):
        self.assertTrue(self.storage.get_reply_detail_logging())
        self.assertFalse(self.storage.set_reply_detail_logging(False))
        self.assertFalse(self.storage.get_reply_detail_logging())
        self.add_reply("anthropic_compatible", "model-a", {
            "input_tokens": 200, "cached_input_tokens": None,
            "queue_ms": 21, "output_tokens": None,
        })
        row = self.storage.recent_reply_metrics()[0]
        self.assertNotIn("queue_ms", row)
        self.assertIsNone(row["cached_input_tokens"])
        self.assertIsNone(self.storage.usage_overview(0)["summary"]["cache_hit_percent"])
        self.assertEqual(self.storage.usage_overview(0)["summary"]["input_reported"], 1)
        self.assertEqual(self.storage.usage_overview(0)["summary"]["output_reported"], 0)
        other = ChatStorage(self.storage.path)
        self.assertFalse(other.get_reply_detail_logging())

    def test_metric_rows_follow_deletion_of_messages(self):
        self.add_reply("codex", "gpt-6", {"input_tokens": 20, "cached_input_tokens": 10})
        self.assertEqual(self.storage.usage_overview(0)["summary"]["replies"], 1)
        self.storage.delete_conversation("c1")
        self.assertEqual(self.storage.usage_overview(0)["summary"]["replies"], 0)
        self.assertEqual(self.storage.recent_reply_metrics(), [])


if __name__ == "__main__":
    unittest.main()
