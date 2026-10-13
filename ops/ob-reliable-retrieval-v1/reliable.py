"""Machine-only reliable recall for automatic callers.

Candidate retrieval, evidence admission, and final ranking are deliberately
separate.  Admission means query relevance only; it never proves that stored
content is historically true.
"""

from __future__ import annotations

import hashlib
import json

from errors import ToolInputError
from ombrebrain.policy.surfacing import SurfacePolicyVM

from .. import _runtime as rt
from .._common import check_query_size
from ..plan.core import is_letter_bucket
from .evidence import admit_direct_memory
from .search import _is_archived, _semantic_diagnostics, _semantic_scores


SCHEMA = 1
TOOL = "breath_reliable"
CONTRACT_SCOPE = "retrieval_relevance_only"
_POLICY = SurfacePolicyVM.default()
_PRIVATE_TYPES = {"feel", "plan", "letter", "self", "i"}
_REASON_ORDER = {
    "literal": 0,
    "semantic_high": 1,
    "semantic_with_anchor": 2,
    "lexical_anchors": 3,
}


def _result_key(candidate: dict) -> tuple:
    admission = candidate["admission"]
    score = admission["semantic_score"]
    return (
        _REASON_ORDER.get(admission["reason"], 99),
        -admission["lexical_support"],
        -(score if isinstance(score, float) else 0.0),
        candidate["candidate_rank"],
    )


def build_contract(
    query: str,
    buckets: list[dict],
    vector_scores: dict[str, float],
    semantic_diagnostics: dict,
    max_results: int,
) -> dict:
    """Apply automatic policy, direct-evidence admission, then evidence ranking."""
    candidates: list[dict] = []
    admitted: list[tuple[dict, dict]] = []
    omitted_by_policy = 0
    omitted_malformed = 0
    seen_ids: set[str] = set()

    semantic_available = bool(semantic_diagnostics.get("semantic_available"))
    for candidate_rank, bucket in enumerate(buckets, start=1):
        if not isinstance(bucket, dict):
            omitted_malformed += 1
            continue
        bucket_id = str(bucket.get("id") or "").strip()
        if not bucket_id or bucket_id in seen_ids:
            omitted_malformed += 1
            continue
        seen_ids.add(bucket_id)
        metadata = bucket.get("metadata")
        if metadata is None:
            metadata = {}
        elif not isinstance(metadata, dict):
            omitted_malformed += 1
            continue

        policy = _POLICY.evaluate_bucket(bucket, mode="automatic")
        bucket_type = str(metadata.get("type") or "dynamic").strip().lower()
        policy_reasons = list(policy.reasons)
        if _is_archived(bucket):
            policy_reasons.append("archived")
        if is_letter_bucket(bucket) or bucket_type in _PRIVATE_TYPES:
            policy_reasons.append("private_type")
        policy_reasons = list(dict.fromkeys(policy_reasons))

        score = vector_scores.get(bucket_id) if semantic_available else None
        if policy_reasons:
            omitted_by_policy += 1
            admission = {
                "status": "rejected",
                "reason": "policy:" + ",".join(policy_reasons),
                "lexical_support": 0,
                "semantic_score": round(float(score), 6) if score is not None else None,
            }
        else:
            decision = admit_direct_memory(query, bucket, semantic_score=score)
            admission = {
                "status": "admitted" if decision.allowed else "rejected",
                "reason": decision.reason,
                "lexical_support": decision.lexical_support,
                "semantic_score": round(decision.semantic_score, 6) if score is not None else None,
            }

        content = bucket.get("content")
        if admission["status"] == "admitted" and (
            not isinstance(content, str) or not content.strip()
        ):
            admission = {**admission, "status": "rejected", "reason": "empty_content"}

        candidate = {
            "bucket_id": bucket_id,
            "candidate_rank": candidate_rank,
            "admission": admission,
        }
        candidates.append(candidate)
        if admission["status"] == "admitted":
            admitted.append((candidate, bucket))

    admitted.sort(key=lambda item: _result_key(item[0]))
    results = []
    for result_rank, (candidate, bucket) in enumerate(admitted[:max_results], start=1):
        results.append({
            "bucket_id": candidate["bucket_id"],
            "candidate_rank": candidate["candidate_rank"],
            "result_rank": result_rank,
            "admission": candidate["admission"],
            "historical_fact_proof": False,
            "content": bucket["content"],
        })

    return {
        "schema": SCHEMA,
        "tool": TOOL,
        "mode": "automatic",
        "contract_scope": CONTRACT_SCOPE,
        "query_hash": hashlib.sha256(query.encode("utf-8", errors="replace")).hexdigest()[:12],
        "semantic_capability": {
            "status": "available" if semantic_available else "unavailable",
            "available": semantic_available,
            "engine": semantic_diagnostics.get("engine") or {},
        },
        "counts": {
            "recalled": len(buckets),
            "eligible": len(candidates),
            "admitted": len(admitted),
            "returned": len(results),
            "omitted_by_policy": omitted_by_policy,
            "omitted_malformed": omitted_malformed,
        },
        "candidates": candidates,
        "results": results,
    }


async def dispatch(query: str, max_results: int = 5) -> str:
    query = str(query or "").strip()
    error = check_query_size(query)
    if error:
        raise ToolInputError(error)
    if not query:
        raise ToolInputError("query is required")
    try:
        max_results = int(max_results)
    except (TypeError, ValueError):
        raise ToolInputError("max_results must be an integer") from None
    max_results = min(10, max(1, max_results))
    candidate_limit = min(50, max(20, max_results * 5))

    vector_scores, semantic_notice = await _semantic_scores(query, top_k=50)
    diagnostics = _semantic_diagnostics(query, vector_scores, semantic_notice)
    search_kwargs = {
        "limit": candidate_limit,
        "domain_filter": None,
        "query_valence": None,
        "query_arousal": None,
        "vector_scores": vector_scores,
    }
    try:
        try:
            buckets = await rt.bucket_mgr.search(
                query, include_archive=False, **search_kwargs
            )
        except TypeError as exc:
            if "include_archive" not in str(exc):
                raise
            buckets = await rt.bucket_mgr.search(query, **search_kwargs)
    except Exception as exc:
        if rt.logger:
            rt.logger.error("Reliable memory candidate recall failed: %s", exc)
        raise ToolInputError("Reliable memory retrieval unavailable") from None

    if not isinstance(buckets, list):
        raise ToolInputError("Reliable memory candidate response is invalid")
    contract = build_contract(query, buckets, vector_scores, diagnostics, max_results)
    if rt.logger:
        rt.logger.info(
            "op=breath_reliable query_hash=%s recalled=%s admitted=%s returned=%s",
            contract["query_hash"],
            contract["counts"]["recalled"],
            contract["counts"]["admitted"],
            contract["counts"]["returned"],
        )
    return json.dumps(contract, ensure_ascii=False, sort_keys=True)
