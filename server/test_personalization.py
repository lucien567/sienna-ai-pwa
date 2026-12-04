"""Global personalization is separate from long-term memory and chat history."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from server.codex_chat import build_codex_command
from server.integrations import (
    PERSONA_CORE,
    LocalExecutor,
    _system_prompt,
    build_companion_instructions,
)
from server.model_input import ModelInput, serialize_model_input
from server.storage import ChatStorage


class PersonalizationStorageTest(unittest.TestCase):
    def test_global_preference_persists_without_a_conversation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "relay.db"
            first = ChatStorage(path)
            self.assertEqual(first.get_custom_instructions(), "")
            first.set_custom_instructions("少用 emoji。\n不要括号动作。")
            second = ChatStorage(path)
            second.bind_conversation("other", "codex", "codex")
            self.assertEqual(second.get_custom_instructions(), "少用 emoji。\n不要括号动作。")
            self.assertEqual(first.get_custom_instructions(), second.get_custom_instructions())
            second.set_custom_instructions("")
            self.assertEqual(first.get_custom_instructions(), "")

    def test_input_length_bound(self):
        with tempfile.TemporaryDirectory() as directory:
            storage = ChatStorage(Path(directory) / "relay.db")
            storage.set_custom_instructions("A" * 4000)
            with self.assertRaises(ValueError):
                storage.set_custom_instructions("A" * 4001)
            self.assertEqual(storage.get_custom_instructions(), "A" * 4000)


class PersonalizationProviderTest(unittest.TestCase):
    def test_api_system_prompt_includes_preferences_without_core_documents(self):
        prompt = _system_prompt({
            "include_memory": False,
            "personalization": "少用表情符号",
            "xinchao_state": "",
        })
        self.assertIn(PERSONA_CORE, prompt)
        self.assertNotIn("Runtime Contract", prompt)
        self.assertIn("少用表情符号", prompt)
        self.assertNotIn("<home_memory>", prompt)
        self.assertNotIn("少用表情符号", _system_prompt({"include_memory": False}))

    def test_editable_preferences_are_a_plain_optional_instruction_slot(self):
        base = build_companion_instructions("")
        prompt = build_companion_instructions("少用表情符号")
        self.assertTrue(base.startswith(PERSONA_CORE + "\n\n"))
        self.assertIn("普通空行只表示同一气泡内换段", base)
        self.assertEqual(prompt, base + "\n\n少用表情符号")
        self.assertNotIn("user-editable preferences", prompt)
        self.assertNotIn("historical evidence", prompt)
        self.assertNotIn("safety, truthfulness", prompt)
        self.assertNotIn("tool permissions", prompt)
        self.assertNotIn("stored memories", prompt)

    @patch("server.codex_chat.shutil.which", return_value="codex")
    def test_codex_commands_differ_after_preference_edit(self, _which):
        def developer(args):
            return json.loads(next(
                arg.split("=", 1)[1] for arg in args
                if arg.startswith("developer_instructions=")
            ))
        first = developer(build_codex_command("少用表情符号"))
        second = developer(build_codex_command("自然一点"))
        self.assertIn("少用表情符号", first)
        self.assertNotIn("少用表情符号", second)
        self.assertIn("自然一点", second)


class PersonalizationCliTest(unittest.IsolatedAsyncioTestCase):
    async def test_claude_cli_resume_receives_new_preferences_each_turn(self):
        with tempfile.TemporaryDirectory() as directory:
            storage = ChatStorage(Path(directory) / "relay.db")
            commands = []
            async def process(args, *_args):
                commands.append(args)
                return {"result": "好的", "session_id": "existing-session"}
            executor = LocalExecutor(
                storage, Path(directory) / "provider-settings.json", {},
                run_process=process,
            )
            config = {"bin": "claude", "model": ""}
            for preference in ("少用表情符号", "自然一点"):
                result = await executor._execute_cli({
                    "thread_id": "existing-session",
                    "conversation_id": "window",
                    "text": "你好",
                    "personalization": preference,
                }, config)
                self.assertEqual(result["text"], "好的")
            def system(args):
                return args[args.index("--append-system-prompt") + 1]
            self.assertIn("--resume", commands[0])
            self.assertIn("少用表情符号", system(commands[0]))
            self.assertNotIn("少用表情符号", system(commands[1]))
            self.assertIn("自然一点", system(commands[1]))


class PersonalizationAppTest(unittest.IsolatedAsyncioTestCase):
    async def test_endpoint_persists_without_modifying_messages(self):
        from server.main import PersonalizationUpdate, update_personalization
        with tempfile.TemporaryDirectory() as directory:
            storage = ChatStorage(Path(directory) / "relay.db")
            storage.bind_conversation("main", "codex", "codex")
            before = storage.history("main", 0, 100)
            with patch("server.main.storage", storage):
                result = await update_personalization(
                    PersonalizationUpdate(instructions="不写括号动作")
                )
            self.assertEqual(result["personalization"]["instructions"], "不写括号动作")
            self.assertEqual(storage.get_custom_instructions(), "不写括号动作")
            self.assertEqual(storage.history("main", 0, 100), before)

    async def test_codex_collection_forwards_latest_preferences(self):
        from server.main import collect_codex_reply
        calls = []
        async def fake_stream(message, image_paths, model="", reasoning_effort="", personalization="", *, space_continuity=None, current_message_id=None):
            calls.append((message, model, reasoning_effort, personalization))
            yield {"type": "chunk", "content": "好的"}
            yield {"type": "done", "ok": True}
        model_input = ModelInput(
            capsule=None,
            memories=(),
            xinchao_session=None,
            xinchao_now=None,
            application_context="",
            quoted_context="",
            space_context="",
            history=(),
            current_message={
                "id": 7, "role": "user", "sender_id": "sienna",
                "text": "context", "attachments": "[]",
            },
        )
        with (
            patch("server.main.prepare_chat_prompt", return_value=model_input),
            patch("server.main.stream_chat_events", new=fake_stream),
            patch("server.main.local_executor.chat_settings",
                  return_value={"model": "gpt-5.6-sol", "reasoning_efforts": {}}),
            patch("server.main.list_codex_model_capabilities", return_value=[{
                "id": "gpt-5.6-sol", "supported_reasoning_efforts": ["low"],
                "default_reasoning_effort": "low",
            }]),
        ):
            result = await collect_codex_reply("main", 7, {
                "home_memory": "", "ob_memory": "",
                "request_context": "", "personalization": "少用 emoji",
            }, [])
        self.assertEqual(result["text"], "好的")
        self.assertEqual(calls, [(
            serialize_model_input(model_input), "gpt-5.6-sol", "low", "少用 emoji",
        )])


class PersonalizationStaticTest(unittest.TestCase):
    def test_runtime_contract_is_not_in_the_static_prompt(self):
        self.assertNotIn("Runtime Contract", build_companion_instructions())

    def test_four_documents_are_not_registered_for_automatic_injection(self):
        from server.main import memory_service
        self.assertEqual(memory_service.home_files, [])
        self.assertFalse(hasattr(memory_service, "shared_file"))

    def test_settings_controls_match_html_so_login_script_can_initialize(self):
        # A removed settings control once crashed JS before the login listener bound.
        import re
        root = Path(__file__).resolve().parents[1]
        html = (root / "web/index.html").read_text(encoding="utf-8")
        source = (root / "web/src/30-settings.js").read_text(encoding="utf-8")
        ids = set(re.findall(r'id="([^"]+)"', html))
        selectors = set(re.findall(
            r'document\.querySelector\("#([A-Za-z][A-Za-z0-9_-]*)"\)',
            source,
        ))
        self.assertGreater(len(selectors), 40)
        bundle = (root / "web/app.js").read_text(encoding="utf-8")
        dynamic_ids = set(re.findall(r'\.id\s*=\s*"([A-Za-z][A-Za-z0-9_-]*)"', bundle))
        self.assertIn("liveReplyPreview", dynamic_ids)
        self.assertEqual(sorted(selectors - ids - dynamic_ids), [])
        self.assertIn('<template id="externalLoginTemplate">', html)
        self.assertIn('login.querySelector("form").addEventListener("submit"', bundle)

    def test_settings_ui_and_generated_bundle_are_consistent(self):
        root = Path(__file__).resolve().parents[1]
        html = (root / "web/index.html").read_text(encoding="utf-8")
        for name in ("personalizationForm", "personalizationText", "savePersonalization"):
            self.assertIn('id="' + name + '"', html)
        from scripts.build_web_app import build_text
        bundle = build_text()
        self.assertEqual((root / "web/app.js").read_text(encoding="utf-8"), bundle)
        self.assertIn("/app/settings/personalization", bundle)
