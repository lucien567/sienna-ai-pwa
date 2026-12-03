"""Portable, lossless snapshots and resumable imports for the long-term memory library."""

from datetime import datetime, timezone
from hashlib import sha256
import json
import sqlite3

from server.memory_transfer_formats import read_import
from server.memory_types import TYPE_FIELDS, validate_memory_metadata, memory_layer

FORMAT = "sienna-memory-library"
MAX_UPLOAD = 64 * 1024 * 1024
BATCH_SIZE = 20
_FIELDS = ("content", "kind", "created_at", "updated_at", "occurred_at")


def _now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _fingerprint(record):
    normalized = {**record, **validate_memory_metadata(record, legacy=True)}
    normalized.pop("layer", None)  # Derived from timestamps and changes without edits.
    for key in ("weight", "intensity"):
        if normalized[key] is not None:
            normalized[key] = float(normalized[key])
    return sha256(_json(normalized).encode()).hexdigest()


def _validate(value):
    if isinstance(value, dict) and isinstance(value.get("_import_issue"), str):
        raise ValueError(value["_import_issue"])
    if not isinstance(value, dict) or not isinstance(value.get("content"), str) or not value["content"].strip():
        raise ValueError("缺少有效记忆正文")
    record = {**value, "kind": value.get("kind", "experience")}
    if record["kind"] not in ("state", "experience"):
        raise ValueError("记忆类型无效")
    for key in ("created_at", "updated_at", "occurred_at"):
        if record.get(key) is not None and (not isinstance(record[key], str) or not record[key].strip()):
            raise ValueError("原始日期必须为非空字符串")
    for key in ("sources", "revisions"):
        if key in record and not isinstance(record[key], list):
            raise ValueError("来源及版本历史必须为列表")
        record.setdefault(key, [])
    if any(key in record for key in TYPE_FIELDS):
        record.update(validate_memory_metadata(record, legacy=True))
    _fingerprint(record)
    return record


