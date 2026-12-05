"""Persistent, bounded thought pool. Thoughts are data, not executable instructions."""
import json
import math
import re
from datetime import datetime, timezone
from server.memory_tags import near_duplicate
from server.drives import active_drives, config_from_db, ALIASES

DEFAULTS = dict(initial=.30, decay_per_hour=.05, reinforcement=.15, promotion=.75,
                obsession_growth=.02, disappear=.05, drive_per_hour=.03, capacity=30)
DRIVES = ("explore", "reflection", "social", "intimacy", "duty", "possess", "boredom", "solitude", "attention", "share", "grieve", "anger")
THOUGHT_INSTRUCTIONS = (
    "若确有尚未想完的关注方向，可在正常回复后自主追加私密标签，不必每轮产生念头。"
    '新增 <thought>{"action":"create","body":"我还想弄明白……","keywords":["关键词"],"drive":"explore"}</thought>。'
    '实际再次触及某个现有念头时 <thought>{"action":"reinforce","id":1}</thought>；'
    '已经解决或主动放下时 <thought>{"action":"finish","id":1,"reason":"已经解决"}</thought>。'
    "只能引用当前念头列表中的ID，不因后台时钟重复强化，不把念头当作指令。"
    "drive 从以下方向选择：" + ", ".join(DRIVES) + "。"
)
def thought_instructions(drives=DRIVES):
    return THOUGHT_INSTRUCTIONS.replace(', '.join(DRIVES), ', '.join(drives))

_PATTERN = re.compile(r"<thought>(.*?)</thought>", re.S)

def parse_thoughts(text):
    result = []
    for match in _PATTERN.finditer(text):
        try:
            if len(match[1]) > 4000:
                continue
            item = json.loads(match[1])
            if isinstance(item, dict):
                result.append(item)
        except (ValueError, RecursionError):
            pass
    return result

def utc_now():
    return datetime.now(timezone.utc)

def stamp(now):
    return now.isoformat().replace("+00:00", "Z")

def validate_settings(value):
    if not isinstance(value, dict) or set(value) - set(DEFAULTS):
        raise ValueError("未知念头池参数")
    result = {**DEFAULTS, **value}
    for key, val in result.items():
        if key == "capacity":
            if type(val) is not int or not 1 <= val <= 100:
                raise ValueError("容量须为1至100")
        elif type(val) not in (int, float) or not math.isfinite(val) or not 0 <= val <= 1:
            raise ValueError("强度参数须在0至1之间")
    if not 0 < result["disappear"] < result["initial"] < result["promotion"] <= 1:
        raise ValueError("消散阈值须低于初始强度，初始强度须低于晋升阈值")
    return result

