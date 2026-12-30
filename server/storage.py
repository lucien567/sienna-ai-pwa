"""SQLite ownership for the one-to-one home chat.

The small repository follows AionsHome's FastAPI + SQLite conversation pattern
without importing its unrelated feature tables.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import sqlite3
import threading
from contextlib import contextmanager, nullcontext
from datetime import datetime, time as datetime_time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from itertools import islice
from pathlib import Path
from typing import Iterator
from server import history_search, model_calls
from server.memory_segments import LONG_MEMORY_LIMIT, is_long_memory, memory_segments, segment_key, segment_text
from server.memory_types import TYPE_FIELDS, validate_memory_metadata, memory_layer
from server.drives import config_from_db, apply_feels, active_moods
from server.dreams import decay_dreams


_LOG = logging.getLogger(__name__)
_MEMORY_ORGANIZER_RUN_LEASE = timedelta(minutes=5)


_VISUAL_JOBS_SCHEMA = """
CREATE TABLE IF NOT EXISTS visual_jobs (
    id TEXT PRIMARY KEY,
    source INTEGER REFERENCES messages(id) ON DELETE CASCADE,
    conversation TEXT NOT NULL,
    hook_decision_id INTEGER,
    delivery_message_id INTEGER REFERENCES messages(id) ON DELETE SET NULL,
    fingerprint TEXT UNIQUE NOT NULL,
    status TEXT NOT NULL,
    result TEXT DEFAULT '',
    error TEXT DEFAULT '',
    purpose TEXT NOT NULL DEFAULT 'chat',
    profile_id TEXT NOT NULL DEFAULT '',
    profile_snapshot TEXT NOT NULL DEFAULT '',
    request_data TEXT NOT NULL DEFAULT '',
    protocol TEXT NOT NULL DEFAULT '',
    task_mode TEXT NOT NULL DEFAULT '',
    submission_state TEXT NOT NULL DEFAULT '',
    upstream_id TEXT NOT NULL DEFAULT '',
    poll_url TEXT NOT NULL DEFAULT '',
    upstream_status TEXT NOT NULL DEFAULT '',
    idempotency_key TEXT NOT NULL DEFAULT '',
    http_status INTEGER,
    created_at REAL NOT NULL DEFAULT 0,
    submitted_at REAL,
    next_poll_at REAL,
    updated_at REAL NOT NULL DEFAULT 0
)
"""


class ChatStorage:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._initialized = False
        self._init_lock = threading.Lock()
        self._summary_locks: dict[str, asyncio.Lock] = {}

    def summary_lock(self, conversation_id: str) -> asyncio.Lock:
        return self._summary_locks.setdefault(conversation_id, asyncio.Lock())

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    @contextmanager
    def _database(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _attach_memory_sources(db, memory_id: int, ids: list[int]) -> bool:
        inserted = 0
        for message_id in dict.fromkeys(ids):
            row = db.execute("SELECT id, conversation_id, created_at FROM messages WHERE id=?", (message_id,)).fetchone()
            if row is None:
                raise ValueError("原始消息不存在")
            inserted += db.execute(
                "INSERT OR IGNORE INTO memory_sources VALUES (?, ?, ?, ?, ?)",
                (memory_id, message_id, row["conversation_id"],
                 "reading" if row["conversation_id"].startswith("reading-") else "chat", row["created_at"]),
            ).rowcount
        return inserted > 0

    @staticmethod
    def _find_memory_retry(db, content: str, ids: list[int], kind: str, fields: dict) -> sqlite3.Row | None:
        # Separate interactions can have identical content.
        source_message_id = ids[0]
        source_ids = set(ids)
        candidates = db.execute(
            """SELECT * FROM long_term_memories
               WHERE (source_message_id=? OR id IN (SELECT memory_id FROM memory_sources WHERE message_id=?))
                 AND content=? AND kind=? AND memory_type=?
                 AND mood IS ? AND intensity IS ? AND title IS ?
               ORDER BY id""",
            (source_message_id, source_message_id, content, kind, fields["memory_type"],
             fields["mood"], fields["intensity"], fields["title"]),
        )
        for existing in candidates:
            existing_ids = {row["message_id"] for row in db.execute(
                "SELECT message_id FROM memory_sources WHERE memory_id=?", (existing["id"],)
            )}
            if existing["source_message_id"] is not None:
                existing_ids.add(existing["source_message_id"])
            if existing_ids == source_ids:
                return existing
        return None

    def _create_memory(self, db, content: str, source_message_id: int | None,
                       ids: list[int], kind: str, now: str, metadata: dict | None = None) -> tuple[dict, bool]:
        fields = validate_memory_metadata(metadata or {}, legacy=metadata is None, moods=tuple(config_from_db(db)['moods']))
        if source_message_id is not None:
            existing = self._find_memory_retry(db, content, ids, kind, fields)
            if existing is not None:
                return dict(existing), False
        if source_message_id is None:
            row = db.execute(
                "INSERT INTO long_term_memories (content, kind, created_at, updated_at) VALUES (?, ?, ?, ?) RETURNING *",
                (content, kind, now, now),
            ).fetchone()
        else:
            row = db.execute(
                """
                INSERT INTO long_term_memories
                  (content, kind, created_at, updated_at, source_message_id,
                   source_conversation_id, source_space, occurred_at)
                SELECT ?, ?, ?, ?, id, conversation_id,
                       CASE WHEN conversation_id LIKE 'reading-%' THEN 'reading' ELSE 'chat' END,
                       created_at
                FROM messages WHERE id = ?
                RETURNING *
                """,
                (content, kind, now, now, source_message_id),
            ).fetchone()
            if row is None:
                raise ValueError("原始消息不存在")
        db.execute("UPDATE long_term_memories SET " + ", ".join(key + "=?" for key in TYPE_FIELDS) + " WHERE id=?",
                   (*[fields[key] for key in TYPE_FIELDS], row["id"]))
        self._attach_memory_sources(db, row["id"], ids)
        return dict(db.execute("SELECT * FROM long_term_memories WHERE id=?", (row["id"],)).fetchone()), True

    def create_memory(self, content: str, source_message_id: int | None = None, *,
                      source_message_ids: list[int] | None = None, kind: str = "experience",
                      metadata: dict | None = None) -> dict:
        self.initialize()
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        ids = ([source_message_id] if source_message_id is not None else []) + (source_message_ids or [])
        primary = ids[0] if ids else None
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            row, _ = self._create_memory(db, content, primary, ids, kind, now, metadata)
            return row

    def _write_rock_record(self, db, record, now):
        content, metadata, ids = record["content"], record["metadata"], record["source_ids"]
        return self._create_memory(db, content, ids[0], ids, "experience", now, metadata)

    def write_rock_records(self, records, *, reply_id=None):
        self.initialize()
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            rows, feels = [], []
            seen_feels = set()
            for record in records:
                if record["metadata"]["memory_type"] == "feel":
                    # Current effects are independent of long-term memory deduplication.
                    # Exact repeats in this batch settle once; source receipts cover retries.
                    key = (record["content"], record["metadata"]["mood"], tuple(sorted(record["source_ids"])))
                    if key not in seen_feels:
                        seen_feels.add(key)
                        feels.append(record)
                    if not record.get("save", True):
                        continue
                row, _ = self._write_rock_record(db, record, now)
                rows.append(row)
            apply_feels(db, feels, datetime.fromisoformat(now), reply_id=reply_id)
            return rows

    def memory_sources(self, memory_id: int) -> list[dict]:
        self.initialize()
        with self._database() as db:
            rows = db.execute(
                """
                SELECT message_id, conversation_id, space, occurred_at FROM memory_sources WHERE memory_id=?
                UNION
                SELECT source_message_id, source_conversation_id, source_space, occurred_at
                FROM long_term_memories WHERE id=? AND source_message_id IS NOT NULL
                ORDER BY occurred_at, message_id
                """,
                (memory_id, memory_id),
            ).fetchall()
            return [dict(row) for row in rows]

    def memory_history(self, memory_id: int) -> list[dict]:
        self.initialize()
        with self._database() as db:
            rows = db.execute(
                """
                SELECT content, kind, changed_at, origin, version_at
                FROM memory_revisions WHERE memory_id=? ORDER BY id DESC LIMIT 20
                """,
                (memory_id,),
            ).fetchall()
            return [dict(row) for row in rows]

    def read_memory(self, memory_id: int) -> dict | None:
        self.initialize()
        with self._database() as db:
            row = db.execute("SELECT * FROM long_term_memories WHERE id = ?", (memory_id,)).fetchone()
            return dict(row) if row else None

    def search_memories(self, query: str, limit: int, *, include_archived: bool = True) -> list[dict]:
        self.initialize()
        with self._database() as db:
            rows = db.execute(
                "SELECT * FROM long_term_memories WHERE instr(lower(content), lower(?)) > 0 "
                "AND (? OR archived=0) ORDER BY updated_at DESC, id DESC LIMIT ?", (query, include_archived, limit),
            ).fetchall()
            return [dict(row) for row in rows]

    def browse_memories(self, query: str, before_id: int, limit: int, category: str = '', layer: str = '') -> list[dict]:
        self.initialize()
        with self._database() as db:
            rows = db.execute("""
                SELECT id, kind, memory_type, mood, intensity, COALESCE(weight,0.5) AS weight, pinned, title, created_at, occurred_at, archived, surface_count, last_surfaced_at, substr(content, 1, 220) AS excerpt
                FROM long_term_memories
                WHERE id < ? AND (?='' OR instr(lower(content), lower(?)) > 0 OR instr(lower(COALESCE(title,'')),lower(?)) > 0)
                AND (?='' OR memory_type=?)
                AND (?='' OR (CASE WHEN archived=1 THEN 'archived' WHEN pinned=1 THEN 'pinned'
                   WHEN julianday('now')-julianday(COALESCE(last_surfaced_at,created_at))<7 THEN 'active'
                   WHEN julianday('now')-julianday(COALESCE(last_surfaced_at,created_at))<30 THEN 'faded' ELSE 'sleeping' END)=?)
                ORDER BY id DESC LIMIT ?
            """, (before_id, query, query, query, category, category, layer, layer, limit)).fetchall()
        return [dict(row, layer=memory_layer(dict(row))) for row in rows]

    def recall_memory_rows(self, conversation_id: str, scope: str, index_key: str, *, include_archived=False) -> list[dict]:
        self.initialize()
        filters = {
            "global": ("", ()),
            "space": ("WHERE m.source_space = ?", ("reading" if conversation_id.startswith("reading-") else "chat",)),
            "conversation": ("WHERE m.source_conversation_id = ?", (conversation_id,)),
        }
        condition, args = filters[scope]
        if not include_archived:
            condition += (" AND " if condition else "WHERE ") + "m.archived=0"
        with self._database() as db:
            db.execute("BEGIN")
            rows = db.execute(
                f"""
                SELECT m.*, v.vector, (
                    SELECT json_group_array(s.message_id) FROM memory_sources s WHERE s.memory_id=m.id
                ) AS linked_source_ids FROM long_term_memories AS m
                LEFT JOIN memory_vectors AS v ON v.memory_id = m.id AND v.index_key = ?
                {condition} ORDER BY m.updated_at DESC, m.id DESC
                """,
                (index_key, *args),
            ).fetchall()
            result = [dict(row, segments=[]) for row in rows]
            if index_key:
                by_id = {row["id"]: row for row in result}
                for part in db.execute(f"""
                    SELECT s.* FROM memory_segment_vectors s JOIN long_term_memories m
                    ON m.id=s.memory_id AND m.updated_at=s.memory_version
                    {condition + (' AND ' if condition else 'WHERE ')}s.index_key=?
                    ORDER BY s.memory_id,s.part
                """, (*args, segment_key(index_key))):
                    by_id[part["memory_id"]]["segments"].append(dict(part))
            return result

    def set_memory_management(self, memory_id, *, pinned=None, archived=None):
        self.initialize()
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM long_term_memories WHERE id=?", (memory_id,)).fetchone()
            if row is None:
                return None
            if row["memory_type"] == "dream":
                decay_dreams(db, memory_id=memory_id)
            db.execute("UPDATE long_term_memories SET pinned=?, archived=? WHERE id=?",
                       (row["pinned"] if pinned is None else int(pinned),
                        row["archived"] if archived is None else int(archived), memory_id))
            result = dict(db.execute("SELECT * FROM long_term_memories WHERE id=?", (memory_id,)).fetchone())
            return dict(result, layer=memory_layer(result))

    def record_memory_surfaces(self, assistant_id, ids):
        self.initialize()
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS memory_surface_receipts (assistant_id INTEGER NOT NULL, memory_id INTEGER NOT NULL, PRIMARY KEY(assistant_id,memory_id))")
            for memory_id in set(ids):
                receipt = db.execute("INSERT OR IGNORE INTO memory_surface_receipts SELECT ?,id FROM long_term_memories WHERE id=?", (assistant_id, memory_id))
                if receipt.rowcount:
                    decay_dreams(db, datetime.fromisoformat(now), memory_id=memory_id)
                    db.execute("UPDATE long_term_memories SET surface_count=surface_count+1, last_surfaced_at=?, weight=CASE WHEN memory_type='dream' THEN weight ELSE MIN(1.0,COALESCE(weight,0.5)+0.05) END WHERE id=?", (now,memory_id))

    @staticmethod
    def _memory_index_generation(db) -> int:
        row = db.execute("SELECT value FROM app_preferences WHERE key='memory_index_generation'").fetchone()
        return int(row["value"]) if row else 0

    def memory_index_generation(self) -> int:
        self.initialize()
        with self._database() as db:
            return self._memory_index_generation(db)

    def reset_memory_index(self) -> None:
        self.initialize()
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            generation = self._memory_index_generation(db) + 1
            db.execute("""
                INSERT INTO app_preferences (key, value) VALUES ('memory_index_generation', ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value
            """, (str(generation),))
            db.execute("DELETE FROM memory_vectors")
            db.execute("DELETE FROM memory_segment_vectors")
            db.execute("DELETE FROM history_vectors")

    def memory_index_counts(self, index_key: str | None) -> dict:
        self.initialize()
        with self._database() as db:
            row = db.execute("""
                WITH parts AS (
                    SELECT s.memory_id,count(*) AS indexed,max(s.part_count) AS total
                    FROM memory_segment_vectors s JOIN long_term_memories m
                    ON m.id=s.memory_id AND m.updated_at=s.memory_version
                    WHERE s.index_key=? GROUP BY s.memory_id
                )
                SELECT count(*) AS total,
                    coalesce(sum(v.memory_id IS NOT NULL OR coalesce(p.indexed=p.total,0)),0) AS indexed,
                    coalesce(sum(length(m.content)>? AND m.memory_type IN ('memory','feel','dream','knowledge')),0) AS long_total,
                    coalesce(sum(length(m.content)>? AND m.memory_type IN ('memory','feel','dream','knowledge') AND coalesce(p.indexed=p.total,0)),0) AS long_indexed,
                    coalesce(sum(length(m.content)>? AND m.memory_type IN ('memory','feel','dream','knowledge') AND NOT coalesce(p.indexed=p.total,0) AND v.memory_id IS NOT NULL),0) AS old_available
                FROM long_term_memories m LEFT JOIN memory_vectors v ON v.memory_id=m.id AND v.index_key=?
                LEFT JOIN parts p ON p.memory_id=m.id
            """, (segment_key(index_key), LONG_MEMORY_LIMIT, LONG_MEMORY_LIMIT, LONG_MEMORY_LIMIT, index_key)).fetchone()
        return {"total": row["total"], "indexed": row["indexed"], "pending": row["total"] - row["indexed"],
                "segments": {"total": row["long_total"], "indexed": row["long_indexed"],
                             "pending": row["long_total"] - row["long_indexed"], "old_available": row["old_available"]}}

    @staticmethod
    def _index_listing(db, sql, params, page, *, order="id DESC"):
        db.execute("BEGIN")
        total = db.execute(f"SELECT count(*) FROM ({sql})", params).fetchone()[0]
        pages = max(1, (total + 5) // 6)
        page = min(pages, page)
        rows = db.execute(f"SELECT * FROM ({sql}) ORDER BY {order} LIMIT 6 OFFSET ?",
                          (*params, (page - 1) * 6))
        return {"items": [dict(row) for row in rows], "total": total, "page": page, "pages": pages}

    def memory_index_listing(self, index_key, configured, query, status, page, memory_filter=""):
        self.initialize()
        with self._database() as db:
            result = self._index_listing(db, """
                WITH parts AS (
                    SELECT s.memory_id,count(*) AS indexed,max(s.part_count) AS total
                    FROM memory_segment_vectors s JOIN long_term_memories m
                    ON m.id=s.memory_id AND m.updated_at=s.memory_version
                    WHERE s.index_key=? GROUP BY s.memory_id
                )
                SELECT * FROM (
                    SELECT m.id,m.title,m.content,m.memory_type,m.source_space,m.source_conversation_id,
                           m.source_message_id,m.occurred_at,m.archived,m.updated_at,
                           (length(m.content)>? AND m.memory_type IN ('memory','feel','dream','knowledge')) AS is_long,
                           coalesce(p.indexed=p.total,0) AS segments_ready,
                           CASE WHEN v.index_key=? OR p.indexed=p.total THEN 'indexed' WHEN v.index_key IS NOT NULL THEN 'stale'
                                ELSE ? END AS status, json_array_length(v.vector) AS dimensions
                    FROM long_term_memories m LEFT JOIN memory_vectors v ON v.memory_id=m.id
                    LEFT JOIN parts p ON p.memory_id=m.id
                    WHERE ?='' OR instr(lower(m.content),lower(?))>0 OR instr(lower(COALESCE(m.title,'')),lower(?))>0
                ) WHERE (?='' OR status=?) AND (
                    ?='' OR (?='long' AND is_long) OR
                    (?='pending' AND (status!='indexed' OR (is_long AND NOT segments_ready))))
            """, (segment_key(index_key), LONG_MEMORY_LIMIT, index_key, "pending" if configured else "unconfigured",
                  query, query, query, status, status, memory_filter, memory_filter, memory_filter), page)
            for item in result["items"]:
                parts = memory_segments(item["content"]) if is_long_memory(item) else []
                if not parts:
                    continue
                stored = {row["part"]: row for row in db.execute(
                    "SELECT part,index_key,memory_version,start_offset,end_offset FROM memory_segment_vectors WHERE memory_id=?", (item["id"],))}
                item["segments"] = []
                for part, (start, end) in enumerate(parts):
                    found = stored.get(part)
                    valid = found and found["index_key"] == segment_key(index_key) and found["memory_version"] == item["updated_at"] and (found["start_offset"], found["end_offset"]) == (start, end)
                    item["segments"].append({"part": part + 1, "start": start, "end": end,
                        "content": item["content"][start:end], "status": "indexed" if valid else "stale" if found else "pending" if configured else "unconfigured"})
            return result

    def refresh_history_segments(self, limit: int = 4) -> None:
        self.initialize()
        with self._database() as db:
            if not db.execute("SELECT 1 FROM history_index_dirty LIMIT 1").fetchone():
                return
            db.execute("BEGIN IMMEDIATE")
            conversations = db.execute(
                "SELECT conversation_id,first_reply_id FROM history_index_dirty ORDER BY rowid LIMIT ?", (limit,),
            ).fetchall()
            for owner, first_reply_id in conversations:
                if owner.startswith("annotation:"):
                    annotation = owner.removeprefix("annotation:")
                    updated = list(history_search.annotation_segments(db, annotation))
                    existing = db.execute("SELECT * FROM history_segments WHERE annotation_id=?", (annotation,))
                    self._replace_history_segments(db, updated, existing)
                    next_id = None
                else:
                    next_id = self._refresh_dialogue_segments(db, owner, first_reply_id)
                if next_id is None:
                    db.execute("DELETE FROM history_index_dirty WHERE conversation_id=?", (owner,))
                else:
                    db.execute("UPDATE history_index_dirty SET first_reply_id=? WHERE conversation_id=?",
                               (next_id, owner))

    @staticmethod
    def _replace_history_segments(db, updated, existing):
        old = {row["id"]: tuple(row) for row in existing}
        for row in updated:
            if old.pop(row[0], None) != row:
                db.execute("DELETE FROM history_segments WHERE id=?", (row[0],))
                db.execute("INSERT INTO history_segments VALUES (?,?,?,?,?,?,?,?)", row)
        db.executemany("DELETE FROM history_segments WHERE id=?", [(key,) for key in old])

    def _refresh_dialogue_segments(self, db, conversation_id, first_reply_id):
        # Recalculate from the preceding segment so an append can extend the tail.
        previous = db.execute(
            "SELECT max(id) FROM history_segments WHERE conversation_id=? AND id>=0 AND id<?",
            (conversation_id, first_reply_id),
        ).fetchone()[0]
        start = previous if previous is not None else 0
        rows = db.execute(history_search.EXCHANGES + " AND reply.conversation_id=? AND reply.id>=? ORDER BY reply.id",
                          (conversation_id, start))
        groups = history_search.segments(map(history_search.exchange, rows))
        updated = list(islice(groups, 64))
        following = next(groups, None)
        next_id = following[0] if following else None
        existing = db.execute("""
            SELECT * FROM history_segments WHERE conversation_id=? AND id>=? AND (? IS NULL OR id<?)
        """, (conversation_id, start, next_id, next_id))
        self._replace_history_segments(db, updated, existing)
        return next_id

    @staticmethod
    def _history_is_dirty():
        return """EXISTS (
            SELECT 1 FROM history_index_dirty d
            WHERE d.conversation_id=COALESCE('annotation:' || s.annotation_id,s.conversation_id)
              AND (s.annotation_id IS NOT NULL OR d.first_reply_id<=s.last_message_id)
        )"""

    def discard_dirty_history_segments(self):
        self.initialize()
        with self._database() as db:
            dirty = self._history_is_dirty()
            if db.execute(f"SELECT 1 FROM history_segments s WHERE {dirty} LIMIT 1").fetchone():
                db.execute(f"DELETE FROM history_segments AS s WHERE {dirty}")

    def _history_scope(self, db):
        visible = "s.conversation_id NOT LIKE 'reading-%'"
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='reading_books'").fetchone():
            visible += """ OR EXISTS (
                SELECT 1 FROM reading_books b WHERE b.id=substr(s.conversation_id,9)
                    AND b.position>=s.reading_position
            )"""
        return f"({visible}) AND NOT {self._history_is_dirty()}"

    def history_index_counts(self, index_key: str | None) -> dict:
        self.initialize()
        with self._database() as db:
            total, indexed = db.execute(f"""
                SELECT count(*), count(v.segment_id) FROM history_segments s
                LEFT JOIN history_vectors v ON v.segment_id=s.id AND v.index_key=?
                WHERE {self._history_scope(db)}
            """, (index_key,)).fetchone()
            preparing = db.execute("SELECT count(*) FROM history_index_dirty").fetchone()[0]
        return {"total": total, "indexed": indexed, "pending": total - indexed, "preparing": preparing}

    def history_index_listing(self, index_key, configured, conversation_id, page):
        self.initialize()
        with self._database() as db:
            scope = self._history_scope(db)
            if not conversation_id:
                return self._index_listing(db, f"""
                    SELECT s.conversation_id AS id, COALESCE(NULLIF(c.title,''), (
                        SELECT substr(replace(m.text, char(10), ' '), 1, 60) FROM messages m
                        WHERE m.conversation_id=s.conversation_id AND m.role='user' AND m.sender_id='sienna'
                        ORDER BY m.id LIMIT 1
                    ),s.conversation_id) AS title,
                           count(*) AS total, count(v.segment_id) AS indexed, max(s.completed_at) AS completed_at
                    FROM history_segments s LEFT JOIN conversations c ON c.id=s.conversation_id
                    LEFT JOIN history_vectors v ON v.segment_id=s.id AND v.index_key=?
                    WHERE {scope} GROUP BY s.conversation_id
                """, (index_key,), page, order="completed_at DESC, id")
            return self._index_listing(db, f"""
                SELECT s.id,s.conversation_id,s.content,s.annotation_id,s.reply_ids,s.completed_at,
                       CASE WHEN v.index_key=? THEN 'indexed' WHEN v.index_key IS NOT NULL THEN 'stale'
                            ELSE ? END AS status, json_array_length(v.vector) AS dimensions
                FROM history_segments s LEFT JOIN history_vectors v ON v.segment_id=s.id
                WHERE s.conversation_id=? AND {scope}
            """, (index_key, "pending" if configured else "unconfigured", conversation_id), page,
                order="completed_at DESC, id DESC")

    def pending_history_vectors(self, index_key: str, limit: int) -> list[dict]:
        self.refresh_history_segments()
        with self._database() as db:
            return [dict(row) for row in db.execute(f"""
                SELECT s.id,s.content,s.reply_ids FROM history_segments s
                LEFT JOIN history_vectors v ON v.segment_id=s.id AND v.index_key=?
                WHERE {self._history_scope(db)} AND v.segment_id IS NULL
                ORDER BY s.id LIMIT ?
            """, (index_key, limit))]

    def save_history_vectors(self, index_key, entries, generation):
        self.initialize()
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            if self._memory_index_generation(db) != generation:
                return
            db.executemany(f"""
                INSERT INTO history_vectors(segment_id,index_key,vector)
                SELECT s.id,?,? FROM history_segments s WHERE s.id=? AND s.content=? AND s.reply_ids=?
                  AND NOT {self._history_is_dirty()}
                ON CONFLICT(segment_id) DO UPDATE SET index_key=excluded.index_key,vector=excluded.vector
            """, [(index_key, json.dumps(vector), row["id"], row["content"], row["reply_ids"])
                  for row, vector in entries])

    def history_vector_rows(self, index_key, generation, current_message_id, *, as_of=None):
        self.initialize()
        with self._database() as db:
            if self._memory_index_generation(db) != generation:
                return []
            position, conversation_id = None, ""
            if as_of is not None:
                current_message_id = 2**63 - 1
            else:
                current = db.execute("SELECT conversation_id,turn_context,text,created_at FROM messages WHERE id=?",
                                     (current_message_id,)).fetchone()
                if current is None:
                    return []
                match = (history_search.READING_POSITION.search(current["turn_context"])
                         or history_search.READING_POSITION.search(current["text"]))
                conversation_id, as_of = current["conversation_id"], current["created_at"]
                if match and conversation_id.startswith("reading-"):
                    position = int(match[1])
            return [dict(row) for row in db.execute(f"""
                SELECT s.id,s.reply_ids,v.vector FROM history_segments s
                JOIN history_vectors v ON v.segment_id=s.id AND v.index_key=?
                WHERE {self._history_scope(db)} AND s.last_message_id<? AND s.completed_at<=?
                  AND (? IS NULL OR s.conversation_id<>? OR s.reading_position<=?)
            """, (index_key, current_message_id, as_of, position, conversation_id, position))]

    def record_space_transition(self, source, target, invitation_id=None):
        self.initialize()
        if source == target:
            return
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            for room in (source, target):
                if room.startswith("reading-"):
                    exists = db.execute("SELECT 1 FROM reading_books WHERE id=?", (room[8:],)).fetchone()
                else:
                    exists = db.execute("SELECT 1 FROM conversations WHERE id=?", (room,)).fetchone()
                if not exists and room != "main":
                    raise LookupError("会话不存在")
            if invitation_id is not None:
                row = db.execute("SELECT presentation FROM messages WHERE id=? AND conversation_id=? AND role='assistant' AND reply_status='succeeded'", (invitation_id, source)).fetchone()
                if not row or not any(action.get("type") == "reading_invite" and target == "reading-" + str(action.get("book_id"))
                                      for action in json.loads(row["presentation"]).get("actions", [])):
                    raise ValueError("邀请来源无效")
            last = db.execute("SELECT * FROM space_transitions ORDER BY id DESC LIMIT 1").fetchone()
            if last and last["source_conversation"] == source and last["target_conversation"] == target and last["invitation_message_id"] == invitation_id:
                return
            db.execute("INSERT INTO space_transitions(source_conversation,target_conversation,invitation_message_id,created_at) VALUES (?,?,?,?)",
                       (source, target, invitation_id, datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")))

    def space_visits(self, conversation_id, cutoff):
        """Walk the actual connected navigation path as of the requesting message."""
        self.initialize()
        with self._database() as db:
            rows = db.execute("SELECT * FROM space_transitions WHERE created_at<=? ORDER BY id DESC", (cutoff,))
            invitation = None
            visited = False
            for row in rows:
                if row["target_conversation"] != conversation_id or not (
                    row["source_conversation"].startswith("reading-") or conversation_id.startswith("reading-")
                ):
                    if visited:
                        yield conversation_id, row["created_at"], cutoff, invitation
                    return
                yield conversation_id, row["created_at"], cutoff, invitation
                visited = True
                invitation = (row["invitation_message_id"], row["target_conversation"]) if row["invitation_message_id"] else None
                conversation_id, cutoff = row["source_conversation"], row["created_at"]
            if visited:
                yield conversation_id, None, cutoff, invitation

    def space_visit_exchanges(self, conversation_id, start, end, current_message_id, cutoff):
        self.initialize()
        with self._database() as db:
            rows = db.execute(history_search.EXCHANGES + """
                AND reply.conversation_id=? AND reply.id<? AND source.id<?
                AND max(COALESCE(completed.completed_at,reply.created_at),COALESCE(reply.reply_completed_at,reply.created_at))<=?
                AND source.created_at<=? AND (? IS NULL OR source.created_at>=?)
                ORDER BY completed_at DESC,reply.id DESC
            """, (conversation_id, current_message_id, current_message_id, cutoff, end, start, start))
            for row in rows:
                yield history_search.exchange(row)

    def space_visit_standalone(self, conversation_id, start, end, current_message_id, cutoff):
        self.initialize()
        with self._database() as db:
            return [dict(row) for row in db.execute("""SELECT source.* FROM messages source
                WHERE source.conversation_id=? AND source.id<?
                AND source.created_at<=? AND (? IS NULL OR source.created_at>=?)
                AND ((source.sender_id='sienna' AND source.role='user'
                  AND NOT EXISTS (SELECT 1 FROM messages reply WHERE reply.reply_to_message_id=source.id
                    AND reply.reply_status='succeeded' AND reply.id<? AND COALESCE(reply.reply_completed_at,reply.created_at)<=?))
                  OR (source.role='assistant' AND source.reply_status='succeeded' AND source.reply_to_message_id IS NULL))
                ORDER BY source.created_at DESC,source.id DESC""", (conversation_id, current_message_id, end, start, start, current_message_id, cutoff))]

    def search_history_exchanges(self, current_message_id, terms, semantic_ids=(), *, recent_cutoff=None, as_of=None,
                                 conversation_id=""):
        self.initialize()
        with self._database() as db:
            if as_of is None:
                current = db.execute("SELECT conversation_id,created_at FROM messages WHERE id=?", (current_message_id,)).fetchone()
                if current is None:
                    return []
                conversation_id = current["conversation_id"]
                cutoff = current["created_at"]
            else:
                current_message_id = 2**63 - 1
                cutoff = as_of
            sql = history_search.EXCHANGES + """
                AND reply.id < ? AND source.id < ?
                AND max(COALESCE(completed.completed_at, reply.created_at),
                        COALESCE(reply.reply_completed_at, reply.created_at)) <= ?
            """
            params = [current_message_id, current_message_id, cutoff]
            if recent_cutoff is not None:
                sql += " AND reply.conversation_id<>?"
                sql += " AND julianday(max(COALESCE(completed.completed_at,reply.created_at),COALESCE(reply.reply_completed_at,reply.created_at))) >= julianday(?)"
                params.extend((conversation_id, recent_cutoff))
                sql += " ORDER BY completed_at DESC, reply.id DESC"
            else:
                predicate, values = history_search.fts_filter(db, "messages", ("text",), "m", terms, read_only=as_of is not None)
                sql = f"WITH matches AS (SELECT m.id FROM messages m WHERE {predicate}) " + sql
                params = values + params
                filters = "reply.id IN matches OR source.id IN matches"
                if semantic_ids:
                    filters += " OR reply.id IN (SELECT value FROM json_each(?))"
                    params.append(json.dumps(list(semantic_ids)))
                sql += " AND (" + filters + ")"
            return [history_search.exchange(row) for row in db.execute(sql, params)]

    def save_memory_vectors(self, index_key: str, entries: list[tuple[int, str, str, list[float]]],
                            generation: int) -> None:
        self.initialize()
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            if generation != self._memory_index_generation(db):
                return
            db.executemany(
                """
                INSERT INTO memory_vectors (memory_id, index_key, vector)
                SELECT id, ?, ? FROM long_term_memories WHERE id = ? AND updated_at = ? AND content = ?
                ON CONFLICT(memory_id) DO UPDATE SET index_key = excluded.index_key, vector = excluded.vector
                """,
                [(index_key, json.dumps(vector), memory_id, updated_at, content)
                 for memory_id, updated_at, content, vector in entries],
            )

    def breath_lexical_hits(self, terms, *, read_only=False):
        self.initialize()
        if not terms:
            return {}
        phrases = list(dict.fromkeys(terms + [a + b[-1] for a,b in zip(terms,terms[1:]) if len(a)==len(b)==2 and a[-1]==b[0]]))
        phrases = [term for term in phrases if len(term) >= 3]
        with self._database() as db:
            if read_only:
                return {row[0]: 1 for row in db.execute("""
                    SELECT id FROM long_term_memories m WHERE m.archived=0 AND EXISTS (
                        SELECT 1 FROM json_each(?) WHERE instr(lower(m.content), value)>0
                    )
                """, (json.dumps(phrases),))}
            # Older SQLite builds may lack FTS; recall also runs an independent keyword search.
            try:
                db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS breath_fts USING fts5(content, tokenize='trigram')")
                db.execute("CREATE TRIGGER IF NOT EXISTS breath_fts_insert AFTER INSERT ON long_term_memories BEGIN INSERT INTO breath_fts(rowid,content) VALUES(new.id,new.content); END")
                db.execute("CREATE TRIGGER IF NOT EXISTS breath_fts_update AFTER UPDATE OF content ON long_term_memories BEGIN DELETE FROM breath_fts WHERE rowid=old.id; INSERT INTO breath_fts(rowid,content) VALUES(new.id,new.content); END")
                db.execute("CREATE TRIGGER IF NOT EXISTS breath_fts_delete AFTER DELETE ON long_term_memories BEGIN DELETE FROM breath_fts WHERE rowid=old.id; END")
                db.execute("INSERT INTO breath_fts(rowid,content) SELECT id,content FROM long_term_memories WHERE id NOT IN (SELECT rowid FROM breath_fts)")
                match = " OR ".join('"' + term.replace('"','""') + '"' for term in phrases)
                full = {row[0] for row in db.execute("SELECT rowid FROM breath_fts WHERE breath_fts MATCH ?", (match,))} if match else set()
            except sqlite3.OperationalError:
                full = set()
            return {memory_id: 1 for memory_id in full}

    def current_memory_versions(self, ids: list[int]) -> dict[int, str]:
        self.initialize()
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        with self._database() as db:
            return dict(db.execute(
                f"SELECT id, updated_at FROM long_term_memories WHERE archived=0 AND id IN ({placeholders})", ids,
            ).fetchall())

    def get_memory_recall_settings(self) -> dict:
        self.initialize()
        with self._database() as db:
            row = db.execute("SELECT value FROM app_preferences WHERE key = 'memory_recall'").fetchone()
        try:
            value = json.loads(row["value"]) if row else {}
        except (TypeError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}

    def set_memory_recall_settings(self, settings: dict) -> None:
        self.initialize()
        with self._database() as db:
            db.execute(
                "INSERT INTO app_preferences (key, value) VALUES ('memory_recall', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (json.dumps(settings),),
            )

    @staticmethod
    def _record_memory_revision(db, previous, now: str, origin: str):
        db.execute(
            "INSERT INTO memory_revisions (memory_id, content, kind, changed_at, origin, version_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (previous["id"], previous["content"], previous["kind"], now, origin, previous["updated_at"]),
        )

    @staticmethod
    def _update_memory(db, previous, content: str, now: str, origin: str) -> dict:
        if previous["content"] == content:
            return dict(previous)
        memory_id = previous["id"]
        ChatStorage._record_memory_revision(db, previous, now, origin)
        row = db.execute(
            "UPDATE long_term_memories SET content=?, updated_at=? WHERE id=? RETURNING *",
            (content, now, memory_id),
        ).fetchone()
        db.execute("DELETE FROM memory_vectors WHERE memory_id=?", (memory_id,))
        db.execute("DELETE FROM memory_segment_vectors WHERE memory_id=?", (memory_id,))
        return dict(row)

    def update_memory(self, memory_id: int, content: str, *, expected_updated_at: str | None = None) -> dict | None:
        self.initialize()
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT * FROM long_term_memories WHERE id=?", (memory_id,)).fetchone()
            if previous and expected_updated_at is not None and previous["updated_at"] != expected_updated_at:
                raise ValueError("记忆已更新，请重新打开后编辑")
            return self._update_memory(db, previous, content, now, "active") if previous else None

    def delete_memory(self, memory_id: int, *, expected_updated_at: str | None = None) -> bool:
        self.initialize()
        with self._database() as db:
            return db.execute("""
                DELETE FROM long_term_memories WHERE id=? AND (? IS NULL OR updated_at=?)
            """, (memory_id, expected_updated_at, expected_updated_at)).rowcount == 1

    def initialize(self) -> None:
        if self._initialized:
            return
        with self._init_lock:
            if self._initialized:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._database() as db:
                db.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS long_term_memories (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      content TEXT NOT NULL,
                      kind TEXT NOT NULL DEFAULT 'experience',
                      created_at TEXT NOT NULL,
                      updated_at TEXT NOT NULL,
                      source_message_id INTEGER,
                      source_conversation_id TEXT,
                      source_space TEXT,
                      occurred_at TEXT
                    );
                    CREATE TABLE IF NOT EXISTS core_memories (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      content TEXT NOT NULL,
                      reason TEXT NOT NULL,
                      created_at TEXT NOT NULL,
                      updated_at TEXT NOT NULL,
                      version INTEGER NOT NULL,
                      source_ids TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS core_memory_notifications (
                      id INTEGER PRIMARY KEY AUTOINCREMENT, memory_id INTEGER NOT NULL,
                      version INTEGER NOT NULL, content TEXT NOT NULL, reason TEXT NOT NULL,
                      created_at TEXT NOT NULL, operation TEXT NOT NULL, delivered INTEGER NOT NULL DEFAULT 0
                    );
                    CREATE TABLE IF NOT EXISTS core_memory_versions (
                      memory_id INTEGER NOT NULL REFERENCES core_memories(id),
                      version INTEGER NOT NULL,
                      content TEXT NOT NULL,
                      reason TEXT NOT NULL,
                      changed_at TEXT NOT NULL,
                      source_ids TEXT NOT NULL,
                      PRIMARY KEY(memory_id, version)
                    );
                    CREATE TABLE IF NOT EXISTS memory_sources (
                      memory_id INTEGER NOT NULL REFERENCES long_term_memories(id) ON DELETE CASCADE,
                      message_id INTEGER NOT NULL,
                      conversation_id TEXT NOT NULL,
                      space TEXT NOT NULL,
                      occurred_at TEXT NOT NULL,
                      PRIMARY KEY (memory_id, message_id)
                    );
                    CREATE TABLE IF NOT EXISTS memory_revisions (
                      id INTEGER PRIMARY KEY,
                      memory_id INTEGER NOT NULL REFERENCES long_term_memories(id) ON DELETE CASCADE,
                      content TEXT NOT NULL,
                      kind TEXT NOT NULL,
                      changed_at TEXT NOT NULL,
                      origin TEXT NOT NULL,
                      version_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS memory_revisions_memory ON memory_revisions(memory_id, id);
                    CREATE TABLE IF NOT EXISTS memory_import_jobs (
                      id INTEGER PRIMARY KEY,
                      created_at TEXT NOT NULL,
                      format TEXT NOT NULL,
                      status TEXT NOT NULL DEFAULT 'preview',
                      total INTEGER NOT NULL,
                      valid INTEGER NOT NULL,
                      duplicates INTEGER NOT NULL,
                      invalid INTEGER NOT NULL,
                      issues TEXT NOT NULL,
                      processed INTEGER NOT NULL DEFAULT 0,
                      inserted INTEGER NOT NULL DEFAULT 0,
                      skipped INTEGER NOT NULL DEFAULT 0,
                      rolled_back INTEGER NOT NULL DEFAULT 0,
                      error TEXT,
                      backup TEXT
                    );
                    CREATE TABLE IF NOT EXISTS memory_import_items (
                      job_id INTEGER NOT NULL REFERENCES memory_import_jobs(id),
                      position INTEGER NOT NULL,
                      record TEXT,
                      memory_id INTEGER REFERENCES long_term_memories(id) ON DELETE SET NULL,
                      PRIMARY KEY (job_id, position)
                    );
                    CREATE TABLE IF NOT EXISTS memory_import_provenance (
                      memory_id INTEGER PRIMARY KEY REFERENCES long_term_memories(id) ON DELETE CASCADE,
                      record TEXT NOT NULL,
                      imported_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS memory_vectors (
                      memory_id INTEGER PRIMARY KEY REFERENCES long_term_memories(id) ON DELETE CASCADE,
                      index_key TEXT NOT NULL,
                      vector TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS memory_segment_vectors (
                      memory_id INTEGER NOT NULL REFERENCES long_term_memories(id) ON DELETE CASCADE,
                      part INTEGER NOT NULL,
                      part_count INTEGER NOT NULL,
                      start_offset INTEGER NOT NULL,
                      end_offset INTEGER NOT NULL,
                      memory_version TEXT NOT NULL,
                      index_key TEXT NOT NULL,
                      vector TEXT NOT NULL,
                      PRIMARY KEY(memory_id, part)
                    );
                    CREATE TRIGGER IF NOT EXISTS memory_segment_metadata_version
                      AFTER UPDATE OF updated_at ON long_term_memories WHEN old.content=new.content
                      BEGIN UPDATE memory_segment_vectors SET memory_version=new.updated_at
                        WHERE memory_id=new.id AND memory_version=old.updated_at; END;
                    CREATE TABLE IF NOT EXISTS messages (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      conversation_id TEXT NOT NULL,
                      sender_id TEXT NOT NULL,
                      agent_id TEXT NOT NULL DEFAULT 'codex',
                      role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                      text TEXT NOT NULL,
                      attachments TEXT NOT NULL DEFAULT '[]',
                      reply_to_message_id INTEGER,
                      reply_status TEXT NOT NULL DEFAULT 'succeeded',
                      reply_completed_at TEXT,
                      turn_context TEXT NOT NULL DEFAULT '',
                      presentation TEXT NOT NULL DEFAULT '{}',
                      created_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS messages_conversation_id_id
                      ON messages (conversation_id, id);
                    CREATE TABLE IF NOT EXISTS space_transitions (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      source_conversation TEXT NOT NULL,
                      target_conversation TEXT NOT NULL,
                      invitation_message_id INTEGER,
                      created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS completed_interactions (
                      assistant_message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
                      space TEXT NOT NULL,
                      completed_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS memory_organizer_runs (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      conversation_id TEXT NOT NULL,
                      trigger_kind TEXT NOT NULL,
                      status TEXT NOT NULL,
                      queued_at TEXT NOT NULL,
                      started_at TEXT,
                      finished_at TEXT,
                      lease_until TEXT,
                      processed_count INTEGER NOT NULL DEFAULT 0,
                      changed_count INTEGER NOT NULL DEFAULT 0,
                      organizer_day TEXT,
                      error TEXT
                    );
                    CREATE UNIQUE INDEX IF NOT EXISTS memory_organizer_pending
                      ON memory_organizer_runs(conversation_id) WHERE status IN ('queued', 'running');
                    CREATE INDEX IF NOT EXISTS memory_organizer_conversation
                      ON memory_organizer_runs(conversation_id, id DESC);
                    CREATE TABLE IF NOT EXISTS memory_organized_interactions (
                      assistant_message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
                      run_id INTEGER NOT NULL REFERENCES memory_organizer_runs(id)
                    );
                    CREATE TABLE IF NOT EXISTS memory_organized_reading_notes (
                      message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
                      run_id INTEGER NOT NULL REFERENCES memory_organizer_runs(id)
                    );
                    CREATE TABLE IF NOT EXISTS memory_catchup_targets (
                      assistant_message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE
                    );
                    CREATE TABLE IF NOT EXISTS xinchao_bridge_deliveries (
                      delivery_id TEXT PRIMARY KEY,
                      reason TEXT NOT NULL,
                      conversation_id TEXT NOT NULL,
                      message_id INTEGER NOT NULL,
                      status TEXT NOT NULL,
                      created_at TEXT NOT NULL,
                      accepted_at TEXT,
                      FOREIGN KEY (message_id) REFERENCES messages(id) ON DELETE CASCADE
                    );
                    CREATE INDEX IF NOT EXISTS xinchao_bridge_deliveries_conversation_id
                      ON xinchao_bridge_deliveries (conversation_id, created_at DESC);
                    CREATE TABLE IF NOT EXISTS conversations (
                      id TEXT PRIMARY KEY,
                      codex_thread_id TEXT NOT NULL,
                      memory_loaded INTEGER NOT NULL DEFAULT 0,
                      agent_id TEXT NOT NULL DEFAULT 'codex',
                      provider_id TEXT NOT NULL DEFAULT 'codex',
                      title TEXT,
                      context_state TEXT,
                      summary_additional_prompt TEXT NOT NULL DEFAULT ''
                    );
                    CREATE TABLE IF NOT EXISTS codex_chat_threads (
                      thread_id TEXT PRIMARY KEY,
                      conversation_id TEXT NOT NULL,
                      home TEXT NOT NULL,
                      checkpoint TEXT
                    );
                    CREATE INDEX IF NOT EXISTS codex_chat_threads_conversation
                      ON codex_chat_threads (conversation_id, home);
                    CREATE TABLE IF NOT EXISTS app_preferences (
                      key TEXT PRIMARY KEY,
                      value TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS reply_metrics (
                      assistant_message_id INTEGER PRIMARY KEY,
                      conversation_id TEXT NOT NULL,
                      user_message_id INTEGER NOT NULL,
                      provider_id TEXT NOT NULL,
                      model_id TEXT NOT NULL DEFAULT '',
                      status TEXT NOT NULL,
                      recorded_at TEXT NOT NULL,
                      elapsed_ms INTEGER,
                      input_tokens INTEGER,
                      cached_input_tokens INTEGER,
                      output_tokens INTEGER,
                      detail_json TEXT NOT NULL DEFAULT '{}',
                      FOREIGN KEY (assistant_message_id) REFERENCES messages(id) ON DELETE CASCADE
                    );
                    CREATE INDEX IF NOT EXISTS reply_metrics_recorded_at ON reply_metrics (recorded_at);
                    CREATE INDEX IF NOT EXISTS reply_metrics_provider_model_date
                      ON reply_metrics (provider_id, model_id, recorded_at);
                    CREATE TABLE IF NOT EXISTS push_subscriptions (
                      endpoint TEXT PRIMARY KEY,
                      p256dh TEXT NOT NULL,
                      auth TEXT NOT NULL,
                      user_agent TEXT NOT NULL,
                      created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS memory_write_jobs (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      conversation_id TEXT NOT NULL,
                      mode TEXT NOT NULL,
                      action TEXT NOT NULL,
                      source_message_ids TEXT NOT NULL,
                      policy_version TEXT NOT NULL,
                      idempotency_key TEXT NOT NULL UNIQUE,
                      status TEXT NOT NULL,
                      plan_json TEXT,
                      ob_tool TEXT,
                      ob_receipt TEXT,
                      attempt_count INTEGER NOT NULL DEFAULT 1,
                      last_error TEXT,
                      created_at TEXT NOT NULL,
                      updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS memory_write_tasks (
                      task_key TEXT PRIMARY KEY,
                      conversation_id TEXT NOT NULL,
                      user_message_id INTEGER NOT NULL,
                      assistant_message_id INTEGER NOT NULL,
                      mode TEXT NOT NULL,
                      policy_version TEXT NOT NULL,
                      writer_route TEXT NOT NULL,
                      status TEXT NOT NULL,
                      outcome TEXT,
                      plan_json TEXT,
                      job_keys TEXT,
                      attempt_count INTEGER NOT NULL DEFAULT 0,
                      last_error TEXT,
                      created_at TEXT NOT NULL,
                      updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS memory_write_attempts (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      task_key TEXT NOT NULL,
                      attempt_number INTEGER NOT NULL,
                      writer_route TEXT NOT NULL,
                      status TEXT NOT NULL,
                      decision TEXT,
                      reason TEXT,
                      evidence_message_ids TEXT,
                      plan_json TEXT,
                      ob_tool TEXT,
                      ob_receipt TEXT,
                      last_error TEXT,
                      started_at TEXT NOT NULL,
                      completed_at TEXT,
                      UNIQUE (task_key, attempt_number)
                    );
                    CREATE TABLE IF NOT EXISTS native_memory_writes (
                      record_key TEXT PRIMARY KEY,
                      conversation_id TEXT NOT NULL,
                      user_message_id INTEGER NOT NULL,
                      assistant_message_id INTEGER NOT NULL,
                      source TEXT NOT NULL,
                      status TEXT NOT NULL,
                      outcome TEXT,
                      receipt_json TEXT,
                      last_error TEXT,
                      created_at TEXT NOT NULL,
                      updated_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS memory_write_attempts_started_at
                      ON memory_write_attempts (started_at DESC, id DESC);
                    CREATE TABLE IF NOT EXISTS memory_observability_meta (
                      key TEXT PRIMARY KEY,
                      value TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS memory_snapshots (
                      snapshot_hash TEXT PRIMARY KEY,
                      text TEXT NOT NULL,
                      byte_length INTEGER NOT NULL,
                      created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS memory_injection_events (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      request_id TEXT NOT NULL UNIQUE,
                      conversation_id TEXT NOT NULL,
                      user_message_id INTEGER NOT NULL,
                      assistant_message_id INTEGER,
                      requested_provider_id TEXT NOT NULL,
                      provider_id TEXT,
                      profile_id TEXT,
                      model TEXT,
                      memory_delivery_mode TEXT NOT NULL,
                      retrieval_status TEXT NOT NULL,
                      context_status TEXT NOT NULL,
                      request_status TEXT NOT NULL,
                      provider_status TEXT NOT NULL,
                      prepared_memory_count INTEGER NOT NULL DEFAULT 0,
                      actual_injected_count INTEGER,
                      excluded_count INTEGER,
                      xinchao_settlement_json TEXT,
                      xinchao_settled_at TEXT,
                      last_error TEXT,
                      created_at TEXT NOT NULL,
                      prepared_at TEXT,
                      submission_attempted_at TEXT,
                      completed_at TEXT,
                      updated_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS memory_injection_events_conversation_id
                      ON memory_injection_events (conversation_id, id DESC);
                    CREATE INDEX IF NOT EXISTS memory_injection_events_assistant_message_id
                      ON memory_injection_events (assistant_message_id)
                      WHERE assistant_message_id IS NOT NULL;
                    CREATE TABLE IF NOT EXISTS memory_injection_items (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      event_id INTEGER NOT NULL,
                      position INTEGER NOT NULL,
                      classification TEXT NOT NULL,
                      source_type TEXT NOT NULL,
                      source_id TEXT,
                      title TEXT NOT NULL,
                      source_version TEXT,
                      retrieval_status TEXT NOT NULL,
                      selection_status TEXT NOT NULL,
                      original_snapshot_hash TEXT,
                      injected_snapshot_hash TEXT,
                      was_truncated INTEGER NOT NULL DEFAULT 0,
                      last_error TEXT,
                      retrieval_ms INTEGER,
                      FOREIGN KEY (event_id) REFERENCES memory_injection_events(id) ON DELETE CASCADE,
                      FOREIGN KEY (original_snapshot_hash) REFERENCES memory_snapshots(snapshot_hash),
                      FOREIGN KEY (injected_snapshot_hash) REFERENCES memory_snapshots(snapshot_hash)
                    );
                    CREATE INDEX IF NOT EXISTS memory_injection_items_event_id
                      ON memory_injection_items (event_id, position);
                    CREATE INDEX IF NOT EXISTS memory_injection_items_original_snapshot
                      ON memory_injection_items (original_snapshot_hash);
                    CREATE INDEX IF NOT EXISTS memory_injection_items_injected_snapshot
                      ON memory_injection_items (injected_snapshot_hash);
                    CREATE INDEX IF NOT EXISTS memory_write_tasks_created_at
                      ON memory_write_tasks (created_at DESC, task_key DESC);
                    CREATE INDEX IF NOT EXISTS memory_write_jobs_created_at
                      ON memory_write_jobs (created_at DESC, id DESC);
                    CREATE INDEX IF NOT EXISTS native_memory_writes_created_at
                      ON native_memory_writes (created_at DESC, record_key DESC);
                    """
                )
                db.executescript(model_calls._SCHEMA)
                now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
                db.execute(
                    "INSERT OR IGNORE INTO memory_observability_meta (key, value) VALUES ('started_at', ?)",
                    (now,),
                )
                db.execute(_VISUAL_JOBS_SCHEMA)
                if "purpose" not in {row[1] for row in db.execute("PRAGMA table_info(visual_jobs)")}:
                    # The old table required a chat source. Tests share the queue without a fake message.
                    db.execute("ALTER TABLE visual_jobs RENAME TO visual_jobs_legacy")
                    db.execute(_VISUAL_JOBS_SCHEMA)
                    db.execute("""
                        INSERT INTO visual_jobs(id,source,conversation,fingerprint,status,result,error)
                        SELECT id,source,conversation,fingerprint,status,result,error FROM visual_jobs_legacy ORDER BY rowid
                    """)
                    db.execute("DROP TABLE visual_jobs_legacy")
                for table, columns in {
                    "visual_jobs": {"hook_decision_id": "INTEGER", "delivery_message_id": "INTEGER REFERENCES messages(id) ON DELETE SET NULL"},
                    "memory_organizer_runs": {"organizer_day": "TEXT"},
                    "model_call_attempts": {"automatic": "INTEGER NOT NULL DEFAULT 0", "continuation_reservations": "INTEGER NOT NULL DEFAULT 0"},
                }.items():
                    existing = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
                    for name, definition in columns.items():
                        if name not in existing:
                            db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
                db.execute("CREATE INDEX IF NOT EXISTS visual_jobs_by_hook ON visual_jobs(hook_decision_id)")
                self._add_missing_columns(db)
                if "active" not in {row[1] for row in db.execute("PRAGMA table_info(core_memories)")}:
                    db.execute("ALTER TABLE core_memories ADD COLUMN active INTEGER NOT NULL DEFAULT 1")
                if "active" not in {row[1] for row in db.execute("PRAGMA table_info(core_memory_versions)")}:
                    db.execute("ALTER TABLE core_memory_versions ADD COLUMN active INTEGER NOT NULL DEFAULT 1")
                db.execute("DROP INDEX IF EXISTS memory_injection_events_assistant_message_id")
                db.execute(
                    "CREATE INDEX memory_injection_events_assistant_message_id "
                    "ON memory_injection_events (assistant_message_id)"
                )
                db.execute(
                    "CREATE INDEX IF NOT EXISTS messages_reply_to_message_id "
                    "ON messages (reply_to_message_id)"
                )
                db.execute(
                    """
                    INSERT INTO conversations (id, codex_thread_id, memory_loaded, agent_id, provider_id)
                    SELECT DISTINCT messages.conversation_id, '', 0, 'codex', 'codex'
                    FROM messages
                    WHERE NOT EXISTS (
                      SELECT 1 FROM conversations WHERE conversations.id = messages.conversation_id
                    )
                    """
                )
            with self._database() as db:
                history_search.install_vectors(db)
                from server.collections import schema as collection_schema
                collection_schema(db)
            self._initialized = True

    def core_memories(self, include_inactive: bool = False) -> list[dict]:
        self.initialize()
        with self._database() as db:
            return [dict(row) for row in db.execute("SELECT * FROM core_memories WHERE active=1 OR ? ORDER BY id", (include_inactive,))]

    def core_memory_history(self, memory_id: int, *, include_operations: bool = False) -> list[dict]:
        self.initialize()
        with self._database() as db:
            versions = [dict(row) for row in db.execute(
                "SELECT * FROM core_memory_versions WHERE memory_id=? ORDER BY version DESC", (memory_id,))]
            if include_operations:
                operations = {row["version"]: row["operation"] for row in db.execute(
                    "SELECT version, operation FROM core_memory_notifications WHERE memory_id=? ORDER BY id", (memory_id,))}
                for version in versions:
                    version["operation"] = operations.get(version["version"])
            return versions

    def write_core_memory(self, content: str, reason: str, source_message_ids: list[int], *,
                          memory_id: int | None = None, expected_version: int | None = None,
                          operation: str = "write", ordinary_id: int | None = None,
                          merge_id: int | None = None, merge_version: int | None = None,
                          restore_version: int | None = None) -> dict:
        self.initialize()
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            return self._write_core_memory(db, content, reason, source_message_ids,
                memory_id=memory_id, expected_version=expected_version, operation=operation,
                ordinary_id=ordinary_id, merge_id=merge_id, merge_version=merge_version,
                restore_version=restore_version)

    def _write_core_memory(self, db, content, reason, source_message_ids, *,
                           memory_id=None, expected_version=None, operation="write",
                           ordinary_id=None, merge_id=None, merge_version=None, restore_version=None):
        if operation not in {"write", "promote", "demote", "merge", "restore"} or not reason.strip():
            raise ValueError("核心记忆操作或原因无效")
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        sources = list(dict.fromkeys(source_message_ids))
        for source in sources:
            if db.execute("SELECT 1 FROM messages WHERE id=?", (source,)).fetchone() is None:
                raise ValueError("原始消息不存在")
        def checked(key, version):
            row = db.execute("SELECT * FROM core_memories WHERE id=?", (key,)).fetchone()
            if row is None or row["version"] != version:
                raise ValueError("核心记忆版本已变更或不存在")
            return row
        def snapshot(row):
            db.execute("INSERT INTO core_memory_versions(memory_id, version, content, reason, changed_at, source_ids, active) VALUES (?,?,?,?,?,?,?)",
                (row["id"], row["version"], row["content"], row["reason"], now, row["source_ids"], row["active"]))
            db.execute("INSERT INTO core_memory_notifications(memory_id, version, content, reason, created_at, operation) VALUES (?,?,?,?,?,?)",
                (row["id"], row["version"], row["content"], row["reason"], now, operation))
        def revise(previous, body, active, ids):
            row = db.execute("UPDATE core_memories SET content=?, reason=?, updated_at=?, version=version+1, source_ids=?, active=? WHERE id=? RETURNING *",
                (body, reason, now, json.dumps(list(dict.fromkeys(ids))), active, previous["id"])).fetchone()
            snapshot(row)
            return row
        previous = checked(memory_id, expected_version) if memory_id is not None else None
        if previous:
            sources = list(dict.fromkeys(json.loads(previous["source_ids"]) + sources))
        if operation == "promote":
            if previous is not None:
                raise ValueError("晋升需要普通记忆 ID")
            ordinary = db.execute("SELECT * FROM long_term_memories WHERE id=?", (ordinary_id,)).fetchone()
            if ordinary is None:
                raise ValueError("普通记忆不存在")
            sources += [r[0] for r in db.execute("SELECT message_id FROM memory_sources WHERE memory_id=?", (ordinary_id,))]
            if ordinary["source_message_id"] is not None:
                sources.append(ordinary["source_message_id"])
        elif operation == "restore":
            if previous is None:
                raise ValueError("恢复需要当前版本")
            old = db.execute("SELECT * FROM core_memory_versions WHERE memory_id=? AND version=?", (memory_id, restore_version)).fetchone()
            if old is None:
                raise ValueError("历史版本不存在")
            return dict(revise(previous, old["content"], old["active"], sources + json.loads(old["source_ids"])))
        elif operation == "demote":
            if previous is None or not previous["active"]:
                raise ValueError("降级需要有效核心记忆")
            self._create_memory(db, previous["content"], sources[0] if sources else None, sources, "experience", now)
            return dict(revise(previous, previous["content"], 0, sources))
        elif operation == "merge":
            if previous is None or not previous["active"] or merge_id == memory_id:
                raise ValueError("合并需要两条不同的有效核心记忆")
            other = checked(merge_id, merge_version)
            if not other["active"]:
                raise ValueError("合并来源已失效")
            sources += json.loads(other["source_ids"])
        if not content.strip() or len(content) > 2000 or not sources:
            raise ValueError("核心记忆需要正文和真实来源")
        if previous is None:
            existing = db.execute("SELECT * FROM core_memories WHERE content=? AND active=1", (content,)).fetchone()
            if existing:
                return dict(existing)
            row = db.execute("INSERT INTO core_memories(content, reason, created_at, updated_at, version, source_ids) VALUES (?,?,?,?,1,?) RETURNING *",
                (content, reason, now, now, json.dumps(list(dict.fromkeys(sources))))).fetchone()
            snapshot(row)
        else:
            if not previous["active"]:
                raise ValueError("请先恢复失效核心记忆")
            if operation == "merge":
                revise(other, other["content"], 0, json.loads(other["source_ids"]))
            if previous["content"] == content and operation == "write":
                return dict(previous)
            row = revise(previous, content, 1, sources)
        return dict(row)

    def pending_core_notifications(self):
        self.initialize()
        with self._database() as db:
            return [dict(row) for row in db.execute("SELECT * FROM core_memory_notifications WHERE delivered=0 ORDER BY id LIMIT 20")]

    def mark_core_notification_delivered(self, notification_id):
        self.initialize()
        with self._database() as db:
            db.execute("UPDATE core_memory_notifications SET delivered=1 WHERE id=?", (notification_id,))

    def save_push_subscription(
        self,
        endpoint: str,
        p256dh: str,
        auth: str,
        user_agent: str,
    ) -> None:
        self.initialize()
        created_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            db.execute(
                """
                INSERT INTO push_subscriptions (endpoint, p256dh, auth, user_agent, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(endpoint) DO UPDATE SET
                  p256dh = excluded.p256dh,
                  auth = excluded.auth,
                  user_agent = excluded.user_agent
                """,
                (endpoint, p256dh, auth, user_agent, created_at),
            )

    def delete_push_subscription(self, endpoint: str) -> None:
        self.initialize()
        with self._database() as db:
            db.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (endpoint,))

    def list_push_subscriptions(self) -> list[dict[str, str]]:
        self.initialize()
        with self._database() as db:
            rows = db.execute(
                "SELECT endpoint, p256dh, auth FROM push_subscriptions"
            ).fetchall()
        return [dict(row) for row in rows]

    def get_memory_write_task(self, task_key: str) -> dict[str, object] | None:
        self.initialize()
        with self._database() as db:
            row = db.execute(
                "SELECT * FROM memory_write_tasks WHERE task_key = ?",
                (task_key,),
            ).fetchone()
        return dict(row) if row else None

    def latest_user_message_id(self, conversation_id: str) -> int | None:
        self.initialize()
        with self._database() as db:
            row = db.execute(
                """
                SELECT id FROM messages
                WHERE conversation_id = ? AND role = 'user'
                ORDER BY id DESC LIMIT 1
                """,
                (conversation_id,),
            ).fetchone()
        return int(row["id"]) if row else None

    def get_memory_write_job(self, idempotency_key: str) -> dict[str, object] | None:
        self.initialize()
        with self._database() as db:
            row = db.execute(
                "SELECT * FROM memory_write_jobs WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        return dict(row) if row else None

    def get_native_memory_write(self, record_key: str) -> dict[str, object] | None:
        self.initialize()
        with self._database() as db:
            row = db.execute(
                "SELECT * FROM native_memory_writes WHERE record_key = ?",
                (record_key,),
            ).fetchone()
        return dict(row) if row else None

    def begin_memory_injection(
        self,
        request_id: str,
        conversation_id: str,
        user_message_id: int,
        requested_provider_id: str,
        memory_delivery_mode: str,
    ) -> int:
        self.initialize()
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            cursor = db.execute(
                """
                INSERT INTO memory_injection_events
                  (request_id, conversation_id, user_message_id, requested_provider_id,
                   memory_delivery_mode, retrieval_status, context_status, request_status,
                   provider_status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'not_started', 'collecting', 'not_attempted',
                        'pending', ?, ?)
                """,
                (
                    request_id,
                    conversation_id,
                    user_message_id,
                    requested_provider_id,
                    memory_delivery_mode,
                    now,
                    now,
                ),
            )
        return int(cursor.lastrowid)

    def save_memory_injection_retrieval(
        self,
        event_id: int,
        memory_delivery_mode: str,
        retrieval_status: str,
        items: list[dict[str, object]],
    ) -> None:
        self.initialize()
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        selected_count = sum(
            item.get("classification") == "long_term_memory"
            and item.get("selection_status") == "selected"
            for item in items
        )
        excluded_count = sum(
            item.get("classification", "long_term_memory") == "long_term_memory"
            and item.get("retrieval_status") == "succeeded"
            and item.get("selection_status") == "not_selected"
            for item in items
        )
        with self._database() as db:
            db.execute("DELETE FROM memory_injection_items WHERE event_id = ?", (event_id,))
            for position, item in enumerate(items):
                snapshot_hashes: dict[str, str | None] = {}
                for key in ("original_text", "injected_text"):
                    text = item.get(key)
                    if not isinstance(text, str) or not text:
                        snapshot_hashes[key] = None
                        continue
                    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
                    db.execute(
                        """
                        INSERT OR IGNORE INTO memory_snapshots
                          (snapshot_hash, text, byte_length, created_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (digest, text, len(text.encode("utf-8")), now),
                    )
                    snapshot_hashes[key] = digest
                source_version = str(item.get("source_version") or "") or (
                    snapshot_hashes["original_text"] or ""
                )
                db.execute(
                    """
                    INSERT INTO memory_injection_items
                      (event_id, position, classification, source_type, source_id, title, source_version,
                       retrieval_status, selection_status, original_snapshot_hash,
                       injected_snapshot_hash, was_truncated, last_error)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event_id,
                        position,
                        str(item.get("classification") or "long_term_memory"),
                        str(item["source_type"]),
                        str(item.get("source_id") or "") or None,
                        str(item.get("title") or "记忆块")[:200],
                        source_version or None,
                        str(item["retrieval_status"]),
                        str(item["selection_status"]),
                        snapshot_hashes["original_text"],
                        snapshot_hashes["injected_text"],
                        int(bool(item.get("was_truncated"))),
                        str(item.get("last_error") or "")[:2_000] or None,
                    ),
                )
            db.execute(
                """
                UPDATE memory_injection_events
                SET memory_delivery_mode = ?, retrieval_status = ?,
                    prepared_memory_count = ?, excluded_count = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    memory_delivery_mode, retrieval_status, selected_count,
                    excluded_count, now, event_id,
                ),
            )
            db.execute(
                """
                DELETE FROM memory_snapshots
                WHERE NOT EXISTS (
                  SELECT 1 FROM memory_injection_items
                  WHERE original_snapshot_hash = memory_snapshots.snapshot_hash
                     OR injected_snapshot_hash = memory_snapshots.snapshot_hash
                )
                """
            )

    def append_memory_injection_item(
        self,
        event_id: int,
        item: dict[str, object],
    ) -> None:
        self.initialize()
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            position = int(db.execute(
                "SELECT COALESCE(MAX(position), -1) + 1 FROM memory_injection_items WHERE event_id = ?",
                (event_id,),
            ).fetchone()[0])
            snapshot_hashes: dict[str, str | None] = {}
            for key in ("original_text", "injected_text"):
                text = item.get(key)
                if not isinstance(text, str) or not text:
                    snapshot_hashes[key] = None
                    continue
                digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
                db.execute(
                    """
                    INSERT OR IGNORE INTO memory_snapshots
                      (snapshot_hash, text, byte_length, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (digest, text, len(text.encode("utf-8")), now),
                )
                snapshot_hashes[key] = digest
            db.execute(
                """
                INSERT INTO memory_injection_items
                  (event_id, position, classification, source_type, source_id, title,
                   source_version, retrieval_status, selection_status,
                   original_snapshot_hash, injected_snapshot_hash, was_truncated, last_error, retrieval_ms)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    position,
                    str(item["classification"]),
                    str(item["source_type"]),
                    str(item.get("source_id") or "") or None,
                    str(item.get("title") or "上下文块")[:200],
                    str(item.get("source_version") or "") or snapshot_hashes["original_text"],
                    str(item["retrieval_status"]),
                    str(item["selection_status"]),
                    snapshot_hashes["original_text"],
                    snapshot_hashes["injected_text"],
                    int(bool(item.get("was_truncated"))),
                    str(item.get("last_error") or "")[:2_000] or None,
                    item.get("retrieval_ms"),
                ),
            )

    def mark_memory_context_prepared(self, event_id: int) -> None:
        self.initialize()
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            db.execute(
                """
                UPDATE memory_injection_events
                SET context_status = 'prepared', prepared_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (now, now, event_id),
            )
            db.execute("""UPDATE memory_injection_events SET
                prepared_memory_count=(SELECT count(DISTINCT source_id) FROM memory_injection_items WHERE event_id=? AND classification='native_long_term_memory' AND selection_status='selected' AND injected_snapshot_hash IS NOT NULL),
                excluded_count=(SELECT count(DISTINCT source_id) FROM memory_injection_items WHERE event_id=? AND classification='native_long_term_memory' AND selection_status='not_selected'),
                retrieval_status=COALESCE((SELECT retrieval_status FROM memory_injection_items WHERE event_id=? AND classification='native_memory_recall' ORDER BY id DESC LIMIT 1),'not_requested')
                WHERE id=? AND memory_delivery_mode='native_local'""",(event_id,event_id,event_id,event_id))

    def mark_memory_submission_attempted(self, event_id: int) -> None:
        self.initialize()
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            db.execute(
                """
                UPDATE memory_injection_events
                SET request_status = 'attempted', submission_attempted_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (now, now, event_id),
            )

    def finish_memory_injection(
        self,
        event_id: int,
        provider_status: str,
        *,
        assistant_message_id: int | None = None,
        route: dict[str, object] | None = None,
        error: str = "",
    ) -> None:
        self.initialize()
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        route = route or {}
        with self._database() as db:
            db.execute(
                """
                UPDATE memory_injection_events
                SET assistant_message_id = COALESCE(?, assistant_message_id),
                    provider_id = COALESCE(?, provider_id),
                    profile_id = COALESCE(?, profile_id), model = COALESCE(?, model),
                    provider_status = CASE
                      WHEN provider_status = 'succeeded' THEN provider_status
                      ELSE ?
                    END,
                    actual_injected_count = CASE
                      WHEN ? = 'succeeded' AND memory_delivery_mode IN ('explicit_blocks','native_local')
                        AND context_status='prepared' AND request_status='attempted'
                        THEN prepared_memory_count
                      ELSE actual_injected_count
                    END,
                    context_status = CASE
                      WHEN context_status = 'collecting' THEN 'failed'
                      ELSE context_status
                    END,
                    last_error = ?, completed_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    assistant_message_id,
                    str(route.get("provider_id") or "") or None,
                    str(route.get("profile_id") or "") or None,
                    str(route.get("model") or "") or None,
                    provider_status,
                    provider_status,
                    error[:2_000] or None,
                    now,
                    now,
                    event_id,
                ),
            )

    def observability_started_at(self) -> str:
        self.initialize()
        with self._database() as db:
            row = db.execute(
                "SELECT value FROM memory_observability_meta WHERE key = 'started_at'"
            ).fetchone()
        return str(row["value"]) if row else ""

    def list_memory_injections(self, before_id: int | None, limit: int) -> list[dict[str, object]]:
        self.initialize()
        with self._database() as db:
            rows = db.execute(
                """
                SELECT * FROM memory_injection_events
                WHERE (? IS NULL OR id < ?)
                ORDER BY id DESC LIMIT ?
                """,
                (before_id, before_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_memory_injection(self, event_id: int) -> dict[str, object] | None:
        self.initialize()
        with self._database() as db:
            row = db.execute(
                "SELECT * FROM memory_injection_events WHERE id = ?", (event_id,)
            ).fetchone()
        return dict(row) if row else None

    def get_memory_injection_for_message(self, message_id: int) -> dict[str, object] | None:
        self.initialize()
        with self._database() as db:
            row = db.execute(
                """
                SELECT * FROM memory_injection_events
                WHERE assistant_message_id = ?
                ORDER BY id DESC LIMIT 1
                """,
                (message_id,),
            ).fetchone()
        return dict(row) if row else None

    def memory_injection_items(self, event_id: int) -> list[dict[str, object]]:
        self.initialize()
        with self._database() as db:
            rows = db.execute(
                """
                SELECT items.*, original.text AS original_text,
                       injected.text AS injected_text
                FROM memory_injection_items AS items
                LEFT JOIN memory_snapshots AS original
                  ON original.snapshot_hash = items.original_snapshot_hash
                LEFT JOIN memory_snapshots AS injected
                  ON injected.snapshot_hash = items.injected_snapshot_hash
                WHERE items.event_id = ?
                ORDER BY items.position, items.id
                """,
                (event_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def message_by_id(self, message_id: int) -> dict[str, object] | None:
        self.initialize()
        with self._database() as db:
            row = db.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
        return dict(row) if row else None

    def messages_by_ids(
        self,
        conversation_id: str,
        message_ids: list[int],
    ) -> list[dict[str, object]]:
        if not message_ids:
            return []
        self.initialize()
        placeholders = ",".join("?" for _ in message_ids)
        with self._database() as db:
            rows = db.execute(
                f"""
                SELECT * FROM messages
                WHERE conversation_id = ? AND id IN ({placeholders})
                ORDER BY id
                """,
                (conversation_id, *message_ids),
            ).fetchall()
        return [dict(row) for row in rows]

    def memory_write_attempts(self, task_key: str) -> list[dict[str, object]]:
        self.initialize()
        with self._database() as db:
            rows = db.execute(
                """
                SELECT * FROM memory_write_attempts
                WHERE task_key = ? ORDER BY attempt_number, id
                """,
                (task_key,),
            ).fetchall()
        return [dict(row) for row in rows]

    def memory_write_jobs_by_keys(self, keys: list[str]) -> list[dict[str, object]]:
        if not keys:
            return []
        self.initialize()
        placeholders = ",".join("?" for _ in keys)
        with self._database() as db:
            rows = db.execute(
                f"SELECT * FROM memory_write_jobs WHERE idempotency_key IN ({placeholders}) ORDER BY id",
                keys,
            ).fetchall()
        return [dict(row) for row in rows]

    _LOCAL_MEMORY_WRITE_ROWS = """
            SELECT 'local-reply:' || a.id AS record_id, 'local_reply' AS record_kind,
                   m.conversation_id, 'realtime' AS mode, 'succeeded' AS status, 'written' AS outcome,
                   a.created_at, a.created_at AS updated_at, m.reply_to_message_id AS user_message_id,
                   a.message_id AS assistant_message_id, 1 AS attempt_count, NULL AS last_error,
                   NULL AS plan_json, NULL AS writer_route, NULL AS job_keys,
                   json_array(m.reply_to_message_id,m.id) AS source_message_ids, NULL AS ob_tool, a.payload AS ob_receipt
            FROM action_receipts a JOIN messages m ON m.id=a.message_id WHERE a.action='memory'
            UNION ALL
            SELECT 'local-organizer:' || r.id, 'local_organizer', r.conversation_id, r.trigger_kind,
                   r.status, r.status, r.queued_at, COALESCE(r.finished_at,r.started_at,r.queued_at),
                   NULL,NULL,1,r.error,NULL,NULL,NULL,
                   COALESCE((SELECT json_group_array(m.id) FROM messages m WHERE m.id IN
                     (SELECT d.assistant_message_id FROM memory_organized_interactions d WHERE d.run_id=r.id
                      UNION SELECT reply.reply_to_message_id FROM memory_organized_interactions d JOIN messages reply ON reply.id=d.assistant_message_id WHERE d.run_id=r.id)),'[]'),
                   NULL,json_object('processed_count',r.processed_count,'changed_count',r.changed_count,'trigger',r.trigger_kind)
            FROM memory_organizer_runs r
    """

    def local_memory_write_detail(self, record_id):
        self.initialize()
        from server.inner_actions import schema
        with self._database() as db:
            schema(db)
            row = db.execute("SELECT * FROM (" + self._LOCAL_MEMORY_WRITE_ROWS + ") WHERE record_id=?", (record_id,)).fetchone()
            return dict(row) if row else None

    def list_memory_write_records(
        self,
        before_at: str,
        before_key: str,
        limit: int,
    ) -> list[dict[str, object]]:
        self.initialize()
        cursor = """
          AND (? = '' OR created_at < ? OR (created_at = ? AND record_id < ?))
        """
        query = f"""
          WITH records AS (
            SELECT 'task:' || task_key AS record_id, 'task' AS record_kind,
                   conversation_id, mode, status, outcome, created_at, updated_at,
                   user_message_id, assistant_message_id, attempt_count, last_error,
                   plan_json, writer_route, job_keys, NULL AS source_message_ids,
                   NULL AS ob_tool, NULL AS ob_receipt
            FROM memory_write_tasks
            UNION ALL
            SELECT 'legacy-job:' || idempotency_key AS record_id,
                   'legacy_job' AS record_kind, conversation_id, mode, status,
                   action AS outcome, created_at, updated_at, NULL, NULL,
                   attempt_count, last_error, plan_json, NULL, NULL,
                   source_message_ids, ob_tool, ob_receipt
            FROM memory_write_jobs AS jobs
            WHERE NOT EXISTS (
              SELECT 1 FROM memory_write_tasks AS tasks, json_each(COALESCE(tasks.job_keys, '[]'))
              WHERE json_each.value = jobs.idempotency_key
            )
            UNION ALL
            SELECT 'native-grow:' || record_key AS record_id,
                   'native_grow' AS record_kind, conversation_id, 'native' AS mode,
                   status, outcome, created_at, updated_at,
                   user_message_id, assistant_message_id, 1 AS attempt_count,
                   last_error, NULL AS plan_json, NULL AS writer_route,
                   NULL AS job_keys,
                   json_array(user_message_id, assistant_message_id) AS source_message_ids,
                   'grow' AS ob_tool, receipt_json AS ob_receipt
            FROM native_memory_writes
            UNION ALL
            {self._LOCAL_MEMORY_WRITE_ROWS}
          )
          SELECT * FROM records WHERE 1 = 1 {cursor}
          ORDER BY created_at DESC, record_id DESC LIMIT ?
        """
        from server.inner_actions import schema
        with self._database() as db:
            schema(db)
            rows = db.execute(
                query,
                (before_at, before_at, before_at, before_key, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _add_missing_columns(db: sqlite3.Connection) -> None:
        message_columns = {row[1] for row in db.execute("PRAGMA table_info(messages)")}
        conversation_columns = {row[1] for row in db.execute("PRAGMA table_info(conversations)")}
        injection_columns = {
            row[1] for row in db.execute("PRAGMA table_info(memory_injection_events)")
        }
        injection_item_columns = {row[1] for row in db.execute("PRAGMA table_info(memory_injection_items)")}
        if "retrieval_ms" not in injection_item_columns:
            db.execute("ALTER TABLE memory_injection_items ADD COLUMN retrieval_ms INTEGER")
        memory_columns = {row[1] for row in db.execute("PRAGMA table_info(long_term_memories)")}
        for name, definition in {
            "kind": "TEXT NOT NULL DEFAULT 'experience'",
            "memory_type": "TEXT NOT NULL DEFAULT 'memory'",
            "mood": "TEXT",
            "intensity": "REAL",
            "weight": "REAL",
            "pinned": "INTEGER",
            "title": "TEXT",
            "surface_count": "INTEGER NOT NULL DEFAULT 0",
            "last_surfaced_at": "TEXT",
            "archived": "INTEGER NOT NULL DEFAULT 0",
            "source_message_id": "INTEGER",
            "source_conversation_id": "TEXT",
            "source_space": "TEXT",
            "occurred_at": "TEXT",
        }.items():
            if name not in memory_columns:
                db.execute(f"ALTER TABLE long_term_memories ADD COLUMN {name} {definition}")
        added_reply_status = "reply_status" not in message_columns
        for name, definition in {
            "attachments": "TEXT NOT NULL DEFAULT '[]'",
            "agent_id": "TEXT NOT NULL DEFAULT 'codex'",
            "reply_to_message_id": "INTEGER",
            "reply_status": "TEXT NOT NULL DEFAULT 'succeeded'",
            "reply_completed_at": "TEXT",
            "turn_context": "TEXT NOT NULL DEFAULT ''",
            "presentation": "TEXT NOT NULL DEFAULT '{}'",
        }.items():
            if name not in message_columns:
                db.execute(f"ALTER TABLE messages ADD COLUMN {name} {definition}")
        if added_reply_status:
            db.execute(
                """
                UPDATE messages SET reply_status = 'failed'
                WHERE role = 'assistant'
                  AND (
                    text = 'Lucien 暂时没有成功回复，请稍后重试。'
                    OR text LIKE '模型通道调用失败：%'
                  )
                """
            )
        for name, definition in {
            "xinchao_settlement_json": "TEXT",
            "xinchao_settled_at": "TEXT",
        }.items():
            if name not in injection_columns:
                db.execute(
                    f"ALTER TABLE memory_injection_events ADD COLUMN {name} {definition}"
                )
        for name, definition in {
            "memory_loaded": "INTEGER NOT NULL DEFAULT 0",
            "agent_id": "TEXT NOT NULL DEFAULT 'codex'",
            "provider_id": "TEXT NOT NULL DEFAULT 'codex'",
            "title": "TEXT",
            "context_state": "TEXT",
            "summary_preview": "TEXT",
            "archived": "INTEGER NOT NULL DEFAULT 0",
            "summary_additional_prompt": "TEXT NOT NULL DEFAULT ''",
            "memory_organizer_instructions": "TEXT NOT NULL DEFAULT ''",
        }.items():
            if name not in conversation_columns:
                db.execute(f"ALTER TABLE conversations ADD COLUMN {name} {definition}")

    def get_custom_instructions(self) -> str:
        """Read editable global chat preferences, separate from conversation history."""
        self.initialize()
        with self._database() as db:
            row = db.execute(
                "SELECT value FROM app_preferences WHERE key = ?",
                ("custom_instructions",),
            ).fetchone()
        return str(row["value"]) if row else ""

    def set_custom_instructions(self, text: str) -> str:
        """Replace the global preference; an empty string clears it."""
        if not isinstance(text, str) or len(text) > 4_000:
            raise ValueError("custom instructions must be text of at most 4000 characters")
        self.initialize()
        with self._database() as db:
            db.execute(
                "INSERT INTO app_preferences (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                ("custom_instructions", text),
            )
        return text

    def get_reply_detail_logging(self) -> bool:
        self.initialize()
        with self._database() as db:
            row = db.execute(
                "SELECT value FROM app_preferences WHERE key = 'reply_detail_logging'"
            ).fetchone()
        return row is None or row["value"] == "1"

    def set_reply_detail_logging(self, enabled: bool) -> bool:
        if not isinstance(enabled, bool):
            raise ValueError("enabled must be boolean")
        self.initialize()
        with self._database() as db:
            db.execute(
                "INSERT INTO app_preferences(key, value) VALUES('reply_detail_logging', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                ("1" if enabled else "0",),
            )
        return enabled

    def record_reply_metric(
        self, assistant_message_id: int, conversation_id: str,
        user_message_id: int, provider_id: str, model_id: str,
        diagnostic: dict[str, object],
    ) -> None:
        """One compact metadata row per assistant message; no prompt or response text."""
        self.initialize()
        def count(key: str) -> int | None:
            value = diagnostic.get(key)
            return value if type(value) is int and value >= 0 else None
        timestamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            pref = db.execute(
                "SELECT value FROM app_preferences WHERE key = 'reply_detail_logging'"
            ).fetchone()
            log_details = pref is None or pref["value"] == "1"
            detail = {
                key: value for key, value in diagnostic.items()
                if key not in {"provider", "message_id", "status", "model_call_task_id"}
            } if log_details else {}
            db.execute(
                """
                INSERT INTO reply_metrics
                  (assistant_message_id, conversation_id, user_message_id,
                   provider_id, model_id, status, recorded_at, elapsed_ms,
                   input_tokens, cached_input_tokens, output_tokens, detail_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(assistant_message_id) DO UPDATE SET
                  user_message_id = excluded.user_message_id,
                  provider_id = excluded.provider_id, model_id = excluded.model_id,
                  status = excluded.status, recorded_at = excluded.recorded_at,
                  elapsed_ms = excluded.elapsed_ms,
                  input_tokens = excluded.input_tokens,
                  cached_input_tokens = excluded.cached_input_tokens,
                  output_tokens = excluded.output_tokens,
                  detail_json = excluded.detail_json
                """,
                (
                    assistant_message_id, conversation_id, user_message_id,
                    provider_id, model_id, str(diagnostic.get("status") or "unknown"),
                    timestamp, count("elapsed_ms"), count("input_tokens"),
                    count("cached_input_tokens"), count("output_tokens"),
                    json.dumps(detail, ensure_ascii=False, separators=(",", ":")),
                ),
            )

            task = diagnostic.get("model_call_task_id")
            db.execute("DELETE FROM model_call_metric_links WHERE assistant_message_id=?", (assistant_message_id,))
            if task and db.execute("SELECT 1 FROM model_call_attempts WHERE task_id=? AND source IN ('chat','reading_auto')",
                                   (task,)).fetchone():
                db.execute("INSERT INTO model_call_metric_links VALUES (?, ?)", (assistant_message_id, task))

    def recent_reply_metrics(self, limit: int = 50) -> list[dict[str, object]]:
        self.initialize()
        with self._database() as db:
            rows = db.execute(
                "SELECT * FROM reply_metrics ORDER BY recorded_at DESC, assistant_message_id DESC LIMIT ?",
                (max(1, min(int(limit), 100)),),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            details = json.loads(item.pop("detail_json") or "{}")
            item.update(details if isinstance(details, dict) else {})
            item["provider"] = item["provider_id"]
            item["message_id"] = item["user_message_id"]
            item["cache_hit_percent"] = (
                round(100 * item["cached_input_tokens"] / item["input_tokens"], 1)
                if isinstance(item["cached_input_tokens"], int)
                and isinstance(item["input_tokens"], int) and item["input_tokens"] > 0
                and 0 <= item["cached_input_tokens"] <= item["input_tokens"]
                else None
            )
            result.append(item)
        return result

    def usage_overview(
        self, days: int = 30, provider: str = "", model: str = "",
        tz_name: str = "UTC", *, source: str = "", connection: str = "", detail_page: int | None = None,
    ) -> dict[str, object]:
        """Summarize or page through the same deduplicated set of usage records."""
        if detail_page is not None and not 1 <= detail_page <= 100_000:
            raise ValueError("invalid detail page")
        if days not in {0, 7, 30, 90, 365}:
            raise ValueError("invalid days")
        if not isinstance(tz_name, str) or not tz_name or len(tz_name) > 100:
            raise ValueError("invalid time zone")
        try:
            local_zone = ZoneInfo(tz_name)
        except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
            raise ValueError("invalid time zone") from exc
        self.initialize()
        today = datetime.now(local_zone).date()
        start_day = today - timedelta(days=days - 1) if days else None
        conditions = []
        args: list[object] = []
        if start_day is not None:
            # Local midnight determines the UTC cutoff, including DST boundaries.
            cutoff = datetime.combine(start_day, datetime_time.min, tzinfo=local_zone)
            conditions.append("recorded_at >= ?")
            args.append(cutoff.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"))
        base_conditions = list(conditions)
        base_args = list(args)
        if provider:
            conditions.append("provider_id = ?")
            args.append(provider)
        if model:
            conditions.append("model_id = ?")
            args.append(model)
        if source:
            conditions.append("source = ?")
            args.append(source)
        if connection:
            conditions.append("connection_id = ?")
            args.append(connection)
        calls = """
            WITH calls AS (
                SELECT id AS call_id, conversation_id, provider_id, model_id, status, elapsed_ms,
                       started_at AS recorded_at, input_tokens, cached_input_tokens, output_tokens,
                       total_tokens, cache_creation_input_tokens, source, task_id, transport_retries,
                       provider_id || ':' || connection_id || ':' || destination_fingerprint AS connection_id,
                       connection_name, raw_usage
                FROM model_call_attempts
                UNION ALL
                SELECT assistant_message_id, conversation_id, provider_id, model_id, status, elapsed_ms, recorded_at,
                       input_tokens, cached_input_tokens, output_tokens, NULL, NULL,
                       'legacy_chat', 'legacy:' || assistant_message_id, 0,
                       provider_id || '::legacy', '', NULL
                FROM reply_metrics AS reply
                WHERE NOT EXISTS (SELECT 1 FROM model_call_metric_links AS link
                                  WHERE link.assistant_message_id=reply.assistant_message_id)
            )
        """
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        base_where = " WHERE " + " AND ".join(base_conditions) if base_conditions else ""
        aggregates = """
          COUNT(*) AS replies,
          COUNT(DISTINCT task_id) AS tasks,
          SUM(CASE WHEN source != 'legacy_chat' AND status != 'blocked' THEN 1 ELSE 0 END) AS attempts,
          SUM(transport_retries) AS transport_retries,
          COUNT(DISTINCT conversation_id) AS conversations,
          SUM(CASE WHEN status = 'succeeded' THEN 1 ELSE 0 END) AS succeeded,
          SUM(CASE WHEN status = 'succeeded' AND source != 'legacy_chat' THEN 1 ELSE 0 END) AS succeeded_attempts,
          SUM(CASE WHEN source = 'legacy_chat' THEN 1 ELSE 0 END) AS historical_replies,
          SUM(CASE WHEN status IN ('failed','timeout','interrupted','incomplete') THEN 1 ELSE 0 END) AS failed,
          SUM(CASE WHEN source != 'legacy_chat' AND status IN ('failed','timeout','interrupted','incomplete')
                   THEN 1 ELSE 0 END) AS failed_attempts,
          SUM(total_tokens) AS total_tokens,
          SUM(cache_creation_input_tokens) AS cache_creation_input_tokens,
          SUM(input_tokens) AS input_tokens,
          SUM(output_tokens) AS output_tokens,
          SUM(CASE WHEN input_tokens IS NOT NULL THEN 1 ELSE 0 END) AS input_reported,
          SUM(CASE WHEN output_tokens IS NOT NULL THEN 1 ELSE 0 END) AS output_reported,
          SUM(CASE WHEN input_tokens > 0 AND cached_input_tokens BETWEEN 0 AND input_tokens
                   THEN cached_input_tokens ELSE NULL END) AS cached_tokens,
          SUM(CASE WHEN input_tokens > 0 AND cached_input_tokens BETWEEN 0 AND input_tokens
                   THEN input_tokens ELSE 0 END) AS cache_eligible_tokens,
          SUM(CASE WHEN input_tokens > 0 AND cached_input_tokens BETWEEN 0 AND input_tokens
                   THEN 1 ELSE 0 END) AS cache_reported,
          AVG(CASE WHEN status = 'succeeded' THEN elapsed_ms ELSE NULL END) AS avg_elapsed_ms
        """
        def normalize(record: object) -> dict[str, object]:
            item = dict(record)
            for key in ("replies", "tasks", "attempts", "transport_retries", "conversations", "succeeded", "succeeded_attempts", "historical_replies", "failed", "failed_attempts",
                        "input_reported", "output_reported",
                        "cache_eligible_tokens", "cache_reported"):
                item[key] = int(item.get(key) or 0)
            item["avg_elapsed_ms"] = (
                round(float(item["avg_elapsed_ms"])) if item.get("avg_elapsed_ms") is not None else None
            )
            denom = item["cache_eligible_tokens"]
            item["cache_hit_percent"] = (
                round(100 * item["cached_tokens"] / denom, 1) if denom else None
            )
            return item
        def local_day(instant: str) -> str:
            return datetime.fromisoformat(instant.replace("Z", "+00:00")).astimezone(
                local_zone
            ).date().isoformat()

        with self._database() as db:
            model_calls.expire_interrupted_attempts(db)
            if detail_page is not None:
                page_size = 20
                rows = db.execute(
                    calls + "SELECT conversation_id, recorded_at, source, provider_id, model_id, connection_name, status, "
                    "elapsed_ms, input_tokens, cached_input_tokens, output_tokens, transport_retries, raw_usage "
                    f"FROM calls{where} ORDER BY recorded_at DESC, source, call_id DESC LIMIT ? OFFSET ?",
                    [*args, page_size + 1, (detail_page - 1) * page_size],
                ).fetchall()
                from server.provider_usage import reasoning_token_count
                items = []
                for row in rows[:page_size]:
                    item = dict(row)
                    raw = json.loads(item.pop("raw_usage") or "{}")
                    conversation = item.pop("conversation_id")
                    if item["provider_id"] == "codex" and raw.get("home_thread"):
                        trace = raw["home_thread"]
                        item["thread"] = {"conversation": conversation[-8:], "id": trace["id"][-8:],
                                          "state": trace["state"], "previous": trace.get("previous", "")[-8:],
                                          "reason": trace.get("reason", ""),
                                          **({key: trace[key] for key in ("previous_release", "effort_changed")
                                              if key in trace})}
                    item["billing_source"] = "subscription" if item["provider_id"] == "siwc" else "provider"
                    item["reasoning_tokens"] = reasoning_token_count(raw, codex=item["provider_id"] == "codex")
                    tokens, cached = item["input_tokens"], item["cached_input_tokens"]
                    item["cache_hit_percent"] = (
                        round(100 * cached / tokens, 2 if item.get("thread") else 1)
                        if tokens and cached is not None and 0 <= cached <= tokens else None
                    )
                    items.append(item)
                return {"page": detail_page, "has_more": len(rows) > page_size, "items": items}
            db.create_function("usage_local_day", 1, local_day, deterministic=True)
            total = normalize(db.execute(
                calls + f"SELECT {aggregates} FROM calls{where}", args
            ).fetchone())
            days_rows = db.execute(
                calls + f"SELECT usage_local_day(recorded_at) AS day, {aggregates} "
                f"FROM calls{where} GROUP BY day ORDER BY day",
                args,
            ).fetchall()
            model_rows = db.execute(
                calls + f"SELECT provider_id, model_id, {aggregates} "
                f"FROM calls{where} GROUP BY provider_id, model_id "
                f"ORDER BY replies DESC, provider_id, model_id",
                args,
            ).fetchall()
            model_options = db.execute(
                calls + "SELECT provider_id, model_id, COUNT(*) AS replies FROM calls"
                + base_where
                + " GROUP BY provider_id, model_id ORDER BY replies DESC, provider_id, model_id",
                base_args,
            ).fetchall()
            connection_options = db.execute(
                calls + "SELECT connection_id, provider_id, MAX(connection_name) AS connection_name FROM calls"
                + base_where + " GROUP BY connection_id, provider_id ORDER BY provider_id, connection_id", base_args,
            ).fetchall()
            # Historical message counts also include turns that predate usage logging.
            conversation_count = db.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
            message_count = db.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        return {
            "period_days": days, "provider": provider, "model": model, "source": source, "connection": connection,
            "time_zone": tz_name,
            "start_day": (start_day.isoformat() if start_day is not None
                          else (str(days_rows[0]["day"]) if days_rows else today.isoformat())),
            "end_day": today.isoformat(),
            "summary": total,
            "days": [normalize(row) for row in days_rows],
            "models": [normalize(row) for row in model_rows],
            "model_options": [dict(row) for row in model_options],
            "connection_options": [dict(row) for row in connection_options],
            "historical_conversations": conversation_count,
            "historical_messages": message_count,
            "note": "Token totals sum only provider-reported counts. Historical reply metrics are included once.",
        }

    def get_summary_settings(self) -> dict[str, object]:
        from server.summary_settings import normalize_summary_settings
        self.initialize()
        with self._database() as db:
            row = db.execute(
                "SELECT value FROM app_preferences WHERE key = 'summary_settings'",
            ).fetchone()
        try:
            raw = json.loads(row["value"]) if row else {}
        except (TypeError, ValueError):
            raw = {}
        return normalize_summary_settings(raw)

    def summary_input_scale(self, route: dict) -> float:
        self.initialize()
        key = self._summary_calibration_key(route)
        with self._database() as db:
            row = db.execute("SELECT value FROM app_preferences WHERE key=?", (key,)).fetchone()
        try:
            samples = json.loads(row["value"]) if row else []
        except (ValueError, TypeError):
            samples = []
        if not isinstance(samples, list):
            return 1.0
        ratios = [value for value in samples if type(value) in (int, float) and 0 < value < 100]
        return max(1.0, max(ratios)) if len(ratios) >= 3 else 1.0

    @staticmethod
    def _summary_calibration_key(route: dict) -> str:
        identity = [route.get(name, "") for name in ("provider_id", "model", "profile_id", "destination_fingerprint")]
        return "summary_input_scale:" + hashlib.sha256(json.dumps(identity).encode()).hexdigest()

    def record_summary_input_sample(self, route: dict, estimated: int, usage: dict) -> None:
        actual = usage.get("input_tokens")
        output = usage.get("output_tokens")
        total = usage.get("total_tokens")
        if (estimated < 1_000 or type(actual) is not int or actual <= 0 or type(output) is not int
                or total != actual + output or sum(usage.get(field) or 0 for field in
                    ("cache_creation_input_tokens", "cached_input_tokens")) > actual):
            return
        self.initialize()
        key = self._summary_calibration_key(route)
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT value FROM app_preferences WHERE key=?", (key,)).fetchone()
            try:
                samples = json.loads(row["value"]) if row else []
            except (TypeError, ValueError):
                samples = []
            if not isinstance(samples, list):
                samples = []
            samples = [*samples[-7:], actual / estimated]
            db.execute("INSERT INTO app_preferences(key,value) VALUES(?,?) "
                       "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(samples)))

    def set_summary_settings(self, settings: dict[str, object]) -> dict[str, object]:
        from server.summary_settings import normalize_summary_settings
        normalized = normalize_summary_settings(settings)
        self.initialize()
        with self._database() as db:
            db.execute(
                "INSERT INTO app_preferences (key, value) VALUES ('summary_settings', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (json.dumps(normalized, ensure_ascii=False),),
            )
        return normalized

    def set_memory_organizer_instructions(self, conversation_id: str, text: str) -> None:
        self.initialize()
        with self._database() as db:
            if db.execute(
                "UPDATE conversations SET memory_organizer_instructions=? WHERE id=?", (text, conversation_id),
            ).rowcount == 0:
                raise LookupError("conversation not found")

    def set_summary_additional_prompt(self, conversation_id: str, text: str) -> str:
        if len(text) > 4_000:
            raise ValueError("summary additional prompt exceeds 4000 characters")
        self.initialize()
        with self._database() as db:
            cursor = db.execute(
                "UPDATE conversations SET summary_additional_prompt=? WHERE id=?",
                (text, conversation_id),
            )
            if cursor.rowcount == 0:
                raise LookupError("conversation not found")
        return text

    def list_conversations(self) -> list[dict[str, object]]:
        self.initialize()
        with self._database() as db:
            rows = db.execute(
                """
                SELECT
                  conversations.id,
                  conversations.agent_id,
                  conversations.provider_id,
                  conversations.archived,
                  COALESCE(conversations.title, (
                    SELECT SUBSTR(REPLACE(REPLACE(messages.text, CHAR(13), ' '), CHAR(10), ' '), 1, 60)
                    FROM messages
                    WHERE messages.conversation_id = conversations.id AND messages.role = 'user'
                    ORDER BY messages.id ASC
                    LIMIT 1
                  ), conversations.id) AS title,
                  (
                    SELECT messages.created_at
                    FROM messages
                    WHERE messages.conversation_id = conversations.id
                    ORDER BY messages.id DESC
                    LIMIT 1
                  ) AS last_message_at
                FROM conversations
                WHERE EXISTS (
                  SELECT 1 FROM messages WHERE messages.conversation_id = conversations.id
                )
                ORDER BY last_message_at DESC, conversations.id ASC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def get_conversation(self, conversation_id: str) -> dict[str, object] | None:
        self.initialize()
        with self._database() as db:
            row = db.execute(
                """
                SELECT codex_thread_id, memory_loaded, agent_id, provider_id, title, context_state, summary_additional_prompt, memory_organizer_instructions
                FROM conversations WHERE id = ?
                """,
                (conversation_id,),
            ).fetchone()
        return dict(row) if row else None

    def bind_conversation(self, conversation_id: str, agent_id: str, provider_id: str) -> None:
        self.initialize()
        with self._database() as db:
            db.execute(
                """
                INSERT INTO conversations (id, codex_thread_id, memory_loaded, agent_id, provider_id)
                VALUES (?, '', 0, ?, ?)
                ON CONFLICT(id) DO NOTHING
                """,
                (conversation_id, agent_id, provider_id),
            )

    def set_conversation_archived(self, conversation_id: str, archived: bool) -> bool:
        self.initialize()
        with self._database() as db:
            updated = db.execute(
                "UPDATE conversations SET archived = ? WHERE id = ?",
                (archived, conversation_id),
            )
            return updated.rowcount == 1

    def rename_conversation(self, conversation_id: str, title: str) -> None:
        self.initialize()
        with self._database() as db:
            db.execute("UPDATE conversations SET title = ? WHERE id = ?", (title, conversation_id))

    def switch_provider(self, conversation_id: str, agent_id: str, provider_id: str) -> None:
        self.initialize()
        with self._database() as db:
            db.execute(
                """
                UPDATE conversations
                SET agent_id = ?, provider_id = ?, codex_thread_id = '', memory_loaded = 0
                WHERE id = ?
                """,
                (agent_id, provider_id, conversation_id),
            )

    def save_conversation_state(
        self,
        conversation_id: str,
        thread_id: str,
        agent_id: str,
        provider_id: str,
    ) -> None:
        self.initialize()
        with self._database() as db:
            db.execute(
                """
                INSERT INTO conversations (id, codex_thread_id, memory_loaded, agent_id, provider_id)
                VALUES (?, ?, 1, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                  codex_thread_id = excluded.codex_thread_id,
                  memory_loaded = 1,
                  provider_id = excluded.provider_id
                """,
                (conversation_id, thread_id, agent_id, provider_id),
            )

    def codex_chat_checkpoint(self, conversation_id, home):
        with self._database() as db:
            row = db.execute(
                """SELECT thread_id, checkpoint FROM codex_chat_threads
                   WHERE conversation_id=? AND home=? AND checkpoint IS NOT NULL""",
                (conversation_id, home),
            ).fetchone()
        return tuple(row) if row else None

    def begin_codex_chat_turn(self, conversation_id, home, thread_id):
        with self._database() as db:
            # An uncertain dispatch must never leave a resumable checkpoint.
            changed = db.execute(
                """INSERT INTO codex_chat_threads (thread_id, conversation_id, home)
                   SELECT ?, ?, ? WHERE EXISTS (SELECT 1 FROM conversations WHERE id=?)
                   ON CONFLICT(thread_id) DO UPDATE SET checkpoint=NULL
                   WHERE codex_chat_threads.conversation_id=excluded.conversation_id
                     AND codex_chat_threads.home=excluded.home""",
                (thread_id, conversation_id, home, conversation_id),
            )
            if changed.rowcount != 1:
                raise RuntimeError("Codex chat thread ownership mismatch")

    def save_codex_chat_checkpoint(self, conversation_id, home, thread_id, checkpoint):
        with self._database() as db:
            saved = db.execute(
                """UPDATE codex_chat_threads SET checkpoint=?
                   WHERE conversation_id=? AND home=? AND thread_id=?
                     AND EXISTS (SELECT 1 FROM conversations WHERE id=?)""",
                (checkpoint, conversation_id, home, thread_id, conversation_id),
            ).rowcount
            if saved:
                db.execute(
                    """UPDATE codex_chat_threads SET checkpoint=NULL
                       WHERE conversation_id=? AND home=? AND thread_id<>?""",
                    (conversation_id, home, thread_id),
                )
            return bool(saved)

    def owned_codex_chat_threads(self, conversation_id, home, keep=""):
        with self._database() as db:
            return [row[0] for row in db.execute(
                "SELECT thread_id FROM codex_chat_threads WHERE conversation_id=? AND home=? AND thread_id<>?",
                (conversation_id, home, keep),
            )]

    def remove_owned_codex_chat_thread(self, conversation_id, home, thread_id):
        with self._database() as db:
            db.execute("DELETE FROM codex_chat_threads WHERE conversation_id=? AND home=? AND thread_id=?",
                       (conversation_id, home, thread_id))

    def edit_poke(self, conversation_id, message_id, original, label):
        with self._database() as db:
            row = db.execute("""
                UPDATE messages SET text=?, presentation=json_set(presentation, '$.poke', ?)
                WHERE conversation_id=? AND id=? AND sender_id='sienna' AND role='user'
                AND text=? AND json_extract(presentation, '$.poke')=text
                RETURNING *
            """, (label, label, conversation_id, message_id, original)).fetchone()
            if not row:
                return None
            if not json.loads(row["presentation"]).get("poke_pending"):
                db.execute("UPDATE codex_chat_threads SET checkpoint=NULL WHERE conversation_id=?",
                           (conversation_id,))
            return dict(row)

    def pending_pokes(self, conversation_id):
        with self._database() as db:
            return [dict(row) for row in db.execute("""
                SELECT id,text FROM messages WHERE conversation_id=? AND role='user'
                AND sender_id='sienna' AND json_extract(presentation,'$.poke_pending')=1 ORDER BY id
            """, (conversation_id,))]

    def turn_rows(self, conversation_id, turn_id, *, include_pokes=False):
        with self._database() as db:
            return [dict(row) for row in db.execute("""
                SELECT * FROM messages WHERE conversation_id=? AND role='user'
                AND (json_extract(presentation, '$.turn_id')=?
                     OR (? AND json_extract(presentation, '$.poke_turn')=?)) ORDER BY id
            """, (conversation_id, turn_id, include_pokes, turn_id))]

    def save_user_turn(self, conversation_id, sender_id, agent_id, texts, attachments, context, turn_id, offset=0, *,
                       reply_target=None, reply_excerpt="", attachment_prompt=False, bubble_replies=None, poke_ids=()):
        from server.message_reply import source_snapshot

        rows = []
        with self._database() as db:
            # Consume the exact snapshot reserved by this send, atomically with its text.
            if poke_ids:
                # Replies may have arrived after a tap but before the send.
                # Keep the event's own id and timestamp, and anchor its model turn at send time.
                db.execute("BEGIN IMMEDIATE")
                after = db.execute("SELECT max(id) FROM messages WHERE conversation_id=?", (conversation_id,)).fetchone()[0]
                rows = sorted((dict(row) for row in db.execute("""
                    UPDATE messages SET presentation=json_set(json_remove(presentation,'$.poke_pending'),
                                                              '$.poke_turn',?, '$.poke_after',?)
                    WHERE conversation_id=? AND sender_id='sienna' AND role='user'
                    AND id IN (SELECT value FROM json_each(?)) AND json_extract(presentation,'$.poke_pending')=1
                    RETURNING *
                """, (turn_id, after, conversation_id, json.dumps(poke_ids)))), key=lambda row: row["id"])
                if len(rows) != len(poke_ids):
                    raise ValueError("互动已处理或不存在")
            requests = bubble_replies if bubble_replies is not None else [
                (None, "") for _ in texts
            ]
            if bubble_replies is None and requests:
                requests[-1] = (reply_target, reply_excerpt)
            sources = [source_snapshot(db, conversation_id, target, excerpt) if target else None
                       for target, excerpt in requests]
            for index, text in enumerate(texts):
                last = index == len(texts) - 1
                presentation = {"turn_id": turn_id, "turn_index": offset + index}
                if last and poke_ids:
                    presentation["has_pokes"] = True
                if last and attachment_prompt:
                    presentation["attachment_prompt"] = True
                if source := sources[index]:
                    presentation["message_replies"] = [source]
                rows.append(self.save_message(
                    conversation_id, sender_id, agent_id, "user", text,
                    attachments if last else [], turn_context=context if last else "",
                    presentation=presentation, db=db,
                ))
        return rows

    @staticmethod
    def project_turns(rows, *, through=None, current_id=None):
        # Display order never changes. Only the model projection groups interactions
        # with the send that consumed them, including sends queued behind a reply.
        anchors = {}
        visible = []
        for row in rows:
            raw = row["presentation"] if "presentation" in row.keys() else ""
            if raw and '"poke_' in raw:
                data = json.loads(raw)
                if through is not None and row["id"] != current_id and (
                        data.get("poke_pending") or data.get("poke_after", 0) > through):
                    continue
                if "poke_after" in data:
                    anchors[row["id"]] = data["poke_after"]
            visible.append(row)
        if anchors:
            visible.sort(key=lambda row: (anchors.get(row["id"], row["id"]), row["id"] in anchors))

        def ranged_replies(data, start, length):
            return [ref if "end_offset" in ref else {**ref, "offset": start, "end_offset": start + length}
                    for ref in data.get("message_replies", [])]

        result = []
        previous = None
        for raw in visible:
            row = dict(raw)
            turn = None
            if row["role"] == "user" and '"turn_id"' in str(row.get("presentation")):
                presentation = json.loads(row["presentation"])
                turn = presentation.get("poke_turn") or presentation.get("turn_id")
            if turn and turn == previous:
                prior = result.pop()
                prior_presentation = json.loads(prior["presentation"])
                if prior_presentation.get("message_replies") or presentation.get("message_replies"):
                    prior_length = len(prior["text"].encode("utf-16-le")) // 2
                    length = len(row["text"].encode("utf-16-le")) // 2
                    refs = (ranged_replies(prior_presentation, 0, prior_length)
                            + ranged_replies(presentation, prior_length + 2, length))
                    row["presentation"] = json.dumps({**presentation, "message_replies": refs}, ensure_ascii=False)
                row["text"] = prior["text"] + "\n\n" + row["text"]
            result.append(row)
            previous = turn
        return result

    def save_message(
        self,
        conversation_id: str,
        sender_id: str,
        agent_id: str,
        role: str,
        text: str,
        attachments: list[dict[str, object]],
        reply_to_message_id: int | None = None,
        reply_status: str = "succeeded",
        turn_context: str = "",
        presentation: dict[str, object] | None = None,
        *,
        db: sqlite3.Connection | None = None,
        created_at: str | None = None,
    ) -> dict[str, object]:
        if db is None:
            self.initialize()
        created_at = created_at or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with (self._database() if db is None else nullcontext(db)) as db:
            cursor = db.execute(
                """
                INSERT INTO messages
                  (conversation_id, sender_id, agent_id, role, text, attachments,
                   reply_to_message_id, reply_status, turn_context, presentation, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    conversation_id,
                    sender_id,
                    agent_id,
                    role,
                    text,
                    json.dumps(attachments, ensure_ascii=False),
                    reply_to_message_id,
                    reply_status,
                    turn_context,
                    json.dumps(presentation or {}, ensure_ascii=False),
                    created_at,
                ),
            )
            row = db.execute("SELECT * FROM messages WHERE id = ?", (cursor.lastrowid,)).fetchone()
        return dict(row)

    def update_reply(
        self,
        message_id: int,
        text: str,
        reply_status: str,
        reply_to_message_id: int | None = None,
        presentation: dict[str, object] | None = None,
        collection_attachments: list[dict] | None = None,
    ) -> dict[str, object]:
        self.initialize()
        completed_at = (
            datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            if reply_status == "succeeded" else None
        )
        with self._database() as db:
            cursor = db.execute(
                """
                UPDATE messages
                SET text = ?, reply_status = ?, reply_completed_at = ?,
                    reply_to_message_id = COALESCE(?, reply_to_message_id),
                    presentation = ?
                WHERE id = ? AND role = 'assistant'
                """,
                (
                    text, reply_status, completed_at, reply_to_message_id,
                    json.dumps(presentation or {}, ensure_ascii=False), message_id,
                ),
            )
            if cursor.rowcount == 0:
                raise LookupError("assistant message not found")
            if collection_attachments is not None:
                previous = db.execute("SELECT attachments FROM messages WHERE id=?", (message_id,)).fetchone()
                retained = [item for item in json.loads(previous[0]) if item.get("source") != "collection"]
                db.execute("UPDATE messages SET attachments=? WHERE id=?",
                           (json.dumps(retained+collection_attachments,ensure_ascii=False),message_id))
            db.execute("DELETE FROM completed_interactions WHERE assistant_message_id=?", (message_id,))
            row = db.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
        return dict(row)

    def previous_user_message(
        self,
        conversation_id: str,
        before_message_id: int,
    ) -> dict[str, object] | None:
        self.initialize()
        with self._database() as db:
            row = db.execute(
                """
                SELECT * FROM messages
                WHERE conversation_id = ? AND role = 'user' AND id < ?
                ORDER BY id DESC LIMIT 1
                """,
                (conversation_id, before_message_id),
            ).fetchone()
        return dict(row) if row else None

    def history(self, conversation_id: str, since: int, limit: int) -> list[dict[str, object]]:
        self.initialize()
        with self._database() as db:
            rows = db.execute(
                """
                SELECT m.*, r.input_tokens AS metric_input_tokens,
                  r.cached_input_tokens AS metric_cached_input_tokens,
                  r.output_tokens AS metric_output_tokens,
                  r.elapsed_ms AS metric_elapsed_ms, r.provider_id AS metric_provider_id,
                  r.model_id AS metric_model_id
                FROM messages AS m LEFT JOIN reply_metrics AS r ON r.assistant_message_id = m.id
                WHERE m.conversation_id = ? AND m.id > ?
                ORDER BY m.id ASC
                LIMIT ?
                """,
                (conversation_id, since, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def history_page(
        self,
        conversation_id: str,
        before_id: int | None,
        limit: int,
    ) -> tuple[list[dict[str, object]], bool]:
        self.initialize()
        bound = "AND id < ?" if before_id is not None else ""
        parameters = (
            (conversation_id, before_id, limit + 1)
            if before_id is not None
            else (conversation_id, limit + 1)
        )
        with self._database() as db:
            rows = db.execute(
                f"""
                SELECT * FROM (
                  SELECT m.*, r.input_tokens AS metric_input_tokens,
                    r.cached_input_tokens AS metric_cached_input_tokens,
                    r.output_tokens AS metric_output_tokens,
                    r.elapsed_ms AS metric_elapsed_ms, r.provider_id AS metric_provider_id,
                    r.model_id AS metric_model_id
                  FROM messages AS m LEFT JOIN reply_metrics AS r ON r.assistant_message_id = m.id
                  WHERE m.conversation_id = ? {bound.replace('id <', 'm.id <')}
                  ORDER BY m.id DESC
                  LIMIT ?
                )
                ORDER BY id ASC
                """,
                parameters,
            ).fetchall()
        result = [dict(row) for row in rows]
        has_more = len(result) > limit
        return (result[1:] if has_more else result), has_more

    def history_before(
        self,
        conversation_id: str,
        before_id: int,
        limit: int,
    ) -> list[dict[str, object]]:
        rows, _ = self.history_page(conversation_id, before_id, limit)
        return rows

    def record_completed_interaction(
        self, conversation_id: str, user_message_id: int, assistant_message_id: int, space: str,
    ) -> None:
        """Index a completed turn by its canonical reply, keeping original text in messages."""
        self.initialize()
        completed_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            db.execute(
                """
                INSERT INTO completed_interactions (assistant_message_id, space, completed_at)
                SELECT reply.id, ?, ? FROM messages reply
                JOIN messages source ON source.id=reply.reply_to_message_id
                WHERE reply.id=? AND source.id=? AND reply.conversation_id=?
                  AND source.conversation_id=reply.conversation_id
                  AND source.role='user' AND reply.role='assistant' AND reply.reply_status='succeeded'
                ON CONFLICT(assistant_message_id) DO NOTHING
                """,
                (space, completed_at, assistant_message_id, user_message_id, conversation_id),
            )

    _UNORGANIZED_INTERACTIONS = """
        FROM completed_interactions c
        JOIN messages reply ON reply.id=c.assistant_message_id
        JOIN messages source ON source.id=reply.reply_to_message_id AND source.conversation_id=reply.conversation_id
        LEFT JOIN memory_organized_interactions done ON done.assistant_message_id=reply.id
        WHERE done.assistant_message_id IS NULL AND reply.reply_status='succeeded'
          AND reply.role='assistant' AND source.role='user'
          AND (source.sender_id='sienna' OR
               (source.sender_id='co-reading' AND instr(source.turn_context, '【共读真实 Sienna 事件】')>0))
    """

    _CATCHUP_SOURCE = """
        FROM messages reply JOIN messages source ON source.id=reply.reply_to_message_id
          AND source.conversation_id=reply.conversation_id
        LEFT JOIN memory_organized_interactions done ON done.assistant_message_id=reply.id
        WHERE done.assistant_message_id IS NULL AND reply.role='assistant'
          AND reply.reply_status='succeeded' AND source.role='user'
          AND trim(reply.text) NOT IN ('','[SKIP]')
          AND (source.sender_id='sienna' OR
               (source.sender_id='co-reading' AND instr(source.turn_context,'【共读真实 Sienna 事件】')>0))
    """

    @staticmethod
    def _catchup_state(db):
        row = db.execute("SELECT value FROM app_preferences WHERE key='memory_catchup'").fetchone()
        return {"enabled": False, "daily_limit": 8, "started": False, **(json.loads(row[0]) if row else {})}

    @staticmethod
    def _save_catchup(db, state):
        db.execute("INSERT INTO app_preferences(key,value) VALUES('memory_catchup',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (json.dumps(state, ensure_ascii=False),))

    def memory_catchup_status(self):
        self.initialize()
        with self._database() as db:
            state = self._catchup_state(db)
            total, done = db.execute("""
                SELECT count(*), count(d.assistant_message_id)
                FROM memory_catchup_targets t LEFT JOIN memory_organized_interactions d
                ON d.assistant_message_id=t.assistant_message_id
            """).fetchone()
            available = db.execute(
                "SELECT count(*) " + self._CATCHUP_SOURCE +
                " AND NOT EXISTS (SELECT 1 FROM memory_catchup_targets t WHERE t.assistant_message_id=reply.id)"
            ).fetchone()[0]
            run = db.execute("""
                SELECT status, error FROM memory_organizer_runs
                WHERE trigger_kind='catchup_manual' ORDER BY id DESC LIMIT 1
            """).fetchone()
            run_status = run["status"] if run else None
            return {**state, "enabled": False, "total": total, "done": done, "pending": total - done,
                    "available": available, "running": run_status in ("queued", "running"),
                    "run_status": run_status, "error": run["error"] if run else state.get("error")}

    def control_memory_catchup(self, action, conversation_id=""):
        self.initialize()
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            state = self._catchup_state(db)
            if not isinstance(conversation_id, str):
                raise ValueError("会话范围无效")
            if conversation_id and not db.execute("SELECT 1 FROM conversations WHERE id=?", (conversation_id,)).fetchone():
                raise ValueError("会话不存在")
            if action == "start":
                rows = db.execute("SELECT reply.id, reply.conversation_id, reply.created_at " + self._CATCHUP_SOURCE +
                                  " AND (?='' OR reply.conversation_id=?) ORDER BY reply.id",
                                  (conversation_id, conversation_id)).fetchall()
                for row in rows:
                    db.execute("INSERT OR IGNORE INTO completed_interactions(assistant_message_id,space,completed_at) VALUES(?,?,?)",
                               (row["id"], "reading" if row["conversation_id"].startswith("reading-") else "chat", row["created_at"]))
                    db.execute("INSERT OR IGNORE INTO memory_catchup_targets VALUES(?)", (row["id"],))
                state.update(enabled=False, started=True, error="")
            elif action == "run":
                now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
                self._retire_memory_organizer_runs(db, now)
                active = db.execute("""
                    SELECT 1 FROM memory_organizer_runs
                    WHERE trigger_kind='catchup_manual' AND status IN ('queued','running') LIMIT 1
                """).fetchone()
                if not active:
                    row = db.execute("SELECT reply.conversation_id " + self._UNORGANIZED_INTERACTIONS + """
                        AND EXISTS (SELECT 1 FROM memory_catchup_targets t WHERE t.assistant_message_id=reply.id)
                        AND (?='' OR reply.conversation_id=?)
                        AND NOT EXISTS (SELECT 1 FROM memory_organizer_runs r WHERE r.conversation_id=reply.conversation_id
                                        AND r.status IN ('queued','running'))
                        ORDER BY reply.created_at, reply.id LIMIT 1
                    """, (conversation_id, conversation_id)).fetchone()
                    if row:
                        db.execute("""
                            INSERT INTO memory_organizer_runs(conversation_id, trigger_kind, status, queued_at)
                            VALUES (?, 'catchup_manual', 'queued', ?)
                        """, (row[0], now))
                        state.update(enabled=False, error="")
            else:
                raise ValueError("无效历史补整理操作")
            self._save_catchup(db, state)
        return self.memory_catchup_status()

    _ORDINARY_ORGANIZER_SOURCE = _UNORGANIZED_INTERACTIONS + """
        AND NOT EXISTS (SELECT 1 FROM memory_catchup_targets t WHERE t.assistant_message_id=reply.id)
    """
    # Shanghai calendar days for the message timestamps stored by Home.
    _ORGANIZER_DAY = "date(source.created_at, '+08:00')"
    _ORGANIZER_AUTO_KINDS = "('daily', 'daily_backlog', 'tokens', 'idle')"
    _ORGANIZER_MANUAL_PREFIX = "memory_organizer_series:"

    _AUTOMATIC_ORGANIZER_SOURCE = _ORDINARY_ORGANIZER_SOURCE + f"""
        AND NOT EXISTS (
            SELECT 1 FROM memory_organizer_runs r WHERE r.conversation_id=reply.conversation_id
            AND (r.status IN ('queued','running') OR
                (r.organizer_day={_ORGANIZER_DAY} AND r.trigger_kind IN ('daily','daily_backlog')
                 AND r.status IN ('failed','cancelled')
                 AND NOT EXISTS (
                    SELECT 1 FROM memory_organizer_runs recovered
                    WHERE recovered.conversation_id=r.conversation_id AND recovered.organizer_day=r.organizer_day
                    AND recovered.id>r.id AND recovered.status='succeeded'
                    AND recovered.trigger_kind IN ('manual_requested','manual_series')
                 )))
        )
    """

    def _automatic_organizer_dates(self, db, now):
        if not model_calls.background_state_from_db(db)["enabled"]:
            return None
        if db.execute("""
            SELECT 1 FROM memory_organizer_runs
            WHERE trigger_kind IN """ + self._ORGANIZER_AUTO_KINDS + """
              AND (status='running' OR julianday(started_at)>julianday(?))
        """, ((now - timedelta(minutes=5)).isoformat(),)).fetchone():
            return None
        local = now.astimezone(ZoneInfo("Asia/Shanghai"))
        yesterday = (local.date() - timedelta(days=1)).isoformat()
        day_start, day_end = self._memory_organizer_day_bounds(now)
        backlog_used = db.execute("""
            SELECT 1 FROM memory_organizer_runs WHERE trigger_kind='daily_backlog'
              AND started_at>=? AND started_at<?
        """, (day_start, day_end)).fetchone()
        return yesterday, not backlog_used

    def pending_memory_organizer_conversations(self) -> list[dict]:
        self.initialize()
        with self._database() as db:
            dates = self._automatic_organizer_dates(db, datetime.now(timezone.utc))
            if not dates:
                return []
            yesterday, backlog = dates
            day = self._ORGANIZER_DAY
            rows = db.execute(
                f"SELECT reply.conversation_id, {day} AS organizer_day "
                + self._AUTOMATIC_ORGANIZER_SOURCE + f"""
                AND ({day}=? OR (? AND {day}<?))
                GROUP BY reply.conversation_id, organizer_day
                ORDER BY (organizer_day=?) DESC, organizer_day, MIN(source.id)
                """, (yesterday, backlog, yesterday, yesterday),
            ).fetchall()
            return [dict(row) for row in rows]

    def unorganized_memory_interactions(self, conversation_id: str, catchup: bool = False, *,
                                        completed_after=None, organizer_day=None, through_id=None) -> Iterator[dict]:
        self.initialize()
        day = self._ORGANIZER_DAY
        with self._database() as db:
            replies = db.execute(
                f"SELECT reply.*, c.completed_at AS organizer_completed_at, c.space AS organizer_space, {day} AS organizer_day "
                + (self._UNORGANIZED_INTERACTIONS + """
                    AND EXISTS (SELECT 1 FROM memory_catchup_targets t WHERE t.assistant_message_id=reply.id)
                """ if catchup else self._ORDINARY_ORGANIZER_SOURCE)
                + f""" AND reply.conversation_id=? AND (? IS NULL OR julianday(c.completed_at)>julianday(?))
                    AND (? IS NULL OR {day}=?) AND (? IS NULL OR reply.id<=?)
                    ORDER BY """ + ("c.completed_at, reply.id" if catchup else f"{day}, julianday(source.created_at), source.id, reply.id"),
                (conversation_id, completed_after, completed_after, organizer_day, organizer_day, through_id, through_id),
            )
            for row in replies:
                source = db.execute("SELECT * FROM messages WHERE id=?", (row["reply_to_message_id"],)).fetchone()
                yield dict(row, source_message=dict(source))

    def pending_reading_note_evidence(self):
        self.initialize()
        with self._database() as db:
            rows = db.execute("""SELECT m.* FROM messages m
                LEFT JOIN memory_organized_reading_notes done ON done.message_id=m.id
                WHERE m.sender_id='reading-note' AND m.role='user' AND done.message_id IS NULL
                ORDER BY m.created_at,m.id""")
            return [dict(row) for row in rows]

    def memory_organizer_settings(self) -> dict:
        self.initialize()
        with self._database() as db:
            row = db.execute("SELECT value FROM app_preferences WHERE key='memory_organizer'").fetchone()
            value = json.loads(row["value"]) if row else {}
            return value if isinstance(value, dict) else {}

    def save_memory_organizer_settings(self, value: dict) -> None:
        self.initialize()
        with self._database() as db:
            db.execute(
                "INSERT INTO app_preferences VALUES ('memory_organizer', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (json.dumps(value, ensure_ascii=False),),
            )

    def queue_manual_memory_organizer_run(self, conversation_id: str) -> int:
        self.initialize()
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            self._retire_memory_organizer_runs(db, now)
            row = db.execute("""
                INSERT INTO memory_organizer_runs (conversation_id, trigger_kind, status, queued_at)
                VALUES (?, 'manual_requested', 'queued', ?) ON CONFLICT DO NOTHING RETURNING id
            """, (conversation_id, now)).fetchone()
            if row is None:
                row = db.execute(
                    "SELECT id FROM memory_organizer_runs WHERE conversation_id=? AND status IN ('queued','running')",
                    (conversation_id,),
                ).fetchone()
            return row["id"]

    @staticmethod
    def _retire_memory_organizer_runs(db, now: str) -> None:
        # An interrupted model call may already have reached the provider.
        db.execute("""
            UPDATE memory_organizer_runs SET status='failed', finished_at=?, error='整理中断，请手动重试'
            WHERE status='running' AND lease_until<?
        """, (now, now))
        db.execute("""
            UPDATE memory_organizer_runs SET status='cancelled', finished_at=?, error='旧版排队任务已停用，请重新发起'
            WHERE status='queued' AND (
                trigger_kind NOT IN ('manual_requested','catchup_manual') OR started_at IS NOT NULL
            )
        """, (now,))

    def queued_memory_organizer_runs(self) -> list[dict]:
        self.initialize()
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            self._retire_memory_organizer_runs(db, now)
            rows = db.execute("""
                SELECT * FROM memory_organizer_runs WHERE status='queued' ORDER BY id
            """).fetchall()
            return [dict(row) for row in rows]

    @staticmethod
    def _memory_organizer_day_bounds(now: datetime) -> tuple[str, str]:
        local = now.astimezone(ZoneInfo("Asia/Shanghai"))
        start = local.replace(hour=0, minute=0, second=0, microsecond=0)
        return tuple(
            boundary.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
            for boundary in (start, start + timedelta(days=1))
        )

    def start_automatic_memory_organizer_run(self, conversation_id: str, organizer_day: str) -> dict | None:
        self.initialize()
        current = datetime.now(timezone.utc)
        now = current.isoformat().replace("+00:00", "Z")
        lease = (current + _MEMORY_ORGANIZER_RUN_LEASE).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            dates = self._automatic_organizer_dates(db, current)
            if not dates:
                return None
            yesterday, backlog = dates
            if organizer_day != yesterday and not (backlog and organizer_day < yesterday):
                return None
            day = self._ORGANIZER_DAY
            row = db.execute("""
                INSERT INTO memory_organizer_runs
                    (conversation_id, trigger_kind, status, queued_at, started_at, lease_until, organizer_day)
                SELECT ?, ?, 'running', ?, ?, ?, ?
                WHERE EXISTS (
                    SELECT 1 FROM app_preferences WHERE key='memory_organizer'
                      AND json_type(value, '$.enabled')='true'
                      AND json_type(value, '$.idle_seconds') IS NULL
                ) AND EXISTS (SELECT 1 """ + self._AUTOMATIC_ORGANIZER_SOURCE + f"""
                    AND reply.conversation_id=? AND {day}=?
                )
                ON CONFLICT DO NOTHING RETURNING *
            """, (conversation_id, "daily" if organizer_day == yesterday else "daily_backlog",
                  now, now, lease, organizer_day, conversation_id, organizer_day)).fetchone()
            return dict(row) if row else None

    def _manual_organizer_state(self, db, conversation_id: str) -> dict:
        row = db.execute("SELECT value FROM app_preferences WHERE key=?",
                         (self._ORGANIZER_MANUAL_PREFIX + conversation_id,)).fetchone()
        if not row:
            return {}
        state = json.loads(row[0])
        failed = db.execute("""
            SELECT 1 FROM memory_organizer_runs WHERE conversation_id=? AND trigger_kind='manual_series'
              AND queued_at>=? AND status IN ('failed','cancelled')
        """, (conversation_id, state.get("resumed_at", state["started_at"]))).fetchone()
        return {**state, "active": state["active"] and not failed}

    def manual_organizer_state(self, conversation_id: str) -> dict:
        self.initialize()
        with self._database() as db:
            return self._manual_organizer_state(db, conversation_id)

    def set_manual_organizer_series(self, conversation_id: str, active: bool) -> None:
        self.initialize()
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            state = self._manual_organizer_state(db, conversation_id)
            if active:
                scope = db.execute("SELECT count(*) " + self._ORDINARY_ORGANIZER_SOURCE
                                   + " AND reply.conversation_id=? AND reply.id<=?",
                                   (conversation_id, state.get("through_id", 0))).fetchone()[0]
                now = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
                if not scope:
                    total, last = db.execute("SELECT count(*), max(reply.id) " + self._ORDINARY_ORGANIZER_SOURCE
                                             + " AND reply.conversation_id=?", (conversation_id,)).fetchone()
                    if not total:
                        return
                    state = {"started_at": now, "through_id": last, "total_turns": total}
                if not state.get("active"):
                    state["resumed_at"] = now
            elif not state:
                return
            state["active"] = active
            db.execute("INSERT INTO app_preferences(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (self._ORGANIZER_MANUAL_PREFIX + conversation_id, json.dumps(state)))

    def manual_organizer_conversations(self) -> list[str]:
        self.initialize()
        with self._database() as db:
            prefix = self._ORGANIZER_MANUAL_PREFIX
            return [row[0][len(prefix):] for row in db.execute("""
                SELECT key FROM app_preferences WHERE key GLOB ? AND json_extract(value,'$.active')
                ORDER BY json_extract(value,'$.started_at')
            """, (prefix + "*",))]

    def claim_manual_organizer_series(self, conversation_id: str) -> dict | None:
        self.initialize()
        current = datetime.now(timezone.utc)
        now = current.isoformat(timespec="microseconds").replace("+00:00", "Z")
        lease = (current + _MEMORY_ORGANIZER_RUN_LEASE).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            state = self._manual_organizer_state(db, conversation_id)
            if not state.get("active"):
                return None
            day = db.execute(f"SELECT min({self._ORGANIZER_DAY}) " + self._ORDINARY_ORGANIZER_SOURCE
                             + " AND reply.conversation_id=? AND reply.id<=?",
                             (conversation_id, state["through_id"])).fetchone()[0]
            if not day:
                return None
            row = db.execute("""
                INSERT INTO memory_organizer_runs
                    (conversation_id, trigger_kind, status, queued_at, started_at, lease_until, organizer_day)
                VALUES (?, 'manual_series', 'running', ?, ?, ?, ?)
                ON CONFLICT DO NOTHING RETURNING *
            """, (conversation_id, now, now, lease, day)).fetchone()
            return dict(row, through_id=state["through_id"]) if row else None

    def claim_memory_organizer_run(self, run_id: int) -> dict | None:
        self.initialize()
        current = datetime.now(timezone.utc)
        now = current.isoformat().replace("+00:00", "Z")
        lease = (current + _MEMORY_ORGANIZER_RUN_LEASE).isoformat().replace("+00:00", "Z")
        catchup_lease = (current + timedelta(minutes=3)).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            row = db.execute("""
                UPDATE memory_organizer_runs SET status='running', started_at=?,
                    lease_until=CASE WHEN trigger_kind='catchup_manual' THEN ? ELSE ? END
                WHERE id=? AND status='queued' AND started_at IS NULL
                  AND trigger_kind IN ('manual_requested','catchup_manual') RETURNING *
            """, (now, catchup_lease, lease, run_id)).fetchone()
            return dict(row) if row else None

    def memory_organizer_runs(self, conversation_id: str) -> list[dict]:
        self.initialize()
        with self._database() as db:
            rows = db.execute(
                "SELECT * FROM memory_organizer_runs WHERE conversation_id=? ORDER BY id DESC LIMIT 8",
                (conversation_id,),
            ).fetchall()
            return [dict(row) for row in rows]

    def fail_memory_organizer_run(self, run: dict, error: str, *, status: str = "failed") -> None:
        self.initialize()
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            db.execute(
                "UPDATE memory_organizer_runs SET status=?, finished_at=?, error=? "
                "WHERE id=? AND status='running' AND started_at=?",
                (status, now, error, run["id"], run["started_at"]),
            )

    def finish_memory_organizer_run(self, run: dict, replies: list[dict], actions: list[dict], note_ids=()) -> list[int]:
        self.initialize()
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        changed = set()
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            claim = db.execute(
                "SELECT 1 FROM memory_organizer_runs WHERE id=? AND status='running' AND started_at=?",
                (run["id"], run["started_at"]),
            ).fetchone()
            if claim is None:
                raise LookupError("整理任务已被重新领取")
            for reply in replies:
                current = db.execute(
                    """
                    SELECT c.completed_at FROM completed_interactions c JOIN messages m ON m.id=c.assistant_message_id
                    WHERE m.id=? AND m.reply_status='succeeded' AND NOT EXISTS (
                      SELECT 1 FROM memory_organized_interactions WHERE assistant_message_id=m.id
                    )
                    """,
                    (reply["id"],),
                ).fetchone()
                if current is None or current["completed_at"] != reply["organizer_completed_at"]:
                    raise ValueError("原始回复已变更")
            # A revision can change the content or sources used for exact retries.
            # Check parsed tags against the original records before applying any edits.
            if any(action["action"] in {"supplement", "revise", "merge", "restore"} for action in actions):
                actions = [
                    action for action in actions
                    if action["action"] != "rock_write" or self._find_memory_retry(
                        db, action["content"], action["source_ids"], "experience", action["metadata"],
                    ) is None
                ]
            feels = []
            catchup = run["trigger_kind"] == "catchup_manual"
            for action in actions:
                kind, content, ids = action["action"], action["content"], action["source_ids"]
                if catchup and kind != "rock_write":
                    raise ValueError("历史追赶仅允许新增或关联普通记忆")
                if kind == "rock_write":
                    row, created = self._write_rock_record(db, action, now)
                    if created:
                        changed.add(row["id"])
                        if action['metadata']['memory_type'] == 'feel':
                            feels.append(action)
                    continue
                if kind == "core_write":
                    self._write_core_memory(db, content, action["reason"], ids, **action["core_options"])
                    continue
                if kind in {"create_experience", "create_state"}:
                    row, created = self._create_memory(db, content, ids[0], ids, kind.removeprefix("create_"), now)
                    if created:
                        changed.add(row["id"])
                    continue
                target = db.execute("SELECT * FROM long_term_memories WHERE id=?", (action["memory_id"],)).fetchone()
                if (target is None or target["updated_at"] != action["updated_at"]
                        or bool(target["archived"]) != bool(action.get("archived", False))):
                    raise ValueError("目标记忆已变更")
                if kind == "restore":
                    if not target["archived"]:
                        raise ValueError("只能恢复归档记忆")
                    self._attach_memory_sources(db, target["id"], ids)
                    self._record_memory_revision(db, target, now, "organizer_restore")
                    db.execute("UPDATE long_term_memories SET archived=0, updated_at=? WHERE id=?",
                               (now, target["id"]))
                    changed.add(target["id"])
                    continue
                if target["archived"]:
                    raise ValueError("请先恢复归档记忆")
                if kind == "merge":
                    other = db.execute("SELECT * FROM long_term_memories WHERE id=?", (action["merge_id"],)).fetchone()
                    if (other is None or other["id"] == target["id"] or other["archived"]
                            or other["updated_at"] != action["merge_updated_at"]
                            or other["memory_type"] != target["memory_type"]):
                        raise ValueError("合并来源已变更或无效")
                    # Copy provenance directly, including links whose original messages
                    # may no longer exist. Keep the archived record and all its attributes.
                    db.execute("""INSERT OR IGNORE INTO memory_sources
                                  SELECT ?, message_id, conversation_id, space, occurred_at
                                  FROM memory_sources WHERE memory_id=?""", (target["id"], other["id"]))
                    db.execute("""INSERT OR IGNORE INTO memory_sources
                                  SELECT ?, source_message_id, source_conversation_id, source_space, occurred_at
                                  FROM long_term_memories WHERE id=? AND source_message_id IS NOT NULL
                                    AND source_conversation_id IS NOT NULL AND source_space IS NOT NULL
                                    AND occurred_at IS NOT NULL""", (target["id"], other["id"]))
                    self._attach_memory_sources(db, target["id"], ids)
                    origin = f"organizer_merge:{other['id']}"
                    if content == target["content"]:
                        self._record_memory_revision(db, target, now, origin)
                    else:
                        self._update_memory(db, target, content, now, origin)
                    db.execute("UPDATE long_term_memories SET pinned=?, updated_at=? WHERE id=?",
                               (int(bool(target["pinned"] or other["pinned"])), now, target["id"]))
                    self._record_memory_revision(db, other, now, f"organizer_merged_into:{target['id']}")
                    db.execute("UPDATE long_term_memories SET archived=1, updated_at=? WHERE id=?",
                               (now, other["id"]))
                    changed.update((target["id"], other["id"]))
                    continue
                if kind == "revise":
                    pass
                elif kind == "update_state":
                    if target["kind"] != "state":
                        raise ValueError("只能更新当前状态")
                elif kind == "supplement":
                    content = target["content"] + "\n\n" + content
                    if len(content) > 2000:
                        raise ValueError("补充后记忆超出长度上限")
                else:
                    raise ValueError("不支持的自动记忆操作")
                sources_changed = self._attach_memory_sources(db, target["id"], ids)
                if content != target["content"]:
                    self._update_memory(db, target, content, now, "organizer")
                elif sources_changed:
                    db.execute("UPDATE long_term_memories SET updated_at=? WHERE id=?", (now, target["id"]))
                if content != target["content"] or sources_changed:
                    changed.add(target["id"])
            if not catchup:
                apply_feels(db, feels, datetime.fromisoformat(now), distill=True)
            db.executemany(
                "INSERT INTO memory_organized_interactions VALUES (?, ?)",
                [(reply["id"], run["id"]) for reply in replies],
            )
            db.executemany("INSERT OR IGNORE INTO memory_organized_reading_notes(message_id,run_id) SELECT id,? FROM messages WHERE id=? AND sender_id='reading-note'",
                           [(run["id"], message_id) for message_id in note_ids])
            db.execute(
                "UPDATE memory_organizer_runs SET status='succeeded', finished_at=?, processed_count=?, changed_count=? "
                "WHERE id=?",
                (now, len(replies), len(changed), run["id"]),
            )
        return list(changed)

    def pending_memory_vectors(self, index_key: str, limit: int) -> list[dict]:
        self.initialize()
        with self._database() as db:
            rows = db.execute(
                """
                SELECT m.id, m.content, m.updated_at FROM long_term_memories m
                LEFT JOIN memory_vectors v ON v.memory_id=m.id AND v.index_key=?
                WHERE v.memory_id IS NULL AND (length(m.content)<=? OR m.memory_type NOT IN ('memory','feel','dream','knowledge')) ORDER BY m.updated_at DESC, m.id DESC LIMIT ?
                """,
                (index_key, LONG_MEMORY_LIMIT, limit),
            ).fetchall()
            return [dict(row) for row in rows]

    def pending_memory_segments(self, index_key: str, limit: int) -> list[dict]:
        if limit <= 0:
            return []
        self.initialize()
        batch = []
        with self._database() as db:
            for row in db.execute("""
                SELECT m.id,m.content,m.updated_at FROM long_term_memories m
                WHERE length(m.content)>? AND m.memory_type IN ('memory','feel','dream','knowledge') AND NOT EXISTS (
                    SELECT 1 FROM memory_segment_vectors s WHERE s.memory_id=m.id AND s.index_key=?
                    AND s.memory_version=m.updated_at GROUP BY s.memory_id HAVING count(*)=max(s.part_count)
                ) ORDER BY m.updated_at DESC,m.id DESC
            """, (LONG_MEMORY_LIMIT, segment_key(index_key))):
                indexed = {part[0] for part in db.execute("""
                    SELECT part FROM memory_segment_vectors WHERE memory_id=? AND memory_version=? AND index_key=?
                """, (row["id"], row["updated_at"], segment_key(index_key)))}
                parts = memory_segments(row["content"])
                for part, (start, end) in enumerate(parts):
                    if part in indexed:
                        continue
                    batch.append({"id": row["id"], "updated_at": row["updated_at"], "original": row["content"],
                                  "part": part, "part_count": len(parts), "start": start, "end": end,
                                  "content": segment_text(row["content"], start, end)})
                    if len(batch) == limit:
                        return batch
        return batch

    def save_memory_segment_vectors(self, index_key, entries, generation):
        self.initialize()
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            if generation != self._memory_index_generation(db):
                return
            db.executemany("""
                INSERT INTO memory_segment_vectors(memory_id,part,part_count,start_offset,end_offset,memory_version,index_key,vector)
                SELECT id,?,?,?,?,updated_at,?,? FROM long_term_memories WHERE id=? AND updated_at=? AND content=?
                ON CONFLICT(memory_id,part) DO UPDATE SET part_count=excluded.part_count,start_offset=excluded.start_offset,
                    end_offset=excluded.end_offset,memory_version=excluded.memory_version,index_key=excluded.index_key,vector=excluded.vector
            """, [(row["part"], row["part_count"], row["start"], row["end"], segment_key(index_key), json.dumps(vector),
                    row["id"], row["updated_at"], row["original"]) for row,vector in entries])

    def recent_memory_exchanges(self, space: str, limit: int = 30) -> list[dict]:
        """Return genuine settled chat and co-reading exchanges from the source messages."""
        self.initialize()
        with self._database() as db:
            rows = db.execute("""
                WITH recent AS (
                    SELECT reply.*, COALESCE(c.completed_at, reply.reply_completed_at, reply.created_at) AS settled_at,
                           COALESCE(c.space, CASE WHEN reply.conversation_id LIKE 'reading-%'
                                                 THEN 'reading' ELSE 'chat' END) AS source_space,
                           source.id AS user_id, source.sender_id AS user_sender, source.text AS user_text,
                           source.turn_context AS user_context, source.created_at AS user_created_at
                    FROM messages reply
                    JOIN messages source ON source.id=reply.reply_to_message_id
                                        AND source.conversation_id=reply.conversation_id
                    LEFT JOIN completed_interactions c ON c.assistant_message_id=reply.id
                    WHERE reply.role='assistant' AND reply.reply_status='succeeded' AND source.role='user'
                      AND (source.sender_id='sienna' OR
                           (source.sender_id='co-reading' AND instr(source.turn_context, '【共读真实 Sienna 事件】')>0))
                )
                SELECT recent.*, conversations.title AS conversation_title FROM recent
                LEFT JOIN conversations ON conversations.id=recent.conversation_id
                WHERE ?='all' OR source_space=?
                ORDER BY settled_at DESC, recent.id DESC LIMIT ?
            """, (space, space, limit)).fetchall()
        return [dict(row) for row in rows]

    def later_message_count(self, conversation_id: str, message_id: int) -> int:
        self.initialize()
        with self._database() as db:
            source = db.execute(
                "SELECT 1 FROM messages WHERE conversation_id = ? AND id = ?",
                (conversation_id, message_id),
            ).fetchone()
            if source is None:
                raise LookupError("message not found in conversation")
            row = db.execute(
                "SELECT COUNT(*) AS count FROM messages WHERE conversation_id = ? AND id > ?",
                (conversation_id, message_id),
            ).fetchone()
        return int(row["count"])

    def truncate_conversation_from(
        self,
        conversation_id: str,
        message_id: int,
        expected_later_count: int,
    ) -> int:
        """Replace one user turn by removing it and its tail from this conversation only."""
        from server.context_projection import encode_summary_state, retained_summary_state

        self.initialize()
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            source = db.execute(
                "SELECT 1 FROM messages WHERE conversation_id = ? AND id = ?",
                (conversation_id, message_id),
            ).fetchone()
            if source is None:
                raise LookupError("message not found in conversation")
            row = db.execute(
                "SELECT COUNT(*) AS count FROM messages WHERE conversation_id = ? AND id > ?",
                (conversation_id, message_id),
            ).fetchone()
            later_count = int(row["count"])
            if later_count != expected_later_count:
                raise ValueError("history changed after confirmation")
            summary_raw = db.execute(
                "SELECT context_state FROM conversations WHERE id = ?",
                (conversation_id,),
            ).fetchone()["context_state"]
            preserved_summary = None
            if summary_raw:
                try:
                    state = json.loads(summary_raw)
                except (TypeError, ValueError):
                    state = None
                # Validate against the retained prefix and the first deleted
                # message. Coverage at or beyond that message is invalid.
                retained_prefix = db.execute(
                    "SELECT id, conversation_id, sender_id FROM messages "
                    "WHERE conversation_id = ? AND id <= ? ORDER BY id",
                    (conversation_id, message_id),
                ).fetchall()
                retained = retained_summary_state([dict(row) for row in retained_prefix], state)
                if retained is not None and retained is state:
                    preserved_summary = summary_raw
                elif retained is not None:
                    preserved_summary = encode_summary_state(retained)
            db.execute(
                "DELETE FROM messages WHERE conversation_id = ? AND id >= ?",
                (conversation_id, message_id),
            )
            db.execute(
                """
                UPDATE conversations
                SET codex_thread_id = '', memory_loaded = 0,
                    summary_preview = CASE WHEN context_state IS ? THEN summary_preview ELSE NULL END,
                    context_state = ?
                WHERE id = ?
                """,
                (preserved_summary, preserved_summary, conversation_id),
            )
        return later_count

    def messages_through(
        self,
        conversation_id: str,
        through_id: int,
        limit: int,
    ) -> list[dict[str, object]]:
        self.initialize()
        with self._database() as db:
            rows = db.execute(
                """
                SELECT * FROM (
                  SELECT * FROM messages
                  WHERE conversation_id = ? AND id <= ?
                  ORDER BY id DESC
                  LIMIT ?
                )
                ORDER BY id ASC
                """,
                (conversation_id, through_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def evidence_messages(self, conversation_id: str, message_ids: list[int]) -> list[dict[str, object]]:
        self.initialize()
        if not message_ids:
            return []
        placeholders = ",".join("?" for _ in message_ids)
        with self._database() as db:
            rows = db.execute(
                f"SELECT id, sender_id, agent_id, role, text, created_at, reply_status FROM messages "
                f"WHERE conversation_id = ? AND id IN ({placeholders}) ORDER BY id",
                (conversation_id, *message_ids),
            ).fetchall()
        return [dict(row) for row in rows]

    def messages_between(
        self,
        conversation_id: str,
        start_at: str,
        end_at: str,
        through_id: int,
    ) -> list[dict[str, object]]:
        self.initialize()
        with self._database() as db:
            rows = db.execute(
                """
                SELECT * FROM messages
                WHERE conversation_id = ?
                  AND created_at >= ?
                  AND created_at < ?
                  AND id <= ?
                ORDER BY id ASC
                """,
                (conversation_id, start_at, end_at, through_id),
            ).fetchall()
        return [dict(row) for row in rows]

    def load_projection_inputs(
        self,
        conversation_id: str,
        through_message_id: int | None,
        *, include_following: bool = False,
    ) -> tuple[list[dict[str, object]], dict[str, object] | None]:
        self.initialize()
        with self._database() as db:
            current_id = through_message_id
            if through_message_id is not None:
                current = db.execute(
                    "SELECT role,presentation FROM messages WHERE conversation_id = ? AND id = ?",
                    (conversation_id, through_message_id),
                ).fetchone()
                if current is None:
                    raise LookupError("current message not found in conversation")
                if current["role"] != "user":
                    raise ValueError("current message must be user-authored")
                if '"poke_after"' in current["presentation"]:
                    through_message_id = json.loads(current["presentation"])["poke_after"]
            rows = db.execute(
                """
                SELECT messages.*,
                       xinchao_bridge_deliveries.reason AS bridge_reason,
                       EXISTS (
                           SELECT 1 FROM messages AS reply
                           WHERE reply.reply_to_message_id = messages.id
                             AND reply.conversation_id = messages.conversation_id
                             AND reply.role = 'assistant' AND reply.id > ?
                       ) AS has_later_reply
                FROM messages
                LEFT JOIN xinchao_bridge_deliveries
                  ON xinchao_bridge_deliveries.message_id = messages.id
                WHERE messages.conversation_id = ? AND (? OR messages.id <= ?)
                ORDER BY messages.id ASC
                """,
                (through_message_id, conversation_id, int(include_following or through_message_id is None), through_message_id),
            ).fetchall()
            state_row = db.execute(
                "SELECT context_state FROM conversations WHERE id = ?",
                (conversation_id,),
            ).fetchone()

        state = None
        if state_row and state_row["context_state"]:
            try:
                parsed = json.loads(state_row["context_state"])
                if isinstance(parsed, dict):
                    state = parsed
            except (TypeError, json.JSONDecodeError):
                pass
        return self.project_turns(rows, through=None if include_following else through_message_id, current_id=current_id), state

    def save_context_state(self, conversation_id: str, state: dict[str, object]) -> None:
        self.initialize()
        from server.context_projection import encode_summary_state
        encoded = encode_summary_state(state)
        with self._database() as db:
            cursor = db.execute(
                "UPDATE conversations SET context_state = ?, summary_preview = NULL WHERE id = ?",
                (encoded, conversation_id),
            )
            if cursor.rowcount == 0:
                raise LookupError("conversation not found")

    def save_context_state_if_unchanged(
        self, conversation_id: str, expected_raw: str, state: dict[str, object],
    ) -> bool:
        self.initialize()
        from server.context_projection import encode_summary_state
        encoded = encode_summary_state(state)
        with self._database() as db:
            db.execute("BEGIN IMMEDIATE")
            if state.get("version") == 3:
                from server.context_projection import validated_summary_state
                rows = db.execute(
                    """
                    SELECT id, conversation_id, sender_id, role, text, presentation
                    FROM messages WHERE conversation_id=? ORDER BY id
                    """,
                    (conversation_id,),
                ).fetchall()
                if validated_summary_state(self.project_turns(rows), state) is None:
                    return False
            cursor = db.execute(
                "UPDATE conversations SET context_state = ?, summary_preview = NULL WHERE id = ? AND COALESCE(context_state, '') = ?",
                (encoded, conversation_id, expected_raw),
            )
            return cursor.rowcount == 1

    def load_summary_preview(self, conversation_id: str, expected_raw: str) -> dict | None:
        self.initialize()
        with self._database() as db:
            row = db.execute("SELECT summary_preview FROM conversations WHERE id=? AND COALESCE(context_state, '')=?",
                             (conversation_id, expected_raw)).fetchone()
        try:
            preview = json.loads(row["summary_preview"]) if row and row["summary_preview"] else None
        except (TypeError, ValueError):
            preview = None
        return preview if isinstance(preview, dict) else None

    def save_summary_preview(self, conversation_id: str, expected_raw: str, preview: dict) -> bool:
        self.initialize()
        with self._database() as db:
            return db.execute("UPDATE conversations SET summary_preview=? WHERE id=? AND COALESCE(context_state, '')=?",
                              (json.dumps(preview, ensure_ascii=False, separators=(",", ":")), conversation_id, expected_raw)).rowcount == 1

    def delete_conversation(self, conversation_id: str) -> list[str]:
        self.initialize()
        with self._database() as db:
            removed = db.execute(
                "SELECT attachments FROM messages WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchall()
            # Hook jobs have no fabricated user-message foreign key. Their
            # conversation owns the result until it is attached to a message.
            from server.visual_works import stored_attachments
            removed_job_urls = {item["url"] for job in db.execute(
                "SELECT result FROM visual_jobs WHERE conversation=? AND purpose IN ('hook','appointment')", (conversation_id,))
                for item in stored_attachments(job["result"]) if isinstance(item.get("url"), str)}
            db.execute("DELETE FROM visual_jobs WHERE conversation=? AND purpose IN ('hook','appointment')", (conversation_id,))
            db.execute("DELETE FROM messages WHERE conversation_id = ?", (conversation_id,))
            db.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
            db.execute("UPDATE codex_chat_threads SET checkpoint=NULL WHERE conversation_id=?", (conversation_id,))
            try:
                db.execute(
                    "DELETE FROM memory_injection_events WHERE conversation_id = ?",
                    (conversation_id,),
                )
                db.execute(
                    """
                    DELETE FROM memory_snapshots
                    WHERE NOT EXISTS (
                      SELECT 1 FROM memory_injection_items
                      WHERE original_snapshot_hash = memory_snapshots.snapshot_hash
                         OR injected_snapshot_hash = memory_snapshots.snapshot_hash
                    )
                    """
                )
            except sqlite3.Error:
                _LOG.warning("Memory observability cleanup failed", exc_info=True)
            retained = db.execute(
                "SELECT attachments FROM messages WHERE attachments != '[]'"
            ).fetchall()
        removed_urls = self._attachment_urls(removed) | removed_job_urls
        return sorted(removed_urls - self._attachment_urls(retained))

    @staticmethod
    def _attachment_urls(rows: list[sqlite3.Row]) -> set[str]:
        urls: set[str] = set()
        for row in rows:
            try:
                attachments = json.loads(row["attachments"] or "[]")
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(attachments, list):
                urls.update(
                    item["url"]
                    for item in attachments
                    if isinstance(item, dict) and isinstance(item.get("url"), str)
                )
        return urls
