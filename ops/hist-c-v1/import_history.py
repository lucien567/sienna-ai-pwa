"""Build and execute a resumable HIST-C import plan.

Private story text and evidence stay in ignored output files.  This module is
tracked because the validation, identity and receipt rules are reusable and do
not contain any private conversation body.
"""

from __future__ import annotations

import argparse
import ast
import asyncio
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Awaitable, Callable


ROOT = Path(__file__).resolve().parents[2]
HIST_B = ROOT / "output" / "hist-b"
SOURCE_SHA256 = "bdb5600fb8f998146c8a3e47bb2bc4f39badea3387ec26ffdc93dc52eb1dadc7"
POLICY_VERSION = "hist-c-v1"
SOURCE_ID = re.compile(r"^chatgpt:([0-9a-f-]{36}):([0-9a-f-]{36})$")
HEADING = re.compile(r"^## (HB-[^｜]+)｜(.+)$", re.MULTILINE)

# These are evidence/privacy blocks, not editorial preferences.  Candidate IDs
# are stable HIST-B IDs and make the decision reviewable rather than heuristic.
MANUAL_DEFER: dict[str, str] = {
    "HB-B02-C02-M01": "adult_or_violent_roleplay_requires_review",
    "HB-B02-C06-M03": "third_party_workplace_attribution_requires_review",
    "HB-F59-C07-M02": "unsupported_motive_requires_review",
    "HB-F59-C09-M03": "private_workspace_details_require_review",
    "HB-F59-C11-M02": "adult_roleplay_requires_review",
    "HB-F59-C16-M01": "third_party_health_report_requires_review",
    "HB-F59-C16-M02": "third_party_health_report_requires_review",
    "HB-F59-C17-M01": "coworker_or_work_record_requires_review",
    "HB-F59-C17-M02": "coworker_or_work_record_requires_review",
    "HB-F59-C20-M01": "career_privacy_requires_review",
    "HB-F59-C22-M01": "third_party_medical_report_requires_review",
    "HB-F59-C22-M02": "third_party_medical_report_requires_review",
    "HB-F59-C23-M01": "work_project_identifier_requires_review",
    "HB-F59-C23-M02": "work_project_identifier_requires_review",
    "HB-F59-C24-M01": "private_photo_requires_review",
    "HB-F59-C24-M02": "private_photo_requires_review",
    "HB-F59-C24-M03": "private_photo_requires_review",
    "HB-F59-C31-M02": "personal_health_detail_requires_review",
    "HB-F59-C48-M01": "unsupported_first_occurrence_requires_review",
    "HB-F59-C62-M03": "fiction_reality_boundary_requires_review",
    "HB-F59-C67-M01": "unsupported_emotional_reaction_requires_review",
}


@dataclass(frozen=True)
class Candidate:
    candidate_id: str
    conversation_id: str
    title: str
    kind: str
    time: str
    start: int
    end: int
    body: str
    quotes: tuple[dict[str, Any], ...]
    uncertainties: tuple[str, ...]
    review_questions: tuple[str, ...]
    source_group: str
    human_accepted: bool = False


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def stable_message_id(source_id: str) -> int:
    """Return a deterministic positive integer that survives the JS gateway."""
    value = int.from_bytes(hashlib.sha256(source_id.encode("utf-8")).digest()[:8], "big")
    return (value & ((1 << 53) - 1)) or 1


def _python_literal(path: Path, name: str) -> Any:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in node.targets
        ):
            return ast.literal_eval(node.value)
    raise ValueError(f"{path}: missing literal {name}")


def _story_sections(path: Path) -> dict[str, tuple[str, str]]:
    text = path.read_text(encoding="utf-8")
    matches = list(HEADING.finditer(text))
    result: dict[str, tuple[str, str]] = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = text[match.end():end].strip()
        # Review documents have structured sections; final story-only documents do not.
        body = re.split(r"\n### (?:逐字原话与证据|连续范围边界|不确定性与事实边界)", body, maxsplit=1)[0]
        body = re.sub(r"^### Lucien 第一人称故事正文\s*", "", body.strip())
        result[match.group(1)] = (match.group(2).strip(), body.strip())
    return result


