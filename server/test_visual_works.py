import asyncio
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from server.attachments import AttachmentStore
from server.events import EventHub
from server.storage import ChatStorage
from server.visual_works import Profile, VisualService, project_works, works
from server.model_input import provider_message_text


class VisualWorkTests(unittest.IsolatedAsyncioTestCase):
    async def test_generation_is_reserved_once_and_attached_to_original_reply(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            storage = ChatStorage(root / "test.db")
            service = VisualService(storage, AttachmentStore(root / "uploads"), EventHub())
            source = storage.save_message("main", "sienna", "codex", "user", "画一幅图", [])
            reply = storage.save_message("main", "lucien", "codex", "assistant", "好呀", [], reply_to_message_id=source["id"])
            profile = Profile(label="test", url="https://example.test/images/generations", model="test", key="secret")
            self.assertNotIn("key", service.configure(profile=profile)["items"][0])
            picture = io.BytesIO()
            Image.new("RGB", (5, 4)).save(picture, "PNG")
            with patch("server.visual_works.generate", return_value=(picture.getvalue(), "image/png")) as generate:
                first, second = await asyncio.gather(service.submit(source, "blue"), service.submit(source, "blue"))
                self.assertEqual(first["id"], second["id"])
                await asyncio.gather(*service.tasks)
                self.assertEqual(generate.call_count, 1)
            saved = storage.message_by_id(reply["id"])
            attachments = json.loads(saved["attachments"])
            self.assertEqual(len(attachments), 1)
            self.assertEqual(attachments[0]["generation_prompt"], "blue")
            self.assertEqual(service.status(source, first["id"])["status"], "succeeded")
            self.assertEqual(service.reference({**source, "id":reply["id"]}, reply["id"], 1)["mime"], "image/png")
            with self.assertRaises(ValueError):
                service.reference({**source, "conversation_id":"other", "id":reply["id"]}, reply["id"], 1)

    def test_projection_retains_source_reference_and_original(self):
        fence = chr(96) * 3
        text = f"before\n{fence}svg\n<svg/>\n{fence}\nafter"
        self.assertEqual(works(text), [("svg", "<svg/>\n")])
        projected = project_works(text, 42)
        self.assertIn("42:1", projected)
        self.assertNotIn("<svg", projected)
        row = {"id":42, "role":"assistant", "text":text}
        self.assertNotIn("<svg", provider_message_text(row))
        self.assertEqual(row["text"], text)

    async def test_history_read_appends_images_to_tool_continuation(self):
        import copy
        from server.capabilities import EXECUTE
        from server.integrations import LocalExecutor
        from server.space_context import SpaceContinuity

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            storage = ChatStorage(root / "test.db")
            attachments = AttachmentStore(root / "uploads")
            continuity = SpaceContinuity(storage, None)
            continuity.visual_service = VisualService(storage, attachments, EventHub())
            png = io.BytesIO()
            Image.new("RGB", (8, 8)).save(png, "PNG")
            picture = attachments.upload("old.png", "image/png", png.getvalue())
            old = storage.save_message("main", "sienna", "codex", "user", "图", [picture])
            current = storage.save_message("main", "sienna", "codex", "user", "再看", [])
            args = {"capability":"image.read","arguments":{"message_id":old["id"],"index":1}}
            for anthropic in (True, False):
                requests = []
                async def request(_url, *, body, **_kwargs):
                    requests.append(copy.deepcopy(body))
                    if len(requests) == 1:
                        if anthropic:
                            return {"content":[{"type":"tool_use","id":"1","name":EXECUTE,"input":args}]}
                        return {"choices":[{"message":{"tool_calls":[{"id":"1","type":"function","function":{"name":EXECUTE,"arguments":json.dumps(args)}}]}}]}
                    return {"content":[{"type":"text","text":"看到了"}]} if anthropic else {"choices":[{"message":{"content":"看到了"}}]}
                executor = LocalExecutor(storage, root / "settings.json", {}, request=request, space_continuity=continuity)
                body = {"system":"fixed", "messages":[{"role":"user","content":[{"type":"text","text":"history","cache_control":{"type":"ephemeral"}}]}]} if anthropic else {"messages":[{"role":"system","content":"fixed"},{"role":"user","content":"history"}]}
                await executor._api_native_roundtrips("https://mock.test", {}, body, anthropic, current_message_id=current["id"], vision_remaining=1)
                self.assertEqual(requests[0]["tools"], requests[1]["tools"])
                self.assertEqual(requests[0]["messages"], requests[1]["messages"][:len(requests[0]["messages"])])
                payload = requests[1]["messages"][-1]["content"]
                self.assertEqual(payload[0]["content"][-1]["type"] if anthropic else payload[0]["type"], "image" if anthropic else "image_url")
