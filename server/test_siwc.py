"""SIWC uses the shared Home context/tool/usage path; tests never call OpenAI."""
import copy
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
import os
import signal
import sys
import base64
import io
from PIL import Image

from server.integrations import LocalExecutor, ProviderError, _image_source
from server.image_input import prepare_chat_image_bytes, CHAT_IMAGE_MAX_BYTES
from server.visual_works import VisualRead
from server.model_calls import call_scope, connection_pause_reason
from server.siwc_client import SIWCError
from server.space_context import SpaceContinuity
from server.storage import ChatStorage


class SIWCTest(unittest.IsolatedAsyncioTestCase):
    async def test_historical_image_is_reduced_without_changing_session_or_original(self):
        catalog_path = self.executor.siwc.directory / "models.json"
        catalog = json.loads(catalog_path.read_text())
        catalog[0]["input_modalities"].append("image")
        catalog_path.write_text(json.dumps(catalog))
        path = Path(self.temp.name) / "historical.png"
        Image.new("RGB", (1200, 2670), "red").save(path)
        original = path.read_bytes()
        attachment = {"path": str(path), "kind": "image", "mime": "image/png"}
        requests = []
        async def transport(operation, body, *args, **kwargs):
            requests.append(copy.deepcopy(body))
            return {"choices": [{"message": {"content": "OK"}}]}
        with patch.object(self.executor.siwc, "run_async", side_effect=transport):
            for _ in range(2):
                with call_scope("chat", "old-window"):
                    await self.executor.execute(self.job(attachments=[attachment], _allow_local_memory=False))
        self.assertEqual(requests[0], requests[1])
        url = requests[0]["messages"][-1]["content"][0]["image_url"]["url"]
        data = base64.b64decode(url.split(",", 1)[1])
        with Image.open(io.BytesIO(data)) as image:
            self.assertEqual(image.size, (460, 1024))
        self.assertLessEqual(len(data), CHAT_IMAGE_MAX_BYTES)
        self.assertEqual(path.read_bytes(), original)
        # Saved chat bytes are reused by the common API/CLI/Codex image preparation.
        prepared, mime = prepare_chat_image_bytes(original, "image/png")
        path.write_bytes(prepared)
        attachment["mime"] = mime
        for siwc in (False, True):
            self.assertEqual(base64.b64decode(_image_source(attachment, siwc=siwc)["data"]), prepared)

    async def test_siwc_on_demand_image_continuation_is_bounded(self):
        image = io.BytesIO()
        Image.new("RGB", (1600, 800), "blue").save(image, format="PNG")
        source = {"type": "base64", "media_type": "image/png", "data": base64.b64encode(image.getvalue()).decode()}
        requests = []
        async def transport(body, delta):
            requests.append(copy.deepcopy(body))
            if len(requests) == 1:
                return {"choices": [{"message": {"tool_calls": [{"id": "read-1", "function": {
                    "name": "home_execute_capability", "arguments": "{}"}}]}}]}
            return {"choices": [{"message": {"content": "OK"}}]}
        with patch.object(self.executor, "_call_chat_tool", return_value=VisualRead({}, "历史收藏", source)):
            await self.executor._api_native_roundtrips("", {}, {"messages": [{"role": "system", "content": "Stable"}]},
                False, request_turn=transport, transport_provider="siwc", vision_remaining=1)
        url = requests[-1]["messages"][-1]["content"][0]["image_url"]["url"]
        with Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))) as result:
            self.assertEqual(result.size, (1024, 512))
        self.assertEqual(requests[0]["messages"][0], requests[1]["messages"][0])
        self.assertEqual(requests[0]["tools"], requests[1]["tools"])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.storage = ChatStorage(root / "test.db")
        self.storage.initialize()
        self.continuity = SpaceContinuity(self.storage, None)
        self.executor = LocalExecutor(self.storage, root / "providers.json", {}, space_continuity=self.continuity)
        directory = self.executor.siwc.directory
        directory.mkdir(mode=0o700)
        (directory / "connection.json").write_text(json.dumps({"status": "connected", "scopes": ["chatgpt.tokens.use.direct"], "credentials": {"accessToken": "synthetic-secret"}}))
        (directory / "models.json").write_text(json.dumps([{"id": "fixture-model", "model": "fixture-model", "display_name": "Fixture", "input_modalities": ["text"], "supported_reasoning_efforts": ["low", "high"], "default_reasoning_effort": "low"}]))
        self.executor.saved["siwc"] = {"profiles": [], "active_profile_id": "fixture-model"}

    def job(self, **extra):
        return {"provider_id": "siwc", "profile_id": "fixture-model", "text": "Hello", "history": [], "attachments": [], **extra}

    def test_error_messages_distinguish_failure_categories(self):
        for code, text in [("UND_ERR_SOCKET", "网络连接中断"), ("invalid_grant", "授权凭证"),
                           ("model_not_found", "模型权限"), ("insufficient_quota", "额度不足"),
                           ("http_429", "频率受限"), ("http_403", "访问策略")]:
            self.assertIn(text, str(SIWCError(code)))
        self.assertFalse(SIWCError("UND_ERR_SOCKET").hard_pause)

    async def test_transport_error_diagnostics_are_sanitized_and_persisted(self):
        client = self.executor.siwc
        events = [{"phase": "request_submitted", "elapsed_ms": 10},
                  {"error": {"code": "UND_ERR_SOCKET", "type": "APIConnectionError",
                             "cause_code": "UND_ERR_SOCKET", "status": 502,
                             "message": "synthetic-secret", "headers": {"authorization": "secret"}}}]
        code = "import sys;sys.stdin.read();print(" + repr("\n".join(json.dumps(e) for e in events)) + ")"
        projections = []
        with patch.object(client, "command", return_value=[sys.executable, "-c", code]):
            with self.assertRaises(Exception):
                await self.executor.execute(self.job(_projection_observer=projections.append))
        transport = next(item["siwc_transport"] for item in projections if "siwc_transport" in item)[0]
        self.assertEqual(transport["sdk_error"], {"code": "UND_ERR_SOCKET", "type": "APIConnectionError",
                                                "cause_code": "UND_ERR_SOCKET", "status": 502})
        self.assertEqual(transport["bridge_phases_ms"], {"request_submitted": 10})
        self.assertIsNone(transport["response_headers_ms"])
        self.assertNotIn("synthetic-secret", json.dumps(transport))

    def test_runtime_selection_keeps_override_and_prefers_verified_android_node(self):
        import os
        client = self.executor.siwc
        native = "/data/data/com.termux/files/usr/bin/node"
        with patch.dict(os.environ, {}, clear=True), patch("pathlib.Path.is_dir", return_value=True), patch("server.siwc_client.shutil.which", return_value="/usr/bin/node"):
            with patch("pathlib.Path.is_file", return_value=True):
                self.assertEqual(client.command("login")[0], native)
            with patch("pathlib.Path.is_file", return_value=False):
                self.assertEqual(client.command("login")[0], "/usr/bin/node")
            with patch.dict(os.environ, {"SIWC_NODE_BIN": "/custom/node"}), patch("pathlib.Path.is_file", return_value=True):
                self.assertEqual(client.command("login")[0], "/custom/node")

    async def test_cache_session_is_stable_across_turns_and_isolated_by_conversation(self):
        response = {"choices": [{"message": {"content": "OK"}}], "usage": {"input_tokens": 10, "output_tokens": 1}}
        sessions = []
        with patch.object(self.executor.siwc, "run_async", return_value=response) as run:
            for conversation in ("main", "main", "another-window"):
                with call_scope("chat", conversation):
                    await self.executor.execute(self.job(_allow_local_memory=False))
                body = run.call_args.args[1]
                sessions.append(body["_session_id"])
                self.assertNotIn(sessions[-1], json.dumps(body["messages"]))
        self.assertEqual(sessions[0], sessions[1])
        self.assertNotEqual(sessions[0], sessions[2])
        self.assertNotIn("main", sessions[0])

    async def test_settings_expose_catalog_not_credentials_and_keep_other_routes(self):
        settings = await self.executor.settings()
        config = next(item for item in settings if item["provider_id"] == "siwc")
        self.assertTrue(config["ready"])
        self.assertEqual(config["billing_source"], "subscription")
        self.assertEqual(config["profiles"][0]["supported_reasoning_efforts"], ["low", "high"])
        self.assertNotIn("synthetic-secret", json.dumps(settings))
        self.assertEqual({item["provider_id"] for item in settings}, {"siwc", "claude_code_cli", "openai_compatible", "anthropic_compatible"})
        with self.assertRaises(ProviderError):
            await self.executor.update_settings("siwc", {"base_url": "https://other.invalid", "api_key": "x"})

    async def test_plain_chat_and_summary_share_transport_and_account_actual_cache_usage(self):
        calls = []
        def transport(operation, body, delta=None, on_phase=None):
            calls.append(copy.deepcopy(body))
            if delta:
                delta("Hello back")
            return {"model": "fixture-model", "choices": [{"finish_reason": "stop", "message": {"content": "Hello back"}}],
                    "usage": {"input_tokens": 14, "output_tokens": 8, "total_tokens": 22,
                              "input_tokens_details": {"cached_tokens": 4, "cache_write_tokens": 2}}}
        with patch.object(self.executor.siwc, "run_async", side_effect=transport):
            for source in ("chat", "summary_preview", "hook"):
                summary = source != "chat"
                with call_scope(source, "main", related_id=1):
                    result = await self.executor.execute(self.job(_summary_only=summary, _allow_local_memory=False))
                self.assertEqual(result["text"], "Hello back")
                self.assertEqual(result["usage"]["cached_input_tokens"], 4)
                self.assertEqual(result["usage"]["cache_creation_input_tokens"], 2)
                self.assertEqual(calls[-1]["_timeout_ms"], 120000 if source == "summary_preview" else 600000)
        with self.storage._database() as db:
            rows = db.execute("SELECT provider_id,status,input_tokens,cached_input_tokens,cache_creation_input_tokens,transport_retries FROM model_call_attempts").fetchall()
        self.assertEqual([tuple(row) for row in rows], [("siwc", "succeeded", 14, 4, 2, 0)] * 3)
        self.assertTrue(all("tools" not in body for body in calls))
        detail = self.storage.usage_overview(0, detail_page=1)
        self.assertTrue(all(item["billing_source"] == "subscription" for item in detail["items"]))

    async def test_tool_continuation_retains_original_output_and_actual_receipt(self):
        message = self.storage.save_message("main", "sienna", "claude", "user", "记住灯塔", [])
        calls = []
        original_output = [{"type": "reasoning", "encrypted_content": "synthetic"},
                           {"type": "function_call", "name": "home_write_core_memory", "call_id": "call-1", "arguments": "{}"}]
        def transport(operation, body, delta=None, on_phase=None):
            calls.append(copy.deepcopy(body))
            if len(calls) == 1:
                return {"choices": [{"message": {"content": "", "_responses_output": original_output, "tool_calls": [{
                    "id": "call-1", "type": "function", "function": {"name": "home_write_core_memory", "arguments": json.dumps({
                        "content": "灯塔", "reason": "明确请求", "source_message_ids": [message["id"]]})}}]}}], "usage": {"input_tokens": 10, "output_tokens": 5}}
            receipt = json.loads(body["messages"][-1]["content"])
            self.assertEqual(receipt["version"], 1)
            self.assertEqual(self.continuity.list_core_memories(), [receipt])
            self.assertEqual(body["messages"][-2]["_responses_output"], original_output)
            return {"choices": [{"message": {"content": "已记录"}}], "usage": {"input_tokens": 20, "output_tokens": 6}}
        with patch.object(self.executor.siwc, "run_async", side_effect=transport), call_scope("chat", "main"):
            result = await self.executor.execute(self.job(current_message_id=message["id"]))
        self.assertEqual(result["text"], "已记录")
        self.assertEqual(result["usage"]["requests"], 2)
        self.assertEqual(calls[0]["messages"][0], calls[1]["messages"][0])
        self.assertEqual(calls[0]["tools"], calls[1]["tools"])
        self.assertEqual(calls[0]["_session_id"], calls[1]["_session_id"])
        with self.storage._database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM model_call_attempts WHERE provider_id='siwc' AND status='succeeded'").fetchone()[0], 2)

    async def test_invalid_authorization_is_recorded_and_pauses_background_without_retry(self):
        with patch.object(self.executor.siwc, "run_async", side_effect=SIWCError("invalid_grant")) as run:
            with call_scope("chat", "main"), self.assertRaises(ProviderError):
                await self.executor.execute(self.job(_allow_local_memory=False))
            self.assertEqual(run.call_count, 1)
        route = self.executor._model_attempt_route("siwc", "fixture-model", "fixture-model", self.executor._config("siwc", "fixture-model"))
        self.assertEqual(connection_pause_reason(self.storage, route), "invalid_grant")

    async def test_model_and_reasoning_validation_uses_catalog_and_persists_without_tokens(self):
        self.executor.save_siwc_reasoning("fixture-model", "high")
        self.assertEqual(self.executor._config("siwc")["reasoning_effort"], "high")
        with self.assertRaises(ProviderError):
            self.executor.save_siwc_reasoning("fixture-model", "none")
        with self.assertRaises(ProviderError):
            self.executor.resolve_route("siwc", "fixture-model", "hidden-model")
        self.assertNotIn("synthetic-secret", self.executor.settings_path.read_text())

    async def test_hidden_model_metadata_and_dynamic_reasoning_reach_the_request(self):
        path = self.executor.siwc.directory / "models.json"
        catalog = json.loads(path.read_text())
        catalog.append({"id": "future-hidden", "model": "future-hidden", "visibility": "hide",
                        "supported_in_api": False, "supported_reasoning_efforts": ["future-depth"],
                        "default_reasoning_effort": "future-depth"})
        path.write_text(json.dumps(catalog))
        self.executor.save_siwc_reasoning("future-hidden", "future-depth")
        settings = await self.executor.settings()
        profile = next(item for item in settings if item["provider_id"] == "siwc")["profiles"][-1]
        self.assertEqual(profile["visibility"], "hide")
        self.assertFalse(profile["supported_in_api"])
        response = {"model": "future-hidden", "choices": [{"finish_reason": "stop", "message": {"content": "Fixture reply."}}],
                    "usage": {"input_tokens": 14, "input_tokens_details": {"cached_tokens": 4, "cache_write_tokens": 2}, "output_tokens": 8}}
        with patch.object(self.executor.siwc, "run_async", return_value=response) as run, call_scope("chat", "main"):
            result = await self.executor.execute(self.job(profile_id="future-hidden", _allow_local_memory=False))
        self.assertEqual(run.call_args.args[1]["model"], "future-hidden")
        self.assertEqual(run.call_args.args[1]["reasoning_effort"], "future-depth")
        self.assertEqual(result["usage"]["cached_input_tokens"], 4)
        with self.storage._database() as db:
            recorded = db.execute("SELECT raw_usage,cached_input_tokens,cache_creation_input_tokens FROM model_call_attempts ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(json.loads(recorded["raw_usage"])["input_tokens_details"]["cached_tokens"], 4)
        self.assertEqual((recorded["cached_input_tokens"], recorded["cache_creation_input_tokens"]), (4, 2))
        with patch.object(self.executor.siwc, "run_async", side_effect=SIWCError("permission_denied")):
            with self.assertRaisesRegex(ProviderError, "permission_denied"):
                await self.executor.execute(self.job(profile_id="future-hidden", _allow_local_memory=False))

    async def test_authenticated_authorization_endpoints_and_task_selection(self):
        from server import main
        from server.test_auth import asgi_request
        from server.summary_settings import normalize_summary_settings

        root = "/relay/app/settings/siwc"
        headers = {"Authorization": "Bearer synthetic-siwc-test", "Content-Type": "application/json"}
        with patch.object(main, "local_executor", self.executor), patch.object(main.relay_auth, "_secret", "synthetic-siwc-test"):
            self.assertEqual((await asgi_request(main.app, "GET", root)).status_code, 401)
            result = await asgi_request(main.app, "GET", root, headers)
            self.assertTrue(result.json()["sharing"])
            self.assertNotIn("synthetic-secret", json.dumps(result.json()))
            with patch.object(self.executor.siwc, "start_login", AsyncMock(return_value={"status": "connecting", "authorization_url": "https://auth.openai.com/synthetic"})):
                self.assertEqual((await asgi_request(main.app, "POST", root + "/login", headers)).status_code, 200)
            result = await asgi_request(main.app, "PUT", root + "/reasoning", headers,
                                       json.dumps({"model": "fixture-model", "effort": "none"}).encode())
            self.assertEqual(result.status_code, 400)
        settings = normalize_summary_settings({"model_provider": "siwc", "profile_id": "fixture-model", "model": "fixture-model"})
        self.assertEqual(settings["model_provider"], "siwc")
        self.assertEqual(main.MemoryOrganizerSettings(model_provider="siwc").model_provider, "siwc")

    async def test_debian_python_invokes_sdk_bridge_with_offline_transport(self):
        client = self.executor.siwc
        original = client.command
        fixture = client.bridge.parent / "test-fixture.mjs"
        # Actual subprocess boundary and SDK, with all external HTTP mocked in Node.
        def command(operation):
            cmd = original(operation)
            return [cmd[0], "--import", str(fixture), *cmd[1:]]
        with patch.object(client, "command", side_effect=command):
            self.assertEqual((await client.run_async("models"))[0]["model"], "fixture-model")
            answer = await client.run_async("infer", {"model": "fixture-model", "messages": [{"role": "user", "content": "Hello"}]})
        self.assertEqual(answer["choices"][0]["message"]["content"], "Fixture reply.")
        self.assertEqual(answer["usage"]["total_tokens"], 22)

    def test_early_bridge_error_is_not_hidden_by_large_input_broken_pipe(self):
        import sys
        client = self.executor.siwc
        command = [sys.executable, "-c", 'print(\'{"error":{"code":"ELOCKED"}}\', flush=True)']
        with patch.object(client, "command", return_value=command):
            with self.assertRaises(SIWCError) as raised:
                client.run("infer", {"messages": [{"role": "user", "content": "x" * 1024 * 1024}]})
        self.assertEqual(raised.exception.code, "ELOCKED")

    def test_incomplete_inference_does_not_report_invalid_authorization(self):
        for code in ("inference_timeout", "stream_interrupted"):
            error = SIWCError(code)
            self.assertFalse(error.hard_pause)
            self.assertNotIn("请在渠道设置", str(error))

    async def test_cancel_reaps_transport_and_records_usage_received_during_shutdown(self):
        client = self.executor.siwc
        pid_file = Path(self.temp.name) / "child.pid"
        code = '''import sys,time,json,signal,os
sys.stdin.read()
def stop(*args):
 print(json.dumps({"usage":{"input_tokens":20,"output_tokens":3}}),flush=True)
 print(json.dumps({"delta":"late"}),flush=True)
 sys.exit(0)
signal.signal(signal.SIGTERM,stop)
open(sys.argv[1],"w").write(str(os.getpid()))
print(json.dumps({"usage":{"input_tokens":14,"output_tokens":1,"attribution":{"padding":"x"*131072}}}),flush=True)
print(json.dumps({"delta":"early"}),flush=True)
time.sleep(15)
'''
        ready = asyncio.Event()
        deltas, usages = [], []
        def delta(text):
            deltas.append(text)
            ready.set()
        with patch.object(client, "command", return_value=[sys.executable, "-c", code, str(pid_file)]):
            with call_scope("chat", "main"):
                task = asyncio.create_task(self.executor.execute(self.job(
                    _allow_local_memory=False, _reply_delta_observer=delta, _usage_observer=usages.append)))
            pid = None
            try:
                await asyncio.wait_for(ready.wait(), 5)
                pid = int(pid_file.read_text())
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                with self.assertRaises(ProcessLookupError):
                    os.kill(pid, 0)
                self.assertEqual(deltas, ["early"])
                self.assertEqual(usages[-1]["input_tokens"], 20)
                with self.storage._database() as db:
                    row = db.execute("SELECT status,input_tokens,output_tokens,transport_retries FROM model_call_attempts").fetchone()
                self.assertEqual(tuple(row), ("interrupted", 20, 3, 0))
            finally:
                if pid is not None:
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

    async def test_siwc_timeout_is_classified_as_timeout_without_retry(self):
        with patch.object(self.executor.siwc, "run_async", side_effect=SIWCError("inference_timeout")):
            with call_scope("chat", "main"), self.assertRaises(ProviderError):
                await self.executor.execute(self.job(_allow_local_memory=False))
        with self.storage._database() as db:
            row = db.execute("SELECT status,error_reason,transport_retries FROM model_call_attempts").fetchone()
        self.assertEqual(tuple(row), ("timeout", "inference_timeout", 0))

    async def test_deadline_reaps_process_and_keeps_missing_usage_unknown(self):
        client = self.executor.siwc
        pid_file = Path(self.temp.name) / "deadline.pid"
        code = """import sys,time,json,os
body=json.load(sys.stdin)
assert isinstance(body['_deadline_ms'],int)
assert body['_timeout_ms']==600000
open(sys.argv[1],'w').write(str(os.getpid()))
time.sleep(15)
"""
        with patch.object(client, "command", return_value=[sys.executable, "-c", code, str(pid_file)]):
            with call_scope("chat", "main", deadline=asyncio.get_running_loop().time() + 1):
                with self.assertRaisesRegex(ProviderError, "超时"):
                    await self.executor.execute(self.job(_allow_local_memory=False))
        pid = int(pid_file.read_text())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        with self.storage._database() as db:
            row = db.execute("SELECT status,input_tokens,output_tokens,transport_retries FROM model_call_attempts").fetchone()
        self.assertEqual(tuple(row), ("timeout", None, None, 0))

    async def test_cancel_kills_and_reaps_a_process_that_ignores_termination(self):
        client = self.executor.siwc
        pid_file = Path(self.temp.name) / "stubborn.pid"
        code = """import sys,time,json,signal,os
signal.signal(signal.SIGTERM,signal.SIG_IGN)
sys.stdin.read()
open(sys.argv[1],'w').write(str(os.getpid()))
print(json.dumps({'delta':'ready'}),flush=True)
time.sleep(15)
"""
        ready = asyncio.Event()
        with patch.object(client, "command", return_value=[sys.executable, "-c", code, str(pid_file)]):
            task = asyncio.create_task(client.run_async("infer", {}, lambda _: ready.set()))
            pid = None
            try:
                await asyncio.wait_for(ready.wait(), 5)
                pid = int(pid_file.read_text())
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(task, 7)
                with self.assertRaises(ProcessLookupError):
                    os.kill(pid, 0)
            finally:
                if pid is not None:
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                await asyncio.gather(task, return_exceptions=True)

    async def test_offline_bridge_reports_safe_timings_and_correct_channel(self):
        client = self.executor.siwc
        original = client.command
        fixture = client.bridge.parent / "test-fixture.mjs"
        def command(operation):
            cmd = original(operation)
            return [cmd[0], "--import", str(fixture), *cmd[1:]]
        projections, phases, deltas = [], [], []
        with patch.object(client, "command", side_effect=command), call_scope("chat", "main"):
            with self.assertLogs("server.integrations", level="WARNING") as logs:
                result = await self.executor.execute(self.job(
                    _projection_observer=projections.append,
                    _provider_diagnostic_observer=phases.append,
                    _reply_delta_observer=deltas.append))
        self.assertEqual(result["text"], "Fixture reply.")
        self.assertEqual(deltas, ["Fixture reply."])
        self.assertEqual(phases, ["app_server_started", "request_submitted", "raw_first_text"])
        transport = next(item["siwc_transport"] for item in projections if "siwc_transport" in item)[0]
        self.assertEqual(transport["request"], 1)
        for field in ("total_ms", "process_start_ms", "lock_wait_ms", "credentials_ms", "response_headers_ms",
                      "first_event_ms", "first_raw_text_ms", "response_complete_ms"):
            self.assertGreaterEqual(transport[field], 0, field)
        self.assertLessEqual(transport["first_event_ms"], transport["response_complete_ms"])
        self.assertTrue(all("provider=siwc" in line for line in logs.output))
        self.assertNotIn("synthetic-secret", json.dumps(transport))

    async def test_reply_metrics_persist_transport_and_first_visible_timings(self):
        from server.attachments import AttachmentStore
        from server.events import EventHub
        from server.replies import ReplyCoordinator
        client = self.executor.siwc
        original = client.command
        fixture = client.bridge.parent / "test-fixture.mjs"
        def command(operation):
            cmd = original(operation)
            return [cmd[0], "--import", str(fixture), *cmd[1:]]
        coordinator = ReplyCoordinator(self.storage, AttachmentStore(Path(self.temp.name) / "uploads", 1024),
                                       EventHub(), self.executor, AsyncMock())
        with patch.object(client, "command", side_effect=command):
            await coordinator.submit("main", "sienna", "claude", "siwc", "Hello", [])
            await asyncio.wait_for(coordinator.wait_idle("main"), 10)
        metric = self.storage.recent_reply_metrics(1)[0]
        self.assertEqual(metric["status"], "succeeded")
        self.assertEqual(metric["provider_id"], "siwc")
        for field in ("first_raw_text_ms", "first_published_delta_ms", "reply_complete_ms"):
            self.assertIsNotNone(metric[field], field)
        self.assertGreaterEqual(metric["first_published_delta_ms"], metric["first_raw_text_ms"])
        self.assertEqual(len(metric["siwc_transport"]), 1)
        self.assertIsNotNone(metric["siwc_transport"][0]["first_event_ms"])

    async def test_explicit_login_replaces_pending_browser_session(self):
        client = self.executor.siwc
        original = client.command
        fixture = client.bridge.parent / "test-fixture.mjs"

        def command(operation):
            cmd = original(operation)
            return [cmd[0], "--import", str(fixture), *cmd[1:]]

        with patch.object(client, "command", side_effect=command):
            try:
                first = await client.start_login()
                previous_process = client.login_process
                second = await client.start_login()
                self.assertNotEqual(first["authorization_url"], second["authorization_url"])
                self.assertIsNotNone(previous_process.returncode)
                self.assertEqual(second["status"], "connecting")
                self.assertTrue(client.status()["sharing"])
                from urllib.parse import parse_qs, urlparse
                from urllib.request import urlopen
                from urllib.error import HTTPError
                redirect = parse_qs(urlparse(second["authorization_url"]).query)["redirect_uri"][0]
                self.assertEqual(redirect, "http://127.0.0.1:18956/auth/callback")
                with self.assertRaises(HTTPError) as rejected:
                    await asyncio.to_thread(urlopen, redirect + "?state=unrelated-session", timeout=5)
                self.assertEqual(rejected.exception.code, 400)
                self.assertEqual(client.status()["status"], "connecting")
            finally:
                await client.cancel_login()
        self.assertIsNone(client.authorization_url)


if __name__ == "__main__":
    unittest.main()
