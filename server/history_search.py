"""Derived SQLite search indexes for original dialogue and reading evidence."""

import json
import re
import sqlite3

from server.reply_headers import dialogue_text


READING_POSITION = re.compile(r"已读进度：(\d+)/")
SIENNA_MARKER = "\n【Sienna 的话】\n"

EXCHANGES = """
    SELECT reply.*, completed.space AS recorded_space,
           max(COALESCE(completed.completed_at, reply.created_at),
               COALESCE(reply.reply_completed_at, reply.created_at)) AS completed_at,
           source.id AS request_id, source.sender_id AS request_sender,
           source.text AS request_text, source.turn_context AS request_context,
           source.created_at AS request_created_at
    FROM messages reply
    JOIN messages source ON source.id=reply.reply_to_message_id
                        AND source.conversation_id=reply.conversation_id
    LEFT JOIN completed_interactions completed ON completed.assistant_message_id=reply.id
    WHERE reply.role='assistant' AND reply.reply_status='succeeded' AND source.role='user'
      AND (source.sender_id='sienna' OR completed.assistant_message_id IS NOT NULL)
"""


def reading_action(text):
    raw = text.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE)
    try:
        action = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return action if isinstance(action, dict) and action.get("action") in {"skip", "chat", "annotate", "reply"} else None


def visible_text(row):
    if row.get("sender_id") == "co-reading":
        return str(row.get("turn_context") or "").partition("【共读真实 Sienna 事件】")[2].strip()
    text = dialogue_text(row).strip()
    if str(row.get("conversation_id") or "").startswith("reading-"):
        if row.get("role") == "user":
            if SIENNA_MARKER in text:
                return text.split(SIENNA_MARKER, 1)[1].strip()
            if text.startswith("书名：") and "【已读原文开始】" in text:
                return ""
        if action := reading_action(text):
            return "" if action["action"] == "skip" else str(action.get("text") or "").strip()
    return text


def exchange(row):
    reply = dict(row)
    reply["source_message"] = {
        "id": reply.pop("request_id"), "sender_id": reply.pop("request_sender"),
        "text": reply.pop("request_text"), "turn_context": reply.pop("request_context"),
        "created_at": reply.pop("request_created_at"), "conversation_id": reply["conversation_id"],
        "role": "user",
    }
    return reply


def _fts_checkpoint(db, table, fields, index, alias, column):
    state = "recall_fts_backfill"
    if db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (state,)).fetchone():
        checkpoint = db.execute(f"SELECT last_id FROM {state} WHERE name=?", (index,)).fetchone()
        if checkpoint is not None and checkpoint[0] is None:
            return None

    db.execute("BEGIN IMMEDIATE")
    db.execute(f"CREATE TABLE IF NOT EXISTS {state} (name TEXT PRIMARY KEY, last_id INTEGER)")
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (index,)).fetchone():
        db.execute(f"CREATE VIRTUAL TABLE {index} USING fts5(content, tokenize='trigram')")
        new_content = " || char(10) || ".join(f"COALESCE(new.{field},'')" for field in fields)
        for event, operation in (
            ("INSERT", f"INSERT INTO {index}(rowid,content) VALUES(new.rowid,{new_content});"),
            ("DELETE", f"DELETE FROM {index} WHERE rowid=old.rowid;"),
            ("UPDATE OF " + ",".join(fields),
             f"DELETE FROM {index} WHERE rowid=old.rowid;"
             f"INSERT INTO {index}(rowid,content) VALUES(new.rowid,{new_content});"),
        ):
            db.execute(
                f"CREATE TRIGGER {index}_{event.split()[0]} AFTER {event} ON {table} BEGIN {operation} END",
            )
        db.execute(f"INSERT INTO {state} VALUES (?,0)", (index,))
    row = db.execute(f"SELECT last_id FROM {state} WHERE name=?", (index,)).fetchone()
    last = row[0] if row else None
    if last is not None:
        upcoming = db.execute(
            f"SELECT rowid FROM {table} WHERE rowid>? ORDER BY rowid LIMIT 257", (last,),
        ).fetchall()
        if upcoming:
            db.execute(
                f"INSERT OR REPLACE INTO {index}(rowid,content) SELECT {alias}.rowid,{column} "
                f"FROM {table} {alias} WHERE {alias}.rowid>? AND {alias}.rowid<=?",
                (last, upcoming[min(len(upcoming), 256) - 1][0]),
            )
        last = upcoming[255][0] if len(upcoming) > 256 else None
        db.execute(f"UPDATE {state} SET last_id=? WHERE name=?", (last, index))
    db.commit()
    return last


