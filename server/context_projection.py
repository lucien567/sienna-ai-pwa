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

from server.visual_works import project_works
from server.model_calls import model_timeout
from server.message_sources import is_user_originated_sender
from server.summary_settings import DEFAULT_SUMMARY_SETTINGS, normalize_summary_settings


_LOG = logging.getLogger(__name__)
_AUDIT_LOG = logging.getLogger("uvicorn.error.context_projection")
_ALLOWED_KINDS = {"active", "open", "decision", "correction"}
_MAX_CAPSULE_TOKENS = 2_000
_MESSAGE_OVERHEAD = 8
_SUMMARY_TIMEOUT_SECONDS = 180


@dataclass(frozen=True)
class SummaryRequest:
    previous_capsule: dict[str, object] | None
    messages: list[dict[str, object]]
    proposed_covered_through_message_id: int
    rebuild: bool
    manual_revision: dict[str, object] | None = None
    target_tokens: int = 3_000
    length_budget: int | None = None
    compacting: bool = False
    capacity_budget: int | None = None

    @property
    def output_budget(self) -> int:
        return self.length_budget if self.length_budget is not None else int(DEFAULT_SUMMARY_SETTINGS["output_safety_tokens"])


@dataclass(frozen=True)
class ProjectionResult:
    capsule: dict[str, object] | None
    tail: list[dict[str, object]]
    state_to_persist: dict[str, object] | None
    mode: Literal["plain", "incremental", "rebuild", "fallback"]
    summary_status: str = "not_needed"
    summary_detail: str = ""
    history_notice: str = ""
    covered_through_message_id: int | None = None
    loaded_summary_range: tuple[int, int] | None = None
    compaction_events: tuple[dict, ...] = ()


class SummaryProblem(Exception):
    def __init__(self, status: str, detail: str, *, reason: str = ""):
        super().__init__(detail)
        self.status = status
        self.reason = reason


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
    return estimate_text_tokens(project_works(str(item.get("text") or ""), item.get("id"))) + _MESSAGE_OVERHEAD


def _messages_tokens(items: list[dict[str, object]]) -> int:
    return sum(_message_tokens(item) for item in items)


def _capsule_tokens(value: dict[str, object]) -> int:
    return estimate_text_tokens(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def summary_working_tokens(uncovered: list[dict[str, object]]) -> int:
    """Count only uncovered raw history for the trigger and progress ring."""
    return _messages_tokens(uncovered)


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
    *,
    previous_capsule: dict[str, object] | None = None,
    safety_tokens: int | None = None,
) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None
    if isinstance(value.get("text"), str):
        # Free text has no 12-item schema. Keep a broad safety ceiling rather
        # than treating the requested target length as a strict rejection limit.
        raw = value["text"]
        ceiling = safety_tokens if safety_tokens is not None else max(12_000, target_tokens * 4)
        if previous_capsule is not None:
            ceiling = max(ceiling, _capsule_tokens(previous_capsule))
        if not raw.strip() or _capsule_tokens(value) > ceiling:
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
    if _capsule_tokens(value) > (safety_tokens if safety_tokens is not None else _MAX_CAPSULE_TOKENS):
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
    if isinstance(value, dict) and value.get("version") == 3:
        segments = valid_summary_segments(list(messages_by_id.values()), value)
        if not segments or len(segments) != len(value.get("segments", [])):
            return None
        return summary_state(segments, updated_at=value.get("updated_at"), pending=value.get("pending_through_message_id"))
    if not isinstance(value, dict) or value.get("version") not in (1, 2):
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


def summary_segment(start: int, end: int, capsule: dict, *, manual_revision=None) -> dict:
    segment = {"start_message_id": start, "end_message_id": end, "capsule": capsule,
               "estimated_tokens": estimate_text_tokens(capsule_as_text(capsule))}
    if manual_revision is not None:
        segment["manual_revision"] = manual_revision
    return segment


def joined_capsule(segments: list[dict]) -> dict | None:
    if not segments:
        return None
    if len(segments) == 1:
        return segments[0]["capsule"]
    return {"text": "\n\n".join(capsule_as_text(segment["capsule"]) for segment in segments)}


def encode_summary_state(state: dict) -> str:
    persisted = {key: value for key, value in state.items() if key != "capsule"} if state.get("version") == 3 else state
    return json.dumps(persisted, ensure_ascii=False, separators=(",", ":"))


