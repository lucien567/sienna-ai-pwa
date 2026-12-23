import asyncio
from pathlib import Path
import shlex
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from server.mobile_notifications import MobileNotifications, notification_excerpt


class MobileNotificationTests(unittest.IsolatedAsyncioTestCase):
    async def test_saved_chat_bubbles_have_distinct_ordered_ids_and_ignore_duplicate_publication(self):
        with tempfile.TemporaryDirectory() as directory:
            notifier = MobileNotifications(Path(directory) / "enabled", "18788")
            notifier.set_enabled(True)
            reply = "早安\n\n第二条\n\n- 第三条\n- 同一列表"
            with patch.object(notifier, "send", new_callable=AsyncMock) as send:
                await notifier.notify("chat", "main", reply, 42)
                await notifier.notify("chat", "main", reply, 42)
                self.assertEqual([call.kwargs["notification_id"] for call in send.await_args_list], ["sienna-reply-42-0", "sienna-reply-42-1"])
                self.assertEqual([call.kwargs["content"] for call in send.await_args_list], ["早安", "第二条 第三条 同一…"])
                send.reset_mock()
                notifier.mark_presence("tab", "", 1, "whole")
                await notifier.notify("chat", "main", reply, 43)
                self.assertEqual(send.await_count, 1)

    def test_excerpt_strips_markdown_before_counting_characters(self):
        cases = {
            "# **一二三四五六七八九十余**": "一二三四五六七八九十…",
            "[一二三四五六七八九十](https://example.test)": "一二三四五六七八九十",
            "> - *早安*\n\n`小家`": "早安 小家",
            "```text\n早安\n```": "早安",
            "---\n~~晚安~~": "晚安",
            "🙂一二三四五六七八九十": "🙂一二三四五六七八九…",
            "   ": "",
        }
        for reply, expected in cases.items():
            with self.subTest(reply=reply):
                self.assertEqual(notification_excerpt(reply), expected)

    async def test_switch_persists_and_visible_conversation_suppresses_only_its_reply(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = Path(directory) / "enabled"
            notifier = MobileNotifications(settings, "18788")
            with patch.object(notifier, "send", new_callable=AsyncMock) as send:
                await notifier.notify("chat", "main", "**早安**")
                send.assert_not_awaited()

                notifier.set_enabled(True)
                self.assertTrue(MobileNotifications(settings, "18788").enabled())
                notifier.mark_presence("tab-a", "main")
                notifier.mark_presence("tab-b", "main")
                notifier.mark_presence("tab-a", "")
                await notifier.notify("chat", "main", "**早安**")
                send.assert_not_awaited()
                await notifier.notify("chat", "another", "**早安**")
                send.assert_awaited_once_with("another", content="早安")
                send.reset_mock()

                notifier.mark_presence("tab-b", "")
                await notifier.notify("chat", "main", "**早安**")
                send.assert_awaited_once_with("main", content="早安")
                notifier.set_enabled(False)
                self.assertFalse(MobileNotifications(settings, "18788").enabled())
                send.reset_mock()
                await notifier.notify("chat", "main", "**早安**")
                send.assert_not_awaited()

    async def test_reading_sources_keep_independent_preferences_and_presence(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "mobile-notifications.enabled"
            marker.touch()  # Existing installations use the empty enable marker.
            notifier = MobileNotifications(marker, "18788")
            book = "reading-" + "a" * 32
            with patch.object(notifier, "send", new_callable=AsyncMock) as send:
                await notifier.notify("reading_annotation", book, "自动批注")
                send.assert_not_awaited()
                notifier.mark_presence("reader", book, 1)
                await notifier.notify("reading_reply", book, "共读回复")
                send.assert_not_awaited()
                notifier.mark_presence("reader", "", 3)
                notifier.mark_presence("reader", book, 2)
                await notifier.notify("reading_reply", book, "共读回复")
                send.assert_awaited_once_with(book, content="共读回复")
                send.reset_mock()
                notifier.set_enabled(True, "reading_annotation")
                notifier.set_enabled(False, "reading_reply")
                notifier.set_enabled(False)
                self.assertFalse(marker.exists())
                await notifier.notify("reading_annotation", book, "自动批注")
                send.assert_not_awaited()
                notifier.set_enabled(True)
                await notifier.notify("reading_reply", book, "共读回复")
                await notifier.notify("agent_task", book, "待接入")
                await notifier.notify("reading_annotation", book, "自动批注")
                send.assert_awaited_once_with(book, content="自动批注")

    async def test_suspended_tab_expires(self):
        with tempfile.TemporaryDirectory() as directory:
            notifier = MobileNotifications(Path(directory) / "enabled", "18788")
            notifier.set_enabled(True)
            with patch("server.mobile_notifications.monotonic", side_effect=[0, 7.9, 8]):
                notifier.mark_presence("tab-a", "main")
                with patch.object(notifier, "send", new_callable=AsyncMock) as send:
                    await notifier.notify("chat", "main", "**早安**")
                    send.assert_not_awaited()
                    await notifier.notify("chat", "main", "**早安**")
                    send.assert_awaited_once_with("main", content="早安")

    async def test_command_contains_reply_excerpt_and_quoted_conversation_link(self):
        notifier = MobileNotifications(Path("unused"), "18788")
        with (
            patch("server.mobile_notifications.shutil.which", side_effect=lambda name: f"/termux/bin/{name}"),
            patch("server.mobile_notifications.asyncio.create_subprocess_exec") as spawn,
        ):
            spawn.return_value.communicate = AsyncMock(return_value=(None, b""))
            spawn.return_value.returncode = 0
            self.assertEqual(await notifier.send("chat '&", content="早安"), "")
            args = spawn.call_args.args
            self.assertEqual(args[0], "/termux/bin/termux-notification")
            self.assertEqual(args[args.index("--title") + 1], "Lucien")
            self.assertEqual(args[args.index("--content") + 1], "早安")
            self.assertEqual(args[args.index("--priority") + 1], "high")
            self.assertIn("--sound", args)
            self.assertEqual(shlex.split(args[args.index("--action") + 1]), [
                "/termux/bin/termux-open-url",
                "http://127.0.0.1:18788/?notification_conversation=chat+%27%26#/chat",
            ])

    async def test_reading_notification_opens_the_book(self):
        notifier = MobileNotifications(Path("unused"), "18788")
        book = "b" * 32
        with (
            patch("server.mobile_notifications.shutil.which", side_effect=lambda name: f"/termux/bin/{name}"),
            patch("server.mobile_notifications.asyncio.create_subprocess_exec") as spawn,
        ):
            spawn.return_value.communicate = AsyncMock(return_value=(None, b""))
            spawn.return_value.returncode = 0
            await notifier.send(f"reading-{book}", content="共读回复")
            args = spawn.call_args.args
            self.assertEqual(shlex.split(args[args.index("--action") + 1])[-1],
                             f"http://127.0.0.1:18788/?notification_book={book}#/reading")

    async def test_preview_or_missing_command_returns_actionable_error(self):
        with patch("server.mobile_notifications.shutil.which", return_value=None):
            self.assertIn("隔离预览", await MobileNotifications(Path("unused"), "18788", preview=True).send())
            self.assertIn("缺少", await MobileNotifications(Path("unused"), "18788").send())

    async def test_termux_api_timeout_returns_actionable_error(self):
        notifier = MobileNotifications(Path("unused"), "18788")
        with (
            patch("server.mobile_notifications.shutil.which", side_effect=lambda name: f"/termux/bin/{name}"),
            patch("server.mobile_notifications.asyncio.create_subprocess_exec") as spawn,
            patch("server.mobile_notifications.asyncio.wait_for") as wait_for,
            patch("server.mobile_notifications.os.killpg") as kill,
        ):
            spawn.return_value.communicate = AsyncMock(return_value=(None, b""))
            spawn.return_value.returncode = 0
            spawn.return_value.pid = 123

            async def timeout(awaitable, timeout):
                awaitable.close()
                raise asyncio.TimeoutError

            wait_for.side_effect = timeout
            self.assertIn("超时（5 秒）", await notifier.send(test=True))
            kill.assert_called_once()

    async def test_termux_api_error_reports_exit_code_without_logging_raw_output(self):
        notifier = MobileNotifications(Path("unused"), "18788")
        with (
            patch("server.mobile_notifications.shutil.which", side_effect=lambda name: f"/termux/bin/{name}"),
            patch("server.mobile_notifications.asyncio.create_subprocess_exec") as spawn,
            self.assertLogs("uvicorn.error.mobile_notifications", level="WARNING") as logs,
        ):
            spawn.return_value.returncode = 3
            spawn.return_value.communicate = AsyncMock(return_value=(None, b"Permission Denial: private detail"))
            error = await notifier.send(test=True)
            self.assertIn("退出码 3", error)
            self.assertIn("拒绝", error)
            self.assertIn("permission_denied", logs.output[0])
            self.assertNotIn("private detail", logs.output[0])
