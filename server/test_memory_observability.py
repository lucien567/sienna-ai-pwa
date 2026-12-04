import asyncio
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from server.attachments import AttachmentStore
from server.events import EventHub
from server.integrations import MemoryService, ProviderError
from server.memory_observability import MemoryObservability, safe_error
from server.replies import ReplyCoordinator
from server.storage import ChatStorage


def long_term_item(text: str, *, source_type: str = "ob_breath") -> dict[str, object]:
    return {
        "classification": "long_term_memory",
        "source_type": source_type,
        "source_id": None,
        "title": "记忆块",
        "retrieval_status": "succeeded",
        "selection_status": "selected",
        "original_text": text,
        "injected_text": text[:6_000],
        "was_truncated": len(text) > 6_000,
    }


class MemoryObservationStorageTest(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary_directory.name) / "relay.db"
        self.storage = ChatStorage(self.path)
        self.observability = MemoryObservability(self.storage)

    def tearDown(self):
        self.temporary_directory.cleanup()

    def conversation(self, conversation_id: str):
        self.storage.bind_conversation(conversation_id, "codex", "codex")
        user = self.storage.save_message(
            conversation_id, "sienna", "codex", "user", "请回答", [],
        )
        assistant = self.storage.save_message(
            conversation_id, "lucien", "codex", "assistant", "回答", [],
        )
        return user, assistant

    def historical_write_task(
        self,
        task_key: str,
        conversation_id: str,
        user_message_id: int,
        assistant_message_id: int,
        *,
        mode: str = "explicit",
        status: str = "staged",
        outcome: str | None = None,
        plan: dict[str, object] | None = None,
        route: dict[str, object] | None = None,
        evidence_message_ids: list[int] | None = None,
        error: str | None = None,
    ) -> None:
        self.storage.initialize()
        timestamp = "2026-10-01T00:00:00Z"
        route_json = json.dumps(route or {"provider_id": "codex"})
        plan_json = json.dumps(plan, ensure_ascii=False) if plan is not None else None
        attempt_count = 1 if evidence_message_ids is not None else 0
        with self.storage._database() as db:
            db.execute(
                """
                INSERT INTO memory_write_tasks
                  (task_key, conversation_id, user_message_id, assistant_message_id,
                   mode, policy_version, writer_route, status, outcome, plan_json,
                   attempt_count, last_error, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'policy', ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_key, conversation_id, user_message_id, assistant_message_id,
                    mode, route_json, status, outcome, plan_json, attempt_count,
                    error, timestamp, timestamp,
                ),
            )
            if evidence_message_ids is not None:
                db.execute(
                    """
                    INSERT INTO memory_write_attempts
                      (task_key, attempt_number, writer_route, status, decision, reason,
                       evidence_message_ids, plan_json, started_at, completed_at)
                    VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        task_key, route_json, outcome or status,
                        plan.get("decision") if plan else None,
                        plan.get("reason") if plan else None,
                        json.dumps(evidence_message_ids), plan_json, timestamp, timestamp,
                    ),
                )

    def test_lifecycle_keeps_full_and_actual_snapshots_without_overclaiming_failure(self):
        user, assistant = self.conversation("main")
        event_id = self.observability.begin(
            "main", user["id"], "anthropic_compatible", "explicit_blocks",
        )
        original = "记" * 6_500
        self.observability.save_retrieval(event_id, "explicit_blocks", [
            long_term_item(original),
            {
                "classification": "long_term_memory",
                "source_type": "shared_file",
                "source_id": "shared:candidate",
                "title": "检索到但未选入",
                "retrieval_status": "succeeded",
                "selection_status": "not_selected",
                "original_text": "候选正文",
            },
            {
                "classification": "xinchao_now",
                "source_type": "xinchao_v1_now",
                "source_id": None,
                "title": "心潮 /v1/now",
                "retrieval_status": "succeeded",
                "selection_status": "selected",
                "original_text": "平静",
                "injected_text": "平静",
            },
        ])
        self.observability.context_prepared(event_id, [{
            "classification": "context_capsule",
            "source_type": "sqlite_context_capsule",
            "source_id": None,
            "title": "capsule",
            "retrieval_status": "succeeded",
            "selection_status": "selected",
            "original_text": '{"bridge":"原样"}',
            "injected_text": '{"bridge":"原样"}',
        }])
        self.observability.submission_attempted(event_id)
        self.observability.finish(
            event_id,
            "failed",
            assistant_message_id=assistant["id"],
            route={"provider_id": "anthropic_compatible", "model": "model-a"},
            error="Authorization: Bearer secret-value failed",
        )

        detail = self.observability.injection_detail(event_id)
        self.assertEqual(detail["retrieval_status"], "succeeded")
        self.assertEqual(detail["context_status"], "prepared")
        self.assertEqual(detail["request_status"], "attempted")
        self.assertEqual(detail["provider_status"], "failed")
        self.assertEqual(detail["prepared_memory_count"], 1)
        self.assertEqual(detail["excluded_count"], 1)
        self.assertIsNone(detail["actual_injected_count"])
        self.assertNotIn("secret-value", detail["error"])
        ob = next(item for item in detail["items"] if item["source_type"] == "ob_breath")
        self.assertEqual(ob["original_text"], original)
        self.assertEqual(ob["injected_text"], original[:6_000])
        self.assertTrue(ob["was_truncated"])
        self.assertEqual(
            {item["classification"] for item in detail["items"]},
            {"long_term_memory", "xinchao_now", "context_capsule"},
        )

    def test_success_and_provider_resume_have_different_injection_certainty(self):
        user, assistant = self.conversation("certainty")
        explicit_id = self.observability.begin(
            "certainty", user["id"], "codex", "explicit_blocks",
        )
        self.observability.save_retrieval(
            explicit_id, "explicit_blocks", [long_term_item("真实发送")],
        )
        self.observability.context_prepared(explicit_id)
        self.observability.submission_attempted(explicit_id)
        self.observability.finish(
            explicit_id, "succeeded", assistant_message_id=assistant["id"],
        )
        self.assertEqual(
            self.observability.injection_detail(explicit_id)["actual_injected_count"], 1,
        )

        resumed_id = self.observability.begin(
            "certainty", user["id"], "claude_code_cli", "provider_resume_opaque",
        )
        self.observability.save_retrieval(resumed_id, "provider_resume_opaque", [{
            "classification": "long_term_memory",
            "source_type": "ob_breath",
            "source_id": None,
            "title": "OB",
            "retrieval_status": "not_requested",
            "selection_status": "not_selected",
        }])
        self.observability.context_prepared(resumed_id)
        self.observability.submission_attempted(resumed_id)
        self.observability.finish(resumed_id, "succeeded")
        resumed = self.observability.injection_detail(resumed_id)
        self.assertEqual(resumed["retrieval_status"], "not_requested")
        self.assertEqual(resumed["memory_delivery_mode"], "provider_resume_opaque")
        self.assertIsNone(resumed["actual_injected_count"])

    def test_empty_and_failed_retrievals_remain_distinguishable(self):
        user, _ = self.conversation("retrieval")
        empty_id = self.observability.begin(
            "retrieval", user["id"], "codex", "explicit_blocks",
        )
        self.observability.save_retrieval(empty_id, "explicit_blocks", [{
            "classification": "long_term_memory",
            "source_type": "ob_breath",
            "source_id": None,
            "title": "OB",
            "retrieval_status": "empty",
            "selection_status": "not_selected",
        }])
        failed_id = self.observability.begin(
            "retrieval", user["id"], "codex", "explicit_blocks",
        )
        self.observability.save_retrieval(failed_id, "explicit_blocks", [{
            "classification": "long_term_memory",
            "source_type": "ob_breath",
            "source_id": None,
            "title": "OB",
            "retrieval_status": "failed",
            "selection_status": "not_selected",
            "last_error": "service unavailable",
        }])
        self.assertEqual(
            self.observability.injection_detail(empty_id)["retrieval_status"], "empty",
        )
        self.assertEqual(
            self.observability.injection_detail(failed_id)["retrieval_status"], "failed",
        )

    def test_conversation_cleanup_preserves_shared_snapshots_and_writer_ledger(self):
        first_user, _ = self.conversation("first")
        second_user, _ = self.conversation("second")
        for conversation_id, user in (("first", first_user), ("second", second_user)):
            event_id = self.observability.begin(
                conversation_id, user["id"], "codex", "explicit_blocks",
            )
            self.observability.save_retrieval(
                event_id, "explicit_blocks", [long_term_item("共享快照")],
            )
        self.historical_write_task(
            "writer-task", "first", first_user["id"], first_user["id"] + 1,
        )

        self.storage.delete_conversation("first")
        with closing(sqlite3.connect(self.path)) as db:
            snapshot_count = db.execute("SELECT COUNT(*) FROM memory_snapshots").fetchone()[0]
            first_events = db.execute(
                "SELECT COUNT(*) FROM memory_injection_events WHERE conversation_id = 'first'"
            ).fetchone()[0]
        self.assertEqual(snapshot_count, 1)
        self.assertEqual(first_events, 0)
        self.assertIsNotNone(self.storage.get_memory_write_task("writer-task"))

        self.storage.delete_conversation("second")
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_snapshots").fetchone()[0], 0)

    def test_historical_message_is_not_reconstructed_and_write_skip_uses_real_plan(self):
        user, assistant = self.conversation("history")
        with self.storage._database() as db:
            db.execute(
                "UPDATE messages SET created_at = '2000-01-01T00:00:00Z' WHERE id = ?",
                (assistant["id"],),
            )
        self.assertEqual(
            self.observability.message_memory(assistant["id"])["availability"],
            "historical_untraceable",
        )
        current = self.storage.save_message(
            "history", "lucien", "codex", "assistant", "没有观测事件", [],
        )
        self.assertEqual(
            self.observability.message_memory(current["id"])["availability"],
            "no_available_record",
        )

        route = {
            "provider_id": "codex", "profile_id": "", "model": "model-a",
            "destination_fingerprint": "must-not-be-public",
        }
        plan = {"decision": "skip", "reason": "没有跨会话价值", "memories": []}
        self.historical_write_task(
            "skip-task", "history", user["id"], assistant["id"],
            mode="autonomous", status="completed", outcome="skipped", plan=plan,
            route=route, evidence_message_ids=[user["id"], assistant["id"]],
        )
        detail = self.observability.write_detail("task:skip-task")
        self.assertEqual(detail["decision"], "skip")
        self.assertEqual(detail["reason"], "没有跨会话价值")
        self.assertEqual([item["text"] for item in detail["evidence"]], ["请回答", "回答"])
        self.assertNotIn("destination_fingerprint", detail["writer_route"])

    def test_error_redaction_removes_common_credentials(self):
        redacted = safe_error(
            "Authorization: Bearer auth-secret Cookie=cookie-secret "
            "api_key=api-secret token=token-secret"
        )
        for secret in ("auth-secret", "cookie-secret", "api-secret", "token-secret"):
            self.assertNotIn(secret, redacted)

        hidden = safe_error(
            "vendor said private conversation text at https://vendor.invalid/path?token=secret"
        )
        self.assertEqual(hidden, "Internal service error details hidden")
        self.assertNotIn("private conversation", hidden)

    def test_historical_confirmation_detail_is_read_only(self):
        self.storage.bind_conversation("confirm", "codex", "codex")
        trigger = self.storage.save_message(
            "confirm", "sienna", "codex", "user", "把这段写进 OB", [],
        )
        assistant = self.storage.save_message(
            "confirm", "lucien", "codex", "assistant", "请补充起点", [],
        )
        plan = {"decision": "needs_confirmation", "reason": "start missing", "memories": []}
        self.historical_write_task(
            "confirm-task", "confirm", trigger["id"], assistant["id"],
            status="completed", outcome="needs_confirmation", plan=plan,
            evidence_message_ids=[trigger["id"], assistant["id"]],
        )

        detail = self.observability.write_detail("task:confirm-task")
        self.assertEqual(
            [item["id"] for item in detail["evidence"]],
            [trigger["id"], assistant["id"]],
        )
        self.assertNotIn("confirmation", detail)

    def test_historical_ob_failure_is_displayed_as_uncertain_not_failed(self):
        user, assistant = self.conversation("uncertain")
        self.historical_write_task(
            "uncertain-task", "uncertain", user["id"], assistant["id"],
            status="completed", outcome="ob_failed", error="Ombre Brain tool failed",
        )
        detail = self.observability.write_detail("task:uncertain-task")
        self.assertEqual(detail["outcome"], "result_uncertain")
        self.assertNotIn("confirmation", detail)

    def test_injection_list_uses_stable_id_cursor_pagination(self):
        user, _ = self.conversation("paging")
        created = [
            self.observability.begin(
                "paging", user["id"], "codex", "explicit_blocks",
            )
            for _ in range(3)
        ]
        first = self.observability.list_injections(None, 2)
        second = self.observability.list_injections(first["next_cursor"], 2)
        self.assertEqual([item["id"] for item in first["items"]], created[::-1][:2])
        self.assertEqual([item["id"] for item in second["items"]], created[:1])
        self.assertIsNone(second["next_cursor"])


