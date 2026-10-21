"""Narrow production driver for the approved HIST-C import window.

Secrets are read only from the process environment. Output and checkpoints are
private, content-free JSON under the ignored output tree.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import time

from import_history import import_manifest, load_candidates, save_manifest
from server.integrations import MemoryService


def service() -> MemoryService:
    token = os.environ.get("DYNAMIC_MIND_TOKEN", "")
    if not token:
        raise RuntimeError("DYNAMIC_MIND_TOKEN is required")
    return MemoryService(os.environ.get("XINCHAO_URL", "http://127.0.0.1:18110"), token, [], None)


async def write(args: argparse.Namespace) -> None:
    memory = service()
    before = json.loads(args.checkpoint.read_text(encoding="utf-8"))["receipts"] if args.checkpoint.exists() else {}
    checkpoint = await import_manifest(
        args.manifest, args.checkpoint, memory._tool,
        limit=args.limit,
        candidate_ids=set(args.candidate_id) if args.candidate_id else None,
    )
    after = checkpoint["receipts"]
    created = [key for key in after if key not in before and after[key]["action"] == "created"]
    duplicate = [key for key in after if key not in before and after[key]["action"] == "duplicate"]
    print(json.dumps({"new_receipts": len(created) + len(duplicate), "created": len(created), "duplicate": len(duplicate)}, sort_keys=True))


async def verify(args: argparse.Namespace) -> None:
    memory = service()
    checkpoint = json.loads(args.checkpoint.read_text(encoding="utf-8"))
    candidates, _ = load_candidates()
    by_id = {item.candidate_id: item for item in candidates}
    selected = args.candidate_id or list(checkpoint["receipts"])
    results = []
    for candidate_id in selected:
        receipt = checkpoint["receipts"].get(candidate_id)
        if not receipt:
            raise RuntimeError(f"missing receipt for {candidate_id}")
        candidate = by_id[candidate_id]
        started = time.monotonic()
        response = await memory.retrieve_reliable_memories(candidate.title, max_results=5)
        elapsed_ms = round((time.monotonic() - started) * 1000)
        returned = [item["bucket_id"] for item in response.get("items", [])]
        result = {
            "candidate_id": candidate_id,
            "query_sha256": hashlib.sha256(candidate.title.encode()).hexdigest(),
            "expected_bucket_id": receipt["bucket_id"],
            "returned_bucket_ids": returned,
            "matched": receipt["bucket_id"] in returned,
            "status": response.get("status"),
            "semantic_status": (response.get("semantic_capability") or {}).get("status"),
            "counts": response.get("counts"),
            "elapsed_ms": elapsed_ms,
        }
        results.append(result)
        if response.get("status") != "ok" or not result["matched"]:
            save_manifest(args.output, {"schema": "hist-c-recall-validation-v1", "results": results})
            raise RuntimeError(f"reliable recall failed for {candidate_id}")
    save_manifest(args.output, {"schema": "hist-c-recall-validation-v1", "results": results})
    print(json.dumps({"verified": len(results), "matched": sum(item["matched"] for item in results), "max_elapsed_ms": max((item["elapsed_ms"] for item in results), default=0)}, sort_keys=True))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    writer = sub.add_parser("write")
    writer.add_argument("--manifest", type=Path, required=True)
    writer.add_argument("--checkpoint", type=Path, required=True)
    writer.add_argument("--limit", type=int)
    writer.add_argument("--candidate-id", action="append", default=[])
    verifier = sub.add_parser("verify")
    verifier.add_argument("--checkpoint", type=Path, required=True)
    verifier.add_argument("--output", type=Path, required=True)
    verifier.add_argument("--candidate-id", action="append", default=[])
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    asyncio.run(write(args) if args.command == "write" else verify(args))


if __name__ == "__main__":
    main()
