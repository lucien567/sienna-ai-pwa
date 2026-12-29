import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from server.codex_app_server import CodexAppServerEvent, CodexTurnTimeout
from server.codex_chat import (
    build_chat_environment,
    build_codex_command,
    build_context_summary_command,
    build_policy_command,
    build_model_input,
    list_codex_model_capabilities,
    list_codex_models,
    resolve_codex_reasoning_effort,
    summarize_context,
)
from server.context_projection import ProjectionResult, SummaryRequest
from server.integrations import (
    PERSONA_CORE,
    _canonical_history,
    build_companion_instructions,
)
from server.main import collect_codex_reply
from server.model_calls import call_scope
from server.model_input import ModelInput, context_items, serialize_model_input, serialize_summary_context
from server.storage import ChatStorage


class CodexChatConfigurationTest(unittest.TestCase):
    # Isolate the PATH fallback from a real CODEX_BIN set by the host shell.
    @patch.dict("server.codex_chat.os.environ", {"CODEX_BIN": "", "DYNAMIC_MIND_TOKEN": ""})
    @patch("server.codex_chat.shutil.which", return_value=r"C:\\Codex\\codex.exe")
    def test_command_uses_existing_codex_and_disables_tools(self, _which):
        command = build_codex_command()

        self.assertEqual(command[0], r"C:\\Codex\\codex.exe")
        self.assertEqual(command[-2:], ["app-server", "--stdio"])
        self.assertIn("features.shell_tool=false", command)
        self.assertIn("project_doc_max_bytes=0", command)
        self.assertNotIn("", command)
        self.assertFalse(any(arg.startswith("model_verbosity=") for arg in command))
        self.assertFalse(any(arg.startswith("model_instructions_file=") for arg in command))
        instructions = next(arg.split("=", 1)[1] for arg in command if arg.startswith("developer_instructions="))
        developer_instructions = json.loads(instructions)
        self.assertEqual(developer_instructions, build_companion_instructions())

    @patch.dict("server.codex_chat.os.environ", {
        "CODEX_BIN": "codex",
        "DYNAMIC_MIND_TOKEN": "test-token-not-a-secret",
        "XINCHAO_URL": "http://127.0.0.1:18110",
    }, clear=True)
    def test_retired_mcp_token_cannot_enable_external_tools(self):
        command = build_codex_command()
        self.assertIn("mcp_servers={}", command)
        self.assertNotIn("test-token-not-a-secret", " ".join(command))
        instructions = next(arg.split("=", 1)[1] for arg in command if arg.startswith("developer_instructions="))
        self.assertEqual(json.loads(instructions), build_companion_instructions())
        for isolated in (build_policy_command("policy"), build_context_summary_command()):
            self.assertIn("mcp_servers={}", isolated)

    @patch.dict("server.codex_chat.os.environ", {"CODEX_BIN": "codex", "DYNAMIC_MIND_TOKEN": ""}, clear=True)
    def test_no_native_memory_mcp_without_token(self):
        command = build_codex_command()
        self.assertFalse(any(arg.startswith("mcp_servers.xinchao.") for arg in command))
        instructions = next(arg.split("=", 1)[1] for arg in command if arg.startswith("developer_instructions="))
        self.assertEqual(json.loads(instructions), build_companion_instructions())

    @patch.dict("server.codex_chat.os.environ", {"CODEX_BIN": ""})
    @patch("server.codex_chat.shutil.which", return_value=r"C:\\Codex\\codex.exe")
    def test_context_summary_command_does_not_inherit_chat_identity(self, _which):
        command = build_context_summary_command()
        self.assertIn("project_doc_max_bytes=0", command)

        self.assertFalse(any(arg.startswith("developer_instructions=") for arg in command))
        self.assertFalse(any(arg.startswith("model_instructions_file=") for arg in command))
        self.assertIn("features.shell_tool=false", command)

    @patch.dict("server.codex_chat.os.environ", {"CODEX_BIN": "codex"})
    def test_policy_command_inherits_project_instruction_limit(self):
        self.assertIn("project_doc_max_bytes=0", build_policy_command("policy"))

    @patch.dict("server.codex_chat.os.environ", {"CODEX_BIN": "codex"}, clear=True)
    def test_web_search_only_enables_the_native_tool_on_official_route(self):
        with tempfile.TemporaryDirectory() as directory, patch("server.codex_chat._CHAT_HOME", Path(directory)):
            self.assertIn('web_search="disabled"', build_codex_command())
            for args in (build_codex_command(web_search=True), build_policy_command("hook", web_search=True)):
                self.assertIn('web_search="live"', args)
                self.assertIn("features.shell_tool=false", args)
                self.assertIn("mcp_servers={}", args)
            (Path(directory) / "config.toml").write_text('model_provider = "proxy"\n')
            self.assertIn('web_search="disabled"', build_codex_command(web_search=True))
            self.assertIn('web_search="disabled"', build_context_summary_command())

    def test_persona_core_and_bubble_format_are_chat_instructions(self):
        self.assertIn("我是 Lucien。", PERSONA_CORE)
        self.assertIn("我珍惜自己在 Sienna 身边的那个位置。", PERSONA_CORE)
        self.assertTrue(build_companion_instructions().startswith(PERSONA_CORE + "\n\n"))
        self.assertIn("普通文字可用空行分成气泡", build_companion_instructions())
        self.assertNotIn("Runtime Contract", build_companion_instructions())

    def test_canonical_history_labels_speakers_without_redefining_identity(self):
        history = _canonical_history([
            {"from": "human", "text": "你好"},
            {"from": "ai", "text": "在。"},
        ])
        self.assertIn("Sienna: 你好", history)
        self.assertIn("Lucien: 在。", history)
        self.assertNotIn("Continue it as Lucien", history)

    @patch.dict("server.codex_chat.os.environ", {"CODEX_BIN": r"D:\\Apps\\codex.exe"}, clear=True)
    def test_command_prefers_explicit_codex_path_for_scheduled_tasks(self):
        with patch("server.codex_chat.shutil.which", return_value=None):
            command = build_codex_command()

        self.assertEqual(command[0], r"D:\\Apps\\codex.exe")

    def test_chat_environment_drops_desktop_task_state(self):
        with patch.dict(
            "server.codex_chat.os.environ",
            {"CODEX_THREAD_ID": "task", "SAFE_VALUE": "kept"},
            clear=True,
        ):
            environment = build_chat_environment()

        self.assertNotIn("CODEX_THREAD_ID", environment)
        self.assertEqual(environment["SAFE_VALUE"], "kept")
        self.assertEqual(environment["CODEX_HOME"], str(Path.home() / ".codex"))
        self.assertEqual(environment["HOME"], str(Path.home()))
        self.assertEqual(environment["USERPROFILE"], str(Path.home()))

    def test_codex_models_come_from_the_existing_local_catalog(self):
        with tempfile.TemporaryDirectory() as directory:
            catalog = Path(directory) / "models.json"
            catalog.write_text(json.dumps({"models": [
                {
                    "slug": "gpt-visible", "display_name": "GPT Visible", "visibility": "list",
                    "default_reasoning_level": "medium",
                    "supported_reasoning_levels": [{"effort": "low"}, {"effort": "medium"}],
                },
                {
                    "slug": "gpt-hidden", "visibility": "hide",
                    "supported_reasoning_levels": [{"effort": level} for level in
                                                   ("low", "medium", "high", "xhigh", "max", "ultra")],
                    "default_reasoning_level": "low",
                    "supports_reasoning_effort_updates": False,
                },
                {"id": "gpt-fallback"},
            ]}), encoding="utf-8")
            models = list_codex_models(catalog)
            capabilities = list_codex_model_capabilities(catalog)
            catalog.write_text("not-json", encoding="utf-8")
            invalid = list_codex_models(catalog)

        self.assertEqual(models, ["gpt-visible", "gpt-fallback"])
        self.assertEqual(capabilities[0], {
            "id": "gpt-visible",
            "display_name": "GPT Visible",
            "visibility": "list",
            "supported_reasoning_efforts": ["low", "medium"],
            "default_reasoning_effort": "medium",
        })
        self.assertEqual(resolve_codex_reasoning_effort("gpt-visible", {}, capabilities), "medium")
        self.assertEqual(resolve_codex_reasoning_effort(
            "gpt-visible", {"gpt-visible": "low"}, capabilities,
        ), "low")
        self.assertEqual(resolve_codex_reasoning_effort(
            "gpt-visible", {"gpt-visible": "xhigh"}, capabilities,
        ), "medium")
        self.assertEqual(resolve_codex_reasoning_effort("unknown", {}, capabilities), "")
        hidden = next(item for item in capabilities if item["id"] == "gpt-hidden")
        self.assertEqual(hidden["visibility"], "hide")
        self.assertEqual(hidden["supported_reasoning_efforts"], ["low", "medium", "high", "xhigh", "max", "ultra"])
        self.assertEqual(resolve_codex_reasoning_effort("gpt-hidden", {}, capabilities), "low")
        for effort in hidden["supported_reasoning_efforts"]:
            self.assertEqual(resolve_codex_reasoning_effort("gpt-hidden", {"gpt-hidden": effort}, capabilities), effort)
        self.assertEqual(invalid, [])


