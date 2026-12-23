"""Private co-reading library: bounded TXT/Markdown/EPUB imports and SQLite progress.

Book text is stored only in the existing local SQLite database, never in web/.
The caller must pass requests through the existing /relay/ cookie middleware.
"""
from __future__ import annotations

import io
import json
import posixpath
import re
import sqlite3
import threading
import time
import uuid
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

from server.history_search import fts_filter, install_reading_vectors

MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_COVER_BYTES = 1024 * 1024
MAX_BOOK_CHARS = 1_200_000
MAX_EPUB_UNCOMPRESSED = 24 * 1024 * 1024
_BOOK_ID = re.compile(r"^[0-9a-f]{32}$")
_BREAK_TAGS = {"p", "div", "br", "section", "article", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote"}
_ANNOTATION_AUTHORS = {"sienna", "lucien"}
_ANNOTATION_COLORS = {"blue", "yellow", "pink", "green"}
_SEARCH_STOP = {
    "一个", "一些", "一样", "不是", "什么", "他们", "你们", "我们", "这个", "那个",
    "这里", "那里", "已经", "还是", "只是", "可以", "没有", "自己", "觉得", "因为",
}


_READING_PROGRESS_METADATA = re.compile(r"^已读进度：([0-9]{1,10})/([0-9]{1,10})[ \t]*(?=\r?$)", re.MULTILINE)
READING_CONTEXT_RULES = (
    "【共读室应用上下文】\n"
    "我正在和 Sienna 一起读书。共读是日常交流的延续，可以交流、批注或安静阅读。"
    "以已读原文及真实可用上下文为依据，区分已知内容与推测，不把未读剧情当作事实。"
    "阅读进度用于确认已读范围；需要表达进度时使用大致百分比，不复述内部字符偏移量。"
    "可用单独一行【分条】分隔最多三条消息。"
)
READING_AUTO_RULE = "自动检查时可以选择安静。"


def reading_model_context(text: str) -> str:
    """Project internal progress metadata into a reader-facing approximation."""
    header, marker, excerpt = text.partition("【已读原文开始】")

    def progress(match):
        position, length = map(int, match.groups())
        if not length:
            return "阅读进度：未知"
        percent = min(100, position * 100 // length)
        if 0 < position < length and percent == 0:
            return "阅读进度：刚开始（不足 1%）"
        return f"阅读进度：约 {percent}%"

    return _READING_PROGRESS_METADATA.sub(progress, header) + marker + excerpt


def split_turn_context(turn_context: str, *, for_api: bool = False) -> tuple[str, str]:
    value = turn_context.strip()
    if value.startswith("【共读真实 Sienna 事件】"):
        return "", value
    if value.startswith("【共读室应用上下文】") and "\n书名：" in value:
        application, quoted = value.split("\n书名：", 1)
        if for_api and application.strip() not in {READING_CONTEXT_RULES, READING_CONTEXT_RULES + READING_AUTO_RULE}:
            return READING_CONTEXT_RULES, reading_model_context(value).strip()
        return application.strip(), reading_model_context("书名：" + quoted).strip()
    return ("", value) if for_api else (value, "")


class ReadingError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _search_terms(value: str) -> list[str]:
    """Small local tokenizer for bounded SQLite reading recall, not semantic memory."""
    terms: list[str] = []
    for word in re.findall(r"[A-Za-z0-9]{3,}|[\u3400-\u9fff]{2,}", value[-1600:]):
        candidates = [word] if len(word) <= 8 else [
            *[word[index:index + 4] for index in range(0, len(word) - 3, 3)],
            *[word[index:index + 2] for index in range(0, len(word) - 1, 2)],
        ]
        for candidate in candidates:
            normalized = candidate.lower()
            if normalized not in _SEARCH_STOP and normalized not in terms:
                terms.append(normalized)
            if len(terms) >= 12:
                return terms
    return terms


def _term_score(value: str, terms: list[str]) -> int:
    lowered = value.lower()
    return sum(min(3, lowered.count(term)) * min(6, len(term)) for term in terms if term in lowered)


class _TextFromHtml(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "svg"}:
            self.hidden += 1
        if tag in _BREAK_TAGS and not self.hidden:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "svg"}:
            self.hidden = max(0, self.hidden - 1)
        if tag in _BREAK_TAGS and not self.hidden:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)

    def text(self) -> str:
        return "".join(self.parts)


