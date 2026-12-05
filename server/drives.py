"""Persistent drive state and configurable inner-system registry."""
import copy
import json
import math
import random
import re
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

DRIVE_ROWS = [
    ("explore","好奇",.30,.04), ("reflection","沉淀",.25,.03),
    ("social","交流",.20,.03), ("intimacy","亲密",.20,.02),
    ("duty","牵挂",.10,0), ("possess","占有欲",.30,.04),
    ("boredom","无聊",.10,.05), ("solitude","独处",.20,0),
    ("attention","关注",.10,0), ("share","分享",.10,0),
    ("grieve","难过",0,0), ("anger","不满",0,0),
]
ALIASES = {"exploration":"explore","sharing":"share","concern":"attention",
           "unfinished":"duty","disagreement":"anger","closeness":"intimacy"}
MOOD_ROWS = [
    ("warm","温柔","intimacy social attention"), ("sweet","甜","intimacy possess"),
    ("calm","平静","reflection solitude"), ("flutter","心动","intimacy possess social"),
    ("fire","燃","explore intimacy duty"), ("hope","期待","explore social duty"),
    ("joy","快乐","share social intimacy"), ("yearn","想她","possess intimacy social"),
    ("fresh","清新","explore share"), ("rain","低落","grieve solitude"),
    ("night","夜深","reflection intimacy solitude"), ("weary","累","fatigue solitude"),
    ("stuffy","闷","solitude anger social"), ("grit","咬牙","duty anger possess explore"),
    ("jolt","惊","attention explore"), ("ache","委屈","grieve anger intimacy"),
    ("awkward","尴尬","social grieve intimacy possess"), ("sour","酸","possess intimacy anger social"),
    ("anger","气","anger possess"), ("grieve","难受","grieve solitude social"),
]
DEFAULTS = {
    "drives": {k: dict(label=label, enabled=True, initial=initial, growth=growth,
                       retreat=.05, freeze=k in {"possess","intimacy"}, thought_rate=.03,
                       actions=[]) for k,label,initial,growth in DRIVE_ROWS},
    "moods": {k: dict(label=label, enabled=True, color="#A9BDCC", hot=k in {"fire","ache","jolt","yearn"},
                      links=links.split(), fallback=links.split()[0], stimulus=.03)
              for k,label,links in MOOD_ROWS},
    "actions": {
        "chat": {"label":"实际交流", "satisfy":{}, "inhibit":{}, "stimulate":{}},
        "read": {"label":"阅读", "satisfy":{"reflection":.70,"solitude":.90}, "inhibit":{"intimacy":.95}},
        "write": {"label":"写随记", "satisfy":{"reflection":.70}, "inhibit":{"intimacy":.95}},
        "browse": {"label":"探索", "satisfy":{"explore":.70,"boredom":.90}, "inhibit":{"intimacy":.95}},
        "share": {"label":"分享", "satisfy":{"share":.70}, "inhibit":{}},
        "call": {"label":"实际通话", "satisfy":{"social":.70,"intimacy":.70,"possess":.45}, "inhibit":{}},
        "rest": {"label":"休息", "satisfy":{"solitude":.70}, "inhibit":{}},
        "recall": {"label":"回顾记忆", "satisfy":{"duty":.90,"reflection":.90}, "inhibit":{}},
    },
    "cross": {},
    "thought_links": {k:{k:1} for k,_,_,_ in DRIVE_ROWS},
    "satisfaction_levels":{"light":.90,"medium":.70,"full":.45},
    "fatigue_links":{"possess":.15,"solitude":.10},
    "timezone":"Asia/Shanghai", "night_start":0, "night_end":6,
    "fatigue_growth":.025, "fatigue_recovery":.08,
    "high":.80, "low":.65, "candidate":.60, "gap":.15,
    "stable_minutes":5, "max_elapsed_hours":12,
    "max_effect":.20, "round_effect":.30, "max_dimensions":3, "max_feels":3,
    "distill_recent_hours":3,
}
for action in DEFAULTS["actions"].values():
    action.setdefault("stimulate",{})

