"""Run every eligible private HIST-C payload through a temporary real OB vault."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
from pathlib import Path
import tempfile

from bucket_manager import BucketManager
from ombrebrain.storage.source_store import SourceStore
from tools import _runtime as rt
from tools.diary import dispatch

from import_history import build_item, expected_fingerprint, load_candidates, save_manifest


async def main_async(manifest_path: Path, output: Path) -> None:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    candidates, conversations = load_candidates()
    by_id = {item.candidate_id: item for item in candidates}
    eligible = [item for item in manifest["items"] if item["status"] == "eligible"]
    errors = []
    receipts = {}
    with tempfile.TemporaryDirectory() as temporary:
        rt.config = {"buckets_dir": temporary}
        rt.bucket_mgr = BucketManager(rt.config)
        rt.source_store = SourceStore(temporary)
        rt.embedding_engine = None
        rt.logger = logging.getLogger("hist-c-payload-isolation")
        for row in eligible:
            candidate = by_id[row["candidate_id"]]
            item, evidence = build_item(candidate, conversations[candidate.conversation_id][0])
            try:
                receipt = json.loads(await dispatch(
                    evidence["source_content"], evidence["conversation_id"],
                    evidence["policy_version"], [item],
                ))
                result = receipt["items"][0]
                expected = expected_fingerprint(item, evidence)
                if result["action"] != "created" or result["fingerprint"] != expected:
                    raise AssertionError("created receipt mismatch")
                saved = await rt.bucket_mgr.get(result["bucket_id"])
                if saved["content"] != item["content"]:
                    raise AssertionError("stored content mismatch")
                receipts[candidate.candidate_id] = result["bucket_id"]
            except Exception as error:
                errors.append({"candidate_id": candidate.candidate_id, "error": f"{type(error).__name__}: {error}"})

        duplicate_count = 0
        for candidate_id, bucket_id in receipts.items():
            candidate = by_id[candidate_id]
            item, evidence = build_item(candidate, conversations[candidate.conversation_id][0])
            replay = json.loads(await dispatch(
                evidence["source_content"], evidence["conversation_id"],
                evidence["policy_version"], [item],
            ))["items"][0]
            if replay["action"] != "duplicate" or replay["bucket_id"] != bucket_id:
                errors.append({"candidate_id": candidate_id, "error": "duplicate receipt mismatch"})
            else:
                duplicate_count += 1
        bucket_count = len(await rt.bucket_mgr.list_all())
        if bucket_count != len(receipts):
            errors.append({"candidate_id": "_global", "error": "bucket count mismatch"})

    result = {
        "schema": "hist-c-payload-isolation-v1",
        "network": "none",
        "eligible": len(eligible),
        "created": len(receipts),
        "duplicates": duplicate_count,
        "bucket_count": bucket_count,
        "errors": errors,
    }
    save_manifest(output, result)
    print(json.dumps({key: value for key, value in result.items() if key != "errors"}, sort_keys=True))
    if errors:
        print(json.dumps({"errors": errors}, ensure_ascii=False))
        raise SystemExit(1)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(main_async(args.manifest, args.output))


if __name__ == "__main__":
    main()
