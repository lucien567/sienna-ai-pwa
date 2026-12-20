"""Traceable continuity between the home's chat and reading spaces."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from html import unescape
import json
import logging
import re
import sqlite3
from time import monotonic

from server.context_projection import (
    SummaryProblem, SummaryRequest, background_context, encode_summary_state, capsule_as_text, estimate_text_tokens, fallback_context, project_context, validated_summary_state,
)
from server.model_input import ModelInput, build_model_input, serialize_model_input
from server.memory_recall import fully_repeated_text, partially_repeated_text, recall_diagnostic, recall_settings
from server.memory_tags import near_duplicate
from server import history_search

from server.reading import _search_terms, _term_score
from server.reply_headers import dialogue_text
from server.visual_works import project_works
from server.message_sources import is_user_originated_sender


_LOG = logging.getLogger("uvicorn.error.space_context")
_CONTINUATION = re.compile(
    r"(?:刚才|方才|刚刚|之前|上次).{0,8}(?:说|聊|提|谈|反驳|讨论)"
    r"|(?:继续|接着).{0,6}(?:刚才|刚刚|上[一]?轮|话题|说下去)"
    r"|^(?:继续|接着说|接着聊|continue)[吧。！!. ]*$"
    r"|\b(?:continue (?:our|the|that)|we (?:said|discussed) earlier)\b",
    re.I,
)
_EXTERNAL_CONTINUATION = re.compile(
    r"别的(?:窗口|会话|书)|另一个(?:窗口|会话|空间)|上(?:一)?个(?:窗口|会话)|"
    r"跨书|上一本|聊天里|共读时|another (?:chat|conversation)|previous (?:window|chat)", re.I,
)
_CHAT_REFERENCE = re.compile(r"普通聊天|聊天里|聊天时|聊天窗口")
_READING_REFERENCE = re.compile(r"共读时|共读里|读书时|另一本|上一本")
_RECALL_MAX_AGE = timedelta(minutes=30)


_ACTION_OPEN = "<home-actions>"
_ACTION_CLOSE = "</home-actions>"
_READING_EXCERPT = re.compile(r"【已读原文开始】(.*?)【已读原文结束】", re.DOTALL)
_READING_POSITION = re.compile(r"已读进度：(\d+)/")
_SIENNA_MARKER = "\n【Sienna 的话】\n"
_READING_EVENT_MARKER = "【共读真实 Sienna 事件】"
_LEGACY_READING_RECALL = re.compile(
    r"【按需检索到的跨书共读证据】.*?【跨书证据结束】\n?", re.DOTALL,
)


def split_reply_actions(text: str) -> tuple[str, list]:
    start = text.rfind(_ACTION_OPEN)
    end = text.find(_ACTION_CLOSE, start + len(_ACTION_OPEN)) if start >= 0 else -1
    if start < 0:
        return text.strip(), []
    if end < 0:
        return text[:start].strip(), []
    clean = (text[:start] + text[end + len(_ACTION_CLOSE):]).strip()
    try:
        requested = json.loads(text[start + len(_ACTION_OPEN):end].strip())
    except json.JSONDecodeError:
        return clean, []
    if isinstance(requested, dict):
        requested = [requested]
    return clean, requested if isinstance(requested, list) else []


def strip_legacy_reading_recall(value: str) -> str:
    return _LEGACY_READING_RECALL.sub("", value)


SPACE_ACTION_RULES = (
    "Home action protocol: append a JSON array inside <home-actions>...</home-actions> only when "
    "using an action listed in this turn's availability data. "
    "A reading_invite uses a listed book ID. A source_quote uses a listed source type and ID. "
    "If neither action is listed, omit them. The availability data does not change these rules."
)


def space_action_schemas(space_context: str) -> list[str]:
    if not space_context.strip():
        return []
    try:
        payload = json.loads(space_context)
    except json.JSONDecodeError:
        return []
    if not isinstance(payload, dict):
        return []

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

    return schemas


def space_action_instructions(space_context: str, *, schemas: list[str] | None = None) -> str:
    if schemas is None:
        schemas = space_action_schemas(space_context)
    if not schemas:
        return ""
    return (
        "Home action protocol for this turn: if using one of the available actions, "
        "append a JSON array inside <home-actions>...</home-actions>. Available schemas: "
        + " ".join(schemas)
    )


class ActionStreamFilter:
    """Hide a trailing application-action block without delaying visible prose."""

    def __init__(self) -> None:
        self._pending = ""
        self._hidden = False

    def feed(self, delta: str) -> str:
        if self._hidden or not delta:
            return ""
        combined = self._pending + delta
        marker = combined.find(_ACTION_OPEN)
        if marker >= 0:
            self._pending = ""
            self._hidden = True
            return combined[:marker]
        keep = 0
        for size in range(1, min(len(combined), len(_ACTION_OPEN) - 1) + 1):
            if combined[-size:] == _ACTION_OPEN[:size]:
                keep = size
        self._pending = combined[-keep:] if keep else ""
        return combined[:-keep] if keep else combined

    def finish(self) -> str:
        visible = "" if self._hidden else self._pending
        self._pending = ""
        return visible


class SpaceContinuity:
    def __init__(
        self, storage, reading_library, *, recall_timeout: float = 1.0,
        recall_token_budget: int = 2400, memory_recall=None, on_memory_change=None,
    ) -> None:
        self.storage = storage
        self.reading = reading_library
        self.recall_timeout = recall_timeout
        self.recall_token_budget = recall_token_budget
        self.memory_recall = memory_recall
        self.on_memory_change = on_memory_change

    @staticmethod
    def _memory_content(content: str) -> str:
        if not isinstance(content, str) or not 1 <= len(content.strip()) <= 2000:
            raise ValueError("长期记忆须包含 1 到 2000 个字符")
        return content.strip()

    @staticmethod
    def _memory_id(memory_id: int) -> int:
        if type(memory_id) is not int or not 1 <= memory_id <= 2**63 - 1:
            raise ValueError("无效的长期记忆 ID")
        return memory_id

    def create_memory(self, content: str, source_message_id: int | None = None, *,
                      source_message_ids: list[int] | None = None, kind: str = "experience") -> dict:
        """主动保存有价值的长期经历或当前状态，可关联多条原始消息 ID。"""
        if source_message_id is not None:
            source_message_id = self._memory_id(source_message_id)
        if source_message_ids is not None:
            if not isinstance(source_message_ids, list) or len(source_message_ids) > 24:
                raise ValueError("原始消息 ID 最多 24 条")
            source_message_ids = [self._memory_id(value) for value in source_message_ids]
        if kind not in {"experience", "state"}:
            raise ValueError("无效的长期记忆类型")
        row = self.storage.create_memory(self._memory_content(content), source_message_id,
                                         source_message_ids=source_message_ids, kind=kind)
        if self.on_memory_change:
            self.on_memory_change()
        return row

    def list_core_memories(self) -> list[dict]:
        """读取全家共享的当前核心记忆及版本号。"""
        return self.storage.core_memories()

    def read_core_memory_history(self, memory_id: int) -> list[dict]:
        """读取指定核心记忆的完整版本历史。"""
        return self.storage.core_memory_history(self._memory_id(memory_id))

    def write_core_memory(self, content: str, reason: str, source_message_ids: list[int],
                          memory_id: int | None = None, expected_version: int | None = None,
                          operation: str = "write", ordinary_id: int | None = None,
                          merge_id: int | None = None, merge_version: int | None = None) -> dict:
        """自主新增或修正第一人称核心认知，无需事前审批；修改须提供当前版本和真实消息来源。"""
        if not isinstance(source_message_ids, list) or not 1 <= len(source_message_ids) <= 24:
            raise ValueError("核心记忆需要 1 到 24 条来源消息")
        row = self.storage.write_core_memory(
            self._memory_content(content), self._memory_content(reason),
            [self._memory_id(value) for value in source_message_ids],
            memory_id=self._memory_id(memory_id) if memory_id is not None else None,
            expected_version=self._memory_id(expected_version) if expected_version is not None else None,
            operation=operation, ordinary_id=ordinary_id, merge_id=merge_id, merge_version=merge_version,
        )
        if self.on_memory_change:
            self.on_memory_change()
        return row

    def read_memory(self, memory_id: int) -> dict | None:
        """按 ID 读取小家长期记忆。记录不存在时返回空值。"""
        return self.storage.read_memory(self._memory_id(memory_id))

    def original_message_text(self, row: dict[str, object]) -> str:
        if row["sender_id"] == "co-reading":
            return str(row.get("turn_context") or "").partition(_READING_EVENT_MARKER)[2].strip()
        return self.visible_text(row)

    def _read_memory_source(self, source: dict) -> dict:
        row = self.storage.message_by_id(source["message_id"])
        if row is None or row["conversation_id"] != source["conversation_id"]:
            return {**source, "available": False}
        text = self.original_message_text(row)
        return {
            **source, "available": True, "role": row["role"], "sender_id": row["sender_id"],
            "text": text[:6000], "was_truncated": len(text) > 6000,
        }

    def read_memory_sources(self, memory_id: int) -> list[dict]:
        """读取长期记忆关联的多条原话及其来源。每次最多返回 12 条。"""
        return [self._read_memory_source(source)
                for source in self.storage.memory_sources(self._memory_id(memory_id))[-12:]]

    def read_memory_source(self, memory_id: int) -> dict | None:
        """读取长期记忆关联的第一条原始聊天或共读发言。"""
        sources = self.storage.memory_sources(self._memory_id(memory_id))
        memory = self.read_memory(memory_id)
        primary = next((source for source in sources if source["message_id"] == memory["source_message_id"]), None)
        source = primary or (sources[0] if sources else None)
        item = self._read_memory_source(source) if source else None
        return item if item and item["available"] else None

    def read_memory_history(self, memory_id: int) -> list[dict]:
        """读取长期记忆最近 20 个历史版本和修改来源。"""
        return self.storage.memory_history(self._memory_id(memory_id))

    def search_memories(self, query: str, *, include_archived: bool = True) -> list[dict]:
        """按关键词搜索小家长期记忆，返回最近更新的至多四条记录。"""
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 200:
            raise ValueError("搜索词须包含 1 到 200 个字符")
        return self.storage.search_memories(query.strip(), 4, include_archived=include_archived)

    def update_memory(self, memory_id: int, content: str) -> dict | None:
        """按用户要求更正指定 ID 的长期记忆。记录不存在时返回空值。"""
        row = self.storage.update_memory(self._memory_id(memory_id), self._memory_content(content))
        if row is not None and self.on_memory_change:
            self.on_memory_change()
        return row

    def delete_memory(self, memory_id: int) -> bool:
        """按用户要求删除指定 ID 的长期记忆。仅实际删除时返回 true。"""
        return self.storage.delete_memory(self._memory_id(memory_id))

    _reading_action = staticmethod(history_search.reading_action)

    def visible_text(self, row: dict[str, object]) -> str:
        if row.get("sender_id") == "co-reading":
            return ""
        text = dialogue_text(row).strip()
        if str(row.get("conversation_id") or "").startswith("reading-"):
            if row.get("role") == "user":
                return text.split(_SIENNA_MARKER, 1)[-1].strip()
            if action := self._reading_action(text):
                return "" if action["action"] == "skip" else str(action.get("text") or "").strip()
        return text

    def _message_source(self, row: dict[str, object], source: dict[str, object] | None = None, *,
                        history_terms: list[str] | None = None, allow_image: bool = False) -> dict[str, object] | None:
        text = self.visible_text(row) if history_terms is None else history_search.visible_text(row)
        text = project_works(text, row.get("id"))
        if not text or text == "[SKIP]":
            if allow_image and text != "[SKIP]" and any(item.get("kind")=="image" for item in json.loads(row.get("attachments") or "[]")):
                text = "[图片消息]"
            else:
                return None
        conversation_id = str(row["conversation_id"])
        reading = conversation_id.startswith("reading-")
        if source is None and reading and row.get("role") == "assistant" and row.get("reply_to_message_id"):
            source = self.storage.message_by_id(int(row["reply_to_message_id"]))
        source = source or row
        context = str(source.get("turn_context") or source.get("text") or "")
        match = _READING_POSITION.search(context)
        sender_id = str(row.get("sender_id") or "")
        if row.get("role") == "assistant":
            speaker = "Lucien"
        elif sender_id == "sienna":
            speaker = "Sienna"
        elif sender_id == "xinchao-bridge-cabin":
            speaker = "Xinchao Bridge"
        elif sender_id == "xinchao-bridge-self-signal":
            speaker = "Xinchao"
        else:
            speaker = sender_id or "Application"
        snippet = text[-900:]
        if history_terms and len(text) > 900:
            lower = text.lower()
            for term in sorted(history_terms, key=len, reverse=True):
                if (hit := lower.find(term)) >= 0:
                    start = max(0, hit - 250)
                    snippet = text[start:start + 900]
                    break
        return {
            "source_type": "message",
            "source_id": str(row["id"]),
            "space": row.get("recorded_space") or ("reading" if reading else "chat"),
            "conversation_id": conversation_id,
            "book_id": conversation_id.removeprefix("reading-") if reading else "",
            "position": int(match.group(1)) if match else None,
            "speaker": speaker,
            "sender_id": sender_id,
            "user_originated": is_user_originated_sender(sender_id),
            "created_at": str(row.get("created_at") or ""),
            "text": snippet,
        }

    def record_interaction(
        self, conversation_id: str, user_message_id: int, assistant_message_id: int, *, space: str | None = None,
    ) -> None:
        """Record a real, settled interaction using immutable references to local history."""
        self.storage.record_completed_interaction(
            conversation_id, user_message_id, assistant_message_id,
            space or ("reading" if conversation_id.startswith("reading-") else "chat"),
        )

    async def prepare_context(
        self, conversation_id: str, current_message_id: int | None, external: dict[str, object],
        *,
        normalize_messages: Callable[[str, int | None, list[dict[str, object]]], list[dict[str, object]]],
        summarize: Callable[[SummaryRequest, str, dict[str, object]], Awaitable[str]],
        persist_state: bool = True,
        background: bool = False,
        summary_input_scale: float = 1.0,
        diagnostics_observer: Callable[[dict[str, object]], None] | None = None,
    ) -> ModelInput:
        """Project the local conversation and attach separately selected cross-space evidence."""
        if background:
            persist_state = False
        previous = self.storage.get_conversation(conversation_id) if persist_state else None
        expected_raw = str((previous or {}).get("context_state") or "")
        messages, state = self.storage.load_projection_inputs(
            conversation_id, None if background else current_message_id,
        )
        if background:
            messages = [row for row in messages
                        if row["role"] == "user" or row.get("reply_status") == "succeeded"]
            current_message_id = messages[-1]["id"] if messages else None
        messages = normalize_messages(conversation_id, None if background else current_message_id, messages)
        if background:
            # Reuse saved summary and the chat's recent-history budget. No new
            # summary is generated or persisted by a background decision.
            projection = background_context(messages, state, settings=self.storage.get_summary_settings())
        else:
            settings = self.storage.get_summary_settings()
            if not persist_state:
                # A speculative reply cannot commit a summary; reuse existing
                # evidence instead of generating paid results that would be discarded.
                settings["enabled"] = False
            settings["_input_scale"] = summary_input_scale
            extra = str((previous or self.storage.get_conversation(conversation_id) or {}).get("summary_additional_prompt") or "")

            def checkpoint(next_state):
                nonlocal expected_raw
                try:
                    saved = self.storage.save_context_state_if_unchanged(conversation_id, expected_raw, next_state)
                except (sqlite3.Error, OSError) as error:
                    raise SummaryProblem("save_failed", "摘要保存失败：无法写入数据库") from error
                if not saved:
                    raise SummaryProblem("save_conflict", "摘要保存失败：会话摘要或历史已被其他操作更新")
                expected_raw = encode_summary_state(next_state)

            projection = await project_context(
                messages, state, lambda request: summarize(request, conversation_id, settings), settings=settings,
                checkpoint=checkpoint if persist_state else None, additional_prompt=extra, input_scale=summary_input_scale,
            )
            if projection.summary_status == "save_conflict":
                messages, state = self.storage.load_projection_inputs(conversation_id, current_message_id)
                messages = normalize_messages(conversation_id, current_message_id, messages)
                projection = fallback_context(messages, validated_summary_state(messages, state), "save_failed",
                                              projection.summary_detail, settings=settings)
        summary_status = projection.summary_status
        if persist_state and summary_status == "generated":
            summary_status = "saved"

        cross_space = str(external.get("space_context") or "")
        current = messages[-1] if messages else {}
        query = self.visible_text(current)
        if background:
            query = "\n".join(filter(None, (str(external.get("recall_query") or ""), query)))
        reading_query = ""
        if conversation_id.startswith("reading-") and current:
            turn_context = str(current.get("turn_context") or "")
            if current.get("sender_id") == "co-reading":
                # Treat the annotation's real words as the query, never the system prompt.
                if _READING_EVENT_MARKER in turn_context:
                    query = turn_context.split(_READING_EVENT_MARKER, 1)[1].strip()
            if excerpt := _READING_EXCERPT.search(turn_context):
                reading_query = excerpt.group(1).strip()[-800:]
        automatic_recall = external.get("_automatic_memory_recall", True)
        if automatic_recall:
            try:
                automatic_recall = (await asyncio.to_thread(recall_settings, self.storage))["enabled"]
            except Exception as error:
                automatic_recall = False
                _LOG.warning("continuity_settings_failed error=%s", type(error).__name__)
        find_history = automatic_recall and current_message_id is not None and bool(query or reading_query) and not cross_space
        excluded_ids = {row["id"] for row in projection.tail}
        loaded_history = {row["id"]: self.visible_text(row) for row in projection.tail}
        summary_text = capsule_as_text(projection.capsule)
        summary_ids = set()
        if projection.loaded_summary_range:
            start_id, end_id = projection.loaded_summary_range
            summary_ids = {row["id"] for row in messages if start_id <= row["id"] <= end_id}
        semantic = {}
        dedup_context = {}
        related_history = {}
        if cross_space:
            try:
                payload = json.loads(cross_space)
                for item in [*payload.get("recent_continuation", []), *payload.get("related_real_history", [])]:
                    if item.get("source_type") == "message" and str(item.get("source_id", "")).isdigit() and item.get("text"):
                        related_history[int(item["source_id"])] = str(item["text"])
            except (ValueError, TypeError, AttributeError):
                pass
        started = monotonic()

        async def search_history():
            terms = _search_terms(query)
            combined = _search_terms(query + "\n" + reading_query) if reading_query else terms
            try:
                return await asyncio.wait_for(
                    asyncio.to_thread(
                        self.storage.search_history_exchanges, current_message_id,
                        list(dict.fromkeys(terms + combined)),
                    ), timeout=self.recall_timeout,
                )
            except Exception as error:
                _LOG.warning("history_lexical_failed error=%s", type(error).__name__)
                return []

        async def recall_memories():
            if not automatic_recall or self.memory_recall is None:
                return []
            recent_rows = [row for row in messages[:-1]
                           if row.get("reply_status") not in {"pending", "failed", "cancelled"}]
            recent = [self.visible_text(row) for row in messages[-7:-1]
                      if row.get("reply_status") not in {"pending", "failed", "cancelled"}]
            user_indices = [index for index, row in enumerate(recent_rows) if row["role"] == "user"][-2:]
            assistant_indices = [index for index, row in enumerate(recent_rows) if row["role"] == "assistant"][-1:]
            vector_recent = [self.visible_text(recent_rows[index])[-180:]
                             for index in sorted(user_indices + assistant_indices)]
            memory_query = query
            if reading_query:
                memory_query = "\n".join(filter(None, (reading_query[-400:], query[-200:])))
            try:
                return await self.memory_recall.recall(
                    conversation_id, memory_query, recent,
                    history_message_id=current_message_id if find_history else None,
                    history_matches=semantic, history_excluded=excluded_ids,
                    loaded_history=loaded_history, summary_text=summary_text, summary_ids=summary_ids,
                    vector_recent=vector_recent, related_history=related_history, dedup_context=dedup_context,
                    **({"local_only": True} if background else {}),
                )
            except Exception as error:
                return [recall_diagnostic("failed", round((monotonic() - started) * 1000),
                                          [type(error).__name__])]

        if find_history:
            recalled, exchanges = await asyncio.gather(recall_memories(), search_history())
            try:
                cross_space = await asyncio.wait_for(
                    asyncio.to_thread(
                        self.context, conversation_id, current_message_id, query, reading_query=reading_query,
                        semantic=semantic, exchanges=exchanges, excluded_ids=excluded_ids,
                        summary_text=summary_text, summary_ids=summary_ids,
                        memory_items=recalled, keyword_corpus=dedup_context.get("corpus", ()),
                    ), timeout=self.recall_timeout,
                )
            except Exception as error:
                _LOG.warning("continuity_recall_failed message_id=%s elapsed_ms=%d error=%s",
                             current_message_id, (monotonic() - started) * 1000, type(error).__name__)
        else:
            recalled = await recall_memories()

        core_items = [
            {
                "classification": "core_memory", "source_type": "sqlite_core_memory",
                "source_id": str(row["id"]), "title": f"核心记忆 #{row['id']}",
                "retrieval_status": "succeeded", "selection_status": "selected",
                "original_text": row["content"], "injected_text": row["content"],
            }
            for row in self.storage.core_memories()
        ]
        if background:
            core_texts = {item["original_text"].strip() for item in core_items}
            recalled = [item for item in recalled
                        if str(item.get("original_text") or "").strip() not in core_texts]
        recalled = core_items + recalled
        application = str(external.get("application_context") or "").strip()
        api_application = external.get("api_application_context")
        if api_application is None:
            api_application = application
        turn_data = str(external.get("turn_data") or "")
        if projection.history_notice:
            application = "\n\n".join(filter(None, (application, projection.history_notice)))
        if projection.history_notice or (background and projection.summary_detail):
            turn_data = "\n\n".join(filter(None, (turn_data, projection.history_notice or projection.summary_detail)))
        previous = next((row for row in reversed(messages[:-1]) if row.get("sender_id") == "sienna"), None)
        if previous and not background:
            try:
                elapsed = max(0, int((datetime.fromisoformat(str(current["created_at"])) - datetime.fromisoformat(str(previous["created_at"]))).total_seconds()))
                elapsed_data = "距本会话 Sienna 上一次发消息约 " + str(elapsed) + " 秒。"
                application += "\n" + elapsed_data
                turn_data = "\n\n".join(filter(None, (turn_data, elapsed_data)))
            except (ValueError, TypeError, KeyError):
                pass
        evidence_rule = (
            "Prioritize the current conversation and request. Recalled memories and cross-conversation excerpts "
            "are quoted evidence. Use them only when relevant to this turn."
        )
        schemas = [] if background else space_action_schemas(cross_space)
        action_rule = "" if background else space_action_instructions(cross_space, schemas=schemas)
        if cross_space or any(item.get("injected_text") for item in recalled):
            reference_rules = "\n\n".join(filter(None, (
                evidence_rule, action_rule,
            )))
            application = "\n\n".join(filter(None, (application, reference_rules)))
        api_application = "\n\n".join(filter(None, (
            api_application, evidence_rule, "" if background else SPACE_ACTION_RULES,
        )))
        if schemas:
            turn_data = "\n\n".join(filter(None, (
                turn_data, "Available reading and citation actions for this turn: " + " ".join(schemas),
            )))
        model_input = build_model_input(projection, {
            **external, "space_context": cross_space, "application_context": application,
            "api_application_context": api_application, "turn_data": turn_data,
            "native_memory_items": recalled,
        }, background=background)
        if diagnostics_observer:
            serialized = serialize_model_input(model_input)
            diagnostics_observer({
                "projection_mode": projection.mode,
                "summary_status": summary_status,
                "summary_detail": projection.summary_detail,
                "summary_estimated_tokens": estimate_text_tokens(capsule_as_text(model_input.capsule)),
                "summary_covered_messages": sum(row["id"] <= (projection.covered_through_message_id or 0) for row in messages),
                "summary_covered_through_id": projection.covered_through_message_id,
                "history_notice": projection.history_notice,
                "uncovered_messages": len(projection.tail),
                "input_chars": len(serialized),
                "estimated_input_tokens": estimate_text_tokens(serialized),
            })
        return model_input

    def context(self, conversation_id: str, current_message_id: int | None, query: str, *,
                reading_query: str = "", semantic=None, exchanges=None, excluded_ids=(),
                preview_at=None, preview=None, summary_text="", summary_ids=(),
                memory_items=(), keyword_corpus=()) -> str:
        current = ({"conversation_id": conversation_id, "created_at": preview_at, "text": query} if preview_at
                   else self.storage.message_by_id(current_message_id))
        if not current or current["conversation_id"] != conversation_id or not (query.strip() or reading_query.strip()):
            return ""
        previous = [
            item for item in self.storage.history_before(conversation_id, current_message_id or 2**63 - 1, 6)
            if item.get("reply_status") == "succeeded" and self.visible_text(item) not in {"", "[SKIP]"}
        ]
        search_options = {"as_of": preview_at, "conversation_id": conversation_id} if preview_at else {}
        excluded = set(excluded_ids) | {item["id"] for item in previous}
        prior = previous[-1] if previous else None
        reading = conversation_id.startswith("reading-")
        terms = _search_terms(query)
        reading_terms = _search_terms(query + "\n" + reading_query) if reading_query else terms
        local_score = max((_term_score(self.visible_text(item), terms) for item in previous), default=0)
        has_local_reply = any(item["role"] == "assistant" for item in previous)
        requested_space = (
            "chat" if _CHAT_REFERENCE.search(query) else "reading" if _READING_REFERENCE.search(query) else ""
        )
        external_cue = bool(requested_space or _EXTERNAL_CONTINUATION.search(query))
        continuation = bool(_CONTINUATION.search(query) or (
            external_cue and re.search(r"继续|接着|刚才|刚刚", query)
        ))
        can_continue = continuation and (not has_local_reply or external_cue)
        recent_cutoff = datetime.fromisoformat(str(current["created_at"])) - _RECALL_MAX_AGE
        books = self.reading.list_books()
        positions = {"reading-" + book["id"]: book["position"] for book in books}
        current_position = _READING_POSITION.search(str(current.get("turn_context") or "")) or _READING_POSITION.search(current["text"])
        if reading and current_position and conversation_id in positions:
            positions[conversation_id] = min(positions[conversation_id], int(current_position[1]))

        memory_evidence = []
        for item in memory_items:
            if item.get("classification") != "native_long_term_memory" or item.get("selection_status") != "selected":
                continue
            try:
                payload = json.loads(unescape(item["injected_text"]))
                if payload.get("memory_type") == "memory":
                    memory_evidence.append((set(payload.get("source_message_ids") or ()), payload["content"]))
            except (TypeError, ValueError, KeyError):
                continue

        def sources_for(reply, keywords=None):
            request = reply["source_message"]
            room = reply["conversation_id"]
            if room.startswith("reading-"):
                progress = history_search.exchange_position(reply)
                if progress is None or progress > positions.get(room, -1):
                    return []
                action = self._reading_action(str(reply["text"]))
                if action and action["action"] in {"annotate", "reply"}:
                    return []
            assistant = self._message_source(reply, request, history_terms=keywords)
            if not assistant:
                return []
            user = (
                self._message_source({**request, "recorded_space": assistant["space"]}, history_terms=keywords)
                if request.get("sender_id") == "sienna" else None
            )
            return [source for source in (user, assistant)
                    if source and int(source["source_id"]) not in excluded
                    and not any(int(source["source_id"]) in ids and fully_repeated_text(source["text"], text)
                                for ids, text in memory_evidence)]

        semantic = semantic or {}
        lexical = exchanges
        if lexical is None:
            lexical = self.storage.search_history_exchanges(current_message_id, list(dict.fromkeys(terms + reading_terms)),
                                                            **search_options)
        indexed = {reply["id"]: reply for reply in lexical}
        vector_messages = [key for key in semantic if isinstance(key, int)]
        if vector_messages:
            try:
                indexed.update((reply["id"], reply) for reply in self.storage.search_history_exchanges(
                    current_message_id, [], vector_messages, **search_options,
                ))
            except Exception as error:
                _LOG.warning("history_vector_sources_failed error=%s", type(error).__name__)
        ranked = []
        summary_ids = set(summary_ids)
        summary_paragraphs = summary_text.split("\n\n")
        vector_scores = {}
        for reply in indexed.values():
            is_reading = reply["conversation_id"].startswith("reading-")
            keywords = reading_terms if is_reading else terms
            sources = sources_for(reply, keywords)
            if not sources:
                continue
            space = sources[-1]["space"]
            originals = {row["id"]: row for row in (reply, reply["source_message"])}
            score = _term_score(" ".join(history_search.visible_text(originals[int(item["source_id"])])
                                         for item in sources), keywords)
            vector = semantic.get(reply["id"], 0)
            if score >= 2 or vector:
                relevance = score / (score + 4) + vector + .05 * (requested_space == space)
                repeated = sum(int(item["source_id"]) in summary_ids and (
                    fully_repeated_text(item["text"], summary_text)
                    or any(near_duplicate(item["text"], paragraph) for paragraph in summary_paragraphs)
                ) for item in sources)
                # Keep unique quotes eligible, and apply a single discount per exchange.
                source_ids = {int(item["source_id"]) for item in sources}
                linked_text = "\n".join(item["text"] for item in sources)
                partial = any(int(item["source_id"]) in summary_ids and any(
                    partially_repeated_text(item["text"], paragraph, keyword_corpus)
                    for paragraph in summary_paragraphs
                ) for item in sources)
                partial = partial or any(
                    source_ids & ids and (
                        fully_repeated_text(linked_text, text)
                        or partially_repeated_text(linked_text, text, keyword_corpus)
                        or partially_repeated_text(text, linked_text, keyword_corpus)
                    ) for ids, text in memory_evidence
                )
                relevance *= 1 - max(.1 * repeated / len(sources), .1 if partial else 0.)
                ranked.append((relevance, reply["id"], sources))
                if preview is not None:
                    vector_scores.update((str(source["source_id"]), semantic.get(reply["id"])) for source in sources)

        bridge = []
        if can_continue and (external_cue or local_score < 4):
            for reply in self.storage.search_history_exchanges(current_message_id, [], recent_cutoff=recent_cutoff.isoformat(),
                                                               **search_options):
                if prior and not external_cue and reply["id"] <= prior["id"]:
                    continue
                sources = sources_for(reply, [])
                if sources and (not requested_space or sources[-1]["space"] == requested_space):
                    bridge = sources
                    break

        ranked.sort(reverse=True)
        related = [source for _, _, sources in ranked[:2] for source in sources]
        reading_sources = []
        vector_notes = {key: score for key, score in semantic.items() if isinstance(key, str)}
        if reading_terms or vector_notes:
            reading_sources = self.reading.related(
                conversation_id.removeprefix("reading-") if reading else None,
                query + "\n" + reading_query, limit=4, include_discussion=False,
                include_current_notes=True, current_position=positions.get(conversation_id),
                as_of=str(current["created_at"]), semantic=vector_notes,
                **({"read_only": True} if preview_at else {}),
            )
            reading_sources = [{**item, "source_type": item["type"], "space": "reading"} for item in reading_sources]
            related.extend(reading_sources)

        seen = set()
        seen_text = set()
        budget = self.recall_token_budget

        def select(items):
            nonlocal budget
            result = []
            for item in items:
                key = (item["source_type"], str(item["source_id"]))
                text = " ".join(str(item["text"]).split())
                tokens = estimate_text_tokens(json.dumps(item, ensure_ascii=False))
                if key in seen or text in seen_text or tokens > budget:
                    continue
                result.append(item)
                seen.add(key)
                seen_text.add(text)
                budget -= tokens
            return result

        bridge_candidates = bridge
        related = select(related)
        bridge = [] if related else select(bridge)
        if preview is not None:
            selected = {(source["source_type"], str(source["source_id"])): rank
                        for rank, source in enumerate([*related, *bridge], 1)}
            unique = set()
            for source in [*(source for _, _, sources in ranked[:24] for source in sources), *reading_sources, *bridge_candidates]:
                kind, source_id = source["source_type"], str(source["source_id"])
                key = (kind, source_id)
                if key in unique:
                    continue
                unique.add(key)
                preview.append({**source, "vector_similarity": vector_scores.get(source_id) if kind == "message"
                                else vector_notes.get(f"{kind}:{source_id}"), "selected_rank": selected.get(key)})
        if not bridge and not related:
            return ""
        titles = {book["id"]: book["title"] for book in books}
        for source in [*bridge, *related]:
            if title := titles.get(source.get("book_id")):
                source.setdefault("book_title", title)
        payload = {
            "current_space": "reading" if reading else "chat",
            "recent_continuation": bridge,
            "related_real_history": related,
            "bookshelf": [
                {"book_id": book["id"], **{key: book[key] for key in ("title", "author", "position", "length")}}
                for book in books[:12]
            ] if not reading else [],
        }
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    def present_reply(self, text: str) -> tuple[str, dict[str, object]]:
        clean, requested = split_reply_actions(text)
        if not clean:
            return "", {}
        actions = []
        for action in requested[:3]:
            if not isinstance(action, dict):
                continue
            kind = action.get("type")
            if kind == "voice":
                voice = action.get("text")
                if isinstance(voice, str) and voice.strip() and len(voice.strip()) <= 300:
                    actions.append({"type": "voice", "text": voice.strip()})
            elif kind == "reading_invite":
                try:
                    book = self.reading.get(str(action.get("book_id") or ""), include_content=False)
                except (LookupError, ValueError):
                    continue
                actions.append({
                    "type": "reading_invite",
                    "book_id": book["id"],
                    "title": book["title"],
                    "author": book.get("author") or "",
                    "cover_url": book.get("cover_url"),
                    "position": book["position"],
                    "length": book["length"],
                    "reason": str(action.get("reason") or "").strip()[:300],
                })
            elif kind == "source_quote":
                source_type = str(action.get("source_type") or "message")
                source_id = str(action.get("source_id") or "")
                if source_type == "message" and source_id.isdecimal():
                    row = self.storage.message_by_id(int(source_id))
                    source = self._message_source(row,allow_image=True) if row else None
                else:
                    source = self.reading.source(
                        source_type, source_id, str(action.get("book_id") or ""),
                    )
                if source:
                    actions.append({"type": "source_quote", **source})
        return clean, ({"version": 1, "actions": actions} if actions else {})
