"""Validated explicit long-term memory writes from canonical chat history."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Awaitable, Callable

from server.storage import ChatStorage
from server.personality_review import draft_i_proposal, publish_i_candidate


_LOG = logging.getLogger(__name__)
_SUPPRESS = re.compile(
    r"(?:这个|这段|刚才(?:这些|那些|那段)?|今天|昨(?:天|晚)|前面(?:聊的)?(?:这个|这段|那个)?)?"
    r".{0,8}(?:别记|不要记|不用记|别放进(?:长期)?记忆)"
)
_REMEMBER = re.compile(
    r"(?:"
    r"(?:这个|这段|刚才(?:这些|那些|那段)?|今天(?:这些|这段)?|昨(?:天|晚)(?:这些|这段)?|前面(?:聊的)?(?:这个|这段|那个)?).{0,12}(?:记住|记一下|记下来|别忘)"
    r"|(?:记住|记一下|记下来|别忘).{0,12}(?:这个|这段|刚才(?:这些|那些|那段)?|今天(?:这些|这段)?|昨(?:天|晚)(?:这些|这段)?|前面(?:聊的)?(?:这个|这段|那个)?|[：:])"
    r"|(?:请|帮我)?记住这个(?:[：:,，]|\s)"
    r"|(?:请|帮我)记住(?:我们|我)(?=.{1,40})"
    r"|(?:把|将)?(?:这段|这些|刚才|前面|我们(?:这段)?对话).{0,12}(?:写|存|放)(?:进|到|入)(?:去|来|里面)?"
    r"|(?:写|存|放)(?:进|到|入)?\s*(?:OB|[Oo]mbre\s*Brain|长期记忆|记忆里|我们家)"
    r")"
)
_POLICY_DISCUSSION = re.compile(
    r"memory\s*write|policy_version|source_message_ids|记忆书写原则|记忆写入策略",
    re.IGNORECASE,
)
_SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")

MemoryPlanWriter = Callable[
    [str, dict[str, object], dict[str, object]],
    Awaitable[dict[str, object]],
]
WriterRouteSelector = Callable[[dict[str, object]], dict[str, object]]
WriterRouteApproval = Callable[[dict[str, object]], bool]


@dataclass(frozen=True)
class MemoryWriteResult:
    status: str
    reason: str = ""
    receipt: dict[str, object] | None = None


class MemoryPlanError(ValueError):
    pass


class MemoryDeliveryError(RuntimeError):
    """A safe, classified OB delivery failure without provider payloads."""

    def __init__(
        self,
        error_type: str,
        stage: str,
        *,
        outcome_uncertain: bool,
        diagnostic_id: str = "",
    ) -> None:
        self.error_type = error_type
        self.stage = stage
        self.outcome_uncertain = outcome_uncertain
        self.diagnostic_id = diagnostic_id or uuid.uuid4().hex[:12]
        super().__init__(
            f"OB write {error_type} "
            f"(stage={stage}, diagnostic_id={self.diagnostic_id})"
        )

    @property
    def attempt_status(self) -> str:
        return {
            "timeout": "write_timeout",
            "mcp_tool_error": "mcp_error",
            "receipt_parse_error": "invalid_receipt",
            "invalid_receipt": "invalid_receipt",
            "partial_receipt": "partial_write",
        }.get(self.error_type, "write_failed")


def _classified_delivery_error(error: Exception) -> MemoryDeliveryError:
    if isinstance(error, MemoryDeliveryError):
        return error
    if isinstance(error, TimeoutError):
        return MemoryDeliveryError(
            "timeout",
            "write_call",
            outcome_uncertain=True,
        )
    return MemoryDeliveryError(
        "tool_invocation_failed",
        "write_call",
        outcome_uncertain=True,
    )


def memory_plan_prompt(evidence: dict[str, object]) -> str:
    if evidence.get("native_gate_only"):
        instruction = (
            "Apply the Memory Write Policy only to decide whether this canonical "
            "conversation window is worth handing to OB's native grow. Do not "
            "extract, paraphrase, or draft memory items. You may separately include "
            "one evidence-bound Lucien self-recognition as i_candidate, or null. "
            "Never include supersedes. Return one JSON object "
            "with decision (remember, skip, need_more_history, or "
            "needs_confirmation) and a short reason.\n\n"
        )
    else:
        instruction = (
            "Apply the Memory Write Policy to this canonical SQLite evidence. "
            "Return exactly one JSON object and no Markdown.\n\n"
        )
    return (
        instruction + "<evidence>\n"
        + json.dumps(evidence, ensure_ascii=False, separators=(",", ":"))
        + "\n</evidence>"
    )


def parse_memory_plan(text: str) -> dict[str, object]:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
    try:
        result = json.loads(text)
    except json.JSONDecodeError as error:
        raise MemoryPlanError("memory writer returned invalid JSON") from error
    if not isinstance(result, dict):
        raise MemoryPlanError("memory writer returned non-object JSON")
    return result


def memory_intent(text: str) -> str:
    compact = " ".join(text.strip().split())
    if _SUPPRESS.search(compact):
        return "suppress"
    return "remember" if _REMEMBER.search(compact) else ""


def _autonomous_window(messages: list[dict[str, object]], reviewed_through: int) -> list[dict[str, object]]:
    floor = max(
        [reviewed_through] + [
            int(item["id"]) for item in messages
            if item["role"] == "user"
            and memory_intent(str(item.get("text") or "")) == "suppress"
        ]
    )
    return [item for item in messages if int(item["id"]) > floor]


class MemoryWriteCoordinator:
    """Validated explicit memory writes with durable idempotency."""

    def __init__(
        self,
        storage: ChatStorage,
        memory,
        writer: MemoryPlanWriter,
        route_selector: WriterRouteSelector | None = None,
        route_approved: WriterRouteApproval | None = None,
        policy_path: Path | None = None,
        debounce_seconds: float = 1.0,
        autonomous_delay_seconds: float = 25.0,
        autonomous_enabled: bool = True,
        native_grow_enabled: bool = False,
        upstream_native: bool = False,
        personality_review_dir: Path | None = None,
    ) -> None:
        self.storage = storage
        self.memory = memory
        self.writer = writer
        self.route_selector = route_selector or (lambda _chat_route: {
            "provider_id": "codex", "profile_id": "", "model": "",
            "destination_fingerprint": "",
        })
        self.route_approved = route_approved or (lambda _route: True)
        self.debounce_seconds = debounce_seconds
        self.autonomous_delay_seconds = autonomous_delay_seconds
        self.autonomous_enabled = autonomous_enabled
        self.native_grow_enabled = native_grow_enabled
        self.upstream_native = upstream_native
        self.upstream_policy_version = hashlib.sha256(
            b"xinchao-upstream-grow-v1"
        ).hexdigest()
        self.personality_review_dir = (
            personality_review_dir
            or Path(__file__).resolve().parents[1] / "output" / "personality-reviews"
        )
        self._pending: dict[str, set[int]] = {}
        self._suppressed_through: dict[str, int] = {}
        self._latest_activity: dict[str, int] = {}
        self.policy_path = policy_path or Path(__file__).parent / "prompts" / "memory_write_policy.md"
        if self.upstream_native:
            # The upstream path does not run Home's legacy planner/policy at all.
            self.policy = ""
            self.policy_version = ""
            self.native_policy_version = ""
        else:
            try:
                self.policy = self.policy_path.read_text(encoding="utf-8").strip()
                if not self.policy:
                    raise ValueError("empty policy")
                self.policy_version = hashlib.sha256(self.policy.encode("utf-8")).hexdigest()
                self.native_policy_version = hashlib.sha256(
                    (self.policy_version + ":native-grow-v1").encode("utf-8")
                ).hexdigest()
            except (OSError, ValueError):
                _LOG.exception("Memory Write policy is unavailable")
                self.policy = ""
                self.policy_version = ""
                self.native_policy_version = ""

    @staticmethod
    def intent(text: str) -> str:
        return memory_intent(text)

    def begin(self, conversation_id: str, message_id: int) -> None:
        self._pending.setdefault(conversation_id, set()).add(message_id)

    def note_activity(self, conversation_id: str, message_id: int) -> None:
        self._latest_activity[conversation_id] = message_id

    def is_current_activity(self, conversation_id: str, message_id: int) -> bool:
        latest = self._latest_activity.get(conversation_id)
        if latest is None:
            latest = self.storage.latest_user_message_id(conversation_id)
        return latest == message_id

    def suppress(self, conversation_id: str, message_id: int) -> bool:
        pending = self._pending.get(conversation_id, set())
        matched = any(candidate < message_id for candidate in pending)
        self._suppressed_through[conversation_id] = max(
            message_id,
            self._suppressed_through.get(conversation_id, 0),
        )
        self.storage.cancel_memory_write_tasks_before(conversation_id, message_id)
        return matched

    def is_suppressed(self, conversation_id: str, message_id: int) -> bool:
        return message_id < self._suppressed_through.get(conversation_id, 0)

    def finish(self, conversation_id: str, message_id: int) -> None:
        pending = self._pending.get(conversation_id)
        if pending is None:
            return
        pending.discard(message_id)
        if not pending:
            self._pending.pop(conversation_id, None)

    def _begin_observation_attempt(self, task_key: str) -> int | None:
        try:
            return self.storage.begin_memory_write_attempt(task_key)
        except Exception:
            _LOG.warning("Memory write attempt observation failed", exc_info=True)
            return None

    def _observe_attempt(
        self,
        task_key: str,
        attempt_number: int | None,
        status: str,
        **fields: object,
    ) -> None:
        if attempt_number is None:
            return
        try:
            self.storage.update_memory_write_attempt(
                task_key, attempt_number, status, **fields,
            )
        except Exception:
            _LOG.warning("Memory write attempt update failed", exc_info=True)

    async def observe_turn(
        self,
        conversation_id: str,
        user_message_id: int,
        assistant_message_id: int,
        intent: str,
        chat_route: dict[str, object] | None = None,
        *,
        _retry: bool = False,
        _task_key: str = "",
        _evidence_range: tuple[int, int] | None = None,
        _confirmation: bool = False,
    ) -> MemoryWriteResult:
        mode = "autonomous" if intent == "autonomous" else "explicit"
        if self.upstream_native:
            return await self._observe_upstream_native(
                conversation_id,
                user_message_id,
                assistant_message_id,
                intent,
                _retry=_retry,
                _task_key=_task_key,
                _evidence_range=_evidence_range,
                _confirmation=_confirmation,
            )
        if intent == "suppress":
            return MemoryWriteResult("suppressed")
        if intent not in {"remember", "autonomous"}:
            return MemoryWriteResult("skipped")
        if mode == "autonomous" and not self.autonomous_enabled:
            return MemoryWriteResult("skipped")
        if not self.policy:
            raise MemoryPlanError("memory policy is unavailable")
        route = chat_route if _retry else self.route_selector(chat_route or {})
        task_policy_version = (
            self.native_policy_version
            if mode == "autonomous" and self.native_grow_enabled
            else self.policy_version
        )
        task_key = _task_key or _memory_task_key(
            conversation_id,
            user_message_id,
            assistant_message_id,
            mode,
            task_policy_version,
        )
        native_gate = (
            mode == "autonomous"
            and self.native_grow_enabled
            and _evidence_range is None
        )
        created = self.storage.create_memory_write_task(
            task_key,
            conversation_id,
            user_message_id,
            assistant_message_id,
            mode,
            task_policy_version,
            route,
        )
        if not created and not _retry:
            saved = self.storage.get_memory_write_task(task_key)
            return _saved_task_result(saved, mode)
        if mode == "explicit":
            self.begin(conversation_id, user_message_id)
        attempt_number = None
        attempt_finished = False
        try:
            delay = (
                self.autonomous_delay_seconds
                if mode == "autonomous"
                else self.debounce_seconds
            )
            if delay and not _retry:
                await asyncio.sleep(delay)
            if self.is_suppressed(conversation_id, user_message_id):
                self.storage.finish_memory_write_task(
                    task_key, "cancelled", "suppressed",
                )
                return MemoryWriteResult("suppressed")
            if mode == "autonomous" and not self.is_current_activity(
                conversation_id, user_message_id,
            ):
                self.storage.finish_memory_write_task(
                    task_key, "cancelled", "skipped",
                )
                return MemoryWriteResult("skipped")
            if not self.route_approved(route):
                self.storage.finish_memory_write_task(
                    task_key,
                    "awaiting_consent",
                    error="external memory evidence confirmation is required",
                )
                return MemoryWriteResult(
                    "needs_confirmation",
                    "external memory evidence confirmation is required",
                )
            if not self.storage.claim_memory_write_task(
                task_key,
                retry=_retry,
                confirmation=_confirmation,
                policy_version=self.policy_version if _confirmation else "",
            ):
                return _saved_task_result(
                    self.storage.get_memory_write_task(task_key), mode,
                )
            attempt_number = self._begin_observation_attempt(task_key)

            if _evidence_range is None:
                messages = self.storage.messages_through(
                    conversation_id,
                    assistant_message_id,
                    limit=80,
                )
            else:
                messages = self._selected_evidence_messages(
                    conversation_id,
                    user_message_id,
                    assistant_message_id,
                    *_evidence_range,
                )
            review_floor = 0
            if mode == "autonomous" and _evidence_range is None:
                review_floor = self.storage.autonomous_review_floor(conversation_id, user_message_id)
                messages = _autonomous_window(messages, review_floor)
            by_id = {int(item["id"]): item for item in messages}
            trigger = by_id.get(user_message_id)
            if trigger is None or trigger.get("role") != "user":
                raise MemoryPlanError("trigger user message is missing")
            if by_id.get(assistant_message_id, {}).get("role") != "assistant":
                raise MemoryPlanError("assistant reply is missing")

            range_hint = (
                "recent"
                if mode == "autonomous"
                else _range_hint(str(trigger.get("text") or ""))
            )
            if _evidence_range is None and range_hint in {"today", "yesterday"}:
                messages = self._day_messages(
                    conversation_id,
                    assistant_message_id,
                    str(trigger["created_at"]),
                    range_hint,
                )
                by_id = {int(item["id"]): item for item in messages}
            evidence = _evidence(
                conversation_id,
                user_message_id,
                assistant_message_id,
                messages,
                range_hint,
                False,
                mode,
            )
            if _evidence_range is not None:
                evidence["user_selected_range"] = {
                    "start_message_id": _evidence_range[0],
                    "end_message_id": _evidence_range[1],
                }
                self.storage.finish_memory_write_task(
                    task_key,
                    "running",
                    plan={"user_selected_range": evidence["user_selected_range"]},
                )
            if native_gate:
                evidence["native_gate_only"] = True
            self._observe_attempt(
                task_key,
                attempt_number,
                "running",
                evidence_message_ids=[int(item["id"]) for item in evidence["messages"]],
            )
            try:
                plan = await self.writer(self.policy, evidence, route)
                if (
                    str(plan.get("decision") or "") == "need_more_history"
                    and range_hint not in {"today", "yesterday"}
                    and _evidence_range is None
                ):
                    messages = self.storage.messages_through(
                        conversation_id,
                        assistant_message_id,
                        limit=400,
                    )
                    if mode == "autonomous":
                        messages = _autonomous_window(messages, review_floor)
                    by_id = {int(item["id"]): item for item in messages}
                    evidence = _evidence(
                        conversation_id,
                        user_message_id,
                        assistant_message_id,
                        messages,
                        range_hint,
                        True,
                        mode,
                    )
                    if native_gate:
                        evidence["native_gate_only"] = True
                    self._observe_attempt(
                        task_key,
                        attempt_number,
                        "running",
                        evidence_message_ids=[
                            int(item["id"]) for item in evidence["messages"]
                        ],
                    )
                    plan = await self.writer(self.policy, evidence, route)

                if native_gate:
                    decision = str(plan.get("decision") or "")
                    if decision not in {"remember", "skip", "need_more_history", "needs_confirmation"}:
                        raise MemoryPlanError("native gate returned an invalid decision")
                    candidate_request = _validate_i_candidate(plan, evidence)
                    memories = []
                else:
                    decision, memories = _validate_plan(plan, evidence, self.policy)
                    candidate_request = None
                if _evidence_range is not None:
                    plan["user_selected_range"] = evidence["user_selected_range"]
            except Exception as error:
                self._observe_attempt(
                    task_key, attempt_number, "writer_failed",
                    error=str(error), completed=True,
                )
                attempt_finished = True
                self.storage.finish_memory_write_task(
                    task_key, "failed", error=str(error),
                )
                raise
            if candidate_request is not None:
                if self.is_suppressed(conversation_id, user_message_id) or not self.is_current_activity(
                    conversation_id, user_message_id,
                ):
                    self._observe_attempt(task_key, attempt_number, "cancelled", completed=True)
                    self.storage.finish_memory_write_task(task_key, "cancelled", "skipped", plan)
                    return MemoryWriteResult("skipped")
                review_id = draft_i_proposal(
                    self.storage, self.personality_review_dir, candidate_request,
                )
                try:
                    result = await publish_i_candidate(
                        self.storage, self.personality_review_dir, review_id,
                        self.memory.write_i_candidate,
                    )
                    plan["i_candidate_status"] = {
                        "status": "candidate", "review_id": review_id,
                        "bucket_id": result["bucket_id"],
                    }
                except Exception as error:
                    _LOG.warning("Autonomous I candidate delivery failed review_id=%s", review_id,
                                 exc_info=True)
                    plan["i_candidate_status"] = {
                        "status": "failed", "review_id": review_id,
                        "reason": str(error),
                    }
            if decision in {"needs_confirmation", "need_more_history"}:
                self._observe_attempt(
                    task_key, attempt_number, "needs_confirmation",
                    decision=decision, reason=str(plan.get("reason") or ""),
                    plan=plan, completed=True,
                )
                attempt_finished = True
                self.storage.finish_memory_write_task(
                    task_key, "completed", "needs_confirmation", plan,
                )
                return MemoryWriteResult("needs_confirmation", str(plan.get("reason") or ""))
            if decision == "skip":
                outcome = "skipped"
                self._observe_attempt(
                    task_key, attempt_number, "skipped",
                    decision=decision, reason=str(plan.get("reason") or ""),
                    plan=plan, completed=True,
                )
                attempt_finished = True
                self.storage.finish_memory_write_task(
                    task_key, "completed", outcome, plan,
                )
                return MemoryWriteResult(outcome, str(plan.get("reason") or "writer skipped"))
            if native_gate:
                result = await self._deliver_native_source(
                    task_key, attempt_number, plan, evidence,
                    conversation_id, user_message_id,
                )
                attempt_finished = True
                return result
            if not memories:
                raise MemoryPlanError("remember decision has no memories")
            if self.is_suppressed(conversation_id, user_message_id):
                self._observe_attempt(
                    task_key, attempt_number, "cancelled", decision=decision,
                    plan=plan, reason="suppressed", completed=True,
                )
                attempt_finished = True
                self.storage.finish_memory_write_task(
                    task_key, "cancelled", "suppressed", plan,
                )
                return MemoryWriteResult("suppressed")
            if mode == "autonomous" and not self.is_current_activity(
                conversation_id, user_message_id,
            ):
                self._observe_attempt(
                    task_key, attempt_number, "cancelled", decision=decision,
                    plan=plan, reason="newer activity", completed=True,
                )
                attempt_finished = True
                self.storage.finish_memory_write_task(
                    task_key, "cancelled", "skipped", plan,
                )
                return MemoryWriteResult("skipped")

            self.storage.finish_memory_write_task(
                task_key, "planned", plan=plan,
            )
            self._observe_attempt(
                task_key, attempt_number, "planned", decision=decision, plan=plan,
            )

            jobs = [
                {
                    "idempotency_key": _idempotency_key(
                        conversation_id,
                        memory["source_message_ids"],
                        self.policy_version,
                        memory,
                        _source_document([by_id[item_id] for item_id in sorted(memory["source_message_ids"])])[0],
                    ),
                    "source_message_ids": memory["source_message_ids"],
                    "plan": memory,
                }
                for memory in memories
            ]
            # Search IDs are candidates, not proof that a specific diary was saved.
            search_candidate_ids: set[str] = set()
            relation_candidates_by_job: dict[str, list[str]] = {}
            for memory, job in zip(memories, jobs):
                if self.storage.get_memory_write_job(str(job["idempotency_key"])) is not None:
                    continue
                try:
                    search = await self.memory.search_memories(memory)
                    candidate_ids = [
                        str(item)
                        for item in search.get("bucket_ids", [])
                        if isinstance(item, str) and item
                    ]
                    search_candidate_ids.update(candidate_ids)
                    relation_candidates_by_job[str(job["idempotency_key"])] = candidate_ids
                except Exception:
                    _LOG.warning("OB pre-write memory search failed", exc_info=True)

            # Search awaits can admit a later cancellation. Reserve only after checking.
            if self.is_suppressed(conversation_id, user_message_id):
                self._observe_attempt(
                    task_key, attempt_number, "cancelled", decision=decision,
                    plan=plan, reason="suppressed", completed=True,
                )
                attempt_finished = True
                self.storage.finish_memory_write_task(
                    task_key, "cancelled", "suppressed", plan,
                )
                return MemoryWriteResult("suppressed")
            if mode == "autonomous" and not self.is_current_activity(
                conversation_id, user_message_id,
            ):
                self._observe_attempt(
                    task_key, attempt_number, "cancelled", decision=decision,
                    plan=plan, reason="newer activity", completed=True,
                )
                attempt_finished = True
                self.storage.finish_memory_write_task(
                    task_key, "cancelled", "skipped", plan,
                )
                return MemoryWriteResult("skipped")

            reserved = set(self.storage.reserve_memory_write_jobs(
                conversation_id,
                mode,
                self.policy_version,
                jobs,
            ))
            uncertain = [
                job
                for job in jobs
                if job["idempotency_key"] not in reserved
                and (
                    (saved := self.storage.get_memory_write_job(str(job["idempotency_key"])))
                    is None
                    or saved.get("status") != "written"
                )
            ]
            if uncertain:
                self._observe_attempt(
                    task_key, attempt_number, "failed", decision=decision,
                    plan=plan,
                    reason="matching memory write has an uncertain prior result",
                    completed=True,
                )
                attempt_finished = True
                self.storage.finish_memory_write_jobs(
                    list(reserved),
                    "failed",
                    error="matching memory write has an uncertain prior result",
                )
                self.storage.finish_memory_write_task(
                    task_key,
                    "completed",
                    "failed",
                    job_keys=list(reserved),
                    error="matching memory write has an uncertain prior result",
                )
                return MemoryWriteResult(
                    "failed",
                    "matching memory write has an uncertain prior result; automatic retry was blocked",
                )
            selected_memories = [
                dict(
                    memory,
                    relation_candidates=relation_candidates_by_job.get(
                        str(job["idempotency_key"]), []
                    ),
                )
                for memory, job in zip(memories, jobs)
                if job["idempotency_key"] in reserved
            ]
            if not selected_memories:
                self._observe_attempt(
                    task_key, attempt_number, "written", decision=decision,
                    plan=plan, ob_tool="dedupe",
                    receipt={"tool": "dedupe", "success": True, "duplicate": True},
                    completed=True,
                )
                attempt_finished = True
                self.storage.finish_memory_write_task(
                    task_key, "completed", "written", job_keys=[],
                )
                return MemoryWriteResult(
                    "written",
                    receipt={"tool": "dedupe", "success": True, "duplicate": True},
                )

            source_ids = {
                item_id
                for memory in selected_memories
                for item_id in memory["source_message_ids"]
            }
            selected = [item for item in messages if int(item["id"]) in source_ids]
            source_content, range_by_id = _source_document(selected)
            for memory in selected_memories:
                memory["source_ranges"] = [
                    range_by_id[item_id] for item_id in memory["source_message_ids"]
                ]
            evidence_for_ob = {
                "source_content": source_content,
                "conversation_id": conversation_id,
                "policy_version": self.policy_version,
            }
            keys = sorted(reserved)
            try:
                if len(selected_memories) == 1:
                    evidence_for_ob["source_ranges"] = selected_memories[0]["source_ranges"]
                    receipt = await self.memory.hold_memory(
                        selected_memories[0],
                        evidence_for_ob,
                    )
                else:
                    receipt = await self.memory.grow_memories(
                        selected_memories,
                        evidence_for_ob,
                    )
                if not receipt.get("success"):
                    raise MemoryDeliveryError(
                        "invalid_receipt",
                        "receipt_validation",
                        outcome_uncertain=True,
                    )
                receipt["search_candidate_ids"] = sorted(search_candidate_ids)
            except Exception as error:
                delivery_error = _classified_delivery_error(error)
                outcome = (
                    "result_uncertain"
                    if delivery_error.outcome_uncertain
                    else "write_failed"
                )
                self._observe_attempt(
                    task_key, attempt_number, delivery_error.attempt_status,
                    decision=decision, plan=plan,
                    error=str(delivery_error), completed=True,
                )
                attempt_finished = True
                self.storage.finish_memory_write_jobs(
                    keys,
                    "uncertain" if delivery_error.outcome_uncertain else "failed",
                    error=str(delivery_error),
                )
                self.storage.finish_memory_write_task(
                    task_key,
                    "completed",
                    outcome,
                    job_keys=keys,
                    error=str(delivery_error),
                )
                return MemoryWriteResult(outcome, str(delivery_error))
            self.storage.finish_memory_write_jobs(
                keys,
                "written",
                str(receipt.get("tool") or ""),
                receipt,
            )
            self._observe_attempt(
                task_key, attempt_number, "written", decision=decision,
                plan=plan, ob_tool=str(receipt.get("tool") or ""),
                receipt=receipt, completed=True,
            )
            attempt_finished = True
            receipt["idempotency_keys"] = list(reserved)
            self.storage.finish_memory_write_task(
                task_key, "completed", "written", job_keys=list(reserved),
            )
            return MemoryWriteResult("written", receipt=receipt)
        except Exception as error:
            if not attempt_finished:
                self._observe_attempt(
                    task_key, attempt_number, "failed",
                    error=str(error), completed=True,
                )
            saved = self.storage.get_memory_write_task(task_key)
            if saved and saved.get("status") in {"running", "planned"}:
                self.storage.finish_memory_write_task(
                    task_key, "failed", error=str(error),
                )
            raise
        finally:
            if mode == "explicit":
                self.finish(conversation_id, user_message_id)

    async def _observe_upstream_native(
        self,
        conversation_id: str,
        user_message_id: int,
        assistant_message_id: int,
        intent: str,
        *,
        _retry: bool,
        _task_key: str,
        _evidence_range: tuple[int, int] | None,
        _confirmation: bool,
    ) -> MemoryWriteResult:
        """Keep Home's authorization/evidence boundary; delegate memory decisions to OB."""
        mode = "autonomous" if intent == "autonomous" else "explicit"
        if intent == "suppress":
            return MemoryWriteResult("suppressed")
        if intent not in {"remember", "autonomous"}:
            return MemoryWriteResult("skipped")
        if mode == "autonomous" and not self.autonomous_enabled:
            return MemoryWriteResult("skipped")

        task_key = _task_key or _memory_task_key(
            conversation_id,
            user_message_id,
            assistant_message_id,
            mode,
            self.upstream_policy_version,
        )
        route = {
            "provider_id": "xinchao_native",
            "profile_id": "",
            "model": "upstream-grow",
            "destination_fingerprint": "",
        }
        created = self.storage.create_memory_write_task(
            task_key,
            conversation_id,
            user_message_id,
            assistant_message_id,
            mode,
            self.upstream_policy_version,
            route,
        )
        if not created and not _retry:
            return _saved_task_result(self.storage.get_memory_write_task(task_key), mode)
        if mode == "explicit":
            self.begin(conversation_id, user_message_id)

        attempt_number = None
        attempt_finished = False
        try:
            delay = (
                self.autonomous_delay_seconds
                if mode == "autonomous"
                else self.debounce_seconds
            )
            if delay and not _retry:
                await asyncio.sleep(delay)
            if self.is_suppressed(conversation_id, user_message_id):
                self.storage.finish_memory_write_task(
                    task_key, "cancelled", "suppressed",
                )
                return MemoryWriteResult("suppressed")
            if mode == "autonomous" and not self.is_current_activity(
                conversation_id, user_message_id,
            ):
                self.storage.finish_memory_write_task(
                    task_key, "cancelled", "skipped",
                )
                return MemoryWriteResult("skipped")
            if not self.storage.claim_memory_write_task(
                task_key,
                retry=_retry,
                confirmation=_confirmation,
                policy_version=self.upstream_policy_version if _confirmation else "",
            ):
                return _saved_task_result(
                    self.storage.get_memory_write_task(task_key), mode,
                )

            attempt_number = self._begin_observation_attempt(task_key)
            boundary = self.storage.messages_by_ids(
                conversation_id,
                [user_message_id, assistant_message_id],
            )
            boundary_by_id = {int(item["id"]): item for item in boundary}
            trigger = boundary_by_id.get(user_message_id)
            assistant = boundary_by_id.get(assistant_message_id)
            if trigger is None or trigger.get("role") != "user":
                raise MemoryPlanError("trigger user message is missing")
            if assistant is None or assistant.get("role") != "assistant":
                raise MemoryPlanError("assistant reply is missing")

            range_hint = _range_hint(str(trigger.get("text") or ""))
            if _evidence_range is not None:
                messages = self._selected_evidence_messages(
                    conversation_id,
                    user_message_id,
                    assistant_message_id,
                    *_evidence_range,
                )
            elif mode == "autonomous" or range_hint == "current":
                messages = [trigger, assistant]
            elif range_hint in {"today", "yesterday"}:
                messages = self._day_messages(
                    conversation_id,
                    assistant_message_id,
                    str(trigger["created_at"]),
                    range_hint,
                )
            elif range_hint in {"recent", "segment"}:
                messages = self.storage.messages_through(
                    conversation_id,
                    assistant_message_id,
                    limit=16,
                )
            else:
                plan = {
                    "backend": "xinchao_grow",
                    "range_hint": range_hint,
                    "reason": "explicit evidence range is ambiguous",
                }
                self._observe_attempt(
                    task_key,
                    attempt_number,
                    "needs_confirmation",
                    decision="needs_confirmation",
                    reason="explicit evidence range is ambiguous",
                    plan=plan,
                    completed=True,
                )
                attempt_finished = True
                self.storage.finish_memory_write_task(
                    task_key,
                    "completed",
                    "needs_confirmation",
                    plan=plan,
                )
                return MemoryWriteResult(
                    "needs_confirmation",
                    "请选择要写入的原始对话范围。",
                )

            try:
                source_content, source_ids = _upstream_source_document(messages)
            except MemoryPlanError as error:
                if mode == "autonomous":
                    self._observe_attempt(
                        task_key,
                        attempt_number,
                        "skipped",
                        decision="skip",
                        reason=str(error),
                        completed=True,
                    )
                    attempt_finished = True
                    self.storage.finish_memory_write_task(
                        task_key,
                        "completed",
                        "skipped",
                        error=str(error),
                    )
                    return MemoryWriteResult("skipped", str(error))
                plan = {
                    "backend": "xinchao_grow",
                    "range_hint": range_hint,
                    "reason": str(error),
                }
                self._observe_attempt(
                    task_key,
                    attempt_number,
                    "needs_confirmation",
                    decision="needs_confirmation",
                    reason=str(error),
                    plan=plan,
                    completed=True,
                )
                attempt_finished = True
                self.storage.finish_memory_write_task(
                    task_key,
                    "completed",
                    "needs_confirmation",
                    plan=plan,
                )
                return MemoryWriteResult("needs_confirmation", str(error))

            plan = {
                "backend": "xinchao_grow",
                "source_message_ids": source_ids,
                "auto": mode == "autonomous",
                "source": (
                    "sienna-home-autonomous"
                    if mode == "autonomous"
                    else "sienna-home-explicit"
                ),
                **(
                    {
                        "user_selected_range": {
                            "start_message_id": _evidence_range[0],
                            "end_message_id": _evidence_range[1],
                        }
                    }
                    if _evidence_range is not None else {}
                ),
            }
            self.storage.finish_memory_write_task(task_key, "running", plan=plan)
            self._observe_attempt(
                task_key,
                attempt_number,
                "running",
                evidence_message_ids=source_ids,
                plan=plan,
            )

            try:
                receipt = await self.memory.grow_upstream(
                    source_content,
                    auto=mode == "autonomous",
                    source=str(plan["source"]),
                )
            except Exception as error:
                delivery_error = _classified_delivery_error(error)
                if delivery_error.outcome_uncertain:
                    self.storage.finish_memory_write_task(
                        task_key,
                        "completed",
                        "result_uncertain",
                        plan=plan,
                        error=str(delivery_error),
                    )
                    outcome = "result_uncertain"
                else:
                    self.storage.finish_memory_write_task(
                        task_key,
                        "failed",
                        "write_failed",
                        plan=plan,
                        error=str(delivery_error),
                    )
                    outcome = "write_failed"
                self._observe_attempt(
                    task_key,
                    attempt_number,
                    delivery_error.attempt_status,
                    decision="remember",
                    plan=plan,
                    error=str(delivery_error),
                    completed=True,
                )
                attempt_finished = True
                return MemoryWriteResult(outcome, str(delivery_error))

            self.storage.finish_memory_write_task(
                task_key,
                "completed",
                "written",
                plan=plan,
                job_keys=[],
            )
            self._observe_attempt(
                task_key,
                attempt_number,
                "written",
                decision="remember",
                plan=plan,
                ob_tool="grow",
                receipt=receipt,
                completed=True,
            )
            attempt_finished = True
            return MemoryWriteResult("written", receipt=receipt)
        except Exception as error:
            if not attempt_finished:
                self._observe_attempt(
                    task_key,
                    attempt_number,
                    "failed",
                    error=str(error),
                    completed=True,
                )
            saved = self.storage.get_memory_write_task(task_key)
            if saved and saved.get("status") == "running":
                self.storage.finish_memory_write_task(
                    task_key, "failed", error=str(error),
                )
            raise
        finally:
            if mode == "explicit":
                self.finish(conversation_id, user_message_id)

    async def _deliver_native_source(
        self,
        task_key: str,
        attempt_number: int | None,
        plan: dict[str, object],
        evidence: dict[str, object],
        conversation_id: str,
        user_message_id: int,
    ) -> MemoryWriteResult:
        if self.is_suppressed(conversation_id, user_message_id) or not self.is_current_activity(
            conversation_id, user_message_id,
        ):
            self._observe_attempt(task_key, attempt_number, "cancelled", completed=True)
            self.storage.finish_memory_write_task(task_key, "cancelled", "skipped", plan)
            return MemoryWriteResult("skipped")
        try:
            source_content, source_ids = _native_source_document(evidence)
        except MemoryPlanError as error:
            self._observe_attempt(task_key, attempt_number, "needs_confirmation",
                                  reason=str(error), completed=True)
            self.storage.finish_memory_write_task(
                task_key, "completed", "needs_confirmation", plan,
            )
            return MemoryWriteResult("needs_confirmation", str(error))
        source_sha = hashlib.sha256(source_content.encode("utf-8")).hexdigest()
        key = hashlib.sha256(
            f"native-grow-v1|{conversation_id}|{self.native_policy_version}|{source_sha}".encode()
        ).hexdigest()
        job = {"idempotency_key": key, "source_message_ids": source_ids,
               "plan": {"backend": "native_grow", "source_sha256": source_sha}}
        self.storage.finish_memory_write_task(task_key, "planned", plan=job["plan"])
        self._observe_attempt(task_key, attempt_number, "planned", decision="remember")
        reserved = self.storage.reserve_memory_write_jobs(
            conversation_id, "autonomous", self.native_policy_version, [job],
        )
        if not reserved:
            saved = self.storage.get_memory_write_job(key)
            if saved and saved.get("status") == "written":
                self._observe_attempt(task_key, attempt_number, "written", completed=True)
                self.storage.finish_memory_write_task(task_key, "completed", "written", job_keys=[])
                return MemoryWriteResult("written", receipt={"tool": "dedupe", "success": True})
            self._observe_attempt(task_key, attempt_number, "failed",
                                  reason="native grow prior outcome uncertain", completed=True)
            self.storage.finish_memory_write_task(task_key, "completed", "failed", job_keys=[])
            return MemoryWriteResult("failed", "native grow prior outcome uncertain; no automatic retry")
        if self.is_suppressed(conversation_id, user_message_id) or not self.is_current_activity(
            conversation_id, user_message_id,
        ):
            self.storage.finish_memory_write_jobs([key], "failed", error="cancelled before native grow")
            self.storage.finish_memory_write_task(task_key, "cancelled", "skipped", plan)
            self._observe_attempt(task_key, attempt_number, "cancelled", completed=True)
            return MemoryWriteResult("skipped")
        try:
            receipt = await self.memory.grow_raw_source(source_content)
        except Exception as error:
            delivery_error = _classified_delivery_error(error)
            outcome = (
                "result_uncertain"
                if delivery_error.outcome_uncertain
                else "write_failed"
            )
            self.storage.finish_memory_write_jobs(
                [key],
                "uncertain" if delivery_error.outcome_uncertain else "failed",
                error=str(delivery_error),
            )
            self.storage.finish_memory_write_task(
                task_key, "completed", outcome,
                job_keys=[key], error=str(delivery_error),
            )
            self._observe_attempt(
                task_key, attempt_number, delivery_error.attempt_status,
                error=str(delivery_error), completed=True,
            )
            return MemoryWriteResult(outcome, str(delivery_error))
        self.storage.finish_memory_write_jobs([key], "written", "grow", receipt)
        self.storage.finish_memory_write_task(task_key, "completed", "written", job_keys=[key])
        self._observe_attempt(task_key, attempt_number, "written", decision="remember",
                              ob_tool="grow", receipt=receipt, completed=True)
        return MemoryWriteResult("written", receipt=receipt)

    async def retry_task(self, task_key: str) -> MemoryWriteResult:
        saved = self.storage.get_memory_write_task(task_key)
        if saved is None:
            raise MemoryPlanError("memory write task not found")
        route = self._retry_route(saved)
        if (
            route.get("provider_id") != "xinchao_native"
            and not self.route_approved(route)
        ):
            raise MemoryPlanError("memory write task route is not approved")

        intent = "autonomous" if saved["mode"] == "autonomous" else "remember"
        evidence_range = _saved_evidence_range(saved)
        return await self.observe_turn(
            str(saved["conversation_id"]),
            int(saved["user_message_id"]),
            int(saved["assistant_message_id"]),
            intent,
            route,
            _retry=True,
            _task_key=task_key,
            _evidence_range=evidence_range,
        )

    async def resolve_confirmation(
        self,
        task_key: str,
        start_message_id: int,
        end_message_id: int,
    ) -> MemoryWriteResult:
        saved = self.storage.get_memory_write_task(task_key)
        if saved is None:
            raise MemoryPlanError("memory write task not found")
        if saved.get("status") != "completed" or saved.get("outcome") != "needs_confirmation":
            raise MemoryPlanError("memory write task does not need evidence clarification")
        route = self._retry_route(saved, allow_policy_change=True)
        self._selected_evidence_messages(
            str(saved["conversation_id"]),
            int(saved["user_message_id"]),
            int(saved["assistant_message_id"]),
            start_message_id,
            end_message_id,
        )
        intent = "remember"
        return await self.observe_turn(
            str(saved["conversation_id"]),
            int(saved["user_message_id"]),
            int(saved["assistant_message_id"]),
            intent,
            route,
            _retry=True,
            _task_key=task_key,
            _evidence_range=(start_message_id, end_message_id),
            _confirmation=True,
        )

    def abandon_task(self, task_key: str) -> None:
        saved = self.storage.get_memory_write_task(task_key)
        if saved is None:
            raise MemoryPlanError("memory write task not found")
        actionable = (
            (saved.get("status") == "completed" and saved.get("outcome") == "needs_confirmation")
            or saved.get("status") == "awaiting_consent"
        )
        if not actionable:
            raise MemoryPlanError("memory write task cannot be abandoned")
        self.storage.finish_memory_write_task(task_key, "cancelled", "abandoned")

    def _selected_evidence_messages(
        self,
        conversation_id: str,
        user_message_id: int,
        assistant_message_id: int,
        start_message_id: int,
        end_message_id: int,
    ) -> list[dict[str, object]]:
        if (
            isinstance(start_message_id, bool)
            or isinstance(end_message_id, bool)
            or start_message_id < 1
            or end_message_id < start_message_id
            or end_message_id > assistant_message_id
        ):
            raise MemoryPlanError("selected evidence range is invalid")
        selected = self.storage.messages_in_id_range(
            conversation_id,
            start_message_id,
            end_message_id,
        )
        selected_ids = {int(item["id"]) for item in selected}
        if start_message_id not in selected_ids or end_message_id not in selected_ids:
            raise MemoryPlanError(
                "original messages are unavailable; the selected range cannot be verified"
            )
        if sum(len(str(item.get("text") or "")) for item in selected) > 200_000:
            raise MemoryPlanError("selected evidence range is too large; choose a narrower range")
        boundary = self.storage.messages_by_ids(
            conversation_id,
            [user_message_id, assistant_message_id],
        )
        boundary_by_id = {int(item["id"]): item for item in boundary}
        if boundary_by_id.get(user_message_id, {}).get("role") != "user":
            raise MemoryPlanError("trigger user message is missing")
        if boundary_by_id.get(assistant_message_id, {}).get("role") != "assistant":
            raise MemoryPlanError("assistant reply is missing")
        combined = {int(item["id"]): item for item in selected}
        combined.update(boundary_by_id)
        return [combined[item_id] for item_id in sorted(combined)]

    def _retry_route(
        self,
        saved: dict[str, object],
        *,
        allow_policy_change: bool = False,
    ) -> dict[str, object]:
        if str(saved.get("policy_version") or "") == self.upstream_policy_version:
            expected_version = self.upstream_policy_version
        else:
            expected_version = (
                self.native_policy_version
                if saved["mode"] == "autonomous" and self.native_grow_enabled
                else self.policy_version
            )
        if not allow_policy_change and str(saved["policy_version"]) != expected_version:
            raise MemoryPlanError("memory write policy changed; task cannot be retried safely")
        try:
            route = json.loads(str(saved["writer_route"]))
        except (TypeError, json.JSONDecodeError) as error:
            raise MemoryPlanError("memory write task route is invalid") from error
        if not isinstance(route, dict):
            raise MemoryPlanError("memory write task route is invalid")
        return route

    def retryable_tasks(self) -> list[dict[str, object]]:
        retryable = []
        for saved in self.storage.retryable_memory_write_tasks():
            try:
                route = self._retry_route(saved)
            except MemoryPlanError:
                continue
            if route.get("provider_id") == "xinchao_native" or self.route_approved(route):
                retryable.append(saved)
        return retryable

    def _day_messages(
        self,
        conversation_id: str,
        assistant_message_id: int,
        trigger_created_at: str,
        range_hint: str,
    ) -> list[dict[str, object]]:
        trigger_at = datetime.fromisoformat(trigger_created_at.replace("Z", "+00:00"))
        local_date = trigger_at.astimezone(_SHANGHAI).date()
        if range_hint == "yesterday":
            local_date -= timedelta(days=1)
        start = datetime.combine(local_date, time.min, _SHANGHAI).astimezone(timezone.utc)
        end = start + timedelta(days=1)
        return self.storage.messages_between(
            conversation_id,
            start.isoformat().replace("+00:00", "Z"),
            end.isoformat().replace("+00:00", "Z"),
            assistant_message_id,
        )