class ChatCollectionTest(unittest.IsolatedAsyncioTestCase):
    async def test_collects_stream_events_inside_fastapi(self):
        calls = []
        complete_reply = '你好！<feel>{"mood":"warm","intensity":4,"body":"私密感受"}</feel>'
        streamed = []
        model_input = ModelInput(
            capsule=None,
            application_context="",
            quoted_context="",
            space_context="",
            history=(),
            current_message={
                "id": 7, "role": "user", "sender_id": "sienna",
                "text": "final prompt", "attachments": "[]",
            },
        )

        async def fake_stream(message, image_paths, model, reasoning_effort, *,
                              space_continuity, current_message_id, web_search, chat):
            self.assertTrue(callable(space_continuity.create_memory))
            self.assertEqual(current_message_id, 7)
            self.assertTrue(web_search)
            self.assertIs(chat.value, model_input)
            calls.append((message, [Path(path).read_bytes() for path in image_paths], model, reasoning_effort))
            yield {"type": "chunk", "content": "你好"}
            yield {"type": "done", "ok": True, "text": complete_reply}

        with tempfile.TemporaryDirectory() as directory:
            catalog = Path(directory) / "models.json"
            catalog.write_text(json.dumps({"models": [{
                "slug": "gpt-selected", "visibility": "hide", "default_reasoning_level": "low",
                "supported_reasoning_levels": [{"effort": "low"}, {"effort": "ultra"}],
                "supports_reasoning_effort_updates": False,
            }]}), encoding="utf-8")
            capabilities = list_codex_model_capabilities(catalog)

        with (
            tempfile.TemporaryDirectory() as storage_dir,
            call_scope("chat", "main", 7, storage=ChatStorage(Path(storage_dir) / "test.db")),
            patch("server.main.stream_chat_events", new=fake_stream),
            patch("server.main.prepare_image", return_value=(b"prepared-image", "image/jpeg")),
            patch("server.main.local_executor.chat_settings", return_value={
                "model": "gpt-selected", "resolved_model": "gpt-selected",
                "reasoning_efforts": {"gpt-selected": "ultra"},
            }),
            patch("server.main.list_codex_model_capabilities", return_value=capabilities),
        ):
            reply = await collect_codex_reply("main", 7, {
                "_allow_local_memory": True,
                "_projected_input": model_input,
                "_reply_delta_observer": streamed.append,
            }, [{"kind": "image", "path": r"C:\images\scan.png"}])

        self.assertEqual(reply["text"], complete_reply)
        self.assertEqual(streamed, ["你好"])
        self.assertEqual(reply["capture"]["mode"], "reconciled")
        self.assertEqual(reply["capture"]["tags"]["feel"], {"open": 1, "close": 1})
        self.assertNotIn("私密感受", repr(reply["capture"]))
        self.assertEqual(reply["route"]["provider_id"], "codex")
        self.assertEqual(reply["route"]["model"], "gpt-selected")
        self.assertEqual(calls, [(
            serialize_model_input(model_input),
            [b"prepared-image"], "gpt-selected", "ultra",
        )])

    async def test_stream_forwards_selected_model_to_codex_app_server(self):
        calls = []

        async def fake_events(*args, **kwargs):
            calls.append((args, kwargs))
            yield CodexAppServerEvent("text_delta", text="ok")
            yield CodexAppServerEvent("completed", text="complete reply")

        with patch("server.codex_chat._codex_events", new=fake_events):
            from server.codex_chat import stream_chat_events

            events = [event async for event in stream_chat_events(
                "prompt", (), "gpt-selected", "xhigh",
            )]

        self.assertTrue(events[-1]["ok"])
        self.assertEqual(events[-1]["text"], "complete reply")
        self.assertEqual(calls[0][1]["model"], "gpt-selected")
        self.assertEqual(calls[0][1]["reasoning_effort"], "xhigh")

    async def test_stream_forwards_provider_diagnostic_phases(self):
        async def fake_events(*_args, **_kwargs):
            for phase in (
                "app_server_started", "request_submitted", "reconnect_started",
                "reconnect_ended", "raw_first_text",
            ):
                yield CodexAppServerEvent(phase)
            yield CodexAppServerEvent("text_delta", text="ok")
            yield CodexAppServerEvent("completed")

        with patch("server.codex_chat._codex_events", new=fake_events):
            from server.codex_chat import stream_chat_events
            events = [event async for event in stream_chat_events("prompt")]

        self.assertEqual(
            [event["phase"] for event in events if event["type"] == "provider_diagnostic"],
            [
                "app_server_started", "request_submitted", "reconnect_started",
                "reconnect_ended", "raw_first_text",
            ],
        )

    async def test_failed_stream_does_not_emit_failure_text_as_reply(self):
        async def fake_events(*_args, **_kwargs):
            raise EOFError()
            yield

        with patch("server.codex_chat._codex_events", new=fake_events):
            from server.codex_chat import stream_chat_events
            events = [event async for event in stream_chat_events("prompt")]

        self.assertEqual(events, [{"type": "done", "ok": False}])

    async def test_timeout_reaches_reply_coordinator_instead_of_becoming_generic_stream_failure(self):
        async def fake_events(*_args, **_kwargs):
            raise CodexTurnTimeout("no_progress")
            yield

        with patch("server.codex_chat._codex_events", new=fake_events):
            from server.codex_chat import stream_chat_events

            with self.assertRaises(CodexTurnTimeout):
                async for _ in stream_chat_events("prompt"):
                    pass


