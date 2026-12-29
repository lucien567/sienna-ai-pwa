import asyncio
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from server.attachments import AttachmentStore
from server.codex_chat import build_model_input
from server.context_projection import estimate_text_tokens, project_context
from server.events import EventHub
from server.integrations import ProviderError
from server.memory_observability import MemoryObservability
from server.model_input import serialize_model_input
from server.main import (
    ChatRequest,
    app,
    download_attachment,
    prepare_chat_prompt,
    relay_health,
    retry_reply,
    send_reply,
    ReplyRetry,
    ReplySend,
    stream_events,
    upload_attachment,
)
from server.replies import ReplyCoordinator
from server.storage import ChatStorage
from server.test_auth import asgi_request


PUBLIC_SECRET = "public-route-test-secret"
WEB_ROOT = Path(__file__).resolve().parents[1] / "web"




class StaticPwaBehaviorTest(unittest.IsolatedAsyncioTestCase):
    async def test_real_pwa_files_are_public_with_expected_types_and_cache_headers(self):
        cases = {
            "/": ("index.html", "text/html", "no-cache"),
            "/app.js": ("app.js", "text/javascript", "no-cache"),
            "/mind-ui.js": ("mind-ui.js", "text/javascript", "no-cache"),
            "/app.css": ("app.css", "text/css", "no-cache"),
            "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json", "no-cache"),
            "/icon-192.png": ("icon-192.png", "image/png", "public, max-age=86400"),
            "/icon-512.png": ("icon-512.png", "image/png", "public, max-age=86400"),
            "/sw.js": ("sw.js", "text/javascript", "no-cache"),
        }
        for path, (filename, content_type, cache_control) in cases.items():
            with self.subTest(path=path):
                response = await asgi_request(app, "GET", path)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.body, (WEB_ROOT / filename).read_bytes())
                self.assertIn(content_type, response.headers["content-type"])
                self.assertEqual(response.headers["cache-control"], cache_control)

    async def test_missing_and_traversal_paths_are_404_while_relay_stays_protected(self):
        self.assertEqual((await asgi_request(app, "GET", "/missing.js")).status_code, 404)
        self.assertEqual((await asgi_request(app, "GET", "/../backend/server.mjs")).status_code, 404)
        relay = await asgi_request(app, "GET", "/relay/healthz")
        self.assertEqual(relay.status_code, 401)
        self.assertEqual(relay.json(), {"error": "unauthorized"})

    async def test_pwa_keeps_upload_push_provider_and_speech_paths_without_secrets(self):
        html = (WEB_ROOT / "index.html").read_text(encoding="utf-8")
        script = (WEB_ROOT / "app.js").read_text(encoding="utf-8")
        worker = (WEB_ROOT / "sw.js").read_text(encoding="utf-8")
        for pattern in (
            r"/app/upload", r"/app/push_test", r"/app/conversations",
            r"claude_code_cli", r"anthropic_compatible", r"openai_compatible",
            r"messageVoicePlayer", r"clearVoicePlayers", r"body,",
            r"/models", r"获取模型",
        ):
            self.assertRegex(script, pattern)
        self.assertIn("模型与连接", html)
        self.assertIn('id="modelSavedProfiles"', html)
        self.assertIn('id="modelCurrentSummary"', html)
        self.assertIn('id="openConversationSummary"', html)
        self.assertIn('id="summaryChatList"', html)
        self.assertIn('id="summaryReadingList"', html)
        self.assertIn('id="summaryPreviewPanel"', html)
        self.assertIn('id="summaryRegenerate"', html)
        self.assertIn('id="summaryTargetTokens"', html)
        self.assertIn('id="summaryBaseRules"', html)
        self.assertIn('id="summaryModelSelect"', html)
        self.assertIn('id="summaryAdditionalPrompt"', html)
        self.assertNotIn('id="memoryWriterMode"', html)
        self.assertIn('id="chatModelSelect"', html)
        for control in ("personalizationForm", "personalizationText", "savePersonalization"):
            self.assertIn('id="' + control + '"', html)
        self.assertIn("/app/settings/personalization", script)
        self.assertIn('id="chatModel"', html)
        self.assertIn('<select id="apiModel">', html)
        self.assertIn('id="visionEnabled"', html)
        self.assertNotIn('id="personalityGrowthList"', html)
        self.assertNotIn('id="personalityGrowthNotice"', html)

        self.assertNotIn('id="messageActionDialog"', html)
        self.assertNotIn("modelOptions", html)
        self.assertNotIn('id="chatMenuDialog"', html)
        self.assertNotIn('id="newChat"', html)
        self.assertNotIn('id="agentButton"', html)
        self.assertIn('id="backHome"', html)
        self.assertNotIn('id="cabinTargetButton"', html)
        self.assertNotIn("/app/xinchao/cabin-target", script)
        self.assertIn('id="chatSummaryButton"', html)
        self.assertIn('id="chatSummaryRing"', html)
        summary_ui = (WEB_ROOT / "summary-ui.js").read_text(encoding="utf-8")
        self.assertIn("/summary/progress", summary_ui)
        self.assertIn("/summary/compress", summary_ui)
        self.assertIn('id="chatSettingsButton"', html)
        self.assertIn('id="settingsDrawer"', html)
        self.assertIn('document.querySelector("#chatSettingsButton").addEventListener("click", () => {', script)
        self.assertIn("showSettingsDrawer();", script)
        settings_back = script.partition('document.querySelector("#settingsHome").addEventListener')[2]
        settings_back = settings_back.partition('document.querySelector("#memoryBack")')[0]
        self.assertRegex(settings_back, r"navigationBack\(\(\)\s*=>\s*\{")
        self.assertRegex(
            settings_back,
            r'\["model",\s*"voice",\s*"imagen"\]\.includes\(activeSettingsCategory\)\s*\?\s*"connections"\s*:\s*""',
        )
        self.assertIn('else go(settingsReturnView||"home");', settings_back)
        self.assertNotIn('/app/settings/memory-writer', script)
        self.assertIn('/app/settings/chat-model', script)
        self.assertNotIn('/app/settings/personality-growth', script)
        self.assertIn('codexModels = result.codex_models', script)
        self.assertIn('codexModelCapabilities = result.codex_model_capabilities', script)
        self.assertIn('id="modelSheet"', html)
        self.assertIn('data-settings-target="connections"', html)
        self.assertIn('data-settings-target="model"', html)
        self.assertIn('data-settings-target="voice"', html)
        self.assertIn('id="modelProfilesDrawer"', html)
        self.assertIn('id="modelEditDrawer"', html)
        self.assertIn('id="voiceFormDrawer"', html)
        self.assertIn('id="voiceLoadModels"', html)
        self.assertIn('const hasLiveModelList = () => field("provider").value === "elevenlabs";', (WEB_ROOT / "voice-settings.js").read_text(encoding="utf-8"))
        self.assertIn('选择常用模型', (WEB_ROOT / "voice-settings.js").read_text(encoding="utf-8"))
        self.assertIn('id="voiceModelOptions"', html)
        self.assertIn('id="voiceEnabled"', html)
        self.assertIn('id="voiceDailyLimit"', html)
        self.assertIn('event.isComposing', script)
        self.assertNotIn('loadMemoryWriterModels', script)
        self.assertIn('ensureSelectedProviderVision', script)
        self.assertIn('vision_enabled', script)
        self.assertIn('messageTool("编辑"', script)
        self.assertIn('messageTool("重新生成"', script)
        self.assertIn('regenerateReply(message, sourceMessage, button)', script)
        self.assertIn('messageTool("朗读这条回复"', script)
        self.assertIn('messageTool("复制回复"', script)
        self.assertIn('/app/messages/${messageId}/retry', script)
        self.assertIn('/app/messages/${message.id}/resend-preview', script)
        self.assertIn('messageTool("重发"', script)
        self.assertIn('id="chatTimeGap"', html)
        self.assertIn('timestamp - previous.timestamp >= chatTimeGap * 60000', script)
        self.assertIn('className = "time-separator"', script)
        self.assertIn('window.visualViewport.height', script)
        self.assertIn('showTypingIndicator()', script)
        self.assertIn('memory-conclusion', script)
        self.assertIn('original === injected', script)
        self.assertIn('id="scrollToLatest"', html)
        self.assertIn("distanceFromBottom() <= SCROLL_THRESHOLD", script)
        self.assertIn("showNotification", worker)
        combined = html + script + worker
        self.assertNotRegex(combined, r"CLAUDE_(?:ANTHROPIC|OPENAI)_(?:API_KEY|BASE_URL|MODEL)")
        self.assertNotRegex(script, r"localStorage\.(?:setItem|getItem)\([^)]*(?:api.?key|base.?url|model)")

    async def test_pwa_requests_older_history_at_the_top_and_keeps_latest_refresh_incremental(self):
        script = (WEB_ROOT / "app.js").read_text(encoding="utf-8")

        self.assertIn('before: String(historyBefore)', script)
        self.assertIn('messages.scrollTop <= 80', script)
        self.assertIn('messages.insertBefore(group, beforeNode)', script)
        self.assertIn('params.set("since", String(Math.max(...messageNodes.keys())))', script)
        self.assertRegex(
            script,
            re.compile(
                r"async function switchConversation\(id\).*?selectedFiles = \[\];"
                r'.*?files\.value = "";.*?showSelectedFiles\(\);',
                re.DOTALL,
            ),
        )

    async def test_mobile_chat_uses_stacked_composer_stable_streaming_and_dual_drag_drawers(self):
        html = (WEB_ROOT / "index.html").read_text(encoding="utf-8")
        script = (WEB_ROOT / "app.js").read_text(encoding="utf-8")
        styles = (WEB_ROOT / "app.css").read_text(encoding="utf-8")

        self.assertIn('<div class="composer-toolbar">', html)
        self.assertNotIn('class="composer-input"', html)
        self.assertIn("grid-template-rows:auto auto", styles)
        self.assertIn(".composer-row > textarea", styles)
        self.assertIn("max-height:132px", styles)
        self.assertNotIn("padding:10px 10px 34px", styles)
        self.assertIn("Math.max(44, Math.min(input.scrollHeight, 132))", script)
        self.assertIn("function schedulePinToLatest()", script)
        self.assertIn("if (!followLatest || latestScrollFrame) return", script)
        self.assertIn('preview.id = "liveReplyPreview"', script)
        self.assertIn("chatMessageSegments", script)
        self.assertIn('group.classList.add("message-enter")', script)
        self.assertIn('stream.addEventListener("reply_status"', script)
        self.assertIn("showTypingIndicator(active.status)", script)
        self.assertIn("for (const message of result.messages || [])", script)
        self.assertIn('input.addEventListener("beforeinput"', script)
        self.assertIn("function moveDrawerGesture(event)", script)
        self.assertIn("const DRAWER_TRIGGER_RATIO = .28", script)
        self.assertIn("const DRAWER_INTENT_DISTANCE = 7", script)
        self.assertIn('event.target.closest("textarea,input,[contenteditable=\'true\']") || window.getSelection()?.toString()', script)
        self.assertIn('opening && event.target.closest("button,a,label,summary")', script)
        self.assertIn('dialog.style.setProperty("--drawer-x"', script)
        self.assertIn('dialog.dataset.drawerSide === "left" ? 1 : -1', script)
        self.assertIn("gesture.velocity > .45", script)
        self.assertRegex(styles, re.compile(r"#conversationDialog \.conversation-list \{[^}]*touch-action:pan-y;"))
        self.assertRegex(styles, re.compile(r"#settingsDrawer \.drawer-settings-categories \{[^}]*touch-action:pan-y;"))
        self.assertIn("showSettingsCategory(button.dataset.settingsTarget)", script)
        self.assertIn('id="settingsDrawerCategories"', html)
        self.assertIn(".side-drawer", styles)
        self.assertIn("#settingsDrawer", styles)
        self.assertIn("touch-action:pan-y", styles)
        self.assertIn(".side-drawer[open].drawer-dragging", styles)
        self.assertIn("position:absolute", styles)
        self.assertRegex(styles, r"\.side-drawer \.dialog-head \{[^}]*backdrop-filter:blur\(")
        self.assertIn('#status.conversation-status[data-state="connecting"]', styles)
        self.assertIn('#status.conversation-status[data-state="error"]', styles)
        self.assertIn(': /连接中|重新连接|重连/.test(text) ? "connecting" : "connected"', script)
        self.assertIn('const keepComposerFocus = !window.matchMedia("(max-width: 760px)").matches;', script)
        self.assertIn("if (!keepComposerFocus) input.blur();", script)
        self.assertIn("if (keepComposerFocus) input.focus();", script)

    async def test_model_settings_initialize_and_ship_fresh_assets(self):
        html = (WEB_ROOT / "index.html").read_text(encoding="utf-8")
        script = (WEB_ROOT / "app.js").read_text(encoding="utf-8")
        source = (WEB_ROOT / "src" / "00-bootstrap.js").read_text(encoding="utf-8")
        styles = (WEB_ROOT / "app.css").read_text(encoding="utf-8")
        worker = (WEB_ROOT / "sw.js").read_text(encoding="utf-8")
        for javascript in (source, script):
            self.assertIn("let chatModelSettings = {};", javascript)
        self.assertIn("chatModelSettings = result.chat_model || {};", script)
        self.assertIn("showSettingsProviders();", script)
        self.assertIn("#settingsForm label.privacy-confirm { display: flex;", styles)
        self.assertIn(".settings-content { min-height:calc(100% - 60px); align-content:start; }", styles)
        # Verify the HTML entrypoints and the offline shell reference the same asset revisions.
        # Avoid pinning the exact revision numbers: they change on frontend updates.
        asset_versions = {
            "app.js": re.search(r'src="app\.js\?v=(\d+)"', html),
            "app.css": re.search(r'href="app\.css\?v=(\d+)"', html),
            "markdown.js": re.search(r'from "\./markdown\.js\?v=(\d+)"', script),
            "reading.js": re.search(r'from "\./reading\.js\?v=(\d+)"', script),
        }
        for asset, match in asset_versions.items():
            with self.subTest(asset=asset):
                self.assertIsNotNone(match)
                self.assertIn(f'"/{asset}?v={match.group(1)}"', worker)
        build = re.search(r'const FRONTEND_BUILD = "(\d+)";', script)[1]
        self.assertIn(f'<meta name="sienna-frontend" content="{build}">', html)
        self.assertIn(f'const CACHE = "sienna-lucien-home-shell-v{build}";', worker)
        self.assertTrue(all(match[1] == build for match in asset_versions.values()))
        self.assertIn('"/reading-note-babys-breath.png"', worker)
        self.assertIn('"/reading-note-lily-of-the-valley.png"', worker)
        self.assertIn('"/reading-note-forget-me-not.png"', worker)

    async def test_final_mobile_glass_fullscreen_and_avatar_controls_are_shipped(self):
        html = (WEB_ROOT / "index.html").read_text(encoding="utf-8")
        script = (WEB_ROOT / "app.js").read_text(encoding="utf-8")
        styles = (WEB_ROOT / "app.css").read_text(encoding="utf-8")
        manifest = json.loads((WEB_ROOT / "manifest.webmanifest").read_text(encoding="utf-8"))

        self.assertEqual(manifest["display"], "fullscreen")
        self.assertEqual(manifest["id"], "./sienna-lucien-home")
        self.assertEqual(manifest["start_url"], "./#/home")
        self.assertRegex(html, r'rel="manifest" href="manifest\.webmanifest\?v=\d+"')
        self.assertIn(".chat-header::after { display:none; }", styles)
        self.assertRegex(styles, re.compile(r"\.chat-header \{.*?background:transparent;", re.DOTALL))
        self.assertRegex(styles, re.compile(r"\.composer \{.*?background:transparent;", re.DOTALL))
        self.assertIn("background:linear-gradient(145deg,rgba(255,253,250,.76),rgba(242,243,239,.66));", styles)
        self.assertEqual(html.count('data-avatar-upload='), 2)
        self.assertEqual(html.count('data-avatar-gallery='), 2)
        self.assertIn('id="avatarCropCanvas"', html)
        self.assertIn('data-avatar-generate="lucien" disabled', html)
        self.assertIn('data-avatar-generate="sienna" disabled', html)
        self.assertIn('messageAvatar(isHuman ? "sienna" : "lucien")', script)
        self.assertIn('preview.append(messageAvatar("lucien"), content)', script)
        self.assertIn("/app/avatars/${owner}", script)

    async def test_memory_center_uses_read_only_records_and_mobile_layout(self):
        html = (WEB_ROOT / "index.html").read_text(encoding="utf-8")
        script = (WEB_ROOT / "app.js").read_text(encoding="utf-8")
        styles = (WEB_ROOT / "app.css").read_text(encoding="utf-8")
        worker = (WEB_ROOT / "sw.js").read_text(encoding="utf-8")
        for marker in (
            'id="homeMemory"', 'id="memoryView"', 'id="memoryAllTab"', 'id="memoryWritesTab"',
            'id="memoryInjectionsTab"', 'id="memoryDetailDialog"',
        ):
            self.assertIn(marker, html)
        for marker in (
            "/app/memory-center/${source}?${params}",
            "/app/memory-center/injections/${eventId}",
            "结果不确定",
            "/app/messages/${messageId}/memory",
            "historical_untraceable",
            'messageTool("记忆详情"',
            'item.actual_injected_count === null',
        ):
            self.assertIn(marker, script)
        self.assertIn('id="memoryDetailBody" class="memory-detail-body" tabindex="0"', html)
        self.assertIn('memory-detail-dialog[open] { display: flex; flex-direction: column;', styles)
        self.assertIn('height: 0; min-height: 0; display: grid;', styles)
        self.assertIn('memory-detail-dialog > .dialog-head { position: relative;', styles)
        self.assertIn('let memoryTab = "injections"', script)
        for page in ("library", "recent", "organizer", "recall", "index", "transfer"):
            self.assertIn(f'data-memory-page="{page}"', html)
        self.assertIn('memoryTab === "injections" ? ["injections"]', script)
        self.assertIn('memoryTechnicalSection(facts)', script)
        self.assertIn("@media (max-width: 480px)", styles)
        self.assertIn("white-space: pre-wrap", styles)
        # The service-worker cache version changes with frontend releases.
        # Check its presence without pinning an obsolete build number.
        self.assertRegex(worker, r'const CACHE = "sienna-lucien-home-shell-v\d+";')
        self.assertRegex(worker, r'"/reading\.js\?v=\d+"')




