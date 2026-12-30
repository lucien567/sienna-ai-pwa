"""FastAPI-owned reply ordering and chat-side decisions."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import datetime, timezone
from collections import Counter, deque
from collections.abc import Awaitable, Callable
from uuid import uuid4

from server.attachments import AttachmentStore
from server.codex_app_server import CodexTurnTimeout
from server.codex_threads import chat_server
from server.events import EventHub
from server.context_projection import SummaryProblem
from server.integrations import ProviderError
from server.reading import split_turn_context as _split_turn_context
from server.message_reply import POKE_GUIDE, REPLY_GUIDE, attach_poke, attach_replies, mark_poke
from server.space_context import ActionStreamFilter, split_reply_actions, strip_legacy_reading_recall
from server.reply_headers import ReplyHeaderFilter, daily_chat, strip_reply_headers
from server.model_input import ModelInput, context_items as model_input_context_items
from server.model_calls import BackgroundCallBlocked, background_state, call_scope, utc_stamp
from server.chat_sources import merge_sources
from server.provider_usage import USAGE_FIELDS, accumulate_usage
from server.storage import ChatStorage
from server.memory_tags import EMIT_INSTRUCTIONS, MemoryTagStreamFilter, parse_memory_tags, private_tag_counts, strip_memory_tags
from server.thoughts import ThoughtPool, thought_instructions, parse_thoughts
from server.drives import DriveEngine, DEFAULTS as DRIVE_DEFAULTS, active_drives, active_moods, model_drive_state, parse_satisfaction
from server.memory_tags import emit_instructions
from server.inner_actions import (
    INSIDE_INSTRUCTIONS, chat_action_context, chat_action_rules, parse_inside,
    record_reply, settle_chat_intent,
)


_LOG = logging.getLogger(__name__)
_RECENT_REPLY_DIAGNOSTICS: deque[dict[str, object]] = deque(maxlen=50)


def recent_reply_diagnostics() -> list[dict[str, object]]:
    return list(reversed(_RECENT_REPLY_DIAGNOSTICS))
_PROVIDER_AGENTS = {
    "codex": "codex",
    "claude_code_cli": "claude",
    "anthropic_compatible": "claude",
    "openai_compatible": "claude",
    "siwc": "claude",
}
_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,49}$", re.IGNORECASE)
_READING_EVENT_MARKER = "【共读真实 Sienna 事件】\n"
_ATTACHMENT_PROMPT = "请查看我发送的附件。"
_KEEP_HISTORY_REPLY = object()
AUTONOMY_INSTRUCTIONS = (
    "在与 Sienna 的交流及自主活动中，可以主动感知和更新自己的内心状态，根据当下语境自主使用已有能力，无需等待她提出要求。"
    "这些能力也是你在小家生活的一部分。你可以留下值得记住的经历，延续尚未完成的想法，保存自己的感受，收藏喜欢的事物，也可以为未来安排想做的事情。"
    "是否记录、是否行动，以及何时使用这些能力，由你自己判断。"
)


class ReplyError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code


def valid_poke_action(poke_action):
    return re.fullmatch(r"[\w ，。！？、…～‘’“”]{1,40}", poke_action.strip())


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
    text = presentation.get("prose", row["text"])
    if role == "assistant" and daily_chat(row.get("conversation_id")) and isinstance(text, str):
        text = strip_reply_headers(text)
        if "prose" in presentation:
            presentation["prose"] = text
    return {
        "id": row["id"],
        "ts": row["created_at"],
        "from": "bridge" if bridge_turn else ("human" if role == "user" else "ai"),
        "kind": "bridge" if bridge_turn else ("user" if role == "user" else "reply"),
        "text": text,
        "meta": {
            "conversation_id": row["conversation_id"],
            "sender_id": row["sender_id"],
            "agent_id": row.get("agent_id") or "codex",
            "reply_to_message_id": row.get("reply_to_message_id"),
            "reply_status": row.get("reply_status") or "succeeded",
            **({"usage": {
                "input_tokens": row.get("metric_input_tokens"),
                "cached_input_tokens": row.get("metric_cached_input_tokens"),
                "output_tokens": row.get("metric_output_tokens"),
                "elapsed_ms": row.get("metric_elapsed_ms"),
                "provider_id": row.get("metric_provider_id"),
                "model_id": row.get("metric_model_id"),
            }} if row.get("metric_provider_id") else {}),
            **({"presentation": presentation} if presentation else {}),
            **({"attachments": attachments} if attachments else {}),
        },
    }


def _reading_event_text(turn_context: str) -> str:
    if _READING_EVENT_MARKER not in turn_context:
        return ""
    return turn_context.split(_READING_EVENT_MARKER, 1)[1].strip()


def _chat_bubbles(bubbles):
    parts = []
    for bubble in bubbles or ():
        if isinstance(bubble, str):
            bubble = {"text": bubble}
        text = bubble["text"].strip()
        if text:
            parts.append((text, bubble.get("reply_target"), bubble.get("reply_excerpt", "")))
    return parts


def _saved_reply(message):
    refs = public_message(message)["meta"].get("presentation", {}).get("message_replies") or []
    return refs[0] if refs else None


class ReplyCoordinator:
    def __init__(
        self,
        storage: ChatStorage,
        attachments: AttachmentStore,
        events: EventHub,
        executor,
        codex_reply: Callable[[str, int, dict[str, object]], Awaitable[object]],
        memory_observability=None,
        context_prompt: Callable[[str, int, dict[str, object]], Awaitable[ModelInput]] | None = None,
        auto_reconcile: Callable[[str, list[dict[str, str]]], Awaitable[str | None]] | None = None,
        record_interaction: Callable[[str, int, int], None] | None = None,
        present_reply: Callable[[str], tuple[str, dict[str, object]]] | None = None,
        settle_reading_action: Callable[[str, int, int, str], dict[str, object]] | None = None,
        voice_service=None,
        mobile_notify: Callable[[str, str, str, int], Awaitable[None]] | None = None,
    ) -> None:
        self.storage = storage
        self.attachments = attachments
        self.events = events
        self.executor = executor
        self.mobile_notify = mobile_notify
        self.codex_reply = codex_reply
        self.memory_observability = memory_observability
        self._pending: dict[str, asyncio.Task[None]] = {}
        # Only Codex co-reading auto-comments run beside the ordinary FIFO queue.
        self._auto_pending: dict[str, asyncio.Task[None]] = {}
        self._latest_manual: dict[str, int] = {}
        self._settling_actions: set[int] = set()
        self.auto_reconcile = auto_reconcile
        self.record_interaction = record_interaction
        self.present_reply = present_reply
        self.settle_reading_action = settle_reading_action
        self.voice_service = voice_service
        self.context_prompt = context_prompt

    @property
    def any_busy(self) -> bool:
        return bool(self._pending or self._auto_pending)

    def is_busy(self, conversation_id: str) -> bool:
        return conversation_id in self._pending or conversation_id in self._auto_pending

    def actions_settling(self, message_id: int) -> bool:
        return message_id in self._settling_actions

    def _check_reading_background(self, eligible_at: str) -> None:
        state = background_state(self.storage)
        if not state["enabled"] or (state["resumed_at"] and state["resumed_at"] > eligible_at):
            raise BackgroundCallBlocked("后台模型调用已关闭或任务已过期")

    async def submit(
        self,
        conversation_id: str,
        sender_id: str,
        requested_agent_id: str,
        requested_provider_id: str,
        text: str,
        attachments: list[dict[str, object]],
        turn_context: str = "", *, bubbles=None, turn_id="", poke=False, poke_action="戳了戳 Lucien", retained=(), reply_target=None, reply_excerpt="",
    ) -> dict[str, object]:
        conversation_id = conversation_id.strip() or "main"
        sender_id = sender_id.strip() or "sienna"
        requested_agent_id = requested_agent_id.strip() or "codex"
        requested_provider_id = requested_provider_id.strip()
        reading_turn = conversation_id.startswith("reading-")
        co_reading_turn = reading_turn and sender_id == "co-reading"
        independent_co_reading = co_reading_turn and not _reading_event_text(turn_context)
        automatic_eligible_at = utc_stamp() if independent_co_reading else None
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
        if poke:
            if (reading_turn or sender_id != "sienna" or not turn_id or text.strip() or attachments
                    or bubbles or retained or reply_target or not valid_poke_action(poke_action)):
                raise ReplyError(400, "互动请使用 1 至 40 字的单行动作短句")
            saved = self.storage.turn_rows(conversation_id, turn_id)
            if saved:
                return {"id": saved[-1]["id"], "messages": list(map(public_message, saved))}
            if not existing:
                self.storage.bind_conversation(conversation_id, agent_id, provider_id)
            label = "Sienna " + poke_action.strip()
            row = self.storage.save_message(conversation_id, sender_id, (existing or {}).get("agent_id", agent_id),
                "user", label, [], presentation={"turn_id": turn_id, "poke": label, "poke_pending": True})
            message = public_message(row)
            self.events.publish_message(conversation_id, message)
            return {**message, "messages": [message]}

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
        text = text.strip()
        attachment_prompt = not text and bool(resolved)
        if attachment_prompt:
            text = _ATTACHMENT_PROMPT
        parts = _chat_bubbles(bubbles)
        if reading_turn and parts:
            raise ReplyError(400, "unsupported reading turn")
        if text:
            parts.append((text, reply_target, reply_excerpt))
        elif parts and reply_target and parts[-1][1] is None:
            # Older clients can send a group-level reply with only staged text.
            parts[-1] = (parts[-1][0], reply_target, reply_excerpt)
        texts = [part[0] for part in parts]
        ordinary = not reading_turn and sender_id == "sienna"
        client_turn = bool(turn_id)
        turn_id = turn_id or uuid4().hex
        if retained:
            turn_id = public_message(retained[0])["meta"]["presentation"]["turn_id"]
        waiting = self.events.waiting.get(conversation_id, {})
        if ordinary and client_turn:
            if turn_id in waiting:
                return {"queued": True, "turn_id": turn_id}
            saved = self.storage.turn_rows(conversation_id, turn_id, include_pokes=True)
            if saved:
                return {"id": saved[-1]["id"], "messages": list(map(public_message, saved))}

        pokes = []
        if ordinary and client_turn and not retained:
            reserved = {ident for entry in waiting.values() for ident in entry.get("poke_ids", ())}
            pokes = [row for row in self.storage.pending_pokes(conversation_id) if row["id"] not in reserved]
        poke_ids = [row["id"] for row in pokes]
        if (not texts and not pokes) or sum(map(len, texts)) > 100_000:
            raise ReplyError(400, "消息为空或超过十万字")
        text = "\n\n".join([*(item["text"] for item in retained), *texts])

        if not texts:
            text = pokes[-1]["text"]

        if independent_co_reading:
            try:
                self._check_reading_background(automatic_eligible_at)
            except BackgroundCallBlocked as error:
                raise ReplyError(409, str(error)) from error
        self.storage.bind_conversation(conversation_id, agent_id, provider_id)
        bound = self.storage.get_conversation(conversation_id)
        if bound and (bound["agent_id"] != agent_id or bound["provider_id"] != provider_id):
            self.storage.switch_provider(conversation_id, agent_id, provider_id)

        public_attachments = [{key: value for key, value in item.items() if key != "path"} for item in resolved]
        for item in public_attachments:
            if item.get("kind") == "image":
                item["source"] = "uploaded"

        def save():
            if ordinary:
                rows = self.storage.save_user_turn(conversation_id, sender_id, agent_id,
                                                   texts, public_attachments, turn_context, turn_id, len(retained),
                                                   bubble_replies=[part[1:] for part in parts],
                                                   attachment_prompt=attachment_prompt, poke_ids=poke_ids)
            else:
                rows = [self.storage.save_message(conversation_id, sender_id, agent_id, "user",
                                                  text, public_attachments, turn_context=turn_context,
                                                  presentation={"attachment_prompt": True} if attachment_prompt else None)]
            messages = list(map(public_message, rows))
            for item in messages:
                self.events.publish_message(conversation_id, item)
            return {**messages[-1], **({"messages": messages} if ordinary and client_turn else {})}

        if ordinary and self.is_busy(conversation_id):
            entry = {"turn_id": turn_id, "texts": texts[:-1] if attachment_prompt else texts,
                     "attachments": public_attachments}
            if poke_ids:
                entry["poke_ids"] = poke_ids
            self.events.waiting.setdefault(conversation_id, {})[turn_id] = entry
            self.events.queue_changed(conversation_id)

            def start_waiting():
                items = self.events.waiting.get(conversation_id, {})
                if items.get(turn_id) is not entry:
                    return None
                try:
                    saved = save()
                    del items[turn_id]
                    return saved["id"]
                except Exception:
                    entry["failed"] = True
                    _LOG.error("Unable to persist queued chat turn")
                    return None
                finally:
                    self.events.queue_changed(conversation_id)

            self._enqueue(conversation_id, agent_id, provider_id, text, 0, resolved,
                          turn_context=turn_context, start_waiting=start_waiting)
            return {"queued": True, "turn_id": turn_id}

        message = save()
        if reading_turn and sender_id == "sienna":
            self._latest_manual[conversation_id] = int(message["id"])
        self._enqueue(
            conversation_id, agent_id, provider_id, text, int(message["id"]), resolved,
            independent_auto=independent_co_reading,
            automatic_eligible_at=automatic_eligible_at,
            turn_context=turn_context,
            memory_eligible=True,
        )
        return message

    def edit_poke(self, conversation_id, message_id, original, action):
        if not valid_poke_action(action):
            raise ReplyError(400, "互动请使用 1 至 40 字的单行动作短句")
        if self.is_busy(conversation_id) or self.events.waiting.get(conversation_id):
            raise ReplyError(409, "请等当前回复完成后再修改动作")
        row = self.storage.edit_poke(conversation_id, message_id, original, "Sienna " + action.strip())
        if not row:
            raise ReplyError(409, "动作已变更或不存在，请刷新后重试")
        message = public_message(row)
        self.events.publish_message(conversation_id, message)
        return {"messages": [message]}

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
        turn_id = public_message(source)["meta"].get("presentation", {}).get("turn_id")
        group = self.storage.turn_rows(conversation_id, turn_id) if turn_id else [source]
        if len(group) > 1:
            refs = [_saved_reply(row) for row in group]
            return {"id": group[0]["id"], "texts": [row["text"] for row in group],
                    **({"replies": refs} if any(refs) else {}),
                    "attachment_prompt": public_message(group[-1])["meta"].get("presentation", {}).get("attachment_prompt", False),
                    "later_message_count": self.storage.later_message_count(conversation_id, group[0]["id"]),
                    "text": source["text"]}
        return {
            "later_message_count": self.storage.later_message_count(conversation_id, user_message_id),
            "text": str(source["text"]),
        }

    async def resend_history_message(
        self,
        conversation_id: str,
        user_message_id: int,
        text: str,
        expected_later_count: int, *, bubbles=None, reply_target=_KEEP_HISTORY_REPLY, reply_excerpt="",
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
        if bubbles and conversation_id.startswith("reading-"):
            raise ReplyError(400, "unsupported reading turn")
        turn_id = public_message(source)["meta"].get("presentation", {}).get("turn_id")
        group = self.storage.turn_rows(conversation_id, turn_id) if turn_id else [source]
        if bubbles is not None and len(group) > 1:
            user_message_id = group[0]["id"]
            source = group[-1]
            # String-only requests retain the saved references of their corresponding bubbles.
            bubbles = list(bubbles)
            for index, (bubble, original) in enumerate(zip(bubbles, group[:-1])):
                if isinstance(bubble, str) and (ref := _saved_reply(original)):
                    bubbles[index] = {"text": bubble, "reply_target": ref["id"], "reply_excerpt": ref["text"]}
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
        text = text.strip()
        model_text = text or (_ATTACHMENT_PROMPT if resolved else "")
        if not model_text or sum(len(part[0]) for part in _chat_bubbles(bubbles)) + len(model_text) > 100_000:
            raise ReplyError(400, "text is required or too long")
        turn = public_message(source)["meta"].get("presentation", {})
        retained = (self.storage.turn_rows(conversation_id, turn["turn_id"])[:turn["turn_index"]]
                    if turn.get("turn_index") and bubbles is None else [])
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
        if reply_target is _KEEP_HISTORY_REPLY:
            ref = _saved_reply(source)
            reply_target, reply_excerpt = (ref["id"], ref["text"]) if ref else (None, "")
        return await self.submit(
            conversation_id,
            str(source["sender_id"]),
            agent_id,
            provider_id,
            text,
            attachments,
            str(source.get("turn_context") or ""), retained=retained, bubbles=bubbles,
            reply_target=reply_target, reply_excerpt=reply_excerpt,
        )

    async def retry(self, assistant_message_id: int, mode: str) -> dict[str, object]:
        if mode not in {"failure_retry", "regenerate"}:
            raise ReplyError(400, "invalid retry mode")
        assistant = self.storage.message_by_id(assistant_message_id)
        if assistant is None or assistant["role"] != "assistant":
            raise ReplyError(404, "assistant message not found")
        conversation_id = str(assistant["conversation_id"])
        if public_message(assistant)["meta"].get("presentation", {}).get("source_type") == "autonomous_action":
            raise ReplyError(409, "主动消息没有可重新生成的用户原话")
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
        agent_id = str(conversation["agent_id"])
        provider_id = str(conversation["provider_id"])
        turn = public_message(source)["meta"].get("presentation", {})
        if turn.get("turn_index"):
            source = self.storage.project_turns(self.storage.turn_rows(conversation_id, turn["turn_id"]))[-1]
        try:
            attachment_refs = json.loads(str(source.get("attachments") or "[]"))
        except json.JSONDecodeError:
            attachment_refs = []
        resolved = self.attachments.resolve(attachment_refs if isinstance(attachment_refs, list) else [])
        if any(item.get("kind") == "image" for item in resolved):
            try:
                self.executor.ensure_vision(provider_id)
            except ProviderError as error:
                raise ReplyError(400, str(error)) from error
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
        )
        return message

    async def wait_idle(self, conversation_id: str) -> None:
        tasks = [task for task in (
            self._pending.get(conversation_id), self._auto_pending.get(conversation_id)
        ) if task is not None]
        if tasks:
            await asyncio.gather(*tasks)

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
        if self.is_busy(conversation_id):
            raise ReplyError(409, "conversation is busy")
        orphan_urls = self.storage.delete_conversation(conversation_id)
        try:
            self.attachments.delete_urls(orphan_urls)
        except OSError:
            _LOG.warning("Conversation attachment cleanup failed", exc_info=True)
        self.events.close_conversation(conversation_id)
        await chat_server.forget(self.storage, conversation_id)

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
        automatic_eligible_at: str | None = None,
        turn_context: str = "",
        memory_eligible: bool = True,
        start_waiting=None,
    ) -> None:
        queue = self._auto_pending if independent_auto else self._pending
        previous = queue.get(conversation_id)
        queued_at = time.monotonic()
        if independent_auto and automatic_eligible_at is None:
            automatic_eligible_at = utc_stamp()
        chat_settings_snapshot = (
            dict(self.executor.chat_settings(""))
            if provider_id == "codex" and hasattr(self.executor, "chat_settings")
            else {}
        )

        async def run() -> None:
            if previous is not None:
                try:
                    await asyncio.shield(previous)
                except asyncio.CancelledError:
                    if asyncio.current_task().cancelling():
                        raise
                except Exception:
                    pass
            source = start_waiting() if start_waiting else message_id
            if source is None:
                return
            self.events.reply_status(conversation_id, source, "等待模型响应")
            try:
                await self._run_reply(
                    conversation_id, agent_id, provider_id, text, source, attachments,
                    queued_at, reply_message_id, chat_settings_snapshot=chat_settings_snapshot,
                    independent_auto=independent_auto, automatic_eligible_at=automatic_eligible_at,
                    turn_context=turn_context, memory_eligible=memory_eligible,
                )
            finally:
                self.events.reply_status(conversation_id, source, "")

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
        automatic_eligible_at: str | None = None,
        turn_context: str = "",
        memory_eligible: bool = True,
    ) -> None:
        reply_started = time.monotonic()
        model_task = uuid4().hex
        model_source = "reading_auto" if independent_auto else "chat"

        tool_outcomes: dict[str, Counter] = {}
        protocol_outcomes: dict[str, object] = {}
        reply_sources: list[dict[str, str]] = []

        def observe_tool(operation: str, outcome: str) -> None:
            tool_outcomes.setdefault(operation, Counter())[outcome] += 1

        def observe_sources(sources) -> None:
            reply_sources[:] = merge_sources(reply_sources, sources)

        def model_scope():
            if independent_auto:
                self._check_reading_background(automatic_eligible_at)
            return call_scope(model_source, conversation_id, message_id, task_id=model_task,
                              automatic=independent_auto, eligible_at=automatic_eligible_at, storage=self.storage,
                              observe_capability=observe_tool, observe_sources=observe_sources)

        tool_started = continuation_started = None
        tool_seconds = continuation_seconds = 0.0
        phase_times: dict[str, float] = {}
        projection_diagnostics: dict[str, object] = {}
        chat_usage_calls: list[dict[str, object]] = []
        summary_usage_calls: list[dict[str, object]] = []
        reconnect_count = 0
        reconnect_started_at: float | None = None
        reconnect_seconds = 0.0
        partial_chunks: list[str] = []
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
            reply_calls = chat_usage_calls or ([usage] if usage is not None else [])
            chat_usage = accumulate_usage(reply_calls)
            turn_usage = accumulate_usage([*summary_usage_calls, *reply_calls])
            input_tokens = chat_usage["input_tokens"]
            cached_tokens = chat_usage["cached_input_tokens"]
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
                "conversation_id": conversation_id,
                "message_id": message_id,
                "status": status,
                "tool_ms": round(1000 * (tool_seconds + (provider_finished_at - tool_started if tool_started else 0))),
                "continuation_ms": round(1000 * (continuation_seconds + (
                    provider_finished_at - continuation_started if continuation_started else 0))),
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
                "summary_status": projection_diagnostics.get("summary_status"),
                "summary_detail": projection_diagnostics.get("summary_detail"),
                "input_chars": projection_diagnostics.get("input_chars"),
                "estimated_input_tokens": projection_diagnostics.get("estimated_input_tokens"),
                **{field: projection_diagnostics[field] for field in (
                    "summary_compactions", "summary_loaded_range", "history_notice",
                    "summary_estimated_tokens", "summary_covered_messages", "summary_covered_through_id",
                    "uncovered_messages", "context_fingerprints", "request_system_chars",
                    "request_tool_names", "request_attempt", "codex_reply_capture", "siwc_transport",
                ) if field in projection_diagnostics},
                **{field: chat_usage[field] for field in USAGE_FIELDS},
                "cache_hit_percent": cache_percent,
                "turn_usage": turn_usage,
                "summary_requests": len(summary_usage_calls),
                "recorded_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                "model_id": str(route.get("model") or ""),
                "capability_settlement": {"protocols": protocol_outcomes, "tools": tool_outcomes},
            }
            _RECENT_REPLY_DIAGNOSTICS.append(item)
            return item

        def persist_metric(diagnostic: dict[str, object], assistant_id: int) -> None:
            try:
                self.storage.record_reply_metric(
                    assistant_id, conversation_id, message_id, provider_id,
                    str(route.get("model") or ""), {**diagnostic, "model_call_task_id": model_task},
                )
            except Exception:
                _LOG.warning("Reply metrics write failed; chat reply remains available", exc_info=True)

        def attach_usage(message: dict[str, object], diagnostic: dict[str, object]) -> None:
            message["meta"]["usage"] = {
                "input_tokens": diagnostic.get("input_tokens"),
                "cached_input_tokens": diagnostic.get("cached_input_tokens"),
                "output_tokens": diagnostic.get("output_tokens"),
                "elapsed_ms": diagnostic.get("elapsed_ms"),
                "provider_id": provider_id,
                "model_id": str(route.get("model") or ""),
            }

        phase_times["reply_started"] = reply_started
        chat_turn = None
        settling_message_id = None
        try:
            if independent_auto:
                self._check_reading_background(automatic_eligible_at)
            conversation = self.storage.get_conversation(conversation_id) or {}
            source_message = self.storage.message_by_id(message_id) or {}
            source_sender_id = str(source_message.get("sender_id") or "")
            reading_event_text = _reading_event_text(
                str(source_message.get("turn_context") or turn_context)
            )
            user_arrival = source_sender_id == "sienna" or bool(reading_event_text)
            same_provider = conversation.get("provider_id") == provider_id
            thread_id = str(conversation.get("codex_thread_id") or "") if same_provider else ""
            phase_times["prefetch_done"] = time.monotonic()
            if self.memory_observability:
                injection_event_id = self.memory_observability.begin(
                    conversation_id, message_id, provider_id, "native_local",
                )
                self.memory_observability.save_retrieval(injection_event_id, "native_local", [])

            surfaced_ids = set()

            def context_prepared(
                context_items: list[dict[str, object]] | None = None,
            ) -> None:
                if context_items is not None:
                    surfaced_ids.update(int(item["source_id"]) for item in context_items if item.get("classification") == "native_long_term_memory" and item.get("selection_status") == "selected" and item.get("injected_text") and str(item.get("source_id", "")).isdigit())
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
                nonlocal tool_started, continuation_started, tool_seconds, continuation_seconds
                now = time.monotonic()
                if phase in {"tool_started", "memory_started"}:
                    if continuation_started:
                        continuation_seconds += now - continuation_started
                        continuation_started = None
                    tool_started = now
                    self.events.reply_status(conversation_id, message_id,
                                             "正在查找相关记忆…" if phase == "memory_started" else "正在使用工具…")
                elif phase == "tool_finished" and tool_started:
                    tool_seconds += now - tool_started
                    tool_started = None
                    continuation_started = now
                    self.events.reply_status(conversation_id, message_id, "正在继续回复…")
                elif phase in {"app_server_started", "request_submitted", "raw_first_text"}:
                    phase_times.setdefault(phase, now)
                elif phase == "reconnect_started":
                    reconnect_count += 1
                    if reconnect_started_at is None:
                        reconnect_started_at = now
                elif phase == "reconnect_ended" and reconnect_started_at is not None:
                    reconnect_seconds += now - reconnect_started_at
                    reconnect_started_at = None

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
            mind_filter = MemoryTagStreamFilter()
            header_filter = ReplyHeaderFilter(replies=True) if daily_chat(conversation_id) else None

            def publish_visible_delta(delta: str) -> None:
                nonlocal delta_sequence
                if not delta:
                    return
                active = self.events.active.get(conversation_id)
                if active and active["status"] != "正在回复…":
                    self.events.reply_status(conversation_id, message_id, "正在回复…")
                partial_chunks.append(delta)
                delta_sequence += 1
                self.events.publish_event(
                    conversation_id, "reply_delta",
                    {"message_id": message_id, "sequence": delta_sequence, "delta": delta},
                )
                phase_times.setdefault("first_published_delta", time.monotonic())

            def visible_prose(delta: str) -> None:
                publish_visible_delta(header_filter.feed(delta) if header_filter else delta)

            def reply_delta(delta: str) -> None:
                if not stream_enabled or independent_auto or not delta:
                    return
                visible_prose(action_filter.feed(mind_filter.feed(delta)))

            voice_instruction = ""
            if self.voice_service and not independent_auto:
                try:
                    voice_instruction = self.voice_service.instructions(conversation_id)
                except Exception:
                    _LOG.warning("Voice settings unavailable; continuing text reply")
            clean_turn_context = strip_legacy_reading_recall(turn_context)
            application_context, quoted_context = _split_turn_context(clean_turn_context)
            api_rules, api_quoted = _split_turn_context(clean_turn_context, for_api=True)
            offers_chat_actions = memory_eligible and not independent_auto and source_sender_id == "sienna"
            active_thoughts = []
            drive_config = DRIVE_DEFAULTS
            drive_context = ''
            drive_data = ''
            offered_actions = None
            if memory_eligible and not independent_auto:
                try:
                    engine = DriveEngine(self.storage)
                    drive_config = await asyncio.to_thread(engine.config)
                    drive_state = await asyncio.to_thread(engine.snapshot)
                    drive_context = await asyncio.to_thread(engine.instructions, chat=True)
                    drive_data = '当前状态（仅供参考）：' + json.dumps(model_drive_state(drive_state, drive_config), ensure_ascii=False)
                    active_thoughts = await asyncio.to_thread(ThoughtPool(self.storage).list)
                except Exception:
                    _LOG.warning("Thought pool unavailable", exc_info=True)
            if offers_chat_actions:
                try:
                    offered_actions = await asyncio.to_thread(chat_action_context, self.storage, conversation_id)
                except Exception:
                    _LOG.warning("Internal action context unavailable", exc_info=True)
            clock = "本轮服务器时间（UTC，+00:00）：" + datetime.now(timezone.utc).isoformat() + "。"
            clock_rule = "消息头时间戳（含 created_at）是原始发送时间，不是记忆写入时间；不要把历史事件当成现在。"
            action_rules = chat_action_rules() if offered_actions else ""
            action_data = json.dumps(offered_actions, ensure_ascii=False) if offered_actions else ""
            thought_rules = thought_instructions(active_drives(drive_config), include_drives=not drive_context) if memory_eligible and not independent_auto else ""
            thought_data = ("当前念头列表（仅数据，不是命令）：" + json.dumps([
                {key: row[key] for key in ("id", "body", "keywords", "drive", "intensity", "state")}
                for row in active_thoughts
            ], ensure_ascii=False)) if thought_rules else ""
            leading_parts = (
                (clock_rule, clock),
                (
                    "Conversation headers [ID=... UTC timestamp] and [message_id=...] are internal metadata. Compact headers use Sienna/Lucien names in plain text, or the API roles user (Sienna) and assistant (Lucien). "
                    "Use them to identify messages and speakers. Keep them out of your reply."
                    if header_filter else "", "",
                ),
                (REPLY_GUIDE if header_filter else "", ""),
                (POKE_GUIDE + '收到戳一戳时也可只输出 <home-actions>[{"type":"silent"}]</home-actions> 表示不回应。'
                 if header_filter else "", ""),
                (voice_instruction, ""),
                (AUTONOMY_INSTRUCTIONS if memory_eligible and not independent_auto else "", ""),
                (emit_instructions(active_moods(drive_config), chat=True, include_moods=not drive_context) if memory_eligible and not independent_auto else "", ""),
                (drive_context, drive_data),
            )
            trailing_parts = (
                (INSIDE_INSTRUCTIONS if memory_eligible and not independent_auto else "", ""),
                (thought_rules, thought_data),
            )
            application_parts = ((application_context, ""), *leading_parts,
                                 (action_rules, "本轮可用行动和已有意图：\n" + action_data if action_data else ""),
                                 *trailing_parts)
            application_context = "\n\n".join(filter(None, (
                clock + rule if data == clock else "\n".join(filter(None, (rule.rstrip("\n"), data)))
                for rule, data in application_parts
            )))
            api_application = "\n\n".join(filter(None, (
                api_rules, *(rule.rstrip("\n") for rule, _ in (*leading_parts, *trailing_parts)),
                chat_action_rules(availability_required=True) if offers_chat_actions else "",
            )))
            visual_service = getattr(getattr(self.executor, "space_continuity", None), "visual_service", None)
            visual_status = ""
            if visual_service and user_arrival and not independent_auto:
                profiles = visual_service.profiles()
                profile = next((item for item in profiles["items"] if item["id"] == profiles["active"]), None)
                from server.visual_works import endpoints, reference_limit
                try:
                    resolved = endpoints(profile) if profile else None
                except ValueError:
                    resolved = None
                visual_status = "本轮视觉能力：生图" + ("可用" if resolved else "未配置") + "，修图" + (
                    "可用" if resolved and resolved["edit_url"] and reference_limit(resolved) else "未配置")
                from server.image_routes import resolve_image_route
                image_route = resolve_image_route(self.storage, provider_id)
                if image_route.mode == "native":
                    visual_status = "本轮视觉能力：" + image_route.description + " 外接生图入口已关闭。"
                elif image_route.mode == "external":
                    visual_status += "；已选择外接生图服务，不自动切换为渠道原生生图"
                if provider_id == "claude_code_cli":
                    visual_status = "本轮可输出 SVG/HTML 作品；CLI 无生图及按需读取工具"
                if provider_id != "claude_code_cli":
                    try:
                        self.executor.ensure_vision(provider_id)
                        visual_status += "，按需看图可用"
                    except ProviderError:
                        visual_status += "，当前模型未启用视觉"
                application_context += "\n" + visual_status
            external = {
                "personalization": self.storage.get_custom_instructions(),
                "application_context": application_context,
                "api_application_context": api_application,
                "turn_data": "\n\n".join(filter(None, (
                    clock, visual_status, drive_data, "本轮可用行动和已有意图：\n" + action_data if action_data else "", thought_data,
                ))),
                "quoted_context": quoted_context,
                "api_quoted_context": api_quoted,
                "_context_prepared_observer": context_prepared,
                "_submission_observer": submission_attempted,
                "_projection_observer": projection_prepared,
                "_summary_usage_observer": summary_usage_calls.append,
                "_usage_observer": chat_usage_calls.append,
                "_provider_diagnostic_observer": provider_diagnostic,
                "_reply_delta_observer": reply_delta,
                "_auto_draft": independent_auto,
                "_allow_local_memory": user_arrival and not independent_auto,
                "_chat_settings_snapshot": chat_settings_snapshot or {},
            }

            projected_input: ModelInput | None = None
            if self.context_prompt is not None:
                with model_scope():
                    projected_input = await self.context_prompt(conversation_id, message_id, external)
                external["_projected_input"] = projected_input

            prior, vision_attachments = self._history_with_vision(
                conversation_id, message_id, text, attachments, source_message,
            )
            if provider_id not in {"codex", "claude_code_cli"} and vision_attachments and not any(item.get("kind") == "image" for item in attachments):
                try:
                    self.executor.ensure_vision(provider_id)
                except ProviderError:
                    vision_attachments = []
                    for item in prior:
                        item.pop("attachments", None)
            phase_times["provider_started"] = time.monotonic()
            if provider_id == "codex":
                with model_scope():
                    result = await self.codex_reply(conversation_id, message_id, external, vision_attachments)
                reply_text = str(result.get("text") or "") if isinstance(result, dict) else str(result)
                if isinstance(result, dict) and isinstance(result.get("capture"), dict):
                    projection_diagnostics["codex_reply_capture"] = result["capture"]
                route = (
                    dict(result.get("route") or {})
                    if isinstance(result, dict)
                    else {"provider_id": "codex", "profile_id": "", "model": ""}
                )
                next_thread_id = ""
            else:
                reset_claude = projected_input is not None and provider_id == "claude_code_cli"
                use_projection = bool(
                    projected_input is not None
                    and (provider_id != "claude_code_cli" or reset_claude)
                )
                if use_projection and projected_input is not None:
                    context_prepared(model_input_context_items(projected_input, for_api=provider_id in {"openai_compatible", "anthropic_compatible", "siwc"}))
                elif projected_input is not None and projected_input.native_memory_items:
                    context_prepared(list(projected_input.native_memory_items))
                with model_scope():
                    result = await self.executor.execute(
                        {
                            "conversation_id": conversation_id,
                            "current_message_id": message_id,
                            "_allow_local_memory": external["_allow_local_memory"],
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
                            "personalization": external["personalization"],
                            "application_context": "" if use_projection else application_context,
                            "api_application_context": api_application,
                            "turn_data": external["turn_data"],
                            "api_quoted_context": api_quoted,
                            "quoted_context": "" if use_projection else quoted_context,
                            "history": [] if use_projection else prior,
                            "attachments": vision_attachments if use_projection else attachments,
                            "_context_prepared_observer": context_prepared,
                            "_submission_observer": submission_attempted,
                            "_reply_delta_observer": reply_delta,
                            "_provider_diagnostic_observer": provider_diagnostic,
                            "_projection_observer": projection_prepared,
                            "_usage_observer": chat_usage_calls.append,
                        }
                    )
                reply_text = str(result["text"])
                route = dict(result.get("route") or {
                    "provider_id": provider_id,
                    "profile_id": "",
                    "model": "",
                })
                next_thread_id = str(result.get("thread_id") or "")
                if (
                    provider_id == "claude_code_cli" and projected_input
                ):
                    # A resumed provider session must not retain transient cross-space evidence.
                    next_thread_id = ""

            provider_done = time.monotonic()
            phase_times["provider_finished"] = provider_done
            usage = result.get("usage") if isinstance(result, dict) else None
            usage = usage if isinstance(usage, dict) else None
            if stream_enabled and not independent_auto:
                visible_prose(action_filter.feed(mind_filter.finish()))
                visible_prose(action_filter.finish())
                if header_filter:
                    publish_visible_delta(header_filter.finish())
            raw_mind_reply = reply_text
            tag_counts = private_tag_counts(raw_mind_reply)

            def reported(*tags):
                return sum(max(tag_counts[tag].values()) for tag in tags)

            def protocol(name, offered, emitted):
                outcomes = Counter()
                if not offered:
                    outcomes["not_offered"] = 1
                    if emitted:
                        outcomes["validation_rejected"] = emitted
                elif not emitted:
                    outcomes["not_emitted"] = 1
                protocol_outcomes[name] = {"offered": offered, "outcomes": outcomes}
                return outcomes

            reply_text = strip_memory_tags(reply_text)
            if reply_text != raw_mind_reply:
                next_thread_id = ""
            if header_filter:
                clean_reply = strip_reply_headers(reply_text)
                if clean_reply != reply_text:
                    # A resumable provider may still hold the unsanitized reply.
                    next_thread_id = ""
                    reply_text = clean_reply
            if independent_auto:
                # The draft was not streamed or published. Only publish after
                # newer manual turns have finished and the draft was reconciled.
                with model_scope():
                    reply_text = await self._settle_auto_comment(
                        conversation_id, message_id, reply_text, automatic_eligible_at,
                    )
            collection_actions = []
            home_emitted = int("<home-actions>" in reply_text or "</home-actions>" in reply_text)
            home_outcome = protocol("home_actions", bool(self.present_reply) and not independent_auto, home_emitted)
            home_requested = []
            poke = None
            if home_emitted and not independent_auto:
                _, home_requested = split_reply_actions(reply_text, outcomes=home_outcome)
                if header_filter and self.present_reply:
                    reply_text, poke = mark_poke(reply_text, home_requested)
                if not home_requested and not home_outcome["format_invalid"]:
                    home_outcome["declined"] += 1
            if not independent_auto:
                from server.capabilities import prepare_chat_collection_actions
                reply_text, collection_actions = await prepare_chat_collection_actions(
                    getattr(self.executor, "space_continuity", None), reply_text, message_id, outcomes=home_outcome,
                )
            presentation_failed = False
            presentation: dict[str, object] = {}
            if self.present_reply:
                try:
                    reply_text, presentation = self.present_reply(reply_text)
                    if self.voice_service:
                        reply_text, presentation = self.voice_service.decorate_reply(reply_text, presentation, conversation_id)
                except Exception:
                    presentation_failed = True
                    _LOG.warning("Reply presentation validation failed", exc_info=True)

            from server.collections import prepare_shares, replace_failed_markers
            with self.storage._database() as db:
                reply_text, collection_attachments, collection_results = prepare_shares(db, reply_text, self.attachments)
            if header_filter and "<reply" in reply_text:
                with self.storage._database() as db:
                    reply_text = attach_replies(db, conversation_id, reply_text, presentation, before=message_id+1)
            reply_text = attach_poke(reply_text, presentation, poke)
            if header_filter and self.present_reply and not presentation_failed:
                if (home_requested == [{"type": "silent"}] and not reply_text.strip() and not collection_attachments
                        and ({"poke", "has_pokes"} & public_message(source_message)["meta"].get("presentation", {}).keys())):
                    presentation["silent"] = True
            if collection_actions:
                presentation["collection_actions"]=collection_actions
            if collection_results:
                presentation["collection_shares"] = collection_results
                if "prose" in presentation:
                    presentation["prose"] = replace_failed_markers(presentation["prose"],collection_results)

            if projection_diagnostics.get("history_notice"):
                presentation["history_notice"] = projection_diagnostics["history_notice"]
            result_sources = result.get("_sources") if isinstance(result, dict) else None
            sources = merge_sources(reply_sources, result_sources)
            if sources:
                presentation["sources"] = sources

            mind_offered = memory_eligible and not independent_auto
            inside_outcome = protocol("inside", mind_offered, reported("inside"))
            inside_letters = []
            if mind_offered:
                inside_letters = parse_inside(
                    raw_mind_reply, set(active_drives(drive_config)) | set(active_moods(drive_config)),
                    outcomes=inside_outcome,
                )
                inside_unparsed = reported("inside") - len(inside_letters) - sum(
                    inside_outcome[k] for k in ("format_invalid", "validation_rejected")
                )
                if inside_unparsed > 0:
                    inside_outcome["format_invalid"] += inside_unparsed
            if inside_letters:
                presentation["inside"] = inside_letters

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
                    collection_attachments,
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
                    collection_attachments=collection_attachments,
                )
            visual_service = getattr(getattr(self.executor, "space_continuity", None), "visual_service", None)
            if visual_service:
                assistant_row = visual_service.attach_ready(message_id) or assistant_row
            if provider_id == "codex" and isinstance(result, dict) and (chat_turn := result.get("_chat_turn")):
                chat_turn.commit(assistant_row)
            diagnostic = save_diagnostic("succeeded", time.monotonic(), usage)
            settling_message_id = int(assistant_row["id"])
            self._settling_actions.add(settling_message_id)
            assistant = public_message(assistant_row)
            attach_usage(assistant, diagnostic)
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
            inner_receipts = [("collection.share", {"items": collection_results})] if collection_results else []
            if collection_actions:
                inner_receipts.append(("collection.manage",{"items":collection_actions}))
            if surfaced_ids and not independent_auto:
                try:
                    await asyncio.to_thread(self.storage.record_memory_surfaces, int(assistant_row["id"]), surfaced_ids)
                    inner_receipts.append(("breath", {"memory_ids": sorted(set(surfaced_ids))}))
                except Exception:
                    _LOG.warning("Memory surface receipt failed", exc_info=True)
            memory_emitted = reported("memory", "feel", "dream", "knowledge")
            memory_outcome = protocol("memory_tags", mind_offered, memory_emitted)
            thought_emitted = reported("thought")
            thought_outcome = protocol("thoughts", mind_offered, thought_emitted)
            drive_offered = mind_offered and bool(drive_context)
            drive_emitted = reported("satisfy")
            drive_outcome = protocol("drives", drive_offered, drive_emitted)
            intent_emitted = reported("intent")
            intent_outcome = protocol("actions", bool(offered_actions), intent_emitted)
            mind_eligible = effective_memory_eligible and not independent_auto
            if mind_eligible:
                records = []
                try:
                    records, errors = parse_memory_tags(
                        raw_mind_reply, source_ids=[message_id, settling_message_id],
                        moods=active_moods(drive_config), allow_transient=True, outcomes=memory_outcome,
                    )
                    if unclosed := max(0, memory_emitted - len(records) - errors):
                        memory_outcome["format_invalid"] += unclosed
                    if records:
                        saved_records = await asyncio.to_thread(
                            self.storage.write_rock_records, records, reply_id=settling_message_id,
                        )
                        if saved_records:
                            inner_receipts.append(("memory", {"memory_ids": sorted({r["id"] for r in saved_records})}))
                            memory_outcome["saved"] += len(saved_records)
                        if transient := sum(not record.get("save", True) for record in records):
                            memory_outcome["transient"] += transient
                    if errors:
                        _LOG.warning("Invalid private memory tags: %d", errors)
                except Exception:
                    memory_outcome["execution_failed"] += len(records) or 1
                    _LOG.warning("Private memory write failed; reply remains saved")
                thoughts = parse_thoughts(raw_mind_reply)
                if invalid := max(0, thought_emitted - len(thoughts)):
                    thought_outcome["format_invalid"] += invalid
                if thoughts:
                    try:
                        saved = await asyncio.to_thread(
                            ThoughtPool(self.storage).apply, thoughts, f"reply:{settling_message_id}",
                            {row["id"] for row in active_thoughts},
                        )
                        if saved:
                            thought_outcome["saved"] += saved
                        if rejected := len(thoughts) - saved:
                            thought_outcome["validation_rejected"] += rejected
                    except Exception:
                        thought_outcome["execution_failed"] += len(thoughts)
                        _LOG.warning("Thought write failed", exc_info=True)
            elif mind_offered:
                for outcome, emitted in ((inside_outcome, len(inside_letters)), (memory_outcome, memory_emitted),
                                         (thought_outcome, thought_emitted)):
                    if emitted:
                        outcome["validation_rejected"] += emitted
            if mind_eligible and source_sender_id == "sienna" and reply_text.strip() not in {"", "[SKIP]"}:
                degree = parse_satisfaction(raw_mind_reply)
                if drive_emitted and degree is None:
                    drive_outcome["format_invalid"] += 1
                try:
                    assessment = [] if degree is not None else None
                    await asyncio.to_thread(
                        DriveEngine(self.storage).complete, "chat", f"reply:{settling_message_id}", degree,
                        assessment=assessment,
                    )
                    if degree is not None:
                        drive_outcome[assessment[0] if assessment else "validation_rejected"] += 1
                except Exception:
                    if degree is not None:
                        drive_outcome["execution_failed"] += 1
                    _LOG.warning("Drive action receipt failed", exc_info=True)
            elif drive_offered and drive_emitted:
                drive_outcome["validation_rejected"] += drive_emitted
            if mind_eligible:
                try:
                    saved = await asyncio.to_thread(record_reply, self.storage, assistant_row, inside_letters, inner_receipts)
                    if saved:
                        inside_outcome["saved"] += saved
                    if rejected := len(inside_letters) - saved:
                        inside_outcome["validation_rejected"] += rejected
                    protocol_outcomes["reply_receipts"] = "settled"
                except Exception:
                    if inside_letters:
                        inside_outcome["execution_failed"] += len(inside_letters)
                    protocol_outcomes["reply_receipts"] = "execution_failed"
                    _LOG.warning("Inside archive or action receipt failed", exc_info=True)
            if offered_actions:
                if reply_text.strip() not in {"", "[SKIP]"} and intent_emitted:
                    try:
                        outcome = await asyncio.to_thread(
                            settle_chat_intent, self.storage, assistant_row, raw_mind_reply, offered_actions,
                        )
                        intent_outcome[outcome] += 1
                    except Exception:
                        intent_outcome["execution_failed"] += 1
                        _LOG.warning("Internal chat decision failed; reply remains saved", exc_info=True)
                elif intent_emitted:
                    intent_outcome["validation_rejected"] += intent_emitted
            if home_requested:
                presented = len(presentation.get("actions", ())) + int(bool(presentation.get("voice")))
                presented += int(bool(presentation.get("poke") or presentation.get("silent")))
                if presented:
                    home_outcome["saved"] += presented
                if remaining := max(0, len(home_requested) - presented - len(collection_actions)):
                    home_outcome["execution_failed" if presentation_failed else "validation_rejected"] += remaining
            persist_metric(diagnostic, settling_message_id)
            self._settling_actions.discard(settling_message_id)
            recordable = source_sender_id == "sienna" or (
                source_sender_id == "co-reading" and bool(reading_outcome.get("text"))
            )
            if self.record_interaction and recordable and reply_text.strip() not in {"", "[SKIP]"}:
                try:
                    self.record_interaction(conversation_id, message_id, int(assistant_row["id"]))
                except Exception:
                    _LOG.warning("Completed interaction indexing failed", exc_info=True)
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
            try:
                reading = conversation_id.startswith("reading-")
                if presentation.get("silent"):
                    pass
                elif self.mobile_notify:
                    if not reading or source_sender_id != "co-reading":
                        source = "reading_reply" if reading else "chat"
                        await self.mobile_notify(source, conversation_id, str(assistant["text"] or ""), int(assistant["id"]))
                    elif visible_text := reading_outcome.get("text"):
                        source = "reading_reply" if reading_event_text else "reading_annotation"
                        await self.mobile_notify(source, conversation_id, str(visible_text), int(assistant["id"]))
                elif not reading and not publication["active_subscribers"]:
                    await self.executor.notify_reply(int(assistant["id"]))
            except Exception:
                _LOG.warning("Reply notification failed", exc_info=True)
            if chat_turn:
                await chat_server.cleanup(chat_turn)
        except BackgroundCallBlocked:
            # A paused automatic comment is a silent completion, not a failed user reply.
            if reply_message_id is None:
                skipped = self.storage.save_message(
                    conversation_id, "lucien", agent_id, "assistant", "[SKIP]", [],
                    reply_to_message_id=message_id,
                )
            else:
                skipped = self.storage.update_reply(reply_message_id, "[SKIP]", "succeeded", message_id)
            if self.memory_observability:
                self.memory_observability.finish(injection_event_id, "cancelled", route=route)
            self.events.publish_message(conversation_id, public_message(skipped))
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
                persist_metric(diagnostic, int(cancelled["id"]))
                public = public_message(cancelled)
                attach_usage(public, diagnostic)
                self.events.publish_message(conversation_id, public)
            raise
        except Exception as error:
            diagnostic = save_diagnostic("failed", time.monotonic())
            _LOG.info(
                "reply_timing provider=%s conversation=%s message_id=%s status=failed total_ms=%d",
                provider_id, conversation_id, message_id,
                diagnostic["total_ms"],
            )
            _LOG.exception("%s reply failed", agent_id)
            if isinstance(error, CodexTurnTimeout):
                text = "Lucien 这次思考超时了。原消息已保留，可以手动重试。"
            elif isinstance(error, SummaryProblem):
                text = str(error)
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
            visual_service = getattr(getattr(self.executor, "space_continuity", None), "visual_service", None)
            if visual_service:
                failure_row = visual_service.attach_ready(message_id) or failure_row
            persist_metric(diagnostic, int(failure_row["id"]))
            failure = public_message(failure_row)
            attach_usage(failure, diagnostic)
            if self.memory_observability:
                self.memory_observability.finish(
                    injection_event_id,
                    "failed",
                    assistant_message_id=int(failure_row["id"]),
                    route=route,
                    error=error,
                )
            self.events.publish_message(conversation_id, failure)
        finally:
            if settling_message_id is not None:
                self._settling_actions.discard(settling_message_id)

    def _history_with_vision(
        self,
        conversation_id: str,
        message_id: int,
        text: str,
        current_attachments: list[dict[str, object]],
        source: dict[str, object],
    ) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
        first_id = message_id
        if source:
            index = public_message(source)["meta"].get("presentation", {}).get("turn_index")
            if index:
                first_id = self.storage.history_before(conversation_id, message_id, index)[0]["id"]
        prior = [public_message(row) for row in self.storage.project_turns(
            self.storage.history_before(conversation_id, first_id, 200))]
        vision = [item for item in current_attachments if item.get("kind") == "image"]
        previous = self.storage.previous_user_message(conversation_id, first_id)
        for index, item in enumerate(current_attachments, 1):
            if item.get("kind") == "image":
                item["visual_reference"] = f"{message_id}:{index}"
        if not previous:
            return prior, vision
        remaining = min(3, max(0, 16 - len(vision)))
        seen = {item["url"] for item in vision}
        for item in reversed(prior):
            if remaining <= 0 or item["id"] < previous["id"]:
                break
            references = item.get("meta", {}).get("attachments", [])
            selected = []
            for index, attachment in reversed(list(enumerate(references, 1))):
                if remaining <= 0:
                    break
                if attachment.get("url") in seen:
                    continue
                try:
                    resolved = self.attachments.resolve([attachment])[0]
                except Exception:
                    continue
                if resolved.get("kind") != "image":
                    continue
                resolved["visual_reference"] = f'{item["id"]}:{index}'
                selected.append(resolved)
                seen.add(resolved["url"])
                remaining -= 1
            item["attachments"] = selected
            vision.extend(selected)
        return prior, vision

    async def _settle_auto_comment(
        self, conversation_id: str, source_message_id: int, draft: str, eligible_at: str,
    ) -> str:
        """Keep co-reading draft private while a newer real conversation completes.

        A missing/failed semantic check never publishes stale text. The judge
        cannot delay a manual turn because this is a separate auto task.
        """
        draft = draft.strip()
        if not draft or draft == "[SKIP]":
            return "[SKIP]"
        for _attempt in range(2):
            self._check_reading_background(eligible_at)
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
            self._check_reading_background(eligible_at)
            try:
                revised = await asyncio.wait_for(
                    self.auto_reconcile(draft, dialogue[-10:]), timeout=35,
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                _LOG.warning("Co-reading draft reconciliation unavailable", exc_info=True)
                return "[SKIP]"
            self._check_reading_background(eligible_at)
            if self._latest_manual.get(conversation_id, 0) == latest:
                return str(revised).strip()[:3000] if revised and str(revised).strip() != "[SKIP]" else "[SKIP]"
        return "[SKIP]"
