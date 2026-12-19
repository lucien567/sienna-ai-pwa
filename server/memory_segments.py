"""Natural, versioned slices of existing Breath memory text."""
from bisect import bisect_left, bisect_right
import re

LONG_MEMORY_LIMIT = 400
SEGMENT_TARGET = 300
SEGMENT_MINIMUM = 200
SEGMENT_VERSION = "breath-segments-v1"
BREATH_TYPES = ("memory", "feel", "dream", "knowledge")
_HEADING = re.compile(r"(?m)^ {0,3}#{1,6}[ \t]+[^\n]+|^[^\n]+\n {0,3}(?:=+|-+)[ \t]*$")


def is_long_memory(row):
    return row.get("memory_type", "memory") in BREATH_TYPES and len(row["content"]) > LONG_MEMORY_LIMIT


def segment_key(index_key):
    return f"{index_key}:{SEGMENT_VERSION}" if index_key else ""


def memory_segments(content):
    if len(content) <= LONG_MEMORY_LIMIT:
        return []
    headings = [match.start() for match in _HEADING.finditer(content)]
    paragraphs = [match.end() for match in re.finditer(r"\n[ \t]*\n+", content)]
    sentences = [match.end() for match in re.finditer(r"[。！？!?；;](?:[”’」』）\"]+)?|(?<=\.)\s+|\n", content)]
    clauses = [match.end() for match in re.finditer(r"[，、,：:]", content)]
    spaces = [match.end() for match in re.finditer(r"\s+", content)]
    parts = []
    start = 0
    while start < len(content):
        limit = min(start + LONG_MEMORY_LIMIT, len(content))
        next_heading = bisect_right(headings, start)
        heading = headings[next_heading] if next_heading < len(headings) and headings[next_heading] <= limit else None
        if heading is not None:
            end = heading
        elif len(content) - start <= LONG_MEMORY_LIMIT:
            end = len(content)
        else:
            end = limit
            ideal = min(SEGMENT_TARGET, max(SEGMENT_MINIMUM, len(content) - start - SEGMENT_MINIMUM))
            for boundaries in (paragraphs, sentences, clauses, spaces):
                choices = boundaries[bisect_left(boundaries, start + SEGMENT_MINIMUM):bisect_right(boundaries, limit)]
                if choices:
                    end = min(choices, key=lambda point: abs(point - start - ideal))
                    break
        if content[start:end].strip():
            parts.append((start, end))
        start = end
    return parts


def segment_text(content, start, end):
    text = content[start:end].strip()
    # A heading from the same Markdown section supplies context to later slices.
    headings = list(_HEADING.finditer(content[:start]))
    heading = headings[-1].group().strip() if headings else ""
    if heading and not _HEADING.match(text):
        text = (heading if len(heading) <= 100 else heading[:100] + "…") + "\n" + text
    return text
