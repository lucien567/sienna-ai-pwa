"""Human-gated local review ledger for OB's native I candidate and promotion flow."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Awaitable, Callable
from pathlib import Path

from server.review_evidence import checked_source, source_manifest
from server.storage import ChatStorage


_ASPECTS = frozenset({"nature", "values", "patterns", "limits", "becoming", "uncertainty", "stance"})
_REVIEW_ID = re.compile(r"^[0-9a-f]{20}$")
_BUCKET_ID = re.compile(r"^(?:[0-9a-f]{12}|[0-9a-f]{32})$")
_CANDIDATE_REPLY = re.compile(r"^🌱 我觉得 (?:\[[a-z]+\] )?→([0-9a-f]{12}|[0-9a-f]{32})\n")
_PROMOTION_REPLY = re.compile(r"^🪞I (?:\[[a-z]+\] )?→([0-9a-f]{12}|[0-9a-f]{32})\n")
ITool = Callable[[str, dict[str, object]], Awaitable[str]]


def _save_once(path: Path, document: dict[str, object]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as output:
        json.dump(document, output, ensure_ascii=False, sort_keys=True, indent=2)
        output.write("\n")
    return path


def _read(review_dir: Path, review_id: str, stage: str) -> dict[str, object]:
    if not _REVIEW_ID.fullmatch(review_id):
        raise ValueError("invalid review ID")
    result = json.loads((review_dir / f"i-{review_id}-{stage}.json").read_text(encoding="utf-8"))
    if not isinstance(result, dict) or result.get("review_id") != review_id:
        raise ValueError("review artifact is invalid")
    return result


def _draft(review_dir: Path, review_id: str) -> dict[str, object]:
    draft = _read(review_dir, review_id, "draft")
    identity = dict(draft)
    identity.pop("review_id", None)
    canonical = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:20] != review_id:
        raise ValueError("review draft was modified")
    return draft


def draft_i_proposal(storage: ChatStorage, review_dir: Path, request: dict[str, object]) -> str:
    conversation_id, messages, quotes = checked_source(storage, request)
    statement, aspect, supersedes = (
        request.get("statement"), request.get("aspect"), request.get("supersedes", "")
    )
    reason = request.get("reason")
    if not isinstance(statement, str) or not 5 <= len(statement.strip()) <= 2_000:
        raise ValueError("I candidate needs a bounded statement")
    if not isinstance(aspect, str) or aspect not in _ASPECTS:
        raise ValueError("I aspect is not supported by OB 3.6.14")
    if not isinstance(supersedes, str) or (supersedes and not _BUCKET_ID.fullmatch(supersedes)):
        raise ValueError("supersedes must be an OB bucket ID")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 1_000:
        raise ValueError("proposal needs a concise reason")
    identity = {
        "schema": 1, "kind": "i_proposal", "status": "pending_sienna_review",
        "statement": statement.strip(), "aspect": aspect, "supersedes": supersedes,
        "reason": reason.strip(), "conversation_id": conversation_id,
        "source_messages": source_manifest(messages), "quotes": quotes,
        "fact_status": "human_review_required",
    }
    canonical = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    review_id = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:20]
    path = review_dir / f"i-{review_id}-draft.json"
    if path.exists():
        _draft(review_dir, review_id)
        return review_id
    _save_once(path, {**identity, "review_id": review_id})
    return review_id


def _source_unchanged(storage: ChatStorage, draft: dict[str, object]) -> None:
    request = {
        "conversation_id": draft["conversation_id"],
        "source_message_ids": [item["id"] for item in draft["source_messages"]],
        "quotes": [{"message_id": item["message_id"], "text": item["text"]} for item in draft["quotes"]],
    }
    _, messages, quotes = checked_source(storage, request)
    if source_manifest(messages) != draft["source_messages"] or quotes != draft["quotes"]:
        raise ValueError("canonical evidence changed; prepare a new draft")


def record_i_approval(
    storage: ChatStorage,
    review_dir: Path,
    review_id: str,
    stage: str,
    approval_conversation_id: str,
    approval_message_id: int,
) -> Path:
    """An exact Sienna message is required; model discussion is never consent."""
    if stage not in {"candidate", "promotion"}:
        raise ValueError("invalid approval stage")
    if not isinstance(approval_message_id, int) or isinstance(approval_message_id, bool):
        raise ValueError("invalid approval message ID")
    draft = _draft(review_dir, review_id)
    _source_unchanged(storage, draft)
    if stage == "promotion":
        _read(review_dir, review_id, "candidate-result")
    messages = storage.evidence_messages(approval_conversation_id, [approval_message_id])
    expected = f"确认人格{'候选' if stage == 'candidate' else '晋升'} {review_id}"
    if (
        len(messages) != 1 or messages[0]["role"] != "user"
        or messages[0]["sender_id"] != "sienna"
        or str(messages[0]["text"]).strip() != expected
    ):
        raise ValueError("Sienna's exact stage-specific approval is missing")
    if stage == "promotion":
        first = _read(review_dir, review_id, "candidate-approval")
        if approval_message_id <= first["message_id"]:
            raise ValueError("promotion needs a later separate approval")
    return _save_once(review_dir / f"i-{review_id}-{stage}-approval.json", {
        "review_id": review_id, "stage": stage,
        "conversation_id": approval_conversation_id,
        "message_id": approval_message_id,
        "message_sha256": hashlib.sha256(str(messages[0]["text"]).encode("utf-8")).hexdigest(),
        "created_at": messages[0]["created_at"],
    })


def _approval_unchanged(storage: ChatStorage, approval: dict[str, object]) -> None:
    messages = storage.evidence_messages(str(approval["conversation_id"]), [int(approval["message_id"])])
    if (
        len(messages) != 1 or messages[0]["role"] != "user"
        or messages[0]["sender_id"] != "sienna"
        or str(messages[0]["text"]).strip() != f"确认人格{'候选' if approval['stage'] == 'candidate' else '晋升'} {approval['review_id']}"
        or hashlib.sha256(str(messages[0]["text"]).encode("utf-8")).hexdigest() != approval["message_sha256"]
    ):
        raise ValueError("approval message changed")


async def publish_i_candidate(
    storage: ChatStorage, review_dir: Path, review_id: str, tool: ITool,
) -> dict[str, object]:
    draft = _draft(review_dir, review_id)
    _source_unchanged(storage, draft)
    approval = _read(review_dir, review_id, "candidate-approval")
    if approval.get("stage") != "candidate":
        raise ValueError("candidate approval artifact is invalid")
    _approval_unchanged(storage, approval)
    _save_once(review_dir / f"i-{review_id}-candidate-attempt.json", {
        "review_id": review_id, "status": "submitted", "operation": "candidate",
    })
    # Passing supersedes here would immediately dispute the old formal I.
    response = await tool("I", {"content": draft["statement"], "aspect": draft["aspect"]})
    match = _CANDIDATE_REPLY.match(response) if isinstance(response, str) and "⚠️" not in response else None
    if not match:
        raise RuntimeError("I candidate outcome is uncertain; inspect OB before any retry")
    result = {"review_id": review_id, "status": "candidate", "bucket_id": match[1],
              "response_sha256": hashlib.sha256(response.encode("utf-8")).hexdigest()}
    _save_once(review_dir / f"i-{review_id}-candidate-result.json", result)
    return result


async def promote_i_candidate(
    storage: ChatStorage, review_dir: Path, review_id: str, tool: ITool,
) -> dict[str, object]:
    draft = _draft(review_dir, review_id)
    _source_unchanged(storage, draft)
    candidate = _read(review_dir, review_id, "candidate-result")
    if not isinstance(candidate.get("bucket_id"), str) or not _BUCKET_ID.fullmatch(candidate["bucket_id"]):
        raise ValueError("candidate bucket ID is invalid")
    approval = _read(review_dir, review_id, "promotion-approval")
    if approval.get("stage") != "promotion":
        raise ValueError("promotion approval artifact is invalid")
    _approval_unchanged(storage, approval)
    _save_once(review_dir / f"i-{review_id}-promotion-attempt.json", {
        "review_id": review_id, "status": "submitted", "operation": "promotion",
        "candidate_bucket_id": candidate["bucket_id"],
    })
    response = await tool("I", {
        "promote": candidate["bucket_id"], "content": draft["statement"],
        "supersedes": draft["supersedes"],
    })
    match = _PROMOTION_REPLY.match(response) if isinstance(response, str) and "⚠️" not in response else None
    if not match:
        raise RuntimeError("I promotion outcome is uncertain; inspect OB before any retry")
    result = {"review_id": review_id, "status": "promoted", "bucket_id": match[1],
              "candidate_bucket_id": candidate["bucket_id"], "supersedes": draft["supersedes"],
              "response_sha256": hashlib.sha256(response.encode("utf-8")).hexdigest()}
    _save_once(review_dir / f"i-{review_id}-promotion-result.json", result)
    return result
