import unittest
from server.memory_recall import breath_terms, _eligible

class BreathRules(unittest.TestCase):
    def test_stopwords(self):
        self.assertEqual(breath_terms("什么 时候 记得"), [])
    def test_hot(self):
        row = {"content":"想念往事", "mood":"yearn"}
        self.assertFalse(_eligible(row,"技术问题",[],.8,False))
        self.assertTrue(_eligible(row,"技术问题",[],.85,False))