class ObservedMemory:
    def __init__(self):
        self.ob = "O" * 6_500

    async def read_now(self):
        return "NOW"

    async def read_session_context_observed(self, session_id, refresh=False):
        text = "SESSION"
        return {
            "text": text,
            "item": {
                "classification": "xinchao_context",
                "source_type": "xinchao_context_session",
                "source_id": session_id,
                "title": "心潮念 xinchao_context(session_start)",
                "retrieval_status": "succeeded",
                "selection_status": "selected",
                "original_text": text,
                "injected_text": text,
            },
            "sections": [{
                "classification": "xinchao_section",
                "source_type": "xinchao_context_section",
                "source_id": "recent_continuity",
                "title": "心潮念 section · recent_continuity",
                "retrieval_status": "succeeded",
                "selection_status": "selected",
                "original_text": "OB 近期连续性",
                "injected_text": "OB 近期连续性",
            }],
            "ombre_included": True,
        }

    async def read_now_for_turn_observed(self, session_id):
        text = "NOW"
        return {
            "text": text,
            "item": {
                "classification": "xinchao_now",
                "source_type": "xinchao_v1_now",
                "source_id": session_id,
                "title": "心潮念 /v1/now",
                "retrieval_status": "succeeded",
                "selection_status": "selected",
                "original_text": text,
                "injected_text": text,
            },
        }

    async def read_home_observed(self):
        return {"text": "HOME", "items": [long_term_item("HOME", source_type="home_file")]}

    async def read_ob_observed(self):
        return {"text": self.ob[:6_000], "items": [long_term_item(self.ob)]}

    async def record(self, _event):
        return {
            "revision": 42,
            "consciousness": "awake",
            "duplicate": False,
            "interaction": {
                "type": "companionship",
                "applied": True,
                "reasonCode": "applied",
                "affectedDrives": ["closeness"],
            },
            "settledHours": 0.25,
        }


