import unittest
from server.thoughts import validate_settings, parse_thoughts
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
