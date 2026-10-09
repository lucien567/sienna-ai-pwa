"""SQLite ownership for the one-to-one home chat.

The small repository follows AionsHome's FastAPI + SQLite conversation pattern
without importing its unrelated feature tables.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator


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
                      created_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS messages_conversation_id_id
                      ON messages (conversation_id, id);
                    CREATE TABLE IF NOT EXISTS conversations (
                      id TEXT PRIMARY KEY,
                      codex_thread_id TEXT NOT NULL,
                      memory_loaded INTEGER NOT NULL DEFAULT 0,
                      agent_id TEXT NOT NULL DEFAULT 'codex',
                      provider_id TEXT NOT NULL DEFAULT 'codex',
                      title TEXT,
                      context_state TEXT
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
                    """
                )
                self._add_missing_columns(db)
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

    def claim_memory_write_task(self, task_key: str, retry: bool = False) -> bool:
        self.initialize()
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        allowed = ("failed", "awaiting_consent") if retry else ("staged",)
        placeholders = ",".join("?" for _ in allowed)
        with self._database() as db:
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

    @staticmethod
    def _add_missing_columns(db: sqlite3.Connection) -> None:
        message_columns = {row[1] for row in db.execute("PRAGMA table_info(messages)")}
        conversation_columns = {row[1] for row in db.execute("PRAGMA table_info(conversations)")}
        for name, definition in {
            "attachments": "TEXT NOT NULL DEFAULT '[]'",
            "agent_id": "TEXT NOT NULL DEFAULT 'codex'",
        }.items():
            if name not in message_columns:
                db.execute(f"ALTER TABLE messages ADD COLUMN {name} {definition}")
        for name, definition in {
            "memory_loaded": "INTEGER NOT NULL DEFAULT 0",
            "agent_id": "TEXT NOT NULL DEFAULT 'codex'",
            "provider_id": "TEXT NOT NULL DEFAULT 'codex'",
            "title": "TEXT",
            "context_state": "TEXT",
        }.items():
            if name not in conversation_columns:
                db.execute(f"ALTER TABLE conversations ADD COLUMN {name} {definition}")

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
                SELECT codex_thread_id, memory_loaded, agent_id, provider_id, title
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
    ) -> dict[str, object]:
        self.initialize()
        created_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with self._database() as db:
            cursor = db.execute(
                """
                INSERT INTO messages
                  (conversation_id, sender_id, agent_id, role, text, attachments, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    conversation_id,
                    sender_id,
                    agent_id,
                    role,
                    text,
                    json.dumps(attachments, ensure_ascii=False),
                    created_at,
                ),
            )
            row = db.execute("SELECT * FROM messages WHERE id = ?", (cursor.lastrowid,)).fetchone()
        return dict(row)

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

    def history_before(
        self,
        conversation_id: str,
        before_id: int,
        limit: int,
    ) -> list[dict[str, object]]:
        self.initialize()
        with self._database() as db:
            rows = db.execute(
                """
                SELECT * FROM messages
                WHERE conversation_id = ? AND id < ?
                ORDER BY id ASC
                LIMIT ?
                """,
                (conversation_id, before_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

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
                SELECT * FROM messages
                WHERE conversation_id = ? AND id <= ?
                ORDER BY id ASC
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