def summary_state(segments: list[dict], *, updated_at=None, pending=None) -> dict:
    state = {"version": 3, "segments": segments, "capsule": joined_capsule(segments),
             "covered_through_message_id": segments[-1]["end_message_id"],
             "updated_at": updated_at or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
             "manually_edited": any("manual_revision" in segment for segment in segments)}
    if type(pending) is int and pending > state["covered_through_message_id"]:
        state["pending_through_message_id"] = pending
    return state


def valid_summary_segments(messages: list[dict], state: dict | None) -> list[dict]:
    """Return the contiguous valid prefix, including a legacy capsule as one segment."""
    if not messages or not isinstance(state, dict):
        return []
    indexed = {row["id"]: row for row in messages}
    conversation_id = str(messages[-1]["conversation_id"])
    if state.get("version") != 3:
        valid = _valid_state(state, indexed, conversation_id, messages[-1]["id"])
        if not valid or not capsule_as_text(valid["capsule"]):
            return []
        revision = valid.get("manual_revision") or (valid["capsule"] if valid.get("manually_edited") else None)
        return [summary_segment(messages[0]["id"], valid["covered_through_message_id"], valid["capsule"], manual_revision=revision)]
    if not isinstance(state.get("updated_at"), str) or not isinstance(state.get("segments"), list):
        return []
    positions = {row["id"]: index for index, row in enumerate(messages)}
    valid = []
    next_position = 0
    for segment in state["segments"]:
        if not isinstance(segment, dict) or next_position >= len(messages):
            break
        start, end = segment.get("start_message_id"), segment.get("end_message_id")
        if (type(start) is not int or type(end) is not int or start != messages[next_position]["id"]
                or end not in positions or positions[end] < next_position or end >= messages[-1]["id"]):
            break
        capsule = _valid_capsule(segment.get("capsule"), indexed, conversation_id, end, safety_tokens=400_000)
        revision = segment.get("manual_revision")
        if not capsule or not capsule_as_text(capsule) or (revision is not None and not _valid_capsule(
                revision, indexed, conversation_id, end, safety_tokens=400_000)):
            break
        valid.append(summary_segment(start, end, capsule, manual_revision=revision))
        next_position = positions[end] + 1
    return valid


def retained_summary_state(messages: list[dict], state: dict | None) -> dict | None:
    """Invalidate only the suffix affected by a history truncation."""
    segments = valid_summary_segments(messages, state)
    if not segments:
        return None
    if state.get("version") != 3:
        return state
    pending = state.get("pending_through_message_id")
    if len(segments) == len(state["segments"]) and (type(pending) is not int or pending < messages[-1]["id"]):
        return state
    return summary_state(segments)


def conversation_units(messages: list[dict[str, object]]) -> list[list[dict[str, object]]]:
    positions = {item["id"]: index for index, item in enumerate(messages)}
    blocked_through = [0] * len(messages)
    for index, item in enumerate(messages):
        if item.get("has_later_reply"):
            # The reply is beyond this projection, so retain the rest of the visible turn.
            blocked_through[index] = len(messages) - 1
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


def _tail_length(units: list[list[dict[str, object]]], budget: int) -> int:
    length = 0
    total = 0
    for unit in reversed(units):
        length += len(unit)
        total += _messages_tokens(unit)
        if total >= budget:
            break
    return length


