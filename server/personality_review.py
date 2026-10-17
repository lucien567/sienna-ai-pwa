"""Evidence-bound autonomous I candidates and Sienna-gated promotion."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path

from server.review_evidence import checked_source, source_manifest
from server.storage import ChatStorage


_ASPECTS = frozenset({"nature", "values", "patterns", "limits", "becoming", "uncertainty", "stance"})
_REVIEW_ID = re.compile(r"^[0-9a-f]{20}$")
_BUCKET_ID = re.compile(r"^(?:[0-9a-f]{12}|[0-9a-f]{32})$")
_CANDIDATE_REPLY = re.compile(r"^🌱 我觉得 (?:\[[a-z]+\] )?→([0-9a-f]{12}|[0-9a-f]{32})\n")
_PROMOTION_REPLY = re.compile(r"^🪞I (?:\[[a-z]+\] )?→([0-9a-f]{12}|[0-9a-f]{32})\n")
ITool = Callable[[str, dict[str, object]], Awaitable[str]]
IInspect = Callable[[str], Awaitable[dict[str, object]]]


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
    expected = str(identity.pop("identity_sha256", ""))
    canonical = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    if expected:
        if expected != digest:
            raise ValueError("review draft was modified")
    elif digest[:20] != review_id:  # compatibility with pre-autonomy drafts
        raise ValueError("review draft was modified")
    return draft


def _candidate_key(statement: str, aspect: str) -> str:
    normalized = " ".join(statement.split()).casefold()
    return hashlib.sha256(f"{aspect}\0{normalized}".encode("utf-8")).hexdigest()


def draft_i_proposal(storage: ChatStorage, review_dir: Path, request: dict[str, object]) -> str:
    """Create one evidence-bound autonomous candidate draft."""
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
    if not any(quote["role"] == "assistant" for quote in quotes):
        raise ValueError("I candidate needs a verbatim Lucien quote")
    key = _candidate_key(statement.strip(), aspect)
    review_id = key[:20]
    identity = {
        "schema": 2, "kind": "i_candidate", "status": "autonomous_candidate",
        "candidate_key": key, "statement": statement.strip(), "aspect": aspect,
        # Retained only for a later human-reviewed promotion. Sending it while
        # creating the candidate would immediately dispute an existing formal I.
        "supersedes": supersedes, "reason": reason.strip(),
        "conversation_id": conversation_id, "source_messages": source_manifest(messages),
        "quotes": quotes, "fact_status": "candidate_not_formal_personality",
    }
    canonical = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    document = {**identity, "identity_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
                "review_id": review_id}
    path = review_dir / f"i-{review_id}-draft.json"
    if path.exists():
        _draft(review_dir, review_id)
        return review_id
    _save_once(path, document)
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


async def publish_i_candidate(
    storage: ChatStorage, review_dir: Path, review_id: str, tool: ITool,
) -> dict[str, object]:
    """Publish an ordinary native I candidate without human approval."""
    draft = _draft(review_dir, review_id)
    _source_unchanged(storage, draft)
    result_path = review_dir / f"i-{review_id}-candidate-result.json"
    if result_path.exists():
        return _read(review_dir, review_id, "candidate-result")
    if (review_dir / f"i-{review_id}-candidate-attempt.json").exists():
        raise RuntimeError("I candidate outcome is uncertain; inspect OB before any retry")
    _save_once(review_dir / f"i-{review_id}-candidate-attempt.json", {
        "review_id": review_id, "status": "submitted", "operation": "candidate",
    })
    response = await tool("sienna_i_candidate", {
        "content": draft["statement"], "aspect": draft["aspect"], "review_id": review_id,
    })
    match = _CANDIDATE_REPLY.match(response) if isinstance(response, str) and "⚠️" not in response else None
    if not match:
        raise RuntimeError("I candidate outcome is uncertain; inspect OB before any retry")
    result = {"review_id": review_id, "status": "candidate", "bucket_id": match[1],
              "response_sha256": hashlib.sha256(response.encode("utf-8")).hexdigest()}
    _save_once(result_path, result)
    return result


async def refresh_i_candidate(
    review_dir: Path, review_id: str, inspect: IInspect,
) -> dict[str, object]:
    """Refresh dream witnesses and create a proposal only when eligible."""
    draft = _draft(review_dir, review_id)
    candidate = _read(review_dir, review_id, "candidate-result")
    bucket_id = str(candidate.get("bucket_id") or "")
    if not _BUCKET_ID.fullmatch(bucket_id):
        raise ValueError("candidate bucket ID is invalid")
    status = await inspect(bucket_id)
    if status.get("bucket_id") != bucket_id:
        raise RuntimeError("I candidate inspection does not match the requested bucket")
    if status.get("stage") == "promoted":
        return status
    if status.get("stage") != "candidate":
        raise RuntimeError("I candidate is no longer eligible for review")
    dates = status.get("dream_dates")
    threshold = status.get("promotion_threshold")
    if not isinstance(dates, list) or any(not isinstance(value, str) for value in dates):
        raise RuntimeError("I candidate witness contract is invalid")
    if isinstance(threshold, bool) or not isinstance(threshold, int) or threshold < 1:
        raise RuntimeError("I candidate threshold contract is invalid")
    if status.get("promotion_ready") is not True:
        return status
    path = review_dir / f"i-{review_id}-promotion-proposal.json"
    proposal = {
        "review_id": review_id, "status": "awaiting_sienna_promotion_review",
        "candidate_bucket_id": bucket_id, "statement": draft["statement"],
        "aspect": draft["aspect"], "reason": draft["reason"],
        "conversation_id": draft["conversation_id"],
        "source_messages": draft["source_messages"], "quotes": draft["quotes"],
        "dream_dates": dates, "promotion_threshold": threshold,
        "supersedes": draft["supersedes"],
        "witness_note": "dream witnesses establish eligibility, not personality truth",
    }
    if path.exists():
        existing = _read(review_dir, review_id, "promotion-proposal")
        if existing != proposal:
            raise RuntimeError("promotion proposal changed; inspect before continuing")
    else:
        _save_once(path, proposal)
    return proposal


def record_promotion_decision(
    review_dir: Path, review_id: str, decision: str, confirmation: str,
) -> dict[str, object]:
    if decision not in {"approve", "postpone", "reject"}:
        raise ValueError("invalid promotion decision")
    _read(review_dir, review_id, "promotion-proposal")
    if decision == "approve" and confirmation.strip() != f"确认人格晋升 {review_id}":
        raise ValueError("Sienna's explicit promotion confirmation is missing")
    if decision != "approve" and confirmation.strip():
        raise ValueError("only approval accepts a confirmation phrase")
    path = review_dir / f"i-{review_id}-promotion-{decision}.json"
    if path.exists():
        return _read(review_dir, review_id, f"promotion-{decision}")
    if (review_dir / f"i-{review_id}-promotion-reject.json").exists():
        raise ValueError("rejected promotion needs a new candidate, not silent reversal")
    if any((review_dir / f"i-{review_id}-{suffix}.json").exists() for suffix in (
        "promotion-approve", "promotion-attempt", "promotion-result",
    )):
        raise ValueError("approved promotion decision cannot be changed")
    record = {
        "review_id": review_id, "decision": decision, "source": "authenticated_settings",
        "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "confirmation_sha256": hashlib.sha256(confirmation.encode("utf-8")).hexdigest()
        if confirmation else "",
    }
    _save_once(path, record)
    return record


async def promote_i_candidate(
    storage: ChatStorage, review_dir: Path, review_id: str, tool: ITool,
) -> dict[str, object]:
    draft = _draft(review_dir, review_id)
    _source_unchanged(storage, draft)
    proposal = _read(review_dir, review_id, "promotion-proposal")
    approval = _read(review_dir, review_id, "promotion-approve")
    if approval.get("decision") != "approve":
        raise ValueError("promotion approval artifact is invalid")
    candidate = _read(review_dir, review_id, "candidate-result")
    bucket_id = str(candidate.get("bucket_id") or "")
    if proposal.get("candidate_bucket_id") != bucket_id or not _BUCKET_ID.fullmatch(bucket_id):
        raise ValueError("candidate bucket ID is invalid")
    result_path = review_dir / f"i-{review_id}-promotion-result.json"
    if result_path.exists():
        return _read(review_dir, review_id, "promotion-result")
    if (review_dir / f"i-{review_id}-promotion-attempt.json").exists():
        raise RuntimeError("I promotion outcome is uncertain; inspect OB before any retry")
    _save_once(review_dir / f"i-{review_id}-promotion-attempt.json", {
        "review_id": review_id, "status": "submitted", "operation": "promotion",
        "candidate_bucket_id": bucket_id,
    })
    response = await tool("sienna_i_promote", {
        "promote": bucket_id, "content": draft["statement"],
        "supersedes": draft["supersedes"], "review_id": review_id,
    })
    match = _PROMOTION_REPLY.match(response) if isinstance(response, str) and "⚠️" not in response else None
    if not match:
        raise RuntimeError("I promotion outcome is uncertain; inspect OB before any retry")
    result = {"review_id": review_id, "status": "promoted", "bucket_id": match[1],
              "candidate_bucket_id": bucket_id, "supersedes": draft["supersedes"],
              "response_sha256": hashlib.sha256(response.encode("utf-8")).hexdigest()}
    _save_once(result_path, result)
    return result


def list_personality_reviews(review_dir: Path) -> list[dict[str, object]]:
    reviews = []
    paths = sorted(review_dir.glob("i-*-draft.json")) if review_dir.exists() else []
    for path in paths:
        review_id = path.name.removeprefix("i-").removesuffix("-draft.json")
        try:
            draft = _draft(review_dir, review_id)
            candidate = _read(review_dir, review_id, "candidate-result")
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        proposal_path = review_dir / f"i-{review_id}-promotion-proposal.json"
        proposal = _read(review_dir, review_id, "promotion-proposal") if proposal_path.exists() else None
        if (review_dir / f"i-{review_id}-promotion-result.json").exists():
            state = "promoted"
        elif (review_dir / f"i-{review_id}-promotion-reject.json").exists():
            state = "rejected"
        elif (review_dir / f"i-{review_id}-promotion-approve.json").exists():
            state = "approved_pending_result"
        elif (review_dir / f"i-{review_id}-promotion-postpone.json").exists():
            state = "postponed"
        elif proposal is not None:
            state = "awaiting_sienna"
        else:
            state = "dreaming"
        reviews.append({
            "review_id": review_id, "state": state, "statement": draft["statement"],
            "aspect": draft["aspect"], "reason": draft["reason"],
            "candidate_bucket_id": candidate["bucket_id"],
            "source_message_ids": [item["id"] for item in draft["source_messages"]],
            "dream_dates": proposal.get("dream_dates", []) if proposal else [],
            "promotion_threshold": proposal.get("promotion_threshold", 3) if proposal else 3,
            "supersedes": draft["supersedes"],
        })
    return reviews
