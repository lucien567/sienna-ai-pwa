"""Ordinary-chat thread state. Only SQLite projections may advance the cursor."""
import asyncio
import sqlite3
import json
import logging
from dataclasses import dataclass, field, replace
from hashlib import sha256
from uuid import uuid4

from server.context_projection import estimate_text_tokens
from server.model_input import (
    serialize_application_context, serialize_core_memory, serialize_message,
    serialize_model_input, serialize_summary_context,
)


_LOG = logging.getLogger(__name__)


def digest(text):
    return sha256(text.encode()).digest()


def codex_home_key(env):
    return digest(env.get("CODEX_HOME") or "").hex()


def fingerprint(row):
    # Delivery timestamps and diagnostics are not dialogue revisions.
    return digest(serialize_message(dict(row, created_at=""), project=False))


def space_delta(text, seen):
    if not text:
        return "", seen
    try:
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError
        updated = seen.copy()
        for key in ("recent_continuation", "related_real_history"):
            if key not in data:
                continue
            fresh = []
            for row in data[key]:
                identity = (row.get("source_type"), row.get("source_id"))
                if not all(identity):
                    raise ValueError
                revision = digest(json.dumps({k: v for k, v in row.items() if k not in ("score", "created_at")},
                                             sort_keys=True, ensure_ascii=False))
                if identity in updated:
                    if updated[identity] != revision:
                        raise ValueError
                    continue
                updated[identity] = revision
                fresh.append(row)
            data[key] = fresh
        return json.dumps(data, ensure_ascii=False), updated
    except (ValueError, TypeError, AttributeError):
        return None, {}


@dataclass
class Cursor:
    thread_id: str
    prefix: tuple
    messages: tuple
    seen: dict
    images: set
    reason: str = ""
    total: dict = field(default_factory=dict)
    size: int = 0
    initial_input: int = 0
    window: int = 0
    saved: bool = False
    effort: str = ""
    turn_id: str = ""

    def checkpoint(self, config):
        return json.dumps({
            "version": 1, "config": config.hex(), "turn_id": self.turn_id,
            "prefix": [self.prefix[0], *(part.hex() for part in self.prefix[1:])],
            "messages": [message.hex() for message in self.messages],
            "seen": [[kind, source, revision.hex()] for (kind, source), revision in self.seen.items()],
            "images": sorted(ref for ref in self.images if ref), "effort": self.effort,
            "total": self.total, "size": self.size, "initial_input": self.initial_input, "window": self.window,
        }, separators=(",", ":"))

    @classmethod
    def restore(cls, thread_id, data):
        prefix = data["prefix"]
        return cls(thread_id, (prefix[0], *map(bytes.fromhex, prefix[1:])),
                   tuple(map(bytes.fromhex, data["messages"])),
                   {(kind, source): bytes.fromhex(revision) for kind, source, revision in data["seen"]},
                   set(data["images"]), total=data["total"], size=data["size"],
                   initial_input=data["initial_input"], window=data["window"], saved=True,
                   effort=data["effort"], turn_id=data["turn_id"])


