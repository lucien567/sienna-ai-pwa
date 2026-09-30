import tempfile
import unittest
from pathlib import Path

from server.integrations import MemoryService, NodeExecutor


class IntegrationClientTest(unittest.IsolatedAsyncioTestCase):
    async def test_memory_service_uses_existing_xinchao_and_ob_contracts(self):
        calls = []

        async def request(path, method="GET", body=None, headers=None, timeout=8):
            calls.append((path, method, body, headers, timeout))
            if path.endswith("/v1/now"):
                return {"ok": True, "text": "NOW"}
            if body and body.get("params", {}).get("name") == "breath":
                return {"result": {"content": [{"text": "OB"}]}}
            return {"ok": True, "result": {"content": [{"text": "saved"}]}}

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            memory_file = home / "memory.md"
            memory_file.write_text("HOME", encoding="utf-8")
            shared_file = home / "shared.md"
            shared_file.write_text("SHARED", encoding="utf-8")
            service = MemoryService(
                base_url="http://127.0.0.1:18110",
                token="secret",
                home_files=[memory_file],
                shared_file=shared_file,
                request=request,
            )

            self.assertEqual(await service.read_now(), "NOW")
            self.assertIn("HOME", await service.read_home())
            self.assertEqual(await service.read_shared(), "SHARED")
            self.assertEqual(await service.read_ob(), "OB")
            await service.hold("remember")
            await service.record({
                "event_id": "event-1",
                "session_id": "session-1",
                "user_text": "hello",
                "assistant_text": "hi",
            })

        hold = next(body for _, _, body, _, _ in calls if body and body.get("params", {}).get("name") == "hold")
        self.assertEqual(hold["params"]["arguments"]["content"], "remember")
        event = next(body for path, _, body, _, _ in calls if path.endswith("/v1/conversation-event"))
        self.assertEqual(event["event_id"], "event-1")
        self.assertIn("她说：hello", event["exchange"])

    async def test_node_executor_sends_only_explicit_internal_commands(self):
        calls = []

        async def request(path, method="GET", body=None, headers=None, timeout=8):
            calls.append((path, method, body, headers, timeout))
            if path.endswith("/providers"):
                return {"providers": ["anthropic_compatible"]}
            if path.endswith("/provider/reply"):
                return {"text": "ok", "thread_id": "thread"}
            return {"ok": True}

        executor = NodeExecutor(
            base_url="http://127.0.0.1:8787/internal",
            secret="internal-secret",
            request=request,
        )
        job = {"provider_id": "anthropic_compatible", "text": "explicit"}

        self.assertEqual(await executor.available_providers(), {"anthropic_compatible"})
        self.assertEqual(await executor.execute(job), {"text": "ok", "thread_id": "thread"})
        await executor.notify_reply(9)

        self.assertEqual(calls[1][2], job)
        self.assertEqual(calls[2][2], {"message_id": 9})
        self.assertTrue(all(call[3]["X-Sienna-Internal"] == "internal-secret" for call in calls))


if __name__ == "__main__":
    unittest.main()
