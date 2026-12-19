import tempfile
import unittest
from pathlib import Path

from server.storage import ChatStorage
from server.summary_settings import DEFAULT_SUMMARY_RULES, _CONTINUITY_SUMMARY_RULES, normalize_summary_settings


class SummarySettingsTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.storage = ChatStorage(Path(self.root.name) / "summary.sqlite3")
        self.storage.initialize()

    def tearDown(self):
        self.root.cleanup()

    def test_defaults_and_global_settings_round_trip(self):
        default = self.storage.get_summary_settings()
        self.assertTrue(default["enabled"])
        self.assertEqual(default["trigger_tokens"], 25_000)
        self.assertEqual(default["recent_tokens"], 12_000)
        self.assertEqual(default["target_tokens"], 3_000)
        self.assertEqual(default["capacity_tokens"], 25_000)
        self.assertEqual(default["chunk_tokens"], 25_000)
        self.assertEqual(default["output_safety_tokens"], 12_000)
        self.assertEqual(default["base_rules"], DEFAULT_SUMMARY_RULES)
        self.assertEqual(default["model_provider"], "follow")

        custom = dict(default, target_tokens=4_000, recent_tokens=16_000,
                      model_provider="codex", model="my-model",
                      base_rules="请保留双方重要原话和讨论背景")
        self.storage.set_summary_settings(custom)
        self.assertEqual(self.storage.get_summary_settings(), custom)
        # Reopening SQLite must preserve all user-edited preferences.
        again = ChatStorage(self.storage.path)
        self.assertEqual(again.get_summary_settings(), custom)

    def test_independent_limits_and_route_calibration(self):
        options = normalize_summary_settings({"trigger_tokens": 10000, "recent_tokens": 12000,
                                              "target_tokens": 8000, "capacity_tokens": 4000,
                                              "chunk_tokens": 25000, "output_safety_tokens": 6000})
        self.assertEqual(options["trigger_tokens"], 10000)
        self.assertEqual(options["capacity_tokens"], 4000)
        self.assertEqual(options["output_safety_tokens"], 6000)
        route = {"provider_id": "openai_compatible", "model": "a", "profile_id": "p", "destination_fingerprint": "d"}
        usage = {"input_tokens": 1300, "output_tokens": 100, "total_tokens": 1400,
                 "cached_input_tokens": 200, "cache_creation_input_tokens": 1000}
        for _ in range(2):
            self.storage.record_summary_input_sample(route, 1000, usage)
        self.assertEqual(self.storage.summary_input_scale(route), 1.0)
        self.storage.record_summary_input_sample(route, 1000, usage)
        self.assertEqual(self.storage.summary_input_scale(route), 1.3)
        self.assertEqual(self.storage.summary_input_scale(dict(route, model="b")), 1.0)
        self.assertEqual(self.storage.summary_input_scale(dict(route, provider_id="anthropic_compatible")), 1.0)
        self.storage.record_summary_input_sample(route, 1000, dict(usage, input_tokens=3000, total_tokens=9000))
        self.assertEqual(self.storage.summary_input_scale(route), 1.3)

    def test_only_unmodified_summary_default_gets_note_style_update(self):
        self.assertEqual(normalize_summary_settings({"base_rules": _CONTINUITY_SUMMARY_RULES})["base_rules"],
                         DEFAULT_SUMMARY_RULES)
        custom = _CONTINUITY_SUMMARY_RULES + "自定义偏好"
        self.assertEqual(normalize_summary_settings({"base_rules": custom})["base_rules"], custom)
        self.assertIn("不逐条标注消息编号", DEFAULT_SUMMARY_RULES)

    def test_conversation_specific_prompts_are_isolated(self):
        self.storage.bind_conversation("main", "codex", "codex")
        self.storage.bind_conversation("reading-test", "codex", "codex")
        self.storage.set_summary_additional_prompt("main", "保留共同玩笑")
        self.storage.set_summary_additional_prompt("reading-test", "保留对人物观点的分歧")
        self.assertEqual(
            self.storage.get_conversation("main")["summary_additional_prompt"], "保留共同玩笑",
        )
        self.assertEqual(
            self.storage.get_conversation("reading-test")["summary_additional_prompt"],
            "保留对人物观点的分歧",
        )


if __name__ == "__main__":
    unittest.main()