class MemoryTransfer:
    def __init__(self, storage):
        self.storage = storage

    def _record(self, db, row, source_text=None):
        memory_id = row["id"]
        if row["record"] is not None:
            record = json.loads(row["record"])
            if row["updated_at"] != row["imported_at"]:
                record.update(content=row["content"], kind=row["kind"], updated_at=row["updated_at"])
        else:
            record = {key: row[key] for key in _FIELDS}
            record.update(sources=[], revisions=[])
        if True:
            record.update({key: row[key] for key in TYPE_FIELDS})
            if record["pinned"] is not None:
                record["pinned"] = bool(record["pinned"])
        record["layer"] = memory_layer(dict(row))
        record["weight"] = 0.5 if row["weight"] is None else row["weight"]
        for source in db.execute("""
            SELECT s.*, m.role, m.sender_id, m.text, m.turn_context
            FROM (
              SELECT message_id, conversation_id, space, occurred_at FROM memory_sources WHERE memory_id=?
              UNION
              SELECT source_message_id, source_conversation_id, source_space, occurred_at
              FROM long_term_memories WHERE id=? AND source_message_id IS NOT NULL
            ) s LEFT JOIN messages m ON m.id=s.message_id AND m.conversation_id=s.conversation_id
            ORDER BY s.occurred_at, s.message_id
        """, (memory_id, memory_id)):
            item = dict(source)
            if source_text is not None and item["sender_id"] is not None:
                item["text"] = source_text(item)
            elif item["sender_id"] == "co-reading":
                item["text"] = (item["turn_context"] or "").partition("【共读真实 Sienna 事件】")[2].strip()
            item.pop("turn_context")
            if item not in record["sources"]:
                record["sources"].append(item)
        for revision in db.execute("""
            SELECT content, kind, changed_at, origin, version_at FROM memory_revisions
            WHERE memory_id=? ORDER BY id
        """, (memory_id,)):
            item = dict(revision)
            if item not in record["revisions"]:
                record["revisions"].append(item)
        return record

    def _records(self, db, content=None):
        rows = db.execute("""
            SELECT m.*, p.record, p.imported_at FROM long_term_memories m
            LEFT JOIN memory_import_provenance p ON p.memory_id=m.id
            WHERE ? IS NULL OR m.content=? ORDER BY m.id
        """, (content, content))
        return [self._record(db, row) for row in rows]

    def read(self, memory_id: int, *, source_text=None):
        self.storage.initialize()
        with self.storage._database() as db:
            db.execute("BEGIN")
            row = db.execute("""
                SELECT m.*, p.record, p.imported_at FROM long_term_memories m
                LEFT JOIN memory_import_provenance p ON p.memory_id=m.id WHERE m.id=?
            """, (memory_id,)).fetchone()
            if row is None:
                return None
            return {**self._record(db, row, source_text), "id": memory_id, "edit_version": row["updated_at"]}

    def _snapshot(self, db):
        return {"format": FORMAT, "version": 1, "exported_at": _now(), "memories": self._records(db)}

    def export(self):
        self.storage.initialize()
        with self.storage._database() as db:
            db.execute("BEGIN")
            return self._snapshot(db)

    @staticmethod
    def _job(db, job_id):
        row = db.execute("""
            SELECT id, created_at, format, status, total, valid, duplicates, invalid, issues,
                   processed, inserted, skipped, rolled_back, error, backup IS NOT NULL AS has_backup
            FROM memory_import_jobs WHERE id=?
        """, (job_id,)).fetchone()
        if row is None:
            raise LookupError("导入记录不存在")
        return {**dict(row), "issues": json.loads(row["issues"])}

    def jobs(self):
        self.storage.initialize()
        with self.storage._database() as db:
            ids = db.execute("""
                SELECT id FROM memory_import_jobs
                WHERE status IN ('preview','in_progress','failed')
                   OR id IN (SELECT id FROM memory_import_jobs ORDER BY id DESC LIMIT 20)
                ORDER BY id DESC
            """)
            return [self._job(db, row["id"]) for row in ids]

    def preview(self, data):
        format_name, rows = read_import(data, FORMAT, MAX_UPLOAD)
        self.storage.initialize()
        with self.storage._database() as db:
            db.execute("BEGIN")
            known = {_fingerprint(record) for record in self._records(db)}
        valid, issues, duplicates, invalid = [], [], 0, 0
        for position, value in enumerate(rows, 1):
            try:
                record = _validate(value)
                fingerprint = _fingerprint(record)
            except (ValueError, UnicodeError, RecursionError) as exc:
                invalid += 1
                if len(issues) < 50:
                    label = str(exc) if type(exc) is ValueError else "记录编码或结构无效"
                    issues.append({"position": position, "error": label})
                continue
            if fingerprint in known:
                duplicates += 1
                continue
            known.add(fingerprint)
            valid.append((position, _json(record)))
        with self.storage._database() as db:
            job_id = db.execute("""
                INSERT INTO memory_import_jobs (created_at, format, total, valid, duplicates, invalid, issues)
                VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING id
            """, (_now(), format_name, len(rows), len(valid), duplicates, invalid, _json(issues))).fetchone()["id"]
            db.executemany("INSERT INTO memory_import_items (job_id, position, record) VALUES (?, ?, ?)",
                           [(job_id, position, record) for position, record in valid])
            return self._job(db, job_id)

    def advance(self, job_id):
        self.storage.initialize()
        try:
            with self.storage._database() as db:
                db.execute("BEGIN IMMEDIATE")
                job = self._job(db, job_id)
                if job["status"] in ("complete", "rolled_back"):
                    return job
                if not job["has_backup"]:
                    db.execute("UPDATE memory_import_jobs SET backup=? WHERE id=?", (_json(self._snapshot(db)), job_id))
                batch = db.execute("""
                    SELECT position, record FROM memory_import_items
                    WHERE job_id=? AND record IS NOT NULL ORDER BY position LIMIT ?
                """, (job_id, BATCH_SIZE)).fetchall()
                inserted = 0
                for item in batch:
                    record = json.loads(item["record"])
                    fingerprint = _fingerprint(record)
                    memory_id = None
                    duplicate = any(_fingerprint(existing) == fingerprint
                                    for existing in self._records(db, record["content"]))
                    if not duplicate:
                        now = _now()
                        memory_id = db.execute("""
                            INSERT INTO long_term_memories (content, kind, created_at, updated_at, occurred_at)
                            VALUES (?, ?, ?, ?, ?) RETURNING id
                        """, (record["content"], record["kind"], record.get("created_at") or now,
                              now, record.get("occurred_at") or record.get("created_at"))).fetchone()["id"]
                        if any(key in record for key in TYPE_FIELDS):
                            fields = validate_memory_metadata(record, legacy=True)
                            db.execute("UPDATE long_term_memories SET " + ", ".join(key + "=?" for key in TYPE_FIELDS) + " WHERE id=?",
                                       (*[fields[key] for key in TYPE_FIELDS], memory_id))
                        db.execute("INSERT INTO memory_import_provenance VALUES (?, ?, ?)",
                                   (memory_id, item["record"], now))
                        inserted += 1
                    db.execute("""
                        UPDATE memory_import_items SET record=NULL, memory_id=? WHERE job_id=? AND position=?
                    """, (memory_id, job_id, item["position"]))
                processed = job["processed"] + len(batch)
                db.execute("""
                    UPDATE memory_import_jobs SET status=?, processed=?, inserted=inserted+?,
                        skipped=skipped+?, error=NULL WHERE id=?
                """, ("complete" if processed == job["valid"] else "in_progress",
                      processed, inserted, len(batch) - inserted, job_id))
                return self._job(db, job_id)
        except sqlite3.Error:
            with self.storage._database() as db:
                db.execute("""
                    UPDATE memory_import_jobs SET status='failed', error='本批写入失败，可以重试'
                    WHERE id=? AND status IN ('preview', 'in_progress', 'failed')
                """, (job_id,))
                return self._job(db, job_id)

    def backup(self, job_id):
        self.storage.initialize()
        with self.storage._database() as db:
            self._job(db, job_id)
            backup = db.execute("SELECT backup FROM memory_import_jobs WHERE id=?", (job_id,)).fetchone()[0]
            if backup is None:
                raise LookupError("导入尚未生成备份")
            return json.loads(backup)

    def rollback(self, job_id):
        self.storage.initialize()
        with self.storage._database() as db:
            db.execute("BEGIN IMMEDIATE")
            job = self._job(db, job_id)
            if job["status"] == "rolled_back":
                return job
            changed = db.execute("""
                DELETE FROM long_term_memories AS m WHERE id IN (
                    SELECT memory_id FROM memory_import_items WHERE job_id=?
                ) AND EXISTS (
                    SELECT 1 FROM memory_import_provenance p WHERE p.memory_id=m.id AND p.imported_at=m.updated_at
                ) AND NOT EXISTS (SELECT 1 FROM memory_sources s WHERE s.memory_id=m.id)
                AND NOT EXISTS (SELECT 1 FROM memory_revisions r WHERE r.memory_id=m.id)
            """, (job_id,)).rowcount
            db.execute("UPDATE memory_import_items SET record=NULL WHERE job_id=?", (job_id,))
            db.execute("UPDATE memory_import_jobs SET status='rolled_back', rolled_back=?, error=NULL WHERE id=?",
                       (changed, job_id))
            return self._job(db, job_id)
