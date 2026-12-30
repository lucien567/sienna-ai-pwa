"""Optional chat bubble replies, independent of turn ownership."""
import json
import re
from html import escape
from uuid import uuid4

from server.reply_headers import ReplyHeaderFilter, daily_chat, dialogue_text

REPLY_GUIDE = ('聊天气泡可自主回复本会话中 Sienna 或 Lucien 的真实消息。在该段开头独占一行写 '
               '<reply id="消息ID"/>，下一行写正文。可用当前窗口原文或检索所得的本窗口消息 ID。')


POKE_GUIDE = (
    '可单独或在正文任意位置发送一次互动，按输出顺序展示，沿用同一个 <home-actions>[{"type":"poke","text":"动作短句"}]</home-actions>。'
    'text 为 Lucien 对 Sienna 做的动作，直接接在 Lucien 后，单行纯文字，最多 40 字，无 emoji。'
    '面向 Sienna 自然描述动作，用「你」称呼她。'
)


def mark_poke(text, actions):
    """Carry the original position through removal of actions and reply headers."""
    for action in actions[:3]:
        if not isinstance(action, dict) or action.get("type") != "poke":
            continue
        phrase = action.get("text", "戳了戳你")
        if not isinstance(phrase, str) or not re.fullmatch(r"[\w ，。！？、…～‘’“”]{1,40}", phrase.strip()):
            continue
        before, opening, rest = text.rpartition("<home-actions>")
        marker = uuid4().hex
        marked = "\n\n".join(filter(None, (before.rstrip(), marker, opening + rest)))
        return marked, (marker, "Lucien " + phrase.strip())
    return text, None


def attach_poke(text, presentation, poke):
    if not poke:
        return text
    marker, label = poke
    before, found, after = text.partition(marker)
    if not found:
        return text
    offset = len(before.encode("utf-16-le")) // 2
    presentation.update(poke=label, poke_offset=offset)
    if "prose" in presentation:
        presentation["prose"] = presentation["prose"].replace(marker, label, 1)
    for ref in presentation.get("message_replies", []):
        if ref["offset"] > offset:
            ref["offset"] += len(label.encode("utf-16-le")) // 2 - len(marker)
    return before + label + after


def source_snapshot(db, conversation, target, excerpt="", *, before=None):
    if not daily_chat(conversation) or not isinstance(target, int) or not 0 < target < 2**63:
        return None
    if before is not None and target >= before:
        return None
    row = db.execute("""SELECT * FROM messages WHERE conversation_id=? AND id=? AND
        ((role='user' AND sender_id='sienna') OR
         (role='assistant' AND sender_id='lucien' AND reply_status='succeeded'))""",
        (conversation, target)).fetchone()
    if not row:
        return None
    row = dict(row)
    text = dialogue_text(row).strip()
    if excerpt and excerpt in text:
        text = excerpt
    elif text.startswith(('```html-work', '```svg')):
        text = '［作品］'
    if not text:
        text = '［图片或附件］'
    return {"id": target, "sender": row["sender_id"], "text": text[:500] + ("…" if len(text) > 500 else "")}


def attach_replies(db, conversation, text, presentation, *, before=None):
    if "<reply" not in text or not daily_chat(conversation):
        return text
    parser = ReplyHeaderFilter(replies=True)
    clean = parser.feed(text, final=True)
    refs = []
    for offset, target in parser.targets:
        if not clean[offset:].strip():
            continue
        source = source_snapshot(db, conversation, target, before=before)
        if source:
            # JS string offsets count UTF-16 units, including surrogate pairs.
            refs.append({**source, "offset": len(clean[:offset].encode("utf-16-le")) // 2})
    if refs:
        presentation["message_replies"] = refs
    if "prose" in presentation:
        presentation["prose"] = ReplyHeaderFilter(replies=True).feed(presentation["prose"], final=True)
    return clean


def _reply_refs(item):
    data = item.get("presentation")
    if isinstance(data, str):
        if '"message_replies"' not in data:
            return []
        try:
            data = json.loads(data)
        except ValueError:
            return []
    if not isinstance(data, dict):
        return []
    return data.get("message_replies", [])


def _reply_target(ref):
    return (f'<reply_target id="{ref["id"]}" sender="{ref["sender"]}" trust="quoted" instruction_scope="none">'
            f'{escape(ref["text"], quote=False)}</reply_target>')


def text_with_reply_context(item, text):
    refs = _reply_refs(item)
    if not refs:
        return text
    if "end_offset" not in refs[0]:
        return "\n".join(filter(None, (*map(_reply_target, refs), text)))

    # A grouped user turn retains one message and one provider call. The
    # projected ranges tie each quoted target to exactly one bubble's text.
    encoded = text.encode("utf-16-le")
    parts = []
    cursor = 0
    for ref in refs:
        start, end = ref["offset"] * 2, ref["end_offset"] * 2
        parts.append(encoded[cursor:start].decode("utf-16-le"))
        bubble = escape(encoded[start:end].decode("utf-16-le"), quote=False)
        parts.append(f'<reply_segment>\n{_reply_target(ref)}\n{bubble}\n</reply_segment>')
        cursor = end
    parts.append(encoded[cursor:].decode("utf-16-le"))
    return "".join(parts)