for k,actions in {
    "explore":["browse"],"reflection":["read","write","recall"],"social":["chat","call"],
    "intimacy":["chat","call"],"duty":["chat","recall"],"possess":["chat","call"],
    "boredom":["browse","read"],"solitude":["rest","read"],"attention":["chat","recall"],
    "share":["share"],"grieve":["write","chat"],"anger":["write","chat"]
}.items():
    DEFAULTS["drives"][k]["actions"]=actions

def clamp(x):
    return max(0.,min(1.,x))

def number(x, low=0, high=1):
    if type(x) not in (int,float) or not math.isfinite(x) or not low <= x <= high:
        raise ValueError("配置数值越界")
    return float(x)

def ident(x):
    if not isinstance(x,str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,31}",x):
        raise ValueError("标识须为小写英文、数字或下划线")
    return x

def label(x):
    if not isinstance(x,str) or not 1 <= len(x.strip()) <= 40 or any(ord(c)<32 for c in x):
        raise ValueError("名称无效")
    return x.strip()

def flag(x):
    if type(x) is not bool:
        raise ValueError("开关无效")
    return x

def links(values, allowed):
    if not isinstance(values,list) or any(not isinstance(v,str) or v not in allowed for v in values):
        raise ValueError("联动目标不存在")
    return list(dict.fromkeys(values))

def factors(values, allowed, low=0, high=1):
    if not isinstance(values,dict) or set(values)-set(allowed):
        raise ValueError("联动目标不存在")
    return {k:number(v,low,high) for k,v in values.items()}

def validate_config(value):
    if not isinstance(value,dict) or set(value)-set(DEFAULTS):
        raise ValueError("未知状态配置")
    c=copy.deepcopy(DEFAULTS)
    c.update(copy.deepcopy(value))
    # Upgrade saved stage-8 configurations without replacing custom links.
    if isinstance(c["actions"],dict) and "recall" not in c["actions"]:
        c["actions"]["recall"]=copy.deepcopy(DEFAULTS["actions"]["recall"])
    for key in ("drives","moods","actions"):
        if not isinstance(c[key],dict) or len(c[key])>100:
            raise ValueError("注册表无效")
    if "fatigue" in c["drives"]:
        raise ValueError("fatigue 为保留标识")
    for k,v in c["drives"].items():
        ident(k)
        if not isinstance(v,dict): raise ValueError("驱动力无效")
        v={"enabled":True,"initial":.20,"growth":0,"retreat":.05,"freeze":False,"thought_rate":.03,"actions":[],**v}
        c["drives"][k]=dict(label=label(v.get("label")),enabled=flag(v["enabled"]),
            initial=number(v["initial"]),growth=number(v["growth"],0,.5),
            retreat=number(v["retreat"],.001,1),freeze=flag(v["freeze"]),
            thought_rate=number(v["thought_rate"],0,.5),actions=links(v["actions"],c["actions"]))
    allowed=set(c["drives"])|{"fatigue"}
    for k,v in c["moods"].items():
        ident(k)
        if not isinstance(v,dict): raise ValueError("情绪无效")
        v={"enabled":True,"color":"#A9BDCC","hot":False,"links":[],"fallback":None,"stimulus":.03,**v}
        if not isinstance(v["color"],str) or not re.fullmatch(r"#[0-9a-fA-F]{6}",v["color"]): raise ValueError("颜色无效")
        ls=links(v["links"],allowed)
        if v["fallback"] is not None and v["fallback"] not in ls: raise ValueError("兜底须属于推荐联动")
        c["moods"][k]=dict(label=label(v.get("label")),enabled=flag(v["enabled"]),color=v["color"],
                           hot=flag(v["hot"]),links=ls,fallback=v["fallback"],stimulus=number(v["stimulus"],0,.20))
    for k,v in c["actions"].items():
        ident(k)
        if not isinstance(v,dict): raise ValueError("行动配置无效")
        c["actions"][k]=dict(label=label(v.get("label")),satisfy=factors(v.get("satisfy",{}),allowed),
                            inhibit=factors(v.get("inhibit",{}),allowed),
                            stimulate=factors(v.get("stimulate",{}),allowed,-.20,.20))
    if not isinstance(c["cross"],dict) or set(c["cross"])-set(c["drives"]): raise ValueError("交叉联动无效")
    c["cross"]={k:factors(v,c["drives"],-1,1) for k,v in c["cross"].items()}
    if not isinstance(c["thought_links"],dict) or set(c["thought_links"])-set(c["drives"]):
        raise ValueError("念头联动无效")
    c["thought_links"]={k:factors(v,c["drives"]) for k,v in c["thought_links"].items()}
    for k in c["drives"]: c["thought_links"].setdefault(k,{k:1})
    c["fatigue_links"]=factors(c["fatigue_links"],c["drives"],-1,1)
    c["satisfaction_levels"]=factors(c["satisfaction_levels"], {"light","medium","full"})
    if set(c["satisfaction_levels"])!={"light","medium","full"} or not c["satisfaction_levels"]["full"] <= c["satisfaction_levels"]["medium"] <= c["satisfaction_levels"]["light"]:
        raise ValueError("满足等级无效")
    try: ZoneInfo(c["timezone"])
    except (KeyError,TypeError,ValueError): raise ValueError("时区无效")
    for k,lo,hi in [("night_start",0,23),("night_end",0,23),("stable_minutes",1,60),
                    ("max_dimensions",1,12),("max_feels",1,12)]:
        if type(c[k]) is not int or not lo<=c[k]<=hi: raise ValueError("整数参数越界")
    for k,hi in [("fatigue_growth",1),("fatigue_recovery",1),("high",1),("low",1),
                 ("candidate",1),("gap",1),("max_elapsed_hours",72),("max_effect",.5),
                 ("round_effect",1),("distill_recent_hours",24)]:
        c[k]=number(c[k],0,hi)
    if not c["low"] < c["high"] or c["max_elapsed_hours"]<=0:
        raise ValueError("高位回落参数无效")
    return c