def fts_filter(db, table, fields, alias, terms, *, read_only=False):
    """Search indexed records and scan short terms or records awaiting backfill."""
    if not terms:
        return "0", []
    index = table + "_recall_fts"
    column = " || char(10) || ".join(f"COALESCE({alias}.{field},'')" for field in fields)
    terms = list(dict.fromkeys(terms))
    phrases = [] if read_only else [term for term in terms if len(term) >= 3]
    conditions = []
    if phrases:
        try:
            last = _fts_checkpoint(db, table, fields, index, alias, column)
            match = " OR ".join('"' + term.replace('"', '""') + '"' for term in phrases)
            conditions.append((f"{alias}.rowid IN (SELECT rowid FROM {index} WHERE {index} MATCH ?)", [match]))
            if last is not None:
                pending = " OR ".join(f"instr(lower({column}),?)>0" for _ in phrases)
                conditions.append((f"({alias}.rowid>? AND ({pending}))", [last, *phrases]))
        except sqlite3.OperationalError:
            if db.in_transaction:
                db.rollback()
            phrases = []
    conditions.extend((f"instr(lower({column}),?)>0", [term]) for term in terms if term not in phrases)
    return "(" + " OR ".join(sql for sql, _ in conditions) + ")", [value for _, values in conditions for value in values]


def exchange_position(reply):
    source = reply["source_message"]
    match = READING_POSITION.search(str(source.get("turn_context") or "")) or READING_POSITION.search(source["text"])
    return int(match[1]) if match else None


