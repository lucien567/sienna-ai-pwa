"""Verify HIST-C payload values survive the production JavaScript gateway."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess

from import_history import build_item, load_candidates, save_manifest


NODE_ROUNDTRIP = """
let input = '';
process.stdin.setEncoding('utf8');
process.stdin.on('data', chunk => input += chunk);
process.stdin.on('end', () => process.stdout.write(JSON.stringify(JSON.parse(input))));
"""


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    candidates, conversations = load_candidates()
    by_id = {item.candidate_id: item for item in candidates}
    errors = []
    checked = 0
    for row in manifest["items"]:
        if row["status"] != "eligible":
            continue
        candidate = by_id[row["candidate_id"]]
        item, evidence = build_item(candidate, conversations[candidate.conversation_id][0])
        arguments = {
            "source_content": evidence["source_content"],
            "scope": evidence["conversation_id"],
            "policy_version": evidence["policy_version"],
            "items": [item],
        }
        encoded = json.dumps(arguments, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        process = subprocess.run(
            ["node", "-e", NODE_ROUNDTRIP], input=encoded, capture_output=True, check=False,
        )
        if process.returncode:
            errors.append({"candidate_id": candidate.candidate_id, "reason": "node_roundtrip_failed"})
        else:
            restored = json.loads(process.stdout.decode("utf-8"))
            if restored != arguments:
                errors.append({"candidate_id": candidate.candidate_id, "reason": "payload_value_changed"})
        checked += 1
    result = {
        "schema": "hist-c-gateway-isolation-v1",
        "checked": checked,
        "errors": errors,
    }
    save_manifest(args.output, result)
    print(json.dumps({"checked": checked, "errors": len(errors)}, sort_keys=True))
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
