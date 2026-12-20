import asyncio
import base64
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from PIL import Image
from server.attachments import AttachmentStore
from server.events import EventHub
from server.storage import ChatStorage
from server.visual_works import ImageTestError, Profile, VisualService, project_works, works, endpoints, retry_delay
from server.model_input import provider_message_text


def picture_bytes(color="blue"):
    output = io.BytesIO()
    Image.new("RGB", (5, 4), color).save(output, "PNG")
    return output.getvalue()


def image_item(color="blue"):
    return {"b64_json": base64.b64encode(picture_bytes(color)).decode()}


def response(payload, status=200, headers=None):
    result = io.BytesIO(json.dumps(payload).encode())
    result.status = status
    result.headers = headers or {}
    return result


def upload_response(payload, status=202, headers=None):
    encoded = json.dumps(payload).encode()
    class Result:
        def __init__(self):
            self.status_code = status
            self.reason = "OK"
            self.headers = headers or {}
        def iter_content(self, chunk_size=65536):
            for offset in range(0, len(encoded), chunk_size):
                yield encoded[offset:offset + chunk_size]
        def close(self):
            pass
    return Result()


async def wait_jobs(service):
    if service.tasks:
        await asyncio.gather(*list(service.tasks.values()))


class VisualWorkTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.storage = ChatStorage(self.root / "test.db")
        self.service = VisualService(self.storage, AttachmentStore(self.root / "uploads"), EventHub())

    def chat_source(self):
        source = self.storage.save_message("main", "sienna", "codex", "user", "画一幅图", [])
        reply = self.storage.save_message("main", "lucien", "codex", "assistant", "好呀", [], reply_to_message_id=source["id"])
        return source, reply

    def huanling(self, **kwargs):
        return Profile(label="幻灵", base_url="https://api.huanling.icu/v1", model="model", key="private-key", **kwargs)

    async def test_generation_is_reserved_once_and_attached_to_original_reply(self):
        source, reply = self.chat_source()
        profile = Profile(label="test", url="https://example.test/images/generations", model="test", key="secret")
        self.assertNotIn("key", self.service.configure(profile=profile)["items"][0])
        with patch("server.visual_works.build_opener") as opener:
            opener.return_value.open.return_value = response({"data": [image_item()]})
            first, second = await asyncio.gather(self.service.submit(source, "blue"), self.service.submit(source, "blue"))
            self.assertEqual(first["id"], second["id"])
            await wait_jobs(self.service)
            opener.return_value.open.assert_called_once()
        saved = self.storage.message_by_id(reply["id"])
        attachments = json.loads(saved["attachments"])
        self.assertEqual(len(attachments), 1)
        self.assertEqual(attachments[0]["generation_prompt"], "blue")
        self.assertEqual(self.service.status(source, first["id"])["status"], "succeeded")
        self.assertEqual(self.service.reference({**source, "id":reply["id"]}, reply["id"], 1)["mime"], "image/png")
        with self.assertRaises(ValueError):
            self.service.reference({**source, "conversation_id":"other", "id":reply["id"]}, reply["id"], 1)

    async def test_service_test_uses_draft_and_restores_results_without_chat(self):
        saved = self.service.configure(profile=Profile(
            label="saved", base_url="https://example.test/v1", model="old", key="private-key"
        ))
        profile = Profile(id=saved["active"], label="draft", base_url="https://example.test/v1",
                          model="draft-model", size="512x512", positive_prompt="soft", negative_prompt="blur")
        for protocol, suffix, payload in (
            ("images", "/images/generations", {"data": [image_item()]}),
            ("chat", "/chat/completions", {"choices": [{"message": {"content": "data:image/png;base64," + image_item()["b64_json"]}}]}),
        ):
            with self.subTest(protocol=protocol), patch("server.visual_works.build_opener") as opener:
                opener.return_value.open.return_value = response(payload)
                job = await self.service.test_generate(profile.model_copy(update={"protocol": protocol}), "bear", protocol)
                duplicate = await self.service.test_generate(profile, "bear", protocol)
                self.assertEqual(job["id"], duplicate["id"])
                await wait_jobs(self.service)
                result = self.service.test_status(job["id"])
                self.assertEqual(result["status"], "succeeded")
                self.assertEqual(len(result["result"]["attachments"]), 1)
                opener.return_value.open.assert_called_once()
                request = opener.return_value.open.call_args.args[0]
                self.assertTrue(request.full_url.endswith(suffix))
                self.assertEqual(request.get_header("Authorization"), "Bearer private-key")
                body = json.loads(request.data)
                self.assertEqual(body["model"], "draft-model")
                self.assertEqual(body["size"], "512x512")
                prompt = body["prompt"] if protocol == "images" else body["messages"][0]["content"]
                for part in ("bear", "soft", "blur"):
                    self.assertIn(part, prompt)
                self.assertNotIn("negative_prompt", body)
                same = await self.service.test_generate(profile, "bear", protocol)
                self.assertEqual(same["id"], job["id"])
                opener.return_value.open.assert_called_once()
        self.assertEqual(self.service.profiles(), saved)
        restarted = VisualService(ChatStorage(self.root / "test.db"), self.service.attachments, EventHub())
        self.assertEqual(restarted.latest_test()["id"], job["id"])
        with self.storage._database() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM visual_jobs WHERE purpose='test' AND source IS NULL").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 0)
            self.assertTrue(all("private-key" not in row[0] for row in db.execute("SELECT profile_snapshot FROM visual_jobs")))

    async def test_service_test_reports_real_http_error_and_blocks_concurrent_tests(self):
        profile = Profile(label="test", base_url="https://example.test", model="model", key="private-key")
        with patch("server.visual_works.build_opener") as opener:
            error = HTTPError("https://example.test/v1/images/generations", 429, "limit", {},
                              io.BytesIO(b'{"error":{"message":"quota exceeded private-key","api_key":"echoed-secret"}}'))
            opener.return_value.open.side_effect = error
            job = await self.service.test_generate(profile, "bear")
            busy = await self.service.test_generate(profile, "another")
            self.assertEqual(job["id"], busy["id"])
            await wait_jobs(self.service)
            result = self.service.test_status(job["id"])
            self.assertEqual(result["http_status"], 429)
            self.assertIn("quota exceeded", result["error"])
            self.assertNotIn("private-key", result["error"])
            self.assertNotIn("echoed-secret", result["error"])
            opener.return_value.open.assert_called_once()

    async def test_image_test_uses_verified_curl_edit_and_rejects_unavailable_edit(self):
        uploaded = self.service.attachments.upload("ref.png", "image/png", picture_bytes())
        reference = self.service.attachments.resolve([uploaded])[0]
        profile = self.huanling()
        captured = {}
        def fake_curl(command, **kwargs):
            captured.update(command=command, kwargs=kwargs)
            Path(command[command.index('--output') + 1]).write_text(
                json.dumps({"data":[image_item()]}), encoding="utf-8")
            class Result:
                returncode = 0
                stdout = b"200"
                stderr = b""
            return Result()
        with patch("server.visual_works.shutil.which", return_value="/usr/bin/curl"), \
             patch("server.visual_works.subprocess.run", side_effect=fake_curl) as run, \
             patch("server.visual_works.build_opener") as opener:
            job = await self.service.test_generate(profile, "change scarf", "a" * 32, references=[reference])
            await wait_jobs(self.service)
            command = captured["command"]
            self.assertEqual(command[0], "/usr/bin/curl")
            self.assertIn("https://api.huanling.icu/v1/images/edits", command)
            self.assertEqual(command[command.index('--max-time') + 1], "300")
            self.assertEqual(command[command.index('--connect-timeout') + 1], "20")
            self.assertEqual(command[command.index('--request') + 1], "POST")
            self.assertEqual([command[i + 1] for i, value in enumerate(command) if value == "--form-string"],
                             ["model=model", "prompt=change scarf"])
            forms = [command[i + 1] for i, value in enumerate(command) if value == "--form"]
            self.assertEqual(len(forms), 1)
            self.assertTrue(forms[0].startswith("image=@"))
            self.assertTrue(forms[0].endswith(".png;type=image/png"))
            self.assertNotIn("response_format", " ".join(command))
            self.assertNotIn("private-key", " ".join(command))
            self.assertIn('header = "Authorization: Bearer private-key"', captured["kwargs"]["input"].decode())
            self.assertNotIn("shell", captured["kwargs"])
            self.assertEqual(captured["kwargs"]["timeout"], 315)
            run.assert_called_once()
            opener.assert_not_called()
        result = self.service.test_status(job["id"])
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["result"]["attachments"][0]["reference_image"], "ref.png")
        self.assertEqual(self.service.job(job["id"])["task_mode"], "sync")
        self.assertIsNone(self.service.job(job["id"])["source"])
        with self.storage._database() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 0)
        with patch("server.visual_works.shutil.which") as which, \
             patch("server.visual_works.subprocess.run") as run:
            for blocked in (
                profile.model_copy(update={"edit_enabled": False}),
                profile.model_copy(update={"image_capability": {"max_reference_images": 0}}),
            ):
                with self.assertRaises(ImageTestError) as caught:
                    await self.service.test_generate(blocked, "edit", "b" * 32, references=[reference])
                self.assertIn("修图", str(caught.exception))
            run.assert_not_called()
            which.assert_not_called()
        class Failed:
            returncode = 52
            stdout = b"000"
            stderr = b"curl: (52) Empty reply from server"
        with patch("server.visual_works.shutil.which", return_value="/usr/bin/curl"), \
             patch("server.visual_works.subprocess.run", return_value=Failed()):
            failed = await self.service.test_generate(profile, "edit fails", "c" * 32, references=[reference])
            await wait_jobs(self.service)
            outcome = self.service.test_status(failed["id"])
            self.assertEqual(outcome["status"], "unknown")
            self.assertIn("Empty reply", outcome["error"])

    async def test_huanling_images_async_polls_and_delivers_all_images(self):
        source, reply = self.chat_source()
        profile = self.huanling(image_capability={"supported_sizes":["1024x1024"], "supported_aspect_ratios":["1:1"]},
                                size="1024x1024", quality="hd", aspect_ratio="1:1")
        self.service.configure(profile=profile)
        with patch("server.visual_works.build_opener") as opener:
            opener.return_value.open.side_effect = [
                response({"id":"imgtask_gpt","task_id":"imgtask_gpt","status":"processing",
                          "poll_url":"/v1/images/tasks/imgtask_gpt"}, 202, {"Retry-After":"0"}),
                response({"status":"processing"}, headers={"Retry-After":"0"}),
                response({"status":"completed","result":{"data":[image_item("blue"), image_item("red")]}}),
            ]
            job = await self.service.submit(source, "draw")
            await wait_jobs(self.service)
            calls = [call.args[0] for call in opener.return_value.open.call_args_list]
            self.assertEqual([request.get_method() for request in calls], ["POST", "GET", "GET"])
            self.assertEqual(calls[0].full_url, "https://api.huanling.icu/v1/images/generations/async")
            self.assertEqual(json.loads(calls[0].data), {"model":"model","prompt":"draw","size":"1024x1024",
                                                       "aspect_ratio":"1:1","response_format":"url"})
            self.assertTrue(all(request.get_header("Authorization") == "Bearer private-key" for request in calls))
            self.assertTrue(all(request.get_header("User-agent") == "Sienna-Home/1.0" for request in calls))
            self.assertTrue(all(request.get_header("Accept") == "application/json" for request in calls))
            self.assertTrue(all(request.full_url.endswith("/v1/images/tasks/imgtask_gpt") for request in calls[1:]))
            self.assertIsNone(calls[0].get_header("Idempotency-key"))
        result = self.service.status(source, job["id"])
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["upstream_id"], "imgtask_gpt")
        attachments = json.loads(self.storage.message_by_id(reply["id"])["attachments"])
        self.assertEqual([item["visual_index"] for item in attachments], [1, 2])
        self.service.attach_ready(source["id"])
        self.assertEqual(json.loads(self.storage.message_by_id(reply["id"])["attachments"]), attachments)

    async def test_gemini_native_multiple_references_and_mj_protocol(self):
        first = self.service.attachments.upload("one.png", "image/png", picture_bytes())
        second = self.service.attachments.upload("two.png", "image/png", picture_bytes("red"))
        source = self.storage.save_message("main", "sienna", "codex", "user", "修改", [first, second])
        refs = [{"message_id":source["id"],"index":1}, {"message_id":source["id"],"index":2}]
        self.service.configure(profile=self.huanling(protocol="gemini", aspect_ratio="1:1", resolution="1K",
                                                     image_capability={"aspect_ratios":["1:1"],"resolutions":["1K"],"max_reference_images":2}))
        with patch("server.visual_works.build_opener") as opener:
            opener.return_value.open.side_effect = [
                response({"task_id":"imgtask_gemini","status":"processing"}, 202, {"Retry-After":"0"}),
                response({"status":"completed","result":{"data":[image_item()]}}),
            ]
            job = await self.service.submit(source,"edit",references=refs)
            await wait_jobs(self.service)
            request = opener.return_value.open.call_args_list[0].args[0]
            self.assertTrue(request.full_url.endswith("/v1/images/edits/async"))
            self.assertEqual(request.get_header("User-agent"), "Sienna-Home/1.0")
            self.assertEqual(request.get_header("Accept"), "application/json")
            body = json.loads(request.data)
            self.assertEqual(set(body), {"model","contents","generationConfig"})
            self.assertEqual(body["generationConfig"], {"responseModalities":["TEXT","IMAGE"],
                                                       "imageConfig":{"aspectRatio":"1:1","imageSize":"1K"}})
            parts = body["contents"][0]["parts"]
            self.assertEqual(parts[0], {"text":"edit"})
            self.assertEqual([part["inlineData"]["mimeType"] for part in parts[1:]], ["image/png","image/png"])
            self.assertEqual(base64.b64decode(parts[1]["inlineData"]["data"]), picture_bytes())
            self.assertEqual(self.service.status(source, job["id"])["status"],"succeeded")
        self.service.configure(profile=self.huanling(protocol="mj", image_capability={"max_reference_images":2}))
        with patch("server.visual_works.requests.post") as post, patch("server.visual_works.build_opener") as opener:
            post.return_value = upload_response(
                {"id":"mj_task","status":"in_progress"}, 200,
                {"Location":"/v1/images/tasks/mj_task","Retry-After":"0"})
            opener.return_value.open.return_value = response(
                {"status":"completed","result":{"data":[image_item() for _ in range(4)]}}, 200, {"Retry-After":"0"})
            job = await self.service.submit(source,"mj edit",references=refs)
            await wait_jobs(self.service)
            self.assertTrue(post.call_args.args[0].endswith("/v1/images/edits"))
            call = post.call_args.kwargs
            self.assertEqual(call["headers"]["User-Agent"], "Sienna-Home/1.0")
            self.assertEqual(call["headers"]["Accept"], "application/json")
            self.assertEqual(call["headers"]["Prefer"], "respond-async")
            self.assertEqual(call["headers"]["Idempotency-Key"], self.service.job(job["id"])["idempotency_key"])
            self.assertEqual([item[0] for item in call["files"]], ["image[]", "image[]"])
            self.assertEqual([item[1][2] for item in call["files"]], ["image/png", "image/png"])
            self.assertEqual(len(self.service.status(source, job["id"])["result"]["attachments"]),4)

    async def test_resume_after_restart_uses_original_key_and_only_get(self):
        source, reply = self.chat_source()
        saved = self.service.configure(profile=self.huanling())
        entered = asyncio.Event()

        async def pause_poll(*args, **kwargs):
            entered.set()
            await asyncio.Future()

        with patch.object(self.service, "poll", side_effect=pause_poll), patch("server.visual_works.build_opener") as opener:
            opener.return_value.open.return_value = response(
                {"id":"imgtask_resume","status":"processing","poll_url":"/v1/images/tasks/imgtask_resume"}, 202, {"Retry-After":"0"})
            job = await self.service.submit(source, "resume")
            await asyncio.wait_for(entered.wait(), timeout=5)
            task = self.service.tasks[job["id"]]
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            opener.return_value.open.assert_called_once()
        self.service.configure(profile=Profile(id=saved["active"], label="changed", base_url="https://api.huanling.icu/v1",
                                               model="new", key="new-key"))
        restarted = VisualService(ChatStorage(self.root / "test.db"), self.service.attachments, EventHub())
        with patch("server.visual_works.build_opener") as opener:
            opener.return_value.open.return_value = response({"status":"completed","result":{"data":[image_item()]}})
            await restarted.recover()
            await wait_jobs(restarted)
            opener.return_value.open.assert_called_once()
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.get_method(), "GET")
            self.assertEqual(request.get_header("Authorization"), "Bearer private-key")
            self.assertTrue(request.full_url.endswith("/imgtask_resume"))
        self.assertEqual(restarted.status(source, job["id"])["status"], "succeeded")
        self.assertEqual(len(json.loads(self.storage.message_by_id(reply["id"])["attachments"])), 1)

    async def test_unknown_submission_never_resubmits_and_cross_origin_poll_is_rejected(self):
        source, _ = self.chat_source()
        self.service.configure(profile=self.huanling())
        with patch("server.visual_works.build_opener") as opener:
            opener.return_value.open.side_effect = TimeoutError("submit timed out")
            job = await self.service.submit(source, "unknown")
            await wait_jobs(self.service)
            self.assertEqual(self.service.status(source, job["id"])["submission_state"], "unknown")
            await self.service.recover()
            same = await self.service.submit(source, "unknown")
            self.assertEqual(same["id"],job["id"])
            opener.return_value.open.assert_called_once()
        with patch("server.visual_works.build_opener") as opener:
            opener.return_value.open.return_value = response({"id":"imgtask_bad","status":"processing",
                                                               "poll_url":"https://evil.test/v1/images/tasks/imgtask_bad"},202)
            job = await self.service.submit(source,"bad poll")
            await wait_jobs(self.service)
            result = self.service.status(source,job["id"])
            self.assertEqual(result["upstream_id"],"imgtask_bad")
            self.assertEqual(result["status"],"poll_failed")
            self.assertFalse(result["can_resume"])
            opener.return_value.open.assert_called_once()

    async def test_partial_download_recovers_original_task_without_duplicate_attachment(self):
        source, reply = self.chat_source()
        self.service.configure(profile=self.huanling())
        payload = {"status":"completed","result":{"data":[image_item(),{"url":"https://cdn.test/signed?token=secret"}]}}
        with patch("server.visual_works.build_opener") as opener, patch("server.visual_works.download") as download:
            opener.return_value.open.side_effect = [
                response({"id":"imgtask_delivery","status":"processing"}, 202, {"Retry-After":"0"}),
                response(payload, headers={"Retry-After":"0"}), response(payload), response(payload),
            ]
            download.side_effect = [ValueError("download failed"), ValueError("download failed"), picture_bytes("red")]
            job = await self.service.submit(source,"delivery")
            await wait_jobs(self.service)
            failed = self.service.status(source,job["id"])
            self.assertEqual(failed["status"], "download_failed")
            self.assertEqual(len(failed["result"]["attachments"]), 1)
            self.assertTrue(failed["can_resume"])
            self.service.status(source,job["id"],resume=True)
            await wait_jobs(self.service)
            self.assertEqual(self.service.status(source,job["id"])["status"],"succeeded")
            self.assertEqual([call.args[0].get_method() for call in opener.return_value.open.call_args_list],["POST","GET","GET","GET"])
        attached = json.loads(self.storage.message_by_id(reply["id"])["attachments"])
        self.assertEqual([item["visual_index"] for item in attached],[1,2])

    async def test_poll_interrupted_status_and_retry_after(self):
        self.service.configure(profile=self.huanling())
        source, _ = self.chat_source()
        with patch("server.visual_works.build_opener") as opener:
            opener.return_value.open.side_effect = [
                response({"task_id":"imgtask_interrupted","status":"processing"},202,{"Retry-After":"0"}),
                response({"status":"interrupted","error":{"message":"private-key rejected"}}),
            ]
            job = await self.service.submit(source,"interrupt")
            await wait_jobs(self.service)
            result = self.service.status(source,job["id"])
            self.assertEqual(result["status"],"interrupted")
            self.assertNotIn("private-key",result["error"])
            self.assertFalse(result["can_resume"])
            self.assertEqual(len(opener.return_value.open.call_args_list),2)
        self.assertEqual(retry_delay("7","mj"),7)
        self.assertEqual(retry_delay(None,"mj"),4)
        self.assertEqual(retry_delay(None,"images"),3)

    def test_model_catalog_retains_capability_and_correct_paths(self):
        from server.integrations import _PROVIDER_USER_AGENT

        saved = self.service.configure(profile=self.huanling())
        # An empty model ID and password field are normal while selecting a model.
        request = {"id":saved["active"], "base_url":"https://api.huanling.icu/v1",
                   "provider":"huanling", "protocol":"images", "key":""}
        with patch("server.visual_works.build_opener") as opener:
            capability = {"supported_sizes":["1024x1024"],"max_reference_images":2}
            opener.return_value.open.return_value = response({"data":[
                {"id":"gpt","image_capability":capability}, {"id":"gpt-image-2","object":"model"},
            ]})
            catalog = self.service.model_catalog(request)
            self.assertEqual(catalog["models"], ["gpt", "gpt-image-2"])
            self.assertEqual(catalog["items"][0]["image_capability"],capability)
            self.assertEqual(catalog["items"][0]["parameter_options"],{"size":["1024x1024"]})
            self.assertEqual(catalog["items"][1]["image_capability"],{})
            self.assertEqual(catalog["items"][1]["parameter_options"],{})
            sent = opener.return_value.open.call_args.args[0]
            self.assertEqual(sent.full_url,"https://api.huanling.icu/v1/images/models")
            self.assertEqual(sent.get_method(),"GET")
            self.assertEqual(sent.get_header("Authorization"),"Bearer private-key")
            self.assertEqual(sent.get_header("User-agent"),_PROVIDER_USER_AGENT)
            self.assertEqual(sent.get_header("Accept"),"application/json")
        with patch("server.visual_works.build_opener") as opener:
            from server.visual_works import ImageUpstreamError
            opener.return_value.open.side_effect = HTTPError(
                "https://api.huanling.icu/v1/images/models", 403, "denied", {},
                io.BytesIO(b"error code: 1010 private-key")
            )
            with self.assertRaises(ImageUpstreamError) as caught:
                self.service.model_catalog(request)
            self.assertEqual(caught.exception.status,403)
            self.assertIn("1010",str(caught.exception))
            self.assertNotIn("private-key",str(caught.exception))
        self.assertEqual(endpoints(self.huanling(protocol="gemini").model_dump())["models_url"],"https://api.huanling.icu/v1/models")
        huanling = endpoints(self.huanling().model_dump())
        self.assertTrue(huanling["url"].endswith("/v1/images/generations/async"))
        self.assertEqual(huanling["edit_url"], "https://api.huanling.icu/v1/images/edits")
        self.assertEqual(endpoints(self.huanling(edit_url="https://api.huanling.icu/v1/images/edits/async").model_dump())["edit_url"],
                         "https://api.huanling.icu/v1/images/edits/async")
        legacy = endpoints({"label":"legacy","base_url":"https://api.huanling.icu/v1","protocol":"images",
                            "model":"gemini-3.1-flash-image-preview","key":"old","url":"https://api.huanling.icu/v1/images/generations"})
        self.assertEqual(legacy["protocol"],"gemini")
        self.assertTrue(legacy["url"].endswith("/async"))
        self.assertEqual(endpoints(self.huanling(task_mode="sync").model_dump())["url"],"https://api.huanling.icu/v1/images/generations")

    async def test_legacy_job_table_migrates_and_skill_alias_resolves(self):
        source, _ = self.chat_source()
        with self.storage._database() as db:
            db.execute("DROP TABLE visual_jobs")
            db.execute("""CREATE TABLE visual_jobs(id TEXT PRIMARY KEY,source INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
                       conversation TEXT NOT NULL,fingerprint TEXT UNIQUE NOT NULL,status TEXT NOT NULL,result TEXT DEFAULT '',error TEXT DEFAULT '')""")
            db.execute("INSERT INTO visual_jobs(id,source,conversation,fingerprint,status,result,error) VALUES(?,?,?,?,?,?,?)",
                       ("old",source["id"],"main","legacy","succeeded",'{"attachment":{"url":"/relay/uploads/old.png","visual_job":"old"}}',""))
        storage = ChatStorage(self.root / "test.db")
        storage.initialize()
        service = VisualService(storage,self.service.attachments,EventHub())
        self.assertEqual(service.job("old")["status"],"succeeded")
        self.assertEqual(service.status(source,"old")["result"]["attachments"][0]["url"],"/relay/uploads/old.png")
        from server.capabilities import read_skill
        self.assertEqual(read_skill(storage,"imagegen",model_only=True)["id"],"image_generation")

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