class ChatTurn:
    def __init__(self, storage, conversation, value, images):
        self.key = (storage, conversation)
        self.value = value
        self.images = images
        settings = storage.get_summary_settings()
        self.budget = max(settings["trigger_tokens"], settings["recent_tokens"])
        self.cursor = None
        self.trace = {}
        self.attempt = None
        self.home = ""
        self.server_config = b""
        self.checkpoint_saved = False

    def prepare(self, old, model, tools=b"", effort=""):
        self.effort = effort
        value = self.value
        self.prefix = (model, tools, digest(serialize_application_context(value, for_api=True)),
                       digest(serialize_core_memory(value)), digest(serialize_summary_context(value)))
        history = tuple(map(fingerprint, value.history))
        self.messages = history + (fingerprint(value.current_message),)
        if not old:
            return ""
        if old.reason:
            return old.reason
        if not old.saved:
            return "回复未确认写入"
        for before, after, reason in zip(old.prefix, self.prefix,
                ("模型变化", "工具配置变化", "应用规则变化", "核心记忆变化", "摘要变化")):
            if before != after:
                return reason
        n = len(old.messages)
        if history[:n] != old.messages:
            return "历史裁剪、修改或重新生成"
        space, self.seen = space_delta(value.space_context, old.seen)
        if space is None:
            return "跨空间来源变化或无法核对"
        delta = replace(value, history=value.history[n:], capsule=None, space_context=space,
                        native_memory_items=tuple(i for i in value.native_memory_items
                                                  if i.get("classification") != "core_memory"))
        self.prompt = ("本轮以以下当前消息和动态背景为准。此前轮次的时间、状态、召回和工具回执仅属历史。\n"
                       + serialize_model_input(delta, layered=True, include_application=False))
        self.indices = [i for i, ref in enumerate(self.images) if not ref or ref not in old.images]
        projected = old.size + estimate_text_tokens(self.prompt) + len(self.indices) * 2048
        # The existing raw-history allowance bounds growth beyond the first
        # request. Fixed instructions and the initial projection may themselves
        # exceed that allowance. The CLI window applies to the whole context.
        if old.window and projected >= old.window:
            return "模型上下文窗口"
        if projected >= old.initial_input + self.budget:
            return "本地累计上下文预算"
        return ""

    def restore(self):
        store, conversation = self.key
        record = store.codex_chat_checkpoint(conversation, self.home)
        if not record:
            return None, ""
        thread_id, raw = record
        try:
            data = json.loads(raw)
            if data["version"] != 1:
                return Cursor(thread_id, (), (), {}, set()), "同步记录版本变化"
            if data["config"] != self.server_config.hex():
                return Cursor(thread_id, (), (), {}, set()), "人格或启动配置变化"
            cursor = Cursor.restore(thread_id, data)
            if not cursor.turn_id:
                raise ValueError("Missing confirmed turn")
            return cursor, ""
        except (AttributeError, KeyError, TypeError, ValueError):
            return Cursor(thread_id, (), (), {}, set()), "同步记录无法核对"

    def bind(self, thread_id, old, reason, prompt, release=None, resumed=False):
        if old:
            previous = old.thread_id
        else:
            previous = self.attempt.previous_thread() if self.attempt else ""
            if previous and not reason:
                reason = "进程内无同步游标"
        if reason or not old:
            self.prompt = prompt
            self.indices = list(range(len(self.images)))
            space, self.seen = space_delta(self.value.space_context, {})
            if space is None:
                self.seen = None
            old = None
        self.cursor = Cursor(thread_id, self.prefix, self.messages, self.seen,
                             set(self.images) | (old.images if old else set()), effort=self.effort)
        self.trace = {"id": thread_id, "state": "重建" if reason else "恢复" if resumed else "复用" if old else "新建"}
        if reason:
            self.trace.update(previous=previous, reason=reason)
        if old and old.effort != self.effort:
            self.trace["effort_changed"] = True
        if release:
            self.trace["previous_release"] = release
        if self.attempt:
            self.attempt.record_thread(self.trace)
        if any(self.images[i] for i in self.indices):
            self.prompt += "\n图片输入顺序：" + "、".join(self.images[i] or "当前消息附件" for i in self.indices)

    def observe(self, usage, old):
        last, total = usage.get("last") or {}, usage.get("total") or {}
        cursor = self.cursor
        cursor.window = usage.get("modelContextWindow") or 0
        cursor.size = last.get("totalTokens") or (last.get("inputTokens", 0) + last.get("outputTokens", 0))
        cursor.initial_input = old.initial_input if old else (cursor.initial_input or last.get("inputTokens", 0))
        cursor.total = total
        base = old.total if old else {}
        if old and any(total.get(k, v) < v for k, v in base.items() if isinstance(v, int)):
            cursor.reason = cursor.reason or "累计用量重置"
            return {}
        return {k: v - base.get(k, 0) for k, v in total.items()
                if isinstance(v, int) and (not old or k in base) and v >= base.get(k, 0)}

    def commit(self, row):
        cursor = self.cursor
        if cursor and row.get("role") == "assistant" and row.get("reply_status") == "succeeded":
            cursor.messages += (fingerprint(row),)
            cursor.saved = True
            if self.home and cursor.turn_id:
                store, conversation = self.key
                try:
                    self.checkpoint_saved = store.save_codex_chat_checkpoint(
                        conversation, self.home, cursor.thread_id,
                        cursor.checkpoint(self.server_config) if not cursor.reason else None,
                    )
                except (sqlite3.Error, ValueError, TypeError):
                    _LOG.warning("Could not save confirmed Codex chat checkpoint", exc_info=True)


