import asyncio
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path

from server.storage import ChatStorage
from server.inner_actions import ActionService, enqueue, parse_inside, record_reply, archive, reply_receipts
from server.dreams import stamp

class InnerActionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.storage=ChatStorage(Path(self.tmp.name)/"test.sqlite")
        self.storage.initialize()
    def tearDown(self):
        self.tmp.cleanup()
    def test_inside_and_actual_receipt(self):
        letters=parse_inside('<inside>{"mark":"reflection","body":"我想再读一会儿。"}</inside>',{"reflection"})
        msg={"id":1,"conversation_id":"main","created_at":stamp(datetime.now(timezone.utc))}
        record_reply(self.storage,msg,letters,[("memory",{"memory_ids":[4]})])
        record_reply(self.storage,msg,letters,[("memory",{"memory_ids":[4]})])
        self.assertEqual(len(archive(self.storage)),1)
        self.assertEqual(len(reply_receipts(self.storage,1)),1)
        self.assertEqual(archive(self.storage)[0]["body"],letters[0]["body"])
    def test_expired_intent_not_inserted(self):
        t=datetime.now(timezone.utc)
        with self.storage._database() as db:
            self.assertIsNone(enqueue(db,source="expired",conversation_id="main",action="write",reason="past",
                earliest_at=stamp(t-timedelta(hours=2)),expires_at=stamp(t-timedelta(hours=1)),at=t))
    def test_disabled_and_silence_invalidation(self):
        async def generate(*args):
            self.fail("disabled action must not call model")
        service=ActionService(self.storage,generate)
        service.save_settings({"enabled":False})
        t=datetime.now(timezone.utc)
        with self.storage._database() as db:
            mid=enqueue(db,source="silence",conversation_id="main",action="write",reason="after silence",
                trigger={"type":"after_silence","user_message_id":1},earliest_at=stamp(t),expires_at=stamp(t+timedelta(hours=1)),at=t)
            db.execute("INSERT INTO messages(id,conversation_id,sender_id,role,text,created_at) VALUES(2,'main','sienna','user','回来了',?)",(stamp(t),))
        asyncio.run(service.tick())
        self.assertEqual(next(x for x in service.list()["intents"] if x["id"]==mid)["status"],"cancelled")
    def test_unavailable_action_rejected(self):
        async def generate(*args): return ""
        service=ActionService(self.storage,generate)
        with self.assertRaises(ValueError):
            service.save_settings({"enabled_actions":["notify"]})

    def test_reloaded_scheduler_does_not_execute_the_same_intent_twice(self):
        from unittest.mock import AsyncMock

        generate = AsyncMock(return_value='{"decision":"execute","body":"我的随记"}')
        service = ActionService(self.storage, generate)
        service.save_settings({"allow_night": True, "hooks": []})
        self.storage.save_message("main", "sienna", "codex", "user", "聊天原文", [])
        at = datetime.now(timezone.utc)
        with self.storage._database() as db:
            for _ in range(2):
                enqueue(db, source="fixture", conversation_id="main", action="write",
                        reason="测试重复触发", earliest_at=stamp(at),
                        expires_at=stamp(at+timedelta(hours=1)), at=at)

        reopened = ActionService(ChatStorage(self.storage.path), generate)

        async def tick_both():
            await asyncio.gather(service.tick(), reopened.tick())
            await reopened.tick()

        asyncio.run(tick_both())
        generate.assert_awaited_once()
        records = reopened.list()
        self.assertEqual([row["status"] for row in records["intents"]], ["succeeded"])
        self.assertEqual([row["body"] for row in records["notes"]], ["我的随记"])
        self.assertEqual(len(records["receipts"]), 1)
        self.assertEqual([row["text"] for row in self.storage.history("main", 0, 10)], ["聊天原文"])

    def test_disabling_hook_cancels_its_queued_and_running_intents(self):
        service = ActionService(self.storage, None)
        hook = service.settings()["hooks"][0]
        at = datetime.now(timezone.utc)
        with self.storage._database() as db:
            for source, hook_id in (("queued", hook["id"]), ("running", hook["id"]), ("other", "other")):
                intent = enqueue(db, source=source, conversation_id="main", action="write",
                                 reason="fixture", trigger={"hook_id": hook_id},
                                 earliest_at=stamp(at), expires_at=stamp(at+timedelta(hours=1)), at=at)
                if source == "running":
                    db.execute("UPDATE action_intents SET status='running' WHERE id=?", (intent,))

        service.save_settings({"hooks": [{**hook, "enabled": False}]})
        reopened = ActionService(ChatStorage(self.storage.path), None)
        self.assertEqual({row["source"]: row["status"] for row in reopened.list()["intents"]},
                         {"queued": "cancelled", "running": "cancelled", "other": "pending"})
