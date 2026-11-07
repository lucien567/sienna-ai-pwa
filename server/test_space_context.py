import tempfile
import unittest
from pathlib import Path

from server.reading import ReadingLibrary
from server.space_context import ActionStreamFilter, SpaceContinuity
from server.storage import ChatStorage


class SpaceContinuityTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        path = Path(self.directory.name) / "home.db"
        self.storage = ChatStorage(path)
        self.reading = ReadingLibrary(path)
        self.continuity = SpaceContinuity(self.storage, self.reading)

    def test_room_switch_uses_real_messages_without_copying_them_into_target_history(self):
        book = self.reading.add("窄门.txt", ("爱与自由之间的选择。" * 80).encode())
        self.storage.save_message(
            "reading-" + book["id"], "sienna", "codex", "user", "上次读到这里。", [],
            turn_context=f"书名：窄门\n已读进度：100/{book['length']}",
        )
        chat_user = self.storage.save_message("main", "sienna", "codex", "user", "自由不该以放弃自己为代价。", [])
        self.storage.save_message(
            "main", "lucien", "codex", "assistant", "这让我想到《窄门》，我想和你争论一下。", [],
            reply_to_message_id=chat_user["id"],
        )
        other = self.reading.add("别的书.txt", "另一间书房的记录。".encode())
        self.storage.save_message(
            "reading-" + other["id"], "sienna", "codex", "user", "这不是当前书。", [],
            turn_context=f"已读进度：1/{other['length']}",
        )
        self.reading.update_position(book["id"], 500)
        reading_user = self.storage.save_message(
            "reading-" + book["id"], "sienna", "codex", "user", "你刚才想反驳我什么？", [],
            turn_context=f"书名：窄门\n已读进度：500/{book['length']}",
        )
        context = self.continuity.context(
            "reading-" + book["id"], int(reading_user["id"]), "你刚才想反驳我什么？",
        )
        self.assertIn("自由不该以放弃自己为代价", context)
        self.assertIn(f'"source_id":"{chat_user["id"]}"', context)
        self.assertEqual(
            [row["text"] for row in self.storage.history("reading-" + book["id"], 0, 20)],
            ["上次读到这里。", "你刚才想反驳我什么？"],
        )

    def test_return_to_chat_bridges_reading_and_related_sources_are_read_bounded(self):
        prior = self.storage.save_message("main", "sienna", "codex", "user", "我们先去读一会儿。", [])
        self.storage.save_message("main", "lucien", "codex", "assistant", "走。", [], reply_to_message_id=prior["id"])
        text = "她做出这个选择时很生气。UNREAD_ENDING"
        book = self.reading.add("选择.txt", text.encode())
        boundary = text.index("UNREAD_ENDING")
        self.reading.update_position(book["id"], boundary)
        reading_user = self.storage.save_message(
            "reading-" + book["id"], "sienna", "codex", "user", "我当时也特别生气。", [],
            turn_context=f"已读进度：{boundary}/{len(text)}",
        )
        self.storage.save_message(
            "reading-" + book["id"], "lucien", "codex", "assistant", "我记得这股气。", [],
            reply_to_message_id=reading_user["id"],
        )
        current = self.storage.save_message("main", "sienna", "codex", "user", "然后我当时真的特别生气。", [])
        context = self.continuity.context("main", int(current["id"]), str(current["text"]))
        self.assertIn("我当时也特别生气", context)
        self.assertNotIn("UNREAD_ENDING", context)

    def test_bookshelf_alone_does_not_emit_cross_space_context(self):
        self.reading.add("书架里的一本书.txt", "只是书架状态。".encode())
        current = self.storage.save_message("main", "sienna", "codex", "user", "今天天气不错。", [])
        context = self.continuity.context("main", int(current["id"]), str(current["text"]))
        self.assertEqual(context, "")

    def test_bridge_sources_keep_transport_identity_and_user_origin(self):
        cabin = self.storage.save_message(
            "main", "xinchao-bridge-cabin", "codex", "user",
            "【小屋桥·互动】刚刚给了你一个拥抱", [],
        )
        self_signal = self.storage.save_message(
            "main", "xinchao-bridge-self-signal", "codex", "user",
            "【心潮】忽然很想她。", [],
        )

        cabin_source = self.continuity._message_source(cabin)
        self_source = self.continuity._message_source(self_signal)

        self.assertEqual(cabin_source["speaker"], "Xinchao Bridge")
        self.assertEqual(cabin_source["sender_id"], "xinchao-bridge-cabin")
        self.assertTrue(cabin_source["user_originated"])
        self.assertEqual(self_source["speaker"], "Xinchao")
        self.assertEqual(self_source["sender_id"], "xinchao-bridge-self-signal")
        self.assertFalse(self_source["user_originated"])

    def test_model_actions_are_optional_validated_metadata(self):
        book = self.reading.add("窄门.txt", "真实原文。".encode())
        source = self.storage.save_message("main", "sienna", "codex", "user", "真实说过的话", [])
        raw = (
            "走，咱们去书房。\n"
            "<home-actions>"
            f"[{{\"type\":\"reading_invite\",\"book_id\":\"{book['id']}\"}},"
            f"{{\"type\":\"source_quote\",\"source_type\":\"message\",\"source_id\":\"{source['id']}\"}}]"
            "</home-actions>"
        )
        visible, presentation = self.continuity.present_reply(raw)
        self.assertEqual(visible, "走，咱们去书房。")
        self.assertEqual([item["type"] for item in presentation["actions"]], ["reading_invite", "source_quote"])
        self.assertEqual(presentation["actions"][1]["text"], "真实说过的话")
        invalid, empty = self.continuity.present_reply(
            "先聊聊。<home-actions>[{\"type\":\"reading_invite\",\"book_id\":\"missing\"}]</home-actions>"
        )
        self.assertEqual((invalid, empty), ("先聊聊。", {}))
        self.assertEqual(
            self.continuity.present_reply("自然回复<home-actions>broken"),
            ("自然回复", {}),
        )

    def test_stream_filter_never_exposes_private_action_block(self):
        stream = ActionStreamFilter()
        visible = "".join([
            stream.feed("一起去看"),
            stream.feed("看。\n<home-act"),
            stream.feed("ions>[{\"type\":\"reading_invite\"}]</home-actions>"),
            stream.finish(),
        ])
        self.assertEqual(visible, "一起去看看。\n")
        self.assertNotIn("home-actions", visible)


if __name__ == "__main__":
    unittest.main()