class ChatServer:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.process = None
        self.config = None
        self.home = ""
        self.threads = {}

    async def release(self, process, thread_id, pending, deadline, request_id=5):
        from server.codex_app_server import _request
        result = await _request(process, request_id, "thread/unsubscribe", {"threadId": thread_id}, pending, deadline)
        status = result.get("status")
        return status if status in {"unsubscribed", "notSubscribed", "notLoaded"} else "unknown"

    async def delete_owned(self, process, storage, conversation, home, keep=""):
        from server.codex_app_server import CodexAppServerError, _request, _TurnDeadline, _invalidate_event
        try:
            owned = storage.owned_codex_chat_threads(conversation, home, keep)
        except sqlite3.Error:
            _LOG.warning("Could not look up Codex chat threads for cleanup")
            return
        for thread_id in owned:
            pending = []
            try:
                await _request(process, uuid4().hex, "thread/delete", {"threadId": thread_id}, pending,
                               _TurnDeadline(5, 5))
                storage.remove_owned_codex_chat_thread(conversation, home, thread_id)
                _LOG.info("Deleted owned Codex chat thread")
            except (OSError, EOFError, CodexAppServerError, TimeoutError, sqlite3.Error):
                _LOG.warning("Could not delete owned Codex chat thread; ownership retained")
                break
            finally:
                for event in pending:
                    _invalidate_event(self, event)

    async def cleanup(self, turn):
        if not turn.checkpoint_saved:
            return
        storage, conversation = turn.key
        try:
            if not storage.owned_codex_chat_threads(conversation, turn.home, turn.cursor.thread_id):
                return
        except sqlite3.Error:
            _LOG.warning("Could not check for superseded Codex chat threads")
            return
        async with self.lock:
            if self.process and self.process.returncode is None and self.home == turn.home:
                await self.delete_owned(self.process, storage, conversation, turn.home, turn.cursor.thread_id)

    async def forget(self, storage, conversation):
        from server.codex_app_server import (
            CodexAppServerError, _TurnDeadline, _close_process, _initialize, _invalidate_event, _spawn,
        )
        from server.codex_chat import build_chat_environment, build_codex_command, _PROJECT_ROOT
        async with self.lock:
            cursor = self.threads.pop((storage, conversation), None)
            live = self.process if self.process and self.process.returncode is None else None
            pending = []
            if cursor is not None and live:
                try:
                    status = await self.release(live, cursor.thread_id, pending, _TurnDeadline(5, 5), uuid4().hex)
                    _LOG.info("Deleted chat Codex thread release: %s", status)
                except (OSError, EOFError, CodexAppServerError, TimeoutError) as error:
                    _LOG.warning("Deleted chat Codex thread release failed: %s", type(error).__name__)
                finally:
                    for event in pending:
                        _invalidate_event(self, event)
            env = build_chat_environment()
            home = codex_home_key(env)
            try:
                if not storage.owned_codex_chat_threads(conversation, home):
                    return
            except sqlite3.Error:
                _LOG.warning("Could not look up deleted window's Codex threads")
                return
            if live and self.home == home:
                await self.delete_owned(live, storage, conversation, home)
                return
            process = None
            try:
                process = await _spawn(build_codex_command(native_memory=True, persisted_chat=True),
                                       env, str(_PROJECT_ROOT), None, True)
                await _initialize(process, [], _TurnDeadline(5, 5), True)
                await self.delete_owned(process, storage, conversation, home)
            except (OSError, EOFError, CodexAppServerError, TimeoutError, RuntimeError):
                _LOG.warning("Could not open Codex to delete owned threads; ownership retained")
            finally:
                if process:
                    await _close_process(process, interrupt_turn=None)

    async def close(self, reason="连接失效", interrupt=None):
        from server.codex_app_server import _close_process
        process, self.process = self.process, None
        if process:
            for cursor in self.threads.values():
                cursor.reason = cursor.reason or reason
                cursor.messages = ()
                cursor.seen = {}
                cursor.images.clear()
            await _close_process(process, interrupt_turn=interrupt)


chat_server = ChatServer()
