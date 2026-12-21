"""Co-reading parser, local persistence, opt-in and context-boundary regression tests."""
import io
import json
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

from server.reading import ReadingError, ReadingLibrary, parse_book
from server.storage import ChatStorage


def small_epub() -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr(
            "META-INF/container.xml",
            '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" /></rootfiles></container>',
        )
        archive.writestr(
            "OEBPS/content.opf",
            '<package xmlns="http://www.idpf.org/2007/opf">'
            '<manifest><item id="c1" href="one.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="c2" href="two.xhtml" media-type="application/xhtml+xml"/></manifest>'
            '<spine><itemref idref="c1"/><itemref idref="c2"/></spine></package>',
        )
        archive.writestr("OEBPS/one.xhtml", "<html><body><h2>第一章</h2><p>很久以前</p><script>bad()</script></body></html>")
        archive.writestr("OEBPS/two.xhtml", "<html><body><p>第二章</p></body></html>")
    return output.getvalue()


class ReadingModelProgressTest(unittest.TestCase):
    def test_model_receives_percentage_and_retains_book_quote(self):
        from server.main import _reading_context
        from server.replies import _split_turn_context

        excerpt = "【已读原文开始】不是额外的提示。\n已读进度：3/4"
        stored = _reading_context({"title": "示例", "position": 9535, "length": 203499}, excerpt)
        application, quoted = _split_turn_context(stored)

        self.assertIn("已读进度：9535/203499", stored)
        self.assertIn("阅读进度：约 4%", quoted)
        self.assertNotIn("9535/203499", quoted)
        self.assertIn(excerpt, quoted)
        self.assertIn("需要表达进度时使用大致百分比", application)


class ReadingLibraryTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.library = ReadingLibrary(Path(self.directory.name) / "home.db")

    def test_every_sqlite_connection_is_closed_before_temp_cleanup(self):
        """Windows locks temporary database files until all handles are closed."""
        library = ReadingLibrary(Path(self.directory.name) / "handles.db")
        opened = []
        original = library._connect

        def track():
            connection = original()
            opened.append(connection)
            return connection

        with patch.object(library, "_connect", side_effect=track):
            book = library.add("example.txt", b"x" * 900)
            key = book["id"]
            library.list_books()
            library.get(key)
            library.update_details(key, "Updated", "Author")
            library.set_cover(key, b"\x89PNG\r\n\x1a\n" + b"\x00" * 20)
            library.get_cover(key)
            library.update_position(key, 500)
            library.set_active(key, True)
            library.reserve_auto(key, 500, now=200)
            library.excerpt(key, 300)
            library.delete(key)

        self.assertGreaterEqual(len(opened), 11)
        for connection in opened:
            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute("SELECT 1")


    def test_import_text_markdown_and_epub(self):
        book = self.library.add("demo.txt", "第一段\n\n第二段".encode())
        self.assertEqual(book["title"], "demo")
        self.assertEqual(book["position"], 0)
        self.assertFalse(book["active"])
        self.assertNotIn("content", book)
        self.assertIn("第二段", self.library.get(book["id"])["content"])
        self.assertEqual(parse_book("memo.md", b"# Hello")[1], "md")
        _, kind, content = parse_book("novel.epub", small_epub())
        self.assertEqual(kind, "epub")
        self.assertLess(content.index("第一章"), content.index("第二章"))
        self.assertNotIn("bad()", content)

    def test_reject_unknown_format_bad_id_and_limits(self):
        with self.assertRaises(ReadingError):
            parse_book("private.pdf", b"%PDF-test")
        with self.assertRaises(ReadingError):
            parse_book("too-large.txt", b"a" * (8 * 1024 * 1024 + 1))
        with self.assertRaises(ReadingError):
            self.library.get("../../memory")
        with self.assertRaises(ReadingError):
            parse_book("empty.txt", b"  \n")

    def test_progress_persists_and_auto_comments_are_gated(self):
        book = self.library.add("demo.txt", ("这是一段中文。" * 300).encode())
        key = book["id"]
        self.assertFalse(self.library.reserve_auto(key, 500, now=200))
        with self.assertRaises(ReadingError):
            self.library.update_position(key, 1_000_000)
        self.library.update_position(key, 500)
        self.assertFalse(self.library.reserve_auto(key, 500, now=200))
        self.library.set_active(key, True)
        self.assertTrue(self.library.reserve_auto(key, 500, now=200))
        self.assertFalse(self.library.reserve_auto(key, 500, now=400))  # no progress
        self.library.update_position(key, 980)
        self.assertTrue(self.library.reserve_auto(key, 980, now=500))
        self.library.update_position(key, 450)
        self.assertTrue(self.library.reserve_auto(key, 450, now=700))
        self.assertFalse(self.library.reserve_auto(key, 450, now=900))  # same checkpoint
        self.library.set_active(key, False)
        self.library.update_position(key, 1500)
        self.assertFalse(self.library.reserve_auto(key, 1500, now=1000))
        self.assertEqual(self.library.get(key)["position"], 1500)

    def test_metadata_cover_and_old_schema_migration(self):
        book = self.library.add("test.txt", "一本书".encode())
        identifier = book["id"]
        changed = self.library.update_details(identifier, "新书名", "作者")
        self.assertEqual(changed["author"], "作者")
        self.assertEqual(changed["title"], "新书名")
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 20
        changed = self.library.set_cover(identifier, png)
        self.assertTrue(changed["cover_url"].endswith("/cover"))
        self.assertEqual(self.library.get_cover(identifier), (png, "image/png"))
        with self.assertRaises(ReadingError):
            self.library.set_cover(identifier, b"<svg>unsafe</svg>")
        self.assertEqual(self.library.get(identifier)["position"], 0)

    def test_bookshelf_and_progress_do_not_fetch_full_book_content(self):
        book = self.library.add("large.txt", b"A" * 500000)
        queries = []
        old_connect = self.library._connect

        def tracked_connect():
            connection = old_connect()
            connection.set_trace_callback(queries.append)
            return connection

        with patch.object(self.library, "_connect", side_effect=tracked_connect):
            items = self.library.list_books()
            result = self.library.update_position(book["id"], 5000)
        self.assertEqual(items[0]["length"], 500000)
        self.assertEqual(result["position"], 5000)
        self.assertTrue(any("LENGTH(content)" in sql for sql in queries))
        self.assertFalse(any("SELECT * FROM reading_books" in sql for sql in queries))
        self.assertNotIn("content", items[0])
        self.assertNotIn("content", result)

    def test_toc_and_persistent_annotations_with_original_offsets(self):
        content = "# 开篇\n" + "第一段中文。" * 100 + "\n## 第二章\n" + "之后的文字。" * 60
        book = self.library.add("sample.md", content.encode("utf-8"))
        toc = self.library.get(book["id"])["toc"]
        self.assertEqual(len(toc), 2)
        self.assertEqual(toc[0]["title"], "开篇")
        self.assertEqual(toc[1]["title"], "第二章")
        extra = self.library.add_toc_item(book["id"], "回头看看", 10)
        self.assertEqual(len(extra), 3)
        quote = content[8:14]
        annotation = self.library.save_annotation(book["id"], 8, 14, quote, "我的想法")
        self.assertEqual(self.library.annotations(book["id"])[0]["quote"], quote)
        self.library.edit_annotation(book["id"], annotation["id"], "重新理解")
        self.assertEqual(self.library.annotations(book["id"])[0]["note"], "重新理解")
        with self.assertRaises(ReadingError):
            self.library.save_annotation(book["id"], 8, 14, "WRONG!", "")
        self.library.remove_annotation(book["id"], annotation["id"])
        self.assertFalse(self.library.annotations(book["id"]))

    def test_two_way_annotations_keep_authors_colors_and_threaded_replies(self):
        content = "同一句原文，也可以留下两个人不同的看法。"
        book = self.library.add("together.txt", content.encode())
        annotation = self.library.save_annotation(
            book["id"], 0, 5, content[:5], "Sienna 的想法", color="yellow",
        )
        reply = self.library.add_reply(book["id"], annotation["id"], "我看到的是另一层。", author="lucien")
        saved = self.library.annotations(book["id"])[0]
        self.assertEqual((saved["author"], saved["color"]), ("sienna", "yellow"))
        self.assertEqual(saved["replies"][0]["id"], reply["id"])
        changed = self.library.edit_annotation(book["id"], annotation["id"], "改过的想法", "green")
        self.assertEqual((changed["note"], changed["color"]), ("改过的想法", "green"))

    def test_ai_annotation_actions_are_exact_read_bounded_and_idempotent(self):
        content = "已经读过的句子。后面是还没有读到的秘密。"
        book = self.library.add("bounded.txt", content.encode())
        boundary = content.index("后面")
        self.library.update_position(book["id"], boundary)
        action = {"action": "annotate", "quote": "读过的句子", "text": "我想把这句留在页边。", "color": "blue"}
        first = self.library.apply_ai_action(book["id"], 42, boundary, action)
        self.library.update_position(book["id"], 1)
        second = self.library.apply_ai_action(book["id"], 42, boundary, action)
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(first["author"], "lucien")
        with self.assertRaises(ReadingError):
            self.library.apply_ai_action(
                book["id"], 43, len(content),
                {"action": "annotate", "quote": "没有读到的秘密", "text": "不该出现"},
            )

    def test_cross_book_retrieval_is_traceable_and_never_reads_unread_suffix(self):
        current = self.library.add("current.txt", "选择会把人带去哪里？".encode())
        prior_text = "选择并不会立刻改变一个人。UNREAD_ENDING"
        prior = self.library.add("prior.txt", prior_text.encode())
        boundary = prior_text.index("UNREAD_ENDING")
        self.library.update_position(prior["id"], boundary)
        annotation = self.library.save_annotation(
            prior["id"], 0, 2, "选择", "Sienna 说选择也会留下没有走的路。",
        )
        self.library.add_reply(prior["id"], annotation["id"], "Lucien 也在想选择留下的另一条路。", author="lucien")
        chat = ChatStorage(self.library.path)
        source = chat.save_message(
            "reading-" + prior["id"], "sienna", "codex", "user",
            "我在想选择留下的另一条路。", [],
            turn_context=f"已读进度：{boundary}/{len(prior_text)}",
        )
        chat.save_message(
            "reading-" + prior["id"], "lucien", "codex", "assistant",
            "Lucien 觉得选择也定义了那些没有发生的可能。", [],
            reply_to_message_id=source["id"],
        )
        future = chat.save_message(
            "reading-" + prior["id"], "sienna", "codex", "user",
            "结局秘密是什么？", [],
            turn_context=f"已读进度：{len(prior_text)}/{len(prior_text)}",
        )
        chat.save_message(
            "reading-" + prior["id"], "lucien", "codex", "assistant",
            "结局秘密不应在退回的阅读进度里出现。", [], reply_to_message_id=future["id"],
        )
        results = self.library.related(current["id"], "选择留下的另一条路")
        self.assertTrue(results)
        self.assertTrue(all(item["book_title"] == "prior" for item in results))
        self.assertTrue(any(item["type"] == "annotation" for item in results))
        self.assertTrue(any(item["type"] == "annotation_reply" for item in results))
        self.assertNotIn("UNREAD_ENDING", "\n".join(str(item["text"]) for item in results))
        passage_results = self.library.related(current["id"], "改变一个人")
        self.assertTrue(any(item["type"] == "passage" for item in passage_results))
        self.assertNotIn("UNREAD_ENDING", "\n".join(str(item["text"]) for item in passage_results))
        self.assertFalse(self.library.related(current["id"], "结局秘密"))

    def test_manual_chat_cooldown_blocks_proactive_comment(self):
        book = self.library.add("essay.txt", b"A" * 1200)
        self.library.set_active(book["id"], True)
        self.library.update_position(book["id"], 600)
        self.library.note_manual_activity(book["id"])
        self.assertFalse(self.library.reserve_auto(book["id"], 600))

    def test_annotation_events_bypass_reading_gates_and_dedupe_each_event(self):
        book = self.library.add("notes.txt", b"A" * 1200)
        self.library.set_active(book["id"], True)
        self.library.update_position(book["id"], 600)
        note = self.library.save_annotation(book["id"], 10, 20, "A" * 10, "先聊这里")
        self.library.note_manual_activity(book["id"])

        self.assertTrue(self.library.reserve_annotation_event(book["id"], note["id"], "note:event-1"))
        self.assertFalse(self.library.reserve_annotation_event(book["id"], note["id"], "note:event-1"))
        reply = self.library.add_reply(book["id"], note["id"], "那这一句呢？")
        self.assertTrue(self.library.reserve_annotation_event(
            book["id"], note["id"], "reply:" + str(reply["id"]),
        ))

    def test_deleting_a_book_removes_private_text(self):
        book = self.library.add("temporary.txt", b"private reading passage")
        self.assertEqual(len(self.library.list_books()), 1)
        self.library.delete(book["id"])
        self.assertEqual(self.library.list_books(), [])
        with self.assertRaises(LookupError):
            self.library.get(book["id"])

    def test_excerpt_never_includes_unread_suffix(self):
        book = self.library.add("novel.txt", b"A" * 600 + b"SECRET_FUTURE")
        self.library.update_position(book["id"], 400)
        _, excerpt = self.library.excerpt(book["id"], 400)
        self.assertEqual(excerpt, "A" * 400)
        self.assertNotIn("SECRET_FUTURE", excerpt)


class ReadingRouteTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.library = ReadingLibrary(Path(self.directory.name) / "room.db")
        self.storage = ChatStorage(Path(self.directory.name) / "relay.db")
        storage_patch = patch("server.main.storage", self.storage)
        storage_patch.start()
        self.addCleanup(storage_patch.stop)
        self.book = self.library.add("chapters.txt", b"x" * 650 + b"UNREAD_SECRET")
        self.library.update_position(self.book["id"], 550)
        self.library.set_active(self.book["id"], True)

    async def test_annotation_routes_accept_write_methods_not_405(self):
        from server.main import app
        from starlette.routing import Match

        book_id = self.book["id"]
        annotation_id = "a" * 32
        cases = [
            ("GET", f"/relay/app/reading/books/{book_id}/annotations"),
            ("POST", f"/relay/app/reading/books/{book_id}/annotations"),
            ("PATCH", f"/relay/app/reading/books/{book_id}/annotations/{annotation_id}"),
            ("DELETE", f"/relay/app/reading/books/{book_id}/annotations/{annotation_id}"),
            ("POST", f"/relay/app/reading/books/{book_id}/annotations/{annotation_id}/replies"),
            ("POST", f"/relay/app/reading/books/{book_id}/toc"),
            ("GET", f"/relay/app/reading/books/{book_id}/related"),
        ]
        for method, path in cases:
            with self.subTest(method=method, path=path):
                scope = {"type": "http", "path": path, "method": method, "root_path": ""}
                self.assertTrue(any(route.matches(scope)[0] == Match.FULL for route in app.router.routes))

    async def test_manual_discussion_uses_shared_reply_coordinator_and_read_boundary(self):
        from server import main
        from server.main import ReadingTalk

        with patch.object(main, "reading_library", self.library), patch.object(
            main.reply_coordinator, "submit", new_callable=AsyncMock
        ) as submit:
            submit.return_value = {"id": 3}
            response = await main.reading_talk(
                self.book["id"],
                ReadingTalk(position=500, text="这段你怎么看？", agent_id="codex", provider_id="codex"),
            )
        self.assertEqual(response, {"id": 3})
        args = submit.await_args.args
        self.assertEqual(args[0], "reading-" + self.book["id"])
        self.assertEqual(args[1], "sienna")
        self.assertEqual(args[4], "这段你怎么看？")
        self.assertIn("已读原文", args[6])
        self.assertIn("我正在和 Sienna 一起读书", args[6])
        self.assertIn("以已读原文及真实可用上下文为依据", args[6])
        self.assertIn("区分已知内容与推测", args[6])
        self.assertIn("不把未读剧情当作事实", args[6])
        self.assertNotIn("UNREAD_SECRET", args[6])

    async def test_cross_book_retrieval_context_is_evidence_only(self):
        from server.space_context import SpaceContinuity

        other_text = "选择留下的另一条路" * 20
        other = self.library.add("other.txt", other_text.encode("utf-8"))
        self.library.update_position(other["id"], 120)
        self.library.save_annotation(
            other["id"], 0, 4, "选择留下", "这句和现在的话题有关",
        )
        conversation = "reading-" + self.book["id"]
        message = self.storage.save_message(conversation, "sienna", "codex", "user", "选择留下", [])
        context = SpaceContinuity(self.storage, self.library).context(conversation, message["id"], message["text"])
        self.assertIn('"space":"reading"', context)
        self.assertIn("这句和现在的话题有关", context)
        self.assertNotIn("严格区分原文", context)

    async def test_proactive_uses_system_origin_and_does_not_repeat(self):
        from server import main
        from server.main import ReadingTalk

        body = ReadingTalk(position=500, agent_id="codex", provider_id="codex")
        with patch.object(main, "reading_library", self.library), patch.object(
            main.reply_coordinator, "submit", new_callable=AsyncMock
        ) as submit, patch.object(main.reply_coordinator, "is_busy", return_value=False):
            submit.return_value = {"id": 4}
            first = await main.reading_auto_comment(self.book["id"], body)
            second = await main.reading_auto_comment(self.book["id"], body)
            self.assertTrue(first["started"])
            self.assertFalse(second["started"])
            self.assertEqual(submit.await_count, 1)
            args = submit.await_args.args
            self.assertEqual(args[1], "co-reading")
            self.assertIn("【共读室自动检查任务，不是 Sienna 说的话】", args[4])
            self.assertNotIn("【已读原文开始】", args[4])
            self.assertNotIn("UNREAD_SECRET", args[4])
            self.assertIn("已读原文", args[6])
            self.assertIn("自动检查时可以选择安静", args[6])
            self.assertNotIn("UNREAD_SECRET", args[6])

    async def test_background_switch_blocks_progress_without_consuming_reservation(self):
        from server import main
        from server.model_calls import set_background_enabled

        body = main.ReadingTalk(position=500, agent_id="codex", provider_id="codex")
        with patch.object(main, "reading_library", self.library), patch.object(
            main.reply_coordinator, "submit", new_callable=AsyncMock
        ) as submit, patch.object(main.reply_coordinator, "is_busy", return_value=False):
            submit.return_value = {"id": 4}
            set_background_enabled(self.storage, False)
            self.assertEqual(await main.reading_auto_comment(self.book["id"], body),
                             {"started": False, "reason": "background_disabled"})
            submit.assert_not_awaited()
            saved = self.library.save_annotation(self.book["id"], 12, 24, "x" * 12, "这句让我想到你")
            annotation = main.ReadingTalk(position=550, annotation_id=saved["id"],
                                          agent_id="codex", provider_id="codex")
            self.assertTrue((await main.reading_auto_comment(self.book["id"], annotation))["started"])
            submit.assert_awaited_once()
            set_background_enabled(self.storage, True)
            self.assertTrue((await main.reading_auto_comment(self.book["id"], body))["started"])
            self.assertEqual(submit.await_count, 2)

    async def test_annotation_auto_comment_uses_notes_and_preserves_selected_provider(self):
        from server import main
        from server.main import ReadingTalk

        quote = "x" * 12
        saved = self.library.save_annotation(self.book["id"], 12, 24, quote, "她这样做公平吗？")
        body = ReadingTalk(position=550, annotation_id=saved["id"],
                           agent_id="claude", provider_id="openai_compatible")
        with patch.object(main, "reading_library", self.library), patch.object(
            main.reply_coordinator, "submit", new_callable=AsyncMock
        ) as submit, patch.object(main.reply_coordinator, "is_busy", return_value=False):
            submit.return_value = {"id": 5}
            response = await main.reading_auto_comment(self.book["id"], body)
        self.assertTrue(response["started"])
        args = submit.await_args.args
        self.assertEqual(args[1], "co-reading")
        self.assertEqual(args[2:4], ("claude", "openai_compatible"))
        self.assertIn("此刻是否有自然想说的话或想继续的对话", args[4])
        self.assertIn('{"action":"skip"}', args[4])
        self.assertNotIn("interaction_type", args[4])
        self.assertNotIn("她这样做公平吗？", args[4])
        self.assertNotIn("【已读原文开始】", args[4])
        self.assertNotIn("quote 必须逐字复制", args[4])
        self.assertNotIn("annotation_id 必须来自", args[4])
        self.assertIn("自动检查时可以选择安静", args[6])
        self.assertIn("【共读真实 Sienna 事件】", args[6])
        self.assertIn("她这样做公平吗？", args[6])
        self.assertIn("已读原文", args[6])
        self.assertNotIn("UNREAD_SECRET", args[4])
        self.assertNotIn("UNREAD_SECRET", args[6])

    async def test_annotation_reply_event_keeps_full_thread_and_materializes_model_reply(self):
        from server import main
        from server.main import ReadingTalk

        focused = self.library.save_annotation(
            self.book["id"], 10, 20, "x" * 10, "Lucien 先前留下的批注", author="lucien",
        )
        self.library.add_reply(self.book["id"], focused["id"], "Sienna 的第一句", author="sienna")
        latest = self.library.add_reply(
            self.book["id"], focused["id"], "Sienna 最新追问必须被看见", author="sienna",
        )
        for index in range(5):
            start = 100 + index * 20
            self.library.save_annotation(
                self.book["id"], start, start + 10, "x" * 10, f"较新的其他批注 {index}",
            )

        prompts = []
        contexts = []

        async def submit(
            conversation_id, _sender, agent_id, _provider_id, prompt, _attachments,
            turn_context="",
        ):
            prompts.append(prompt)
            contexts.append(turn_context)
            source = self.storage.save_message(
                conversation_id, "co-reading", agent_id, "user", prompt, [],
                turn_context=turn_context,
            )
            assistant = self.storage.save_message(
                conversation_id, "lucien", agent_id, "assistant",
                json.dumps({
                    "action": "reply", "annotation_id": focused["id"],
                    "text": "Lucien 接住了这次追问",
                }, ensure_ascii=False),
                [], reply_to_message_id=source["id"],
            )
            main.settle_reading_action(
                conversation_id, int(source["id"]), int(assistant["id"]), str(assistant["text"]),
            )
            return {"id": source["id"]}

        body = ReadingTalk(
            position=550, annotation_id=focused["id"],
            annotation_event_id="reply:" + str(latest["id"]),
            agent_id="codex", provider_id="codex",
        )
        with patch.object(main, "reading_library", self.library), patch.object(
            main.reply_coordinator, "submit", side_effect=submit,
        ) as send, patch.object(main.reply_coordinator, "is_busy", return_value=False):
            first = await main.reading_auto_comment(self.book["id"], body)
            duplicate = await main.reading_auto_comment(self.book["id"], body)
            discussion = await main.reading_discussion(self.book["id"])

        self.assertTrue(first["started"])
        self.assertEqual(first["trigger"], "annotation_event")
        self.assertEqual(duplicate, {"started": False, "reason": "duplicate_event"})
        self.assertEqual(send.await_count, 1)
        self.assertNotIn("Lucien 先前留下的批注", prompts[0])
        self.assertNotIn("Sienna 的第一句", prompts[0])
        self.assertNotIn("Sienna 最新追问必须被看见", prompts[0])
        self.assertIn("Lucien 先前留下的批注", contexts[0])
        self.assertIn("Sienna 的第一句", contexts[0])
        self.assertIn("Sienna 最新追问必须被看见", contexts[0])
        self.assertIn("【共读真实 Sienna 事件】", contexts[0])
        notes = self.library.annotations(self.book["id"])
        thread = next(note for note in notes if note["id"] == focused["id"])["replies"]
        self.assertEqual([reply["author"] for reply in thread], ["sienna", "sienna", "lucien"])
        self.assertEqual(thread[-1]["text"], "Lucien 接住了这次追问")
        reply_message = next(item for item in discussion["messages"] if item.get("origin") == "annotation_reply")
        self.assertEqual(reply_message["meta"]["reading_annotation_id"], focused["id"])

    async def test_busy_annotation_event_is_not_reserved_before_retry(self):
        from server import main
        from server.main import ReadingTalk

        note = self.library.save_annotation(self.book["id"], 20, 30, "x" * 10, "继续说说")
        body = ReadingTalk(
            position=550, annotation_id=note["id"], annotation_event_id="annotation:busy",
        )
        with patch.object(main, "reading_library", self.library), patch.object(
            main.reply_coordinator, "submit", new_callable=AsyncMock,
        ) as submit, patch.object(main.reply_coordinator, "is_busy", side_effect=[True, False]):
            submit.return_value = {"id": 9}
            busy = await main.reading_auto_comment(self.book["id"], body)
            retried = await main.reading_auto_comment(self.book["id"], body)

        self.assertEqual(busy, {"started": False, "reason": "busy"})
        self.assertTrue(retried["started"])
        self.assertEqual(submit.await_count, 1)

    async def test_failed_annotation_request_releases_event_for_retry(self):
        from server import main
        from server.main import ReadingTalk
        from server.replies import ReplyError

        note = self.library.save_annotation(self.book["id"], 30, 40, "x" * 10, "别漏掉这次")
        body = ReadingTalk(
            position=550, annotation_id=note["id"], annotation_event_id="annotation:retry",
        )
        with patch.object(main, "reading_library", self.library), patch.object(
            main.reply_coordinator, "submit", new_callable=AsyncMock,
        ) as submit, patch.object(main.reply_coordinator, "is_busy", return_value=False):
            submit.side_effect = [ReplyError(503, "model unavailable"), {"id": 10}]
            failed = await main.reading_auto_comment(self.book["id"], body)
            retried = await main.reading_auto_comment(self.book["id"], body)

        self.assertEqual(failed.status_code, 503)
        self.assertEqual(json.loads(failed.body), {"error": "model unavailable"})
        self.assertTrue(retried["started"])
        self.assertEqual(submit.await_count, 2)

    async def test_structured_ai_annotation_is_materialized_once_and_not_shown_as_json(self):
        from server import main

        source = self.storage.save_message(
            "reading-" + self.book["id"], "co-reading", "codex", "user",
            f"已读进度：500/{self.book['length']}", [],
        )
        assistant = self.storage.save_message(
            "reading-" + self.book["id"], "lucien", "codex", "assistant",
            '{"action":"annotate","quote":"xxxxxxxx","text":"我想把这句留在这里。","color":"green","interaction_type":"reflection"}',
            [], reply_to_message_id=source["id"],
        )
        with patch.object(main, "reading_library", self.library):
            outcome = main.settle_reading_action(
                "reading-" + self.book["id"], int(source["id"]), int(assistant["id"]),
                str(assistant["text"]),
            )
            notes_before_read = self.library.annotations(self.book["id"])
            first = await main.reading_discussion(self.book["id"])
            second = await main.reading_discussion(self.book["id"])
        notes = self.library.annotations(self.book["id"])
        self.assertNotIn("interaction_type", outcome)
        self.assertTrue(outcome["memory_eligible"])
        self.assertEqual(len(notes_before_read), 1)
        self.assertEqual(len(notes), 1)
        self.assertEqual((notes[0]["author"], notes[0]["color"]), ("lucien", "green"))
        ai = next(item for item in first["messages"] if item["from"] == "ai")
        self.assertEqual(ai["origin"], "annotation")
        self.assertEqual(ai["text"], "我想把这句留在这里。")
        self.assertNotIn('"action"', str(second))

    async def test_reconciler_uses_isolated_policy_not_normal_chat_path(self):
        from server import main

        captured = {}

        from server.model_calls import call_scope, current_call, set_background_enabled, utc_stamp

        async def isolated_events(prompt, **kwargs):
            captured["scope"] = current_call.get()
            captured["prompt"] = prompt
            captured.update(kwargs)
            yield type("Event", (), {"kind": "text_delta", "text": '{"action":"publish","text":""}'})()
            yield type("Event", (), {"kind": "completed", "text": ""})()

        draft = '{"action":"chat","text":"原来想说的话"}'
        dialogue = [{"role": "user", "text": "后来又聊了一句"}]
        with (
            patch.object(main, "_codex_events", new=isolated_events),
            patch.object(main, "build_policy_command", return_value=["isolated"]) as build,
            patch.object(main, "stream_chat_events", side_effect=AssertionError("normal chat path used")),
            patch.object(main.local_executor, "chat_settings", return_value={"resolved_model": "test-model"}),
        ):
            eligible_at = utc_stamp()
            with call_scope("reading_auto", "reading-fixture", 7, task_id="reading-task", automatic=True,
                            eligible_at=eligible_at, storage=self.storage):
                result = await main.reconcile_reading_auto_comment(draft, dialogue)
            set_background_enabled(self.storage, False)
            self.assertIsNone(await main.reconcile_reading_auto_comment(draft, dialogue))

        self.assertEqual(result, draft)
        build.assert_called_once_with(main._READING_RECONCILE_POLICY, bounded_connection_retries=True)
        self.assertTrue(captured["scope"].automatic)
        self.assertEqual(captured["scope"].task_id, "reading-task")
        self.assertEqual(captured["scope"].eligible_at, eligible_at)
        self.assertEqual(captured["command"], ["isolated"])
        self.assertEqual(captured["model"], "test-model")
        self.assertEqual(captured["reasoning_effort"], "low")
        payload = json.loads(captured["prompt"])
        self.assertEqual(payload, {"draft": "原来想说的话", "latest_dialogue": dialogue})
        self.assertNotIn("Persona", captured["prompt"])
        self.assertNotIn("Runtime Contract", captured["prompt"])

    async def test_structured_ai_actions_are_projected_as_context_not_raw_json(self):
        from server import main

        messages = [
            {"id": 1, "role": "assistant", "sender_id": "lucien", "text": '{"action":"skip"}'},
            {"id": 2, "role": "assistant", "sender_id": "lucien", "text": '{"action":"annotate","text":"留在页边"}'},
            {"id": 3, "role": "user", "sender_id": "sienna", "text": "当前消息"},
        ]
        room = "reading-" + self.book["id"]
        with patch.object(main, "reading_library", self.library):
            self.assertEqual([item["id"] for item in main._reading_projection_messages(room, 3, messages)], [3])
            self.library.save_annotation(self.book["id"], 0, 1, "x", "留在页边", author="lucien", source_message_id=2)
            projected = main._reading_projection_messages(room, 3, messages)
        self.assertEqual([item["id"] for item in projected], [2, 3])
        self.assertEqual(projected[0]["text"], "【Lucien 的页边批注】\n留在页边")
        self.assertIsNone(await main.reconcile_reading_auto_comment(
            '{"action":"skip"}', [{"role": "user", "text": "后来聊了别的"}],
        ))



if __name__ == "__main__":
    unittest.main()