def _upstream_source_document(
    messages: list[dict[str, object]],
) -> tuple[str, list[int]]:
    """Render verified local evidence as a clean transcript for upstream grow."""
    lines: list[str] = []
    ids: list[int] = []
    roles: set[str] = set()
    bridge_message_ids = {
        int(message["id"])
        for message in messages
        if str(message.get("sender_id") or "").startswith("xinchao-bridge-")
    }
    for message in messages:
        text = _memory_text(message).strip()
        if not text:
            continue
        role = str(message.get("role") or "")
        if role not in {"user", "assistant"}:
            continue
        sender_id = str(message.get("sender_id") or "")
        if role == "user" and sender_id.startswith("xinchao-bridge-"):
            continue
        reply_to = message.get("reply_to_message_id")
        if role == "assistant" and isinstance(reply_to, int) and reply_to in bridge_message_ids:
            continue
        message_id = int(message["id"])
        if message_id in ids:
            continue
        ids.append(message_id)
        roles.add(role)
        speaker = "Sienna" if role == "user" else "Lucien"
        lines.append(f"{speaker}: {text}")
    reading_evidence = any(
        str(message.get("conversation_id") or "").startswith("reading-")
        for message in messages
    )
    if roles != {"user", "assistant"} and not (
        reading_evidence and roles == {"assistant"}
    ):
        raise MemoryPlanError("memory evidence needs both sides of the conversation")
    source = "\n\n".join(lines).strip()
    if not source:
        raise MemoryPlanError("memory evidence is empty")
    if len(source.encode("utf-8")) > 100_000:
        raise MemoryPlanError("memory evidence is too large; choose a narrower range")
    return source, ids


