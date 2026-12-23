import asyncio
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch
from server.storage import ChatStorage
from server.dreams import DEFAULTS, DreamService, decay_dreams, parse_topics, stamp, window
from server.thoughts import ThoughtPool

class DreamTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.storage=ChatStorage(Path(self.tmp.name)/"test.sqlite")
        self.storage.initialize()
    def tearDown(self):
        self.tmp.cleanup()
    def test_decay_and_pin(self):
        t=datetime(2026,1,1,0,tzinfo=timezone.utc)
        with self.storage._database() as db:
            row,_=self.storage._create_memory(db,"一场想象的梦",None,[],"experience",stamp(t),
                {"memory_type":"dream","title":"梦","weight":.5})
            plain,_=self.storage._create_memory(db,"经历",None,[],"experience",stamp(t),
                {"memory_type":"memory","mood":"warm","weight":.5})
            mid=row["id"]
            decay_dreams(db,t+timedelta(hours=12))
            def weight(i): return db.execute("SELECT weight FROM long_term_memories WHERE id=?",(i,)).fetchone()[0]
            self.assertAlmostEqual(weight(mid),.5*__import__("math").exp(-1))
            self.assertEqual(weight(plain["id"]),.5)
            db.execute("UPDATE long_term_memories SET pinned=1 WHERE id=?",(mid,))
            decay_dreams(db,t+timedelta(hours=24))
            self.assertAlmostEqual(weight(mid),.5*__import__("math").exp(-1))
            db.execute("UPDATE long_term_memories SET pinned=0 WHERE id=?",(mid,))
            decay_dreams(db,t+timedelta(hours=48))
            self.assertAlmostEqual(weight(mid),.15)
            self.assertEqual(db.execute("SELECT content FROM long_term_memories WHERE id=?",(mid,)).fetchone()[0],"一场想象的梦")
    def test_window_and_topics(self):
        t=datetime(2026,1,1,0,tzinfo=timezone.utc)
        self.assertTrue(window(t,DEFAULTS))
        self.assertFalse(window(t+timedelta(hours=8),DEFAULTS))
        self.assertEqual(len(parse_topics('<topics>[{},{},{},{}]</topics>')),3)
    def test_scheduler_and_manual_generation(self):
        async def generate(prompt,conversation_id,settings):
            self.assertIn("不是聊天回复",prompt)
            return '<dream>{"title":"图书馆","body":"梦里我走进一座图书馆。"}</dream><topics>[{"body":"我想继续探索图书馆","keywords":["图书馆"],"drive":"explore"}]</topics>'
        service=DreamService(self.storage,generate)
        t=datetime.now(timezone.utc)-timedelta(hours=4)
        with self.storage._database() as db:
            db.execute("INSERT INTO messages(conversation_id,sender_id,role,text,created_at) VALUES('main','sienna','user','今天聊书',?)",(stamp(t),))
        result=asyncio.run(service.tick(manual=True))
        self.assertEqual(result["status"],"succeeded")
        row=self.storage.read_memory(result["memory_id"])
        self.assertEqual(row["memory_type"],"dream")
        self.assertEqual(row["weight"],.5)
        self.assertEqual(len(ThoughtPool(self.storage).list()),1)
        with self.storage._database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone()[0],1)
        c=service.settings()
        c.update(start_hour=0,end_hour=23,interval_hours=20)
        service.save_settings(c)
        self.assertIsNone(service._claim(False,datetime.now(timezone.utc)))
    def test_automatic_failure_spends_quota_across_restart_but_manual_remains_available(self):
        now = datetime(2026, 1, 1, 0, tzinfo=timezone.utc)
        calls = []

        async def generate(*args):
            calls.append(1)
            raise TimeoutError("mock timeout")

        original = DreamService(self.storage, generate)
        with self.storage._database() as db:
            db.execute(
                "INSERT INTO messages(conversation_id,sender_id,role,text,created_at) "
                "VALUES('main','sienna','user','你好',?)", (stamp(now - timedelta(hours=4)),),
            )
        with patch("server.dreams.now_utc", return_value=now):
            self.assertEqual(asyncio.run(original.tick())["status"], "failed")
        reopened = DreamService(ChatStorage(Path(self.tmp.name) / "test.sqlite"), generate)
        with patch("server.dreams.now_utc", return_value=now + timedelta(hours=1)):
            self.assertEqual(asyncio.run(reopened.tick())["status"], "not_eligible")
            self.assertEqual(asyncio.run(reopened.tick(manual=True))["status"], "failed")
            self.assertEqual(asyncio.run(reopened.tick())["status"], "not_eligible")
        with patch("server.dreams.now_utc", return_value=now + timedelta(days=1)):
            self.assertEqual(asyncio.run(reopened.tick())["status"], "failed")
        self.assertEqual(calls, [1, 1, 1])

    def test_daily_retry_and_after_window_recovery(self):
        now = datetime(2026, 1, 1, 6, tzinfo=timezone.utc)  # 14:00 Shanghai
        calls = []

        async def generate(*args):
            calls.append(1)
            if len(calls) < 3:
                raise ValueError("explicit failure")
            return '<dream>{"title":"梦","body":"走进图书馆。第%d次"} </dream>' % len(calls)

        service = DreamService(self.storage, generate)
        with self.storage._database() as db:
            db.execute("INSERT INTO messages(conversation_id,sender_id,role,text,created_at) VALUES('main','sienna','user','你好',?)",
                       (stamp(now - timedelta(minutes=31)),))
        for offset, expected in [(0,"failed"), (59,"not_eligible"), (60,"failed"),
                                 (120,"succeeded"), (180,"not_eligible")]:
            with patch("server.dreams.now_utc", return_value=now + timedelta(minutes=offset)):
                self.assertEqual(asyncio.run(service.tick())["status"], expected)
        self.assertEqual(len(calls), 3)
        self.assertEqual(next(day for day in service.daily_history() if day["local_day"] == "2026-01-01")["attempts"], 3)
        self.assertEqual(next(day for day in service.daily_history() if day["local_day"] == "2026-01-01")["status"], "succeeded")
        with patch("server.dreams.now_utc", return_value=now + timedelta(hours=13)):
            self.assertEqual(asyncio.run(service.tick())["status"], "succeeded")

    def test_three_explicit_failures_stop_for_the_day(self):
        now = datetime(2026, 1, 1, 0, tzinfo=timezone.utc)
        async def generate(*args):
            raise ValueError("explicit failure")
        service = DreamService(self.storage, generate)
        with self.storage._database() as db:
            db.execute("INSERT INTO messages(conversation_id,sender_id,role,text,created_at) VALUES('main','sienna','user','你好',?)",
                       (stamp(now - timedelta(hours=1)),))
        for hours in range(4):
            with patch("server.dreams.now_utc", return_value=now + timedelta(hours=hours)):
                self.assertEqual(asyncio.run(service.tick())["status"], "failed" if hours < 3 else "not_eligible")
        self.assertEqual(len(service.history()), 3)
        self.assertEqual(next(day for day in service.daily_history() if day["local_day"] == "2026-01-01")["attempts"], 3)

    def test_malformed_dream_is_not_recovered_and_saved(self):
        async def generate(*args):
            return '<dream>{"title":"图书馆","body":"我在图书馆。",</dream>'

        service = DreamService(self.storage, generate)
        with self.storage._database() as db:
            db.execute(
                "INSERT INTO messages(conversation_id,sender_id,role,text,created_at) "
                "VALUES('main','sienna','user','你好',?)", (stamp(datetime.now(timezone.utc)),),
            )
        self.assertEqual(asyncio.run(service.tick(manual=True))["status"], "failed")
        self.assertIsNone(service.history()[0]["memory_id"])

    def test_automatic_and_manual_claims_use_same_database_lock(self):
        now = datetime(2026, 1, 1, 0, tzinfo=timezone.utc)
        service = DreamService(self.storage, None)
        another = DreamService(ChatStorage(Path(self.tmp.name) / "test.sqlite"), None)
        with self.storage._database() as db:
            db.execute(
                "INSERT INTO messages(conversation_id,sender_id,role,text,created_at) "
                "VALUES('main','sienna','user','你好',?)", (stamp(now - timedelta(hours=4)),),
            )
        automatic = service._claim(False, now)
        self.assertIsNotNone(automatic)
        self.assertIsNone(another._claim(True, now))
