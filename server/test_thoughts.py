import tempfile
import unittest
from pathlib import Path
from server.storage import ChatStorage
from server.thoughts import ThoughtPool, thought_instructions, validate_settings, parse_thoughts
from server.memory_tags import strip_memory_tags

class ThoughtTests(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(validate_settings({})["initial"], .30)
        with self.assertRaises(ValueError):
            validate_settings({"promotion": .1})
    def test_private(self):
        text = '你好<thought>{"action":"finish","id":1,"reason":"完成"}</thought>'
        self.assertEqual(strip_memory_tags(text), "你好")
        self.assertEqual(parse_thoughts(text)[0]["id"], 1)

    def test_short_thought_body_limit(self):
        self.assertIn("建议正文20～50字符", thought_instructions())
        self.assertNotIn("500", thought_instructions())
        with tempfile.TemporaryDirectory() as directory:
            pool = ThoughtPool(ChatStorage(Path(directory) / "relay.db"))
            pool.apply([{"action": "create", "body": "想" * 50,
                         "keywords": ["回忆"], "drive": "explore"}], "test-50")
            pool.apply([{"action": "create", "body": "念" * 51,
                         "keywords": ["回忆"], "drive": "explore"}], "test-51")
            pool.apply([{"action": "create", "body": "想她",
                         "keywords": ["陪伴"], "drive": "explore"}], "test-short")
            pool.apply([{"action": "create", "body": "远" * 500,
                         "keywords": ["远方"], "drive": "explore"}], "test-500")
            pool.apply([{"action": "create", "body": "近" * 501,
                         "keywords": ["近处"], "drive": "explore"}], "test-501")
            self.assertCountEqual([row["body"] for row in pool.list()],
                                  ["想" * 50, "念" * 51, "想她", "远" * 500])
