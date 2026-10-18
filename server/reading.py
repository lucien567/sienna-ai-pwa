"""Private co-reading library: bounded TXT/Markdown/EPUB imports and SQLite progress.

Book text is stored only in the existing local SQLite database, never in web/.
The caller must pass requests through the existing /relay/ cookie middleware.
"""
from __future__ import annotations

import io
import posixpath
import re
import sqlite3
import threading
import time
import uuid
import zipfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

MAX_UPLOAD_BYTES = 8 * 1024 * 1024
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

    def initialize(self) -> None:
        if self._initialized:
            return
        with self._lock:
            if self._initialized:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._connect() as db:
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
            "format": row["format"],
            "length": len(row["content"]),
            "position": row["position"],
            "active": bool(row["active"]),
            "conversation_id": f"reading-{row['id']}",
            "updated_at": row["updated_at"],
        }
        if include_content:
            result["content"] = row["content"]
        return result

    def add(self, filename: str, payload: bytes) -> dict[str, object]:
        title, format_name, content = parse_book(filename, payload)
        self.initialize()
        book_id = uuid.uuid4().hex
        now = _now()
        with self._connect() as db:
            db.execute(
                "INSERT INTO reading_books (id,title,format,content,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                (book_id, title, format_name, content, now, now),
            )
        return self.get(book_id, include_content=False)

    def list_books(self) -> list[dict[str, object]]:
        self.initialize()
        with self._connect() as db:
            rows = db.execute("SELECT * FROM reading_books ORDER BY updated_at DESC LIMIT 100").fetchall()
        return [self._public(row) for row in rows]

    def get(self, book_id: str, *, include_content: bool = True) -> dict[str, object]:
        self._valid_id(book_id)
        self.initialize()
        with self._connect() as db:
            row = db.execute("SELECT * FROM reading_books WHERE id=?", (book_id,)).fetchone()
        if row is None:
            raise LookupError("这本书不存在")
        return self._public(row, include_content)

    def delete(self, book_id: str) -> None:
        self.get(book_id, include_content=False)
        with self._connect() as db:
            db.execute("DELETE FROM reading_books WHERE id=?", (book_id,))

    def update_position(self, book_id: str, position: int) -> dict[str, object]:
        book = self.get(book_id, include_content=False)
        if position < 0 or position > int(book["length"]):
            raise ReadingError("阅读位置无效")
        with self._connect() as db:
            db.execute("UPDATE reading_books SET position=?, updated_at=? WHERE id=?", (position, _now(), book_id))
        return self.get(book_id, include_content=False)

    def set_active(self, book_id: str, active: bool) -> dict[str, object]:
        self.get(book_id, include_content=False)
        with self._connect() as db:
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
        with self._connect() as db:
            cursor = db.execute(
                """UPDATE reading_books
                   SET last_auto_at=?,last_auto_position=?
                   WHERE id=? AND active=1 AND position>=?
                     AND (? - last_auto_at)>=120
                     AND (last_auto_position<0 OR ?-last_auto_position>=400)
                     AND ?>=200""",
                (current, position, book_id, position, current, position, position),
            )
            return cursor.rowcount == 1