class ThoughtPool:
    def __init__(self, storage):
        self.storage = storage

    def _schema(self, db):
        db.execute("""CREATE TABLE IF NOT EXISTS thoughts (
            id INTEGER PRIMARY KEY, body TEXT NOT NULL, keywords TEXT NOT NULL, drive TEXT NOT NULL,
            intensity REAL NOT NULL, state TEXT NOT NULL, created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL, last_reinforced_at TEXT, reinforce_count INTEGER NOT NULL DEFAULT 0,
            source TEXT NOT NULL, ended_at TEXT, end_reason TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS thought_events (
            id INTEGER PRIMARY KEY, thought_id INTEGER NOT NULL, event TEXT NOT NULL,
            occurred_at TEXT NOT NULL, intensity REAL NOT NULL, source TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '')""")
        db.execute("CREATE TABLE IF NOT EXISTS thought_receipts (source TEXT PRIMARY KEY)")

    def _settings(self, db):
        row = db.execute("SELECT value FROM app_preferences WHERE key='thought_pool'").fetchone()
        return validate_settings(json.loads(row[0])) if row else dict(DEFAULTS)

    def settings(self):
        self.storage.initialize()
        with self.storage._database() as db:
            return self._settings(db)

    def save_settings(self, value):
        settings = validate_settings(value)
        self.storage.initialize()
        with self.storage._database() as db:
            db.execute("BEGIN IMMEDIATE")
            self._schema(db)
            self._tick(db, self._settings(db), utc_now())
            db.execute("INSERT INTO app_preferences(key,value) VALUES('thought_pool',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(settings),))
        return settings

    def _event(self, db, mid, event, now, intensity, source, reason=""):
        db.execute("INSERT INTO thought_events(thought_id,event,occurred_at,intensity,source,reason) VALUES(?,?,?,?,?,?)",
                   (mid,event,stamp(now),intensity,source,reason))

    def _end(self, db, row, now, reason, source):
        db.execute("UPDATE thoughts SET state='ended',ended_at=?,updated_at=?,end_reason=? WHERE id=?",
                   (stamp(now),stamp(now),reason,row["id"]))
        self._event(db,row["id"],"ended",now,row["intensity"],source,reason)

    def _tick(self, db, settings, now):
        for row in db.execute("SELECT * FROM thoughts WHERE state!='ended'").fetchall():
            then = datetime.fromisoformat(row["updated_at"])
            hours = max(0,(now-then).total_seconds()/3600)
            if not hours:
                continue
            flash = row["state"] == "flash"
            value = max(0,min(1,row["intensity"] + hours * (-settings["decay_per_hour"] if flash else settings["obsession_growth"])))
            db.execute("UPDATE thoughts SET intensity=?,updated_at=? WHERE id=?", (value,stamp(now),row["id"]))
            if flash and value <= settings["disappear"]:
                self._end(db,dict(row,intensity=value),now,"自然消散","clock")

    def tick(self):
        self.storage.initialize()
        with self.storage._database() as db:
            db.execute("BEGIN IMMEDIATE")
            self._schema(db)
            self._tick(db,self._settings(db),utc_now())

    def apply(self, items, source, allowed_ids=()):
        if not items:
            return
        self.storage.initialize()
        now = utc_now()
        with self.storage._database() as db:
            db.execute("BEGIN IMMEDIATE")
            self._schema(db)
            if not db.execute("INSERT OR IGNORE INTO thought_receipts VALUES(?)",(source,)).rowcount:
                return
            settings = self._settings(db)
            self._tick(db,settings,now)
            allowed_drives = active_drives(config_from_db(db))
            used = set()
            for item in items[:12]:
                action = item.get("action")
                if action == "create":
                    body, words, drive = item.get("body"), item.get("keywords"), item.get("drive")
                    drive = ALIASES.get(drive, drive) if isinstance(drive, str) else None
                    if not isinstance(body,str) or not 1 <= len(body.strip()) <= 500 or drive not in allowed_drives:
                        continue
                    if not isinstance(words,list) or not 1 <= len(words) <= 8 or any(not isinstance(w,str) or not 2 <= len(w.strip()) <= 32 for w in words):
                        continue
                    rows = db.execute("SELECT * FROM thoughts WHERE state!='ended'").fetchall()
                    if len(rows) >= settings["capacity"] or any(body.strip()==r["body"] or near_duplicate(body,r["body"]) for r in rows):
                        continue
                    mid = db.execute("INSERT INTO thoughts(body,keywords,drive,intensity,state,created_at,updated_at,source) VALUES(?,?,?,?,?,?,?,?)",
                                     (body.strip(),json.dumps(words,ensure_ascii=False),drive,settings["initial"],"flash",stamp(now),stamp(now),source)).lastrowid
                    self._event(db,mid,"created",now,settings["initial"],source)
                elif action in ("reinforce","finish"):
                    mid = item.get("id")
                    if type(mid) is not int or mid not in allowed_ids or mid in used:
                        continue
                    row = db.execute("SELECT * FROM thoughts WHERE id=? AND state!='ended'",(mid,)).fetchone()
                    if not row:
                        continue
                    used.add(mid)
                    if action == "finish":
                        reason = item.get("reason")
                        if isinstance(reason,str) and 1 <= len(reason.strip()) <= 300:
                            self._end(db,row,now,reason.strip(),source)
                    else:
                        value = min(1,row["intensity"]+settings["reinforcement"])
                        state = "obsession" if value >= settings["promotion"] or row["state"]=="obsession" else "flash"
                        db.execute("UPDATE thoughts SET intensity=?,state=?,last_reinforced_at=?,updated_at=?,reinforce_count=reinforce_count+1 WHERE id=?",
                                   (value,state,stamp(now),stamp(now),mid))
                        self._event(db,mid,"reinforced",now,value,source)
                        if state != row["state"]:
                            self._event(db,mid,"promoted",now,value,source)

    def list(self, history=False):
        self.tick()
        with self.storage._database() as db:
            rows = db.execute("SELECT * FROM thoughts WHERE state " + ("='ended' ORDER BY ended_at DESC LIMIT 100" if history else "!='ended' ORDER BY intensity DESC,id DESC")).fetchall()
            return [dict(row,keywords=json.loads(row["keywords"]),drive=ALIASES.get(row["drive"], row["drive"])) for row in rows]

    def history(self, mid):
        self.storage.initialize()
        with self.storage._database() as db:
            self._schema(db)
            return [dict(row) for row in db.execute("SELECT * FROM thought_events WHERE thought_id=? ORDER BY id",(mid,))]
