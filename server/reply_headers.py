"""Keep serialized conversation headers out of assistant prose."""

import re


_PREFIXES = ("[message_id=", "[ID=")
_HEADER = re.compile(
    r"\[message_id=\d+(?: (?:role=(?:assistant|user) )?|_)sender_id=[\w-]*"
    r"(?: (?:source_type|bridge_reason|response_mode)=[\w-]+"
    r"| (?:created_at|decided_at)=[0-9TtZz:+.\-]+)*\]"
)
_COMPACT_HEADER = re.compile(r"\[ID=[0-9]+ [0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}Z(?: Sienna| Lucien)?\]")
_SPECIAL = re.compile(r"[\[\x60~\\]")
_MAX_HEADER = 256
_REPLY = re.compile(r"""<reply\s+id=["']?([0-9]{1,19})["']?\s*/>""")
_REPLY_SPECIAL = re.compile(r"[<\[`~\\]")


class ReplyHeaderFilter:
    """Strip only line-leading metadata outside Markdown code."""

    def __init__(self, *, replies=False):
        self.replies = replies
        self.targets = []
        self.position = 0
        self.pending = ""
        self.code = ""
        self.fenced = False
        self.line_start = True
        self.after_header = False

    def feed(self, delta, *, final=False):
        text = self.pending + delta
        parts = []
        self.pending = ""

        def emit(value):
            parts.append(value)
            self.position += len(value)
            if "\n" in value:
                self.line_start = not value.rsplit("\n", 1)[-1].strip(" \t\r")
            elif value.strip(" \t\r"):
                self.line_start = False

        while text:
            if self.after_header:
                text = text.lstrip(" \t")
                if not text or (text == "\r" and not final):
                    break
                if text.startswith("\r\n"):
                    text = text[2:]
                elif text.startswith("\n"):
                    text = text[1:]
                self.after_header = False
                continue

            match = (_REPLY_SPECIAL if self.replies else _SPECIAL).search(text)
            if not match:
                emit(text)
                text = ""
                break
            if match.start():
                emit(text[:match.start()])
                text = text[match.start():]
            char = text[0]
            if char == "\\":
                if len(text) == 1 and not final:
                    break
                length = 2 if len(text) > 1 and text[1] in "\\[`~" else 1
            elif char in "`~":
                length = len(text) - len(text.lstrip(char))
                if length == len(text) and not final:
                    break
                delimiter = text[:length]
                if self.code:
                    closes = (self.line_start and delimiter.startswith(self.code)
                              if self.fenced else delimiter == self.code)
                    if closes:
                        self.code = ""
                        self.fenced = False
                elif char == "`" or (self.line_start and length >= 3):
                    self.code = delimiter
                    self.fenced = self.line_start and length >= 3
            elif char == "<" and not self.code and self.line_start:
                end = text.find(">", 0, _MAX_HEADER)
                if not final and ("<reply".startswith(text) or (
                    text.startswith("<reply") and end < 0 and len(text) < _MAX_HEADER
                )):
                    break
                if end >= 0 and text.startswith("<reply "):
                    marker = _REPLY.fullmatch(text[:end+1])
                    if marker:
                        self.targets.append((self.position, int(marker[1])))
                    self.after_header = True
                    text = text[end+1:]
                    continue
                length = 1
            elif not self.code and self.line_start:
                end = text.find("]", 0, _MAX_HEADER)
                if not final and (any(prefix.startswith(text) for prefix in _PREFIXES) or (
                    text.startswith(_PREFIXES) and end < 0 and len(text) < _MAX_HEADER
                )):
                    break
                if end >= 0 and (_HEADER.fullmatch(text[:end + 1]) or _COMPACT_HEADER.fullmatch(text[:end + 1])):
                    self.after_header = self.line_start
                    text = text[end + 1:]
                    continue
                length = 1
            else:
                length = 1
            emit(text[:length])
            text = text[length:]
        if not final:
            self.pending = text
        return "".join(parts)

    def finish(self):
        return self.feed("", final=True)


def strip_reply_headers(text: str) -> str:
    return ReplyHeaderFilter().feed(text, final=True) if any(prefix in text for prefix in _PREFIXES) else text


def daily_chat(conversation_id) -> bool:
    return not str(conversation_id or "").startswith("reading-")


def dialogue_text(row) -> str:
    text = str(row.get("text") or "")
    if row.get("role") == "assistant" and daily_chat(row.get("conversation_id")):
        return strip_reply_headers(text)
    return text
