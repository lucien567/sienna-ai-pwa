import copy
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from server.drives import (DEFAULTS, DriveEngine, active_moods, advance, apply_feels,
                           effect_values, load_state, save_state, validate_config)
from server.memory_tags import parse_memory_tags, strip_memory_tags
from server.storage import ChatStorage

class DriveTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.storage=ChatStorage(Path(self.tmp.name)/"test.sqlite")
        self.storage.initialize()
        self.engine=DriveEngine(self.storage)
    def tearDown(self):
        self.tmp.cleanup()
    def test_custom_registry(self):
        c=copy.deepcopy(DEFAULTS)
        c["drives"]["create"]={"label":"创造"}
        c["moods"]["relief"]={"label":"安心","links":["create"],"fallback":"create"}
        self.engine.save_config(c)
        cfg=self.engine.config()
        self.assertIn("relief",active_moods(cfg))
        records, errors=parse_memory_tags('<feel>{"mood":"relief","intensity":7,"body":"安心","drive_effects":{"create":0.08}}</feel>',source_ids=[1],moods=active_moods(cfg))
        self.assertEqual(errors,0)
        self.assertEqual(records[0]["drive_effects"],{"create":.08})
        self.engine.reset_config()
        self.assertFalse(self.engine.config()["moods"]["relief"]["enabled"])
    def test_chat_instructions_follow_configured_limits(self):
        c = copy.deepcopy(DEFAULTS)
        c.update(max_feels=4, max_dimensions=2, max_effect=.15, round_effect=.25)
        self.engine.save_config(c)
        prompt = self.engine.instructions(chat=True)
        self.assertIn("每轮最多4个感受", prompt)
        self.assertIn("最多2个维度", prompt)
        self.assertIn("上限0.15", prompt)
        self.assertIn("上限0.25", prompt)
        self.assertIn("drive_effects", prompt)
        self.assertIn("<satisfy>", prompt)
        self.assertNotIn("普通技术交流无需记录", prompt)
        self.assertNotIn("尴尬想解释", prompt)
        background = self.engine.instructions()
        self.assertIn("上限0.15", background)
        self.assertIn("上限0.25", background)
        self.assertIn("后台整理不使用 satisfy", background)
        self.assertNotIn("<satisfy>", background)
        self.assertNotIn("普通技术交流无需记录", background)
        self.assertNotIn("尴尬想解释", background)

    def test_effect_bounds_and_receipt(self):
        t=datetime(2026,1,1,12,tzinfo=timezone.utc)
        record={"metadata":{"mood":"flutter"},"source_ids":[1,2],
                "drive_effects":{"intimacy":.9,"possess":.8,"social":.6,"invalid":1}}
        with self.storage._database() as db:
            apply_feels(db,[record],t)
            a=load_state(db,DEFAULTS,t)
            apply_feels(db,[record],t)
            b=load_state(db,DEFAULTS,t)
        self.assertEqual(a["values"],b["values"])
        self.assertAlmostEqual(sum(a["values"][k]-v["initial"] for k,v in DEFAULTS["drives"].items()),.30)
        self.assertEqual(effect_values({},DEFAULTS["moods"]["flutter"],DEFAULTS),{})
        self.assertEqual(effect_values(None,DEFAULTS["moods"]["flutter"],DEFAULTS),{"intimacy":.03})
    def test_persistent_retreat(self):
        t=datetime(2026,1,1,4,tzinfo=timezone.utc)
        with self.storage._database() as db:
            s=load_state(db,DEFAULTS,t)
            s["values"]["explore"]=.85
            save_state(db,s)
            s=advance(db,DEFAULTS,t+timedelta(hours=1))
            self.assertAlmostEqual(s["values"]["explore"],.80,places=5)
            s["values"]["explore"]=.30
            save_state(db,s)
            s=advance(db,DEFAULTS,t+timedelta(hours=2))
            self.assertAlmostEqual(s["values"]["explore"],.34,places=5)
            self.assertNotIn("intent", s)

    def test_obsolete_candidate_settings_are_accepted_and_ignored(self):
        old = dict(DEFAULTS, candidate=.9, gap=.1, stable_minutes=5)
        restored = validate_config(old)
        self.assertEqual(restored, validate_config(DEFAULTS))

    def test_actual_action_receipt(self):
        a=self.engine.snapshot()
        b=self.engine.complete("chat","reply:1",{"level":"medium","drives":["intimacy"]})
        self.assertLess(b["values"]["intimacy"],a["values"]["intimacy"])
        self.engine.complete("chat","reply:1",{"level":"medium","drives":["intimacy"]})
        self.assertEqual(len([e for e in self.engine.events() if e["source"]=="chat:reply:1"]),1)
    def test_saved_chat_defaults_are_removed_but_explicit_settings_work(self):
        config = copy.deepcopy(DEFAULTS)
        config["actions"]["chat"].update(satisfy={"social": .97}, stimulate={"solitude": .01})
        config["actions"]["read"]["stimulate"] = {"explore": .07}
        with self.storage._database() as db:
            db.execute("INSERT INTO app_preferences(key,value) VALUES('drive_registry',?)", (json.dumps(config),))
        self.assertEqual(self.engine.config()["actions"]["chat"]["satisfy"], {})
        self.assertEqual(self.engine.config()["actions"]["chat"]["stimulate"], {})
        self.assertEqual(self.engine.config()["actions"]["read"]["stimulate"], {"explore": .07})
        self.engine.save_config(config)
        self.assertEqual(self.engine.config()["actions"]["chat"]["satisfy"], {"social": .97})
        self.assertEqual(self.engine.config()["actions"]["chat"]["stimulate"], {"solitude": .01})

    def test_feel_event_reports_the_applied_delta_after_clamping(self):
        t = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
        record = {"metadata": {"mood": "sweet"}, "source_ids": [1, 2],
                  "drive_effects": {"intimacy": .15}}
        with self.storage._database() as db:
            state = load_state(db, DEFAULTS, t)
            state["values"]["intimacy"] = .95
            save_state(db, state)
            apply_feels(db, [record], t, reply_id=2)
            apply_feels(db, [record], t, reply_id=2)
            self.assertEqual(load_state(db, DEFAULTS, t)["values"]["intimacy"], 1)
        event, = self.engine.events()
        self.assertEqual(event["source"], "feel:reply:2")
        self.assertAlmostEqual(event["effects"]["intimacy"], .05)

    def test_validation_and_private_tags(self):
        with self.assertRaises(ValueError):
            validate_config({"high":.3,"low":.5})
        self.assertEqual(strip_memory_tags('你好<satisfy>{"level":"light"}</satisfy>'),"你好")
