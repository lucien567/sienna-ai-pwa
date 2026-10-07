"""FastAPI-owned reply ordering and chat-side decisions."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable

from server.attachments import AttachmentStore
from server.events import EventHub
from server.storage import ChatStorage


_LOG = logging.getLogger(__name__)
_PROVIDER_AGENTS = {
    "codex": "codex",
    "claude_code_cli": "claude",
    "anthropic_compatible": "claude",
    "openai_compatible": "claude",
}
_MEMORY_EVERY_REPLY = {"codex", "anthropic_compatible", "openai_compatible"}
_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,49}$", re.IGNORECASE)
_EXPLICIT_MEMORY = re.compile(
    r"^(?:请|帮我)?记住这个(?:[：:,，]\s*|\s+)([\s\S]+)$"
)


class ReplyError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code


def public_message(row: dict[str, object]) -> dict[str, object]:
    try:
        attachments = json.loads(str(row.get("attachments") or "[]"))
    except json.JSONDecodeError:
        attachments = []
    if not isinstance(attachments, list):
        attachments = []
    role = str(row["role"])
    return {
        "id": row["id"],
        "ts": row["created_at"],
        "from": "human" if role == "user" else "ai",
        "kind": "user" if role == "user" else "reply",
        "text": row["text"],
        "meta": {
            "conversation_id": row["conversation_id"],
            "sender_id": row["sender_id"],
            "agent_id": row.get("agent_id") or "codex",
            **({"attachments": attachments} if attachments else {}),
        },
    }


class ReplyCoordinator:
    def __init__(
        self,
        storage: ChatStorage,
        attachments: AttachmentStore,
        events: EventHub,
        memory,
        executor,
        codex_reply: Callable[[str, int, dict[str, str]], Awaitable[str]],
    ) -> None:
        self.storage = storage
        self.attachments = attachments
        self.events = events
        self.memory = memory
        self.executor = executor
        self.codex_reply = codex_reply
        self._pending: dict[str, asyncio.Task[None]] = {}

    @property
    def any_busy(self) -> bool:
        return bool(self._pending)

    def is_busy(self, conversation_id: str) -> bool:
        return conversation_id in self._pending

    async def submit(
        self,
        conversation_id: str,
        sender_id: str,
        requested_agent_id: str,
        requested_provider_id: str,
        text: str,
        attachments: list[dict[str, object]],
    ) -> dict[str, object]:
        conversation_id = conversation_id.strip() or "main"
        sender_id = sender_id.strip() or "sienna"
        requested_agent_id = requested_agent_id.strip() or "codex"
        requested_provider_id = requested_provider_id.strip()
        if (
            len(conversation_id) > 100
            or len(sender_id) > 100
            or not _ID.fullmatch(requested_agent_id)
        ):
            raise ReplyError(400, "invalid conversation_id, sender_id, or agent_id")

        existing = self.storage.get_conversation(conversation_id)
        provider_id = requested_provider_id or str(
            existing.get("provider_id") if existing else requested_agent_id
        )
        if not _ID.fullmatch(provider_id):
            raise ReplyError(400, "invalid provider_id")
        agent_id = _PROVIDER_AGENTS.get(provider_id)
        if agent_id is None:
            message = "invalid provider_id" if requested_agent_id in {"codex", "claude"} else "unknown agent_id"
            raise ReplyError(400, message)
        if provider_id != "codex" and provider_id not in await self.executor.available_providers():
            raise ReplyError(400, "provider_id is not configured")
        if (
            existing
            and (existing["agent_id"] != agent_id or existing["provider_id"] != provider_id)
            and self.is_busy(conversation_id)
        ):
            raise ReplyError(409, "conversation is busy")

        resolved = self.attachments.resolve(attachments)
        if existing and self.storage.get_conversation(conversation_id) is None:
            raise ReplyError(409, "conversation not found")
        text = text.strip() or ("请查看我发送的附件。" if resolved else "")
        if not text:
            raise ReplyError(400, "text is required")

        self.storage.bind_conversation(conversation_id, agent_id, provider_id)
        bound = self.storage.get_conversation(conversation_id)
        if bound and (bound["agent_id"] != agent_id or bound["provider_id"] != provider_id):
            self.storage.switch_provider(conversation_id, agent_id, provider_id)

        public_attachments = [{key: value for key, value in item.items() if key != "path"} for item in resolved]
        row = self.storage.save_message(
            conversation_id,
            sender_id,
            agent_id,
            "user",
            text,
            public_attachments,
        )
        message = public_message(row)
        self.events.publish_message(conversation_id, message)
        self._enqueue(conversation_id, agent_id, provider_id, text, int(row["id"]), resolved)
        return message

    async def wait_idle(self, conversation_id: str) -> None:
        task = self._pending.get(conversation_id)
        if task is not None:
            await task

    async def rename_conversation(self, conversation_id: str, title: str) -> None:
        if self.storage.get_conversation(conversation_id) is None:
            raise ReplyError(404, "conversation not found")
        title = title.strip()
        if not title or len(title) > 120:
            raise ReplyError(400, "title must be 1-120 characters")
        self.storage.rename_conversation(conversation_id, title)

    async def switch_provider(self, conversation_id: str, provider_id: str) -> None:
        conversation = self.storage.get_conversation(conversation_id)
        if conversation is None:
            raise ReplyError(404, "conversation not found")
        agent_id = _PROVIDER_AGENTS.get(provider_id)
        if agent_id is None:
            raise ReplyError(400, "invalid provider_id")
        if provider_id != "codex" and provider_id not in await self.executor.available_providers():
            raise ReplyError(400, "provider_id is not configured")
        if self.is_busy(conversation_id):
            raise ReplyError(409, "conversation is busy")
        if conversation["provider_id"] != provider_id or conversation["agent_id"] != agent_id:
            self.storage.switch_provider(conversation_id, agent_id, provider_id)

    async def delete_conversation(self, conversation_id: str) -> None:
        if self.storage.get_conversation(conversation_id) is None:
            raise ReplyError(404, "conversation not found")
        if conversation_id == "main":
            raise ReplyError(409, "main cannot be deleted")
        if self.is_busy(conversation_id):
            raise ReplyError(409, "conversation is busy")
        orphan_urls = self.storage.delete_conversation(conversation_id)
        try:
            self.attachments.delete_urls(orphan_urls)
        except OSError:
            _LOG.warning("Conversation attachment cleanup failed", exc_info=True)
        self.events.close_conversation(conversation_id)

    def _enqueue(
        self,
        conversation_id: str,
        agent_id: str,
        provider_id: str,
        text: str,
        message_id: int,
        attachments: list[dict[str, object]],
    ) -> None:
        previous = self._pending.get(conversation_id)

        async def run() -> None:
            if previous is not None:
                try:
                    await previous
                except Exception:
                    pass
            await self._run_reply(
                conversation_id,
                agent_id,
                provider_id,
                text,
                message_id,
                attachments,
            )

        task = asyncio.create_task(run())
        self._pending[conversation_id] = task

        def finished(completed: asyncio.Task[None]) -> None:
            if self._pending.get(conversation_id) is completed:
                self._pending.pop(conversation_id, None)

        task.add_done_callback(finished)

    async def _run_reply(
        self,
        conversation_id: str,
        agent_id: str,
        provider_id: str,
        text: str,
        message_id: int,
        attachments: list[dict[str, object]],
    ) -> None:
        try:
            conversation = self.storage.get_conversation(conversation_id) or {}
            same_provider = conversation.get("provider_id") == provider_id
            thread_id = str(conversation.get("codex_thread_id") or "") if same_provider else ""
            inject_memory = not same_provider or not bool(conversation.get("memory_loaded"))
            include_memory = inject_memory or provider_id in _MEMORY_EVERY_REPLY
            now = await self._memory("read_now")
            home = await self._memory("read_home") if include_memory else ""
            ob = await self._memory("read_ob") if include_memory else ""
            shared = await self._memory("read_shared") if include_memory else ""

            memory_status = ""
            match = _EXPLICIT_MEMORY.fullmatch(text)
            if match:
                try:
                    await self.memory.hold(match.group(1).strip())
                    memory_status = "The user's explicit memory request was saved to Ombre Brain successfully."
                except Exception:
                    _LOG.warning("Ombre Brain write failed", exc_info=True)
                    memory_status = "Ombre Brain was unavailable, so the user's explicit memory request was not saved. Tell her plainly."
            request_context = "\n\n".join(value for value in (now, memory_status) if value)
            external = {
                "home_memory": home,
                "ob_memory": ob,
                "shared_memory": shared,
                "request_context": request_context,
            }

            if provider_id == "codex":
                reply_text = await self.codex_reply(
                    conversation_id, message_id, external, attachments,
                )
                next_thread_id = ""
            else:
                prior = [
                    public_message(row)
                    for row in self.storage.history_before(conversation_id, message_id, 200)
                ]
                prompt_text = (
                    f"{request_context}\n\nSienna's current message:\n{text}"
                    if request_context
                    else text
                )
                result = await self.executor.execute(
                    {
                        "conversation_id": conversation_id,
                        "current_message_id": message_id,
                        "agent_id": agent_id,
                        "provider_id": provider_id,
                        "text": prompt_text,
                        "thread_id": thread_id,
                        "include_memory": include_memory,
                        "home_memory": home,
                        "ob_memory": ob,
                        "shared_memory": shared,
                        "history": prior,
                        "attachments": attachments,
                    }
                )
                reply_text = str(result["text"])
                next_thread_id = str(result.get("thread_id") or "")

            self.storage.save_conversation_state(
                conversation_id,
                next_thread_id,
                agent_id,
                provider_id,
            )
            assistant = public_message(
                self.storage.save_message(
                    conversation_id,
                    "lucien",
                    agent_id,
                    "assistant",
                    reply_text,
                    [],
                )
            )
            publication = self.events.publish_message(conversation_id, assistant)
            if not publication["active_subscribers"]:
                try:
                    await self.executor.notify_reply(int(assistant["id"]))
                except Exception:
                    _LOG.warning("Web Push notification failed", exc_info=True)
            try:
                await self.memory.record(
                    {
                        "event_id": f"pwa-lucien-{conversation_id}-{message_id}",
                        "session_id": f"sienna-pwa:lucien:{conversation_id}",
                        "user_text": text,
                        "assistant_text": reply_text,
                        "agent_id": agent_id,
                    }
                )
            except Exception:
                _LOG.warning("Xinchao write failed", exc_info=True)
        except Exception:
            _LOG.exception("%s reply failed", agent_id)
            failure = public_message(
                self.storage.save_message(
                    conversation_id,
                    "lucien",
                    agent_id,
                    "assistant",
                    "Lucien 暂时没有成功回复，请稍后重试。",
                    [],
                )
            )
            self.events.publish_message(conversation_id, failure)

    async def _memory(self, method: str) -> str:
        try:
            return str(await getattr(self.memory, method)() or "")
        except Exception:
            _LOG.warning("Memory read failed: %s", method, exc_info=True)
            return ""
