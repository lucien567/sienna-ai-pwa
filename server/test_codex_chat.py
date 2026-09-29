import json
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from server.codex_chat import build_chat_environment, build_codex_command
from server.main import ChatRequest, chat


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


class ChatRouteTest(unittest.IsolatedAsyncioTestCase):
    async def test_route_encodes_stream_events_as_sse(self):
        async def fake_stream(_message):
            yield {"type": "chunk", "content": "你好"}
            yield {"type": "done", "ok": True}

        with patch("server.main.stream_chat_events", new=fake_stream):
            response = await chat(ChatRequest(message="  早上好  "))
            body = "".join([part async for part in response.body_iterator])

        events = [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]
        self.assertEqual(events[0], {"type": "chunk", "content": "你好"})
        self.assertEqual(events[-1], {"type": "done", "ok": True})

    async def test_route_rejects_whitespace_only_message(self):
        with self.assertRaises(HTTPException):
            await chat(ChatRequest(message="   "))


if __name__ == "__main__":
    unittest.main()
