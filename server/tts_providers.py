"""TTS wire protocols only; credentials never leave the server.

Endpoints are complete URLs configured by the owner, not inferred from chat
providers. No automatic retries: a timed-out synthesis may already be billed.
"""
from __future__ import annotations

import asyncio
import base64
import json
import uuid
from dataclasses import dataclass, field
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


MAX_AUDIO = 24 * 1024 * 1024
PRESETS = {
    "elevenlabs": {"label": "ElevenLabs", "url": "https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/with-timestamps", "model": "eleven_multilingual_v2", "voice": ""},
    "minimax": {"label": "MiniMax", "url": "https://api.minimax.io/v1/t2a_v2", "model": "speech-2.8-hd", "voice": ""},
    "fish": {"label": "Fish Audio", "url": "https://api.fish.audio/v1/tts", "model": "s2-pro", "voice": ""},
    "cosyvoice": {"label": "阿里 CosyVoice（百炼）", "url": "wss://dashscope.aliyuncs.com/api-ws/v1/inference", "model": "cosyvoice-v3-flash", "voice": "longanyang"},
    "moss": {"label": "Mossland / Moss API", "url": "https://api.mosi.cn/v1/audio/speech", "model": "moss-tts-1.5-flash", "voice": ""},
    "openai": {"label": "OpenAI 兼容 TTS", "url": "https://api.openai.com/v1/audio/speech", "model": "tts-1", "voice": "alloy"},
}


class TTSError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@dataclass
class Speech:
    audio: bytes
    characters: list[dict] = field(default_factory=list)
    source: str = "estimated"
    credits: float | None = None


def validate_url(url: str, provider: str) -> str:
    parsed = urlsplit(url)
    schemes = {"wss", "ws"} if provider == "cosyvoice" else {"https", "http"}
    if (parsed.scheme not in schemes or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment):
        raise TTSError("请填写完整 API 地址；Key 请单独填写，地址不能包含密码或查询参数。")
    if parsed.scheme in {"http", "ws"} and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise TTSError("远程语音服务必须使用 HTTPS / WSS。")
    return url


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Do not forward API credentials to a redirect target.


def _request(url: str, headers: dict, body: dict) -> tuple[bytes, str, str | None]:
    request = Request(url, data=json.dumps(body, ensure_ascii=False).encode(),
                      headers={"Content-Type": "application/json", **headers}, method="POST")
    try:
        with build_opener(_NoRedirect()).open(request, timeout=90) as response:
            data = response.read(MAX_AUDIO * 3 + 1)
            if len(data) > MAX_AUDIO * 3:
                raise TTSError("服务返回的音频过大。", 502)
            return data, response.headers.get_content_type(), response.headers.get("character-cost")
    except HTTPError as exc:
        raise TTSError(f"语音服务返回 HTTP {exc.code}；请检查地址、Key、模型、音色和余额。", 502) from None
    except (URLError, TimeoutError, OSError):
        raise TTSError("语音服务连接失败或超时；未自动重试，请检查配置后重试。", 502) from None



# Other TTS providers do not currently expose a confirmed speech-only model list API.
# These are suggested models, never presented as live account availability.
SPEECH_MODEL_SUGGESTIONS = {
    "minimax": ["speech-2.8-hd", "speech-2.8-turbo", "speech-2.6-hd", "speech-2.6-turbo"],
    "fish": ["s2-pro"],
    "cosyvoice": ["cosyvoice-v3-flash"],
    "moss": ["moss-tts-1.5-flash"],
    "openai": ["tts-1", "tts-1-hd", "gpt-4o-mini-tts"],
}


