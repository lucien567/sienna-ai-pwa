import tempfile
import unittest
from pathlib import Path

from server.integrations import MemoryService, NodeExecutor, NodeIntegrationError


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
            if path.endswith("/settings"):
                return {"claude": [{"provider_id": "openai_compatible"}]}
            if path.endswith("/push/public-key"):
                return {"key": "public-key"}
            return {"ok": True}

        executor = NodeExecutor(
            base_url="http://127.0.0.1:8092/internal",
            secret="internal-secret",
            request=request,
        )
        job = {"provider_id": "anthropic_compatible", "text": "explicit"}

        self.assertEqual(await executor.available_providers(), {"anthropic_compatible"})
        self.assertEqual(await executor.execute(job), {"text": "ok", "thread_id": "thread"})
        self.assertEqual(await executor.settings(), [{"provider_id": "openai_compatible"}])
        await executor.update_settings("openai_compatible", {"model": "model"})
        self.assertEqual(await executor.vapid_public_key(), "public-key")
        await executor.subscribe({"endpoint": "https://push.test", "keys": {}}, "test-agent")
        await executor.unsubscribe("https://push.test")
        await executor.test_push()
        await executor.notify_reply(9)

        self.assertEqual(calls[1][2], job)
        self.assertEqual(calls[3][1:3], ("PUT", {"model": "model"}))
        self.assertEqual(calls[5][2], {
            "subscription": {"endpoint": "https://push.test", "keys": {}},
            "user_agent": "test-agent",
        })
        self.assertEqual(calls[6][1:3], ("DELETE", {"endpoint": "https://push.test"}))
        self.assertEqual(calls[8][2], {"message_id": 9})
        self.assertTrue(all(call[3]["X-Sienna-Internal"] == "internal-secret" for call in calls))

    async def test_node_executor_hides_transport_failures(self):
        async def failing_request(*_args, **_kwargs):
            raise OSError("http://127.0.0.1:8092 leaked-detail")

        executor = NodeExecutor(
            base_url="http://127.0.0.1:8092/internal",
            secret="internal-secret",
            request=failing_request,
        )
        with self.assertRaisesRegex(NodeIntegrationError, "Node executor unavailable") as raised:
            await executor.settings()
        self.assertNotIn("8092", str(raised.exception))
        self.assertNotIn("internal-secret", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