class PublicServices:
    def __init__(self):
        self.calls = []
        self.fail = False

    async def _result(self, name, *args):
        self.calls.append((name, args))
        if self.fail:
            raise ProviderError("provider unavailable")
        return None

    async def available_providers(self):
        if self.fail:
            raise ProviderError("provider unavailable")
        return {"anthropic_compatible"}

    async def settings(self):
        await self._result("settings")
        return [{"provider_id": "anthropic_compatible", "api_key_configured": True}]

    def writer_settings(self, _default_codex_model):
        return {
            "mode": "dedicated", "provider_id": "codex", "profile_id": "",
            "model": "codex-model", "legacy_default": True, "evidence_approved": True,
        }

    def chat_settings(self, default_codex_model):
        return {
            "model": "chat-model",
            "default_model": default_codex_model,
            "resolved_model": "chat-model",
            "reasoning_efforts": {},
            "legacy_default": False,
        }

    def update_chat_settings(self, body, default_codex_model):
        self.calls.append(("update_chat_settings", (body,)))
        model = str(body.get("model") or "")
        effort = str(body.get("reasoning_effort") or "")
        return {
            "model": model,
            "default_model": default_codex_model,
            "resolved_model": model or default_codex_model,
            "reasoning_efforts": {model or default_codex_model: effort} if effort else {},
            "legacy_default": not bool(model),
        }

    def update_writer_settings(self, body, _default_codex_model):
        self.calls.append(("update_writer_settings", (body,)))
        return {**body, "legacy_default": False, "evidence_approved": True}

    async def update_settings(self, provider, body):
        await self._result("update_settings", provider, body)
        return [{"provider_id": provider, "api_key_configured": True}]

    async def list_models(self, provider, base_url, api_key, profile_id=""):
        await self._result("list_models", provider, base_url, api_key, profile_id)
        return ["model-a", "model-b"]

    async def use_profile(self, provider, profile_id):
        await self._result("use_profile", provider, profile_id)
        return [{"provider_id": provider, "active_profile_id": profile_id}]

    async def vapid_public_key(self):
        await self._result("vapid_public_key")
        return "public-key"

    async def subscribe(self, subscription, user_agent):
        await self._result("subscribe", subscription, user_agent)

    async def unsubscribe(self, endpoint):
        await self._result("unsubscribe", endpoint)

    async def test_push(self):
        await self._result("test_push")
        return {"ok": True, "sent": 1, "dead": 0}

    async def notify_reply(self, message_id):
        await self._result("notify_reply", message_id)


class PublicApiBehaviorTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        root = Path(self.temporary_directory.name)
        self.storage = ChatStorage(root / "relay.db")
        self.attachments = AttachmentStore(root / "uploads", max_bytes=4)
        self.events = EventHub(heartbeat_seconds=60)
        self.memory_observability = MemoryObservability(self.storage)
        self.services = PublicServices()
        self.codex_calls = []

        async def codex_reply(conversation_id, message_id, _external, _attachments):
            self.codex_calls.append((conversation_id, message_id))
            return "CODEX:ok"

        self.coordinator = ReplyCoordinator(
            self.storage,
            self.attachments,
            self.events,
            self.services,
            codex_reply,
        )
        self.patches = [
            patch("server.main.storage", self.storage),
            patch("server.main.attachment_store", self.attachments),
            patch("server.main.event_hub", self.events),
            patch("server.main.local_executor", self.services),
            patch("server.main.reply_coordinator", self.coordinator),
            patch("server.main.memory_observability", self.memory_observability),
        ]
        for item in self.patches:
            item.start()
        from server import main
        self.old_auth = main.relay_auth
        self.old_secret = main.relay_auth._secret
        main.relay_auth._secret = PUBLIC_SECRET

    def tearDown(self):
        from server import main
        self.old_auth._secret = self.old_secret
        main.relay_auth = self.old_auth
        for item in reversed(self.patches):
            item.stop()
        self.temporary_directory.cleanup()

    async def request(self, method, target, body=None, headers=None):
        request_headers = dict(headers or {})
        encoded = b""
        if body is not None:
            encoded = json.dumps(body).encode()
            request_headers.setdefault("Content-Type", "application/json")
        return await asgi_request(app, method, target, request_headers, encoded)

    async def login_headers(self):
        response = await self.request(
            "POST",
            "/relay/app/session",
            headers={"Authorization": f"Bearer {PUBLIC_SECRET}", "Host": "localhost"},
        )
        self.assertEqual(response.status_code, 200)
        cookie = response.headers["set-cookie"].split(";", 1)[0]
        return {"Cookie": cookie}

    async def test_personalization_settings_authenticated_round_trip_and_clear(self):
        self.assertEqual(
            (await self.request("GET", "/relay/app/settings")).status_code, 401
        )
        headers = await self.login_headers()
        with patch("server.main.list_codex_models", return_value=[]):
            initial = await self.request("GET", "/relay/app/settings", headers=headers)
        self.assertEqual(initial.status_code, 200)
        self.assertEqual(initial.json()["personalization"]["instructions"], "")

        preference = "说话自然一点，不要机械总结。"
        saved = await self.request(
            "PUT", "/relay/app/settings/personalization",
            {"instructions": preference}, headers,
        )
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["personalization"]["instructions"], preference)
        with patch("server.main.list_codex_models", return_value=[]):
            refreshed = await self.request("GET", "/relay/app/settings", headers=headers)
        self.assertEqual(refreshed.json()["personalization"]["instructions"], preference)

        rejected = await self.request(
            "PUT", "/relay/app/settings/personalization",
            {"instructions": "字" * 4001}, headers,
        )
        self.assertEqual(rejected.status_code, 422)
        self.assertEqual(self.storage.get_custom_instructions(), preference)

        cleared = await self.request(
            "PUT", "/relay/app/settings/personalization",
            {"instructions": ""}, headers,
        )
        self.assertEqual(cleared.status_code, 200)
        self.assertEqual(self.storage.get_custom_instructions(), "")
        self.assertEqual(self.storage.history("main", 0, 10), [])

    async def test_conversation_history_send_and_mutations_use_fastapi_directly(self):
        headers = await self.login_headers()
        sent = await self.request("POST", "/relay/app/send", {
            "conversation_id": "chat-one", "sender_id": "client-spoof",
            "agent_id": "codex", "provider_id": "codex", "text": "hello",
            "attachments": [],
        }, headers)
        self.assertEqual(sent.status_code, 202)
        await self.coordinator.wait_idle("chat-one")
        self.assertEqual(len(self.codex_calls), 1)

        history = await self.request("GET", "/relay/app/history?conversation_id=chat-one", headers=headers)
        self.assertEqual([item["text"] for item in history.json()["messages"]], ["hello", "CODEX:ok"])
        self.assertEqual(history.json()["messages"][0]["meta"]["sender_id"], "sienna")
        self.assertEqual(history.json()["conversation"]["provider_id"], "codex")
        conversations = await self.request("GET", "/relay/app/conversations", headers=headers)
        self.assertEqual(conversations.json()["conversations"][0]["id"], "chat-one")

        renamed = await self.request("PATCH", "/relay/app/conversations/chat-one", {"title": "新名字"}, headers)
        switched = await self.request("PATCH", "/relay/app/conversations/chat-one", {"provider_id": "anthropic_compatible"}, headers)
        self.assertEqual((renamed.status_code, switched.status_code), (200, 200))
        self.assertEqual(self.storage.get_conversation("chat-one")["title"], "新名字")
        self.assertEqual(self.storage.get_conversation("chat-one")["provider_id"], "anthropic_compatible")
        deleted = await self.request("DELETE", "/relay/app/conversations/chat-one", headers=headers)
        self.assertEqual(deleted.status_code, 200)
        self.assertIsNone(self.storage.get_conversation("chat-one"))

    async def test_conversation_archive_and_restore_preserve_history(self):
        headers = await self.login_headers()
        self.storage.bind_conversation("chat-archive", "codex", "codex")
        self.storage.save_message("chat-archive", "sienna", "codex", "user", "keep me", [])
        path = "/relay/app/conversations"
        listed = await self.request("GET", path, headers=headers)
        self.assertFalse(listed.json()["conversations"][0]["archived"])

        archived = await self.request("PATCH", f"{path}/chat-archive", {"archived": True}, headers)
        self.assertEqual(archived.status_code, 200)
        listed = await self.request("GET", path, headers=headers)
        self.assertTrue(listed.json()["conversations"][0]["archived"])
        reopened_storage = ChatStorage(self.storage.path)
        with patch("server.main.storage", reopened_storage):
            listed_after_restart = await self.request("GET", path, headers=headers)
        self.assertEqual(listed_after_restart.json(), listed.json())
        self.assertEqual(reopened_storage.history("chat-archive", 0, 10)[0]["text"], "keep me")

        restored = await self.request("PATCH", f"{path}/chat-archive", {"archived": False}, headers)
        self.assertEqual(restored.status_code, 200)
        listed = await self.request("GET", path, headers=headers)
        self.assertFalse(listed.json()["conversations"][0]["archived"])

        missing = await self.request("PATCH", f"{path}/missing", {"archived": True}, headers)
        self.assertEqual(missing.status_code, 404)
        conflict = await self.request(
            "PATCH", f"{path}/chat-archive", {"archived": True, "title": "other"}, headers,
        )
        self.assertEqual(conflict.status_code, 400)

        archived_again = await self.request("PATCH", f"{path}/chat-archive", {"archived": True}, headers)
        self.assertEqual(archived_again.status_code, 200)
        deleted = await self.request("DELETE", f"{path}/chat-archive", headers=headers)
        self.assertEqual(deleted.status_code, 200)
        listed = await self.request("GET", path, headers=headers)
        self.assertEqual(listed.json()["conversations"], [])

    async def test_retired_bridge_preference_does_not_protect_existing_conversation(self):
        headers = await self.login_headers()
        self.storage.bind_conversation("letters", "codex", "codex")
        self.storage.save_message("letters", "sienna", "codex", "user", "historical", [])
        with self.storage._database() as db:
            db.execute("INSERT INTO app_preferences (key, value) VALUES (?, ?)",
                       ("xinchao_bridge_conversation_id", "letters"))
        history = await self.request("GET", "/relay/app/history?conversation_id=letters", headers=headers)
        self.assertEqual(history.json()["messages"][0]["text"], "historical")
        self.assertNotIn("xinchao_cabin_target", history.json()["conversation"])
        routes = {route.path for route in app.routes}
        self.assertNotIn("/xinchao/wake", routes)
        self.assertNotIn("/relay/app/xinchao/cabin-target", routes)
        deleted = await self.request("DELETE", "/relay/app/conversations/letters", headers=headers)
        self.assertEqual(deleted.status_code, 200)

    async def test_history_returns_latest_200_and_pages_older_across_refresh_and_switch(self):
        headers = await self.login_headers()
        seeded = {}
        for conversation_id, count in (("chat-201", 201), ("chat-300", 300)):
            self.storage.bind_conversation(conversation_id, "codex", "codex")
            seeded[conversation_id] = [
                self.storage.save_message(
                    conversation_id, "sienna", "codex", "user", f"{conversation_id}-{index}", [],
                )
                for index in range(count)
            ]

        first = await self.request(
            "GET", "/relay/app/history?conversation_id=chat-201", headers=headers,
        )
        first_body = first.json()
        self.assertEqual(len(first_body["messages"]), 200)
        self.assertEqual(first_body["messages"][0]["text"], "chat-201-1")
        self.assertEqual(first_body["messages"][-1]["text"], "chat-201-200")
        self.assertTrue(first_body["pagination"]["has_more"])

        first_older = await self.request(
            "GET",
            f"/relay/app/history?conversation_id=chat-201&before={first_body['pagination']['before']}",
            headers=headers,
        )
        self.assertEqual(
            [item["text"] for item in first_older.json()["messages"]],
            ["chat-201-0"],
        )
        self.assertFalse(first_older.json()["pagination"]["has_more"])

        second = await self.request(
            "GET", "/relay/app/history?conversation_id=chat-300", headers=headers,
        )
        second_body = second.json()
        self.assertEqual(
            [item["id"] for item in second_body["messages"]],
            [row["id"] for row in seeded["chat-300"][100:]],
        )
        second_older = await self.request(
            "GET",
            f"/relay/app/history?conversation_id=chat-300&before={second_body['pagination']['before']}",
            headers=headers,
        )
        self.assertEqual(
            [item["id"] for item in second_older.json()["messages"]],
            [row["id"] for row in seeded["chat-300"][:100]],
        )

        refreshed = await self.request(
            "GET", "/relay/app/history?conversation_id=chat-300", headers=headers,
        )
        switched_back = await self.request(
            "GET", "/relay/app/history?conversation_id=chat-201", headers=headers,
        )
        self.assertEqual(refreshed.json()["messages"], second_body["messages"])
        self.assertEqual(switched_back.json()["messages"], first_body["messages"])

    async def test_upload_download_and_limits_are_authenticated(self):
        unauthorized = await asgi_request(app, "POST", "/relay/app/upload?name=tiny.txt", {
            "Content-Type": "text/plain",
        }, b"1234")
        self.assertEqual(unauthorized.status_code, 401)
        headers = await self.login_headers()
        uploaded = await asgi_request(app, "POST", "/relay/app/upload?name=tiny.txt", {
            **headers, "Content-Type": "text/plain",
        }, b"1234")
        self.assertEqual(uploaded.status_code, 201)
        downloaded = await self.request("GET", uploaded.json()["url"], headers=headers)
        self.assertEqual(downloaded.body, b"1234")
        self.assertIn("private", downloaded.headers["cache-control"])
        too_large = await asgi_request(app, "POST", "/relay/app/upload?name=large.txt", {
            **headers, "Content-Type": "text/plain",
        }, b"12345")
        self.assertEqual(too_large.status_code, 413)
        self.assertEqual(too_large.json(), {"error": "body too large"})
        invalid = await self.request("GET", "/relay/uploads/not-valid.exe", headers=headers)
        self.assertEqual(invalid.status_code, 404)

    async def test_chat_upload_purpose_resizes_raw_and_chunked_images_only(self):
        import io
        from PIL import Image
        self.attachments.max_bytes = 1024 * 1024
        original = io.BytesIO()
        Image.new("RGB", (1600, 800), "red").save(original, format="PNG")
        data = original.getvalue()
        headers = await self.login_headers()
        for chunked in (False, True):
            if chunked:
                response = await self.request("POST", "/relay/app/upload/image-chunk", {
                    "id": "f" * 32, "offset": 0, "total": len(data), "name": "chat.png",
                    "type": "image/png", "data": base64.b64encode(data).decode(), "purpose": "chat"}, headers=headers)
            else:
                response = await asgi_request(app, "POST", "/relay/app/upload?name=chat.png&purpose=chat",
                    {**headers, "Content-Type": "image/png"}, data)
            self.assertIn(response.status_code, (200, 201))
            downloaded = await self.request("GET", response.json()["url"], headers=headers)
            with Image.open(io.BytesIO(downloaded.body)) as result:
                self.assertEqual(result.size, (1024, 512))
            self.assertEqual(response.json()["mime"], "image/jpeg")
        original_upload = await asgi_request(app, "POST", "/relay/app/upload?name=edit.png",
            {**headers, "Content-Type": "image/png"}, data)
        downloaded = await self.request("GET", original_upload.json()["url"], headers=headers)
        self.assertEqual(downloaded.body, data)

    async def test_chunked_image_upload_is_authenticated_and_preserves_data(self):
        payload = {"id": "a" * 32, "offset": 0, "total": 4, "name": "test.jpg", "type": "image/jpeg", "data": "MTI="}
        body = json.dumps(payload).encode()
        denied = await asgi_request(app, "POST", "/relay/app/upload/image-chunk", {"Content-Type": "application/json"}, body)
        self.assertEqual(denied.status_code, 401)
        headers = {**await self.login_headers(), "Content-Type": "application/json"}
        first = await asgi_request(app, "POST", "/relay/app/upload/image-chunk", headers, body)
        self.assertEqual(first.json(), {"received": 2})
        payload.update(offset=2, data="MzQ=")
        last = await asgi_request(app, "POST", "/relay/app/upload/image-chunk", headers, json.dumps(payload).encode())
        self.assertEqual(last.status_code, 200)
        downloaded = await self.request("GET", last.json()["url"], headers=headers)
        self.assertEqual(downloaded.body, b"1234")

    async def test_chunked_image_upload_large_and_cancel(self):
        headers = {**await self.login_headers(), "Content-Type": "application/json"}
        with patch("server.main.attachment_store", AttachmentStore(Path(self.temporary_directory.name) / "chunk-uploads")):
            data = bytes(range(256)) * 17531
            payload = {"id": "b" * 32, "total": len(data), "name": "large.jpg", "type": "image/jpeg"}
            for offset in range(0, len(data), 128 * 1024):
                payload.update(offset=offset, data=base64.b64encode(data[offset:offset + 128 * 1024]).decode("ascii"))
                response = await asgi_request(app, "POST", "/relay/app/upload/image-chunk", headers, json.dumps(payload).encode())
                self.assertEqual(response.status_code, 200)
            downloaded = await self.request("GET", response.json()["url"], headers=headers)
            self.assertEqual(downloaded.body, data)
            payload.update(id="c" * 32, offset=0, data=base64.b64encode(data[:128 * 1024]).decode("ascii"))
            await asgi_request(app, "POST", "/relay/app/upload/image-chunk", headers, json.dumps(payload).encode())
            cancelled = await self.request("DELETE", "/relay/app/upload/image-chunk/" + "c" * 32, headers=headers)
            self.assertEqual(cancelled.status_code, 204)
            resumed = await asgi_request(app, "POST", "/relay/app/upload/image-chunk", headers, json.dumps({**payload, "offset": 128 * 1024}).encode())
            self.assertEqual(resumed.status_code, 409)

    async def test_json_image_upload_and_validation(self):
        headers = {**await self.login_headers(), "Content-Type": "application/json"}
        uploaded = await asgi_request(app, "POST", "/relay/app/upload?name=tiny.png", headers,
                                      b'{"type":"image/png","data":"MTIzNA=="}')
        self.assertEqual(uploaded.status_code, 201)
        downloaded = await self.request("GET", uploaded.json()["url"], headers=headers)
        self.assertEqual(downloaded.body, b"1234")
        invalid = await asgi_request(app, "POST", "/relay/app/upload?name=tiny.png", headers,
                                     b'{"type":"image/png","data":"!"}')
        self.assertEqual(invalid.status_code, 400)
        oversized = await asgi_request(app, "POST", "/relay/app/upload?name=tiny.png", headers,
                                       b'{"type":"image/png","data":"MTIzNDU="}')
        self.assertEqual(oversized.status_code, 413)

        with patch("server.main.attachment_store", AttachmentStore(Path(self.temporary_directory.name) / "json-uploads")):
            data = b"x" * 819200
            encoded = base64.b64encode(data).decode("ascii")
            body = json.dumps({"type": "image/jpeg", "data": encoded}).encode()
            large = await asgi_request(app, "POST", "/relay/app/upload?name=large.jpg", headers, body)
            self.assertEqual(large.status_code, 201)
            downloaded = await self.request("GET", large.json()["url"], headers=headers)
            self.assertEqual(downloaded.body, data)

    async def test_image_test_route_passes_uploaded_reference_image(self):
        headers = await self.login_headers()
        store = AttachmentStore(Path(self.temporary_directory.name) / "image-test-uploads")
        uploaded = store.upload("ref.png", "image/png", b"1234")
        text = store.upload("note.txt", "text/plain", b"notes")
        profile = {"label": "test", "base_url": "https://example.test/v1", "model": "model", "key": "private"}
        body = {"profile": profile, "prompt": "改色", "references": [uploaded], "request_id": "a" * 32, "channel": "codex", "mode": "external"}
        with patch("server.main.attachment_store", store), patch("server.main.visual_service") as service:
            service.test_generate = AsyncMock(return_value={"id": "job", "status": "queued"})
            response = await self.request("POST", "/relay/app/imagen/config/test", body, headers=headers)
            self.assertEqual(response.status_code, 200)
            call = service.test_generate.await_args
            self.assertEqual(call.args[1], "改色")
            self.assertEqual(call.args[2], "a" * 32)
            self.assertEqual(call.kwargs["references"][0]["url"], uploaded["url"])
            self.assertEqual(call.kwargs["references"][0]["reference"], "ref.png")
            service.test_generate.reset_mock()
            rejected = await self.request("POST", "/relay/app/imagen/config/test",
                                          {**body, "references": [text]}, headers=headers)
            self.assertEqual(rejected.status_code, 400)
            self.assertEqual(rejected.json()["error"], "参考文件必须是图片")
            service.test_generate.assert_not_awaited()

    async def test_memory_observability_routes_are_authenticated_and_read_only(self):
        unauthorized = await self.request("GET", "/relay/app/memory-center/injections")
        self.assertEqual(unauthorized.status_code, 401)
        headers = await self.login_headers()
        self.storage.bind_conversation("observed", "codex", "codex")
        user = self.storage.save_message(
            "observed", "sienna", "codex", "user", "问题", [],
        )
        assistant = self.storage.save_message(
            "observed", "lucien", "codex", "assistant", "回答", [],
        )
        event_id = self.memory_observability.begin(
            "observed", user["id"], "codex", "explicit_blocks",
        )
        self.memory_observability.save_retrieval(event_id, "explicit_blocks", [{
            "classification": "long_term_memory",
            "source_type": "ob_breath",
            "source_id": None,
            "title": "OB 组合块",
            "retrieval_status": "succeeded",
            "selection_status": "selected",
            "original_text": "原始",
            "injected_text": "实际发送",
        }])
        self.memory_observability.context_prepared(event_id)
        self.memory_observability.submission_attempted(event_id)
        self.memory_observability.finish(
            event_id, "succeeded", assistant_message_id=assistant["id"],
        )

        listing = await self.request(
            "GET", "/relay/app/memory-center/injections?limit=1", headers=headers,
        )
        detail = await self.request(
            "GET", f"/relay/app/memory-center/injections/{event_id}", headers=headers,
        )
        message = await self.request(
            "GET", f"/relay/app/messages/{assistant['id']}/memory", headers=headers,
        )
        writes = await self.request(
            "GET", "/relay/app/memory-center/writes", headers=headers,
        )
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.json()["items"][0]["id"], event_id)
        self.assertEqual(detail.json()["items"][0]["injected_text"], "实际发送")
        self.assertEqual(message.json()["availability"], "recorded")
        self.assertEqual(writes.json()["items"], [])
        missing = await self.request(
            "GET", "/relay/app/memory-center/injections/999999", headers=headers,
        )
        self.assertEqual(missing.status_code, 404)

    async def test_default_upload_limit_accepts_common_image_sizes_through_ten_megabytes(self):
        headers = await self.login_headers()
        root = Path(self.temporary_directory.name) / "boundary-uploads"
        boundary_store = AttachmentStore(root)
        with patch("server.main.attachment_store", boundary_store):
            for megabytes in (1, 2, 3, 5, 10):
                with self.subTest(megabytes=megabytes):
                    size = megabytes * 1024 * 1024
                    response = await asgi_request(
                        app,
                        "POST",
                        f"/relay/app/upload?name={megabytes}mb.png",
                        {**headers, "Content-Type": "image/png"},
                        bytes(size),
                    )
                    self.assertEqual(response.status_code, 201)
                    self.assertEqual(response.json()["size"], size)

            too_large = await asgi_request(
                app,
                "POST",
                "/relay/app/upload?name=over-limit.png",
                {**headers, "Content-Type": "image/png"},
                bytes(50 * 1024 * 1024 + 1),
            )
            self.assertEqual(too_large.status_code, 413)
            self.assertEqual(too_large.json(), {"error": "body too large"})

    async def test_cancel_queued_group_before_persistence(self):
        headers = await self.login_headers()
        release = asyncio.Event()

        async def reply(*args):
            await release.wait()
            return "ok"

        self.coordinator.codex_reply = reply
        try:
            for turn in ("one", "two"):
                sent = await self.request("POST", "/relay/app/send", {
                    "conversation_id": "main", "text": turn, "turn_id": turn, "bubbles": ["first"],
                }, headers)
                self.assertEqual(sent.status_code, 202)
            self.assertTrue(sent.json()["queued"])
            cancelled = await self.request("DELETE", "/relay/app/queue/two?conversation_id=main", None, headers)
            self.assertEqual(cancelled.status_code, 200)
        finally:
            release.set()
            await self.coordinator.wait_idle("main")
        self.assertEqual([m["text"] for m in self.storage.history("main", 0, 10)], ["first", "one", "ok"])

    async def test_public_sse_emits_each_stored_message_once_in_order(self):
        self.assertIn("/relay/app/stream", {route.path for route in app.routes})
        response = await stream_events("sse-chat")
        stream = response.body_iterator
        self.assertIn("no-cache", response.headers["cache-control"])
        self.assertEqual(response.headers["x-accel-buffering"], "no")
        await anext(stream)
        headers = await self.login_headers()
        sent = await self.request("POST", "/relay/app/send", {
            "conversation_id": "sse-chat", "text": "hello",
        }, headers)
        self.assertEqual(sent.status_code, 202)
        user_frame = await anext(stream)
        await self.coordinator.wait_idle("sse-chat")
        assistant_frame = await anext(stream)
        frames = [json.loads(frame.removeprefix("data: ")) for frame in (user_frame, assistant_frame)]
        self.assertEqual([item["text"] for item in frames], ["hello", "CODEX:ok"])
        self.assertEqual(len(self.storage.history("sse-chat", 0, 10)), 2)
        await stream.aclose()

    async def test_local_notification_switch_and_test_are_authenticated_and_independent(self):
        from server.mobile_notifications import MobileNotifications

        path = "/relay/app/local-notifications"
        headers = await self.login_headers()
        notifier = MobileNotifications(Path(self.temporary_directory.name) / "enabled", "18788")
        with (
            patch("server.main.mobile_notifications", notifier),
            patch.object(notifier, "unavailable_reason", return_value=""),
            patch.object(notifier, "send", return_value=""),
        ):
            denied = await self.request("PUT", path, {"enabled": True})
            self.assertEqual(denied.status_code, 401)
            self.assertFalse((await self.request("GET", path, headers=headers)).json()["enabled"])
            self.assertTrue((await self.request("PUT", path, {"enabled": True}, headers)).json()["enabled"])
            self.assertFalse((await self.request("PUT", path, {"enabled": False}, headers)).json()["enabled"])
            category = await self.request("PUT", path, {"enabled": True, "source": "reading_annotation"}, headers)
            self.assertFalse(category.json()["enabled"])
            self.assertTrue(category.json()["categories"]["reading_annotation"])
            pending = await self.request("PUT", path, {"enabled": True, "source": "agent_task"}, headers)
            self.assertEqual(pending.status_code, 422)
            self.assertEqual((await self.request("POST", path + "/test", {}, headers)).status_code, 200)
            notifier.send.assert_awaited_once_with(test=True)
            self.assertFalse(notifier.enabled())
            notifier.send.return_value = "请检查系统通知权限"
            problem = await self.request("POST", path + "/test", {}, headers)
            self.assertEqual(problem.status_code, 503)
            self.assertIn("权限", problem.json()["error"])

    async def test_settings_and_push_call_only_explicit_service_actions(self):
        headers = await self.login_headers()
        capabilities = [{
            "id": "codex-a", "display_name": "Codex A",
            "supported_reasoning_efforts": ["low", "high"],
            "default_reasoning_effort": "low",
        }, {
            "id": "codex-hidden", "display_name": "Hidden model", "visibility": "hide",
            "supported_reasoning_efforts": ["low", "medium", "high", "xhigh", "max", "ultra"],
            "default_reasoning_effort": "low",
        }]
        with (
            patch("server.main.list_codex_models", return_value=["codex-a"]),
            patch("server.main.list_codex_model_capabilities", return_value=capabilities),
        ):
            settings = await self.request("GET", "/relay/app/settings", headers=headers)
        self.assertEqual(settings.status_code, 200)
        self.assertEqual(settings.json()["codex_models"], ["codex-a"])
        self.assertEqual(settings.json()["codex_model_capabilities"], capabilities)
        self.assertEqual(settings.json()["chat_model"]["model"], "chat-model")
        with patch("server.main.list_codex_model_capabilities", return_value=capabilities):
            chat_model = await self.request("PUT", "/relay/app/settings/chat-model", {
                "model": "codex-a", "reasoning_effort": "high",
            }, headers)
            unsupported = await self.request("PUT", "/relay/app/settings/chat-model", {
                "model": "codex-a", "reasoning_effort": "xhigh",
            }, headers)
            hidden = await self.request("PUT", "/relay/app/settings/chat-model", {
                "model": "codex-hidden", "reasoning_effort": "ultra",
            }, headers)
        self.assertEqual(hidden.status_code, 200)
        self.assertEqual(hidden.json()["chat_model"]["reasoning_effort"], "ultra")
        self.assertEqual(chat_model.json()["chat_model"]["resolved_model"], "codex-a")
        self.assertEqual(chat_model.json()["chat_model"]["reasoning_effort"], "high")
        self.assertEqual(unsupported.status_code, 400)
        updated = await self.request("PUT", "/relay/app/settings/claude/anthropic_compatible", {
            "base_url": "https://gateway.test/v1", "api_key": "key", "model": "model",
            "vision_enabled": True,
        }, headers)
        self.assertEqual(updated.status_code, 200)
        models = await self.request("POST", "/relay/app/settings/claude/anthropic_compatible/models", {
            "base_url": "https://gateway.test/v1", "api_key": "key",
        }, headers)
        self.assertEqual(models.json(), {"models": ["model-a", "model-b"]})
        self.assertEqual((await self.request("GET", "/relay/app/vapid_public", headers=headers)).json(), {"key": "public-key"})
        subscription = {"endpoint": "https://push.test/1", "keys": {"p256dh": "p", "auth": "a"}}
        await self.request("POST", "/relay/app/subscribe", subscription, {**headers, "User-Agent": "phone"})
        before_invalid = len(self.services.calls)
        invalid = await self.request("POST", "/relay/app/subscribe", {
            "endpoint": "http://not-secure", "keys": {"p256dh": "p", "auth": "a"},
        }, headers)
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(invalid.json(), {"error": "invalid subscription"})
        self.assertEqual(len(self.services.calls), before_invalid)
        await self.request("POST", "/relay/app/unsubscribe", {"endpoint": subscription["endpoint"]}, headers)
        await self.request("POST", "/relay/app/push_test", {}, headers)
        self.assertEqual([name for name, _ in self.services.calls[:9]], [
            "settings", "update_chat_settings", "update_chat_settings", "update_settings", "list_models",
            "vapid_public_key", "subscribe", "unsubscribe", "test_push",
        ])

    async def test_invalid_public_request_uses_stable_error_shape(self):
        headers = await self.login_headers()
        cases = (
            ("POST", "/relay/app/subscribe", {"endpoint": "https://push.test/1"}),
            ("PATCH", "/relay/app/conversations/main", {"title": "x" * 121}),
        )
        for method, path, body in cases:
            with self.subTest(path=path):
                response = await self.request(method, path, body, headers)
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.json(), {"error": "invalid request"})

    async def test_busy_and_provider_unavailable_fail_without_breaking_codex_chat(self):
        headers = await self.login_headers()
        release = asyncio.Event()

        async def blocked_reply(_conversation_id, _message_id, _external, _attachments):
            await release.wait()
            return "done"

        self.coordinator.codex_reply = blocked_reply
        await self.request("POST", "/relay/app/send", {"text": "hold"}, headers)
        busy = await self.request("PUT", "/relay/app/settings/claude/anthropic_compatible", {
            "base_url": "https://gateway.test/v1", "api_key": "key", "model": "model",
        }, headers)
        self.assertEqual(busy.status_code, 409)
        release.set()
        await self.coordinator.wait_idle("main")

        self.services.fail = True
        unavailable = await self.request("GET", "/relay/app/settings", headers=headers)
        self.assertEqual(unavailable.status_code, 503)
        self.assertEqual(unavailable.json(), {"error": "service unavailable"})
        self.coordinator.codex_reply = lambda *_args: asyncio.sleep(0, result="still works")
        sent = await self.request("POST", "/relay/app/send", {"conversation_id": "offline", "text": "hello"}, headers)
        self.assertEqual(sent.status_code, 202)
        with self.assertLogs("server.replies", level="WARNING"):
            await self.coordinator.wait_idle("offline")
        self.assertEqual([row["text"] for row in self.storage.history("offline", 0, 10)], ["hello", "still works"])