def _clean_text(value: str) -> str:
    value = value.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    value = re.sub(r"[ \t]{2,}", " ", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    value = value.strip()
    if not value:
        raise ReadingError("没有识别到可阅读的正文")
    if len(value) > MAX_BOOK_CHARS:
        raise ReadingError("这本书暂时太长，超过共读室当前支持的长度")
    return value


def _epub_text(payload: bytes) -> str:
    try:
        archive = zipfile.ZipFile(io.BytesIO(payload))
    except (ValueError, zipfile.BadZipFile) as error:
        raise ReadingError("EPUB 文件无法打开") from error
    with archive:
        members = archive.infolist()
        if (
            len(members) > 600
            or sum(item.file_size for item in members) > MAX_EPUB_UNCOMPRESSED
            or any(item.file_size > MAX_EPUB_UNCOMPRESSED for item in members)
        ):
            raise ReadingError("EPUB 内容过大或文件数量过多")
        files = set(archive.namelist())
        try:
            container = ElementTree.fromstring(archive.read("META-INF/container.xml"))
            rootfile = container.find(".//{*}rootfile")
            if rootfile is None:
                raise ReadingError("EPUB 缺少目录")
            opf_path = rootfile.attrib["full-path"]
            if opf_path not in files or posixpath.normpath(opf_path) != opf_path:
                raise ReadingError("EPUB 目录路径无效")
            opf = ElementTree.fromstring(archive.read(opf_path))
        except (KeyError, ElementTree.ParseError, RuntimeError, zipfile.BadZipFile) as error:
            raise ReadingError("EPUB 目录读取失败") from error
        manifest: dict[str, tuple[str, str]] = {}
        for node in opf.findall(".//{*}manifest/{*}item"):
            identifier = node.get("id", "")
            manifest[identifier] = (node.get("href", ""), node.get("media-type", ""))
        base = posixpath.dirname(opf_path)
        fragments: list[str] = []
        for node in opf.findall(".//{*}spine/{*}itemref"):
            href, media_type = manifest.get(node.get("idref", ""), ("", ""))
            if media_type not in {"application/xhtml+xml", "text/html"}:
                continue
            # EPUB paths may contain fragments, which are not file names.
            item_path = posixpath.normpath(posixpath.join(base, href.split("#", 1)[0]))
            if item_path.startswith("../") or item_path not in files:
                continue
            try:
                body = archive.read(item_path).decode("utf-8-sig", errors="replace")
            except (RuntimeError, zipfile.BadZipFile, KeyError):
                continue
            parser = _TextFromHtml()
            parser.feed(body)
            parsed = parser.text().strip()
            if parsed:
                fragments.append(parsed)
        if not fragments:
            raise ReadingError("EPUB 没有可阅读的章节")
        return _clean_text("\n\n".join(fragments))


def _cover_type(data: bytes) -> str:
    if len(data) < 12 or len(data) > MAX_COVER_BYTES:
        raise ReadingError("封面图片需小于 1MB")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    raise ReadingError("仅支持 PNG、JPG 和 WEBP 封面")


def _epub_cover(data: bytes) -> tuple[bytes, str] | None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if len(archive.infolist()) > 600 or sum(x.file_size for x in archive.infolist()) > MAX_EPUB_UNCOMPRESSED:
                return None
            container = ElementTree.fromstring(archive.read("META-INF/container.xml"))
            root = container.find(".//{*}rootfile")
            if root is None:
                return None
            opf_path = root.attrib["full-path"]
            opf = ElementTree.fromstring(archive.read(opf_path))
            cover_id = next((x.get("content", "") for x in opf.findall(".//{*}meta") if x.get("name") == "cover"), "")
            for item in opf.findall(".//{*}manifest/{*}item"):
                if item.get("id") != cover_id and "cover-image" not in item.get("properties", "").split():
                    continue
                name = posixpath.normpath(posixpath.join(posixpath.dirname(opf_path), item.get("href", "").split("#", 1)[0]))
                if name.startswith("../") or name not in archive.namelist() or archive.getinfo(name).file_size > MAX_COVER_BYTES:
                    continue
                art = archive.read(name)
                return art, _cover_type(art)
    except (KeyError, ValueError, RuntimeError, ElementTree.ParseError, zipfile.BadZipFile, ReadingError):
        pass
    return None


def _detect_toc(content: str, format_name: str) -> list[dict[str, object]]:
    """Positions refer to normalized Unicode code-point offsets, never visual pages."""
    entries: list[dict[str, object]] = []
    offset = 0
    pattern = (
        re.compile(r"^#{1,6}\s+(.{2,100}?)\s*#*\s*$")
        if format_name == "md"
        else re.compile(
            r"^\s*((?:第[一二三四五六七八九十百千万零〇\d]+[章节卷回部篇]|"
            r"Chapter\s+\d+|CHAPTER\s+[IVXLCDM]+)[^\n]{0,80})\s*$", re.I
        )
    )
    for part in content.splitlines(keepends=True):
        title = pattern.match(part.rstrip("\r\n"))
        if title and len(entries) < 300:
            text = title.group(1).strip()
            if text:
                entries.append({"title": text, "position": offset})
        offset += len(part)
    return entries


def _epub_spine_toc(payload: bytes, content: str) -> list[dict[str, object]]:
    """Map EPUB spine items to the same extracted text using ordered chapter fragments."""
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            container = ElementTree.fromstring(archive.read("META-INF/container.xml"))
            root = container.find(".//{*}rootfile")
            if root is None:
                return []
            opf_path = root.attrib["full-path"]
            opf = ElementTree.fromstring(archive.read(opf_path))
            directory = posixpath.dirname(opf_path)
            manifest = {x.get("id"): x for x in opf.findall(".//{*}manifest/{*}item")}
            titles: dict[str, str] = {}
            for item in opf.findall(".//{*}manifest/{*}item"):
                if "nav" not in item.get("properties", "").split():
                    continue
                href = item.get("href", "")
                name = posixpath.normpath(posixpath.join(directory, href.split("#", 1)[0]))
                if name not in archive.namelist():
                    continue
                nav = ElementTree.fromstring(archive.read(name))
                for a in nav.findall(".//{*}a"):
                    link = a.get("href", "").split("#", 1)[0]
                    label = " ".join("".join(a.itertext()).split())
                    if link and label:
                        titles[posixpath.normpath(posixpath.join(posixpath.dirname(name), link))] = label[:100]
            fragments: list[tuple[str, str]] = []
            for itemref in opf.findall(".//{*}spine/{*}itemref"):
                item = manifest.get(itemref.get("idref"))
                if item is None or item.get("media-type") not in {"application/xhtml+xml", "text/html"}:
                    continue
                name = posixpath.normpath(posixpath.join(directory, item.get("href", "").split("#", 1)[0]))
                if name not in archive.namelist():
                    continue
                parser = _TextFromHtml()
                parser.feed(archive.read(name).decode("utf-8-sig", errors="replace"))
                fragment = parser.text().strip()
                if fragment:
                    fragments.append((titles.get(name, ""), fragment))
            out: list[dict[str, object]] = []
            cursor = 0
            for label, fragment in fragments:
                cleaned = _clean_text(fragment)
                at = content.find(cleaned, cursor)
                if at < 0:
                    at = content.find(cleaned[: min(80, len(cleaned))], cursor)
                if at < 0:
                    continue
                if label:
                    out.append({"title": label, "position": at})
                cursor = at + len(cleaned)
            return out[:300]
    except (KeyError, ValueError, RuntimeError, zipfile.BadZipFile, ElementTree.ParseError, ReadingError):
        return []


def parse_book(filename: str, payload: bytes) -> tuple[str, str, str]:
    if not payload or len(payload) > MAX_UPLOAD_BYTES:
        raise ReadingError("书籍文件需小于 8 MB")
    # Filename is a label only, never a filesystem path.
    safe_filename = filename.replace("\\", "/").split("/")[-1].strip()
    suffix = Path(safe_filename).suffix.casefold()
    if suffix not in {".txt", ".md", ".epub"}:
        raise ReadingError("目前支持 TXT、Markdown 和 EPUB 格式")
    title = (Path(safe_filename).stem or "未命名书籍").strip()[:100]
    if suffix == ".epub":
        text = _epub_text(payload)
    else:
        decoded = None
        for encoding in ("utf-8-sig", "utf-16", "gb18030"):
            try:
                decoded = payload.decode(encoding)
                break
            except UnicodeError:
                continue
        if decoded is None:
            raise ReadingError("无法识别书籍文字编码")
        text = _clean_text(decoded)
    return title, suffix[1:], text


class ReadingLibrary:
    """Independent tables in the same SQLite file; no existing schema is changed."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._initialized = False

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=5000")
        return db

    @contextmanager
    def _database(self):
        """Commit or roll back transactions and always release the SQLite file handle."""
        db = self._connect()
        try:
            with db:
                yield db
        finally:
            db.close()

    def initialize(self) -> None:
        if self._initialized:
            return
        with self._lock:
            if self._initialized:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._database() as db:
                db.execute("""
                    CREATE TABLE IF NOT EXISTS reading_books (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        format TEXT NOT NULL,
                        content TEXT NOT NULL,
                        position INTEGER NOT NULL DEFAULT 0,
                        active INTEGER NOT NULL DEFAULT 0,
                        last_auto_position INTEGER NOT NULL DEFAULT -1,
                        last_auto_at REAL NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                """)
                columns = {row[1] for row in db.execute("PRAGMA table_info(reading_books)")}
                for col, typ in (("author", "TEXT NOT NULL DEFAULT ''"), ("cover", "BLOB"), ("cover_mime", "TEXT"), ("toc_json", "TEXT NOT NULL DEFAULT '[]'"), ("manual_at", "REAL NOT NULL DEFAULT 0")):
                    if col not in columns:
                        db.execute(f"ALTER TABLE reading_books ADD COLUMN {col} {typ}")
                # Existing imported books only have normalized text, not original EPUB NAV.
                # Recover recognizable chapter headings on the one-time schema migration.
                if "toc_json" not in columns:
                    for prior in db.execute("SELECT id,format,content FROM reading_books").fetchall():
                        chapters = _detect_toc(prior["content"], prior["format"])
                        if chapters:
                            db.execute("UPDATE reading_books SET toc_json=? WHERE id=?",
                                       (json.dumps(chapters, ensure_ascii=False), prior["id"]))
                db.execute("""CREATE TABLE IF NOT EXISTS reading_annotations (
                    id TEXT PRIMARY KEY, book_id TEXT NOT NULL,
                    start_offset INTEGER NOT NULL, end_offset INTEGER NOT NULL,
                    quote TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    FOREIGN KEY(book_id) REFERENCES reading_books(id) ON DELETE CASCADE
                )""")
                annotation_columns = {row[1] for row in db.execute("PRAGMA table_info(reading_annotations)")}
                for col, typ in (
                    ("author", "TEXT NOT NULL DEFAULT 'sienna'"),
                    ("color", "TEXT NOT NULL DEFAULT 'blue'"),
                    ("source_message_id", "INTEGER"),
                ):
                    if col not in annotation_columns:
                        db.execute(f"ALTER TABLE reading_annotations ADD COLUMN {col} {typ}")
                db.execute("CREATE INDEX IF NOT EXISTS reading_annotations_book ON reading_annotations(book_id,start_offset)")
                db.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS reading_annotations_source "
                    "ON reading_annotations(source_message_id) WHERE source_message_id IS NOT NULL"
                )
                db.execute("""CREATE TABLE IF NOT EXISTS reading_annotation_replies (
                    id TEXT PRIMARY KEY, annotation_id TEXT NOT NULL,
                    author TEXT NOT NULL, text TEXT NOT NULL,
                    source_message_id INTEGER, created_at TEXT NOT NULL,
                    FOREIGN KEY(annotation_id) REFERENCES reading_annotations(id) ON DELETE CASCADE
                )""")
                db.execute(
                    "CREATE INDEX IF NOT EXISTS reading_annotation_replies_annotation "
                    "ON reading_annotation_replies(annotation_id,created_at)"
                )
                db.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS reading_annotation_replies_source "
                    "ON reading_annotation_replies(source_message_id) WHERE source_message_id IS NOT NULL"
                )
                db.execute("""CREATE TABLE IF NOT EXISTS reading_annotation_events (
                    event_id TEXT PRIMARY KEY, book_id TEXT NOT NULL,
                    annotation_id TEXT NOT NULL, created_at TEXT NOT NULL,
                    FOREIGN KEY(book_id) REFERENCES reading_books(id) ON DELETE CASCADE,
                    FOREIGN KEY(annotation_id) REFERENCES reading_annotations(id) ON DELETE CASCADE
                )""")
                db.execute(
                    "CREATE INDEX IF NOT EXISTS reading_annotation_events_book "
                    "ON reading_annotation_events(book_id,created_at)"
                )
                install_reading_vectors(db)
            self._initialized = True

    @staticmethod
    def _valid_id(book_id: str) -> None:
        if not _BOOK_ID.fullmatch(book_id):
            raise ReadingError("书籍编号无效")

    @staticmethod
    def _public(row: sqlite3.Row, include_content: bool = False) -> dict[str, object]:
        result: dict[str, object] = {
            "id": row["id"],
            "title": row["title"],
            "author": row["author"],
            "cover_url": f"/relay/app/reading/books/{row['id']}/cover" if row["has_cover"] else None,
            "format": row["format"],
            "length": row["content_length"],
            "position": row["position"],
            "active": bool(row["active"]),
            "conversation_id": f"reading-{row['id']}",
            "updated_at": row["updated_at"],
            "toc": json.loads(row["toc_json"]),
        }
        if include_content:
            result["content"] = row["content"]
        return result

    @staticmethod
    def _fields(include_content: bool = False) -> str:
        fields = (
            "id,title,author,format,position,active,updated_at,toc_json,"
            "LENGTH(content) AS content_length,(cover IS NOT NULL) AS has_cover"
        )
        return fields + (",content" if include_content else "")

    def add(self, filename: str, payload: bytes) -> dict[str, object]:
        title, format_name, content = parse_book(filename, payload)
        self.initialize()
        book_id = uuid.uuid4().hex
        now = _now()
        cover = _epub_cover(payload) if format_name == "epub" else None
        toc = _detect_toc(content, format_name)
        if format_name == "epub":
            toc = _epub_spine_toc(payload, content) or toc
        with self._database() as db:
            db.execute(
                "INSERT INTO reading_books (id,title,format,content,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                (book_id, title, format_name, content, now, now),
            )
            db.execute("UPDATE reading_books SET toc_json=? WHERE id=?", (json.dumps(toc, ensure_ascii=False), book_id))
            if cover:
                db.execute("UPDATE reading_books SET cover=?,cover_mime=? WHERE id=?", (*cover, book_id))
        return self.get(book_id, include_content=False)

    def list_books(self) -> list[dict[str, object]]:
        self.initialize()
        with self._database() as db:
            rows = db.execute(
                f"SELECT {self._fields()} FROM reading_books ORDER BY updated_at DESC LIMIT 100"
            ).fetchall()
        return [self._public(row) for row in rows]

    def get(self, book_id: str, *, include_content: bool = True) -> dict[str, object]:
        self._valid_id(book_id)
        self.initialize()
        with self._database() as db:
            row = db.execute(
                f"SELECT {self._fields(include_content)} FROM reading_books WHERE id=?", (book_id,)
            ).fetchone()
        if row is None:
            raise LookupError("这本书不存在")
        return self._public(row, include_content)

    def update_details(self, book_id: str, title: str, author: str) -> dict[str, object]:
        self.get(book_id, include_content=False)
        if not title.strip() or len(title) > 100 or len(author) > 100:
            raise ReadingError("书名或作者长度不正确")
        with self._database() as db:
            db.execute("UPDATE reading_books SET title=?,author=?,updated_at=? WHERE id=?",
                       (title.strip(), author.strip(), _now(), book_id))
        return self.get(book_id, include_content=False)

    def set_cover(self, book_id: str, data: bytes) -> dict[str, object]:
        self.get(book_id, include_content=False)
        mime = _cover_type(data)
        with self._database() as db:
            db.execute("UPDATE reading_books SET cover=?,cover_mime=?,updated_at=? WHERE id=?",
                       (data, mime, _now(), book_id))
        return self.get(book_id, include_content=False)

    def get_cover(self, book_id: str) -> tuple[bytes, str]:
        self._valid_id(book_id)
        self.initialize()
        with self._database() as db:
            row = db.execute("SELECT cover,cover_mime FROM reading_books WHERE id=?", (book_id,)).fetchone()
        if row is None or row["cover"] is None:
            raise LookupError("封面不存在")
        return bytes(row["cover"]), str(row["cover_mime"])

    def add_toc_item(self, book_id: str, title: str, position: int) -> list[dict[str, object]]:
        book = self.get(book_id, include_content=False)
        if not title.strip() or len(title) > 100 or not 0 <= position < int(book["length"]):
            raise ReadingError("目录标题或位置无效")
        items = list(book["toc"])
        if len(items) >= 300:
            raise ReadingError("目录条目已达到上限")
        items.append({"title": title.strip(), "position": position})
        items.sort(key=lambda item: item["position"])
        with self._database() as db:
            db.execute("UPDATE reading_books SET toc_json=? WHERE id=?",
                       (json.dumps(items, ensure_ascii=False), book_id))
        return items

    def annotations(self, book_id: str) -> list[dict[str, object]]:
        self.get(book_id, include_content=False)
        with self._database() as db:
            rows = db.execute(
                "SELECT id,start_offset,end_offset,quote,note,author,color,created_at,updated_at,source_message_id "
                "FROM reading_annotations WHERE book_id=? ORDER BY start_offset LIMIT 1000", (book_id,)
            ).fetchall()
            replies = db.execute(
                "SELECT r.id,r.annotation_id,r.author,r.text,r.created_at,r.source_message_id "
                "FROM reading_annotation_replies r JOIN reading_annotations a ON a.id=r.annotation_id "
                "WHERE a.book_id=? ORDER BY r.created_at,r.id", (book_id,)
            ).fetchall()
        by_annotation: dict[str, list[dict[str, object]]] = {}
        for reply in replies:
            by_annotation.setdefault(str(reply["annotation_id"]), []).append(dict(reply))
        result = []
        for row in rows:
            item = dict(row)
            item["replies"] = by_annotation.get(str(row["id"]), [])
            result.append(item)
        return result

    @staticmethod
    def _save_sienna_note_source(db, book_id, text, position, annotation_id, event_id, created_at):
        """Keep an immutable, real note event as an existing message-ID provenance source."""
        if not text.strip() or not db.execute("SELECT 1 FROM sqlite_master WHERE name='messages'").fetchone():
            return None
        book = db.execute("SELECT length(content) FROM reading_books WHERE id=?", (book_id,)).fetchone()
        context = f"已读进度：{position}/{book[0]}\n批注ID={annotation_id}\n批注事件ID={event_id}"
        return db.execute("""INSERT INTO messages(conversation_id,sender_id,agent_id,role,text,turn_context,created_at)
                             VALUES (?,'reading-note','codex','user',?,?,?)""",
                          ("reading-" + book_id, text.strip(), context, created_at)).lastrowid

    def save_annotation(
        self, book_id: str, start: int, end: int, quote: str, note: str, *,
        author: str = "sienna", color: str = "blue", source_message_id: int | None = None,
    ) -> dict[str, object]:
        book = self.get(book_id)
        if not (0 <= start < end <= len(book["content"])) or end - start > 2000:
            raise ReadingError("划线范围无效（最多2000字）")
        if str(book["content"])[start:end] != quote:
            raise ReadingError("原文位置已变化，请重新选择")
        if len(note) > 3000:
            raise ReadingError("批注不能超过3000字")
        if author not in _ANNOTATION_AUTHORS or color not in _ANNOTATION_COLORS:
            raise ReadingError("批注作者或颜色无效")
        annotation_id = uuid.uuid4().hex
        now = _now()
        with self._database() as db:
            if author == "sienna" and source_message_id is None:
                source_message_id = self._save_sienna_note_source(db, book_id, note, end, annotation_id, annotation_id, now)
            try:
                db.execute(
                    "INSERT INTO reading_annotations(id,book_id,start_offset,end_offset,quote,note,author,color,source_message_id,created_at,updated_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (annotation_id, book_id, start, end, quote, note, author, color, source_message_id, now, now),
                )
            except sqlite3.IntegrityError:
                if source_message_id is None:
                    raise
                row = db.execute(
                    "SELECT id FROM reading_annotations WHERE source_message_id=?", (source_message_id,)
                ).fetchone()
                if row is None:
                    raise
                return next(item for item in self.annotations(book_id) if item["id"] == row["id"])
        return {"id": annotation_id, "start_offset": start, "end_offset": end,
                "quote": quote, "note": note, "author": author, "color": color,
                "created_at": now, "updated_at": now, "source_message_id": source_message_id, "replies": []}

    def edit_annotation(self, book_id: str, annotation_id: str, note: str, color: str = "blue") -> dict[str, object]:
        self._valid_id(annotation_id)
        self.get(book_id, include_content=False)
        if len(note) > 3000 or color not in _ANNOTATION_COLORS:
            raise ReadingError("批注内容或颜色无效")
        with self._database() as db:
            prior = db.execute("SELECT note,end_offset,source_message_id FROM reading_annotations WHERE id=? AND book_id=? AND author='sienna'", (annotation_id, book_id)).fetchone()
            if prior is None:
                raise LookupError("批注不存在或不能编辑 Lucien 的批注")
            now = _now()
            source = prior["source_message_id"]
            if note.strip() != prior["note"].strip():
                source = self._save_sienna_note_source(db, book_id, note, prior["end_offset"], annotation_id, annotation_id + ":" + now, now)
            cursor = db.execute(
                "UPDATE reading_annotations SET note=?,color=?,updated_at=?,source_message_id=? "
                "WHERE id=? AND book_id=? AND author='sienna'",
                (note, color, now, source, annotation_id, book_id)
            )
        if not cursor.rowcount:
            raise LookupError("批注不存在或不能编辑 Lucien 的批注")
        return next(item for item in self.annotations(book_id) if item["id"] == annotation_id)

    def add_reply(
        self, book_id: str, annotation_id: str, text: str, *,
        author: str = "sienna", source_message_id: int | None = None,
    ) -> dict[str, object]:
        self._valid_id(annotation_id)
        self.get(book_id, include_content=False)
        value = text.strip()
        if author not in _ANNOTATION_AUTHORS or not value or len(value) > 2000:
            raise ReadingError("回复内容或作者无效")
        reply_id, now = uuid.uuid4().hex, _now()
        with self._database() as db:
            exists = db.execute(
                "SELECT end_offset FROM reading_annotations WHERE id=? AND book_id=?", (annotation_id, book_id)
            ).fetchone()
            if exists is None:
                raise LookupError("批注不存在")
            if author == "sienna" and source_message_id is None:
                source_message_id = self._save_sienna_note_source(db, book_id, value, exists["end_offset"], annotation_id, reply_id, now)
            try:
                db.execute(
                    "INSERT INTO reading_annotation_replies(id,annotation_id,author,text,source_message_id,created_at) "
                    "VALUES (?,?,?,?,?,?)", (reply_id, annotation_id, author, value, source_message_id, now),
                )
            except sqlite3.IntegrityError:
                if source_message_id is None:
                    raise
                row = db.execute(
                    "SELECT id,annotation_id,author,text,created_at FROM reading_annotation_replies "
                    "WHERE source_message_id=?", (source_message_id,)
                ).fetchone()
                if row is None:
                    raise
                return dict(row)
        return {"id": reply_id, "annotation_id": annotation_id, "author": author,
                "text": value, "created_at": now, "source_message_id": source_message_id}

    def remove_annotation(self, book_id: str, annotation_id: str) -> None:
        self._valid_id(annotation_id)
        self.get(book_id, include_content=False)
        with self._database() as db:
            row = db.execute(
                "SELECT author FROM reading_annotations WHERE id=? AND book_id=?", (annotation_id, book_id)
            ).fetchone()
            if row is None or row["author"] != "sienna":
                raise LookupError("批注不存在或不能删除 Lucien 的批注")
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='messages'").fetchone():
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("DELETE FROM messages WHERE conversation_id=? AND sender_id='reading-note' AND instr(turn_context,?)>0",
                           ("reading-"+book_id, "批注ID="+annotation_id+"\n"))
            db.execute("DELETE FROM reading_annotation_replies WHERE annotation_id=?", (annotation_id,))
            cursor = db.execute("DELETE FROM reading_annotations WHERE id=? AND book_id=?", (annotation_id, book_id))
        if not cursor.rowcount:
            raise LookupError("批注不存在")

    def note_manual_activity(self, book_id: str) -> None:
        self._valid_id(book_id)
        self.initialize()
        with self._database() as db:
            db.execute("UPDATE reading_books SET manual_at=? WHERE id=?", (time.time(), book_id))

    def delete(self, book_id: str) -> None:
        self.get(book_id, include_content=False)
        with self._database() as db:
            db.execute(
                "DELETE FROM reading_annotation_replies WHERE annotation_id IN "
                "(SELECT id FROM reading_annotations WHERE book_id=?)", (book_id,)
            )
            db.execute("DELETE FROM reading_annotation_events WHERE book_id=?", (book_id,))
            db.execute("DELETE FROM reading_annotations WHERE book_id=?", (book_id,))
            db.execute("DELETE FROM reading_books WHERE id=?", (book_id,))

    def update_position(self, book_id: str, position: int) -> dict[str, object]:
        book = self.get(book_id, include_content=False)
        if position < 0 or position > int(book["length"]):
            raise ReadingError("阅读位置无效")
        with self._database() as db:
            db.execute("UPDATE reading_books SET position=?, updated_at=? WHERE id=?", (position, _now(), book_id))
        return self.get(book_id, include_content=False)

    def set_active(self, book_id: str, active: bool) -> dict[str, object]:
        self.get(book_id, include_content=False)
        with self._database() as db:
            db.execute("UPDATE reading_books SET active=?, updated_at=? WHERE id=?", (int(active), _now(), book_id))
        return self.get(book_id, include_content=False)

    def excerpt(self, book_id: str, position: int, *, max_chars: int = 3600) -> tuple[dict[str, object], str]:
        book = self.get(book_id)
        if position < 0 or position > int(book["length"]):
            raise ReadingError("阅读位置无效")
        # Only the text up to the confirmed reading position is passed to the model.
        return book, str(book["content"])[max(0, position - max_chars):position]

    def apply_ai_action(
        self, book_id: str, source_message_id: int, position: int, action: dict[str, object],
    ) -> dict[str, object] | None:
        """Persist a validated model action once; model text never controls arbitrary offsets."""
        book = self.get(book_id)
        with self._database() as db:
            existing = db.execute(
                "SELECT id FROM reading_annotations WHERE book_id=? AND source_message_id=?",
                (book_id, source_message_id),
            ).fetchone()
            if existing:
                return next(item for item in self.annotations(book_id) if item["id"] == existing["id"])
            reply = db.execute(
                "SELECT r.id,r.annotation_id,r.author,r.text,r.created_at,r.source_message_id "
                "FROM reading_annotation_replies r JOIN reading_annotations a ON a.id=r.annotation_id "
                "WHERE a.book_id=? AND r.source_message_id=?", (book_id, source_message_id),
            ).fetchone()
            if reply:
                return dict(reply)
        boundary = min(position, int(book["position"]), len(str(book["content"])))
        kind = action.get("action")
        if kind == "annotate":
            quote = str(action.get("quote") or "").strip()
            note = str(action.get("text") or "").strip()
            if not quote or len(quote) > 500 or not note or len(note) > 1200:
                raise ReadingError("Lucien 批注内容无效")
            start = str(book["content"]).rfind(quote, max(0, boundary - 6000), boundary)
            if start < 0:
                raise ReadingError("Lucien 批注未匹配到已读原文")
            return self.save_annotation(
                book_id, start, start + len(quote), quote, note,
                author="lucien", color=str(action.get("color") or "blue"),
                source_message_id=source_message_id,
            )
        if kind == "reply":
            annotation_id = str(action.get("annotation_id") or "")
            self._valid_id(annotation_id)
            target = next((item for item in self.annotations(book_id) if item["id"] == annotation_id), None)
            if target is None or int(target["end_offset"]) > boundary:
                raise ReadingError("Lucien 回复的批注不在已读范围")
            return self.add_reply(
                book_id, annotation_id, str(action.get("text") or ""),
                author="lucien", source_message_id=source_message_id,
            )
        return None

    def materialized_ai_action(
        self, book_id: str, source_message_id: int,
    ) -> dict[str, object] | None:
        """Read back an already-persisted AI annotation/reply without mutating state."""
        self._valid_id(book_id)
        self.initialize()
        with self._database() as db:
            annotation = db.execute(
                "SELECT id FROM reading_annotations WHERE book_id=? AND source_message_id=?",
                (book_id, source_message_id),
            ).fetchone()
            if annotation:
                return {"kind": "annotation", "id": str(annotation["id"])}
            reply = db.execute(
                "SELECT r.id,r.annotation_id FROM reading_annotation_replies r "
                "JOIN reading_annotations a ON a.id=r.annotation_id "
                "WHERE a.book_id=? AND r.source_message_id=?",
                (book_id, source_message_id),
            ).fetchone()
            if reply:
                return {
                    "kind": "reply",
                    "id": str(reply["id"]),
                    "annotation_id": str(reply["annotation_id"]),
                }
        return None

    def link_existing_sienna_note_sources(self, limit=24):
        """Older standalone notes acquire provenance only during an existing organizer batch."""
        self.initialize()
        with self._database() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='messages'").fetchone():
                return
            rows = db.execute("""SELECT a.id,a.id AS annotation_id,a.book_id,a.end_offset,a.note AS text,
                        a.updated_at AS created_at,'reading_annotations' AS owner
                    FROM reading_annotations a WHERE a.author='sienna' AND a.source_message_id IS NULL AND trim(a.note)<>''
                    UNION ALL SELECT r.id,a.id,a.book_id,a.end_offset,r.text,r.created_at,'reading_annotation_replies'
                    FROM reading_annotation_replies r JOIN reading_annotations a ON a.id=r.annotation_id
                    WHERE r.author='sienna' AND r.source_message_id IS NULL AND trim(r.text)<>''
                    ORDER BY created_at LIMIT ?""", (limit,)).fetchall()
            for row in rows:
                marker = "【共读真实 Sienna 事件】"
                prior = db.execute("""SELECT source.id FROM messages source JOIN messages reply ON reply.reply_to_message_id=source.id
                    JOIN completed_interactions c ON c.assistant_message_id=reply.id
                    WHERE source.conversation_id=? AND source.sender_id='co-reading' AND source.created_at>=?
                      AND instr(source.turn_context,?)>0 AND instr(source.turn_context,?)>0
                      AND trim(substr(source.turn_context,instr(source.turn_context,?)+length(?)),char(10)||char(13)||' ')=?
                      AND reply.reply_status='succeeded' AND trim(reply.text) NOT IN ('','[SKIP]')
                    ORDER BY source.id LIMIT 1""", ("reading-" + row["book_id"], row["created_at"],
                    "批注ID=" + row["annotation_id"], marker, marker, marker, row["text"].strip())).fetchone()
                owner = row["owner"]
                source_id = prior["id"] if prior else None
                if source_id and db.execute(f"SELECT 1 FROM {owner} WHERE source_message_id=?", (source_id,)).fetchone():
                    source_id = None
                if source_id is None:
                    source_id = self._save_sienna_note_source(db, row["book_id"], row["text"], row["end_offset"], row["annotation_id"], row["id"], row["created_at"])
                db.execute(f"UPDATE {owner} SET source_message_id=? WHERE id=? AND source_message_id IS NULL", (source_id, row["id"]))

    def recent_note_sources(self, book_id, start, cutoff, position):
        """Return saved notes and replies in the visit, bounded by the read position."""
        self.initialize()
        with self._database() as db:
            rows = db.execute("""
                SELECT a.id AS source_id,a.id AS annotation_id,'annotation' AS source_type,
                       a.book_id,a.author,a.end_offset AS position,a.updated_at AS created_at,
                       a.note AS text,a.quote,a.source_message_id
                FROM reading_annotations a WHERE a.book_id=? AND a.end_offset<=?
                  AND a.updated_at<=? AND (? IS NULL OR a.updated_at>=?) AND trim(a.note)<>''
                UNION ALL
                SELECT r.id,a.id,'annotation_reply',a.book_id,r.author,a.end_offset,r.created_at,
                       r.text,a.quote,r.source_message_id
                FROM reading_annotation_replies r JOIN reading_annotations a ON a.id=r.annotation_id
                WHERE a.book_id=? AND a.end_offset<=? AND r.created_at<=? AND (? IS NULL OR r.created_at>=?)
                ORDER BY created_at DESC
            """, (book_id, position, cutoff, start, start, book_id, position, cutoff, start, start))
            return [{**dict(row), "space": "reading", "conversation_id": "reading-" + book_id,
                     "speaker": "Sienna" if row["author"] == "sienna" else "Lucien"} for row in rows]

    def related(
        self, current_book_id: str | None, query: str, *, limit: int = 6, include_discussion: bool = True,
        include_current_notes: bool = False, current_position: int | None = None,
        as_of: str | None = None, semantic: dict[str, float] | None = None, read_only: bool = False,
    ) -> list[dict[str, object]]:
        """Retrieve traceable cross-book evidence from this SQLite file only."""
        if current_book_id:
            self._valid_id(current_book_id)
        self.initialize()
        excluded = current_book_id or ""
        terms = _search_terms(query)
        semantic = semantic or {}
        if not terms and not semantic:
            return []
        candidates: list[dict[str, object]] = []
        with self._database() as db:
            note_scope = """
                (?='' OR a.book_id<>? OR ?) AND a.end_offset<=b.position
                AND (? IS NULL OR a.book_id<>? OR a.end_offset<=?)
            """
            scope = (excluded, excluded, include_current_notes, current_position, excluded, current_position)
            predicate, values = fts_filter(db, "reading_annotations", ("quote", "note"), "a", terms, read_only=read_only)
            annotation_rows = db.execute(
                "SELECT a.id,a.book_id,b.title,a.end_offset,a.quote,a.note,a.author,a.created_at,a.source_message_id "
                "FROM reading_annotations a JOIN reading_books b ON b.id=a.book_id "
                f"WHERE {note_scope} AND (? IS NULL OR a.updated_at<=?) "
                f"AND ({predicate} OR a.id IN (SELECT value FROM json_each(?)))",
                (*scope, as_of, as_of, *values, json.dumps([
                    key.removeprefix("annotation:") for key in semantic if key.startswith("annotation:")
                ])),
            ).fetchall()
            for row in annotation_rows:
                text = f"{row['quote']}\n{row['note']}"
                score = _term_score(text, terms) + 8 * semantic.get("annotation:" + row["id"], 0)
                if score:
                    candidates.append({
                        "type": "annotation", "source_id": row["id"], "book_id": row["book_id"],
                        "book_title": row["title"], "position": row["end_offset"],
                        "speaker": row["author"], "created_at": row["created_at"],
                        "annotation_id": row["id"], "source_message_id": row["source_message_id"],
                        "text": text[:700], "score": score + 2,
                    })
            predicate, values = fts_filter(db, "reading_annotation_replies", ("text",), "r", terms, read_only=read_only)
            reply_rows = db.execute(
                "SELECT r.id,r.annotation_id,a.book_id,b.title,a.end_offset,r.author,r.text,r.created_at,r.source_message_id "
                "FROM reading_annotation_replies r "
                "JOIN reading_annotations a ON a.id=r.annotation_id "
                "JOIN reading_books b ON b.id=a.book_id "
                f"WHERE {note_scope} AND (? IS NULL OR r.created_at<=?) "
                f"AND ({predicate} OR r.id IN (SELECT value FROM json_each(?)))",
                (*scope, as_of, as_of, *values, json.dumps([
                    key.removeprefix("annotation_reply:") for key in semantic if key.startswith("annotation_reply:")
                ])),
            ).fetchall()
            for row in reply_rows:
                score = _term_score(str(row["text"]), terms) + 8 * semantic.get("annotation_reply:" + row["id"], 0)
                if score:
                    candidates.append({
                        "type": "annotation_reply", "source_id": row["id"], "book_id": row["book_id"],
                        "book_title": row["title"], "position": row["end_offset"],
                        "annotation_id": row["annotation_id"], "speaker": row["author"],
                        "source_message_id": row["source_message_id"],
                        "created_at": row["created_at"], "text": str(row["text"])[:700], "score": score + 1,
                    })
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if include_discussion and "messages" in tables:
                message_columns = {row[1] for row in db.execute("PRAGMA table_info(messages)")}
                source_text = (
                    "COALESCE(source.turn_context,source.text,m.turn_context,m.text)"
                    if "turn_context" in message_columns else "COALESCE(source.text,m.text)"
                )
                predicate, values = fts_filter(db, "messages", ("text",), "m", terms, read_only=read_only)
                succeeded = "m.reply_status='succeeded'" if "reply_status" in message_columns else "1"
                message_rows = db.execute(
                    "SELECT m.id,m.role,m.sender_id,m.text,m.reply_to_message_id,b.id AS book_id,b.title,b.position,"
                    f"{source_text} AS source_text FROM messages m "
                    "JOIN reading_books b ON m.conversation_id='reading-' || b.id "
                    "LEFT JOIN messages source ON source.id=m.reply_to_message_id "
                    f"WHERE (?='' OR b.id<>?) AND {succeeded} "
                    f"AND (m.role='assistant' OR m.sender_id='sienna') AND {predicate}", (excluded, excluded, *values),
                )
                for row in message_rows:
                    value = str(row["text"])
                    if row["role"] == "user":
                        value = value.split("\n【Sienna 的话】\n", 1)[-1]
                    if value.lstrip().startswith("{") and '\"action\"' in value[:80]:
                        continue
                    source_text = str(row["source_text"] or row["text"])
                    match = re.search(r"已读进度：(\d+)/", source_text)
                    if match is None and value.startswith("书名：") and "【已读原文开始】" in value:
                        continue
                    position = int(match.group(1)) if match else None
                    if position is not None and position > int(row["position"]):
                        continue
                    score = _term_score(value, terms)
                    if score:
                        candidates.append({
                            "type": "discussion", "source_id": int(row["id"]), "book_id": row["book_id"],
                            "book_title": row["title"], "position": position,
                            "speaker": "lucien" if row["role"] == "assistant" else "sienna",
                            "text": value[-700:], "score": score,
                        })
            for term in terms[:5]:
                fragment_rows = db.execute(
                    "SELECT id,title,position,updated_at,instr(substr(content,1,position),?) AS hit,"
                    "substr(substr(content,1,position),max(1,instr(substr(content,1,position),?)-180),520) AS snippet "
                    "FROM reading_books WHERE (?='' OR id<>?) AND position>0 "
                    "AND instr(substr(content,1,position),?)>0 ORDER BY updated_at DESC LIMIT 8",
                    (term, term, excluded, excluded, term),
                ).fetchall()
                for row in fragment_rows:
                    score = _term_score(str(row["snippet"]), terms)
                    if score:
                        candidates.append({
                            "type": "passage", "source_id": f"{row['id']}:{int(row['hit']) - 1}", "book_id": row["id"],
                            "book_title": row["title"], "position": int(row["hit"]) - 1,
                            "speaker": "book", "created_at": row["updated_at"], "text": str(row["snippet"]), "score": score,
                        })
        unique: dict[tuple[str, object], dict[str, object]] = {}
        for item in candidates:
            key = (str(item["type"]), item["source_id"])
            if key not in unique or item["score"] > unique[key]["score"]:
                unique[key] = item
        ranked = sorted(unique.values(), key=lambda item: (-item["score"], str(item["book_title"])))
        return [item for item in ranked if item["score"] >= 2][:max(1, min(limit, 10))]

    def related_any(self, query: str, *, limit: int = 6) -> list[dict[str, object]]:
        return self.related(None, query, limit=limit)

    def source(
        self, source_type: str, source_id: str, book_id: str = "",
    ) -> dict[str, object] | None:
        """Resolve model-selected reading evidence back to canonical SQLite content."""
        self.initialize()
        with self._database() as db:
            if source_type == "annotation":
                row = db.execute(
                    "SELECT a.id,a.book_id,b.title,a.end_offset,a.quote,a.note,a.author,a.created_at "
                    "FROM reading_annotations a JOIN reading_books b ON b.id=a.book_id "
                    "WHERE a.id=? AND a.end_offset<=b.position", (source_id,),
                ).fetchone()
                if row:
                    return {
                        "source_type": "annotation", "source_id": row["id"],
                        "space": "reading", "book_id": row["book_id"],
                        "book_title": row["title"], "position": row["end_offset"],
                        "annotation_id": row["id"], "created_at": row["created_at"],
                        "speaker": "Sienna" if row["author"] == "sienna" else "Lucien",
                        "text": f"{row['quote']}\n{row['note']}".strip()[:900],
                    }
            elif source_type == "annotation_reply":
                row = db.execute(
                    "SELECT r.id,r.annotation_id,a.book_id,b.title,a.end_offset,r.author,r.text,r.created_at "
                    "FROM reading_annotation_replies r "
                    "JOIN reading_annotations a ON a.id=r.annotation_id "
                    "JOIN reading_books b ON b.id=a.book_id "
                    "WHERE r.id=? AND a.end_offset<=b.position", (source_id,),
                ).fetchone()
                if row:
                    return {
                        "source_type": "annotation_reply", "source_id": row["id"],
                        "space": "reading", "book_id": row["book_id"],
                        "book_title": row["title"], "position": row["end_offset"],
                        "annotation_id": row["annotation_id"], "created_at": row["created_at"],
                        "speaker": "Sienna" if row["author"] == "sienna" else "Lucien",
                        "text": str(row["text"])[:900],
                    }
            elif source_type == "passage" and ":" in source_id:
                source_book, raw_position = source_id.rsplit(":", 1)
                if raw_position.isdecimal() and (not book_id or book_id == source_book):
                    row = db.execute(
                        "SELECT id,title,content,position FROM reading_books WHERE id=?",
                        (source_book,),
                    ).fetchone()
                    position = int(raw_position)
                    if row and 0 <= position <= int(row["position"]):
                        text = str(row["content"])
                        return {
                            "source_type": "passage", "source_id": source_id,
                            "space": "reading", "book_id": row["id"],
                            "book_title": row["title"], "position": position,
                            "speaker": "原文", "text": text[max(0, position - 180):min(position + 340, int(row["position"]))],
                        }
        return None

    def reserve_auto(self, book_id: str, position: int, *, now: float | None = None) -> bool:
        self._valid_id(book_id)
        self.initialize()
        current = time.time() if now is None else now
        # Atomic compare-and-update: concurrent browser tabs cannot generate a flood.
        with self._database() as db:
            cursor = db.execute(
                """UPDATE reading_books
                   SET last_auto_at=?,last_auto_position=?
                   WHERE id=? AND active=1 AND position>=? AND (? - manual_at)>=180
                     AND (? - last_auto_at)>=120
                     AND (last_auto_position<0 OR abs(?-last_auto_position)>=400)
                     AND ?>=200""",
                (current, position, book_id, position, current, current, position, position),
            )
            return cursor.rowcount == 1

    def reserve_annotation_event(
        self, book_id: str, annotation_id: str, event_id: str,
    ) -> bool:
        """Atomically reserve one user-authored annotation event."""
        self._valid_id(book_id)
        self._valid_id(annotation_id)
        value = event_id.strip()
        if not value or len(value) > 160:
            raise ReadingError("批注事件编号无效")
        self.initialize()
        with self._database() as db:
            exists = db.execute(
                "SELECT 1 FROM reading_annotations WHERE id=? AND book_id=?",
                (annotation_id, book_id),
            ).fetchone()
            if exists is None:
                raise LookupError("批注不存在")
            cursor = db.execute(
                "INSERT OR IGNORE INTO reading_annotation_events"
                "(event_id,book_id,annotation_id,created_at) VALUES (?,?,?,?)",
                (value, book_id, annotation_id, _now()),
            )
        return cursor.rowcount == 1

    def release_annotation_event(self, event_id: str) -> None:
        if not event_id:
            return
        self.initialize()
        with self._database() as db:
            db.execute("DELETE FROM reading_annotation_events WHERE event_id=?", (event_id,))
