import json
import tempfile
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from server.reading import ReadingLibrary
from server.reading_mcp import create_app


class ReadingMcpTest(unittest.TestCase):
    def test_http_auth_and_tools_use_existing_library(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "reading.db"
            library = ReadingLibrary(path)
            text = "# 开篇\n共同阅读，珍惜自由。"
            book = library.add("book.md", text.encode())
            library.update_position(book["id"], len(text))
            library.save_annotation(book["id"], 5, 9, text[5:9], "珍惜自由")
            token = "a" * 40
            with TestClient(create_app(path, token), base_url="http://127.0.0.1:18111") as client:
                headers = {"Authorization": "Bearer " + token, "Accept": "application/json, text/event-stream"}
                self.assertEqual(client.post("/mcp", json={}).status_code, 401)
                self.assertEqual(client.post("/mcp", headers={"Authorization": "Bearer wrong"}, json={}).status_code, 401)

                def rpc(method, params=None):
                    response = client.post("/mcp", headers=headers, json={
                        "jsonrpc": "2.0", "id": 1, "method": method, "params": params or {},
                    })
                    self.assertEqual(response.status_code, 200, response.text)
                    return response.json()["result"]

                initialized = rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                                  "clientInfo": {"name": "test", "version": "1"}})
                self.assertEqual(initialized["serverInfo"]["name"], "共读")
                names = {tool["name"] for tool in rpc("tools/list")["tools"]}
                self.assertEqual(names, {"bookshelf", "reading_progress", "table_of_contents", "read_text", "search_books", "read_annotations"})

                def call(name, arguments):
                    result = rpc("tools/call", {"name": name, "arguments": arguments})
                    self.assertFalse(result.get("isError"), result)
                    value = result.get("structuredContent")
                    if value is None:
                        value = json.loads(result["content"][0]["text"])
                    return value.get("result", value) if isinstance(value, dict) else value

                self.assertEqual(call("bookshelf", {})[0]["id"], book["id"])
                self.assertEqual(call("reading_progress", {"book_id": book["id"]})["position"], len(text))
                self.assertEqual(call("table_of_contents", {"book_id": book["id"]})[0]["title"], "开篇")
                self.assertEqual(call("read_text", {"book_id": book["id"], "start": 0, "length": 5})["text"], text[:5])
                self.assertTrue(call("search_books", {"query": "珍惜自由"}))
                self.assertEqual(call("read_annotations", {"book_id": book["id"]})[0]["note"], "珍惜自由")
                error = rpc("tools/call", {"name": "read_text", "arguments": {"book_id": book["id"], "start": -1}})
                self.assertTrue(error["isError"])

    def test_token_is_required(self):
        for token in ("", "short", "字" * 40):
            with self.assertRaises(ValueError):
                create_app("unused.db", token)


if __name__ == "__main__":
    unittest.main()
