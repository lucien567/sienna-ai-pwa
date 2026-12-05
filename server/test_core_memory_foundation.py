import tempfile
import unittest
from pathlib import Path

from server.storage import ChatStorage
from server.model_input import ModelInput, reference_blocks


class CoreMemoryFoundationTests(unittest.TestCase):
    def test_empty_store_and_invalid_source(self):
        with tempfile.TemporaryDirectory() as directory:
            storage = ChatStorage(Path(directory) / "chat.sqlite")
            self.assertEqual(storage.core_memories(), [])
            with self.assertRaises(ValueError):
                storage.write_core_memory("我重视坦诚。", "新的认知", [999])
            self.assertEqual(storage.core_memories(), [])
            self.assertEqual(ChatStorage(storage.path).core_memories(), [])

    def test_core_context_is_separate_from_recall(self):
        value = ModelInput(None, (), None, None, "", "", "", (), None, (
            {"classification": "core_memory", "selection_status": "selected",
             "injected_text": "我重视坦诚。"},
            {"classification": "native_long_term_memory", "selection_status": "selected",
             "injected_text": "普通经历"},
        ))
        blocks = reference_blocks(value)
        self.assertEqual(value.native_memory_text, "普通经历")
        self.assertIn("我重视坦诚。", blocks[0])
        self.assertIn("普通经历", blocks[1])
