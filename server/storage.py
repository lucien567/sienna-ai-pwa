"""SQLite ownership for the one-to-one home chat.

The small repository follows AionsHome's FastAPI + SQLite conversation pattern
without importing its unrelated feature tables.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator


_LOG = logging.getLogger(__name__)


class ChatStorage:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._initialized = False
        self._init_lock = threading.Lock()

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
                      turn_context TEXT NOT NULL DEFAULT '',
                      presentation TEXT NOT NULL DEFAULT '{}',
                      created_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS messages_conversation_id_id
                      ON messages (conversation_id, id);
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
                      context_state TEXT
                    );
                    CREATE TABLE IF NOT EXISTS app_preferences (
                      key TEXT PRIMARY KEY,
                      value TEXT NOT NULL
                    );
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
                    """
                )
                now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
                db.execute(
                    "INSERT OR IGNORE INTO memory_observability_meta (key, value) VALUES ('started_at', ?)",
                    (now,),
                )
                self._add_missing_columns(db)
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
            self._initialized = True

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

    def reserve_memory_write_jobs(
        self,
        conversation_id: str,
        mode: str,
        policy_version: str,
        jobs: list[dict[str, object]],
    ) -> list[str]:
        self.initialize()
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        reserved: list[str] = []
        with self._database() as db:
            for job in jobs:
                key = str(job["idempotency_key"])
                cursor = db.execute(
                    """
                    INSERT OR IGNORE INTO memory_write_jobs
                      (conversation_id, mode, action, source_message_ids, policy_version,
                       idempotency_key, status, plan_json, created_at, updated_at)
                    VALUES (?, ?, 'remember', ?, ?, ?, 'writing', ?, ?, ?)
                    """,
                    (
                        conversation_id,
                        mode,
                        json.dumps(job["source_message_ids"]),
                        policy_version,
                        key,
                        json.dumps(job["plan"], ensure_ascii=False),
                        now,
                        now,
                    ),
                )
                if cursor.rowcount:
                    reserved.append(key)
        return reserved

    def create_memory_write_task(
        self,
        task_key: str,
        conversation_id: str,
        user_message_id: int,
        assistant_message_id: int,
        mode: str,
        policy_version: str,
        writer_route: dict[str, object],
    ) -> bool:
        self.initialize()
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            cursor = db.execute(
                """
                INSERT OR IGNORE INTO memory_write_tasks
                  (task_key, conversation_id, user_message_id, assistant_message_id,
                   mode, policy_version, writer_route, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'staged', ?, ?)
                """,
                (
                    task_key,
                    conversation_id,
                    user_message_id,
                    assistant_message_id,
                    mode,
                    policy_version,
                    json.dumps(writer_route, ensure_ascii=False),
                    now,
                    now,
                ),
            )
        return bool(cursor.rowcount)

    def claim_memory_write_task(
        self,
        task_key: str,
        retry: bool = False,
        confirmation: bool = False,
        policy_version: str = "",
    ) -> bool:
        self.initialize()
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            if confirmation:
                cursor = db.execute(
                    """
                    UPDATE memory_write_tasks
                    SET status = 'running', outcome = NULL, mode = 'explicit',
                        attempt_count = attempt_count + 1,
                        policy_version = CASE WHEN ? <> '' THEN ? ELSE policy_version END,
                        last_error = NULL, updated_at = ?
                    WHERE task_key = ? AND status = 'completed'
                      AND outcome = 'needs_confirmation'
                    """,
                    (policy_version, policy_version, now, task_key),
                )
            else:
                allowed = ("failed", "awaiting_consent") if retry else ("staged",)
                placeholders = ",".join("?" for _ in allowed)
                cursor = db.execute(
                    f"""
                    UPDATE memory_write_tasks
                    SET status = 'running', attempt_count = attempt_count + 1,
                        last_error = NULL, updated_at = ?
                    WHERE task_key = ? AND status IN ({placeholders})
                    """,
                    (now, task_key, *allowed),
                )
        return bool(cursor.rowcount)

    def finish_memory_write_task(
        self,
        task_key: str,
        status: str,
        outcome: str = "",
        plan: dict[str, object] | None = None,
        job_keys: list[str] | None = None,
        error: str = "",
    ) -> None:
        self.initialize()
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            db.execute(
                """
                UPDATE memory_write_tasks
                SET status = ?, outcome = ?, plan_json = COALESCE(?, plan_json),
                    job_keys = COALESCE(?, job_keys), last_error = ?, updated_at = ?
                WHERE task_key = ?
                """,
                (
                    status,
                    outcome or None,
                    json.dumps(plan, ensure_ascii=False) if plan is not None else None,
                    json.dumps(job_keys) if job_keys is not None else None,
                    error[:2_000] or None,
                    now,
                    task_key,
                ),
            )

    def get_memory_write_task(self, task_key: str) -> dict[str, object] | None:
        self.initialize()
        with self._database() as db:
            row = db.execute(
                "SELECT * FROM memory_write_tasks WHERE task_key = ?",
                (task_key,),
            ).fetchone()
        return dict(row) if row else None

    def autonomous_review_floor(self, conversation_id: str, user_message_id: int) -> int:
        """Only completed autonomous decisions close an evidence review window."""
        self.initialize()
        with self._database() as db:
            reviewed = db.execute(
                """
                SELECT MAX(assistant_message_id) FROM memory_write_tasks
                WHERE conversation_id = ? AND mode = 'autonomous'
                  AND user_message_id < ? AND status = 'completed'
                  AND outcome IN ('written', 'skipped')
                """,
                (conversation_id, user_message_id),
            ).fetchone()[0]
        return int(reviewed) if reviewed is not None else 0

    def retryable_memory_write_tasks(self) -> list[dict[str, object]]:
        self.initialize()
        with self._database() as db:
            rows = db.execute(
                """
                SELECT * FROM memory_write_tasks
                WHERE status IN ('failed', 'awaiting_consent')
                ORDER BY created_at
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def cancel_memory_write_tasks_before(
        self,
        conversation_id: str,
        message_id: int,
    ) -> None:
        self.initialize()
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            db.execute(
                """
                UPDATE memory_write_tasks
                SET status = 'cancelled', outcome = 'suppressed', updated_at = ?
                WHERE conversation_id = ? AND user_message_id < ?
                  AND status IN ('staged', 'failed', 'awaiting_consent')
                """,
                (now, conversation_id, message_id),
            )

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

    def finish_memory_write_jobs(
        self,
        idempotency_keys: list[str],
        status: str,
        ob_tool: str = "",
        receipt: dict[str, object] | None = None,
        error: str = "",
    ) -> None:
        if not idempotency_keys:
            return
        self.initialize()
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        placeholders = ",".join("?" for _ in idempotency_keys)
        with self._database() as db:
            db.execute(
                f"""
                UPDATE memory_write_jobs
                SET status = ?, ob_tool = ?, ob_receipt = ?, last_error = ?,
                    plan_json = CASE WHEN ? = 'written' THEN NULL ELSE plan_json END,
                    updated_at = ?
                WHERE idempotency_key IN ({placeholders})
                """,
                (
                    status,
                    ob_tool or None,
                    json.dumps(receipt, ensure_ascii=False) if receipt is not None else None,
                    error[:2_000] or None,
                    status,
                    now,
                    *idempotency_keys,
                ),
            )

    def get_memory_write_job(self, idempotency_key: str) -> dict[str, object] | None:
        self.initialize()
        with self._database() as db:
            row = db.execute(
                "SELECT * FROM memory_write_jobs WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        return dict(row) if row else None

    def begin_memory_write_attempt(self, task_key: str) -> int:
        self.initialize()
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            task = db.execute(
                "SELECT attempt_count, writer_route FROM memory_write_tasks WHERE task_key = ?",
                (task_key,),
            ).fetchone()
            if task is None:
                raise LookupError("memory write task not found")
            attempt_number = int(task["attempt_count"])
            db.execute(
                """
                INSERT OR IGNORE INTO memory_write_attempts
                  (task_key, attempt_number, writer_route, status, started_at)
                VALUES (?, ?, ?, 'running', ?)
                """,
                (task_key, attempt_number, task["writer_route"], now),
            )
        return attempt_number

    def update_memory_write_attempt(
        self,
        task_key: str,
        attempt_number: int,
        status: str,
        *,
        decision: str = "",
        reason: str = "",
        evidence_message_ids: list[int] | None = None,
        plan: dict[str, object] | None = None,
        ob_tool: str = "",
        receipt: dict[str, object] | None = None,
        error: str = "",
        completed: bool = False,
    ) -> None:
        self.initialize()
        completed_at = (
            datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            if completed else None
        )
        with self._database() as db:
            db.execute(
                """
                UPDATE memory_write_attempts
                SET status = ?, decision = COALESCE(?, decision),
                    reason = COALESCE(?, reason),
                    evidence_message_ids = COALESCE(?, evidence_message_ids),
                    plan_json = COALESCE(?, plan_json), ob_tool = COALESCE(?, ob_tool),
                    ob_receipt = COALESCE(?, ob_receipt), last_error = COALESCE(?, last_error),
                    completed_at = COALESCE(?, completed_at)
                WHERE task_key = ? AND attempt_number = ?
                """,
                (
                    status,
                    decision or None,
                    reason[:2_000] or None,
                    json.dumps(evidence_message_ids) if evidence_message_ids is not None else None,
                    json.dumps(plan, ensure_ascii=False) if plan is not None else None,
                    ob_tool or None,
                    json.dumps(receipt, ensure_ascii=False) if receipt is not None else None,
                    error[:2_000] or None,
                    completed_at,
                    task_key,
                    attempt_number,
                ),
            )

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
                   original_snapshot_hash, injected_snapshot_hash, was_truncated, last_error)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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

    def save_memory_injection_settlement(
        self,
        event_id: int,
        result: dict[str, object],
    ) -> None:
        self.initialize()
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        payload = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
        with self._database() as db:
            db.execute(
                """
                UPDATE memory_injection_events
                SET xinchao_settlement_json = ?, xinchao_settled_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (payload, now, now, event_id),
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
                      WHEN ? = 'succeeded' AND memory_delivery_mode = 'explicit_blocks'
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

    def messages_in_id_range(
        self,
        conversation_id: str,
        start_message_id: int,
        end_message_id: int,
    ) -> list[dict[str, object]]:
        self.initialize()
        with self._database() as db:
            rows = db.execute(
                """
                SELECT * FROM messages
                WHERE conversation_id = ? AND id BETWEEN ? AND ?
                ORDER BY id
                """,
                (conversation_id, start_message_id, end_message_id),
            ).fetchall()
        return [dict(row) for row in rows]

    def search_messages_through(
        self,
        conversation_id: str,
        through_message_id: int,
        query: str,
        limit: int = 20,
    ) -> list[dict[str, object]]:
        self.initialize()
        escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        with self._database() as db:
            rows = db.execute(
                """
                SELECT * FROM messages
                WHERE conversation_id = ? AND id <= ?
                  AND text LIKE ? ESCAPE '\\'
                ORDER BY id DESC LIMIT ?
                """,
                (conversation_id, through_message_id, f"%{escaped}%", limit),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def message_bounds_through(
        self,
        conversation_id: str,
        through_message_id: int,
    ) -> dict[str, int | None]:
        self.initialize()
        with self._database() as db:
            row = db.execute(
                """
                SELECT MIN(id) AS first_id, MAX(id) AS last_id, COUNT(*) AS count
                FROM messages WHERE conversation_id = ? AND id <= ?
                """,
                (conversation_id, through_message_id),
            ).fetchone()
        return {
            "first_id": int(row["first_id"]) if row["first_id"] is not None else None,
            "last_id": int(row["last_id"]) if row["last_id"] is not None else None,
            "count": int(row["count"]),
        }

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
          )
          SELECT * FROM records WHERE 1 = 1 {cursor}
          ORDER BY created_at DESC, record_id DESC LIMIT ?
        """
        with self._database() as db:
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
        added_reply_status = "reply_status" not in message_columns
        for name, definition in {
            "attachments": "TEXT NOT NULL DEFAULT '[]'",
            "agent_id": "TEXT NOT NULL DEFAULT 'codex'",
            "reply_to_message_id": "INTEGER",
            "reply_status": "TEXT NOT NULL DEFAULT 'succeeded'",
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

    def list_conversations(self) -> list[dict[str, object]]:
        self.initialize()
        with self._database() as db:
            rows = db.execute(
                """
                SELECT
                  conversations.id,
                  conversations.agent_id,
                  conversations.provider_id,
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
                SELECT codex_thread_id, memory_loaded, agent_id, provider_id, title, context_state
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
    ) -> dict[str, object]:
        self.initialize()
        created_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with self._database() as db:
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

    def reserve_xinchao_bridge_delivery(
        self,
        delivery_id: str,
        reason: str,
        conversation_id: str,
        agent_id: str,
        text: str,
        sender_id: str,
        presentation: dict[str, object] | None = None,
    ) -> tuple[dict[str, object], bool, str]:
        """Atomically persist one upstream bridge delivery and its inbound turn."""
        self.initialize()
        created_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            existing = db.execute(
                """
                SELECT delivery_id, reason, conversation_id, message_id, status
                FROM xinchao_bridge_deliveries
                WHERE delivery_id = ?
                """,
                (delivery_id,),
            ).fetchone()
            if existing is not None:
                message = db.execute(
                    "SELECT * FROM messages WHERE id = ?",
                    (int(existing["message_id"]),),
                ).fetchone()
                if message is None:
                    raise RuntimeError("bridge delivery message is missing")
                return dict(message), True, str(existing["status"])

            cursor = db.execute(
                """
                INSERT INTO messages
                  (conversation_id, sender_id, agent_id, role, text, attachments,
                   reply_to_message_id, reply_status, turn_context, presentation, created_at)
                VALUES (?, ?, ?, 'user', ?, '[]', NULL, 'succeeded', '', ?, ?)
                """,
                (
                    conversation_id,
                    sender_id,
                    agent_id,
                    text,
                    json.dumps(presentation or {}, ensure_ascii=False),
                    created_at,
                ),
            )
            message_id = int(cursor.lastrowid)
            db.execute(
                """
                INSERT INTO xinchao_bridge_deliveries
                  (delivery_id, reason, conversation_id, message_id, status, created_at)
                VALUES (?, ?, ?, ?, 'stored', ?)
                """,
                (delivery_id, reason, conversation_id, message_id, created_at),
            )
            message = db.execute(
                "SELECT * FROM messages WHERE id = ?",
                (message_id,),
            ).fetchone()
        if message is None:
            raise RuntimeError("bridge delivery message was not persisted")
        return dict(message), False, "stored"

    def accept_xinchao_bridge_delivery(self, delivery_id: str) -> None:
        self.initialize()
        accepted_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            db.execute(
                """
                UPDATE xinchao_bridge_deliveries
                SET status = 'accepted', accepted_at = COALESCE(accepted_at, ?)
                WHERE delivery_id = ?
                """,
                (accepted_at, delivery_id),
            )

    def xinchao_bridge_delivery(self, delivery_id: str) -> dict[str, object] | None:
        self.initialize()
        with self._database() as db:
            row = db.execute(
                "SELECT * FROM xinchao_bridge_deliveries WHERE delivery_id = ?",
                (delivery_id,),
            ).fetchone()
        return dict(row) if row else None

    def update_reply(
        self,
        message_id: int,
        text: str,
        reply_status: str,
        reply_to_message_id: int | None = None,
        presentation: dict[str, object] | None = None,
    ) -> dict[str, object]:
        self.initialize()
        with self._database() as db:
            cursor = db.execute(
                """
                UPDATE messages
                SET text = ?, reply_status = ?,
                    reply_to_message_id = COALESCE(?, reply_to_message_id),
                    presentation = ?
                WHERE id = ? AND role = 'assistant'
                """,
                (
                    text, reply_status, reply_to_message_id,
                    json.dumps(presentation or {}, ensure_ascii=False), message_id,
                ),
            )
            if cursor.rowcount == 0:
                raise LookupError("assistant message not found")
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
                SELECT * FROM messages
                WHERE conversation_id = ? AND id > ?
                ORDER BY id ASC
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
                  SELECT * FROM messages
                  WHERE conversation_id = ? {bound}
                  ORDER BY id DESC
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

    def cross_space_bridge(
        self,
        conversation_id: str,
        current_message_id: int,
        limit: int = 8,
    ) -> list[dict[str, object]]:
        """Messages created in the other room since this room was last active."""
        self.initialize()
        reading = conversation_id.startswith("reading-")
        other = "conversation_id NOT LIKE 'reading-%'" if reading else "conversation_id LIKE 'reading-%'"
        with self._database() as db:
            prior = db.execute(
                "SELECT COALESCE(MAX(id), 0) AS id FROM messages "
                "WHERE conversation_id=? AND id < ?",
                (conversation_id, current_message_id),
            ).fetchone()
            rows = db.execute(
                f"""
                SELECT * FROM (
                  SELECT * FROM messages
                  WHERE {other} AND id > ? AND id < ?
                  ORDER BY id DESC LIMIT ?
                ) ORDER BY id ASC
                """,
                (int(prior["id"]), current_message_id, max(1, min(limit, 20))),
            ).fetchall()
        return [dict(row) for row in rows]

    def cross_space_messages(
        self,
        conversation_id: str,
        current_message_id: int,
        limit: int = 400,
    ) -> list[dict[str, object]]:
        """A bounded candidate set for query-driven recall from the other room."""
        self.initialize()
        reading = conversation_id.startswith("reading-")
        other = "conversation_id NOT LIKE 'reading-%'" if reading else "conversation_id LIKE 'reading-%'"
        with self._database() as db:
            rows = db.execute(
                f"SELECT * FROM messages WHERE {other} AND id < ? ORDER BY id DESC LIMIT ?",
                (current_message_id, max(1, min(limit, 500))),
            ).fetchall()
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
            later_count = int(row["count"])
            if later_count != expected_later_count:
                raise ValueError("history changed after confirmation")
            db.execute(
                "DELETE FROM messages WHERE conversation_id = ? AND id >= ?",
                (conversation_id, message_id),
            )
            db.execute(
                """
                UPDATE conversations
                SET codex_thread_id = '', memory_loaded = 0, context_state = NULL
                WHERE id = ?
                """,
                (conversation_id,),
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
        through_message_id: int,
    ) -> tuple[list[dict[str, object]], dict[str, object] | None]:
        self.initialize()
        with self._database() as db:
            current = db.execute(
                "SELECT role FROM messages WHERE conversation_id = ? AND id = ?",
                (conversation_id, through_message_id),
            ).fetchone()
            if current is None:
                raise LookupError("current message not found in conversation")
            if current["role"] != "user":
                raise ValueError("current message must be user-authored")
            rows = db.execute(
                """
                SELECT messages.*,
                       xinchao_bridge_deliveries.reason AS bridge_reason
                FROM messages
                LEFT JOIN xinchao_bridge_deliveries
                  ON xinchao_bridge_deliveries.message_id = messages.id
                WHERE messages.conversation_id = ? AND messages.id <= ?
                ORDER BY messages.id ASC
                """,
                (conversation_id, through_message_id),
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
        return [dict(row) for row in rows], state

    def save_context_state(self, conversation_id: str, state: dict[str, object]) -> None:
        self.initialize()
        encoded = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
        with self._database() as db:
            cursor = db.execute(
                "UPDATE conversations SET context_state = ? WHERE id = ?",
                (encoded, conversation_id),
            )
            if cursor.rowcount == 0:
                raise LookupError("conversation not found")

    def delete_conversation(self, conversation_id: str) -> list[str]:
        self.initialize()
        with self._database() as db:
            removed = db.execute(
                "SELECT attachments FROM messages WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchall()
            db.execute("DELETE FROM messages WHERE conversation_id = ?", (conversation_id,))
            db.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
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
        removed_urls = self._attachment_urls(removed)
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