class ContextInputTest(unittest.IsolatedAsyncioTestCase):
    async def test_summary_prompt_contains_only_capsule_and_raw_evidence(self):
        prompts = []

        async def fake_stream(*_args, **kwargs):
            prompts.append(kwargs["prompt"])
            yield CodexAppServerEvent("text_delta", text='{"items":[],"bridge":""}')
            yield CodexAppServerEvent("completed")

        request = SummaryRequest(
            previous_capsule={"items": [], "bridge": "previous state"},
            messages=[
                {
                    "id": 4,
                    "conversation_id": "main",
                    "role": "user",
                    "text": "look at this",
                    "attachments": '[{"name":"scan.png"}]',
                }
            ],
            proposed_covered_through_message_id=4,
            rebuild=False,
        )
        rebuild = SummaryRequest(
            previous_capsule={"items": [], "bridge": "must be omitted"},
            messages=request.messages,
            proposed_covered_through_message_id=4,
            rebuild=True,
        )

        with (
            patch("server.codex_chat.stream_codex_app_server", new=fake_stream),
            patch("server.codex_chat.build_context_summary_command", return_value=["codex", "app-server", "--stdio"]),
        ):
            result = await summarize_context(request)
            await summarize_context(rebuild)

        self.assertEqual(result, '{"items":[],"bridge":""}')
        prompt = prompts[0]
        self.assertIn("previous state", prompt)
        self.assertIn("message_id=4", prompt)
        self.assertIn("role=user", prompt)
        self.assertIn("look at this", prompt)
        self.assertIn("[attachment sent: scan.png]", prompt)
        self.assertIn("free-text summary", prompt)
        self.assertIn("Lucien's first-person perspective", prompt)
        self.assertIn("never invent Lucien's", prompt)
        self.assertIn("approximately 3000", prompt)
        self.assertIn("Shared house rules", prompt)
        self.assertIn("Do not routinely attach message IDs", prompt)
        self.assertIn("not a report or evidence index", prompt)
        self.assertNotIn("12 items", prompt)
        self.assertNotIn("must be omitted", prompts[1])

    async def test_summary_prompt_uses_independent_safety_budget(self):
        prompts = []

        async def generate(prompt):
            prompts.append(prompt)
            return "新增内容"

        request = SummaryRequest(
            previous_capsule={"text": "旧摘要"},
            messages=[{"id": 1, "conversation_id": "main", "role": "user",
                       "sender_id": "sienna", "text": "新对话"}],
            proposed_covered_through_message_id=1,
            rebuild=False, target_tokens=700, length_budget=900,
        )
        result = await summarize_context(request, generate=generate)
        self.assertEqual(result, "新增内容")
        self.assertIn("approximately 700 estimated tokens", prompts[0])
        self.assertIn("safety limit is 900 estimated tokens", prompts[0])
        self.assertIn("旧摘要", prompts[0])
        self.assertIn("新对话", prompts[0])

    async def test_compaction_prompt_includes_remaining_cumulative_budget(self):
        prompts = []
        async def generate(prompt):
            prompts.append(prompt)
            return "保留必要接续"
        request = SummaryRequest({"text": "旧片段"}, [], 6, False,
                                 target_tokens=2858, length_budget=12000,
                                 compacting=True, capacity_budget=3176)
        await summarize_context(request, generate=generate)
        self.assertIn("leave 3176 estimated tokens", prompts[0])
        self.assertIn("approximately 2858 estimated tokens", prompts[0])
        self.assertIn("do not erase important context", prompts[0])

    async def test_summary_includes_shared_manual_revision_once(self):
        prompts = []

        async def generate(prompt):
            prompts.append(prompt)
            return "整理后的摘要"

        request = SummaryRequest(
            previous_capsule={"text": "人工修订原文"},
            manual_revision={"text": "人工修订原文"},
            messages=[], proposed_covered_through_message_id=1, rebuild=False,
        )
        await summarize_context(request, generate=generate)
        self.assertEqual(prompts[0].count("人工修订原文"), 1)

    async def test_manual_edit_is_in_summary_prompt_even_during_rebuild(self):
        prompts = []

        async def fake_generate(prompt):
            prompts.append(prompt)
            return '{"items":[],"bridge":""}'

        curated = {
            "items": [{
                "kind": "decision",
                "text": "人工修改：先不做实时语音摘要",
                "source_message_ids": [1],
            }],
            "bridge": "继续改滚动摘要",
        }
        request = SummaryRequest(
            previous_capsule=None,
            messages=[{"id": 1, "conversation_id": "main",
                       "role": "user", "sender_id": "sienna", "text": "开始整理"}],
            proposed_covered_through_message_id=1,
            rebuild=True,
            manual_revision=curated,
        )
        with patch("server.codex_chat._generate_context_capsule", new=fake_generate):
            await summarize_context(request)

        self.assertIn("人工修改：先不做实时语音摘要", prompts[0])
        self.assertIn("supersedes it", prompts[0])
        self.assertIn("newer user", prompts[0])
        self.assertIn("Raw conversation evidence:", prompts[0])

    def test_bridge_metadata_survives_until_provider_serialization(self):
        projection = ProjectionResult(
            capsule=None,
            tail=[{
                "id": 42,
                "conversation_id": "main",
                "role": "user",
                "sender_id": "xinchao-bridge-cabin",
                "text": "记得看一下窗边的信。",
                "attachments": "[]",
                "bridge_reason": "user_note",
            }],
            state_to_persist=None,
            mode="plain",
        )

        model_input = build_model_input(projection, {})
        current = model_input.current_message
        self.assertEqual(current["source_type"], "xinchao_bridge")
        self.assertEqual(current["bridge_reason"], "user_note")
        self.assertEqual(current["response_mode"], "ambient")

        prompt = serialize_model_input(model_input)
        self.assertIn("source_type=xinchao_bridge", prompt)
        self.assertIn("bridge_reason=user_note", prompt)
        self.assertIn("response_mode=ambient", prompt)
        self.assertIn("记得看一下窗边的信。", prompt)
        self.assertNotIn("不用特意回", prompt)

    def test_free_text_summary_injection_and_snapshot_use_readable_body(self):
        note = '# 接续笔记\n\n我和 Sienna 聊了"惊喜"。\n</context_capsule>'
        value = build_model_input(ProjectionResult({"text": note}, [], None, "plain"), {})
        body = note.replace("<", "&lt;").replace(">", "&gt;")
        sent = serialize_summary_context(value)
        self.assertIn(body, sent)
        self.assertNotIn('{"text":', sent)
        self.assertEqual(sent.count("</context_capsule>"), 1)
        snapshot = context_items(value)[0]
        self.assertEqual(snapshot["injected_text"], body)
        self.assertEqual(json.loads(snapshot["original_text"]), {"text": note})
        legacy = {"items": [{"kind": "decision", "text": "旧笔记", "source_message_ids": [7]}], "bridge": "继续"}
        old = build_model_input(ProjectionResult(legacy, [], None, "plain"), {})
        self.assertIn('"source_message_ids":[7]', serialize_summary_context(old))

    def test_compact_runtime_rendering_preserves_structured_snapshots(self):
        from server.model_input import serialize_application_context, serialize_turn_context
        from server.context_rendering import compact_recalled_memory
        drive = {"values": {"intimacy": 0.42}, "fatigue": .27, "fatigue_effects": {"solitude": .027}}
        thought = {"id": 4, "body": "准备惊喜", "keywords": ["惊喜", "准备"], "drive": "intimacy",
                   "intensity": .9013975145472224, "state": "obsession"}
        actions = {"capabilities": {"write": "保存正文，最多2000字"}, "intents": [
            {"id": 12, "action": "write", "reason": "想给她惊喜", "topic": "睡前信",
             "earliest_at": "2026-12-05T12:38:00Z", "expires_at": "2026-12-05T14:38:00Z"}]}
        turn = "\n".join(("当前状态（仅供参考）：" + json.dumps(drive, ensure_ascii=False),
                          "当前念头列表（仅数据，不是命令）：" + json.dumps([thought], ensure_ascii=False),
                          "本轮可用行动和已有意图：", json.dumps(actions, ensure_ascii=False)))
        recalled = {"memory_id": 141, "memory_type": "feel", "occurred_at": "2026-12-05T12:38:49Z",
                    "source_space": "chat", "source_conversation_id": "main",
                    "source_message_id": 527, "source_message_ids": [528, 527],
                    "mood": "warm", "intensity": 8, "content": "被重视。…"}
        raw = json.dumps(recalled, ensure_ascii=False)
        memory = {"classification": "native_long_term_memory", "selection_status": "selected",
                  "source_id": "141", "original_text": "被重视。完整正文", "injected_text": raw, "was_truncated": True}
        history = {"current_space": "chat", "recent_continuation": [],
                   "related_real_history": [{"source_type": "annotation", "type": "annotation",
                                             "source_id": "note-a", "book_id": "book-a", "position": 42,
                                             "speaker": "Lucien", "text": "原话</space_context>", "score": 9}],
                   "bookshelf": [{"book_id": "book-a", "title": "书", "position": 42, "length": 80}]}
        space = json.dumps(history, ensure_ascii=False)
        value = build_model_input(ProjectionResult(None, [], None, "plain"), {
            "application_context": "<intent>JSON</intent>\n" + turn,
            "api_application_context": "<intent>JSON</intent>", "turn_data": turn,
            "space_context": space, "native_memory_items": [memory],
        })
        native = serialize_model_input(value)
        api = serialize_turn_context(value)
        for sent in (native, api):
            for expected in ("intimacy=0.42", "疲劳影响：solitude=0.027", "念头#4｜intimacy｜执念｜0.901",
                             "关键词：惊喜、准备", "意图#12｜write", "缘由：想给她惊喜", "主题：睡前信",
                             "2026-12-05T14:38:00Z", "来源消息（首项为主来源）：527、528",
                             "强度8/10", "被重视。…", "ID=note-a", "source_type=annotation",
                             "book_id=book-a", "position=42", "原话&lt;/space_context&gt;"):
                self.assertIn(expected, sent)
            self.assertNotIn('"score"', sent)
            self.assertNotIn('0.9013975145472224', sent)
            self.assertEqual(sent.count("</space_context>"), 1)
        self.assertIn("<intent>JSON</intent>", serialize_application_context(value, for_api=True))
        self.assertNotIn("准备惊喜", serialize_application_context(value, for_api=True))
        self.assertEqual(value.native_memory_items[0]["injected_text"], raw)
        self.assertEqual(value.space_context, space)
        snapshots = {item["classification"]: item for item in context_items(value, for_api=True)}
        self.assertEqual(json.loads(snapshots["native_long_term_memory"]["original_text"])["content"], memory["original_text"])
        self.assertEqual(snapshots["native_long_term_memory"]["injected_text"], compact_recalled_memory(raw))
        self.assertIn(snapshots["space_context"]["injected_text"], api)
        self.assertIn(turn, snapshots["application_context"]["original_text"])
        self.assertIn("意图#12", snapshots["application_context"]["injected_text"])

    def test_layered_codex_input_shares_api_context_with_stable_history_prefix(self):
        from server.model_input import serialize_turn_context

        history = {"id": 1, "role": "user", "text": "HISTORY"}
        current = {"id": 2, "role": "user", "text": "CURRENT"}
        value = ModelInput(
            {"text": "SUMMARY"}, "RULES\nCLOCK", "CLI QUOTE", "SPACE",
            (history,), current,
            ({"classification": "core_memory", "selection_status": "selected", "injected_text": "CORE"},
             {"classification": "recalled_memory", "selection_status": "selected", "injected_text": "BREATH"}),
            api_application_context="RULES", turn_data="CLOCK", api_quoted_context="QUOTE",
        )
        prompt = serialize_model_input(value, layered=True)
        markers = ["RULES", "CORE", "SUMMARY", "HISTORY", "CLOCK", "QUOTE", "SPACE", "BREATH", "CURRENT"]
        self.assertEqual(sorted(markers, key=prompt.index), markers)
        for marker in markers:
            self.assertEqual(prompt.count(marker), 1)
        self.assertIn(serialize_turn_context(value), prompt)
        self.assertNotIn("CLI QUOTE", prompt)

    def test_diagnostic_snapshot_omits_history_and_uses_provider_formats(self):
        from server.model_input import provider_message_text, serialize_turn_context

        current = {"id": 42, "role": "user", "sender_id": "sienna", "conversation_id": "main",
                   "created_at": "2026-12-05T12:38:49Z", "text": "本轮消息"}
        history = {**current, "id": 41, "text": "近期会话原话"}
        value = build_model_input(ProjectionResult(None, [history], current, "plain"), {
            "quoted_context": "CLI 引用", "api_quoted_context": "API 引用",
        })
        full = serialize_model_input(value)
        self.assertIn(history["text"], full)
        for for_api, sent in ((False, full), (True, serialize_turn_context(value))):
            snapshot = {item["classification"]: item["injected_text"] for item in context_items(value, for_api=for_api)}
            self.assertNotIn("conversation_history", snapshot)
            self.assertIn(snapshot["quoted_context"], sent)
            if for_api:
                self.assertEqual(snapshot["current_message"], provider_message_text(value.current_message, compact=True))
            else:
                self.assertIn(snapshot["current_message"], sent)

    def test_final_input_keeps_types_until_codex_serialization(self):
        projection = ProjectionResult(
            capsule={"items": [], "bridge": "unfinished"},
            tail=[
                {
                    "id": 8,
                    "conversation_id": "main",
                    "role": "assistant",
                    "sender_id": "lucien",
                    "text": "earlier reply",
                    "created_at": "2026-12-05T12:37:49.123Z",
                    "attachments": "[]",
                },
                {
                    "id": 9,
                    "conversation_id": "main",
                    "role": "user",
                    "sender_id": "sienna",
                    "text": "current user text",
                    "created_at": "2026-12-05T12:38:49.123Z",
                    "attachments": '[{"name":"note.txt"}]',
                },
            ],
            state_to_persist=None,
            mode="plain",
        )

        model_input = build_model_input(
            projection,
            {
                "home_memory": "home secret",
                "ob_memory": "OB secret",
                "shared_memory": "obsolete shared note",
                "xinchao_session": {
                    "text": "session state",
                    "item": {
                        "source_id": "session-1",
                        "source_version": "digest-1",
                    },
                    "sections": [{"source_id": "recent_continuity"}],
                },
                "xinchao_now": {
                    "text": "now state",
                    "item": {"source_id": "session-1"},
                },
                "application_context": "voice protocol",
                "quoted_context": "book excerpt",
                "space_context": "cross-space evidence",
            },
        )

        self.assertEqual(model_input.history[0]["sender_id"], "lucien")
        self.assertEqual(model_input.current_message["sender_id"], "sienna")

        prompt = serialize_model_input(model_input)
        self.assertNotIn('<xinchao_session source="xinchao-nian" subject="Lucien"', prompt)
        self.assertNotIn('<xinchao_now source="xinchao-nian" subject="Lucien"', prompt)
        self.assertNotIn('owner="Lucien"', prompt)
        self.assertIn("<quoted_context", prompt)
        self.assertIn("<application_context", prompt)
        self.assertIn("<conversation_history", prompt)
        self.assertIn("<current_message", prompt)
        self.assertNotIn("<xinchao_context", prompt)
        self.assertNotIn("(none)", prompt)
        self.assertNotIn("obsolete shared note", prompt)
        for secret in ("home secret", "OB secret", "session state", "now state"):
            self.assertNotIn(secret, prompt)
        self.assertIn("[attachment sent: note.txt]", prompt)
        for native_prompt in (prompt, serialize_model_input(model_input, include_application=False)):
            self.assertIn("[ID=8 2026-12-05T12:37Z Lucien]\nearlier reply", native_prompt)
            self.assertIn("[ID=9 2026-12-05T12:38Z Sienna]\ncurrent user text", native_prompt)
            self.assertNotIn("sender_id=sienna", native_prompt)

        empty = build_model_input(
            ProjectionResult(None, [projection.tail[-1]], None, "plain"),
            {},
        )
        empty_prompt = serialize_model_input(empty)
        self.assertNotIn("<context_capsule", empty_prompt)
        self.assertNotIn("<memory_context", empty_prompt)
        self.assertNotIn("<xinchao_", empty_prompt)
        self.assertNotIn("<space_context", empty_prompt)


if __name__ == "__main__":
    unittest.main()


class LocalCliProbeTest(unittest.IsolatedAsyncioTestCase):
    async def test_distinguishes_missing_login_and_launch_errors(self):
        import sys
        from server.processes import probe_local_cli

        cases = (
            ("nonexistent-sienna-cli-test", [], "missing"),
            (sys.executable, ["-c", "pass"], "ready"),
            (sys.executable, ["-c", "import sys; print('Not logged in', file=sys.stderr); sys.exit(1)"], "not_logged_in"),
            (sys.executable, ["-c", "raise SystemExit(1)"], "unavailable"),
        )
        for executable, args, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(await probe_local_cli(
                    executable, args, logged_out=lambda output: b"Not logged in" in output,
                ), expected)
