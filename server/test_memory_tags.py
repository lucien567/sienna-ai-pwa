import unittest
from server.memory_tags import parse_memory_tag_slots, parse_memory_tags, near_duplicate, MemoryTagStreamFilter

class MemoryTagTests(unittest.TestCase):
    def test_defaults_and_slots(self):
        text = '<memory>{"body":"第一条","mood":"warm",}</memory><feel>{"body":"缺情绪"}</feel><knowledge>{"title":"知识","body":"第三条"}</knowledge>'
        slots = parse_memory_tag_slots(text, source_ids=[1])
        self.assertEqual(len(slots), 3)
        self.assertEqual(slots[0]["metadata"]["weight"], 0.5)
        self.assertIsNone(slots[1])
        self.assertEqual(slots[2]["content"], "第三条")

    def test_stream(self):
        f = MemoryTagStreamFilter()
        text = '前<feel>{"body":"秘密"}</feel>后'
        self.assertEqual("".join(f.feed(c) for c in text) + f.finish(), "前后")

    def test_sources(self):
        records, errors = parse_memory_tags('<memory>{"body":"记忆","mood":"warm","source_ids":[99]}</memory>', allowed_ids={1})
        self.assertEqual((records, errors), ([], 1))

    def test_similarity(self):
        self.assertTrue(near_duplicate("abcdefghijklmno", "abcdefghijklmnox"))
        self.assertFalse(near_duplicate("abcdef", "uvwxyz"))
