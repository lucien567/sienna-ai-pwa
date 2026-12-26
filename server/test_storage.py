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

    def test_memory_write_preserves_new_details_and_distinct_sources(self):
        first = self.storage.save_message("main", "sienna", "codex", "user", "第一次经历", [])
        second = self.storage.save_message("main", "sienna", "codex", "user", "第二次经历", [])
        body = "今天我和 Sienna 在窗边聊了很久，享受这种安静陪伴的感觉。"
        record = {"content": body, "metadata": {"memory_type": "memory", "mood": "warm", "weight": .7, "pinned": True},
                  "source_ids": [first["id"]]}
        original, = self.storage.write_rock_records([record])
        retry, = self.storage.write_rock_records([record])
        self.assertEqual(retry["id"], original["id"])
        richer, = self.storage.write_rock_records([{**record, "content": body + "后来下雨了。"}])
        repeated, = self.storage.write_rock_records([{**record, "source_ids": [second["id"]]}])
        self.assertEqual(len({original["id"], richer["id"], repeated["id"]}), 3)
        self.assertEqual(richer["content"], body + "后来下雨了。")
        self.assertEqual(repeated["weight"], .7)
        self.assertTrue(repeated["pinned"])
        self.assertEqual(repeated["occurred_at"], second["created_at"])
        self.assertEqual([row["message_id"] for row in self.storage.memory_sources(original["id"])], [first["id"]])
        self.assertEqual([row["message_id"] for row in self.storage.memory_sources(repeated["id"])], [second["id"]])

    def test_feels_with_new_intensity_or_sources_are_separate(self):
        first = self.storage.save_message("main", "sienna", "codex", "user", "第一次感受", [])
        second = self.storage.save_message("main", "sienna", "codex", "user", "第二次感受", [])
        record = {"content": "我感受到温暖。", "metadata": {"memory_type": "feel", "mood": "warm", "intensity": 3},
                  "source_ids": [first["id"]]}
        original, = self.storage.write_rock_records([record])
        changed, = self.storage.write_rock_records([{**record, "metadata": {**record["metadata"], "intensity": 8}}])
        repeated, = self.storage.write_rock_records([{**record, "source_ids": [second["id"]]}])
        self.assertEqual(len({original["id"], changed["id"], repeated["id"]}), 3)
        self.assertEqual(changed["intensity"], 8)

    def test_identical_source_set_is_order_independent(self):
        first = self.storage.save_message("main", "sienna", "codex", "user", "第一句", [])
        second = self.storage.save_message("main", "sienna", "codex", "user", "第二句", [])
        record = {"content": "我记得这段话。", "metadata": {"memory_type": "memory", "mood": "calm"},
                  "source_ids": [first["id"], second["id"]]}
        original, = self.storage.write_rock_records([record])
        retry, = self.storage.write_rock_records([{**record, "source_ids": [second["id"], first["id"]]}])
        self.assertEqual(retry["id"], original["id"])
        distinct, = self.storage.write_rock_records([{**record, "source_ids": [second["id"]]}])
        self.assertNotEqual(distinct["id"], original["id"])

    def test_identical_retry_reuses_legacy_primary_source(self):
        message = self.storage.save_message("main", "sienna", "codex", "user", "旧来源", [])
        original = self.storage.create_memory("旧记录", message["id"])
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM memory_sources WHERE memory_id=?", (original["id"],))
        retry = self.storage.create_memory("旧记录", message["id"])
        self.assertEqual(retry["id"], original["id"])

    def test_independent_sourceless_writes_are_not_merged(self):
        first = self.storage.create_memory("相同的记录")
        second = self.storage.create_memory("相同的记录")
        self.assertNotEqual(first["id"], second["id"])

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
        with closing(sqlite3.connect(self.path)) as db:
            conversation_columns = {row[1] for row in db.execute("PRAGMA table_info(conversations)")}
            message_columns = {row[1] for row in db.execute("PRAGMA table_info(messages)")}
        self.assertEqual(conversation["provider_id"], "codex")
        self.assertEqual(messages[0]["text"], "旧消息")
        self.assertEqual(messages[0]["attachments"], "[]")
        self.assertIn("context_state", conversation_columns)
        self.assertIn("reply_to_message_id", message_columns)
        self.assertIn("reply_status", message_columns)

    def test_migrates_and_round_trips_context_state_without_changing_messages(self):
        self.storage.bind_conversation("main", "codex", "codex")
        original_attachments = json.dumps(
            [{"url": "/relay/uploads/reference.png", "name": "reference.png"}],
            ensure_ascii=False,
        )
        first = self.storage.save_message(
            "main",
            "sienna",
            "codex",
            "user",
            "第一条",
            json.loads(original_attachments),
        )
        self.storage.save_message("main", "lucien", "codex", "assistant", "收到", [])
        current = self.storage.save_message("main", "sienna", "codex", "user", "现在这条", [])
        self.storage.save_message("main", "lucien", "codex", "assistant", "不应加载", [])
        state = {
            "version": 1,
            "capsule": {"items": [], "bridge": ""},
            "covered_through_message_id": first["id"],
            "rotations_since_rebuild": 1,
            "updated_at": "2026-09-30T10:00:00Z",
        }

        self.storage.save_context_state("main", state)
        messages, loaded_state = self.storage.load_projection_inputs("main", current["id"])

        self.assertEqual([row["id"] for row in messages], [first["id"], first["id"] + 1, current["id"]])
        self.assertEqual(loaded_state, state)
        self.assertEqual(messages[0]["attachments"], original_attachments)
        self.assertEqual(len(self.storage.history("main", 0, 20)), 4)


    def test_projection_load_rejects_wrong_current_message_and_ignores_bad_state(self):
        self.storage.bind_conversation("main", "codex", "codex")
        user = self.storage.save_message("main", "sienna", "codex", "user", "你好", [])
        assistant = self.storage.save_message("main", "lucien", "codex", "assistant", "我在", [])
        self.storage.bind_conversation("other", "codex", "codex")
        other_user = self.storage.save_message("other", "sienna", "codex", "user", "别处", [])
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE conversations SET context_state = 'not-json' WHERE id = 'main'")

        messages, state = self.storage.load_projection_inputs("main", user["id"])

        self.assertEqual([row["id"] for row in messages], [user["id"]])
        self.assertIsNone(state)
        with self.assertRaises(LookupError):
            self.storage.load_projection_inputs("main", 999_999)
        with self.assertRaises(LookupError):
            self.storage.load_projection_inputs("main", other_user["id"])
        with self.assertRaises(ValueError):
            self.storage.load_projection_inputs("main", assistant["id"])

    def test_messages_through_returns_the_latest_window_in_chronological_order(self):
        self.storage.bind_conversation("main", "codex", "codex")
        rows = [
            self.storage.save_message("main", "sienna", "codex", "user", str(index), [])
            for index in range(5)
        ]

        result = self.storage.messages_through("main", rows[-1]["id"], limit=3)

        self.assertEqual([row["text"] for row in result], ["2", "3", "4"])

    def test_history_pages_start_with_latest_200_and_page_back_without_gaps(self):
        self.storage.bind_conversation("main", "codex", "codex")
        rows = [
            self.storage.save_message("main", "sienna", "codex", "user", str(index), [])
            for index in range(300)
        ]

        latest, has_more = self.storage.history_page("main", None, 200)
        older, older_has_more = self.storage.history_page("main", latest[0]["id"], 200)

        self.assertEqual([row["text"] for row in latest], [str(index) for index in range(100, 300)])
        self.assertTrue(has_more)
        self.assertEqual([row["text"] for row in older], [str(index) for index in range(100)])
        self.assertFalse(older_has_more)
        self.assertEqual([row["id"] for row in older + latest], [row["id"] for row in rows])

    def test_history_before_returns_latest_provider_context_in_order(self):
        self.storage.bind_conversation("main", "codex", "codex")
        rows = [
            self.storage.save_message("main", "sienna", "codex", "user", str(index), [])
            for index in range(300)
        ]

        result = self.storage.history_before("main", rows[-1]["id"], 200)

        self.assertEqual([row["text"] for row in result], [str(index) for index in range(99, 299)])

    def test_truncate_conversation_history_is_scoped_and_resets_provider_context(self):
        self.storage.bind_conversation("main", "codex", "codex")
        first = self.storage.save_message("main", "sienna", "codex", "user", "第一问", [])
        self.storage.save_message("main", "lucien", "codex", "assistant", "第一答", [], first["id"])
        target = self.storage.save_message("main", "sienna", "codex", "user", "要改的消息", [])
        self.storage.save_message("main", "lucien", "codex", "assistant", "旧回答", [], target["id"])
        self.storage.save_conversation_state("main", "thread-before-truncate", "codex", "codex")
        self.storage.save_context_state("main", {
            "version": 2, "capsule": {"text": "旧摘要"},
            "covered_through_message_id": target["id"],
            "rotations_since_rebuild": 1, "updated_at": "2026-12-01T00:00:00Z",
        })

        self.storage.bind_conversation("other", "codex", "codex")
        other = self.storage.save_message("other", "sienna", "codex", "user", "别的会话", [])

        later_count = self.storage.truncate_conversation_from(
            "main", target["id"], expected_later_count=1,
        )

        self.assertEqual(later_count, 1)
        self.assertEqual([row["text"] for row in self.storage.history("main", 0, 20)], ["第一问", "第一答"])
        self.assertEqual(self.storage.message_by_id(other["id"])["text"], "别的会话")
        conversation = self.storage.get_conversation("main")
        self.assertEqual(conversation["codex_thread_id"], "")
        self.assertEqual(conversation["memory_loaded"], 0)
        self.assertIsNone(conversation["context_state"])

    def test_history_truncation_preserves_only_unaffected_summary_segments(self):
        from server.context_projection import summary_segment, summary_state, validated_summary_state
        self.storage.bind_conversation("main", "codex", "codex")
        rows = [self.storage.save_message("main", "sienna" if i % 2 == 0 else "lucien", "codex",
                                          "user" if i % 2 == 0 else "assistant", str(i), []) for i in range(7)]
        segments = [summary_segment(rows[i]["id"], rows[i+1]["id"], {"text": str(i)}) for i in (0,2,4)]
        state = summary_state(segments)
        self.assertTrue(self.storage.save_context_state_if_unchanged("main", "", state))
        raw = self.storage.get_conversation("main")["context_state"]
        self.assertNotIn("capsule", json.loads(raw))  # joined text is derived on read
        self.storage.truncate_conversation_from("main", rows[-1]["id"], 0)
        self.assertEqual(self.storage.get_conversation("main")["context_state"], raw)
        self.storage.truncate_conversation_from("main", rows[2]["id"], 3)
        retained = json.loads(self.storage.get_conversation("main")["context_state"])
        self.assertEqual(retained["segments"], segments[:1])
        replacement = self.storage.save_message("main", "sienna", "codex", "user", "replacement", [])
        messages, stored = self.storage.load_projection_inputs("main", replacement["id"])
        self.assertIsNotNone(validated_summary_state(messages, stored))
        self.assertFalse(self.storage.save_context_state_if_unchanged("main", raw, state))

    def test_summary_save_uses_projected_multibubble_boundary(self):
        from server.context_projection import summary_segment, summary_state, validated_summary_state

        self.storage.bind_conversation("main", "codex", "codex")
        with self.storage._database() as db:
            db.execute("INSERT INTO sqlite_sequence(name, seq) VALUES ('messages', 1839)")
        first = self.storage.save_message("main", "lucien", "codex", "assistant", "Previous", [])
        for index in range(2):
            last_bubble = self.storage.save_message(
                "main", "sienna", "codex", "user", str(index), [],
                presentation={"turn_id": "grouped", "turn_index": index},
            )
        latest = self.storage.save_message("main", "sienna", "codex", "user", "Latest", [])
        self.assertEqual((first["id"], last_bubble["id"]), (1840, 1842))
        old = summary_state([summary_segment(1840, 1840, {"text": "Old summary"})])
        self.assertTrue(self.storage.save_context_state_if_unchanged("main", "", old))
        expected = self.storage.get_conversation("main")["context_state"]
        updated = summary_state([*old["segments"], summary_segment(1842, 1842, {"text": "New summary"})])
        self.assertTrue(self.storage.save_context_state_if_unchanged("main", expected, updated))
        messages, stored = self.storage.load_projection_inputs("main", latest["id"])
        self.assertEqual([row["id"] for row in messages], [1840, 1842, 1843])
        self.assertIsNotNone(validated_summary_state(messages, stored))
        self.assertFalse(self.storage.save_context_state_if_unchanged("main", expected, old))

    def test_truncate_conversation_history_rejects_stale_confirmation(self):
        self.storage.bind_conversation("main", "codex", "codex")
        target = self.storage.save_message("main", "sienna", "codex", "user", "保留到确认", [])
        self.storage.save_message("main", "lucien", "codex", "assistant", "后来新增", [], target["id"])

        with self.assertRaisesRegex(ValueError, "history changed"):
            self.storage.truncate_conversation_from("main", target["id"], expected_later_count=0)

        self.assertEqual(len(self.storage.history("main", 0, 20)), 2)

    def test_messages_between_uses_time_and_message_boundaries(self):
        self.storage.bind_conversation("main", "codex", "codex")
        rows = [
            self.storage.save_message("main", "sienna", "codex", "user", str(index), [])
            for index in range(4)
        ]
        with closing(sqlite3.connect(self.path)) as db, db:
            for row, created_at in zip(rows, (
                "2026-10-07T15:59:59Z",
                "2026-10-07T16:00:00Z",
                "2026-10-08T03:00:00Z",
                "2026-10-08T16:00:00Z",
            )):
                db.execute("UPDATE messages SET created_at = ? WHERE id = ?", (created_at, row["id"]))

        result = self.storage.messages_between(
            "main", "2026-10-07T16:00:00Z", "2026-10-08T16:00:00Z", rows[2]["id"],
        )

        self.assertEqual([row["text"] for row in result], ["1", "2"])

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
