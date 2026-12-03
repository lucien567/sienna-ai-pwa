import unittest
from datetime import datetime, timezone
from server.memory_recall import breath_terms, cooldown_seconds, _eligible

class BreathRules(unittest.TestCase):
    def test_cooldown(self):
        self.assertEqual(cooldown_seconds({"surface_count":20}), 5400)
        self.assertEqual(cooldown_seconds({"memory_type":"dream","surface_count":0}),7200)
    def test_stopwords(self):
        self.assertEqual(breath_terms("什么 时候 记得"), [])
    def test_hot(self):
        row = {"content":"想念往事", "mood":"yearn"}
        now = datetime.now(timezone.utc)
        self.assertFalse(_eligible(row,"技术问题",[],.8,now,False))
        self.assertTrue(_eligible(row,"技术问题",[],.85,now,False))