def list_tts_models(provider: str, key: str) -> dict:
    if provider not in PRESETS:
        raise TTSError("未知语音服务商。")
    if provider != "elevenlabs":
        return {"models": [{"id": model, "name": model} for model in SPEECH_MODEL_SUGGESTIONS.get(provider, [PRESETS[provider]["model"]])], "source": "preset"}
    if not key:
        raise TTSError("请先输入 ElevenLabs API Key，或选择已保存的服务配置。")
    request = Request("https://api.elevenlabs.io/v1/models", headers={"xi-api-key": key})
    try:
        with build_opener(_NoRedirect()).open(request, timeout=15) as response:
            raw = response.read(524289)
        if len(raw) > 524288:
            raise TTSError("模型列表过大，请稍后再试。", 502)
        payload = json.loads(raw)
        if not isinstance(payload, list):
            raise ValueError("unexpected models")
        models, seen = [], set()
        for item in payload:
            if not isinstance(item, dict) or item.get("can_do_text_to_speech") is not True:
                continue
            model_id = item.get("model_id")
            if not isinstance(model_id, str) or not model_id.strip() or len(model_id) > 200 or model_id in seen:
                continue
            seen.add(model_id)
            name = item.get("name")
            models.append({"id": model_id, "name": name if isinstance(name, str) and name else model_id})
        return {"models": models, "source": "live"}
    except HTTPError as exc:
        if exc.code in (401, 403):
            raise TTSError("读取模型失败，请检查 ElevenLabs API Key 权限。", 403) from None
        raise TTSError(f"模型查询失败（HTTP {exc.code}）。", 502) from None
    except (URLError, TimeoutError, OSError, ValueError):
        raise TTSError("模型列表获取失败，请稍后再试或手动输入模型 ID。", 502) from None


def elevenlabs_usage(key: str) -> dict:
    request = Request("https://api.elevenlabs.io/v1/user/subscription", headers={"xi-api-key": key})
    try:
        with build_opener(_NoRedirect()).open(request, timeout=15) as response:
            payload = json.loads(response.read(262145))
        used, limit = payload["character_count"], payload["character_limit"]
        if type(used) is not int or type(limit) is not int or used < 0 or limit < 0: raise ValueError()
        reset = payload.get("next_character_count_reset_unix")
        return {"used": used, "limit": limit, "remaining": max(0, limit - used), "reset": reset if type(reset) is int else None}
    except HTTPError as exc:
        if exc.code in (401, 403): raise TTSError("无法读取额度，请检查 Key 是否具有账户订阅信息读取权限。", 403) from None
        raise TTSError(f"额度查询失败（HTTP {exc.code}）。", 502) from None
    except (URLError, TimeoutError, OSError, ValueError, KeyError):
        raise TTSError("额度查询失败，请稍后重试。", 502) from None


def _http_speech(profile: dict, text: str) -> Speech:
    provider, url = profile["provider"], profile["url"]
    key, model, voice = profile["key"], profile["model"], profile["voice"]
    headers = {"Authorization": f"Bearer {key}"}
    if provider == "elevenlabs":
        url = url.replace("{voice_id}", quote(voice, safe=""))
        headers = {"xi-api-key": key}
        body = {"text": text, "model_id": model}
    elif provider == "minimax":
        body = {"model": model, "text": text, "stream": False, "output_format": "hex",
                "voice_setting": {"voice_id": voice, "speed": 1, "vol": 1, "pitch": 0},
                "audio_setting": {"format": "mp3", "sample_rate": 32000, "bitrate": 128000, "channel": 1}}
    elif provider == "fish":
        headers["model"] = model
        body = {"text": text, "reference_id": voice, "format": "mp3"}
    else:
        # Moss shares the HTTP audio-speech envelope, with two explicit field differences.
        body = {"model": model, "input": text, "response_format": "mp3"}
        body["voice_id" if provider == "moss" else "voice"] = voice
        if provider == "moss":
            body["delivery_method"] = "audio"
    data, content_type, cost = _request(url, headers, body)
    if provider == "elevenlabs":
        result = json.loads(data)
        alignment = result.get("alignment") or result.get("normalized_alignment") or {}
        characters = [
            {"text": char, "start": start, "end": end}
            for char, start, end in zip(alignment.get("characters", []),
                                       alignment.get("character_start_times_seconds", []),
                                       alignment.get("character_end_times_seconds", []))
        ]
        try:
            credits = float(cost) if cost is not None else None
            if credits is not None and not 0 <= credits < 100000000: credits = None
        except (TypeError, ValueError):
            credits = None
        return Speech(base64.b64decode(result["audio_base64"], validate=True), characters, "elevenlabs", credits)
    if provider == "minimax":
        result = json.loads(data)
        if result.get("base_resp", {}).get("status_code") != 0:
            raise TTSError("MiniMax 合成失败；请检查模型、音色和账户余额。", 502)
        return Speech(bytes.fromhex(result["data"]["audio"]))
    if "json" in content_type or not (content_type.startswith("audio/") or content_type == "application/octet-stream"):
        raise TTSError("语音服务没有返回音频；请检查 API 协议和地址。", 502)
    return Speech(data)


