import asyncio
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI

from server.test_auth import asgi_request
from server.workroom import Approval, Prompt, SessionCreate, Workroom, workroom_router
from server.workroom_agents import _codex, _codex_thread_params
from server.integrations import ProviderError


class WorkroomTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.project = self.root / "projects" / "sienna-home-dev"
        (self.project / ".git").mkdir(parents=True)
        (self.project / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
        self.state = self.root / "state"
        self.options = patch("server.workroom.agent_options", new_callable=AsyncMock, return_value=(
            {"official": True, "responses": True},
            [{"id": "test", "label": "Test model", "api_key": "private-test-value"}],
        ))
        self.options.start()
        self.addCleanup(self.options.stop)

    async def test_workroom_has_one_development_worktree(self):
        formal = self.project.parent / "formal"
        formal.mkdir()
        workroom = Workroom(self.state, None, single_project=self.project)
        config = await workroom.bootstrap()
        self.assertEqual(config["default_project"], self.project.name)
        self.assertEqual(workroom.projects(), {self.project.name: self.project})
        unsafe = Workroom(self.state, None, single_project=self.project, private_paths=(self.project.parent,))
        self.assertEqual(unsafe.projects(), {})
        wrong = Workroom(self.state, None, single_project=formal)
        self.assertEqual(wrong.projects(), {})

    def client(self, executor=None):
        app = FastAPI()
        app.include_router(workroom_router(Workroom(self.state, executor, single_project=self.project)))

        async def request(method, path, payload=None):
            async def asgi(scope, receive, send):
                scope["asgi"]["spec_version"] = "2.4"
                await app(scope, receive, send)

            return await asgi_request(
                asgi, method, path, {"content-type": "application/json"},
                json.dumps(payload).encode() if payload is not None else b"",
            )

        return request

    async def create(self, client):
        response = await client("POST", "/relay/workroom/sessions", {
            "project": self.project.name, "agent": "codex", "model": "test", "reasoning": "low",
        })
        self.assertEqual(response.status_code, 200, response.text)
        return f"/relay/workroom/sessions/{response.json()['id']}"

    async def test_images_stay_in_session_and_reach_agent(self):
        import base64
        import io
        from PIL import Image
        buffer = io.BytesIO()
        Image.new("RGB", (4, 8), "white").save(buffer, format="PNG")
        data = buffer.getvalue()
        started = asyncio.Event()
        async def runner(session, project, prompt, allow_tools, models, emit, stop, state_dir, approve, images):
            self.assertEqual(prompt, "请查看图片。")
            self.assertEqual(Path(images[0]["path"]).read_bytes(), data)
            self.assertTrue(Path(images[0]["path"]).is_relative_to(self.state))
            self.assertFalse(Path(images[0]["path"]).is_relative_to(project))
            await emit("assistant", "image received")
            started.set()
        with patch("server.workroom.run_agent", runner):
            client = self.client()
            session = await self.create(client)
            other = await self.create(client)
            response = await client("POST", session + "/images/chunk", {
                "id": "a" * 32, "offset": 0, "total": len(data), "name": "screen.png",
                "type": "image/png", "data": base64.b64encode(data).decode(),
            })
            self.assertEqual(response.status_code, 200, response.text)
            name = response.json()["name"]
            invalid = await client("POST", other + "/prompt", {"images": [name]})
            self.assertEqual(invalid.status_code, 404)
            accepted = await client("POST", session + "/prompt", {"images": [name]})
            self.assertEqual(accepted.status_code, 200, accepted.text)
            await asyncio.wait_for(started.wait(), 1)
            detail = (await client("GET", session)).json()
            self.assertEqual(json.loads(next(event["text"] for event in detail["events"]
                                             if event["type"] == "user_images")), [name])

    async def test_codex_is_default_and_legacy_pi_history_is_preserved(self):
        client = self.client()
        self.state.mkdir()
        with closing(sqlite3.connect(self.state / "workroom.sqlite3")) as db, db:
            db.executescript("""
                CREATE TABLE workroom_session (
                    id TEXT PRIMARY KEY, project TEXT NOT NULL, agent TEXT NOT NULL,
                    model TEXT NOT NULL, reasoning TEXT NOT NULL, title TEXT NOT NULL,
                    status TEXT NOT NULL, cursor INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE workroom_event (
                    session_id TEXT NOT NULL, id INTEGER NOT NULL, type TEXT NOT NULL,
                    text TEXT NOT NULL, PRIMARY KEY(session_id, id)
                );
            """)
            db.execute("INSERT INTO workroom_session VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       ("legacy", "former-project", "pi", "old-model", "off", "Previous task", "completed", 1))
            db.execute("INSERT INTO workroom_session VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       ("codex-old", self.project.name, "codex", "test", "low", "Codex task", "idle", 0))
            db.execute("INSERT INTO workroom_event VALUES (?, ?, ?, ?)",
                       ("legacy", 1, "assistant", "Previous reply"))

        sessions = "/relay/workroom/sessions"
        legacy = sessions + "/legacy"
        created = await client("POST", sessions, {"project": self.project.name})
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(created.json()["agent"], "codex")
        self.assertEqual(created.json()["channel"], "official")
        self.assertEqual((await client("GET", sessions + "/codex-old")).json()["channel"], "official")
        self.assertEqual((await client("POST", sessions, {"project": self.project.name, "agent": "pi"})).status_code, 422)
        self.assertEqual((await client("POST", legacy + "/prompt", {"text": "continue"})).status_code, 409)
        self.assertEqual((await client("PATCH", legacy, {"model": "test"})).status_code, 409)
        detail = (await client("GET", legacy)).json()
        self.assertEqual(detail["agent"], "pi")
        self.assertEqual(detail["model"], "old-model")
        self.assertEqual([event["text"] for event in detail["events"]], ["Previous reply"])

    async def test_prompt_history_is_durable_and_stop_finishes_stream(self):
        started = asyncio.Event()

        async def runner(session, project, prompt, allow_tools, models, emit, stop, state_dir, approve):
            await emit("assistant", "first private-test-value")
            started.set()
            await stop.wait()

        with patch("server.workroom.run_agent", runner):
            client = self.client()
            bootstrap = await client("GET", "/relay/workroom/bootstrap")
            self.assertNotIn("private-test-value", bootstrap.text)
            session = await self.create(client)
            accepted = await client("POST", session + "/prompt", {"text": "hello"})
            self.assertEqual(accepted.status_code, 200)
            await asyncio.wait_for(started.wait(), 1)
            duplicate = await client("POST", session + "/prompt", {"text": "second"})
            self.assertEqual(duplicate.status_code, 409)
            await client("POST", session + "/stop")
            stream = await client("GET", session + "/events?after=1")
            self.assertIn("id: 2", stream.text)
            self.assertNotIn("hello", stream.text)
            self.assertNotIn("private-test-value", stream.text)

        reopened = self.client()
        detail = (await reopened("GET", session)).json()
        self.assertEqual(detail["status"], "stopped")
        self.assertEqual([event["text"] for event in detail["events"]], [
            "hello", "first [redacted]", "stopping", "stopped",
        ])
        self.assertEqual(detail["cursor"], 4)
        resumed = (await client("GET", session + "?after=3")).json()
        self.assertEqual([event["text"] for event in resumed["events"]], ["stopped"])

    async def test_delete_workroom_session_only_removes_its_history(self):
        started = asyncio.Event()
        async def runner(session, project, prompt, allow_tools, models, emit, stop, state_dir, approve):
            await emit("assistant", "reply")
            started.set()
            await stop.wait()

        marker = self.project / "README.md"
        marker.write_text("keep project")
        with patch("server.workroom.run_agent", runner):
            client = self.client()
            session = await self.create(client)
            other = await self.create(client)
            await client("POST", session + "/prompt", {"text": "old chat"})
            await asyncio.wait_for(started.wait(), 1)
            self.assertEqual((await client("DELETE", session)).status_code, 409)
            await client("POST", session + "/stop")
            await client("GET", session + "/events")

        # The old project may have been renamed or removed from the project list.
        renamed = self.project.with_name("archived")
        self.project.rename(renamed)
        self.assertEqual((await client("DELETE", session)).status_code, 200)
        self.assertEqual((await client("GET", session)).status_code, 404)
        self.assertEqual((await client("DELETE", session)).status_code, 404)
        self.assertEqual((await client("GET", other)).status_code, 200)
        self.assertEqual((renamed / marker.name).read_text(), "keep project")
        workroom = Workroom(self.state, None, single_project=self.project)
        self.assertEqual(workroom._events(session.rsplit("/", 1)[-1], 0), [])
        config = (await client("GET", "/relay/workroom/bootstrap")).json()
        self.assertEqual([item["id"] for item in config["sessions"]], [other.rsplit("/", 1)[-1]])

    async def test_responses_model_discovery_and_selection(self):
        executor = SimpleNamespace(list_models=AsyncMock(return_value=["first", "second"]))
        client = self.client(executor)
        path = "/relay/workroom/responses/models"
        with patch.dict(os.environ, {
            "WORKROOM_RESPONSES_BASE_URL": "https://responses.example/v1/responses",
            "WORKROOM_RESPONSES_API_KEY": "private-responses-key",
            "CODEX_CA_CERTIFICATE": "/fixtures/termux-ca.pem",
        }):
            discovered = await client("GET", path)
            self.assertEqual(discovered.json(), [{"id": name, "label": name} for name in ("first", "second")])
            executor.list_models.assert_awaited_once_with(
                "openai_compatible", "https://responses.example/v1", "private-responses-key", profile_id="",
                follow_redirects=False, ca_file="/fixtures/termux-ca.pem",
            )
            created = await client("POST", "/relay/workroom/sessions", {
                "project": self.project.name, "channel": "responses", "model": "first",
            })
            self.assertEqual(created.status_code, 200, created.text)
            self.assertEqual(created.json()["channel"], "responses")
            updated = await client("PATCH", f"/relay/workroom/sessions/{created.json()['id']}", {
                "model": "second", "reasoning": "high",
            })
            self.assertEqual((updated.json()["model"], updated.json()["reasoning"]), ("second", "high"))
            executor.list_models.side_effect = ProviderError("private-responses-key")
            failed = await client("GET", path)
            self.assertEqual(failed.status_code, 502)
            self.assertNotIn("private-responses-key", failed.text)

    async def test_workroom_saves_responses_credentials_without_disclosing_them(self):
        key = "saved-responses-secret"
        base = "https://responses.example/v1"
        executor = SimpleNamespace(list_models=AsyncMock(return_value=["available-model", key]))
        client = self.client(executor)
        path = "/relay/workroom/responses/models"
        with patch.dict(os.environ, {"WORKROOM_RESPONSES_BASE_URL": "", "WORKROOM_RESPONSES_API_KEY": ""}):
            saved = await client("POST", path, {"base_url": base + "/responses", "api_key": key})
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertEqual(saved.json()["models"], [{"id": "available-model", "label": "available-model"}])
            self.assertNotIn(key, saved.text)
            credentials = self.state / "responses-credentials.json"
            self.assertEqual(credentials.stat().st_mode & 0o777, 0o600)

            reopened = self.client(executor)
            bootstrap = await reopened("GET", "/relay/workroom/bootstrap")
            self.assertEqual(bootstrap.json()["responses"], {"base_url": base, "configured": True})
            self.assertNotIn(key, bootstrap.text)
            self.assertEqual((await reopened("POST", path, {"base_url": base})).status_code, 200)

            executor.list_models.reset_mock()
            invalid = await reopened("POST", path, {"base_url": "https://another.example/v1"})
            self.assertEqual(invalid.status_code, 422)
            executor.list_models.assert_not_called()
            executor.list_models.side_effect = ProviderError(key)
            failed = await reopened("POST", path, {"base_url": base, "api_key": "new-key"})
            self.assertEqual(failed.status_code, 502)
            self.assertNotIn(key, failed.text)
            self.assertEqual(json.loads(credentials.read_text())["api_key"], key)

            async def runner(session, project, prompt, tools, models, emit, stop, state_dir, *, approve, connection):
                self.assertEqual(connection, (base, key))
                await emit("assistant", "Reply containing " + key)

            with patch("server.workroom.run_agent", runner):
                created = await reopened("POST", "/relay/workroom/sessions", {
                    "project": self.project.name, "channel": "responses", "model": "available-model",
                })
                self.assertEqual(created.status_code, 200, created.text)
                session = f"/relay/workroom/sessions/{created.json()['id']}"
                prompted = await reopened("POST", session + "/prompt", {"text": "Hello"})
                self.assertEqual(prompted.status_code, 200, prompted.text)
                history = await reopened("GET", session + "/events")
                self.assertIn("Reply containing [redacted]", history.text)
                self.assertNotIn(key, history.text)

    async def test_session_approval_only_reuses_safe_commands_in_its_session(self):
        async def runner(session, project, prompt, tools, models, emit, stop, state_dir, approve, **options):
            await emit("assistant", "yes" if await approve(prompt) else "no")

        with patch("server.workroom.run_agent", runner):
            client = self.client()
            session = await self.create(client)
            other = await self.create(client)

            async def prompt(path, text):
                await client("POST", path + "/prompt", {"text": text, "allow_tools": True})
                for _ in range(20):
                    detail = (await client("GET", path)).json()
                    if detail["pending_approval"] or detail["status"] != "running":
                        return detail
                    await asyncio.sleep(0.01)
                self.fail("Run neither prompted nor finished")

            pending = (await prompt(session, "git diff --cached --stat"))["pending_approval"]
            self.assertTrue(pending["can_remember"])
            self.assertEqual((await client("POST", session + "/approval", {
                "id": pending["id"], "allow": True, "remember": True,
            })).status_code, 200)
            await client("GET", session + "/events")
            self.assertIsNone((await prompt(session, "git diff --cached --stat"))["pending_approval"])
            self.assertIsNone((await prompt(session, " git\tdiff  --cached --stat "))["pending_approval"])
            self.assertIsNone((await prompt(session, "git branch --show-current"))["pending_approval"])
            for path, command in (
                (session, "git status --short"), (session, "git diff --cached --stat; touch x"),
                (session, "git diff\n--cached --stat"),
                (other, "git diff --cached --stat"),
            ):
                pending = (await prompt(path, command))["pending_approval"]
                self.assertIsNotNone(pending)
                if path == session:
                    self.assertFalse(pending["can_remember"])
                await client("POST", path + "/approval", {"id": pending["id"], "allow": False})
                await client("GET", path + "/events")

    async def test_stop_waits_for_cleanup_and_unlocks_next_turn(self):
        started, cleaning, release = (asyncio.Event() for _ in range(3))

        async def runner(session, project, prompt, tools, models, emit, stop, state_dir, **options):
            started.set()
            await stop.wait()
            cleaning.set()
            await release.wait()

        with patch("server.workroom.run_agent", runner):
            client = self.client()
            session = await self.create(client)
            await client("POST", session + "/prompt", {"text": "wait"})
            await asyncio.wait_for(started.wait(), 1)
            response = await client("POST", session + "/stop")
            await asyncio.wait_for(cleaning.wait(), 1)
            try:
                self.assertEqual(response.json()["status"], "stopping")
                self.assertEqual((await client("GET", session)).json()["status"], "stopping")
                self.assertEqual((await client("POST", session + "/prompt", {"text": "next"})).status_code, 409)
            finally:
                release.set()
            history = await client("GET", session + "/events")
            self.assertIn('"text": "stopped"', history.text)
            self.assertEqual((await client("POST", session + "/prompt", {"text": "next"})).status_code, 200)
            await client("POST", session + "/stop")
            await client("GET", session + "/events")

    async def test_native_questions_can_be_answered_and_do_not_store_secret_answers(self):
        waiting = asyncio.Event()

        async def runner(session, project, prompt, tools, models, emit, stop, state_dir, approve):
            waiting.set()
            answer = await approve(questions=[{
                "id": "code", "question": "请输入代码", "secret": True, "other": False, "options": [],
            }])
            self.assertEqual(answer, {"code": "test-private-answer"})

        with patch("server.workroom.run_agent", runner):
            client = self.client()
            session = await self.create(client)
            await client("POST", session + "/prompt", {"text": "ask"})
            await asyncio.wait_for(waiting.wait(), 1)
            detail = (await client("GET", session)).json()
            question = detail["pending_question"]
            self.assertTrue(question["questions"][0]["secret"])
            answered = await client("POST", session + "/answer", {
                "id": question["id"], "answers": {"code": "test-private-answer"},
            })
            self.assertEqual(answered.status_code, 200)
            history = await client("GET", session + "/events")
            self.assertIn('"text": "completed"', history.text)
            self.assertNotIn("test-private-answer", history.text)

    async def test_run_can_continue_and_request_approval_after_event_stream_closes(self):
        background, waiting = asyncio.Event(), asyncio.Event()
        workroom = Workroom(self.state, None, single_project=self.project)
        session = await workroom.create(SessionCreate(project=self.project.name, model="test"))
        session_id = session["id"]

        async def runner(session, project, prompt, tools, models, emit, stop, state_dir, approve):
            await background.wait()
            await emit("log", "ran while disconnected")
            waiting.set()
            approved = await approve("git status --short")
            await emit("assistant", "finished" if approved else "denied")

        with patch("server.workroom.run_agent", runner):
            await workroom.prompt(session_id, Prompt(text="check status", allow_tools=True))
            try:
                stream = workroom.stream(session_id, 0)
                self.assertIn("id: 1", await anext(stream))
                await stream.aclose()
                background.set()
                await asyncio.wait_for(waiting.wait(), 1)

                resumed = workroom.detail(session_id, after=1)
                self.assertEqual(resumed["status"], "running")
                self.assertEqual([event["type"] for event in resumed["events"]], ["log", "approval"])
                approval = resumed["pending_approval"]
                workroom.approve(session_id, Approval(id=approval["id"], allow=True))
                events = [event async for event in workroom.stream(session_id, resumed["cursor"])]
                self.assertIn('"text": "finished"', "".join(events))
                self.assertEqual(workroom.detail(session_id)["status"], "completed")
            finally:
                await workroom.shutdown()

    async def test_approval_can_only_grant_the_current_command(self):
        waiting = asyncio.Event()

        async def runner(session, project, prompt, allow_tools, models, emit, stop, state_dir, approve):
            waiting.set()
            permitted = await approve("git status --short")
            await emit("assistant", "approved" if permitted else "denied")

        with patch("server.workroom.run_agent", runner):
            client = self.client()
            session = await self.create(client)
            await client("POST", session + "/prompt", {"text": "status", "allow_tools": True})
            await asyncio.wait_for(waiting.wait(), 1)
            detail = (await client("GET", session)).json()
            self.assertEqual(detail["pending_approval"]["command"], "git status --short")
            self.assertIn("Git 状态", detail["pending_approval"]["purpose"])
            wrong = await client("POST", session + "/approval", {"id": "stale-id", "allow": True})
            self.assertEqual(wrong.status_code, 409)
            approved = await client("POST", session + "/approval", {
                "id": detail["pending_approval"]["id"], "allow": True,
            })
            self.assertEqual(approved.status_code, 200)
            stream = await client("GET", session + "/events")
            self.assertIn('"text": "approved"', stream.text)
            finished = (await client("GET", session)).json()
            self.assertIsNone(finished["pending_approval"])

    async def test_file_preview_blocks_private_and_escaping_paths(self):
        (self.project / "README.md").write_text("hello")
        (self.project / ".env").write_text("secret")
        (self.project / "relay.db").write_text("private")
        outside = self.root / "outside.txt"
        outside.write_text("outside")
        (self.project / "linked.txt").symlink_to(outside)
        client = self.client()
        session = await self.create(client)
        listed = (await client("GET", session + "/files")).json()["entries"]
        self.assertEqual([entry["path"] for entry in listed], ["README.md"])
        preview = await client("GET", session + "/file?path=README.md")
        self.assertEqual(preview.json(), {"path": "README.md", "text": "hello", "preview": True})
        for path in ("../outside.txt", "linked.txt", ".env", "relay.db", str(outside)):
            response = await client("GET", session + "/file?" + urlencode({"path": path}))
            self.assertEqual(response.status_code, 404, path)

    async def test_only_shared_worktree_can_start_sessions(self):
        (self.project.parent / "link").symlink_to(self.root, target_is_directory=True)
        (self.project.parent / ".hidden").mkdir()
        client = self.client()
        response = await client("GET", "/relay/workroom/bootstrap")
        self.assertEqual(response.json()["projects"], [{"id": self.project.name, "name": self.project.name}])
        escaped = await client("POST", "/relay/workroom/sessions", {
            "project": "link", "agent": "codex", "model": "test",
        })
        self.assertEqual(escaped.status_code, 404)


class WorkroomAgentToolTest(unittest.IsolatedAsyncioTestCase):
    async def test_codex_start_and_resume_use_supported_scoped_sandbox_protocol(self):
        from contextlib import asynccontextmanager

        for saved, channel in ((False, "official"), (True, "responses")):
            with self.subTest(saved=saved, channel=channel), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                project = root / "project"
                project.mkdir()
                state = root / "state"
                state.mkdir()
                if saved:
                    (state / "codex-thread.json").write_text(json.dumps("stored-thread"))
                sent = []
                emitted = []
                incoming = asyncio.Queue()

                @asynccontextmanager
                async def process(command, directory, environment):
                    self.assertEqual(directory, project)
                    self.assertNotIn("private-responses-key", " ".join(command))
                    if channel == "responses":
                        self.assertIn('model_providers.sienna_responses.wire_api="responses"', command)
                        self.assertEqual(environment["WORKROOM_RESPONSES_API_KEY"], "private-responses-key")
                        self.assertEqual(environment["CODEX_CA_CERTIFICATE"], "/fixtures/termux-ca.pem")
                    else:
                        self.assertNotIn("WORKROOM_RESPONSES_API_KEY", environment)
                    yield object()

                async def send(_process, value):
                    sent.append(value)
                    if value.get("id") in {1, 2}:
                        result = {"thread": {"id": "stored-thread"}} if value["id"] == 2 else {}
                        await incoming.put({"id": value["id"], "result": result})
                    elif value.get("id") == 3:
                        for phase, text in (("commentary", "checking"), ("partial_answer", "draft"),
                                            ("final_answer", "done")):
                            await incoming.put({"method": "item/agentMessage/delta",
                                                "params": {"itemId": phase, "delta": text}})
                            await incoming.put({"method": "item/completed", "params": {"item": {
                                "id": phase, "type": "agentMessage", "text": text, "phase": phase,
                            }}})
                        await incoming.put({"method": "turn/completed", "params": {"turn": {"status": "completed"}}})

                async def receive(_process, _stop):
                    return await incoming.get()

                async def emit(*args):
                    emitted.append(args)

                with patch("server.workroom_agents._agent_process", process), \
                     patch("server.workroom_agents._send", send), \
                     patch("server.workroom_agents._next", receive), \
                     patch("server.workroom_agents.responses_ca_file", return_value="/fixtures/termux-ca.pem"):
                    await _codex({"id": "f" * 32, "reasoning": "low", "channel": channel}, project, "task", True,
                                 "gpt-test", emit, asyncio.Event(), state, None,
                                 [{"path": str(state / "screen.png"), "mime": "image/png"}],
                                 connection=("https://responses.example/v1", "private-responses-key"))
                self.assertEqual(emitted, [("progress", "checking"), ("progress", "draft"), ("assistant", "done")])
                turn = next(item for item in sent if item.get("method") == "turn/start")
                self.assertEqual(turn["params"]["effort"], "low")
                self.assertEqual(turn["params"]["input"][1], {"type": "localImage", "path": str(state / "screen.png")})

                method = "thread/resume" if saved else "thread/start"
                request = next(item for item in sent if item.get("method") == method)
                self.assertEqual(request["params"]["modelProvider"], "openai" if channel == "official" else "sienna_responses")
                self.assertEqual(request["params"]["model"], "gpt-test")
                self.assertEqual(request["params"]["sandbox"], "workspace-write")
                self.assertEqual(request["params"]["runtimeWorkspaceRoots"], [str(project.resolve())])
                self.assertEqual("dynamicTools" in request["params"], not saved)
                self.assertIn("git diff --cached --stat", request["params"]["developerInstructions"])
                self.assertIn("Separate commands are required", request["params"]["developerInstructions"])

    def test_shell_environment_exposes_only_narrow_github_config(self):
        import os
        from server.workroom_tools import _command_environment

        with patch.dict(os.environ, {"GH_CONFIG_DIR": "/termux/.config/gh", "PRIVATE_TEST_SECRET": "hidden"}):
            environment = _command_environment("/tmp/isolated-home")
        self.assertEqual(environment["GH_CONFIG_DIR"], "/termux/.config/gh")
        self.assertEqual(environment["HOME"], "/tmp/isolated-home")
        self.assertNotIn("PRIVATE_TEST_SECRET", environment)
        self.assertEqual(environment["GIT_CONFIG_VALUE_0"], "")
        self.assertEqual(environment["GIT_CONFIG_VALUE_1"], "!gh auth git-credential")

    def test_codex_sandbox_is_writable_only_for_selected_project(self):
        self.assertEqual(_codex_thread_params("/tmp/project", True), {
            "cwd": "/tmp/project", "sandbox": "workspace-write",
            "runtimeWorkspaceRoots": ["/tmp/project"],
        })
        self.assertEqual(_codex_thread_params("/tmp/project", False), {
            "cwd": "/tmp/project", "sandbox": "read-only",
            "runtimeWorkspaceRoots": ["/tmp/project"],
        })

    async def test_commands_require_explicit_approval(self):
        import asyncio
        from server.workroom_tools import command_tool

        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            stop = asyncio.Event()
            seen = []

            async def deny(command):
                seen.append(command)
                return False

            ok, _ = await command_tool(project, {"command": "touch denied"}, deny, stop)
            self.assertFalse(ok)
            self.assertEqual(seen, ["touch denied"])
            self.assertFalse((project / "denied").exists())

    async def test_shell_stop_and_full_output_reap_real_processes(self):
        from server.workroom_tools import command_tool

        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            approve = AsyncMock(return_value=True)
            stop = asyncio.Event()
            ok, output = await asyncio.wait_for(command_tool(project, {"command": "yes output"}, approve, stop), 5)
            self.assertFalse(ok)
            self.assertIn("Output limit reached", output)

            command = asyncio.create_task(command_tool(
                project, {"command": "echo ready > started; sleep 30"}, approve, stop,
            ))
            try:
                async with asyncio.timeout(4):
                    while not (project / "started").exists():
                        await asyncio.sleep(0.01)
            finally:
                stop.set()
                ok, output = await asyncio.wait_for(command, 5)
            self.assertFalse(ok)
            self.assertEqual(output, "Command stopped.")

    def test_file_tools_reject_escaping_and_private_targets(self):
        from server.workroom_tools import file_tool

        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            for path in ("../outside.txt", "/tmp/outside.txt", ".env", "backend/settings.json", "mirror.git/config"):
                with self.subTest(path=path):
                    self.assertFalse(file_tool(project, {"operation": "write", "path": path, "text": "fixture"})[0])
            (project / "linked").symlink_to("/tmp")
            self.assertFalse(file_tool(project, {"operation": "write", "path": "linked/outside.txt", "text": "fixture"})[0])
            self.assertTrue(file_tool(project, {"operation": "write", "path": "fixture.txt", "text": "fixture"})[0])
            self.assertEqual(file_tool(project, {"operation": "read", "path": "fixture.txt"}), (True, "fixture"))