def _memory_task_key(
    conversation_id: str,
    user_message_id: int,
    assistant_message_id: int,
    mode: str,
    policy_version: str,
) -> str:
    value = "\0".join((
        conversation_id,
        str(user_message_id),
        str(assistant_message_id),
        mode,
        policy_version,
    ))
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _saved_task_result(
    saved: dict[str, object] | None,
    mode: str,
) -> MemoryWriteResult:
    if saved is None:
        return MemoryWriteResult("failed", "memory write task is missing")
    status = str(saved.get("status") or "")
    outcome = str(saved.get("outcome") or "")
    reason = str(saved.get("last_error") or "")
    if status == "completed":
        if outcome == "written":
            return MemoryWriteResult(
                "written",
                receipt={"tool": "dedupe", "success": True, "duplicate": True},
            )
        if outcome == "needs_confirmation":
            return MemoryWriteResult("needs_confirmation")
        if outcome == "skipped":
            return MemoryWriteResult("skipped")
        if outcome in {"ob_failed", "result_uncertain"}:
            return MemoryWriteResult(
                "result_uncertain",
                reason or "OB write result is uncertain; automatic retry was blocked",
            )
        if outcome == "write_failed":
            return MemoryWriteResult("write_failed", reason)
        return MemoryWriteResult("failed", reason or outcome or "memory write failed")
    if status == "cancelled":
        return MemoryWriteResult(outcome or ("skipped" if mode == "autonomous" else "suppressed"))
    if status == "awaiting_consent":
        return MemoryWriteResult("needs_confirmation", reason)
    if status == "failed":
        return MemoryWriteResult("failed", reason or "memory writer failed; retry is available")
    return MemoryWriteResult("pending")


