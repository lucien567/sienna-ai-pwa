import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from server.storage import ChatStorage


class ChatStorageTest(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary_directory.name) / "relay.db"
        self.storage = ChatStorage(self.path)

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_preserves_existing_schema_and_conversation_history(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript(
                """
                CREATE TABLE messages (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  conversation_id TEXT NOT NULL,
                  sender_id TEXT NOT NULL,
                  role TEXT NOT NULL,
                  text TEXT NOT NULL,
                  created_at TEXT NOT NULL
                );
                CREATE TABLE conversations (
                  id TEXT PRIMARY KEY,
                  codex_thread_id TEXT NOT NULL
                );
                INSERT INTO messages
                  (conversation_id, sender_id, role, text, created_at)
                VALUES ('old', 'sienna', 'user', '旧消息', '2026-09-29T00:00:00.000Z');
                """
            )

        self.storage.initialize()

        conversation = self.storage.get_conversation("old")
        messages = self.storage.history("old", 0, 20)
        self.assertEqual(conversation["provider_id"], "codex")
        self.assertEqual(messages[0]["text"], "旧消息")
        self.assertEqual(messages[0]["attachments"], "[]")

    def test_conversation_message_and_attachment_lifecycle(self):
        self.storage.bind_conversation("main", "codex", "codex")
        user = self.storage.save_message(
            "main",
            "sienna",
            "codex",
            "user",
            "你好",
            [{"url": "/relay/uploads/shared.png"}],
        )
        self.storage.save_message(
            "main",
            "lucien",
            "codex",
            "assistant",
            "我在。",
            [],
        )
        self.storage.bind_conversation("other", "codex", "codex")
        self.storage.save_message(
            "other",
            "sienna",
            "codex",
            "user",
            "共享附件",
            [{"url": "/relay/uploads/shared.png"}, {"url": "/relay/uploads/only-other.png"}],
        )

        self.assertEqual([item["text"] for item in self.storage.history("main", 0, 20)], ["你好", "我在。"])
        self.assertEqual(self.storage.history_before("main", user["id"] + 1, 20)[0]["text"], "你好")
        self.assertEqual(self.storage.list_conversations()[0]["id"], "other")

        self.storage.rename_conversation("main", "我们的聊天")
        self.storage.switch_provider("main", "codex", "codex")
        self.storage.save_conversation_state("main", "thread-1", "codex", "codex")
        conversation = self.storage.get_conversation("main")
        self.assertEqual(conversation["title"], "我们的聊天")
        self.assertEqual(conversation["codex_thread_id"], "thread-1")
        self.assertEqual(conversation["memory_loaded"], 1)

        self.assertEqual(self.storage.delete_conversation("other"), ["/relay/uploads/only-other.png"])
        self.assertIsNone(self.storage.get_conversation("other"))
        self.assertEqual(json.loads(self.storage.history("main", 0, 20)[0]["attachments"])[0]["url"], "/relay/uploads/shared.png")


if __name__ == "__main__":
    unittest.main()
