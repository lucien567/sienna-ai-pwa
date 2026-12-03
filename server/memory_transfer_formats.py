"""Readers for verified portable memory formats. Uploaded archives are never extracted."""

from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import re
import sqlite3
from tempfile import TemporaryDirectory
import zipfile


def _ob_records(data, limit):
    with zipfile.ZipFile(BytesIO(data)) as archive:
        files = [item for item in archive.infolist() if not item.is_dir()]
        entries = {item.filename: item for item in files}
        if len(entries) != len(files) or len(files) > 20_000 or sum(item.file_size for item in files) > limit:
            raise ValueError("备份解压后的文件数量或大小超出限制")
        if any(path.startswith("/") or ".." in PurePosixPath(path).parts or "\\" in path for path in entries):
            raise ValueError("备份包含不安全路径")
        if "backup_manifest.json" not in entries:
            raise ValueError("ZIP 缺少 Ombre Brain 备份清单。Serein 请使用 SQLite 快照")
        manifest = json.loads(archive.read("backup_manifest.json"))
        if not isinstance(manifest, dict) or manifest.get("kind") != "ombre-brain-backup" or manifest.get("schema_version") != 1:
            raise ValueError("不支持的 Ombre Brain 备份版本")
        listed = manifest.get("files")
        if not isinstance(listed, list) or any(not isinstance(item, dict) or not isinstance(item.get("path"), str) for item in listed):
            raise ValueError("备份清单无效")
        expected = {item["path"]: item for item in listed}
        if len(expected) != len(listed) or set(expected) != entries.keys() - {"backup_manifest.json"}:
            raise ValueError("备份清单和 ZIP 内容不一致")

        def read(path):
            raw = archive.read(path)
            item = expected[path]
            if len(raw) != item.get("size") or sha256(raw).hexdigest() != item.get("sha256"):
                raise ValueError("Ombre Brain 备份完整性校验失败")
            return raw.decode("utf-8")

        sources = {}
        records = []
        source_bytes = 0
        for path in sorted(expected):
            if path in ("you/you.sqlite3", "them/them.sqlite3"):
                records.append({"_import_issue": f"模块 {path} 为派生状态，保留在原备份"})
            if not path.startswith("buckets/") or not path.endswith(".md"):
                continue
            document = read(path)
            header = re.match(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|\Z)", document, re.DOTALL)
            if not header:
                records.append({"_import_issue": f"{path} 缺少记忆文件头"})
                continue
            frontmatter = header[1]
            if (re.search(r"""(?im)^[ '"]*(?:lock_type|unlock_date|locked_by)[ '"]*:""", frontmatter)
                    or re.search(r"""(?im)^(?:type|source_tool):[ '"]*letter[ '"]*$""", frontmatter)
                    or "__letter__" in frontmatter
                    or "letter" in PurePosixPath(path).parts):
                records.append({"_import_issue": f"{path} 为信件或含访问限制，保留在原备份"})
                continue
            record = {"content": document[header.end():], "source": "ombre-brain",
                      "metadata": {"path": path, "frontmatter_yaml": frontmatter}, "sources": []}
            for target, keys in (("created_at", "created|created_at"), ("updated_at", "updated_at"),
                                 ("occurred_at", "occurred_at")):
                date = re.search(rf"(?m)^(?:{keys}):[ \t]*([^\r\n]+)", frontmatter)
                if date and date[1].strip(" '\""):
                    record[target] = date[1].strip(" '\"")
            for ref in dict.fromkeys(re.findall(r"\bsrc_[0-9a-f]{64}\b", frontmatter)):
                source_path = f"sources/{ref}.source"
                if source_path not in expected:
                    record = {"_import_issue": f"{path} 缺少原话来源 {ref}"}
                    break
                source_bytes += entries[source_path].file_size
                if source_bytes > limit:
                    raise ValueError("备份展开后的记忆证据超出大小限制")
                if ref not in sources:
                    sources[ref] = read(source_path)
                    if sha256(sources[ref].encode()).hexdigest() != ref[4:]:
                        raise ValueError("Ombre Brain 原文证据哈希不一致")
                record["sources"].append({"ref": ref, "text": sources[ref]})
            records.append(record)
        return records


def _serein_records(data):
    with TemporaryDirectory(prefix="sienna-memory-import-") as temp:
        path = Path(temp) / "serein.db"
        path.write_bytes(data)
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            return _read_serein_database(db)


