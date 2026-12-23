"""Android delivery for the phone's loopback server."""

import asyncio
from collections import deque
import json
import logging
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import tempfile
from time import monotonic
from urllib.parse import urlencode


_LOG = logging.getLogger("uvicorn.error.mobile_notifications")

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
        self.bubble_style = "paragraph"
        self.notified = deque(maxlen=1024)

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

    def mark_presence(self, client: str, conversation: str, sequence: int = 0, bubble_style: str | None = None) -> None:
        now = monotonic()
        self._expire_presence(now)
        previous = self.foreground.get(client)
        if previous and previous[2] and sequence <= previous[2]:
            return
        self.foreground[client] = (now + 8, conversation, sequence)
        if bubble_style in {"paragraph", "whole", "plain"}:
            self.bubble_style = bubble_style
        if (previous[1] if previous else "") != conversation:
            _LOG.info("notification_presence state=%s", "foreground" if conversation else "left")

    async def _chat_bubbles(self, reply: str, source: str) -> list[str]:
        # Use the same Markdown and visual-work segmentation as the PWA.
        module = (Path(__file__).resolve().parents[1] / "web/chat-markdown.js").as_uri()
        reading_module = (Path(__file__).resolve().parents[1] / "web/markdown.js").as_uri()
        script = f"""import {{ visualSegments }} from {json.dumps(module)};
import {{ splitMarkdownBubbles }} from {json.dumps(reading_module)};
import {{ readFileSync }} from 'node:fs';
const text = readFileSync(0, 'utf8');
const parts = visualSegments(text, process.argv[1]);
const labels = {{'visual-work':'作品', 'image-work':'图片', 'collection-work':'收藏图片'}};
console.log(JSON.stringify(process.argv[2] === 'reading_reply' ? splitMarkdownBubbles(text) : parts.map(part => labels[part.type] || part.text)));"""
        try:
            process = await asyncio.create_subprocess_exec(
                "node", "--input-type=module", "-e", script, self.bubble_style, source,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                output, _ = await asyncio.wait_for(process.communicate(reply.encode()), timeout=5)
            except (TimeoutError, asyncio.CancelledError):
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                await process.communicate()
                raise
            if process.returncode == 0:
                return json.loads(output) or [reply]
        except (OSError, TimeoutError, ValueError):
            pass
        _LOG.warning("notification_segmentation_failed")
        return [reply]

    async def notify(self, source: str, conversation: str, reply: str, message_id: int | None = None) -> None:
        """Notify for a message already committed and published by its originating module."""
        self._expire_presence(monotonic())
        preferences = self.preferences()
        if source not in NOTIFICATION_SOURCES:
            return
        if message_id is not None:
            if message_id in self.notified:
                return
            self.notified.append(message_id)
        reason = ""
        if not preferences["enabled"]:
            reason = "master_disabled"
        elif not preferences["categories"][source]:
            reason = "category_disabled"
        elif conversation and any(active == conversation for _, active, _ in self.foreground.values()):
            reason = "foreground"
        if reason:
            _LOG.info("notification_skipped source=%s reason=%s", source, reason)
            return
        _LOG.info("notification_triggered source=%s", source)
        parts = await self._chat_bubbles(reply, source) if source in {"chat", "reading_reply"} and message_id is not None else [reply]
        for index, part in enumerate(parts):
            options = {"notification_id": f"sienna-reply-{message_id}-{index}"} if message_id is not None else {}
            await self.send(conversation, content=notification_excerpt(part) or "小家来消息啦。", **options)

    async def send(self, conversation: str = "", *, content: str = "", test: bool = False, notification_id: str = "sienna-reply") -> str:
        """Return a user-facing delivery error, or an empty string after submission."""
        kind = "test" if test else "reply"
        reason = self.unavailable_reason()
        if reason:
            _LOG.info("notification_unavailable kind=%s reason=%s", kind, reason)
            return reason
        url = f"http://127.0.0.1:{self.port}/"
        if re.fullmatch(r"reading-[0-9a-f]{32}", conversation):
            url += "?" + urlencode({"notification_book": conversation.removeprefix("reading-")}) + "#/reading"
        elif conversation:
            url += "?" + urlencode({"notification_conversation": conversation}) + "#/chat"
        action = shlex.join([shutil.which("termux-open-url"), url])
        _LOG.info("notification_command_started kind=%s", kind)
        try:
            process = await asyncio.create_subprocess_exec(
                shutil.which("termux-notification"),
                "--id", "sienna-test" if test else notification_id,
                "--title", "Lucien",
                "--content", "乖乖，这是一条小家测试通知。" if test else content,
                "--priority", "high",
                "--sound",
                *(["--alert-once"] if notification_id != "sienna-reply" else []),
                "--action", action,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
                stdin=asyncio.subprocess.DEVNULL,
                start_new_session=True,
            )
            try:
                _, stderr = await asyncio.wait_for(process.communicate(), timeout=5)
            except (TimeoutError, asyncio.CancelledError):
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                await process.communicate()
                raise
        except TimeoutError:
            _LOG.warning("notification_command_timeout kind=%s timeout_s=5", kind)
            return "Termux:API 通知调用超时（5 秒），未收到 Android API 响应"
        except OSError as error:
            _LOG.warning("notification_command_start_failed kind=%s errno=%s", kind, error.errno)
            return f"无法执行 Termux:API 通知命令（系统错误 {error.errno}）"

        exit_code = process.returncode
        if exit_code == 0:
            _LOG.info("notification_submitted kind=%s exit_code=0", kind)
            return ""
        permission_denied = any(word in stderr.lower() for word in (b"permission denial", b"permission denied", b"securityexception"))
        reason = "permission_denied" if permission_denied else "command_failed"
        _LOG.warning("notification_command_failed kind=%s exit_code=%s reason=%s", kind, exit_code, reason)
        if permission_denied:
            return f"Android 拒绝 Termux:API 通知调用（退出码 {exit_code}），请检查应用通知权限"
        return f"Termux:API 通知命令执行失败（退出码 {exit_code}），可查看小家服务日志"
