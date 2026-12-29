import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from server.capabilities import (
    BY_ID, EXECUTE, READ_SKILL, CapabilityError, call_chat_tool,
    center_catalog, chat_tools, compact_directory, read_skill, save_skill_note,
)
from server.codex_chat import _codex_events, build_codex_command
from server.model_calls import call_scope
from server.integrations import LocalExecutor
from server.model_input import ModelInput
from server.memory_tags import MEMORY_WRITING_RULES
from server.native_memory_tools import tool_catalog
from server.space_context import SpaceContinuity
from server.storage import ChatStorage
from server.web_tools import WebToolError, extract_page, fetch_page, parse_search_json, search_web


class CapabilityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.storage = ChatStorage(self.root / "test.db")
        self.continuity = SpaceContinuity(self.storage, None)

    def test_registry_reuses_native_definitions_and_keeps_external_tools_scoped(self):
        tools = chat_tools(self.continuity)
        self.assertEqual(tools[:3], tool_catalog(self.continuity))
        self.assertEqual([tool["name"] for tool in tools[3:]], [READ_SKILL, EXECUTE])
        self.assertEqual(chat_tools(self.continuity), tools)
        self.assertNotIn("workroom_command", compact_directory())
        self.assertNotIn("reading_mcp", compact_directory())
        catalog = center_catalog(self.continuity, {"voice": "disabled"})
        self.assertEqual(next(c for c in catalog["capabilities"] if c["id"] == "voice")["status"], "disabled")
        self.assertEqual({item["id"] for item in catalog["skills"]}, set(BY_ID))
        self.assertIn("web_search", compact_directory())
        self.assertIn("web_fetch", compact_directory())
        self.assertEqual(next(item for item in catalog["capabilities"] if item["id"] == "web_search")["skill"], "web_search")
        self.assertEqual(len([item for item in catalog["tools"] if item["scope"] == "reading_mcp"]), 7)
        self.assertEqual(len([item for item in catalog["tools"] if item["scope"] == "workroom"]), 2)

    async def test_permission_validation_and_editable_notes(self):
        original = self.continuity.create_memory("灯塔依然明亮")
        archived = self.continuity.create_memory("灯塔的归档记录")
        self.storage.set_memory_management(archived["id"], archived=True)
        prefix = compact_directory()
        save_skill_note(self.storage, "memory_lookup", "仅按需查看测试记录")
        self.assertEqual(compact_directory(), prefix)
        skill = json.loads(await call_chat_tool(self.continuity, READ_SKILL, {"skill": "memory_lookup"}))
        self.assertEqual(skill["status"], "succeeded")
        self.assertEqual(skill["result"]["user_note"], "仅按需查看测试记录")
        self.assertEqual([op["id"] for op in skill["result"]["operations"]], ["memory.search", "memory.read"])
        result = json.loads(await call_chat_tool(self.continuity, EXECUTE, {
            "capability": "memory.search", "arguments": {"query": "灯塔"},
        }))
        self.assertEqual([item["id"] for item in result["result"]], [original["id"]])
        for args, status in (
            ({"capability": "shell", "arguments": {"command": "echo bad"}}, "unavailable"),
            ({"capability": "memory.read", "arguments": {"memory_id": True}}, "failed"),
            ({"capability": "memory.read", "arguments": {"memory_id": archived["id"]}}, "unavailable"),
            ({"capability": "memory.read", "arguments": {"memory_id": original["id"], "extra": 1}}, "failed"),
        ):
            with self.assertRaises(CapabilityError) as caught:
                await call_chat_tool(self.continuity, EXECUTE, args)
            self.assertEqual(caught.exception.status, status)
        with self.assertRaises(CapabilityError):
            await call_chat_tool(self.continuity, READ_SKILL, {"skill": "workroom"})
        with self.assertRaises(CapabilityError):
            await call_chat_tool(None, READ_SKILL, {"skill": "memory_lookup"})
        with self.assertRaises(ValueError):
            save_skill_note(self.storage, "workroom", "not permitted")
        # Reopen the database and verify the editable part is persisted separately.
        self.assertEqual(read_skill(ChatStorage(self.storage.path), "memory_lookup")["user_note"], "仅按需查看测试记录")

    async def test_public_web_tools_share_schema_and_return_real_bounded_results(self):
        skill = json.loads(await call_chat_tool(self.continuity, READ_SKILL, {"skill": "web_search"}))
        self.assertEqual(skill["result"]["operations"][0]["id"], "web.search")
        with patch("server.capabilities.search_web", return_value={
            "query": "旧港口", "engine": "searxng", "source": "https://searxng.world/search",
            "results": [{"title": "灯塔", "url": "https://example.com/light", "snippet": "旧港口资料"}],
        }) as search:
            result = json.loads(await call_chat_tool(self.continuity, EXECUTE, {
                "capability": "web.search", "arguments": {"query": "旧港口", "max_results": 3},
            }))
            self.assertEqual(result["status"], "succeeded")
            self.assertEqual(result["result"]["results"][0]["url"], "https://example.com/light")
            search.assert_called_once_with("旧港口", 3)
        with patch("server.capabilities.fetch_page", return_value={
            "source": "https://example.com/a", "title": "示例", "text": "正文", "truncated": False,
        }) as fetch:
            result = json.loads(await call_chat_tool(self.continuity, EXECUTE, {
                "capability": "web_fetch", "arguments": {"url": "https://example.com/a", "max_chars": 600},
            }))
            self.assertEqual(result["result"]["title"], "示例")
            fetch.assert_called_once_with("https://example.com/a", 600)
        with patch("server.capabilities.fetch_page", side_effect=WebToolError("不允许访问本地或内网地址")):
            with self.assertRaises(CapabilityError) as caught:
                await call_chat_tool(self.continuity, EXECUTE, {
                    "capability": "web.fetch", "arguments": {"url": "http://127.0.0.1/"},
                })
            self.assertEqual(str(caught.exception), "不允许访问本地或内网地址")
            self.assertEqual(caught.exception.status, "failed")
        with self.assertRaises(CapabilityError):
            await call_chat_tool(self.continuity, EXECUTE, {
                "capability": "web.fetch", "arguments": {"url": "https://example.com", "max_chars": 999999},
            })

    async def test_public_web_tool_sources_reach_observe_sources_in_chat_tool_loop(self):
        seen = []
        with patch("server.capabilities.search_web", return_value={
            "query": "旧港口", "engine": "searxng", "source": "https://searxng.world/search",
            "results": [{"title": "灯塔", "url": "https://example.com/light", "snippet": "摘要"}],
        }):
            with call_scope("chat", "main", storage=self.storage, observe_sources=seen.append):
                result = json.loads(await call_chat_tool(self.continuity, EXECUTE, {
                    "capability": "web.search", "arguments": {"query": "旧港口"},
                }))
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(seen[0][0]["url"], "https://example.com/light")

    def test_web_parsers_extract_search_and_page_with_limits(self):
        payload = {
            "query": "猫咪", "results": [
                {"title": "猫咪的健康与营养", "url": "https://example.com/cat", "content": "真实摘要"},
                {"title": "无关内容", "url": "https://example.com/other", "content": "其他摘要"},
                {"title": "重复", "url": "https://example.com/cat", "content": "重复摘要"},
            ],
        }
        self.assertEqual(parse_search_json(payload, "猫咪"), [
            {"title": "猫咪的健康与营养", "url": "https://example.com/cat", "snippet": "真实摘要"},
        ])
        for bad, message in (
            ({"query": "猫咪", "results": [{"title": "无关内容", "url": "https://example.com"}], "content": ""}, "不相关"),
            ({"query": "哈利·波特", "results": payload["results"]}, "不匹配"),
            ([], "异常结果"),
        ):
            with self.assertRaises(WebToolError) as caught:
                parse_search_json(bad, "猫咪")
            self.assertIn(message, str(caught.exception))
        for data, message in ((b"<html>captcha</html>", "无法解析"), (b"not json", "无法解析")):
            with patch("server.web_tools._request", return_value=("https://searxng.world/search", "application/json",
                                                                  "utf-8", data, False)):
                with self.assertRaises(WebToolError) as caught:
                    search_web("猫咪")
                self.assertIn(message, str(caught.exception))
        with patch("server.web_tools._request", side_effect=WebToolError("网页内容类型不受支持")):
            with self.assertRaises(WebToolError) as caught:
                search_web("猫咪")
            self.assertIn("异常页面", str(caught.exception))
        with patch("server.web_tools._request", return_value=(
            "https://searxng.world/search", "application/json", "utf-8",
            json.dumps(payload, ensure_ascii=False).encode(), False,
        )) as request:
            result = search_web("猫咪", 5)
            self.assertEqual(result["engine"], "searxng")
            self.assertEqual(result["results"][0]["title"], "猫咪的健康与营养")
            self.assertEqual(request.call_args.args[0], "https://searxng.world/search?q=%E7%8C%AB%E5%92%AA&format=json")
            self.assertEqual(request.call_args.kwargs["allowed_types"], {"application/json"})
        page = extract_page(
            '<html><head><title> 示例 页面 </title><script>ignore()</script></head>'
            '<body><nav>导航</nav><main><h1>标题</h1><p>第一段</p><p>第二段 ' + "长" * 900 + '</p></main></body></html>',
            "text/html", "https://example.com/page", max_chars=700,
        )
        self.assertEqual(page["title"], "示例 页面")
        self.assertIn("第一段", page["text"])
        self.assertNotIn("ignore", page["text"])
        self.assertNotIn("导航", page["text"])
        self.assertTrue(page["truncated"])
        self.assertLessEqual(len(page["text"]), 700)
        for url in ("http://127.0.0.1:18788/", "http://localhost/", "http://10.0.0.1/", "http://169.254.169.254/",
                    "file:///etc/passwd", "https://user:pass@example.com/"):
            with self.assertRaises(WebToolError):
                fetch_page(url)
        with patch("server.web_tools._resolve_public", return_value=[("2606:4700::1111", 443, 2, 1)]), \
             patch("server.web_tools.socket.create_connection") as connect, \
             patch("server.web_tools.http.client.HTTPSConnection") as https, \
             patch("server.web_tools.ssl.create_default_context") as tls:
            response = https.return_value.getresponse.return_value
            response.status = 200
            response.getheader.side_effect = lambda name: "text/html" if name == "Content-Type" else None
            response.headers.get_content_charset.return_value = "utf-8"
            response.read.side_effect = [b"<title>T</title><p>body</p>", b""]
            result = fetch_page("https://example.com/")
            self.assertEqual(result["title"], "T")
            https.return_value.connect()
            self.assertEqual(connect.call_args.args[0], ("2606:4700::1111", 443))
            tls.assert_called_once_with()

    async def test_api_requests_keep_tools_prefix_and_results_in_the_current_loop(self):
        self.continuity.create_memory("灯塔")
        for provider in ("anthropic_compatible", "openai_compatible"):
            with self.subTest(provider=provider):
                anthropic = provider == "anthropic_compatible"
                requests = []

                async def request(_url, *, body, **_kwargs):
                    requests.append(copy.deepcopy(body))
                    index = len(requests)
                    if index in (1, 2, 3):
                        name, arguments = [
                            (READ_SKILL, {"skill": "memory_lookup"}),
                            (EXECUTE, {"capability": "memory.read", "arguments": {"memory_id": "wrong"}}),
                            (EXECUTE, {"capability": "memory.search", "arguments": {"query": "灯塔"}}),
                        ][index - 1]
                        if anthropic:
                            return {"content": [{"type": "tool_use", "id": str(index), "name": name, "input": arguments}],
                                    "stop_reason": "end_turn"}
                        return {"choices": [{"message": {"tool_calls": [{
                            "id": str(index), "type": "function",
                            "function": {"name": name, "arguments": json.dumps(arguments)},
                        }]}}]}
                    return ({"content": [{"type": "text", "text": "完成"}]} if anthropic else
                            {"choices": [{"message": {"content": "完成"}}]})

                executor = LocalExecutor(self.storage, self.root / (provider + ".json"), {provider: {
                    "base_url": "https://mock.test/v1", "api_key": "mock", "model": "mock", "stream_enabled": False,
                }}, request=request, space_continuity=self.continuity)
                fingerprints = []
                def job(dynamic):
                    return {"provider_id": provider, "_projection_observer": fingerprints.append,
                            "model_input": ModelInput(capsule={"text": "stable summary"}, application_context="stable rule " + MEMORY_WRITING_RULES,
                                quoted_context="", space_context="", history=({"id": 1, "role": "assistant", "text": "stable history"},),
                                current_message={"id": 2, "role": "user", "text": "hello"}, turn_data=dynamic)}
                save_skill_note(self.storage, "memory_lookup", "DETAIL_ONLY_SENTINEL")
                self.assertEqual((await executor.execute(job("time A")))["text"], "完成")
                save_skill_note(self.storage, "memory_lookup", "NEW_NOTE_SENTINEL")
                self.assertEqual((await executor.execute(job("time B")))["text"], "完成")
                initial, skill_result, failed_result, search_result, next_turn = requests
                self.assertEqual(initial["tools"], next_turn["tools"])
                system = initial["system"] if anthropic else initial["messages"][0]["content"]
                self.assertEqual(system.count(MEMORY_WRITING_RULES), 1)
                self.assertEqual([tool["name"] if anthropic else tool["function"]["name"] for tool in initial["tools"]],
                                 [tool["name"] for tool in chat_tools(self.continuity)])
                self.assertNotIn("DETAIL_ONLY_SENTINEL", json.dumps(initial))
                self.assertIn("DETAIL_ONLY_SENTINEL", json.dumps(skill_result))
                self.assertNotIn("DETAIL_ONLY_SENTINEL", json.dumps(next_turn))
                self.assertNotIn("NEW_NOTE_SENTINEL", json.dumps(next_turn))
                result = failed_result["messages"][-1]["content"]
                if anthropic:
                    self.assertTrue(result[0]["is_error"])
                    result = result[0]["content"]
                self.assertEqual(json.loads(result)["status"], "failed")
                self.assertIn("succeeded", json.dumps(search_result))
                keys = ("instructions", "tools", "summary", "history")
                for key in keys:
                    self.assertEqual(fingerprints[0]["context_fingerprints"][key], fingerprints[1]["context_fingerprints"][key])
                self.assertNotEqual(fingerprints[0]["context_fingerprints"]["turn_context"], fingerprints[1]["context_fingerprints"]["turn_context"])
                if anthropic:
                    for continuation in requests[1:4]:
                        self.assertEqual(initial["messages"], continuation["messages"][:len(initial["messages"])])
                    self.assertEqual(
                        [i for i, message in enumerate(initial["messages"]) if isinstance(message["content"], list) and message["content"][-1].get("cache_control")],
                        [0, 1],
                    )

    async def test_authenticated_center_and_skill_note_endpoint(self):
        from server import main
        from server.test_auth import asgi_request

        headers = {"Authorization": "Bearer test-capability-secret", "Content-Type": "application/json"}
        root = "/relay/app/capabilities"
        with (
            patch.object(main.relay_auth, "_secret", "test-capability-secret"),
            patch.object(main, "storage", self.storage),
            patch.object(main, "space_continuity", self.continuity),
            patch.object(main, "codex_cli_status", AsyncMock(return_value="ready")),
            patch.object(main, "codex_web_search_supported", return_value=True),
            patch.object(main.local_executor, "claude_cli_status", AsyncMock(return_value="unavailable")),
            patch.object(main.local_executor, "available_providers", AsyncMock(return_value={"openai_compatible"})),
            patch.object(main.local_executor, "has_native_web_search", side_effect=lambda provider: provider == "openai_compatible"),
            patch.object(main.action_service, "settings", return_value={
                "enabled": True, "other_actions_enabled": True, "proactive_enabled": False,
            }),
            patch.object(main.dream_service, "settings", return_value={"enabled": False}),
            patch.object(main.voice_service, "settings", return_value={"enabled": False, "default_id": "", "daily_limit": 0}),
        ):
            self.assertEqual((await asgi_request(main.app, "GET", root)).status_code, 401)
            center = await asgi_request(main.app, "GET", root, headers)
            self.assertEqual(center.status_code, 200)
            self.assertEqual(center.json()["channels"]["claude_code_cli"], "unavailable")
            search = next(c for c in center.json()["capabilities"] if c["id"] == "web_search")
            self.assertEqual(search["status"], "conditional")
            self.assertEqual(search["channel_states"], {
                "codex": "conditional", "openai_compatible": "conditional", "anthropic_compatible": "unavailable", "siwc": "unavailable",
            })
            self.assertEqual(search["native_channel_states"]["codex"], "available")
            self.assertEqual(search["native_channel_states"]["openai_compatible"], "conditional")
            self.assertEqual(search["native_channel_states"]["claude_code_cli"], "unavailable")
            fetch = next(c for c in center.json()["capabilities"] if c["id"] == "web_fetch")
            self.assertEqual(fetch["channels"], ["codex", "openai_compatible", "anthropic_compatible", "siwc"])
            self.assertEqual(fetch["channel_states"]["openai_compatible"], "conditional")
            self.assertEqual(fetch["channel_states"]["anthropic_compatible"], "unavailable")
            self.assertNotIn("claude_code_cli", fetch["channel_states"])
            self.assertEqual((await asgi_request(main.app, "GET", root + "/skills/web_search", headers)).status_code, 200)
            self.assertEqual((await asgi_request(main.app, "GET", root + "/skills/web_fetch", headers)).status_code, 200)
            self.assertEqual(next(c for c in center.json()["capabilities"] if c["id"] == "dreams")["status"], "disabled")
            path = root + "/skills/memory_lookup"
            self.assertEqual((await asgi_request(main.app, "PUT", path, body=b'{"note":"test"}')).status_code, 401)
            saved = await asgi_request(main.app, "PUT", path, headers, b'{"note":"test"}')
            self.assertEqual(saved.status_code, 200)
            detail = await asgi_request(main.app, "GET", path, headers)
            self.assertEqual(detail.json()["user_note"], "test")
            rejected = await asgi_request(main.app, "PUT", root + "/skills/workroom", headers, b'{"note":"test"}')
            self.assertEqual(rejected.status_code, 422)

    async def test_codex_and_claude_cli_advertise_only_supported_entries(self):
        captured = {}
        async def stream(command, **kwargs):
            captured.update(command=command, **kwargs)
            if False:
                yield
        with patch("server.codex_chat.stream_codex_app_server", stream), patch.dict("os.environ", {"CODEX_BIN": "codex-test"}):
            _ = [event async for event in _codex_events("prompt", space_continuity=self.continuity)]
            self.assertEqual(captured["dynamic_tools"], chat_tools(self.continuity))
            self.assertIn("mcp_servers={}", captured["command"])
            self.assertIn(READ_SKILL, " ".join(captured["command"]))
            value = json.loads(await captured["call_dynamic_tool"](READ_SKILL, {"skill": "memory_lookup"}))
            self.assertEqual(value["status"], "succeeded")
            self.assertNotIn(READ_SKILL, " ".join(build_codex_command()))
        calls = []
        async def process(args, *_):
            calls.append(args)
            return {"result": "ok", "session_id": "stub"}
        executor = LocalExecutor(self.storage, self.root / "cli.json", {"claude_code_cli": {"bin": "claude-test", "model": "mock"}},
                                 run_process=process, space_continuity=self.continuity)
        await executor.execute({"provider_id": "claude_code_cli", "text": "hello"})
        args = calls[0]
        self.assertIn("--strict-mcp-config", args)
        prompt = args[args.index("--append-system-prompt") + 1]
        self.assertNotIn(READ_SKILL, prompt)
        self.assertNotIn(EXECUTE, prompt)
        self.assertIn("小家输出能力", prompt)