def _saved_evidence_range(saved: dict[str, object]) -> tuple[int, int] | None:
    try:
        plan = json.loads(str(saved.get("plan_json") or "{}"))
    except (TypeError, json.JSONDecodeError):
        return None
    selected = plan.get("user_selected_range") if isinstance(plan, dict) else None
    if not isinstance(selected, dict):
        return None
    start = selected.get("start_message_id")
    end = selected.get("end_message_id")
    if (
        isinstance(start, int) and not isinstance(start, bool)
        and isinstance(end, int) and not isinstance(end, bool)
    ):
        return start, end
    return None


def _range_hint(text: str) -> str:
    if re.search(r"昨晚|昨天", text):
        return "yesterday"
    if "今天" in text:
        return "today"
    if re.search(r"前面|之前", text):
        return "earlier"
    if "刚才" in text:
        return "recent"
    if re.search(r"这段|这些|那些", text):
        return "segment"
    return "current"


def _evidence(
    conversation_id: str,
    user_message_id: int,
    assistant_message_id: int,
    messages: list[dict[str, object]],
    range_hint: str,
    history_expanded: bool,
    mode: str,
) -> dict[str, object]:
    public_messages = [
        item for message in messages
        if (item := _public_evidence_message(message)) is not None
    ]
    return {
        "conversation_id": conversation_id,
        "trigger_message_id": user_message_id,
        "assistant_message_id": assistant_message_id,
        "range_hint": range_hint,
        "mode": mode,
        "timezone": "Asia/Shanghai",
        "history_expanded": history_expanded,
        "messages": public_messages,
    }


