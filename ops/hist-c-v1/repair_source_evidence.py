"""Idempotently repair the one preserved HIST-C UTF-8 SourceStore artifact.

The story body, bucket identity and embedding are intentionally unchanged.  A
correct content-addressed source is published, then the two exact source
references in the stopped-vault bucket are atomically replaced.
"""

from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Any

from import_history import build_item, load_candidates, save_manifest


CANDIDATE_ID = "HB-B02-C04-M03"
BUCKET_ID = "4e733d0754e6fa251166af2d91d909aa"
OLD_REF = "src_4fef046af24c4ed07d09269741b895c6022e519b249aecf0b016154e266e679b"
EXPECTED_STORY_SHA256 = "6c1d5d2c925f0b6363017952d48ef6a4cd80099ffa2ea05b109ecbd6134b37fa"
EXPECTED_SKIPPED_REASON = "xinchao_3_3_9_utf8_chunk_corruption_preserved_no_retry"


def digest_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def digest_text(value: str) -> str:
    return digest_bytes(value.encode("utf-8"))


def _atomic_write(path: Path, data: bytes) -> None:
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _publish_source(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        if path.read_bytes() != data:
            raise RuntimeError("correct SourceStore path exists with different bytes")
        return
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def _story_and_source() -> tuple[str, str, str]:
    candidates, conversations = load_candidates()
    candidate = next(item for item in candidates if item.candidate_id == CANDIDATE_ID)
    item, evidence = build_item(candidate, conversations[candidate.conversation_id][0])
    story = item["content"]
    source = evidence["source_content"]
    source_ref = "src_" + digest_text(source)
    return story, source, source_ref


def _frontmatter_marker(text: str) -> str:
    marker = "\r\n---\r\n" if "\r\n---\r\n" in text else "\n---\n"
    if not text.startswith(("---\n", "---\r\n")) or marker not in text[4:]:
        raise RuntimeError("invalid bucket frontmatter")
    return marker


def repair(vault: Path) -> dict[str, Any]:
    story, source, new_ref = _story_and_source()
    if digest_text(story) != EXPECTED_STORY_SHA256:
        raise RuntimeError("candidate story no longer matches the preserved artifact")

    matches = list((vault / "dynamic").rglob(f"*{BUCKET_ID}*.md"))
    matches += list((vault / "permanent").rglob(f"*{BUCKET_ID}*.md"))
    if len(matches) != 1:
        raise RuntimeError(f"expected one anomaly bucket, found {len(matches)}")
    bucket_path = matches[0]
    before = bucket_path.read_bytes()
    text = before.decode("utf-8")
    marker = _frontmatter_marker(text)
    body = text.split(marker, 1)[1].strip()
    if digest_text(body) != EXPECTED_STORY_SHA256:
        raise RuntimeError("bucket story differs from the verified HIST-B story")

    old_count = text.count(OLD_REF)
    new_count = text.count(new_ref)
    source_path = vault / "_sources" / f"{new_ref}.source"
    source_bytes = source.encode("utf-8")
    _publish_source(source_path, source_bytes)

    if old_count == 0 and new_count == 2:
        action = "already_repaired"
        after = before
    elif old_count == 2 and new_count == 0:
        updated = text.replace(OLD_REF, new_ref)
        after = updated.encode("utf-8")
        _atomic_write(bucket_path, after)
        action = "repaired"
    else:
        raise RuntimeError(
            f"unexpected source reference state old={old_count} new={new_count}"
        )

    verified = bucket_path.read_text(encoding="utf-8")
    if verified.count(OLD_REF) != 0 or verified.count(new_ref) != 2:
        raise RuntimeError("source reference replacement did not persist exactly")
    if digest_text(verified.split(_frontmatter_marker(verified), 1)[1].strip()) != EXPECTED_STORY_SHA256:
        raise RuntimeError("story changed during source repair")
    if source_path.read_bytes() != source_bytes:
        raise RuntimeError("correct SourceStore evidence is not byte-exact")
    return {
        "schema": "hist-c-source-repair-v1",
        "candidate_id": CANDIDATE_ID,
        "bucket_id": BUCKET_ID,
        "action": action,
        "bucket_before_sha256": digest_bytes(before),
        "bucket_after_sha256": digest_bytes(after),
        "story_sha256": EXPECTED_STORY_SHA256,
        "source_ref": new_ref,
        "source_sha256": digest_bytes(source_bytes),
    }


def update_checkpoint(path: Path, result: dict[str, Any]) -> None:
    checkpoint = json.loads(path.read_text(encoding="utf-8"))
    receipts = checkpoint.setdefault("receipts", {})
    skipped = checkpoint.setdefault("skipped", {})
    existing = receipts.get(CANDIDATE_ID)
    if existing:
        if existing.get("bucket_id") != BUCKET_ID or not existing.get("source_repaired"):
            raise RuntimeError("checkpoint already contains a conflicting anomaly receipt")
        return
    preserved = skipped.get(CANDIDATE_ID)
    if not preserved or preserved.get("reason") != EXPECTED_SKIPPED_REASON:
        raise RuntimeError("checkpoint does not contain the exact preserved anomaly")
    if preserved.get("bucket_id") != BUCKET_ID:
        raise RuntimeError("checkpoint anomaly bucket ID changed")
    receipts[CANDIDATE_ID] = {
        "action": "repaired_source_evidence",
        "bucket_id": BUCKET_ID,
        "fingerprint": "",
        "relation_status": "none",
        "source_repaired": True,
        "completed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    del skipped[CANDIDATE_ID]
    checkpoint["updated_at"] = receipts[CANDIDATE_ID]["completed_at"]
    save_manifest(path, checkpoint)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = repair(args.vault)
    update_checkpoint(args.checkpoint, result)
    save_manifest(args.output, result)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
