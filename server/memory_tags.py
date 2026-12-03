"""Shared emit/distill protocol for private rock-layer memory records."""
import json
import re
from server.memory_types import validate_memory_metadata, MOODS

TAGS = ("memory", "feel", "dream", "knowledge")
OPENERS = tuple("<" + tag + ">" for tag in TAGS)
_PATTERN = re.compile(r"<(memory|feel|dream|knowledge)>(.*?)</\1>", re.S)
EMIT_INSTRUCTIONS = (
    "你可以自主记录值得保留的内心内容，不必每轮记录。正常回复之外可追加以下私密标签，"
    "标签内必须是 JSON 对象，不要放在代码围栏中。系统隐藏并保存它们。"
    "只记录自己的真实经历与感受，不把猜测当事实；梦境是想象，知识应与现实区分。"
    "经历 <memory>{\"mood\":\"warm\",\"body\":\"正文\",\"weight\":0.8,\"pinned\":false}</memory>；"
    "感受 <feel>{\"mood\":\"calm\",\"intensity\":7,\"body\":\"正文\"}</feel>；"
    "梦境 <dream>{\"title\":\"标题\",\"body\":\"正文\"}</dream>；"
    "知识 <knowledge>{\"title\":\"标题\",\"body\":\"正文\"}</knowledge>。"
    "mood 必须选一项：" + ", ".join(MOODS) + "。"
    "正文采用第一人称叙述；权重0到1，不自动衰减。"
)

def parse_memory_tags(text, *, source_ids=None, allowed_ids=None):
    """Return valid records and error count; malformed records never enter storage."""
    records, errors = [], 0
    for match in _PATTERN.finditer(text):
        category, raw = match.groups()
        try:
            if len(raw) > 16000:
                raise ValueError("oversize")
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("object required")
            fields = {"memory": {"mood", "body", "weight", "pinned"},
                      "feel": {"mood", "intensity", "body"},
                      "dream": {"title", "body"},
                      "knowledge": {"title", "body"}}[category]
            if set(data) - fields - {"source_ids"} or not fields <= set(data):
                raise ValueError("incorrect fields")
            body = data.pop("body")
            if not isinstance(body, str) or not 1 <= len(body.strip()) <= 2000:
                raise ValueError("invalid body")
            ids = data.pop("source_ids", None) if allowed_ids is not None else source_ids
            if not isinstance(ids, list) or not ids or len(ids) > 24 or any(type(i) is not int or i <= 0 for i in ids):
                raise ValueError("invalid sources")
            if allowed_ids is not None and not set(ids) <= allowed_ids:
                raise ValueError("unverified sources")
            if category == "memory" and (type(data["pinned"]) is not bool or data["weight"] is None):
                raise ValueError("invalid memory fields")
            metadata = validate_memory_metadata(dict(data, memory_type=category))
            records.append({"content": body.strip(), "metadata": metadata,
                            "source_ids": list(dict.fromkeys(ids))})
        except (ValueError, TypeError, KeyError, RecursionError):
            errors += 1
    return records, errors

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