def fallback_context(
    messages: list[dict[str, object]],
    valid_state: dict[str, object] | None,
    status: str = "not_needed",
    detail: str = "",
    *, settings: dict | None = None,
    state_to_persist: dict | None = None,
    compaction_events: tuple[dict, ...] = (),
) -> ProjectionResult:
    options = normalize_summary_settings(settings)
    segments = valid_summary_segments(messages, valid_state)
    covered = segments[-1]["end_message_id"] if segments else 0
    uncovered = [item for item in messages if int(item["id"]) > covered]
    # The two budgets govern history only. Keep whole recent turns and whole
    # summary fragments; report any gap without advancing persisted coverage.
    raw_budget = max(options["trigger_tokens"], options["recent_tokens"])
    tail = []
    total = 0
    for unit in reversed(conversation_units(uncovered)):
        size = _messages_tokens(unit)
        if total + size > raw_budget:
            break
        tail = unit + tail
        total += size
    if uncovered and not tail:
        raise SummaryProblem("input_budget", "最新完整对话轮次超过历史上下文预算，请调整摘要设置或缩短消息。")
    selected = []
    for segment in reversed(segments):
        proposed = [segment, *selected]
        if estimate_text_tokens(capsule_as_text(joined_capsule(proposed))) > options["capacity_tokens"]:
            break
        selected = proposed
    notice = ""
    if len(tail) < len(uncovered) or len(selected) < len(segments):
        notice = "本轮历史超过摘要或原文容量预算，较早的部分历史未加载；原始聊天及已保存摘要仍保留。"
        detail = "\n".join(filter(None, (detail, notice)))
    if compaction_events or notice:
        _AUDIT_LOG.info("Summary injection %s", json.dumps({
            "conversation_id": messages[-1]["conversation_id"] if messages else None,
            "message_id": messages[-1]["id"] if messages else None,
            "stored_tokens": estimate_text_tokens(capsule_as_text(joined_capsule(segments))),
            "loaded_tokens": estimate_text_tokens(capsule_as_text(joined_capsule(selected))),
            "loaded_range": [selected[0]["start_message_id"], selected[-1]["end_message_id"]] if selected else None,
            "stored_segments": len(segments), "loaded_segments": len(selected),
        }, ensure_ascii=False))
    return ProjectionResult(joined_capsule(selected), tail, state_to_persist, "fallback", status, detail,
                            notice, covered or None,
                            (selected[0]["start_message_id"], selected[-1]["end_message_id"]) if selected else None, compaction_events)


def background_context(
    messages: list[dict[str, object]], stored_state: dict[str, object] | None,
    *, settings: dict[str, object] | None = None,
) -> ProjectionResult:
    """Reuse a valid capsule and the configured recent dialogue window without compression."""
    state = validated_summary_state(messages, stored_state)
    covered = state["covered_through_message_id"] if state else 0
    tail = [row for row in messages if row["id"] > covered]
    capsule = state["capsule"] if state else None
    loaded_range = (messages[0]["id"], covered) if capsule and messages else None
    budget = int(normalize_summary_settings(settings)["recent_tokens"])
    if _messages_tokens(tail) <= budget:
        return ProjectionResult(capsule, tail, None, "fallback", loaded_summary_range=loaded_range)
    length = _tail_length(conversation_units(tail), budget)
    if length >= len(tail):
        return ProjectionResult(capsule, tail, None, "fallback", loaded_summary_range=loaded_range)
    return ProjectionResult(capsule, tail[-length:], None, "fallback", "not_needed",
                            "本轮未加载较早的未摘要原文；可见原文为当前会话的近期部分。",
                            loaded_summary_range=loaded_range)


async def generate_summary(
    request: SummaryRequest,
    summarize: Callable[[SummaryRequest], Awaitable[str]],
    messages_by_id: dict[int, dict[str, object]],
    conversation_id: str,
) -> dict[str, object]:
    try:
        async with model_timeout(seconds=_SUMMARY_TIMEOUT_SECONDS):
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
        if isinstance(candidate, dict) and _capsule_tokens(candidate) > request.output_budget:
            raise SummaryProblem(
                "validation_failed", "摘要超过长度预算", reason="output_budget",
            )
        checked = _valid_capsule(
            candidate, messages_by_id, conversation_id,
            request.proposed_covered_through_message_id, safety_tokens=request.output_budget,
        )
    except (ValueError, TypeError) as error:
        raise SummaryProblem("validation_failed", "摘要内容校验失败：返回格式无效") from error
    if checked is None:
        raise SummaryProblem("validation_failed", "摘要内容校验失败：内容、长度或消息引用无效")
    if not capsule_as_text(checked):
        raise SummaryProblem("validation_failed", "摘要内容校验失败：模型返回了空内容")
    return checked


