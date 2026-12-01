"""Android delivery for the phone's loopback server."""

import asyncio
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import tempfile
from time import monotonic
from urllib.parse import urlencode


def notification_excerpt(reply: str) -> str:
    text = reply.replace("\x00", "")
    text = re.sub(r"(?m)^[ \t]*(?:`{3,}|~{3,}).*$", "", text)
    text = re.sub(r"(?m)^[ \t]*(?:(?:[-*_][ \t]*){3,}|={3,})$", "", text)
    text = re.sub(r"(?m)^[ \t]*(?:>[ \t]*)+", "", text)
    text = re.sub(r"(?m)^[ \t]*(?:#{1,6}|[-+*]|\d+[.)])[ \t]+", "", text)
    text = re.sub(r"(?m)[ \t]+#+[ \t]*$", "", text)
    text = re.sub(r"!?\[([^\]\n]*)\]\((?:[^()\n]|\([^()\n]*\))*\)", r"\1", text)
    for marker in (r"`+", r"\*{1,3}", r"_{1,3}", r"~~"):
        text = re.sub(rf"({marker})(?=\S)(.+?)(?<=\S)\1", r"\2", text)
    text = " ".join(text.split())
    return text[:10].rstrip() + "…" if len(text) > 10 else text


class MobileNotifications:
    def __init__(self, settings: Path, port: str, preview: bool = False):
        self.settings = settings
        self.port = port
        self.preview = preview
        self.foreground: dict[str, tuple[float, str]] = {}

    def unavailable_reason(self) -> str:
        if self.preview:
            return "隔离预览无法发送手机系统通知"
        if not shutil.which("termux-notification") or not shutil.which("termux-open-url"):
            return "缺少 Termux:API 通知或回跳命令，请检查 Termux 环境"
        return ""

    def enabled(self) -> bool:
        return self.settings.exists()

    def set_enabled(self, enabled: bool) -> None:
        if enabled:
            with tempfile.NamedTemporaryFile(dir=self.settings.parent, delete=False) as marker:
                temporary = Path(marker.name)
            try:
                temporary.replace(self.settings)
            finally:
                temporary.unlink(missing_ok=True)
        else:
            self.settings.unlink(missing_ok=True)

    def _expire_presence(self, now: float) -> None:
        for client, (deadline, _) in list(self.foreground.items()):
            if deadline <= now:
                del self.foreground[client]

    def mark_presence(self, client: str, conversation: str) -> None:
        now = monotonic()
        self._expire_presence(now)
        if conversation:
            self.foreground[client] = (now + 15, conversation)
        else:
            self.foreground.pop(client, None)

    async def notify_reply(self, conversation: str, reply: str) -> None:
        self._expire_presence(monotonic())
        if self.enabled() and not any(active == conversation for _, active in self.foreground.values()):
            await self.send(conversation, content=notification_excerpt(reply) or "小家来消息啦。")

    async def send(self, conversation: str = "", *, content: str = "", test: bool = False) -> str:
        """Return a user-facing delivery error, or an empty string after submission."""
        reason = self.unavailable_reason()
        if reason:
            return reason
        url = f"http://127.0.0.1:{self.port}/"
        if conversation:
            url += "?" + urlencode({"notification_conversation": conversation}) + "#/chat"
        action = shlex.join([shutil.which("termux-open-url"), url])
        try:
            process = await asyncio.create_subprocess_exec(
                shutil.which("termux-notification"),
                "--id", "sienna-test" if test else "sienna-reply",
                "--title", "Lucien",
                "--content", "乖乖，这是一条小家测试通知。" if test else content,
                "--priority", "high",
                "--sound",
                "--action", action,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                stdin=asyncio.subprocess.DEVNULL,
                start_new_session=True,
            )
            try:
                if await asyncio.wait_for(process.wait(), timeout=5) == 0:
                    return ""
            except (TimeoutError, asyncio.CancelledError):
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                await process.wait()
                raise
        except (OSError, TimeoutError):
            pass
        return "无法投递安卓通知，请检查 Termux:API 是否可用、与 Termux 同源安装，以及系统通知权限"