def _memory_text(message: dict[str, object]) -> str:
    if message.get("sender_id") == "co-reading":
        turn_context = str(message.get("turn_context") or "")
        marker = "【共读真实 Sienna 事件】\n"
        return turn_context.split(marker, 1)[1].strip() if marker in turn_context else ""
    text = str(message.get("text") or "")
    if str(message.get("conversation_id") or "").startswith("reading-"):
        if message.get("role") == "user":
            return text.split("\n【Sienna 的话】\n", 1)[-1]
        if message.get("role") == "assistant":
            try:
                action = json.loads(text)
            except json.JSONDecodeError:
                action = None
            if isinstance(action, dict) and action.get("action") in {"skip", "chat", "annotate", "reply"}:
                return "" if action["action"] == "skip" else str(action.get("text") or "")
    return text


def _public_evidence_message(message: dict[str, object]) -> dict[str, object] | None:
    try:
        attachments = json.loads(str(message.get("attachments") or "[]"))
    except json.JSONDecodeError:
        attachments = []
    if not isinstance(attachments, list):
        attachments = []
    text = _memory_text(message).strip()
    if not text:
        return None
    return {
        "id": int(message["id"]),
        "role": str(message["role"]),
        "text": text,
        "created_at": str(message.get("created_at") or ""),
        "attachments": attachments,
    }