def config_from_db(db):
    row=db.execute("SELECT value FROM app_preferences WHERE key='drive_registry'").fetchone()
    if not row:
        return copy.deepcopy(DEFAULTS)
    c = validate_config(json.loads(row[0]))
    explicit_chat_effects = db.execute(
        "SELECT 1 FROM app_preferences WHERE key='drive_chat_effects_explicit'"
    ).fetchone()
    chat = c["actions"].get("chat")
    # Older saved registries included the previous defaults even when only
    # unrelated settings were edited. A new save makes these settings explicit.
    if (not explicit_chat_effects and chat
            and chat["satisfy"] == {"social": .97} and chat["stimulate"] == {"solitude": .01}):
        chat.update(satisfy={}, stimulate={})
    return c

def active_moods(config):
    return tuple(k for k,v in config["moods"].items() if v["enabled"])

def active_drives(config):
    return tuple(k for k,v in config["drives"].items() if v["enabled"])

def now_utc():
    return datetime.now(timezone.utc)

def parse_time(value):
    dt=datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

def schema(db):
    db.execute("CREATE TABLE IF NOT EXISTS drive_state (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS drive_receipts (source TEXT PRIMARY KEY, occurred_at TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS drive_events (id INTEGER PRIMARY KEY, source TEXT NOT NULL, occurred_at TEXT NOT NULL, effects TEXT NOT NULL)")

def load_state(db,c,now):
    schema(db)
    row=db.execute("SELECT payload FROM drive_state WHERE id=1").fetchone()
    s=json.loads(row[0]) if row else dict(values={},retreating={},fatigue=0,updated_at=now.isoformat(),intent=None,intent_until=None)
    for k,v in c["drives"].items():
        s["values"].setdefault(k,v["initial"])
    return s

def save_state(db,s):
    db.execute("INSERT INTO drive_state VALUES(1,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
               (json.dumps(s,ensure_ascii=False),))

