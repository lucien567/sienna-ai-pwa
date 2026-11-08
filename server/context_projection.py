"""Bounded conversation projection for FastAPI-backed chat turns."""

from __future__ import annotations

import asyncio
import json
import logging
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

from server.xinchao_bridge import is_user_originated_sender


_LOG = logging.getLogger(__name__)
_ALLOWED_KINDS = {"active", "open", "decision", "correction"}
_ROTATION_TOKENS = 40_000
_TAIL_TOKENS = 12_000
_FALLBACK_TOKENS = 24_000
_MAX_CAPSULE_TOKENS = 2_000
_MAX_REBUILD_TOKENS = 200_000
_MESSAGE_OVERHEAD = 8
_SUMMARY_TIMEOUT_SECONDS = 45


@dataclass(frozen=True)
class SummaryRequest:
    previous_capsule: dict[str, object] | None
    messages: list[dict[str, object]]
    proposed_covered_through_message_id: int
    rebuild: bool
    manual_revision: dict[str, object] | None = None


@dataclass(frozen=True)
class ProjectionResult:
    capsule: dict[str, object] | None
    tail: list[dict[str, object]]
    state_to_persist: dict[str, object] | None
    mode: Literal["plain", "incremental", "rebuild", "fallback"]


def estimate_text_tokens(text: str) -> int:
    total = 0
    ascii_run = 0
    for character in text:
        if ord(character) < 128:
            ascii_run += 1
            continue
        if ascii_run:
            total += math.ceil(ascii_run / 4)
            ascii_run = 0
        total += 1
    if ascii_run:
        total += math.ceil(ascii_run / 4)
    return total


def _message_tokens(item: dict[str, object]) -> int:
    return estimate_text_tokens(str(item.get("text") or "")) + _MESSAGE_OVERHEAD


def _messages_tokens(items: list[dict[str, object]]) -> int:
    return sum(_message_tokens(item) for item in items)


