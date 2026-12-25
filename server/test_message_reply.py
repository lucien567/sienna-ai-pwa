import tempfile
import unittest
from pathlib import Path

from server.message_reply import attach_replies
from server.model_input import serialize_message
from server.reply_headers import ReplyHeaderFilter
from server.storage import ChatStorage


class MessageReplyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = ChatStorage(Path(tmp.name) / "test.db")
        self.source = self.store.save_message("main", "sienna", "codex", "user", "晚安。早点睡", [])["id"]

    def test_selection_and_isolation(self):
        for room in ("main", "other"):
            row, = self.store.save_user_turn(room, "sienna", "codex", ["好"], [], "", "turn",
                                             reply_target=self.source, reply_excerpt="早点睡")
            prompt = serialize_message(row)
            self.assertEqual("早点睡" in prompt, room == "main")
            self.assertNotIn("晚安", prompt)

    def test_stream_and_bubble(self):
        raw = f'第一段\n\n<reply id="{self.source}"/>\n第二段'
        stream = ReplyHeaderFilter(replies=True)
        visible = "".join(stream.feed(c) for c in raw) + stream.finish()
        self.assertEqual(visible, "第一段\n\n第二段")
        with self.store._database() as db:
            data = {}
            self.assertEqual(attach_replies(db, "other", raw, data), visible)
            self.assertFalse(data)
            self.assertEqual(attach_replies(db, "main", raw, data), visible)
            self.assertEqual(data["message_replies"][0]["offset"], 5)
