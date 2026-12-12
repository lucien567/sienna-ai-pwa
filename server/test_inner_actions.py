import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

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

    def test_exhausted_daily_quota_blocks_new_intents_until_local_midnight(self):
        generate = AsyncMock(return_value='```json\n{"decision":"none"}\n```')
        service = ActionService(self.storage, generate)
        hook = {"id": "reply", "type": "event", "event": "reply", "action": "write"}
        service.save_settings({"allow_night": True, "daily_limit": 1, "hooks": [hook]})
        midnight = datetime(2026, 12, 6, 16, tzinfo=timezone.utc)
        self.storage.save_message("main", "sienna", "codex", "user", "原话", [])
        self.storage.save_message("main", "lucien", "codex", "assistant", "第一次回复", [])

        with patch("server.inner_actions.now", return_value=midnight - timedelta(hours=1)):
            asyncio.run(service.tick())
            self.assertEqual(service.list()["quota"]["remaining"], 0)
        self.storage.save_message("main", "lucien", "codex", "assistant", "新的回复", [])
        with patch("server.inner_actions.now", return_value=midnight - timedelta(minutes=1)):
            asyncio.run(service.tick())
            self.assertEqual(len(service.list()["intents"]), 1)
        with patch("server.inner_actions.now", return_value=midnight):
            asyncio.run(service.tick())
            asyncio.run(service.tick())
            records = service.list()
        self.assertEqual(records["quota"]["remaining"], 0)
        self.assertEqual([row["status"] for row in records["intents"]], ["skipped", "skipped"])
        self.assertEqual(len(records["decisions"]), 2)
        self.assertEqual(records["receipts"], [])
        self.assertEqual(generate.await_count, 2)

    def test_failed_decision_keeps_call_details_without_requeueing(self):
        raw = '```json\n{"decision":' + "broken " * 100
        usage = {"prompt_tokens": 13, "completion_tokens": 2, "total_tokens": 15}

        async def invalid_answer(_prompt, _conversation, options):
            options["observe"]({"provider_id": "openai_compatible", "model": "actual-model", "usage": usage})
            return raw

        generate = AsyncMock(side_effect=invalid_answer)
        service = ActionService(self.storage, generate)
        service.save_settings({"allow_night": True, "hooks": []})
        at = datetime.now(timezone.utc)
        self.storage.save_message("main", "sienna", "codex", "user", "原话", [])
        with self.storage._database() as db:
            enqueue(db, source="fixture", conversation_id="main", action="write", reason="测试",
                    earliest_at=stamp(at), expires_at=stamp(at + timedelta(hours=1)), at=at)
        with self.assertLogs("server.inner_actions", "WARNING"):
            asyncio.run(service.tick())
        with patch("server.inner_actions.now", return_value=at + timedelta(minutes=20)):
            asyncio.run(service.tick())
        generate.assert_awaited_once()
        records = service.list()
        intent, = records["intents"]
        decision, = records["decisions"]
        self.assertEqual((intent["status"], decision["status"]), ("failed", "failed"))
        self.assertEqual((decision["provider_id"], decision["model"], decision["usage"]),
                         ("openai_compatible", "actual-model", usage))
        self.assertIn("JSONDecodeError", decision["error"])
        self.assertEqual(decision["response_excerpt"], raw[:400])
        self.assertEqual(records["receipts"], [])

    def test_failed_and_timed_out_attempts_use_quota_without_retrying(self):
        attempted = []

        async def respond(_prompt, _conversation, options):
            attempted.append(options["hook_turn_data"]["reason"])
            if attempted[-1] == "provider-error":
                raise RuntimeError("fixture failure")
            if attempted[-1] == "timeout":
                await asyncio.Event().wait()
            return '{"decision":"none"}'

        service = ActionService(self.storage, respond)
        service.save_settings({"allow_night": True, "hooks": [], "daily_limit": 2, "decision_interval": 1})
        midnight = datetime(2026, 12, 6, 16, tzinfo=timezone.utc)
        at = midnight - timedelta(minutes=10)
        self.storage.save_message("main", "sienna", "codex", "user", "原话", [])
        with self.storage._database() as db:
            for name in ("provider-error", "timeout", "new-intent"):
                enqueue(db, source=name, conversation_id="main", action="write", reason=name,
                        earliest_at=stamp(at), expires_at=stamp(at + timedelta(hours=1)), at=at)

        with self.assertLogs("server.inner_actions", "WARNING"):
            with patch("server.inner_actions.now", return_value=at):
                asyncio.run(service.tick())
                self.assertEqual(service.list()["quota"]["used"], 1)
            timeout = asyncio.timeout
            with patch("server.inner_actions.now", return_value=at + timedelta(minutes=1)), \
                 patch("server.inner_actions.asyncio.timeout", side_effect=lambda _: timeout(0)):
                asyncio.run(service.tick())
                self.assertEqual(service.list()["quota"]["used"], 2)

        with patch("server.inner_actions.now", return_value=midnight - timedelta(minutes=1)):
            asyncio.run(service.tick())
            self.assertEqual(attempted, ["provider-error", "timeout"])
            self.assertEqual(service.list()["quota"]["remaining"], 0)
        with patch("server.inner_actions.now", return_value=midnight):
            asyncio.run(service.tick())
            records = service.list()
        self.assertEqual(attempted, ["provider-error", "timeout", "new-intent"])
        self.assertEqual(records["quota"]["used"], 1)
        self.assertEqual([row["status"] for row in records["intents"]], ["skipped", "failed", "failed"])
        self.assertEqual([row.get("error") for row in records["decisions"]], [None, "TimeoutError", "RuntimeError"])

    def test_execution_failure_is_terminal_and_recorded_as_failed(self):
        generate = AsyncMock(return_value='{"decision":"execute","body":"一条随记"}')
        service = ActionService(self.storage, generate)
        service.save_settings({"allow_night": True, "hooks": []})
        self.storage.save_message("main", "sienna", "codex", "user", "原话", [])
        at = datetime(2026, 12, 7, 1, tzinfo=timezone.utc)
        with self.storage._database() as db:
            enqueue(db, source="execution-failure", conversation_id="main", action="write", reason="测试",
                    earliest_at=stamp(at), expires_at=stamp(at + timedelta(hours=1)), at=at)

        with patch("server.inner_actions.now", return_value=at), \
             patch("server.inner_actions.execute_intent", side_effect=RuntimeError("fixture failure")), \
             self.assertLogs("server.inner_actions", "WARNING"):
            asyncio.run(service.tick())
        with patch("server.inner_actions.now", return_value=at + timedelta(minutes=20)):
            asyncio.run(service.tick())
            records = service.list()

        generate.assert_awaited_once()
        self.assertEqual(records["intents"][0]["status"], "failed")
        self.assertEqual(records["decisions"][0]["status"], "failed")
        self.assertEqual(records["decisions"][0]["execution"]["status"], "failed")
        self.assertEqual(records["quota"]["used"], 1)
        self.assertEqual(records["receipts"], [])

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
        self.assertEqual(records["decisions"][0]["status"], "execute")
        self.assertEqual(records["decisions"][0]["execution"]["status"], "succeeded")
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

    def test_state_hook_judges_all_enabled_drives_once_and_can_choose_no_action(self):
        from unittest.mock import AsyncMock, patch
        from server.drives import DriveEngine

        registry = DriveEngine(self.storage).config()
        for key in ("social", "reflection"):
            registry["drives"][key]["initial"] = .75
        registry["drives"]["anger"]["enabled"] = False
        DriveEngine(self.storage).save_config(registry)
        # Set values explicitly because saving settings keeps existing drive state.
        with self.storage._database() as db:
            db.execute("DELETE FROM drive_state")
        self.storage.save_message("main", "sienna", "codex", "user", "原话", [])
        generate = AsyncMock(return_value='{"decision":"none"}')
        service = ActionService(self.storage, generate)
        hook = service.settings()["hooks"][0]
        service.save_settings({"allow_night": True, "hooks": [
            {**hook, "id": "one", "drive": "social"},
            {**hook, "id": "two", "drive": "reflection", "delay_minutes": 2},
        ]})

        at = datetime.now(timezone.utc)
        with patch("server.inner_actions.now", return_value=at):
            asyncio.run(service.tick())
        generate.assert_not_awaited()
        with patch("server.inner_actions.now", return_value=at+timedelta(minutes=2)):
            asyncio.run(service.tick())
            asyncio.run(service.tick())
        generate.assert_awaited_once()
        prompt = generate.call_args.args[0]
        self.assertIn('"social": 0.75', prompt)
        self.assertIn('"reflection": 0.75', prompt)
        self.assertNotIn('"anger":', prompt)
        self.assertIn('"hook_ids": ["one", "two"]', prompt)
        self.assertEqual(generate.call_args.args[2]["model_provider"], "follow")
        records = service.list()
        self.assertEqual(sum(row["status"] == "skipped" for row in records["intents"]), 1)
        self.assertEqual(records["receipts"], [])
        self.assertEqual(DriveEngine(self.storage).events(), [])

    def test_deferred_intent_uses_model_delay_and_none_ends_it(self):
        from unittest.mock import AsyncMock, patch

        self.storage.save_message("main", "sienna", "codex", "user", "原话", [])
        generate = AsyncMock(side_effect=[
            '{"decision":"defer","action":"recall","reason":"稍后查找","defer_minutes":20}',
            '{"decision":"none"}',
        ])
        service = ActionService(self.storage, generate)
        service.save_settings({"allow_night": True, "hooks": [], "decision_interval": 1, "daily_limit": 3})
        at = datetime.now(timezone.utc)
        with self.storage._database() as db:
            intent_id = enqueue(db, source="chosen", conversation_id="main", action="write",
                                reason="先考虑随记", trigger={"type": "state", "autonomous": True},
                                earliest_at=stamp(at), expires_at=stamp(at+timedelta(hours=1)), at=at)

        for minutes, expected in ((0, "pending"), (19, "pending"), (20, "skipped"), (21, "skipped")):
            with patch("server.inner_actions.now", return_value=at+timedelta(minutes=minutes)):
                asyncio.run(service.tick())
            row, = service.list()["intents"]
            self.assertEqual((row["id"], row["action"], row["status"]), (intent_id, "recall", expected))
            self.assertEqual(row["earliest_at"], stamp(at + timedelta(minutes=20)))

        self.assertEqual(generate.await_count, 2)
        decisions = service.list()["decisions"]
        self.assertEqual([row["status"] for row in decisions], ["skipped", "deferred"])
        self.assertEqual(decisions[1]["deferred_until"], stamp(at + timedelta(minutes=20)))
        self.assertEqual(service.list()["receipts"], [])

    def test_state_hook_tracks_each_drive_crossing_after_restart(self):
        from server.drives import DriveEngine

        generate = AsyncMock(side_effect=[
            '{"decision":"defer","defer_minutes":90}', '{"decision":"none"}', '{"decision":"none"}',
        ])
        service = ActionService(self.storage, generate)
        hook = {**service.settings()["hooks"][0], "threshold": .6, "expires_minutes": 120}
        service.save_settings({"allow_night": True, "hooks": [hook]})
        self.storage.save_message("main", "sienna", "codex", "user", "原话", [])
        state = DriveEngine(self.storage).snapshot()
        at = datetime(2026, 12, 7, 1, tzinfo=timezone.utc)
        reopened = ActionService(ChatStorage(self.storage.path), generate)
        for scheduler, minutes, social, reflection, calls in (
            (service, 0, .7, .5, 1), (reopened, 30, .7, .5, 1),
            (reopened, 31, .7, .7, 2), (reopened, 47, .5, .7, 2),
            (reopened, 48, .7, .7, 3), (reopened, 70, .7, .7, 3),
        ):
            state["values"].update(social=social, reflection=reflection)
            with patch("server.inner_actions.now", return_value=at + timedelta(minutes=minutes)), \
                 patch.object(DriveEngine, "snapshot", return_value=state):
                asyncio.run(scheduler.tick())
            self.assertEqual(generate.await_count, calls)
            if minutes == 0:
                with self.storage._database() as db:
                    db.execute("UPDATE hook_receipts SET marker='state:active' WHERE hook_id=?", (hook["id"],))
        self.assertEqual([call.args[2]["hook_turn_data"]["trigger"]["drives"] for call in generate.call_args_list],
                         [["social"], ["reflection"], ["social"]])
        deferred, = [row for row in reopened.list()["intents"] if row["status"] == "pending"]
        self.assertEqual(deferred["earliest_at"], stamp(at + timedelta(minutes=90)))

    def test_deferral_waits_for_quota_and_expires_when_model_delay_is_too_long(self):
        generate = AsyncMock(side_effect=[
            json.dumps({"decision": "defer", "defer_minutes": 5}),
            json.dumps({"decision": "defer", "defer_minutes": 45}),
        ])
        service = ActionService(self.storage, generate)
        service.save_settings({"allow_night": True, "hooks": [], "daily_limit": 1, "decision_interval": 1})
        midnight = datetime(2026, 12, 6, 16, tzinfo=timezone.utc)
        at = midnight - timedelta(minutes=10)
        expires = at + timedelta(minutes=40)
        self.storage.save_message("main", "sienna", "codex", "user", "原话", [])
        with self.storage._database() as db:
            enqueue(db, source="deferred", conversation_id="main", action="write", reason="测试",
                    earliest_at=stamp(at), expires_at=stamp(expires), at=at)
        for time, calls, expected in (
            (at, 1, "pending"), (midnight - timedelta(minutes=1), 1, "pending"), (midnight, 2, "expired"),
        ):
            with patch("server.inner_actions.now", return_value=time):
                asyncio.run(service.tick())
                records = service.list()
            self.assertEqual(generate.await_count, calls)
            self.assertEqual(records["intents"][0]["status"], expected)
            self.assertEqual(records["quota"]["used"], 1)

    def test_time_and_silence_hooks_offer_each_event_once_and_accept_legacy_cancel_as_skip(self):
        generate = AsyncMock(return_value='{"decision":"cancel","reason":"取消这次意图"}')
        service = ActionService(self.storage, generate)
        service.save_settings({"hooks": [
            {"id": "scheduled", "type": "time", "hour": 9, "minute": 0, "action": "auto"},
            {"id": "quiet", "type": "after_silence", "silence_minutes": 5, "action": "auto"},
            {"id": "disabled", "type": "time", "hour": 9, "minute": 0, "action": "auto", "enabled": False},
        ], "decision_interval": 1})
        at = datetime(2026, 12, 7, 1, tzinfo=timezone.utc)
        user = self.storage.save_message("main", "sienna", "codex", "user", "原话", [])
        with self.storage._database() as db:
            db.execute("UPDATE messages SET created_at=? WHERE id=?", (stamp(at - timedelta(minutes=10)), user["id"]))
        for minutes in (0, 1, 2):
            with patch("server.inner_actions.now", return_value=at + timedelta(minutes=minutes)):
                asyncio.run(service.tick())
        self.assertEqual([call.args[2]["hook_turn_data"]["trigger"]["type"] for call in generate.call_args_list],
                         ["time", "after_silence"])
        self.assertEqual([row["status"] for row in service.list()["intents"]], ["skipped", "skipped"])
        self.assertEqual(service.list()["receipts"], [])

    def test_hook_model_selection_is_persisted_and_used_for_the_decision(self):
        generate = AsyncMock(return_value='{"decision":"none"}')
        service = ActionService(self.storage, generate)
        self.assertEqual(service.settings()["model_provider"], "follow")
        selection = {"model_provider": "openai_compatible", "profile_id": "hook-profile", "model": "hook-model"}
        hook = {**service.settings()["hooks"][0], "threshold": 0}
        service.save_settings({"allow_night": True, "hooks": [hook], **selection})
        self.storage.save_message("main", "sienna", "codex", "user", "原话", [])
        reopened = ActionService(ChatStorage(self.storage.path), generate)
        asyncio.run(reopened.tick())
        generate.assert_awaited_once()
        options = generate.call_args.args[2]
        self.assertEqual({key: options[key] for key in selection}, selection)
        settings = reopened.save_settings({"model_provider": "follow"})
        self.assertEqual({key: settings[key] for key in selection},
                         {"model_provider": "follow", "profile_id": "", "model": ""})

    def test_fixed_event_hook_cannot_switch_ability(self):
        from unittest.mock import AsyncMock

        self.storage.save_message("main", "sienna", "codex", "user", "原话", [])
        self.storage.save_message("main", "lucien", "codex", "assistant", "回复", [], reply_status="succeeded")
        generate = AsyncMock(return_value='{"decision":"execute","action":"recall","body":"词"}')
        service = ActionService(self.storage, generate)
        service.save_settings({"allow_night": True, "hooks": [
            {"id":"fixed", "type":"event", "event":"reply", "action":"write"},
        ]})
        with self.assertLogs("server.inner_actions", "WARNING"):
            asyncio.run(service.tick())
        generate.assert_awaited_once()
        intent, = service.list()["intents"]
        self.assertEqual((intent["action"], intent["status"]), ("write", "failed"))
        self.assertEqual(service.list()["receipts"], [])

    def test_chat_deferral_cannot_outlive_its_source_reply(self):
        from unittest.mock import AsyncMock, patch
        from server.inner_actions import chat_action_context, settle_chat_intent

        service = ActionService(self.storage, AsyncMock())
        service.save_settings({"allow_night": True, "hooks": [], "decision_interval": 1})
        self.storage.bind_conversation("chat-old", "codex", "codex")
        user = self.storage.save_message("chat-old", "sienna", "codex", "user", "原话", [])
        reply = self.storage.save_message("chat-old", "lucien", "codex", "assistant", "回复", [],
                                          reply_to_message_id=user["id"], reply_status="succeeded")
        offered = chat_action_context(self.storage, "chat-old")
        decision = '<intent>{"decision":"defer","action":"write"}</intent>'
        settle_chat_intent(self.storage, reply, decision, offered)
        settle_chat_intent(self.storage, reply, decision, offered)
        row, = service.list()["intents"]
        self.assertEqual(row["status"], "pending")

        self.storage.delete_conversation("chat-old")
        self.storage.save_message("main", "sienna", "codex", "user", "另一个会话", [])
        with patch("server.inner_actions.now", return_value=datetime.now(timezone.utc)+timedelta(minutes=2)):
            asyncio.run(service.tick())
        service.generate.assert_not_awaited()
        row, = service.list()["intents"]
        self.assertEqual(row["status"], "cancelled")
        self.assertEqual(service.list()["receipts"], [])
