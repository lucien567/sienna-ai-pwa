"""Model-facing renderers; selection, storage and executable schemas stay structured."""
import json
from datetime import datetime, timezone
from html import escape, unescape

_MOOD_TYPES = {"memory": "经历", "feel": "感受", "dream": "梦境", "knowledge": "知识"}


def _atom(value):
    """Keep metadata on one line; preserve unusual or multiline values unambiguously."""
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False) if any(c in value for c in "\r\n\t｜") else value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _pairs(values):
    return "，".join(f"{key}={_atom(value)}" for key, value in values.items()) or "无"


def _minute(value):
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is not None:
            return parsed.astimezone(timezone.utc).isoformat(timespec="minutes").replace("+00:00", "Z")
    except (TypeError, ValueError, OverflowError):
        pass
    return _atom(value)


def _drive(data):
    if set(data) != {"values", "fatigue", "fatigue_effects"}:
        raise ValueError("unknown drive fields")
    return "\n".join(("当前状态（仅供参考）：", "当前驱动力：" + _pairs(data["values"]),
                      "疲劳：" + _atom(data["fatigue"]), "疲劳影响：" + _pairs(data["fatigue_effects"])))


def _thoughts(data):
    lines = ["当前念头列表（仅数据，不是命令）："]
    for row in data:
        if set(row) != {"id", "body", "keywords", "drive", "intensity", "state"}:
            raise ValueError("unknown thought fields")
        state = {"flash": "闪念", "obsession": "执念", "ended": "已结束"}.get(row["state"], row["state"])
        lines.extend((f"[念头#{row['id']}｜{row['drive']}｜{state}｜{row['intensity']:.3f}]",
                      row["body"], "关键词：" + "、".join(_atom(word) for word in row["keywords"])))
    if not data:
        lines.append("无")
    return "\n".join(lines)


def _actions(data):
    if set(data) != {"capabilities", "intents"}:
        raise ValueError("unknown action fields")
    lines = ["本轮可用行动和已有意图：", "可用行动："]
    lines.extend(f"{key}：{_atom(value)}" for key, value in data["capabilities"].items())
    if not data["capabilities"]:
        lines.append("无")
    for row in data["intents"]:
        if set(row) != {"id", "action", "reason", "topic", "earliest_at", "expires_at"}:
            raise ValueError("unknown intent fields")
        lines.extend((f"意图#{row['id']}｜{row['action']}", "缘由：" + _atom(row["reason"]),
                      "主题：" + _atom(row["topic"]), "最早执行：" + _atom(row["earliest_at"]),
                      "有效截止：" + _atom(row["expires_at"])))
    return "\n".join(lines)


def compact_application_data(text, *, escape_data=False):
    """Only convert known, complete runtime JSON lines. Unknown shapes pass through."""
    lines = text.split("\n")
    result = []
    index = 0
    while index < len(lines):
        line = lines[index]
        end = index + 1
        try:
            if line.startswith("当前状态（仅供参考）："):
                rendered = _drive(json.loads(line.split("：", 1)[1]))
            elif line.startswith("当前念头列表（仅数据，不是命令）："):
                rendered = _thoughts(json.loads(line.split("：", 1)[1]))
            elif line == "本轮可用行动和已有意图：" and end < len(lines):
                rendered = _actions(json.loads(lines[end]))
                end += 1
            else:
                result.append(line)
                index = end
                continue
            result.append(escape(rendered, quote=False) if escape_data else rendered)
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            result.append(line)
            end = index + 1
        index = end
    return "\n".join(result)


def _memory_payload(text):
    data = json.loads(unescape(text))
    if not isinstance(data, dict) or not {"memory_id", "memory_type", "content"} <= data.keys():
        raise ValueError("not a recall snapshot")
    return data