def _read_serein_database(db):
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA query_only=ON")
    if db.execute("PRAGMA application_id").fetchone()[0] != 1397902897:
        raise ValueError("仅支持 Serein 导出的 SQLite 快照")
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if not 1 <= version <= 9:
        raise ValueError("不支持的 Serein 快照版本")
    tables = {row["name"] for row in db.execute("PRAGMA table_list") if row["type"] == "table"}
    allowed = {"documents", "revisions", "evidence_bindings", "sources", "evidence_actions", "deletions",
               "diary_entries", "diary_history", "diary_comments", "diary_source_refs", "historical_works"}
    db.set_authorizer(lambda action, table, *_: sqlite3.SQLITE_OK
                      if action == sqlite3.SQLITE_SELECT or action == sqlite3.SQLITE_READ and table in allowed & tables
                      else sqlite3.SQLITE_DENY)

    def query(sql, *args):
        return [dict(row) for row in db.execute(sql, args)]

    records = []
    deleted = {row["document_id"] for row in query("SELECT document_id FROM deletions")}
    for doc in query("SELECT * FROM documents ORDER BY id"):
        key = doc["id"]
        if key in deleted or doc["lifecycle"] != "active" or doc.get("manual_surface") == 0:
            records.append({"_import_issue": f"Serein 文档 {key} 已隐藏、归档或删除，保留在原备份"})
            continue
        revisions = query("SELECT * FROM revisions WHERE document_id=? ORDER BY number", key)
        current = next((row for row in revisions if row["number"] == doc["revision"]), None)
        if current is None:
            records.append({"_import_issue": f"Serein 文档 {key} 缺少当前版本"})
            continue
        evidence = []
        for binding in query("SELECT * FROM evidence_bindings WHERE document_id=? AND active=1 ORDER BY id", key):
            rows = query("SELECT * FROM sources WHERE id=?", binding["source_id"])
            evidence.extend({"binding": binding, "source": source, "actions": query(
                "SELECT * FROM evidence_actions WHERE binding_id=? ORDER BY occurred_at,id", binding["id"])}
                for source in rows)
        records.append({"content": current["body_md"], "source": "serein", "created_at": doc["created_at"],
                        "updated_at": doc["updated_at"], "metadata": {"document": doc, "current": current},
                        "sources": evidence, "revisions": revisions})
    if "diary_entries" in tables:
        for entry in query("SELECT * FROM diary_entries ORDER BY id"):
            key = entry["id"]
            try:
                unlock = datetime.fromisoformat(entry["unlock_at"]) if entry["unlock_at"] else None
                locked = unlock is not None and (unlock.tzinfo is None or unlock > datetime.now(timezone.utc))
            except (TypeError, ValueError):
                locked = True
            if entry["visibility"] != "active" or entry["deleted_at"] or locked:
                records.append({"_import_issue": f"Serein 日记 {key} 尚不可读取，保留在原备份"})
                continue
            records.append({"content": entry["body_md"], "source": "serein",
                            "occurred_at": entry["day"], "created_at": entry["created_at"],
                            "updated_at": entry["updated_at"], "metadata": {"entry": entry, "comments": query(
                                "SELECT * FROM diary_comments WHERE entry_id=? ORDER BY id", key)},
                            "sources": query("SELECT * FROM sources WHERE id=?", entry["source_id"]),
                            "source_refs": query("SELECT * FROM diary_source_refs WHERE entry_id=? ORDER BY id", key)
                            if "diary_source_refs" in tables else [],
                            "revisions": query("SELECT * FROM diary_history WHERE entry_id=? ORDER BY revision,id", key)})
    if "historical_works" in tables:
        for work in query("SELECT id FROM historical_works ORDER BY id"):
            records.append({"_import_issue": f"Serein 历史归档 {work['id']} 保留在原备份"})
    return records


def read_import(data, native_format, limit):
    if not data or len(data) > limit:
        raise ValueError("请选择非空文件，文件大小上限为 64 MiB")
    try:
        if data.startswith(b"PK\x03\x04"):
            return "ombre-brain", _ob_records(data, limit)
        if data.startswith(b"SQLite format 3\x00"):
            return "serein", _serein_records(data)
        value = json.loads(data.decode("utf-8-sig"))
        if isinstance(value, list):
            return "json", value
        if isinstance(value, dict) and isinstance(value.get("memories"), list):
            fmt = value.get("format", native_format)
            version = value.get("version", 1)
            if fmt == native_format and type(version) is int and version == 1:
                return "json", value["memories"]
    except (UnicodeError, json.JSONDecodeError, sqlite3.Error, zipfile.BadZipFile, NotImplementedError,
            RuntimeError, RecursionError, KeyError, TypeError, OverflowError) as exc:
        raise ValueError("无法读取文件，或文件格式、版本不受支持") from exc
    raise ValueError("请选择小家记忆 JSON、Ombre Brain 备份 ZIP 或 Serein SQLite 快照")
