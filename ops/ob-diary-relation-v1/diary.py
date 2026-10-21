"""Sienna diary contract v2: exact diary identity plus conservative relations."""

import asyncio
import hashlib
import json
import math
import re

from bucket_manager import _filesystem_turn
from errors import ToolInputError
from ombrebrain.storage.quote_store import normalize_quotes
from ombrebrain.storage.relation_store import (
    AUTO_RELATED_MIN_SCORE,
    merge_auto_links,
    normalize_relation_links,
)
from ombrebrain.storage.source_store import normalize_source_ranges
from utils import MEMORY_TITLE_MAX_CHARS, normalize_memory_title

from . import _runtime as rt
from ._common import check_content_size, check_grow_input_size, check_metadata_size


_BUCKET_ID = re.compile(r"[a-f0-9]{12,64}")
_MAX_RELATION_CANDIDATES = 5
_RELATION_VECTOR_WAIT_SECONDS = 4.0
_RELATION_VECTOR_POLL_SECONDS = 0.05


def _relation_candidates(value):
    """Optional relation hints must never make the diary write fail."""
    if not isinstance(value, list):
        return []
    clean = []
    for item in value:
        if (
            isinstance(item, str)
            and _BUCKET_ID.fullmatch(item)
            and item not in clean
        ):
            clean.append(item)
        if len(clean) >= _MAX_RELATION_CANDIDATES:
            break
    return clean


def _eligible_diary(metadata):
    metadata = metadata or {}
    return (
        metadata.get("source_tool") == "sienna_diary"
        and str(metadata.get("type") or "dynamic").strip().lower() != "archived"
        and not metadata.get("deleted_at")
        and not metadata.get("tombstone")
    )


async def _wait_for_source_vector(bucket_id, engine):
    """Wait only for the content-vector job already queued by bucket creation."""
    outbox = getattr(rt.bucket_mgr, "embedding_outbox", None)
    is_pending = getattr(outbox, "is_pending", None)
    if (
        not outbox
        or not getattr(outbox, "running", False)
        or not callable(is_pending)
    ):
        return None
    retry_base = float(
        getattr(outbox, "retry_base_seconds", _RELATION_VECTOR_WAIT_SECONDS + 1)
    )
    wait_seconds = min(
        _RELATION_VECTOR_WAIT_SECONDS,
        max(0.0, retry_base - _RELATION_VECTOR_POLL_SECONDS),
    )
    deadline = asyncio.get_running_loop().time() + wait_seconds
    while True:
        pending = bool(is_pending(bucket_id))
        vector = await engine.get_embedding(bucket_id)
        if vector:
            return vector
        remaining = deadline - asyncio.get_running_loop().time()
        if not pending or remaining <= 0:
            return None
        await asyncio.sleep(min(_RELATION_VECTOR_POLL_SECONDS, remaining))


