import unittest

from server.context_projection import ProjectionResult
from server.model_input import build_model_input, provider_message_text, serialize_message
from server.replies import public_message
from server.reply_headers import ReplyHeaderFilter, strip_reply_headers


class ReplyHeaderTest(unittest.TestCase):
    def test_streamed_and_final_text_drop_echoes_but_keep_markdown_code(self):
        raw = (
            "[message_id=18 sender_id=lucien] [message_id=19 role=assistant sender_id=lucien]\n"
            "正文 [message_id=20 sender_id=sienna]仍在。\n"
            "`[message_id=18 sender_id=lucien]`\n"
            "~~~text\n[message_id=18 sender_id=lucien]\n~~~\n"
            "[普通文字] 和 [message_id=not-a-header]。"
        )
        expected = (
            "正文 仍在。\n`[message_id=18 sender_id=lucien]`\n"
            "~~~text\n[message_id=18 sender_id=lucien]\n~~~\n"
            "[普通文字] 和 [message_id=not-a-header]。"
        )
        self.assertEqual(strip_reply_headers(raw), expected)
        stream = ReplyHeaderFilter()
        self.assertEqual("".join(stream.feed(char) for char in raw) + stream.finish(), expected)

    def test_echoed_decision_stamp_and_joined_fields_are_filtered(self):
        joined = "[message_id=7_sender_id=sienna]"
        stamped = "[message_id=18 sender_id=lucien decided_at=2026-12-04T09:00:00Z]"
        raw = f"{joined}\n正文 {stamped}继续。\n`{joined}`"
        expected = f"正文 继续。\n`{joined}`"

        self.assertEqual(strip_reply_headers(raw), expected)
        stream = ReplyHeaderFilter()
        self.assertEqual("".join(stream.feed(char) for char in raw) + stream.finish(), expected)
        user_row = {
            "id": 32, "role": "user", "sender_id": "sienna", "conversation_id": "main",
            "created_at": "now", "text": raw,
        }
        self.assertEqual(public_message(user_row)["text"], raw)

    def test_legacy_body_is_clean_but_real_serialized_headers_and_user_text_remain(self):
        row = {
            "id": 32, "sender_id": "lucien", "role": "assistant", "conversation_id": "main",
            "created_at": "now", "text": "[message_id=18 sender_id=lucien]\n原来的正文。",
            "presentation": '{"prose":"[message_id=18 sender_id=lucien] 界面正文。"}',
        }
        self.assertEqual(public_message(row)["text"], "界面正文。")
        self.assertEqual(provider_message_text(row), "[message_id=32 sender_id=lucien]\n原来的正文。")
        self.assertEqual(serialize_message(row), "[message_id=32 role=assistant sender_id=lucien]\n原来的正文。")
        self.assertIn("[message_id=18 sender_id=lucien]", serialize_message(dict(row, role="user")))
        self.assertIn("[message_id=18 sender_id=lucien]", row["text"])


    def test_legacy_capsule_is_filtered_for_injection_without_editing_stored_evidence(self):
        stored = {"items": [{"text": "旧内容 [message_id=18 sender_id=lucien]", "source_message_ids": [18]}],
                  "bridge": "接续说明"}
        main = {"conversation_id": "main"}
        projection = ProjectionResult(stored, [main], None, "plain")
        injected = build_model_input(projection, {}).capsule

        self.assertEqual(injected["items"], [{"text": "旧内容 ", "source_message_ids": [18]}])
        self.assertIn("[message_id=18 sender_id=lucien]", stored["items"][0]["text"])
        reading = ProjectionResult(stored, [{"conversation_id": "reading-1"}], None, "plain")
        self.assertEqual(build_model_input(reading, {}).capsule, stored)


    def test_timestamp_is_preserved_for_model_and_hidden_if_echoed(self):
        row = {"id": 7, "role":"user", "sender_id":"sienna", "created_at":"2026-12-04T09:00:00Z", "text":"昨天的事情"}
        serialized = serialize_message(row)
        self.assertIn("created_at=2026-12-04T09:00:00Z", serialized)
        self.assertEqual(strip_reply_headers(serialized), row["text"])
