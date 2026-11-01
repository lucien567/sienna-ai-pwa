import asyncio
import tempfile
import unittest
from pathlib import Path

from server.memory_write import (
    MemoryPlanError,
    MemoryWriteCoordinator,
    _idempotency_key,
    _memory_text,
    memory_intent,
)
from server.storage import ChatStorage


class FakeMemory:
    def __init__(self):
        self.calls = []
        self.search_calls = []
        self.search_result = {"text": "", "bucket_ids": []}
        self.upstream_calls = []

    async def search_memories(self, memory):
        self.search_calls.append(memory)
        return self.search_result

    async def hold_memory(self, memory, evidence):
        self.calls.append((memory, evidence))
        return {"tool": "hold", "success": True, "bucket_id": "bucket-1"}

    async def grow_memories(self, memories, evidence):
        self.calls.append((memories, evidence))
        return {"tool": "grow", "success": True, "bucket_ids": ["bucket-1", "bucket-2"]}

    async def grow_upstream(self, source_content, *, auto, source):
        self.upstream_calls.append({
            "content": source_content,
            "auto": auto,
            "source": source,
        })
        return {"tool": "grow", "success": True, "summary": "2条|新2合0"}


class MemoryWriteTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.storage = ChatStorage(Path(self.temporary_directory.name) / "relay.db")
        self.storage.bind_conversation("main", "codex", "codex")
        self.first = self.storage.save_message(
            "main", "sienna", "codex", "user", "我们决定先暂停 Funnel。", [],
        )
        self.second = self.storage.save_message(
            "main", "lucien", "codex", "assistant", "好，日后从官方支持继续。", [],
        )
        self.trigger = self.storage.save_message(
            "main", "sienna", "codex", "user", "这段记一下", [],
        )
        self.reply = self.storage.save_message(
            "main", "lucien", "codex", "assistant", "好，我先把这一轮回应完整。", [],
        )
        self.memory = FakeMemory()

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_high_confidence_natural_language_controls(self):
        for text in (
            "这个记住", "这段记一下", "刚才那些记下来", "把今天的记一下",
            "把昨天的记一下", "前面聊的那个记下来", "这段别忘",
            "把我们这段对话写进去吧", "写到 OB 里", "存进长期记忆",
        ):
            self.assertEqual(memory_intent(text), "remember", text)
        for text in (
            "这个别记", "这段不要记", "刚才那个别放进长期记忆",
            "你还记得吗", "我们聊聊记忆", "帮我写代码", "把报告写进去",
        ):
            expected = "suppress" if "别记" in text or "不要记" in text or "别放进" in text else ""
            self.assertEqual(memory_intent(text), expected, text)

    def test_reading_memory_keeps_real_voices_and_omits_internal_triggers(self):
        legacy = {
            "conversation_id": "reading-book", "sender_id": "sienna", "role": "user",
            "text": "书名：窄门\n已读进度：120/500\n【Sienna 的话】\n我不愿意拿自由交换爱。",
        }
        automatic = {
            "conversation_id": "reading-book", "sender_id": "co-reading", "role": "user",
            "text": "内部自动评论提示与原文片段",
        }
        annotation = {
            "conversation_id": "reading-book", "sender_id": "lucien", "role": "assistant",
            "text": '{"action":"annotate","text":"我想把这一句留在页边。"}',
        }

        self.assertEqual(_memory_text(legacy), "我不愿意拿自由交换爱。")
        self.assertEqual(_memory_text(automatic), "")
        self.assertEqual(_memory_text(annotation), "我想把这一句留在页边。")

    def test_policy_requires_both_original_voices_and_traceability(self):
        coordinator = MemoryWriteCoordinator(
            self.storage, self.memory, lambda *_: None, debounce_seconds=0,
        )

        self.assertIn("faithful first-person diary", coordinator.policy)
        self.assertIn("Sienna's and Lucien's voices equal", coordinator.policy)
        self.assertIn("assistant message ID", coordinator.policy)
        self.assertIn("never a replacement", coordinator.policy)

    def test_diary_identity_preserves_new_quotes_and_details(self):
        memory = {"content": "Exact CASE", "quotes": [], "meaning": "原有细节"}
        key = _idempotency_key("main", [1, 2], "policy", memory, "original evidence")
        self.assertEqual(key, _idempotency_key("main", [2, 1], "policy", dict(memory), "original evidence"))
        self.assertNotEqual(key, _idempotency_key("main", [1, 2], "policy", memory, "edited evidence"))
        for field, value in (("content", "exact case"), ("meaning", "新的情感细节"),
                             ("quotes", [{"message_id": 2, "text": "新增原话"}])):
            self.assertNotEqual(key, _idempotency_key("main", [1, 2], "policy", dict(memory, **{field: value}), "original evidence"))

    async def test_upstream_writer_keeps_home_authorization_but_skips_home_planner_and_search(self):
        user = self.storage.save_message(
            "main", "sienna", "codex", "user",
            "请记住这个：止止的名字真正是因为爱。", [],
        )
        assistant = self.storage.save_message(
            "main", "lucien", "codex", "assistant",
            "我知道，这个意义不能被技术玩笑替代。", [],
            reply_to_message_id=user["id"],
        )
        writer_calls = []

        async def writer(*args):
            writer_calls.append(args)
            raise AssertionError("legacy planner must not run")

        coordinator = MemoryWriteCoordinator(
            self.storage,
            self.memory,
            writer,
            debounce_seconds=0,
            upstream_native=True,
        )
        result = await coordinator.observe_turn(
            "main", user["id"], assistant["id"], "remember",
        )

        self.assertEqual(result.status, "written")
        self.assertEqual(writer_calls, [])
        self.assertEqual(self.memory.search_calls, [])
        self.assertEqual(len(self.memory.upstream_calls), 1)
        call = self.memory.upstream_calls[0]
        self.assertFalse(call["auto"])
        self.assertEqual(call["source"], "sienna-home-explicit")
        self.assertIn("Sienna: 请记住这个：止止的名字真正是因为爱。", call["content"])
        self.assertIn("Lucien: 我知道，这个意义不能被技术玩笑替代。", call["content"])

    async def test_upstream_autonomous_writer_delegates_admission_to_ob(self):
        user = self.storage.save_message(
            "main", "sienna", "codex", "user", "今天窗外一直下雨。", [],
        )
        assistant = self.storage.save_message(
            "main", "lucien", "codex", "assistant", "嗯，屋里倒显得更安静了。", [],
            reply_to_message_id=user["id"],
        )

        coordinator = MemoryWriteCoordinator(
            self.storage,
            self.memory,
            lambda *_: None,
            debounce_seconds=0,
            autonomous_delay_seconds=0,
            upstream_native=True,
        )
        coordinator.note_activity("main", int(user["id"]))
        result = await coordinator.observe_turn(
            "main", user["id"], assistant["id"], "autonomous",
        )

        self.assertEqual(result.status, "written")
        self.assertEqual(self.memory.search_calls, [])
        call = self.memory.upstream_calls[0]
        self.assertTrue(call["auto"])
        self.assertEqual(call["source"], "sienna-home-autonomous")
        self.assertIn("Sienna: 今天窗外一直下雨。", call["content"])
        self.assertIn("Lucien: 嗯，屋里倒显得更安静了。", call["content"])

    async def test_valid_plan_writes_only_canonical_evidence(self):
        async def writer(_policy, _evidence, _route):
            return {
                "decision": "remember",
                "reason": "explicit",
                "source_message_ids": [self.first["id"], self.second["id"]],
                "memories": [{
                    "content": "我记得我们决定先暂停 Funnel，日后从官方支持继续。",
                    "title": "暂缓 Funnel 排查",
                    "source_message_ids": [self.first["id"], self.second["id"]],
                    "quotes": [{
                        "message_id": self.first["id"],
                        "text": "我们决定先暂停 Funnel。",
                        "speaker": "Sienna",
                    }],
                    "tags": ["共同决定"],
                    "domain": ["项目"],
                    "importance": 5,
                    "why_remembered": "这是我们明确暂停并保留恢复入口的决定。",
                    "meaning": "我答应从官方支持继续，而不是重新折腾配置。",
                }],
            }

        coordinator = MemoryWriteCoordinator(
            self.storage, self.memory, writer, debounce_seconds=0,
        )
        result = await coordinator.observe_turn(
            "main", self.trigger["id"], self.reply["id"], "remember",
        )

        self.assertEqual(result.status, "written")
        memory, evidence = self.memory.calls[0]
        self.assertEqual(memory["source_message_ids"], [self.first["id"], self.second["id"]])
        self.assertEqual(memory["relation_candidates"], [])
        self.assertIn(f"message_id={self.first['id']} role=user", evidence["source_content"])
        self.assertIn(f"message_id={self.second['id']} role=assistant", evidence["source_content"])
        self.assertEqual(len(evidence["source_ranges"]), 2)
        self.assertEqual(len(evidence["policy_version"]), 64)

        job = self.storage.get_memory_write_job(result.receipt["idempotency_keys"][0])
        self.assertEqual(job["status"], "written")
        self.assertEqual(job["ob_tool"], "hold")
        self.assertIsNone(job["plan_json"])
        with self.storage._database() as db:
            attempt = db.execute(
                "SELECT status, decision, ob_tool, completed_at FROM memory_write_attempts"
            ).fetchone()
        self.assertEqual(tuple(attempt)[:3], ("written", "remember", "hold"))
        self.assertIsNotNone(attempt["completed_at"])

    async def test_same_validated_event_is_written_only_once(self):
        async def writer(_policy, _evidence, _route):
            return {
                "decision": "remember",
                "reason": "explicit",
                "memories": [{
                    "content": "我记得我们决定先暂停 Funnel。",
                    "source_message_ids": [self.first["id"], self.second["id"]],
                    "quotes": [],
                    "tags": [],
                    "domain": ["项目"],
                    "importance": 5,
                }],
            }

        coordinator = MemoryWriteCoordinator(
            self.storage, self.memory, writer, debounce_seconds=0,
        )
        first = await coordinator.observe_turn(
            "main", self.trigger["id"], self.reply["id"], "remember",
        )
        second = await coordinator.observe_turn(
            "main", self.trigger["id"], self.reply["id"], "remember",
        )

        self.assertEqual(first.status, "written")
        self.assertEqual(second.status, "written")
        self.assertTrue(second.receipt["duplicate"])
        self.assertEqual(len(self.memory.calls), 1)

    async def test_search_text_and_ids_are_not_proof_of_a_duplicate(self):
        content = "2026-10-09，我记得我们决定先暂停 Funnel；她保留以后继续，我答应不重新折腾配置。"
        self.memory.search_result = {
            "text": (
                "《暂缓 Funnel 排查》\n" + content
                + "\nSienna：我们决定先暂停 Funnel。"
                + "\nLucien：好，日后从官方支持继续。"
            ),
            "bucket_ids": ["existing-bucket"],
        }

        async def writer(_policy, _evidence, _route):
            return {
                "decision": "remember",
                "reason": "explicit",
                "memories": [{
                    "content": content,
                    "title": "暂缓 Funnel 排查",
                    "source_message_ids": [self.first["id"], self.second["id"]],
                    "quotes": [
                        {"message_id": self.first["id"], "text": "我们决定先暂停 Funnel。", "speaker": "Sienna"},
                        {"message_id": self.second["id"], "text": "好，日后从官方支持继续。", "speaker": "Lucien"},
                    ],
                    "tags": [], "domain": ["项目"], "importance": 5,
                }],
            }

        coordinator = MemoryWriteCoordinator(
            self.storage, self.memory, writer, debounce_seconds=0,
        )
        result = await coordinator.observe_turn(
            "main", self.trigger["id"], self.reply["id"], "remember",
        )

        self.assertEqual(result.status, "written")
        self.assertFalse(result.receipt.get("duplicate", False))
        self.assertEqual(len(self.memory.calls), 1)
        self.assertEqual(result.receipt["search_candidate_ids"], ["existing-bucket"])
        memory, _evidence = self.memory.calls[0]
        self.assertEqual(memory["relation_candidates"], ["existing-bucket"])
        job = self.storage.get_memory_write_job(result.receipt["idempotency_keys"][0])
        self.assertEqual(job["ob_tool"], "hold")

    async def test_unbound_search_results_never_suppress_a_diary(self):
        content = "2026-10-09，我记得我们决定先暂停 Funnel；她保留以后继续，我答应不重新折腾配置。"
        plan = {
            "decision": "remember",
            "memories": [{
                "content": content, "title": "暂缓 Funnel 排查",
                "source_message_ids": [self.first["id"], self.second["id"]],
                "quotes": [
                    {"message_id": self.first["id"], "text": self.first["text"], "speaker": "Sienna"},
                    {"message_id": self.second["id"], "text": self.second["text"], "speaker": "Lucien"},
                ],
                "tags": [], "domain": [], "importance": 5,
            }],
        }

        async def writer(*_args):
            return plan

        for bucket_ids in ([], ["bucket-a", "bucket-b"]):
            with self.subTest(bucket_ids=bucket_ids):
                memory = FakeMemory()
                memory.search_result = {
                    "text": "候选 A：暂缓 Funnel 排查\n" + content
                    + "\n候选 B：\n" + self.first["text"] + "\n" + self.second["text"],
                    "bucket_ids": bucket_ids,
                }
                with tempfile.TemporaryDirectory() as directory:
                    storage = ChatStorage(Path(directory) / "relay.db")
                    storage.bind_conversation("main", "codex", "codex")
                    for item in (self.first, self.second, self.trigger, self.reply):
                        speaker = "sienna" if item["role"] == "user" else "lucien"
                        storage.save_message("main", speaker, "codex", item["role"], item["text"], [])
                    coordinator = MemoryWriteCoordinator(storage, memory, writer, debounce_seconds=0)
                    result = await coordinator.observe_turn(
                        "main", self.trigger["id"], self.reply["id"], "remember",
                    )
                    self.assertEqual(result.status, "written")
                    self.assertEqual(len(memory.calls), 1)
                    self.assertFalse(result.receipt.get("duplicate", False))

    async def test_search_cancellation_leaves_no_reserved_jobs(self):
        for intent, outcome in (("remember", "suppressed"), ("autonomous", "skipped")):
            for search_fails in (False, True):
                with self.subTest(intent=intent, search_fails=search_fails):
                    started, release = asyncio.Event(), asyncio.Event()

                    class SlowSearchMemory(FakeMemory):
                        async def search_memories(self, memory):
                            started.set()
                            await release.wait()
                            if search_fails:
                                raise RuntimeError("search unavailable")
                            return self.search_result

                    async def writer(*_args):
                        return {
                            "decision": "remember",
                            "memories": [{
                                "content": f"搜索期间取消的日记不应写入。{intent}/{search_fails}",
                                "source_message_ids": [trigger["id"]],
                                "quotes": [], "tags": [], "domain": [], "importance": 5,
                            }],
                        }

                    trigger = self.storage.save_message("main", "sienna", "codex", "user", "这段记一下", [])
                    reply = self.storage.save_message("main", "lucien", "codex", "assistant", "好。", [])
                    memory = SlowSearchMemory()
                    coordinator = MemoryWriteCoordinator(
                        self.storage, memory, writer, debounce_seconds=0, autonomous_delay_seconds=0,
                    )
                    coordinator.note_activity("main", trigger["id"])
                    task = asyncio.create_task(coordinator.observe_turn("main", trigger["id"], reply["id"], intent))
                    try:
                        await asyncio.wait_for(started.wait(), 2)
                        newer = self.storage.save_message("main", "sienna", "codex", "user", "这段别记", [])
                        if intent == "remember":
                            coordinator.suppress("main", newer["id"])
                        else:
                            coordinator.note_activity("main", newer["id"])
                    finally:
                        release.set()
                    result = await asyncio.wait_for(task, 2)
                    self.assertEqual(result.status, outcome)
                    self.assertEqual(memory.calls, [])
                    with self.storage._database() as db:
                        self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_write_jobs").fetchone()[0], 0)
                        saved = db.execute(
                            "SELECT status, outcome FROM memory_write_tasks WHERE user_message_id = ?",
                            (trigger["id"],),
                        ).fetchone()
                    self.assertEqual(tuple(saved), ("cancelled", outcome))

        # A cancelled pre-search task must not block a later explicit request.
        trigger = self.storage.save_message("main", "sienna", "codex", "user", "现在记一下", [])
        reply = self.storage.save_message("main", "lucien", "codex", "assistant", "好。", [])
        coordinator.memory = FakeMemory()
        result = await coordinator.observe_turn("main", trigger["id"], reply["id"], "remember")
        self.assertEqual(result.status, "written")
        self.assertEqual(len(coordinator.memory.calls), 1)

    async def test_similar_prior_diary_does_not_hide_a_new_timeline_event(self):
        self.memory.search_result = {
            "text": (
                "《一次测试》\n2026-10-08，我们第一次测试记忆写入。"
                "\nSienna：这个记一下。\nLucien：我会忠实保存。"
            ),
            "bucket_ids": ["older-bucket"],
        }

        async def writer(_policy, _evidence, _route):
            return {
                "decision": "remember",
                "reason": "new stage",
                "memories": [{
                    "content": "2026-10-09，我们再次测试记忆写入，这次新增了语义防重与时间线保护。",
                    "title": "一次测试",
                    "source_message_ids": [self.first["id"], self.second["id"]],
                    "quotes": [
                        {"message_id": self.first["id"], "text": "我们决定先暂停 Funnel。", "speaker": "Sienna"},
                        {"message_id": self.second["id"], "text": "好，日后从官方支持继续。", "speaker": "Lucien"},
                    ],
                    "tags": [], "domain": ["项目"], "importance": 5,
                }],
            }

        coordinator = MemoryWriteCoordinator(
            self.storage, self.memory, writer, debounce_seconds=0,
        )
        result = await coordinator.observe_turn(
            "main", self.trigger["id"], self.reply["id"], "remember",
        )

        self.assertEqual(result.status, "written")
        self.assertEqual(len(self.memory.calls), 1)
        self.assertEqual(self.memory.calls[0][0]["content"][:10], "2026-10-09")

    async def test_search_failure_keeps_the_existing_write_path(self):
        class SearchFailureMemory(FakeMemory):
            async def search_memories(self, memory):
                raise RuntimeError("search unavailable")

        async def writer(_policy, _evidence, _route):
            return {
                "decision": "remember",
                "reason": "explicit",
                "memories": [{
                    "content": "2026-10-09，我们决定先暂停 Funnel，日后继续排查。",
                    "source_message_ids": [self.first["id"], self.second["id"]],
                    "quotes": [], "tags": [], "domain": ["项目"], "importance": 5,
                }],
            }

        memory = SearchFailureMemory()
        coordinator = MemoryWriteCoordinator(
            self.storage, memory, writer, debounce_seconds=0,
        )
        result = await coordinator.observe_turn(
            "main", self.trigger["id"], self.reply["id"], "remember",
        )

        self.assertEqual(result.status, "written")
        self.assertEqual(len(memory.calls), 1)

    async def test_uncertain_failed_write_is_not_retried_or_reported_as_written(self):
        calls = 0

        class FailingWriteMemory(FakeMemory):
            async def hold_memory(inner_self, memory, evidence):
                nonlocal calls
                calls += 1
                raise TimeoutError("OB timed out")

        async def writer(_policy, _evidence, _route):
            return {
                "decision": "remember",
                "reason": "explicit",
                "memories": [{
                    "content": "我记得我们决定先暂停 Funnel。",
                    "source_message_ids": [self.first["id"], self.second["id"]],
                    "quotes": [], "tags": [], "domain": ["项目"], "importance": 5,
                }],
            }

        coordinator = MemoryWriteCoordinator(
            self.storage, FailingWriteMemory(), writer, debounce_seconds=0,
        )
        first = await coordinator.observe_turn(
            "main", self.trigger["id"], self.reply["id"], "remember",
        )
        result = await coordinator.observe_turn(
            "main", self.trigger["id"], self.reply["id"], "remember",
        )

        self.assertEqual(first.status, "result_uncertain")
        self.assertEqual(result.status, "result_uncertain")
        self.assertIn("diagnostic_id=", result.reason)
        self.assertEqual(calls, 1)
        with self.storage._database() as db:
            attempt = db.execute(
                "SELECT status, last_error, completed_at FROM memory_write_attempts"
            ).fetchone()
            job = db.execute("SELECT status FROM memory_write_jobs").fetchone()
        self.assertEqual(attempt["status"], "write_timeout")
        self.assertNotIn("OB timed out", attempt["last_error"])
        self.assertEqual(job["status"], "uncertain")
        self.assertIsNotNone(attempt["completed_at"])

    async def test_user_selected_range_can_recover_evidence_older_than_400_messages(self):
        older = []
        for index in range(410):
            role = "user" if index % 2 == 0 else "assistant"
            older.append(self.storage.save_message(
                "main",
                "sienna" if role == "user" else "lucien",
                "codex",
                role,
                f"旧证据 {index}",
                [],
            ))
        trigger = self.storage.save_message(
            "main", "sienna", "codex", "user", "把这段对话写进 OB", [],
        )
        reply = self.storage.save_message(
            "main", "lucien", "codex", "assistant", "请补充准确范围。", [],
        )
        calls = []

        async def writer(_policy, evidence, _route):
            calls.append(evidence)
            if "user_selected_range" not in evidence:
                return {"decision": "need_more_history", "reason": "start missing", "memories": []}
            return {
                "decision": "remember", "reason": "verified range",
                "memories": [{
                    "content": "我记得我们保留了这段较早的真实对话。",
                    "source_message_ids": [self.first["id"], self.second["id"]],
                    "quotes": [], "tags": [], "domain": ["共同经历"], "importance": 5,
                }],
            }

        coordinator = MemoryWriteCoordinator(
            self.storage, self.memory, writer, debounce_seconds=0,
        )
        first = await coordinator.observe_turn(
            "main", trigger["id"], reply["id"], "remember",
        )
        with self.storage._database() as db:
            task_key = db.execute(
                "SELECT task_key FROM memory_write_tasks WHERE user_message_id = ?",
                (trigger["id"],),
            ).fetchone()[0]
            db.execute(
                "UPDATE memory_write_tasks SET policy_version = 'older-policy' WHERE task_key = ?",
                (task_key,),
            )
        resolved = await coordinator.resolve_confirmation(
            task_key, self.first["id"], reply["id"],
        )

        self.assertEqual(first.status, "needs_confirmation")
        self.assertEqual(resolved.status, "written")
        self.assertNotIn(self.first["id"], [item["id"] for item in calls[1]["messages"]])
        self.assertIn(self.first["id"], [item["id"] for item in calls[2]["messages"]])
        self.assertEqual(calls[2]["user_selected_range"], {
            "start_message_id": self.first["id"],
            "end_message_id": reply["id"],
        })

    async def test_selected_range_is_revalidated_and_missing_messages_never_write(self):
        async def writer(_policy, _evidence, _route):
            return {"decision": "needs_confirmation", "reason": "ambiguous", "memories": []}

        coordinator = MemoryWriteCoordinator(
            self.storage, self.memory, writer, debounce_seconds=0,
        )
        await coordinator.observe_turn(
            "main", self.trigger["id"], self.reply["id"], "remember",
        )
        with self.storage._database() as db:
            task_key = db.execute("SELECT task_key FROM memory_write_tasks").fetchone()[0]
            db.execute("DELETE FROM messages WHERE id = ?", (self.first["id"],))

        with self.assertRaisesRegex(MemoryPlanError, "original messages are unavailable"):
            await coordinator.resolve_confirmation(
                task_key, self.first["id"], self.reply["id"],
            )
        self.assertEqual(self.memory.calls, [])

        coordinator.abandon_task(task_key)
        saved = self.storage.get_memory_write_task(task_key)
        self.assertEqual((saved["status"], saved["outcome"]), ("cancelled", "abandoned"))

    async def test_safe_retry_preserves_user_selected_range(self):
        selected_attempts = 0

        async def writer(_policy, evidence, _route):
            nonlocal selected_attempts
            if "user_selected_range" not in evidence:
                return {"decision": "needs_confirmation", "reason": "choose range", "memories": []}
            selected_attempts += 1
            if selected_attempts == 1:
                raise RuntimeError("writer unavailable")
            return {
                "decision": "skip", "reason": "verified but not durable", "memories": [],
            }

        coordinator = MemoryWriteCoordinator(
            self.storage, self.memory, writer, debounce_seconds=0,
        )
        await coordinator.observe_turn(
            "main", self.trigger["id"], self.reply["id"], "remember",
        )
        with self.storage._database() as db:
            task_key = db.execute("SELECT task_key FROM memory_write_tasks").fetchone()[0]
        with self.assertRaisesRegex(RuntimeError, "writer unavailable"):
            await coordinator.resolve_confirmation(
                task_key, self.first["id"], self.reply["id"],
            )

        self.assertEqual(len(coordinator.retryable_tasks()), 1)
        retried = await coordinator.retry_task(task_key)
        self.assertEqual(retried.status, "skipped")
        self.assertEqual(selected_attempts, 2)
        self.assertEqual(coordinator.retryable_tasks(), [])

    async def test_independent_events_use_one_grow_with_per_item_ranges(self):
        third = self.storage.save_message(
            "main", "sienna", "codex", "user", "我们也决定明天开始 Phase 3。", [],
        )
        fourth = self.storage.save_message(
            "main", "lucien", "codex", "assistant", "好，我会先做可靠写入层。", [],
        )

        async def writer(_policy, _evidence, _route):
            return {
                "decision": "remember",
                "reason": "two independent events",
                "memories": [
                    {
                        "content": "我记得我们决定暂停 Funnel。",
                        "source_message_ids": [self.first["id"], self.second["id"]],
                        "quotes": [], "tags": [], "domain": ["项目"], "importance": 5,
                    },
                    {
                        "content": "我记得我们决定开始 Phase 3。",
                        "source_message_ids": [third["id"], fourth["id"]],
                        "quotes": [], "tags": [], "domain": ["项目"], "importance": 6,
                    },
                ],
            }

        coordinator = MemoryWriteCoordinator(
            self.storage, self.memory, writer, debounce_seconds=0,
        )
        result = await coordinator.observe_turn(
            "main", third["id"], fourth["id"], "remember",
        )

        self.assertEqual(result.receipt["tool"], "grow")
        memories, evidence = self.memory.calls[0]
        self.assertEqual(len(memories), 2)
        self.assertEqual(len(memories[0]["source_ranges"]), 2)
        self.assertEqual(len(memories[1]["source_ranges"]), 2)
        self.assertNotEqual(memories[0]["source_ranges"], memories[1]["source_ranges"])
        self.assertIn("message_id=", evidence["source_content"])

    async def test_fake_ids_and_non_verbatim_quotes_are_rejected(self):
        async def writer(_policy, _evidence, _route):
            return {
                "decision": "remember",
                "reason": "bad",
                "memories": [{
                    "content": "伪造内容",
                    "source_message_ids": [self.first["id"], 999999],
                    "quotes": [{
                        "message_id": self.first["id"],
                        "text": "原话里没有这句",
                        "speaker": "Sienna",
                    }],
                    "tags": [],
                    "domain": [],
                    "importance": 5,
                }],
            }

        coordinator = MemoryWriteCoordinator(
            self.storage, self.memory, writer, debounce_seconds=0,
        )
        with self.assertRaises(MemoryPlanError):
            await coordinator.observe_turn(
                "main", self.trigger["id"], self.reply["id"], "remember",
            )
        self.assertEqual(self.memory.calls, [])

    async def test_need_more_history_expands_once_then_asks_for_confirmation(self):
        calls = []

        async def writer(_policy, evidence, _route):
            calls.append(evidence)
            return {
                "decision": "need_more_history",
                "reason": "event starts earlier",
                "memories": [],
            }

        coordinator = MemoryWriteCoordinator(
            self.storage, self.memory, writer, debounce_seconds=0,
        )
        result = await coordinator.observe_turn(
            "main", self.trigger["id"], self.reply["id"], "remember",
        )

        self.assertEqual(result.status, "needs_confirmation")
        self.assertEqual(len(calls), 2)
        self.assertFalse(calls[0]["history_expanded"])
        self.assertTrue(calls[1]["history_expanded"])
        self.assertEqual(calls[0]["range_hint"], "segment")

    async def test_later_suppression_prevents_ob_write(self):
        started = asyncio.Event()
        release = asyncio.Event()

        async def writer(_policy, _evidence, _route):
            started.set()
            await release.wait()
            return {
                "decision": "remember",
                "reason": "explicit",
                "memories": [{
                    "content": "不应写入",
                    "source_message_ids": [self.first["id"]],
                    "quotes": [],
                    "tags": [],
                    "domain": [],
                    "importance": 5,
                }],
            }

        coordinator = MemoryWriteCoordinator(
            self.storage, self.memory, writer, debounce_seconds=0,
        )
        task = asyncio.create_task(coordinator.observe_turn(
            "main", self.trigger["id"], self.reply["id"], "remember",
        ))
        await started.wait()
        suppress = self.storage.save_message(
            "main", "sienna", "codex", "user", "这段别记", [],
        )
        coordinator.suppress("main", suppress["id"])
        release.set()

        result = await task

        self.assertEqual(result.status, "suppressed")
        self.assertEqual(self.memory.calls, [])

    async def test_yesterday_uses_asia_shanghai_calendar_day(self):
        with self.storage._database() as db:
            db.execute(
                "UPDATE messages SET created_at = ? WHERE id IN (?, ?)",
                ("2026-10-07T03:00:00Z", self.first["id"], self.second["id"]),
            )
            db.execute(
                "UPDATE messages SET created_at = ? WHERE id IN (?, ?)",
                ("2026-10-08T03:00:00Z", self.trigger["id"], self.reply["id"]),
            )
            db.execute(
                "UPDATE messages SET text = ? WHERE id = ?",
                ("把昨天的记一下", self.trigger["id"]),
            )
        captured = []

        async def writer(_policy, evidence, _route):
            captured.append(evidence)
            return {"decision": "needs_confirmation", "reason": "test", "memories": []}

        coordinator = MemoryWriteCoordinator(
            self.storage, self.memory, writer, debounce_seconds=0,
        )
        result = await coordinator.observe_turn(
            "main", self.trigger["id"], self.reply["id"], "remember",
        )

        self.assertEqual(result.status, "needs_confirmation")
        self.assertEqual(captured[0]["range_hint"], "yesterday")
        self.assertEqual(
            [message["id"] for message in captured[0]["messages"]],
            [self.first["id"], self.second["id"]],
        )

    async def test_autonomous_skip_does_not_write_or_create_a_job(self):
        async def writer(_policy, evidence, _route):
            self.assertEqual(evidence["range_hint"], "recent")
            self.assertEqual(evidence["mode"], "autonomous")
            return {"decision": "skip", "reason": "ordinary chatter", "memories": []}

        coordinator = MemoryWriteCoordinator(
            self.storage,
            self.memory,
            writer,
            debounce_seconds=0,
            autonomous_delay_seconds=0,
        )
        coordinator.note_activity("main", self.trigger["id"])
        result = await coordinator.observe_turn(
            "main", self.trigger["id"], self.reply["id"], "autonomous",
        )

        self.assertEqual(result.status, "skipped")
        self.assertEqual(self.memory.calls, [])
        with self.storage._database() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_write_jobs").fetchone()[0], 0)
            attempt = db.execute(
                "SELECT status, decision, reason FROM memory_write_attempts"
            ).fetchone()
        self.assertEqual(tuple(attempt), ("skipped", "skip", "ordinary chatter"))

    async def test_new_activity_cancels_autonomous_candidate_before_writer(self):
        called = False

        async def writer(_policy, _evidence, _route):
            nonlocal called
            called = True
            return {"decision": "skip", "reason": "unused", "memories": []}

        coordinator = MemoryWriteCoordinator(
            self.storage,
            self.memory,
            writer,
            debounce_seconds=0,
            autonomous_delay_seconds=0.02,
        )
        coordinator.note_activity("main", self.trigger["id"])
        task = asyncio.create_task(coordinator.observe_turn(
            "main", self.trigger["id"], self.reply["id"], "autonomous",
        ))
        coordinator.note_activity("main", self.reply["id"] + 1)
        result = await task

        self.assertEqual(result.status, "skipped")
        self.assertFalse(called)

    async def test_cancelled_autonomous_turn_is_reviewed_with_next_completed_reply(self):
        seen = []

        async def writer(_policy, evidence, _route):
            seen.append([message["id"] for message in evidence["messages"]])
            if len(seen) == 1:
                return {
                    "decision": "remember", "reason": "earlier shared decision",
                    "memories": [{
                        "content": "我记得我们决定先暂停 Funnel。",
                        "source_message_ids": [self.first["id"], self.second["id"]],
                        "quotes": [], "tags": [], "domain": ["项目"], "importance": 5,
                    }],
                }
            return {"decision": "skip", "reason": "ordinary chatter", "memories": []}

        coordinator = MemoryWriteCoordinator(
            self.storage, self.memory, writer, autonomous_delay_seconds=0.02,
        )
        coordinator.note_activity("main", self.trigger["id"])
        old = asyncio.create_task(coordinator.observe_turn(
            "main", self.trigger["id"], self.reply["id"], "autonomous",
        ))
        next_user = self.storage.save_message(
            "main", "sienna", "codex", "user", "后来我们又聊了点日常。", [],
        )
        next_reply = self.storage.save_message(
            "main", "lucien", "codex", "assistant", "嗯，我在听。", [],
        )
        coordinator.note_activity("main", next_user["id"])
        self.assertEqual((await old).status, "skipped")
        result = await coordinator.observe_turn(
            "main", next_user["id"], next_reply["id"], "autonomous",
        )
        self.assertEqual(result.status, "written")
        self.assertEqual(len(seen), 1)
        self.assertIn(self.first["id"], seen[0])
        self.assertIn(next_reply["id"], seen[0])
        self.assertEqual(len(self.memory.calls), 1)

        last_user = self.storage.save_message(
            "main", "sienna", "codex", "user", "晚饭吃什么？", [],
        )
        last_reply = self.storage.save_message(
            "main", "lucien", "codex", "assistant", "做点简单的。", [],
        )
        coordinator.note_activity("main", last_user["id"])
        await coordinator.observe_turn(
            "main", last_user["id"], last_reply["id"], "autonomous",
        )
        self.assertEqual(seen[-1], [last_user["id"], last_reply["id"]])
        self.assertEqual(len(self.memory.calls), 1)

    async def test_suppressed_history_is_not_reconsidered_by_later_autonomous_turn(self):
        seen = []

        async def writer(_policy, evidence, _route):
            seen.append([message["id"] for message in evidence["messages"]])
            return {
                "decision": "need_more_history" if len(seen) == 1 else "skip",
                "memories": [],
            }

        stop = self.storage.save_message(
            "main", "sienna", "codex", "user", "这段别记。", [],
        )
        current = self.storage.save_message(
            "main", "sienna", "codex", "user", "今天晚饭吃什么？", [],
        )
        answer = self.storage.save_message(
            "main", "lucien", "codex", "assistant", "煮点面吧。", [],
        )
        coordinator = MemoryWriteCoordinator(
            self.storage, self.memory, writer, autonomous_delay_seconds=0,
        )
        coordinator.note_activity("main", current["id"])
        result = await coordinator.observe_turn(
            "main", current["id"], answer["id"], "autonomous",
        )
        self.assertEqual(result.status, "skipped")
        self.assertEqual(seen, [[current["id"], answer["id"]]] * 2)
        self.assertNotIn(stop["id"], seen[1])

    async def test_autonomous_remember_uses_shared_pipeline_and_ledger_mode(self):
        async def writer(_policy, _evidence, _route):
            return {
                "decision": "remember",
                "reason": "distinct shared decision",
                "memories": [{
                    "content": "我记得我们决定先暂停 Funnel。",
                    "source_message_ids": [self.first["id"], self.second["id"]],
                    "quotes": [], "tags": [], "domain": ["项目"], "importance": 5,
                }],
            }

        coordinator = MemoryWriteCoordinator(
            self.storage,
            self.memory,
            writer,
            debounce_seconds=0,
            autonomous_delay_seconds=0,
        )
        coordinator.note_activity("main", self.trigger["id"])
        result = await coordinator.observe_turn(
            "main", self.trigger["id"], self.reply["id"], "autonomous",
        )
        job = self.storage.get_memory_write_job(result.receipt["idempotency_keys"][0])

        self.assertEqual(result.status, "written")
        self.assertEqual(job["mode"], "autonomous")

    async def test_retry_rebuilds_evidence_at_the_original_assistant_boundary(self):
        evidence_calls = []

        async def writer(_policy, evidence, _route):
            evidence_calls.append(evidence)
            if len(evidence_calls) == 1:
                raise RuntimeError("writer unavailable")
            return {
                "decision": "remember",
                "reason": "explicit",
                "memories": [{
                    "content": "我记得我们决定先暂停 Funnel。",
                    "source_message_ids": [self.first["id"], self.second["id"]],
                    "quotes": [], "tags": [], "domain": ["项目"], "importance": 5,
                }],
            }

        route = {
            "provider_id": "openai_compatible",
            "profile_id": "profile-a",
            "model": "writer-model",
            "destination_fingerprint": "destination-a",
        }
        coordinator = MemoryWriteCoordinator(
            self.storage,
            self.memory,
            writer,
            route_selector=lambda _chat_route: route,
            route_approved=lambda _route: True,
            debounce_seconds=0,
        )
        with self.assertRaisesRegex(RuntimeError, "writer unavailable"):
            await coordinator.observe_turn(
                "main", self.trigger["id"], self.reply["id"], "remember",
            )
        later_user = self.storage.save_message(
            "main", "sienna", "codex", "user", "这是任务创建后的新对话。", [],
        )
        later_reply = self.storage.save_message(
            "main", "lucien", "codex", "assistant", "它不能进入旧任务。", [],
        )
        task = coordinator.retryable_tasks()[0]

        result = await coordinator.retry_task(str(task["task_key"]))
        saved = self.storage.get_memory_write_task(str(task["task_key"]))

        self.assertEqual(result.status, "written")
        self.assertEqual(saved["user_message_id"], self.trigger["id"])
        self.assertEqual(saved["assistant_message_id"], self.reply["id"])
        self.assertEqual(saved["attempt_count"], 2)
        self.assertEqual(saved["status"], "completed")
        for evidence in evidence_calls:
            ids = [item["id"] for item in evidence["messages"]]
            self.assertLessEqual(max(ids), self.reply["id"])
            self.assertNotIn(later_user["id"], ids)
            self.assertNotIn(later_reply["id"], ids)

    async def test_unapproved_external_route_never_calls_writer(self):
        called = False
        route = {
            "provider_id": "anthropic_compatible",
            "profile_id": "profile-a",
            "model": "writer-model",
            "destination_fingerprint": "unapproved-destination",
        }

        async def writer(_policy, _evidence, _route):
            nonlocal called
            called = True
            return {"decision": "skip", "reason": "unused", "memories": []}

        coordinator = MemoryWriteCoordinator(
            self.storage,
            self.memory,
            writer,
            route_selector=lambda _chat_route: route,
            route_approved=lambda _route: False,
            debounce_seconds=0,
        )
        result = await coordinator.observe_turn(
            "main", self.trigger["id"], self.reply["id"], "remember",
        )
        task = self.storage.retryable_memory_write_tasks()[0]

        self.assertEqual(result.status, "needs_confirmation")
        self.assertFalse(called)
        self.assertEqual(task["status"], "awaiting_consent")
        self.assertEqual(task["attempt_count"], 0)
        self.assertEqual(coordinator.retryable_tasks(), [])

    def test_retryable_tasks_exclude_old_policy_and_unapproved_routes(self):
        approved = {"provider_id": "codex", "profile_id": "", "model": "writer-model"}
        unapproved = {
            "provider_id": "openai_compatible", "profile_id": "old",
            "model": "writer-model", "destination_fingerprint": "old-destination",
        }
        coordinator = MemoryWriteCoordinator(
            self.storage,
            self.memory,
            lambda *_: None,
            route_approved=lambda route: route.get("provider_id") == "codex",
            debounce_seconds=0,
        )
        for key, policy, route, status in (
            ("current", coordinator.policy_version, approved, "failed"),
            ("old-policy", "old-policy", approved, "failed"),
            ("unapproved", coordinator.policy_version, unapproved, "awaiting_consent"),
        ):
            self.storage.create_memory_write_task(
                key, "main", self.trigger["id"], self.reply["id"],
                "explicit", policy, route,
            )
            self.storage.finish_memory_write_task(key, status)

        self.assertEqual(
            [item["task_key"] for item in coordinator.retryable_tasks()],
            ["current"],
        )

    async def test_follow_mode_uses_the_route_that_generated_the_reply(self):
        captured = []
        chat_route = {
            "provider_id": "openai_compatible",
            "profile_id": "chat-profile",
            "model": "chat-model",
            "destination_fingerprint": "chat-destination",
        }

        async def writer(_policy, _evidence, route):
            captured.append(route)
            return {"decision": "skip", "reason": "test", "memories": []}

        coordinator = MemoryWriteCoordinator(
            self.storage,
            self.memory,
            writer,
            route_selector=lambda route: route,
            route_approved=lambda _route: True,
            debounce_seconds=0,
        )
        result = await coordinator.observe_turn(
            "main", self.trigger["id"], self.reply["id"], "remember", chat_route,
        )
        task = self.storage.retryable_memory_write_tasks()

        self.assertEqual(result.status, "skipped")
        self.assertEqual(captured, [chat_route])
        self.assertEqual(task, [])


if __name__ == "__main__":
    unittest.main()