def _capsule_tokens(value: dict[str, object]) -> int:
    return estimate_text_tokens(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def _valid_capsule(
    value: object,
    messages_by_id: dict[int, dict[str, object]],
    conversation_id: str,
    covered_through: int,
) -> dict[str, object] | None:
    if not isinstance(value, dict) or _capsule_tokens(value) > _MAX_CAPSULE_TOKENS:
        return None
    items = value.get("items")
    bridge = value.get("bridge")
    if not isinstance(items, list) or len(items) > 12 or not isinstance(bridge, str):
        return None
    for item in items:
        if not isinstance(item, dict):
            return None
        kind = item.get("kind")
        text = item.get("text")
        source_ids = item.get("source_message_ids")
        if not isinstance(kind, str) or kind not in _ALLOWED_KINDS:
            return None
        if not isinstance(text, str) or not text.strip():
            return None
        if (
            not isinstance(source_ids, list)
            or not source_ids
            or any(not isinstance(source_id, int) for source_id in source_ids)
            or len(set(source_ids)) != len(source_ids)
        ):
            return None
        sources = [messages_by_id.get(source_id) for source_id in source_ids]
        if any(
            source is None
            or source.get("conversation_id") != conversation_id
            or int(source["id"]) > covered_through
            for source in sources
        ):
            return None
        if not any(
            source and is_user_originated_sender(source.get("sender_id"))
            for source in sources
        ):
            return None
    return value


def _valid_state(
    value: object,
    messages_by_id: dict[int, dict[str, object]],
    conversation_id: str,
    current_message_id: int,
) -> dict[str, object] | None:
    if not isinstance(value, dict) or value.get("version") != 1:
        return None
    covered = value.get("covered_through_message_id")
    rotations = value.get("rotations_since_rebuild")
    if (
        not isinstance(covered, int)
        or covered not in messages_by_id
        or covered >= current_message_id
        or messages_by_id[covered].get("conversation_id") != conversation_id
        or not isinstance(rotations, int)
        or rotations < 0
        or not isinstance(value.get("updated_at"), str)
    ):
        return None
    validated = _valid_capsule(value.get("capsule"), messages_by_id, conversation_id, covered)
    if validated is None:
        return None
    manual_revision = value.get("manual_revision")
    if manual_revision is not None and _valid_capsule(
        manual_revision, messages_by_id, conversation_id, covered,
    ) is None:
        return None
    return value


def validated_summary_state(
    messages: list[dict[str, object]],
    stored_state: dict[str, object] | None,
) -> dict[str, object] | None:
    """Inspect a persisted summary without running compression."""
    if not messages:
        return None
    return _valid_state(
        stored_state,
        {int(row["id"]): row for row in messages},
        str(messages[-1]["conversation_id"]),
        int(messages[-1]["id"]),
    )


def _select_tail(messages: list[dict[str, object]], budget: int) -> list[dict[str, object]]:
    if not messages:
        return []
    start = len(messages) - 1
    total = 0
    while start >= 0 and total < budget:
        total += _message_tokens(messages[start])
        start -= 1
    start += 1
    while start > 0 and messages[start].get("role") != "user":
        start -= 1
    return messages[start:]


def _fallback(
    messages: list[dict[str, object]],
    valid_state: dict[str, object] | None,
) -> ProjectionResult:
    if valid_state is None:
        return ProjectionResult(None, messages, None, "fallback")
    covered = int(valid_state["covered_through_message_id"])
    uncovered = [item for item in messages if int(item["id"]) > covered]
    return ProjectionResult(
        valid_state["capsule"],
        # On summary failure, keep every uncovered message: silently dropping the
        # middle would make an uncompressed discussion inaccessible this turn.
        uncovered,
        None,
        "fallback",
    )


async def project_context(
    messages: list[dict[str, object]],
    stored_state: dict[str, object] | None,
    summarize: Callable[[SummaryRequest], Awaitable[str]],
    *,
    force: bool = False,
) -> ProjectionResult:
    if not messages:
        return ProjectionResult(None, [], None, "plain")

    conversation_id = str(messages[-1]["conversation_id"])
    messages_by_id = {int(item["id"]): item for item in messages}
    current_state = _valid_state(
        stored_state,
        messages_by_id,
        conversation_id,
        int(messages[-1]["id"]),
    )
    covered = int(current_state["covered_through_message_id"]) if current_state else 0
    uncovered = [item for item in messages if int(item["id"]) > covered]
    current_capsule = current_state["capsule"] if current_state else None
    working_tokens = _messages_tokens(uncovered)
    if current_capsule:
        working_tokens += _capsule_tokens(current_capsule)
    if not force and working_tokens < _ROTATION_TOKENS:
        return ProjectionResult(current_capsule, uncovered, None, "plain")

    tail = _select_tail(uncovered, _TAIL_TOKENS)
    tail_start = int(tail[0]["id"])
    incremental_messages = [item for item in uncovered if int(item["id"]) < tail_start]
    if not incremental_messages:
        return ProjectionResult(current_capsule, uncovered, None, "plain") if force else _fallback(messages, current_state)

    rebuild = bool(current_state and int(current_state["rotations_since_rebuild"]) >= 3)
    summary_messages = (
        [item for item in messages if int(item["id"]) < tail_start]
        if rebuild
        else incremental_messages
    )
    if rebuild and _messages_tokens(summary_messages) > _MAX_REBUILD_TOKENS:
        _LOG.warning("Context projection rebuild skipped: input exceeds token limit")
        return _fallback(messages, current_state)

    proposed_covered = int(summary_messages[-1]["id"])
    request = SummaryRequest(
        previous_capsule=None if rebuild else current_capsule,
        messages=summary_messages,
        proposed_covered_through_message_id=proposed_covered,
        rebuild=rebuild,
        # A manually revised capsule is a separate source of context. Pass it even
        # during rebuilds, which otherwise reread only the original chat messages.
        manual_revision=(
            current_state.get("manual_revision") or (
                current_capsule if current_state.get("manually_edited") else None
            )
        ) if current_state else None,
    )
    mode: Literal["incremental", "rebuild"] = "rebuild" if rebuild else "incremental"
    try:
        async with asyncio.timeout(_SUMMARY_TIMEOUT_SECONDS):
            raw_candidate = await summarize(request)
        parsed_candidate = json.loads(raw_candidate)
        validated_capsule = _valid_capsule(
            parsed_candidate,
            messages_by_id,
            conversation_id,
            proposed_covered,
        )
        if validated_capsule is None:
            raise ValueError("invalid capsule")
    except Exception as error:
        _LOG.warning("Context projection %s failed: %s", mode, type(error).__name__)
        return _fallback(messages, current_state)

    next_state = {
        "version": 1,
        "capsule": validated_capsule,
        "covered_through_message_id": proposed_covered,
        "rotations_since_rebuild": 0
        if rebuild
        else (int(current_state["rotations_since_rebuild"]) + 1 if current_state else 1),
        "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    if request.manual_revision is not None:
        next_state["manual_revision"] = request.manual_revision
        next_state["manually_edited"] = True
    return ProjectionResult(validated_capsule, tail, next_state, mode)
