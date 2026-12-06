"""Bounded conversation projection for FastAPI-backed chat turns."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

from server.xinchao_bridge import is_user_originated_sender
from server.summary_settings import DEFAULT_SUMMARY_SETTINGS, normalize_summary_settings


_LOG = logging.getLogger(__name__)
_ALLOWED_KINDS = {"active", "open", "decision", "correction"}
_ROTATION_TOKENS = 40_000
_TAIL_TOKENS = 12_000
_FALLBACK_TOKENS = 24_000
_MAX_CAPSULE_TOKENS = 2_000
_MAX_REBUILD_TOKENS = 200_000
_MESSAGE_OVERHEAD = 8
_SUMMARY_TIMEOUT_SECONDS = 180


@dataclass(frozen=True)
class SummaryRequest:
    previous_capsule: dict[str, object] | None
    messages: list[dict[str, object]]
    proposed_covered_through_message_id: int
    rebuild: bool
    manual_revision: dict[str, object] | None = None
    target_tokens: int = 2_000
    append_only: bool = False
    length_budget: int | None = None


@dataclass(frozen=True)
class ProjectionResult:
    capsule: dict[str, object] | None
    tail: list[dict[str, object]]
    state_to_persist: dict[str, object] | None
    mode: Literal["plain", "incremental", "rebuild", "fallback"]
    summary_status: str = "not_needed"
    summary_detail: str = ""


class SummaryProblem(Exception):
    def __init__(self, status: str, detail: str):
        super().__init__(detail)
        self.status = status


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


def capsule_as_text(value: dict[str, object] | None) -> str:
    """Render either the legacy structured capsule or a new free-text summary."""
    if not value:
        return ""
    if isinstance(value.get("text"), str):
        return str(value["text"]).strip()
    blocks = [
        str(item.get("text") or "").strip()
        for item in value.get("items", [])
        if isinstance(item, dict)
    ]
    bridge = str(value.get("bridge") or "").strip()
    if bridge:
        blocks.append("接续说明：" + bridge)
    return "\n\n".join(block for block in blocks if block)


def _valid_capsule(
    value: object,
    messages_by_id: dict[int, dict[str, object]],
    conversation_id: str,
    covered_through: int,
    target_tokens: int = 2_000,
) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None
    if isinstance(value.get("text"), str):
        # Free text has no 12-item schema. Keep a broad safety ceiling rather
        # than treating the requested target length as a strict rejection limit.
        raw = value["text"]
        if not raw.strip() or _capsule_tokens(value) > max(12_000, target_tokens * 4):
            return None
        if set(value) != {"text"}:
            return None
        # Optional inline evidence markers can cite either participant. They
        # must refer to real messages from this conversation and covered span.
        for marker in re.findall(r"【消息#(\d+)】", raw):
            source = messages_by_id.get(int(marker))
            if (source is None or source.get("conversation_id") != conversation_id
                    or int(source["id"]) > covered_through):
                return None
        return value
    if _capsule_tokens(value) > _MAX_CAPSULE_TOKENS:
        return None
    items = value.get("items")
    bridge = value.get("bridge")
    if not isinstance(items, list) or not isinstance(bridge, str):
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
    if not isinstance(value, dict) or value.get("version") not in {1, 2}:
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
    validated = _valid_capsule(value.get("capsule"), messages_by_id, conversation_id, covered, target_tokens=8_000)
    if validated is None or (value["version"] == 2) != ("text" in validated):
        return None
    manual_revision = value.get("manual_revision")
    if manual_revision is not None and _valid_capsule(
        manual_revision, messages_by_id, conversation_id, covered, target_tokens=8_000,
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


def conversation_units(messages: list[dict[str, object]]) -> list[list[dict[str, object]]]:
    positions = {item["id"]: index for index, item in enumerate(messages)}
    blocked_through = [0] * len(messages)
    for index, item in enumerate(messages):
        source = positions.get(item.get("reply_to_message_id"))
        if source is not None and source < index:
            blocked_through[source] = max(blocked_through[source], index)
    units = []
    start = 0
    linked_through = 0
    has_reply = False
    for index, item in enumerate(messages):
        # Consecutive user messages may form one request. Do not cut between
        # them before a reply, or inside an explicitly linked late reply.
        if index > start and index > linked_through and has_reply and item.get("role") == "user":
            units.append(messages[start:index])
            start = index
            has_reply = False
        if item.get("role") == "assistant":
            has_reply = True
        linked_through = max(linked_through, blocked_through[index])
    if messages:
        units.append(messages[start:])
    return units


def _select_tail(messages: list[dict[str, object]], budget: int) -> list[dict[str, object]]:
    start = len(messages)
    total = 0
    for unit in reversed(conversation_units(messages)):
        start -= len(unit)
        total += _messages_tokens(unit)
        if total >= budget:
            break
    return messages[start:]


def fallback_context(
    messages: list[dict[str, object]],
    valid_state: dict[str, object] | None,
    status: str = "not_needed",
    detail: str = "",
) -> ProjectionResult:
    if valid_state is None:
        return ProjectionResult(None, messages, None, "fallback", status, detail)
    covered = int(valid_state["covered_through_message_id"])
    uncovered = [item for item in messages if int(item["id"]) > covered]
    return ProjectionResult(
        valid_state["capsule"],
        # On summary failure, keep every uncovered message: silently dropping the
        # middle would make an uncompressed discussion inaccessible this turn.
        uncovered,
        None,
        "fallback",
        status,
        detail,
    )


async def generate_summary(
    request: SummaryRequest,
    summarize: Callable[[SummaryRequest], Awaitable[str]],
    messages_by_id: dict[int, dict[str, object]],
    conversation_id: str,
) -> dict[str, object]:
    try:
        async with asyncio.timeout(_SUMMARY_TIMEOUT_SECONDS):
            raw = await summarize(request)
    except SummaryProblem:
        raise
    except TimeoutError as error:
        raise SummaryProblem("model_failed", "摘要模型调用失败：请求超时") from error
    except Exception as error:
        _LOG.warning("Summary model call failed: %s", type(error).__name__)
        raise SummaryProblem("model_failed", "摘要模型调用失败，请检查摘要模型和连接设置") from error

    if not isinstance(raw, str) or not raw.strip():
        raise SummaryProblem("validation_failed", "摘要内容校验失败：模型返回了空内容")
    try:
        candidate = json.loads(raw) if raw.lstrip().startswith("{") else {"text": raw.strip()}
        checked = _valid_capsule(
            candidate, messages_by_id, conversation_id,
            request.proposed_covered_through_message_id, target_tokens=request.target_tokens,
        )
    except (ValueError, TypeError) as error:
        raise SummaryProblem("validation_failed", "摘要内容校验失败：返回格式无效") from error
    if checked is None:
        raise SummaryProblem("validation_failed", "摘要内容校验失败：内容、长度或消息引用无效")
    return checked


async def project_context(
    messages: list[dict[str, object]],
    stored_state: dict[str, object] | None,
    summarize: Callable[[SummaryRequest], Awaitable[str]],
    *,
    force: bool = False,
    settings: dict[str, object] | None = None,
) -> ProjectionResult:
    if not messages:
        return ProjectionResult(None, [], None, "plain")
    options = normalize_summary_settings(settings)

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
    if not force and not options["enabled"]:
        return ProjectionResult(current_capsule, uncovered, None, "plain", "disabled")
    if not force and working_tokens < options["trigger_tokens"]:
        return ProjectionResult(current_capsule, uncovered, None, "plain")

    # Inspect links in the complete history, including replies to older,
    # already covered messages, before choosing a new boundary.
    tail = _select_tail(messages, int(options["recent_tokens"]))
    tail_start = int(tail[0]["id"])
    incremental_messages = [item for item in uncovered if int(item["id"]) < tail_start]
    if not incremental_messages:
        return ProjectionResult(current_capsule, uncovered, None, "plain") if force else fallback_context(messages, current_state)

    target = int(options["target_tokens"])
    # The target is a soft writing goal. The larger budget determines when
    # an append must be consolidated; never slice a generated summary.
    merge_budget = target * 3 // 2
    proposed_covered = int(incremental_messages[-1]["id"])
    rotations = int(current_state["rotations_since_rebuild"]) if current_state else 0
    manual_revision = (
        current_state.get("manual_revision") or (
            current_capsule if current_state.get("manually_edited") else None
        )
    ) if current_state else None
    raw_prefix = [item for item in messages if int(item["id"]) < tail_start]
    # Older structured capsules retain their original compatibility path.
    # Free-text capsules use append/consolidate without a schema migration.
    free_text_base = bool(current_capsule and isinstance(current_capsule.get("text"), str))
    boundary_safe = not covered or any(
        int(unit[-1]["id"]) == covered for unit in conversation_units(messages)
    )
    can_rebuild = _messages_tokens(raw_prefix) <= _MAX_REBUILD_TOKENS

    def make_request(*, rebuild: bool = False, append_only: bool = False,
                     desired: int = target, budget: int = merge_budget) -> SummaryRequest:
        return SummaryRequest(
            previous_capsule=None if rebuild else current_capsule,
            messages=raw_prefix if rebuild else incremental_messages,
            proposed_covered_through_message_id=proposed_covered,
            rebuild=rebuild,
            manual_revision=manual_revision,
            target_tokens=desired,
            append_only=append_only,
            length_budget=budget,
        )

    rebuild = False
    try:
        validated_capsule = None
        if free_text_base and boundary_safe:
            # Reserve room for later appends, rather than asking for another
            # full-size summary on each rotation. Keep the existing text exact.
            base_tokens = _capsule_tokens(current_capsule)
            room = merge_budget - base_tokens - 4
            if room >= 500:
                delta = await generate_summary(
                    make_request(append_only=True, desired=min(room, max(500, target // 2)), budget=room),
                    summarize, messages_by_id, conversation_id,
                )
                if isinstance(delta.get("text"), str):
                    combined = {"text": current_capsule["text"] + "\n\n" + delta["text"]}
                    if _capsule_tokens(combined) <= merge_budget:
                        validated_capsule = combined

        if validated_capsule is None:
            # Revisit original evidence on a consolidation, rather than after
            # an arbitrary number of small append operations. Repair an old
            # split boundary from raw evidence when the rebuild budget allows.
            rebuild = bool(current_state and can_rebuild and (
                rotations >= 3 or (free_text_base and not boundary_safe)
            ))
            validated_capsule = await generate_summary(
                make_request(rebuild=rebuild), summarize, messages_by_id, conversation_id,
            )
            if "text" in validated_capsule and _capsule_tokens(validated_capsule) > merge_budget:
                raise SummaryProblem(
                    "validation_failed", "摘要整理后仍超过合并预算，已保留原摘要和未压缩原文",
                )
    except SummaryProblem as error:
        _LOG.warning("Context projection %s failed: %s",
                     "rebuild" if rebuild else "incremental", error.status)
        return fallback_context(messages, current_state, error.status, str(error))

    mode: Literal["incremental", "rebuild"] = "rebuild" if rebuild else "incremental"
    next_state = {
        "version": 2 if "text" in validated_capsule else 1,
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
    return ProjectionResult(validated_capsule, tail, next_state, mode, "generated")
