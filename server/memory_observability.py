"""Best-effort, read-only observability for memory writes and injections."""

from __future__ import annotations

import json
import logging
import re
import uuid

from server.storage import ChatStorage


_LOG = logging.getLogger(__name__)
_SECRETS = (
    re.compile(r"(?i)(authorization\s*[:=]\s*)(?:bearer\s+)?[^\s,;]+"),
    re.compile(r"(?i)(bearer\s+)[^\s,;]+"),
    re.compile(r"(?i)((?:api[_ -]?key|cookie|token)\s*[:=]\s*)[^\s,;]+"),
)
_SAFE_CLASSIFIED_ERROR = re.compile(
    r"^OB write ([a-z_]+) \(stage=([a-z_]+), diagnostic_id=([a-f0-9]{12})\)$"
)
_SAFE_ERROR_PREFIXES = (
    "memory writer ", "memory policy ", "memory write task ",
    "trigger user message ", "assistant reply ", "selected evidence ",
    "original messages ", "matching memory write ", "native grow ",
    "external memory evidence ", "i_candidate ", "quote ",
    "invalid ", "cancelled ", "Codex App Server closed its output stream",
    "Ombre Brain tool failed",
)


def safe_error(error: object) -> str:
    text = str(error).strip()
    match = _SAFE_CLASSIFIED_ERROR.fullmatch(text)
    if match:
        return text
    for pattern in _SECRETS:
        text = pattern.sub(r"\1[redacted]", text)
    text = re.sub(r"(?i)https?://\S+", "[external endpoint redacted]", text)
    text = re.sub(r"(?i)\bsk-[a-z0-9_-]+", "[redacted]", text)
    if not text:
        return ""
    if text.startswith(_SAFE_ERROR_PREFIXES):
        return text[:500]
    return "Internal service error details hidden"


def retrieval_status(items: list[dict[str, object]]) -> str:
    states = {
        str(item.get("retrieval_status") or "")
        for item in items
        if item.get("classification", "long_term_memory") == "long_term_memory"
    }
    if not states:
        return "not_requested"
    if states == {"not_requested"}:
        return "not_requested"
    if states <= {"empty", "not_configured"}:
        return "empty"
    if "failed" in states:
        return "partial" if states - {"failed", "not_configured"} else "failed"
    return "succeeded"


