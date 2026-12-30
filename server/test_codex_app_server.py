import asyncio
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from server.codex_app_server import (
    CODEX_NO_PROGRESS_TIMEOUT_SECONDS,
    CODEX_TURN_TIMEOUT_SECONDS,
    CodexAppServerError,
    CodexTurnTimeout,
    build_codex_app_server_command,
    stream_codex_app_server,
)

from server.native_memory_tools import call_memory_tool, tool_catalog
from server.capabilities import EXECUTE, READ_SKILL, call_chat_tool, chat_tools
from server.space_context import SpaceContinuity
from server.storage import ChatStorage


class _FakeStdin:
    def __init__(self, process):
        self.process = process
        self.messages = []
        self.closed = False

    def write(self, raw):
        self.messages.append(json.loads(raw.decode("utf-8")))

    async def drain(self):
        return None

    def close(self):
        self.closed = True
        self.process.returncode = 0

    async def wait_closed(self):
        return None


class _FakeReader:
    def __init__(self, messages):
        self.lines = [
            json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n"
            for message in messages
        ]

    async def readline(self):
        if self.lines:
            return self.lines.pop(0)
        return b""

    async def read(self, _size=-1):
        return b""


class _RepeatingReader(_FakeReader):
    def __init__(self, messages, repeated, delay=0.005):
        super().__init__(messages)
        self.repeated = repeated
        self.delay = delay

    async def readline(self):
        if self.lines:
            return self.lines.pop(0)
        await asyncio.sleep(self.delay)
        return json.dumps(self.repeated).encode("utf-8") + b"\n"


class _FakeProcess:
    def __init__(self, messages):
        self.returncode = None
        self.stdout = _FakeReader(messages)
        self.stderr = _FakeReader([])
        self.stdin = _FakeStdin(self)
        self.terminated = False
        self.killed = False

    async def wait(self):
        if self.returncode is None:
            self.returncode = 0
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = -15

    def kill(self):
        self.killed = True
        self.returncode = -9


def _happy_messages(final_text="你好，宝宝。"):
    return [
        {"id": 1, "result": {"userAgent": "test"}},
        {"id": 2, "result": {"thread": {"id": "thr_1"}}},
        {"id": 3, "result": {"turn": {"id": "turn_1"}}},
        {
            "method": "item/reasoning/summaryTextDelta",
            "params": {"itemId": "reason_1", "summaryIndex": 0, "delta": "先理解问题"},
        },
        {
            "method": "item/reasoning/summaryPartAdded",
            "params": {"itemId": "reason_1", "summaryIndex": 1},
        },
        {
            "method": "item/reasoning/summaryTextDelta",
            "params": {"itemId": "reason_1", "summaryIndex": 1, "delta": "再组织回答"},
        },
        {
            "method": "item/agentMessage/delta",
            "params": {"itemId": "msg_1", "delta": "你好，"},
        },
        {"method": "warning", "params": {"message": "non-fatal"}},
        {
            "method": "item/agentMessage/delta",
            "params": {"itemId": "msg_1", "delta": "宝宝。"},
        },
        {
            "method": "thread/tokenUsage/updated",
            "params": {
                "tokenUsage": {
                    "total": {
                        "inputTokens": 120,
                        "cachedInputTokens": 30,
                        "outputTokens": 80,
                        "reasoningOutputTokens": 40,
                        "totalTokens": 200,
                    },
                    "last": {
                        "inputTokens": 12,
                        "cachedInputTokens": 3,
                        "outputTokens": 8,
                        "reasoningOutputTokens": 4,
                        "totalTokens": 20,
                    }
                }
            },
        },
        {
            "method": "item/completed",
            "params": {"item": {"type": "agentMessage", "id": "msg_1", "text": final_text}},
        },
        {
            "method": "turn/completed",
            "params": {"turn": {"id": "turn_1", "status": "completed", "items": []}},
        },
    ]


class CodexAppServerCommandTests(unittest.TestCase):
    def test_default_turn_timeouts_match_stage_b_contract(self):
        self.assertEqual(CODEX_TURN_TIMEOUT_SECONDS, 600)
        self.assertEqual(CODEX_NO_PROGRESS_TIMEOUT_SECONDS, 300)

    def test_command_is_stdio_app_server_with_overrides(self):
        command = build_codex_app_server_command(
            "node", "codex.js", ['model_verbosity="high"']
        )

        self.assertEqual(command[:2], ["node", "codex.js"])
        self.assertIn("project_doc_max_bytes=0", command)
        self.assertEqual(command[-2:], ["app-server", "--stdio"])
        self.assertIn('-c', command)
        self.assertIn('model_verbosity="high"', command)
        self.assertNotIn("exec", command)


class CodexAppServerStreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_dispatches_native_tools_without_mcp(self):
        with TemporaryDirectory() as directory:
            storage = ChatStorage(Path(directory) / "home.db")
            source = storage.save_message("main", "sienna", "codex", "user", "记住北岸灯塔", [])
            continuity = SpaceContinuity(storage, None)
            messages = _happy_messages()
            messages.insert(7, {
                "id": 3, "method": "item/tool/call",
                "params": {
                    "threadId": "thr_1", "turnId": "turn_1", "tool": "home_write_core_memory",
                    "arguments": {
                        "content": "北岸灯塔", "reason": "明确请求",
                        "source_message_ids": [source["id"]],
                    },
                },
            })
            process = _FakeProcess(messages)

            async def spawn(*_args, **_kwargs):
                return process

            async def call(name, arguments):
                return await call_memory_tool(continuity, name, arguments, source["id"])

            tools = tool_catalog(continuity)
            events = [event async for event in stream_codex_app_server(
                ["codex", "app-server", "--stdio"], env={}, cwd="workspace", model="",
                prompt="记住北岸灯塔", image_paths=[], reasoning_summary="auto", spawn=spawn,
                dynamic_tools=tools, call_dynamic_tool=call,
            )]
            kinds = [event.kind for event in events]
            self.assertLess(kinds.index("text_delta"), kinds.index("tool_started"))
            self.assertLess(kinds.index("tool_finished"), len(kinds) - 1)
            self.assertTrue(process.stdin.messages[0]["params"]["capabilities"]["experimentalApi"])
            thread = next(item for item in process.stdin.messages if item.get("method") == "thread/start")
            self.assertEqual(thread["params"]["dynamicTools"], tools)
            reply = next(item["result"] for item in process.stdin.messages if "result" in item)
            self.assertTrue(reply["success"])
            receipt = json.loads(reply["contentItems"][0]["text"])
            self.assertEqual(json.loads(receipt["source_ids"]), [source["id"]])
            other = SpaceContinuity(ChatStorage(storage.path), None)
            self.assertEqual(other.list_core_memories(), [receipt])
            self.assertEqual(storage.history("reading-other", 0, 10), [])
            self.assertEqual(events[-1].kind, "completed")

    async def test_capability_tool_results_distinguish_failed_and_unavailable(self):
        with TemporaryDirectory() as directory:
            continuity = SpaceContinuity(ChatStorage(Path(directory) / "home.db"), None)
            messages = _happy_messages()
            requests = (
                (READ_SKILL, {"skill": "memory_lookup"}, "turn_1"),
                (EXECUTE, {"capability": "memory.read", "arguments": {"memory_id": "wrong"}}, "turn_1"),
                (EXECUTE, {"capability": "shell", "arguments": {}}, "turn_1"),
                (READ_SKILL, {"skill": "memory_lookup"}, "other_turn"),
            )
            for index, (name, arguments, turn) in enumerate(requests, start=10):
                messages.insert(index - 7, {
                    "id": index, "method": "item/tool/call",
                    "params": {"threadId": "thr_1", "turnId": turn, "tool": name, "arguments": arguments},
                })
            process = _FakeProcess(messages)
            async def spawn(*_args, **_kwargs):
                return process
            async def call(name, arguments):
                return await call_chat_tool(continuity, name, arguments)
            events = [event async for event in stream_codex_app_server(
                ["codex", "app-server", "--stdio"], env={}, cwd="workspace", model="",
                prompt="test", image_paths=[], reasoning_summary="auto", spawn=spawn,
                dynamic_tools=chat_tools(continuity), call_dynamic_tool=call,
            )]
            results = [item["result"] for item in process.stdin.messages if "result" in item]
            self.assertEqual([result["success"] for result in results], [True, False, False, False])
            self.assertEqual([json.loads(result["contentItems"][0]["text"])["status"] for result in results],
                             ["succeeded", "failed", "unavailable", "unavailable"])
            self.assertEqual(events[-1].kind, "completed")

    async def test_streams_text_reasoning_usage_and_sends_safe_params(self):
        process = _FakeProcess(_happy_messages())

        async def spawn(*_args, **_kwargs):
            return process

        events = [
            event
            async for event in stream_codex_app_server(
                ["node", "codex.js", "app-server", "--stdio"],
                env={"CODEX_HOME": "isolated"},
                cwd="workspace",
                model="gpt-5.6-sol",
                prompt="完整提示词",
                image_paths=[r"C:\images\one.png"],
                reasoning_summary="auto",
                reasoning_effort="ultra",
                spawn=spawn,
            )
        ]

        text_events = [event.text for event in events if event.kind == "text_delta"]
        self.assertEqual("".join(text_events), "你好，宝宝。")
        self.assertLess(len(text_events), 2)
        self.assertEqual(
            "".join(event.text for event in events if event.kind == "reasoning_delta"),
            "先理解问题\n\n再组织回答",
        )
        phases = [event.kind for event in events]
        self.assertLess(phases.index("app_server_started"), phases.index("request_submitted"))
        self.assertLess(phases.index("request_submitted"), phases.index("raw_first_text"))
        self.assertLess(phases.index("raw_first_text"), phases.index("completed"))
        usage = [event.usage for event in events if event.kind == "usage"][-1]
        # Last-turn usage, not cumulative thread totals, drives per-reply diagnostics.
        self.assertEqual(usage["inputTokens"], 12)
        self.assertEqual(usage["cachedInputTokens"], 3)
        self.assertEqual(usage["totalTokens"], 20)
        cumulative = [event.turn_usage for event in events if event.kind == "usage"][-1]
        self.assertEqual(cumulative["totalTokens"], 200)
        self.assertTrue(any(event.kind == "activity" for event in events))

        sent = process.stdin.messages
        self.assertEqual([message.get("method") for message in sent[:4]], [
            "initialize", "initialized", "thread/start", "turn/start",
        ])
        thread_params = sent[2]["params"]
        self.assertEqual(thread_params["model"], "gpt-5.6-sol")
        self.assertEqual(thread_params["cwd"], "workspace")
        self.assertEqual(thread_params["approvalPolicy"], "never")
        self.assertEqual(thread_params["sandbox"], "read-only")
        self.assertTrue(thread_params["ephemeral"])
        turn_params = sent[3]["params"]
        self.assertEqual(turn_params["summary"], "auto")
        self.assertEqual(turn_params["effort"], "ultra")
        self.assertEqual(turn_params["input"][0], {"type": "text", "text": "完整提示词"})
        self.assertEqual(
            turn_params["input"][1],
            {"type": "localImage", "path": r"C:\images\one.png"},
        )
        self.assertTrue(process.stdin.closed)


    async def test_completed_snapshot_only_yields_missing_suffix(self):
        process = _FakeProcess(_happy_messages("你好，宝宝。尾巴"))

        async def spawn(*_args, **_kwargs):
            return process

        events = [
            event
            async for event in stream_codex_app_server(
                ["codex", "app-server"],
                env={},
                cwd="workspace",
                model="model",
                prompt="prompt",
                image_paths=[],
                reasoning_summary="auto",
                spawn=spawn,
            )
        ]

        text_events = [event.text for event in events if event.kind == "text_delta"]
        self.assertEqual("".join(text_events), "你好，宝宝。尾巴")
        self.assertLess(len(text_events), 3)

    async def test_completed_reply_preserves_private_suffix_after_multiple_items(self):
        private = '<feel>{"mood":"warm","intensity":4,"body":"感受"}</feel><satisfy>{"level":"light","drives":["social"]}</satisfy>'
        messages = _happy_messages()
        messages.insert(-1, {
            "method": "item/agentMessage/delta",
            "params": {"itemId": "msg_2", "delta": "第二段。"},
        })
        messages.insert(-1, {
            "method": "item/completed",
            "params": {"item": {"type": "agentMessage", "id": "msg_2", "text": "第二段。" + private}},
        })
        process = _FakeProcess(messages)

        async def spawn(*_args, **_kwargs):
            return process

        events = [
            event
            async for event in stream_codex_app_server(
                ["codex", "app-server"], env={}, cwd="workspace",
                model="model", prompt="prompt", image_paths=[],
                reasoning_summary="auto", spawn=spawn,
            )
        ]
        self.assertEqual(events[-1].kind, "completed")
        self.assertEqual(events[-1].text, "你好，宝宝。第二段。" + private)

    async def test_reconnecting_notice_does_not_abort_turn(self):
        messages = _happy_messages()
        messages.insert(
            3,
            {"method": "error", "params": {"error": {"message": "Stream interrupted"}, "willRetry": True}},
        )
        process = _FakeProcess(messages)

        async def spawn(*_args, **_kwargs):
            return process

        events = [
            event
            async for event in stream_codex_app_server(
                ["codex", "app-server"],
                env={}, cwd="workspace", model="model", prompt="prompt",
                image_paths=[], reasoning_summary="auto", spawn=spawn,
            )
        ]

        self.assertEqual(
            "".join(event.text for event in events if event.kind == "text_delta"),
            "你好，宝宝。",
        )
        self.assertEqual(events[-1].kind, "completed")
        phases = [event.kind for event in events]
        self.assertEqual(phases.count("reconnect_started"), 1)
        self.assertEqual(events[phases.index("reconnect_started")].text, "stream")
        self.assertEqual(phases.count("reconnect_ended"), 1)
        self.assertLess(phases.index("reconnect_started"), phases.index("reconnect_ended"))

    async def test_failed_turn_raises_protocol_error_and_closes_process(self):
        messages = _happy_messages()[:3] + [
            {
                "method": "turn/completed",
                "params": {
                    "turn": {
                        "id": "turn_1",
                        "status": "failed",
                        "error": {"message": "quota exhausted"},
                    }
                },
            }
        ]
        process = _FakeProcess(messages)

        async def spawn(*_args, **_kwargs):
            return process

        with self.assertRaisesRegex(CodexAppServerError, "quota exhausted"):
            async for _ in stream_codex_app_server(
                ["codex", "app-server"],
                env={}, cwd="workspace", model="model", prompt="prompt",
                image_paths=[], reasoning_summary="auto", spawn=spawn,
            ):
                pass

        methods = [message.get("method") for message in process.stdin.messages]
        self.assertIn("turn/interrupt", methods)
        self.assertTrue(process.stdin.closed)

    async def test_reconnecting_notices_do_not_reset_no_progress_timeout(self):
        process = _FakeProcess(_happy_messages()[:3])
        process.stdout = _RepeatingReader(
            _happy_messages()[:3],
            {"method": "error", "params": {"error": {"message": "Reconnecting... 2/5"}}},
        )

        async def spawn(*_args, **_kwargs):
            return process

        with self.assertRaises(CodexTurnTimeout) as raised:
            async for _ in stream_codex_app_server(
                ["codex", "app-server"], env={}, cwd="workspace", model="model",
                prompt="prompt", image_paths=[], reasoning_summary="auto", spawn=spawn,
                total_timeout_seconds=0.2, no_progress_timeout_seconds=0.03,
            ):
                pass

        self.assertEqual(raised.exception.kind, "no_progress")
        self.assertIn("turn/interrupt", [item.get("method") for item in process.stdin.messages])

    async def test_real_reasoning_progress_keeps_the_idle_watchdog_alive(self):
        messages = _happy_messages()[:3]
        for index in range(4):
            messages.append({
                "method": "item/reasoning/summaryTextDelta",
                "params": {"delta": f"step-{index}"},
            })
        messages.extend(_happy_messages()[3:])
        process = _FakeProcess(messages)

        original_readline = process.stdout.readline

        async def delayed_readline():
            await asyncio.sleep(0.01)
            return await original_readline()

        process.stdout.readline = delayed_readline

        async def spawn(*_args, **_kwargs):
            return process

        events = [
            event
            async for event in stream_codex_app_server(
                ["codex", "app-server"], env={}, cwd="workspace", model="model",
                prompt="prompt", image_paths=[], reasoning_summary="auto", spawn=spawn,
                total_timeout_seconds=0.8, no_progress_timeout_seconds=0.15,
            )
        ]

        self.assertEqual(events[-1].kind, "completed")

    async def test_effective_progress_cannot_extend_the_total_turn_timeout(self):
        process = _FakeProcess(_happy_messages()[:3])
        process.stdout = _RepeatingReader(
            _happy_messages()[:3],
            {"method": "item/reasoning/summaryTextDelta", "params": {"delta": "still working"}},
            delay=0.01,
        )

        async def spawn(*_args, **_kwargs):
            return process

        with self.assertRaises(CodexTurnTimeout) as raised:
            async for _ in stream_codex_app_server(
                ["codex", "app-server"], env={}, cwd="workspace", model="model",
                prompt="prompt", image_paths=[], reasoning_summary="auto", spawn=spawn,
                total_timeout_seconds=0.08, no_progress_timeout_seconds=0.2,
            ):
                pass

        self.assertEqual(raised.exception.kind, "total")


    async def test_native_web_search_items_are_captured_as_sources(self):
        messages = _happy_messages()
        messages.insert(3, {
            "method": "item/completed",
            "params": {"item": {"type": "webSearch", "id": "ws_1", "query": "旧港口", "action": {"type": "search"},
                                "results": [{"type": "url", "url": "https://example.com/a", "title": "灯塔",
                                             "published_at": "2026-03-04"}]}},
        })
        process = _FakeProcess(messages)
        async def spawn(*_args, **_kwargs):
            return process
        events = [event async for event in stream_codex_app_server(
            ["codex", "app-server", "--stdio"], env={}, cwd="workspace", model="",
            prompt="查旧港口", image_paths=[], reasoning_summary="auto", spawn=spawn,
        )]
        completed = next(event for event in events if event.kind == "completed")
        self.assertEqual(completed.sources[0]["url"], "https://example.com/a")
        self.assertEqual(completed.sources[0]["published_at"], "2026-03-04")

if __name__ == "__main__":
    unittest.main()
