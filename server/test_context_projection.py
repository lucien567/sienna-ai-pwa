import asyncio
import json
import unittest
from unittest.mock import patch

from server.context_projection import SummaryProblem, estimate_text_tokens, project_context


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
        self.assertEqual(summary_working_tokens(result.tail, result.capsule),
                         3 + 8 + 3 + 8 + estimate_text_tokens('{"text":"已有摘要"}'))
        self.assertEqual(summary_working_tokens([], None), 0)

    async def test_estimator_and_plain_projection_keep_only_uncovered_raw_messages(self):
        self.assertEqual(estimate_text_tokens("abcd你"), 2)
        messages = [
            message(1, "user", "old"),
            message(2, "assistant", "reply"),
            message(3, "user", "current", attachments='[{"name":"note.txt"}]'),
        ]
        calls = 0

        async def summarize(_request):
            nonlocal calls
            calls += 1
            return ""

        result = await project_context(messages, state(1), summarize)

        self.assertEqual(result.mode, "plain")
        self.assertEqual(result.capsule, state(1)["capsule"])
        self.assertEqual([row["id"] for row in result.tail], [2, 3])
        self.assertEqual(result.tail[-1]["attachments"], '[{"name":"note.txt"}]')
        self.assertIsNone(result.state_to_persist)
        self.assertEqual(calls, 0)

    async def test_incremental_rotation_replaces_state_at_a_user_bounded_tail(self):
        messages = history()
        previous = state(2, rotations=1)
        requests = []

        async def summarize(request):
            requests.append(request)
            source_id = next(row["id"] for row in request.messages if row["role"] == "user")
            return candidate(source_id)

        result = await project_context(messages, previous, summarize)

        self.assertEqual(result.mode, "incremental")
        self.assertEqual(len(requests), 1)
        request = requests[0]
        self.assertEqual(request.previous_capsule, previous["capsule"])
        self.assertFalse(request.rebuild)
        self.assertTrue(all(2 < row["id"] < result.tail[0]["id"] for row in request.messages))
        self.assertEqual(request.proposed_covered_through_message_id, request.messages[-1]["id"])
        self.assertEqual(result.tail[0]["role"], "user")
        self.assertEqual([row["id"] for row in result.tail].count(messages[-1]["id"]), 1)
        self.assertEqual(result.state_to_persist["version"], 1)
        self.assertEqual(result.state_to_persist["covered_through_message_id"], request.messages[-1]["id"])
        self.assertEqual(result.state_to_persist["rotations_since_rebuild"], 2)
        self.assertRegex(result.state_to_persist["updated_at"], r"Z$")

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

        cabin_result = await project_context(cabin_messages, None, summarize_cabin)
        self.assertEqual(cabin_result.capsule, capsule(1, "needed state"))

        self_messages = history()
        self_messages[0]["sender_id"] = "xinchao-bridge-self-signal"

        async def summarize_self(_request):
            return candidate(1)

        with self.assertLogs("server.context_projection", level="WARNING"):
            self_result = await project_context(self_messages, None, summarize_self)
        self.assertEqual(self_result.mode, "fallback")
        self.assertIsNone(self_result.capsule)

    async def test_rebuild_uses_raw_history_and_resets_rotation_count(self):
        messages = history()
        previous = state(1, rotations=3)
        requests = []

        async def summarize(request):
            requests.append(request)
            source_id = next(row["id"] for row in request.messages if row["role"] == "user")
            return candidate(source_id)

        result = await project_context(messages, previous, summarize)

        self.assertEqual(result.mode, "rebuild")
        self.assertEqual(len(requests), 1)
        self.assertTrue(requests[0].rebuild)
        self.assertIsNone(requests[0].previous_capsule)
        self.assertEqual(requests[0].messages[0]["id"], 1)
        self.assertEqual(result.state_to_persist["rotations_since_rebuild"], 0)

    async def test_oversized_rebuild_advances_using_one_incremental_call(self):
        messages = history(count=45, chars=5_000)
        previous = state(2, rotations=3)
        calls = []

        async def summarize(request):
            calls.append(request)
            return candidate(3)

        result = await project_context(messages, previous, summarize)

        self.assertEqual(result.mode, "incremental")
        self.assertEqual(len(calls), 1)
        self.assertFalse(calls[0].rebuild)
        self.assertEqual(calls[0].previous_capsule, previous["capsule"])
        self.assertEqual(calls[0].messages[0]["id"], 3)
        self.assertEqual(result.state_to_persist["covered_through_message_id"], result.tail[0]["id"] - 1)

    async def test_rebuild_input_budget_falls_back_to_incremental_at_safe_boundary(self):
        previous = state(2, rotations=3)
        calls = []

        async def summarize(request):
            calls.append(request)
            if request.rebuild:
                raise SummaryProblem("validation_failed", "原文超过分块容量", reason="input_budget")
            return "合并后的摘要"

        result = await project_context(history(), previous, summarize)
        self.assertEqual([request.rebuild for request in calls], [True, False])
        self.assertEqual(calls[1].messages[0]["id"], 3)
        self.assertEqual(result.mode, "incremental")
        self.assertEqual(result.capsule, {"text": "合并后的摘要"})

    async def test_late_reply_keeps_linked_turns_together_at_both_boundaries(self):
        from server.codex_chat import _split_summary_evidence

        messages = history(count=9, chars=2_000)
        messages[7]["reply_to_message_id"] = 5
        requests = []

        async def summarize(request):
            requests.append(request)
            return "summary"

        result = await project_context(messages, None, summarize, force=True, settings={"recent_tokens": 5000})
        self.assertEqual([row["id"] for row in requests[0].messages], [1, 2, 3, 4])
        self.assertEqual([row["id"] for row in result.tail], [5, 6, 7, 8, 9])
        with patch("server.codex_chat._SUMMARY_CHUNK_ESTIMATED_TOKENS", 13_000):
            chunks = _split_summary_evidence(messages)
        self.assertEqual([[row["id"] for row in chunk] for chunk in chunks], [[1, 2, 3, 4], [5, 6, 7, 8, 9]])

    async def test_legacy_model_output_must_have_content_and_fit_the_output_budget(self):
        messages = history()
        cases = {"empty": {"items": [], "bridge": " "}, "over budget": capsule(1, "界" * 800)}
        for label, payload in cases.items():
            with self.subTest(label=label):
                async def summarize(_request):
                    return json.dumps(payload, ensure_ascii=False)

                result = await project_context(messages, None, summarize, settings={"target_tokens": 500})
                self.assertEqual(result.summary_status, "validation_failed")
                self.assertEqual(result.tail, messages)
                self.assertIsNone(result.state_to_persist)

    async def test_summary_failures_fall_back_without_persisting(self):
        messages = history()
        valid_source = 1
        outcomes = [
            "",
            '{"items":',
            candidate(valid_source, text="界" * 2_001),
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
                self.assertGreaterEqual(tail_tokens, 24_000)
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
        previous = state(5)

        async def summarize(_request):
            raise TimeoutError("late")

        with self.assertLogs("server.context_projection", level="WARNING"):
            result = await project_context(messages, previous, summarize)

        self.assertEqual(result.mode, "fallback")
        self.assertEqual(result.capsule, previous["capsule"])
        self.assertTrue(all(row["id"] > 5 for row in result.tail))
        self.assertEqual(result.tail[-1]["id"], messages[-1]["id"])
        self.assertEqual([row["id"] for row in result.tail].count(messages[-1]["id"]), 1)
        self.assertIsNone(result.state_to_persist)

    async def test_oversized_current_message_stays_whole_without_empty_summary(self):
        messages = [message(1, "user", "界" * 45_000)]
        calls = 0

        async def summarize(_request):
            nonlocal calls
            calls += 1
            return ""

        result = await project_context(messages, None, summarize)

        self.assertEqual(result.mode, "fallback")
        self.assertEqual([row["id"] for row in result.tail], [1])
        self.assertEqual(result.tail[0]["text"], "界" * 45_000)
        self.assertEqual(calls, 0)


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

    async def test_failed_incremental_does_not_drop_uncovered_middle(self):
        messages = history(count=30, chars=2000)
        previous = state(1)

        async def fail(_request):
            raise TimeoutError("summary unavailable")

        with self.assertLogs("server.context_projection", level="WARNING"):
            result = await project_context(messages, previous, fail)
        self.assertEqual(result.mode, "fallback")
        self.assertEqual(result.capsule, previous["capsule"])
        self.assertEqual([row["id"] for row in result.tail], list(range(2, 31)))
        self.assertIsNone(result.state_to_persist)


    async def test_manual_revision_is_retained_through_incremental_and_rebuild(self):
        messages = history(count=25, chars=2000)
        edited = capsule(1, "人工修订：原方案因复杂度高已否决")
        previous = state(2, rotations=1)
        previous["manual_revision"] = edited
        previous["manually_edited"] = True
        seen = []

        async def summarize(request):
            seen.append(request)
            return candidate(3, text="new automatic summary")

        incremental = await project_context(messages, previous, summarize)
        self.assertEqual(incremental.mode, "incremental")
        self.assertEqual(seen[-1].manual_revision, edited)
        self.assertEqual(incremental.state_to_persist["manual_revision"], edited)
        self.assertTrue(incremental.state_to_persist["manually_edited"])

        previous["rotations_since_rebuild"] = 3
        rebuilt = await project_context(messages, previous, summarize)
        self.assertEqual(rebuilt.mode, "rebuild")
        self.assertIsNone(seen[-1].previous_capsule)
        self.assertEqual(seen[-1].manual_revision, edited)
        self.assertEqual(rebuilt.state_to_persist["manual_revision"], edited)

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
            settings={"target_tokens": 4_000, "trigger_tokens": 40_000},
        )
        self.assertEqual(result.mode, "incremental")
        self.assertEqual(result.state_to_persist["version"], 2)
        self.assertEqual(result.capsule, {"text": narrative})
        self.assertEqual(len(result.capsule["text"].splitlines()), 20)

    async def test_auto_compression_off_keeps_raw_but_manual_force_still_works(self):
        messages = history(count=25, chars=2000)
        seen = []

        async def summarize(request):
            seen.append(request)
            return "保留重要原话【消息#1】"

        setting = {"enabled": False, "recent_tokens": 8_000, "trigger_tokens": 40_000}
        ordinary = await project_context(messages, None, summarize, settings=setting)
        self.assertEqual(ordinary.mode, "plain")
        self.assertEqual(len(ordinary.tail), len(messages))
        self.assertFalse(seen)
        forced = await project_context(messages, None, summarize, force=True, settings=setting)
        self.assertEqual(forced.mode, "incremental")
        self.assertEqual(forced.capsule["text"], "保留重要原话【消息#1】")

    async def test_free_text_append_preserves_old_text_and_manual_revision(self):
        messages = history()
        previous = state(2, rotations=4)
        previous.update(version=2, capsule={"text": "已有摘要【消息#1】"})
        previous["manual_revision"] = {"text": "人工修订"}
        previous["manually_edited"] = True
        requests = []

        async def summarize(request):
            requests.append(request)
            return "新增接续【消息#3】"

        result = await project_context(messages, previous, summarize)
        self.assertEqual(result.capsule["text"], "已有摘要【消息#1】\n\n新增接续【消息#3】")
        self.assertEqual(len(requests), 1)
        self.assertTrue(requests[0].append_only)
        self.assertFalse(requests[0].rebuild)
        self.assertEqual(requests[0].messages[0]["id"], 3)
        self.assertEqual(result.state_to_persist["manual_revision"], previous["manual_revision"])
        self.assertEqual(result.state_to_persist["rotations_since_rebuild"], 5)

    async def test_over_budget_base_consolidates_on_next_rotation(self):
        messages = history()
        previous = state(2, rotations=4)
        previous.update(version=2, capsule={"text": "界" * 4_000})
        requests = []

        async def summarize(request):
            requests.append(request)
            return "从原文重建"

        result = await project_context(messages, previous, summarize)
        self.assertEqual(result.mode, "rebuild")
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].messages[0]["id"], 1)
        self.assertFalse(requests[0].append_only)
        self.assertEqual(result.capsule, {"text": "从原文重建"})

    async def test_over_budget_delta_consolidates_without_slicing(self):
        messages = history()
        previous = state(2, rotations=1)
        previous.update(version=2, capsule={"text": "界" * 1_800})
        requests = []

        async def summarize(request):
            requests.append(request)
            return "新" * 13_000 if request.append_only else "合并后的摘要"

        result = await project_context(messages, previous, summarize)
        self.assertEqual([request.append_only for request in requests], [True, False])
        self.assertEqual(result.capsule, {"text": "合并后的摘要"})

    async def test_over_budget_consolidation_keeps_old_summary_and_raw(self):
        messages = history()
        previous = state(2)
        previous.update(version=2, capsule={"text": "界" * 4_000})

        async def summarize(_request):
            return "新" * 3_100

        with self.assertLogs("server.context_projection", level="WARNING"):
            result = await project_context(messages, previous, summarize)
        self.assertEqual(result.mode, "fallback")
        self.assertEqual(result.capsule, previous["capsule"])
        self.assertEqual(result.tail, messages[2:])
        self.assertIsNone(result.state_to_persist)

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
        messages = history()
        previous = state(2)
        previous.update(version=2, capsule={"text": "已有摘要"})
        messages[-2]["reply_to_message_id"] = 1

        async def summarize(_request):
            self.fail("linked history cannot be cut at a new unsafe boundary")

        result = await project_context(messages, previous, summarize)
        self.assertIsNone(result.state_to_persist)
        self.assertEqual(result.tail, messages[2:])

    async def test_unsafe_old_boundary_cannot_advance_without_complete_rebuild(self):
        messages = history()
        previous = state(1)

        calls = []

        async def summarize(request):
            calls.append(request)
            return "摘要"

        with patch("server.context_projection._MAX_REBUILD_TOKENS", 1):
            result = await project_context(messages, previous, summarize)

        self.assertFalse(calls)
        self.assertEqual(result.summary_status, "validation_failed")
        self.assertEqual(result.capsule, previous["capsule"])
        self.assertEqual(result.tail, messages[1:])
        self.assertIsNone(result.state_to_persist)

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
