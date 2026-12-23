"""Persistent, provider-independent reply usage statistics."""
import tempfile
import unittest
from pathlib import Path

from server.storage import ChatStorage
from server.replies import public_message
from server.provider_usage import accumulate_usage, normalize_usage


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

    def test_attempt_failures_and_paged_details_share_deduplicated_filters(self):
        from server.model_calls import ModelAttempt, call_scope

        self.add_reply("codex", "fixture", {"input_tokens": 90}, status="failed")
        route = {"provider_id": "codex", "model": "fixture"}
        for index in range(21):
            with call_scope("chat", "c1", task_id=f"turn-{index}"):
                with ModelAttempt(self.storage, route) as attempt:
                    attempt.submitted()
                    attempt.response({"inputTokens": index})
        with call_scope("chat", "c1", task_id="timed-out"):
            with self.assertRaises(TimeoutError), ModelAttempt(self.storage, route) as attempt:
                attempt.submitted()
                attempt.observe_usage({"inputTokens": 7})
                raise TimeoutError
        self.add_reply("codex", "fixture", {"model_call_task_id": "turn-0", "input_tokens": 80})
        # Give every attempt the same timestamp to exercise the ordering tie-break.
        with self.storage._database() as db:
            db.execute("UPDATE model_call_attempts SET started_at='2026-06-01T00:00:00Z'")

        summary = self.storage.usage_overview(0)["summary"]
        self.assertEqual((summary["attempts"], summary["failed_attempts"], summary["failed"]), (22, 1, 2))
        filters = {"source": "chat", "connection": "codex::", "model": "fixture"}
        first = self.storage.usage_overview(0, detail_page=1, **filters)
        second = self.storage.usage_overview(0, detail_page=2, **filters)
        self.assertEqual((len(first["items"]), first["has_more"], second["has_more"]), (20, True, False))
        self.assertEqual([item["input_tokens"] for item in second["items"]], [1, 0])
        self.assertEqual(first["items"][0]["status"], "timeout")
        self.assertNotIn("summary", first)
        self.assertNotIn("conversation_id", first["items"][0])
        self.assertNotIn("raw_usage", first["items"][0])
        legacy = self.storage.usage_overview(0, source="legacy_chat", detail_page=1)
        self.assertEqual([item["input_tokens"] for item in legacy["items"]], [90])

    def test_call_details_distinguish_reported_zero_and_missing_cache(self):
        from server.model_calls import ModelAttempt, call_scope
        route = {"provider_id": "codex", "model": "fixture"}
        for raw in ({"inputTokens": 100, "cachedInputTokens": 0, "outputTokens": 20, "reasoningOutputTokens": 5},
                    {"inputTokens": 100, "outputTokens": 20}):
            with call_scope("chat", "c1"):
                with ModelAttempt(self.storage, route) as attempt:
                    attempt.submitted()
                    attempt.response(raw)
        items = self.storage.usage_overview(0, detail_page=1)["items"]
        missing, zero = items
        self.assertIsNone(missing["cache_hit_percent"])
        self.assertIsNone(missing["reasoning_tokens"])
        self.assertEqual((zero["cached_input_tokens"], zero["cache_hit_percent"], zero["reasoning_tokens"]), (0, 0, 5))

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

    def test_diagnostics_preserve_combined_usage_coverage_and_segment_fingerprints(self):
        chat = normalize_usage({"prompt_tokens": 7, "completion_tokens": 1,
                                "prompt_tokens_details": {"cached_tokens": 0, "cache_creation_tokens": 0}})
        summary = normalize_usage({"input_tokens": 40, "cache_read_input_tokens": 30,
                                   "output_tokens": 5}, anthropic=True)
        totals = accumulate_usage([summary, chat])
        diagnostics = {**chat, "turn_usage": totals, "summary_requests": 1,
                       "summary_estimated_tokens": 6555, "summary_covered_messages": 280,
                       "context_fingerprints": {"summary": "d75a28e32f0c"}}
        self.add_reply("openai_compatible", "model-a", diagnostics)
        row = self.storage.recent_reply_metrics()[0]
        self.assertEqual(row["cache_creation_input_tokens"], 0)
        self.assertEqual(row["summary_covered_messages"], 280)
        self.assertEqual(row["context_fingerprints"], diagnostics["context_fingerprints"])
        self.assertEqual(row["turn_usage"]["total_tokens"], 83)
        self.assertIsNone(row["turn_usage"]["cache_creation_input_tokens"])
        self.assertEqual(row["turn_usage"]["reported_tokens"]["cache_creation_input_tokens"], 0)


    def test_local_calendar_day_does_not_use_utc_midnight(self):
        message_id = self.add_reply("codex", "model-a", {
            "input_tokens": 10, "cached_input_tokens": 5,
        })
        with self.storage._database() as db:
            db.execute(
                "UPDATE reply_metrics SET recorded_at = ? WHERE assistant_message_id = ?",
                ("2026-01-01T23:30:00Z", message_id),
            )
        utc = self.storage.usage_overview(0, tz_name="UTC")
        tokyo = self.storage.usage_overview(0, tz_name="Asia/Tokyo")
        self.assertEqual([row["day"] for row in utc["days"]], ["2026-01-01"])
        self.assertEqual([row["day"] for row in tokyo["days"]], ["2026-01-02"])
        self.assertEqual(tokyo["time_zone"], "Asia/Tokyo")
        self.assertEqual(tokyo["summary"]["cache_hit_percent"], 50.0)

    def test_calendar_grouping_accounts_for_daylight_saving(self):
        first = self.add_reply("codex", "model-a", {
            "input_tokens": 10, "cached_input_tokens": 2,
        })
        second = self.add_reply("codex", "model-a", {
            "input_tokens": 20, "cached_input_tokens": 10,
        })
        with self.storage._database() as db:
            db.execute(
                "UPDATE reply_metrics SET recorded_at = ? WHERE assistant_message_id = ?",
                ("2026-03-08T04:30:00Z", first),
            )
            db.execute(
                "UPDATE reply_metrics SET recorded_at = ? WHERE assistant_message_id = ?",
                ("2026-03-08T07:30:00Z", second),
            )
        ny = self.storage.usage_overview(0, tz_name="America/New_York")
        self.assertEqual([row["day"] for row in ny["days"]],
                         ["2026-03-07", "2026-03-08"])
        self.assertEqual([row["replies"] for row in ny["days"]], [1, 1])
        self.assertEqual(len(self.storage.usage_overview(0, tz_name="UTC")["days"]), 1)

    def test_bad_timezone_is_rejected(self):
        with self.assertRaises(ValueError):
            self.storage.usage_overview(30, tz_name="../../unknown")

    def test_metric_rows_follow_deletion_of_messages(self):
        self.add_reply("codex", "gpt-6", {"input_tokens": 20, "cached_input_tokens": 10})
        self.assertEqual(self.storage.usage_overview(0)["summary"]["replies"], 1)
        self.storage.delete_conversation("c1")
        self.assertEqual(self.storage.usage_overview(0)["summary"]["replies"], 0)
        self.assertEqual(self.storage.recent_reply_metrics(), [])


if __name__ == "__main__":
    unittest.main()