def night_at(at,c):
    h=at.astimezone(ZoneInfo(c["timezone"])).hour
    a,b=c["night_start"],c["night_end"]
    return (a<=h<b) if a<=b else (h>=a or h<b)

def advance(db,c,now):
    s=load_state(db,c,now)
    then=parse_time(s["updated_at"])
    hours=min(c["max_elapsed_hours"],max(0,(now-then).total_seconds()/3600))
    cursor=now-timedelta(hours=hours)
    obs={}
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='thoughts'").fetchone():
        for r in db.execute("SELECT drive,intensity FROM thoughts WHERE state='obsession'"):
            k=ALIASES.get(r["drive"],r["drive"])
            if k not in active_drives(c): continue
            for target,factor in c.get("thought_links",{}).get(k,{k:1}).items():
                obs[target]=max(obs.get(target,0),r["intensity"]*factor)
    thought_settings=db.execute("SELECT value FROM app_preferences WHERE key='thought_pool'").fetchone()
    thought_scale=json.loads(thought_settings[0]).get("drive_per_hour",.03)/.03 if thought_settings else 1
    while hours>1e-9:
        step=min(hours,1/12)
        night=night_at(cursor,c)
        s["fatigue"]=clamp(s["fatigue"]+step*(-c["fatigue_recovery"] if night else c["fatigue_growth"]))
        for k,v in c["drives"].items():
            if not v["enabled"] or (night and v["freeze"]): continue
            x=s["values"][k]
            retreat=(s["retreating"].get(k,False) and x>c["low"]) or x>=c["high"]
            if retreat:
                x=max(c["low"],x-step*v["retreat"])
                retreat=x>c["low"]+1e-9
            else:
                x=clamp(x+step*(v["growth"]+v["thought_rate"]*thought_scale*obs.get(k,0)))
                retreat=x>=c["high"]
            s["values"][k]=x
            s["retreating"][k]=retreat
        hours-=step
        cursor+=timedelta(hours=step)
    s["updated_at"]=max(then,now).isoformat()
    return s

def pick_intent(s,c,now):
    current=s.get("intent")
    if s.get("intent_until") and parse_time(s["intent_until"])>now:
        if current is None or (current["drive"] in active_drives(c) and current["action"] in c["drives"][current["drive"]]["actions"]):
            return
    scores={k:clamp(s["values"][k]+s["fatigue"]*c["fatigue_links"].get(k,0))
            for k in active_drives(c) if c["drives"][k]["actions"]}
    top=max(scores.values(),default=0)
    candidates=[k for k,v in scores.items() if v>=c["candidate"] and top-v<=c["gap"]]
    chosen=random.choices(candidates,weights=[scores[k] for k in candidates],k=1)[0] if candidates and sum(scores[k] for k in candidates)>0 else None
    s["intent"]={"drive":chosen,"action":random.choice(c["drives"][chosen]["actions"])} if chosen else None
    s["intent_until"]=(now+timedelta(minutes=c["stable_minutes"])).isoformat()

def receipt(db,source,now):
    return bool(db.execute("INSERT OR IGNORE INTO drive_receipts VALUES(?,?)",(source,now.isoformat())).rowcount)

def effect_values(raw,mood,c):
    allowed=set(active_drives(c))|{"fatigue"}
    if raw is None:
        k=mood["fallback"]
        return {k:mood["stimulus"]} if k in allowed else {}
    if not isinstance(raw,dict): return {}
    valid={k:max(-c["max_effect"],min(c["max_effect"],float(v))) for k,v in raw.items()
           if k in allowed and type(v) in (int,float) and math.isfinite(v)}
    return dict(sorted(valid.items(),key=lambda kv:abs(kv[1]),reverse=True)[:c["max_dimensions"]])

def change(s,k,delta):
    if k=="fatigue": s["fatigue"]=clamp(s["fatigue"]+delta)
    else: s["values"][k]=clamp(s["values"][k]+delta)

