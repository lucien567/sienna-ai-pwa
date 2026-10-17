import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from server.integrations import MemoryService
from server.memory_write import MemoryWriteCoordinator, _memory_task_key, _native_source_document
from server.storage import ChatStorage


class NativeMemoryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.storage = ChatStorage(Path(self.temp.name) / "relay.db")
        self.storage.bind_conversation("main", "codex", "codex")
        self.user = self.storage.save_message(
            "main", "sienna", "codex", "user", "今天我画了纸船，放在书桌旁。", [],
        )
        self.reply = self.storage.save_message(
            "main", "lucien", "codex", "assistant", "我说可以给它留一个角落。", [],
        )

    def tearDown(self):
        self.temp.cleanup()

    async def test_autonomous_handoff_sends_raw_source_not_writer_diary(self):
        class Memory:
            def __init__(self):
                self.sources = []
                self.approved_hosts = []

            async def grow_raw_source(self, source, approved_host):
                self.sources.append(source)
                self.approved_hosts.append(approved_host)
                return {"tool": "grow", "success": True, "items": [{"bucket_id": "abcdef123456"}]}

        memory = Memory()
        async def gate(_policy, evidence, _route):
            self.assertTrue(evidence["native_gate_only"])
            return {"decision": "remember", "reason": "a lasting shared detail"}

        coordinator = MemoryWriteCoordinator(
            self.storage, memory, gate, autonomous_delay_seconds=0,
            native_grow_enabled=True, native_grow_approved_host="api.deepseek.com",
        )
        result = await coordinator.observe_turn(
            "main", self.user["id"], self.reply["id"], "autonomous",
        )
        self.assertEqual(result.status, "written")
        self.assertEqual(len(memory.sources), 1)
        self.assertEqual(memory.approved_hosts, ["api.deepseek.com"])
        self.assertIn(f"message_id={self.user['id']} role=user", memory.sources[0])
        self.assertIn("今天我画了纸船", memory.sources[0])
        self.assertNotIn("source_message_ids", memory.sources[0])

    async def test_sensitive_or_attachment_source_is_not_sent(self):
        evidence = {"conversation_id": "main", "messages": [
            {"id": 1, "role": "user", "text": "我的 token 是 abc", "created_at": "now", "attachments": []},
            {"id": 2, "role": "assistant", "text": "明白", "created_at": "now", "attachments": []},
        ]}
        with self.assertRaisesRegex(ValueError, "privacy review"):
            _native_source_document(evidence)
        evidence["messages"][0]["text"] = "今天画了纸船。"
        evidence["messages"][0]["attachments"] = [{"name": "private.png"}]
        with self.assertRaisesRegex(ValueError, "attachments"):
            _native_source_document(evidence)

    async def test_native_digest_without_approved_destination_never_calls_ob(self):
        class Memory:
            calls = 0

            async def grow_raw_source(self, *_args):
                self.calls += 1
                raise AssertionError("unapproved outbound")

        async def gate(*_args):
            return {"decision": "remember"}
        memory = Memory()
        coordinator = MemoryWriteCoordinator(
            self.storage, memory, gate, autonomous_delay_seconds=0,
            native_grow_enabled=True,
        )
        result = await coordinator.observe_turn(
            "main", self.user["id"], self.reply["id"], "autonomous",
        )
        self.assertEqual(result.status, "needs_confirmation")
        self.assertEqual(memory.calls, 0)

    async def test_uncertain_native_write_is_never_reissued(self):
        class Memory:
            calls = 0

            async def grow_raw_source(self, _source, _approved_host):
                self.calls += 1
                raise TimeoutError("synthetic response timeout")

        memory = Memory()
        async def gate(*_args):
            return {"decision": "remember"}
        coordinator = MemoryWriteCoordinator(
            self.storage, memory, gate, autonomous_delay_seconds=0,
            native_grow_enabled=True, native_grow_approved_host="api.deepseek.com",
        )
        first = await coordinator.observe_turn(
            "main", self.user["id"], self.reply["id"], "autonomous",
        )
        second = await coordinator.observe_turn(
            "main", self.user["id"], self.reply["id"], "autonomous",
        )
        self.assertEqual(first.status, "ob_failed")
        self.assertEqual(second.status, "failed")
        self.assertEqual(memory.calls, 1)

    async def test_native_backend_will_not_replay_legacy_autonomous_task(self):
        async def skip(*_args):
            return {"decision": "skip", "reason": "synthetic"}
        legacy = MemoryWriteCoordinator(
            self.storage, object(), skip, autonomous_delay_seconds=0,
        )
        await legacy.observe_turn("main", self.user["id"], self.reply["id"], "autonomous")
        old_key = _memory_task_key("main", self.user["id"], self.reply["id"],
                                   "autonomous", legacy.policy_version)
        native = MemoryWriteCoordinator(
            self.storage, object(), skip, autonomous_delay_seconds=0,
            native_grow_enabled=True,
        )
        with self.assertRaisesRegex(ValueError, "policy changed"):
            await native.retry_task(old_key)

    async def test_gateway_receipt_is_checked_against_original_source(self):
        service = MemoryService("http://local.invalid", "x", [], None)
        source = "[conversation_id=main message_id=1 role=user]\n合成原话"
        calls = []
        async def fake_tool(name, arguments, *, timeout=30):
            calls.append((name, arguments, timeout))
            return json.dumps({
                "schema": 1, "tool": "grow", "success": True,
                "source_ref": "src_" + hashlib.sha256(source.encode()).hexdigest(),
                "batch_id": "g_abcdef123456", "expected_items": 1,
                "embedding_warnings": 0,
                "items": [{"bucket_id": "abcdef123456", "action": "created"}],
            })
        service._tool = fake_tool
        result = await service.grow_raw_source(source, "api.deepseek.com")
        self.assertTrue(result["success"])
        self.assertEqual(calls[0][0], "grow")
        self.assertEqual(calls[0][1]["content"], source)
        self.assertEqual(calls[0][1]["approved_dehydration_host"], "api.deepseek.com")
        self.assertEqual(calls[0][2], 90)
        async def wrong_ref(*_args, **_kwargs):
            return (await fake_tool(*_args, **_kwargs)).replace(result["source_ref"], "src_" + "0" * 64)
        service._tool = wrong_ref
        with self.assertRaisesRegex(RuntimeError, "incomplete"):
            await service.grow_raw_source(source, "api.deepseek.com")


if __name__ == "__main__":
    unittest.main()