def _validate_i_candidate(
    plan: dict[str, object], evidence: dict[str, object],
) -> dict[str, object] | None:
    candidate = plan.get("i_candidate")
    if candidate is None:
        return None
    if not isinstance(candidate, dict):
        raise MemoryPlanError("i_candidate must be an object or null")
    if "supersedes" in candidate:
        raise MemoryPlanError("autonomous I candidate cannot use supersedes")
    allowed = {"statement", "aspect", "reason", "source_message_ids", "quotes"}
    if set(candidate) - allowed:
        raise MemoryPlanError("i_candidate contains unsupported fields")
    messages = evidence.get("messages")
    if not isinstance(messages, list):
        raise MemoryPlanError("evidence messages are missing")
    by_id = {
        int(item["id"]): item for item in messages
        if isinstance(item, dict) and isinstance(item.get("id"), int)
    }
    source_ids = candidate.get("source_message_ids")
    if (
        not isinstance(source_ids, list) or not 2 <= len(source_ids) <= 24
        or any(isinstance(value, bool) or not isinstance(value, int) or value not in by_id
               for value in source_ids)
        or len(set(source_ids)) != len(source_ids)
    ):
        raise MemoryPlanError("i_candidate source IDs are invalid")
    roles = {by_id[value].get("role") for value in source_ids}
    if roles != {"user", "assistant"}:
        raise MemoryPlanError("i_candidate needs Sienna and Lucien evidence")
    quotes = candidate.get("quotes")
    if not isinstance(quotes, list) or not 2 <= len(quotes) <= 6:
        raise MemoryPlanError("i_candidate needs exact quotes from both speakers")
    quote_roles = set()
    for quote in quotes:
        if not isinstance(quote, dict) or set(quote) - {"message_id", "text"}:
            raise MemoryPlanError("i_candidate quote is invalid")
        message_id, text = quote.get("message_id"), quote.get("text")
        if (
            isinstance(message_id, bool) or not isinstance(message_id, int)
            or message_id not in source_ids or not isinstance(text, str)
            or not 1 <= len(text) <= 200 or text not in str(by_id[message_id].get("text") or "")
        ):
            raise MemoryPlanError("i_candidate quote does not match canonical evidence")
        quote_roles.add(by_id[message_id].get("role"))
    if quote_roles != {"user", "assistant"}:
        raise MemoryPlanError("i_candidate needs exact Sienna and Lucien quotes")
    return {
        **candidate,
        "conversation_id": str(evidence.get("conversation_id") or ""),
        "source_message_ids": source_ids,
        "supersedes": "",
    }