class HealthTest(unittest.IsolatedAsyncioTestCase):
    async def test_health(self):
        self.assertIn("/relay/healthz", {route.path for route in app.routes})
        self.assertEqual(await relay_health(), {"ok": True})


    def test_start_script_pins_relay_secret_to_env_file(self):
        script = (WEB_ROOT.parent / "start-relay.ps1").read_text(encoding="utf-8")
        self.assertIn("if ($name -eq 'RELAY_SECRET')", script)
        self.assertIn("$relaySecretFromFile = $value", script)
        self.assertIn("$env:RELAY_SECRET = $relaySecretFromFile", script)


class FakeCoordinator:
    def __init__(self):
        self.calls = []
        self.any_busy = True

    async def submit(self, *args):
        self.calls.append(args)
        return {"id": 17}

    async def retry(self, *args):
        self.calls.append(args)
        return {"id": args[0], "meta": {"reply_status": "retrying"}}


class ReplyRouteTest(unittest.IsolatedAsyncioTestCase):
    async def test_send_route_forwards_only_structured_fields_to_coordinator(self):
        coordinator = FakeCoordinator()
        body = ReplySend(
            conversation_id="main",
            sender_id="sienna",
            agent_id="codex",
            provider_id="codex",
            text="hello",
            attachments=[{"url": "/relay/uploads/file.txt", "name": "file.txt"}],
        )

        with patch("server.main.reply_coordinator", coordinator):
            result = await send_reply(body)

        self.assertEqual(result, {"id": 17})
        self.assertEqual(coordinator.calls, [(
            "main",
            "sienna",
            "codex",
            "codex",
            "hello",
            [{"url": "/relay/uploads/file.txt", "name": "file.txt"}],
        )])

    async def test_retry_route_forwards_the_existing_assistant_message(self):
        coordinator = FakeCoordinator()
        with patch("server.main.reply_coordinator", coordinator):
            result = await retry_reply(23, ReplyRetry(mode="failure_retry"))

        self.assertEqual(result["id"], 23)
        self.assertEqual(coordinator.calls, [(23, "failure_retry")])


