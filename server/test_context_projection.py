import asyncio
import json
import unittest
from unittest.mock import patch

from server.context_projection import SummaryProblem, estimate_text_tokens, project_context, summary_segment, summary_state, valid_summary_segments, capsule_as_text


def message(
    message_id: int,
    role: str,
    text: str,
    *,
    conversation_id: str = "main",
    attachments: str = "[]",
) -> dict[str, object]:
    return {
        "id": message_id,
        "conversation_id": conversation_id,
        "sender_id": "sienna" if role == "user" else "lucien",
        "agent_id": "codex",
        "role": role,
        "text": text,
        "attachments": attachments,
        "created_at": f"2026-09-30T00:00:{message_id:02d}Z",
    }


def history(count: int = 25, chars: int = 2_000) -> list[dict[str, object]]:
    return [
        message(index, "user" if index % 2 else "assistant", "界" * chars)
        for index in range(1, count + 1)
    ]


def capsule(source_id: int, text: str = "keep this") -> dict[str, object]:
    return {
        "items": [
            {
                "kind": "active",
                "text": text,
                "source_message_ids": [source_id],
            }
        ],
        "bridge": "continue",
    }


def state(covered_id: int, *, rotations: int = 0) -> dict[str, object]:
    return {
        "version": 1,
        "capsule": capsule(1),
        "covered_through_message_id": covered_id,
        "rotations_since_rebuild": rotations,
        "updated_at": "2026-09-30T10:00:00Z",
    }


def candidate(source_id: int, *, text: str = "needed state") -> str:
    return json.dumps(capsule(source_id, text), ensure_ascii=False)


class SummaryRuleSettingsTest(unittest.TestCase):
    def test_old_default_rules_migrate_without_overwriting_custom_rules(self):
        from server.summary_settings import (
            DEFAULT_SUMMARY_RULES, _PREVIOUS_SUMMARY_RULES, _ROLLING_SUMMARY_RULES,
            normalize_summary_settings,
        )

        for old in (_PREVIOUS_SUMMARY_RULES, _ROLLING_SUMMARY_RULES):
            settings = normalize_summary_settings({"base_rules": old, "recent_tokens": 8000})
            self.assertEqual(settings["base_rules"], DEFAULT_SUMMARY_RULES)
            self.assertEqual(settings["recent_tokens"], 8000)
        custom = _PREVIOUS_SUMMARY_RULES + "自定义要求"
        self.assertEqual(normalize_summary_settings({"base_rules": custom})["base_rules"], custom)


