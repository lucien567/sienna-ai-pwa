"""Android delivery for the phone's loopback server."""

import asyncio
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import tempfile
from time import monotonic
from urllib.parse import urlencode


NOTIFICATION_SOURCES = {"chat": True, "reading_reply": True, "reading_annotation": False}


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
        self.foreground: dict[str, tuple[float, str, int]] = {}

    def unavailable_reason(self) -> str:
        if self.preview:
            return "隔离预览无法发送手机系统通知"
        if not shutil.which("termux-notification") or not shutil.which("termux-open-url"):
            return "缺少 Termux:API 通知或回跳命令，请检查 Termux 环境"
        return ""

    def preferences(self) -> dict:
        try:
            saved = json.loads(self.settings.with_suffix(".categories.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            saved = {}
        if not isinstance(saved, dict):
            raise ValueError("Notification categories must be an object")
        return {
            "enabled": self.enabled(),
            "categories": {
                source: saved.get(source, default) is True
                for source, default in NOTIFICATION_SOURCES.items()
            },
        }

    def enabled(self) -> bool:
        return self.settings.exists()

    def set_enabled(self, enabled: bool, source: str | None = None) -> None:
        if source is None:
            if enabled:
                self.settings.touch(mode=0o600)
            else:
                self.settings.unlink(missing_ok=True)
            return

        target = self.settings.with_suffix(".categories.json")
        categories = self.preferences()["categories"]
        categories[source] = enabled
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False, mode="w", encoding="utf-8") as marker:
            temporary = Path(marker.name)
            try:
                json.dump(categories, marker)
                marker.close()
                temporary.replace(target)
            finally:
                temporary.unlink(missing_ok=True)

    def _expire_presence(self, now: float) -> None:
        for client, (deadline, _, _) in list(self.foreground.items()):
            if deadline <= now:
                del self.foreground[client]

    def mark_presence(self, client: str, conversation: str, sequence: int = 0) -> None:
        now = monotonic()
        self._expire_presence(now)
        previous = self.foreground.get(client)
        if previous and previous[2] and sequence <= previous[2]:
            return
        self.foreground[client] = (now + 15, conversation, sequence)

    async def notify(self, source: str, conversation: str, reply: str) -> None:
        """Notify for a message already committed and published by its originating module."""
        self._expire_presence(monotonic())
        preferences = self.preferences()
        if (preferences["enabled"] and preferences["categories"].get(source)
                and not (conversation and any(active == conversation for _, active, _ in self.foreground.values()))):
            await self.send(conversation, content=notification_excerpt(reply) or "小家来消息啦。")

    async def send(self, conversation: str = "", *, content: str = "", test: bool = False) -> str:
        """Return a user-facing delivery error, or an empty string after submission."""
        reason = self.unavailable_reason()
        if reason:
            return reason
        url = f"http://127.0.0.1:{self.port}/"
        if re.fullmatch(r"reading-[0-9a-f]{32}", conversation):
            url += "?" + urlencode({"notification_book": conversation.removeprefix("reading-")}) + "#/reading"
        elif conversation:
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
