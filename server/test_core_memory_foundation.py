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

    def test_core_history_can_expose_existing_merge_operations(self):
        with tempfile.TemporaryDirectory() as directory:
            storage = ChatStorage(Path(directory) / "chat.sqlite")
            source = storage.save_message("main", "sienna", "codex", "user", "原话", [])
            target = storage.write_core_memory("第一条认知", "初次形成", [source["id"]])
            other = storage.write_core_memory("第二条认知", "独立形成", [source["id"]])
            storage.write_core_memory(
                "合并后的认知", "来自同一段经历", [source["id"]],
                memory_id=target["id"], expected_version=target["version"],
                operation="merge", merge_id=other["id"], merge_version=other["version"],
            )
            storage.write_core_memory(
                "修订后的认知", "有了新的理解", [source["id"]],
                memory_id=target["id"], expected_version=target["version"] + 1,
            )
            for notification in storage.pending_core_notifications():
                storage.mark_core_notification_delivered(notification["id"])
            history = storage.core_memory_history(target["id"], include_operations=True)
            self.assertEqual([(row["content"], row["operation"]) for row in history],
                             [("修订后的认知", "write"), ("合并后的认知", "merge"),
                              ("第一条认知", "write")])
            archived = storage.core_memory_history(other["id"], include_operations=True)[0]
            self.assertEqual((archived["active"], archived["operation"], archived["reason"]),
                             (0, "merge", "来自同一段经历"))
            self.assertNotIn("operation", storage.core_memory_history(other["id"])[0])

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
