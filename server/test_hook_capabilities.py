"""Mock-only coverage of Hook tools, request accounting and autonomous delivery."""
import asyncio
import copy
import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

from server import main
from server.appointments import manage
from server.attachments import AttachmentStore
from server.capabilities import EXECUTE, READ_SKILL, call_chat_tool
from server.events import EventHub
from server.inner_actions import ActionService, enqueue, now
from server.dreams import stamp
from server.integrations import LocalExecutor
from server.model_calls import call_scope
from server.reading import ReadingLibrary
from server.space_context import SpaceContinuity
from server.storage import ChatStorage
from server.test_visual_works import image_item, picture_bytes, response, wait_jobs
from server.visual_works import Profile, VisualService


class HookCapabilityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.storage = ChatStorage(root / "relay.db")
        self.reading = ReadingLibrary(self.storage.path)
        self.continuity = SpaceContinuity(self.storage, self.reading)
        self.visual = VisualService(self.storage, AttachmentStore(root / "uploads"), EventHub())
        self.continuity.visual_service = self.visual
        self.storage.bind_conversation("main", "codex", "openai_compatible")
        photo = self.visual.attachments.upload("photo.png", "image/png", picture_bytes())
        self.source = self.storage.save_message("main", "sienna", "codex", "user", "旧港口", [photo])
        self.storage.save_message("main", "lucien", "codex", "assistant", "记得旧港口", [],
                                  reply_to_message_id=self.source["id"])
        self.continuity.create_memory("旧港口的灯塔")
        self.publish = AsyncMock()
        self.requests = []
        self.responses = []
        self.executor = LocalExecutor(self.storage, root / "providers.json", {
            provider: {"base_url": "https://mock.test/v1", "api_key": "fake", "model": "mock",
                       "vision_enabled": True, "stream_enabled": False}
            for provider in ("openai_compatible", "anthropic_compatible")
        }, request=self.request, space_continuity=self.continuity)
        for name, value in (("storage", self.storage), ("reading_library", self.reading),
                            ("space_continuity", self.continuity), ("local_executor", self.executor)):
            patcher = patch.object(main, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.service = ActionService(self.storage, main._generate_action_decision, publish=self.publish,
                                     present_reply=lambda text, _: self.continuity.present_reply(text),
                                     visual_service=self.visual, continuity=self.continuity)
        self.service.save_settings({"hooks": [], "silence_enabled": False, "allow_night": True,
                                    "proactive_enabled": True, "decision_interval": 1})

    async def request(self, url, *, body, **kwargs):
        self.requests.append(copy.deepcopy(body))
        answer = self.responses.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer(body) if callable(answer) else answer

    def queue(self, key="test"):
        at = now()
        with self.storage._database() as db:
            enqueue(db, source=key, conversation_id="main", action="auto", reason="模拟",
                    earliest_at=stamp(at), expires_at=stamp(at+timedelta(minutes=20)), at=at)

    def final(self, value, anthropic=False, cost=None):
        answer = ({"content": [{"type": "text", "text": json.dumps(value)}],
                   "stop_reason": "end_turn", "usage": {"input_tokens": 7, "output_tokens": 2}}
                  if anthropic else {"choices": [{"message": {"content": json.dumps(value)}}],
                                      "usage": {"prompt_tokens": 7, "completion_tokens": 2}})
        if cost is not None:
            answer["cost_usd"] = cost
        return answer

    def tools(self, *calls, anthropic=False):
        if anthropic:
            return {"content": [{"type": "tool_use", "id": str(i), "name": name, "input": args}
                                for i, (name, args) in enumerate(calls)]}
        return {"choices": [{"message": {"content": "先查看资料。",
                 "tool_calls": [{"id": str(i), "type": "function", "function": {
                     "name": name, "arguments": json.dumps(args)}} for i, (name, args) in enumerate(calls)]}}]}

    def extension(self, name, **args):
        return EXECUTE, {"capability": name, "arguments": args}

    async def test_appointment_delivery_and_wake(self):
        self.service.save_settings({"appointment_enabled": True, "enabled": False,
                                    "daily_limit": 0, "appointment_daily_limit": 2,
                                    "appointment_daily_request_limit": 1})
        due = stamp(now()+timedelta(days=2))

        async def create(kind, body=""):
            answer = await call_chat_tool(self.continuity, EXECUTE, {
                "capability": "appointment.create",
                "arguments": {"kind": kind, "due_at": due, "context": "真实背景", "body": body}},
                self.source["id"])
            return json.loads(answer)["result"]["id"]

        delivery = await create("delivery", "惊喜\n```html-work\n<b>光</b>\n```")
        wake = await create("wake")
        cancelled = await create("wake")
        manage(self.storage, "cancel", {"id": cancelled})
        manage(self.storage, "update", {"id": wake, "due_at": stamp(now()+timedelta(days=3))})
        await self.service.tick()
        self.assertFalse(self.requests)
        with self.storage._database() as db:
            db.execute("UPDATE appointments SET due_at=? WHERE status='pending'", (stamp(now()-timedelta(seconds=1)),))
        # New service instance represents a restart with persisted pending work.
        self.service = ActionService(self.storage, self.service.generate, busy=lambda _: True,
                                     publish=self.publish, continuity=self.continuity)
        await self.service.tick()
        self.assertFalse(self.requests)
        self.assertEqual(self.publish.await_count, 1)
        self.responses = [self.final({"decision": "execute", "action": "send_message", "body": "预约唤醒"})]
        await self.service.tick()
        await self.service.tick()
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.publish.await_count, 2)
        rows = {row["id"]: row for row in manage(self.storage, "list", {})["items"]}
        self.assertEqual(rows[delivery]["status"], "succeeded")
        self.assertEqual(rows[wake]["status"], "succeeded")
        self.assertEqual(rows[cancelled]["status"], "cancelled")
        usage = self.service.list()
        self.assertEqual(usage["quota"]["used"], 0)
        self.assertEqual(usage["background_usage"]["hook"]["requests"], 0)
        self.assertEqual(usage["background_usage"]["appointment"]["requests"], 1)

    async def test_appointment_prepared_image_is_not_delivered_early(self):
        self.service.save_settings({"appointment_enabled": True})
        self.visual.configure(profile=Profile(label="mock", url="https://mock.test/images/generations", model="mock", key="fake"))
        with patch("server.visual_works.build_opener") as opener:
            opener.return_value.open.return_value = response({"data": [image_item()]})
            job = json.loads(await call_chat_tool(self.continuity, EXECUTE, {
                "capability": "image.generate",
                "arguments": {"prompt": "blue", "for_appointment": True}}, self.source["id"]))
            await wait_jobs(self.visual)
        self.assertEqual(self.visual.job(job["id"])["purpose"], "appointment")
        with self.storage._database() as db:
            self.assertEqual(db.execute("SELECT attachments FROM messages WHERE role='assistant'").fetchone()[0], "[]")
        self.responses = [self.tools(self.extension("appointment.create", kind="delivery",
            due_at=stamp(now()+timedelta(days=1)), context="图片惊喜", image_jobs=[job["id"]])),
            self.final({"decision": "none"})]
        self.queue()
        await self.service.tick()
        self.assertEqual(self.publish.await_count, 0)
        self.assertEqual(len(self.requests), 2)
        with self.storage._database() as db:
            db.execute("UPDATE appointments SET due_at=?", (stamp(now()-timedelta(seconds=1)),))
        await self.service.tick()
        self.assertEqual(len(self.requests), 2)
        self.publish.assert_awaited_once()
        self.assertEqual(len(json.loads(self.publish.call_args.args[0]["attachments"])), 1)

    async def test_collection_deferred_hook_without_message(self):
        from server.collections import manage as collection_manage
        action={"type":"capability","capability":"collection.add","arguments":{"reference":f"{self.source['id']}:1"}}
        self.responses=[self.final({"decision":"none","body":"<home-actions>"+json.dumps([action])+"</home-actions>"})]
        self.queue()
        await self.service.tick()
        self.assertEqual(len(self.requests),1)
        self.publish.assert_not_awaited()
        self.assertEqual(len(collection_manage(self.storage,"list",{})["items"]),1)
        self.assertEqual(self.service.list()["decisions"][0]["capability_calls"][0]["status"],"succeeded")

    async def test_collection_hook_wake_and_direct_appointment(self):
        from server.collections import manage as collection_manage
        self.service.save_settings({"appointment_enabled":True, "appointment_daily_limit":3})
        # Collect a prepared generation job directly, with no intervening chat delivery.
        self.visual.configure(profile=Profile(label="mock",url="https://mock.test/images/generations",model="mock",key="fake"))
        with patch("server.visual_works.build_opener") as opener:
            opener.return_value.open.return_value=response({"data":[image_item()]})
            job=json.loads(await call_chat_tool(self.continuity,EXECUTE,self.extension("image.generate",prompt="blue",for_appointment=True)[1],self.source["id"]))
            await wait_jobs(self.visual)
        def finish_hook(body):
            result=json.loads(body["messages"][-1]["content"])["result"]
            return self.final({"decision":"execute","action":"send_message","body":f"[[collection:{result['id']}]]"})
        self.responses=[self.tools(self.extension("collection.add",job_id=job["id"],thought="喜欢")),finish_hook]
        self.queue()
        await self.service.tick()
        self.assertEqual(len(self.requests),2)
        self.publish.assert_awaited_once()
        item=collection_manage(self.storage,"list",{})["items"][0]
        first=self.publish.call_args.args[0]
        self.assertEqual(json.loads(first["attachments"])[0]["collection_id"],item["id"])
        marker=f"[[collection:{item['id']}]]"
        due=stamp(now()+timedelta(days=1))
        for kind,body in (("wake",""),("delivery",marker)):
            result=await call_chat_tool(self.continuity,EXECUTE,self.extension("appointment.create",kind=kind,due_at=due,context="分享收藏",body=body)[1],self.source["id"])
            self.assertEqual(json.loads(result)["status"],"succeeded")
        with self.storage._database() as db:
            db.execute("UPDATE appointments SET due_at=? WHERE kind='wake'",(stamp(now()-timedelta(seconds=1)),))
        self.responses=[self.tools(self.extension("collection.read",id=item["id"])),
                        self.final({"decision":"execute","action":"send_message","body":marker})]
        await self.service.tick()
        self.assertEqual(len(self.requests),4)
        self.assertEqual(self.publish.await_count,2)
        collection_manage(self.storage,"remove",{"id":item["id"]})
        with self.storage._database() as db:
            db.execute("UPDATE appointments SET due_at=? WHERE kind='delivery'",(stamp(now()-timedelta(seconds=1)),))
        await self.service.tick()
        await self.service.tick()
        self.assertEqual(len(self.requests),4)
        self.assertEqual(self.publish.await_count,3)
        urls=[json.loads(call.args[0]["attachments"])[0]["url"] for call in self.publish.await_args_list]
        self.assertEqual(len(set(urls)),3)
        for url in urls:
            self.visual.attachments.resolve([{"url":url}])
        self.assertEqual(self.service.list()["background_usage"]["appointment"]["requests"],2)

    async def test_plain_html_and_source_reference_take_one_request(self):
        body = "看看这个\n\n```html-work\n<title>灯塔</title><b>光</b>\n```\n\n<home-actions>" + json.dumps(
            [{"type": "source_quote", "source_id": str(self.source["id"])}]) + "</home-actions>"
        self.responses = [self.final({"decision": "execute", "action": "send_message", "body": body}, cost=.01)]
        self.queue()
        await self.service.tick()
        self.assertEqual(len(self.requests), 1)
        self.publish.assert_awaited_once()
        row = self.publish.call_args.args[0]
        self.assertIsNone(row["reply_to_message_id"])
        self.assertIn("html-work", row["text"])
        self.assertEqual(json.loads(row["presentation"])["actions"][0]["source_id"], str(self.source["id"]))
        records = self.service.list()
        self.assertEqual(records["decisions"][0]["model_requests"]["requests"], 1)
        self.assertEqual(records["background_usage"]["reported_cost_usd"], .01)

    async def test_query_batch_and_visual_followup_keep_prefix_and_no_message(self):
        for anthropic in (False, True):
            with self.subTest(anthropic=anthropic):
                self.service.save_settings({"model_provider": "anthropic_compatible" if anthropic else "openai_compatible",
                                            "request_limit": 3})
                self.responses = [
                    self.tools((READ_SKILL, {"skill": "memory_lookup"}),
                               self.extension("memory.search", query="旧港口"),
                               self.extension("history.read", message_id=self.source["id"]), anthropic=anthropic),
                    self.tools(self.extension("image.read", message_id=self.source["id"]), anthropic=anthropic),
                    self.final({"decision": "none"}, anthropic, cost=.02)]
                self.requests.clear()
                self.queue(str(anthropic))
                with self.storage._database() as db:
                    db.execute("UPDATE action_decisions SET occurred_at=?", (stamp(now()-timedelta(minutes=2)),))
                await self.service.tick()
                self.assertEqual(len(self.requests), 3)
                first, second, third = self.requests
                self.assertEqual(first["tools"], third["tools"])
                self.assertEqual(first["messages"], second["messages"][:len(first["messages"])])
                self.assertIn("旧港口的灯塔", json.dumps(second, ensure_ascii=False))
                self.assertIn("base64", json.dumps(third))
                self.assertEqual(third["tool_choice"], {"type": "none"} if anthropic else "none")
                records = self.service.list()
                self.assertEqual(records["decisions"][0]["model_requests"]["requests"], 3)
                self.assertEqual(len(records["decisions"][0]["capability_calls"]), 4)
                self.publish.assert_not_called()
        self.assertEqual(self.service.list()["background_usage"]["requests"], 6)
        self.assertEqual(self.service.list()["background_usage"]["reported_cost_usd"], .04)

    async def test_budget_last_request_cannot_execute_tools_or_send(self):
        self.service.save_settings({"request_limit": 1, "daily_request_limit": 1})
        self.responses = [self.tools(self.extension("memory.search", query="旧港口"))]
        self.queue()
        await self.service.tick()
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.requests[0]["tool_choice"], "none")
        decision = self.service.list()["decisions"][0]
        self.assertEqual(decision["status"], "failed")
        self.assertEqual(decision["capability_calls"], [])
        self.publish.assert_not_called()
        self.queue("second")
        await self.service.tick()
        self.assertEqual(len(self.requests), 1)

    async def test_official_deepseek_search_in_chat_and_hook_keeps_local_tools_and_budget(self):
        config = self.executor.configs["openai_compatible"]
        config.update(base_url="https://api.deepseek.com/v1", model="deepseek-flash")
        self.assertTrue(self.executor.has_native_web_search("openai_compatible"))
        native_calls = [{"index": 0, "calls": [{"type": "deepseek_web_search", "status": "completed"}]}]
        chat = {"choices": [{"message": {"content": "搜索后的文字", "server_tool_calls": native_calls}}]}
        self.responses = [chat]
        request_details = []
        chat_job = {"provider_id": "openai_compatible", "text": "测试", "_allow_local_memory": True,
                    "_projection_observer": request_details.append}
        with call_scope("chat", "main"):
            result = await self.executor.execute(chat_job)
        self.assertEqual(result["text"], "搜索后的文字")
        self.assertIn("deepseek_web_search", request_details[0]["request_tool_names"])
        self.assertIn({"type": "deepseek_web_search"}, self.requests[0]["tools"])
        self.assertIn(READ_SKILL, request_details[0]["request_tool_names"])
        self.assertNotIn("tool_choice", self.requests[0])

        combined = self.tools(self.extension("memory.search", query="旧港口"))
        combined["choices"][0]["message"].update(server_tool_calls=native_calls, reasoning_content="继续本地查询")
        self.responses = [combined, self.final({"decision": "none"})]
        self.service.save_settings({"request_limit": 2})
        self.queue()
        await self.service.tick()
        first, last = self.requests[1:]
        self.assertIn({"type": "deepseek_web_search"}, first["tools"])
        self.assertNotIn("tool_choice", first)
        self.assertEqual(last["tool_choice"], "none")
        assistant = last["messages"][-2]
        self.assertEqual(assistant["server_tool_calls"], native_calls)
        self.assertEqual(assistant["reasoning_content"], "继续本地查询")
        self.assertEqual(self.service.list()["decisions"][0]["model_requests"]["requests"], 2)
        self.publish.assert_not_called()

        config["base_url"] = "https://relay.test/v1"
        self.assertFalse(self.executor.has_native_web_search("openai_compatible"))
        self.responses = [chat]
        with call_scope("chat", "main"):
            await self.executor.execute(chat_job)
        self.assertNotIn({"type": "deepseek_web_search"}, self.requests[-1]["tools"])

    async def test_public_web_tools_are_available_to_hook_through_same_registry(self):
        self.service.save_settings({"request_limit": 2})
        search = {"query": "旧港口", "engine": "searxng", "source": "https://searxng.world/search",
                  "results": [{"title": "灯塔资料", "url": "https://example.com/light", "snippet": "外部摘要"}]}
        page = {"source": "https://example.com/light", "title": "灯塔资料", "text": "外部正文", "truncated": False}
        self.responses = [
            self.tools(self.extension("web.search", query="旧港口"),
                       self.extension("web.fetch", url="https://example.com/light")),
            self.final({"decision": "none"}),
        ]
        self.queue()
        with patch("server.capabilities.search_web", return_value=search), \
             patch("server.capabilities.fetch_page", return_value=page):
            await self.service.tick()
        self.assertEqual(len(self.requests), 2)
        first = self.requests[0]
        names = [tool["function"]["name"] for tool in first["tools"]]
        self.assertIn("home_execute_capability", names)
        self.assertIn("web_search", json.dumps(first, ensure_ascii=False))
        self.assertIn("web_fetch", json.dumps(first, ensure_ascii=False))
        self.assertIn("灯塔资料", json.dumps(self.requests[1], ensure_ascii=False))
        calls = self.service.list()["decisions"][0]["capability_calls"]
        self.assertEqual([call["operation"] for call in calls], ["web.search", "web.fetch"])
        self.assertTrue(all(call["status"] == "succeeded" for call in calls))
        self.assertFalse(calls[0]["result"]["result"]["results"][0]["url"].startswith("http://127."))
        self.publish.assert_not_called()

    async def test_generation_binds_real_autonomous_message_and_publishes_once(self):
        self.visual.configure(profile=Profile(label="mock", url="https://mock.test/images/generations", model="mock", key="fake"))
        def final(body):
            answer = json.loads(body["messages"][-1]["content"])
            job_id = answer["id"]
            return self.final({"decision": "execute", "action": "send_message", "body": "一张图\n\n[[image:"+job_id+"]]"})
        self.responses = [self.tools(self.extension("image.generate", prompt="blue")), final]
        self.queue()
        with patch("server.visual_works.build_opener") as opener:
            opener.return_value.open.return_value = response({"data": [image_item()]})
            await self.service.tick()
            await wait_jobs(self.visual)
            opener.return_value.open.assert_called_once()
        self.publish.assert_awaited_once()
        row = self.storage.message_by_id(self.publish.call_args.args[0]["id"])
        self.assertEqual(len(json.loads(row["attachments"])), 1)
        self.assertIsNone(row["reply_to_message_id"])
        with self.storage._database() as db:
            job = dict(db.execute("SELECT * FROM visual_jobs").fetchone())
            self.assertIsNone(job["source"])
            self.assertEqual(job["delivery_message_id"], row["id"])
            self.assertEqual(job["status"], "succeeded")
            self.assertEqual(db.execute("SELECT count(*) FROM action_receipts").fetchone()[0], 1)
        self.assertEqual(len(self.requests), 2)
        picture = await call_chat_tool(self.continuity, EXECUTE, {
            "capability": "image.read", "arguments": {"job_id": job["id"]}}, row["id"])
        self.assertEqual(picture.attachment["mime"], "image/png")

    async def test_deferred_image_protocol_needs_only_one_model_request(self):
        self.visual.configure(profile=Profile(label="mock", url="https://mock.test/images/generations", model="mock", key="fake"))
        self.service.save_settings({"request_limit": 1})
        action = {"type": "capability", "capability": "image.generate", "arguments": {"prompt": "blue"}}
        self.responses = [self.final({"decision": "execute", "action": "send_message",
                                     "body": "一张图\n<home-actions>" + json.dumps([action]) + "</home-actions>"})]
        self.queue()
        with patch("server.visual_works.build_opener") as opener:
            opener.return_value.open.return_value = response({"data": [image_item()]})
            await self.service.tick()
            await wait_jobs(self.visual)
            opener.return_value.open.assert_called_once()
        self.assertEqual(len(self.requests), 1)
        self.publish.assert_awaited_once()
        row = self.storage.message_by_id(self.publish.call_args.args[0]["id"])
        self.assertIn("[[image:", row["text"])
        self.assertNotIn("<home-actions>", row["text"])
        self.assertEqual(len(json.loads(row["attachments"])), 1)

    async def test_codex_uses_shared_tools_and_reserves_continuation(self):
        from server.codex_app_server import CodexAppServerEvent
        self.service.save_settings({"model_provider": "codex", "model": "fixture", "request_limit": 2})
        observed = []
        async def events(command, **kwargs):
            self.assertIn('web_search="live"', command)
            yield CodexAppServerEvent("request_dispatching")
            yield CodexAppServerEvent("request_submitted")
            observed.append(await kwargs["call_dynamic_tool"](READ_SKILL, {"skill": "image_read"}))
            yield CodexAppServerEvent("usage", turn_usage={"inputTokens": 17, "outputTokens": 5})
            yield CodexAppServerEvent("completed", final_agent_text='{"decision":"none"}')
        self.queue()
        with (patch("server.codex_chat.stream_codex_app_server", events),
              patch("server.codex_chat.codex_web_search_supported", return_value=True),
              patch.dict(main.os.environ, {"CODEX_BIN": "mock-codex"})):
            await self.service.tick()
        self.assertIn("image.read", observed[0])
        model = self.service.list()["decisions"][0]["model_requests"]
        self.assertEqual(model, {"requests": 1, "continuation_reservations": 1, "cli_turns": 1})
        self.publish.assert_not_called()

    async def test_effects_are_denied_after_authorization_revocation(self):
        self.service.save_settings({"other_actions_enabled": False})
        self.responses = [self.tools(("home_write_core_memory", {"content": "测试", "reason": "测试",
                          "source_message_ids": [self.source["id"]]})),
                          self.final({"decision": "none"})]
        self.queue()
        await self.service.tick()
        self.assertIn("unavailable", json.dumps(self.requests[-1]))
        self.assertEqual(self.storage.core_memories(), [])
        self.assertEqual(self.service.list()["decisions"][0]["capability_calls"][0]["status"], "unavailable")

    async def test_failed_image_has_real_failure_status_and_no_duplicate_delivery(self):
        from urllib.error import HTTPError
        self.visual.configure(profile=Profile(label="mock", url="https://mock.test/images/generations", model="mock", key="fake"))
        action = {"type": "capability", "capability": "image.generate", "arguments": {"prompt": "blue"}}
        self.responses = [self.final({"decision": "execute", "action": "send_message",
                                     "body": "尝试画一张图\n<home-actions>" + json.dumps([action]) + "</home-actions>"})]
        self.queue()
        with patch("server.visual_works.build_opener") as opener:
            opener.return_value.open.side_effect = HTTPError("https://mock.test", 400, "failed", {}, None)
            await self.service.tick()
            await wait_jobs(self.visual)
            opener.return_value.open.assert_called_once()
        self.publish.assert_awaited_once()
        row = self.storage.message_by_id(self.publish.call_args.args[0]["id"])
        self.assertEqual(json.loads(row["attachments"]), [])
        self.assertEqual(json.loads(row["presentation"])["visual_jobs"][0]["status"], "failed")
        self.assertEqual(self.service.list()["decisions"][0]["visual_jobs"][0]["status"], "failed")
        self.assertEqual(len(self.requests), 1)



