"""Authenticated local Streamable HTTP access to the existing reading library."""
import hmac
import os
from pathlib import Path

import uvicorn
from mcp.server.fastmcp import FastMCP
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import PlainTextResponse

from server.reading import ReadingLibrary


def create_app(db_path: str | Path, token: str):
    if not token or len(token) < 32 or not token.isascii():
        raise ValueError("READING_MCP_TOKEN must be at least 32 ASCII characters")
    library = ReadingLibrary(db_path)
    mcp = FastMCP("共读", stateless_http=True, json_response=True)

    @mcp.tool()
    def bookshelf() -> list[dict]:
        """列出书架和各书阅读进度（最多100本）。"""
        return library.list_books()

    @mcp.tool()
    def reading_progress(book_id: str) -> dict:
        """查询一本书的阅读位置和长度；位置是 Unicode 字符偏移。"""
        book = library.get(book_id, include_content=False)
        return {key: book[key] for key in ("id", "title", "position", "length", "active")}

    @mcp.tool()
    def table_of_contents(book_id: str) -> list[dict]:
        """查询目录及各章的字符偏移。"""
        return library.get(book_id, include_content=False)["toc"]

    @mcp.tool()
    def read_text(book_id: str, start: int, length: int = 2000) -> dict:
        """从指定 Unicode 字符偏移读取原文，每次最多 4000 字符。"""
        if start < 0 or not 1 <= length <= 4000:
            raise ValueError("start 必须非负，length 必须在 1 到 4000 之间")
        book = library.get(book_id)
        if start > len(book["content"]):
            raise ValueError("start 超出正文长度")
        return {"book_id": book_id, "start": start, "end": min(start + length, book["length"]),
                "text": book["content"][start:start + length]}

    @mcp.tool()
    def search_books(query: str) -> list[dict]:
        """跨书搜索已读原文、批注和共读记录，不搜索未读内容。"""
        return library.related_any(query)

    @mcp.tool()
    def read_annotations(book_id: str) -> list[dict]:
        """读取一本书的批注及回复。"""
        return library.annotations(book_id)

    @mcp.tool()
    def write_annotation(book_id: str, start: int, end: int, quote: str, note: str, color: str = "blue") -> dict:
        """以 Lucien 身份为指定原文写批注；偏移按 Unicode 字符计算，quote 必须与原文完全一致。"""
        return library.save_annotation(book_id, start, end, quote, note, author="lucien", color=color)

    app = mcp.streamable_http_app()

    async def authenticate(request, call_next):
        supplied = request.headers.get("authorization", "")
        expected = "Bearer " + token
        if not supplied.isascii() or not hmac.compare_digest(supplied, expected):
            return PlainTextResponse("Unauthorized", status_code=401, headers={"WWW-Authenticate": "Bearer"})
        return await call_next(request)

    app.add_middleware(BaseHTTPMiddleware, dispatch=authenticate)
    return app


def main():
    token = os.environ.get("READING_MCP_TOKEN", "")
    db_path = os.environ.get("SIENNA_DB_PATH", "")
    if not db_path:
        raise SystemExit("Set SIENNA_DB_PATH to the local SQLite database path")
    uvicorn.run(create_app(db_path, token), host="127.0.0.1", port=18111, proxy_headers=False)


if __name__ == "__main__":
    main()
