import asyncio
import json
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from server.attachments import AttachmentStore
from server.auth import RelayAuth, RelayAuthMiddleware
from server.events import EventHub
from server.reading import ReadingLibrary
from server.replies import ReplyCoordinator, public_message
from server.space_context import SpaceContinuity
from server.storage import ChatStorage
from server.test_auth import asgi_request
from server.test_replies import FakeExecutor, FakeMemory
from server.tts_providers import Speech, TTSError, _cosyvoice, _http_speech
from server.voice import VOICE_INSTRUCTIONS, VoiceService, voice_router


class VoiceTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.storage = ChatStorage(root / "relay.db")
        self.service = VoiceService(self.storage, root / "tts-settings.json")
        self.space = SpaceContinuity(self.storage, ReadingLibrary(self.storage.path))
        self.profile = {"name": "Test", "provider": "moss", "url": "https://example.test/v1/audio/speech",
                        "key": "test-secret", "model": "test-model", "voice": "test-voice"}

    def tearDown(self):
        self.temp.cleanup()


    async def test_models_keep_keys_private_and_offer_provider_specific_choices(self):
        result = await self.service.models({"provider": "minimax"})
        self.assertEqual(result["source"], "preset")
        self.assertIn("speech-2.8-hd", [item["id"] for item in result["models"]])
        self.assertNotIn("key", result)
        profile_id = self.configure()
        with patch("server.voice.list_tts_models", return_value={
            "models": [{"id": "eleven_v3", "name": "Eleven v3"}], "source": "live",
        }) as loader:
            self.service.update_settings({"profile": {
                **self.profile, "id": profile_id, "provider": "elevenlabs",
                "url": "https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/with-timestamps",
            }})
            models = await self.service.models({"provider": "elevenlabs", "profile_id": profile_id})
            self.assertEqual(models["models"][0]["id"], "eleven_v3")
            loader.assert_called_once_with("elevenlabs", "test-secret")
        with self.assertRaises(TTSError):
            await self.service.models({"provider": "elevenlabs", "profile_id": profile_id + "missing"})
        with self.assertRaises(TTSError):
            await self.service.models({"provider": "elevenlabs"})

    def test_elevenlabs_model_list_filters_tts_and_does_not_echo_secrets(self):
        from server.tts_providers import list_tts_models
        import io
        payload = json.dumps([
            {"model_id": "eleven_v3", "name": "Eleven v3", "can_do_text_to_speech": True},
            {"model_id": "only_stt", "can_do_text_to_speech": False},
        ]).encode("utf-8")
        response = io.BytesIO(payload)
        class Client:
            def open(self, request, timeout):
                self.request = request
                return response
        client = Client()
        with patch("server.tts_providers.build_opener", return_value=client):
            models = list_tts_models("elevenlabs", "private-key")
        self.assertEqual(models["source"], "live")
        self.assertEqual([model["id"] for model in models["models"]], ["eleven_v3"])
        self.assertEqual(client.request.full_url, "https://api.elevenlabs.io/v1/models")
        self.assertNotIn("private-key", json.dumps(models))

    def test_voice_prompt_only_keeps_protocol_and_click_semantics(self):
        self.assertIn('"type":"voice"', VOICE_INSTRUCTIONS)
        self.assertIn("clicks the voice bubble", VOICE_INSTRUCTIONS)
        self.assertNotIn("300", VOICE_INSTRUCTIONS)
        self.assertNotIn("duplicate", VOICE_INSTRUCTIONS)
        self.assertNotIn("exactly one", VOICE_INSTRUCTIONS)

    def configure(self, limit=1):
        settings = self.service.update_settings({"profile": self.profile, "enabled": True, "daily_limit": limit})
        return settings["profiles"][0]["id"]

    def reply(self, normal="我在。", extra="过来坐一会儿。"):
        clean, presentation = self.space.present_reply(normal + '<home-actions>' + json.dumps([{"type": "voice", "text": extra}], ensure_ascii=False) + '</home-actions>')
        stored, presentation = self.service.decorate_reply(clean, presentation, "main")
        return self.storage.save_message("main", "lucien", "codex", "assistant", stored, [], presentation=presentation)

    async def test_lazy_generation_shared_cache_cap_and_cascade(self):
        self.configure()
        first, second = self.reply(), self.reply(extra="再靠近一点。")
        self.assertEqual(public_message(first)["text"], "我在。")
        self.assertEqual(public_message(first)["meta"]["presentation"]["voice"]["text"], "过来坐一会儿。")
        self.assertIn("过来坐一会儿。", self.storage.history("main", 0, 20)[0]["text"])
        self.assertEqual(self.service.settings()["used_today"], 0)
        synthesis = AsyncMock(return_value=Speech(b"fake-mp3"))
        with patch("server.voice.synthesize", synthesis):
            one, duplicate = await asyncio.gather(self.service.generate(first["id"], "extra"), self.service.generate(first["id"], "extra"))
            self.assertEqual(one["id"], duplicate["id"])
            synthesis.assert_awaited_once()
            self.assertEqual(self.service.settings()["used_today"], 1)
            with self.assertRaisesRegex(TTSError, "额度"):
                await self.service.generate(second["id"], "extra")
            read = await self.service.generate(first["id"], "read")
            self.assertNotEqual(read["id"], one["id"])
            self.assertEqual(synthesis.await_count, 2)
            self.service.update_settings({"delete_id": self.service.settings()["default_id"], "enabled": False})
            self.assertEqual((await self.service.generate(first["id"], "extra"))["id"], one["id"])
            self.assertEqual(self.service.audio(one["id"])["audio"], b"fake-mp3")
        self.storage.delete_conversation("main")
        with self.assertRaises(TTSError):
            self.service.audio(one["id"])

    async def test_config_keys_never_returned_and_edits_keep_keys(self):
        profile_id = self.configure()
        shown = self.service.settings()
        self.assertNotIn("test-secret", json.dumps(shown))
        self.assertTrue(shown["profiles"][0]["key_configured"])
        edit = dict(self.profile, id=profile_id, key="", name="Edited")
        self.service.update_settings({"profile": edit})
        self.assertEqual(self.service._settings()["profiles"][0]["key"], "test-secret")
        with self.assertRaises(TTSError):
            self.service.update_settings({"profile": dict(self.profile, url="http://remote.test/path")})

    async def test_failed_billable_attempt_reserved_and_duplicate_voice_rejected(self):
        self.configure()
        same = self.reply(normal="我在。", extra="我在。")
        self.assertNotIn("voice", public_message(same)["meta"].get("presentation", {}))
        row = self.reply()
        with patch("server.voice.synthesize", AsyncMock(side_effect=TTSError("failed", 502))):
            with self.assertRaises(TTSError):
                await self.service.generate(row["id"], "extra")
            self.assertEqual(self.service.settings()["used_today"], 1)

    async def test_message_regenerated_during_synthesis_does_not_attach_old_audio(self):
        self.configure()
        row = self.reply()
        async def change_message(*_):
            self.storage.update_reply(row["id"], "新版", "succeeded", None, presentation={})
            return Speech(b"old")
        with patch("server.voice.synthesize", change_message):
            with self.assertRaises(TTSError):
                await self.service.generate(row["id"], "extra")

    def test_http_provider_requests_and_alignment_contracts(self):
        for provider in ("moss", "openai", "fish", "minimax", "elevenlabs"):
            profile = dict(self.profile, provider=provider, url="https://example.test/{voice_id}")
            captured = []
            def request(url, headers, body):
                captured.append((url, headers, body))
                if provider == "elevenlabs":
                    return json.dumps({"audio_base64": "bXAz", "alignment": {"characters": ["你"],
                        "character_start_times_seconds": [0.1], "character_end_times_seconds": [0.3]}}).encode(), "application/json", "0.5"
                if provider == "minimax":
                    return json.dumps({"data": {"audio": "6d7033"}, "base_resp": {"status_code": 0}}).encode(), "application/json", None
                return b"mp3", "audio/mpeg", None
            with self.subTest(provider=provider), patch("server.tts_providers._request", request):
                result = _http_speech(profile, "你")
                self.assertEqual(result.audio, b"mp3")
                if provider == "moss": self.assertEqual(captured[0][2]["voice_id"], "test-voice")
                if provider == "fish": self.assertEqual(captured[0][1]["model"], "test-model")
                if provider == "elevenlabs": self.assertEqual(result.characters[0]["start"], 0.1)
                if provider == "elevenlabs": self.assertEqual(result.credits, 0.5)

    async def test_cosyvoice_handshake_audio_and_real_word_times(self):
        class FakeSocket:
            def __init__(self): self.sent = []; self.index = 0
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False
            async def send(self, text): self.sent.append(json.loads(text))
            def __aiter__(self): return self
            async def __anext__(self):
                task = self.sent[0]["header"]["task_id"]
                events = [
                    {"header": {"task_id": task, "event": "task-started"}},
                    b"mp3",
                    {"header": {"task_id": task, "event": "result-generated"}, "payload": {"output": {
                        "type": "sentence-end", "sentence": {"index": 0, "words": [{"text": "你", "begin_time": 120, "end_time": 370}]}}}},
                    {"header": {"task_id": task, "event": "task-finished"}},
                ]
                if self.index >= len(events): raise StopAsyncIteration
                event = events[self.index]; self.index += 1
                return event if isinstance(event, bytes) else json.dumps(event)
        socket = FakeSocket()
        modules = {name: types.ModuleType(name) for name in ("websockets", "websockets.asyncio", "websockets.asyncio.client")}
        modules["websockets.asyncio.client"].connect = lambda *a, **kw: socket
        with patch.dict("sys.modules", modules):
            result = await _cosyvoice(dict(self.profile, url="wss://example.test", provider="cosyvoice"), "你")
        self.assertEqual(result.audio, b"mp3")
        self.assertEqual(result.characters, [{"text": "你", "start": 0.12, "end": 0.37}])
        self.assertEqual([item["header"]["action"] for item in socket.sent], ["run-task", "continue-task", "finish-task"])

    async def test_reply_coordinator_uses_existing_history_and_memory_path(self):
        self.configure()
        calls = []
        async def codex_reply(conversation, message, external, attachments=()):
            calls.append(external)
            return {"text": '我在。<home-actions>[{"type":"voice","text":"过来坐一会儿。"}]</home-actions>'}
        memory = FakeMemory()
        coordinator = ReplyCoordinator(self.storage, AttachmentStore(Path(self.temp.name) / "uploads", 1024), EventHub(),
            memory, FakeExecutor(), codex_reply, present_reply=self.space.present_reply, voice_service=self.service)
        await coordinator.submit("main", "sienna", "codex", "codex", "你好", [])
        await asyncio.wait_for(coordinator.wait_idle("main"), 3)
        self.assertIn("Optional extra voice actions", calls[0]["application_context"])
        rows = self.storage.history("main", 0, 10)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[-1]["text"], "我在。\n\n过来坐一会儿。")
        self.assertEqual(public_message(rows[-1])["text"], "我在。")
        self.assertEqual(memory.interactions[-1]["assistant_text"], rows[-1]["text"])
        self.assertEqual(self.service.settings()["used_today"], 0)

    async def test_voice_endpoints_require_auth_and_support_byte_ranges(self):
        self.configure()
        row = self.reply()
        with patch("server.voice.synthesize", AsyncMock(return_value=Speech(b"abcdef"))):
            saved = await self.service.generate(row["id"], "extra")
        app = FastAPI()
        app.add_middleware(RelayAuthMiddleware, auth=RelayAuth("test-relay-secret"))
        app.include_router(voice_router(self.service))
        @app.exception_handler(TTSError)
        async def on_error(request: Request, error: TTSError):
            return JSONResponse({"error": str(error)}, status_code=error.status)
        self.assertEqual((await asgi_request(app, "GET", saved["url"])).status_code, 401)
        headers = {"authorization": "Bearer test-relay-secret", "range": "bytes=1-3"}
        result = await asgi_request(app, "GET", saved["url"], headers=headers)
        self.assertEqual(result.status_code, 206)
        self.assertEqual(result.body, b"bcd")
        self.assertEqual(result.headers["content-range"], "bytes 1-3/6")
        settings = await asgi_request(app, "GET", "/relay/app/voice/settings", headers=headers)
        self.assertNotIn("test-secret", settings.text)

    async def test_actual_app_registers_voice_api_and_caption_module(self):
        from server.main import app, relay_auth, voice_service
        with patch.object(relay_auth, "_secret", "voice-test-relay"), patch.object(voice_service, "settings", return_value={"enabled": False}):
            result = await asgi_request(app, "GET", "/relay/app/voice/settings", headers={"authorization": "Bearer voice-test-relay"})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json(), {"enabled": False})
        module = await asgi_request(app, "GET", "/vendor/nest-voice-captions/caption-core.mjs")
        self.assertEqual(module.status_code, 200)
        self.assertIn("javascript", module.headers["content-type"])


if __name__ == "__main__":
    unittest.main()
