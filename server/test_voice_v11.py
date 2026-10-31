import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from urllib.error import HTTPError

from server.storage import ChatStorage
from server.tts_providers import Speech, TTSError, elevenlabs_usage
from server.voice import LegacyCacheChoice, VoiceService
from server.voice_director import apply_tags, select_tags
from server.voice_tags import TagLibrary


class VoiceV11Test(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.library = TagLibrary(self.root / "tags.json")
        self.service = VoiceService(ChatStorage(self.root / "relay.db"), self.root / "tts-settings.json")

    def tearDown(self): self.tmp.cleanup()

    def profile(self):
        result = self.service.update_settings({"profile": {"name": "test", "provider": "elevenlabs", "url": "https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/with-timestamps", "key": "fake-key", "model": "eleven_v3", "voice": "voice-a"}})
        return result["profiles"][0]

    def test_builtin_provenance_and_import_guard(self):
        items = self.library.read()
        self.assertEqual(sum(t["source"] == "official_example" for t in items), 108)
        self.assertEqual(sum(t["source"] == "historical_candidate" for t in items), 8)
        self.assertTrue(all(t["verification_status"] == "untested" for t in items))
        self.assertEqual(next(t for t in items if t["tag"] == "[whispers]")["display_name_zh"], "耳语")
        self.assertTrue(all("\ufffd" not in t["display_name_zh"] and "\ufffd" not in t["category"] for t in items))
        self.assertFalse(any(t["enabled"] for t in items if t["source"] == "historical_candidate" or t["tag"] in {"[x accent]", "[clapping]", "[explosion]", "[gunshot]"}))
        backup = {"version": 1, "tags": items}
        preview = self.library.preview(backup, "restore")
        self.assertEqual(preview["counts"]["duplicate"], 116)
        self.library.apply_import(backup, "restore", preview["token"])
        self.assertEqual(len(self.library.read()), 116)
        forged = {**items[0], "api_key": "do-not-import"}
        bad = self.library.preview({"version": 1, "tags": [forged]}, "merge")
        self.assertEqual(bad["counts"]["invalid"], 1)
        self.assertNotIn("do-not-import", json.dumps(bad))
        with self.assertRaises(TTSError): self.library.modify({"action": "delete", "id": items[0]["id"]})
        with self.assertRaises(TTSError): self.library.modify({"action": "save", "item": {**items[0], "verification_status": "user_verified"}})
        updated = self.library.modify({"action": "save", "item": {**items[0], "verification_status": "user_verified", "verified_model": "eleven_v3", "verified_voice_id": "voice-a"}})
        self.assertEqual(next(t for t in updated if t["id"] == items[0]["id"])["verified_voice_id"], "voice-a")

    def test_repair_saved_builtin_labels_without_overwriting_user_state(self):
        original = self.library.read()
        saved = [dict(t) for t in original]
        saved[0].update(display_name_zh="\ufffd\ufffd", category="\ufffd", enabled=True,
                        verification_status="user_verified", verified_model="eleven_v3", verified_voice_id="voice-a")
        saved[1].update(display_name_zh="\ufffd", category="自定义分类", enabled=True)
        self.library.path.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
        before = self.library.path.read_bytes()
        repaired = self.library.read()
        self.assertEqual(repaired[0]["display_name_zh"], original[0]["display_name_zh"])
        self.assertEqual(repaired[0]["category"], original[0]["category"])
        self.assertEqual(repaired[0]["verified_voice_id"], "voice-a")
        self.assertTrue(repaired[0]["enabled"])
        self.assertEqual(repaired[1]["category"], "自定义分类")
        self.assertEqual(self.library.path.read_bytes(), before)

    def test_import_preview_then_restore_preserves_builtin_definition(self):
        original = self.library.read()[0]
        changed = {**original, "enabled": not original["enabled"], "display_name_zh": "tampered"}
        payload = {"version": 1, "tags": [changed]}
        preview = self.library.preview(payload, "restore")
        self.library.apply_import(payload, "restore", preview["token"])
        after = self.library.read()[0]
        self.assertEqual(after["display_name_zh"], original["display_name_zh"])
        self.assertNotEqual(after["enabled"], original["enabled"])
        with self.assertRaises(TTSError): self.library.apply_import(payload, "restore", preview["token"])

    def test_quota_and_permission_errors_do_not_expose_key(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, limit): return json.dumps({"character_count": 25, "character_limit": 100, "next_character_count_reset_unix": 123}).encode()
        class Opener:
            def open(self, request, timeout): return Response()
        with patch("server.tts_providers.build_opener", return_value=Opener()):
            self.assertEqual(elevenlabs_usage("secret"), {"used": 25, "limit": 100, "remaining": 75, "reset": 123})
        with patch("server.tts_providers.build_opener") as opener:
            opener.return_value.open.side_effect = HTTPError("https://example", 403, "forbidden", {}, None)
            with self.assertRaises(TTSError) as error: elevenlabs_usage("secret")
            self.assertIn("权限", str(error.exception))
            self.assertNotIn("secret", str(error.exception))

    async def test_cache_distinguishes_profile_and_tag_mode_without_repeated_synthesis(self):
        profile = self.profile()
        row = self.service.storage.save_message("main", "lucien", "codex", "assistant", "你好", [])
        synth = AsyncMock(return_value=Speech(b"mp3", credits=2.5))
        with patch("server.voice.synthesize", synth):
            first = await self.service.generate(row["id"], "read")
            again = await self.service.generate(row["id"], "read")
            self.assertEqual(first["credits_actual"], 2.5)
            self.assertTrue(again["cached"])
            self.assertEqual(first["id"], again["id"])
            self.service.update_settings({"profile": {**profile, "key": "", "voice": "voice-b"}})
            with self.assertRaises(LegacyCacheChoice): await self.service.generate(row["id"], "read")
            self.assertEqual((await self.service.generate(row["id"], "read", legacy_choice="old"))["id"], first["id"])
            second = await self.service.generate(row["id"], "read", legacy_choice="new")
            self.assertNotEqual(first["id"], second["id"])
            tag = next(t for t in self.service.tags.read() if t["tag"] == "[whispers]")
            self.service.update_settings({"emotion_mode": "manual", "emotion_tag": tag["id"]})
            third = await self.service.generate(row["id"], "read", legacy_choice="new")
            self.assertNotEqual(second["id"], third["id"])
            self.assertEqual(third["direction"]["status"], "manual")
            self.assertEqual(third["direction"]["tags"][0]["tag"], "[whispers]")
            self.assertEqual(synth.await_args_list[-1].args[1], "[whispers] 你好")
            self.assertEqual(self.service.storage.message_by_id(row["id"])["text"], "你好")
            self.assertEqual(json.loads(self.service.audio(third["id"])["alignment"])["characters"], [])
            self.assertEqual((await self.service.generate(row["id"], "read"))["id"], third["id"])
            changed = {**tag, "category": "新的分类"}
            backup = {"version": 1, "tags": [changed]}
            preview = self.service.tags.preview(backup, "restore")
            self.service.tags.apply_import(backup, "restore", preview["token"])
            self.assertEqual((await self.service.generate(row["id"], "read"))["id"], third["id"])
            self.assertEqual(synth.await_count, 3)

    async def test_auto_director_receives_only_enabled_applicable_tags(self):
        self.profile()
        self.service.update_settings({"emotion_mode": "auto"})
        row = self.service.storage.save_message("main", "lucien", "codex", "assistant", "你好", [])
        director = AsyncMock(return_value=("auto", []))
        with patch("server.voice.select_tags", director), patch("server.voice.synthesize", AsyncMock(return_value=Speech(b"mp3"))):
            await self.service.generate(row["id"], "read")
        candidates = director.await_args.args[1]
        self.assertTrue(candidates)
        self.assertTrue(all(t["enabled"] and t["provider"] == "elevenlabs" and "eleven_v3" in t["models"] for t in candidates))

    async def test_ambiguous_legacy_cache_requires_choice_without_new_charge(self):
        import hashlib
        profile = self.profile()
        row = self.service.storage.save_message("main", "lucien", "codex", "assistant", "你好", [])
        self.service._initialize()
        key = hashlib.sha256(f"{row['id']}:read:你好".encode()).hexdigest()
        with self.service.storage._database() as db:
            db.execute("INSERT INTO voice_audio (id,message_id,mode,text,profile_id,audio,alignment,created_at) VALUES (?,?,?,?,?,?,?,?)", (key, row["id"], "read", "你好", profile["id"], b"old", "{}", "2000-01-01 00:00:00"))
        synth = AsyncMock(return_value=Speech(b"new"))
        with patch("server.voice.synthesize", synth):
            with self.assertRaises(LegacyCacheChoice): await self.service.generate(row["id"], "read")
            old = await self.service.generate(row["id"], "read", legacy_choice="old")
            self.assertTrue(old["legacy"])
            self.assertIsNone(old["direction"])
            synth.assert_not_awaited()
            new = await self.service.generate(row["id"], "read", legacy_choice="new")
            self.assertNotEqual(old["id"], new["id"])
            self.assertTrue((await self.service.generate(row["id"], "read"))["cached"])
            synth.assert_awaited_once()

    async def test_director_rejects_unlisted_tags_and_invalid_offsets(self):
        tag = {"id": "ok", "tag": "[whispers]", "semantic_id": "WHISPER"}
        class Event:
            def __init__(self, kind, text=""): self.kind, self.text = kind, text
        async def events(*args, **kwargs):
            yield Event("text_delta", '[{"id":"invented","offset":0}]')
            yield Event("completed")
        with patch("server.voice_director._codex_events", events), patch("server.voice_director.build_memory_writer_command", return_value=[]):
            self.assertEqual(await select_tags("你好", [tag]), ("fallback_invalid", []))
        captured = {}
        async def valid_events(*args, **kwargs):
            captured.update(kwargs)
            yield Event("text_delta", '[{"id":"ok","offset":0}]')
            yield Event("completed")
        with patch("server.voice_director._codex_events", valid_events), patch("server.voice_director.build_memory_writer_command", return_value=[]):
            self.assertEqual(await select_tags("你好", [tag]), ("auto", [{"id": "ok", "offset": 0}]))
        self.assertEqual(captured["reasoning_effort"], "low")
        self.assertEqual(apply_tags("你好", [{"id": "ok", "offset": 1}], [tag]), "你[whispers] 好")

    async def test_director_records_timeout_parse_and_service_failures(self):
        tag = {"id": "ok", "tag": "[whispers]", "semantic_id": "WHISPER"}
        class Event:
            def __init__(self, kind, text=""): self.kind, self.text = kind, text
        async def timeout(*args, **kwargs):
            if False: yield
            raise TimeoutError
        async def bad_json(*args, **kwargs):
            yield Event("text_delta", "not json")
            yield Event("completed")
        async def service_error(*args, **kwargs):
            if False: yield
            raise RuntimeError("unavailable")
        for events, status in ((timeout, "fallback_timeout"), (bad_json, "fallback_parse"), (service_error, "fallback_service")):
            with patch("server.voice_director._codex_events", events), patch("server.voice_director.build_memory_writer_command", return_value=[]):
                self.assertEqual(await select_tags("你好", [tag]), (status, []))

    async def test_director_accepts_many_tags_at_arbitrary_and_repeated_offsets(self):
        tag = {"id": "ok", "tag": "[whispers]", "semantic_id": "WHISPER"}
        choices = [{"id": "ok", "offset": n} for n in (1, 1, 2, 3, 4)]
        class Event:
            def __init__(self, kind, text=""): self.kind, self.text = kind, text
        async def events(*args, **kwargs):
            yield Event("text_delta", json.dumps(choices))
            yield Event("completed")
        with patch("server.voice_director._codex_events", events), patch("server.voice_director.build_memory_writer_command", return_value=[]):
            self.assertEqual(await select_tags("你好啊朋友", [tag], [{"role": "user", "text": "前文"}]), ("auto", choices))
        self.assertEqual(apply_tags("你好", choices[:2], [tag]), "你[whispers] [whispers] 好")

    async def test_actual_direction_is_saved_with_audio_and_full_prior_conversation(self):
        self.profile(); self.service.update_settings({"emotion_mode": "auto"})
        storage = self.service.storage
        storage.save_message("main", "sienna", "codex", "user", "前文", [])
        storage.save_message("main", "lucien", "codex", "assistant", "先前的回答", [])
        row = storage.save_message("main", "lucien", "codex", "assistant", "你好啊朋友", [])
        storage.save_message("main", "sienna", "codex", "user", "后来的消息", [])
        ids = [t["id"] for t in self.service.tags.read() if t["enabled"] and t["provider"] == "elevenlabs"]
        selections = [{"id": ids[i % len(ids)], "offset": n} for i, n in enumerate((4, 1, 1, 3, 2))]
        director = AsyncMock(return_value=("auto", selections))
        synth = AsyncMock(return_value=Speech(b"mp3"))
        with patch("server.voice.select_tags", director), patch("server.voice.synthesize", synth):
            result = await self.service.generate(row["id"], "read")
            self.assertEqual(result["direction"]["status"], "auto")
            self.assertEqual(len(result["direction"]["tags"]), 5)
            passed = director.await_args.args[2]
            self.assertEqual([r["text"] for r in passed], ["前文", "先前的回答", "你好啊朋友"])
            allowed = {t["id"]: t for t in director.await_args.args[1]}
            expected = apply_tags("你好啊朋友", selections, list(allowed.values()))
            self.assertEqual(synth.await_args.args[1], expected)
            ordered = sorted(selections, key=lambda x: x["offset"])
            self.assertEqual([x["tag"] for x in result["direction"]["tags"]], [allowed[x["id"]]["tag"] for x in ordered])
            self.assertEqual(storage.message_by_id(row["id"])["text"], "你好啊朋友")
            cached = await self.service.generate(row["id"], "read")
            self.assertTrue(cached["cached"])
            self.assertEqual(cached["direction"], result["direction"])
            synth.assert_awaited_once()

    async def test_empty_decision_and_failed_director_are_recorded_separately(self):
        self.profile(); self.service.update_settings({"emotion_mode": "auto"})
        for index, (decision, expected) in enumerate([(("auto", []), "auto"), (("fallback_timeout", []), "fallback_timeout")]):
            row = self.service.storage.save_message("main", "lucien", "codex", "assistant", f"原文{index}", [])
            synth = AsyncMock(return_value=Speech(b"mp3"))
            with patch("server.voice.select_tags", AsyncMock(return_value=decision)), patch("server.voice.synthesize", synth):
                result = await self.service.generate(row["id"], "read")
            self.assertEqual(result["direction"], {"status": expected, "tags": []})
            self.assertEqual(synth.await_args.args[1], f"原文{index}")

    def test_existing_audio_schema_gains_nullable_direction_without_changing_audio(self):
        storage = ChatStorage(self.root / "old.db"); storage.initialize()
        with storage._database() as db:
            db.execute("CREATE TABLE voice_audio (id TEXT PRIMARY KEY, message_id INTEGER, mode TEXT, text TEXT, profile_id TEXT, audio BLOB, alignment TEXT, credits REAL, created_at TEXT)")
            db.execute("INSERT INTO voice_audio VALUES ('old', NULL, 'preview', 'hello', 'p', ?, '{}', NULL, '2026-01-01 00:00:00')", (b"old-audio",))
        service = VoiceService(storage, self.root / "old-settings.json")
        record = service.audio("old")
        self.assertEqual(record["audio"], b"old-audio")
        self.assertIsNone(service._public(record, cached=True)["direction"])


if __name__ == "__main__": unittest.main()
