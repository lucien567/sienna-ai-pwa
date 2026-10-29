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

from server.tts_providers import PRESETS, TTSError, synthesize, validate_url


VOICE_INSTRUCTIONS = """Sienna has enabled optional extra voice messages. When this conversation
naturally calls for it, you may add ONE short, independent spoken sentence (at most
300 characters) alongside your normal written reply. Do not repeat or summarize
the written reply, and do not add voice on a schedule or on every turn. Write the
normal reply first. Add {"type":"voice","text":"the extra spoken sentence"} to
the trailing <home-actions>[...]</home-actions> array, alongside any other home
actions. This creates a silent voice bubble; audio is synthesized only if Sienna
clicks it. Do not claim that she heard or played it. This does not change memory,
tool, or confirmation rules. If no extra sentence is appropriate, omit it."""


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
            """)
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
                profile["revision"] = uuid.uuid4().hex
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
        fields = "*" if include_audio else "id, message_id, mode, text, profile_id, alignment"
        with self.storage._database() as db:
            row = db.execute(f"SELECT {fields} FROM voice_audio WHERE id = ?", (audio_id,)).fetchone()
        return dict(row) if row else None

    @staticmethod
    def _public(row):
        return {"id": row["id"], "text": row["text"], "url": f"/relay/app/voice/audio/{row['id']}",
                "alignment_url": f"/relay/app/voice/audio/{row['id']}/alignment"}

    async def generate(self, message_id=None, mode="read", profile_id=None):
        text = "回来了？我在这里，慢慢说。" if mode == "preview" else self._message_text(message_id, mode)
        config = self._settings()
        profile = next((p for p in config["profiles"] if p["id"] == (profile_id or config["default_id"])), None)
        identity = f"{message_id}:{mode}:{text}"
        if mode == "preview":
            identity += f":{profile_id}:{profile.get('revision', '') if profile else ''}"
        audio_id = hashlib.sha256(identity.encode()).hexdigest()
        cached = self._cached(audio_id)
        if cached:
            return self._public(cached)
        if not profile:
            raise TTSError("请先在设置 → 语音消息中配置默认 TTS 服务。")
        if audio_id not in self._tasks:
            task = asyncio.create_task(self._generate(audio_id, message_id, mode, text, dict(profile)))
            self._tasks[audio_id] = task
            def finished(done):
                self._tasks.pop(audio_id, None)
                if not done.cancelled():
                    done.exception()  # Retrieve even if the browser disconnected.
            task.add_done_callback(finished)
        return await asyncio.shield(self._tasks[audio_id])

    async def _generate(self, audio_id, message_id, mode, text, profile):
        async with self._generation_lock:
            cached = self._cached(audio_id)
            if cached:
                return self._public(cached)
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
            result = await synthesize(profile, text)
            if mode != "preview" and self._message_text(message_id, mode) != text:
                raise TTSError("合成期间消息已变化，请重新打开语音。", 409)
            alignment = json.dumps({"characters": result.characters, "source": result.source}, ensure_ascii=False)
            with self.storage._database() as db:
                db.execute("INSERT INTO voice_audio (id, message_id, mode, text, profile_id, audio, alignment) VALUES (?, ?, ?, ?, ?, ?, ?)",
                           (audio_id, message_id, mode, text, profile["id"], result.audio, alignment))
            return self._public({"id": audio_id, "text": text})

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

    @router.post("/messages/{message_id}/{mode}")
    async def generate(message_id: int, mode: str):
        if mode not in {"read", "extra"}:
            raise TTSError("未知语音类型。")
        return await service.generate(message_id, mode)

    @router.post("/preview/{profile_id}")
    async def preview(profile_id: str):
        return await service.generate(mode="preview", profile_id=profile_id)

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