class ContextProjectionTest(unittest.IsolatedAsyncioTestCase):
    def test_background_context_reuses_saved_capsule_and_bounds_recent_raw(self):
        from server.context_projection import background_context

        messages = history(20, chars=700)
        for saved in (None, state(2)):
            result = background_context(messages, saved, settings={"recent_tokens": 1000})
            self.assertEqual([row["id"] for row in result.tail], [19, 20])
            self.assertEqual(result.capsule, saved["capsule"] if saved else None)
            self.assertIsNone(result.state_to_persist)
            self.assertIn("未加载", result.summary_detail)

    async def test_progress_matches_projection_and_excludes_covered_history(self):
        from server.context_projection import summary_working_tokens
        rows = [message(1, "user", "旧原话"), message(2, "assistant", "旧回复"),
                message(3, "user", "新消息"), message(4, "assistant", "新回复")]
        previous = state(2)
        previous.update(version=2, capsule={"text": "已有摘要"})
        async def summarize(_request):
            self.fail("short history must not call the summary model")
        result = await project_context(rows, previous, summarize)
        self.assertEqual([row["id"] for row in result.tail], [3, 4])
        self.assertEqual(summary_working_tokens(result.tail),
                         3 + 8 + 3 + 8)
        self.assertEqual(summary_working_tokens([]), 0)

    async def test_estimator_and_plain_projection_keep_only_uncovered_raw_messages(self):
        self.assertEqual(estimate_text_tokens("abcd你"), 2)
        messages = history(3, 100)
        messages[-1]["attachments"] = '[{"name":"note.txt"}]'
        async def summarize(_request):
            self.fail("legacy migration must not call the model")
        result = await project_context(messages, state(2), summarize)
        self.assertEqual(result.capsule, state(2)["capsule"])
        self.assertEqual([row["id"] for row in result.tail], [3])
        self.assertEqual(result.tail[-1]["attachments"], '[{"name":"note.txt"}]')
        self.assertEqual(result.state_to_persist["version"], 3)
        self.assertEqual(result.state_to_persist["segments"][0]["capsule"], state(2)["capsule"])

    async def test_incremental_rotation_replaces_state_at_a_user_bounded_tail(self):
        messages = history()
        previous = state(2, rotations=1)
        requests = []
        async def summarize(request):
            requests.append(request)
            return candidate(request.messages[0]["id"])
        result = await project_context(messages, previous, summarize)
        self.assertEqual(result.mode, "incremental")
        self.assertGreater(len(requests), 1)
        self.assertTrue(all(request.previous_capsule is None and not request.rebuild for request in requests))
        self.assertEqual([row["id"] for request in requests for row in request.messages], list(range(3, result.tail[0]["id"])))
        self.assertEqual(result.state_to_persist["segments"][0]["capsule"], previous["capsule"])
        self.assertEqual(result.state_to_persist["covered_through_message_id"], result.tail[0]["id"] - 1)
        self.assertEqual(result.tail[0]["role"], "user")

    async def test_invalid_stored_state_degrades_to_raw_history(self):
        messages = [message(1, "user", "old"), message(2, "user", "current")]
        stale = state(1)
        stale["version"] = 2
        called = False

        async def summarize(_request):
            nonlocal called
            called = True
            return ""

        result = await project_context(messages, stale, summarize)

        self.assertEqual(result.mode, "plain")
        self.assertIsNone(result.capsule)
        self.assertEqual([row["id"] for row in result.tail], [1, 2])
        self.assertFalse(called)

    async def test_unhashable_kind_in_stored_state_degrades_to_raw_history(self):
        messages = [message(1, "user", "old"), message(2, "user", "current")]
        malformed = state(1)
        malformed["capsule"]["items"][0]["kind"] = []

        async def summarize(_request):
            self.fail("malformed state below the trigger must not call the summarizer")

        result = await project_context(messages, malformed, summarize)

        self.assertEqual(result.mode, "plain")
        self.assertIsNone(result.capsule)
        self.assertEqual([row["id"] for row in result.tail], [1, 2])

    async def test_stored_state_cannot_cover_the_current_user_message(self):
        messages = [
            message(1, "user", "old"),
            message(2, "assistant", "reply"),
            message(3, "user", "current"),
        ]
        invalid_coverage = state(3)

        async def summarize(_request):
            self.fail("small raw history must not call the summarizer")

        result = await project_context(messages, invalid_coverage, summarize)

        self.assertEqual(result.mode, "plain")
        self.assertIsNone(result.capsule)
        self.assertEqual([row["id"] for row in result.tail], [1, 2, 3])
        self.assertEqual([row["id"] for row in result.tail].count(3), 1)

    async def test_candidate_validation_rejects_the_entire_rotation(self):
        messages = [message(1, "user", "foreign", conversation_id="other"), *[
            message(index, "user" if index % 2 else "assistant", "界" * 2_000)
            for index in range(2, 26)
        ]]
        valid_user_id = 3
        assistant_id = 2

        invalid_candidates = {
            "duplicate source": {
                "items": [{"kind": "active", "text": "x", "source_message_ids": [valid_user_id, valid_user_id]}],
                "bridge": "",
            },
            "foreign source": capsule(1),
            "missing source": capsule(999_999),
            "assistant only": capsule(assistant_id),
            "post coverage": capsule(messages[-1]["id"]),
            "bad kind": {
                "items": [{"kind": "memory", "text": "x", "source_message_ids": [valid_user_id]}],
                "bridge": "",
            },
            "empty text": {
                "items": [{"kind": "active", "text": "", "source_message_ids": [valid_user_id]}],
                "bridge": "",
            },
            "empty sources": {
                "items": [{"kind": "active", "text": "x", "source_message_ids": []}],
                "bridge": "",
            },
        }

        for label, output in invalid_candidates.items():
            with self.subTest(label=label):
                async def summarize(_request, value=output):
                    return json.dumps(value, ensure_ascii=False)

                with self.assertLogs("server.context_projection", level="WARNING"):
                    result = await project_context(messages, None, summarize)
                self.assertEqual(result.mode, "fallback")
                self.assertIsNone(result.capsule)
                self.assertIsNone(result.state_to_persist)

    async def test_capsule_uses_user_originated_sender_not_user_role(self):
        cabin_messages = history()
        cabin_messages[0]["sender_id"] = "xinchao-bridge-cabin"

        async def summarize_cabin(_request):
            return candidate(1)

        cabin_result = await project_context(cabin_messages, None, summarize_cabin, settings={"chunk_tokens": 100_000})
        self.assertEqual(cabin_result.capsule, capsule(1, "needed state"))

        self_messages = history()
        self_messages[0]["sender_id"] = "xinchao-bridge-self-signal"

        async def summarize_self(_request):
            return candidate(1)

        with self.assertLogs("server.context_projection", level="WARNING"):
            self_result = await project_context(self_messages, None, summarize_self)
        self.assertEqual(self_result.mode, "fallback")
        self.assertIsNone(self_result.capsule)

    async def test_old_rotation_counter_does_not_rebuild_covered_history(self):
        messages = history()
        previous = state(2, rotations=99)
        requests = []
        async def summarize(request):
            requests.append(request)
            return "新增摘要"
        result = await project_context(messages, previous, summarize)
        self.assertTrue(requests)
        self.assertTrue(all(not request.rebuild and request.messages[0]["id"] > 2 for request in requests))
        self.assertEqual(result.state_to_persist["segments"][0]["capsule"], previous["capsule"])

    async def test_partial_failure_checkpoints_and_resumes_below_trigger(self):
        messages = history(count=19, chars=2000)
        committed = []
        calls = []
        async def summarize(request):
            calls.append(request)
            if len(calls) == 2:
                raise TimeoutError("late")
            return "已整理第一段"
        settings = {"recent_tokens": 1000, "chunk_tokens": 14000}
        result = await project_context(messages, None, summarize, settings=settings, checkpoint=committed.append)
        self.assertEqual(result.summary_status, "model_failed")
        self.assertEqual(len(committed), 1)
        self.assertEqual(result.state_to_persist, committed[0])
        covered = committed[0]["covered_through_message_id"]
        self.assertIn("pending_through_message_id", committed[0])
        resumed = []
        async def retry(request):
            resumed.extend(row["id"] for row in request.messages)
            return "继续整理"
        result = await project_context(messages, committed[0], retry, settings={**settings, "trigger_tokens": 200000})
        self.assertEqual(resumed, list(range(covered + 1, messages[-1]["id"])))
        self.assertEqual(result.state_to_persist["segments"][0], committed[0]["segments"][0])
        self.assertNotIn("pending_through_message_id", result.state_to_persist)

    async def test_checkpoint_failure_preserves_saved_prefix(self):
        messages = history()
        committed = []
        def checkpoint(state):
            if committed:
                raise SummaryProblem("save_failed", "保存失败")
            committed.append(state)
        async def summarize(request):
            return "摘要"
        result = await project_context(messages, None, summarize, checkpoint=checkpoint)
        self.assertEqual(result.summary_status, "save_failed")
        self.assertEqual(result.state_to_persist, committed[0])
        self.assertEqual(result.capsule, {"text": "摘要"})
        self.assertTrue(all(row["id"] > committed[0]["covered_through_message_id"] for row in result.tail))

    async def test_late_reply_keeps_linked_turns_together_at_both_boundaries(self):
        from server.codex_chat import plan_summary_chunks
        from server.summary_settings import normalize_summary_settings

        messages = history(count=9, chars=2_000)
        messages[7]["reply_to_message_id"] = 5
        requests = []

        async def summarize(request):
            requests.append(request)
            return "summary"

        result = await project_context(messages, None, summarize, force=True, settings={"recent_tokens": 5000})
        self.assertEqual([row["id"] for row in requests[0].messages], [1, 2, 3, 4])
        self.assertEqual([row["id"] for row in result.tail], [5, 6, 7, 8, 9])
        chunks = list(plan_summary_chunks(messages, normalize_summary_settings({"chunk_tokens": 20000})))
        self.assertEqual([[row["id"] for row in chunk] for chunk in chunks], [[1, 2, 3, 4], [5, 6, 7, 8, 9]])

    async def test_legacy_model_output_must_have_content_and_fit_the_output_budget(self):
        messages = history()
        cases = {"empty": {"items": [], "bridge": " "}, "over budget": capsule(1, "界" * 2001)}
        for label, payload in cases.items():
            with self.subTest(label=label):
                async def summarize(_request):
                    return json.dumps(payload, ensure_ascii=False)

                result = await project_context(messages, None, summarize, settings={"target_tokens": 500, "output_safety_tokens": 1000})
                self.assertEqual(result.summary_status, "validation_failed")
                self.assertTrue(result.history_notice)
                self.assertIsNone(result.state_to_persist)

    async def test_summary_failures_fall_back_without_persisting(self):
        messages = history()
        valid_source = 1
        outcomes = [
            "",
            '{"items":',
            candidate(valid_source, text="界" * 12_001),
            TimeoutError("late"),
        ]

        for output in outcomes:
            with self.subTest(output=type(output).__name__):
                async def summarize(_request, value=output):
                    if isinstance(value, Exception):
                        raise value
                    return value

                with self.assertLogs("server.context_projection", level="WARNING"):
                    result = await project_context(messages, None, summarize)
                tail_tokens = sum(estimate_text_tokens(str(row["text"])) + 8 for row in result.tail)
                self.assertEqual(result.mode, "fallback")
                self.assertIsNone(result.state_to_persist)
                self.assertLessEqual(tail_tokens, 25_000)
                self.assertTrue(result.history_notice)
                self.assertEqual([row["id"] for row in result.tail].count(messages[-1]["id"]), 1)

    async def test_stalled_summary_times_out_to_fallback(self):
        messages = history()

        async def never_finishes(_request):
            await asyncio.Event().wait()

        with (
            patch("server.context_projection._SUMMARY_TIMEOUT_SECONDS", 0.01, create=True),
            self.assertLogs("server.context_projection", level="WARNING"),
        ):
            result = await asyncio.wait_for(
                project_context(messages, None, never_finishes),
                timeout=0.2,
            )

        self.assertEqual(result.mode, "fallback")
        self.assertIsNone(result.state_to_persist)
        self.assertEqual(result.tail[-1]["id"], messages[-1]["id"])

    async def test_existing_capsule_fallback_never_reintroduces_covered_raw_messages(self):
        messages = history()
        previous = state(4)

        async def summarize(_request):
            raise TimeoutError("late")

        with self.assertLogs("server.context_projection", level="WARNING"):
            result = await project_context(messages, previous, summarize)

        self.assertEqual(result.mode, "fallback")
        self.assertEqual(result.capsule, previous["capsule"])
        self.assertTrue(all(row["id"] > 4 for row in result.tail))
        self.assertEqual(result.tail[-1]["id"], messages[-1]["id"])
        self.assertEqual([row["id"] for row in result.tail].count(messages[-1]["id"]), 1)
        self.assertEqual(result.state_to_persist["segments"][0]["capsule"], previous["capsule"])

    async def test_oversized_current_message_fails_explicitly_without_model_call(self):
        async def summarize(_request):
            self.fail("oversized current turn cannot be summarized")
        with self.assertRaisesRegex(SummaryProblem, "最新完整对话轮次"):
            await project_context([message(1, "user", "界" * 45000)], None, summarize)

    async def test_manual_rotation_below_automatic_trigger_preserves_recent_raw(self):
        messages = history(count=11, chars=2000)
        self.assertLess(sum(estimate_text_tokens(str(row["text"])) + 8 for row in messages), 40000)

        async def summarize(request):
            return candidate(next(row["id"] for row in request.messages if row["role"] == "user"))

        ordinary = await project_context(messages, None, summarize)
        forced = await project_context(messages, None, summarize, force=True)
        self.assertEqual(ordinary.mode, "plain")
        self.assertEqual(forced.mode, "incremental")
        self.assertIsNotNone(forced.state_to_persist)
        self.assertEqual(forced.tail[-1]["id"], messages[-1]["id"])

    async def test_failed_incremental_reports_omitted_history(self):
        messages = history(count=31, chars=2000)
        previous = state(2)
        async def fail(_request):
            raise TimeoutError("summary unavailable")
        result = await project_context(messages, previous, fail)
        self.assertEqual(result.mode, "fallback")
        self.assertEqual(result.capsule, previous["capsule"])
        self.assertTrue(result.history_notice)
        self.assertEqual(result.tail[-1]["id"], 31)
        self.assertLessEqual(sum(estimate_text_tokens(row["text"]) + 8 for row in result.tail), 25000)

    async def test_manual_revision_is_retained_through_incremental_and_migration(self):
        previous = state(2, rotations=3)
        edited = capsule(1, "人工修订")
        previous["manual_revision"] = edited
        previous["manually_edited"] = True
        async def summarize(request):
            self.assertIsNone(request.previous_capsule)
            return "新自动摘要"
        result = await project_context(history(), previous, summarize)
        self.assertEqual(result.state_to_persist["segments"][0]["manual_revision"], edited)
        self.assertTrue(result.state_to_persist["manually_edited"])

    async def test_invalid_manual_revision_is_not_trusted(self):
        messages = history(count=3, chars=100)
        previous = state(1)
        previous["manual_revision"] = capsule(987654, "foreign source")

        async def summarize(_request):
            self.fail("short history should not need compression")

        result = await project_context(messages, previous, summarize)
        self.assertIsNone(result.capsule)
        self.assertEqual(result.mode, "plain")


    async def test_free_text_allows_more_than_twelve_points_and_both_speaker_citations(self):
        messages = history(count=25, chars=2000)
        narrative = "\n".join(
            f"双方讨论的第{index}个重要细节【消息#1】【消息#2】"
            for index in range(1, 21)
        )
        async def summarize(request):
            self.assertEqual(request.target_tokens, 4_000)
            return narrative

        result = await project_context(
            messages, None, summarize,
            settings={"target_tokens": 4_000, "trigger_tokens": 40_000, "chunk_tokens": 100_000},
        )
        self.assertEqual(result.mode, "incremental")
        self.assertEqual(result.state_to_persist["version"], 3)
        self.assertEqual(result.capsule, {"text": narrative})
        self.assertEqual(len(result.capsule["text"].splitlines()), 20)

    async def test_auto_compression_off_keeps_raw_but_manual_force_still_works(self):
        messages = history(count=25, chars=2000)
        seen = []

        async def summarize(request):
            seen.append(request)
            return "保留重要原话"

        setting = {"enabled": False, "recent_tokens": 8_000, "trigger_tokens": 40_000, "chunk_tokens": 100_000}
        ordinary = await project_context(messages, None, summarize, settings=setting)
        self.assertEqual(ordinary.summary_status, "disabled")
        self.assertTrue(ordinary.history_notice)
        self.assertFalse(seen)
        forced = await project_context(messages, None, summarize, force=True, settings=setting)
        self.assertEqual(forced.mode, "incremental")
        self.assertEqual(forced.capsule["text"], "保留重要原话")

    async def test_free_text_append_preserves_old_text_and_manual_revision(self):
        previous = state(2, rotations=4)
        previous.update(version=2, capsule={"text": "已有摘要【消息#1】"}, manual_revision={"text": "人工修订"}, manually_edited=True)
        async def summarize(request):
            return f"新增接续【消息#{request.messages[0]['id']}】"
        result = await project_context(history(), previous, summarize)
        self.assertTrue(result.capsule["text"].startswith("已有摘要【消息#1】\n\n新增接续【消息#3】"))
        self.assertEqual(result.state_to_persist["segments"][0]["manual_revision"], previous["manual_revision"])

    async def test_capacity_reclaims_oldest_segments_only(self):
        messages = history(9, 100)
        segments = [summary_segment(i, i+1, {"text": "界" * 3000}) for i in (1,3,5)]
        previous = summary_state(segments)
        calls = []
        async def summarize(request):
            calls.append(request)
            self.assertTrue(request.compacting)
            self.assertEqual(request.messages, [])
            return "旧片段合并"
        result = await project_context(messages, previous, summarize, settings={"capacity_tokens": 7000})
        self.assertEqual(len(calls), 1)
        self.assertEqual(result.state_to_persist["segments"][-1], segments[-1])
        self.assertEqual(result.state_to_persist["segments"][0]["end_message_id"], 4)
        self.assertEqual(result.state_to_persist["covered_through_message_id"], 6)

    async def test_soft_target_accepts_long_valid_fragment(self):
        async def summarize(request):
            return "界" * 5000
        result = await project_context(history(11, 2000), None, summarize, force=True,
                                       settings={"target_tokens": 1000, "chunk_tokens": 50000})
        self.assertEqual(result.summary_status, "generated")
        self.assertEqual(result.state_to_persist["segments"][0]["estimated_tokens"], 5000)

    async def test_failed_compaction_keeps_new_and_old_fragments(self):
        messages = history(15, 2000)
        previous = summary_state([summary_segment(1, 2, {"text": "旧" * 3000})])
        saved = []
        async def summarize(request):
            if request.compacting:
                raise TimeoutError("late")
            return "新" * 4000
        result = await project_context(messages, previous, summarize, force=True,
                                       settings={"capacity_tokens": 5000}, checkpoint=saved.append)
        self.assertEqual(result.summary_status, "model_failed")
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["segments"][0], previous["segments"][0])
        self.assertEqual(saved[0]["segments"][1]["estimated_tokens"], 4000)
        self.assertTrue(result.history_notice)

    async def test_compaction_does_not_repeat_same_prefix_within_one_turn(self):
        segments = [summary_segment(1, 2, {"text": "旧" * 6000})]
        previous = summary_state(segments)
        calls = []
        async def summarize(request):
            calls.append(request)
            return "略" * 5999
        result = await project_context(history(3,100), previous, summarize, settings={"capacity_tokens": 1000})
        self.assertEqual(len(calls), 1)
        self.assertEqual(result.summary_status, "validation_failed")
        self.assertEqual(result.state_to_persist["segments"][0]["estimated_tokens"], 5999)
        self.assertTrue(result.history_notice)

    async def test_incident_capacity_converges_by_expanding_prefix(self):
        sizes = [3117, 724, 3365, 3549, 2077, 4791, 4336, 2871, 4194]
        segments = [summary_segment(i * 2 + 1, i * 2 + 2, {"text": "界" * size})
                    for i, size in enumerate(sizes)]
        saved, calls = [], []
        async def summarize(request):
            calls.append(request)
            if len(calls) == 1:
                self.assertEqual(request.proposed_covered_through_message_id, 6)
                self.assertEqual(request.capacity_budget, 3176)
                self.assertLessEqual(request.target_tokens, request.capacity_budget)
                return "略" * 4000  # Shorter, valid, but not enough capacity.
            self.assertGreater(request.proposed_covered_through_message_id, 6)
            self.assertEqual(capsule_as_text(request.previous_capsule).count("略"), 0)
            self.assertEqual(saved[-1]["segments"][0]["estimated_tokens"], 4000)
            return "接续" * 1500
        result = await project_context(history(19, 100), summary_state(segments), summarize,
                                       checkpoint=saved.append)
        self.assertEqual(len(calls), 2)
        self.assertEqual(result.summary_status, "generated")
        self.assertLessEqual(estimate_text_tokens(capsule_as_text(result.capsule)), 25000)
        self.assertEqual([e["outcome"] for e in result.compaction_events], ["partial", "converged"])
        self.assertEqual(result.compaction_events[0]["before_tokens"], 29032)
        self.assertEqual(result.loaded_summary_range, (1, 18))
        self.assertEqual(saved[-1]["segments"][-1], segments[-1])

    async def test_nonshrinking_results_expand_but_have_bounded_cost(self):
        segments = [summary_segment(i, i+1, {"text": "旧" * 4000}) for i in (1, 3, 5, 7, 9)]
        calls = []
        async def summarize(request):
            calls.append(request)
            return capsule_as_text(request.previous_capsule)
        result = await project_context(history(11, 100), summary_state(segments), summarize,
                                       settings={"capacity_tokens": 16000})
        self.assertEqual(len(calls), 3)
        ends = [r.proposed_covered_through_message_id for r in calls]
        self.assertEqual(ends, sorted(set(ends)))
        self.assertEqual(result.summary_status, "validation_failed")
        self.assertEqual(len(result.compaction_events), 3)
        self.assertTrue(result.history_notice)
        self.assertEqual(result.covered_through_message_id, 10)

    async def test_failed_rescue_keeps_checkpoint_and_manual_corrections(self):
        segments = [summary_segment(i, i+1, {"text": "旧" * 4000}) for i in (1, 3, 5)]
        segments[0]["manual_revision"] = {"text": "人工纠正"}
        saved, calls = [], []
        async def summarize(request):
            calls.append(request)
            if len(calls) == 1:
                return "略" * 7000
            raise TimeoutError()
        result = await project_context(history(7, 100), summary_state(segments), summarize,
                                       settings={"capacity_tokens": 10000}, checkpoint=saved.append)
        self.assertEqual(len(calls), 2)
        self.assertEqual(result.summary_status, "model_failed")
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["segments"][0]["estimated_tokens"], 7000)
        self.assertEqual(saved[0]["segments"][0]["manual_revision"], {"text": "人工纠正"})
        self.assertEqual(result.loaded_summary_range, (5, 6))

    async def test_consecutive_user_messages_stay_with_the_reply(self):
        messages = history(count=7, chars=2_000)
        messages[3]["role"] = "user"
        messages[3]["sender_id"] = "sienna"
        messages[4]["role"] = "assistant"
        messages[4]["sender_id"] = "lucien"
        messages[5]["role"] = "user"
        messages[5]["sender_id"] = "sienna"
        requests = []

        async def summarize(request):
            requests.append(request)
            return "summary"

        result = await project_context(messages, None, summarize, force=True,
                                       settings={"recent_tokens": 7_000})
        self.assertEqual([row["id"] for row in requests[0].messages], [1, 2])
        self.assertEqual([row["id"] for row in result.tail], [3, 4, 5, 6, 7])

    async def test_late_reply_to_covered_message_cannot_create_a_new_split(self):
        messages = history(9, 1000)
        previous = state(2)
        previous.update(version=2, capsule={"text": "已有摘要"})
        messages[-2]["reply_to_message_id"] = 1
        async def summarize(_request):
            self.fail("linked history cannot be cut at a new unsafe boundary")
        result = await project_context(messages, previous, summarize, force=True)
        self.assertEqual(result.capsule, previous["capsule"])
        self.assertEqual(result.tail, messages[2:])

    async def test_unsafe_old_boundary_reprocesses_only_affected_raw_history(self):
        messages = history()
        previous = summary_state([summary_segment(1, 2, {"text": "第一段"}),
                                  summary_segment(3, 5, {"text": "旧的切断轮次"})])
        calls = []
        async def summarize(request):
            calls.extend(row["id"] for row in request.messages)
            return "修复后的摘要"
        result = await project_context(messages, previous, summarize)
        self.assertEqual(calls[0], 3)
        self.assertEqual(result.state_to_persist["segments"][0], previous["segments"][0])

    async def test_invalid_inline_source_id_rejects_free_text_summary(self):
        messages = history(count=25, chars=2000)

        async def summarize(_request):
            return "错误引用【消息#999999】"

        with self.assertLogs("server.context_projection", level="WARNING"):
            result = await project_context(messages, None, summarize)
        self.assertEqual(result.mode, "fallback")
        self.assertIsNone(result.state_to_persist)


if __name__ == "__main__":
    unittest.main()