class FakeRequest:
    def __init__(self, content: bytes, content_type: str):
        self.content = content
        self.headers = {"content-type": content_type}

    async def stream(self):
        yield self.content


class AttachmentRouteTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        root = Path(self.temporary_directory.name)
        self.storage = ChatStorage(root / "relay.db")
        self.attachments = AttachmentStore(root / "uploads", max_bytes=4)
        self.storage_patch = patch("server.main.storage", self.storage)
        self.attachments_patch = patch("server.main.attachment_store", self.attachments)
        self.storage_patch.start()
        self.attachments_patch.start()

    def tearDown(self):
        self.attachments_patch.stop()
        self.storage_patch.stop()
        self.temporary_directory.cleanup()

    async def test_upload_download_and_resolve(self):
        uploaded = await upload_attachment(FakeRequest(b"1234", "image/png"), "tiny.png")
        stored_name = uploaded["url"].removeprefix("/relay/uploads/")

        downloaded = download_attachment(stored_name)
        self.assertEqual(Path(downloaded.path).read_bytes(), b"1234")
        self.assertEqual(downloaded.media_type, "image/png")

        resolved = self.attachments.resolve([uploaded])
        self.assertTrue(Path(resolved[0]["path"]).is_file())


class ContextOrchestrationTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 1.0

    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.storage = ChatStorage(Path(self.temporary_directory.name) / "relay.db")
        self.storage_patch = patch("server.main.storage", self.storage)
        self.storage_patch.start()

    def tearDown(self):
        self.storage_patch.stop()
        self.temporary_directory.cleanup()

    def save_long_history(self) -> list[dict[str, object]]:
        self.storage.bind_conversation("main", "codex", "codex")
        return [
            self.storage.save_message(
                "main",
                "sienna" if index % 2 else "lucien",
                "codex",
                "user" if index % 2 else "assistant",
                f"raw-{index}-" + "界" * 2_000,
                [{"name": "current.txt"}] if index == 25 else [],
            )
            for index in range(1, 26)
        ]

    async def test_fastapi_projects_sqlite_history_before_adding_external_context(self):
        messages = self.save_long_history()
        summary_requests = []

        async def fake_summary(request, **_kwargs):
            summary_requests.append(request)
            source_id = next(row["id"] for row in request.messages if row["role"] == "user")
            return json.dumps(
                {
                    "items": [
                        {
                            "kind": "active",
                            "text": "continue this",
                            "source_message_ids": [source_id],
                        }
                    ],
                    "bridge": "",
                }
            )

        body = ChatRequest(
            conversation_id="main",
            current_message_id=messages[-1]["id"],
            home_memory="home secret",
            ob_memory="OB secret",
            xinchao_session={"text": "weather secret"},
        )
        with patch("server.main.summarize_context", new=fake_summary):
            model_input = await prepare_chat_prompt(body)
            prompt = serialize_model_input(model_input)

        self.assertGreater(len(summary_requests), 1)
        summary_input = json.dumps(
            {
                "capsule": summary_requests[0].previous_capsule,
                "messages": [row for request in summary_requests for row in request.messages],
            },
            ensure_ascii=False,
        )
        self.assertNotIn("home secret", summary_input)
        self.assertNotIn("OB secret", summary_input)
        self.assertNotIn("weather secret", summary_input)
        self.assertNotIn("home secret", prompt)
        self.assertNotIn("OB secret", prompt)
        self.assertNotIn("<shared_memory>", prompt)
        self.assertNotIn("weather secret", prompt)
        self.assertEqual(prompt.count(str(messages[-1]["text"])), 1)
        _, saved_state = self.storage.load_projection_inputs("main", messages[-1]["id"])
        self.assertEqual(saved_state["covered_through_message_id"], summary_requests[-1].proposed_covered_through_message_id)
        self.assertEqual(len(self.storage.history("main", 0, 100)), 25)

    async def test_memory_library_filters_and_manages_without_touching_sources(self):
        from server.main import browse_memory_library, manage_library_memory, read_library_memory
        from server.memory_transfer import MemoryTransfer

        source = self.storage.save_message("main", "sienna", "codex", "user", "原始对话", [])
        record = self.storage.create_memory("本地长期记忆", source["id"])
        transfer = MemoryTransfer(self.storage)
        original = "旧日记\n" + "正文" * 1200 + "\n"
        preview = transfer.preview(json.dumps([{"content": original, "sources": [{"text": "旧系统原话"}],
                                               "revisions": [{"content": "旧版正文"}]}]).encode())
        transfer.advance(preview["id"])
        first = browse_memory_library("", 2**63 - 1, 1)
        imported_id = first["items"][0]["id"]
        self.assertEqual(browse_memory_library("", first["next_cursor"], 1)["items"][0]["id"], record["id"])
        self.assertEqual(browse_memory_library("本地", 2**63 - 1, 24)["items"][0]["id"], record["id"])
        detail = read_library_memory(imported_id)
        self.assertEqual(detail["content"], original)
        self.assertEqual(detail["sources"][0]["text"], "旧系统原话")
        self.assertEqual(read_library_memory(record["id"])["sources"][0]["text"], "原始对话")
        manage_library_memory(imported_id, pinned=True)
        self.assertEqual(browse_memory_library("", 2**63 - 1, 24, layer="pinned")["items"][0]["id"], imported_id)
        manage_library_memory(imported_id, archived=True)
        archived = browse_memory_library("", 2**63 - 1, 24, layer="archived")["items"]
        self.assertEqual([item["id"] for item in archived], [imported_id])
        self.assertEqual(read_library_memory(imported_id)["content"], original)
        self.assertEqual(read_library_memory(imported_id)["revisions"], detail["revisions"])
        self.assertEqual(self.storage.message_by_id(source["id"])["text"], "原始对话")

    async def test_recent_memory_shows_genuine_chat_and_reading_sources(self):
        from server.main import recent_memory_interactions

        chat = self.storage.save_message("chat-fixture", "sienna", "codex", "user", "聊天原话", [])
        self.storage.save_message("chat-fixture", "lucien", "codex", "assistant", "聊天回应", [],
                                  reply_to_message_id=chat["id"])
        self.storage.save_message("chat-fixture", "lucien", "codex", "assistant", "失败回复", [],
                                  reply_to_message_id=chat["id"], reply_status="failed")
        generated = self.storage.save_message("reading-fixture", "co-reading", "codex", "user", "书页提示", [])
        self.storage.save_message("reading-fixture", "lucien", "codex", "assistant", "无真实交互", [],
                                  reply_to_message_id=generated["id"])
        read = self.storage.save_message(
            "reading-fixture", "co-reading", "codex", "user", "系统共读提示", [],
            turn_context="私有提示\n【共读真实 Sienna 事件】\n真的读书感想",
        )
        self.storage.save_message("reading-fixture", "lucien", "codex", "assistant",
                                  '{"action":"chat","text":"共读原话"}', [], reply_to_message_id=read["id"])

        items = recent_memory_interactions("all")["items"]
        self.assertEqual([item["space"] for item in items], ["reading", "chat"])
        reading, = recent_memory_interactions("reading")["items"]
        self.assertEqual(reading["conversation_id"], "reading-fixture")
        self.assertEqual([source["text"] for source in reading["sources"]], ["真的读书感想", "共读原话"])
        self.assertEqual(reading["sources"][0]["id"], read["id"])

    async def test_memory_transfer_routes_preview_before_writes_and_return_private_backup(self):
        base = "/relay/app/memory-transfer"
        body = json.dumps([{"content": "历史日记" * 1000, "occurred_at": "2021-01-01"}]).encode()
        auth = patch("server.main.relay_auth._secret", PUBLIC_SECRET)
        auth.start()
        self.addCleanup(auth.stop)

        async def request(method, path, data=b""):
            return await asgi_request(app, method, path, {"Authorization": f"Bearer {PUBLIC_SECRET}"}, data)

        unauthenticated = await asgi_request(app, "GET", base + "/export")
        self.assertEqual(unauthenticated.status_code, 401)
        with patch("server.main.memory_organizer.wake") as wake:
            preview = await request("POST", base + "/imports", body)
            self.assertEqual(preview.status_code, 201)
            self.assertEqual(self.storage.search_memories("历史日记", 5), [])
            path = f"{base}/imports/{preview.json()['id']}"
            result = await request("POST", path + "/advance")
            self.assertEqual(result.json()["inserted"], 1)
            wake.assert_called_once()
        snapshot = await request("GET", base + "/export")
        self.assertEqual(snapshot.headers["cache-control"], "no-store")
        self.assertEqual(snapshot.json()["memories"][0]["content"], "历史日记" * 1000)
        backup = await request("GET", path + "/backup")
        self.assertEqual(backup.json()["memories"], [])
        rollback = await request("POST", path + "/rollback")
        self.assertEqual(rollback.json()["rolled_back"], 1)

    async def test_model_library_routes_are_independent_and_reject_wrong_types(self):
        from server.integrations import LocalExecutor
        from server.main import (
            MemoryOrganizerSettings, MemoryRecallSettings, SummarySettingsUpdate,
            get_memory_recall_settings, update_memory_organizer_settings,
            update_memory_recall_settings, update_summary_settings,
        )
        from fastapi import HTTPException

        provider = "openai_compatible"
        executor = LocalExecutor(self.storage, Path(self.temporary_directory.name) / "models.json", {})
        profiles = {}
        for model, kind in (
            ("chat", "llm"), ("summary", "llm"), ("organize", "llm"),
            ("vector", "embedding"), ("rank", "reranker"),
        ):
            saved = await executor.update_settings(provider, {
                "profile_id": "", "base_url": "https://models.test/v1", "api_key": "test-key",
                "model": model, "model_kind": kind,
            })
            config = next(item for item in saved if item["provider_id"] == provider)
            profiles[model] = config["profiles"][-1]["id"]
        await executor.use_profile(provider, profiles["chat"])

        with (
            patch("server.main.local_executor", executor),
            patch("server.main.memory_organizer.wake"),
        ):
            invalid = [
                (update_summary_settings, SummarySettingsUpdate(
                    base_rules="摘要", model_provider=provider, profile_id=profiles["vector"])),
                (update_memory_organizer_settings, MemoryOrganizerSettings(
                    model_provider=provider, profile_id=profiles["rank"])),
                (update_memory_recall_settings, MemoryRecallSettings(
                    embedding={"provider": provider, "profile_id": profiles["rank"]})),
                (update_memory_recall_settings, MemoryRecallSettings(
                    reranker={"provider": provider, "profile_id": profiles["chat"]})),
            ]
            for update, body in invalid:
                with self.assertRaises(HTTPException) as error:
                    await update(body)
                self.assertEqual(error.exception.status_code, 422)
            await update_summary_settings(SummarySettingsUpdate(
                base_rules="摘要", model_provider=provider, profile_id=profiles["summary"]))
            await update_memory_organizer_settings(MemoryOrganizerSettings(
                model_provider=provider, profile_id=profiles["organize"]))
            await update_memory_recall_settings(MemoryRecallSettings(
                min_relevance=.92, relative_enabled=False, relative_margin=.08,
                embedding={"provider": provider, "profile_id": profiles["vector"]},
                reranker={"provider": provider, "profile_id": profiles["rank"]},
            ))
            recall = await get_memory_recall_settings()
            legacy_update = await update_memory_recall_settings(MemoryRecallSettings(
                embedding={"provider": provider, "profile_id": profiles["vector"]},
            ))
            self.assertEqual(legacy_update["memory_recall"]["reranker"]["profile_id"], profiles["rank"])
            disabled = await update_memory_recall_settings(MemoryRecallSettings(reranker=None))
            self.assertIsNone(disabled["memory_recall"]["reranker"])
            self.assertEqual(disabled["memory_recall"]["embedding"]["profile_id"], profiles["vector"])
            self.assertEqual(legacy_update["memory_recall"]["min_relevance"], .92)
            self.assertFalse(legacy_update["memory_recall"]["relative_enabled"])
            self.assertEqual(legacy_update["memory_recall"]["relative_margin"], .08)
            restored = await update_memory_recall_settings(MemoryRecallSettings(min_relevance=.75))
            self.assertEqual(restored["memory_recall"]["min_relevance"], .75)
        self.assertEqual(recall["memory_recall"]["min_relevance"], .92)
        self.assertEqual(recall["memory_recall"]["embedding"]["profile_id"], profiles["vector"])
        self.assertEqual(recall["memory_recall"]["reranker"]["profile_id"], profiles["rank"])
        self.assertEqual(self.storage.get_summary_settings()["profile_id"], profiles["summary"])
        self.assertEqual(self.storage.memory_organizer_settings()["profile_id"], profiles["organize"])
        self.assertEqual(executor.resolve_route(provider).profile_id, profiles["chat"])

    async def test_model_deletion_preview_preserves_used_routes_and_history(self):
        from server.integrations import LocalExecutor, ProviderError
        from server.main import ProviderDeletion, delete_provider_settings, preview_provider_deletion

        provider = "openai_compatible"
        executor = LocalExecutor(self.storage, Path(self.temporary_directory.name) / "models.json", {})
        await executor.update_settings(provider, {"profile_id": "", "base_url": "https://models.test/v1", "api_key": "key", "model": "chat"})
        profile = executor.saved[provider]["profiles"][0]["id"]
        await executor.use_profile(provider, profile)
        self.storage.bind_conversation("main", "claude", provider)
        message = self.storage.save_message("main", "sienna", "claude", "user", "history", [])
        self.storage.set_summary_settings({"model_provider": provider, "profile_id": profile})
        with (
            patch("server.main.local_executor", executor),
            patch("server.main.action_service.settings", return_value={}),
            patch("server.main.dream_service.settings", return_value={}),
        ):
            preview = await preview_provider_deletion(provider, "model", profile)
            self.assertIn("对话选用配置", preview["items"][0]["uses"])
            self.assertIn("摘要", preview["items"][0]["uses"])
            response = await delete_provider_settings(provider, ProviderDeletion(scope="model", identifier=profile, confirmed_ids=[profile]))
            self.assertIn("claude", response)
        self.assertEqual(self.storage.get_conversation("main")["provider_id"], provider)
        self.assertEqual(self.storage.get_summary_settings()["profile_id"], profile)
        self.assertEqual(self.storage.message_by_id(message["id"])["text"], "history")
        with self.assertRaises(ProviderError):
            executor.resolve_route(provider)

    async def test_codex_dream_uses_completed_snapshot_and_rejects_missing_snapshot(self):
        from server.codex_app_server import CodexAppServerEvent
        from server.main import _generate_dream_text

        settings = {"model_provider": "codex", "profile_id": "", "model": "mock"}
        final = '<dream>{"title":"海边","body":"我走到了海边。"}</dream>'
        for completed_text in (final, ""):
            async def events(*args, **kwargs):
                yield CodexAppServerEvent("text_delta", "<dream>{")
                yield CodexAppServerEvent("completed", completed_text)

            with patch("server.main._codex_events", events), patch("server.main.build_policy_command"):
                if completed_text:
                    self.assertEqual(await _generate_dream_text("prompt", "main", settings), final)
                else:
                    with self.assertRaises(ProviderError):
                        await _generate_dream_text("prompt", "main", settings)

    async def test_memory_organizer_settings_and_manual_run_are_separate_from_summary(self):
        from server.main import (
            MemoryOrganizerSettings, OrganizerConversationSettings,
            get_conversation_memory_organizer, queue_conversation_memory_organizer,
            update_conversation_memory_organizer, update_memory_organizer_settings,
        )

        self.storage.bind_conversation("main", "codex", "codex")
        self.storage.set_summary_additional_prompt("main", "摘要规则")
        self.storage.save_context_state("main", {"summary": "保留现有摘要"})
        with patch("server.main.memory_organizer.wake") as wake:
            await update_memory_organizer_settings(MemoryOrganizerSettings(enabled=True))
            await update_conversation_memory_organizer("main", OrganizerConversationSettings(instructions="整理规则"))
            started = await queue_conversation_memory_organizer("main")
        wake.assert_called()
        result = await get_conversation_memory_organizer("main")
        self.assertEqual(result["instructions"], "整理规则")
        self.assertEqual(started, {"started": True})
        self.assertEqual(result["runs"], [])
        conversation = self.storage.get_conversation("main")
        self.assertEqual(conversation["summary_additional_prompt"], "摘要规则")
        self.assertEqual(json.loads(conversation["context_state"]), {"summary": "保留现有摘要"})

    async def test_manual_summary_saves_and_preserves_concurrent_edits(self):
        from server.main import SummaryContentEdit, compress_conversation_summary, edit_conversation_summary

        self.save_long_history()
        with patch("server.main._summarize_for_conversation", new=AsyncMock(return_value="一段摘要")):
            result = await compress_conversation_summary("main")
        self.assertTrue(result["changed"])
        self.assertEqual(result["text"], "\n\n".join(["一段摘要"] * 3))
        self.assertEqual(len(self.storage.history("main", 0, 100)), 25)
        edited = await edit_conversation_summary(
            "main", SummaryContentEdit(updated_at=result["updated_at"], text="人工修订"),
        )
        self.assertEqual(edited["text"], "人工修订")
        self.assertTrue(edited["manually_edited"])

        # A new edit made while the model works must not be overwritten.
        self.storage.save_context_state("main", {"edited": True})

        async def concurrent_edit(*args):
            self.storage.save_context_state("main", {"edited": "newer"})
            return "另一段摘要"

        with patch("server.main._summarize_for_conversation", new=concurrent_edit):
            with self.assertRaises(HTTPException) as error:
                await compress_conversation_summary("main")
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(json.loads(self.storage.get_conversation("main")["context_state"]), {"edited": "newer"})

    async def test_manual_summary_distinguishes_no_work_provider_validation_and_save(self):
        import sqlite3
        from server.main import compress_conversation_summary
        from server.integrations import ProviderError

        self.storage.bind_conversation("main", "codex", "codex")
        self.storage.save_message("main", "sienna", "codex", "user", "你好", [])
        with patch("server.main._summarize_for_conversation", new_callable=AsyncMock) as summarize:
            result = await compress_conversation_summary("main")
        self.assertFalse(result["changed"])
        self.assertEqual(result["summary_status"], "not_needed")
        summarize.assert_not_awaited()

        self.save_long_history()
        for response, expected, message in (
            (ProviderError("provider unavailable"), 502, "模型调用失败"),
            ("引用【消息#999999】", 422, "内容校验失败"),
        ):
            summarize = AsyncMock(side_effect=response) if isinstance(response, Exception) else AsyncMock(return_value=response)
            with patch("server.main._summarize_for_conversation", new=summarize):
                with self.assertRaises(HTTPException) as error:
                    await compress_conversation_summary("main")
            self.assertEqual(error.exception.status_code, expected)
            self.assertIn(message, error.exception.detail)

        with (
            patch("server.main._summarize_for_conversation", new=AsyncMock(return_value="有效摘要")),
            patch.object(self.storage, "save_context_state_if_unchanged", side_effect=sqlite3.OperationalError("disk full")),
        ):
            with self.assertRaises(HTTPException) as error:
                await compress_conversation_summary("main")
        self.assertEqual(error.exception.status_code, 503)
        self.assertIn("保存失败", error.exception.detail)

    async def test_automatic_summary_save_failure_preserves_history_and_reports_failure(self):
        import sqlite3

        messages = self.save_long_history()
        diagnostics = []
        with (
            patch("server.main._summarize_for_conversation", new=AsyncMock(return_value="有效摘要")),
            patch.object(self.storage, "save_context_state_if_unchanged", side_effect=sqlite3.OperationalError("disk full")),
        ):
            model_input = await prepare_chat_prompt(
                ChatRequest(conversation_id="main", current_message_id=messages[-1]["id"]),
                diagnostics.append, automatic_memory_recall=False,
            )
        self.assertEqual(diagnostics[0]["summary_status"], "save_failed")
        self.assertEqual(diagnostics[0]["projection_mode"], "fallback")
        self.assertNotIn("raw-1-", serialize_model_input(model_input))
        self.assertTrue(diagnostics[0]["history_notice"])
        self.assertEqual(len(self.storage.history("main", 0, 100)), 25)
        self.assertFalse(self.storage.get_conversation("main")["context_state"])
        from server.main import get_conversation_summary

        with patch("server.main.recent_reply_diagnostics", return_value=[
            {"conversation_id": "another", "summary_status": "model_failed", "summary_detail": "另一个会话"},
            {"conversation_id": "main", **diagnostics[0]},
        ]):
            result = await get_conversation_summary("main")
        self.assertIn("保存失败", result["automatic_summary_error"])

    async def test_collection_preview_misses_are_not_cached_and_failures_only_log_metadata(self):
        from fastapi import HTTPException
        from server.main import get_collection_work_thumbnail, report_collection_thumbnail_failure
        with tempfile.TemporaryDirectory() as directory:
            with patch("server.collections.work_thumbnail_path", return_value=Path(directory)/"missing.png"):
                missing = get_collection_work_thumbnail(7, "key")
                self.assertEqual(missing.status_code, 404)
                self.assertEqual(missing.headers["Cache-Control"], "no-store")
                with self.assertLogs("uvicorn.error.collection", level="WARNING") as logs:
                    result = report_collection_thumbnail_failure(7, "key", {"stage":"encode", "reason":"SecurityError"})
                self.assertTrue(result["recorded"])
                self.assertIn("id=7 stage=encode reason=SecurityError", logs.output[0])
                with self.assertRaises(HTTPException):
                    report_collection_thumbnail_failure(7, "key", {"stage":"encode", "reason":"private work content"})

    async def test_summary_distinguishes_old_error_from_current_recovery(self):
        from server.main import get_conversation_summary
        diagnostic = {"conversation_id": "main", "summary_status": "validation_failed",
                      "summary_detail": "本次整理未达到累计容量", "recorded_at": "2026-12-27T17:10:56Z",
                      "summary_covered_through_id": 2857}
        summary = {"updated_at": "2026-12-27T17:12:55Z", "estimated_summary_tokens": 24893,
                   "capacity_tokens": 25000, "covered_through_message_id": 2857}
        with patch("server.main.recent_reply_diagnostics", return_value=[diagnostic]):
            with patch("server.main._summary_public", return_value=summary):
                result = await get_conversation_summary("main")
            self.assertTrue(result["automatic_summary_recovered"])
            self.assertEqual(result["automatic_summary_error"], diagnostic["summary_detail"])
            for changed in ({"estimated_summary_tokens": 26000},
                            {"updated_at": "2026-12-27T17:09:00Z"},
                            {"covered_through_message_id": 2542}):
                with patch("server.main._summary_public", return_value={**summary, **changed}):
                    result = await get_conversation_summary("main")
                self.assertFalse(result["automatic_summary_recovered"])

    async def test_regeneration_previews_original_messages_without_overwriting_until_confirmed(self):
        from server.main import (
            SummaryContentEdit, compress_conversation_summary,
            edit_conversation_summary, regenerate_conversation_summary_preview,
        )

        messages = self.save_long_history()
        with patch("server.main._summarize_for_conversation", new=AsyncMock(return_value="第三人称旧摘要")):
            existing = await compress_conversation_summary("main")
        original_state = self.storage.get_conversation("main")["context_state"]
        covered_id = existing["covered_through_message_id"]
        observed = []

        async def fake_regeneration(request, conversation_id, options):
            observed.append(request)
            self.assertEqual(conversation_id, "main")
            self.assertTrue(request.rebuild)
            self.assertIsNone(request.previous_capsule)
            self.assertIsNone(request.manual_revision)
            self.assertLessEqual(request.proposed_covered_through_message_id, covered_id)
            self.assertTrue(request.messages)
            self.assertGreaterEqual(request.messages[0]["id"], messages[0]["id"])
            self.assertTrue(all(row["id"] <= covered_id for row in request.messages))
            return "我和 Sienna 讨论后确认了新的摘要规则。"

        with patch("server.main._summarize_for_conversation", new=fake_regeneration):
            preview = await regenerate_conversation_summary_preview("main")
        self.assertEqual([row["id"] for request in observed for row in request.messages], list(range(messages[0]["id"], covered_id+1)))
        self.assertEqual(preview["updated_at"], existing["updated_at"])
        self.assertIn("我和 Sienna", preview["text"])
        self.assertEqual(self.storage.get_conversation("main")["context_state"], original_state)
        self.assertEqual(len(self.storage.history("main", 0, 100)), 25)

        updated = await edit_conversation_summary(
            "main", SummaryContentEdit(updated_at=preview["updated_at"], text=preview["text"]),
        )
        self.assertEqual(updated["text"], preview["text"])
        self.assertTrue(updated["manually_edited"])
        with self.assertRaises(HTTPException) as outdated:
            await edit_conversation_summary(
                "main", SummaryContentEdit(updated_at=preview["updated_at"], text="旧预览"),
            )
        self.assertEqual(outdated.exception.status_code, 409)

    async def test_regeneration_preview_reuses_saved_segments_after_failure(self):
        from server.main import compress_conversation_summary, regenerate_conversation_summary_preview, edit_conversation_summary, SummaryContentEdit
        self.save_long_history()
        with patch("server.main._summarize_for_conversation", new=AsyncMock(return_value="原摘要")):
            existing = await compress_conversation_summary("main")
        original = self.storage.get_conversation("main")["context_state"]
        first_calls = []
        async def fail_second(request, *_args):
            first_calls.append(request)
            if len(first_calls) > 1:
                raise TimeoutError("late")
            return "第一段预览"
        with patch("server.main._summarize_for_conversation", new=fail_second):
            with self.assertRaises(HTTPException) as failed:
                await regenerate_conversation_summary_preview("main")
        self.assertEqual(failed.exception.status_code, 502)
        self.assertEqual(self.storage.get_conversation("main")["context_state"], original)
        staged = self.storage.load_summary_preview("main", original)
        self.assertEqual(len(staged["state"]["segments"]), 1)
        resumed_ids = []
        async def resume(request, *_args):
            resumed_ids.extend(row["id"] for row in request.messages)
            return "后续预览"
        with patch("server.main._summarize_for_conversation", new=resume):
            preview = await regenerate_conversation_summary_preview("main")
        self.assertEqual(resumed_ids[0], first_calls[0].proposed_covered_through_message_id + 1)
        self.assertEqual(resumed_ids[-1], existing["covered_through_message_id"])
        self.assertEqual(self.storage.get_conversation("main")["context_state"], original)
        await edit_conversation_summary("main", SummaryContentEdit(updated_at=preview["updated_at"], text=preview["text"]))
        stored = json.loads(self.storage.get_conversation("main")["context_state"])
        self.assertGreater(len(stored["segments"]), 1)
        self.assertEqual(stored["segments"][0]["capsule"], {"text": "第一段预览"})

    async def test_saved_long_summary_can_be_edited_without_growing(self):
        from server.main import SummaryContentEdit, edit_conversation_summary

        self.storage.bind_conversation("main", "codex", "codex")
        first = self.storage.save_message("main", "sienna", "codex", "user", "原文", [])
        self.storage.save_message("main", "sienna", "codex", "user", "当前消息", [])
        long_text = "界" * 26_000
        self.storage.save_context_state("main", {
            "version": 2, "capsule": {"text": long_text},
            "covered_through_message_id": first["id"], "rotations_since_rebuild": 0,
            "updated_at": "2026-09-30T10:00:00Z",
        })

        edited = await edit_conversation_summary("main", SummaryContentEdit(
            text="修" + long_text[1:], updated_at="2026-09-30T10:00:00Z",
        ))
        self.assertEqual(edited["text"], "修" + long_text[1:])
        self.assertTrue(edited["manually_edited"])
        with self.assertRaises(HTTPException) as grown:
            await edit_conversation_summary("main", SummaryContentEdit(
                text=edited["text"] + "增", updated_at=edited["updated_at"],
            ))
        self.assertEqual(grown.exception.status_code, 422)

    async def test_manual_summary_keeps_turn_with_reply_after_latest_user_id(self):
        from server.main import compress_conversation_summary

        self.storage.bind_conversation("main", "codex", "codex")
        old = self.storage.save_message("main", "sienna", "codex", "user", "旧" * 1100, [])
        first = self.storage.save_message("main", "sienna", "codex", "user", "一" * 1100, [])
        self.storage.save_message("main", "lucien", "codex", "assistant", "旧回复", [],
                                  reply_to_message_id=old["id"])
        self.storage.save_message("main", "sienna", "codex", "user", "二" * 1100, [])
        self.storage.save_message("main", "lucien", "codex", "assistant", "延迟回复", [],
                                  reply_to_message_id=first["id"])
        self.storage.set_summary_settings({"recent_tokens": 1000})
        summarize = AsyncMock(return_value="摘要")
        with patch("server.main._summarize_for_conversation", new=summarize):
            result = await compress_conversation_summary("main")

        self.assertFalse(result["changed"])
        summarize.assert_not_awaited()

    async def test_regeneration_rejects_invalid_generated_evidence_and_preserves_summary(self):
        from server.main import compress_conversation_summary, regenerate_conversation_summary_preview

        self.save_long_history()
        with patch("server.main._summarize_for_conversation", new=AsyncMock(return_value="原摘要")):
            await compress_conversation_summary("main")
        original = self.storage.get_conversation("main")["context_state"]
        summarize = AsyncMock(side_effect=["凭空引用【消息#999999】", "界" * 12_003])
        with patch("server.main._summarize_for_conversation", new=summarize):
            with self.assertRaises(HTTPException) as invalid:
                await regenerate_conversation_summary_preview("main")
            with self.assertRaises(HTTPException) as oversized:
                await regenerate_conversation_summary_preview("main")
        self.assertEqual(oversized.exception.status_code, 422)
        self.assertEqual(invalid.exception.status_code, 422)
        self.assertEqual(self.storage.get_conversation("main")["context_state"], original)

    async def test_long_reading_history_keeps_raw_sqlite_but_projects_one_current_excerpt(self):
        conversation_id = "reading-long-book"
        self.storage.bind_conversation(conversation_id, "codex", "codex")
        excerpt = "原" * 3_600
        for index in range(12):
            self.storage.save_message(
                conversation_id, "sienna", "codex", "user",
                f"书名：测试书\n已读进度：{index + 1}/99\n【已读原文开始】\n{excerpt}\n"
                f"【已读原文结束】\n\n【Sienna 的话】\n真实发言-{index}", [],
            )
            self.storage.save_message(
                conversation_id, "lucien", "codex", "assistant", f"历史回答-{index}", [],
            )
        current = self.storage.save_message(
            conversation_id, "sienna", "codex", "user",
            f"书名：测试书\n已读进度：13/99\n【已读原文开始】\n{excerpt}\n"
            "【已读原文结束】\n\n【Sienna 的话】\n当前问题", [],
        )

        async def fake_summary(request, **_kwargs):
            source_id = next(item["id"] for item in request.messages if item["role"] == "user")
            return json.dumps({
                "items": [{"kind": "active", "text": "继续共读", "source_message_ids": [source_id]}],
                "bridge": "",
            })

        raw_messages, _ = self.storage.load_projection_inputs(conversation_id, current["id"])
        raw_projection = await project_context(raw_messages, None, fake_summary)
        raw_prompt = serialize_model_input(build_model_input(raw_projection, {}))
        diagnostics = []
        with patch("server.main.summarize_context", new=fake_summary):
            model_input = await prepare_chat_prompt(
                ChatRequest(conversation_id=conversation_id, current_message_id=current["id"]),
                diagnostics.append,
            )
            prompt = serialize_model_input(model_input)

        stored = self.storage.history(conversation_id, 0, 100)
        self.assertEqual(sum("【已读原文开始】" in row["text"] for row in stored), 13)
        self.assertEqual(prompt.count("【已读原文开始】"), 1)
        self.assertIn("阅读进度：约 13%", prompt)
        self.assertNotIn("已读进度：13/99", prompt)
        self.assertIn("已读进度：13/99", stored[-1]["text"])
        self.assertIn("真实发言-0", prompt)
        self.assertIn("真实发言-11", prompt)
        self.assertIn("历史回答-0", prompt)
        self.assertIn("历史回答-11", prompt)
        self.assertIn("当前问题", prompt)
        self.assertLess(estimate_text_tokens(prompt), estimate_text_tokens(raw_prompt) * 0.5)
        self.assertEqual(diagnostics[0]["projection_mode"], "plain")
        self.assertEqual(diagnostics[0]["input_chars"], len(prompt))
        self.assertEqual(diagnostics[0]["estimated_input_tokens"], estimate_text_tokens(prompt))

    async def test_invalid_current_message_is_rejected_before_projection(self):
        self.storage.bind_conversation("main", "codex", "codex")
        user = self.storage.save_message("main", "sienna", "codex", "user", "hello", [])
        assistant = self.storage.save_message("main", "lucien", "codex", "assistant", "hi", [])
        self.storage.bind_conversation("other", "codex", "codex")
        other = self.storage.save_message("other", "sienna", "codex", "user", "elsewhere", [])

        cases = [
            (999_999, 404),
            (other["id"], 404),
            (assistant["id"], 422),
        ]
        for message_id, status_code in cases:
            with self.subTest(message_id=message_id):
                with self.assertRaises(HTTPException) as raised:
                    await prepare_chat_prompt(
                        ChatRequest(conversation_id="main", current_message_id=message_id)
                    )
                self.assertEqual(raised.exception.status_code, status_code)
        self.assertGreater(user["id"], 0)

    async def test_summary_timeout_keeps_state_and_fallback_tail_strictly_uncovered(self):
        messages = self.save_long_history()
        existing_state = {
            "version": 1,
            "capsule": {
                "items": [
                    {"kind": "active", "text": "keep this", "source_message_ids": [messages[0]["id"]]}
                ],
                "bridge": "",
            },
            "covered_through_message_id": messages[3]["id"],
            "rotations_since_rebuild": 1,
            "updated_at": "2026-09-30T10:00:00Z",
        }
        self.storage.save_context_state("main", existing_state)

        async def timed_out(_request, **_kwargs):
            raise TimeoutError("late")

        with (
            patch("server.main.summarize_context", new=timed_out),
            self.assertLogs("server.context_projection", level="WARNING"),
        ):
            model_input = await prepare_chat_prompt(
                ChatRequest(conversation_id="main", current_message_id=messages[-1]["id"])
            )
            prompt = serialize_model_input(model_input)

        _, saved_state = self.storage.load_projection_inputs("main", messages[-1]["id"])
        raw_ids = [int(item["id"]) for item in model_input.history]
        self.assertEqual(saved_state["segments"][0]["capsule"], existing_state["capsule"])
        self.assertEqual(saved_state["covered_through_message_id"], existing_state["covered_through_message_id"])
        self.assertTrue(raw_ids)
        self.assertTrue(all(message_id > messages[3]["id"] for message_id in raw_ids))
        self.assertEqual(prompt.count(str(messages[-1]["text"])), 1)
        for covered in messages[:4]:
            self.assertNotIn(str(covered["text"]), prompt)


if __name__ == "__main__":
    unittest.main()