async def _link_related_diaries(bucket_id, candidate_ids, wait_for_source=False):
    """Link diary candidates as related_to using existing local vectors only.

    Native same_event/continuation inference also relies on creation-time proximity,
    which is not event evidence. This path therefore never emits those types.
    """
    if not candidate_ids:
        return {"status": "not_requested", "checked": 0, "linked": 0, "failed": 0}
    engine = getattr(rt, "embedding_engine", None)
    if not engine or not getattr(engine, "enabled", False):
        return {"status": "unavailable", "checked": 0, "linked": 0, "failed": 0}
    try:
        source_vector = await engine.get_embedding(bucket_id)
        if not source_vector and wait_for_source:
            source_vector = await _wait_for_source_vector(bucket_id, engine)
    except Exception:  # relation failure must not change diary success
        rt.logger.warning("diary relation source vector unavailable: %s", bucket_id)
        return {"status": "failed", "checked": 0, "linked": 0, "failed": 1}
    if not source_vector:
        return {"status": "unavailable", "checked": 0, "linked": 0, "failed": 0}

    checked = linked = unchanged = failed = 0
    for target_id in candidate_ids:
        if target_id == bucket_id:
            continue
        try:
            target = await rt.bucket_mgr.get(target_id)
        except Exception:
            failed += 1
            rt.logger.warning("diary relation target unavailable: %s", target_id)
            continue
        if not target or not _eligible_diary(target.get("metadata")):
            continue
        try:
            target_vector = await engine.get_embedding(target_id)
            score = engine._cosine_similarity(source_vector, target_vector)
        except Exception:
            failed += 1
            rt.logger.warning("diary relation target vector unavailable: %s", target_id)
            continue
        if not target_vector or not math.isfinite(score) or score < AUTO_RELATED_MIN_SCORE:
            continue
        checked += 1
        forward = {
            "target_bucket_id": target_id,
            "type": "related_to",
            "label": "",
            "status": "active",
            "auto": True,
            "score": round(float(score), 4),
        }
        reverse = {**forward, "target_bucket_id": bucket_id}

        def _mutation(left_post, right_post):
            if not _eligible_diary(left_post.metadata) or not _eligible_diary(right_post.metadata):
                return False, False, "ineligible"
            try:
                left_links = normalize_relation_links(left_post.metadata.get("relation_links"))
                right_links = normalize_relation_links(right_post.metadata.get("relation_links"))
            except ValueError:
                return False, False, "broken"
            merged_left = merge_auto_links(left_links, [forward])
            merged_right = merge_auto_links(right_links, [reverse])
            if (
                any(link not in merged_left for link in left_links)
                or any(link not in merged_right for link in right_links)
                or not any(link["target_bucket_id"] == target_id for link in merged_left)
                or not any(link["target_bucket_id"] == bucket_id for link in merged_right)
            ):
                return False, False, "at_capacity"
            left_changed = merged_left != left_links
            right_changed = merged_right != right_links
            if left_changed:
                left_post["relation_links"] = normalize_relation_links(merged_left)
            if right_changed:
                right_post["relation_links"] = normalize_relation_links(merged_right)
            return left_changed, right_changed, "linked" if left_changed or right_changed else "unchanged"

        try:
            outcome = await rt.bucket_mgr.mutate_relation_pair(bucket_id, target_id, _mutation)
        except Exception:
            failed += 1
            rt.logger.warning("diary relation write failed: %s -> %s", bucket_id, target_id)
            continue
        if outcome == "linked":
            linked += 1
        elif outcome == "unchanged":
            unchanged += 1
        elif outcome == "broken":
            failed += 1

    if linked and failed:
        status = "partial"
    elif linked:
        status = "linked"
    elif failed:
        status = "failed"
    elif unchanged:
        status = "unchanged"
    else:
        status = "none"
    return {"status": status, "checked": checked, "linked": linked, "failed": failed}


def _checked_item(item, source_lines):
    if not isinstance(item, dict):
        raise ToolInputError("diary item must be an object")
    allowed = {"content", "title", "meaning", "why_remembered", "tags", "domain",
               "importance", "quotes", "source_message_ids", "source_ranges",
               "relation_candidates"}
    if set(item) - allowed:
        raise ToolInputError("unknown diary field")
    clean = {}
    for key, cap in (("content", 50000), ("title", MEMORY_TITLE_MAX_CHARS), ("meaning", 2000), ("why_remembered", 500)):
        value = item.get(key, "")
        if not isinstance(value, str) or len(value) > cap or rt.bucket_mgr._sanitize_text(value) != value:
            raise ToolInputError(f"invalid diary {key}; no silent truncation allowed")
        if value != value.strip():
            raise ToolInputError(f"diary {key} must not have outer whitespace")
        clean[key] = value
    if not clean["content"] or normalize_memory_title(clean["title"]) != clean["title"]:
        raise ToolInputError("invalid diary content or title")
    error = check_content_size(clean["content"])
    if error:
        raise ToolInputError(error)
    for key, cap in (("tags", 64), ("domain", 16)):
        value = item.get(key, [])
        if not isinstance(value, list) or len(value) > cap or any(
            not isinstance(v, str) or not v or len(v) > 128 or v != v.strip()
            or rt.bucket_mgr._sanitize_text(v) != v for v in value
        ):
            raise ToolInputError(f"invalid diary {key}")
        clean[key] = list(dict.fromkeys(value))
    clean["domain"] = clean["domain"] or ["未分类"]
    importance = item.get("importance", 5)
    if type(importance) is not int or not 1 <= importance <= 10:
        raise ToolInputError("invalid diary importance")
    clean["importance"] = importance
    ids = item.get("source_message_ids")
    if not isinstance(ids, list) or not ids or any(type(v) is not int or v < 1 for v in ids):
        raise ToolInputError("diary source_message_ids are required")
    clean["source_message_ids"] = sorted(set(ids))
    ranges = normalize_source_ranges(item.get("source_ranges"))
    if not ranges or any(end > len(source_lines) for _, end in ranges):
        raise ToolInputError("diary evidence ranges are required and must be in bounds")
    clean["source_ranges"] = ranges
    selected = "\n".join("\n".join(source_lines[start - 1:end]) for start, end in ranges)
    quotes = item.get("quotes", [])
    if not isinstance(quotes, list):
        raise ToolInputError("invalid diary quotes")
    ob_quotes = []
    for quote in quotes:
        if not isinstance(quote, dict) or set(quote) - {"text", "speaker", "at", "message_id"}:
            raise ToolInputError("invalid diary quote")
        if type(quote.get("message_id")) is not int or quote["message_id"] not in ids:
            raise ToolInputError("quote must reference diary evidence")
        value = {k: v for k, v in quote.items() if k != "message_id"}
        if not isinstance(value.get("text"), str) or value["text"] not in selected:
            raise ToolInputError("quote is not verbatim evidence")
        ob_quotes.append(value)
    normalized = normalize_quotes(ob_quotes)
    if normalized != ob_quotes or rt.bucket_mgr._sanitize_quotes(normalized) != normalized:
        raise ToolInputError("quotes must be preserved without normalization or truncation")
    clean["quotes"] = quotes
    error = check_metadata_size(**{k: v for k, v in clean.items() if k != "content"})
    if error:
        raise ToolInputError(error)
    return clean, normalized, _relation_candidates(item.get("relation_candidates"))


