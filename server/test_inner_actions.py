import asyncio
import json
import sqlite3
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
    def test_deleted_main_conversation_requires_reselection(self):
        service = ActionService(self.storage, AsyncMock())
        self.storage.bind_conversation("chat-selected", "codex", "codex")
        service.save_settings({"conversation_id": "chat-selected"})
        self.assertEqual(service.settings()["conversation_id"], "chat-selected")
        self.storage.delete_conversation("chat-selected")
        with self.assertRaisesRegex(ValueError, "主会话已删除或不可用，请重新选择"):
            service.save_settings({"conversation_id": "chat-selected"})
        self.assertEqual(service.settings()["conversation_id"], "chat-selected")
        self.assertEqual(service.save_settings({"conversation_id": ""})["conversation_id"], "")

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

    def test_runtime_status_uses_persisted_wake_and_cooldown(self):
        generate = AsyncMock()
        service = ActionService(self.storage, generate)
        service.save_settings({"allow_night": True, "hooks": [], "action_cooldown": 30})
        at = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
        with self.storage._database() as db:
            done = enqueue(db, source="done", conversation_id="main", action="write", reason="done",
                           earliest_at=stamp(at), expires_at=stamp(at+timedelta(hours=1)), at=at)
            db.execute("UPDATE action_intents SET status='succeeded' WHERE id=?", (done,))
            enqueue(db, source="scheduled", conversation_id="main", action="write", reason="计划",
                    trigger={"scheduled_by_model": True}, earliest_at=stamp(at+timedelta(minutes=10)),
                    expires_at=stamp(at+timedelta(hours=1)), at=at)
        with patch("server.inner_actions.now", return_value=at+timedelta(minutes=5)):
            status = service.status()
        self.assertEqual(status["status"], "cooldown")
        self.assertEqual(status["next_at"], stamp(at+timedelta(minutes=30)))
        self.assertEqual(status["scheduled"]["earliest_at"], stamp(at+timedelta(minutes=10)))
        self.assertEqual(status["cooldowns"][0]["remaining_seconds"], 1500)
        with patch("server.inner_actions.now", return_value=at+timedelta(minutes=30)):
            status = service.status()
        self.assertEqual(status["status"], "waiting")
        self.assertTrue(status["due"])
        self.assertEqual(status["cooldowns"], [])
        generate.assert_not_called()

    def test_failure_details_reuse_existing_attempt_record(self):
        from server.model_calls import ModelAttempt, call_scope
        from server.inner_actions import failure_details
        route = {"provider_id": "codex", "model": "actual-model", "connection_name": "Codex"}
        with call_scope("hook", related_id=7, storage=self.storage):
            with self.assertRaises(RuntimeError):
                with ModelAttempt(self.storage, route) as attempt:
                    attempt.submitted()
                    attempt.reconnect()
                    raise RuntimeError("insufficient quota")
        with self.storage._database() as db:
            db.execute("UPDATE model_call_attempts SET started_at=?,finished_at=?,elapsed_ms=89000",
                       ("2026-12-29T18:41:24Z", "2026-12-29T18:52:18Z"))
            failure = failure_details(db, {"id": 7, "status": "failed", "error": "CodexAppServerError"})
        self.assertEqual(failure["diagnostics"][0]["gap_ms"], 565000)
        self.assertEqual(failure["reason"], "billing")
        self.assertEqual(failure["model"], "actual-model")
        self.assertEqual(failure["connection"], "Codex")
        self.assertEqual(failure["retries"], 1)
        self.assertIsNone(failure["usage"])
        self.assertEqual(failure["stage"], "model_call")
        self.assertEqual(failure["outcome"]["status"], "failed")

    def test_failed_decision_keeps_call_details_without_requeueing(self):
        raw = '```json\n{"decision":' + "broken " * 100
        usage = {"prompt_tokens": 13, "completion_tokens": 2, "total_tokens": 15}

        async def invalid_answer(_prompt, _conversation, options):
            from server.model_calls import current_call
            self.assertGreater(current_call.get().deadline - asyncio.get_running_loop().time(), 600)
            self.assertNotIn("diagnostics", options["hook_turn_data"])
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

    def test_write_execution_failure_is_retained_for_later_model_judgment(self):
        generate = AsyncMock(return_value='{"decision":"execute","body":"一条随记"}')
        service = ActionService(self.storage, generate)
        service.save_settings({"allow_night": True, "hooks": []})
        self.storage.save_message("main", "sienna", "codex", "user", "原话", [])
        at = datetime(2026, 12, 7, 1, tzinfo=timezone.utc)
        with self.storage._database() as db:
            enqueue(db, source="execution-failure", conversation_id="main", action="write", reason="测试",
                    earliest_at=stamp(at), expires_at=stamp(at + timedelta(hours=1)), at=at)

        with patch("server.inner_actions.now", return_value=at), \
             patch("server.inner_actions.execute_intent", side_effect=sqlite3.OperationalError("database is locked")), \
             self.assertLogs("server.inner_actions", "WARNING"):
            asyncio.run(service.tick())
        with patch("server.inner_actions.now", return_value=at + timedelta(minutes=20)):
            asyncio.run(service.tick())
            records = service.list()

        self.assertEqual(generate.await_count, 2)
        self.assertEqual(records["intents"][0]["status"], "succeeded")
        self.assertEqual(records["decisions"][1]["status"], "temporary_failure")
        self.assertEqual(records["decisions"][1]["execution"]["status"], "failed")
        self.assertEqual(records["quota"]["used"], 2)
        self.assertEqual(len(records["receipts"]), 1)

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

    def test_legacy_autonomous_recall_is_removed_without_deleting_its_record(self):
        from server.drives import DriveEngine

        service = ActionService(self.storage, AsyncMock())
        legacy_hook = {**service.settings()["hooks"][0], "action": "recall"}
        saved = service.save_settings({"enabled_actions": ["write", "recall"], "hooks": [legacy_hook]})
        self.assertEqual(saved["enabled_actions"], ["write"])
        self.assertEqual(saved["hooks"][0]["action"], "auto")
        self.assertNotIn("recall", DriveEngine(self.storage).config()["actions"])
        at = datetime.now(timezone.utc)
        with self.storage._database() as db:
            intent_id = enqueue(db, source="legacy-recall", conversation_id="main", action="recall",
                                reason="旧召回记录", earliest_at=stamp(at),
                                expires_at=stamp(at + timedelta(hours=1)), at=at)
        row, = [item for item in service.list()["intents"] if item["id"] == intent_id]
        self.assertEqual((row["action"], row["status"], row["result"]),
                         ("recall", "cancelled", "自主召回能力已移除"))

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
            '{"decision":"defer","action":"write","reason":"稍后再考虑","defer_minutes":20}',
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
            self.assertEqual((row["id"], row["action"], row["status"]), (intent_id, "write", expected))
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
        at = datetime(2026, 12, 7, 1, tzinfo=timezone.utc)
        self.storage.save_message("main", "sienna", "codex", "user", "原话", [],
                                  created_at=stamp(at - timedelta(minutes=20)))
        state = DriveEngine(self.storage).snapshot()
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

    def test_recent_chat_holds_drive_intent_until_user_leaves(self):
        from server.drives import DriveEngine
        from server.inner_actions import chat_action_context, settle_chat_intent

        at = datetime(2026, 12, 7, 1, tzinfo=timezone.utc)
        generate = AsyncMock(return_value='{"decision":"execute","action":"send_message","body":"想到你了"}')
        publish = AsyncMock()
        service = ActionService(self.storage, generate, publish=publish)
        service.save_settings({"allow_night": True, "silence_enabled": False,
                               "proactive_enabled": True, "other_actions_enabled": False})
        self.storage.bind_conversation("main", "codex", "codex")
        state = DriveEngine(self.storage).snapshot()
        state["values"]["social"] = .7
        for minutes in (0, 10, 20, 34):
            when = at + timedelta(minutes=minutes)
            if minutes != 34:
                user = self.storage.save_message("main", "sienna", "codex", "user", "交流", [], created_at=stamp(when))
            with patch("server.inner_actions.now", return_value=when), \
                 patch.object(DriveEngine, "snapshot", return_value=state):
                asyncio.run(service.tick())
                row, = service.list()["intents"]
                self.assertEqual(row["status"], "pending")
                self.assertEqual(row["earliest_at"], stamp(at))
                self.assertEqual(row["expires_at"], stamp(at + timedelta(hours=1)))
                offered = chat_action_context(self.storage, "main")
                self.assertEqual([item["id"] for item in offered["intents"]], [row["id"]])
                if minutes != 34:
                    reply = self.storage.save_message("main", "lucien", "codex", "assistant", "回复", [],
                                                      reply_to_message_id=user["id"], created_at=stamp(when))
                    settle_chat_intent(self.storage, reply, '<intent>{"decision":"none"}</intent>', offered)
                self.assertEqual(service.list()["quota"]["used"], 0)
            generate.assert_not_awaited()
        with patch("server.inner_actions.now", return_value=at + timedelta(minutes=35)), \
             patch.object(DriveEngine, "snapshot", return_value=state):
            asyncio.run(service.tick())
            asyncio.run(service.tick())
        generate.assert_awaited_once()
        publish.assert_awaited_once()
        row, = service.list()["intents"]
        self.assertEqual(row["status"], "succeeded")
        self.assertEqual(row["expires_at"], stamp(at + timedelta(hours=1)))

    def test_held_drive_expires_during_continued_chat_in_another_conversation(self):
        from server.drives import DriveEngine

        at = datetime(2026, 12, 7, 1, tzinfo=timezone.utc)
        service = ActionService(self.storage, AsyncMock())
        hook = {**service.settings()["hooks"][0], "expires_minutes": 20}
        service.save_settings({"allow_night": True, "silence_enabled": False, "hooks": [hook]})
        state = DriveEngine(self.storage).snapshot()
        state["values"]["social"] = .7
        for minute, conversation in ((0, "main"), (10, "other"), (16, None), (20, None)):
            when = at + timedelta(minutes=minute)
            if conversation:
                self.storage.save_message(conversation, "sienna", "codex", "user", "交流", [], created_at=stamp(when))
            with patch("server.inner_actions.now", return_value=when), patch.object(DriveEngine, "snapshot", return_value=state):
                asyncio.run(service.tick())
            row, = service.list()["intents"]
            self.assertEqual(row["conversation_id"], "main")
            self.assertEqual(row["expires_at"], stamp(at + timedelta(minutes=20)))
            self.assertEqual(row["status"], "expired" if minute == 20 else "pending")
        service.generate.assert_not_awaited()

    def test_chat_settles_held_drive_without_a_later_background_call(self):
        from server.drives import DriveEngine
        from server.inner_actions import chat_action_context, settle_chat_intent

        at = datetime(2026, 12, 7, 1, tzinfo=timezone.utc)
        service = ActionService(self.storage, AsyncMock())
        service.save_settings({"allow_night": True, "silence_enabled": False})
        user = self.storage.save_message("main", "sienna", "codex", "user", "交流", [], created_at=stamp(at))
        state = DriveEngine(self.storage).snapshot()
        state["values"]["social"] = .7
        with patch("server.inner_actions.now", return_value=at), patch.object(DriveEngine, "snapshot", return_value=state):
            asyncio.run(service.tick())
            row, = service.list()["intents"]
            offered = chat_action_context(self.storage, "main")
            reply = self.storage.save_message("main", "lucien", "codex", "assistant", "回复", [],
                                              reply_to_message_id=user["id"], created_at=stamp(at))
            raw = '<intent>' + json.dumps({"decision": "cancel", "intent_id": row["id"], "reason": "已交流"}) + '</intent>'
            settle_chat_intent(self.storage, reply, raw, offered)
            settle_chat_intent(self.storage, reply, raw, offered)
        with patch("server.inner_actions.now", return_value=at + timedelta(minutes=20)), \
             patch.object(DriveEngine, "snapshot", return_value=state):
            asyncio.run(service.tick())
        service.generate.assert_not_awaited()
        row, = service.list()["intents"]
        self.assertEqual(row["status"], "cancelled")
        self.assertEqual(row["expires_at"], stamp(at + timedelta(hours=1)))
        self.assertEqual(service.list()["decisions"], [])

    def test_recent_chat_preserves_independent_hook_and_model_scheduled_wakes(self):
        from server.drives import DriveEngine
        from server.inner_actions import create_scheduled_intent, defer_intent

        at = datetime(2026, 12, 7, 1, tzinfo=timezone.utc)
        service = ActionService(self.storage, AsyncMock(return_value='{"decision":"none"}'))
        hook = service.settings()["hooks"][0]
        settings = service.save_settings({"allow_night": True, "silence_enabled": False, "hooks": [
            hook, {**hook, "id": "independent", "drive": "reflection"},
        ]})
        self.storage.save_message("main", "sienna", "codex", "user", "交流", [], created_at=stamp(at))
        with self.storage._database() as db:
            scheduled = create_scheduled_intent(db, source="planned", conversation_id="main", action="auto",
                                                reason="模型安排", at=at - timedelta(minutes=20), settings=settings, delay=at)
            deferred_id = enqueue(db, source="deferred-drive", conversation_id="main", action="auto", reason="原意图",
                                 trigger={"type": "state", "hook_id": "drive", "autonomous": True},
                                 earliest_at=stamp(at-timedelta(minutes=20)), expires_at=stamp(at+timedelta(hours=1)), at=at-timedelta(minutes=20))
            deferred = db.execute("SELECT * FROM action_intents WHERE id=?", (deferred_id,)).fetchone()
            defer_intent(db, deferred, "auto", "模型延后", settings, at-timedelta(minutes=20), 20)
        state = DriveEngine(self.storage).snapshot()
        state["values"].update(social=.7, reflection=.7)
        with patch("server.inner_actions.now", return_value=at), patch.object(DriveEngine, "snapshot", return_value=state):
            asyncio.run(service.tick())
        service.generate.assert_awaited_once()
        records = service.list()
        ordinary, = [row for row in records["intents"] if row["status"] == "pending"]
        self.assertEqual(ordinary["trigger"]["hook_id"], "drive")
        self.assertEqual(ordinary["expires_at"], stamp(at + timedelta(hours=1)))
        independent, = [row for row in records["intents"] if row["trigger"].get("hook_id") == "independent"]
        payload = service.generate.call_args.args[2]["hook_turn_data"]
        self.assertEqual({row["id"] for row in payload["due_intents"]}, {scheduled["id"], deferred_id, independent["id"]})
        self.assertIn(ordinary["id"], [row["id"] for row in payload["intents"]])

    def test_deferral_keeps_original_finite_expiry_while_quota_blocks(self):
        generate = AsyncMock(side_effect=[
            json.dumps({"decision": "defer", "defer_minutes": 5}),
            json.dumps({"decision": "defer", "defer_minutes": 45}),
        ])
        service = ActionService(self.storage, generate)
        service.save_settings({"allow_night": True, "hooks": [], "daily_limit": 1, "decision_interval": 1})
        midnight = datetime(2026, 12, 6, 16, tzinfo=timezone.utc)
        at = midnight - timedelta(minutes=10)
        expires = at + timedelta(minutes=90)
        self.storage.save_message("main", "sienna", "codex", "user", "原话", [])
        with self.storage._database() as db:
            enqueue(db, source="deferred", conversation_id="main", action="write", reason="测试",
                    earliest_at=stamp(at), expires_at=stamp(expires), at=at)
        for time, calls, expected in (
            (at, 1, "pending"), (midnight - timedelta(minutes=1), 1, "pending"), (midnight, 2, "pending"),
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
        generate.assert_awaited_once()
        self.assertEqual(generate.call_args.args[2]["hook_turn_data"]["trigger"]["hook_ids"], ["scheduled", "quiet"])
        self.assertEqual({row["status"] for row in service.list()["intents"]}, {"skipped", "coalesced"})
        self.assertEqual(service.list()["receipts"], [])

    def test_hook_model_selection_is_persisted_and_used_for_the_decision(self):
        generate = AsyncMock(return_value='{"decision":"none"}')
        service = ActionService(self.storage, generate)
        self.assertEqual(service.settings()["model_provider"], "follow")
        selection = {"model_provider": "openai_compatible", "profile_id": "hook-profile", "model": "hook-model"}
        hook = {**service.settings()["hooks"][0], "threshold": 0}
        service.save_settings({"allow_night": True, "hooks": [hook], **selection})
        self.storage.save_message("main", "sienna", "codex", "user", "原话", [],
                                  created_at=stamp(datetime.now(timezone.utc) - timedelta(minutes=20)))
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

    def test_all_action_capabilities_disabled_prevents_background_judgment(self):
        generate = AsyncMock(return_value='{"decision":"none"}')
        service = ActionService(self.storage, generate)
        service.save_settings({"allow_night": True, "other_actions_enabled": False,
                               "proactive_enabled": False})
        self.storage.save_message("main", "sienna", "codex", "user", "原话", [])
        asyncio.run(service.tick())
        generate.assert_not_awaited()

    def test_chat_schedules_reschedules_and_cancels_without_extra_model_calls(self):
        from server.inner_actions import chat_action_context, settle_chat_intent

        generate = AsyncMock(return_value='{"decision":"none"}')
        service = ActionService(self.storage, generate)
        service.save_settings({"allow_night": True, "hooks": [], "silence_enabled": False,
                               "proactive_enabled": True, "daily_limit": 0})
        self.storage.bind_conversation("main", "codex", "codex")
        at = datetime.now(timezone.utc)

        def chat_decision(obj, when):
            user = self.storage.save_message("main", "sienna", "codex", "user", "聊天原话", [])
            reply = self.storage.save_message("main", "lucien", "codex", "assistant", "回复", [],
                                              reply_to_message_id=user["id"])
            with patch("server.inner_actions.now", return_value=when):
                offered = chat_action_context(self.storage, "main")
                settle_chat_intent(self.storage, reply, "<intent>" + json.dumps(obj) + "</intent>", offered)

        wake = at + timedelta(days=2)
        chat_decision({"decision": "schedule", "action": "auto", "reason": "继续思考",
                       "wake_at": stamp(wake)}, at)
        intent, = service.list()["intents"]
        self.assertEqual(intent["earliest_at"], stamp(wake))
        self.assertGreater(datetime.fromisoformat(intent["expires_at"]), wake)
        new_wake = wake + timedelta(hours=3)
        chat_decision({"decision": "schedule", "intent_id": intent["id"], "wake_at": stamp(new_wake),
                       "reason": "修改安排"}, at + timedelta(minutes=1))
        self.assertEqual(service.list()["intents"][0]["earliest_at"], stamp(new_wake))
        chat_decision({"decision": "cancel", "intent_id": intent["id"]}, at + timedelta(minutes=2))
        self.assertEqual(service.list()["intents"][0]["status"], "expired")
        generate.assert_not_awaited()

    def test_same_due_arrangements_share_one_judgment_and_daily_quota(self):
        generate = AsyncMock(return_value='{"decision":"none"}')
        service = ActionService(self.storage, generate)
        service.save_settings({"allow_night": True, "hooks": [], "silence_enabled": False,
                               "daily_limit": 1})
        at = datetime.now(timezone.utc)
        self.storage.save_message("main", "sienna", "codex", "user", "原话", [])
        with self.storage._database() as db:
            for source in ("first", "second"):
                enqueue(db, source=source, conversation_id="main", action="auto", reason=source,
                        trigger={"type": "scheduled", "autonomous": True},
                        earliest_at=stamp(at), expires_at=stamp(at + timedelta(hours=1)), at=at)
        with patch("server.inner_actions.now", return_value=at):
            asyncio.run(service.tick())
            asyncio.run(service.tick())
        generate.assert_awaited_once()
        payload = generate.call_args.args[2]["hook_turn_data"]
        self.assertEqual({item["reason"] for item in payload["due_intents"]}, {"first", "second"})
        self.assertEqual(len(service.list()["decisions"]), 1)
        self.assertEqual({row["status"] for row in service.list()["intents"]}, {"skipped", "coalesced"})

    def test_defer_does_not_extend_the_intents_finite_expiry(self):
        at = datetime.now(timezone.utc)
        generate = AsyncMock()
        service = ActionService(self.storage, generate, busy=lambda conversation: conversation == "busy")
        service.save_settings({"allow_night": True, "hooks": [], "silence_enabled": False})
        self.storage.save_message("busy", "sienna", "codex", "user", "原话", [])
        with self.storage._database() as db:
            for source in ("first", "second"):
                target = enqueue(db, source=source, conversation_id="main", action="auto", reason=source,
                                 trigger={"type": "scheduled", "autonomous": True}, earliest_at=stamp(at),
                                 expires_at=stamp(at + timedelta(hours=1)), at=at)
        generate.side_effect = [json.dumps({"decision": "defer", "intent_id": target, "defer_minutes": 180}),
                                '{"decision":"none"}']
        for minutes, calls in ((0, 1), (179, 1), (180, 1)):
            with patch("server.inner_actions.now", return_value=at + timedelta(minutes=minutes)):
                asyncio.run(service.tick())
            self.assertEqual(generate.await_count, calls)
        payload = generate.call_args.args[2]["hook_turn_data"]
        self.assertIn(target, [item["id"] for item in payload["due_intents"]])
        self.assertEqual(next(row for row in service.list()["intents"] if row["id"] == target)["status"], "expired")

    def test_proactive_poke(self):
        from server.space_context import SpaceContinuity
        generate = AsyncMock(return_value=json.dumps({"decision": "execute", "action": "send_message",
            "body": '早呀<home-actions>[{"type":"poke"}]</home-actions>醒了吗'}))
        publish = AsyncMock()
        space = SpaceContinuity(self.storage, None)
        service = ActionService(self.storage, generate, publish=publish,
                                present_reply=lambda body, room: space.present_reply(body))
        self.storage.bind_conversation("main", "codex", "codex")
        service.save_settings({"allow_night": True, "hooks": [], "silence_enabled": False,
                               "proactive_enabled": True, "other_actions_enabled": False})
        at = datetime.now(timezone.utc)
        with self.storage._database() as db:
            enqueue(db, source="tap", conversation_id="main", action="send_message", reason="测试",
                    trigger={"type": "scheduled", "autonomous": True},
                    earliest_at=stamp(at), expires_at=stamp(at + timedelta(hours=1)), at=at)
        with patch("server.inner_actions.now", return_value=at):
            asyncio.run(service.tick())
            asyncio.run(service.tick())
        publish.assert_awaited_once()
        message, = self.storage.history("main", 0, 10)
        self.assertEqual(message["text"], "早呀\n\nLucien 戳了戳 Sienna\n\n醒了吗")
        self.assertEqual(json.loads(message["presentation"])["poke_offset"], 4)
        self.assertEqual(service.list()["receipts"][0]["message_id"], message["id"])

    def test_proactive_message_persisted_and_published_once(self):
        generate = AsyncMock(return_value='{"decision":"execute","action":"send_message","body":"想到你了"}')
        publish = AsyncMock()
        service = ActionService(self.storage, generate, publish=publish)
        service.save_settings({"allow_night": True, "hooks": [], "silence_enabled": False,
                               "proactive_enabled": True, "other_actions_enabled": False})
        self.storage.bind_conversation("main", "codex", "codex")
        source = self.storage.save_message("main", "sienna", "codex", "user", "原话", [])
        generate.return_value = json.dumps({"decision": "execute", "action": "send_message",
            "body": '<reply id="%s"/>\n想到你了' % source["id"]})
        at = datetime.now(timezone.utc)
        with self.storage._database() as db:
            enqueue(db, source="send", conversation_id="main", action="auto", reason="测试",
                    trigger={"type": "scheduled", "autonomous": True},
                    earliest_at=stamp(at), expires_at=stamp(at + timedelta(hours=1)), at=at)
        with patch("server.inner_actions.now", return_value=at):
            asyncio.run(service.tick())
            asyncio.run(service.tick())
        generate.assert_awaited_once()
        publish.assert_awaited_once()
        messages = self.storage.history("main", 0, 10)
        self.assertEqual([(row["role"], row["text"]) for row in messages],
                         [("user", "原话"), ("assistant", "想到你了")])
        self.assertEqual(json.loads(messages[-1]["presentation"])["message_replies"][0]["id"], source["id"])
        self.assertIsNone(messages[-1]["reply_to_message_id"])
        self.assertEqual(service.list()["receipts"][0]["message_id"], messages[-1]["id"])
        self.assertEqual(publish.call_args.args[0]["id"], messages[-1]["id"])

    def test_private_note_survives_new_messages_and_busy_target_conversation(self):
        at = datetime.now(timezone.utc)
        self.storage.save_message("main", "sienna", "codex", "user", "原话", [])

        async def answer(*args):
            self.storage.save_message("other", "sienna", "codex", "user", "其他会话的新消息", [])
            self.storage.save_message("main", "sienna", "codex", "user", "开始聊天", [])
            return '{"decision":"execute","action":"write","body":"仍然保存的私人随记"}'

        service = ActionService(self.storage, answer, busy=lambda conversation: conversation == "main")
        service.save_settings({"allow_night": True, "hooks": [], "silence_enabled": False})
        with self.storage._database() as db:
            enqueue(db, source="private-note", conversation_id="main", action="auto", reason="记录想法",
                    trigger={"type": "scheduled", "autonomous": True}, earliest_at=stamp(at),
                    expires_at=stamp(at + timedelta(hours=1)), at=at)
        with patch("server.inner_actions.now", return_value=at):
            asyncio.run(service.tick())
        records = service.list()
        self.assertEqual(records["intents"][0]["status"], "succeeded")
        self.assertEqual([note["body"] for note in records["notes"]], ["仍然保存的私人随记"])

    def test_other_conversation_message_does_not_cancel_target_proactive_message(self):
        at = datetime.now(timezone.utc)
        self.storage.bind_conversation("main", "codex", "codex")
        self.storage.save_message("main", "sienna", "codex", "user", "目标会话原话", [])

        async def answer(*args):
            self.storage.save_message("other", "sienna", "codex", "user", "其他会话的新消息", [])
            return '{"decision":"execute","action":"send_message","body":"主动消息"}'

        publish = AsyncMock()
        service = ActionService(self.storage, answer, publish=publish)
        service.save_settings({"allow_night": True, "hooks": [], "silence_enabled": False,
                               "proactive_enabled": True, "other_actions_enabled": False})
        with self.storage._database() as db:
            enqueue(db, source="target-message", conversation_id="main", action="auto", reason="测试",
                    trigger={"type": "scheduled", "autonomous": True}, earliest_at=stamp(at),
                    expires_at=stamp(at + timedelta(hours=1)), at=at)
        with patch("server.inner_actions.now", return_value=at):
            asyncio.run(service.tick())
        self.assertEqual(service.list()["intents"][0]["status"], "succeeded")
        publish.assert_awaited_once()

    def test_new_user_message_in_target_conversation_prevents_duplicate_proactive_send(self):
        at = datetime.now(timezone.utc)
        self.storage.bind_conversation("main", "codex", "codex")
        self.storage.save_message("main", "sienna", "codex", "user", "先前交流", [])

        async def answer(*args):
            self.storage.save_message("main", "sienna", "codex", "user", "新一輪交流", [])
            return '{"decision":"execute","action":"send_message","body":"不再发送"}'

        publish = AsyncMock()
        service = ActionService(self.storage, answer, publish=publish)
        service.save_settings({"allow_night": True, "hooks": [], "silence_enabled": False,
                               "proactive_enabled": True, "other_actions_enabled": False})
        with self.storage._database() as db:
            enqueue(db, source="target-active", conversation_id="main", action="auto", reason="测试",
                    trigger={"type": "scheduled", "autonomous": True}, earliest_at=stamp(at),
                    expires_at=stamp(at + timedelta(hours=1)), at=at)
        with patch("server.inner_actions.now", return_value=at):
            asyncio.run(service.tick())
        self.assertEqual(service.list()["intents"][0]["status"], "cancelled")
        self.assertEqual(len(self.storage.history("main", 0, 10)), 2)
        publish.assert_not_awaited()

    def test_action_context_reports_capability_states_global_limits_intents_and_results(self):
        from server.inner_actions import chat_action_context

        at = datetime.now(timezone.utc)
        service = ActionService(self.storage, AsyncMock())
        service.save_settings({"allow_night": True, "hooks": [], "daily_limit": 3,
                               "enabled_actions": ["write"], "proactive_enabled": True})
        self.storage.save_message("main", "sienna", "codex", "user", "原话", [])
        with self.storage._database() as db:
            pending = enqueue(db, source="listed", conversation_id="main", action="auto", reason="原始安排理由",
                              trigger={"type": "scheduled", "autonomous": True, "scheduled_by_model": True},
                              earliest_at=stamp(at + timedelta(minutes=2)),
                              expires_at=stamp(at + timedelta(hours=1)), at=at)
            completed = enqueue(db, source="done", conversation_id="main", action="write", reason="已完成",
                                earliest_at=stamp(at), expires_at=stamp(at + timedelta(hours=1)), at=at)
            db.execute("UPDATE action_intents SET status='failed',updated_at=?,result='模拟执行失败' WHERE id=?",
                       (stamp(at), completed))
        with patch("server.inner_actions.now", return_value=at):
            context = chat_action_context(self.storage, "main")
        self.assertEqual(context["capabilities"]["write"]["status"], "READY")
        send_message = context["capabilities"]["send_message"]
        self.assertEqual(send_message["status"], "SCHEDULE_ONLY")
        self.assertFalse(send_message["executable"])
        self.assertTrue(send_message["schedulable"])
        self.assertIn("send_message", context["schedule_capabilities"])
        self.assertEqual(context["global_status"]["daily_quota"]["remaining"], 3)
        self.assertEqual(context["intents"][0]["id"], pending)
        self.assertEqual(context["intents"][0]["reason"], "原始安排理由")
        self.assertEqual(context["intents"][0]["deferred"], True)
        self.assertEqual(context["recent_results"][0]["result"], "模拟执行失败")

    def test_silence_fallback_once_per_interaction(self):
        generate = AsyncMock(return_value='{"decision":"none"}')
        service = ActionService(self.storage, generate)
        service.save_settings({"allow_night": True, "hooks": [], "silence_minutes": 120})
        at = datetime.now(timezone.utc)
        self.storage.save_message("main", "sienna", "codex", "user", "原话", [])
        with self.storage._database() as db:
            db.execute("UPDATE messages SET created_at=?", (stamp(at),))
        for minutes, calls in ((119, 0), (120, 1), (240, 1)):
            with patch("server.inner_actions.now", return_value=at + timedelta(minutes=minutes)):
                asyncio.run(service.tick())
            self.assertEqual(generate.await_count, calls)
        self.assertEqual(len(service.list()["intents"]), 1)

    def test_hook_can_create_future_schedule_and_use_shared_quota_on_wake(self):
        at = datetime(2026, 12, 7, 1, tzinfo=timezone.utc)
        wake = at + timedelta(days=2)
        generate = AsyncMock(side_effect=[
            json.dumps({"decision": "schedule", "wake_at": stamp(wake), "reason": "未来安排"}),
            '{"decision":"none"}',
        ])
        service = ActionService(self.storage, generate)
        service.save_settings({"allow_night": True, "hooks": [], "silence_enabled": False,
                               "daily_limit": 1})
        self.storage.save_message("main", "sienna", "codex", "user", "原话", [])
        with self.storage._database() as db:
            enqueue(db, source="seed", conversation_id="main", action="auto", reason="触发",
                    earliest_at=stamp(at), expires_at=stamp(at + timedelta(hours=1)), at=at)
        for when, count in ((at, 1), (at + timedelta(hours=1), 1),
                            (wake - timedelta(minutes=1), 1), (wake, 2)):
            with patch("server.inner_actions.now", return_value=when):
                asyncio.run(service.tick())
                self.assertEqual(generate.await_count, count)
        records = service.list()
        self.assertEqual(len(records["decisions"]), 2)
        self.assertEqual({row["status"] for row in records["intents"]}, {"skipped"})
        self.assertEqual(generate.call_args.args[2]["hook_turn_data"]["reason"], "未来安排")

    def test_switch_changed_during_proactive_decision_prevents_persistence(self):
        publish = AsyncMock()

        async def answer(*args):
            service.save_settings({"proactive_enabled": False})
            return '{"decision":"execute","action":"send_message","body":"不应投递"}'

        service = ActionService(self.storage, answer, publish=publish)
        service.save_settings({"allow_night": True, "hooks": [], "silence_enabled": False,
                               "proactive_enabled": True})
        self.storage.bind_conversation("main", "codex", "codex")
        self.storage.save_message("main", "sienna", "codex", "user", "原话", [])
        at = datetime.now(timezone.utc)
        with self.storage._database() as db:
            enqueue(db, source="send", conversation_id="main", action="auto", reason="测试",
                    earliest_at=stamp(at), expires_at=stamp(at + timedelta(hours=1)), at=at)
        with patch("server.inner_actions.now", return_value=at):
            asyncio.run(service.tick())
        self.assertEqual(len(self.storage.history("main", 0, 10)), 1)
        self.assertEqual(service.list()["quota"]["used"], 1)
        self.assertEqual(service.list()["intents"][0]["status"], "cancelled")
        publish.assert_not_awaited()

    def test_scheduled_wake_remains_pending_until_night_restriction_ends(self):
        from server.inner_actions import create_scheduled_intent

        service = ActionService(self.storage, AsyncMock(return_value='{"decision":"none"}'))
        service.save_settings({"hooks": [], "silence_enabled": False})
        self.storage.save_message("main", "sienna", "codex", "user", "原话", [])
        at = datetime(2026, 12, 7, 14, tzinfo=timezone.utc)
        wake = at + timedelta(hours=4)  # 02:00 in Asia/Shanghai
        with self.storage._database() as db:
            create_scheduled_intent(db, source="night", conversation_id="main", action="auto",
                                    reason="夜间安排", at=at, settings=service.settings(), delay=wake)
        with patch("server.inner_actions.now", return_value=wake):
            asyncio.run(service.tick())
        service.generate.assert_not_awaited()
        with patch("server.inner_actions.now", return_value=wake + timedelta(hours=4)):
            asyncio.run(service.tick())
        service.generate.assert_awaited_once()
        self.assertEqual(service.list()["intents"][0]["status"], "skipped")

    def test_hook_modifies_and_cancels_a_listed_future_arrangement(self):
        service = ActionService(self.storage, AsyncMock())
        service.save_settings({"allow_night": True, "hooks": [], "silence_enabled": False,
                               "decision_interval": 1})
        self.storage.save_message("main", "sienna", "codex", "user", "原话", [])
        at = datetime.now(timezone.utc)
        future = at + timedelta(days=1)
        with self.storage._database() as db:
            target = enqueue(db, source="future", conversation_id="main", action="auto", reason="安排",
                             trigger={"type": "scheduled", "autonomous": True},
                             earliest_at=stamp(future), expires_at=stamp(future + timedelta(hours=1)), at=at)
            for minute in (0, 2):
                due = at + timedelta(minutes=minute)
                enqueue(db, source=f"due:{minute}", conversation_id="main", action="auto", reason="触发",
                        earliest_at=stamp(due), expires_at=stamp(due + timedelta(hours=1)), at=at)
        new_wake = future + timedelta(hours=2)
        service.generate.side_effect = [
            json.dumps({"decision": "schedule", "intent_id": target, "wake_at": stamp(new_wake)}),
            json.dumps({"decision": "cancel", "intent_id": target}),
        ]
        with patch("server.inner_actions.now", return_value=at):
            asyncio.run(service.tick())
        scheduled = next(row for row in service.list()["intents"] if row["id"] == target)
        self.assertEqual(scheduled["earliest_at"], stamp(new_wake))
        with patch("server.inner_actions.now", return_value=at + timedelta(minutes=2)):
            asyncio.run(service.tick())
        cancelled = next(row for row in service.list()["intents"] if row["id"] == target)
        self.assertEqual(cancelled["status"], "expired")
        self.assertEqual(service.generate.await_count, 2)