def install_vectors(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS history_segments (
          id INTEGER PRIMARY KEY, conversation_id TEXT NOT NULL, content TEXT NOT NULL,
          reply_ids TEXT NOT NULL, last_message_id INTEGER NOT NULL,
          completed_at TEXT NOT NULL, reading_position INTEGER NOT NULL, annotation_id TEXT
        );
        CREATE INDEX IF NOT EXISTS history_segments_conversation ON history_segments(conversation_id);
        CREATE INDEX IF NOT EXISTS history_segments_annotation ON history_segments(annotation_id);
        CREATE TABLE IF NOT EXISTS history_vectors (
          segment_id INTEGER PRIMARY KEY REFERENCES history_segments(id) ON DELETE CASCADE,
          index_key TEXT NOT NULL, vector TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS history_index_dirty (
          conversation_id TEXT PRIMARY KEY, first_reply_id INTEGER NOT NULL
        );
    """)
    for event in ("INSERT", "UPDATE", "DELETE"):
        def create_trigger(table, operation, select, condition=""):
            db.execute(f"""
                CREATE TRIGGER IF NOT EXISTS history_dirty_{table}_{event.lower()}
                AFTER {operation} ON {table} {condition} BEGIN
                  INSERT INTO history_index_dirty {select}
                  ON CONFLICT(conversation_id) DO UPDATE
                  SET first_reply_id=min(first_reply_id,excluded.first_reply_id);
                END
            """)
        if event == "INSERT":
            create_trigger("messages", event, "SELECT new.conversation_id,new.id",
                           "WHEN new.role='assistant' AND new.reply_status='succeeded'")
        else:
            operation = (event if event == "DELETE" else
                         "UPDATE OF text, sender_id, role, reply_status, reply_completed_at, reply_to_message_id, turn_context, created_at, conversation_id")
            affected = "SELECT old.conversation_id,old.id WHERE old.role='assistant'"
            if event == "UPDATE":
                affected += " UNION SELECT new.conversation_id,new.id WHERE new.role='assistant'"
            affected += " UNION SELECT conversation_id,id FROM messages WHERE reply_to_message_id=old.id"
            create_trigger("messages", operation, affected)
        row = "old" if event == "DELETE" else "new"
        create_trigger("completed_interactions", event,
                       f"SELECT conversation_id,id FROM messages WHERE id={row}.assistant_message_id")
    if not db.execute("SELECT 1 FROM app_preferences WHERE key='history_index_initialized'").fetchone():
        db.execute("INSERT OR IGNORE INTO history_index_dirty SELECT DISTINCT conversation_id,0 FROM messages")
        db.execute("INSERT OR IGNORE INTO app_preferences VALUES ('history_index_initialized','1')")



def segments(replies):
    group = []
    size = 0
    for reply in replies:
        source = reply["source_message"]
        reading = reply["conversation_id"].startswith("reading-")
        text = visible_text(reply)
        action = reading_action(reply["text"]) if reading else None
        if not text or text == "[SKIP]" or (action and action["action"] in {"annotate", "reply"}):
            continue
        request = visible_text(source) if source["sender_id"] in {"sienna", "co-reading"} else ""
        turn = "\n".join(filter(None, (request[-700:], text[-900:])))
        if group and (len(group) == 4 or size + len(turn) > 3200):
            yield segment(group)
            group, size = [], 0
        group.append((reply, turn))
        size += len(turn) + 1
    if group:
        yield segment(group)


def segment(group):
    first = group[0][0]
    return (
        first["id"], first["conversation_id"], "\n".join(text for _, text in group),
        json.dumps([row["id"] for row, _ in group]),
        max(max(row["id"], row["source_message"]["id"]) for row, _ in group),
        max(row["completed_at"] for row, _ in group),
        max(exchange_position(row) or 0 for row, _ in group), None,
    )


def install_reading_vectors(db):
    ready = db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='history_dirty_reading_annotations_insert'",
    ).fetchone()
    db.execute("""CREATE TABLE IF NOT EXISTS history_index_dirty (
        conversation_id TEXT PRIMARY KEY, first_reply_id INTEGER NOT NULL
    )""")
    for table, column in (("reading_annotations", "id"), ("reading_annotation_replies", "annotation_id")):
        for event in ("insert", "update", "delete"):
            row = "old" if event == "delete" else "new"
            select = f"SELECT 'annotation:' || {row}.{column},0"
            if event == "update":
                select += f" UNION SELECT 'annotation:' || old.{column},0"
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS history_dirty_{table}_{event}
                AFTER {event} ON {table} BEGIN INSERT OR IGNORE INTO history_index_dirty {select}; END""")
    if not ready:
        db.execute("INSERT OR IGNORE INTO history_index_dirty SELECT 'annotation:' || id,0 FROM reading_annotations")


def annotation_segments(db, annotation_id):
    note = db.execute("""
        SELECT rowid,id,book_id,end_offset,quote,note,updated_at,source_message_id
        FROM reading_annotations WHERE id=?
    """, (annotation_id,)).fetchone()
    if note is None:
        return
    items = [(-2 * note["rowid"], "annotation:" + note["id"], note["updated_at"],
              (note["quote"] + "\n" + note["note"])[:1200], note["source_message_id"] or 0)]
    items.extend((-2 * row["rowid"] - 1, "annotation_reply:" + row["id"], row["created_at"],
                  row["text"][:1200], row["source_message_id"] or 0)
                 for row in db.execute("""
                     SELECT rowid,id,created_at,text,source_message_id FROM reading_annotation_replies
                     WHERE annotation_id=? ORDER BY created_at,rowid
                 """, (annotation_id,)))
    group = []
    size = 0
    for item in items:
        if group and (len(group) == 4 or size + len(item[3]) > 3200):
            yield annotation_segment(note, group)
            group, size = [], 0
        group.append(item)
        size += len(item[3]) + 1
    if group:
        yield annotation_segment(note, group)


def annotation_segment(note, group):
    return (
        group[0][0], "reading-" + note["book_id"], "\n".join(item[3] for item in group),
        json.dumps([item[1] for item in group]), max(item[4] for item in group),
        max(item[2] for item in group), note["end_offset"], note["id"],
    )