def _matches(bucket, item, quotes, refs, digest):
    meta = bucket.get("metadata", {})
    return (
        bucket.get("content") == item["content"]
        and meta.get("source_tool") == "sienna_diary"
        and meta.get("grow_batch_id") == digest
        and not meta.get("deleted_at") and meta.get("type") != "archived"
        and meta.get("source_refs") == refs
        and meta.get("quotes", []) == quotes
        and meta.get("meaning", []) == ([item["meaning"]] if item["meaning"] else [])
        and all(meta.get(key, "") == item[key] for key in ("title", "why_remembered"))
        and all(meta.get(key) == item[key] for key in ("tags", "domain", "importance"))
    )


async def dispatch(source_content: str, scope: str, policy_version: str, items: list) -> str:
    if not isinstance(source_content, str) or not source_content.strip():
        raise ToolInputError("canonical source_content is required")
    if not isinstance(scope, str) or not 0 < len(scope) <= 200 or not isinstance(policy_version, str) or not 0 < len(policy_version) <= 128:
        raise ToolInputError("diary evidence scope and policy_version are required")
    if not isinstance(items, list) or not 1 <= len(items) <= 20:
        raise ToolInputError("diary items must contain 1 to 20 entries")
    error = check_grow_input_size(source_content)
    if error:
        raise ToolInputError(error)
    try:
        checked = [_checked_item(item, source_content.splitlines()) for item in items]
    except (ValueError, TypeError) as error:
        raise ToolInputError(str(error)) from error
    source_ref = rt.source_store.put(source_content)
    results = []
    for item, quotes, relation_candidates in checked:
        envelope = {"schema": 1, "scope": scope, "policy_version": policy_version,
                    "source_ref": source_ref, "item": item}
        digest = hashlib.sha256(json.dumps(envelope, ensure_ascii=False, sort_keys=True,
                                           separators=(",", ":")).encode("utf-8")).hexdigest()
        bucket_id = digest[:32]
        refs = [{"ref": source_ref, "ranges": item["source_ranges"]}]
        async with _filesystem_turn(rt.bucket_mgr.base_dir, "sienna-diary-" + digest):
            existing = await rt.bucket_mgr.get_including_archive(bucket_id)
            if existing:
                if not _matches(existing, item, quotes, refs, digest):
                    raise ToolInputError("diary target changed or archived; manual review required")
                action = "duplicate"
            else:
                created = await rt.bucket_mgr.create(
                    content=item["content"], title=item["title"], tags=item["tags"],
                    domain=item["domain"], importance=item["importance"],
                    meaning=item["meaning"], why_remembered=item["why_remembered"],
                    source_refs=refs, quotes=quotes, source_tool="sienna_diary",
                    grow_batch_id=digest, bucket_id_override=bucket_id,
                    event_actor="llm", allow_embedding_fallback=True,
                )
                saved = await rt.bucket_mgr.get_including_archive(created)
                if created != bucket_id or not saved or not _matches(saved, item, quotes, refs, digest):
                    raise ToolInputError("diary persistence verification failed; do not retry blindly")
                action = "created"
        try:
            relation = await _link_related_diaries(
                bucket_id,
                relation_candidates,
                wait_for_source=action == "created" and bool(relation_candidates),
            )
        except Exception:
            rt.logger.warning("diary relation step failed after diary persistence: %s", bucket_id)
            relation = {"status": "failed", "checked": 0, "linked": 0, "failed": 1}
        results.append({"bucket_id": bucket_id, "action": action,
                        "fingerprint": digest, "relation": relation})
    return json.dumps({"schema": 1, "tool": "diary_write", "success": True,
                       "items": results}, ensure_ascii=False)