# Standalone coverage shares the same mock-only fixture through explicit setup.
class HookSourceDisplayTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = HookCapabilityTests.asyncSetUp
    request = HookCapabilityTests.request
    queue = HookCapabilityTests.queue
    final = HookCapabilityTests.final
    tools = HookCapabilityTests.tools
    extension = HookCapabilityTests.extension
    async def test_hook_message_saves_deduplicated_public_web_sources(self):
        self.service.save_settings({"request_limit": 2})
        search = {"query": "旧港口", "engine": "searxng", "source": "https://searxng.world/search",
                  "results": [
                      {"title": "灯塔资料", "url": "https://example.com/light", "snippet": "外部摘要"},
                      {"title": "重复", "url": "https://example.com/light"},
                  ]}
        page = {"source": "https://example.com/light", "title": "灯塔资料", "text": "外部正文",
                "truncated": False, "published_at": "2026-03-04"}
        self.responses = [
            self.tools(self.extension("web.search", query="旧港口"),
                       self.extension("web.fetch", url="https://example.com/light")),
            self.final({"decision": "execute", "action": "send_message", "body": "查到的资料"}),
        ]
        self.queue()
        with patch("server.capabilities.search_web", return_value=search), \
             patch("server.capabilities.fetch_page", return_value=page):
            await self.service.tick()
        self.publish.assert_awaited_once()
        row = self.storage.message_by_id(self.publish.call_args.args[0]["id"])
        presentation = json.loads(row["presentation"])
        self.assertEqual(presentation["sources"], [{
            "url": "https://example.com/light", "title": "灯塔资料", "site_name": "example.com",
            "published_at": "2026-03-04", "source": "web.fetch",
        }])

    async def test_hook_without_sources_has_no_source_field(self):
        self.responses = [self.final({"decision": "execute", "action": "send_message", "body": "没有联网"})]
        self.queue()
        await self.service.tick()
        row = self.storage.message_by_id(self.publish.call_args.args[0]["id"])
        self.assertNotIn("sources", json.loads(row["presentation"]))
