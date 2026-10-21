"""Canonical SQLite source checks shared by human-review drafts."""

from __future__ import annotations

import hashlib

from server.storage import ChatStorage


def checked_source(
    storage: ChatStorage, request: dict[str, object],
) -> tuple[str, list[dict[str, object]], list[dict[str, object]]]:
    conversation_id = request.get("conversation_id")
    message_ids = request.get("source_message_ids")
    if (
        not isinstance(conversation_id, str) or not conversation_id
        or not isinstance(message_ids, list) or not 2 <= len(message_ids) <= 24
        or any(not isinstance(value, int) or isinstance(value, bool) or value <= 0 for value in message_ids)
        or len(set(message_ids)) != len(message_ids)
    ):
        raise ValueError("source must name 2-24 distinct canonical message IDs")
    messages = storage.evidence_messages(conversation_id, message_ids)
    if len(messages) != len(message_ids) or {item["role"] for item in messages} != {"user", "assistant"}:
        raise ValueError("source must contain successful Sienna and Lucien messages in one conversation")
    if any(item["sender_id"] != ("sienna" if item["role"] == "user" else "lucien") for item in messages):
        raise ValueError("source sender identity does not match the one-to-one chat")
    if any(item["role"] == "assistant" and item["reply_status"] != "succeeded" for item in messages):
        raise ValueError("failed assistant replies are not evidence")
    by_id = {int(item["id"]): item for item in messages}
    quotes = request.get("quotes")
    if not isinstance(quotes, list) or not 1 <= len(quotes) <= 6:
        raise ValueError("proposal needs 1-6 exact source quotes")
    checked_quotes = []
    for quote in quotes:
        if not isinstance(quote, dict):
            raise ValueError("quote must be an object")
        message_id, text = quote.get("message_id"), quote.get("text")
        if (
            not isinstance(message_id, int) or isinstance(message_id, bool)
            or message_id not in by_id or not isinstance(text, str)
            or not 1 <= len(text) <= 200 or text not in str(by_id[message_id]["text"])
        ):
            raise ValueError("quote does not match canonical evidence")
        checked_quotes.append({
            "message_id": message_id,
            "role": by_id[message_id]["role"],
            "created_at": by_id[message_id]["created_at"],
            "text": text,
        })
    if not any(quote["role"] == "user" for quote in checked_quotes):
        raise ValueError("proposal needs a verbatim Sienna quote")
    return conversation_id, messages, checked_quotes


def source_manifest(messages: list[dict[str, object]]) -> list[dict[str, object]]:
    return [{
        "id": item["id"], "sender_id": item["sender_id"],
        "agent_id": item["agent_id"], "role": item["role"],
        "created_at": item["created_at"],
        "text_sha256": hashlib.sha256(str(item["text"]).encode("utf-8")).hexdigest(),
    } for item in messages]
