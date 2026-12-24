import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, patch

from server.codex_app_server import stream_codex_app_server
from server.codex_threads import ChatTurn, chat_server
from server.main import collect_codex_reply
from server.model_calls import call_scope
from server.model_input import ModelInput
from server.storage import ChatStorage
from server.test_codex_app_server import _FakeProcess, _FakeReader


def message(number, text, role="user"):
    return dict(id=number, role=role, sender_id="sienna" if role == "user" else "lucien",
                conversation_id="window", text=text, reply_status="succeeded")


class ChatThreadsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db_path = Path(directory.name) / "home.sqlite"
        self.storage = ChatStorage(self.db_path)
        self.storage.initialize()
        self.process = _FakeProcess([])
        self.addAsyncCleanup(chat_server.close)
        self.addCleanup(chat_server.threads.clear)
        self.value = ModelInput(None, "rules", "", "", (), message(1, "first"), turn_data="clock1")

    async def run_turn(self, value, responses, window="window", compact=False, total=100, errors=()):
        self.storage.bind_conversation(window, "codex", "codex")
        usage = {"last": {"totalTokens": 123}, "total": {"inputTokens": total, "cachedInputTokens": total-100}}
        self.process.stdout = _FakeReader([
            *({"id": i, "error" if i in errors else "result": data} for i, data in responses),
            {"id": 3, "result": {"turn": {"id": "turn"}}},
            {"method": "item/agentMessage/delta", "params": {"threadId": "other", "delta": "wrong"}},
            {"method": "thread/tokenUsage/updated", "params": {"tokenUsage": usage}},
            *([{"method": "thread/compacted", "params": {"threadId": "thread-A"}}] if compact else []),
            {"method": "item/completed", "params": {"item": {"type": "agentMessage", "text": "ok"}}},
            {"method": "turn/completed", "params": {"turn": {"status": "completed"}}},
        ])
        number = value.current_message["id"]
        with (patch("server.codex_app_server.asyncio.create_subprocess_exec", return_value=self.process) as spawn,
              patch("server.codex_chat.shutil.which", return_value="codex"),
              call_scope("chat", window, number, storage=self.storage)):
            result = await collect_codex_reply(window, number, {
                "_projected_input": value, "_allow_local_memory": True,
                "_chat_settings_snapshot": {"model": "test"},
            }, [])
        self.assertEqual(spawn.await_count, int(responses[0][0] == 1))
        self.assertEqual(result["text"], "ok")
        turn = result["_chat_turn"]
        turn.commit(message(number + 1, "ok", "assistant"))
        return turn

    async def test_switch_increment_usage_and_compaction(self):
        first = await self.run_turn(self.value, [(1, {}), (2, {"thread": {"id": "thread-A"}})])
        self.assertEqual(first.trace["state"], "新建")
        other = await self.run_turn(self.value, [(4, {"data": ["thread-A"]}),
                                                 (2, {"thread": {"id": "thread-B"}})], "second")
        self.assertNotEqual(first.trace["id"], other.trace["id"])
        updated = replace(self.value, history=(self.value.current_message, message(2, "ok", "assistant"),
                                               message(3, "background", "assistant")),
                          current_message=message(4, "second"), turn_data="clock2")
        loaded = (4, {"data": ["thread-A", "thread-B"]})
        second = await self.run_turn(updated, [loaded], total=300, compact=True)
        self.assertEqual(second.trace["state"], "复用")
        self.assertNotIn("first", second.prompt)
        self.assertNotIn("clock1", second.prompt)
        self.assertIn("background", second.prompt)
        self.assertIn("clock2", second.prompt)
        self.assertEqual(second.attempt.raw["inputTokens"], 200)
        third = await self.run_turn(updated, [loaded, (5, {"status": "unsubscribed"}), (2, {"thread": {"id": "thread-C"}})])
        self.assertEqual(third.trace["previous"], "thread-A")
        self.assertIn("压缩", third.trace["reason"])
        self.assertEqual(third.trace["previous_release"], "unsubscribed")
        items = self.storage.usage_overview(0, detail_page=1)["items"]
        self.assertEqual([row["cache_hit_percent"] for row in items], [0, 100, 0, 0])
        self.assertEqual(items[1]["thread"]["state"], "复用")
        self.assertNotIn("first", json.dumps(items))

    async def test_interruption_closes_shared_channel_without_resubmission(self):
        turn = ChatTurn(self.storage, "window", self.value, [])
        self.storage.bind_conversation("window", "codex", "codex")
        self.process.stdout = _FakeReader([
            {"id": 1, "result": {}}, {"id": 2, "result": {"thread": {"id": "thread-A"}}},
            {"id": 3, "result": {"turn": {"id": "turn"}}},
        ])
        async def spawn(*args, **kwargs):
            return self.process
        events = stream_codex_app_server(["codex"], env={}, cwd=".", model="test", prompt="full",
                                         image_paths=[], reasoning_summary="auto", chat=turn, spawn=spawn)
        async for event in events:
            if event.kind == "request_submitted":
                await events.aclose()
                break
        methods = [entry["method"] for entry in self.process.stdin.messages]
        self.assertEqual(methods.count("turn/start"), 1)
        self.assertEqual(methods[-1], "turn/interrupt")
        self.assertIsNone(chat_server.process)
        self.assertFalse(chat_server.lock.locked())
        self.assertIn("中断", turn.cursor.reason)
        self.assertIsNone(self.storage.codex_chat_checkpoint("window", turn.home))

    def test_projection_and_space_revisions(self):
        def space(*texts):
            return json.dumps({"recent_continuation": [
                {"source_type": "message", "source_id": i+1, "text": text} for i, text in enumerate(texts)
            ]})
        first = ChatTurn(self.storage, "window", replace(self.value, space_context=space("old")), [])
        first.prepare(None, "model")
        first.bind("A", None, "", "full")
        reply = message(2, "ok", "assistant")
        updated = replace(self.value, history=(self.value.current_message, reply),
                          current_message=message(3, "next"), space_context=space("old", "fresh"))
        def prepare(value, config="model"):
            turn = ChatTurn(self.storage, "window", value, [])
            return turn.prepare(first.cursor, config), turn
        self.assertIn("未确认", prepare(updated)[0])
        first.commit(reply)
        reason, turn = prepare(updated)
        self.assertFalse(reason)
        self.assertIn("fresh", turn.prompt)
        self.assertNotIn("old", turn.prompt)
        self.assertIn("跨空间", prepare(replace(updated, space_context=space("edited")))[0])
        self.assertIn("历史", prepare(replace(updated, history=(reply,)))[0])
        self.assertIn("模型", prepare(updated, "other")[0])
        self.assertIn("摘要", prepare(replace(updated, capsule={"text": "changed"}))[0])
        first.cursor.size = 500000
        self.assertIn("预算", prepare(updated)[0])

    def test_effort_change_reuses_compatible_thread(self):
        first = ChatTurn(self.storage, "window", self.value, [])
        first.prepare(None, "model", b"tools", "low")
        first.bind("A", None, "", "full")
        reply = message(2, "ok", "assistant")
        first.commit(reply)
        value = replace(self.value, history=(self.value.current_message, reply),
                        current_message=message(3, "next"))
        next_turn = ChatTurn(self.storage, "window", value, [])
        self.assertEqual(next_turn.prepare(first.cursor, "model", b"tools", "high"), "")
        next_turn.bind("A", first.cursor, "", "full")
        self.assertTrue(next_turn.trace["effort_changed"])
        self.assertEqual(next_turn.trace["state"], "复用")
        self.assertEqual(next_turn.prepare(first.cursor, "model", b"new tools", "high"), "工具配置变化")

    async def test_delete_releases_only_its_live_thread(self):
        await self.run_turn(self.value, [(1, {}), (2, {"thread": {"id": "thread-A"}})])
        await self.run_turn(self.value, [(4, {"data": ["thread-A"]}),
                                        (2, {"thread": {"id": "thread-B"}})], "second")
        self.storage.delete_conversation("window")
        async def rpc(process, request_id, method, params, pending, deadline):
            self.assertEqual(params["threadId"], "thread-A")
            return {"status": "unsubscribed"} if method == "thread/unsubscribe" else {}
        with patch("server.codex_app_server._request", side_effect=rpc) as request:
            await chat_server.forget(self.storage, "window")
        self.assertEqual([call.args[2] for call in request.await_args_list], ["thread/unsubscribe", "thread/delete"])
        self.assertNotIn((self.storage, "window"), chat_server.threads)
        self.assertEqual(chat_server.threads[self.storage, "second"].thread_id, "thread-B")
        self.assertIs(chat_server.process, self.process)

    async def restart(self):
        await chat_server.close()
        chat_server.threads.clear()
        self.storage = ChatStorage(self.db_path)
        self.storage.initialize()
        self.process = _FakeProcess([])

    def next_value(self, history=None):
        return replace(self.value, history=tuple(history if history is not None else (
            self.value.current_message, message(2, "ok", "assistant"),
        )), current_message=message(8, "current"), turn_data="now")

    async def test_cross_channel_rounds_follow_saved_prefix_after_restart(self):
        first = await self.run_turn(self.value, [(1, {}), (2, {"thread": {"id": "thread-A"}})])
        start = next(item for item in self.process.stdin.messages if item["method"] == "thread/start")
        self.assertFalse(start["params"]["ephemeral"])
        await self.run_turn(self.value, [(4, {"data": ["thread-A"]}),
                                        (2, {"thread": {"id": "thread-B"}})], "second")
        self.storage.switch_provider("window", "claude", "openai_compatible")
        self.storage.save_conversation_state("window", "api-local", "claude", "openai_compatible")
        self.storage.switch_provider("window", "claude", "claude_code_cli")
        self.storage.save_conversation_state("window", "", "claude", "claude_code_cli")
        await self.restart()
        self.storage.switch_provider("window", "codex", "codex")
        value = self.next_value((self.value.current_message, message(2, "ok", "assistant"),
                                 message(3, "call API"), message(4, "API reply", "assistant"),
                                 message(5, "call CLI"), message(6, "CLI reply", "assistant")))
        restored = await self.run_turn(value, [
            (1, {}), (6, {"thread": {"id": "thread-A", "ephemeral": False, "status": {"type": "idle"}}}),
            (7, {"data": [{"id": "turn", "status": "completed"}]}),
        ], total=300)
        self.assertEqual(restored.trace["state"], "恢复")
        self.assertEqual(restored.trace["id"], "thread-A")
        self.assertEqual(restored.attempt.raw["inputTokens"], 200)
        self.assertNotIn("first", restored.prompt)
        self.assertNotIn("clock1", restored.prompt)
        self.assertEqual([restored.prompt.index(text) for text in ("call API", "API reply", "call CLI", "CLI reply", "current")],
                         sorted(restored.prompt.index(text) for text in ("call API", "API reply", "call CLI", "CLI reply", "current")))
        self.assertEqual(self.storage.owned_codex_chat_threads("second", first.home), ["thread-B"])
        self.assertEqual([x["method"] for x in self.process.stdin.messages].count("turn/start"), 1)

    async def test_changed_history_rebuilds_and_retires_only_owned_previous_thread(self):
        first = await self.run_turn(self.value, [(1, {}), (2, {"thread": {"id": "thread-A"}})])
        self.storage.bind_conversation("other", "codex", "codex")
        self.storage.begin_codex_chat_turn("other", first.home, "other-thread")
        await self.restart()
        updated = self.next_value((message(1, "edited"), message(2, "ok", "assistant")))
        rebuilt = await self.run_turn(updated, [(1, {}), (2, {"thread": {"id": "new"}})])
        self.assertIn("历史", rebuilt.trace["reason"])
        self.assertIn("edited", rebuilt.prompt)
        self.assertNotIn("thread/resume", [item["method"] for item in self.process.stdin.messages])
        self.assertEqual(self.storage.owned_codex_chat_threads("window", first.home, "new"), ["thread-A"])
        with patch("server.codex_app_server._request", AsyncMock(return_value={})) as request:
            await chat_server.cleanup(rebuilt)
        self.assertEqual(request.await_args.args[2:4], ("thread/delete", {"threadId": "thread-A"}))
        self.assertEqual(self.storage.owned_codex_chat_threads("other", first.home), ["other-thread"])
        self.assertEqual(self.storage.owned_codex_chat_threads("window", first.home), ["new"])

    async def test_resume_error_rebuilds_before_single_dispatch(self):
        await self.run_turn(self.value, [(1, {}), (2, {"thread": {"id": "thread-A"}})])
        await self.restart()
        rebuilt = await self.run_turn(self.next_value(), [
            (1, {}), (6, {"message": "thread unavailable"}), (2, {"thread": {"id": "new"}}),
        ], errors=(6,))
        self.assertEqual(rebuilt.trace["reason"], "持久会话恢复失败")
        self.assertIn("first", rebuilt.prompt)
        self.assertEqual([item["method"] for item in self.process.stdin.messages].count("turn/start"), 1)

    async def test_resume_different_native_turn_rebuilds_before_single_dispatch(self):
        await self.run_turn(self.value, [(1, {}), (2, {"thread": {"id": "thread-A"}})])
        await self.restart()
        rebuilt = await self.run_turn(self.next_value(), [
            (1, {}), (6, {"thread": {"id": "thread-A", "ephemeral": False, "status": {"type": "idle"}}}),
            (7, {"data": [{"id": "uncommitted", "status": "completed"}]}), (2, {"thread": {"id": "new"}}),
        ])
        self.assertEqual(rebuilt.trace["reason"], "已保存的 Codex 轮次无法核对")
        self.assertEqual([item["method"] for item in self.process.stdin.messages].count("turn/start"), 1)
