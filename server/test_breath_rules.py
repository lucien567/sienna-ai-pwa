import unittest
from server.memory_recall import breath_terms

class BreathRules(unittest.TestCase):
    def test_stopwords(self):
        self.assertEqual(breath_terms("什么 时候 记得"), [])
