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

            async def grow_raw_source(self, source):
                self.sources.append(source)
                return {"tool": "grow", "success": True, "items": [{"bucket_id": "abcdef123456"}]}

        memory = Memory()
        async def gate(_policy, evidence, _route):
            self.assertTrue(evidence["native_gate_only"])
            return {"decision": "remember", "reason": "a lasting shared detail"}

        coordinator = MemoryWriteCoordinator(
            self.storage, memory, gate, autonomous_delay_seconds=0,
            native_grow_enabled=True,
        )
        result = await coordinator.observe_turn(
            "main", self.user["id"], self.reply["id"], "autonomous",
        )
        self.assertEqual(result.status, "written")
        self.assertEqual(len(memory.sources), 1)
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

    async def test_uncertain_native_write_is_never_reissued(self):
        class Memory:
            calls = 0

            async def grow_raw_source(self, _source):
                self.calls += 1
                raise TimeoutError("synthetic response timeout")

        memory = Memory()
        async def gate(*_args):
            return {"decision": "remember"}
        coordinator = MemoryWriteCoordinator(
            self.storage, memory, gate, autonomous_delay_seconds=0,
            native_grow_enabled=True,
        )
        first = await coordinator.observe_turn(
            "main", self.user["id"], self.reply["id"], "autonomous",
        )
        second = await coordinator.observe_turn(
            "main", self.user["id"], self.reply["id"], "autonomous",
        )
        self.assertEqual(first.status, "result_uncertain")
        self.assertEqual(second.status, "result_uncertain")
        self.assertEqual(memory.calls, 1)

    async def test_autonomous_i_candidate_does_not_need_sienna_approval_or_grow(self):
        class Memory:
            def __init__(self):
                self.i_calls = []

            async def write_i_candidate(self, name, arguments):
                self.i_calls.append((name, arguments))
                return "🌱 我觉得 [patterns] →abcdef123456\n仍是候选"

        memory = Memory()

        async def gate(_policy, evidence, _route):
            return {
                "decision": "skip",
                "reason": "no durable shared event",
                "i_candidate": {
                    "statement": "我倾向把不确定说清楚，再继续判断。",
                    "aspect": "patterns",
                    "reason": "双方原话支持这是一种可继续观察的回应方式。",
                    "source_message_ids": [self.user["id"], self.reply["id"]],
                    "quotes": [
                        {"message_id": self.user["id"], "text": "今天我画了纸船"},
                        {"message_id": self.reply["id"], "text": "我说可以给它留一个角落"},
                    ],
                },
            }

        review_dir = Path(self.temp.name) / "personality"
        coordinator = MemoryWriteCoordinator(
            self.storage, memory, gate, autonomous_delay_seconds=0,
            native_grow_enabled=True, personality_review_dir=review_dir,
        )
        result = await coordinator.observe_turn(
            "main", self.user["id"], self.reply["id"], "autonomous",
        )
        self.assertEqual(result.status, "skipped")
        self.assertEqual(len(memory.i_calls), 1)
        self.assertEqual(memory.i_calls[0][0], "sienna_i_candidate")
        self.assertNotIn("supersedes", memory.i_calls[0][1])
        self.assertEqual(len(list(review_dir.glob("*-candidate-result.json"))), 1)

    async def test_candidate_failure_does_not_change_successful_native_memory_write(self):
        class Memory:
            def __init__(self):
                self.sources = []

            async def write_i_candidate(self, _name, _arguments):
                raise TimeoutError("synthetic uncertain candidate")

            async def grow_raw_source(self, source):
                self.sources.append(source)
                return {"tool": "grow", "success": True,
                        "items": [{"bucket_id": "abcdef123456"}]}

        async def gate(_policy, _evidence, _route):
            return {
                "decision": "remember", "reason": "durable scene",
                "i_candidate": {
                    "statement": "我倾向把不确定说清楚，再继续判断。",
                    "aspect": "patterns", "reason": "合成的双方原话支持。",
                    "source_message_ids": [self.user["id"], self.reply["id"]],
                    "quotes": [
                        {"message_id": self.user["id"], "text": "今天我画了纸船"},
                        {"message_id": self.reply["id"], "text": "我说可以给它留一个角落"},
                    ],
                },
            }

        memory = Memory()
        coordinator = MemoryWriteCoordinator(
            self.storage, memory, gate, autonomous_delay_seconds=0,
            native_grow_enabled=True,
            personality_review_dir=Path(self.temp.name) / "personality-failure",
        )
        with self.assertLogs("server.memory_write", level="WARNING"):
            result = await coordinator.observe_turn(
                "main", self.user["id"], self.reply["id"], "autonomous",
            )
        self.assertEqual(result.status, "written")
        self.assertEqual(len(memory.sources), 1)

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
        service = MemoryService("http://local.invalid", "x", [])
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
        result = await service.grow_raw_source(source)
        self.assertTrue(result["success"])
        self.assertEqual(calls[0][0], "grow")
        self.assertEqual(calls[0][1]["content"], source)
        self.assertNotIn("approved_dehydration_host", calls[0][1])
        self.assertEqual(calls[0][2], 90)
        async def wrong_ref(*_args, **_kwargs):
            return (await fake_tool(*_args, **_kwargs)).replace(result["source_ref"], "src_" + "0" * 64)
        service._tool = wrong_ref
        with self.assertRaisesRegex(RuntimeError, "partial_receipt") as caught:
            await service.grow_raw_source(source)
        self.assertTrue(caught.exception.outcome_uncertain)

    async def test_i_candidate_inspection_contract_fails_closed(self):
        service = MemoryService("http://local.invalid", "x", [])
        bucket_id = "abcdef123456"

        async def valid(name, arguments, *, timeout=30):
            self.assertEqual((name, arguments), (
                "sienna_i_inspect", {"bucket_id": bucket_id},
            ))
            return json.dumps({
                "schema": 1, "tool": "I", "operation": "inspect_candidate",
                "bucket_id": bucket_id, "stage": "candidate", "aspect": "patterns",
                "dream_dates": ["2026-10-17", "2026-10-18", "2026-10-19"],
                "promotion_threshold": 3, "promotion_ready": True,
                "promoted_to": "", "supersedes": "",
            })
        service._tool = valid
        self.assertTrue((await service.inspect_i_candidate(bucket_id))["promotion_ready"])

        async def malformed(*_args, **_kwargs):
            return json.dumps({
                "schema": 1, "tool": "I", "operation": "inspect_candidate",
                "bucket_id": bucket_id, "stage": "candidate",
                "dream_dates": [], "promotion_threshold": 3, "promotion_ready": True,
            })
        service._tool = malformed
        with self.assertRaisesRegex(RuntimeError, "incomplete"):
            await service.inspect_i_candidate(bucket_id)


if __name__ == "__main__":
    unittest.main()