async def _cosyvoice(profile: dict, text: str) -> Speech:
    from websockets.asyncio.client import connect

    task_id = str(uuid.uuid4())
    def event(action, payload):
        return json.dumps({"header": {"action": action, "task_id": task_id, "streaming": "duplex"}, "payload": payload})
    audio = bytearray()
    sentences = {}
    async with asyncio.timeout(90):
        async with connect(profile["url"], additional_headers={"Authorization": f"Bearer {profile['key']}"},
                           open_timeout=15, max_size=MAX_AUDIO) as ws:
            await ws.send(event("run-task", {
                "task_group": "audio", "task": "tts", "function": "SpeechSynthesizer",
                "model": profile["model"], "input": {}, "parameters": {
                    "text_type": "PlainText", "voice": profile["voice"], "format": "mp3",
                    "sample_rate": 22050, "word_timestamp_enabled": True,
                },
            }))
            async for frame in ws:
                if isinstance(frame, bytes):
                    audio.extend(frame)
                    if len(audio) > MAX_AUDIO:
                        raise TTSError("服务返回的音频过大。", 502)
                    continue
                response = json.loads(frame)
                header = response.get("header", {})
                if header.get("task_id") != task_id:
                    continue
                kind = header.get("event")
                if kind == "task-started":
                    await ws.send(event("continue-task", {"input": {"text": text}}))
                    await ws.send(event("finish-task", {"input": {}}))
                elif kind == "result-generated":
                    output = response.get("payload", {}).get("output", {})
                    sentence = output.get("sentence", {})
                    if output.get("type") == "sentence-end" and sentence.get("words"):
                        sentences[sentence["index"]] = sentence["words"]
                elif kind == "task-failed":
                    raise TTSError("CosyVoice 合成失败；请检查地域、模型、音色及 Key。", 502)
                elif kind == "task-finished":
                    characters = [{"text": w["text"], "start": w["begin_time"] / 1000, "end": w["end_time"] / 1000}
                                  for i in sorted(sentences) for w in sentences[i]]
                    return Speech(bytes(audio), characters, "cosyvoice")
    raise TTSError("CosyVoice 连接提前结束，音频未保存。", 502)


async def synthesize(profile: dict, text: str) -> Speech:
    try:
        result = await _cosyvoice(profile, text) if profile["provider"] == "cosyvoice" else await asyncio.to_thread(_http_speech, profile, text)
        if not result.audio or len(result.audio) > MAX_AUDIO:
            raise TTSError("语音服务返回空音频或音频过大。", 502)
        return result
    except TTSError:
        raise
    except ImportError:
        raise TTSError("CosyVoice 需要安装 requirements.txt 中的 websockets 依赖。", 503) from None
    except Exception:
        # Provider error bodies and websocket exceptions can contain request secrets.
        raise TTSError("语音合成失败或响应格式不符；请检查服务配置。", 502) from None
