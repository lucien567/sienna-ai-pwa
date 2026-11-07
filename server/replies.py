"""FastAPI-owned reply ordering and chat-side decisions."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from collections import deque
from collections.abc import Awaitable, Callable

from server.attachments import AttachmentStore
from server.codex_app_server import CodexTurnTimeout
from server.events import EventHub
from server.integrations import ProviderError
from server.space_context import ActionStreamFilter
from server.memory_observability import safe_error
from server.model_input import ModelInput, context_items as model_input_context_items
from server.storage import ChatStorage
from server.xinchao_bridge import bridge_display_text


_LOG = logging.getLogger(__name__)
_RECENT_REPLY_DIAGNOSTICS: deque[dict[str, object]] = deque(maxlen=50)


def recent_reply_diagnostics() -> list[dict[str, object]]:
    return list(reversed(_RECENT_REPLY_DIAGNOSTICS))
_PROVIDER_AGENTS = {
    "codex": "codex",
    "claude_code_cli": "claude",
    "anthropic_compatible": "claude",
    "openai_compatible": "claude",
}
_RECALL_GREETING = re.compile(r"^(?:你好|嗨|早安|早上好|晚安|在吗|老公|哈哈|嗯|好呀|谢谢)[！!。~～ ]*$")
# shortcut: local cues can miss implicit topics; calibrate against labeled chats before production enablement.
_RECALL_PERSONAL = re.compile(r"我|我们|咱们|以前|过去|上次|还记得|记不记得|忘|想起|想念|发现|感觉|觉得|曾经|经常|总是|习惯|担心|难过|开心")
_RECALL_EXPERIENCE = re.compile(
    r"以前|过去|上次|曾经|昨天|昨晚|当时|后来|之前|那次|小时候|"
    r"又|一直|经常|总是|习惯|忘|想起|想不起来|记不起来|记不清|想念|"
    r"发现|感觉|觉得|担心|难过|开心"
)
_RECALL_CONTEXT = re.compile(r"^(?:这件事|那件事|这个|那个|这些|那些|这事|那事)")
_RECALL_FILLER = re.compile(r"^(?:(?:嘿+|哈+|嗯+|唔+|诶+|欸+|哎+|哦+|噢+)[，,。！？!?、~～ ]*)+")
_RECALL_CONTEXT_ONLY = re.compile(
    r"^(?:(?:那|这)?(?:后来|之后|然后|结果|结局)|为啥|为什么|怎么回事|怎么了|还有呢|接着呢)"
    r"(?:呢|呀|啊|吗)?[？?。！!~～ ]*$"
)
_RECALL_TOPIC_FOLLOWUP = re.compile(
    r"^(?:那|那么|至于)(?P<topic>.+?)(?:呢|怎么样)[？?。！!~～ ]*$"
)
_RECALL_GENERIC_TOPIC = re.compile(r"^(?:你|我|我们|咱们|他|她|它|这个|那个|这件事|那件事)$")
_RECALL_MEMORY_SOURCE = re.compile(
    r"(?:(?<![a-z0-9_])ob(?![a-z0-9_])|ombre\s*brain|(?:长期)?记忆(?:里|中|库|系统)?)"
    r".{0,8}(?:写|存|记|查|找|有|放|留|读|看到)"
    r"|(?:写|存|记|查|找|有|放|留|读|看到).{0,8}"
    r"(?:(?<![a-z0-9_])ob(?![a-z0-9_])|ombre\s*brain|(?:长期)?记忆(?:里|中|库|系统)?)",
    re.IGNORECASE,
)
_RECALL_CORRECTION = re.compile(r"^(?:不对|不是|你记错了|我刚才说错了)")
_RECALL_AVOID = re.compile(r"(?:别|不要|不想|不用).{0,3}(?:提|聊|谈|回忆|翻).{0,4}(?:以前|过去|旧事)")
_RECALL_SENSITIVE = re.compile(r"(?i)api[_ -]?key|token|password|bearer\s+\S+|sk-[a-z0-9]+|https?://|www\.|```|身份证|手机号")
_RECALL_TASK = re.compile(r"^(?:请|麻烦|帮我|给我|你能|你帮我|可以帮我|检查|修改|写|翻译|运行|打开|搜索|查一下|看看)")
_RECALL_TOPIC = re.compile(r"还记得|回忆|以前|过去|上次|曾经|想起|想念|忘|记不住")
_RECALL_PAST = re.compile(r"还记得|回忆|以前|过去|上次|曾经|想起|想念")
_SHA256 = re.compile(r"[0-9a-fA-F]{64}")
_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,49}$", re.IGNORECASE)
_READING_EVENT_MARKER = "【共读真实 Sienna 事件】\n"
_XINCHAO_SELF_INTERACTIONS = {"sharing", "reflection", "discovery", "task_progress"}
_RELIABLE_WAIT_SECONDS = 11  # The observed successful gateway call took about 8.5s.
_RELIABLE_MAX_ITEMS = 4
_RELIABLE_CONTEXT_CHARS = 8_000  # Same worst-case body budget as the former two 4k items.
# shortcut: history recall needs an explicit image reference until the UI can reference a message.
_HISTORICAL_IMAGE_REFERENCE = re.compile(
    r"(?:刚才|之前|前面|上次|上一|那|这|这些|那些).{0,8}(?:张|个|些)?(?:图|图片|照片|截图|相片)"
    r"|(?:图|图片|照片|截图|相片)(?:里|中|上|呢|吗|是什么|有什么|怎么看)"
    r"|(?:再|重新)(?:看|分析|识别)(?:一下|一遍|一次)?"
    r"|(?:previous|earlier|last|that|those|the)\s+(?:image|photo|picture|screenshot)s?\b",
    re.IGNORECASE,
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
    try:
        presentation = json.loads(str(row.get("presentation") or "{}"))
    except json.JSONDecodeError:
        presentation = {}
    if not isinstance(presentation, dict):
        presentation = {}
    role = str(row["role"])
    sender_id = str(row.get("sender_id") or "")
    bridge_turn = role == "user" and sender_id.startswith("xinchao-bridge-")
    return {
        "id": row["id"],
        "ts": row["created_at"],
        "from": "bridge" if bridge_turn else ("human" if role == "user" else "ai"),
        "kind": "bridge" if bridge_turn else ("user" if role == "user" else "reply"),
        "text": presentation.get("prose", row["text"]),
        "meta": {
            "conversation_id": row["conversation_id"],
            "sender_id": row["sender_id"],
            "agent_id": row.get("agent_id") or "codex",
            "reply_to_message_id": row.get("reply_to_message_id"),
            "reply_status": row.get("reply_status") or "succeeded",
            **({"presentation": presentation} if presentation else {}),
            **({"attachments": attachments} if attachments else {}),
        },
    }


def _reading_event_text(turn_context: str) -> str:
    if _READING_EVENT_MARKER not in turn_context:
        return ""
    return turn_context.split(_READING_EVENT_MARKER, 1)[1].strip()


def _split_turn_context(turn_context: str) -> tuple[str, str]:
    value = turn_context.strip()
    if not value:
        return "", ""
    if value.startswith("【共读真实 Sienna 事件】"):
        return "", value
    if value.startswith("【共读室应用上下文】") and "\n书名：" in value:
        application, quoted = value.split("\n书名：", 1)
        return application.strip(), ("书名：" + quoted).strip()
    return value, ""


def _space_action_instructions(space_context: str) -> str:
    if not space_context.strip():
        return ""
    try:
        payload = json.loads(space_context)
    except json.JSONDecodeError:
        return ""
    if not isinstance(payload, dict):
        return ""

    schemas: list[str] = []
    bookshelf = payload.get("bookshelf")
    if isinstance(bookshelf, list) and bookshelf:
        schemas.append('{"type":"reading_invite","book_id":"...","reason":"..."}')

    sources: list[object] = []
    for key in ("recent_continuation", "related_real_history"):
        value = payload.get(key)
        if isinstance(value, list):
            sources.extend(value)
    if any(
        isinstance(item, dict) and item.get("source_type") and item.get("source_id")
        for item in sources
    ):
        schemas.append(
            '{"type":"source_quote","source_type":"...","source_id":"...","book_id":"..."}'
        )

    if not schemas:
        return ""
    return (
        "Home action protocol for this turn: if using one of the available actions, "
        "append a JSON array inside <home-actions>...</home-actions>. Available schemas: "
        + " ".join(schemas)
    )


class ReplyCoordinator:
    def __init__(
        self,
        storage: ChatStorage,
        attachments: AttachmentStore,
        events: EventHub,
        memory,
        executor,
        codex_reply: Callable[[str, int, dict[str, object]], Awaitable[object]],
        memory_writer=None,
        memory_observability=None,
        reliable_recall_enabled: bool = False,
        reliable_trial_conversation_id: str | None = None,
        reliable_trial_message_sha256: str | None = None,
        context_prompt: Callable[[str, int, dict[str, object]], Awaitable[ModelInput]] | None = None,
        auto_reconcile: Callable[[str, list[dict[str, str]]], Awaitable[str | None]] | None = None,
        space_context: Callable[[str, int, str], str] | None = None,
        present_reply: Callable[[str], tuple[str, dict[str, object]]] | None = None,
        settle_reading_action: Callable[[str, int, int, str], dict[str, object]] | None = None,
        voice_service=None,
    ) -> None:
        self.storage = storage
        self.attachments = attachments
        self.events = events
        self.memory = memory
        self.executor = executor
        self.codex_reply = codex_reply
        self.memory_writer = memory_writer
        self.memory_observability = memory_observability
        self.reliable_recall_enabled = reliable_recall_enabled
        self._trial_conversation_id = reliable_trial_conversation_id
        self._trial_hashes: frozenset[str] | None = None
        if reliable_trial_conversation_id is not None or reliable_trial_message_sha256 is not None:
            parts = (reliable_trial_message_sha256 or "").split(",")
            valid = (
                bool(re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", reliable_trial_conversation_id or ""))
                and 1 <= len(parts) <= 6
                and all(_SHA256.fullmatch(part.strip()) for part in parts)
            )
            hashes = [part.strip().lower() for part in parts]
            self._trial_hashes = frozenset(hashes) if valid and len(set(hashes)) == len(hashes) else frozenset()
        self._trial_gateway_requests = 0
        self._pending: dict[str, asyncio.Task[None]] = {}
        self._bridge_lock = asyncio.Lock()
        # Only Codex co-reading auto-comments run beside the ordinary FIFO queue.
        self._auto_pending: dict[str, asyncio.Task[None]] = {}
        self._latest_manual: dict[str, int] = {}
        self.auto_reconcile = auto_reconcile
        self.space_context = space_context
        self.present_reply = present_reply
        self.settle_reading_action = settle_reading_action
        self.voice_service = voice_service
        self._memory_tasks: set[asyncio.Task[None]] = set()
        self._reliable_inflight: asyncio.Task[dict[str, object]] | None = None
        self._recent_reliable_queries: dict[str, tuple[str, float]] = {}
        self.context_prompt = context_prompt

    @property
    def any_busy(self) -> bool:
        return bool(self._pending or self._auto_pending)

    def is_busy(self, conversation_id: str) -> bool:
        return conversation_id in self._pending or conversation_id in self._auto_pending

    def reliable_trial_status(self) -> dict[str, bool | int]:
        return {
            "enabled": False,
            "gateway_requests": self._trial_gateway_requests,
        }

    def reliable_recall_status(self) -> dict[str, bool | str]:
        # Chat-side recall is owned by the unmodified Xinchao-Nian runtime.
        # The older Home reliable-recall implementation remains available only
        # to legacy tests/tools and is not part of the reply path.
        return {"enabled": False, "mode": "xinchao_native"}

    def _reliable_enabled_for(self, conversation_id: str, text: str) -> bool:
        if not self.reliable_recall_enabled:
            return False
        if self._trial_hashes is None:
            return True
        return bool(
            self._trial_hashes
            and conversation_id == self._trial_conversation_id
            and hashlib.sha256(text.encode("utf-8")).hexdigest() in self._trial_hashes
        )

    def _trial_message(self, conversation_id: str, text: str) -> bool:
        return self._trial_hashes is not None and self._reliable_enabled_for(conversation_id, text)

    async def submit(
        self,
        conversation_id: str,
        sender_id: str,
        requested_agent_id: str,
        requested_provider_id: str,
        text: str,
        attachments: list[dict[str, object]],
        turn_context: str = "",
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
        if any(item.get("kind") == "image" for item in resolved):
            try:
                self.executor.ensure_vision(provider_id)
            except ProviderError as error:
                raise ReplyError(400, str(error)) from error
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
            turn_context=turn_context,
        )
        reading_turn = conversation_id.startswith("reading-")
        co_reading_turn = reading_turn and sender_id == "co-reading"
        independent_co_reading = co_reading_turn and not _reading_event_text(turn_context)
        memory_eligible = True
        if self.memory_writer:
            self.memory_writer.note_activity(conversation_id, int(row["id"]))
        memory_intent = (
            self.memory_writer.intent(text)
            if self.memory_writer and sender_id == "sienna"
            else ""
        )
        if not self._trial_message(conversation_id, text):
            if memory_intent == "remember":
                self.memory_writer.begin(conversation_id, int(row["id"]))
            elif memory_intent == "suppress":
                self.memory_writer.suppress(conversation_id, int(row["id"]))
        message = public_message(row)
        self.events.publish_message(conversation_id, message)
        if reading_turn and sender_id == "sienna":
            self._latest_manual[conversation_id] = int(row["id"])
        self._enqueue(
            conversation_id, agent_id, provider_id, text, int(row["id"]), resolved,
            independent_auto=independent_co_reading,
            turn_context=turn_context,
            memory_eligible=memory_eligible,
        )
        return message

    async def submit_bridge(
        self,
        conversation_id: str,
        delivery_id: str,
        reason: str,
        text: str,
        sender_id: str,
    ) -> tuple[dict[str, object], bool]:
        """Accept one upstream Runtime Bridge turn without impersonating Sienna."""
        conversation_id = conversation_id.strip() or "main"
        if len(conversation_id) > 100 or not text.strip():
            raise ReplyError(400, "invalid bridge delivery")
        async with self._bridge_lock:
            conversation = self.storage.get_conversation(conversation_id)
            if conversation is None:
                agent_id = "codex"
                provider_id = "codex"
                self.storage.bind_conversation(conversation_id, agent_id, provider_id)
            else:
                provider_id = str(conversation["provider_id"])
                agent_id = str(conversation["agent_id"])
            if provider_id != "codex" and provider_id not in await self.executor.available_providers():
                raise ReplyError(503, "bridge target provider is not configured")

            presentation = {
                "prose": bridge_display_text(reason, text),
                "source_type": "xinchao_bridge",
                "bridge_reason": reason,
                **({"response_mode": "ambient"} if reason != "self_signal" else {}),
            }
            row, duplicate, status = self.storage.reserve_xinchao_bridge_delivery(
                delivery_id,
                reason,
                conversation_id,
                agent_id,
                text,
                sender_id,
                presentation,
            )
            message = public_message(row)
            if status == "accepted":
                return message, True

            if not duplicate:
                self.events.publish_message(conversation_id, message)
            self._enqueue(
                conversation_id,
                agent_id,
                provider_id,
                text,
                int(row["id"]),
                [],
                memory_eligible=False,
                bridge_turn=True,
            )
            self.storage.accept_xinchao_bridge_delivery(delivery_id)
            return message, duplicate

    def history_resend_preview(
        self,
        conversation_id: str,
        user_message_id: int,
    ) -> dict[str, object]:
        source = self.storage.message_by_id(user_message_id)
        if (
            source is None
            or source["role"] != "user"
            or source["conversation_id"] != conversation_id
        ):
            raise ReplyError(404, "source user message not found")
        if str(source.get("sender_id") or "").startswith("xinchao-bridge-"):
            raise ReplyError(409, "bridge messages cannot be history-resent")
        return {
            "later_message_count": self.storage.later_message_count(conversation_id, user_message_id),
            "text": str(source["text"]),
        }

    async def resend_history_message(
        self,
        conversation_id: str,
        user_message_id: int,
        text: str,
        expected_later_count: int,
    ) -> dict[str, object]:
        if self.is_busy(conversation_id):
            raise ReplyError(409, "conversation is busy")
        source = self.storage.message_by_id(user_message_id)
        if (
            source is None
            or source["role"] != "user"
            or source["conversation_id"] != conversation_id
        ):
            raise ReplyError(404, "source user message not found")
        conversation = self.storage.get_conversation(conversation_id)
        if conversation is None:
            raise ReplyError(404, "conversation not found")
        provider_id = str(conversation["provider_id"])
        agent_id = _PROVIDER_AGENTS.get(provider_id)
        if agent_id is None:
            raise ReplyError(400, "invalid provider_id")
        if provider_id != "codex" and provider_id not in await self.executor.available_providers():
            raise ReplyError(400, "provider_id is not configured")
        try:
            attachment_refs = json.loads(str(source.get("attachments") or "[]"))
        except json.JSONDecodeError:
            attachment_refs = []
        attachments = attachment_refs if isinstance(attachment_refs, list) else []
        # Validate local attachment references before applying the confirmed truncation.
        resolved = self.attachments.resolve(attachments)
        if any(item.get("kind") == "image" for item in resolved):
            try:
                self.executor.ensure_vision(provider_id)
            except ProviderError as error:
                raise ReplyError(400, str(error)) from error
        text = text.strip() or ("请查看我发送的附件。" if resolved else "")
        if not text:
            raise ReplyError(400, "text is required")
        try:
            self.storage.truncate_conversation_from(
                conversation_id,
                user_message_id,
                expected_later_count,
            )
        except ValueError as error:
            raise ReplyError(409, str(error)) from error
        except LookupError as error:
            raise ReplyError(404, str(error)) from error
        return await self.submit(
            conversation_id,
            str(source["sender_id"]),
            agent_id,
            provider_id,
            text,
            attachments,
            str(source.get("turn_context") or ""),
        )

    async def retry(self, assistant_message_id: int, mode: str) -> dict[str, object]:
        if mode not in {"failure_retry", "regenerate"}:
            raise ReplyError(400, "invalid retry mode")
        assistant = self.storage.message_by_id(assistant_message_id)
        if assistant is None or assistant["role"] != "assistant":
            raise ReplyError(404, "assistant message not found")
        conversation_id = str(assistant["conversation_id"])
        if self.is_busy(conversation_id):
            raise ReplyError(409, "conversation is busy")
        status = str(assistant.get("reply_status") or "succeeded")
        if mode == "failure_retry" and status != "failed":
            raise ReplyError(409, "reply is not failed")
        if mode == "regenerate" and status != "succeeded":
            raise ReplyError(409, "reply is not ready to regenerate")
        if mode == "regenerate" and self.storage.later_message_count(
            conversation_id, assistant_message_id,
        ):
            raise ReplyError(409, "older reply requires history resend")

        source_id = assistant.get("reply_to_message_id")
        source = self.storage.message_by_id(int(source_id)) if source_id else None
        if (
            source is None
            or source["role"] != "user"
            or source["conversation_id"] != conversation_id
        ):
            source = self.storage.previous_user_message(conversation_id, assistant_message_id)
        if source is None:
            raise ReplyError(409, "source user message is unavailable")

        conversation = self.storage.get_conversation(conversation_id)
        if conversation is None:
            raise ReplyError(404, "conversation not found")
        try:
            attachment_refs = json.loads(str(source.get("attachments") or "[]"))
        except json.JSONDecodeError:
            attachment_refs = []
        resolved = self.attachments.resolve(attachment_refs if isinstance(attachment_refs, list) else [])
        agent_id = str(conversation["agent_id"])
        provider_id = str(conversation["provider_id"])
        retrying = self.storage.update_reply(
            assistant_message_id,
            "Lucien 正在重新尝试…",
            "retrying",
            int(source["id"]),
        )
        message = public_message(retrying)
        self.events.publish_message(conversation_id, message)
        bridge_turn = str(source.get("sender_id") or "").startswith("xinchao-bridge-")
        self._enqueue(
            conversation_id,
            agent_id,
            provider_id,
            str(source["text"]),
            int(source["id"]),
            resolved,
            assistant_message_id,
            turn_context=str(source.get("turn_context") or ""),
            independent_auto=(
                conversation_id.startswith("reading-")
                and source.get("sender_id") == "co-reading"
                and not _reading_event_text(str(source.get("turn_context") or ""))
            ),
            memory_eligible=not bridge_turn,
            bridge_turn=bridge_turn,
        )
        return message

    async def wait_idle(self, conversation_id: str) -> None:
        tasks = [task for task in (
            self._pending.get(conversation_id), self._auto_pending.get(conversation_id)
        ) if task is not None]
        if tasks:
            await asyncio.gather(*tasks)

    async def wait_memory_idle(self) -> None:
        while self._memory_tasks:
            tasks = tuple(self._memory_tasks)
            await asyncio.gather(*tasks, return_exceptions=True)
            self._memory_tasks.difference_update(tasks)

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
        reply_message_id: int | None = None,
        *,
        independent_auto: bool = False,
        turn_context: str = "",
        memory_eligible: bool = True,
        bridge_turn: bool = False,
    ) -> None:
        queue = self._auto_pending if independent_auto else self._pending
        previous = queue.get(conversation_id)
        queued_at = time.monotonic()
        chat_settings_snapshot = (
            dict(self.executor.chat_settings(""))
            if provider_id == "codex" and hasattr(self.executor, "chat_settings")
            else {}
        )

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
                queued_at,
                reply_message_id,
                chat_settings_snapshot=chat_settings_snapshot,
                independent_auto=independent_auto,
                turn_context=turn_context,
                memory_eligible=memory_eligible,
                bridge_turn=bridge_turn,
            )

        task = asyncio.create_task(run())
        queue[conversation_id] = task

        def finished(completed: asyncio.Task[None]) -> None:
            if queue.get(conversation_id) is completed:
                queue.pop(conversation_id, None)

        task.add_done_callback(finished)

    async def _run_reply(
        self,
        conversation_id: str,
        agent_id: str,
        provider_id: str,
        text: str,
        message_id: int,
        attachments: list[dict[str, object]],
        queued_at: float,
        reply_message_id: int | None = None,
        *,
        chat_settings_snapshot: dict[str, object] | None = None,
        independent_auto: bool = False,
        turn_context: str = "",
        memory_eligible: bool = True,
        bridge_turn: bool = False,
    ) -> None:
        reply_started = time.monotonic()
        phase_times: dict[str, float] = {}
        projection_diagnostics: dict[str, object] = {}
        reconnect_count = 0
        reconnect_started_at: float | None = None
        reconnect_seconds = 0.0
        partial_chunks: list[str] = []
        memory_intent = ""
        injection_event_id = None
        route: dict[str, object] = {"provider_id": provider_id}

        def duration(start: str, end: str) -> int | None:
            if start not in phase_times or end not in phase_times:
                return None
            return round((phase_times[end] - phase_times[start]) * 1000)

        def save_diagnostic(
            status: str,
            finished_at: float,
            usage: dict[str, object] | None = None,
        ) -> dict[str, object]:
            raw_usage = usage or {}
            input_tokens = raw_usage.get("input_tokens")
            cached_tokens = raw_usage.get("cached_input_tokens")
            cache_percent = (
                round(100 * cached_tokens / input_tokens, 1)
                if isinstance(input_tokens, int) and input_tokens > 0
                and isinstance(cached_tokens, int) and 0 <= cached_tokens <= input_tokens
                else None
            )
            reconnect_total = reconnect_seconds
            if reconnect_started_at is not None:
                reconnect_total += finished_at - reconnect_started_at
            phase_times["finished"] = finished_at
            provider_finished_at = phase_times.get("provider_finished", finished_at)
            item = {
                "provider": provider_id,
                "message_id": message_id,
                "status": status,
                "queue_ms": round((reply_started - queued_at) * 1000),
                "memory_ms": duration("reply_started", "prefetch_done"),
                "context_ms": duration("provider_started", "submission"),
                "app_server_start_ms": duration("submission", "app_server_started"),
                "request_submit_ms": duration("app_server_started", "request_submitted"),
                "first_raw_text_ms": duration("request_submitted", "raw_first_text"),
                "first_published_delta_ms": duration("request_submitted", "first_published_delta"),
                "reply_complete_ms": duration("request_submitted", "finished"),
                "provider_total_ms": (
                    round((provider_finished_at - phase_times["submission"]) * 1000)
                    if "submission" in phase_times else None
                ),
                "total_ms": round((finished_at - reply_started) * 1000),
                "elapsed_ms": round((finished_at - queued_at) * 1000),
                # Legacy clients used this reply-start-relative field.
                "first_delta_ms": duration("reply_started", "first_published_delta"),
                "reconnect_count": reconnect_count,
                "reconnect_ms": round(reconnect_total * 1000),
                "projection_mode": projection_diagnostics.get("projection_mode"),
                "input_chars": projection_diagnostics.get("input_chars"),
                "estimated_input_tokens": projection_diagnostics.get("estimated_input_tokens"),
                "input_tokens": input_tokens if isinstance(input_tokens, int) else None,
                "cached_input_tokens": cached_tokens if isinstance(cached_tokens, int) else None,
                "cache_hit_percent": cache_percent,
            }
            _RECENT_REPLY_DIAGNOSTICS.append(item)
            return item

        phase_times["reply_started"] = reply_started
        try:
            conversation = self.storage.get_conversation(conversation_id) or {}
            source_message = self.storage.message_by_id(message_id) or {}
            source_sender_id = str(source_message.get("sender_id") or "")
            reading_event_text = _reading_event_text(
                str(source_message.get("turn_context") or turn_context)
            )
            user_arrival = source_sender_id == "sienna" or bool(reading_event_text)
            same_provider = conversation.get("provider_id") == provider_id
            thread_id = str(conversation.get("codex_thread_id") or "") if same_provider else ""
            include_memory = False
            context_query = "\n".join(
                part for part in (turn_context[:1400], text) if part
            ).strip()
            xinchao_session_id = f"sienna-pwa:lucien:{conversation_id}"[:120]
            refresh_xinchao_session = (
                not bool(conversation.get("memory_loaded"))
                and reply_message_id is None
            )

            # Xinchao's realtime hook treats the user's arrival as the first
            # event of the turn. Let heartbeat + /v1/now settle before taking
            # the session-start envelope so both views observe the same state.
            now_result = (
                await self._xinchao_turn_input(xinchao_session_id)
                if user_arrival and not bridge_turn
                else self._empty_xinchao_item(
                    "xinchao_now", "xinchao_v1_now", "心潮念 /v1/now",
                )
            )
            session_result = await self._xinchao_session_input(
                xinchao_session_id,
                refresh=refresh_xinchao_session,
            )
            phase_times["prefetch_done"] = time.monotonic()
            delivery_mode = "xinchao_native"
            if self.memory_observability:
                injection_event_id = self.memory_observability.begin(
                    conversation_id, message_id, provider_id, delivery_mode,
                )
            home = ""
            ob = ""
            if self.memory_observability:
                session_item = dict(session_result["item"])
                section_items = [
                    dict(item)
                    for item in session_result.get("sections") or []
                    if isinstance(item, dict)
                ]
                if provider_id == "claude_code_cli" and thread_id:
                    # Claude resume keeps the session-start envelope in the
                    # provider-owned window. It is available to the model but
                    # is not resent by this request.
                    session_item["selection_status"] = "not_selected"
                    session_item["title"] = (
                        "心潮念 xinchao_context(session_start)（Claude resume，本轮未重发）"
                    )
                    for item in section_items:
                        item["selection_status"] = "not_selected"
                self.memory_observability.save_retrieval(
                    injection_event_id,
                    delivery_mode,
                    [
                        session_item,
                        *section_items,
                        now_result["item"],
                    ],
                )

            def context_prepared(
                context_items: list[dict[str, object]] | None = None,
            ) -> None:
                if self.memory_observability:
                    self.memory_observability.context_prepared(
                        injection_event_id, context_items,
                    )

            def submission_attempted() -> None:
                phase_times.setdefault("submission", time.monotonic())
                if self.memory_observability:
                    self.memory_observability.submission_attempted(injection_event_id)

            def projection_prepared(details: dict[str, object]) -> None:
                projection_diagnostics.update(details)

            def provider_diagnostic(phase: str) -> None:
                nonlocal reconnect_count, reconnect_started_at, reconnect_seconds
                now = time.monotonic()
                if phase in {"app_server_started", "request_submitted", "raw_first_text"}:
                    phase_times.setdefault(phase, now)
                elif phase == "reconnect_started":
                    reconnect_count += 1
                    if reconnect_started_at is None:
                        reconnect_started_at = now
                elif phase == "reconnect_ended" and reconnect_started_at is not None:
                    reconnect_seconds += now - reconnect_started_at
                    reconnect_started_at = None

            memory_intent = (
                self.memory_writer.intent(text)
                if self.memory_writer and memory_eligible and source_sender_id == "sienna"
                else ""
            )
            chat_options = self.executor.chat_settings("") if hasattr(self.executor, "chat_settings") else {}
            stream_enabled = (
                chat_options.get("stream_enabled") is True
                if provider_id == "codex"
                else chat_options.get("claude_stream_enabled") is True
                if provider_id == "claude_code_cli"
                else (self.executor._config(provider_id) or {}).get("stream_enabled") is True if hasattr(self.executor, "_config") else False
            )
            delta_sequence = 0
            action_filter = ActionStreamFilter()

            def publish_visible_delta(delta: str) -> None:
                nonlocal delta_sequence
                if not delta:
                    return
                partial_chunks.append(delta)
                delta_sequence += 1
                self.events.publish_event(
                    conversation_id, "reply_delta",
                    {"message_id": message_id, "sequence": delta_sequence, "delta": delta},
                )
                phase_times.setdefault("first_published_delta", time.monotonic())

            def reply_delta(delta: str) -> None:
                if not stream_enabled or independent_auto or not delta:
                    return
                publish_visible_delta(action_filter.feed(delta))

            try:
                cross_space = (
                    self.space_context(conversation_id, message_id, context_query)
                    if self.space_context else ""
                )
            except Exception:
                _LOG.warning("Cross-space context retrieval failed", exc_info=True)
                cross_space = ""
            voice_instruction = ""
            if self.voice_service and not independent_auto:
                try:
                    voice_instruction = self.voice_service.instructions(conversation_id)
                except Exception:
                    _LOG.warning("Voice settings unavailable; continuing text reply")
            application_context, quoted_context = _split_turn_context(turn_context)
            action_instruction = _space_action_instructions(cross_space)
            application_context = "\n\n".join(
                part for part in (
                    application_context,
                    action_instruction,
                    voice_instruction,
                )
                if part
            )
            external = {
                "personalization": self.storage.get_custom_instructions(),
                "home_memory": home,
                "ob_memory": ob,
                "xinchao_session": session_result,
                "xinchao_now": now_result,
                "application_context": application_context,
                "quoted_context": quoted_context,
                "space_context": cross_space,
                "_context_prepared_observer": context_prepared,
                "_submission_observer": submission_attempted,
                "_projection_observer": projection_prepared,
                "_provider_diagnostic_observer": provider_diagnostic,
                "_reply_delta_observer": reply_delta,
                "_auto_draft": independent_auto,
                "_chat_settings_snapshot": chat_settings_snapshot or {},
            }

            projected_input: ModelInput | None = None
            if self.context_prompt is not None:
                projected_input = await self.context_prompt(
                    conversation_id, message_id, external,
                )
                external["_projected_input"] = projected_input

            prior, vision_attachments = self._history_with_vision(
                conversation_id, message_id, text, attachments,
            )
            phase_times["provider_started"] = time.monotonic()
            if provider_id == "codex":
                result = await self.codex_reply(
                    conversation_id, message_id, external, vision_attachments,
                )
                reply_text = str(result.get("text") or "") if isinstance(result, dict) else str(result)
                route = (
                    dict(result.get("route") or {})
                    if isinstance(result, dict)
                    else {"provider_id": "codex", "profile_id": "", "model": ""}
                )
                next_thread_id = ""
            else:
                projection_mode = str(projection_diagnostics.get("projection_mode") or "plain")
                reset_claude = bool(
                    projected_input is not None
                    and provider_id == "claude_code_cli"
                    and (not thread_id or projection_mode in {"incremental", "rebuild"})
                )
                use_projection = bool(
                    projected_input is not None
                    and (provider_id != "claude_code_cli" or reset_claude)
                )
                if use_projection and projected_input is not None:
                    context_prepared(model_input_context_items(projected_input))
                result = await self.executor.execute(
                    {
                        "conversation_id": conversation_id,
                        "current_message_id": message_id,
                        "agent_id": agent_id,
                        "provider_id": provider_id,
                        "text": text,
                        "model_input": projected_input if use_projection else None,
                        "current_message": (
                            projected_input.current_message
                            if provider_id == "claude_code_cli"
                            and thread_id
                            and projected_input is not None
                            else None
                        ),
                        "thread_id": "" if reset_claude else thread_id,
                        "include_memory": include_memory and not use_projection,
                        "personalization": external["personalization"],
                        "home_memory": "" if use_projection else home,
                        "ob_memory": "" if use_projection else ob,
                        "xinchao_session": (
                            {}
                            if use_projection or (provider_id == "claude_code_cli" and thread_id)
                            else session_result
                        ),
                        "xinchao_now": {} if use_projection else now_result,
                        "application_context": "" if use_projection else application_context,
                        "quoted_context": "" if use_projection else quoted_context,
                        "space_context": "" if use_projection else external["space_context"],
                        "history": [] if use_projection else prior,
                        "attachments": vision_attachments if use_projection else attachments,
                        "_context_prepared_observer": context_prepared,
                        "_submission_observer": submission_attempted,
                        "_reply_delta_observer": reply_delta,
                    }
                )
                reply_text = str(result["text"])
                route = dict(result.get("route") or {
                    "provider_id": provider_id,
                    "profile_id": "",
                    "model": "",
                })
                next_thread_id = str(result.get("thread_id") or "")

            provider_done = time.monotonic()
            phase_times["provider_finished"] = provider_done
            usage = result.get("usage") if isinstance(result, dict) else None
            usage = usage if isinstance(usage, dict) else {}
            if stream_enabled and not independent_auto:
                publish_visible_delta(action_filter.finish())
            if independent_auto:
                # The draft was not streamed or published. Only publish after
                # newer manual turns have finished and the draft was reconciled.
                reply_text = await self._settle_auto_comment(
                    conversation_id, message_id, reply_text,
                )
            presentation: dict[str, object] = {}
            if self.present_reply:
                try:
                    reply_text, presentation = self.present_reply(reply_text)
                    if self.voice_service:
                        reply_text, presentation = self.voice_service.decorate_reply(reply_text, presentation, conversation_id)
                except Exception:
                    _LOG.warning("Reply presentation validation failed", exc_info=True)

            if self.memory_observability:
                self.memory_observability.finish(
                    injection_event_id, "succeeded", route=route,
                )

            if not independent_auto:
                self.storage.save_conversation_state(
                    conversation_id,
                    next_thread_id,
                    agent_id,
                    provider_id,
                )
            if reply_message_id is None:
                assistant_row = self.storage.save_message(
                    conversation_id,
                    "lucien",
                    agent_id,
                    "assistant",
                    reply_text,
                    [],
                    reply_to_message_id=message_id,
                    reply_status="succeeded",
                    presentation=presentation,
                )
            else:
                assistant_row = self.storage.update_reply(
                    reply_message_id,
                    reply_text,
                    "succeeded",
                    message_id,
                    presentation=presentation,
                )
            assistant = public_message(assistant_row)
            reading_outcome: dict[str, object] = {}
            if source_sender_id == "co-reading" and self.settle_reading_action:
                try:
                    reading_outcome = self.settle_reading_action(
                        conversation_id,
                        message_id,
                        int(assistant_row["id"]),
                        reply_text,
                    )
                except Exception:
                    _LOG.warning("Co-reading action settlement failed", exc_info=True)
                    reading_outcome = {"memory_eligible": False}
            effective_memory_eligible = (
                memory_eligible
                and (
                    reading_outcome.get("memory_eligible") is True
                    if source_sender_id == "co-reading"
                    else True
                )
            )
            if self.memory_observability:
                self.memory_observability.finish(
                    injection_event_id,
                    "succeeded",
                    assistant_message_id=int(assistant_row["id"]),
                    route=route,
                )
            publication = self.events.publish_message(conversation_id, assistant)
            diagnostic = save_diagnostic("succeeded", time.monotonic(), usage)
            _LOG.info(
                "reply_timing provider=%s conversation=%s message_id=%s "
                "queue_ms=%s prefetch_ms=%s context_ms=%s provider_total_ms=%s total_ms=%s "
                "first_raw_text_ms=%s first_published_delta_ms=%s reconnect_count=%s reconnect_ms=%s "
                "projection_mode=%s input_chars=%s estimated_input_tokens=%s "
                "input_tokens=%s cached_input_tokens=%s cache_hit_percent=%s",
                provider_id, conversation_id, message_id,
                diagnostic["queue_ms"], diagnostic["memory_ms"], diagnostic["context_ms"],
                diagnostic["provider_total_ms"], diagnostic["total_ms"],
                diagnostic["first_raw_text_ms"], diagnostic["first_published_delta_ms"],
                diagnostic["reconnect_count"], diagnostic["reconnect_ms"],
                diagnostic["projection_mode"], diagnostic["input_chars"],
                diagnostic["estimated_input_tokens"], diagnostic["input_tokens"],
                diagnostic["cached_input_tokens"], diagnostic["cache_hit_percent"],
            )
            if not publication["active_subscribers"] and not conversation_id.startswith("reading-"):
                try:
                    await self.executor.notify_reply(int(assistant["id"]))
                except Exception:
                    _LOG.warning("Web Push notification failed", exc_info=True)
            try:
                xinchao_settlement: dict[str, object] | None = None
                if source_sender_id == "co-reading" and effective_memory_eligible:
                    visible_reply = str(reading_outcome.get("text") or "").strip()
                    if reading_event_text and visible_reply:
                        xinchao_settlement = await self.memory.record(
                            {
                                "event_id": f"pwa-lucien-{conversation_id}-{message_id}",
                                "session_id": f"sienna-pwa:lucien:{conversation_id}",
                                "user_text": reading_event_text,
                                "assistant_text": visible_reply,
                                "agent_id": agent_id,
                            }
                        )
                    else:
                        interaction_type = str(
                            reading_outcome.get("interaction_type") or ""
                        ).strip()
                        if interaction_type in _XINCHAO_SELF_INTERACTIONS:
                            xinchao_settlement = await self.memory.record_self(
                                {
                                    "event_id": f"pwa-lucien-{conversation_id}-{message_id}",
                                    "session_id": f"sienna-pwa:lucien:{conversation_id}",
                                    "interaction_type": interaction_type,
                                }
                            )
                elif memory_eligible:
                    xinchao_settlement = await self.memory.record(
                        {
                            "event_id": f"pwa-lucien-{conversation_id}-{message_id}",
                            "session_id": f"sienna-pwa:lucien:{conversation_id}",
                            "user_text": text,
                            "assistant_text": reply_text,
                            "agent_id": agent_id,
                        }
                    )
                if self.memory_observability and isinstance(xinchao_settlement, dict):
                    self.memory_observability.save_xinchao_settlement(
                        injection_event_id, xinchao_settlement,
                    )
            except Exception:
                _LOG.warning("Xinchao write failed", exc_info=True)
            if memory_intent == "remember" and not self._trial_message(conversation_id, text):
                if self.memory_writer.is_suppressed(conversation_id, message_id):
                    self.memory_writer.finish(conversation_id, message_id)
                    self.events.publish_event(
                        conversation_id,
                        "memory_status",
                        {"status": "suppressed", "message_id": message_id},
                    )
                    return
                self.events.publish_event(
                    conversation_id,
                    "memory_status",
                    {"status": "pending", "message_id": message_id},
                )
                self._start_memory_write(
                    conversation_id,
                    message_id,
                    int(assistant_row["id"]),
                    memory_intent,
                    route,
                    visible=True,
                )
            elif (
                not memory_intent
                and self.memory_writer
                and self.memory_writer.autonomous_enabled
                and effective_memory_eligible
                and not self._trial_message(conversation_id, text)
            ):
                self._start_memory_write(
                    conversation_id,
                    message_id,
                    int(assistant_row["id"]),
                    "autonomous",
                    route,
                    visible=False,
                )
        except asyncio.CancelledError:
            diagnostic = save_diagnostic("cancelled", time.monotonic())
            _LOG.info(
                "reply_timing provider=%s conversation=%s message_id=%s status=cancelled total_ms=%d",
                provider_id, conversation_id, message_id,
                diagnostic["total_ms"],
            )
            if self.memory_observability:
                self.memory_observability.finish(
                    injection_event_id, "cancelled", route=route,
                )
            if reply_message_id is not None:
                cancelled = self.storage.update_reply(
                    reply_message_id,
                    "Lucien 暂时没有成功回复，请稍后重试。",
                    "failed",
                    message_id,
                )
                self.events.publish_message(conversation_id, public_message(cancelled))
            raise
        except Exception as error:
            diagnostic = save_diagnostic("failed", time.monotonic())
            _LOG.info(
                "reply_timing provider=%s conversation=%s message_id=%s status=failed total_ms=%d",
                provider_id, conversation_id, message_id,
                diagnostic["total_ms"],
            )
            if memory_intent == "remember" and self.memory_writer:
                self.memory_writer.finish(conversation_id, message_id)
            _LOG.exception("%s reply failed", agent_id)
            if isinstance(error, CodexTurnTimeout):
                text = "Lucien 这次思考超时了。原消息已保留，可以手动重试。"
            elif isinstance(error, ProviderError):
                text = f"模型通道调用失败：{error}"
            else:
                text = "Lucien 暂时没有成功回复，请稍后重试。"
            if partial_chunks:
                text = "".join(partial_chunks) + "\n\n[回复未完成，连接或模型发生错误；可手动重试。]"
            if reply_message_id is None:
                failure_row = self.storage.save_message(
                    conversation_id,
                    "lucien",
                    agent_id,
                    "assistant",
                    text,
                    [],
                    reply_to_message_id=message_id,
                    reply_status="failed",
                )
            else:
                failure_row = self.storage.update_reply(
                    reply_message_id,
                    text,
                    "failed",
                    message_id,
                )
            failure = public_message(failure_row)
            if self.memory_observability:
                self.memory_observability.finish(
                    injection_event_id,
                    "failed",
                    assistant_message_id=int(failure_row["id"]),
                    route=route,
                    error=error,
                )
            self.events.publish_message(conversation_id, failure)

    def _history_with_vision(
        self,
        conversation_id: str,
        message_id: int,
        text: str,
        current_attachments: list[dict[str, object]],
    ) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
        prior = [
            public_message(row)
            for row in self.storage.history_before(conversation_id, message_id, 200)
        ]
        vision = [item for item in current_attachments if item.get("kind") == "image"]
        if not _HISTORICAL_IMAGE_REFERENCE.search(text):
            return prior, vision
        remaining = max(0, 4 - len(vision))
        for item in reversed(prior):
            if remaining <= 0:
                break
            references = item.get("meta", {}).get("attachments", [])
            resolved = [
                attachment
                for attachment in self.attachments.resolve(references)
                if attachment.get("kind") == "image"
            ][:remaining]
            if not resolved:
                continue
            item["attachments"] = resolved
            vision.extend(resolved)
            remaining -= len(resolved)
        return prior, vision

    async def _settle_auto_comment(
        self, conversation_id: str, source_message_id: int, draft: str,
    ) -> str:
        """Keep co-reading draft private while a newer real conversation completes.

        A missing/failed semantic check never publishes stale text. The judge
        cannot delay a manual turn because this is a separate auto task.
        """
        draft = draft.strip()
        if not draft or draft == "[SKIP]":
            return "[SKIP]"
        for _attempt in range(2):
            latest = self._latest_manual.get(conversation_id, 0)
            if latest <= source_message_id:
                return draft
            manual = self._pending.get(conversation_id)
            if manual is not None and not manual.done():
                try:
                    await asyncio.shield(manual)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    pass
            # If another message arrived while waiting, take the new snapshot.
            if self._latest_manual.get(conversation_id, 0) != latest:
                continue
            dialogue: list[dict[str, str]] = []
            rows, _ = self.storage.history_page(conversation_id, None, 80)
            real_ids = {
                int(row["id"]) for row in rows
                if int(row["id"]) > source_message_id
                and row["role"] == "user" and row["sender_id"] == "sienna"
            }
            for row in rows:
                if int(row["id"]) <= source_message_id:
                    continue
                if int(row["id"]) in real_ids:
                    value = str(row.get("text") or "").split("\n【Sienna 的话】\n", 1)[-1]
                    dialogue.append({"role": "sienna", "text": value[-1000:]})
                elif row["role"] == "assistant" and row.get("reply_to_message_id") in real_ids:
                    dialogue.append({"role": "lucien", "text": str(row.get("text") or "")[-1000:]})
            if not dialogue or self.auto_reconcile is None:
                return "[SKIP]"
            try:
                revised = await asyncio.wait_for(
                    self.auto_reconcile(draft, dialogue[-10:]), timeout=35,
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                _LOG.warning("Co-reading draft reconciliation unavailable", exc_info=True)
                return "[SKIP]"
            if self._latest_manual.get(conversation_id, 0) == latest:
                return str(revised).strip()[:3000] if revised and str(revised).strip() != "[SKIP]" else "[SKIP]"
        return "[SKIP]"

    def _start_memory_write(
        self,
        conversation_id: str,
        user_message_id: int,
        assistant_message_id: int,
        intent: str,
        chat_route: dict[str, object],
        visible: bool,
    ) -> None:
        async def run() -> None:
            try:
                result = await self.memory_writer.observe_turn(
                    conversation_id,
                    user_message_id,
                    assistant_message_id,
                    intent,
                    chat_route,
                )
                if not visible:
                    return
                payload = {
                    "status": result.status,
                    "message_id": user_message_id,
                    **({"reason": result.reason} if result.reason else {}),
                }
            except Exception as error:
                _LOG.warning("Memory Write failed", exc_info=True)
                if not visible:
                    return
                payload = {
                    "status": "failed",
                    "message_id": user_message_id,
                    "reason": str(error)[:300],
                }
            self.events.publish_event(conversation_id, "memory_status", payload)

        task = asyncio.create_task(run())
        self._memory_tasks.add(task)
        task.add_done_callback(self._memory_tasks.discard)

    def retry_memory_writes(self) -> int:
        tasks = self.memory_writer.retryable_tasks() if self.memory_writer else []
        for saved in tasks:
            task_key = str(saved["task_key"])
            conversation_id = str(saved["conversation_id"])
            message_id = int(saved["user_message_id"])

            async def run(
                key: str = task_key,
                conversation: str = conversation_id,
                user_message: int = message_id,
            ) -> None:
                try:
                    result = await self.memory_writer.retry_task(key)
                    payload = {
                        "status": result.status,
                        "message_id": user_message,
                        **({"reason": result.reason} if result.reason else {}),
                    }
                except Exception as error:
                    _LOG.warning("Memory Write retry failed", exc_info=True)
                    payload = {
                        "status": "failed",
                        "message_id": user_message,
                        "reason": str(error)[:300],
                    }
                self.events.publish_event(conversation, "memory_status", payload)

            task = asyncio.create_task(run())
            self._memory_tasks.add(task)
            task.add_done_callback(self._memory_tasks.discard)
        return len(tasks)

    async def _memory_input(self, source: str) -> dict[str, object]:
        observed = getattr(self.memory, f"read_{source}_observed", None)
        try:
            if observed is not None:
                result = await observed()
                if isinstance(result, dict) and isinstance(result.get("items"), list):
                    return result
            text = str(await getattr(self.memory, f"read_{source}")() or "")
            return {
                "text": text,
                "items": [{
                    "classification": "long_term_memory",
                    **self._memory_source(source),
                    "retrieval_status": "succeeded" if text else "empty",
                    "selection_status": "selected" if text else "not_selected",
                    "original_text": text,
                    "injected_text": text,
                }],
            }
        except Exception as error:
            _LOG.warning("Memory read failed: read_%s", source, exc_info=True)
            return {
                "text": "",
                "items": [{
                    **self._memory_source(source),
                    "retrieval_status": "failed",
                    "selection_status": "not_selected",
                    "last_error": safe_error(error)[:300],
                }],
            }

    def _reliable_query(
        self,
        conversation_id: str,
        message_id: int,
        text: str,
        attachments: list[dict[str, object]],
        reply_message_id: int | None,
    ) -> str:
        if not self._reliable_enabled_for(conversation_id, text):
            if self.reliable_recall_enabled and self._trial_hashes is not None:
                _LOG.info("reliable_recall status=skipped_trial_scope gateway_request=0 embedding_outbound=0 injected=0")
            return ""
        if reply_message_id is not None or attachments:
            return ""
        current = text.strip()
        normalized = _RECALL_FILLER.sub("", current).strip()
        if _RECALL_AVOID.search(current):
            _LOG.info("reliable_recall status=skipped_user_refusal gateway_request=0 embedding_outbound=0 injected=0")
            return ""
        if _RECALL_CORRECTION.match(current):
            _LOG.info("reliable_recall status=skipped_correction gateway_request=0 embedding_outbound=0 injected=0")
            return ""
        deictic = bool(_RECALL_CONTEXT.match(normalized))
        context_only = bool(_RECALL_CONTEXT_ONLY.fullmatch(normalized))
        topic_match = _RECALL_TOPIC_FOLLOWUP.fullmatch(normalized)
        topic_followup = bool(
            topic_match
            and not _RECALL_GENERIC_TOPIC.fullmatch(topic_match.group("topic").strip())
        )
        memory_source = bool(_RECALL_MEMORY_SOURCE.search(normalized))
        recall_signal = bool(
            memory_source
            or _RECALL_TOPIC.search(normalized)
            or _RECALL_EXPERIENCE.search(normalized)
        )
        contextual = deictic or context_only
        if (
            (len(current) < 8 and not contextual and not topic_followup and not memory_source)
            or _RECALL_GREETING.fullmatch(current)
            or _RECALL_SENSITIVE.search(current)
            or (_RECALL_TASK.match(current) and not re.search(r"还记得|回忆|以前|过去", current))
            or (
                not recall_signal
                and not contextual
                and not topic_followup
            )
            or (self.memory_writer and self.memory_writer.intent(current) == "remember")
        ):
            _LOG.info("reliable_recall status=skipped_local gateway_request=0 embedding_outbound=0 injected=0")
            return ""
        query = self._focused_recall_sentence(current, 240)
        if len(query) < 8 and not contextual and not topic_followup and not memory_source:
            return ""
        # Short references use only the immediately preceding safe user turn.
        # A named/current subject stands alone; context-only wording keeps that prior turn.
        if len(query) < 45 and (contextual or topic_followup):
            if self._trial_hashes is not None:
                return ""  # Trial queries never include an unapproved earlier message.
            prior = self.storage.history_before(conversation_id, message_id, 4)
            recent = prior[-2:] if prior and prior[-1]["role"] == "assistant" else prior[-1:]
            previous = next((row for row in reversed(recent) if row["role"] == "user"), None)
            previous_text = str(previous["text"]).strip() if previous else ""
            if (
                previous is None
                or previous.get("attachments") not in (None, "[]")
                or _RECALL_SENSITIVE.search(previous_text)
                or _RECALL_AVOID.search(previous_text)
                or _RECALL_CORRECTION.match(previous_text)
                or _RECALL_TASK.match(previous_text)
                or len(re.findall(r"[。！？!?；;\r\n]", previous_text)) > 1
            ):
                return ""
            previous_query = self._focused_recall_sentence(previous_text, 120)
            recent = self._recent_reliable_queries.get(conversation_id)
            previous_was_queried = bool(
                recent
                and (
                    recent[0] == previous_query
                    or recent[0].endswith(f" {previous_query}")
                )
            )
            previous_has_recall_signal = bool(
                _RECALL_TOPIC.search(previous_query)
                or _RECALL_EXPERIENCE.search(previous_query)
                or _RECALL_MEMORY_SOURCE.search(previous_query)
            )
            if len(previous_query) < 2 or not (previous_was_queried or previous_has_recall_signal):
                return ""
            if contextual:
                query = f"{previous_query} {query}"
        return query if len(query) >= 8 or topic_followup or memory_source else ""

    @staticmethod
    def _focused_recall_sentence(text: str, limit: int) -> str:
        sentences = [
            " ".join(part.split()).strip()
            for part in re.split(r"(?<=[。！？!?；;])|[\r\n]+", text)
            if part.strip()
        ]
        if not sentences:
            return ""
        sentence = max(
            enumerate(sentences),
            key=lambda pair: (
                bool(_RECALL_PAST.search(pair[1])),
                bool(_RECALL_TOPIC.search(pair[1])),
                bool(_RECALL_PERSONAL.search(pair[1])),
                len(pair[1]),
            )
        )[1]
        return sentence if len(sentence) <= limit else ""

    async def _reliable_ob_input(
        self, conversation_id: str, query: str,
    ) -> dict[str, object] | None:
        if not query:
            return None
        if self._trial_hashes is not None and (
            not self.reliable_trial_status()["enabled"] or conversation_id != self._trial_conversation_id
        ):
            return None
        started = time.monotonic()
        recent = self._recent_reliable_queries.get(conversation_id)
        status = "skipped_duplicate" if recent and recent[0] == query and started - recent[1] < 30 else ""
        if not status and self._reliable_inflight is not None:
            status = "skipped_busy"
        if status:
            _LOG.info("reliable_recall status=%s gateway_request=0 embedding_outbound=0 injected=0", status)
            return {"text": "", "items": [self._reliable_item(status)]}
        if self._trial_hashes is not None and self._trial_gateway_requests >= 3:
            _LOG.info("reliable_recall status=skipped_trial_limit gateway_request=0 embedding_outbound=0 injected=0")
            return {"text": "", "items": [self._reliable_item("skipped_trial_limit")]}
        retrieve = getattr(self.memory, "retrieve_reliable_memories", None)
        if retrieve is None:
            _LOG.info("reliable_recall status=unavailable gateway_request=0 embedding_outbound=0 injected=0")
            return {"text": "", "items": [self._reliable_item("unavailable")]}
        if self._trial_hashes is not None:
            self._trial_gateway_requests += 1
        self._recent_reliable_queries[conversation_id] = (query, started)
        task = asyncio.create_task(retrieve(query, max_results=_RELIABLE_MAX_ITEMS))
        self._reliable_inflight = task
        timed_out = False

        def settled(done: asyncio.Task[dict[str, object]]) -> None:
            if self._reliable_inflight is done:
                self._reliable_inflight = None
            try:
                late_result = done.result()
            except (Exception, asyncio.CancelledError):
                late_result = None
            if timed_out:
                _LOG.info(
                    "reliable_recall status=late_result result=%s elapsed_ms=%d injected=0",
                    "ok" if isinstance(late_result, dict) and late_result.get("status") == "ok" else "empty_or_failed",
                    round((time.monotonic() - started) * 1000),
                )

        task.add_done_callback(settled)
        try:
            result = await asyncio.wait_for(asyncio.shield(task), timeout=_RELIABLE_WAIT_SECONDS)
        except TimeoutError:
            timed_out = True
            status, result = "timeout", {}
        except asyncio.CancelledError:
            raise
        except Exception:
            status, result = "failed", {}
        else:
            status = str(result.get("status") or "invalid_response") if isinstance(result, dict) else "invalid_response"
        items = result.get("items") if isinstance(result, dict) else None
        if status != "ok" or not isinstance(items, list):
            items = []
        selected = []
        remaining = _RELIABLE_CONTEXT_CHARS
        for item in items:
            if len(selected) >= _RELIABLE_MAX_ITEMS:
                break
            if (
                isinstance(item, dict)
                and isinstance(item.get("bucket_id"), str)
                and isinstance(item.get("content"), str)
                and 0 < len(item["content"]) <= min(4_000, remaining)
                and isinstance(item.get("admission"), dict)
                and item["admission"].get("status") == "admitted"
                and item.get("historical_fact_proof") is False
            ):
                selected.append(item)
                remaining -= len(item["content"])
        text = ""
        if selected:
            text = (
                "Possibly relevant memories; separate records may describe the same event. "
                "Use only if natural here; do not merge separate events or invent missing details.\n"
                + "\n".join(json.dumps({"bucket_id": item["bucket_id"], "content": item["content"]}, ensure_ascii=False) for item in selected)
            )
        counts = result.get("counts") if isinstance(result, dict) else None
        recalled = counts.get("recalled") if isinstance(counts, dict) else None
        candidate_count = max(recalled, len(items)) if isinstance(recalled, int) else len(items)
        diagnostic_status = (
            "succeeded" if selected
            else "filtered" if status == "ok" and candidate_count
            else "empty" if status == "ok"
            else status
        )
        _LOG.info(
            "reliable_recall status=%s gateway_request=1 embedding_outbound=unknown candidates=%s admitted=%s injected=%s semantic=%s elapsed_ms=%d",
            diagnostic_status, candidate_count,
            (result.get("counts") or {}).get("admitted", 0), len(selected),
            (result.get("semantic_capability") or {}).get("status", "unknown"),
            round((time.monotonic() - started) * 1000),
        )
        return {
            "text": text,
            "items": [self._reliable_item("succeeded", item) for item in selected]
            or [self._reliable_item(diagnostic_status)],
        }

    @staticmethod
    def _reliable_item(status: str, item: dict[str, object] | None = None) -> dict[str, object]:
        return {
            "classification": "long_term_memory", "source_type": "ob_breath_reliable",
            "source_id": item.get("bucket_id") if item else None,
            "title": "OB reliable retrieval", "retrieval_status": status,
            "selection_status": "selected" if item else "not_selected",
        }

    @staticmethod
    def _empty_xinchao_item(
        classification: str,
        source_type: str,
        title: str,
    ) -> dict[str, object]:
        return {
            "text": "",
            "item": {
                "classification": classification,
                "source_type": source_type,
                "source_id": None,
                "title": title,
                "retrieval_status": "not_requested",
                "selection_status": "not_selected",
            },
        }

    async def _xinchao_session_input(
        self,
        session_id: str,
        *,
        refresh: bool,
    ) -> dict[str, object]:
        observed = getattr(self.memory, "read_session_context_observed", None)
        if observed is None:
            return self._empty_xinchao_item(
                "xinchao_context",
                "xinchao_context_session",
                "心潮念 xinchao_context(session_start)",
            )
        try:
            return await observed(session_id, refresh=refresh)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            _LOG.warning("Xinchao session context failed", exc_info=True)
            result = self._empty_xinchao_item(
                "xinchao_context",
                "xinchao_context_session",
                "心潮念 xinchao_context(session_start)",
            )
            result["item"]["retrieval_status"] = "failed"
            result["item"]["last_error"] = safe_error(error)[:300]
            return result

    async def _xinchao_turn_input(self, session_id: str) -> dict[str, object]:
        observed = getattr(self.memory, "read_now_for_turn_observed", None)
        if observed is None:
            return self._empty_xinchao_item(
                "xinchao_now",
                "xinchao_v1_now",
                "心潮念 /v1/now",
            )
        try:
            return await observed(session_id)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            _LOG.warning("Xinchao turn context failed", exc_info=True)
            result = self._empty_xinchao_item(
                "xinchao_now",
                "xinchao_v1_now",
                "心潮念 /v1/now",
            )
            result["item"]["retrieval_status"] = "failed"
            result["item"]["last_error"] = safe_error(error)[:300]
            return result

    @classmethod
    def _not_requested_memory(cls, source: str) -> dict[str, object]:
        return {
            "text": "",
            "items": [{
                "classification": "long_term_memory",
                **cls._memory_source(source),
                "retrieval_status": "not_requested",
                "selection_status": "not_selected",
            }],
        }

    @staticmethod
    def _memory_source(source: str) -> dict[str, object]:
        return {
            "source_type": {
                "home": "home_combined",
                "ob": "ob_breath",
            }[source],
            "source_id": None,
            "title": {
                "home": "Obsidian 小家核心记忆",
                "ob": "Ombre Brain breath 组合记忆块",
            }[source],
        }