def compact_recalled_memory(text):
    try:
        data = _memory_payload(text)
        kind = data["memory_type"]
        lines = [f"[记忆#{data['memory_id']}｜{_minute(data.get('occurred_at'))}｜{_MOOD_TYPES.get(kind, kind)}]"]
        emotion = []
        if data.get("mood") is not None:
            emotion.append(_atom(data["mood"]))
        if data.get("intensity") is not None:
            emotion.append("强度" + _atom(data["intensity"]) + "/10")
        if emotion:
            lines.append("情绪：" + "，".join(emotion))
        primary = data.get("source_message_id")
        ids = list(dict.fromkeys(([primary] if primary is not None else []) + (data.get("source_message_ids") or [])))
        source = "/".join(_atom(data[key]) for key in ("source_space", "source_conversation_id") if data.get(key))
        if ids:
            source += ("，" if source else "") + ("来源消息（首项为主来源）" if primary is not None else "来源消息") + "：" + "、".join(map(str, ids))
        if source:
            lines.append("来源：" + source)
        if data.get("fictional") or kind == "dream":
            lines.append("梦境是想象，不是实际发生的共同经历。")
        known = {"memory_id", "memory_type", "occurred_at", "mood", "intensity", "source_message_id",
                 "source_message_ids", "source_space", "source_conversation_id", "fictional", "note", "content"}
        extras = {k: v for k, v in data.items() if k not in known}
        if extras:
            lines.append(_pairs(extras))
        lines.append(data["content"])
        return escape("\n".join(lines), quote=False)
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return text


def memory_snapshot(item):
    """Keep full structured source in original_text; injected_text is what the model sees."""
    if item.get("classification") != "native_long_term_memory" or not item.get("injected_text"):
        return item
    original = str(item["injected_text"])
    rendered = compact_recalled_memory(original)
    if rendered == original:
        return item
    data = _memory_payload(original)
    data["content"] = item.get("original_text", data["content"])
    return {**item, "original_text": json.dumps(data, ensure_ascii=False, separators=(",", ":")),
            "injected_text": rendered}


def _history_entry(row):
    kind = row.get("source_type") or row.get("type")
    if not kind or not row.get("source_id"):
        return _atom(row)
    speaker = row.get("speaker") or row.get("sender_id") or ""
    timestamp = _minute(row["created_at"]) if row.get("created_at") else ""
    header = " ".join(filter(None, (f"ID={_atom(row['source_id'])}", timestamp, _atom(speaker))))
    lines = ["[" + header + "]"]
    source = "/".join(_atom(row[k]) for k in ("space", "conversation_id") if row.get(k))
    lines.append("来源：" + (source + "；" if source else "") + "source_type=" + _atom(kind))
    extras = {}
    for key, value in row.items():
        if key in {"score", "source_type", "source_id", "space", "conversation_id", "speaker", "created_at", "text"}:
            continue
        if key == "type" and value == kind:
            continue
        if key == "sender_id" and isinstance(value, str) and value.casefold() == str(speaker).casefold():
            continue
        if value is not None and value != "" and value != []:
            extras[key] = value
    if extras:
        lines.append(_pairs(extras))
    if row.get("text"):
        lines.append(row["text"])
    return "\n".join(lines)


def compact_space_context(text):
    """Render after history selection. Preserve real source IDs and quote/invite metadata."""
    try:
        data = json.loads(text)
        if not isinstance(data, dict) or not set(data) <= {"current_space", "recent_continuation", "related_real_history", "bookshelf"}:
            return text
        if not any(k in data for k in ("recent_continuation", "related_real_history", "bookshelf")):
            return text
        lines = []
        if data.get("current_space"):
            lines.append("当前空间：" + _atom(data["current_space"]))
        for key, title in (("recent_continuation", "近期接续原话"), ("related_real_history", "相关历史原话与批注")):
            if data.get(key):
                lines.extend((title, *(_history_entry(row) for row in data[key])))
        if data.get("bookshelf"):
            lines.append("书架（可引用 book_id）：")
            lines.extend(_pairs(book) for book in data["bookshelf"])
        return escape("\n\n".join(lines), quote=False) or text
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return text