if __name__ == "__main__":
    unittest.main()


class ChatSourceTests(unittest.IsolatedAsyncioTestCase):
    def test_sources_are_normalized_deduplicated_and_limited_to_real_web_urls(self):
        from server.chat_sources import merge_sources, normalize_sources, sources_from_native_payload, sources_from_web_item
        raw = [
            {"url": "https://example.com/a#section", "title": "第一篇", "site_name": "Example", "site_icon": "https://example.com/i.png", "published_at": "2026-01-02"},
            {"url": "https://example.com/a", "title": "重复"},
            {"url": "javascript:alert(1)", "title": "坏链接"},
            {"url": "https://www.example.org/b", "title": ""},
        ]
        self.assertEqual(normalize_sources(raw), [
            {"url": "https://example.com/a#section", "title": "第一篇", "site_name": "Example",
             "published_at": "2026-01-02", "source": "web", "site_icon": "https://example.com/i.png"},
            {"url": "https://www.example.org/b", "title": "example.org", "site_name": "example.org",
             "published_at": "", "source": "web"},
        ])
        merged = merge_sources(raw, [{"url": "https://www.example.org/c", "title": "第三篇", "source": "native"}])
        self.assertEqual([item["url"] for item in merged], ["https://example.com/a#section", "https://www.example.org/b", "https://www.example.org/c"])
        native = {"server_tool_calls": [{"calls": [{"kind": "search", "status": "completed", "action": {"sources": [
            {"url": "https://example.com/n", "title": "原生", "site_name": "站点", "published_at": "2026-02-03"},
        ]}}]}], "annotations": [{"type": "url_citation", "url_citation": {"url": "https://example.com/c", "title": "引用"}}]}
        self.assertEqual([item["url"] for item in sources_from_native_payload(native)], ["https://example.com/n", "https://example.com/c"])
        web_item = {"type": "webSearch", "results": [{"url": "https://example.com/w", "title": "网页搜索"}]}
        self.assertEqual(sources_from_web_item(web_item)[0]["url"], "https://example.com/w")
        self.assertEqual(sources_from_native_payload(web_item)[0]["url"], "https://example.com/w")

    async def test_chat_reply_sources_persist_and_survive_history_reload(self):
        from server.events import EventHub
        from server.replies import ReplyCoordinator, public_message
        from server.attachments import AttachmentStore

        class Executor:
            async def available_providers(self): return {"openai_compatible"}
            def chat_settings(self, _): return {"stream_enabled": False}
            async def execute(self, job):
                return {"text": "已查资料。", "route": {"provider_id": "openai_compatible", "profile_id": "", "model": "mock"},
                        "_sources": [{"url": "https://example.com/reply", "title": "回复来源", "source": "native"}]}
            async def notify_reply(self, *_): pass

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            storage = ChatStorage(root / "relay.db")
            attachments = AttachmentStore(root / "uploads", 1024)
            async def codex(*_): return {"text": "ok"}
            coordinator = ReplyCoordinator(storage, attachments, EventHub(), Executor(), codex)
            await coordinator.submit("main", "sienna", "codex", "openai_compatible", "查一下", [])
            await coordinator.wait_idle("main")
            history, _ = storage.history_page("main", None, 10)
            reply = next(public_message(row) for row in history if row["role"] == "assistant")
            self.assertEqual(reply["meta"]["presentation"]["sources"][0]["url"], "https://example.com/reply")
            self.assertEqual(storage.message_by_id(reply["id"])["presentation"], json.dumps(reply["meta"]["presentation"], ensure_ascii=False))