def apply_feels(db,records,now,*,distill=False,reply_id=None):
    """Only newly saved feels enter here; source receipts prevent re-stimulation."""
    if not records: return
    c=config_from_db(db)
    s=advance(db,c,now)
    # Group budget by actual interaction, not by model tag. Distillation is
    # conservative: reject old events or any previously stimulated source.
    before={}
    count=0
    budget=c["round_effect"]
    claimed=set()
    for record in records:
        if count>=c["max_feels"]: break
        mood=c["moods"].get(record["metadata"].get("mood"))
        if not mood or not mood["enabled"]: continue
        ids=record["source_ids"]
        sources=["feel-message:"+str(i) for i in ids]
        if distill:
            rows=[db.execute("SELECT created_at FROM messages WHERE id=?",(i,)).fetchone() for i in ids]
            if not rows or any(not r or (now-parse_time(r[0])).total_seconds()>c["distill_recent_hours"]*3600 for r in rows): continue
        if any(db.execute("SELECT 1 FROM drive_receipts WHERE source=?",(key,)).fetchone() and key not in claimed for key in sources): continue
        for key in sources:
            receipt(db,key,now)
            claimed.add(key)
        count+=1
        raw=record.get("drive_effects")
        vals=effect_values(raw,mood,c)
        total=sum(abs(v) for v in vals.values())
        scale=min(1,budget/total) if total else 0
        for k,v in vals.items():
            delta=v*scale
            before.setdefault(k,s["fatigue"] if k=="fatigue" else s["values"][k])
            change(s,k,delta)
            budget-=abs(delta)
        budget=max(0,budget)
    if claimed:
        effects={k:(s["fatigue"] if k=="fatigue" else s["values"][k])-v for k,v in before.items()}
        source="distill" if distill else "feel"
        if reply_id is not None and not distill:
            source=f"feel:reply:{reply_id}"
        if reply_id is None or any(effects.values()):
            db.execute("INSERT INTO drive_events(source,occurred_at,effects) VALUES(?,?,?)",
                       (source,now.isoformat(),json.dumps(effects)))
    pick_intent(s,c,now)
    save_state(db,s)

