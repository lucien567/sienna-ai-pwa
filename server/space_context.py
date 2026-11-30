"""Traceable continuity between the home's chat and reading spaces."""

from __future__ import annotations

import json
import re

from server.reading import _search_terms, _term_score
from server.reply_headers import dialogue_text
from server.xinchao_bridge import is_user_originated_sender


_ACTION_OPEN = "<home-actions>"
_ACTION_CLOSE = "</home-actions>"
_READING_POSITION = re.compile(r"已读进度：(\d+)/")
_SIENNA_MARKER = "\n【Sienna 的话】\n"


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
    def __init__(self, storage, reading_library) -> None:
        self.storage = storage
        self.reading = reading_library

    @staticmethod
    def _reading_action(text: str) -> dict[str, object] | None:
        raw = text.strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE)
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            return None
        return value if isinstance(value, dict) and value.get("action") in {"skip", "chat", "annotate", "reply"} else None

    def visible_text(self, row: dict[str, object]) -> str:
        if row.get("sender_id") == "co-reading":
            return ""
        text = dialogue_text(row).strip()
        if str(row.get("conversation_id") or "").startswith("reading-"):
            if row.get("role") == "user":
                return text.split(_SIENNA_MARKER, 1)[-1].strip()
            action = self._reading_action(text)
            if action:
                return "" if action["action"] == "skip" else str(action.get("text") or "").strip()
        return text

    def _message_source(self, row: dict[str, object]) -> dict[str, object] | None:
        text = self.visible_text(row)
        if not text or text == "[SKIP]":
            return None
        conversation_id = str(row["conversation_id"])
        reading = conversation_id.startswith("reading-")
        source = row
        if reading and row.get("role") == "assistant" and row.get("reply_to_message_id"):
            source = self.storage.message_by_id(int(row["reply_to_message_id"])) or row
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
        return {
            "source_type": "message",
            "source_id": str(row["id"]),
            "space": "reading" if reading else "chat",
            "conversation_id": conversation_id,
            "book_id": conversation_id.removeprefix("reading-") if reading else "",
            "position": int(match.group(1)) if match else None,
            "speaker": speaker,
            "sender_id": sender_id,
            "user_originated": is_user_originated_sender(sender_id),
            "created_at": str(row.get("created_at") or ""),
            "text": text[-900:],
        }

    def context(self, conversation_id: str, current_message_id: int, query: str) -> str:
        bridge = [
            source for row in self.storage.cross_space_bridge(conversation_id, current_message_id)
            if (source := self._message_source(row)) is not None
        ]
        bridge_ids = {source["source_id"] for source in bridge}
        terms = _search_terms(query)
        related_messages: list[dict[str, object]] = []
        if terms:
            ranked = []
            for row in self.storage.cross_space_messages(conversation_id, current_message_id):
                source = self._message_source(row)
                if source is None or source["source_id"] in bridge_ids:
                    continue
                score = _term_score(str(source["text"]), terms)
                if score >= 4:
                    ranked.append((score, int(row["id"]), source))
            related_messages = [item[2] for item in sorted(ranked, reverse=True)[:4]]

        reading_sources = []
        if not conversation_id.startswith("reading-") and terms:
            reading_sources = [
                {
                    **item,
                    "source_type": "message" if item["type"] == "discussion" else item["type"],
                    "space": "reading",
                }
                for item in self.reading.related_any(query, limit=4)
            ]

        books = []
        if not conversation_id.startswith("reading-"):
            for book in self.reading.list_books()[:30]:
                books.append({
                    "book_id": book["id"],
                    "title": book["title"],
                    "author": book.get("author") or "",
                    "position": book["position"],
                    "length": book["length"],
                })
        if not bridge and not related_messages and not reading_sources:
            return ""
        payload = {
            "current_space": "reading" if conversation_id.startswith("reading-") else "chat",
            "recent_continuation": bridge,
            "related_real_history": [*related_messages, *reading_sources],
            "bookshelf": books,
        }
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    def present_reply(self, text: str) -> tuple[str, dict[str, object]]:
        start = text.rfind(_ACTION_OPEN)
        end = text.find(_ACTION_CLOSE, start + len(_ACTION_OPEN)) if start >= 0 else -1
        if start < 0:
            return text.strip(), {}
        if end < 0:
            return text[:start].strip(), {}
        raw = text[start + len(_ACTION_OPEN):end].strip()
        clean = (text[:start] + text[end + len(_ACTION_CLOSE):]).strip()
        if not clean:
            return "", {}
        try:
            requested = json.loads(raw)
        except json.JSONDecodeError:
            return clean, {}
        if isinstance(requested, dict):
            requested = [requested]
        if not isinstance(requested, list):
            return clean, {}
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
                    source = self._message_source(row) if row else None
                else:
                    source = self.reading.source(
                        source_type, source_id, str(action.get("book_id") or ""),
                    )
                if source:
                    actions.append({"type": "source_quote", **source})
        return clean, ({"version": 1, "actions": actions} if actions else {})