def _messages(path: Path) -> tuple[dict[int, dict[str, Any]], dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not payload.get("source_unchanged"):
        raise ValueError(f"{path}: source is not marked unchanged")
    before = payload.get("source_before") or {}
    after = payload.get("source_after") or before
    if before.get("sha256") != SOURCE_SHA256 or after.get("sha256") != SOURCE_SHA256:
        raise ValueError(f"{path}: source hash mismatch")
    rows = {
        int(item["dialogue_turn"]): item
        for item in payload["messages"]
        if item.get("dialogue_turn") and item.get("is_dialogue", True)
    }
    return rows, payload


def load_candidates() -> tuple[list[Candidate], dict[str, tuple[dict[int, dict[str, Any]], dict[str, Any]]]]:
    candidates: list[Candidate] = []
    conversations: dict[str, tuple[dict[int, dict[str, Any]], dict[str, Any]]] = {}

    # Human-accepted first conversation: original evidence literal + final story bodies.
    memories = _python_literal(HIST_B / "build_full_trial.py", "MEMORIES")
    first_id = "6ac9148e-6d14-83e8-a623-70c9cd55c9f1"
    first_rows = _messages(HIST_B / f"full-conversation-{first_id}.json")
    conversations[first_id] = first_rows
    final_bodies = _story_sections(HIST_B / "hist-b-final-candidates-20261014.md")
    for index, item in enumerate(memories, 1):
        cid = f"HB-F01-{index:02d}"
        title, body = final_bodies[cid]
        start, end = item["range"]
        start_time = str(first_rows[0][start].get("time_asia_shanghai") or "")
        end_time = str(first_rows[0][end].get("time_asia_shanghai") or "")
        candidates.append(Candidate(
            candidate_id=cid, conversation_id=first_id, title=title,
            kind=item["type"], time=f"{start_time} ～ {end_time}", start=start, end=end,
            body=body, quotes=tuple({"turn": turn, "text": text} for turn, text in item["quotes"]),
            uncertainties=(item["uncertainty"],), review_questions=(),
            source_group="accepted_first", human_accepted=True,
        ))

    # Nine-conversation batch: final first-person body + original evidence spec.
    batch = HIST_B / "batch-20261017-nine"
    revision_root = batch / "first-person-revision-20261017"
    for spec_path in sorted(batch.glob("spec-*.json")):
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
        conversation_id = spec["conversation_id"]
        conversations[conversation_id] = _messages(batch / f"full-conversation-{conversation_id}.json")
        revision = json.loads((revision_root / f"revision-{spec['batch_index']:02d}.json").read_text(encoding="utf-8"))
        bodies = {item["id"]: item["body"] for item in revision["candidates"]}
        questions = tuple(
            value for value in spec.get("review_questions", [])
            if "assistant" not in value and "属于 Lucien" not in value
        )
        for item in spec["candidates"]:
            candidates.append(Candidate(
                candidate_id=item["id"], conversation_id=conversation_id,
                title=item["title"], kind=item["type"], time=item["time"],
                start=item["turns"][0], end=item["turns"][1], body=bodies[item["id"]],
                quotes=tuple(item.get("quotes", [])), uncertainties=tuple(item.get("uncertainties", [])),
                review_questions=questions, source_group="second_batch",
            ))

    # Final 59 conversations: final spec is already first-person and evidence-bound.
    final_root = HIST_B / "final-59-20261018"
    for spec_path in sorted(final_root.glob("spec-*.json")):
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
        conversation_id = spec["conversation_id"]
        conversations[conversation_id] = _messages(final_root / f"full-conversation-{conversation_id}.json")
        questions = tuple(spec.get("review_questions", []))
        for item in spec.get("candidates", []):
            candidates.append(Candidate(
                candidate_id=item["id"], conversation_id=conversation_id,
                title=item["title"], kind=item["type"], time=item["time"],
                start=item["turns"][0], end=item["turns"][1], body=item["body"],
                quotes=tuple(item.get("quotes", [])), uncertainties=tuple(item.get("uncertainties", [])),
                review_questions=questions, source_group="final_59",
            ))
    return candidates, conversations


def _verify_candidate(candidate: Candidate, rows: dict[int, dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    if not candidate.body.strip() or not candidate.title.strip():
        errors.append("empty_story_or_title")
    if candidate.start > candidate.end or any(turn not in rows for turn in range(candidate.start, candidate.end + 1)):
        errors.append("invalid_or_incomplete_turn_range")
        return errors
    for quote in candidate.quotes:
        turn = quote.get("turn")
        text = quote.get("text")
        if type(turn) is not int or turn < candidate.start or turn > candidate.end:
            errors.append("quote_outside_range")
        elif not isinstance(text, str) or text not in str(rows[turn].get("text") or ""):
            errors.append("quote_not_verbatim")
    return sorted(set(errors))


def _normalize(value: str) -> str:
    return re.sub(r"\W+", "", value, flags=re.UNICODE).lower()


def _similar(left: str, right: str) -> float:
    left, right = _normalize(left), _normalize(right)
    return SequenceMatcher(None, left, right).ratio() if left and right else 0.0


def _existing_match(candidate: Candidate, inventory: list[dict[str, Any]]) -> tuple[str, str]:
    body_hash = sha256_text(candidate.body.strip())
    for item in inventory:
        if item.get("content_sha256") == body_hash:
            return "already_exists", str(item.get("bucket_id") or "")
    for item in inventory:
        title = str(item.get("title") or "")
        content = str(item.get("content") or "")
        if _similar(candidate.title, title) >= 0.92 or _similar(candidate.body, content) >= 0.94:
            return "deferred", "possible_existing_event_overlap"
    return "eligible", ""


def select_quotes(candidate: Candidate, rows: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    """Select at most three OB-native quotes while keeping all evidence locally."""
    choices = []
    seen_roles: set[str] = set()
    seen_quotes: set[tuple[str, str]] = set()
    ordered = list(candidate.quotes)
    for prefer_new_role in (True, False):
        for quote in ordered:
            row = rows[int(quote["turn"])]
            role = str(row.get("role") or "")
            text = str(quote["text"])
            speaker = "Sienna" if role == "user" else "Lucien"
            key = (text, speaker)
            if len(text) > 100 or text != text.strip() or "\n" in text or key in seen_quotes:
                continue
            if prefer_new_role and role in seen_roles:
                continue
            choices.append({
                "text": text,
                "speaker": speaker,
                "at": str(row.get("time_asia_shanghai") or "")[:10],
                "message_id": stable_message_id(str(row["source_id"])),
            })
            seen_roles.add(role)
            seen_quotes.add(key)
            if len(choices) == 3:
                return choices
    return choices


def build_evidence(candidate: Candidate, rows: dict[int, dict[str, Any]]) -> tuple[str, list[list[int]], list[int]]:
    lines = [
        "schema=hist-c-evidence-v1",
        f"candidate_id={candidate.candidate_id}",
        f"conversation_id={candidate.conversation_id}",
        f"turn_range={candidate.start}-{candidate.end}",
        "evidence_policy=full_metadata_plus_quote_messages",
    ]
    quote_turns = {int(item["turn"]) for item in candidate.quotes}
    message_ids = []
    for turn in range(candidate.start, candidate.end + 1):
        row = rows[turn]
        source_id = str(row["source_id"])
        if not SOURCE_ID.fullmatch(source_id):
            raise ValueError(f"{candidate.candidate_id}: invalid composite source id")
        message_ids.append(stable_message_id(source_id))
        lines.append(json.dumps({
            "turn": turn,
            "source_id": source_id,
            "message_id": row.get("message_id"),
            "role": row.get("role"),
            "time": row.get("time_asia_shanghai"),
            "content_sha256": row.get("content_sha256"),
        }, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        if turn in quote_turns:
            lines.extend(("[[verbatim_text]]", str(row.get("text") or ""), "[[/verbatim_text]]"))
    source_content = "\n".join(lines)
    return source_content, [[1, len(source_content.splitlines())]], sorted(set(message_ids))


def build_item(candidate: Candidate, rows: dict[int, dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    source_content, source_ranges, message_ids = build_evidence(candidate, rows)
    event_date = str(rows[candidate.start].get("time_asia_shanghai") or "")[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", event_date):
        raise ValueError(f"{candidate.candidate_id}: missing event date")
    item = {
        "content": candidate.body.strip(),
        "title": candidate.title.strip(),
        "why_remembered": (
            "Sienna 已人工验收的共同历史" if candidate.human_accepted
            else "HIST-B 完整会话取证并通过自动一致性核验的共同历史候选"
        ),
        "meaning": "",
        "tags": ["HIST-B", "历史导入", candidate.source_group, f"发生:{event_date}"],
        "domain": ["共同历史"],
        "importance": 5,
        "source_ranges": source_ranges,
        "source_message_ids": message_ids,
        "quotes": select_quotes(candidate, rows),
        "relation_candidates": [],
    }
    evidence = {
        "source_content": source_content,
        "conversation_id": f"hist-c:{candidate.conversation_id}:{candidate.candidate_id}",
        "policy_version": POLICY_VERSION,
        "source_ranges": source_ranges,
    }
    return item, evidence


def build_manifest(
    existing_inventory: Path | None = None,
    *,
    approve_deferred: bool = False,
) -> dict[str, Any]:
    candidates, conversations = load_candidates()
    if len(candidates) != 160 or len(conversations) != 69:
        raise ValueError(f"expected 69 conversations / 160 candidates, got {len(conversations)} / {len(candidates)}")
    ids = [item.candidate_id for item in candidates]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate candidate id")
    inventory = []
    if existing_inventory:
        inventory = json.loads(existing_inventory.read_text(encoding="utf-8"))
        if not isinstance(inventory, list):
            raise ValueError("existing inventory must be a list")

    stable_ids: dict[int, str] = {}
    rows = []
    for candidate in candidates:
        message_rows = conversations[candidate.conversation_id][0]
        errors = _verify_candidate(candidate, message_rows)
        for turn in range(candidate.start, candidate.end + 1):
            source_id = str(message_rows[turn]["source_id"])
            number = stable_message_id(source_id)
            if number in stable_ids and stable_ids[number] != source_id:
                errors.append("stable_message_id_collision")
            stable_ids[number] = source_id
        if errors:
            status, reason = "anomaly", ",".join(sorted(set(errors)))
        elif candidate.candidate_id in MANUAL_DEFER and not approve_deferred:
            status, reason = "deferred", MANUAL_DEFER[candidate.candidate_id]
        else:
            status, reason = _existing_match(candidate, inventory)
        item, evidence = build_item(candidate, message_rows)
        rows.append({
            "candidate_id": candidate.candidate_id,
            "conversation_id": candidate.conversation_id,
            "title": candidate.title,
            "type": candidate.kind,
            "time": candidate.time,
            "source_group": candidate.source_group,
            "human_accepted": candidate.human_accepted,
            "manual_review_reason": MANUAL_DEFER.get(candidate.candidate_id, ""),
            "manual_review_approved": (
                approve_deferred and candidate.candidate_id in MANUAL_DEFER
            ),
            "status": status,
            "reason": reason,
            "story_sha256": sha256_text(candidate.body.strip()),
            "source_content_sha256": sha256_text(evidence["source_content"]),
            "source_message_count": len(item["source_message_ids"]),
            "verified_quote_count": len(candidate.quotes),
            "ob_quote_count": len(item["quotes"]),
            "expected_scope": evidence["conversation_id"],
            "expected_fingerprint": expected_fingerprint(item, evidence),
            "expected_bucket_id": expected_fingerprint(item, evidence)[:32],
        })
    counts = {status: sum(row["status"] == status for row in rows) for status in (
        "eligible", "already_exists", "deferred", "anomaly"
    )}
    return {
        "schema": "hist-c-import-manifest-v1",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source_sha256": SOURCE_SHA256,
        "policy_version": POLICY_VERSION,
        "deferred_approval": (
            "sienna_final_closure_2026-10-18" if approve_deferred else None
        ),
        "counts": {"conversations": 69, "candidates": 160, **counts},
        "items": rows,
    }


def expected_fingerprint(item: dict[str, Any], evidence: dict[str, Any]) -> str:
    source_ref = "src_" + sha256_text(evidence["source_content"])
    clean_item = dict(item)
    clean_item["source_message_ids"] = sorted(set(clean_item["source_message_ids"]))
    clean_item.pop("relation_candidates", None)
    envelope = {
        "schema": 1,
        "scope": evidence["conversation_id"],
        "policy_version": evidence["policy_version"],
        "source_ref": source_ref,
        "item": clean_item,
    }
    return sha256_text(json.dumps(envelope, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def save_manifest(path: Path, manifest: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_ob_inventory(bucket_root: Path) -> list[dict[str, Any]]:
    """Read a stopped-volume copy; never use this against a live vault."""
    result = []
    for section in ("dynamic", "permanent"):
        section_root = bucket_root / section
        if not section_root.exists():
            continue
        for path in sorted(section_root.rglob("*.md")):
            text = path.read_text(encoding="utf-8")
            if not text.startswith("---\n") or "\n---\n" not in text[4:]:
                raise ValueError(f"invalid OB bucket: {path}")
            raw_meta, content = text[4:].split("\n---\n", 1)
            metadata = {}
            for line in raw_meta.splitlines():
                match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$", line)
                if not match:
                    continue
                value = match.group(2).strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
                    value = value[1:-1]
                metadata[match.group(1)] = value
            bucket_id = str(metadata.get("id") or path.stem.rsplit("_", 1)[-1])
            content = content.strip()
            result.append({
                "bucket_id": bucket_id,
                "title": str(metadata.get("title") or ""),
                "content": content,
                "content_sha256": sha256_text(content),
                "source_tool": str(metadata.get("source_tool") or ""),
                "path_sha256": sha256_text(path.relative_to(bucket_root).as_posix()),
            })
    return result


ToolCall = Callable[[str, dict[str, Any]], Awaitable[str]]


async def import_manifest(
    manifest_path: Path,
    checkpoint_path: Path,
    tool_call: ToolCall,
    *,
    limit: int | None = None,
    candidate_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Sequentially import eligible rows and checkpoint every certain receipt."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    candidates, conversations = load_candidates()
    by_id = {item.candidate_id: item for item in candidates}
    if checkpoint_path.exists():
        checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    else:
        checkpoint = {"schema": "hist-c-import-checkpoint-v1", "receipts": {}}
    receipts = checkpoint.setdefault("receipts", {})
    skipped = checkpoint.setdefault("skipped", {})
    completed = 0
    for row in manifest["items"]:
        candidate_id = row["candidate_id"]
        if (
            row["status"] != "eligible" or candidate_id in receipts or candidate_id in skipped
            or (candidate_ids is not None and candidate_id not in candidate_ids)
        ):
            continue
        if limit is not None and completed >= limit:
            break
        candidate = by_id[candidate_id]
        item, evidence = build_item(candidate, conversations[candidate.conversation_id][0])
        raw = await tool_call("diary_write", {
            "source_content": evidence["source_content"],
            "scope": evidence["conversation_id"],
            "policy_version": evidence["policy_version"],
            "items": [item],
        })
        try:
            receipt = json.loads(raw)
            result = receipt["items"][0]
        except (TypeError, KeyError, IndexError, json.JSONDecodeError) as error:
            raise RuntimeError(f"{candidate_id}: uncertain diary receipt; stop without retry") from error
        expected = row["expected_fingerprint"]
        if (
            receipt.get("schema") != 1 or receipt.get("tool") != "diary_write"
            or receipt.get("success") is not True or len(receipt.get("items", [])) != 1
            or result.get("action") not in {"created", "duplicate"}
            or result.get("fingerprint") != expected
            or result.get("bucket_id") != expected[:32]
        ):
            raise RuntimeError(f"{candidate_id}: diary receipt failed closed")
        receipts[candidate_id] = {
            "action": result["action"],
            "bucket_id": result["bucket_id"],
            "fingerprint": result["fingerprint"],
            "relation_status": (result.get("relation") or {}).get("status"),
            "completed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        checkpoint["updated_at"] = receipts[candidate_id]["completed_at"]
        save_manifest(checkpoint_path, checkpoint)
        completed += 1
    return checkpoint


def _args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build-manifest")
    build.add_argument("--output", type=Path, required=True)
    build.add_argument("--existing-inventory", type=Path)
    build.add_argument("--approve-deferred", action="store_true")
    check = sub.add_parser("check")
    check.add_argument("--manifest", type=Path, required=True)
    inventory = sub.add_parser("inventory")
    inventory.add_argument("--bucket-root", type=Path, required=True)
    inventory.add_argument("--output", type=Path, required=True)
    return parser.parse_args()


def main() -> None:
    args = _args()
    if args.command == "build-manifest":
        manifest = build_manifest(
            args.existing_inventory,
            approve_deferred=args.approve_deferred,
        )
        save_manifest(args.output, manifest)
        print(json.dumps(manifest["counts"], ensure_ascii=False, sort_keys=True))
    elif args.command == "check":
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        rebuilt = build_manifest()
        if manifest["source_sha256"] != rebuilt["source_sha256"] or len(manifest["items"]) != 160:
            raise SystemExit("manifest does not match current HIST-B evidence")
        print(json.dumps(manifest["counts"], ensure_ascii=False, sort_keys=True))
    elif args.command == "inventory":
        inventory = read_ob_inventory(args.bucket_root)
        save_manifest(args.output, inventory)
        print(json.dumps({"bucket_count": len(inventory)}, sort_keys=True))


if __name__ == "__main__":
    main()
