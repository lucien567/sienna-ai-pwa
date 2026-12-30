import asyncio
import socket
from unittest.mock import AsyncMock, Mock, patch
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError

from server.storage import ChatStorage
from server.model_calls import ModelAttempt, call_scope, set_background_enabled, background_state


class ModelCallsTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.storage = ChatStorage(Path(folder.name) / "test.sqlite")

    async def test_attempts_preserve_raw_usage_and_unknown_fields(self):
        route = {"provider_id": "openai_compatible", "model": "model-a", "profile_id": "a"}
        with call_scope("summary_preview", "conv", task_id="request"):
            with ModelAttempt(self.storage, route) as attempt:
                attempt.submitted()
                attempt.reconnect()
                attempt.response({"prompt_tokens": 7})
            with self.assertRaises(TimeoutError):
                with ModelAttempt(self.storage, route) as attempt:
                    attempt.submitted()
                    raise TimeoutError()
        result = self.storage.usage_overview(0, source="summary_preview", connection="openai_compatible:a:")
        self.assertEqual(result["summary"]["replies"], 2)
        self.assertEqual(result["summary"]["input_reported"], 1)
        self.assertIsNone(result["summary"]["output_tokens"])
        with self.storage._database() as db:
            rows = db.execute("SELECT * FROM model_call_attempts ORDER BY id").fetchall()
        self.assertEqual([row["status"] for row in rows], ["succeeded", "timeout"])
        self.assertEqual(rows[0]["transport_retries"], 1)
        self.assertEqual(rows[0]["raw_usage"], '{"prompt_tokens":7}')
        self.assertIsNone(rows[1]["raw_usage"])

    async def test_automatic_call_is_blocked_and_manual_can_restore_connection(self):
        route = {"provider_id": "openai_compatible", "model": "model-a", "profile_id": "a"}
        set_background_enabled(self.storage, False)
        with call_scope("embedding_index", automatic=True):
            with self.assertRaisesRegex(RuntimeError, "后台模型调用已关闭"):
                with ModelAttempt(self.storage, route) as attempt:
                    attempt.submitted()
        self.assertTrue(set_background_enabled(self.storage, True)["resumed_at"])
        self.assertEqual(set_background_enabled(self.storage, True), background_state(self.storage))
        with call_scope("embedding_index", automatic=True):
            with self.assertRaises(HTTPError):
                with ModelAttempt(self.storage, route) as attempt:
                    attempt.submitted()
                    raise HTTPError("https://example.invalid", 402, "", {}, None)
            with self.assertRaisesRegex(RuntimeError, "连接已暂停"):
                with ModelAttempt(self.storage, route) as attempt:
                    attempt.submitted()
        with call_scope("embedding_index_manual"):
            with ModelAttempt(self.storage, route) as attempt:
                attempt.submitted()
                attempt.response()
        with call_scope("embedding_index", automatic=True):
            with ModelAttempt(self.storage, route) as attempt:
                attempt.submitted()
                attempt.response()

    async def test_hook_switch_disables_provider_submission_after_claim(self):
        from server.inner_actions import ActionService

        service = ActionService(self.storage, None)
        route = {"provider_id": "openai_compatible", "model": "fixture"}
        service.save_settings({"other_actions_enabled": False, "proactive_enabled": False})
        with call_scope("hook", automatic=True):
            with self.assertRaisesRegex(RuntimeError, "自主行动已关闭"):
                with ModelAttempt(self.storage, route) as attempt:
                    attempt.submitted()
        with call_scope("chat"):
            with ModelAttempt(self.storage, route) as attempt:
                attempt.submitted()
                attempt.response()

    async def test_deadline_records_timeout_without_fabricating_usage(self):
        with self.assertRaises(TimeoutError):
            with call_scope("chat", task_id="x"):
                async with asyncio.timeout(0):
                    with ModelAttempt(self.storage, {"provider_id": "codex", "model": "test"}) as attempt:
                        attempt.submitted()
                        await asyncio.sleep(0)
        with self.storage._database() as db:
            row = db.execute("SELECT * FROM model_call_attempts").fetchone()
        self.assertEqual(row["status"], "interrupted")
        self.assertIsNone(row["raw_usage"])

    async def test_api_retry_is_one_model_attempt_with_a_separate_transport_count(self):
        from unittest.mock import AsyncMock, patch
        from urllib.error import URLError

        from server.integrations import LocalExecutor

        send = AsyncMock(side_effect=[
            URLError(ConnectionRefusedError()),
            {"choices": [{"message": {"content": "ok"}}], "model": "actual-model", "usage": {"prompt_tokens": 11}},
        ])
        executor = LocalExecutor(self.storage, self.storage.path.with_suffix(".json"), {
            "openai_compatible": {"model": "requested", "base_url": "https://example.invalid", "api_key": "fake"},
        }, request=send)
        with call_scope("memory_auto", "c", related_id=3, automatic=True), patch(
            "server.model_calls.asyncio.sleep", new_callable=AsyncMock,
        ) as sleep:
            await executor.execute({"provider_id": "openai_compatible", "text": "test", "_summary_only": True})
        sleep.assert_awaited_once_with(1)
        self.assertEqual(send.await_count, 2)
        with self.storage._database() as db:
            rows = db.execute("SELECT * FROM model_call_attempts").fetchall()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["model_id"], row["source"], row["related_id"]), ("actual-model", "memory_auto", "3"))
        self.assertEqual((row["transport_retries"], row["input_tokens"], row["status"]), (1, 11, "succeeded"))

    async def test_background_dns_waits_for_socket_before_retry(self):
        endpoint = "https://example.invalid/v1/messages"
        dns = socket.gaierror(socket.EAI_AGAIN, "temporary failure")
        for reachable in (True, False):
            writer = Mock()
            send = AsyncMock(side_effect=[dns, "ok"])
            records = []
            with call_scope("dream_auto", automatic=True, diagnostics=records), patch(
                "server.model_calls.asyncio.sleep", new_callable=AsyncMock
            ), patch("server.model_calls.asyncio.open_connection",
                     side_effect=[dns, (None, writer)] if reachable else dns) as probe:
                with ModelAttempt(self.storage, {"provider_id": "openai_compatible"}) as attempt:
                    if reachable:
                        self.assertEqual(await attempt.request(send, endpoint=endpoint), "ok")
                        attempt.response()
                        writer.close.assert_called_once()
                    else:
                        with self.assertRaises(socket.gaierror):
                            await attempt.request(send, endpoint=endpoint)
            self.assertEqual(send.await_count, 2 if reachable else 1)
            self.assertEqual(probe.await_count, 2 if reachable else 3)
            probe.assert_awaited_with("example.invalid", 443)
            self.assertEqual(records[0]["stage"], "dns")
            self.assertEqual(records[0]["probe"], "reachable" if reachable else "unreachable")
            self.assertEqual(records[0]["retries"], int(reachable))

    async def test_disconnect_is_not_replayed_and_healthy_call_never_probes(self):
        from server.dreams import DreamService
        with call_scope("dream_auto", related_id=4, automatic=True), patch(
            "server.model_calls.wait_for_network"
        ) as probe:
            send = AsyncMock(side_effect=[ConnectionResetError(), "ok"])
            with self.assertRaises(ConnectionResetError):
                with ModelAttempt(self.storage, {"provider_id": "openai_compatible"}) as attempt:
                    await attempt.request(send, endpoint="https://example.invalid")
            send.assert_awaited_once()
            with self.storage._database() as db:
                self.assertTrue(DreamService._unknown_outcome(db, {"id": 4, "error": "ProviderError"}))
            with ModelAttempt(self.storage, {"provider_id": "openai_compatible"}) as attempt:
                self.assertEqual(await attempt.request(send, endpoint="https://example.invalid"), "ok")
                attempt.response()
            probe.assert_not_awaited()

    async def test_codex_reconnect_observes_same_turn_without_replay(self):
        from server.codex_chat import _codex_events
        from server.codex_app_server import CodexAppServerEvent

        async def events(*args, **kwargs):
            yield CodexAppServerEvent("request_dispatching")
            yield CodexAppServerEvent("request_submitted")
            yield CodexAppServerEvent("reconnect_started", text="websocket")
            await asyncio.sleep(0)
            yield CodexAppServerEvent("reconnect_started")
            yield CodexAppServerEvent("completed")

        records = []
        with call_scope("dream_auto", automatic=True, storage=self.storage, diagnostics=records), patch(
            "server.codex_chat.stream_codex_app_server", side_effect=events
        ) as stream, patch("server.codex_chat.codex_web_search_supported", return_value=True), patch(
            "server.model_calls.wait_for_network", return_value=True
        ) as probe:
            result = [e async for e in _codex_events("test", command=["mock"])]
        stream.assert_called_once()
        probe.assert_awaited_once()
        self.assertEqual(result[-1].kind, "completed")
        self.assertEqual(records[0]["stage"], "websocket")
        self.assertEqual(records[0]["retries"], 2)
        self.assertEqual(records[0]["status"], "succeeded")

    async def test_chat_ledger_replaces_only_the_matching_reply_metric(self):
        self.storage.bind_conversation("c", "codex", "codex")
        original = self.storage.save_message("c", "sienna", "codex", "user", "first", [])
        latest = self.storage.save_message("c", "sienna", "codex", "user", "second", [])
        for user, task, tokens in [(original, None, 4), (latest, "turn", 15)]:
            assistant = self.storage.save_message("c", "lucien", "codex", "assistant", "reply", [],
                                                  reply_to_message_id=user["id"], reply_status="succeeded")
            if task:
                with call_scope("chat", "c", user["id"], task_id=task):
                    for value in (10, 5):
                        with ModelAttempt(self.storage, {"provider_id": "codex", "model": "fixture"}) as attempt:
                            attempt.submitted()
                            attempt.response({"inputTokens": value})
            self.storage.record_reply_metric(assistant["id"], "c", user["id"], "codex", "fixture",
                                             {"status": "succeeded", "model_call_task_id": task, "input_tokens": tokens})

        overview = self.storage.usage_overview(0)
        self.assertEqual(overview["summary"]["input_tokens"], 19)
        self.assertEqual(overview["summary"]["attempts"], 2)
        self.assertEqual(overview["summary"]["replies"], 3)
        self.assertEqual(len(self.storage.recent_reply_metrics()), 2)

    async def test_disabling_index_keeps_vectors_and_manual_resume_processes_only_pending(self):
        from server.memory_recall import MemoryRecall

        calls = []

        async def embed(_route, _task, payload, _timeout):
            calls.extend(payload["input"])
            return {"data": [{"index": i, "embedding": [1, 0]} for i in range(len(payload["input"]))]}

        self.storage.set_memory_recall_settings({"embedding": {"model": "embed"}})
        with self.storage._database() as db:
            for body in ("indexed", "pending"):
                row, _ = self.storage._create_memory(db, body, None, [], "experience",
                                                      "2026-01-01T00:00:00Z", {"memory_type": "memory", "mood": "calm"})
                if body == "indexed":
                    indexed = (row["id"], row["updated_at"], body, [1, 0])
        self.storage.save_memory_vectors("fixture", [indexed], 0)

        recall = MemoryRecall(self.storage, model=embed, index_key=lambda _: "fixture")
        set_background_enabled(self.storage, False)
        self.assertEqual(await recall.refresh_index(), 0)
        status = await recall.index_status()
        self.assertEqual((status["status"], status["indexed"], status["pending"]), ("paused", 1, 1))
        self.assertEqual(calls, [])
        recall.retry_index()
        self.assertEqual(await recall.refresh_index(), 1)
        self.assertEqual(calls, ["pending"])
        self.assertEqual((await recall.index_status())["indexed"], 2)

    async def test_background_index_backlog_drains_at_normal_poll_rate_after_resume(self):
        from unittest.mock import AsyncMock, Mock, patch

        from server.memory_organizer import MemoryOrganizer
        from server.memory_recall import MemoryRecall
        from server.space_context import SpaceContinuity

        self.storage.set_memory_recall_settings({"embedding": {"model": "embed"}})
        continuity = SpaceContinuity(self.storage, None)
        for index in range(38):
            continuity.create_memory(f"backlog item {index}")

        clock = 100
        call_times = []
        batches = []

        async def embed(_route, _task, payload, _timeout):
            call_times.append(clock)
            batches.append(payload["input"])
            return {"data": [{"index": i, "embedding": [1, 0]} for i in range(len(payload["input"]))]}

        recall = MemoryRecall(self.storage, model=embed, index_key=lambda _: "fixture")
        organizer = MemoryOrganizer(self.storage, continuity, None, refresh_index=recall.refresh_index)
        organizer.run_next = AsyncMock(return_value=False)
        wakes = iter([115, 116, 117, 130])

        async def wake_worker():
            nonlocal clock
            if clock == 100:
                self.assertEqual(call_times, [])
                set_background_enabled(self.storage, True)
            clock = next(wakes, None)
            if clock is None:
                raise asyncio.CancelledError

        organizer._event = Mock(wait=wake_worker)
        set_background_enabled(self.storage, False)
        with patch("server.memory_organizer.monotonic", side_effect=lambda: clock):
            with self.assertRaises(asyncio.CancelledError):
                await organizer._worker()

        self.assertEqual(call_times, [115, 130])
        self.assertEqual([len(batch) for batch in batches], [12, 12])
        self.assertTrue(set(batches[0]).isdisjoint(batches[1]))
        self.assertEqual((await recall.index_status())["pending"], 14)

    async def test_dream_background_resume_requires_new_user_activity(self):
        from datetime import datetime, timedelta, timezone
        from unittest.mock import AsyncMock, patch

        from server.dreams import DreamService, stamp

        now = datetime(2026, 1, 1, 9, tzinfo=timezone.utc)
        model = AsyncMock(return_value='<dream>{"title":"梦","body":"走进图书馆。"}</dream>')
        dreams = DreamService(self.storage, model)
        dreams.save_settings({**dreams.settings(), "timezone": "UTC", "start_hour": 0,
                              "end_hour": 23, "idle_hours": 0, "interval_hours": 0})
        with self.storage._database() as db:
            db.execute("""INSERT INTO messages(conversation_id,sender_id,role,text,created_at)
                VALUES('main','sienna','user','原来的对话',?)""", (stamp(now - timedelta(hours=1)),))
        with patch("server.dreams.now_utc", return_value=now):
            set_background_enabled(self.storage, False)
            self.assertEqual((await dreams.tick())["status"], "not_eligible")
            model.assert_not_awaited()
            self.assertEqual((await dreams.tick(manual=True))["status"], "succeeded")
            with patch("server.model_calls.utc_stamp", return_value=stamp(now)):
                set_background_enabled(self.storage, True)
            self.assertEqual((await dreams.tick())["status"], "not_eligible")
            model.assert_awaited_once()

    async def test_resumed_organizer_counts_only_new_interactions_but_manual_keeps_old(self):
        from server.memory_organizer import MemoryOrganizer
        from server.space_context import SpaceContinuity

        self.storage.bind_conversation("c", "codex", "codex")

        def exchange(text):
            user = self.storage.save_message("c", "sienna", "codex", "user", text, [])
            reply = self.storage.save_message("c", "lucien", "codex", "assistant", "ok", [],
                                              reply_to_message_id=user["id"], reply_status="succeeded")
            self.storage.record_completed_interaction("c", user["id"], reply["id"], "chat")
            return reply["id"]

        set_background_enabled(self.storage, False)
        old = exchange("长" * 500)
        resumed = set_background_enabled(self.storage, True)["resumed_at"]
        fresh = exchange("你好")
        organizer = MemoryOrganizer(self.storage, SpaceContinuity(self.storage, None), None)
        self.assertEqual([row["id"] for row in organizer._batch("c", completed_after=resumed)[0]], [fresh])
        self.assertEqual([row["id"] for row in organizer._batch("c")[0]], [old, fresh])

    async def test_isolated_summary_usage_calibrates_model_without_charging_cache_twice(self):
        from unittest.mock import AsyncMock
        from server.integrations import LocalExecutor

        send = AsyncMock(return_value={"choices": [{"message": {"content": "摘要"}}], "model": "model-a",
            "usage": {"prompt_tokens": 2000, "completion_tokens": 100, "total_tokens": 2100,
                      "prompt_tokens_details": {"cached_tokens": 200, "cache_creation_tokens": 1500}}})
        executor = LocalExecutor(self.storage, self.storage.path.with_suffix(".json"), {
            "openai_compatible": {"model": "model-a", "base_url": "https://example.invalid", "api_key": "fake"},
        }, request=send)
        route = executor.resolve_route("openai_compatible").public()
        with call_scope("summary_auto", "c"):
            for _ in range(3):
                await executor.execute({"provider_id": "openai_compatible", "text": "界" * 1500, "_summary_only": True})
        self.assertEqual(send.await_count, 3)
        self.assertGreater(self.storage.summary_input_scale(route), 1.2)
        self.assertLess(self.storage.summary_input_scale(route), 1.4)
        self.assertEqual(self.storage.summary_input_scale(dict(route, model="other")), 1.0)

    async def test_failed_stream_keeps_reported_usage_and_the_actual_model(self):
        from io import BytesIO
        from unittest.mock import patch

        from server.integrations import LocalExecutor, ProviderError

        executor = LocalExecutor(self.storage, self.storage.path.with_suffix(".json"), {
            "openai_compatible": {"model": "requested", "base_url": "https://example.invalid", "api_key": "fake"},
        })
        executor.chat["claude_stream_enabled"] = True
        data = b'data: {"model":"stream-model","choices":[],"usage":{"prompt_tokens":9}}\n\n'
        with call_scope("summary_auto", "c"), patch("server.integrations.urlopen", return_value=BytesIO(data)):
            with self.assertRaises(ProviderError):
                await executor.execute({"provider_id": "openai_compatible", "text": "fixture", "_summary_only": True})
        with self.storage._database() as db:
            row = db.execute("SELECT * FROM model_call_attempts").fetchone()
        self.assertEqual((row["status"], row["model_id"], row["input_tokens"]), ("failed", "stream-model", 9))
        self.assertIsNone(row["output_tokens"])