def _validate_plan(
    plan: dict[str, object],
    evidence: dict[str, object],
    policy: str,
) -> tuple[str, list[dict[str, object]]]:
    if not isinstance(plan, dict):
        raise MemoryPlanError("writer returned a non-object plan")
    decision = str(plan.get("decision") or "")
    if decision not in {"skip", "remember", "needs_confirmation", "need_more_history"}:
        raise MemoryPlanError("invalid decision")
    if decision != "remember":
        return decision, []

    memories = plan.get("memories")
    if not isinstance(memories, list) or not 1 <= len(memories) <= 8:
        raise MemoryPlanError("remember requires 1-8 memories")

    messages = evidence.get("messages")
    if not isinstance(messages, list):
        raise MemoryPlanError("evidence messages are missing")
    by_id = {
        int(message["id"]): message
        for message in messages
        if isinstance(message, dict) and isinstance(message.get("id"), int)
    }
    validated = [
        _validate_memory(item, by_id, policy)
        for item in memories
    ]
    selected_range = evidence.get("user_selected_range")
    if isinstance(selected_range, dict):
        start = selected_range.get("start_message_id")
        end = selected_range.get("end_message_id")
        if (
            not isinstance(start, int)
            or isinstance(start, bool)
            or not isinstance(end, int)
            or isinstance(end, bool)
            or any(
                message_id < start or message_id > end
                for memory in validated
                for message_id in memory["source_message_ids"]
            )
        ):
            raise MemoryPlanError("memory source ids exceed the user-selected evidence range")
    fingerprints = {
        (tuple(memory["source_message_ids"]), " ".join(str(memory["content"]).split()).casefold())
        for memory in validated
    }
    if len(fingerprints) != len(validated):
        raise MemoryPlanError("duplicate memories in one plan")
    return decision, validated


