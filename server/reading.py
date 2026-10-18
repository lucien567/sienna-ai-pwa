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

MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_COVER_BYTES = 1024 * 1024
MAX_BOOK_CHARS = 1_200_000
MAX_EPUB_UNCOMPRESSED = 24 * 1024 * 1024
_BOOK_ID = re.compile(r"^[0-9a-f]{32}$")
_BREAK_TAGS = {"p", "div", "br", "section", "article", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote"}


class ReadingError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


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
                db.execute("CREATE INDEX IF NOT EXISTS reading_annotations_book ON reading_annotations(book_id,start_offset)")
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
                "SELECT id,start_offset,end_offset,quote,note,created_at,updated_at "
                "FROM reading_annotations WHERE book_id=? ORDER BY start_offset LIMIT 1000", (book_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def save_annotation(self, book_id: str, start: int, end: int, quote: str, note: str) -> dict[str, object]:
        book = self.get(book_id)
        if not (0 <= start < end <= len(book["content"])) or end - start > 2000:
            raise ReadingError("划线范围无效（最多2000字）")
        if str(book["content"])[start:end] != quote:
            raise ReadingError("原文位置已变化，请重新选择")
        if len(note) > 3000:
            raise ReadingError("批注不能超过3000字")
        annotation_id = uuid.uuid4().hex
        now = _now()
        with self._database() as db:
            db.execute(
                "INSERT INTO reading_annotations(id,book_id,start_offset,end_offset,quote,note,created_at,updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)", (annotation_id, book_id, start, end, quote, note, now, now)
            )
        return {"id": annotation_id, "start_offset": start, "end_offset": end,
                "quote": quote, "note": note, "created_at": now, "updated_at": now}

    def edit_annotation(self, book_id: str, annotation_id: str, note: str) -> None:
        self._valid_id(annotation_id)
        self.get(book_id, include_content=False)
        if len(note) > 3000:
            raise ReadingError("批注不能超过3000字")
        with self._database() as db:
            cursor = db.execute(
                "UPDATE reading_annotations SET note=?,updated_at=? WHERE id=? AND book_id=?",
                (note, _now(), annotation_id, book_id)
            )
        if not cursor.rowcount:
            raise LookupError("批注不存在")

    def remove_annotation(self, book_id: str, annotation_id: str) -> None:
        self._valid_id(annotation_id)
        self.get(book_id, include_content=False)
        with self._database() as db:
            cursor = db.execute("DELETE FROM reading_annotations WHERE id=? AND book_id=?",
                                (annotation_id, book_id))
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
                     AND (last_auto_position<0 OR ?-last_auto_position>=400)
                     AND ?>=200""",
                (current, position, book_id, position, current, current, position, position),
            )
            return cursor.rowcount == 1
