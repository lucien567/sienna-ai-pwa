import asyncio
import json
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from server.memory_organizer import OrganizerPlanError, MemoryOrganizer, organizer_settings, DEFAULT_ORGANIZER_RULES, _PREVIOUS_DEFAULT_ORGANIZER_RULES
from server.space_context import SpaceContinuity
from server.storage import ChatStorage


class MemoryOrganizerTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.storage = ChatStorage(Path(directory.name) / "home.db")
        self.continuity = SpaceContinuity(self.storage, None)

    def exchange(self, text="今天我们到北岸灯塔，看到了一扇蓝门。", conversation_id="main", *, at=None):
        user = self.storage.save_message(conversation_id, "sienna", "codex", "user", text, [], created_at=at)
        reply = self.storage.save_message(
            conversation_id, "lucien", "codex", "assistant", "蓝门是一块带窗的木板。",
            [], reply_to_message_id=user["id"], reply_status="succeeded", created_at=at,
        )
        self.continuity.record_interaction(conversation_id, user["id"], reply["id"])
        return user, reply

    async def test_standalone_annotation_waits_for_existing_batch_and_is_consumed_once(self):
        from server.reading import ReadingLibrary
        reading = ReadingLibrary(self.storage.path)
        self.storage.initialize()
        book = reading.add("book.txt", b"reading")
        self.continuity.reading = reading
        reading.update_position(book["id"], 7)
        note = reading.save_annotation(book["id"], 0, 4, "read", "一条没有自动回复的真实批注")
        calls = []

        async def generate(prompt, *_):
            calls.append(prompt)
            return '{"actions": []}'

        organizer = MemoryOrganizer(self.storage, self.continuity, generate)
        self.assertFalse(await organizer.run_next())
        self.exchange()
        self.storage.queue_manual_memory_organizer_run("main")
        self.assertTrue(await organizer.run_next())
        self.assertIn(note["note"], calls[0])
        self.assertEqual(self.storage.pending_reading_note_evidence(), [])
        self.exchange("新的真实交流")
        self.storage.queue_manual_memory_organizer_run("main")
        self.assertTrue(await organizer.run_next())
        self.assertNotIn(note["note"], calls[1])

    def test_saved_default_rules_upgrade_without_overwriting_custom_rules(self):
        self.storage.save_memory_organizer_settings({"rules": _PREVIOUS_DEFAULT_ORGANIZER_RULES, "enabled": True})
        settings = organizer_settings(self.storage)
        self.assertEqual(settings["rules"], DEFAULT_ORGANIZER_RULES)
        self.assertTrue(settings["enabled"])
        self.storage.save_memory_organizer_settings({"rules": "我自定义的整理要求"})
        self.assertEqual(organizer_settings(self.storage)["rules"], "我自定义的整理要求")

    async def test_dream_failure_does_not_skip_actions_or_memory_organizer(self):
        from unittest.mock import AsyncMock, Mock

        dream = Mock()
        dream.decay.side_effect = RuntimeError("dream storage unavailable")
        action = Mock(tick=AsyncMock())
        organizer = MemoryOrganizer(self.storage, self.continuity, AsyncMock(),
                                    dream_service=dream, action_service=action)
        organized = asyncio.Event()

        async def run_next():
            organized.set()
            return False

        organizer.run_next = run_next
        await organizer.start()
        try:
            await asyncio.wait_for(organized.wait(), 1)
        finally:
            await organizer.stop()
        action.tick.assert_awaited_once()

    async def test_manual_retry_is_atomic_and_keeps_multiple_sources(self):
        user, reply = self.exchange()
        calls = 0

        async def generate(prompt, conversation_id, settings):
            nonlocal calls
            self.assertIn(user["text"], prompt)
            self.assertIn(reply["text"], prompt)
            calls += 1
            sources = [user["id"], reply["id"]]
            if calls == 1:
                return json.dumps({"actions": [
                    {"action": "create_experience", "content": "北岸灯塔蓝门", "source_ids": sources},
                    {"action": "delete", "memory_id": 1, "source_ids": sources},
                ]})
            return '<memory>' + json.dumps({
                "body": "北岸灯塔蓝门", "mood": "calm", "source_ids": sources,
            }) + '</memory>\n{"actions": []}'

        organizer = MemoryOrganizer(self.storage, self.continuity, generate)
        self.storage.queue_manual_memory_organizer_run("main")
        self.assertTrue(await organizer.run_next())
        self.assertEqual(self.storage.memory_organizer_runs("main")[0]["status"], "failed")
        self.assertEqual(self.continuity.search_memories("北岸"), [])
        self.storage.queue_manual_memory_organizer_run("main")
        self.assertTrue(await organizer.run_next())
        record, = self.continuity.search_memories("北岸")
        self.assertEqual({row["message_id"] for row in self.continuity.read_memory_sources(record["id"])},
                         {user["id"], reply["id"]})
        self.storage.queue_manual_memory_organizer_run("main")
        self.assertTrue(await organizer.run_next())
        self.assertEqual(calls, 2)
        self.assertEqual(self.storage.memory_organizer_runs("main")[0]["processed_count"], 0)

    async def test_ordinary_merge_preserves_sources_versions_pin_and_restores(self):
        user, reply = self.exchange()
        metadata = {"memory_type": "memory", "mood": "calm"}
        first = self.storage.create_memory("北岸灯塔有蓝门。", source_message_id=user["id"], metadata=metadata)
        second = self.storage.create_memory("北岸灯塔蓝门带窗。", source_message_id=reply["id"],
                                            metadata={**metadata, "pinned": True, "weight": .8})
        merged_content = "北岸灯塔有一扇带窗的蓝门。"

        async def generate(prompt, *_):
            self.assertIn(first["content"], prompt)
            self.assertIn(second["content"], prompt)
            return json.dumps({"actions": [{"action": "merge", "memory_id": first["id"],
                                             "merge_id": second["id"], "content": merged_content}]})

        organizer = MemoryOrganizer(self.storage, self.continuity, generate)
        self.storage.queue_manual_memory_organizer_run("main")
        await organizer.run_next()
        self.assertEqual(self.storage.memory_organizer_runs("main")[0]["status"], "succeeded")
        merged = self.storage.read_memory(first["id"])
        archived = self.storage.read_memory(second["id"])
        self.assertEqual(merged["content"], merged_content)
        self.assertTrue(merged["pinned"])
        self.assertFalse(merged["archived"])
        self.assertTrue(archived["archived"])
        self.assertEqual(archived["content"], second["content"])
        self.assertEqual(archived["weight"], second["weight"])
        self.assertTrue(archived["pinned"])
        self.assertEqual({row["message_id"] for row in self.storage.memory_sources(first["id"])},
                         {user["id"], reply["id"]})
        self.assertEqual(self.storage.memory_sources(second["id"])[0]["message_id"], reply["id"])
        self.assertEqual(self.storage.memory_history(first["id"])[0]["content"], first["content"])
        self.assertEqual(self.storage.memory_history(second["id"])[0]["origin"],
                         f"organizer_merged_into:{first['id']}")
        self.assertEqual({row["id"] for row in self.storage.recall_memory_rows("main", "global", "")},
                         {first["id"]})

        restore_user, restore_reply = self.exchange("北岸灯塔蓝门带窗，我想再查阅这段记忆。")

        async def restore(prompt, *_):
            self.assertIn(second["content"], prompt)
            return json.dumps({"actions": [{"action": "restore", "memory_id": second["id"],
                                             "source_ids": [restore_user["id"]]}]})

        organizer.generate = restore
        self.storage.queue_manual_memory_organizer_run("main")
        await organizer.run_next()
        self.assertEqual(self.storage.memory_organizer_runs("main")[0]["status"], "succeeded")
        restored = self.storage.read_memory(second["id"])
        self.assertFalse(restored["archived"])
        self.assertEqual(restored["content"], second["content"])
        self.assertTrue(restored["pinned"])
        self.assertEqual({row["message_id"] for row in self.storage.memory_sources(second["id"])},
                         {reply["id"], restore_user["id"], restore_reply["id"]})
        self.assertEqual(self.storage.memory_history(second["id"])[0]["origin"], "organizer_restore")
        self.assertEqual({row["id"] for row in self.storage.recall_memory_rows("main", "global", "")},
                         {first["id"], second["id"]})

    async def test_ordinary_edits_keep_history_and_do_not_settle_old_feelings(self):
        from server.drives import DriveEngine

        user, reply = self.exchange()
        first = self.storage.create_memory("我记得北岸灯塔。", source_message_id=user["id"],
                                           metadata={"memory_type": "memory", "mood": "calm"})
        feel = self.storage.create_memory("在北岸灯塔我感到安静。", source_message_id=reply["id"],
                                          metadata={"memory_type": "feel", "mood": "calm", "intensity": 5})
        new_feel = "在北岸灯塔我感到安静，享受陪伴。"

        async def generate(*_):
            return json.dumps({"actions": [
                {"action": "supplement", "memory_id": first["id"], "content": "蓝门带窗。",
                 "source_ids": [reply["id"]]},
                {"action": "revise", "memory_id": feel["id"], "content": new_feel},
            ]})

        organizer = MemoryOrganizer(self.storage, self.continuity, generate)
        self.storage.queue_manual_memory_organizer_run("main")
        await organizer.run_next()
        self.assertEqual(self.storage.memory_organizer_runs("main")[0]["status"], "succeeded")
        self.assertEqual(self.storage.read_memory(first["id"])["content"], first["content"] + "\n\n蓝门带窗。")
        self.assertEqual(self.storage.memory_history(first["id"])[0]["content"], first["content"])
        revised = self.storage.read_memory(feel["id"])
        self.assertEqual(revised["content"], new_feel)
        self.assertEqual(revised["intensity"], 5)
        self.assertEqual(self.storage.memory_history(feel["id"])[0]["content"], feel["content"])
        self.assertEqual(DriveEngine(self.storage).events(), [])

    async def test_revision_does_not_recreate_or_settle_an_exact_feel_retry(self):
        from server.drives import DriveEngine

        user, reply = self.exchange()
        source_ids = [user["id"], reply["id"]]
        original = "在北岸灯塔我感到安静。"
        revised = "在北岸灯塔我感到安静，也很珍惜那时的陪伴。"
        feel = self.storage.create_memory(original, source_message_ids=source_ids,
                                          metadata={"memory_type": "feel", "mood": "calm", "intensity": 5})

        async def generate(*_):
            edit = {"action": "revise", "memory_id": feel["id"], "content": revised}
            def tag(body):
                return "<feel>" + json.dumps({"body": body, "mood": "calm", "intensity": 5,
                                              "source_ids": source_ids,
                                              "drive_effects": {"intimacy": 0.04}}) + "</feel>"
            return json.dumps({"actions": [edit]}) + tag(original) + tag(revised)

        organizer = MemoryOrganizer(self.storage, self.continuity, generate)
        self.storage.queue_manual_memory_organizer_run("main")
        await organizer.run_next()

        self.assertEqual(self.storage.memory_organizer_runs("main")[0]["status"], "succeeded")
        record, = self.storage.search_memories("北岸灯塔", 10)
        self.assertEqual((record["id"], record["content"]), (feel["id"], revised))
        self.assertEqual(self.storage.memory_history(feel["id"])[0]["content"], original)
        self.assertEqual({row["message_id"] for row in self.storage.memory_sources(feel["id"])}, set(source_ids))
        self.assertEqual(DriveEngine(self.storage).events(), [])

    async def test_revision_with_only_new_sources_is_counted(self):
        user, reply = self.exchange()
        record = self.storage.create_memory("我记得北岸灯塔。", source_message_id=user["id"])

        async def generate(*_):
            return json.dumps({"actions": [{"action": "revise", "memory_id": record["id"],
                                             "content": record["content"], "source_ids": [reply["id"]]}]})

        organizer = MemoryOrganizer(self.storage, self.continuity, generate)
        self.storage.queue_manual_memory_organizer_run("main")
        await organizer.run_next()
        run = self.storage.memory_organizer_runs("main")[0]
        self.assertEqual(run["status"], "succeeded")
        self.assertEqual(run["changed_count"], 1)
        self.assertNotEqual(self.storage.read_memory(record["id"])["updated_at"], record["updated_at"])
        self.assertEqual({row["message_id"] for row in self.storage.memory_sources(record["id"])},
                         {user["id"], reply["id"]})

    async def test_independent_archive_is_not_an_organizer_operation(self):
        user, _ = self.exchange()
        record = self.storage.create_memory("北岸灯塔", source_message_id=user["id"])

        async def generate(*_):
            return json.dumps({"actions": [{"action": "archive", "memory_id": record["id"]}]})

        organizer = MemoryOrganizer(self.storage, self.continuity, generate)
        self.storage.queue_manual_memory_organizer_run("main")
        await organizer.run_next()
        self.assertEqual(self.storage.memory_organizer_runs("main")[0]["status"], "failed")
        self.assertFalse(self.storage.read_memory(record["id"])["archived"])

    async def test_core_revisions_keep_prior_versions(self):
        first, _ = self.exchange("北岸灯塔今天开放。")
        old = self.continuity.write_core_memory("北岸灯塔开放", "初次确认", [first["id"]])
        second, reply = self.exchange("北岸灯塔明天开始闭馆。")

        async def generate(prompt, *_):
            self.assertIn("北岸灯塔开放", prompt)
            return json.dumps({"actions": [{"action": "core_write", "memory_id": old["id"],
                                            "content": "北岸灯塔明天闭馆", "reason": "用户确认变更",
                                            "source_ids": [second["id"], reply["id"]]}]})

        organizer = MemoryOrganizer(self.storage, self.continuity, generate)
        self.storage.queue_manual_memory_organizer_run("main")
        await organizer.run_next()
        self.assertEqual(self.continuity.list_core_memories()[0]["content"], "北岸灯塔明天闭馆")
        self.assertEqual(self.continuity.read_core_memory_history(old["id"])[-1]["content"], "北岸灯塔开放")

    async def test_organizer_examples_include_integer_source_ids(self):
        user, _ = self.exchange()

        async def generate(prompt, *_):
            example = json.loads(re.search(r"<memory>(\{[^\n]*?\})</memory>", prompt)[1])
            if type(example.get("source_ids", [None])[0]) is int:
                example["source_ids"] = [user["id"]]
            example.update(body="我和 Sienna 去了北岸灯塔。", mood="calm")
            return f"<memory>{json.dumps(example)}</memory>"

        organizer = MemoryOrganizer(self.storage, self.continuity, generate)
        self.storage.queue_manual_memory_organizer_run("main")
        await organizer.run_next()
        records = self.continuity.search_memories("北岸")
        self.assertEqual(len(records), 1)
        self.assertEqual(self.continuity.read_memory_sources(records[0]["id"])[0]["message_id"], user["id"])

    def test_json_actions_explain_invalid_source_ids(self):
        evidence = [[{"id": 5, "text": "原始消息"}]]
        base = {"action": "core_write", "content": "私人整理正文", "reason": "long-term"}
        for fields, reason in (
            ({}, "缺少必填字段"),
            ({"source_ids": None}, "必须是数组"),
            ({"source_ids": []}, "至少需要一个原始消息编号"),
            ({"source_ids": [5] * 25}, "超过 24 个编号"),
            ({"source_ids": [True, "私人字段"]}, "包含非整数编号"),
            ({"source_ids": [5, 999, 999]}, "不属于本批可验证证据的消息编号 999"),
        ):
            with self.subTest(reason=reason):
                payload = {"actions": [{**base, "source_ids": [5]}, {**base, **fields}]}
                with self.assertRaises(OrganizerPlanError) as failure:
                    MemoryOrganizer._validate(json.dumps(payload), evidence, [])
                error = str(failure.exception)
                self.assertIn("第 2 项（core_write）的 source_ids", error)
                self.assertIn(reason, error)
                self.assertNotIn("私人", error)

    async def test_invalid_json_action_records_only_source_diagnostics(self):
        user, _ = self.exchange()
        generate = AsyncMock(return_value=json.dumps({"actions": [{
            "action": "core_write", "content": "私人整理正文", "reason": "私人原因",
            "source_ids": [user["id"], "私人字段", 999],
        }]}))
        organizer = MemoryOrganizer(self.storage, self.continuity, generate)
        self.storage.queue_manual_memory_organizer_run("main")
        await organizer.run_next()
        generate.assert_awaited_once()
        prompt = generate.await_args.args[0]
        self.assertIn("旧记忆的 id 用于 memory_id、merge_id 或 ordinary_id", prompt)
        run = self.storage.memory_organizer_runs("main")[0]
        self.assertEqual(run["status"], "failed")
        self.assertEqual(run["processed_count"], 0)
        self.assertIn("第 1 项（core_write）的 source_ids", run["error"])
        self.assertIn("包含非整数编号", run["error"])
        self.assertIn("消息编号 999", run["error"])
        self.assertNotIn("私人", run["error"])
        self.assertEqual(len(list(self.storage.unorganized_memory_interactions("main"))), 1)

    async def test_invalid_tags_report_fields_without_exposing_model_text(self):
        self.exchange()

        async def generate(*_):
            return '<memory>{"body":"私密正文","mood":"calm","source_ids":[999]}</memory>\n{"actions":[]}'

        organizer = MemoryOrganizer(self.storage, self.continuity, generate)
        self.storage.queue_manual_memory_organizer_run("main")
        await organizer.run_next()
        run = self.storage.memory_organizer_runs("main")[0]
        self.assertEqual(run["status"], "failed")
        self.assertIn("source_ids", run["error"])
        self.assertNotIn("私密正文", run["error"])
        self.assertEqual(len(list(self.storage.unorganized_memory_interactions("main"))), 1)

    async def test_empty_or_unclosed_output_leaves_exchange_available_for_retry(self):
        self.exchange()
        for output, detail in [("   ", "空内容"), ('<memory>{"body":"内容"}', "未闭合")]:
            with self.subTest(output=output):
                async def generate(*_):
                    return output

                organizer = MemoryOrganizer(self.storage, self.continuity, generate)
                self.storage.queue_manual_memory_organizer_run("main")
                await organizer.run_next()
                run = self.storage.memory_organizer_runs("main")[0]
                self.assertEqual(run["status"], "failed")
                self.assertIn(detail, run["error"])
                self.assertEqual(len(list(self.storage.unorganized_memory_interactions("main"))), 1)

    async def test_codex_organizer_uses_completed_message_instead_of_incomplete_deltas(self):
        from server.codex_app_server import CodexAppServerEvent
        from server.main import _generate_memory_plan

        user, _ = self.exchange()
        record = json.dumps({"body": "北岸灯塔有一扇蓝门。", "mood": "calm", "source_ids": [user["id"]]})
        final = f'<memory>{record}</memory>\n{{"actions":[]}}'

        async def events(*args, **kwargs):
            yield CodexAppServerEvent("text_delta", text='<memory>{"body":"旧文本"}')
            yield CodexAppServerEvent("completed", text=final, final_agent_text=final)

        self.storage.queue_manual_memory_organizer_run("main")
        organizer = MemoryOrganizer(self.storage, self.continuity, _generate_memory_plan)
        with patch("server.main._isolated_route", return_value=("codex", "test-model", "")), \
             patch("server.main.build_policy_command", return_value=["codex"]), \
             patch("server.main._codex_events", side_effect=events):
            await organizer.run_next()

        run = self.storage.memory_organizer_runs("main")[0]
        self.assertEqual(run["processed_count"], 1)
        self.assertEqual(run["changed_count"], 1)
        self.assertEqual(len(self.continuity.search_memories("蓝门")), 1)

    async def test_unclosed_tag_does_not_hide_actions_or_advance_batch(self):
        user, _ = self.exchange()
        record = json.dumps({"body": "不会被部分保存", "mood": "calm", "source_ids": [user["id"]]})
        for output in (
            f'<memory>{record}</memory><feel>{{"body":"未闭合"}}\n{{"actions":[]}}',
            f'<memory>{{"body":"未闭合"}}<memory>{record}</memory>',
        ):
            with self.subTest(output=output):
                organizer = MemoryOrganizer(self.storage, self.continuity, AsyncMock(return_value=output))
                self.storage.queue_manual_memory_organizer_run("main")
                await organizer.run_next()
                run = self.storage.memory_organizer_runs("main")[0]
                self.assertEqual(run["status"], "failed")
                self.assertIn("记忆标签未闭合", run["error"])
                self.assertNotIn("不会被部分保存", run["error"])
                self.assertEqual(run["processed_count"], 0)
                self.assertEqual(run["changed_count"], 0)
                self.assertEqual(len(list(self.storage.unorganized_memory_interactions("main"))), 1)

    async def test_write_error_rolls_back_records_and_reports_sqlite_cause(self):
        user, reply = self.exchange()
        first = self.storage.create_memory("蓝门是木质的。", source_message_id=user["id"])
        second = self.storage.create_memory("蓝门带玻璃窗。", source_message_id=reply["id"])
        with self.storage._database() as db:
            db.execute("""CREATE TRIGGER reject_organization BEFORE INSERT ON memory_organized_interactions
                           BEGIN SELECT RAISE(ABORT, 'private data'); END""")

        async def generate(*_):
            merge = {"action": "merge", "memory_id": first["id"], "merge_id": second["id"],
                     "content": "蓝色木门上有玻璃窗。"}
            return json.dumps({"actions": [merge]}) + (
                f'<memory>{{"body":"北岸灯塔","mood":"calm","source_ids":[{user["id"]}]}}</memory>'
            )

        organizer = MemoryOrganizer(self.storage, self.continuity, generate)
        self.storage.queue_manual_memory_organizer_run("main")
        await organizer.run_next()
        run = self.storage.memory_organizer_runs("main")[0]
        self.assertEqual(run["status"], "failed")
        self.assertIn("写入记忆失败", run["error"])
        self.assertIn("SQLITE_CONSTRAINT_TRIGGER", run["error"])
        self.assertNotIn("private data", run["error"])
        self.assertEqual(self.continuity.search_memories("北岸"), [])
        for record in (first, second):
            self.assertEqual(self.storage.read_memory(record["id"]), record)
            self.assertEqual(self.storage.memory_history(record["id"]), [])
            self.assertEqual([row["message_id"] for row in self.storage.memory_sources(record["id"])],
                             [record["source_message_id"]])
        self.assertEqual(len(list(self.storage.unorganized_memory_interactions("main"))), 1)

    async def test_daily_organizer_uses_shanghai_date_without_token_threshold(self):
        now = datetime(2026, 12, 27, 1, tzinfo=timezone.utc)
        self.exchange("上海昨天的消息", at="2026-12-26T15:59:00Z")
        self.exchange("上海今天的消息", at="2026-12-26T16:00:00Z")
        self.storage.bind_conversation("main", "codex", "codex")
        self.storage.set_summary_additional_prompt("main", "仅用于会话摘要的指令")
        self.storage.set_memory_organizer_instructions("main", "整理专用指令")
        self.storage.save_memory_organizer_settings({"enabled": True, "trigger_tokens": 8000})
        summary = self.storage.get_summary_settings()
        generate = AsyncMock(return_value='{"actions":[]}')
        organizer = MemoryOrganizer(self.storage, self.continuity, generate)
        with patch("server.storage.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            self.assertTrue(await organizer.run_next())
            self.assertFalse(await organizer.run_next())
        prompt = generate.await_args.args[0]
        self.assertIn("上海昨天的消息", prompt)
        self.assertIn("整理专用指令", prompt)
        self.assertNotIn("上海今天的消息", prompt)
        self.assertNotIn("仅用于会话摘要的指令", prompt)
        run = self.storage.memory_organizer_runs("main")[0]
        self.assertEqual((run["trigger_kind"], run["organizer_day"], run["processed_count"]), ("daily", "2026-12-26", 1))
        self.assertEqual(organizer.progress("main")["pending_turns"], 1)
        self.assertEqual(self.storage.get_summary_settings(), summary)

    async def test_manual_mode_reports_progress_without_calling_model(self):
        self.exchange("蓝门和灯塔。" * 100)
        generate = AsyncMock()
        organizer = MemoryOrganizer(self.storage, self.continuity, generate)
        progress = organizer.progress("main")
        self.assertEqual((progress["pending_turns"], progress["pending_days"]), (1, 1))
        self.assertFalse(await organizer.run_next())
        generate.assert_not_awaited()

    async def test_legacy_queue_cannot_issue_model_calls(self):
        self.storage.save_memory_organizer_settings({"enabled": True})
        for trigger in ("idle", "catchup", "tokens", "manual"):
            self.exchange("不足阈值的短消息", trigger)
            now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            with self.storage._database() as db:
                run_id = db.execute(
                    "INSERT INTO memory_organizer_runs(conversation_id, trigger_kind, status, queued_at) "
                    "VALUES (?, ?, 'queued', ?) RETURNING id", (trigger, trigger, now),
                ).fetchone()["id"]
            self.assertIsNone(self.storage.claim_memory_organizer_run(run_id))

        async def generate(*_):
            self.fail("Legacy queue called the model")

        organizer = MemoryOrganizer(self.storage, self.continuity, generate)
        self.assertFalse(await organizer.run_next())
        for trigger in ("idle", "catchup", "tokens", "manual"):
            self.assertEqual(self.storage.memory_organizer_runs(trigger)[0]["status"], "cancelled")
            self.assertEqual(organizer.progress(trigger)["pending_turns"], 1)

    async def test_automatic_claim_is_global_across_workers(self):
        now = datetime(2026, 12, 27, 1, tzinfo=timezone.utc)
        for conversation in ("main", "second"):
            self.exchange(conversation_id=conversation, at="2026-12-26T01:00:00Z")
        self.storage.save_memory_organizer_settings({"enabled": True})
        reopened = ChatStorage(self.storage.path)
        with patch("server.storage.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            results = await asyncio.gather(
                asyncio.to_thread(self.storage.start_automatic_memory_organizer_run, "main", "2026-12-26"),
                asyncio.to_thread(reopened.start_automatic_memory_organizer_run, "second", "2026-12-26"),
            )
        self.assertEqual(sum(run is not None for run in results), 1)

    async def test_automatic_backlog_is_oldest_first_and_limited_to_one_batch_each_day(self):
        now = datetime(2026, 12, 27, 1, tzinfo=timezone.utc)
        for day in (24, 22, 23):
            self.exchange(at=f"2026-12-{day}T01:00:00Z")
        self.storage.save_memory_organizer_settings({"enabled": True})
        organizer = MemoryOrganizer(self.storage, self.continuity, AsyncMock(return_value='{"actions":[]}'))
        with patch("server.storage.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            self.assertTrue(await organizer.run_next())
            clock.now.return_value = now + timedelta(minutes=6)
            self.assertFalse(await organizer.run_next())
            clock.now.return_value = now + timedelta(days=1)
            self.assertTrue(await organizer.run_next())
        runs = self.storage.memory_organizer_runs("main")
        self.assertEqual([(r["trigger_kind"], r["organizer_day"]) for r in runs],
                         [("daily_backlog", "2026-12-23"), ("daily_backlog", "2026-12-22")])

    async def test_manual_series_keeps_whole_days_and_pauses_after_running_batch(self):
        for i in range(26):
            self.exchange(str(i), at="2026-12-24T03:00:00Z")
        self.exchange(at="2026-12-25T03:00:00Z")
        self.storage.set_manual_organizer_series("main", True)

        async def generate(*_):
            self.storage.set_manual_organizer_series("main", False)
            return '{"actions":[]}'

        organizer = MemoryOrganizer(self.storage, self.continuity, AsyncMock(side_effect=generate))
        self.assertTrue(await organizer.run_next())
        self.assertFalse(await organizer.run_next())
        progress = organizer.progress("main")
        self.assertEqual((progress["manual_total_turns"], progress["manual_remaining_turns"]), (27, 1))
        self.assertFalse(progress["manual_active"])
        self.storage.set_manual_organizer_series("main", True)
        self.assertTrue(await organizer.run_next())
        self.assertFalse(await organizer.run_next())
        runs = self.storage.memory_organizer_runs("main")
        self.assertEqual([(r["organizer_day"], r["processed_count"]) for r in runs],
                         [("2026-12-25", 1), ("2026-12-24", 26)])

    async def test_capacity_splits_same_day_and_failure_requires_explicit_continue(self):
        for _ in range(2):
            self.exchange("长" * 4500, at="2026-12-24T03:00:00Z")
        self.storage.set_manual_organizer_series("main", True)
        generate = AsyncMock(side_effect=['{"actions":[]}', RuntimeError("quota"), '{"actions":[]}'])
        organizer = MemoryOrganizer(self.storage, self.continuity, generate)
        self.assertTrue(await organizer.run_next())
        self.assertTrue(await organizer.run_next())
        self.assertFalse(await organizer.run_next())
        progress = organizer.progress("main")
        self.assertFalse(progress["manual_active"])
        self.assertEqual((progress["manual_total_turns"], progress["manual_remaining_turns"]), (2, 1))
        self.storage.set_manual_organizer_series("main", True)
        self.assertTrue(await organizer.run_next())
        self.assertEqual(organizer.progress("main")["pending_turns"], 0)

    async def test_failed_automatic_date_is_not_retried_as_backlog(self):
        now = datetime(2026, 12, 27, 1, tzinfo=timezone.utc)
        self.exchange(at="2026-12-26T01:00:00Z")
        self.storage.save_memory_organizer_settings({"enabled": True})
        generate = AsyncMock(side_effect=RuntimeError("Provider unavailable"))
        organizer = MemoryOrganizer(self.storage, self.continuity, generate)
        with patch("server.storage.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            self.assertTrue(await organizer.run_next())
            clock.now.return_value = now + timedelta(days=1)
            self.assertFalse(await organizer.run_next())
        generate.assert_awaited_once()
        self.assertEqual(organizer.progress("main")["pending_turns"], 1)

    async def test_manual_pause_does_not_disable_yesterday_automatic_run(self):
        now = datetime(2026, 12, 27, 1, tzinfo=timezone.utc)
        self.exchange(at="2026-12-25T01:00:00Z")
        self.exchange(at="2026-12-26T01:00:00Z")
        self.storage.set_manual_organizer_series("main", True)
        self.storage.set_manual_organizer_series("main", False)
        self.storage.save_memory_organizer_settings({"enabled": True})
        organizer = MemoryOrganizer(self.storage, self.continuity, AsyncMock(return_value='{"actions":[]}'))
        with patch("server.storage.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            self.assertTrue(await organizer.run_next())
        self.assertEqual(self.storage.memory_organizer_runs("main")[0]["trigger_kind"], "daily")
        self.assertFalse(organizer.progress("main")["manual_active"])


class HistoricalCatchupTest(unittest.IsolatedAsyncioTestCase):
    async def test_old_unindexed_turn_requires_explicit_manual_batch(self):
        from server.drives import DriveEngine
        with tempfile.TemporaryDirectory() as directory:
            storage = ChatStorage(Path(directory) / "home.db")
            continuity = SpaceContinuity(storage, None)
            user = storage.save_message("old-window", "sienna", "codex", "user", "那天我们看了灯塔。", [])
            reply = storage.save_message("old-window", "lucien", "codex", "assistant", "记得那天很安静。", [], reply_to_message_id=user["id"])
            with storage._database() as db:
                db.execute("UPDATE messages SET created_at='2025-01-01T12:00:00Z' WHERE id IN (?,?)", (user["id"],reply["id"]))
            calls = []
            async def generate(prompt, *_):
                calls.append(prompt)
                self.assertIn("历史追赶", prompt)
                self.assertIn("2025-01-01", prompt)
                self.assertNotIn("<dream>", prompt)
                self.assertNotIn("drive_effects", prompt)
                self.assertNotIn("core_write", prompt)
                record = {"body": "我记得那天灯塔边很安静。", "mood": "calm", "intensity": 5}
                if len(calls) == 1:
                    return f"<feel>{json.dumps(record)}</feel>"
                record["source_ids"] = [user["id"], reply["id"]]
                return f"```xml\n<feel>{json.dumps(record)}</feel>\n```"
            organizer = MemoryOrganizer(storage, continuity, generate)
            self.assertEqual(storage.memory_catchup_status()["available"], 1)
            self.assertEqual(list(storage.unorganized_memory_interactions("old-window")), [])
            storage.control_memory_catchup("start")
            self.assertFalse(await organizer.run_next())
            self.assertEqual(calls, [])
            self.assertEqual(storage.memory_catchup_status()["pending"], 1)
            storage.control_memory_catchup("run")
            self.assertTrue(await organizer.run_next())
            failed = storage.memory_catchup_status()
            self.assertFalse(failed["enabled"])
            self.assertIn("source_ids", failed["error"])
            self.assertEqual(failed["pending"], 1)
            self.assertFalse(await organizer.run_next())
            storage.control_memory_catchup("run")
            self.assertTrue(await organizer.run_next())
            self.assertEqual(storage.memory_catchup_status()["done"], 1)
            records = continuity.search_memories("灯塔")
            self.assertEqual(len(records),1)
            self.assertEqual(records[0]["occurred_at"],"2025-01-01T12:00:00Z")
            self.assertEqual(DriveEngine(storage).events(), [])
            storage.control_memory_catchup("start")
            storage.control_memory_catchup("run")
            self.assertFalse(await organizer.run_next())
            self.assertEqual(len(calls), 2)
