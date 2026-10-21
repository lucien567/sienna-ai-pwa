"""Sienna diary contract v1: exact-evidence idempotency, never semantic merge."""

import hashlib
import json

from bucket_manager import _filesystem_turn
from errors import ToolInputError
from ombrebrain.storage.quote_store import normalize_quotes
from ombrebrain.storage.source_store import normalize_source_ranges
from utils import MEMORY_TITLE_MAX_CHARS, normalize_memory_title

from . import _runtime as rt
from ._common import check_content_size, check_grow_input_size, check_metadata_size


def _checked_item(item, source_lines):
    if not isinstance(item, dict):
        raise ToolInputError("diary item must be an object")
    allowed = {"content", "title", "meaning", "why_remembered", "tags", "domain",
               "importance", "quotes", "source_message_ids", "source_ranges"}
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
    return clean, normalized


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
    # Validate the whole batch before persisting any event.
    try:
        checked = [_checked_item(item, source_content.splitlines()) for item in items]
    except (ValueError, TypeError) as error:
        raise ToolInputError(str(error)) from error
    source_ref = rt.source_store.put(source_content)
    results = []
    for item, quotes in checked:
        envelope = {"schema": 1, "scope": scope, "policy_version": policy_version,
                    "source_ref": source_ref, "item": item}
        digest = hashlib.sha256(json.dumps(envelope, ensure_ascii=False, sort_keys=True,
                                           separators=(",", ":")).encode("utf-8")).hexdigest()
        # Leave room for OB's Chinese filename and atomic-create suffix.
        # The full fingerprint is also stored and verified on every collision.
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
            results.append({"bucket_id": bucket_id, "action": action, "fingerprint": digest})
    return json.dumps({"schema": 1, "tool": "diary_write", "success": True,
                       "items": results}, ensure_ascii=False)
