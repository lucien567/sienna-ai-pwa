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
            "正文 [message_id=20 sender_id=sienna]仍在。\n`[message_id=18 sender_id=lucien]`\n"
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
        expected = f"正文 {stamped}继续。\n`{joined}`"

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


    def test_compact_api_headers_keep_id_and_utc_minutes_only_for_ordinary_dialogue(self):
        row = {"id": 527, "role": "user", "sender_id": "sienna", "conversation_id": "main",
               "created_at": "2026-12-05T20:38:49.044249+08:00", "text": "你好"}
        self.assertEqual(provider_message_text(row, compact=True), "[ID=527 2026-12-05T12:38Z]\n你好")
        assistant = dict(row, role="assistant", sender_id="lucien", text="我在")
        self.assertEqual(provider_message_text(assistant, compact=True), "[ID=527 2026-12-05T12:38Z]\n我在")
        self.assertIn("sender_id=sienna", provider_message_text(row))
        self.assertIn("role=user sender_id=sienna", serialize_message(row))
        self.assertEqual(serialize_message(row, compact=True), "[ID=527 2026-12-05T12:38Z Sienna]\n你好")
        self.assertEqual(serialize_message(assistant, compact=True), "[ID=527 2026-12-05T12:38Z Lucien]\n我在")
        for special in (dict(row, sender_id="xinchao-bridge-cabin"),
                        dict(row, source_type="xinchao_bridge"),
                        dict(row, conversation_id="reading-1"),
                        dict(row, created_at="unknown")):
            self.assertEqual(provider_message_text(special, compact=True), provider_message_text(special))
            self.assertEqual(serialize_message(special, compact=True), serialize_message(special))
        self.assertEqual(row["created_at"], "2026-12-05T20:38:49.044249+08:00")

    def test_compact_header_echo_filter_preserves_code_and_user_text(self):
        compact = "[ID=527 2026-12-05T12:38Z]"
        legacy = "[message_id=18 sender_id=lucien]"
        code = chr(96) + compact + chr(96)
        named = "[ID=528 2026-12-05T12:39Z Lucien]"
        raw = f"{compact}\n{legacy}\n{named}\n正文 {compact}继续。\n{code}\n[ID=527]"
        expected = f"正文 {compact}继续。\n{code}\n[ID=527]"
        self.assertEqual(strip_reply_headers(raw), expected)
        stream = ReplyHeaderFilter()
        self.assertEqual("".join(stream.feed(char) for char in raw) + stream.finish(), expected)
        self.assertEqual(public_message({"id": 1, "role": "user", "sender_id": "sienna",
                                         "conversation_id": "main", "created_at": "2026-12-05T12:38:00Z", "text": raw})["text"], raw)

    def test_legacy_capsule_preserves_inline_headers_and_stored_evidence(self):
        stored = {"items": [{"text": "旧内容 [message_id=18 sender_id=lucien]", "source_message_ids": [18]}],
                  "bridge": "接续说明"}
        main = {"conversation_id": "main"}
        projection = ProjectionResult(stored, [main], None, "plain")
        injected = build_model_input(projection, {}).capsule

        self.assertEqual(injected["items"], stored["items"])
        self.assertIn("[message_id=18 sender_id=lucien]", stored["items"][0]["text"])
        reading = ProjectionResult(stored, [{"conversation_id": "reading-1"}], None, "plain")
        self.assertEqual(build_model_input(reading, {}).capsule, stored)


    def test_inline_references_survive_summary_and_assistant_history(self):
        compact = "[ID=527 2026-12-05T12:38Z Sienna]"
        note = f"我们商量把消息头改成 {compact}，方便追溯。"
        projection = ProjectionResult({"text": note}, [{"conversation_id": "main"}], None, "plain")
        self.assertEqual(build_model_input(projection, {}).capsule, {"text": note})
        row = {"id": 528, "role": "assistant", "sender_id": "lucien",
               "conversation_id": "main", "created_at": "2026-12-05T12:39:00Z", "text": note}
        self.assertEqual(public_message(row)["text"], note)
        self.assertTrue(provider_message_text(row, compact=True).endswith(note))

    def test_timestamp_is_preserved_for_model_and_hidden_if_echoed(self):
        row = {"id": 7, "role":"user", "sender_id":"sienna", "created_at":"2026-12-04T09:00:00Z", "text":"昨天的事情"}
        serialized = serialize_message(row)
        self.assertIn("created_at=2026-12-04T09:00:00Z", serialized)
        self.assertEqual(strip_reply_headers(serialized), row["text"])
