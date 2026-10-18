"""Validate a HIST-C OB official export against a stopped-volume restore."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sqlite3


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def index(root: Path, mappings: list[tuple[str, str]]) -> dict[str, dict[str, object]]:
    result = {}
    for actual, canonical in mappings:
        path = root / actual
        paths = [path] if path.is_file() else sorted(item for item in path.rglob("*") if item.is_file())
        for item in paths:
            relative = item.relative_to(path).as_posix() if path.is_dir() else ""
            key = canonical + (("/" + relative) if relative else "")
            result[key] = {"bytes": item.stat().st_size, "sha256": sha256(item)}
    return result


def sqlite_ok(path: Path) -> bool:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return connection.execute("pragma integrity_check").fetchone()[0] == "ok"
    finally:
        connection.close()


def sqlite_logical_index(path: Path) -> dict[str, dict[str, object]]:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        result = {}
        tables = [row[0] for row in connection.execute(
            "select name from sqlite_master where type='table' and name not like 'sqlite_%' order by name"
        )]
        for table in tables:
            quoted = '"' + table.replace('"', '""') + '"'
            columns = [row[1] for row in connection.execute(f"pragma table_info({quoted})")]
            rows = []
            for row in connection.execute(f"select * from {quoted}"):
                normalized = []
                for value in row:
                    if isinstance(value, bytes):
                        normalized.append({"blob_sha256": hashlib.sha256(value).hexdigest(), "bytes": len(value)})
                    else:
                        normalized.append(value)
                rows.append(normalized)
            rows.sort(key=lambda value: json.dumps(value, sort_keys=True, separators=(",", ":")))
            payload = json.dumps({"columns": columns, "rows": rows}, sort_keys=True, separators=(",", ":"))
            result[table] = {"row_count": len(rows), "sha256": hashlib.sha256(payload.encode()).hexdigest()}
        return result
    finally:
        connection.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--official", type=Path, required=True)
    parser.add_argument("--volume", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    official = index(args.official, [
        ("buckets/dynamic", "dynamic"), ("buckets/permanent", "permanent"),
        ("sources", "_sources"),
    ])
    volume = index(args.volume, [
        ("dynamic", "dynamic"), ("permanent", "permanent"),
        ("_sources", "_sources"),
    ])
    missing = sorted(set(official) - set(volume))
    extra = sorted(set(volume) - set(official))
    changed = sorted(key for key in set(official) & set(volume) if official[key] != volume[key])
    database_pairs = {
        "embeddings": (
            sqlite_logical_index(args.official / "embeddings.db"),
            sqlite_logical_index(args.volume / "embeddings.db"),
        ),
        "them": (
            sqlite_logical_index(args.official / "them/them.sqlite3"),
            sqlite_logical_index(args.volume / ".them/them.sqlite3"),
        ),
    }
    database_equal = {name: left == right for name, (left, right) in database_pairs.items()}
    result = {
        "schema": "hist-c-backup-validation-v1",
        "official_files": len(official),
        "volume_files_in_export_scope": len(volume),
        "missing": missing,
        "extra": extra,
        "changed": changed,
        "database_equal": database_equal,
        "database_tables": {
            name: {"official": left, "volume": right}
            for name, (left, right) in database_pairs.items()
        },
        "equal": not missing and not extra and not changed and all(database_equal.values()),
        "sqlite_integrity": {
            "official_embeddings": sqlite_ok(args.official / "embeddings.db"),
            "volume_embeddings": sqlite_ok(args.volume / "embeddings.db"),
            "official_them": sqlite_ok(args.official / "them/them.sqlite3"),
            "volume_them": sqlite_ok(args.volume / ".them/them.sqlite3"),
        },
    }
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, sort_keys=True))
    if not result["equal"] or not all(result["sqlite_integrity"].values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
