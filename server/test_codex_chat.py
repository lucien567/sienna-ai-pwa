import unittest
from unittest.mock import patch

from server.codex_app_server import CodexAppServerEvent
from server.codex_chat import (
    build_chat_environment,
    build_codex_command,
    build_model_input,
    summarize_context,
)
from server.context_projection import ProjectionResult, SummaryRequest
from server.main import collect_codex_reply


class CodexChatConfigurationTest(unittest.TestCase):
    @patch("server.codex_chat.shutil.which", return_value=r"C:\\Codex\\codex.exe")
    def test_command_uses_existing_codex_and_disables_tools(self, _which):
        command = build_codex_command()

        self.assertEqual(command[0], r"C:\\Codex\\codex.exe")
        self.assertEqual(command[-2:], ["app-server", "--stdio"])
        self.assertIn("features.shell_tool=false", command)
        self.assertNotIn("", command)

    def test_chat_environment_drops_desktop_task_state(self):
        with patch.dict(
            "server.codex_chat.os.environ",
            {"CODEX_THREAD_ID": "task", "SAFE_VALUE": "kept"},
            clear=True,
        ):
            environment = build_chat_environment()

        self.assertNotIn("CODEX_THREAD_ID", environment)
        self.assertEqual(environment["SAFE_VALUE"], "kept")
        self.assertIn("AionsHome", environment["CODEX_HOME"])


class ChatCollectionTest(unittest.IsolatedAsyncioTestCase):
    async def test_collects_stream_events_inside_fastapi(self):
        calls = []

        async def fake_stream(message, image_paths):
            calls.append((message, image_paths))
            yield {"type": "chunk", "content": "你好"}
            yield {"type": "done", "ok": True}

        with (
            patch("server.main.prepare_chat_prompt", return_value="final prompt"),
            patch("server.main.stream_chat_events", new=fake_stream),
        ):
            reply = await collect_codex_reply("main", 7, {
                "home_memory": "",
                "ob_memory": "",
                "shared_memory": "",
                "request_context": "",
            }, [{"kind": "image", "path": r"C:\images\scan.png"}])

        self.assertEqual(reply, "你好")
        self.assertEqual(calls, [("final prompt", [r"C:\images\scan.png"])])


class ContextInputTest(unittest.IsolatedAsyncioTestCase):
    async def test_summary_prompt_contains_only_capsule_and_raw_evidence(self):
        prompts = []

        async def fake_stream(*_args, **kwargs):
            prompts.append(kwargs["prompt"])
            yield CodexAppServerEvent("text_delta", text='{"items":[],"bridge":""}')
            yield CodexAppServerEvent("completed")

        request = SummaryRequest(
            previous_capsule={"items": [], "bridge": "previous state"},
            messages=[
                {
                    "id": 4,
                    "conversation_id": "main",
                    "role": "user",
                    "text": "look at this",
                    "attachments": '[{"name":"scan.png"}]',
                }
            ],
            proposed_covered_through_message_id=4,
            rebuild=False,
        )
        rebuild = SummaryRequest(
            previous_capsule={"items": [], "bridge": "must be omitted"},
            messages=request.messages,
            proposed_covered_through_message_id=4,
            rebuild=True,
        )

        with patch("server.codex_chat.stream_codex_app_server", new=fake_stream):
            result = await summarize_context(request)
            await summarize_context(rebuild)

        self.assertEqual(result, '{"items":[],"bridge":""}')
        prompt = prompts[0]
        self.assertIn("previous state", prompt)
        self.assertIn("message_id=4", prompt)
        self.assertIn("role=user", prompt)
        self.assertIn("look at this", prompt)
        self.assertIn("[attachment sent: scan.png]", prompt)
        self.assertIn("active, open, decision, correction", prompt)
        self.assertIn("12 items", prompt)
        self.assertIn("1,500", prompt)
        self.assertIn("2,000", prompt)
        self.assertNotIn("must be omitted", prompts[1])

    def test_final_input_orders_capsule_external_context_and_raw_tail(self):
        projection = ProjectionResult(
            capsule={"items": [], "bridge": "unfinished"},
            tail=[
                {
                    "id": 8,
                    "conversation_id": "main",
                    "role": "assistant",
                    "text": "earlier reply",
                    "attachments": "[]",
                },
                {
                    "id": 9,
                    "conversation_id": "main",
                    "role": "user",
                    "text": "current user text",
                    "attachments": '[{"name":"note.txt"}]',
                },
            ],
            state_to_persist=None,
            mode="plain",
        )

        prompt = build_model_input(
            projection,
            {
                "home_memory": "home secret",
                "ob_memory": "OB secret",
                "shared_memory": "shared note",
                "request_context": "current weather",
            },
        )

        self.assertLess(prompt.index("<context_capsule>"), prompt.index("<one_turn_context>"))
        self.assertLess(prompt.index("<one_turn_context>"), prompt.index("<conversation_tail>"))
        self.assertIn("home secret", prompt)
        self.assertIn("OB secret", prompt)
        self.assertIn("shared note", prompt)
        self.assertIn("current weather", prompt)
        self.assertIn("[attachment sent: note.txt]", prompt)
        self.assertEqual(prompt.count("current user text"), 1)
        self.assertGreater(prompt.index("current user text"), prompt.index("earlier reply"))


if __name__ == "__main__":
    unittest.main()
