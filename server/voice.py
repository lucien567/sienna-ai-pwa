"""Lazy, shared voice-message synthesis and durable audio in Home's SQLite."""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from server.tts_providers import PRESETS, TTSError, elevenlabs_usage, list_tts_models, synthesize, validate_url
from server.voice_tags import TagLibrary
from server.voice_director import apply_tags, select_tags


VOICE_INSTRUCTIONS = """Optional extra voice actions are available in this conversation.
To add a voice bubble, append {"type":"voice","text":"..."} inside the trailing
<home-actions>[...]</home-actions> array. Audio is synthesized only after Sienna
clicks the voice bubble, so do not state or imply that she has already heard or
played it."""


class LegacyCacheChoice(TTSError):
    def __init__(self):
        super().__init__("已有历史音频，请选择播放已有音频或按当前配置重新生成。", 409)


def speech_text(text: str) -> str:
    text = re.sub(r"```[\s\S]*?```", " 代码块 ", text)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "链接", text)
    text = re.sub(r"[`*_~>#|]", "", text)
    text = re.sub(r"^\s*(?:[-+]|\d+[.)])\s+", "", text, flags=re.MULTILINE)
    return re.sub(r"\s+", " ", text).strip()


class VoiceService:
    def __init__(self, storage, settings_path: Path):
        self.storage = storage
        self.settings_path = settings_path
        self.tags = TagLibrary(settings_path.with_name("voice-tags.json"))
        self._settings_lock = threading.Lock()
        self._generation_lock = asyncio.Lock()
        self._tasks = {}
        self._initialized = False

    def _settings(self):
        if not self.settings_path.exists():
            return {"enabled": False, "daily_limit": 5, "default_id": "", "profiles": []}
        try:
            return json.loads(self.settings_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise TTSError("语音配置读取失败；请检查后端配置文件。", 503) from None

    def _initialize(self):
        if self._initialized:
            return
        self.storage.initialize()
        with self.storage._database() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS voice_audio (
                    id TEXT PRIMARY KEY,
                    message_id INTEGER REFERENCES messages(id) ON DELETE CASCADE,
                    mode TEXT NOT NULL,
                    text TEXT NOT NULL,
                    profile_id TEXT NOT NULL,
                    audio BLOB NOT NULL,
                    alignment TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS voice_daily_usage (
                    day TEXT PRIMARY KEY, attempts INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS voice_cache_keys (
                    cache_key TEXT PRIMARY KEY,
                    audio_id TEXT NOT NULL REFERENCES voice_audio(id) ON DELETE CASCADE
                );
            """)
            columns = {row[1] for row in db.execute("PRAGMA table_info(voice_audio)")}
            if "credits" not in columns:
                db.execute("ALTER TABLE voice_audio ADD COLUMN credits REAL")
            if "direction" not in columns:
                db.execute("ALTER TABLE voice_audio ADD COLUMN direction TEXT")
        self._initialized = True

    @staticmethod
    def _day():
        return datetime.now(timezone(timedelta(hours=8))).date().isoformat()

    def settings(self):
        config = self._settings()
        self._initialize()
        with self.storage._database() as db:
            row = db.execute("SELECT attempts FROM voice_daily_usage WHERE day = ?", (self._day(),)).fetchone()
        return {**config, "profiles": [{k: v for k, v in p.items() if k != "key"} | {"key_configured": bool(p.get("key"))} for p in config["profiles"]],
                "used_today": row[0] if row else 0, "presets": PRESETS}

    def update_settings(self, body):
        if not isinstance(body, dict):
            raise TTSError("语音设置格式不正确。")
        with self._settings_lock:
            config = self._settings()
            if "enabled" in body:
                if not isinstance(body["enabled"], bool):
                    raise TTSError("主动语音开关格式不正确。")
                config["enabled"] = body["enabled"]
            if "daily_limit" in body:
                limit = body["daily_limit"]
                if type(limit) is not int or not 0 <= limit <= 1000:
                    raise TTSError("每日上限应为 0–1000 的整数。")
                config["daily_limit"] = limit
            if "emotion_mode" in body:
                if not isinstance(body["emotion_mode"], str) or body["emotion_mode"] not in {"off", "auto", "manual"}: raise TTSError("情绪标签模式无效。")
                config["emotion_mode"] = body["emotion_mode"]
            if "emotion_tag" in body:
                if not isinstance(body["emotion_tag"], str) or len(body["emotion_tag"]) > 100: raise TTSError("情绪标签无效。")
                config["emotion_tag"] = body["emotion_tag"]
            if "profile" in body:
                incoming = body["profile"]
                if not isinstance(incoming, dict):
                    raise TTSError("服务配置格式不正确。")
                profile_id = incoming.get("id") or uuid.uuid4().hex
                old = next((p for p in config["profiles"] if p["id"] == profile_id), {})
                if incoming.get("id") and not old:
                    raise TTSError("服务配置不存在。", 404)
                profile = {k: str(incoming.get(k, old.get(k, ""))).strip() for k in ("name", "provider", "url", "model", "voice")}
                profile["key"] = str(incoming.get("key") or old.get("key") or "").strip()
                profile["id"] = profile_id
                if profile["provider"] not in PRESETS or not all(profile.values()):
                    raise TTSError("请填写名称、服务类型、API 地址、Key、模型和音色。")
                if any(len(v) > 2000 or "\n" in v or "\r" in v for v in profile.values()):
                    raise TTSError("服务配置字段过长或包含换行。")
                validate_url(profile["url"], profile["provider"])
                if profile["provider"] == "elevenlabs" and "{voice_id}" not in profile["url"]:
                    raise TTSError("ElevenLabs 地址需保留 {voice_id}，并使用 with-timestamps 接口。")
                unchanged = old and all(profile[k] == old.get(k) for k in ("provider", "url", "model", "voice", "key"))
                profile["revision"] = old.get("revision", "") if unchanged else uuid.uuid4().hex
                config["profiles"] = [p for p in config["profiles"] if p["id"] != profile_id] + [profile]
                if not config["default_id"]:
                    config["default_id"] = profile_id
            if "delete_id" in body:
                config["profiles"] = [p for p in config["profiles"] if p["id"] != body["delete_id"]]
                if config["default_id"] == body["delete_id"]:
                    config["default_id"] = config["profiles"][0]["id"] if config["profiles"] else ""
            if "default_id" in body:
                if not any(p["id"] == body["default_id"] for p in config["profiles"]):
                    raise TTSError("默认服务不存在。")
                config["default_id"] = body["default_id"]
            self.settings_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.settings_path.with_suffix(".json.tmp")
            temporary.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(self.settings_path)
        return self.settings()

    async def models(self, body):
        if not isinstance(body, dict):
            raise TTSError("模型查询参数不正确。")
        provider, profile_id, supplied_key = body.get("provider"), body.get("profile_id", ""), body.get("key", "")
        if not isinstance(provider, str) or provider not in PRESETS:
            raise TTSError("未知语音服务商。")
        if not isinstance(profile_id, str) or not isinstance(supplied_key, str) or len(profile_id) > 100 or len(supplied_key) > 2000:
            raise TTSError("模型查询参数不正确。")
        old = None
        if profile_id:
            old = next((p for p in self._settings()["profiles"] if p["id"] == profile_id and p["provider"] == provider), None)
            if old is None:
                raise TTSError("语音服务配置不存在或服务商不匹配。", 404)
        key = supplied_key.strip() or (old or {}).get("key", "")
        return await asyncio.to_thread(list_tts_models, provider, key)

    def instructions(self, conversation_id: str):
        config = self._settings()
        return VOICE_INSTRUCTIONS if (config["enabled"] and config["default_id"] and config["daily_limit"] > 0
                                      and not conversation_id.startswith("reading-")) else ""

    def decorate_reply(self, text: str, presentation: dict, conversation_id: str):
        """One saved reply/evidence ID, two visual bubbles; context sees both texts."""
        actions = presentation.get("actions", [])
        voice = next((a.get("text", "").strip() for a in actions if a.get("type") == "voice"), "")
        actions = [a for a in actions if a.get("type") != "voice"]
        result = {**presentation, "actions": actions} if presentation else {}
        comparable = lambda value: re.sub(r"\W+", "", value).casefold()
        if (voice and self.instructions(conversation_id) and len(voice) <= 300
                and comparable(voice) and comparable(voice) not in comparable(text)):
            result.update({"version": 1, "prose": text, "voice": {"text": voice}})
            # No second session or memory pipeline. Stored evidence includes exactly
            # the extra text shown in the voice bubble, even before it is played.
            return f"{text}\n\n{voice}", result
        return text, result

    def _message_text(self, message_id: int, mode: str):
        row = self.storage.message_by_id(message_id)
        if not row or row["role"] != "assistant" or row.get("reply_status") != "succeeded":
            raise TTSError("这条回复暂时不能播放。", 404)
        presentation = json.loads(row.get("presentation") or "{}")
        if mode == "extra":
            text = presentation.get("voice", {}).get("text", "")
        elif mode == "read":
            text = presentation.get("prose", row["text"])
        else:
            raise TTSError("未知语音类型。")
        text = speech_text(text)
        if not text or len(text) > 9500:
            raise TTSError("朗读内容为空或超过 9500 字，无法合成为一条语音。")
        return text

    def _cached(self, audio_id, include_audio=False):
        self._initialize()
        fields = "*" if include_audio else "id, message_id, mode, text, profile_id, alignment, credits, direction, created_at"
        with self.storage._database() as db:
            row = db.execute(f"SELECT {fields} FROM voice_audio WHERE id = ?", (audio_id,)).fetchone()
        return dict(row) if row else None

    @staticmethod
    def _public(row, cached=False):
        try:
            direction = json.loads(row.get("direction") or "null")
        except (TypeError, ValueError):
            direction = None
        return {"id": row["id"], "text": row["text"], "url": f"/relay/app/voice/audio/{row['id']}",
                "alignment_url": f"/relay/app/voice/audio/{row['id']}/alignment", "cached": cached,
                "credits_actual": row.get("credits") if not cached else None, "direction": direction}

    def _cache_lookup(self, key):
        self._initialize()
        with self.storage._database() as db:
            row = db.execute("SELECT audio_id FROM voice_cache_keys WHERE cache_key = ?", (key,)).fetchone()
        return self._cached(row[0]) if row else None

    async def generate(self, message_id=None, mode="read", profile_id=None, legacy_choice=""):
        text = "回来了？我在这里，慢慢说。" if mode == "preview" else self._message_text(message_id, mode)
        config = self._settings()
        profile = next((p for p in config["profiles"] if p["id"] == (profile_id or config["default_id"])), None)
        legacy_id = hashlib.sha256(f"{message_id}:{mode}:{text}".encode()).hexdigest()
        if not profile:
            self._initialize()
            with self.storage._database() as db:
                row = db.execute("SELECT id FROM voice_audio WHERE message_id = ? AND mode = ? AND text = ? ORDER BY created_at DESC, rowid DESC LIMIT 1", (message_id, mode, text)).fetchone()
            if row: return self._public(self._cached(row[0]), cached=True)
            legacy = self._cached(legacy_id) if mode != "preview" else None
            if legacy: return self._public(legacy, cached=True)
            raise TTSError("请先在设置 → 语音消息中配置默认 TTS 服务。")
        emotion = config.get("emotion_mode", "off") if profile["provider"] == "elevenlabs" and profile["model"] == "eleven_v3" else "off"
        try:
            tags = [t for t in self.tags.read() if t.get("enabled") and t.get("provider") == profile["provider"] and profile["model"] in t.get("models", [])] if emotion != "off" else []
        except TTSError:
            tags = []
        if emotion == "manual": tags = [t for t in tags if t["id"] == config.get("emotion_tag")]
        signature = {"message": message_id, "mode": mode, "text": text, "profile": {k: profile.get(k, "") for k in ("id", "revision", "provider", "url", "model", "voice")}, "emotion": emotion,
                     "tags": sorted((t["id"], t["tag"], t.get("semantic_id", "")) for t in tags), "version": 1}
        cache_key = hashlib.sha256(json.dumps(signature, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        cached = self._cache_lookup(cache_key)
        if cached:
            return self._public(cached, cached=True)
        # A legacy clip is reusable only if its profile was not edited since creation.
        legacy = self._cached(legacy_id) if mode != "preview" else None
        if legacy:
            created = datetime.strptime(legacy["created_at"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
            if emotion == "off" and legacy["profile_id"] == profile["id"] and self.settings_path.exists() and self.settings_path.stat().st_mtime < created:
                with self.storage._database() as db:
                    db.execute("INSERT OR IGNORE INTO voice_cache_keys VALUES (?, ?)", (cache_key, legacy_id))
                return self._public(legacy, cached=True)
            if legacy_choice == "old":
                return {**self._public(legacy, cached=True), "legacy": True}
            if legacy_choice != "new":
                raise LegacyCacheChoice()
        elif mode != "preview":
            with self.storage._database() as db:
                previous = db.execute("SELECT id FROM voice_audio WHERE message_id = ? AND mode = ? AND text = ? ORDER BY rowid DESC LIMIT 1", (message_id, mode, text)).fetchone()
            if previous:
                if legacy_choice == "old": return {**self._public(self._cached(previous[0]), cached=True), "legacy": True}
                if legacy_choice != "new": raise LegacyCacheChoice()
        if cache_key not in self._tasks:
            task = asyncio.create_task(self._generate(cache_key, message_id, mode, text, dict(profile), emotion, tags))
            self._tasks[cache_key] = task
            def finished(done):
                self._tasks.pop(cache_key, None)
                if not done.cancelled():
                    done.exception()  # Retrieve even if the browser disconnected.
            task.add_done_callback(finished)
        return await asyncio.shield(self._tasks[cache_key])

    async def _generate(self, cache_key, message_id, mode, text, profile, emotion, tags):
        async with self._generation_lock:
            cached = self._cache_lookup(cache_key)
            if cached:
                return self._public(cached, cached=True)
            config = self._settings()
            if mode != "preview" and self._message_text(message_id, mode) != text:
                raise TTSError("消息已变化，请重新打开语音。", 409)
            if mode == "extra":
                # Reserve before the billable request; uncertain failures remain counted.
                with self.storage._database() as db:
                    db.execute("BEGIN IMMEDIATE")
                    row = db.execute("SELECT attempts FROM voice_daily_usage WHERE day = ?", (self._day(),)).fetchone()
                    if (row[0] if row else 0) >= config["daily_limit"]:
                        raise TTSError("今天的主动语音生成额度已用完；已有音频仍可播放。", 429)
                    db.execute("INSERT INTO voice_daily_usage VALUES (?, 1) ON CONFLICT(day) DO UPDATE SET attempts = attempts + 1", (self._day(),))
            if emotion == "auto":
                conversation = []
                try:
                    if message_id is not None:
                        current = self.storage.message_by_id(message_id)
                        if current:
                            with self.storage._database() as db:
                                rows = db.execute("SELECT role, text FROM messages WHERE conversation_id = ? AND id <= ? AND (role = 'user' OR reply_status = 'succeeded') ORDER BY id", (current["conversation_id"], message_id)).fetchall()
                            conversation = [{"role": row["role"], "text": row["text"]} for row in rows]
                    direction_status, selected = await select_tags(text, tags, conversation)
                except Exception:
                    direction_status, selected = "fallback_service", []
            elif emotion == "manual" and tags:
                direction_status, selected = "manual", [{"id": tags[0]["id"], "offset": 0}]
            else:
                direction_status, selected = ("off" if emotion == "off" else "no_eligible_tags"), []
            allowed = {tag["id"]: tag for tag in tags}
            if direction_status not in {"auto", "manual", "fallback", "fallback_timeout", "fallback_parse", "fallback_invalid", "fallback_service", "off", "no_eligible_tags"} or not isinstance(selected, list) or any(
                not isinstance(item, dict) or set(item) != {"id", "offset"} or not isinstance(item.get("id"), str)
                or item["id"] not in allowed or type(item.get("offset")) is not int or not 0 <= item["offset"] <= len(text)
                for item in selected
            ) or (direction_status in {"fallback", "fallback_timeout", "fallback_parse", "fallback_invalid", "fallback_service", "off", "no_eligible_tags"} and selected):
                direction_status, selected = "fallback_invalid", []
            selected = sorted(selected, key=lambda item: item["offset"])
            spoken = apply_tags(text, selected, tags)
            direction = {"status": direction_status, "tags": [{"tag": allowed[item["id"]]["tag"], "offset": item["offset"],
                         "excerpt": text[max(0, item["offset"] - 16):min(len(text), item["offset"] + 24)]} for item in selected]}
            result = await synthesize(profile, spoken)
            audio_id = hashlib.sha256((cache_key + '\n' + spoken).encode()).hexdigest()
            if selected:
                # Tagged provider alignment refers to the request, not the original caption.
                result.characters = []
            if mode != "preview" and self._message_text(message_id, mode) != text:
                raise TTSError("合成期间消息已变化，请重新打开语音。", 409)
            alignment = json.dumps({"characters": result.characters, "source": result.source}, ensure_ascii=False)
            with self.storage._database() as db:
                db.execute("INSERT INTO voice_audio (id, message_id, mode, text, profile_id, audio, alignment, credits, direction) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                           (audio_id, message_id, mode, text, profile["id"], result.audio, alignment, result.credits, json.dumps(direction, ensure_ascii=False)))
                db.execute("INSERT INTO voice_cache_keys VALUES (?, ?)", (cache_key, audio_id))
            return self._public({"id": audio_id, "text": text, "credits": result.credits, "direction": json.dumps(direction, ensure_ascii=False)})

    def audio(self, audio_id, include_audio=True):
        row = self._cached(audio_id, include_audio=include_audio)
        if not row:
            raise TTSError("音频不存在。", 404)
        if row["message_id"] is not None and self._message_text(row["message_id"], row["mode"]) != row["text"]:
            raise TTSError("这段音频属于旧版本消息。", 404)
        return row


def voice_router(service: VoiceService):
    router = APIRouter(prefix="/relay/app/voice")

    @router.get("/settings")
    async def settings():
        return service.settings()

    @router.patch("/settings")
    async def update(request: Request):
        try:
            body = await request.json()
        except ValueError:
            raise TTSError("语音设置格式不正确。") from None
        return service.update_settings(body)

    @router.post("/models")
    async def models(request: Request):
        try:
            body = await request.json()
        except ValueError:
            raise TTSError("模型查询参数不正确。") from None
        return await service.models(body)

    @router.post("/messages/{message_id}/{mode}")
    async def generate(message_id: int, mode: str, legacy_choice: str = ""):
        if mode not in {"read", "extra"}:
            raise TTSError("未知语音类型。")
        if legacy_choice not in {"", "old", "new"}: raise TTSError("未知历史音频选择。")
        try:
            return await service.generate(message_id, mode, legacy_choice=legacy_choice)
        except LegacyCacheChoice as exc:
            return JSONResponse({"error": str(exc), "legacy_available": True}, status_code=409)

    @router.post("/preview/{profile_id}")
    async def preview(profile_id: str):
        return await service.generate(mode="preview", profile_id=profile_id)

    @router.get("/usage/{profile_id}")
    async def usage(profile_id: str):
        config = service._settings()
        profile = next((p for p in config["profiles"] if p["id"] == profile_id), None)
        if not profile or profile["provider"] != "elevenlabs": raise TTSError("仅支持查询 ElevenLabs 额度。", 404)
        return await asyncio.to_thread(elevenlabs_usage, profile["key"])

    @router.get("/tags")
    async def tags():
        return {"version": 1, "tags": service.tags.read()}

    @router.post("/tags")
    async def change_tags(request: Request):
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > 524288: raise TTSError("标签文件超过 512 KB。")
        try: body = json.loads(data)
        except ValueError: raise TTSError("标签 JSON 格式无效。") from None
        if not isinstance(body, dict): raise TTSError("标签请求格式无效。")
        if body.get("action") == "preview": return service.tags.preview(body.get("payload"), body.get("mode"))
        if body.get("action") == "import": return service.tags.apply_import(body.get("payload"), body.get("mode"), body.get("token"))
        return {"tags": service.tags.modify(body)}

    @router.get("/audio/{audio_id}/alignment")
    async def alignment(audio_id: str):
        row = service.audio(audio_id, include_audio=False)
        return JSONResponse({"id": audio_id, "text": row["text"], **json.loads(row["alignment"])}, headers={"Cache-Control": "private, no-store"})

    @router.get("/audio/{audio_id}")
    async def audio(audio_id: str, request: Request):
        data = service.audio(audio_id)["audio"]
        headers = {"Cache-Control": "private, no-store", "Accept-Ranges": "bytes"}
        requested = request.headers.get("range")
        if requested:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", requested)
            if not match or not any(match.groups()):
                return Response(status_code=416, headers={**headers, "Content-Range": f"bytes */{len(data)}"})
            left, right = match.groups()
            start = int(left) if left else max(0, len(data) - int(right))
            end = min(int(right), len(data) - 1) if left and right else len(data) - 1
            if start > end or start >= len(data):
                return Response(status_code=416, headers={**headers, "Content-Range": f"bytes */{len(data)}"})
            headers["Content-Range"] = f"bytes {start}-{end}/{len(data)}"
            return Response(data[start:end + 1], status_code=206, media_type="audio/mpeg", headers=headers)
        return Response(data, media_type="audio/mpeg", headers=headers)

    return router
