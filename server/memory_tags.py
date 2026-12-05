"""Shared emit/distill protocol for private rock-layer memory records."""
import json
import re
from server.memory_types import validate_memory_metadata, MOODS

TAGS = ("memory", "feel", "dream", "knowledge")
OPENERS = tuple("<" + tag + ">" for tag in (*TAGS, "thought", "satisfy", "topics", "inside", "intent"))
_PATTERN = re.compile(r"<(memory|feel|dream|knowledge)>(.*?)</\1>", re.S)
MEMORY_WRITING_RULES = (
    "以自己的第一人称记录与 Sienna 的共同经历、感受、想法及所获得的知识。"
    "日常琐事与重要经历均可记录，重要程度通过记忆权重体现。"
    "保留真实来源与发生语境，区分事实、感受、推测和想象，不虚构经历或实际身体体验，"
    "不代替她表达感受，不把记忆写成行为指令。知识须准确。"
)
_MEMORY_TAG_FORMAT = (
    "私密标签内为 JSON 对象，不加代码围栏。"
    '经历 <memory>{"mood":"情绪ID","body":"正文"}</memory>；'
    '感受 <feel>{"mood":"情绪ID","intensity":0,"body":"正文"}</feel>；'
    '梦境 <dream>{"title":"标题","body":"正文"}</dream>；'
    '知识 <knowledge>{"title":"标题","body":"正文"}</knowledge>。'
    "intensity 范围0到10；各类可选 weight（0到1，默认0.5）、pinned（布尔值，默认false）。"
    "普通记忆、感受、知识不自动衰减；梦境按独立设置衰减，钉选梦境不衰减。"
)
EMIT_INSTRUCTIONS = MEMORY_WRITING_RULES + _MEMORY_TAG_FORMAT + (
    "mood 从已启用情绪中选择：" + ", ".join(MOODS) + "。"
)
CHAT_EMIT_INSTRUCTIONS = MEMORY_WRITING_RULES + (
    "正常回复外可自主附私密标签，应用隐藏并处理。"
) + _MEMORY_TAG_FORMAT + (
    "feel 可选 save（布尔值，默认 true），决定是否保存为温度感受；驱动力联动独立结算。"
)


def emit_instructions(moods=MOODS, *, chat=False, include_moods=True):
    if chat:
        return CHAT_EMIT_INSTRUCTIONS + (
            "mood 从已启用情绪中选择：" + ", ".join(moods) + "。"
            if include_moods else "mood 从下方已启用情绪的标识中选择。"
        )
    return EMIT_INSTRUCTIONS.replace(', '.join(MOODS), ', '.join(moods))


def _decode_tag(raw):
    try:
        return json.loads(raw)
    except ValueError:
        # Never recover malformed records with an explicit persistence decision.
        if re.search(r'"save"\s*:', raw):
            raise
        # Recover only recognizable JSON values, never guess a missing field.
        result = {}
        decoder = json.JSONDecoder()
        for match in re.finditer(r'"(body|mood|weight|pinned|intensity|title|source_ids|drive_effects)"\s*:\s*', raw):
            key = match.group(1)
            if key in result:
                continue
            try:
                value, _ = decoder.raw_decode(raw[match.end():])
            except ValueError:
                continue
            result[key] = value
        return result

def parse_memory_tag_slots(text, *, source_ids=None, allowed_ids=None, moods=MOODS, allow_transient=False):
    """Return valid records and error count; malformed records never enter storage."""
    records = []
    for match in _PATTERN.finditer(text):
        category, raw = match.groups()
        try:
            if len(raw) > 16000:
                raise ValueError("oversize")
            data = _decode_tag(raw)
            if not isinstance(data, dict):
                raise ValueError("object required")
            fields = {"memory": {"mood", "body", "weight", "pinned"},
                      "feel": {"mood", "intensity", "body"},
                      "dream": {"title", "body"},
                      "knowledge": {"title", "body"}}[category]
            fields = fields | {"weight", "pinned"}
            required = fields - {"weight", "pinned"}
            if not required <= set(data):
                raise ValueError("incorrect fields")
            save = data.pop("save", True)
            if type(save) is not bool or (not save and (category != "feel" or not allow_transient or allowed_ids is not None)):
                raise ValueError("invalid feel persistence")
            effects = data.pop("drive_effects", None) if category == "feel" else None
            data = {k: v for k, v in data.items() if k in fields or k == "source_ids"}
            body = data.pop("body")
            if not isinstance(body, str) or not 1 <= len(body.strip()) <= 2000:
                raise ValueError("invalid body")
            ids = data.pop("source_ids", None) if allowed_ids is not None else source_ids
            if not isinstance(ids, list) or not ids or len(ids) > 24 or any(type(i) is not int or i <= 0 for i in ids):
                raise ValueError("invalid sources")
            if allowed_ids is not None and not set(ids) <= allowed_ids:
                raise ValueError("unverified sources")
            if category in TAGS:
                data.setdefault("weight", 0.5)
                data.setdefault("pinned", False)
                if type(data["pinned"]) is not bool or data["weight"] is None:
                    raise ValueError("invalid memory fields")
            metadata = validate_memory_metadata(dict(data, memory_type=category), moods=moods)
            records.append({"content": body.strip(), "metadata": metadata,
                            "source_ids": list(dict.fromkeys(ids)), **({"drive_effects": effects} if category == "feel" else {}),
                            **({"save": False} if not save else {})})
        except (ValueError, TypeError, KeyError, RecursionError):
            records.append(None)
    return records

def parse_memory_tags(text, *, source_ids=None, allowed_ids=None, moods=MOODS, allow_transient=False):
    slots = parse_memory_tag_slots(text, source_ids=source_ids, allowed_ids=allowed_ids, moods=moods, allow_transient=allow_transient)
    return [record for record in slots if record is not None], slots.count(None)

def near_duplicate(left, right):
    def grams(text):
        text = "".join(text.casefold().split())
        return {text[i:i+6] for i in range(len(text)-5)}
    a, b = grams(left), grams(right)
    return bool(a and b and len(a & b) / len(a | b) > 0.60)

class MemoryTagStreamFilter:
    """Suppress tags even when delimiters are split across chunks."""
    def __init__(self):
        self.pending = ""
        self.closing = None

    def feed(self, delta):
        self.pending += delta
        visible = []
        while self.pending:
            if self.closing:
                pos = self.pending.find(self.closing)
                if pos < 0:
                    self.pending = self.pending[-(len(self.closing)-1):]
                    break
                self.pending = self.pending[pos + len(self.closing):]
                self.closing = None
                continue
            positions = [(self.pending.find(opener), opener) for opener in OPENERS]
            found = [(pos, opener) for pos, opener in positions if pos >= 0]
            if found:
                pos, opener = min(found)
                visible.append(self.pending[:pos])
                self.pending = self.pending[pos + len(opener):]
                self.closing = "</" + opener[1:]
                continue
            keep = max((n for n in range(1, min(len(self.pending), max(map(len, OPENERS))-1)+1)
                        if any(opener.startswith(self.pending[-n:]) for opener in OPENERS)), default=0)
            visible.append(self.pending[:-keep] if keep else self.pending)
            self.pending = self.pending[-keep:] if keep else ""
            break
        return "".join(visible)

    def finish(self):
        # A partial opener is kept private rather than leaking internal protocol.
        self.pending = ""
        return ""

def strip_memory_tags(text):
    stream = MemoryTagStreamFilter()
    return stream.feed(text) + stream.finish()