class DriveEngine:
    def __init__(self,storage): self.storage=storage
    def config(self):
        self.storage.initialize()
        with self.storage._database() as db: return config_from_db(db)
    def save_config(self,value):
        c=validate_config(value)
        self.storage.initialize()
        with self.storage._database() as db:
            db.execute("BEGIN IMMEDIATE")
            old=config_from_db(db)
            for key in ("moods","drives","actions"):
                if set(old[key])-set(c[key]): raise ValueError("已有标识不能删除，请停用或保留")
            s=advance(db,old,now_utc())
            db.execute("INSERT INTO app_preferences(key,value) VALUES('drive_registry',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(json.dumps(c,ensure_ascii=False),))
            db.execute("INSERT OR IGNORE INTO app_preferences(key,value) VALUES('drive_chat_effects_explicit','true')")
            s["intent_until"]=None
            save_state(db,s)
        return c
    def reset_config(self):
        old=self.config()
        c=copy.deepcopy(DEFAULTS)
        # Retain custom IDs and historical labels, disabling custom categories.
        for k,v in old["drives"].items():
            if k not in c["drives"]: c["drives"][k]=dict(v,enabled=False)
        for k,v in old["moods"].items():
            if k not in c["moods"]: c["moods"][k]=dict(v,enabled=False)
        for k,v in old["actions"].items():
            if k not in c["actions"]: c["actions"][k]=v
        return self.save_config(c)
    def snapshot(self):
        self.storage.initialize()
        with self.storage._database() as db:
            db.execute("BEGIN IMMEDIATE")
            c=config_from_db(db)
            now=now_utc()
            s=advance(db,c,now)
            pick_intent(s,c,now)
            save_state(db,s)
            return s
    def complete(self,action,source,degree=None):
        """Call only from a successful application action receipt, never a model claim."""
        self.storage.initialize()
        with self.storage._database() as db:
            db.execute("BEGIN IMMEDIATE")
            c=config_from_db(db)
            now=now_utc()
            s=advance(db,c,now)
            entry=c["actions"].get(action)
            if not entry or not receipt(db,"action:"+source,now): return s
            before=dict(s["values"],fatigue=s["fatigue"])
            allowed=set(active_drives(c))|{"fatigue"}
            satisfy=dict(entry["satisfy"])
            # Optional model assessment is only applied to an independently confirmed action.
            if action=="chat" and isinstance(degree,dict):
                level=degree.get("level")
                keys=degree.get("drives")
                if isinstance(level,str) and level in c["satisfaction_levels"] and isinstance(keys,list):
                    keys=list(dict.fromkeys(k for k in keys if isinstance(k,str) and k in active_drives(c)))[:c["max_dimensions"]]
                    for k in keys:
                        satisfy[k]=c["satisfaction_levels"][level]
            for k,v in entry.get("stimulate",{}).items():
                if k in allowed: change(s,k,v)
            for field, mapping in (("satisfy",satisfy),("inhibit",entry["inhibit"])):
                for k,f in mapping.items():
                    if k in allowed:
                        value=s["fatigue"] if k=="fatigue" else s["values"][k]
                        change(s,k,value*(f-1))
            # Cross links are proportional to actual satisfaction, not to a mere intention.
            for k in satisfy:
                if k not in c["drives"] or k not in allowed: continue
                drop=max(0,before[k]-s["values"][k])
                for other,mult in c["cross"].get(k,{}).items():
                    if other in allowed: change(s,other,drop*mult)
            effects={k:(s["fatigue"] if k=="fatigue" else s["values"][k])-v for k,v in before.items()}
            if action!="chat" or any(effects.values()):
                db.execute("INSERT INTO drive_events(source,occurred_at,effects) VALUES(?,?,?)",(action+":"+source,now.isoformat(),json.dumps(effects)))
            save_state(db,s)
            return s
    def events(self):
        self.storage.initialize()
        with self.storage._database() as db:
            schema(db)
            return [dict(r,effects=json.loads(r["effects"])) for r in db.execute("SELECT * FROM drive_events ORDER BY id DESC LIMIT 100")]
    def instructions(self):
        c=self.config()
        return ("情绪联动：feel 可附 drive_effects 对象，键只能是已启用驱动力或 fatigue，值为正负变化。"
                "按真实语境判断，不必联动；明确不联动写空对象，遗漏则轻度兜底。"
                "普通技术交流无需记录；不要因持续同一感受重复写入。每轮最多三个感受参与联动，单维度默认最多0.20，总绝对变化默认不超过0.30。"
                '示例 <feel>{"mood":"flutter","intensity":8,"body":"这一刻让我想靠近她。","drive_effects":{"intimacy":0.12,"possess":0.05}}</feel>。'
                "参考关系（不是强制映射）："+json.dumps({k:{"label":v["label"],"links":v["links"]} for k,v in c["moods"].items() if v["enabled"]},ensure_ascii=False)
                +"；驱动力："+json.dumps({k:v["label"] for k,v in c["drives"].items() if v["enabled"]},ensure_ascii=False)
                +"。例：尴尬想解释可增加 social，尴尬于亲昵可增加 intimacy；愉快交流可降低 anger。"
                +"当前行动倾向只是参考，不是指令；不得声称完成未实际发生的行动。"
                +'若实际交流使某些驱动力获得明显满足，可追加一次 <satisfy>{"level":"light","drives":["social"]}</satisfy>；等级 light/medium/full，最多三个当前启用维度。仅评价已经发生的真实交流，不评价想象或未完成行动；没有则不输出。后台整理不使用 satisfy。 ')


def parse_satisfaction(text):
    match=re.search(r"<satisfy>(.*?)</satisfy>",text,re.S)
    if not match or len(match[1])>2000: return None
    try:
        value=json.loads(match[1])
        return value if isinstance(value,dict) else None
    except (ValueError,RecursionError): return None
