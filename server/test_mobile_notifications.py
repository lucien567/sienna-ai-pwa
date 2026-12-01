import asyncio
from pathlib import Path
import shlex
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from server.mobile_notifications import MobileNotifications


class MobileNotificationTests(unittest.IsolatedAsyncioTestCase):
    async def test_switch_persists_and_visible_conversation_suppresses_only_its_reply(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = Path(directory) / "enabled"
            notifier = MobileNotifications(settings, "18788")
            with patch.object(notifier, "send", new_callable=AsyncMock) as send:
                await notifier.notify_reply("main")
                send.assert_not_awaited()

                notifier.set_enabled(True)
                self.assertTrue(MobileNotifications(settings, "18788").enabled())
                notifier.mark_presence("tab-a", "main")
                notifier.mark_presence("tab-b", "main")
                notifier.mark_presence("tab-a", "")
                await notifier.notify_reply("main")
                send.assert_not_awaited()
                await notifier.notify_reply("another")
                send.assert_awaited_once_with("another")
                send.reset_mock()

                notifier.mark_presence("tab-b", "")
                await notifier.notify_reply("main")
                send.assert_awaited_once_with("main")
                notifier.set_enabled(False)
                self.assertFalse(MobileNotifications(settings, "18788").enabled())
                send.reset_mock()
                await notifier.notify_reply("main")
                send.assert_not_awaited()

    async def test_suspended_tab_expires(self):
        with tempfile.TemporaryDirectory() as directory:
            notifier = MobileNotifications(Path(directory) / "enabled", "18788")
            notifier.set_enabled(True)
            with patch("server.mobile_notifications.monotonic", side_effect=[0, 15]):
                notifier.mark_presence("tab-a", "main")
                with patch.object(notifier, "send", new_callable=AsyncMock) as send:
                    await notifier.notify_reply("main")
                    send.assert_awaited_once_with("main")

    async def test_command_contains_only_generic_body_and_quoted_conversation_link(self):
        notifier = MobileNotifications(Path("unused"), "18788")
        with (
            patch("server.mobile_notifications.shutil.which", side_effect=lambda name: f"/termux/bin/{name}"),
            patch("server.mobile_notifications.asyncio.create_subprocess_exec") as spawn,
        ):
            spawn.return_value.wait = AsyncMock(return_value=0)
            self.assertEqual(await notifier.send("chat '&"), "")
            args = spawn.call_args.args
            self.assertEqual(args[0], "/termux/bin/termux-notification")
            self.assertEqual(args[args.index("--title") + 1], "Lucien")
            self.assertEqual(args[args.index("--content") + 1], "乖乖，小家来消息啦。")
            self.assertEqual(args[args.index("--priority") + 1], "high")
            self.assertIn("--sound", args)
            self.assertEqual(shlex.split(args[args.index("--action") + 1]), [
                "/termux/bin/termux-open-url",
                "http://127.0.0.1:18788/?notification_conversation=chat+%27%26#/chat",
            ])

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
            spawn.return_value.wait = AsyncMock(return_value=0)
            spawn.return_value.pid = 123

            async def timeout(awaitable, timeout):
                awaitable.close()
                raise asyncio.TimeoutError

            wait_for.side_effect = timeout
            self.assertIn("权限", await notifier.send(test=True))
            kill.assert_called_once()
