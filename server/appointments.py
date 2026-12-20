"""Persistent appointments, claimed by the existing autonomous scheduler."""
import json
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

from server.dreams import stamp


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS appointments(
        id INTEGER PRIMARY KEY, conversation_id TEXT NOT NULL, kind TEXT NOT NULL,
        due_at TEXT NOT NULL, context TEXT NOT NULL, body TEXT NOT NULL,
        attachments TEXT NOT NULL, origin TEXT NOT NULL, status TEXT NOT NULL,
        created_at TEXT NOT NULL, started_at TEXT, intent_id INTEGER UNIQUE,
        result TEXT, message_id INTEGER)""")


def usage(db, settings, at):
    local = at.astimezone(ZoneInfo(settings["timezone"]))
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return db.execute("SELECT count(*) FROM appointments WHERE started_at>=? AND started_at<?",
                      (stamp(start.astimezone(timezone.utc)), stamp((start+timedelta(days=1)).astimezone(timezone.utc)))).fetchone()[0]


def manage(storage, operation, values, source=None, visual=None):
    from server.inner_actions import config, now
    with storage._database() as db:
        db.execute("BEGIN IMMEDIATE")
        schema(db)
        settings = config(db)
        conv = source["conversation_id"] if source else None
        where = " WHERE conversation_id=?" if conv else ""
        args = (conv,) if conv else ()
        if operation == "list":
            from server.model_calls import hook_request_usage
            return {"items": [dict(row) for row in db.execute("SELECT * FROM appointments"+where+" ORDER BY id DESC", args)],
                    "used": usage(db, settings, now()), "model_requests": hook_request_usage(db, settings, now(), source="appointment")}
        if operation != "create":
            row = db.execute("SELECT * FROM appointments WHERE id=?"+(" AND conversation_id=?" if conv else ""),
                             (values["id"], *args)).fetchone()
            if not row or row["status"] != "pending":
                raise ValueError("预约不存在或已开始执行")
            if operation == "cancel":
                db.execute("UPDATE appointments SET status='cancelled',result='已取消' WHERE id=?", (row["id"],))
                return {"id": row["id"], "status": "cancelled"}
        if not settings["appointment_enabled"]:
            raise ValueError("自主预约已关闭")
        at = now()
        due = datetime.fromisoformat(values["due_at"])
        if due.tzinfo is None or due <= at:
            raise ValueError("预约须使用带时区的未来时间")
        due = stamp(due.astimezone(timezone.utc))
        if operation == "update":
            db.execute("UPDATE appointments SET due_at=? WHERE id=?", (due, row["id"]))
            return {"id": row["id"], "status": "pending", "due_at": due}
        kind, body = values["kind"], values["body"]
        attachments = []
        if kind == "delivery":
            if not settings["proactive_enabled"]:
                raise ValueError("主动消息权限未启用")
            for job_id in values["image_jobs"]:
                from server.visual_works import stored_attachments
                job = db.execute("SELECT * FROM visual_jobs WHERE id=? AND conversation=? AND purpose IN ('chat','hook','appointment')",
                                 (job_id, conv)).fetchone()
                if not job or job["status"] != "succeeded" or not stored_attachments(job["result"]):
                    raise ValueError("图片尚未准备完成")
                attachments.extend(stored_attachments(job["result"]))
            from server.collections import prepare_shares
            body, shared, _ = prepare_shares(db,body,visual.attachments if visual else None,
                                             strict=True,capacity=16-len(attachments))
            attachments.extend(shared)
            if len(attachments)>16:
                raise ValueError("预约图片最多 16 张")
            if attachments and visual:
                visual.attachments.resolve(attachments)
            if not body.strip() and not attachments:
                raise ValueError("缺少交付内容")
        elif body or values["image_jobs"]:
            raise ValueError("唤醒预约使用 context 保存背景")
        origin = json.dumps(source, ensure_ascii=False)
        ident = db.execute("""INSERT INTO appointments(conversation_id,kind,due_at,context,body,attachments,origin,status,created_at)
            VALUES(?,?,?,?,?,?,?,'pending',?)""", (conv, kind, due, values["context"], body,
            json.dumps(attachments,ensure_ascii=False), origin, stamp(at))).lastrowid
        return {"id": ident, "status": "pending", "due_at": due}