async def project_context(
    messages: list[dict[str, object]],
    stored_state: dict[str, object] | None,
    summarize: Callable[[SummaryRequest], Awaitable[str]],
    *,
    force: bool = False,
    settings: dict[str, object] | None = None,
    checkpoint: Callable[[dict], None] | None = None,
    additional_prompt: str = "",
    input_scale: float = 1.0,
) -> ProjectionResult:
    from server.codex_chat import plan_summary_chunks, summary_prompt_fits

    if not messages:
        return ProjectionResult(None, [], None, "plain")
    options = normalize_summary_settings(settings)
    conversation_id = str(messages[-1]["conversation_id"])
    indexed = {int(row["id"]): row for row in messages}
    units = conversation_units(messages)
    boundaries = {unit[-1]["id"] for unit in units}
    segments = valid_summary_segments(messages, stored_state)
    # A newly linked late reply may invalidate a previously safe turn boundary.
    safe_segments = []
    for segment in segments:
        if segment["end_message_id"] not in boundaries:
            break
        safe_segments.append(segment)
    repair_needed = len(safe_segments) != len(segments)
    current_state = summary_state(segments, updated_at=(stored_state or {}).get("updated_at"),
                                  pending=(stored_state or {}).get("pending_through_message_id")) if segments else None
    saved_state = None
    compaction_events = []
    target = options["target_tokens"]
    capacity = options["capacity_tokens"]
    safety = options["output_safety_tokens"]

    def persist(new_segments, pending=None):
        nonlocal segments, current_state, saved_state
        next_state = summary_state(new_segments, pending=pending)
        if checkpoint is not None:
            checkpoint(next_state)
        segments, current_state, saved_state = new_segments, next_state, next_state

    def request_for(rows, *, compacting=False, previous=None, revision=None, desired=None, end=None):
        return SummaryRequest(previous, rows, rows[-1]["id"] if rows else end, False,
                              manual_revision=revision, target_tokens=target if desired is None else desired,
                              length_budget=safety, compacting=compacting)

    async def compact(pending):
        # At most three distinct, expanding prefixes. Preserve useful partial
        # progress, but only report success when the entire summary fits.
        attempted_through = 0
        original_segments = list(segments)
        for attempt in range(3):
            total = estimate_text_tokens(capsule_as_text(joined_capsule(segments)))
            if total <= capacity:
                return
            selected = []
            request = None
            outside_tokens = 0
            for count in range(1, len(segments) + 1):
                prefix = segments[:count]
                if prefix[-1]["end_message_id"] <= attempted_through:
                    continue
                # Rescue from the original evidence, not a summary of the
                # previous attempt's already shortened text.
                evidence_prefix = [part for part in original_segments
                                   if part["end_message_id"] <= prefix[-1]["end_message_id"]]
                text = joined_capsule(evidence_prefix)
                size = estimate_text_tokens(capsule_as_text(text))
                suffix = segments[count:]
                outside = estimate_text_tokens(capsule_as_text(joined_capsule(suffix)))
                # A separator costs at most one estimated token. Reserve it
                # instead of assuming per-fragment token counts are additive.
                available = capacity - outside - bool(suffix)
                desired = min(target, max(1, available * 9 // 10), max(1, size // 2))
                if available < min(target, max(1, capacity // 4)):
                    # Avoid demanding a near-empty note merely to hit capacity.
                    # A bounded partial step may make a larger prefix fit next.
                    desired = min(target, max(1, size // 2))
                revision = joined_capsule([{"capsule": part["manual_revision"]}
                                          for part in evidence_prefix if "manual_revision" in part])
                candidate = SummaryRequest(text, [], prefix[-1]["end_message_id"], False,
                    manual_revision=revision, target_tokens=desired, length_budget=safety,
                    compacting=True, capacity_budget=max(0, available))
                if not summary_prompt_fits(candidate, options, additional_prompt, input_scale):
                    break
                selected, request, outside_tokens = prefix, candidate, outside
                if available >= target and size >= 2 * desired:
                    break
            if not selected:
                raise SummaryProblem("validation_failed", "本次已停止重复整理，无法在单次输入预算内扩大范围；已保留摘要及整理成果")
            attempted_through = selected[-1]["end_message_id"]
            event = {"conversation_id": conversation_id, "attempt": attempt + 1, "before_tokens": total,
                     "selected_range": [selected[0]["start_message_id"], attempted_through],
                     "outside_tokens": outside_tokens, "capacity_tokens": capacity,
                     "replacement_budget": request.capacity_budget, "target_tokens": request.target_tokens,
                     "after_tokens": total, "outcome": "failed"}
            try:
                result = await generate_summary(request, summarize, indexed, conversation_id)
                replacement = summary_segment(selected[0]["start_message_id"], attempted_through,
                                              result, manual_revision=request.manual_revision)
                proposed = [replacement, *segments[len(selected):]]
                after = estimate_text_tokens(capsule_as_text(joined_capsule(proposed)))
                event["result_tokens"] = replacement["estimated_tokens"]
                if after < total:
                    persist(proposed, pending)
                    event["after_tokens"] = after
                    event["outcome"] = "converged" if after <= capacity else "partial"
                else:
                    event["outcome"] = "not_shorter"
            except SummaryProblem as error:
                event["error"] = str(error)
                # Only an overlong output can benefit from a larger evidence
                # range; do not retry transport, evidence or persistence errors.
                if error.reason != "output_budget":
                    raise
            finally:
                compaction_events.append(event)
                _AUDIT_LOG.info("Summary compaction %s", json.dumps(event, ensure_ascii=False))
            if event["outcome"] == "converged":
                return
        raise SummaryProblem("validation_failed", "本次整理未完全达到累计容量，已达到有限补救次数；已保留原始聊天、摘要及成功整理成果")

    try:
        # Migrate lazily without a model call, including human-edited legacy text.
        if segments and (stored_state.get("version") != 3 or len(segments) != len(stored_state.get("segments", []))):
            persist(segments, current_state.get("pending_through_message_id"))
        covered = segments[-1]["end_message_id"] if segments else 0
        uncovered = [row for row in messages if row["id"] > covered]
        enabled = force or options["enabled"]
        pending = (current_state or {}).get("pending_through_message_id")
        if not enabled:
            result = fallback_context(messages, current_state, "disabled", settings=options, state_to_persist=saved_state, compaction_events=tuple(compaction_events))
            return ProjectionResult(result.capsule, result.tail, saved_state, "fallback" if result.history_notice else "plain",
                                    "disabled", result.summary_detail, result.history_notice, result.covered_through_message_id, result.loaded_summary_range, result.compaction_events)
        if not repair_needed and estimate_text_tokens(capsule_as_text(joined_capsule(segments))) > capacity:
            await compact(pending)
        if not (force or pending or summary_working_tokens(uncovered) >= options["trigger_tokens"]):
            result = fallback_context(messages, current_state, settings=options, state_to_persist=saved_state, compaction_events=tuple(compaction_events))
            return ProjectionResult(result.capsule, result.tail, saved_state, "incremental" if saved_state else "plain",
                                    "generated" if saved_state else "not_needed", result.summary_detail,
                                    result.history_notice, result.covered_through_message_id, result.loaded_summary_range, result.compaction_events)
        tail = messages[-_tail_length(units, options["recent_tokens"]):]
        if repair_needed:
            segments = safe_segments
            covered = segments[-1]["end_message_id"] if segments else 0
            uncovered = [row for row in messages if row["id"] > covered]
        evidence = [row for row in uncovered if row["id"] < tail[0]["id"]]
        if not evidence:
            return fallback_context(messages, current_state, settings=options, state_to_persist=saved_state, compaction_events=tuple(compaction_events))
        pending = evidence[-1]["id"]
        chunks = plan_summary_chunks(evidence, options, additional_prompt, input_scale)
        for chunk in chunks:
            request = request_for(chunk)
            result = await generate_summary(request, summarize, {row["id"]: row for row in chunk}, conversation_id)
            segment = summary_segment(chunk[0]["id"], chunk[-1]["id"], result)
            remaining = pending if chunk[-1]["id"] < pending else None
            persist([*segments, segment], remaining)
            await compact(remaining)
    except SummaryProblem as error:
        _LOG.warning("Context projection failed: %s", error.status)
        return fallback_context(messages, current_state, error.status, str(error), settings=options,
                                state_to_persist=saved_state, compaction_events=tuple(compaction_events))
    result = fallback_context(messages, current_state, settings=options, state_to_persist=saved_state, compaction_events=tuple(compaction_events))
    return ProjectionResult(result.capsule, result.tail, saved_state, "incremental" if saved_state else "plain",
                            "generated" if saved_state else "not_needed", result.summary_detail,
                            result.history_notice, result.covered_through_message_id, result.loaded_summary_range, result.compaction_events)
