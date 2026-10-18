"""Prove HIST-C did not change pre-existing bucket or SourceStore files."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from import_history import save_manifest


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inventory(root: Path) -> dict[str, str]:
    result = {}
    for name in ("dynamic", "permanent", "_sources"):
        base = root / name
        if not base.exists():
            continue
        for path in sorted(item for item in base.rglob("*") if item.is_file()):
            result[path.relative_to(root).as_posix()] = digest(path)
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--current", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--allow-changed-bucket-id", action="append", default=[])
    args = parser.parse_args()
    before = inventory(args.before)
    current = inventory(args.current)
    missing = sorted(set(before) - set(current))
    changed = sorted(path for path in set(before) & set(current) if before[path] != current[path])
    allowed_changed = sorted(
        path for path in changed
        if any(path.endswith(f"_{bucket_id}.md") for bucket_id in args.allow_changed_bucket_id)
    )
    unexpected_changed = sorted(set(changed) - set(allowed_changed))
    result = {
        "schema": "hist-c-existing-vault-comparison-v1",
        "before_files": len(before),
        "current_files": len(current),
        "new_files": len(set(current) - set(before)),
        "missing": missing,
        "changed": changed,
        "allowed_changed": allowed_changed,
        "unexpected_changed": unexpected_changed,
        "equal_existing": not missing and not unexpected_changed,
    }
    save_manifest(args.output, result)
    print(json.dumps({key: value for key, value in result.items() if key not in {"missing", "changed"}}, sort_keys=True))
    if not result["equal_existing"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