class ObservedExecutor:
    def __init__(self):
        self.fail = False
        self.jobs = []

    async def available_providers(self):
        return {"claude_code_cli", "anthropic_compatible"}

    async def execute(self, job):
        self.jobs.append(job)
        job["_context_prepared_observer"]()
        job["_submission_observer"]()
        if self.fail:
            raise ProviderError("provider failed after request")
        return {
            "text": "provider reply",
            "thread_id": "thread-1",
            "route": {
                "provider_id": job["provider_id"],
                "profile_id": "profile-a",
                "model": "model-a",
            },
        }

    async def notify_reply(self, _message_id):
        return None


class MemoryObservationReplyTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        root = Path(self.temporary_directory.name)
        self.storage = ChatStorage(root / "relay.db")
        self.observability = MemoryObservability(self.storage)
        self.executor = ObservedExecutor()

        async def codex_reply(_conversation_id, _message_id, external, _attachments):
            external["_context_prepared_observer"]([{
                "classification": "context_capsule",
                "source_type": "sqlite_context_capsule",
                "source_id": None,
                "title": "capsule",
                "retrieval_status": "succeeded",
                "selection_status": "selected",
                "original_text": "capsule text",
                "injected_text": "capsule text",
            }])
            external["_submission_observer"]()
            return {"text": "codex reply", "route": {"provider_id": "codex", "model": "gpt"}}

        self.coordinator = ReplyCoordinator(
            self.storage,
            AttachmentStore(root / "uploads", 1024),
            EventHub(heartbeat_seconds=60),
            ObservedMemory(),
            self.executor,
            codex_reply,
            memory_observability=self.observability,
            legacy_memory=True,
        )

    def tearDown(self):
        self.temporary_directory.cleanup()

    async def send(self, conversation_id: str, provider_id: str = "codex"):
        await self.coordinator.submit(
            conversation_id, "sienna", "codex", provider_id, "你好", [],
        )
        await self.coordinator.wait_idle(conversation_id)

    async def test_native_default_does_not_inject_legacy_external_context(self):
        self.coordinator.legacy_memory = False
        await self.send("native")
        event = self.storage.list_memory_injections(None, 10)[0]
        detail = self.observability.injection_detail(event["id"])
        self.assertEqual(detail["memory_delivery_mode"], "native_local")
        self.assertFalse(any(i["classification"].startswith("xinchao") for i in detail["items"]))
        self.assertIsNone(detail["xinchao_settlement"])

    async def test_reply_records_xinchao_context_route_and_successful_return(self):
        await self.send("main")
        event = self.storage.list_memory_injections(None, 10)[0]
        detail = self.observability.injection_detail(event["id"])
        self.assertEqual(detail["provider_status"], "succeeded")
        self.assertEqual(detail["request_status"], "attempted")
        self.assertEqual(detail["memory_delivery_mode"], "xinchao_native")
        self.assertEqual(detail["retrieval_status"], "not_requested")
        self.assertEqual(detail["prepared_memory_count"], 0)
        self.assertIsNone(detail["actual_injected_count"])
        self.assertEqual(detail["model"], "gpt")
        self.assertIsNotNone(detail["assistant_message_id"])
        self.assertEqual(len([i for i in detail["items"] if i["classification"] == "long_term_memory"]), 0)
        self.assertEqual(len([i for i in detail["items"] if i["classification"] == "xinchao_context"]), 1)
        self.assertEqual(len([i for i in detail["items"] if i["classification"] == "xinchao_now"]), 1)
        self.assertEqual(len([i for i in detail["items"] if i["classification"] == "xinchao_section"]), 1)
        self.assertEqual(len([i for i in detail["items"] if i["classification"] == "context_capsule"]), 1)
        continuity = next(i for i in detail["items"] if i["classification"] == "xinchao_section")
        self.assertEqual(continuity["source_id"], "recent_continuity")
        self.assertEqual(continuity["injection_status"], "provider_returned")
        self.assertEqual(detail["xinchao_settlement"]["revision"], 42)
        self.assertEqual(detail["xinchao_settlement"]["interaction"]["type"], "companionship")
        self.assertIsNotNone(detail["xinchao_settled_at"])
        for item in detail["items"]:
            if item["classification"] in {"xinchao_context", "xinchao_now", "context_capsule"}:
                self.assertEqual(item["injection_status"], "provider_returned")

    async def test_failed_provider_keeps_submission_attempt_and_unknown_delivery(self):
        self.executor.fail = True
        await self.send("failed", "anthropic_compatible")
        event = self.storage.list_memory_injections(None, 10)[0]
        detail = self.observability.injection_detail(event["id"])
        self.assertEqual(detail["provider_status"], "failed")
        self.assertEqual(detail["request_status"], "attempted")
        self.assertIsNone(detail["actual_injected_count"])
        self.assertIsNotNone(detail["assistant_message_id"])

    async def test_claude_resume_reuses_session_context_and_sends_fresh_now(self):
        await self.send("claude", "claude_code_cli")
        await self.send("claude", "claude_code_cli")
        events = self.storage.list_memory_injections(None, 10)
        self.assertEqual(len(events), 2)
        latest = self.observability.injection_detail(events[0]["id"])
        first = self.observability.injection_detail(events[1]["id"])
        self.assertEqual(first["memory_delivery_mode"], "xinchao_native")
        self.assertIsNone(first["actual_injected_count"])
        self.assertEqual(latest["memory_delivery_mode"], "xinchao_native")
        self.assertIsNone(latest["delivery_note"])
        self.assertEqual(latest["retrieval_status"], "not_requested")
        self.assertIsNone(latest["actual_injected_count"])

        first_session = next(
            item for item in first["items"]
            if item["classification"] == "xinchao_context"
        )
        latest_session = next(
            item for item in latest["items"]
            if item["classification"] == "xinchao_context"
        )
        latest_now = next(
            item for item in latest["items"]
            if item["classification"] == "xinchao_now"
        )
        self.assertEqual(first_session["selection_status"], "selected")
        self.assertEqual(first_session["injection_status"], "provider_returned")
        self.assertEqual(latest_session["selection_status"], "not_selected")
        self.assertEqual(latest_session["injection_status"], "not_selected")
        self.assertEqual(latest_now["selection_status"], "selected")
        self.assertEqual(latest_now["injection_status"], "provider_returned")
        self.assertNotEqual(first["assistant_message_id"], latest["assistant_message_id"])

    async def test_cancelled_request_keeps_attempted_but_delivery_unconfirmed(self):
        started = asyncio.Event()
        release = asyncio.Event()

        async def blocked(_conversation_id, _message_id, external, _attachments):
            external["_context_prepared_observer"]([])
            external["_submission_observer"]()
            started.set()
            await release.wait()
            return {"text": "late", "route": {"provider_id": "codex"}}

        self.coordinator.codex_reply = blocked
        await self.coordinator.submit(
            "cancelled", "sienna", "codex", "codex", "停下", [],
        )
        await started.wait()
        task = self.coordinator._pending["cancelled"]
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        event = self.storage.list_memory_injections(None, 10)[0]
        detail = self.observability.injection_detail(event["id"])
        self.assertEqual(detail["provider_status"], "cancelled")
        self.assertEqual(detail["request_status"], "attempted")
        self.assertIsNone(detail["actual_injected_count"])
        selected = next(item for item in detail["items"] if item["selection_status"] == "selected")
        self.assertEqual(
            selected["injection_status"],
            "submission_attempted_delivery_unconfirmed",
        )

    async def test_provider_switch_keeps_each_event_with_its_own_reply_and_route(self):
        await self.send("switch", "codex")
        await self.coordinator.switch_provider("switch", "anthropic_compatible")
        await self.send("switch", "anthropic_compatible")
        events = self.storage.list_memory_injections(None, 10)
        self.assertEqual(
            [event["provider_id"] for event in events],
            ["anthropic_compatible", "codex"],
        )
        self.assertEqual(len({event["assistant_message_id"] for event in events}), 2)

    async def test_observation_failure_does_not_break_chat(self):
        def fail(*_args, **_kwargs):
            raise sqlite3.OperationalError("observation unavailable")

        self.storage.begin_memory_injection = fail
        await self.send("best-effort")
        self.assertEqual(
            [row["text"] for row in self.storage.history("best-effort", 0, 10)],
            ["你好", "codex reply"],
        )


class MemoryServiceSnapshotTest(unittest.IsolatedAsyncioTestCase):
    async def test_ob_breath_contract_returns_full_and_actual_6000_character_versions(self):
        original = "B" * 6_500

        async def request(*_args, **_kwargs):
            return {"result": {"content": [{"type": "text", "text": original}]}}

        service = MemoryService("http://test", "token", [], request=request)
        observed = await service.read_ob_observed()

        self.assertEqual(observed["text"], original[:6_000])
        self.assertEqual(observed["items"][0]["original_text"], original)
        self.assertEqual(observed["items"][0]["injected_text"], original[:6_000])
        self.assertTrue(observed["items"][0]["was_truncated"])
        self.assertIsNone(observed["items"][0]["source_id"])


if __name__ == "__main__":
    unittest.main()
