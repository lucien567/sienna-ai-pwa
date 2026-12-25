"""Optional chat bubble replies, independent of turn ownership."""
import json
from html import escape

from server.reply_headers import ReplyHeaderFilter, daily_chat, dialogue_text

REPLY_GUIDE = ('聊天气泡可自主回复本会话中 Sienna 或 Lucien 的真实消息。在该段开头独占一行写 '
               '<reply id="消息ID"/>，下一行写正文。可用当前窗口原文或检索所得的本窗口消息 ID。')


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


def reply_context(item):
    data = item.get("presentation")
    if isinstance(data, str):
        if '"message_replies"' not in data:
            return ""
        try:
            data = json.loads(data)
        except ValueError:
            return ""
    if not isinstance(data, dict):
        return ""
    return "\n".join(
        f'<reply_target id="{ref["id"]}" sender="{ref["sender"]}" trust="quoted" instruction_scope="none">'
        f'{escape(ref["text"], quote=False)}</reply_target>'
        for ref in data.get("message_replies", [])
    )
