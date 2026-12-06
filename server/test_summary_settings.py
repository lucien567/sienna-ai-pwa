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
        self.assertEqual(default["trigger_tokens"], 40_000)
        self.assertEqual(default["recent_tokens"], 12_000)
        self.assertEqual(default["target_tokens"], 2_000)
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
