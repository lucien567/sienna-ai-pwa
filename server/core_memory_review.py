"""Evidence-bound, review-only proposals for the four injected home files."""

from __future__ import annotations

import difflib
import hashlib
import json
from pathlib import Path

from server.storage import ChatStorage


CORE_FILES = frozenset({
    "01 记忆/短期记忆.md",
    "01 记忆/我们.md",
    "01 记忆/关于她.md",
    "01 记忆/我们是怎么相处的.md",
})


def draft_core_proposal(
    storage: ChatStorage,
    home_root: Path,
    review_dir: Path,
    request: dict[str, object],
) -> Path:
    """Save a local diff for Sienna; never change the injected source file."""
    target_name = request.get("target")
    if not isinstance(target_name, str) or target_name not in CORE_FILES:
        raise ValueError("target must be one of the four injected home files")
    target = home_root / target_name
    if not target.resolve().is_relative_to(home_root.resolve()):
        raise ValueError("target leaves the home root")
    original_bytes = target.read_bytes()
    original = original_bytes.decode("utf-8")
    before, after = request.get("before"), request.get("after")
    if (
        not isinstance(before, str) or not isinstance(after, str)
        or not before.strip() or not after.strip() or before == after
        or len(before) > 3_000 or len(after) > 3_000
        or original.count(before) != 1
    ):
        raise ValueError("change must replace one exact, unique nonempty passage")
    conversation_id = request.get("conversation_id")
    message_ids = request.get("source_message_ids")
    if (
        not isinstance(conversation_id, str) or not conversation_id
        or not isinstance(message_ids, list) or not 2 <= len(message_ids) <= 24
        or any(not isinstance(value, int) or isinstance(value, bool) or value <= 0 for value in message_ids)
        or len(set(message_ids)) != len(message_ids)
    ):
        raise ValueError("source must name 2-24 distinct canonical message IDs")
    messages = storage.evidence_messages(conversation_id, message_ids)
    if len(messages) != len(message_ids) or {item["role"] for item in messages} != {"user", "assistant"}:
        raise ValueError("source must contain successful Sienna and Lucien messages in one conversation")
    if any(item["role"] == "assistant" and item["reply_status"] != "succeeded" for item in messages):
        raise ValueError("failed assistant replies are not evidence")
    by_id = {int(item["id"]): item for item in messages}
    quotes = request.get("quotes")
    if not isinstance(quotes, list) or not 1 <= len(quotes) <= 6:
        raise ValueError("proposal needs 1-6 exact source quotes")
    checked_quotes = []
    for quote in quotes:
        if not isinstance(quote, dict):
            raise ValueError("quote must be an object")
        message_id, text = quote.get("message_id"), quote.get("text")
        if (
            not isinstance(message_id, int) or isinstance(message_id, bool)
            or message_id not in by_id or not isinstance(text, str)
            or not 1 <= len(text) <= 200 or text not in str(by_id[message_id]["text"])
        ):
            raise ValueError("quote does not match canonical evidence")
        checked_quotes.append({
            "message_id": message_id,
            "role": by_id[message_id]["role"],
            "created_at": by_id[message_id]["created_at"],
            "text": text,
        })
    if not any(quote["role"] == "user" for quote in checked_quotes):
        raise ValueError("proposal needs a verbatim Sienna quote")
    reason = request.get("reason")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 1_000:
        raise ValueError("proposal needs a concise reason")

    proposed = original.replace(before, after, 1)
    document = {
        "schema": 1,
        "kind": "core_memory_proposal",
        "status": "pending_sienna_review",
        "target": target_name,
        "target_sha256": hashlib.sha256(original_bytes).hexdigest(),
        "conversation_id": conversation_id,
        "source_messages": [{
            "id": item["id"], "sender_id": item["sender_id"],
            "agent_id": item["agent_id"], "role": item["role"],
            "created_at": item["created_at"],
            "text_sha256": hashlib.sha256(str(item["text"]).encode("utf-8")).hexdigest(),
        } for item in messages],
        "quotes": checked_quotes,
        "reason": reason.strip(),
        "before": before,
        "after": after,
        "diff": "\n".join(difflib.unified_diff(
            original.splitlines(), proposed.splitlines(),
            fromfile=target_name + "@current", tofile=target_name + "@proposal", lineterm="",
        )),
        "fact_status": "human_review_required",
    }
    serialized = json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    proposal_id = hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:20]
    review_dir.mkdir(parents=True, exist_ok=True)
    path = review_dir / f"core-{proposal_id}.json"
    try:
        with path.open("x", encoding="utf-8") as output:
            output.write(serialized)
    except FileExistsError:
        if path.read_text(encoding="utf-8") != serialized:
            raise ValueError("proposal ID collision or modified draft") from None
    return path


def proposal_is_current(home_root: Path, proposal: dict[str, object]) -> bool:
    target_name = proposal.get("target")
    if not isinstance(target_name, str) or target_name not in CORE_FILES:
        return False
    target = home_root / target_name
    try:
        return (
            target.resolve().is_relative_to(home_root.resolve())
            and hashlib.sha256(target.read_bytes()).hexdigest() == proposal.get("target_sha256")
        )
    except OSError:
        return False


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Prepare a local, review-only core memory diff")
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--request", type=Path, required=True)
    args = parser.parse_args()
    if not args.db.is_file():
        parser.error("SQLite database does not exist")
    payload = json.loads(args.request.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        parser.error("request must be a JSON object")
    review_dir = Path(__file__).resolve().parents[1] / "output" / "memory-core-proposals"
    print(draft_core_proposal(ChatStorage(args.db), args.home, review_dir, payload))
