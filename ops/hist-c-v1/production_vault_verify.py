"""Verify imported HIST-C buckets in a read-only mounted production vault."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import yaml

from import_history import build_item, load_candidates, save_manifest


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    checkpoint = json.loads(args.checkpoint.read_text(encoding="utf-8"))
    candidates, conversations = load_candidates()
    by_id = {item.candidate_id: item for item in candidates}
    errors = []
    verified = 0
    for candidate_id, receipt in checkpoint["receipts"].items():
        candidate = by_id[candidate_id]
        item, evidence = build_item(candidate, conversations[candidate.conversation_id][0])
        matches = list((args.vault / "dynamic").rglob(f"*{receipt['bucket_id']}*.md"))
        matches += list((args.vault / "permanent").rglob(f"*{receipt['bucket_id']}*.md"))
        if len(matches) != 1:
            errors.append({"candidate_id": candidate_id, "reason": "bucket_count", "count": len(matches)})
            continue
        text = matches[0].read_text(encoding="utf-8")
        raw_metadata, content = text[4:].split("\n---\n", 1)
        metadata = yaml.safe_load(raw_metadata)
        refs = metadata.get("source_refs") or []
        if digest(content.strip()) != digest(item["content"]):
            errors.append({"candidate_id": candidate_id, "reason": "story_hash"})
            continue
        if len(refs) != 1 or refs[0].get("ranges") != item["source_ranges"]:
            errors.append({"candidate_id": candidate_id, "reason": "source_ref_contract"})
            continue
        source_path = args.vault / "_sources" / f"{refs[0].get('ref')}.source"
        if not source_path.is_file() or digest(source_path.read_text(encoding="utf-8")) != digest(evidence["source_content"]):
            errors.append({"candidate_id": candidate_id, "reason": "source_hash"})
            continue
        if metadata.get("id") != receipt["bucket_id"] or metadata.get("source_tool") != "sienna_diary":
            errors.append({"candidate_id": candidate_id, "reason": "identity_metadata"})
            continue
        if item["tags"][-1] not in (metadata.get("tags") or []):
            errors.append({"candidate_id": candidate_id, "reason": "event_date_tag"})
            continue
        if metadata.get("relation_links"):
            errors.append({"candidate_id": candidate_id, "reason": "unexpected_relation"})
            continue
        verified += 1
    result = {
        "schema": "hist-c-production-vault-verification-v1",
        "receipts": len(checkpoint["receipts"]),
        "verified": verified,
        "skipped": len(checkpoint.get("skipped", {})),
        "errors": errors,
    }
    save_manifest(args.output, result)
    print(json.dumps({key: value for key, value in result.items() if key != "errors"}, sort_keys=True))
    if errors:
        print(json.dumps({"errors": errors}, ensure_ascii=False))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