class MemoryObservability:
    def __init__(self, storage: ChatStorage):
        self.storage = storage

    def begin(
        self,
        conversation_id: str,
        user_message_id: int,
        provider_id: str,
        delivery_mode: str,
    ) -> int | None:
        try:
            return self.storage.begin_memory_injection(
                str(uuid.uuid4()),
                conversation_id,
                user_message_id,
                provider_id,
                delivery_mode,
            )
        except Exception:
            _LOG.warning("Memory injection event creation failed", exc_info=True)
            return None

    def save_retrieval(
        self,
        event_id: int | None,
        delivery_mode: str,
        items: list[dict[str, object]],
    ) -> None:
        if event_id is None:
            return
        try:
            self.storage.save_memory_injection_retrieval(
                event_id,
                delivery_mode,
                retrieval_status(items),
                items,
            )
        except Exception:
            _LOG.warning("Memory injection snapshot failed", exc_info=True)

    def context_prepared(
        self,
        event_id: int | None,
        context_items: list[dict[str, object]] | None = None,
    ) -> None:
        if event_id is not None:
            for item in context_items or []:
                try:
                    self.storage.append_memory_injection_item(event_id, item)
                except Exception:
                    _LOG.warning("Memory context snapshot failed", exc_info=True)
        self._call(event_id, self.storage.mark_memory_context_prepared)

    def submission_attempted(self, event_id: int | None) -> None:
        self._call(event_id, self.storage.mark_memory_submission_attempted)

    def save_xinchao_settlement(
        self,
        event_id: int | None,
        result: dict[str, object] | None,
    ) -> None:
        if event_id is None or not isinstance(result, dict) or not result:
            return
        try:
            self.storage.save_memory_injection_settlement(event_id, result)
        except Exception:
            _LOG.warning("Xinchao settlement observation failed", exc_info=True)

    def finish(
        self,
        event_id: int | None,
        provider_status: str,
        *,
        assistant_message_id: int | None = None,
        route: dict[str, object] | None = None,
        error: object = "",
    ) -> None:
        if event_id is None:
            return
        try:
            self.storage.finish_memory_injection(
                event_id,
                provider_status,
                assistant_message_id=assistant_message_id,
                route=route,
                error=safe_error(error) if error else "",
            )
        except Exception:
            _LOG.warning("Memory injection event completion failed", exc_info=True)

    @staticmethod
    def _json(value: object, fallback):
        try:
            parsed = json.loads(str(value)) if value else fallback
        except (TypeError, json.JSONDecodeError):
            return fallback
        return parsed

    def _call(self, event_id: int | None, operation) -> None:
        if event_id is None:
            return
        try:
            operation(event_id)
        except Exception:
            _LOG.warning("Memory observability lifecycle update failed", exc_info=True)

    def list_injections(self, before_id: int | None, limit: int) -> dict[str, object]:
        rows = self.storage.list_memory_injections(before_id, limit + 1)
        more = len(rows) > limit
        rows = rows[:limit]
        return {
            "items": [self._injection_summary(row) for row in rows],
            "next_cursor": int(rows[-1]["id"]) if more and rows else None,
        }

    def injection_detail(self, event_id: int) -> dict[str, object] | None:
        row = self.storage.get_memory_injection(event_id)
        if row is None:
            return None
        post_reply = None
        if row["assistant_message_id"]:
            from server.inner_actions import reply_receipts
            message = self.storage.message_by_id(row["assistant_message_id"]) or {}
            presentation = self._json(message.get("presentation"), {})
            post_reply = {"inside": presentation.get("inside", []) if isinstance(presentation, dict) else [],
                          "receipts": reply_receipts(self.storage, row["assistant_message_id"])}
        return {
            **self._injection_summary(row),
            "post_reply": post_reply,
            "request_id": row["request_id"],
            "user_message_id": row["user_message_id"],
            "prepared_at": row["prepared_at"],
            "submission_attempted_at": row["submission_attempted_at"],
            "completed_at": row["completed_at"],
            "xinchao_settled_at": row.get("xinchao_settled_at"),
            "xinchao_settlement": self._json(
                row.get("xinchao_settlement_json"), None,
            ),
            "error": safe_error(row["last_error"] or ""),
            "items": [
                self._injection_item(item, row)
                for item in self.storage.memory_injection_items(event_id)
            ],
            "classifications": {
                "xinchao_counted_as_long_term_memory": False,
                "context_capsule_counted_as_long_term_memory": False,
            },
        }

    def message_memory(self, message_id: int) -> dict[str, object] | None:
        message = self.storage.message_by_id(message_id)
        if message is None or message.get("role") != "assistant":
            return None
        event = self.storage.get_memory_injection_for_message(message_id)
        if event is not None:
            return {"availability": "recorded", "record": self.injection_detail(int(event["id"]))}
        availability = (
            "historical_untraceable"
            if str(message["created_at"]) < self.storage.observability_started_at()
            else "no_available_record"
        )
        return {"availability": availability, "message_id": message_id}

    @staticmethod
    def _injection_summary(row: dict[str, object]) -> dict[str, object]:
        return {
            "id": row["id"],
            "conversation_id": row["conversation_id"],
            "assistant_message_id": row["assistant_message_id"],
            "provider_id": row["provider_id"] or row["requested_provider_id"],
            "profile_id": row["profile_id"],
            "model": row["model"],
            "memory_delivery_mode": row["memory_delivery_mode"],
            "delivery_note": (
                "本轮未重新发送长期记忆；Provider 内部上下文不可追溯。"
                if row["memory_delivery_mode"] == "provider_resume_opaque"
                else None
            ),
            "retrieval_status": row["retrieval_status"],
            "context_status": row["context_status"],
            "request_status": row["request_status"],
            "provider_status": row["provider_status"],
            "prepared_memory_count": row["prepared_memory_count"],
            "actual_injected_count": row["actual_injected_count"],
            "excluded_count": row["excluded_count"],
            "created_at": row["created_at"],
        }

    @staticmethod
    def _injection_item(
        row: dict[str, object],
        event: dict[str, object],
    ) -> dict[str, object]:
        if (
            event["memory_delivery_mode"] == "provider_resume_opaque"
            and row["classification"] == "long_term_memory"
        ):
            injection_status = "not_resent_provider_context_untraceable"
        elif row["selection_status"] != "selected":
            injection_status = "not_selected"
        elif event["context_status"] != "prepared":
            injection_status = "context_not_prepared"
        elif event["request_status"] != "attempted":
            injection_status = "request_not_attempted"
        elif event["provider_status"] == "succeeded":
            injection_status = "provider_returned"
        elif event["provider_status"] in {"failed", "cancelled"}:
            injection_status = "submission_attempted_delivery_unconfirmed"
        else:
            injection_status = "submission_attempted_provider_pending"
        return {
            "id": row["id"],
            "position": row["position"],
            "classification": row["classification"],
            "source_type": row["source_type"],
            "source_id": row["source_id"],
            "title": row["title"],
            "source_version": row["source_version"],
            "retrieval_status": row["retrieval_status"],
            "selection_status": row["selection_status"],
            "retrieval_ms": row.get("retrieval_ms"),
            "injection_status": injection_status,
            "injection_attempted_at": event["submission_attempted_at"],
            "original_text": row["original_text"],
            "injected_text": row["injected_text"],
            "was_truncated": bool(row["was_truncated"]),
            "error": row["last_error"],
        }

    def list_writes(self, before_at: str, before_key: str, limit: int) -> dict[str, object]:
        rows = self.storage.list_memory_write_records(before_at, before_key, limit + 1)
        more = len(rows) > limit
        rows = rows[:limit]
        items = [self._write_summary(row) for row in rows]
        return {
            "items": items,
            "next_cursor": (
                {"created_at": rows[-1]["created_at"], "record_id": rows[-1]["record_id"]}
                if more and rows else None
            ),
        }

    def begin_native_grow(
        self,
        conversation_id: str,
        user_message_id: int,
        assistant_message_id: int,
        source: str,
    ) -> str | None:
        record_key = f"{conversation_id}:{assistant_message_id}"
        try:
            self.storage.begin_native_memory_write(
                record_key,
                conversation_id,
                user_message_id,
                assistant_message_id,
                source,
            )
            return record_key
        except Exception:
            _LOG.warning("Native grow observation creation failed", exc_info=True)
            return None

    def finish_native_grow(
        self,
        record_key: str | None,
        outcome: str,
        receipt: dict[str, object] | None = None,
        error: str = "",
    ) -> None:
        if not record_key:
            return
        try:
            self.storage.finish_native_memory_write(
                record_key,
                outcome,
                receipt,
                safe_error(error),
            )
        except Exception:
            _LOG.warning("Native grow observation update failed", exc_info=True)

    def write_detail(self, record_id: str) -> dict[str, object] | None:
        if record_id.startswith(("local-reply:", "local-organizer:")):
            record = self.storage.local_memory_write_detail(record_id)
            if record is None:
                return None
            return {**self._write_summary(record), "local_receipt": self._json(record.get("ob_receipt"), {}),
                    "reason": safe_error(record.get("last_error") or ""), "evidence": self._evidence(str(record["conversation_id"]), self._json(record.get("source_message_ids"), [])),
                    "memories": [], "attempts": [], "jobs": []}
        if record_id.startswith("native-grow:"):
            record = self.storage.get_native_memory_write(
                record_id.removeprefix("native-grow:")
            )
            if record is None:
                return None
            row = {
                "record_id": record_id,
                "record_kind": "native_grow",
                "mode": "native",
                "attempt_count": 1,
                "plan_json": None,
                "ob_receipt": record.get("receipt_json"),
                **record,
            }
            source_ids = [
                int(record["user_message_id"]),
                int(record["assistant_message_id"]),
            ]
            receipt = self._json(record.get("receipt_json"), {})
            return {
                **self._write_summary(row),
                "writer_route": None,
                "decision": None,
                "reason": (
                    "OB 已返回可验证的原生 grow 回执"
                    if record.get("outcome") == "written"
                    else safe_error(record.get("last_error") or "")
                ),
                "memories": [],
                "jobs": [{
                    "status": record["status"],
                    "source_message_ids": source_ids,
                    "ob_tool": "grow",
                    "receipt": self._public_receipt(receipt),
                    "error": safe_error(record.get("last_error") or ""),
                    "created_at": record["created_at"],
                    "updated_at": record["updated_at"],
                }],
                "attempts": [],
                "evidence": self._evidence(str(record["conversation_id"]), source_ids),
                "evidence_status": "source_messages",
            }
        if record_id.startswith("task:"):
            task_key = record_id.removeprefix("task:")
            task = self.storage.get_memory_write_task(task_key)
            if task is None:
                return None
            row = {"record_id": record_id, "record_kind": "task", **task}
            plan = self._json(task.get("plan_json"), {})
            job_keys = self._json(task.get("job_keys"), [])
            attempts = self.storage.memory_write_attempts(task_key)
            source_ids = self._source_ids(plan, attempts)
            evidence = self._evidence(str(task["conversation_id"]), source_ids)
            return {
                **self._write_summary(row),
                "writer_route": self._public_route(self._json(task.get("writer_route"), {})),
                "decision": plan.get("decision") if isinstance(plan, dict) else None,
                "reason": (
                    plan.get("reason") if isinstance(plan, dict)
                    else None
                ) or safe_error(task.get("last_error") or "") or task.get("outcome"),
                "memories": plan.get("memories", []) if isinstance(plan, dict) else [],
                "jobs": [self._public_job(job) for job in self.storage.memory_write_jobs_by_keys(job_keys)],
                "attempts": [self._public_attempt(attempt) for attempt in attempts],
                "evidence": evidence,
                "evidence_status": "source_messages" if source_ids else "boundary_only",
            }
        if record_id.startswith("legacy-job:"):
            job = self.storage.get_memory_write_job(record_id.removeprefix("legacy-job:"))
            if job is None:
                return None
            source_ids = self._json(job.get("source_message_ids"), [])
            row = {"record_id": record_id, "record_kind": "legacy_job", **job}
            return {
                **self._write_summary(row),
                "writer_route": None,
                "decision": None,
                "reason": safe_error(job.get("last_error") or ""),
                "memories": [],
                "jobs": [self._public_job(job)],
                "attempts": [],
                "evidence": self._evidence(str(job["conversation_id"]), source_ids),
                "evidence_status": "source_messages" if source_ids else "unavailable",
            }
        return None

    @staticmethod
    def _write_summary(row: dict[str, object]) -> dict[str, object]:
        if row.get("record_kind") in {"local_reply","local_organizer"}:
            receipt = MemoryObservability._json(row.get("ob_receipt"), {})
            return {"id": row["record_id"], "record_kind": row["record_kind"], "conversation_id": row["conversation_id"],
                    "user_message_id": row.get("user_message_id"), "assistant_message_id": row.get("assistant_message_id"),
                    "mode": row["mode"], "target_storage": "sqlite", "status": row["status"], "outcome": row["outcome"],
                    "title": "实时记忆关联" if row["record_kind"] == "local_reply" else ("历史追赶" if row["mode"] == "catchup" else "后台整理"),
                    "memory_count": len(receipt.get("memory_ids", [])) if row["record_kind"] == "local_reply" else receipt.get("changed_count", 0),
                    "memory_types": [], "attempt_count": 1, "created_at": row["created_at"], "updated_at": row["updated_at"]}
        plan = MemoryObservability._json(row.get("plan_json"), {})
        memories = plan.get("memories", []) if isinstance(plan, dict) else []
        first = memories[0] if memories and isinstance(memories[0], dict) else {}
        memory_types = list(dict.fromkeys(
            str(value)
            for memory in memories if isinstance(memory, dict)
            for value in memory.get("domain", []) if isinstance(value, str) and value
        ))
        return {
            "id": row["record_id"],
            "record_kind": row["record_kind"],
            "conversation_id": row["conversation_id"],
            "user_message_id": row.get("user_message_id"),
            "assistant_message_id": row.get("assistant_message_id"),
            "mode": row["mode"],
            "target_storage": "ombre_brain",
            "status": row["status"],
            "outcome": MemoryObservability._public_outcome(row),
            "title": (
                "原生 grow 写入"
                if row.get("record_kind") == "native_grow"
                else first.get("title") if isinstance(first, dict) else None
            ),
            "memory_count": (
                MemoryObservability._json(row.get("ob_receipt"), {}).get("item_count", 0)
                if row.get("record_kind") == "native_grow"
                else len(memories)
            ),
            "memory_types": memory_types,
            "attempt_count": row["attempt_count"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _public_outcome(row: dict[str, object]) -> object:
        outcome = row.get("outcome")
        if row.get("record_kind") == "task" and outcome == "ob_failed":
            return "result_uncertain"
        return outcome

    @staticmethod
    def _source_ids(plan: object, attempts: list[dict[str, object]]) -> list[int]:
        values: list[int] = []
        if isinstance(plan, dict):
            for memory in plan.get("memories", []):
                if isinstance(memory, dict):
                    values.extend(item for item in memory.get("source_message_ids", []) if isinstance(item, int))
        for attempt in attempts:
            values.extend(
                item for item in MemoryObservability._json(attempt.get("evidence_message_ids"), [])
                if isinstance(item, int)
            )
        return list(dict.fromkeys(values))

    def _evidence(self, conversation_id: str, message_ids: list[int]) -> list[dict[str, object]]:
        return [
            {
                "id": row["id"], "role": row["role"], "text": row["text"],
                "created_at": row["created_at"],
            }
            for row in self.storage.messages_by_ids(conversation_id, message_ids)
        ]

    @staticmethod
    def _public_route(route: object) -> dict[str, object] | None:
        if not isinstance(route, dict):
            return None
        return {key: route.get(key) for key in ("provider_id", "profile_id", "model")}

    @staticmethod
    def _public_job(job: dict[str, object]) -> dict[str, object]:
        receipt = MemoryObservability._json(job.get("ob_receipt"), {})
        return {
            "status": job["status"],
            "source_message_ids": MemoryObservability._json(job.get("source_message_ids"), []),
            "ob_tool": job.get("ob_tool"),
            "receipt": MemoryObservability._public_receipt(receipt),
            "error": safe_error(job.get("last_error") or ""),
            "created_at": job["created_at"],
            "updated_at": job["updated_at"],
        }

    @staticmethod
    def _public_attempt(attempt: dict[str, object]) -> dict[str, object]:
        plan = MemoryObservability._json(attempt.get("plan_json"), {})
        receipt = MemoryObservability._json(attempt.get("ob_receipt"), {})
        return {
            "attempt_number": attempt["attempt_number"],
            "writer_route": MemoryObservability._public_route(
                MemoryObservability._json(attempt.get("writer_route"), {})
            ),
            "status": attempt["status"],
            "decision": attempt.get("decision"),
            "reason": attempt.get("reason"),
            "evidence_message_ids": MemoryObservability._json(attempt.get("evidence_message_ids"), []),
            "memories": plan.get("memories", []) if isinstance(plan, dict) else [],
            "ob_tool": attempt.get("ob_tool"),
            "receipt": MemoryObservability._public_receipt(receipt),
            "error": safe_error(attempt.get("last_error") or ""),
            "started_at": attempt["started_at"],
            "completed_at": attempt["completed_at"],
        }

    @staticmethod
    def _public_receipt(receipt: object) -> dict[str, object]:
        if not isinstance(receipt, dict):
            return {}
        result = {
            key: receipt.get(key)
            for key in (
                "tool", "success", "bucket_id", "bucket_ids", "duplicate",
                "policy_version", "item_count", "created_count", "merged_count",
                "batch_id",
            )
            if key in receipt
        }
        items = receipt.get("items")
        if isinstance(items, list):
            result["items"] = [
                {
                    key: item.get(key)
                    for key in ("bucket_id", "fingerprint", "action", "duplicate")
                    if isinstance(item, dict) and key in item
                }
                for item in items if isinstance(item, dict)
            ]
        return result
