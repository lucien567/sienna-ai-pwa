"""Synthetic end-to-end HIST-C check against the actual OB runtime."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
from pathlib import Path
import tempfile

from bucket_manager import BucketManager
from ombrebrain.storage.source_store import SourceStore
from tools import _runtime as rt
from tools.breath import reliable
from tools.diary import dispatch
from import_history import expected_fingerprint


async def run(output: Path) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        rt.config = {"buckets_dir": temporary}
        rt.bucket_mgr = BucketManager(rt.config)
        rt.source_store = SourceStore(temporary)
        rt.embedding_engine = None
        rt.logger = logging.getLogger("hist-c-isolation")
        source = "\n".join((
            "schema=hist-c-evidence-v1",
            "candidate_id=synthetic-01",
            "conversation_id=synthetic-conversation",
            "turn_range=1-2",
            "evidence_policy=full_metadata_plus_quote_messages",
            '{"role":"user","source_id":"chatgpt:synthetic:node-1","turn":1}',
            "[[verbatim_text]]", "我们一起整理那张旧照片吧。", "[[/verbatim_text]]",
            '{"role":"assistant","source_id":"chatgpt:synthetic:node-2","turn":2}',
            "[[verbatim_text]]", "好，我们只记得有依据的部分。", "[[/verbatim_text]]",
        ))
        item = {
            "content": "那天 Sienna 提议一起整理一张旧照片，我答应只保留有依据的部分。",
            "title": "一起整理旧照片",
            "why_remembered": "合成 HIST-C 隔离验收",
            "meaning": "",
            "tags": ["HIST-B", "历史导入", "synthetic"],
            "domain": ["共同历史"],
            "importance": 5,
            "source_ranges": [[1, len(source.splitlines())]],
            "source_message_ids": [101, 102],
            "quotes": [
                {"text": "我们一起整理那张旧照片吧。", "speaker": "Sienna", "at": "2026-10-18", "message_id": 101},
                {"text": "好，我们只记得有依据的部分。", "speaker": "Lucien", "at": "2026-10-18", "message_id": 102},
            ],
            "relation_candidates": [],
        }
        first = json.loads(await dispatch(source, "hist-c:synthetic:01", "hist-c-v1", [item]))
        second = json.loads(await dispatch(source, "hist-c:synthetic:01", "hist-c-v1", [item]))
        bucket_id = first["items"][0]["bucket_id"]
        expected = expected_fingerprint(item, {
            "source_content": source,
            "conversation_id": "hist-c:synthetic:01",
            "policy_version": "hist-c-v1",
        })
        if first["items"][0]["fingerprint"] != expected or bucket_id != expected[:32]:
            raise AssertionError("local fingerprint does not match actual diary runtime")
        saved = await rt.bucket_mgr.get(bucket_id)
        if first["items"][0]["action"] != "created" or second["items"][0]["action"] != "duplicate":
            raise AssertionError("created/duplicate contract failed")
        if saved["content"] != item["content"] or saved["metadata"]["quotes"] != [
            {key: value for key, value in quote.items() if key != "message_id"}
            for quote in item["quotes"]
        ]:
            raise AssertionError("story or quotes changed")
        source_ref = saved["metadata"]["source_refs"][0]["ref"]
        if rt.source_store.read(source_ref) != source:
            raise AssertionError("source evidence changed")
        rt.bucket_mgr = BucketManager(rt.config)
        restarted = await rt.bucket_mgr.get(bucket_id)
        if restarted != saved:
            raise AssertionError("restart persistence failed")
        contract = reliable.build_contract(
            "整理 旧照片", [restarted], {},
            {"semantic_available": False, "engine": {"enabled": False}}, 2,
        )
        if [entry["bucket_id"] for entry in contract["results"]] != [bucket_id]:
            raise AssertionError("lexical reliable recall failed")
        result = {
            "schema": "hist-c-runtime-isolation-v1",
            "network": "none",
            "created": 1,
            "duplicate": 1,
            "bucket_count": len(await rt.bucket_mgr.list_all()),
            "source_preserved": True,
            "quotes_preserved": True,
            "restart_preserved": True,
            "reliable_recall_returned": 1,
            "relation_links_created": len(saved["metadata"].get("relation_links", [])),
            "content_sha256": hashlib.sha256(item["content"].encode()).hexdigest(),
        }
        output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(result, sort_keys=True))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(run(args.output))


if __name__ == "__main__":
    main()