def _validate_memory(
    item: object,
    by_id: dict[int, dict[str, object]],
    policy: str,
) -> dict[str, object]:
    if not isinstance(item, dict):
        raise MemoryPlanError("memory must be an object")
    source_ids = item.get("source_message_ids")
    if (
        not isinstance(source_ids, list)
        or not source_ids
        or any(not isinstance(value, int) or isinstance(value, bool) for value in source_ids)
        or len(set(source_ids)) != len(source_ids)
        or any(value not in by_id for value in source_ids)
    ):
        raise MemoryPlanError("invalid source message ids")
    source_ids = sorted(source_ids, key=lambda value: list(by_id).index(value))
    selected = [by_id[value] for value in source_ids]
    if not any(message.get("role") == "user" for message in selected):
        raise MemoryPlanError("memory needs user evidence")

    content = str(item.get("content") or "").strip()
    if not content or len(content) > 6_000:
        raise MemoryPlanError("invalid memory content")
    if _POLICY_DISCUSSION.search("\n".join(str(message.get("text") or "") for message in selected)):
        raise MemoryPlanError("policy discussion cannot become memory")
    normalized_policy = "".join(policy.split())
    normalized_content = "".join(content.split())
    if len(normalized_content) >= 20 and normalized_content in normalized_policy:
        raise MemoryPlanError("policy text cannot become memory")

    meaning = str(item.get("meaning") or "").strip()
    lucien_claim = re.search(r"我(?:当时|觉得|感到|意识到|明白|回应|决定|想)", content + meaning)
    if (meaning or lucien_claim) and not any(message.get("role") == "assistant" for message in selected):
        raise MemoryPlanError("Lucien claims need assistant evidence")

    quotes = item.get("quotes") or []
    if not isinstance(quotes, list) or len(quotes) > 3:
        raise MemoryPlanError("invalid quotes")
    checked_quotes = []
    for quote in quotes:
        if not isinstance(quote, dict):
            raise MemoryPlanError("quote must be an object")
        message_id = quote.get("message_id")
        text = str(quote.get("text") or "")
        if (
            not isinstance(message_id, int)
            or message_id not in source_ids
            or not text
            or len(text) > 100
            or text not in str(by_id[message_id].get("text") or "")
        ):
            raise MemoryPlanError("quote is not verbatim evidence")
        expected_speaker = "Sienna" if by_id[message_id].get("role") == "user" else "Lucien"
        if str(quote.get("speaker") or expected_speaker) != expected_speaker:
            raise MemoryPlanError("quote speaker does not match evidence")
        checked_quotes.append({
            "message_id": message_id,
            "text": text,
            "speaker": expected_speaker,
            "at": str(quote.get("at") or by_id[message_id].get("created_at") or ""),
        })

    tags = _short_string_list(item.get("tags"), 10, 40, "tags")
    domain = _short_string_list(item.get("domain"), 5, 40, "domain")
    importance = item.get("importance", 5)
    if not isinstance(importance, int) or isinstance(importance, bool) or not 1 <= importance <= 10:
        raise MemoryPlanError("invalid importance")

    return {
        "content": content,
        "title": str(item.get("title") or "").strip()[:120],
        "source_message_ids": source_ids,
        "quotes": checked_quotes,
        "tags": tags,
        "domain": domain,
        "importance": importance,
        "why_remembered": str(item.get("why_remembered") or "").strip()[:1_000],
        "meaning": meaning[:2_000],
    }


def _idempotency_key(
    conversation_id: str,
    source_message_ids: list[int],
    policy_version: str,
    memory: dict[str, object],
    source_content: str,
) -> str:
    payload = json.dumps(
        ["diary-v1", conversation_id, sorted(source_message_ids), policy_version, memory, source_content],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _short_string_list(value: object, count: int, length: int, label: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > count:
        raise MemoryPlanError(f"invalid {label}")
    result = [str(item).strip() for item in value]
    if any(not item or len(item) > length for item in result):
        raise MemoryPlanError(f"invalid {label}")
    return result


def _source_document(messages: list[dict[str, object]]) -> tuple[str, dict[int, list[int]]]:
    lines: list[str] = []
    ranges: dict[int, list[int]] = {}
    for message in messages:
        if lines:
            lines.append("")
        start = len(lines) + 1
        lines.append(
            f"[message_id={message['id']} role={message['role']} at={message['created_at']}]"
        )
        lines.extend(_memory_text(message).splitlines() or [""])
        try:
            attachments = json.loads(str(message.get("attachments") or "[]"))
        except json.JSONDecodeError:
            attachments = []
        if isinstance(attachments, list):
            for attachment in attachments:
                if isinstance(attachment, dict):
                    name = attachment.get("name") or attachment.get("url")
                    if name:
                        lines.append(f"[attachment: {name}]")
        ranges[int(message["id"])] = [start, len(lines)]
    return "\n".join(lines), ranges


_NATIVE_OUTBOUND_SENSITIVE = re.compile(
    r"(?i)api[_ -]?key|token|password|bearer\s+\S+|sk-[a-z0-9]+|https?://|www\.|```|身份证|手机号"
)


def _native_source_document(evidence: dict[str, object]) -> tuple[str, list[int]]:
    """Package canonical text only; attachments and likely secrets stay local."""
    conversation_id = str(evidence.get("conversation_id") or "")
    messages = evidence.get("messages")
    if not conversation_id or not isinstance(messages, list) or not 2 <= len(messages) <= 80:
        raise MemoryPlanError("native source window is invalid")
    lines: list[str] = []
    ids: list[int] = []
    roles: set[str] = set()
    for message in messages:
        if not isinstance(message, dict) or message.get("role") not in {"user", "assistant"}:
            raise MemoryPlanError("native source contains an invalid message")
        if message.get("attachments"):
            raise MemoryPlanError("native source has attachments; external digest is not permitted")
        raw = message.get("text")
        if not isinstance(raw, str) or not raw.strip() or _NATIVE_OUTBOUND_SENSITIVE.search(raw):
            raise MemoryPlanError("native source needs privacy review before external digest")
        message_id = message.get("id")
        if isinstance(message_id, bool) or not isinstance(message_id, int) or message_id <= 0 or message_id in ids:
            raise MemoryPlanError("native source message IDs are invalid")
        ids.append(message_id)
        roles.add(message["role"])
        lines.extend([
            f"[conversation_id={conversation_id} message_id={message_id} "
            f"role={message['role']} at={message.get('created_at')}]",
            raw,
            "",
        ])
    if roles != {"user", "assistant"}:
        raise MemoryPlanError("native source needs both sides of the conversation")
    source = "\n".join(lines).rstrip()
    if len(source.encode("utf-8")) > 16_000:
        raise MemoryPlanError("native source exceeds the bounded outbound window")
    return source, ids
